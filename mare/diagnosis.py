"""Advisory, phase-specific envelopes. No probability or flight-control decisions."""

from collections import defaultdict, deque
from datetime import UTC, datetime
from math import sqrt
from statistics import mean, median

from .schema import MAX_PAIR_SKEW, PHASES, numeric

BASELINE_VERSION = 2
MIN_SPAN_S = 1.5

RULES = {
    "charge": {"remaining_pct"},
    "power": {"voltage_v", "current_a"},
    "sag": {"voltage_v", "current_a"},
    "propulsion": {"rpm", "command"},
    "vibration": {"vibration_m_s2"},
}
MIN_SAMPLES = 10
WARNING = "uncalibrated: using conservative defaults"


def coverage(profile):
    keys = set(profile.enabled)
    if "actuator_commands" in keys:
        keys.add("command")
    return {name: sorted(required - keys) for name, required in RULES.items()}


def demands(x, keys, count):
    if not complete(x, count) or "rpm" not in keys:
        return None
    if abs(stamp(x, "rpm") - stamp(x, "command")) > MAX_PAIR_SKEW:
        return None
    if x.actuator_commands is not None:
        if "actuator_commands" in keys and len(x.actuator_commands) == count:
            return "actuator", x.actuator_commands
    elif "command" in keys:
        return "collective", (x.command,) * count
    return None


def stamp(x, field):
    value = getattr(x, field + "_time_s")
    return x.time_s if value is None else value


def low_delivery(x, keys):
    return (
        x.phase in ("FLIGHT", "HOVER", "CLIMB", "TAKEOFF")
        and x.current_a is not None
        and x.current_a <= 0.1
        and (
            ("command" in keys and x.command is not None and x.command >= 0.25)
            or ("actuator_commands" in keys and mean(x.actuator_commands) >= 0.25)
        )
        and abs(stamp(x, "command") - stamp(x, "current")) <= MAX_PAIR_SKEW
    )


def complete(x, count):
    return (
        count
        and x.rpm
        and len(x.rpm) >= count
        and all(r is not None for r in x.rpm[:count])
    )


class Window:
    def __init__(self):
        self.values = deque(maxlen=512)
        self.phase = None

    def rms(self, x, *, observe=True):
        if x.phase != self.phase or x.vibration_m_s2 is None:
            self.phase = x.phase
            self.values.clear()
        if x.vibration_m_s2 is None:
            return None
        t = stamp(x, "vibration")
        if observe and (not self.values or t > self.values[-1][0]):
            self.values.append((t, x.vibration_m_s2**2))
        while self.values and self.values[0][0] < x.time_s - 1:
            self.values.popleft()
        if len(self.values) < 2:
            return None
        return sqrt(mean(v for t, v in self.values))


def envelope(values, floor):
    mid = median(values)
    distance = max(floor, 4 * 1.4826 * median(abs(v - mid) for v in values))
    return {
        "n": len(values),
        "median": round(mid, 6),
        "upper": round(mid + distance, 6),
    }


def fit(points, span, floor):
    xs, ys = zip(*points)
    if max(xs) - min(xs) < span:
        return None
    x0, y0 = mean(xs), mean(ys)
    slope = sum((x - x0) * (y - y0) for x, y in points) / sum((x - x0) ** 2 for x in xs)
    intercept = y0 - slope * x0
    errors = [abs(y - (slope * x + intercept)) for x, y in points]
    return {
        "slope": slope,
        "intercept": intercept,
        "minimum": min(xs),
        "maximum": max(xs),
        "residual_limit": envelope(errors, floor)["upper"],
        "n": len(xs),
    }


def calibrate(flights, profile):
    if not 1 <= len(flights) <= 3:
        raise ValueError("provide 1 to 3 nominal flights")
    groups = defaultdict(lambda: defaultdict(list))
    count = profile.get("motor_count")
    enabled = profile.enabled
    for flight in flights:
        window = Window()
        previous = -1
        latest = {}
        evidence = defaultdict(list)
        for x in flight:
            if x.time_s <= previous:
                raise ValueError("calibration timestamps must strictly increase")
            previous = x.time_s
            rms = window.rms(x)
            if x.phase in ("UNKNOWN", "GROUND"):
                continue
            keys = x.channels() & enabled
            if (
                RULES["power"] <= keys
                and x.power_w is not None
                and not low_delivery(x, keys)
            ):
                t = min(stamp(x, "current"), stamp(x, "voltage"))
                if t > latest.get("power", -1):
                    latest["power"] = t
                    evidence[x.phase, "power"].append((t, x.power_w))
                    evidence[x.phase, "sag"].append((t, (x.current_a, x.voltage_v)))
            t = stamp(x, "vibration")
            if (
                "vibration_m_s2" in keys
                and rms is not None
                and t > latest.get("vibration", -1)
            ):
                latest["vibration"] = t
                evidence[x.phase, "vibration"].append((t, rms))
            command = demands(x, keys, count)
            t = stamp(x, "rpm")
            if command and t > latest.get("rpm", -1):
                latest["rpm"] = t
                evidence[x.phase, "propulsion"].append((t, (*command, x.rpm[:count])))
        for (phase, name), observations in evidence.items():
            if observations[-1][0] - observations[0][0] >= MIN_SPAN_S:
                groups[phase][name].extend(v for _, v in observations)
    results = {}
    date = datetime.now(UTC).isoformat()
    for phase, metrics in groups.items():
        limits = {}
        for name, values in metrics.items():
            if len(values) < MIN_SAMPLES:
                continue
            if name in ("power", "vibration"):
                limit = envelope(values, 1 if name == "power" else 0.05)
            elif name == "sag":
                limit = fit(values, 1, 0.05)
                if limit and limit["slope"] >= 0:
                    limit = None
            else:
                basis = values[0][0]
                if any(b != basis for b, _, _ in values):
                    continue
                models = [
                    fit([(c[i], r[i]) for _, c, r in values], 0.1, 100)
                    for i in range(count)
                ]
                limit = (
                    {"basis": basis, "motors": models, "n": len(values)}
                    if all(m and m["slope"] > 0 for m in models)
                    else None
                )
            if limit:
                limits[name] = dict(limit, date=date)
        if limits:
            results[phase] = limits
    if not results:
        raise ValueError("no usable phase with enough nominal observations")
    return {
        "version": BASELINE_VERSION,
        "vehicle": profile.identity(),
        "flights": len(flights),
        "date": date,
        "phases": results,
    }


def residual(model, x, y):
    if not model["minimum"] <= x <= model["maximum"]:
        return None
    return y - (model["intercept"] + model["slope"] * x)


def valid_phases(profile, baseline):
    if (
        not isinstance(baseline, dict)
        or baseline.get("version") != BASELINE_VERSION
        or baseline.get("vehicle") != profile.identity()
    ):
        return {}
    phases = baseline.get("phases")
    if not isinstance(phases, dict):
        return {}

    def finite(model, key):
        return (
            isinstance(model, dict)
            and numeric(model.get(key))
            and abs(model[key]) < 1e12
        )

    def regression(model, sign):
        return (
            all(
                finite(model, k)
                for k in ("minimum", "maximum", "slope", "intercept", "residual_limit")
            )
            and model["minimum"] < model["maximum"]
            and model["slope"] * sign > 0
            and model["residual_limit"] > 0
        )

    for phase, models in phases.items():
        if phase not in PHASES or not isinstance(models, dict) or not models:
            return {}
        for name, m in models.items():
            if (
                not isinstance(m, dict)
                or type(m.get("n")) is not int
                or m["n"] < MIN_SAMPLES
            ):
                return {}
            if name in ("power", "vibration"):
                if not finite(m, "upper") or m["upper"] <= 0:
                    return {}
            elif name == "sag":
                if not regression(m, -1):
                    return {}
            elif name == "propulsion":
                motors = m.get("motors")
                if (
                    m.get("basis") not in ("actuator", "collective")
                    or not isinstance(motors, list)
                    or len(motors) != profile.get("motor_count")
                    or not all(regression(model, 1) for model in motors)
                ):
                    return {}
            else:
                return {}
    return phases


class Monitor:
    def __init__(self, profile, baseline=None):
        self.profile = profile
        self.window = Window()
        self.phases = valid_phases(profile, baseline)

    def assess(self, x, *, observe=True):
        limits = self.phases.get(x.phase, {})
        keys = x.channels() & self.profile.enabled
        command = demands(x, keys, self.profile.get("motor_count"))
        if command:
            keys.add("command")
        states = {}
        reasons = {}
        evidence = {}
        rms = self.window.rms(x, observe=observe)
        for name, required in RULES.items():
            missing = sorted(required - keys)
            model = limits.get(name)
            alarm = None
            if missing:
                reasons[name] = "missing or stale: " + ", ".join(missing)
            elif name == "charge":
                alarm = x.remaining_pct <= 25
                evidence[name] = (
                    f"{x.remaining_pct:g}% remaining. Alert at or below 25%."
                )
            elif name in ("power", "sag") and x.power_w is None:
                reasons[name] = "unsynchronized or different battery sources"
            elif name == "power" and low_delivery(x, keys):
                alarm = True
                evidence[name] = (
                    f"{x.current_a:g} A at ≥25% demand. Check current sensing and delivery."
                )
            elif name == "sag" and low_delivery(x, keys):
                reasons[name] = "current implausible under demand"
            elif not model:
                reasons[name] = "no baseline for this phase"
            elif name == "power":
                alarm = x.power_w > model["upper"]
                evidence[name] = (
                    f"{x.power_w:.2f} W against {model['upper']:.2f} W upper limit."
                )
            elif name == "sag":
                error = residual(model, x.current_a, x.voltage_v)
                if error is not None:
                    alarm = error < -model["residual_limit"]
                    evidence[name] = (
                        f"Voltage residual {error:+.3f} V. Lower limit −{model['residual_limit']:.3f} V."
                    )
            elif name == "vibration" and numeric(rms):
                alarm = rms > model["upper"]
                evidence[name] = (
                    f"Trailing RMS {rms:.4f} m/s² against {model['upper']:.4f} m/s² upper limit."
                )
            elif name == "propulsion" and command and model.get("basis") == command[0]:
                errors = [
                    residual(m, command[1][i], x.rpm[i])
                    for i, m in enumerate(model["motors"])
                ]
                if all(e is not None for e in errors):
                    evidence[name] = (
                        command[0].title()
                        + " demand. RPM residuals and limits in index order "
                        + ", ".join(
                            f"{e:+.0f} (±{m['residual_limit']:.0f})"
                            for e, m in zip(errors, model["motors"], strict=True)
                        )
                    )
                    alarm = any(
                        abs(e) > m["residual_limit"]
                        for e, m in zip(errors, model["motors"])
                    )
            states[name] = (
                "UNKNOWN" if alarm is None else ("ALERT" if alarm else "IN_RANGE")
            )
            if alarm is None:
                reasons.setdefault(
                    name, "incomplete motor set, window or outside fitted range"
                )
        active = len(RULES) - len(reasons)
        return {
            "calibration": (
                "calibrated"
                if len(limits) == 4
                else "partially calibrated"
                if limits
                else WARNING
            ),
            "evidence": evidence,
            "propulsion_basis": command[0] if command else None,
            "coverage": f"{active}/{len(RULES)}",
            "rules": states,
            "unknown_reasons": reasons,
        }

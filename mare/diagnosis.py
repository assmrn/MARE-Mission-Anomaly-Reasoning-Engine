"""Advisory, phase-specific envelopes. No probability or flight-control decisions."""

from collections import defaultdict, deque
from datetime import UTC, datetime
from math import sqrt
from statistics import mean, median

from .schema import numeric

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
    return {name: sorted(keys - profile.enabled) for name, keys in RULES.items()}


def complete(x, count):
    return (
        count
        and x.rpm
        and len(x.rpm) >= count
        and all(r is not None for r in x.rpm[:count])
    )


class Window:
    def __init__(self):
        self.values = deque()
        self.phase = None

    def rms(self, x, *, observe=True):
        if x.phase != self.phase or x.vibration_m_s2 is None:
            self.phase = x.phase
            self.values.clear()
        if x.vibration_m_s2 is None:
            return None
        if observe:
            self.values.append((x.time_s, x.vibration_m_s2**2))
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
        for x in flight:
            rms = window.rms(x)
            if x.phase in ("UNKNOWN", "GROUND"):
                continue
            g = groups[x.phase]
            keys = x.channels() & enabled
            if RULES["power"] <= keys:
                g["power"].append(x.current_a * x.voltage_v)
                g["sag"].append((x.current_a, x.voltage_v))
            if "vibration_m_s2" in keys and rms is not None:
                g["vibration"].append(rms)
            if RULES["propulsion"] <= keys and complete(x, count):
                g["propulsion"].append((x.command, x.rpm[:count]))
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
                models = [
                    fit([(c, r[i]) for c, r in values], 0.1, 100) for i in range(count)
                ]
                limit = (
                    {"motors": models, "n": len(values)}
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
        "vehicle": profile.identity(),
        "flights": len(flights),
        "date": date,
        "phases": results,
    }


def residual(model, x, y):
    if not model["minimum"] <= x <= model["maximum"]:
        return None
    return y - (model["intercept"] + model["slope"] * x)


class Monitor:
    def __init__(self, profile, baseline=None):
        self.profile = profile
        self.window = Window()
        baseline = baseline or {}
        self.phases = (
            baseline.get("phases", {})
            if baseline.get("vehicle") == profile.identity()
            else {}
        )

    def assess(self, x, *, observe=True):
        limits = self.phases.get(x.phase, {})
        keys = x.channels() & self.profile.enabled
        states = {}
        reasons = {}
        rms = self.window.rms(x, observe=observe)
        for name, required in RULES.items():
            missing = sorted(required - keys)
            model = limits.get(name)
            alarm = None
            if missing:
                reasons[name] = "missing or stale: " + ", ".join(missing)
            elif name == "charge":
                alarm = x.remaining_pct <= 25
            elif not model:
                reasons[name] = "no baseline for this phase"
            elif name == "power":
                alarm = x.voltage_v * x.current_a > model["upper"]
            elif name == "sag":
                error = residual(model, x.current_a, x.voltage_v)
                if error is not None:
                    alarm = error < -model["residual_limit"]
            elif name == "vibration" and numeric(rms):
                alarm = rms > model["upper"]
            elif name == "propulsion" and complete(x, self.profile.get("motor_count")):
                errors = [
                    residual(m, x.command, x.rpm[i])
                    for i, m in enumerate(model["motors"])
                ]
                if all(e is not None for e in errors):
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
            "coverage": f"{active}/{len(RULES)}",
            "rules": states,
            "unknown_reasons": reasons,
        }

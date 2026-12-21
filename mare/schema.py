"""SI units unless explicitly indicated. No missing observation is a zero."""

from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from math import isfinite

PHASES = (
    "UNKNOWN",
    "GROUND",
    "TAKEOFF",
    "FLIGHT",
    "HOVER",
    "CLIMB",
    "DESCENT",
    "LANDING",
)
MAX_PAIR_SKEW = 0.25  # seconds, including across cached log observations
CHANNELS = (
    "voltage_v",
    "current_a",
    "remaining_pct",
    "command",
    "rpm",
    "vibration_m_s2",
    "gyro_vibration_rad_s",
    "coning_rad2",
    "actuator_commands",
)


def numeric(x):
    return type(x) in (int, float) and isfinite(x)


@dataclass(frozen=True)
class Telemetry:
    time_s: float
    phase: str = "UNKNOWN"
    voltage_v: float | None = None
    current_a: float | None = None
    remaining_pct: float | None = None
    command: float | None = None
    rpm: tuple[float | None, ...] | None = None
    vibration_m_s2: float | None = None

    gyro_vibration_rad_s: float | None = None
    coning_rad2: float | None = None
    # Only an adapter with a verified motor order may supply these demands.
    actuator_commands: tuple[float, ...] | None = None
    voltage_source: str = "row"
    current_source: str = "row"
    voltage_time_s: float | None = None
    current_time_s: float | None = None
    rpm_time_s: float | None = None
    command_time_s: float | None = None
    vibration_time_s: float | None = None

    @property
    def power_w(self):
        if (
            self.voltage_v is None
            or self.current_a is None
            or self.voltage_source != self.current_source
        ):
            return None
        vt = self.time_s if self.voltage_time_s is None else self.voltage_time_s
        ct = self.time_s if self.current_time_s is None else self.current_time_s
        if abs(vt - ct) > MAX_PAIR_SKEW:
            return None
        result = self.voltage_v * self.current_a
        return result if numeric(result) else None

    def __post_init__(self):
        if not numeric(self.time_s) or self.time_s < 0 or self.phase not in PHASES:
            raise ValueError("invalid time or phase")
        if not all(
            isinstance(source, str) and source.strip()
            for source in (self.voltage_source, self.current_source)
        ):
            raise ValueError("missing battery provenance")
        for stamp in (
            self.voltage_time_s,
            self.current_time_s,
            self.rpm_time_s,
            self.command_time_s,
            self.vibration_time_s,
        ):
            if stamp is not None and (
                not numeric(stamp) or not 0 <= stamp <= self.time_s
            ):
                raise ValueError("invalid source time")
        for key in CHANNELS:
            x = getattr(self, key)
            if x is None:
                continue
            if key == "actuator_commands":
                if (
                    not isinstance(x, tuple)
                    or not 1 <= len(x) <= 32
                    or not all(numeric(v) and 0 <= v <= 1 for v in x)
                ):
                    raise ValueError("invalid actuator demand")
            elif key == "rpm":
                if (
                    not isinstance(x, tuple)
                    or not 1 <= len(x) <= 32
                    or not any(r is not None for r in x)
                    or any(r is not None and (not numeric(r) or r < 0) for r in x)
                ):
                    raise ValueError("invalid RPM array")
            elif (
                not numeric(x)
                or x < 0
                or (key == "voltage_v" and x == 0)
                or (key == "command" and x > 1)
                or (key == "remaining_pct" and x > 100)
            ):
                raise ValueError(f"invalid {key}")

    def channels(self):
        return {k for k in CHANNELS if getattr(self, k) is not None}

    def json(self):
        return asdict(self)


class TelemetryAdapter(ABC):
    """A one-shot source. discover() precedes samples()."""

    name: str

    @abstractmethod
    def discover(self, timeout: float) -> dict:
        """Return observed hardware metadata and available channels."""

    @abstractmethod
    def samples(self) -> Iterator[Telemetry]:
        """Yield time-ordered, validated snapshots."""

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def px4_vibration(m):
    # PX4 VehicleImuStatus fields are not orthogonal axes.
    return {
        k: v if numeric(v) and v >= 0 else None
        for k, v in (
            ("coning_rad2", m.vibration_x),
            ("gyro_vibration_rad_s", m.vibration_y),
            ("vibration_m_s2", m.vibration_z),
        )
    }


class Cache:
    """Short-lived asynchronous signals, never forward-filled indefinitely."""

    def __init__(self):
        self.values = {}
        self.batteries = {}

    def battery(self, t, m, mv):
        """Each fresh pack-0 field has priority over its independent SYS fallback."""
        if t < self.batteries.get(m.get_type(), (-1, {}))[0]:
            return
        self.batteries[m.get_type()] = (
            t,
            {
                "voltage_v": mv / 1000 if mv and mv != 65535 else None,
                "current_a": m.current_battery / 100
                if m.current_battery >= 0
                else None,
                "remaining_pct": m.battery_remaining
                if 0 <= m.battery_remaining <= 100
                else None,
            },
        )

    def put(self, t, **changes):
        for k, v in changes.items():
            if k not in self.values or self.values[k][0] <= t:
                self.values[k] = (t, v)

    def snapshot(self, t):
        data = {
            k: v
            for k, (s, v) in self.values.items()
            if 0 <= t - s <= (3 if k == "phase" else 1.5) and v is not None
        }
        for key, stamp in (
            ("voltage_v", "voltage_time_s"),
            ("current_a", "current_time_s"),
            ("vibration_m_s2", "vibration_time_s"),
            ("command", "command_time_s"),
            ("actuator_commands", "command_time_s"),
        ):
            if key in data:
                data[stamp] = self.values[key][0]
        for src in ("SYS_STATUS", "BATTERY_STATUS"):
            when, fields = self.batteries.get(src, (-10, {}))
            if 0 <= t - when <= 1.5:
                for k, v in fields.items():
                    if v is None:
                        continue
                    data[k] = v
                    if k in ("voltage_v", "current_a"):
                        field = k.split("_")[0]
                        data[field + "_time_s"] = when
                        data[field + "_source"] = src + (
                            ":0" if src == "BATTERY_STATUS" else ":aggregate"
                        )
        motors = {int(k[1:]): data.pop(k) for k in list(data) if k.startswith("#")}
        if motors:
            data["rpm_time_s"] = min(self.values[f"#{i}"][0] for i in motors)
            data["rpm"] = tuple(motors.get(i) for i in range(max(motors) + 1))
        return Telemetry(t, **data)

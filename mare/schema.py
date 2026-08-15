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
CHANNELS = (
    "voltage_v",
    "current_a",
    "remaining_pct",
    "command",
    "rpm",
    "vibration_m_s2",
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

    def __post_init__(self):
        if not numeric(self.time_s) or self.time_s < 0 or self.phase not in PHASES:
            raise ValueError("invalid time or phase")
        for key in CHANNELS:
            x = getattr(self, key)
            if x is None:
                continue
            if key == "rpm":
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


class Cache:
    """Short-lived asynchronous signals, never forward-filled indefinitely."""

    def __init__(self):
        self.values = {}
        self.batteries = {}

    def battery(self, t, m, mv):
        """Each fresh pack-0 field has priority over its independent SYS fallback."""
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
            self.values[k] = (t, v)

    def snapshot(self, t):
        data = {
            k: v
            for k, (s, v) in self.values.items()
            if 0 <= t - s <= (3 if k == "phase" else 1.5) and v is not None
        }
        for src in ("SYS_STATUS", "BATTERY_STATUS"):
            when, fields = self.batteries.get(src, (-10, {}))
            if 0 <= t - when <= 1.5:
                data.update({k: v for k, v in fields.items() if v is not None})
        motors = {int(k[1:]): data.pop(k) for k in list(data) if k.startswith("#")}
        if motors:
            data["rpm"] = tuple(motors.get(i) for i in range(max(motors) + 1))
        return Telemetry(t, **data)

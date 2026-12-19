"""Keep observed capabilities separate from editable configuration."""

from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

import yaml

from .schema import CHANNELS

FIELDS = (
    "source_format",
    "autopilot",
    "firmware",
    "vehicle_type",
    "frame",
    "frame_class",
    "frame_type",
    "motor_count",
    "battery_cells",
    "battery_monitor",
    "chemistry",
    "system_id",
    "uid",
    "channels",
    "messages",
)


def save(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        f.write(text)
    Path(f.name).replace(path)


def read(path):
    path = Path(path)
    if not path.exists():
        return {}
    content = yaml.safe_load(path.read_text()) or {}
    if not isinstance(content, dict):
        raise TypeError(f"invalid YAML mapping in {path}")
    return content


@dataclass
class VehicleProfile:
    values: dict
    observed: set

    @classmethod
    def merge(cls, discovered, previous=None):
        previous = previous or {}
        entries = {}
        for k in FIELDS:
            val = discovered.get(k)
            origin = "DETECTED" if val is not None else "DEFAULT_UNVERIFIED"
            old = previous.get(k, {})
            if not isinstance(old, dict):
                raise TypeError(f"{k} needs value and origin")
            if old.get("origin") == "USER_SET":
                val, origin = old["value"], "USER_SET"
            if (
                k in ("motor_count", "battery_cells")
                and val is not None
                and (type(val) != int or not 1 <= val <= 32)
            ):
                raise ValueError(f"invalid {k}")
            if k in ("channels", "messages") and (
                not isinstance(val, list) or not all(isinstance(s, str) for s in val)
            ):
                raise ValueError(f"invalid {k}")
            entries[k] = {"value": val, "origin": origin}
        return cls(entries, set(discovered["channels"]) & set(CHANNELS))

    def get(self, k):
        return self.values[k]["value"]

    @property
    def enabled(self):
        return self.observed & set(self.get("channels"))

    def dump(self):
        return yaml.safe_dump(self.values, sort_keys=False)

    def identity(self):
        return {k: self.get(k) for k in FIELDS if k not in ("channels", "messages")}

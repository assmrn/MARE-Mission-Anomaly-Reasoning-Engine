"""One record per observed arming cycle. No demo data or simulated completions."""

import json
import math
import os
from datetime import UTC, datetime
from uuid import uuid4

MAX_RECORDS = 500


def distance(a, b):
    lat1, lat2 = map(math.radians, (a["lat"], b["lat"]))
    dl = math.radians(b["lon"] - a["lon"])
    z = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(dl / 2) ** 2
    )
    return 12742000 * math.asin(math.sqrt(min(1, z)))


class Archive:
    def __init__(self, state, log):
        self.file = state / "archive.json"
        self.log = log
        self.defer = None
        self.active = None
        self.armed = False
        self.previous = None
        self.airborne = False
        self.records = []
        self.writable = True
        try:
            if self.file.exists():
                if self.file.stat().st_size > 8_000_000:
                    raise ValueError("Oversize archive")
                self.records = json.loads(self.file.read_text(encoding="utf8"))
                if not isinstance(self.records, list) or not all(
                    isinstance(r, dict) for r in self.records
                ):
                    raise ValueError
                del self.records[MAX_RECORDS:]
        except (OSError, ValueError, RecursionError):
            self.records = []
            self.writable = False
            log("Archive unreadable. Existing file preserved.", 3)

    def elapsed(self, now):
        return max(0, int(now - self.started)) if self.active else None

    def observe(self, vehicle, now):
        armed = vehicle["armed"]
        phase = vehicle["telemetry"]["phase"]
        if armed and not self.armed:
            self.started = now
            self.airborne = False
            self.previous = None
            self.active = {
                "id": uuid4().hex,
                "name": os.getenv("MARE_MISSION_NAME")
                or f"PX4 system {vehicle['system_id']} · flight {len(self.records) + 1}",
                "date": datetime.now(UTC).isoformat(),
                "operator": os.getenv("MARE_OPERATOR")
                or os.getenv("USERNAME")
                or os.getenv("USER")
                or "Local operator",
                "distance_m": 0.0,
                "anomalies": 0,
            }
            self.log("Recording " + self.active["name"])
        self.armed = armed
        if not self.active:
            return
        if phase in ("FLIGHT", "HOVER", "LANDING"):
            self.airborne = True
        p = vehicle["position"]
        if not p or (vehicle.get("fix") or 0) < 3:
            self.previous = None
        elif self.airborne:
            if self.previous:
                old, t = self.previous
                d = distance(old, p)
                if d < 0.5 and now - t < 2:
                    return self.check_end(phase, now)
                if 0 < now - t <= 3 and d < max(3, (now - t) * 80):
                    self.active["distance_m"] += d
            self.previous = (p, now)
        self.check_end(phase, now)

    def check_end(self, phase, now):
        if self.airborne and phase == "GROUND":
            self.finish("Landed", now)
        elif not self.armed:
            self.finish("Disarmed", now)

    def finish(self, outcome, now):
        if not self.active:
            return
        row = {
            **self.active,
            "duration_s": self.elapsed(now),
            "distance_m": round(self.active["distance_m"], 1),
            "outcome": outcome,
        }
        self.active = None
        self.records.insert(0, row)
        del self.records[MAX_RECORDS:]
        self.log(f"Flight ended · {outcome}")
        if not self.writable:
            self.log("Flight kept in memory only. Check archive.json.", 3)
            return
        # Completed records are immutable. The live runtime serializes
        # snapshots on a single writer, outside its MAVLink condition.
        records = tuple(self.records)
        if self.defer:
            self.defer(records)
            return
        try:
            self.persist(records)
        except (OSError, ValueError):
            self.log("Failed to persist flight archive. Check storage.", 3)

    def persist(self, records):
        self.file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        try:
            with tmp.open("w", encoding="utf8") as stream:
                json.dump(records[:MAX_RECORDS], stream, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, self.file)
        finally:
            tmp.unlink(missing_ok=True)

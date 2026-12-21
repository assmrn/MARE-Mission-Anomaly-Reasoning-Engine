"""Replay the first battery, first IMU and primary controller. No fabricated channels."""

import csv
from heapq import merge
from math import hypot
from pathlib import Path

from mare.schema import CHANNELS, Cache, Telemetry, TelemetryAdapter, numeric


def valid(v, lo=0, hi=float("inf")):
    if v is None:
        return None
    v = float(v)
    return v if numeric(v) and lo <= v <= hi else None


def csv_rows(path, info):
    with path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            for field in (
                "motor_count",
                "battery_cells",
                "chemistry",
                "vehicle_type",
                "autopilot",
                "uid",
                "frame",
            ):
                if row.get(field):
                    val = (
                        int(row[field])
                        if field in ("motor_count", "battery_cells")
                        else row[field]
                    )
                    if info.setdefault(field, val) != val:
                        raise ValueError(f"vehicle changed in CSV: {field}")
            data = {
                k: float(row[k])
                for k in CHANNELS
                if k not in ("rpm", "actuator_commands") and row.get(k)
            }
            if row.get("actuator_commands"):
                data["actuator_commands"] = tuple(
                    map(float, row["actuator_commands"].split("|"))
                )
            if row.get("rpm"):
                data["rpm"] = tuple(
                    float(n) if n else None for n in row["rpm"].split("|")
                )
            yield Telemetry(float(row["time_s"]), row.get("phase") or "UNKNOWN", **data)


def ulog_rows(path, info):
    from pyulog import ULog

    topics = [
        "battery_status",
        "vehicle_thrust_setpoint",
        "vehicle_land_detected",
        "vehicle_imu_status",
        "esc_status",
    ]
    log = ULog(str(path), message_name_filter_list=topics)
    info["autopilot"] = "px4"
    for key, name in [
        ("BAT1_N_CELLS", "battery_cells"),
        ("CA_ROTOR_COUNT", "motor_count"),
        ("SYS_AUTOSTART", "frame"),
    ]:
        v = log.initial_parameters.get(key)
        if v and v > 0:
            info[name] = int(v)

    def events(ds):
        for i, ts in enumerate(ds.data["timestamp"]):
            yield int(ts), ds.name, {k: a[i].item() for k, a in ds.data.items()}

    streams = [events(d) for d in log.data_list if d.multi_id == 0 and d.name in topics]
    for us, name, r in merge(*streams, key=lambda row: row[0]):
        data = {}
        if name == "battery_status":
            if r.get("connected", True):
                soc = valid(r.get("remaining"), 0, 1)
                data = {
                    "voltage_v": valid(r.get("voltage_v"), 0.001),
                    "current_a": valid(r.get("current_a")),
                    "remaining_pct": None if soc is None else soc * 100,
                }
                if r.get("cell_count", 0) > 0:
                    info["battery_cells"] = int(r["cell_count"])
            else:
                data = {"voltage_v": None, "current_a": None, "remaining_pct": None}
        elif name == "vehicle_thrust_setpoint" and "xyz[2]" in r:
            data["command"] = valid(-r["xyz[2]"], 0, 1)
        elif name == "vehicle_land_detected" and "landed" in r:
            data["phase"] = "GROUND" if r["landed"] else "FLIGHT"
        elif name == "vehicle_imu_status":
            data["vibration_m_s2"] = valid(r.get("accel_vibration_metric"))
            data["gyro_vibration_rad_s"] = valid(r.get("gyro_vibration_metric"))
            data["coning_rad2"] = valid(r.get("delta_angle_coning_metric"))
        elif name == "esc_status":
            for i in range(min(int(r.get("esc_count", 0)), 12)):
                data[f"#{i}"] = (
                    valid(r.get(f"esc[{i}].esc_rpm"))
                    if r.get("esc_online_flags", -1) & (1 << i)
                    else None
                )
        if data:
            yield us, name, data


def dataflash_rows(path, info):
    from pymavlink.DFReader import DFReader_binary

    info["autopilot"] = "ardupilot"
    phase = "UNKNOWN"
    with DFReader_binary(str(path)) as log:
        while (m := log.recv_msg()) is not None:
            name = m.get_type()
            if name not in {"BAT", "CTUN", "VIBE", "ESC", "EV", "PARM"}:
                continue
            r = m.to_dict()
            if name == "PARM":
                key = {
                    "FRAME_CLASS": "frame_class",
                    "FRAME_TYPE": "frame_type",
                    "BATT_CELLS": "battery_cells",
                }.get(r.get("Name"))
                if (
                    key
                    and r["Value"] >= 0
                    and (key != "battery_cells" or r["Value"] > 0)
                ):
                    info[key] = int(r["Value"])
                continue
            if "TimeUS" not in r:
                continue
            data = {}
            if name == "BAT" and r.get("Inst", 0) == 0:
                data = {
                    "voltage_v": valid(r.get("Volt"), 0.001),
                    "current_a": valid(r.get("Curr")),
                    "remaining_pct": valid(r.get("RemPct"), 0, 100),
                }
            elif name == "ESC" and 0 <= r.get("Instance", -1) < 32:
                data[f"#{int(r['Instance'])}"] = valid(r.get("RPM"))
            elif name == "CTUN":
                data["command"] = valid(r.get("ThO"), 0, 1)
                if valid(r.get("Alt"), 1) is not None:
                    phase = "FLIGHT"
                elif r.get("Alt") is not None:
                    phase = "UNKNOWN"
            elif name == "EV" and r.get("Id") in (11, 18):
                phase = "GROUND"
            elif (
                name == "VIBE"
                and r.get("IMU", 0) == 0
                and all(k in r for k in ("VibeX", "VibeY", "VibeZ"))
            ):
                data["vibration_m_s2"] = valid(
                    hypot(r["VibeX"], r["VibeY"], r["VibeZ"])
                )
            if data:
                yield int(r["TimeUS"]), name, dict(data, phase=phase)


def snapshots(events, seen):
    cache = Cache()
    last = current = None
    for us, name, data in events:
        t = us / 1e6
        seen.add(name)
        if last is not None and t < last - 0.5:
            raise ValueError("log clock reset, split the recording")
        if last is not None and t - last >= 0.199:
            yield cache.snapshot(current)
            last = t
        elif last is None:
            last = t
        cache.put(t, **data)
        # Use the last timestamp of the bucket for the snapshot.
        current = max(t, current if current is not None else t)
    if last is not None:
        yield cache.snapshot(current)


class ReplayAdapter(TelemetryAdapter):
    name = "replay"

    def __init__(self, url):
        self.path = Path(url.removeprefix("file://"))

    def discover(self, timeout):
        info = {}
        seen = set()
        ext = self.path.suffix.lower()
        if ext == ".csv":
            source = csv_rows(self.path, info)
            seen.add("CSV")
        elif ext in (".ulg", ".ulog", ".bin"):
            reader = dataflash_rows if ext == ".bin" else ulog_rows
            source = snapshots(reader(self.path, info), seen)
        else:
            raise ValueError("expected CSV, ULog (.ulg/.ulog) or DataFlash (.bin)")
        self.rows = list(source)
        if not self.rows or any(
            b.time_s < a.time_s for a, b in zip(self.rows, self.rows[1:])
        ):
            raise ValueError("empty, unsupported or out-of-order log")
        channels = {key for x in self.rows for key in x.channels()}
        if not channels:
            raise ValueError("no supported observations in log")
        return dict(info, channels=sorted(channels), messages=sorted(seen))

    def samples(self):
        yield from self.rows

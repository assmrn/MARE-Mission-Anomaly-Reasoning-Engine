"""Validate inbound PX4 SITL frames before dispatching them to a session."""

import math
import os
import struct
import time
from types import SimpleNamespace

os.environ.pop("MAV_IGNORE_CRC", None)
try:
    import mare_common as mav
except ImportError:  # development outside the standalone zip
    from pymavlink.dialects.v20 import common as mav
from mare.diagnosis import Monitor
from mare.schema import CHANNELS, Cache

# Some pymavlink releases predate common.xml #291. Register only the
# receive layout so the normal MAVLink 2 parser still checks the frame CRC.
if 291 not in mav.mavlink_map:

    class EscStatus(mav.MAVLink_message):
        id = 291
        msgname = "ESC_STATUS"
        unpacker = struct.Struct("<Q4i4f4fB")
        orders = [4, 0, 1, 2, 3]
        lengths = [1, 4, 4, 4, 1]
        crc_extra = 10

        def __init__(self, index, time_usec, rpm, voltage, current):
            super().__init__(291, "ESC_STATUS")
            self.index = index
            self.rpm = rpm

    mav.mavlink_map[291] = EscStatus

HEARTBEAT_TTL = 3.0
FIELD_TTL = 2.5
MAIN = {
    1: "Manual",
    2: "Altitude",
    3: "Position",
    4: "Auto",
    5: "Acro",
    6: "Offboard",
    7: "Stabilized",
    8: "Rattitude",
    10: "Termination",
    11: "Altitude cruise",
}
AUTO = {
    1: "Ready",
    2: "Takeoff",
    3: "Hold",
    4: "Mission",
    5: "RTL",
    6: "Land",
    8: "Follow target",
    9: "Precision land",
    10: "VTOL takeoff",
}


def flight_mode(hb):
    if not hb.base_mode & mav.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED:
        return None
    main, sub = (hb.custom_mode >> 16) & 255, hb.custom_mode >> 24
    return AUTO.get(sub, "Auto") if main == 4 else MAIN.get(main)


def messages(data, unknown=None):
    # One datagram cannot leave partial parser state for another sender.
    reader = mav.MAVLink(None)
    reader.robust_parsing = True
    try:
        for msg in reader.parse_buffer(data) or ():
            if msg.get_type().startswith("UNKNOWN_"):
                # Dialect extensions have sequence numbers too. The payload
                # cannot be CRC-verified, so never route it to the vehicle.
                raw = msg.get_msgbuf()
                if (
                    unknown
                    and len(raw) >= 12
                    and raw[0] == 253
                    and raw[2] == 0
                    and len(raw) == raw[1] + 12
                ):
                    unknown(raw[4], raw[5], raw[6])
                elif (
                    unknown
                    and len(raw) >= 8
                    and raw[0] == 254
                    and len(raw) == raw[1] + 8
                ):
                    unknown(raw[2], raw[3], raw[4])
                continue
            if msg.get_type() in ("BAD_DATA", "UNKNOWN"):
                continue
            if msg.get_header().incompat_flags != 0:
                continue  # this SITL monitor only accepts unsigned, plain frames
            if 1 <= msg.get_srcSystem() <= 255:
                yield msg
    except (mav.MAVError, ValueError, IndexError, struct.error, OverflowError):
        return


class Receiver:
    def __init__(self, port=14540):
        self.port = port
        self.peer = None
        self.sid = None
        self.last_hb = None
        self.frames = {}
        self.cache = Cache()
        self.observe = lambda m, now: None
        self.hover = False
        self.companion = None
        self.on_extra = None
        self.monitor = Monitor(
            SimpleNamespace(enabled=set(CHANNELS), identity=lambda: {})
        )

    def expire(self, now):
        if self.peer and now - self.last_hb > HEARTBEAT_TTL:
            self.peer = None
            self.companion = None
            self.frames.clear()
            self.cache = Cache()
            self.monitor.window.values.clear()
            print("PX4 heartbeat lost. Waiting for the same vehicle.", flush=True)

    def ingest(self, data, addr, now=None):
        now = time.monotonic() if now is None else now
        self.expire(now)
        if self.peer and self.peer != addr:
            return

        def count_extension(seq, sid, comp):
            if self.peer == addr and self.on_extra and sid == self.sid and comp == 1:
                self.on_extra(seq, now)

        for m in messages(data, count_extension):
            name, sid = m.get_type(), m.get_srcSystem()
            if self.sid is not None and sid != self.sid:
                continue
            if m.get_srcComponent() != 1:
                if (
                    self.peer
                    and name == "HEARTBEAT"
                    and m.type == mav.MAV_TYPE_ONBOARD_CONTROLLER
                ):
                    self.companion = now
                continue
            if name == "HEARTBEAT":
                if m.autopilot != mav.MAV_AUTOPILOT_PX4 or m.type in (
                    mav.MAV_TYPE_GCS,
                    mav.MAV_TYPE_ONBOARD_CONTROLLER,
                ):
                    continue
                if self.peer is None:
                    print(
                        f"PX4 connected | system {sid} | UDP {self.port}",
                        flush=True,
                    )
                self.peer, self.sid, self.last_hb = addr, sid, now
            if self.peer is None:
                continue
            if name in (
                "HEARTBEAT",
                "GLOBAL_POSITION_INT",
                "GPS_RAW_INT",
                "EXTENDED_SYS_STATE",
            ):
                self.frames[name] = (now, m)
            if name == "BATTERY_STATUS" and m.id == 0:
                volts = [v for v in [*m.voltages, *m.voltages_ext] if 0 < v < 65535]
                self.cache.battery(now, m, sum(volts))
            elif name == "SYS_STATUS":
                self.cache.battery(now, m, m.voltage_battery)
            elif name == "VFR_HUD":
                self.cache.put(
                    now, command=m.throttle / 100 if m.throttle <= 100 else None
                )
            elif name == "VIBRATION":
                a = math.hypot(m.vibration_x, m.vibration_y, m.vibration_z)
                self.cache.put(
                    now,
                    phase=self.phase(now),
                    vibration_m_s2=a if math.isfinite(a) else None,
                )
                # Only the receive loop advances RMS, independent of HTTP polling.
                self.monitor.window.rms(self.cache.snapshot(now))

            elif name == "ESC_STATUS" and m.index % 4 == 0:
                for i, rpm in enumerate(m.rpm):
                    if m.index + i < 32:
                        self.cache.put(now, **{f"#{m.index + i}": abs(rpm)})
            self.observe(m, now)

    def phase(self, now):
        t, ext = self.frames.get("EXTENDED_SYS_STATE", (-10, None))
        phase = {1: "GROUND", 2: "FLIGHT", 3: "TAKEOFF", 4: "LANDING"}.get(
            ext.landed_state if ext and now - t <= FIELD_TTL else 0, "UNKNOWN"
        )
        t, pos = self.frames.get("GLOBAL_POSITION_INT", (-10, None))
        if (
            phase == "FLIGHT"
            and self.hover
            and pos
            and now - t <= FIELD_TTL
            and math.hypot(pos.vx, pos.vy, pos.vz) < 50
        ):
            return "HOVER"
        return phase

    def snapshot(self, now=None):
        now = time.monotonic() if now is None else now
        self.expire(now)
        result = dict(
            version=1,
            udp_port=self.port,
            vehicle=None,
            state="waiting" if self.sid is None else "lost",
        )
        if not self.peer:
            return result

        def recent(name):
            ts, msg = self.frames.get(name, (-10, None))
            return msg if now - ts <= FIELD_TTL else None

        hb = self.frames["HEARTBEAT"][1]
        gps = recent("GPS_RAW_INT")
        pos = recent("GLOBAL_POSITION_INT")
        armed = bool(hb.base_mode & mav.MAV_MODE_FLAG_SAFETY_ARMED)
        phase = self.phase(now)
        self.cache.put(now, phase=phase)
        x = self.cache.snapshot(now)
        position = None
        if (
            pos
            and -900000000 <= pos.lat <= 900000000
            and -1800000000 <= pos.lon <= 1800000000
        ):
            if pos.lat or pos.lon or (gps and gps.fix_type >= 3):
                position = dict(
                    lat=pos.lat / 1e7,
                    lon=pos.lon / 1e7,
                    relative_m=pos.relative_alt / 1000,
                    amsl_m=pos.alt / 1000,
                    speed_ms=math.hypot(pos.vx, pos.vy) / 100,
                    heading_deg=pos.hdg / 100 if pos.hdg < 36000 else None,
                )
        result.update(
            state="connected",
            vehicle=dict(
                system_id=self.sid,
                heartbeat_age_ms=int((now - self.last_hb) * 1000),
                armed=armed,
                flight_mode=flight_mode(hb),
                position=position,
                hdop=gps.eph / 100 if gps and gps.eph != 65535 else None,
                fix=gps.fix_type if gps and gps.fix_type <= 8 else None,
                satellites=gps.satellites_visible
                if gps and gps.satellites_visible != 255
                else None,
                telemetry=x.json(),
                assessment=self.monitor.assess(x, observe=False),
            ),
        )
        return result

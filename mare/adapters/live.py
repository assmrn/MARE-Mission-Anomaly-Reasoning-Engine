"""MAVLink 1/2 receive, MAVLink 2 discovery. No vehicle-control methods."""

import socket
import struct
from abc import abstractmethod
from collections import deque
from math import hypot
from time import monotonic
from urllib.parse import urlsplit

import serial
from pymavlink.dialects.v20 import ardupilotmega as mav

from mare.esc import register
from mare.schema import Cache, TelemetryAdapter, numeric, px4_vibration

register(mav)

# MAVLink message IDs supported by the installed dialect.
STREAMS = {
    "HEARTBEAT": 1,
    "SYS_STATUS": 2,
    "BATTERY_STATUS": 2,
    "EXTENDED_SYS_STATE": 2,
    "VFR_HUD": 5,
    "VIBRATION": 5,
    "ESC_TELEMETRY_1_TO_4": 5,
    "ESC_TELEMETRY_5_TO_8": 5,
    "ESC_TELEMETRY_9_TO_12": 5,
    "ESC_STATUS": 5,
}
PARAMS = {
    12: ("SYS_AUTOSTART", "CA_AIRFRAME", "CA_ROTOR_COUNT", "BAT1_N_CELLS"),
    3: (
        "FRAME_CLASS",
        "FRAME_TYPE",
        "BATT_MONITOR",
        *(f"SERVO{i}_FUNCTION" for i in range(1, 17)),
    ),
}
MOTORS = {2: 4, 13: 6, 14: 8, 15: 3}


def udp_bind_host(host):
    if host is None:
        return "127.0.0.1"
    if ":" in host:
        raise ValueError("UDP bind requires an IPv4 interface or hostname")
    try:
        address = socket.inet_aton(host)
    except OSError:
        # Resolve once and bind the numeric result. A name can also resolve
        # to an unspecified address, so apply the same check to both paths.
        address = socket.inet_aton(socket.gethostbyname(host))
    if address == bytes(4):
        raise ValueError(
            "UDP wildcard bind is disabled. Omit the host for loopback "
            "or specify an IPv4 interface."
        )
    return socket.inet_ntoa(address)


class Wire:
    def __init__(self, url, timeout):
        u = urlsplit(url)
        self.kind = u.scheme
        self.peer = None
        self.queue = deque()
        self.mav = mav.MAVLink(self, srcSystem=254, srcComponent=191)
        self.mav.robust_parsing = True
        if u.query or u.fragment or u.username or u.password:
            raise ValueError("unexpected URL options")
        if self.kind == "serial":
            device, baud = u.path.rsplit(":", 1)
            if u.netloc or not device or int(baud) <= 0:
                raise ValueError("expected serial:///device:baud")
            self.io = serial.Serial(
                device, int(baud), timeout=timeout, write_timeout=timeout
            )
        elif self.kind == "udp" and u.port and not u.path:
            host = udp_bind_host(u.hostname)
            # Keep the socket port explicitly numeric. The split URL itself
            # can contain a wildcard string, which cannot be a port.
            port = int(u.port)
            self.io = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                self.io.bind((host, port))
            except OSError:
                self.io.close()
                raise
        elif self.kind == "tcp" and u.hostname and u.port and not u.path:
            self.io = socket.create_connection((u.hostname, u.port), timeout)
        else:
            raise ValueError(
                "expected udp://:port, tcp://host:port or serial:///device:baud"
            )

    def write(self, data):
        if self.kind == "udp":
            self.io.sendto(data, self.peer)
        elif self.kind == "tcp":
            self.io.sendall(data)
        else:
            self.io.write(data)
        return len(data)

    def recv(self, timeout):
        end = monotonic() + timeout
        while not self.queue:
            left = end - monotonic()
            if left <= 0:
                return None
            if self.kind == "serial":
                self.io.timeout = left
                data = self.io.read(max(1, self.io.in_waiting))
                if not data:
                    return None
            else:
                self.io.settimeout(left)
                try:
                    if self.kind == "udp":
                        data, addr = self.io.recvfrom(65535)
                        if self.peer and self.peer != addr:
                            continue
                        self.last_addr = addr
                    else:
                        data = self.io.recv(8192)
                        if not data:
                            raise ConnectionError("TCP peer closed")
                except TimeoutError:
                    return None
            self.queue.extend(self.mav.parse_buffer(data) or [])
        return self.queue.popleft()

    def close(self):
        self.io.close()


def open_link(url, timeout):
    return Wire(url, timeout)


def heartbeat(link, timeout):
    end = monotonic() + timeout
    while (left := end - monotonic()) > 0:
        m = link.recv(left)
        if m is None:
            break
        if (
            m.get_type() == "HEARTBEAT"
            and m.autopilot in PARAMS
            and m.get_srcComponent() == 1
            and m.get_srcSystem() > 0
        ):
            if getattr(link, "kind", None) == "udp":
                link.peer = link.last_addr
            return m
    raise TimeoutError("no PX4/ArduPilot flight-controller HEARTBEAT (component 1)")


def param_int(m, bytewise):
    value = m.param_value
    if bytewise and m.param_type in range(1, 7):
        code = "BbHhIi"[m.param_type - 1]
        return struct.unpack_from("<" + code, struct.pack("<f", value))[0]
    return int(value) if numeric(value) and value == int(value) else None


def decode(cache, t, m, meta):
    kind = m.get_type()
    if kind == "BATTERY_STATUS" and m.id == 0:
        cells = [
            v
            for v in list(m.voltages) + list(getattr(m, "voltages_ext", []))
            if 0 < v < 65535
        ]
        if len(cells) > 1 and all(1000 < v < 5000 for v in cells):
            meta["battery_cells"] = len(cells)
        if m.type in mav.enums["MAV_BATTERY_TYPE"] and m.type:
            meta["chemistry"] = mav.enums["MAV_BATTERY_TYPE"][m.type].name.removeprefix(
                "MAV_BATTERY_TYPE_"
            )
        cache.battery(t, m, sum(cells))
    elif kind == "SYS_STATUS":
        cache.battery(t, m, m.voltage_battery)
    elif kind == "VIBRATION":
        if meta.get("autopilot") == "px4":
            cache.put(t, **px4_vibration(m))
            return
        mag = hypot(m.vibration_x, m.vibration_y, m.vibration_z)
        cache.put(t, vibration_m_s2=mag if numeric(mag) else None)
    elif kind == "VFR_HUD":
        cache.put(t, command=m.throttle / 100 if 0 <= m.throttle <= 100 else None)
    elif kind == "EXTENDED_SYS_STATE":
        cache.put(
            t,
            phase={1: "GROUND", 2: "FLIGHT", 3: "TAKEOFF", 4: "LANDING"}.get(
                m.landed_state, "UNKNOWN"
            ),
        )
    elif kind.startswith("ESC_TELEMETRY_") or kind == "ESC_STATUS":
        offset = m.index if kind == "ESC_STATUS" else int(kind.split("_")[2]) - 1
        for i, r in enumerate(m.rpm):
            if offset + i < 32:
                if kind == "ESC_STATUS":
                    cache.put(t, **{f"#{offset + i}": abs(r)})
                    continue
                valid = (
                    numeric(r)
                    and r >= 0
                    and r != 65535
                    and (kind == "ESC_STATUS" or m.count[i] > 0)
                )
                cache.put(t, **{f"#{offset + i}": r if valid else None})


class Live(TelemetryAdapter):
    def __init__(self, url, link=None, hb=None):
        self.url, self.link, self.hb = url, link, hb
        self.cache = Cache()
        self.meta = {}
        self.params = {}
        self.capabilities = 0
        self.start = monotonic()
        self.last_heartbeat = self.start

    @property
    @abstractmethod
    def family(self): ...

    def request(self):
        tx = self.link.mav
        target = (self.hb.get_srcSystem(), self.hb.get_srcComponent())
        tx.command_long_send(
            *target,
            mav.MAV_CMD_REQUEST_MESSAGE,
            0,
            mav.MAVLINK_MSG_ID_AUTOPILOT_VERSION,
            0,
            0,
            0,
            0,
            0,
            0,
        )
        for p in PARAMS[self.family]:
            tx.param_request_read_send(*target, p.encode(), -1)
        for name, hz in STREAMS.items():
            mid = getattr(mav, "MAVLINK_MSG_ID_" + name, None)
            if mid is not None:
                tx.command_long_send(
                    *target,
                    mav.MAV_CMD_SET_MESSAGE_INTERVAL,
                    0,
                    mid,
                    1_000_000 // hz,
                    0,
                    0,
                    0,
                    0,
                    0,
                )

    def accept(self, m):
        return (
            m.get_type() != "BAD_DATA"
            and m.get_srcSystem() == self.hb.get_srcSystem()
            and m.get_srcComponent() == self.hb.get_srcComponent()
        )

    def update(self, m, t):
        name = m.get_type()
        if name == "HEARTBEAT":
            self.last_heartbeat = monotonic()
            if not m.base_mode & 128:
                self.cache.put(t, phase="GROUND")
            elif "EXTENDED_SYS_STATE" not in self.seen:
                self.cache.put(t, phase="UNKNOWN")
        elif name == "AUTOPILOT_VERSION":
            self.capabilities = m.capabilities
            v = m.flight_sw_version
            if v:
                self.meta["firmware"] = (
                    f"{v >> 24}.{v >> 16 & 255}.{v >> 8 & 255}+type{v & 255}"
                )
            if m.uid:
                self.meta["uid"] = str(m.uid)
        elif name == "PARAM_VALUE":
            key = m.param_id.rstrip("\0")
            if key in PARAMS[self.family]:
                self.params[key] = m
        else:
            decode(self.cache, t, m, self.meta)

    def discover(self, timeout):
        if self.link is None:
            self.link = open_link(self.url, timeout)
        hb = self.hb = self.hb or heartbeat(self.link, timeout)
        if hb.autopilot != self.family:
            raise ValueError("wrong flight stack for selected adapter")
        self.seen = {"HEARTBEAT"}
        vehicle = mav.enums["MAV_TYPE"].get(hb.type)
        self.meta.update(
            autopilot=self.name,
            system_id=hb.get_srcSystem(),
            vehicle_type=vehicle.name if vehicle else None,
            motor_count=MOTORS.get(hb.type),
        )
        self.update(hb, monotonic() - self.start)
        self.request()
        end = monotonic() + timeout
        channels = set()
        while (left := end - monotonic()) > 0:
            m = self.link.recv(left)
            if m is None:
                break
            if not self.accept(m):
                continue
            self.seen.add(m.get_type())
            t = monotonic() - self.start
            self.update(m, t)
            channels.update(self.cache.snapshot(t).channels())
        bytewise = bool(self.capabilities & 16) or (
            self.family == 12 and not self.capabilities & 131072
        )
        p = {k: param_int(m, bytewise) for k, m in self.params.items()}
        for key, field in [
            ("CA_ROTOR_COUNT", "motor_count"),
            ("BAT1_N_CELLS", "battery_cells"),
        ]:
            if p.get(key) and 1 <= p[key] <= 32:
                self.meta[field] = p[key]
        if self.family == 12:
            self.meta.update(
                frame=p.get("SYS_AUTOSTART"), frame_class=p.get("CA_AIRFRAME")
            )
        else:
            self.meta.update(
                frame_class=p.get("FRAME_CLASS"),
                frame_type=p.get("FRAME_TYPE"),
                battery_monitor=p.get("BATT_MONITOR"),
            )
            # Require all outputs before inferring count from assigned motor functions.
            outputs = [p.get(f"SERVO{i}_FUNCTION") for i in range(1, 17)]
            if None not in outputs:
                motors = {v for v in outputs if 33 <= v <= 40 or 82 <= v <= 85}
                if motors:
                    self.meta["motor_count"] = len(motors)
            if p.get("FRAME_CLASS") is not None:
                self.meta["frame"] = (
                    f"class {p['FRAME_CLASS']} / type {p.get('FRAME_TYPE')}"
                )
        self.meta.update(channels=sorted(channels), messages=sorted(self.seen))
        return dict(self.meta)

    def samples(self):
        # Emit ticks during silence too. Expire the entire snapshot on lost heartbeat.
        while True:
            end = monotonic() + 0.2
            while (left := end - monotonic()) > 0:
                m = self.link.recv(left)
                if m is None:
                    break
                if self.accept(m):
                    self.update(m, monotonic() - self.start)
            if monotonic() - self.last_heartbeat > 3:
                self.cache = Cache()
            yield self.cache.snapshot(monotonic() - self.start)

    def close(self):
        if self.link:
            self.link.close()


class PX4LiveAdapter(Live):
    name = "px4"
    family = 12


class ArduPilotAdapter(Live):
    name = "ardupilot"
    family = 3

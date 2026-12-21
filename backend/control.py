"""One local SITL command boundary for the standalone and ASGI servers."""

import json
import math
import os
import secrets
import threading
from collections import deque
from concurrent.futures import Future
from datetime import UTC, datetime
from time import monotonic as clock

from .px4 import HEARTBEAT_TTL, Receiver, flight_mode, mav


def mount(app, router):
    from fastapi import Depends, Header, HTTPException

    token = os.getenv("MARE_CONTROL_TOKEN", "").strip()
    if os.getenv("MARE_ENABLE_CONTROL") != "1" or not token:
        return

    def authorize(authorization: str | None = Header(default=None)):
        if not secrets.compare_digest(
            (authorization or "").encode(), ("Bearer " + token).encode()
        ):
            raise HTTPException(status_code=401, detail="Bearer token required")

    app.include_router(router, dependencies=[Depends(authorize)])


GCS, COMPONENT = 245, 190
AUTOPILOT = mav.MAV_COMP_ID_AUTOPILOT1
MISSION = mav.MAV_MISSION_TYPE_MISSION
LEASE = 8
EMERGENCY = {"emergency-hold", "emergency-land", "emergency-rtl", "kill"}
MODES = {
    "hold": (mav.MAV_CMD_DO_SET_MODE, "Hold"),
    "land": (mav.MAV_CMD_NAV_LAND, "Land"),
    "rtl": (mav.MAV_CMD_NAV_RETURN_TO_LAUNCH, "RTL"),
}
PARAMS = (
    "MIS_TAKEOFF_ALT",
    "NAV_DLL_ACT",
    "NAV_RCL_ACT",
    "COM_LOW_BAT_ACT",
    "BAT_LOW_THR",
    "BAT_CRIT_THR",
    "BAT_EMERGEN_THR",
    "COM_DL_LOSS_T",
    "COM_DLL_EXCEPT",
    "COM_RCL_EXCEPT",
    "SYS_AUTOSTART",
    "BAT1_N_CELLS",
)
STREAMS = {
    62: 4,
    1: 2,
    147: 2,
    241: 5,
    291: 5,
    36: 5,
    245: 2,
    42: 2,
    33: 5,
    74: 5,
    24: 2,
}
NAN = math.nan


class Refusal(Exception):
    def __init__(self, text, status=409, ack=None):
        super().__init__(text)
        self.status = status
        self.ack = ack


def require(condition, message="Invalid command parameters", code=422):
    if not condition:
        raise Refusal(message, code)


def bounded(n, lo, hi):
    require(type(n) in (int, float) and lo <= n <= hi)
    return n


def label(group, value):
    item = mav.enums[group].get(value)
    return item.name if item else f"{group}_{value}"


def plan(points, pos):
    require(
        isinstance(points, list) and 2 <= len(points) <= 40 and pos,
        "Need a position and 2–40 mission points",
    )
    for i, p in enumerate(points):
        kind = (
            "origin" if not i else "destination" if i == len(points) - 1 else "waypoint"
        )
        require(
            isinstance(p, dict)
            and set(p) == {"lat", "lng", "alt", "kind"}
            and p["kind"] == kind
        )
        lat = bounded(p["lat"], -89.9, 89.9)
        lon = bounded(p["lng"], -180, 180)
        bounded(p["alt"], 2, 30)
        distance = 111320 * math.hypot(
            lat - pos["lat"], (lon - pos["lon"]) * math.cos(math.radians(pos["lat"]))
        )
        require(distance <= 500, "Each point must be within 500 m of the aircraft")
    return points


class Sender(mav.MAVLink):
    """Share one MAVLink sequence space across discovery, control and heartbeat."""

    def __init__(self, link):
        super().__init__(link, srcSystem=GCS, srcComponent=COMPONENT)
        self.guard = threading.RLock()

    def send(self, mavmsg, force_mavlink1=False):
        with self.guard:
            super().send(mavmsg, force_mavlink1=force_mavlink1)


class Router:
    """Single reader. Waiters release cv during ACKs. No background flight command queue."""

    def __init__(self, port, state, token=None):
        self.cv = threading.Condition()
        self.rx = Receiver(port)
        self.rx.observe = self.observe
        self.state = state
        self.token = token or None
        self.tx = Sender(self)
        self.wake_heartbeat = threading.Event()
        self.audit_slots = {}
        self.audit_guard = threading.Lock()
        self.audit_fault = None
        self.unlocking = False
        self.sock = None
        self.events = deque(maxlen=120)
        self.serial = 0
        self.lease = None
        self.until = 0
        self.session = None
        self.generation = 0
        self.active = None
        self.challenge = None
        self.uploaded = None
        self.operation = None
        self.pending = {}
        self.last_sequence = None
        self.frame_serial = 0
        self.fresh_hb = 0
        self.uncertain = set()
        self.parameter_times = {}
        self.replies = deque(maxlen=128)
        self.epoch = 0
        self.params = {}
        self.streams = {}
        self.last_mission = None
        self.mission_since = None
        self.mission_total = None
        self.hb_sent = -10
        self.hb_count = self.hb_max_gap = 0
        self.watchdog = None
        self.last_text = deque(maxlen=20)
        self.chunks = {}
        self.transfer = None
        self.partner = False
        self.expected_seq = 0
        self.transfer_size = 0

    def write(self, packet):
        peer = self.rx.peer
        require(peer, "PX4 disconnected", 503)
        return self.sock.sendto(packet, peer)

    def log(self, text, severity=6, source="MARE"):
        self.serial += 1
        self.events.append(
            {
                "id": self.serial,
                "at": datetime.now(UTC).isoformat(),
                "source": source,
                "text": text,
                "severity": severity,
            }
        )

    def audit(self, command, params, session, result, **fields):
        entry = dict(
            at=datetime.now(UTC).isoformat(),
            session=session,
            system=self.rx.sid,
            epoch=self.epoch,
            command=command,
            params=params,
            result=result,
            **fields,
        )
        # One outstanding write per lane. A delayed completion can only write
        # evidence, never dispatch a command. No executor queue or shutdown join.
        emergency = command in EMERGENCY
        pending = self.audit_slots.get(emergency)
        reason = (
            "No flight command dispatched."
            if result in ("REQUESTED", "UNLOCK", "WARNING_ACCEPTED", "REJECTED_LOCAL")
            else (
                "PX4 confirmation observed. Check vehicle before any retry."
                if result == "CONFIRMED"
                else "Dispatch uncertain. Check PX4."
            )
        )
        try:
            if pending and not pending.done():
                raise OSError("writer busy")
            future = Future()
            self.audit_slots[emergency] = future

            def store():
                try:
                    self.append_audit(entry)
                except (OSError, ValueError) as exc:
                    future.set_exception(exc)
                else:
                    future.set_result(None)
                finally:
                    with self.cv:
                        self.cv.notify_all()

            threading.Thread(target=store, daemon=True, name="mare-audit").start()
            if not self.cv.wait_for(future.done, 0.5 if emergency else 3):
                raise TimeoutError("storage deadline exceeded")
            future.result()
        except (RuntimeError, OSError, ValueError) as error:
            self.audit_fault = "Audit persistence uncertain. " + reason
            self.log(self.audit_fault, 2, "Audit")
            raise Refusal(self.audit_fault, 503, fields.get("ack")) from error
        details = fields.get("ack") or fields.get("detail") or ""
        self.log(
            f"{session} · {command} · {result} {details}".strip(),
            4 if result == "UNCONFIRMED" else 6,
            "Audit",
        )

    def append_audit(self, entry):
        self.state.mkdir(parents=True, exist_ok=True)
        raw = (json.dumps(entry, allow_nan=False) + "\n").encode()
        with (self.state / "commands.jsonl").open("ab", buffering=0) as out:
            with self.audit_guard:
                if out.write(raw) != len(raw):
                    raise OSError("partial audit write")
            os.fsync(out.fileno())

    def end_transfer(self):
        self.transfer = None
        self.partner = False
        self.replies.clear()

    def cancel(self):
        # PX4 checks the sender of every ACK against its current partner,
        # even in IDLE. A local refusal or unanswered COUNT owns no transfer.
        established = self.partner
        self.end_transfer()
        if established and self.rx.peer:
            try:
                self.tx.mission_ack_send(
                    self.rx.sid, AUTOPILOT, mav.MAV_MISSION_OPERATION_CANCELLED, MISSION
                )
            except OSError:
                self.log("Mission cancellation message failed", 3)
        self.generation += 1
        self.active = None
        self.cv.notify_all()

    def lock(self, reason):
        self.cancel()
        with self.tx.guard:
            self.lease = self.challenge = self.uploaded = None
            self.until = 0
        self.wake_heartbeat.set()
        self.watchdog = reason
        self.log(reason, 4)

    def observe(self, m, now):
        name = m.get_type()
        # Only accept forward sequence progress from the selected autopilot.
        # A MAVLink ACK carries no client transaction ID.
        seq = m.get_seq()
        forward = (
            self.last_sequence is None or 0 < (seq - self.last_sequence) % 256 < 128
        )
        if forward:
            self.last_sequence = seq
            self.frame_serial += 1
        if name == "HEARTBEAT":
            self.fresh_hb = self.rx.hb_serial if forward else 0
            if not self.operation:
                self.operation = self.rx.peer
                self.epoch += 1
                self.log(f"PX4 system {self.rx.sid} connected on UDP {self.rx.port}")
                self.cv.notify_all()
            if flight_mode(m) in ("Mission", "Offboard"):
                if self.mission_since is None:
                    self.mission_since = now
            else:
                self.mission_since = None
            if not m.base_mode & 128:
                self.uploaded = None
        elif name == "STATUSTEXT":
            key = m.id
            if key and m.chunk_seq:
                previous = self.chunks.pop(key, None)
                if not previous or previous[0] + 1 != m.chunk_seq:
                    return
                text = previous[1] + m.text
            else:
                text = m.text
            if key and len(m.text.encode()) == 50 and len(text) < 1000:
                if len(self.chunks) >= 16:
                    self.chunks.clear()
                self.chunks[key] = (m.chunk_seq, text)
                return
            self.log(text, m.severity, "PX4")
            self.last_text.append((now, text, m.severity))
        elif (
            name == "PARAM_VALUE"
            and m.param_id in PARAMS
            and math.isfinite(m.param_value)
        ):
            import struct

            value = m.param_value
            if 1 <= m.param_type <= 6:
                value = struct.unpack_from(
                    "<" + "BbHhIi"[m.param_type - 1], struct.pack("<f", value)
                )[0]
            self.params[m.param_id] = value
            self.parameter_times[m.param_id] = now
        elif name == "MISSION_CURRENT":
            self.last_mission = now
            self.mission_total = getattr(m, "total", 0)
        elif name == "COMMAND_ACK" or name in (
            "MISSION_REQUEST_INT",
            "MISSION_COUNT",
            "MISSION_ITEM_INT",
            "MISSION_ACK",
            "MISSION_REQUEST",
        ):
            if m.target_system not in (0, GCS) or m.target_component not in (
                0,
                COMPONENT,
            ):
                return
            if name == "COMMAND_ACK":
                pending = self.pending.get(m.command)
                if pending and forward:
                    generation, epoch, watermark, queue = pending
                    if (
                        epoch == self.epoch
                        and self.frame_serial > watermark
                        and (
                            generation is None
                            or (
                                generation == self.generation
                                and (m.target_system, m.target_component)
                                == (GCS, COMPONENT)
                            )
                        )
                    ):
                        queue.append(m.result)
            elif (
                self.transfer
                and m.target_system == GCS
                and m.target_component == COMPONENT
                and m.mission_type == MISSION
                and m.get_srcSystem() == self.rx.sid
                and m.get_srcComponent() == AUTOPILOT
            ):
                # The receiver has already checked the UDP peer and frame CRC.
                # Accept only responses to this direction and current step.
                if name == "MISSION_ACK":
                    if m.type == mav.MAV_MISSION_ACCEPTED and not (
                        self.transfer == "upload"
                        and self.expected_seq == self.transfer_size
                    ):
                        return
                    self.partner = False
                    self.replies.clear()
                elif self.transfer == "upload":
                    if (
                        name != "MISSION_REQUEST_INT"
                        or m.seq >= self.transfer_size
                        or m.seq not in (self.expected_seq, self.expected_seq - 1)
                    ):
                        return
                    self.partner = True
                elif self.expected_seq < 0:
                    if name != "MISSION_COUNT":
                        return
                    self.partner = bool(m.count)
                elif name != "MISSION_ITEM_INT" or m.seq != self.expected_seq:
                    return
                if not self.replies:
                    self.replies.append(m)
        self.cv.notify_all()

    def tick(self, now):
        for key, stamp in tuple(self.parameter_times.items()):
            if now - stamp > 25:
                self.params.pop(key, None)
                del self.parameter_times[key]
        self.rx.expire(now)
        if not self.rx.peer and self.operation:
            self.epoch += 1
            self.operation = self.last_mission = self.mission_since = (
                self.mission_total
            ) = None
            self.params.clear()
            self.parameter_times.clear()
            self.last_sequence = None
            self.uncertain.clear()
            self.streams.clear()
            self.last_text.clear()
            self.chunks.clear()
            gap = now - self.rx.last_hb
            self.lock(
                f"PX4 heartbeat lost ({gap:.2f} s gap). Check onboard failsafes. Control locked."
            )
        if self.lease and now >= self.until:
            self.lock(
                f"Operator timeout ({now - self.until + LEASE:.2f} s since renewal). GCS heartbeat stopped. PX4 may still be flying."
            )

    def heartbeat(self, now=None):
        # This path takes only the bounded datagram transmit lock, never cv.
        with self.tx.guard:
            now = clock() if now is None else now
            if not (
                self.lease
                and now < self.until
                and self.rx.peer
                and self.rx.peer == self.operation
                and self.rx.last_hb is not None
                and now - self.rx.last_hb <= HEARTBEAT_TTL
            ):
                return 0.2
            remaining = 1 - (now - self.hb_sent)
            if remaining > 0:
                return remaining
            self.tx.heartbeat_send(
                mav.MAV_TYPE_GCS, mav.MAV_AUTOPILOT_INVALID, 0, 0, mav.MAV_STATE_ACTIVE
            )
            if self.hb_count:
                self.hb_max_gap = max(self.hb_max_gap, now - self.hb_sent)
            self.hb_count += 1
            self.hb_sent = now
            return 1.0

    def status(self, now):
        warnings = []
        if self.audit_fault:
            warnings.append(self.audit_fault)
        if self.watchdog:
            warnings.append(self.watchdog)
        if self.rx.peer:
            if now - self.rx.last_hb > 2:
                warnings.append("Stale PX4 heartbeat")
            for key in ("COM_DLL_EXCEPT", "COM_RCL_EXCEPT"):
                mask = self.params.get(key, 0)
                if mask:
                    warnings.append(f"{key}={mask:g}. Verify PX4 mode exceptions.")
            if self.params.get("COM_DL_LOSS_T", 3) < 2:
                warnings.append(
                    f"GCS loss timeout COM_DL_LOSS_T={self.params['COM_DL_LOSS_T']:g} s."
                )
            for key in (
                "NAV_DLL_ACT",
                "NAV_RCL_ACT",
                "COM_LOW_BAT_ACT",
                "BAT_LOW_THR",
                "BAT_CRIT_THR",
                "BAT_EMERGEN_THR",
            ):
                if key in self.params and self.params[key] <= 0:
                    if key == "NAV_DLL_ACT" and self.params[key] == 0:
                        warnings.append(
                            "NAV_DLL_ACT disabled (0). No PX4 action on GCS link loss."
                        )
                    elif key == "COM_LOW_BAT_ACT" and self.params[key] == 0:
                        warnings.append("COM_LOW_BAT_ACT warn-only (0).")
                    else:
                        warnings.append(key + " disabled or warn-only")
            unknown = [k for k in PARAMS[1:-2] if k not in self.params]
            if unknown:
                warnings.append("Failsafe settings unverified: " + ", ".join(unknown))
            if (
                self.mission_since
                and now - max(self.last_mission or 0, self.mission_since) > 4
            ):
                warnings.append(
                    "Autonomy timeout: mission status stale. Verify PX4 mode."
                )
            if (
                self.mission_since
                and flight_mode(self.rx.frames["HEARTBEAT"][1]) == "Offboard"
                and now - max(self.rx.companion or 0, self.mission_since) > 3
            ):
                warnings.append(
                    "Offboard controller heartbeat unobserved or stale. Verify control link."
                )
        with self.tx.guard:
            gcs = {
                "count": self.hb_count,
                "age_ms": max(0, round(1000 * (now - self.hb_sent)))
                if self.hb_count
                else None,
                "max_gap_ms": round(1000 * self.hb_max_gap)
                if self.hb_count > 1
                else None,
            }
        if self.lease and (gcs["age_ms"] or 0) > 1500:
            warnings.append(
                "GCS heartbeat transmission delayed. Check PX4 independently."
            )
        return {
            "gcs_tx": gcs,
            "enabled": bool(self.token),
            "unlocked": bool(self.lease),
            "warnings": warnings,
            "params": dict(self.params),
            "streams": dict(self.streams),
            "active": self.active,
            "uploaded": self.uploaded,
            "events": list(self.events),
        }

    def check(self, gen):
        require(
            self.rx.peer
            and (
                gen is None
                or (gen == self.generation and self.lease and clock() < self.until)
            ),
            "Interrupted, expired or disconnected. Verify PX4 mode.",
            409,
        )

    def send_cmd(self, gen, cmd, args, timeout=4):
        self.check(gen)
        require(
            cmd not in self.pending or self.active in EMERGENCY,
            "Command awaiting previous ACK",
            409,
        )
        ambiguous = cmd in self.uncertain or cmd in self.pending
        require(
            not ambiguous or gen is None or self.active in EMERGENCY,
            "Prior ACK unresolved. Verify PX4 and reconnect before reusing command.",
            409,
        )
        queue = deque(maxlen=16)
        transaction = self.pending[cmd] = (gen, self.epoch, self.frame_serial, queue)
        watermark = self.rx.hb_serial
        terminal = False
        start = clock()
        try:
            self.tx.command_long_send(
                self.rx.sid, 1, cmd, 0, *(args + [0] * (7 - len(args)))
            )
            deadline = start + timeout
            while True:
                self.check(gen)
                if queue:
                    value = queue.popleft()
                    result = label("MAV_RESULT", value)
                    if value == mav.MAV_RESULT_IN_PROGRESS:
                        continue
                    terminal = True
                    if ambiguous and gen is not None:
                        raise Refusal(
                            "Override sent. Ambiguous ACK after preemption. Verify PX4 independently.",
                            409,
                            "AMBIGUOUS",
                        )
                    if value != mav.MAV_RESULT_ACCEPTED:
                        if gen is not None:
                            end = clock() + 0.45
                            while clock() < end and self.generation == gen:
                                self.cv.wait(max(0, end - clock()))
                        details = list(
                            dict.fromkeys(
                                t
                                for ts, t, s in self.last_text
                                if ts >= start - 6 and (s <= 4 or ts >= start)
                            )
                        )
                        context = (
                            " | ".join(details[-4:])
                            or "No recent PX4 STATUSTEXT. Check PX4 events."
                        )
                        raise Refusal(
                            f"{label('MAV_CMD', cmd)} ({cmd}) COMMAND_ACK {result}. Recent PX4: {context}",
                            409,
                            result,
                        )
                    return (start, watermark), result
                if clock() >= deadline:
                    raise Refusal(
                        f"{label('MAV_CMD', cmd)} ({cmd}) COMMAND_ACK timeout. Outcome unknown. Check PX4 before retrying.",
                        504,
                        "TIMEOUT",
                    )
                self.cv.wait(max(0, deadline - clock()))
        finally:
            if not terminal and gen is not None and transaction[1] == self.epoch:
                self.uncertain.add(cmd)
            if self.pending.get(cmd) is transaction:
                del self.pending[cmd]

    def confirm(self, gen, sent, ack, expected):
        start, watermark = sent
        while True:
            self.check(gen)
            _, hb = self.rx.frames["HEARTBEAT"]
            actual = (
                bool(hb.base_mode & 128) if type(expected) is bool else flight_mode(hb)
            )
            if self.fresh_hb > watermark and actual == expected:
                return {"ack": ack, "confirmed": actual}
            if clock() - start >= 7:
                raise Refusal(
                    f"COMMAND_ACK {ack}. No telemetry confirmation for {expected}. Observed {actual}.",
                    504,
                    ack,
                )
            self.cv.wait(0.15)

    @staticmethod
    def require_upload_hold(v):
        require(
            v
            and v["armed"]
            and v["flight_mode"] == "Hold"
            and v["telemetry"]["phase"] in ("FLIGHT", "HOVER")
            and v["position"],
            "Use airborne Hold with a fresh position before mission upload",
            409,
        )

    def upload(self, gen, points):
        self.check(gen)
        self.end_transfer()
        self.transfer = "upload"
        self.expected_seq = 0
        self.transfer_size = len(points)
        sid = self.rx.sid
        self.uploaded = None

        def count():
            self.require_upload_hold(self.rx.snapshot()["vehicle"])
            self.tx.mission_count_send(sid, AUTOPILOT, len(points), MISSION)

        def item(seq):
            self.require_upload_hold(self.rx.snapshot()["vehicle"])
            p = points[seq]
            self.tx.mission_item_int_send(
                sid,
                AUTOPILOT,
                seq,
                mav.MAV_FRAME_GLOBAL_RELATIVE_ALT_INT,
                mav.MAV_CMD_NAV_WAYPOINT,
                int(seq == 0),
                1,
                0,
                2,
                0,
                NAN,
                round(p["lat"] * 1e7),
                round(p["lng"] * 1e7),
                p["alt"],
                MISSION,
            )

        deadline = clock() + 25
        retries = 0
        count()
        while clock() < deadline:
            self.check(gen)
            if not self.replies and not self.cv.wait_for(
                lambda: self.replies or gen != self.generation, 1
            ):
                self.check(gen)
                retries += 1
                if retries > 3:
                    break
                # Only the initial COUNT may be retried proactively. PX4
                # re-requests missed items. Never push an unsolicited item.
                if not self.partner:
                    count()
                continue
            self.check(gen)
            if not self.replies:
                continue
            m = self.replies.popleft()
            if m.get_type() == "MISSION_ACK":
                result = label("MAV_MISSION_RESULT", m.type)
                self.end_transfer()
                if m.type or self.expected_seq != len(points):
                    raise Refusal(
                        "MISSION_ACK " + result + " or incomplete transfer", 409, result
                    )
                self.uploaded = points
                return {"ack": result, "confirmed": len(points)}
            retries = 0
            self.expected_seq = max(self.expected_seq, m.seq + 1)
            item(m.seq)
        raise Refusal("Mission handshake timeout. Verify PX4 plan.", 504, "TIMEOUT")

    def verify_plan(self, gen, points):
        """Don't start a same-length replacement plan from a different GCS."""
        self.end_transfer()
        self.transfer = "readback"
        sid = self.rx.sid
        end = clock() + 12
        for seq in range(-1, len(points)):
            self.check(gen)
            self.expected_seq = seq
            self.transfer = "read-count" if seq < 0 else "read-item"
            for _ in range(3):
                self.check(gen)
                if clock() >= end:
                    break
                if seq < 0:
                    self.tx.mission_request_list_send(sid, AUTOPILOT, MISSION)
                else:
                    self.tx.mission_request_int_send(sid, AUTOPILOT, seq, MISSION)
                self.cv.wait_for(
                    lambda: self.replies or gen != self.generation,
                    min(1, max(0, end - clock())),
                )
                self.check(gen)
                if self.replies:
                    break
            require(
                self.replies, "Mission readback timed out. Re-upload to verify.", 504
            )
            m = self.replies.popleft()
            if m.get_type() == "MISSION_ACK":
                self.uploaded = None
                self.end_transfer()
                result = label("MAV_MISSION_RESULT", m.type)
                raise Refusal("Mission readback refused: " + result, 409, result)
            if seq < 0:
                require(
                    m.get_type() == "MISSION_COUNT" and m.count == len(points),
                    "Mission count changed",
                    409,
                )
            else:
                p = points[seq]
                require(
                    m.get_type() == "MISSION_ITEM_INT"
                    and m.seq == seq
                    and m.command == mav.MAV_CMD_NAV_WAYPOINT
                    and m.frame in (3, 6)
                    and m.autocontinue
                    and abs(m.x - round(p["lat"] * 1e7)) <= 1
                    and abs(m.y - round(p["lng"] * 1e7)) <= 1
                    and abs(m.z - p["alt"]) < 0.01
                    and m.param1 == 0
                    and abs(m.param2 - 2) < 0.01
                    and m.param3 == 0
                    and math.isnan(m.param4),
                    f"Mission item {seq} changed. Re-upload before starting.",
                    409,
                )
        self.end_transfer()
        self.tx.mission_ack_send(sid, AUTOPILOT, mav.MAV_MISSION_ACCEPTED, MISSION)

    def ready_to_start(self, gen, points):
        self.check(gen)
        fresh = self.rx.snapshot()["vehicle"]
        require(
            fresh
            and fresh["armed"]
            and fresh["flight_mode"] == "Hold"
            and fresh["telemetry"]["phase"] in ("FLIGHT", "HOVER"),
            "Flight state changed. Check PX4 before starting.",
            409,
        )
        require(points == self.uploaded, "Upload this draft first", 409)
        plan(points, fresh["position"])

    def start_mission(self, gen, points):
        # PX4 custom AUTO.MISSION. Never retry on denial, timeout or ambiguity.
        self.ready_to_start(gen, points)
        self.verify_plan(gen, points)
        self.ready_to_start(gen, points)
        cmd = mav.MAV_CMD_DO_SET_MODE
        args = [mav.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED, 4, 4]
        self.audit(
            "start",
            {"mode_args": args},
            self.session,
            "SENDING",
            generation=gen,
            mav_cmd=cmd,
        )
        self.ready_to_start(gen, points)
        started, ack = self.send_cmd(gen, cmd, args)
        return dict(**self.confirm(gen, started, ack, "Mission"), mav_cmd=cmd)

    def execute(self, gen, action, p, v):
        armed = v["armed"]
        phase = v["telemetry"]["phase"]
        pos = v["position"]
        base = action.removeprefix("emergency-")
        if action == "start":
            return self.start_mission(gen, p["points"])
        if action == "upload":
            self.require_upload_hold(v)
            result = self.upload(gen, plan(p.get("points"), pos))
            return dict(**result, upload_mode=v["flight_mode"], upload_phase=phase)
        if action in ("arm", "disarm", "kill"):
            if action != "kill":
                require(
                    phase == "GROUND" and armed == (action == "disarm"),
                    "Check arming state and landed telemetry",
                    409,
                )
            expected = action == "arm"
            cmd = mav.MAV_CMD_COMPONENT_ARM_DISARM
            args = [int(expected), 21196 if action == "kill" else 0]
        elif action == "takeoff":
            require(
                armed and phase == "GROUND" and pos,
                "Require armed, landed PX4 with a fresh position",
                409,
            )
            alt = bounded(
                p.get("altitude_m", self.params.get("MIS_TAKEOFF_ALT")), 2, 30
            )
            cmd = mav.MAV_CMD_NAV_TAKEOFF
            expected = "Takeoff"
            args = [0, 0, 0, NAN, NAN, NAN, pos["amsl_m"] - pos["relative_m"] + alt]
        else:
            if action in ("pause", "abort"):
                base = "hold"
            cmd, expected = MODES[base]
            args = [0, 0, 0, NAN, NAN, NAN, NAN] if base in ("land", "hold") else []
        if action in EMERGENCY or action in ("abort", "land", "rtl", "disarm"):
            self.uploaded = None
        if cmd == mav.MAV_CMD_DO_SET_MODE:
            args = [mav.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED, 4, 3]  # PX4 AUTO.LOITER
        started, ack = self.send_cmd(gen, cmd, args)
        return self.confirm(gen, started, ack, expected)

    def dispatch(self, action, p, authorization="", lease=""):
        """Return (HTTP status, public JSON). Never log credentials, even on failure."""
        with self.cv:
            session = self.session
            gen = None
            audited = False
            params = {}
            try:
                require(self.token, "Read-only bridge", 403)
                require(
                    secrets.compare_digest(
                        (authorization or "").encode(),
                        ("Bearer " + self.token).encode(),
                    ),
                    "Bearer required",
                    401,
                )
                now = clock()
                self.tick(now)
                require(isinstance(p, dict))
                if action == "unlock":
                    require(p == {"sitl": True} and p["sitl"] is True)
                    require(
                        self.rx.peer and self.rx.sid != GCS and not self.lease,
                        "Need fresh PX4 and no current operator",
                        409,
                    )
                    require(not self.unlocking, "Unlock in progress", 409)
                    self.unlocking = True
                    epoch = self.epoch
                    session = secrets.token_hex(6)
                    try:
                        self.audit(action, {}, session, "UNLOCK")
                    finally:
                        self.unlocking = False
                    now = clock()
                    self.tick(now)
                    require(
                        self.rx.peer and self.epoch == epoch and not self.lease,
                        "Link changed during unlock",
                        409,
                    )
                    self.session = session
                    with self.tx.guard:
                        self.lease = secrets.token_urlsafe(32)
                        self.until = now + LEASE
                        self.watchdog = None
                        self.hb_sent = -10
                        self.hb_count = self.hb_max_gap = 0
                        try:
                            self.heartbeat()
                        except (OSError, Refusal):
                            self.lease = None
                            raise
                    self.wake_heartbeat.set()
                    self.log("Local SITL control unlocked")
                    return 200, {"lease": self.lease}
                require(
                    self.lease
                    and secrets.compare_digest(
                        self.lease.encode(), (lease or "").encode()
                    ),
                    "Operator locked or expired",
                    403,
                )
                if action in ("pulse", "lock", "prepare-kill"):
                    if action == "prepare-kill":
                        require(
                            p == {"accept_crash": True} and p["accept_crash"] is True
                        )
                        self.audit(action, {}, session, "WARNING_ACCEPTED")
                        require(
                            self.lease == lease and clock() < self.until,
                            "Operator expired",
                            403,
                        )
                        self.challenge = (secrets.token_urlsafe(24), now + 15)
                        return 200, {"challenge": self.challenge[0]}
                    require(not p)
                    if action == "lock":
                        self.lock("Operator locked control")
                        self.audit(action, {}, session, "LOCK")
                    else:
                        self.until = now + LEASE
                    return 200, {"ok": True}
                require(
                    action
                    in EMERGENCY
                    | set(MODES)
                    | {"arm", "disarm", "takeoff", "upload", "start", "pause", "abort"},
                    "Unknown command",
                    404,
                )
                if action == "kill":
                    challenge, self.challenge = self.challenge, None
                    require(
                        challenge
                        and now < challenge[1]
                        and p == {"challenge": challenge[0], "phrase": "KILL MOTORS"},
                        "Two-step confirmation required",
                        403,
                    )
                    params = {"force": True}
                elif action == "takeoff":
                    require(set(p) <= {"altitude_m"})
                    params = {
                        "altitude_m": bounded(
                            p.get("altitude_m", self.params.get("MIS_TAKEOFF_ALT")),
                            2,
                            30,
                        )
                    }
                elif action in ("upload", "start"):
                    require(set(p) == {"points"})
                    params = {
                        "points": plan(
                            p["points"],
                            (self.rx.snapshot().get("vehicle") or {}).get("position"),
                        )
                    }
                else:
                    require(not p)
                require(
                    not self.active or action in EMERGENCY,
                    "Busy. Use an emergency override.",
                    409,
                )
                v = self.rx.snapshot()["vehicle"]
                require(v and self.lease, "PX4 heartbeat stale", 503)
                if action == "upload":
                    try:
                        self.require_upload_hold(v)
                    except Refusal as refusal:
                        self.audit(
                            action,
                            params,
                            session,
                            "REJECTED_LOCAL",
                            detail=str(refusal),
                        )
                        raise
                self.challenge = None
                if self.active:
                    self.cancel()
                self.generation += 1
                gen = self.generation
                self.active = action
                self.until = clock() + LEASE
                require(
                    not self.audit_fault or action in EMERGENCY,
                    "Audit degraded. Check storage and restart before ordinary commands.",
                    503,
                )
                self.audit(action, params, session, "REQUESTED", generation=gen)
                audited = True
                self.tick(clock())
                self.check(gen)
                v = self.rx.snapshot()["vehicle"]
                require(v, "PX4 heartbeat stale", 503)
                if action == "kill":
                    require(clock() < challenge[1], "Confirmation expired", 403)
                result = self.execute(gen, action, params, v)
                audited = False  # do not retry a failed post-dispatch write
                self.audit(
                    action,
                    params,
                    session,
                    "CONFIRMED",
                    generation=gen,
                    observed_phase=self.rx.phase(clock()),
                    **result,
                )
                self.log(f"{action}: {result['ack']} · confirmed {result['confirmed']}")
                return 200, result
            except (Refusal, OSError, ValueError) as e:
                err = (
                    e
                    if isinstance(e, Refusal)
                    else Refusal("I/O or audit error. Verify PX4 state.", 503)
                )
                if audited:
                    if gen == self.generation and self.transfer:
                        self.uploaded = None
                        self.cancel()
                    self.log(f"{action}: {err}", 3)
                    try:
                        self.audit(
                            action,
                            params,
                            session,
                            "UNCONFIRMED",
                            generation=gen,
                            ack=err.ack,
                            detail=str(err),
                        )
                    except (OSError, ValueError, Refusal):
                        return 503, {
                            "detail": str(err) + " Audit uncertain. Verify PX4 state.",
                            "ack": err.ack,
                        }
                return err.status, {"detail": str(err), "ack": err.ack}
            finally:
                if gen == self.generation:
                    self.active = None
                    self.cv.notify_all()

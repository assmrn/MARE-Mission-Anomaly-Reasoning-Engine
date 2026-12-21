"""Loopback-only PX4 session shared by HTTP and FastAPI."""

import json
import os
import socket
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

from mare.diagnosis import BASELINE_VERSION, Monitor, calibrate
from mare.schema import CHANNELS

from .archive import Archive
from .camera import Cameras
from .control import (
    COMPONENT,
    GCS,
    PARAMS,
    STREAMS,
    Refusal,
    Router,
    clock,
    mav,
    require,
)
from .copilot import answer, context, local
from .observations import Observations
from .weather import Weather, coordinates


class Runtime(Router):
    def __init__(self, port=14540, state=None, token=None):
        super().__init__(port, Path(state or Path.home() / ".mare"), token)
        self.stop = threading.Event()
        self.record = None
        self.profile = None
        self.load_job = self.loading = self.saving = None
        self.loaded = None
        self.workers = []
        self.archive_pending = None
        self.observations = Observations()
        self.rx.on_extra = lambda seq, stamp: self.observations.track(seq, stamp)
        self.archive = Archive(self.state, self.log)
        self.transitions = {}
        self.next_sample = 0
        self.last_alerts = {}
        self.poll_epoch = -1
        self.camera = Cameras()
        self.weather = Weather()
        self.chat_limit = threading.BoundedSemaphore(1)

    def forecast(self):
        v = self.snapshot()["vehicle"]
        data = self.weather.get(v)
        if coordinates(v) != coordinates(self.snapshot()["vehicle"]):
            return {"error": "Position changed. Waiting for a new forecast."}
        return data

    def history(self):
        with self.cv:
            return {"records": self.archive.records[:500]}

    def chat(self, p):
        if (
            not isinstance(p, dict)
            or set(p) != {"question"}
            or not isinstance(p.get("question"), str)
            or not 1 <= len(p["question"].strip()) <= 1000
        ):
            return 422, {"detail": "Enter a question of 1–1000 characters."}
        if not self.chat_limit.acquire(blocking=False):
            return 429, {"detail": "Another explanation is being generated."}
        try:
            forecast = self.forecast()
            started = clock()
            epoch = self.epoch
            snapshot = self.snapshot()
            ctx = context(snapshot, forecast)
            if not ctx:
                return 409, {"detail": "Live context unavailable. Check the link."}
            response = answer(p["question"], ctx)
            fresh = self.snapshot()
            if not fresh["vehicle"] or self.epoch != epoch:
                return 409, {"detail": "Live context lost. Check the link."}
            if coordinates(snapshot["vehicle"]) != coordinates(fresh["vehicle"]):
                forecast = {}
            current = context(fresh, forecast)
            if clock() - started > 5 or current != ctx:
                response = local(current)
            return 200, response
        finally:
            self.chat_limit.release()

    def observe(self, m, now):
        super().observe(m, now)
        if self.poll_epoch != self.epoch:
            self.observations = Observations()
            self.poll_epoch = self.epoch
        self.observations.observe(m, now, GCS, COMPONENT)
        kind = m.get_type()
        if kind == "MISSION_ITEM_REACHED":
            self.log(f"Reached waypoint {m.seq + 1}", 6, "Mission")
        if kind == "HEARTBEAT":
            self.update_flight(now, force=True)

    def log(self, text, severity=6, source="MARE"):
        super().log(text, severity, source)
        if (
            source in ("PX4", "Diagnostics")
            and severity <= 4
            and getattr(self, "archive", None)
            and self.archive.active
        ):
            now = clock()
            if now - self.last_alerts.get(text, -100) > 10:
                self.archive.active["anomalies"] += 1
                if len(self.last_alerts) >= 256:
                    self.last_alerts.pop(next(iter(self.last_alerts)))
                self.last_alerts[text] = now

    def update_flight(self, now, force=False):
        if not self.rx.peer:
            if self.archive.active:
                self.archive.active["anomalies"] += 1
                self.archive.finish("Link lost · outcome unknown", now)
            self.archive.armed = False
            self.transitions.clear()
            return
        if not force and now < self.next_sample:
            return
        self.next_sample = now + 0.25
        v = self.rx.snapshot(now)["vehicle"]
        if not v:
            return
        if v["armed"] and not self.archive.armed:
            self.transitions.clear()
            self.last_alerts.clear()
            self.observations.reached = None
        self.archive.observe(v, now)
        a = v["assessment"]
        for rule, status in a["rules"].items():
            old = self.transitions.get(rule)
            if status != old and (old is not None or status == "ALERT"):
                why = a["unknown_reasons"].get(rule, "")
                self.log(
                    f"{rule.title()} · {status} {why}".strip(),
                    3 if status == "ALERT" else 6,
                    "Diagnostics",
                )
            self.transitions[rule] = status

    def execute(self, gen, action, p, v):
        result = super().execute(gen, action, p, v)
        if action == "upload":
            self.observations.reset_plan()
        if action == "abort" and self.archive.active:
            self.archive.active["mission_aborted"] = True
        if action == "kill":
            self.archive.finish("Force-disarmed", clock())
        return result

    def start(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.sock.bind(("127.0.0.1", self.rx.port))
            self.rx.port = self.sock.getsockname()[1]
            self.sock.settimeout(0.05)
        except OSError:
            self.sock.close()
            raise
        self.archive.defer = self.defer_archive
        for task in [
            self.receive,
            self.send_heartbeats,
            self.discover,
            self.load_worker,
            self.store_archive,
        ]:
            thread = threading.Thread(
                target=task, daemon=True, name="mare-" + task.__name__
            )
            self.workers.append(thread)
            thread.start()

    def defer_archive(self, records):
        # A newer bounded snapshot includes all retained rows of the older one.
        with self.cv:
            self.archive_pending = records
            self.cv.notify_all()

    def store_archive(self):
        while True:
            with self.cv:
                self.cv.wait_for(lambda: self.archive_pending or self.stop.is_set())
                records, self.archive_pending = self.archive_pending, None
                if not records:
                    return
            try:
                self.archive.persist(records)
            except (OSError, ValueError):
                with self.cv:
                    self.log("Failed to persist flight archive. Check storage.", 3)

    def send_heartbeats(self):
        # Do not wait on the telemetry condition, HTTP pools or disk. The
        # sender independently enforces lease and inbound-heartbeat expiry.
        while not self.stop.is_set():
            self.wake_heartbeat.clear()
            try:
                delay = self.heartbeat()
            except (OSError, Refusal):
                if self.stop.is_set():
                    return
                delay = 0.1
            self.wake_heartbeat.wait(delay)

    def close(self):
        with self.cv:
            self.stop.set()
            self.archive.finish("Recording stopped · outcome unknown", clock())
            self.lock("Bridge stopped")
            self.rx.peer = None
            self.cv.notify_all()
        if self.sock:
            self.sock.close()
        for thread in self.workers:
            thread.join(2)
        self.camera.close()

    def receive(self):
        while not self.stop.is_set():
            packet = None
            try:
                packet = self.sock.recvfrom(65535)
            except TimeoutError:
                pass
            except OSError:
                if self.stop.is_set():
                    return
                self.stop.wait(0.05)
            with self.cv:
                now = clock()
                try:
                    self.tick(now)
                    if packet:
                        self.rx.ingest(*packet, now)
                    self.sample(now)
                    self.update_flight(now)
                    if self.rx.peer:
                        self.observations.ping(self.tx, now)
                except (OSError, Refusal, ValueError) as e:
                    self.log("Link error: " + str(e), 3)

    def discover(self):
        epoch = -1
        with self.cv:
            while not self.stop.is_set():
                if not self.rx.peer or epoch == self.epoch:
                    self.cv.wait(0.5)
                    continue
                epoch = self.epoch
                try:
                    self.request_params()
                    for msg, hz in STREAMS.items():
                        if epoch != self.epoch or self.stop.is_set():
                            break
                        try:
                            _, status = self.send_cmd(
                                None,
                                mav.MAV_CMD_SET_MESSAGE_INTERVAL,
                                [msg, 1000000 // hz],
                                1.2,
                            )
                        except Refusal as e:
                            status = e.ack or str(e)
                            if status == "TIMEOUT":
                                # All stream requests share MAV_CMD 511. Drain late replies.
                                self.cv.wait_for(
                                    lambda epoch=epoch: epoch != self.epoch, 0.4
                                )
                        if epoch == self.epoch:
                            self.streams[msg] = status
                            self.log(f"SET_MESSAGE_INTERVAL {msg}: {status}")
                    while (
                        self.rx.peer and epoch == self.epoch and not self.stop.is_set()
                    ):
                        self.cv.wait_for(
                            lambda epoch=epoch: (
                                self.stop.is_set() or self.epoch != epoch
                            ),
                            10,
                        )
                        if (
                            self.rx.peer
                            and epoch == self.epoch
                            and not self.stop.is_set()
                        ):
                            self.request_params()
                except OSError as e:
                    self.log("Discovery failed: " + str(e), 4)

    def request_params(self):
        for key in PARAMS:
            self.tx.param_request_read_send(self.rx.sid, 1, key.encode(), -1)

    def activate(self):
        rx = self.rx
        frame = rx.frames["HEARTBEAT"][1].type
        airframe = int(self.params.get("SYS_AUTOSTART", 0))
        identity = {
            "system": rx.sid,
            "udp": rx.port,
            "vehicle_type": frame,
            "airframe": airframe,
        }
        if identity == self.loaded:
            return
        self.record = None
        self.loaded = identity
        self.profile = SimpleNamespace(
            enabled=set(CHANNELS),
            identity=lambda: identity,
            get=lambda key: (
                {2: 4, 13: 6, 14: 8}.get(frame) if key == "motor_count" else None
            ),
        )
        self.file = self.state / (
            "sitl-" + "-".join(map(str, identity.values())) + ".json"
        )
        rx.monitor = Monitor(self.profile)
        rx.hover = False
        self.loading = self.profile
        self.load_job = (self.profile, self.file)
        if self.workers:
            self.cv.notify_all()
        else:
            self.loading = None

    def load_worker(self):
        while not self.stop.is_set():
            with self.cv:
                self.cv.wait_for(lambda: self.load_job or self.stop.is_set())
                if self.stop.is_set():
                    return
                job, self.load_job = self.load_job, None
            self.read_baseline(*job)

    def load(self):
        """Synchronous initialization for an offline receiver."""
        with self.cv:
            self.activate()
            job, self.load_job = self.load_job, None
        if job:
            self.read_baseline(*job)

    def read_baseline(self, profile, path):
        problem = False
        monitor = Monitor(profile)
        try:
            monitor = Monitor(profile, json.loads(path.read_text(encoding="utf8")))
            if not monitor.phases or not set(monitor.phases) <= {"FLIGHT", "HOVER"}:
                problem = True
        except FileNotFoundError:
            pass
        except (ValueError, TypeError, OSError, RecursionError):
            problem = True
        with self.cv:
            if profile is self.profile and self.loaded and not self.stop.is_set():
                self.loading = None
                if problem:
                    self.log(
                        "Baseline unreadable or obsolete. Recalibrate this SITL profile.",
                        4,
                    )
                else:
                    self.rx.monitor = monitor
                    self.rx.hover = "HOVER" in monitor.phases
                self.cv.notify_all()

    def sample(self, now):
        if not self.rx.peer:
            self.loaded = self.record = None
            return
        self.activate()
        if not self.record:
            return
        r = self.record
        phase = self.rx.phase(now)
        if (
            now - r["start"] > 120
            or phase != r["phase"]
            or not self.rx.frames["HEARTBEAT"][1].base_mode & 128
        ):
            self.record = None
            self.rx.hover = "HOVER" in self.rx.monitor.phases
            self.log(
                "Recording stopped on timeout, disarm or phase change. No data saved.",
                4,
            )
            return
        cache = self.rx.cache
        if now - r["last"] < 0.18:
            return
        cache.put(now, phase=phase)
        x = cache.snapshot(now)
        if self.saving is r:
            return
        if x.vibration_m_s2 is not None and x.vibration_time_s > r["vibration"]:
            r["vibration"] = x.vibration_time_s
            r["v"].append(x)
        if (
            x.power_w is not None
            and min(x.current_time_s, x.voltage_time_s) > r["current"]
        ):
            r["current"] = min(x.current_time_s, x.voltage_time_s)
            r["p"].append(x)
        if x.rpm and x.command is not None and x.rpm_time_s > r["rpm"]:
            r["rpm"] = x.rpm_time_s
            r["m"].append(x)
        r["last"] = now

    def calibration(self, p):
        try:
            if p == {"action": "save"}:
                return self.save_baseline()
            with self.cv:
                now = clock()
                self.tick(now)
                require(self.rx.peer and isinstance(p, dict), "Need live PX4", 409)
                self.sample(now)
                require(
                    not self.saving and not self.loading,
                    "Calibration storage busy. Retry shortly.",
                    409,
                )
                if p == {"action": "cancel"}:
                    self.record = None
                    self.rx.hover = "HOVER" in self.rx.monitor.phases
                    return 200, {"message": "Recording discarded"}
                require(
                    p
                    in (
                        {"action": "record", "phase": "FLIGHT"},
                        {"action": "record", "phase": "HOVER"},
                    )
                    and not self.record
                )
                self.rx.hover = p["phase"] == "HOVER"
                if (
                    self.rx.phase(now) != p["phase"]
                    or not self.rx.frames["HEARTBEAT"][1].base_mode & 128
                ):
                    self.rx.hover = "HOVER" in self.rx.monitor.phases
                    raise Refusal(
                        "Need stable armed flight. Hover requires speed below 0.5 m/s."
                    )
                self.record = {
                    "start": now,
                    "phase": p["phase"],
                    "last": 0,
                    "vibration": now,
                    "current": now,
                    "rpm": now,
                    "m": [],
                    "v": [],
                    "p": [],
                }
                return 200, {"message": "Recording nominal " + p["phase"]}
        except Refusal as e:
            return e.status, {"detail": str(e)}
        except (OSError, ValueError):
            return 503, {"detail": "Could not save baseline. Check state directory."}

    def save_baseline(self):
        with self.cv:
            now = clock()
            self.tick(now)
            self.sample(now)
            require(
                self.record and not self.saving and not self.loading,
                "No available recording",
                409,
            )
            r = self.record
            epoch, profile, path = self.epoch, self.profile, self.file
            phase = r["phase"]
            phases = dict(self.rx.monitor.phases)
            batches = [
                (tuple(r[key]), names)
                for key, names in (
                    ("v", ("vibration",)),
                    ("p", ("power", "sag")),
                    ("m", ("propulsion",)),
                )
            ]
            self.saving = r

        def check_recording():
            require(
                self.epoch == epoch
                and self.profile is profile
                and self.record is r
                and self.rx.peer
                and not self.stop.is_set(),
                "Flight changed during save. Baseline not activated.",
                409,
            )

        temp = None
        try:
            changes = {}
            for rows, names in batches:
                try:
                    models = calibrate([rows], profile)["phases"][phase]
                except ValueError:
                    continue
                changes.update({k: models[k] for k in names if k in models})
            require(
                changes,
                "Need fresh, distinct nominal measurements spanning at least 1.5 seconds.",
                409,
            )
            phases[phase] = {**phases.get(phase, {}), **changes}
            data = {
                "version": BASELINE_VERSION,
                "vehicle": profile.identity(),
                "phases": phases,
            }
            monitor = Monitor(profile, data)
            require(monitor.phases, "Invalid fitted baseline", 409)
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                "w", dir=path.parent, delete=False, encoding="utf8"
            ) as f:
                temp = Path(f.name)
                json.dump(data, f, allow_nan=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            with self.cv:
                check_recording()
            os.replace(temp, path)
            temp = None
            with self.cv:
                check_recording()
                self.rx.monitor = monitor
                self.record = None
                self.rx.hover = "HOVER" in phases
                text = phase + " saved: " + ", ".join(changes)
                self.log(text)
                return 200, {"message": text}
        finally:
            with self.cv:
                self.saving = None
            if temp:
                temp.unlink(missing_ok=True)

    def snapshot(self):
        with self.cv:
            now = clock()
            self.tick(now)
            data = self.rx.snapshot(now)
            r = self.record
            self.update_flight(now)
            v = data["vehicle"]
            if v:
                v.update(
                    self.observations.fields(
                        now, self.params, v, self.uploaded, self.archive.elapsed(now)
                    )
                )
            data["control"] = self.status(now)
            data["recording"] = (
                {
                    "phase": r["phase"],
                    "v": len(r["v"]),
                    "p": len(r["p"]),
                    "m": len(r["m"]),
                }
                if r
                else None
            )
            return data

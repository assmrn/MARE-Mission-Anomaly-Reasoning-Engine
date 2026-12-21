"""Real loopback sockets and wall-clock deadlines. No PX4 or browser required."""

import itertools
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.control import COMPONENT, GCS
from backend.px4 import mav
from backend.runtime import Runtime


class LinkTiming(unittest.TestCase):
    def test_continuous_heartbeat_under_slow_mission_and_io(self):
        self.run_link(False)

    def test_slow_baseline_disk_keeps_rx_tx_and_lease(self):
        self.run_link(True)

    def run_link(self, calibration):
        with (
            tempfile.TemporaryDirectory() as state,
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as px,
        ):
            px.bind(("127.0.0.1", 0))
            px.settimeout(0.02)
            token = "a" * 32
            r = Runtime(0, Path(state), token)
            r.start()
            addr = ("127.0.0.1", r.rx.port)
            tx = mav.MAVLink(None, srcSystem=1, srcComponent=1)
            stop = threading.Event()
            heartbeats = []
            received = []
            errors = []
            mode = 3

            def send(m):
                px.sendto(m.pack(tx), addr)
                tx.seq = (tx.seq + 1) % 256

            def simulator():
                nonlocal mode
                pending = []
                saved = []
                next_hb = 0
                while not stop.is_set():
                    now = time.monotonic()
                    if now >= next_hb:
                        send(
                            tx.heartbeat_encode(2, 12, 129, (4 << 16) | (mode << 24), 4)
                        )
                        send(tx.extended_sys_state_encode(0, 2))
                        send(
                            tx.global_position_int_encode(
                                0, 470000000, 80000000, 490700, 2500, 0, 0, 0, 0
                            )
                        )
                        next_hb = now + 0.20
                    if pending and pending[0][0] <= now:
                        send(pending.pop(0)[1])
                    try:
                        data, _ = px.recvfrom(4096)
                    except TimeoutError:
                        continue
                    m = mav.MAVLink(None).parse_char(data)
                    self.assertEqual(
                        (m.get_srcSystem(), m.get_srcComponent()), (GCS, COMPONENT)
                    )
                    received.append(m.get_seq())
                    name = m.get_type()
                    if name == "HEARTBEAT":
                        self.assertEqual(
                            (m.type, m.autopilot),
                            (mav.MAV_TYPE_GCS, mav.MAV_AUTOPILOT_INVALID),
                        )
                        heartbeats.append(time.monotonic())
                    elif name == "COMMAND_LONG":
                        if m.command == 176:
                            mode = 4
                        send(tx.command_ack_encode(m.command, 0, 0, 0, GCS, COMPONENT))
                    elif name == "MISSION_COUNT":
                        pending.append(
                            (
                                now + 0.52,
                                tx.mission_request_int_encode(GCS, COMPONENT, 0),
                            )
                        )
                    elif name == "MISSION_ITEM_INT":
                        saved.append(m)
                        reply = (
                            tx.mission_request_int_encode(GCS, COMPONENT, m.seq + 1)
                            if m.seq < 2
                            else tx.mission_ack_encode(GCS, COMPONENT, 0)
                        )
                        pending.append((now + 0.52, reply))
                    elif name == "MISSION_REQUEST_LIST":
                        pending.append(
                            (
                                now + 0.52,
                                tx.mission_count_encode(GCS, COMPONENT, len(saved)),
                            )
                        )
                    elif name == "MISSION_REQUEST_INT":
                        item = saved[m.seq]
                        item.target_system, item.target_component = GCS, COMPONENT
                        pending.append((now + 0.52, item))

            def run():
                try:
                    simulator()
                except (
                    AssertionError,
                    OSError,
                    ValueError,
                    IndexError,
                    AttributeError,
                ) as e:
                    errors.append(e)

            worker = threading.Thread(target=run, daemon=True)
            worker.start()
            try:
                with r.cv:
                    self.assertTrue(
                        r.cv.wait_for(lambda: "GLOBAL_POSITION_INT" in r.rx.frames, 3)
                    )
                self.assertFalse(heartbeats)
                status, auth = r.dispatch("unlock", {"sitl": True}, "Bearer " + token)
                self.assertEqual(status, 200)

                def call(action, p=None):
                    return r.dispatch(action, p or {}, "Bearer " + token, auth["lease"])

                if calibration:
                    import os

                    from mare.schema import Telemetry

                    with r.cv:
                        self.assertTrue(
                            r.cv.wait_for(lambda: r.loaded and not r.loading, 2)
                        )
                    self.assertEqual(
                        r.calibration({"action": "record", "phase": "FLIGHT"})[0], 200
                    )
                    with r.cv:
                        r.record["v"] = [
                            Telemetry(i * 0.2, "FLIGHT", vibration_m_s2=0.1)
                            for i in range(20)
                        ]
                    original = os.replace
                    observations = []

                    def slow_replace(src, dst):
                        for _ in range(5):
                            time.sleep(0.65)
                            observations.append((r.rx.hb_serial, r.hb_count, r.lease))
                        original(src, dst)

                    with patch("backend.runtime.os.replace", slow_replace):
                        result = r.calibration({"action": "save"})
                    self.assertEqual(result[0], 200, result)
                    self.assertTrue(
                        all(a[0] < b[0] for a, b in itertools.pairwise(observations))
                    )
                    self.assertTrue(all(o[2] == auth["lease"] for o in observations))
                    self.assertGreaterEqual(observations[-1][1] - observations[0][1], 2)
                    self.assertGreaterEqual(len(heartbeats), 4)
                    self.assertLessEqual(r.hb_max_gap, 1.5)
                    self.assertEqual(call("pulse")[0], 200)
                    return
                points = [
                    {"kind": k, "lat": 47 + i * 0.0001, "lng": 8, "alt": 5}
                    for i, k in enumerate(("origin", "waypoint", "destination"))
                ]
                delays = iter([2.08])
                start = time.monotonic()
                with patch(
                    "backend.control.os.fsync",
                    side_effect=lambda fd: time.sleep(next(delays, 0)),
                ):
                    st, body = call("upload", {"points": points})
                self.assertEqual(st, 200, body)
                self.assertEqual(call("pulse")[0], 200)
                st, body = call("start", {"points": points})
                self.assertEqual(st, 200, body)
                end = time.monotonic()
                self.assertFalse(errors)
                self.assertGreater(end - start, 6)
                metrics = r.status(end)["gcs_tx"]
                self.assertGreaterEqual(metrics["count"], 6)
                self.assertLessEqual(metrics["max_gap_ms"], 1500)
                print(
                    f"GCS socket max gap {1000 * max(b - a for a, b in itertools.pairwise(heartbeats)):.1f} ms over {end - start:.2f} s",
                    flush=True,
                )
                self.assertEqual(call("lock")[0], 200)
                self.assertGreaterEqual(len(heartbeats), 6, heartbeats)
                times = [start, *heartbeats, end]
                self.assertLessEqual(
                    max(b - a for a, b in itertools.pairwise(times)), 1.5, times
                )
                self.assertTrue(
                    all(0.9 < b - a <= 1.5 for a, b in itertools.pairwise(heartbeats))
                )
                self.assertTrue(
                    all((b - a) % 256 == 1 for a, b in itertools.pairwise(received))
                )
                n = len(heartbeats)
                time.sleep(1.1)
                self.assertEqual(len(heartbeats), n)
            finally:
                stop.set()
                worker.join(2)
                r.close()

    def test_slow_services_do_not_own_the_receiver_or_sender(self):
        """Keep slow archive, camera, forecast and explanation workers pending."""
        with (
            tempfile.TemporaryDirectory() as state,
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as px,
        ):
            px.bind(("127.0.0.1", 0))
            px.settimeout(0.1)
            token = "s" * 32
            r = Runtime(0, Path(state), token)
            r.start()
            addr = ("127.0.0.1", r.rx.port)
            tx = mav.MAVLink(None, srcSystem=1, srcComponent=1)

            def send(armed):
                px.sendto(
                    tx.heartbeat_encode(
                        2, 12, 129 if armed else 1, (4 << 16) | (3 << 24), 4
                    ).pack(tx),
                    addr,
                )

            release = threading.Event()
            entered = {
                k: threading.Event()
                for k in ("archive", "weather", "chat", "rgb", "depth")
            }

            def delay(key):
                entered[key].set()
                release.wait(6)

            def weather(_):
                if threading.current_thread().name == "weather":
                    delay("weather")
                return {"error": "offline"}

            def explain(*args):
                delay("chat")
                return {"source": "test", "answer": "unavailable"}

            def stream(k):
                delay(k)
                return False

            def save(rows):
                delay("archive")

            workers = []
            try:
                send(True)
                with r.cv:
                    self.assertTrue(
                        r.cv.wait_for(lambda: r.archive.active is not None, 2)
                    )
                status, auth = r.dispatch("unlock", {"sitl": True}, "Bearer " + token)
                self.assertEqual(status, 200)
                with (
                    patch.object(r.weather, "get", side_effect=weather),
                    patch("backend.runtime.answer", side_effect=explain),
                    patch.object(r.camera, "fresh", side_effect=stream),
                    patch.object(r.archive, "persist", side_effect=save),
                ):
                    for name, fn in (
                        ("weather", r.forecast),
                        ("chat", lambda: r.chat({"question": "status"})),
                        ("rgb", lambda: list(r.camera.stream("rgb"))),
                        ("depth", lambda: list(r.camera.stream("depth"))),
                    ):
                        workers.append(
                            threading.Thread(target=fn, name=name, daemon=True)
                        )
                        workers[-1].start()
                    send(False)
                    for e in entered.values():
                        self.assertTrue(e.wait(1))
                    stamps = []
                    begin = time.monotonic()
                    while time.monotonic() - begin < 2.25:
                        send(False)
                        try:
                            data, peer = px.recvfrom(2048)
                        except TimeoutError:
                            continue
                        msg = mav.MAVLink(None).parse_char(data)
                        if msg.get_type() == "HEARTBEAT":
                            stamps.append(time.monotonic())
                        if msg.get_type() == "COMMAND_LONG":
                            px.sendto(
                                tx.command_ack_encode(
                                    msg.command, 0, 0, 0, GCS, COMPONENT
                                ).pack(tx),
                                peer,
                            )
                    self.assertGreaterEqual(len(stamps), 3)
                    self.assertLessEqual(
                        max(b - a for a, b in itertools.pairwise(stamps)), 1.5
                    )
                    self.assertGreater(r.rx.last_hb, begin + 1.8)
                    self.assertTrue(all(t.is_alive() for t in workers))
                    self.assertEqual(
                        r.dispatch("lock", {}, "Bearer " + token, auth["lease"])[0], 200
                    )
                    release.set()
                    for t in workers:
                        t.join(2)
            finally:
                release.set()
                r.close()

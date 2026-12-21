"""Deterministic, local-only protocol and safety tests. No simulator required."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.control import COMPONENT, GCS, STREAMS, Refusal, clock
from backend.px4 import mav, messages
from backend.runtime import Runtime
from mare.adapters.live import decode
from mare.schema import Cache

PEER = ("127.0.0.1", 14580)
SECRET = "z" * 32
AUTH = "Bearer " + SECRET
POINTS = [
    {"kind": k, "lat": 47 + i * 0.0001, "lng": 8, "alt": 5}
    for i, k in enumerate(("origin", "waypoint", "destination"))
]


class Flight(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.r = Runtime(14540, self.root, SECRET)
        self.r.sock = self
        self.p = mav.MAVLink(None, srcSystem=1, srcComponent=1)
        self.sent = []
        self.reply = lambda m: None
        self.feed(self.hb(), self.ext(1), self.pos())
        self.lease = None

    def hb(self, armed=False, mode=3):
        return self.p.heartbeat_encode(
            2, 12, 129 if armed else 1, (4 << 16) | (mode << 24), 4
        )

    def ext(self, landed):
        return self.p.extended_sys_state_encode(0, landed)

    def pos(self):
        return self.p.global_position_int_encode(
            0, 470000000, 80000000, 490700, 2500, 0, 0, 0, 0
        )

    def feed(self, *frames, at=None):
        with self.r.cv:
            for m in frames:
                data = m.pack(self.p)
                self.p.seq = (self.p.seq + 1) % 256
                self.r.rx.ingest(data, PEER, at)

    def sendto(self, data, addr):
        self.assertEqual(addr, PEER)
        msg = mav.MAVLink(None).parse_char(data)
        self.sent.append(msg)
        # GCS heartbeats have no command field and expect no reply. Mission
        # protocol messages still have to reach the mission simulator.
        if msg.get_type() == "COMMAND_LONG" or msg.get_type().startswith("MISSION_"):
            self.reply(msg)
        return len(data)

    def unlock(self):
        status, data = self.r.dispatch("unlock", {"sitl": True}, AUTH)
        self.assertEqual(status, 200)
        self.lease = data["lease"]

    def call(self, action, p=None):
        return self.r.dispatch(action, p or {}, AUTH, self.lease)

    def ack(self, m, value=0, target=GCS):
        return self.p.command_ack_encode(m.command, value, 0, 0, target, COMPONENT)

    def test_reserved_emergency_lane_and_bounded_admission(self):
        self.unlock()
        self.feed(self.hb(True, 4), self.ext(2))
        started, release = Event(), Event()
        original = self.r.append_audit

        def stalled(entry):
            if entry["command"] == "hold" and entry["result"] == "REQUESTED":
                started.set()
                release.wait(5)
            original(entry)

        ordinary = []
        self.reply = lambda m: self.feed(self.ack(m), self.hb(True, 5))
        with patch.object(self.r, "append_audit", stalled):
            worker = Thread(target=lambda: ordinary.append(self.call("hold")))
            worker.start()
            try:
                self.assertTrue(started.wait(1))
                before = clock()
                self.assertEqual(self.call("emergency-rtl")[0], 200)
                self.assertLess(clock() - before, 1)
            finally:
                release.set()
                worker.join(2)
        self.assertEqual(ordinary[0][0], 409)
        self.assertEqual(
            [m.command for m in self.sent if m.get_type() == "COMMAND_LONG"], [20]
        )

    def test_emergency_audit_deadline_and_post_confirmation_failure(self):
        self.unlock()
        self.feed(self.hb(True, 4), self.ext(2))
        release = Event()
        try:
            with patch.object(self.r, "append_audit", lambda entry: release.wait(5)):
                before = clock()
                code, body = self.call("emergency-hold")
                self.assertLess(clock() - before, 1)
                self.assertEqual(code, 503)
                self.assertIn("No flight command dispatched", body["detail"])
                self.assertEqual(len(self.sent), 1)
        finally:
            release.set()
        self.r.audit_slots[True].result(timeout=2)
        self.reply = lambda m: self.feed(self.ack(m), self.hb(True, 6))
        with patch.object(self.r, "append_audit", side_effect=[None, OSError()]):
            code, body = self.call("emergency-land")
        self.assertEqual(code, 503)
        self.assertIn("confirmation observed", body["detail"])
        self.assertEqual(body["ack"], "MAV_RESULT_ACCEPTED")
        self.assertEqual(self.call("hold")[0], 503)

    def test_opt_in_bearer_lease_and_ack(self):
        self.assertEqual(Runtime().dispatch("arm", {}, AUTH)[0], 403)
        self.assertEqual(self.r.dispatch("unlock", {"sitl": True})[0], 401)
        self.assertEqual(self.call("arm")[0], 403)
        self.assertFalse(self.sent)
        self.unlock()
        self.assertEqual(self.r.dispatch("arm", {}, "", self.lease)[0], 401)
        self.assertEqual(self.r.dispatch("arm", {}, AUTH, "wrong")[0], 403)
        self.assertEqual(self.call("arm", {"param2": 21196})[0], 422)
        self.assertEqual(self.call("goto")[0], 404)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual((self.sent[0].type, self.sent[0].autopilot), (6, 8))
        self.reply = lambda m: self.feed(
            self.ack(m, 2, 255), self.ack(m, 5), self.ack(m), self.hb(True)
        )
        self.assertEqual(
            self.call("arm"), (200, {"ack": "MAV_RESULT_ACCEPTED", "confirmed": True})
        )
        self.assertEqual(self.sent[-1].param2, 0)
        log = (self.root / "commands.jsonl").read_text()
        self.assertNotIn(SECRET, log)
        self.assertNotIn(self.lease, log)
        rows = [json.loads(line) for line in log.splitlines()]
        self.assertEqual(rows[-1]["ack"], "MAV_RESULT_ACCEPTED")
        self.assertEqual(rows[-2]["result"], "REQUESTED")
        self.call("lock")
        self.assertEqual(self.call("arm")[0], 403)

    def test_ack_denial_and_exact_text(self):
        self.unlock()
        text = b"Preflight Fail: No connection to the GCS"
        for value, name in [(1, "TEMPORARILY_REJECTED"), (2, "DENIED")]:
            self.reply = lambda m, value=value: self.feed(
                self.ack(m, value), self.p.statustext_encode(3, text)
            )
            status, body = self.call("arm")
            self.assertEqual(status, 409)
            self.assertEqual(body["ack"], "MAV_RESULT_" + name)
            self.assertIn(text.decode(), body["detail"])
            # Force a heartbeat before snapshot, independent of machine speed.
            self.r.hb_sent = clock() - 1.1
            self.r.heartbeat()
            self.assertIn(
                text.decode(),
                [e["text"] for e in self.r.snapshot()["control"]["events"]],
            )

            self.assertEqual(self.sent[-1].get_type(), "HEARTBEAT")

    def test_equal_clock_requires_a_new_heartbeat(self):
        self.unlock()
        now = clock()
        self.reply = lambda m: self.feed(self.ack(m), self.hb(True), at=now)
        with patch("backend.control.clock", return_value=now):
            self.assertEqual(self.call("arm")[0], 200)
        with self.r.cv, self.assertRaisesRegex(Refusal, "No telemetry"):
            self.r.confirm(
                self.r.generation,
                (now - 9, self.r.rx.hb_serial),
                "MAV_RESULT_ACCEPTED",
                True,
            )

    def test_delayed_ack_replay_and_timeout_quarantine(self):
        self.unlock()
        saved = []

        def capture(m):
            saved.append(self.ack(m).pack(self.p))
            self.feed(self.ack(m), self.hb(True))

        self.reply = capture
        self.assertEqual(self.call("arm")[0], 200)

        def delayed(m):
            self.r.rx.ingest(saved[0], PEER)
            self.feed(self.ack(m, target=0), self.hb(False))

        self.reply = delayed
        with self.r.cv:
            with self.assertRaisesRegex(Refusal, "timeout"):
                self.r.send_cmd(self.r.generation, 400, [0], 0.05)
            with self.assertRaisesRegex(Refusal, "unresolved"):
                self.r.send_cmd(self.r.generation, 400, [0], 0.05)

    def test_readback_retries_dropped_count_and_item(self):
        self.prepare_start()
        seen = []

        def respond(m):
            kind = m.get_type()
            key = (kind, getattr(m, "seq", None))
            seen.append(key)
            if kind == "MISSION_REQUEST_LIST" and seen.count(key) == 2:
                self.feed(self.p.mission_count_encode(GCS, COMPONENT, len(POINTS)))
            if kind == "MISSION_REQUEST_INT" and (m.seq or seen.count(key) == 2):
                point = POINTS[m.seq]
                self.feed(
                    self.hb(True),
                    self.ext(2),
                    self.pos(),
                    self.p.mission_item_int_encode(
                        GCS,
                        COMPONENT,
                        m.seq,
                        6,
                        16,
                        0,
                        1,
                        0,
                        2,
                        0,
                        float("nan"),
                        round(point["lat"] * 1e7),
                        80000000,
                        5,
                    ),
                )

        self.reply = respond
        with self.r.cv:
            self.r.verify_plan(self.r.generation, POINTS)
        self.assertEqual(seen.count(("MISSION_REQUEST_LIST", None)), 2)
        self.assertEqual(seen.count(("MISSION_REQUEST_INT", 0)), 2)
        self.assertEqual(seen[-1][0], "MISSION_ACK")

    def test_flight_audit_requires_chronology_identity_and_ground(self):
        from copy import deepcopy

        from frontend.script.check_flight import verify

        self.unlock()
        self.reply = lambda m: self.feed(self.ack(m), self.hb(True))
        self.assertEqual(self.call("arm")[0], 200)
        self.reply = lambda m: self.feed(self.ack(m), self.hb(True, 2), self.ext(2))
        self.assertEqual(self.call("takeoff", {"altitude_m": 5})[0], 200)
        self.feed(self.hb(True), self.ext(2), self.pos())

        def upload(m):
            if m.get_type() == "MISSION_COUNT":
                self.feed(self.p.mission_request_int_encode(GCS, COMPONENT, 0))
            elif m.seq < 2:
                self.feed(self.p.mission_request_int_encode(GCS, COMPONENT, m.seq + 1))
            else:
                self.feed(self.p.mission_ack_encode(GCS, COMPONENT, 0))

        self.reply = upload
        self.assertEqual(self.call("upload", {"points": POINTS})[0], 200)
        self.reply = lambda m: self.feed(self.ack(m), self.hb(True, 4))
        with patch.object(self.r, "verify_plan"):
            self.assertEqual(self.call("start", {"points": POINTS})[0], 200)
        self.reply = lambda m: self.feed(self.ack(m), self.hb(True, 6))
        self.assertEqual(self.call("emergency-land")[0], 200)
        self.feed(self.ext(1))
        self.reply = lambda m: self.feed(self.ack(m), self.hb(False))
        self.assertEqual(self.call("disarm")[0], 200)
        rows = [
            json.loads(line)
            for line in (self.root / "commands.jsonl").read_text().splitlines()
        ]
        verify(rows)
        for case in ["empty", "interruption", "clock", "terminal", "plan", "orphan"]:
            bad = deepcopy(rows)
            if case == "empty":
                for e in bad:
                    if e["command"] == "upload":
                        e.update(params={"points": []}, confirmed=0)
            if case == "plan":
                for e in bad:
                    if e["command"] == "start" and "points" in e["params"]:
                        e["params"]["points"][0]["alt"] = 12
            if case == "clock":
                bad[-1]["at"] = "2001-01-01T00:00:00+00:00"
            if case == "terminal":
                bad[-1]["observed_phase"] = "FLIGHT"
            if case == "orphan":
                bad.pop(-2)
            if case == "interruption":
                bad.insert(
                    -2, {**bad[-3], "command": "emergency-rtl", "result": "UNCONFIRMED"}
                )
            with self.subTest(case=case), self.assertRaises(ValueError):
                verify(bad)

    def test_no_ack_no_confirmation(self):
        self.unlock()
        with self.r.cv:
            with self.assertRaisesRegex(Refusal, "timeout"):
                self.r.send_cmd(self.r.generation, 400, [1], 0.02)
            with self.assertRaisesRegex(Refusal, "No telemetry confirmation"):
                self.r.confirm(
                    self.r.generation,
                    (clock() - 9, self.r.rx.hb_serial),
                    "MAV_RESULT_ACCEPTED",
                    True,
                )

    def test_bounds_default_altitude_and_airborne_disarm(self):
        self.unlock()
        self.feed(
            self.hb(True), self.p.param_value_encode(b"MIS_TAKEOFF_ALT", 2.5, 9, 1, 0)
        )
        for x in [True, 0, 31, -1, float("nan"), "5", float("inf")]:
            self.assertEqual(self.call("takeoff", {"altitude_m": x})[0], 422)
        self.reply = lambda m: self.feed(self.ack(m), self.hb(True, 2), self.ext(2))
        self.assertEqual(self.call("takeoff")[0], 200)
        self.assertAlmostEqual(self.sent[-1].param7, 490.7, 3)
        self.assertEqual(self.call("disarm")[0], 409)
        self.assertEqual(self.sent[-1].command, 22)

    def test_two_step_single_use_force_disarm(self):
        self.unlock()
        self.feed(self.hb(True), self.ext(2))
        self.assertEqual(self.call("kill", {"phrase": "KILL MOTORS"})[0], 403)
        self.assertEqual(self.call("prepare-kill")[0], 422)

        def prepare():
            return self.call("prepare-kill", {"accept_crash": True})[1]["challenge"]

        challenge = prepare()
        self.assertEqual(
            self.call("kill", {"challenge": challenge, "phrase": "wrong"})[0], 403
        )
        self.assertEqual(
            self.call("kill", {"challenge": challenge, "phrase": "KILL MOTORS"})[0], 403
        )
        payload = {"challenge": prepare(), "phrase": "KILL MOTORS"}
        self.reply = lambda m: self.feed(self.ack(m), self.hb())
        self.assertEqual(self.call("kill", payload)[0], 200)
        self.assertEqual((self.sent[-1].param1, self.sent[-1].param2), (0, 21196))
        self.assertEqual(self.call("kill", payload)[0], 403)
        self.assertNotIn("KILL MOTORS", (self.root / "commands.jsonl").read_text())

    def test_emergency_preempts_every_upload_and_active_mission(self):
        self.unlock()
        for action, mode, command in [
            ("hold", 3, 176),
            ("land", 6, 21),
            ("rtl", 5, 20),
        ]:
            self.feed(self.hb(True), self.ext(2), self.pos())
            entered = Event()

            def respond(m, entered=entered, mode=mode):
                if m.get_type() == "MISSION_COUNT":
                    self.feed(self.p.mission_request_int_encode(GCS, COMPONENT, 0))
                if m.get_type() == "MISSION_ITEM_INT":
                    entered.set()
                if m.get_type() == "COMMAND_LONG":
                    self.feed(self.ack(m), self.hb(True, mode))

            self.reply = respond
            interrupted = []
            t = Thread(
                target=lambda interrupted=interrupted: interrupted.append(
                    self.call("upload", {"points": POINTS})
                )
            )
            t.start()
            self.assertTrue(entered.wait(1))
            self.feed(self.hb(True, 4))
            self.assertEqual(self.call("emergency-" + action)[0], 200)
            t.join(1)
            self.assertEqual(interrupted[0][0], 409)
            self.assertEqual(self.sent[-2].get_type(), "MISSION_ACK")
            self.assertEqual(self.sent[-2].type, 15)
            self.assertEqual(self.sent[-1].command, command)
            self.assertIsNone(self.r.uploaded)
            self.assertIsNone(self.r.active)

    def test_upload_readback_and_replaced_plan(self):
        self.unlock()
        self.feed(self.hb(True), self.ext(2))
        self.assertEqual(
            self.call("upload", {"points": [POINTS[0], dict(POINTS[-1], lat=0)]})[0],
            422,
        )
        items = []
        changed = True

        def respond(m):
            name = m.get_type()
            if name == "MISSION_COUNT":
                self.feed(self.p.mission_request_int_encode(GCS, COMPONENT, 0))
            elif name == "MISSION_ITEM_INT":
                items.append(m)
                self.feed(
                    self.p.mission_request_int_encode(GCS, COMPONENT, m.seq + 1)
                    if m.seq < 2
                    else self.p.mission_ack_encode(GCS, COMPONENT, 0)
                )
            elif name == "MISSION_REQUEST_LIST":
                self.feed(self.p.mission_count_encode(GCS, COMPONENT, 3))
            elif name == "MISSION_REQUEST_INT":
                i = items[m.seq]
                i.target_system = GCS
                i.target_component = COMPONENT
                if changed:
                    i.x += 600
                self.feed(i)
            elif name == "COMMAND_LONG":
                self.feed(self.ack(m), self.hb(True, 4))

        self.reply = respond
        payload = {"points": POINTS}
        self.assertEqual(self.call("upload", payload)[1]["ack"], "MAV_MISSION_ACCEPTED")
        self.assertEqual(self.call("start", payload)[0], 409)
        self.assertFalse(any(m.get_type() == "COMMAND_LONG" for m in self.sent))
        changed = False
        items.clear()
        self.assertEqual(self.call("upload", payload)[0], 200)
        self.assertEqual(self.call("start", payload)[1]["confirmed"], "Mission")
        m = self.sent[-1]
        self.assertEqual((m.command, m.param1, m.param2, m.param3), (176, 1, 4, 4))
        for action in ["pause", "abort"]:
            self.reply = lambda m: self.feed(self.ack(m), self.hb(True, 3))
            self.assertEqual(self.call(action)[1]["confirmed"], "Hold")
            msg = self.sent[-1]
            self.assertEqual(
                (msg.command, msg.param1, msg.param2, msg.param3), (176, 1, 4, 3)
            )
        self.assertIsNone(self.r.uploaded)

    def test_no_mission_packet_until_airborne_hold(self):
        self.unlock()
        for mode, landed in ((2, 2), (2, 3), (3, 1), (3, 0), (4, 2)):
            self.feed(self.hb(True, mode), self.ext(landed), self.pos())
            status, body = self.call("upload", {"points": POINTS})
            self.assertEqual(status, 409)
            self.assertIn("Hold", body["detail"])
            self.assertFalse(
                [m for m in self.sent if m.get_type().startswith("MISSION_")]
            )
        position = self.p.heartbeat_encode(2, 12, 129, 3 << 16, 4)
        self.feed(position, self.ext(2), self.pos())
        self.assertEqual(self.call("upload", {"points": POINTS})[0], 409)
        self.assertFalse([m for m in self.sent if m.get_type().startswith("MISSION_")])

    def test_interrupt_before_first_request_never_sends_ack(self):
        self.unlock()
        self.feed(self.hb(True), self.ext(2), self.pos())
        waiting = Event()

        def respond(m):
            if m.get_type() == "MISSION_COUNT":
                waiting.set()
            elif m.get_type() == "COMMAND_LONG":
                self.feed(self.ack(m), self.hb(True))

        self.reply = respond
        out = []
        worker = Thread(
            target=lambda: out.append(self.call("upload", {"points": POINTS}))
        )
        worker.start()
        self.assertTrue(waiting.wait(1))
        self.assertEqual(self.call("emergency-hold")[0], 200)
        worker.join(2)
        self.assertEqual(out[0][0], 409)
        self.assertEqual(
            [m.get_type() for m in self.sent if m.get_type().startswith("MISSION_")],
            ["MISSION_COUNT"],
        )

    def test_sender_stops_independently_on_stale_heartbeat_or_expired_lease(self):
        self.unlock()
        t = self.r.hb_sent
        self.r.heartbeat(t + 3.1)
        self.assertEqual(len(self.sent), 1)
        self.feed(self.hb(), at=t + 1)
        self.r.until = t + 1.1
        self.r.heartbeat(t + 1.2)
        self.assertEqual(len(self.sent), 1)

    def test_px4_partner_and_transfer_state(self):
        self.unlock()
        self.feed(self.hb(True), self.ext(2), self.pos())
        stored = []
        state = "IDLE"
        trace = []

        def respond(m):
            nonlocal state
            name = m.get_type()
            self.assertEqual(
                (m.get_srcSystem(), m.get_srcComponent()), (GCS, COMPONENT)
            )
            self.assertEqual((m.target_system, m.target_component), (1, 1))
            if name == "COMMAND_LONG":
                self.assertEqual(state, "IDLE")
                self.feed(self.ack(m), self.hb(True, 4))
                return
            self.assertEqual(m.mission_type, mav.MAV_MISSION_TYPE_MISSION)
            trace.append(name)
            if name == "MISSION_COUNT":
                self.assertEqual(state, "IDLE")
                state = "GETLIST"
                # Stale success, wrong target component (including broadcast),
                # unsupported plan type and a request from a foreign component.
                self.feed(
                    self.p.mission_ack_encode(GCS, COMPONENT, 0),
                    self.p.mission_request_int_encode(GCS, 0, 0),
                    self.p.mission_request_int_encode(GCS, COMPONENT + 1, 0),
                    self.p.mission_request_int_encode(GCS + 1, COMPONENT, 0),
                    self.p.mission_request_int_encode(GCS, COMPONENT, 0, 1),
                    self.p.mission_request_int_encode(GCS, COMPONENT, 2),
                )
                for sid, comp in [(1, 42), (2, 1)]:
                    foreign = mav.MAVLink(None, srcSystem=sid, srcComponent=comp)
                    self.r.rx.ingest(
                        foreign.mission_request_int_encode(GCS, COMPONENT, 0).pack(
                            foreign
                        ),
                        PEER,
                    )
                self.assertFalse(self.r.replies)
                self.feed(self.p.mission_request_int_encode(GCS, COMPONENT, 0))
            elif name == "MISSION_ITEM_INT":
                self.assertEqual(state, "GETLIST")
                self.assertEqual(m.seq, len(stored))
                stored.append(m)
                if m.seq < 2:
                    self.feed(
                        self.p.mission_request_int_encode(GCS, COMPONENT, m.seq + 1)
                    )
                else:
                    state = "IDLE"
                    self.feed(
                        self.p.mission_ack_encode(GCS, 0, 1),
                        self.p.mission_ack_encode(GCS, COMPONENT, 1, 1),
                        self.p.mission_ack_encode(GCS, COMPONENT, 0),
                    )
            elif name == "MISSION_REQUEST_LIST":
                self.assertEqual(state, "IDLE")
                state = "SENDLIST"
                self.feed(
                    self.p.mission_ack_encode(GCS, COMPONENT, 0),
                    self.p.mission_count_encode(GCS, 0, 77),
                    self.p.mission_count_encode(GCS, COMPONENT, 3),
                )
            elif name == "MISSION_REQUEST_INT":
                self.assertEqual(state, "SENDLIST")
                i = stored[m.seq]
                i.target_system, i.target_component = GCS, COMPONENT
                if m.seq:
                    self.feed(stored[m.seq - 1])
                self.feed(i)
            else:
                self.assertEqual(name, "MISSION_ACK")
                self.assertEqual(state, "SENDLIST")
                self.assertEqual(m.type, mav.MAV_MISSION_ACCEPTED)
                state = "IDLE"

        self.reply = respond
        for op in ["upload", "start"]:
            self.assertEqual(self.call(op, {"points": POINTS})[0], 200)
        self.assertEqual(
            trace,
            ["MISSION_COUNT"]
            + ["MISSION_ITEM_INT"] * 3
            + ["MISSION_REQUEST_LIST"]
            + ["MISSION_REQUEST_INT"] * 3
            + ["MISSION_ACK"],
        )
        self.assertEqual(state, "IDLE")

    def test_rejection_does_not_generate_a_second_ack(self):
        self.unlock()
        self.feed(self.hb(True), self.ext(2), self.pos())
        self.reply = lambda m: self.feed(self.p.mission_ack_encode(GCS, COMPONENT, 1))
        self.assertEqual(self.call("upload", {"points": POINTS})[0], 409)
        self.assertEqual(
            [m.get_type() for m in self.sent if m.get_type().startswith("MISSION_")],
            ["MISSION_COUNT"],
        )

    def prepare_start(self):
        self.unlock()
        self.feed(self.hb(True), self.ext(2), self.pos())
        self.r.uploaded = POINTS

    def test_start_denial_and_timeout_never_switch_modes_again(self):
        self.prepare_start()
        for code in [
            mav.MAV_RESULT_DENIED,
            mav.MAV_RESULT_TEMPORARILY_REJECTED,
            mav.MAV_RESULT_UNSUPPORTED,
        ]:
            self.feed(self.hb(True), self.ext(2), self.pos())
            self.reply = lambda m, code=code: self.feed(self.ack(m, code))
            with patch.object(self.r, "verify_plan") as readback:
                status, result = self.call("start", {"points": POINTS})
            self.assertEqual(status, 409)
            self.assertIn("MAV_CMD_DO_SET_MODE (176)", result["detail"])
            self.assertEqual(readback.call_count, 1)
        self.assertEqual(
            [m.command for m in self.sent if m.get_type() == "COMMAND_LONG"],
            [176, 176, 176],
        )
        with (
            patch.object(self.r, "verify_plan"),
            patch.object(
                self.r, "send_cmd", side_effect=Refusal("timeout", 504, "TIMEOUT")
            ) as send,
        ):
            self.assertEqual(self.call("start", {"points": POINTS})[0], 504)
            self.assertEqual(send.call_count, 1)

    def test_expired_failsafe_values_and_exception_masks(self):
        t = clock()
        self.feed(
            self.p.param_value_encode(b"COM_DLL_EXCEPT", 2, 9, 1, 0),
            self.p.param_value_encode(b"COM_DL_LOSS_T", 1, 9, 1, 0),
            at=t,
        )
        self.assertIn("COM_DLL_EXCEPT=2", " ".join(self.r.status(t)["warnings"]))
        self.assertIn("COM_DL_LOSS_T=1", " ".join(self.r.status(t)["warnings"]))
        self.r.parameter_times["COM_DLL_EXCEPT"] = t - 26
        self.r.tick(t)
        self.assertNotIn("COM_DLL_EXCEPT", self.r.params)
        self.assertIn("COM_DLL_EXCEPT", " ".join(self.r.status(t)["warnings"]))

    def test_reordered_heartbeat_cannot_confirm_new_state(self):
        self.unlock()
        t = clock()
        watermark = self.r.rx.hb_serial
        stale = self.hb(True).pack(self.p)
        self.p.seq = (self.p.seq + 1) % 256
        self.feed(self.hb(False))
        with self.r.cv:
            self.r.rx.ingest(stale, PEER)
            with self.assertRaisesRegex(Refusal, "No telemetry"):
                self.r.confirm(
                    self.r.generation, (t - 8, watermark), "MAV_RESULT_ACCEPTED", True
                )

    def test_heartbeat_lease_link_and_autonomy_timeout(self):
        self.unlock()
        with self.r.cv:
            t = self.r.hb_sent
            self.r.heartbeat(t + 0.95)
            self.r.heartbeat(t + 1.01)
            self.assertEqual(len(self.sent), 2)
            self.feed(self.hb(True, 4), at=t + 2)
            self.r.params["NAV_DLL_ACT"] = 0
            self.assertIn(
                "Autonomy timeout", " ".join(self.r.status(t + 7)["warnings"])
            )
            self.assertIn(
                "NAV_DLL_ACT disabled", " ".join(self.r.status(t + 7)["warnings"])
            )
            self.r.params["NAV_DLL_ACT"] = 2
            self.assertNotIn(
                "NAV_DLL_ACT disabled", " ".join(self.r.status(t + 7)["warnings"])
            )
            self.r.tick(t + 6)
            self.assertIsNone(self.r.lease)
            self.assertIsNone(self.r.rx.peer)
            self.feed(self.hb())
            self.unlock()
            self.r.until = 0
            self.r.tick(clock())
            self.assertIsNone(self.r.lease)

    def test_optional_gazebo_and_default_fastapi(self):
        with patch.dict(
            os.environ, MARE_ENABLE_CONTROL="", MARE_CONTROL_TOKEN="", MARE_UDP_PORT="0"
        ):
            from backend import app

            with TestClient(
                app.app, base_url="http://localhost", client=("127.0.0.1", 12345)
            ) as client:
                self.assertEqual(
                    client.get(
                        "/telemetry", headers={"Origin": "https://outside.invalid"}
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    client.get(
                        "/telemetry", headers={"Host": "outside.invalid"}
                    ).status_code,
                    403,
                )
                self.assertEqual(client.get("/health").status_code, 200)
                self.assertEqual(
                    client.post("/v1/control/arm", json={}).status_code, 404
                )
                if app.Node is None:
                    self.assertEqual(client.get("/camera/stream").status_code, 503)
        self.assertTrue({1, 147, 241, 291, 36} <= set(STREAMS))

    def sys(self, ca, mv=16000):
        return self.p.sys_status_encode(0, 0, 0, 0, mv, ca, 50, 0, 0, 0, 0, 0, 0)

    def battery(self, ca):
        return self.p.battery_status_encode(
            0, 0, 0, 32767, [15500] + [65535] * 9, ca, -1, -1, 50
        )

    def test_battery_source_fallback_and_missing(self):
        cache = Cache()
        for i, (msg, expected) in enumerate(
            [
                (self.sys(-1), None),
                (self.battery(-1), None),
                (self.sys(800), 8),
                (self.battery(251), 2.51),
                (self.sys(-1), 2.51),
                (self.battery(-1), None),
                (self.sys(0), 0),
            ]
        ):
            self.feed(msg)
            decode(cache, i / 10, msg, {})
            self.assertEqual(cache.snapshot(i / 10).current_a, expected)
            self.assertEqual(
                self.r.snapshot()["vehicle"]["telemetry"]["current_a"], expected
            )
        self.assertIsNone(cache.snapshot(3).current_a)
        self.assertEqual(self.r.snapshot()["vehicle"]["telemetry"]["voltage_v"], 15.5)

    def test_live_baseline_persistence_and_no_poll_counting(self):
        for index, phase in enumerate(["FLIGHT", "HOVER"]):
            base = clock() + index * 6
            self.feed(self.hb(True), self.ext(2), self.pos(), at=base)
            with patch("backend.runtime.clock", return_value=base):
                self.assertEqual(
                    self.r.calibration({"action": "record", "phase": phase})[0], 200
                )
            for i in range(1, 19):
                t = base + i * 0.25
                self.feed(
                    self.hb(True),
                    self.ext(2),
                    self.pos(),
                    self.p.vibration_encode(i, 0.01, 0, 0, 0, 0, 0),
                    self.sys(200 + i * 10, 16000 - i * 10),
                    self.p.vfr_hud_encode(0, 0, 0, 30 + i, 0, 0),
                    at=t,
                )
                self.r.rx.cache.put(t, **{f"#{k}": 3000 + i * 100 for k in range(4)})
                self.r.sample(t)
                self.r.sample(t + 0.01)
            self.assertEqual(len(self.r.record["v"]), 18)
            with patch("backend.runtime.clock", return_value=t):
                self.assertEqual(self.r.calibration({"action": "save"})[0], 200)
                self.r.rx.cache.values.pop(
                    "vibration_m_s2"
                )  # simulate reconnect before new readings
                self.r.rx.cache.values.pop("phase")
                self.r.loaded = None
                self.r.load()
                self.feed(self.p.vibration_encode(30, 0.01, 0, 0, 0, 0, 0), at=t - 0.1)
                for _ in range(3):
                    self.assertEqual(
                        self.r.snapshot()["vehicle"]["assessment"]["rules"][
                            "vibration"
                        ],
                        "UNKNOWN",
                    )
                self.feed(self.p.vibration_encode(31, 0.01, 0, 0, 0, 0, 0), at=t)
                a = self.r.snapshot()["vehicle"]["assessment"]
                for k in ("power", "vibration", "sag"):
                    self.assertEqual(a["rules"][k], "IN_RANGE", a)
                self.assertEqual(a["rules"]["propulsion"], "IN_RANGE")
                self.assertEqual(self.r.rx.monitor.phases[phase]["power"]["n"], 18)
                self.assertIn("date", self.r.rx.monitor.phases[phase]["power"])
        self.assertEqual(set(self.r.rx.monitor.phases), {"HOVER", "FLIGHT"})

    def test_esc_status_crc_and_rpm(self):
        import struct

        payload = struct.pack("<Q4i4f4fB", 10, 100, 200, 300, 400, *([0] * 8), 0)
        header = struct.pack("<BBBBBBBHB", 253, len(payload), 0, 0, 1, 1, 1, 291, 0)
        crc = mav.x25crc(header[1:] + payload + bytes([10])).crc
        packet = header + payload + struct.pack("<H", crc)
        from mare.adapters.live import mav as cli_mav

        self.assertEqual(cli_mav.MAVLink(None).parse_char(packet).rpm[3], 400)
        self.assertEqual(next(messages(packet)).get_type(), "ESC_STATUS")
        with self.r.cv:
            self.r.rx.ingest(packet, PEER)
            self.assertEqual(
                self.r.rx.cache.snapshot(clock()).rpm, (100, 200, 300, 400)
            )
            self.assertEqual(list(messages(packet[:-1] + bytes([packet[-1] ^ 1]))), [])

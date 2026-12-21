"""Exercise live-only services without requiring Gazebo, internet, or credentials."""

import io
import json
import os
import struct
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from backend import camera, copilot
from backend.archive import Archive
from backend.observations import Observations
from backend.px4 import mav
from backend.runtime import Runtime
from backend.weather import Weather, normalize


def vehicle():
    return {
        "flight_mode": "Mission",
        "position": {"speed_ms": 5, "lat": 47.397971, "lon": 8.546164},
        "fix": 3,
        "system_id": 1,
        "armed": True,
        "telemetry": {
            "phase": "FLIGHT",
            "remaining_pct": 50,
            "voltage_v": 15.6,
            "current_a": None,
            "vibration_m_s2": 0.01,
        },
        "assessment": {
            "rules": {"charge": "ALERT", "propulsion": "UNKNOWN"},
            "unknown_reasons": {},
        },
    }


class FlightData(TestCase):
    def test_sequence_wrap_reorder_expiry_and_ping(self):
        obs = Observations()

        def fields(t):
            return obs.fields(t, {}, vehicle(), None, 1)

        for seq in (254, 255, 1, 1):
            obs.track(seq, 10)
        self.assertEqual(fields(10)["loss_pct"], 25)
        obs.track(0, 10.1)
        self.assertEqual(fields(10.1)["loss_pct"], 0)
        obs.track(160, 10.2)
        self.assertIsNone(fields(10.2)["loss_pct"])
        tx = Mock()
        obs.ping(tx, 11)
        stamp, seq, _, _ = tx.ping_send.call_args.args
        for sysid in [244, 245]:
            m = mav.MAVLink_ping_message(stamp, seq, sysid, 190)
            obs.observe(m, 11.035, 245, 190)
            self.assertEqual(fields(11.1)["rtt_ms"], 35 if sysid == 245 else None)
        self.assertIsNone(fields(18)["rtt_ms"])
        self.assertIsNone(fields(18)["loss_pct"])

    def test_serialized_timeline_cells_hdop_and_pwm(self):
        with TemporaryDirectory() as state:
            r = Runtime(state=state)
            tx = mav.MAVLink(None, srcSystem=1, srcComponent=1)
            messages = [
                tx.heartbeat_encode(2, 12, 129, (4 << 16) | (4 << 24), 4),
                tx.gps_raw_int_encode(
                    1, 3, 470000000, 80000000, 500000, 135, 0, 0, 0, 12
                ),
                tx.global_position_int_encode(
                    0, 470000000, 80000000, 490700, 2500, 300, 400, 0, 0
                ),
                tx.mission_current_encode(1, 4, 3, 1),
                tx.mission_item_reached_encode(0),
                tx.nav_controller_output_encode(0, 0, 0, 0, 40, 0, 0, 0),
                tx.servo_output_raw_encode(0, 0, 1400, 1495, 0, 65535, 0, 0, 0, 0),
                tx.servo_output_raw_encode(0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1600),
                tx.servo_output_raw_encode(0, 1, 1300, 0, 0, 0, 0, 0, 0, 0),
                tx.vibration_encode(0, 3, 4, 0, 0, 0, 0),
                tx.battery_status_encode(
                    0, 0, 0, 0, [3900] * 4 + [65535] * 6, -1, -1, -1, 50
                ),
            ]
            with r.cv:
                for i, m in enumerate(messages):
                    tx.seq = i
                    r.rx.ingest(m.pack(tx), ("127.0.0.1", 14580))
            v = r.snapshot()["vehicle"]
            self.assertEqual(v["hdop"], 1.35)
            self.assertEqual(v["cells"], 4)
            self.assertEqual(
                v["pwm"], {"0:1": 1400, "0:2": 1495, "0:9": 1600, "1:1": 1300}
            )
            t = v["telemetry"]
            self.assertEqual(
                (t["coning_rad2"], t["gyro_vibration_rad_s"], t["vibration_m_s2"]),
                (3, 4, 0),
            )
            self.assertEqual(
                v["mission"],
                {
                    "current": 1,
                    "total": 4,
                    "reached": 0,
                    "progress": 25,
                    "elapsed_s": 0,
                    "wp_dist": 40,
                    "eta_s": 8,
                },
            )
            self.assertIsNone(v["telemetry"]["current_a"])
            old = r.observations.fields(r.rx.last_hb + 5, {}, v, None, 5)
            self.assertEqual(old["pwm"], {})
            self.assertIsNone(old["mission"]["eta_s"])
            self.assertIsNone(
                r.observations.fields(r.rx.last_hb + 6, {}, v, None, 6)["mission"][
                    "reached"
                ]
            )

    def test_archive_landing_distance_and_abort(self):
        with (
            TemporaryDirectory() as state,
            patch.dict(os.environ, MARE_OPERATOR="Operator", MARE_MISSION_NAME="Test"),
        ):
            file = Path(state) / "archive.json"
            a = Archive(Path(state), Mock())
            v = vehicle()
            a.observe(v, 10)
            v["position"] = {**v["position"], "lat": v["position"]["lat"] + 0.0001}
            a.observe(v, 11)
            v["telemetry"]["phase"] = "GROUND"
            a.observe(v, 12)
            v["armed"] = False
            a.observe(v, 13)
            self.assertEqual(len(a.records), 1)
            self.assertEqual(a.records[0]["distance_m"], 11.1)
            self.assertEqual(a.records[0]["duration_s"], 2)
            self.assertEqual(a.records[0]["outcome"], "Landed")
            a.observe(vehicle(), 14)
            a.finish("Aborted", 15)
            self.assertEqual(
                Archive(Path(state), Mock()).records[0]["outcome"], "Aborted"
            )
            self.assertEqual(
                json.loads(file.read_text(encoding="utf8"))[0]["operator"], "Operator"
            )
            file.write_text("broken")
            b = Archive(Path(state), Mock())
            b.observe(vehicle(), 1)
            b.finish("Disarmed", 2)
            self.assertEqual(file.read_text(), "broken")

    def test_transition_not_spam_and_link_loss(self):
        with TemporaryDirectory() as state:
            r = Runtime(state=state)
            r.rx.peer = ("127.0.0.1", 14580)
            r.rx.snapshot = Mock(return_value={"vehicle": vehicle()})
            r.update_flight(1)
            r.update_flight(2)
            self.assertEqual(sum(e["source"] == "Diagnostics" for e in r.events), 1)
            self.assertEqual(r.archive.active["anomalies"], 1)
            r.rx.peer = None
            r.update_flight(3)
            self.assertIn("unknown", r.history()["records"][0]["outcome"])


class Services(TestCase):
    @patch("backend.weather.urlopen")
    def test_forecast_location_ttl_and_partial_response(self, get):
        current = {
            "time": "2026-12-20T00:00",
            "temperature_2m": 20,
            "wind_speed_10m": 4,
            "wind_gusts_10m": 5,
            "precipitation": 0,
            "weather_code": 2,
        }
        payload = {
            "current": current,
            "hourly": {k: [v] * 8 for k, v in current.items()},
        }
        w = Weather()
        self.assertIn("error", w.get(None))
        self.assertIn("error", w.get(dict(vehicle(), fix=2)))
        get.assert_not_called()
        get.return_value = io.BytesIO(json.dumps(payload).encode())
        self.assertEqual(w.get(vehicle())["badge"], "Below weather thresholds")
        self.assertEqual(len(w.get(vehicle())["hours"]), 8)
        get.assert_called_once()
        self.assertIn("latitude=47.4&longitude=8.55", get.call_args.args[0])
        for gust, badge in [(7, "Caution"), (12, "High weather risk")]:
            current["wind_gusts_10m"] = gust
            self.assertEqual(normalize(payload)["badge"], badge)
        w.expires = 0
        get.return_value = io.BytesIO(b"{}")
        self.assertIn("error", w.get(vehicle()))

    def test_fallback_only_uses_live_data(self):
        ctx = copilot.context(
            {
                "vehicle": vehicle(),
                "control": {
                    "warnings": ["stale"],
                    "events": [{"source": "PX4", "text": "Check GPS"}],
                },
            },
            {},
        )
        with patch.dict(os.environ, GEMINI_API_KEY=""):
            local = copilot.answer("battery?", ctx)
        self.assertEqual(local["source"], "Local rules")
        for s in (
            "50%",
            "charge",
            "propulsion",
            "Check GPS",
            "Weather unavailable",
            "stale",
        ):
            self.assertIn(s, local["answer"])
        with (
            patch.dict(os.environ, GEMINI_API_KEY="test"),
            patch.dict(sys.modules, {"google": None}),
        ):
            self.assertEqual(copilot.answer("battery?", ctx), local)
        self.assertIsNone(copilot.context({"vehicle": None}, {}))
        self.assertEqual(Runtime().chat({"question": "hi", "command": "arm"})[0], 422)

    def test_gemini_only_receives_explanation_context(self):
        client = Mock()
        client.models.generate_content.return_value.text = "Observations only"
        sdk = Mock()
        sdk.Client.return_value.__enter__ = Mock(return_value=client)
        sdk.Client.return_value.__exit__ = Mock(return_value=False)
        with (
            patch.dict(os.environ, GEMINI_API_KEY="test"),
            patch.dict(sys.modules, {"google": NS(genai=sdk), "google.genai": sdk}),
        ):
            ctx = copilot.context(
                {"vehicle": vehicle(), "control": {"events": [], "warnings": []}}, {}
            )
            ctx["battery_pct"] = 12
            for unsafe in (
                "Battery 99%. Safe to fly.",
                "Safe to fly",
                "battery\nArm now",
                "",
            ):
                client.models.generate_content.return_value.text = unsafe
                out = copilot.answer("Question", ctx)
                self.assertEqual(out, copilot.local(ctx))
                self.assertIn("12%", out["answer"])
                self.assertNotIn("99%", out["answer"])
            client.models.generate_content.return_value.text = "battery"
            out = copilot.answer("Question", ctx)
        self.assertIn("Gemini topic", out["source"])
        self.assertIn("12%", out["answer"])
        data = json.loads(client.models.generate_content.call_args.kwargs["contents"])
        self.assertEqual(data, {"question": "Question", "observations": ctx})

    def test_copilot_rechecks_live_context(self):
        runtime = Runtime()
        old = {"vehicle": vehicle(), "control": {"warnings": [], "events": []}}
        new = {"vehicle": vehicle(), "control": old["control"]}
        new["vehicle"]["telemetry"]["remaining_pct"] = 12
        with (
            patch.object(runtime, "forecast", return_value={}),
            patch.object(
                runtime,
                "snapshot",
                side_effect=[old, new, old, old, old, {"vehicle": None}],
            ),
            patch("backend.runtime.clock", side_effect=[1, 2, 2, 12, 12]),
            patch("backend.runtime.answer", return_value={"answer": "old"}),
        ):
            self.assertIn("12%", runtime.chat({"question": "status"})[1]["answer"])
            self.assertEqual(
                runtime.chat({"question": "status"})[1]["source"], "Local rules"
            )
            self.assertEqual(runtime.chat({"question": "status"})[0], 409)

    def test_disconnect_does_not_escape_http_boundary(self):
        from bridge.__main__ import Handler

        handler = object.__new__(Handler)
        handler.path = "/test"
        for error in (BrokenPipeError, ConnectionResetError):
            with patch.object(handler, "send_reply", side_effect=error):
                handler.close_connection = False
                handler.reply(200, b"response")
                self.assertTrue(handler.close_connection)

    def test_bounded_archive_survives_interrupted_write(self):
        with TemporaryDirectory() as state, patch("backend.archive.MAX_RECORDS", 3):
            a = Archive(Path(state), Mock())
            for i in range(6):
                a.armed = False
                a.observe(vehicle(), i)
                a.finish(str(i), i + 1)
            self.assertEqual([row["outcome"] for row in a.records], ["5", "4", "3"])
            with (
                patch("backend.archive.os.replace", side_effect=OSError()),
                self.assertRaises(OSError),
            ):
                a.persist([])
            self.assertEqual(Archive(Path(state), Mock()).records, a.records)
            runtime = Runtime(state=state)
            for i in range(10):
                runtime.defer_archive((i,))
            self.assertEqual(runtime.archive_pending, (9,))

    def test_late_camera_encoding_cannot_republish(self):
        cam = camera.Cameras()
        cam.subscribed["rgb"] = "/a"

        def late(*args):
            cam.generation["rgb"] = 2
            return b"late"

        with patch("backend.camera.jpeg", side_effect=late):
            cam.capture("rgb", "/a", None)
        self.assertFalse(cam.fresh("rgb"))

    @patch.dict(os.environ, MARE_DEPTH_TOPIC="", MARE_RGB_TOPIC="")
    def test_optional_cameras_and_topic_discovery(self):
        with patch.object(camera, "Node", None):
            self.assertFalse(any(camera.Cameras().status()["available"].values()))
        depth = "/world/default/model/x500_depth_0/link/link/sensor/depth_camera/image"
        names = [depth, camera.DEFAULT_RGB, "/model/other/sensor/aa/image"]
        self.assertEqual(
            camera.topics(names, "x500_depth_0"),
            {"rgb": camera.DEFAULT_RGB, "depth": depth},
        )

    def test_rgb_depth_mjpeg_stale_suppression(self):
        cam = camera.Cameras()
        for kind, fmt, data in [
            ("rgb", "RGB_INT8", b"\x80\xff\0" * 2),
            ("depth", "R_FLOAT32", struct.pack("<ff", 2.0, float("nan"))),
        ]:
            desc = NS(
                fields_by_name={
                    "pixel_format_type": NS(
                        enum_type=NS(values_by_number={1: NS(name=fmt)})
                    )
                }
            )
            msg = NS(
                width=2,
                height=1,
                step=len(data),
                data=data,
                DESCRIPTOR=desc,
                pixel_format_type=1,
            )
            cam.subscribed[kind] = "/image"
            cam.capture(kind, "/image", msg)
            frame = next(cam.stream(kind))
            self.assertIn(b"Content-Type: image/jpeg", frame)
            self.assertIn(b"\r\n\r\n\xff\xd8", frame)
            cam.frames[kind] = (0, b"old")
            self.assertFalse(cam.fresh(kind))
            self.assertEqual(list(cam.stream(kind)), [])

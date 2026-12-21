"""Local-only contract tests. Prefer a local build, otherwise exercise the committed Pages ZIP."""

import http.client
import json
import re
import socket
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

base = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(base.parent))
from backend.control import STREAMS
from backend.px4 import Receiver, mav


def heartbeat(tx, autopilot=12, v1=False):
    return tx.heartbeat_encode(2, autopilot, 1, (4 << 16) | (3 << 24), 3).pack(
        tx, force_mavlink1=v1
    )


def tx(sid=1, comp=1):
    return mav.MAVLink(None, srcSystem=sid, srcComponent=comp)


def readings(t):
    return b"".join(
        m.pack(t)
        for m in [
            t.sys_status_encode(0, 0, 0, 0, 16100, 320, 23, 0, 0, 0, 0, 0, 0),
            t.gps_raw_int_encode(
                360000, 3, 472000000, 84700000, 502000, 0, 0, 0, 0, 11
            ),
            t.global_position_int_encode(
                10, 472000000, 84700000, 502000, 18750, 300, -400, 0, 12345
            ),
        ]
    )


class Frames(unittest.TestCase):
    def setUp(self):
        self.rx = Receiver()
        self.link = ("127.0.0.1", 12300)
        self.tx = tx()

    def send(self, data, ts=10, addr=None):
        self.rx.ingest(data, addr or self.link, ts)
        return self.rx.snapshot(ts)

    def test_latch_and_expiry(self):
        self.assertEqual(self.send(readings(self.tx))["state"], "waiting")
        for rejected in [
            heartbeat(tx(1, 42)),
            heartbeat(tx(), 3),
            b"bad",
            heartbeat(tx())[:-1] + b"X",
        ]:
            self.assertEqual(self.send(rejected)["state"], "waiting")
        self.assertEqual(self.send(heartbeat(self.tx))["state"], "connected")
        for foreign, peer in [
            (tx(2), self.link),
            (tx(1, 100), self.link),
            (tx(), ("127.0.0.1", 12301)),
        ]:
            self.assertIsNone(
                self.send(readings(foreign), 10.1, peer)["vehicle"]["position"]
            )
        self.send(readings(self.tx), 10.2)
        mid = self.rx.snapshot(12.8)["vehicle"]
        self.assertIsNone(mid["position"])
        self.assertIsNone(mid["telemetry"]["remaining_pct"])
        self.assertEqual(self.rx.snapshot(13.1)["state"], "lost")
        self.assertEqual(self.send(heartbeat(tx(2)), 13.2)["state"], "lost")
        self.assertIsNone(
            self.send(heartbeat(self.tx), 13.3, ("127.0.0.1", 12303))["vehicle"][
                "position"
            ]
        )

    def test_valid(self):
        for v1 in [True, False]:
            v = self.send(heartbeat(self.tx, v1=v1) + readings(self.tx))["vehicle"]
            self.assertEqual(
                v["position"],
                {
                    "lat": 47.2,
                    "lon": 8.47,
                    "relative_m": 18.75,
                    "amsl_m": 502,
                    "speed_ms": 5,
                    "heading_deg": 123.45,
                },
            )
            self.assertEqual(v["satellites"], 11)
            self.assertEqual(v["telemetry"]["current_a"], 3.2)
            self.assertEqual(v["telemetry"]["voltage_v"], 16.1)
            self.assertEqual(v["assessment"]["rules"]["charge"], "ALERT")
            self.assertEqual(v["assessment"]["rules"]["propulsion"], "UNKNOWN")
            self.assertEqual(v["flight_mode"], "Hold")

    def test_missing(self):
        t = self.tx
        self.send(heartbeat(t))
        v = self.send(
            b"".join(
                m.pack(t)
                for m in [
                    t.sys_status_encode(0, 0, 0, 0, 65535, -1, -1, 0, 0, 0, 0, 0, 0),
                    t.gps_raw_int_encode(0, 1, 0, 0, 0, 0, 0, 0, 0, 255),
                    t.global_position_int_encode(
                        0, 472000000, 84700000, 502000, 17500, 0, 0, 0, 65535
                    ),
                ]
            )
        )["vehicle"]
        self.assertIsNone(v["position"]["heading_deg"])
        self.assertIsNone(v["satellites"])
        self.assertTrue(
            all(
                v["telemetry"][k] is None
                for k in ("voltage_v", "current_a", "remaining_pct")
            )
        )
        self.assertEqual(v["assessment"]["coverage"], "0/5")


class Bridge(unittest.TestCase):
    def test_local_and_paired(self):
        archive = base / "dist/mare-px4.zip"
        if not archive.exists():
            archive = base.parent / "docs/mare-px4.zip"
        self.assertTrue(
            archive.is_file(),
            "Missing both bridge ZIPs. Run npm --prefix frontend run build and python frontend/script/bundle.py.",
        )
        with (
            TemporaryDirectory() as state,
            subprocess.Popen(
                [
                    sys.executable,
                    "-S",
                    str(archive),
                    "--test-ports",
                    "--state",
                    state,
                ],
                stdout=subprocess.PIPE,
            ) as child,
        ):
            try:
                line = child.stdout.readline()
                self.assertTrue(
                    line.startswith(b"{"),
                    "Test bridge failed to start. Rebuild the ZIP before testing.",
                )
                ports = json.loads(line)
                http_port, port = ports["http"], ports["udp"]
                self.assertGreater(http_port, 0)
                self.assertGreater(port, 0)

                def request(path="/v1/px4", method="GET", **headers):
                    client = http.client.HTTPConnection(
                        "127.0.0.1", http_port, timeout=2
                    )
                    client.request(method, path, headers=headers)
                    rep = client.getresponse()
                    body = rep.read()
                    client.close()
                    return rep.status, body, rep.headers

                status, html, _ = request("/")
                self.assertEqual(status, 200)
                key = re.search(rb'name="mare-session" content="([a-f0-9]+)"', html)[
                    1
                ].decode()
                self.assertEqual(request()[0], 401)
                self.assertEqual(request(Host="other.invalid")[0], 403)
                self.assertEqual(request(Origin="https://other.invalid")[0], 403)
                self.assertEqual(request("/arm", "POST")[0], 404)
                self.assertEqual(request("/__main__.py")[0], 404)
                for path in re.findall(rb'(/assets/[^"]+\.(?:js|css))"', html):
                    self.assertEqual(request(path.decode())[0], 200)
                site = "https://assmrn.github.io"
                viewer = {"X-Mare-Session": key}
                for path in ("/api/archive", "/api/weather", "/api/camera/status"):
                    self.assertEqual(request(path)[0], 401)
                    self.assertEqual(request(path, Origin=site, **viewer)[0], 403)
                    self.assertEqual(request(path, **viewer)[0], 200)
                self.assertEqual(
                    json.loads(request("/api/archive", **viewer)[1]), {"records": []}
                )
                self.assertEqual(
                    request("/api/copilot/chat", "POST", Origin=site, **viewer)[0], 403
                )
                self.assertEqual(request("/api/camera/rgb.mjpeg")[0], 401)
                code, _, headers = request(
                    method="OPTIONS",
                    Origin=site,
                    **{"Access-Control-Request-Method": "GET"},
                )
                self.assertEqual(code, 204)
                self.assertEqual(headers["Access-Control-Allow-Origin"], site)

                def snap():
                    status, body, headers = request(
                        Origin=site, **{"X-Mare-Session": key}
                    )
                    self.assertEqual(status, 200)
                    self.assertEqual(headers["Access-Control-Allow-Origin"], site)
                    return json.loads(body)

                initial = snap()
                self.assertEqual(initial["udp_port"], port)
                self.assertEqual(initial["state"], "waiting")
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as src:
                    src.sendto(heartbeat(tx()) + readings(tx()), ("127.0.0.1", port))
                    src.settimeout(2)
                    seen = []
                    px = tx()
                    for _ in range(24):
                        raw, addr = src.recvfrom(2048)
                        msg = mav.MAVLink(None).parse_char(raw)
                        self.assertIn(
                            msg.get_type(),
                            ["PARAM_REQUEST_READ", "COMMAND_LONG", "PING"],
                        )
                        if msg.get_type() == "COMMAND_LONG":
                            self.assertEqual(msg.command, 511)
                            seen.append(int(msg.param1))
                            px.seq = (px.seq + 1) % 256
                            src.sendto(
                                px.command_ack_encode(511, 0, 0, 0, 245, 190).pack(px),
                                addr,
                            )
                            if len(seen) == len(STREAMS):
                                break
                    self.assertTrue({1, 24, 36, 62, 74, 147, 241, 291} <= set(seen))
                    self.assertFalse(snap()["control"]["enabled"])
                    for origin, expected in [
                        (site, 403),
                        (f"http://127.0.0.1:{http_port}", 403),
                    ]:
                        c = http.client.HTTPConnection(
                            "127.0.0.1", http_port, timeout=2
                        )
                        c.request(
                            "POST",
                            "/v1/control/arm",
                            "{}",
                            {
                                "Origin": origin,
                                "Content-Type": "application/json",
                                "Authorization": "Bearer " + key,
                            },
                        )
                        self.assertEqual(c.getresponse().status, expected)
                        c.close()
                    self.assertEqual(snap()["vehicle"]["satellites"], 11)
            finally:
                child.terminate()
                child.wait(5)


if __name__ == "__main__":
    unittest.main()

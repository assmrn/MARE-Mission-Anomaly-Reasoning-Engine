"""Run with python3 mare-px4.zip in the same OS/WSL distribution as SITL."""

import argparse
import json
import os
import secrets
import sys
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

if sys.version_info < (3, 11):  # noqa: UP036 - standalone zip skips pip version checks
    sys.exit("MARE requires Python 3.11 or newer.")
from backend.camera import MIME
from backend.runtime import Runtime

PUBLIC = "https://assmrn.github.io"
HOST = "127.0.0.1"
HTTP_PORT = 8765
ENDPOINT = "/v1/px4"


class Handler(BaseHTTPRequestHandler):
    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True

    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(4)

    def reply(self, code, body=b"", mime="text/plain"):
        try:
            self.send_reply(code, body, mime)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True

    def send_reply(self, code, body, mime):
        self.send_response(code)
        if self.path == "/" and code == 200:
            self.send_header(
                "Set-Cookie",
                f"mare_frames={self.server.frame_key}; Path=/api/camera/; HttpOnly; SameSite=Strict",
            )
        if self.path == ENDPOINT and self.headers.get("Origin") == PUBLIC:
            self.send_header("Access-Control-Allow-Origin", PUBLIC)
            self.send_header("Access-Control-Allow-Methods", "GET")
            self.send_header("Access-Control-Allow-Headers", "X-Mare-Session")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Vary", "Origin")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def allowed(self):
        return self.headers.get("Host") in self.server.hosts and self.headers.get(
            "Origin"
        ) in (
            None,
            PUBLIC,
            *("http://" + host for host in self.server.hosts),
        )

    def do_OPTIONS(self):
        if (
            not self.allowed()
            or self.path != ENDPOINT
            or self.headers.get("Access-Control-Request-Method") != "GET"
        ):
            return self.reply(403)
        self.reply(204)

    def viewer(self):
        key = self.headers.get("X-Mare-Session", "")
        return key.isascii() and secrets.compare_digest(key, self.server.session)

    def stream(self, kind):
        cookies = self.headers.get("Cookie", "").split("; ")
        if not self.viewer() and not any(
            secrets.compare_digest(
                c.encode(), ("mare_frames=" + self.server.frame_key).encode()
            )
            for c in cookies
        ):
            return self.reply(401)
        if self.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none"):
            return self.reply(403)
        cam = self.server.runtime.camera
        if not cam.status()["available"][kind]:
            return self.reply(503)
        self.send_response(200)
        self.send_header("Content-Type", MIME)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.end_headers()
        try:
            for frame in cam.stream(kind):
                self.wfile.write(frame)
        except OSError:
            pass

    def do_GET(self):
        if not self.allowed():
            return self.reply(403)
        if self.path == ENDPOINT:
            key = self.headers.get("X-Mare-Session", "")
            if not key.isascii() or not secrets.compare_digest(
                self.server.session, key
            ):
                return self.reply(401)
            data = self.server.runtime.snapshot()
            return self.reply(
                200, json.dumps(data, allow_nan=False).encode(), "application/json"
            )
        if self.headers.get("Origin") == PUBLIC:
            return self.reply(403)
        if self.path in ("/api/camera/rgb.mjpeg", "/api/camera/depth.mjpeg"):
            return self.stream(self.path.rsplit("/", 1)[1].split(".")[0])
        routes = {
            "/api/weather": self.server.runtime.forecast,
            "/api/archive": self.server.runtime.history,
            "/api/camera/status": self.server.runtime.camera.status,
        }
        if self.path in routes:
            if not self.viewer():
                return self.reply(401)
            data = routes[self.path]()
            return self.reply(
                200, json.dumps(data, allow_nan=False).encode(), "application/json"
            )
        file = self.server.files.get(self.path)
        if not file:
            return self.reply(404)
        self.reply(200, *file)

    def do_POST(self):
        host = self.headers.get("Host", "")
        if host not in self.server.hosts or self.headers.get("Origin") not in (
            None,
            "http://" + host,
        ):
            return self.reply(403)
        if not self.path.startswith("/v1/control/") and self.path not in (
            "/v1/calibrate",
            "/api/copilot/chat",
        ):
            return self.reply(404)
        if self.headers.get_content_type() != "application/json" or self.headers.get(
            "Transfer-Encoding"
        ):
            return self.reply(415)
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n <= 0 or n > 32768:
                return self.reply(413)
            p = json.loads(self.rfile.read(n))
            json.dumps(p, allow_nan=False)
        except (ValueError, RecursionError, OverflowError):
            return self.reply(400)
        if self.path in ("/v1/calibrate", "/api/copilot/chat"):
            if not self.viewer():
                return self.reply(401)
            fn = (
                self.server.runtime.calibration
                if self.path == "/v1/calibrate"
                else self.server.runtime.chat
            )
            status, data = fn(p)
        else:
            status, data = self.server.runtime.dispatch(
                self.path.removeprefix("/v1/control/"),
                p,
                self.headers.get("Authorization", ""),
                self.headers.get("X-Mare-Lease", ""),
            )
        self.reply(
            status, json.dumps(data, allow_nan=False).encode(), "application/json"
        )


def main():
    parser = argparse.ArgumentParser(description="MARE local PX4 SITL console")
    parser.add_argument("--udp-port", type=int, default=14540)
    parser.add_argument(
        "--enable-control",
        action="store_true",
        help="Allow authenticated local PX4 SITL commands after operator unlock",
    )
    parser.add_argument("--state", help="Private audit and baseline directory")
    parser.add_argument("--test-ports", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.test_ports and args.enable_control:
        parser.error("The isolated test bridge is read-only")
    if not 1 <= args.udp_port <= 65535:
        parser.error("invalid UDP port")
    token = (
        (os.getenv("MARE_CONTROL_TOKEN", "").strip() or secrets.token_urlsafe(32))
        if args.enable_control
        else None
    )
    if token and (len(token) < 24 or not token.isascii() or not token.isprintable()):
        parser.error("Use a random ASCII control token with at least 24 characters")
    runtime = Runtime(0 if args.test_ports else args.udp_port, args.state, token)
    try:
        runtime.start()
    except OSError as e:
        sys.exit(f"UDP {args.udp_port} unavailable. Use 14540 with QGC on 14550. {e}")
    try:
        try:
            server = ThreadingHTTPServer(
                (HOST, 0 if args.test_ports else HTTP_PORT), Handler
            )
        except OSError as err:
            sys.exit(
                f"Cannot open the console on localhost:{HTTP_PORT}. Is MARE already running? {err}"
            )
        with server, zipfile.ZipFile(sys.argv[0]) as bundle:
            port = server.server_port
            server.hosts = {f"{name}:{port}" for name in ("localhost", HOST)}
            server.runtime = runtime
            server.session = secrets.token_hex(12)
            server.frame_key = secrets.token_hex(24)
            server.files = {}
            index = bundle.read("dist/index.html").replace(
                b"<head>",
                b'<head><meta name="mare-session" content="'
                + server.session.encode()
                + b'">',
            )
            server.files["/"] = (index, "text/html; charset=utf-8")
            for name in bundle.namelist():
                if name.startswith("dist/assets/") and name.endswith((".css", ".js")):
                    server.files[name[4:]] = (
                        bundle.read(name),
                        "text/css" if name.endswith(".css") else "text/javascript",
                    )
            if args.test_ports:
                # Both sockets remain bound while the test client learns their ports.
                print(json.dumps({"http": port, "udp": runtime.rx.port}), flush=True)
            else:
                print(
                    f"Open http://localhost:{HTTP_PORT}/ in your browser. Locked by default. SITL only."
                )
                print(
                    f"Optional public console pairing code (keep private): {server.session}"
                )
                print(
                    f"Waiting for a PX4 heartbeat on {HOST}:{args.udp_port} (UDP). Ctrl+C to stop.",
                    flush=True,
                )
            if token:
                print(
                    "Local SITL control is LOCKED. In Settings use "
                    + (
                        "your MARE_CONTROL_TOKEN"
                        if os.getenv("MARE_CONTROL_TOKEN", "").strip()
                        else "this private control token: " + token
                    ),
                    flush=True,
                )
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
    finally:
        runtime.close()


if __name__ == "__main__":
    main()

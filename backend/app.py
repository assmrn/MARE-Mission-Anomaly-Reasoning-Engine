"""Optional local ASGI integration. Run instead of the standalone console."""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager

from fastapi import (
    APIRouter,
    FastAPI,
    Header,
    HTTPException,
    Request,
)
from fastapi.responses import JSONResponse, StreamingResponse

from .camera import MIME
from .control import mount
from .runtime import Runtime

try:
    from gz.msgs10.image_pb2 import Image as GzImage
    from gz.transport13 import Node
except (ImportError, OSError):
    Node = GzImage = None


@asynccontextmanager
async def lifespan(app):
    token = (
        os.environ.get("MARE_CONTROL_TOKEN", "").strip()
        if os.getenv("MARE_ENABLE_CONTROL") == "1"
        else None
    )
    if token and (len(token) < 24 or not token.isascii() or not token.isprintable()):
        raise ValueError("Use a strong local token (24+ ASCII characters)")
    runtime = Runtime(
        int(os.getenv("MARE_UDP_PORT", "14540")), os.getenv("MARE_STATE"), token
    )
    # The ASGI and standalone servers use the same dedicated UDP and GCS workers.
    runtime.start()
    app.state.runtime = runtime
    try:
        yield
    finally:
        await asyncio.to_thread(runtime.close)


app = FastAPI(lifespan=lifespan)
commands = APIRouter()


@app.middleware("http")
async def loopback(request: Request, call_next):
    host = request.headers.get("host", "")
    if (
        not request.client
        or request.client.host not in ("127.0.0.1", "::1")
        or request.url.hostname not in ("localhost", "127.0.0.1", "::1")
        or request.headers.get("origin") not in (None, "http://" + host)
    ):
        return JSONResponse({"detail": "Local only"}, status_code=403)
    if request.method == "POST":
        try:
            size = int(request.headers.get("content-length", "0"))
        except ValueError:
            size = 0
        if not 0 < size <= 32768 or "transfer-encoding" in request.headers:
            return JSONResponse({"detail": "Invalid length"}, status_code=413)
    return await call_next(request)


@app.get("/health")
def health():
    return {"state": app.state.runtime.snapshot()["state"], "gazebo": Node is not None}


@app.get("/telemetry")
@app.get("/v1/px4")
def telemetry():
    return app.state.runtime.snapshot()


@commands.post("/v1/control/{action}")
def control(
    action: str,
    payload: dict,
    request: Request,
    authorization: str = Header(default=""),
    x_mare_lease: str = Header(default=""),
):
    if (
        not request.client
        or request.client.host not in ("127.0.0.1", "::1")
        or request.headers.get("origin")
        not in (None, "http://" + request.headers.get("host", ""))
    ):
        raise HTTPException(403, "Local only")
    code, data = app.state.runtime.dispatch(
        action, payload, authorization, x_mare_lease
    )
    return JSONResponse(data, status_code=code)


@commands.post("/v1/calibrate")
def calibration(payload: dict):
    code, data = app.state.runtime.calibration(payload)
    return JSONResponse(data, status_code=code)


@app.get("/api/archive")
def archive():
    return app.state.runtime.history()


@app.get("/api/weather")
def weather():
    return app.state.runtime.forecast()


# Non-actuating local endpoint. It is never mounted as a flight command.
def chat(payload: dict, request: Request):
    if (
        request.client is None
        or request.client.host not in ("127.0.0.1", "::1")
        or request.headers.get("origin")
        not in (None, "http://" + request.headers.get("host", ""))
    ):
        raise HTTPException(403, "Local only")
    code, data = app.state.runtime.chat(payload)
    return JSONResponse(data, status_code=code)


app.add_api_route("/api/copilot/chat", chat, methods=["POST"])


@app.get("/api/camera/status")
def cameras():
    return app.state.runtime.camera.status()


@app.get("/camera/stream")
@app.get("/api/camera/{kind}.mjpeg")
def camera(kind: str = "rgb"):
    cam = app.state.runtime.camera
    if kind not in ("rgb", "depth"):
        raise HTTPException(404)
    if not cam.status()["available"][kind]:
        raise HTTPException(503, "No recent Gazebo image")
    return StreamingResponse(
        cam.stream(kind), media_type=MIME, headers={"Cache-Control": "no-store"}
    )


@app.get("/reasoning")
def reasoning():
    v = app.state.runtime.snapshot()["vehicle"]
    return {"diagnostic_report": v["assessment"] if v else None}


mount(app, commands)

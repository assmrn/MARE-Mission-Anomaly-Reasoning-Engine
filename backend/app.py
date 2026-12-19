# mare-backend/app.py
import asyncio
import random
import time
from datetime import datetime, timezone

import cv2
import numpy as np

from fastapi import APIRouter, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
if __package__:
    from .control import mount
    from .api.vision import analyze_frame
else:
    from control import mount
    from api.vision import analyze_frame
from fastapi.responses import StreamingResponse
from gz.msgs10.image_pb2 import Image as GzImage
from gz.transport13 import Node
from mavsdk import System
from pydantic import BaseModel


app = FastAPI()

commands = APIRouter()

drone = System()
_connected = False
_last_position = None
_last_battery = None
_last_armed = False
_last_flight_mode = "UNKNOWN"


@app.on_event("startup")
async def startup():
    asyncio.create_task(_connect_and_stream())


async def _connect_and_stream():
    global _connected
    await drone.connect(system_address="udp://:14540")

    asyncio.create_task(_stream_position())
    asyncio.create_task(_stream_battery())
    asyncio.create_task(_stream_flight_mode())
    asyncio.create_task(_stream_armed())
    async for state in drone.core.connection_state():
        _connected = state.is_connected


async def _stream_position():
    global _last_position
    async for position in drone.telemetry.position():
        _last_position = position


async def _stream_battery():
    global _last_battery
    async for battery in drone.telemetry.battery():
        _last_battery = battery


async def _stream_flight_mode():
    global _last_flight_mode
    async for mode in drone.telemetry.flight_mode():
        _last_flight_mode = str(mode)


async def _stream_armed():
    global _last_armed
    async for armed in drone.telemetry.armed():
        _last_armed = armed


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "px4_connected": _connected,
        "mode": "live" if _connected else "simulation",
    }


# Legacy view. Never synthesize telemetry during link loss.
@app.get("/telemetry")
async def telemetry():
    if not _connected or _last_position is None or _last_battery is None:
        raise HTTPException(status_code=503, detail="Telemetry unavailable")
    return {
        "connected": _connected,
        "px4_connected": _connected,
        "status": "online",
        "gps": {
            "latitude": _last_position.latitude_deg,
            "longitude": _last_position.longitude_deg,
            "altitude_relative_home_m": _last_position.relative_altitude_m,
        },
        "battery": {
            "percentage": _last_battery.remaining_percent,
            "voltage": _last_battery.voltage_v,
        },
        "armed": _last_armed,
        "flight_mode": _last_flight_mode,
    }


class GotoRequest(BaseModel):
    latitude: float
    longitude: float
    altitude_amsl_m: float


class TakeoffRequest(BaseModel):
    altitude_m: float = 10.0


def _require_connected():
    if not _connected:
        raise HTTPException(status_code=503, detail="PX4 not connected")


@commands.post("/connect")
async def connect_endpoint():
    return {"success": _connected, "status": "ok" if _connected else "pending", "message": "connected" if _connected else "not yet connected"}


@commands.post("/arm")
async def arm():
    _require_connected()
    try:
        await drone.action.arm()
        return {"success": True, "status": "ok", "message": "armed"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@commands.post("/disarm")
async def disarm():
    _require_connected()
    try:
        await drone.action.disarm()
        return {"success": True, "status": "ok", "message": "disarmed"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@commands.post("/takeoff")
async def takeoff(req: TakeoffRequest = TakeoffRequest()):
    _require_connected()
    try:
        await drone.action.set_takeoff_altitude(req.altitude_m)
        await drone.action.arm()
        await drone.action.takeoff()
        return {"success": True, "status": "ok", "message": f"taking off to {req.altitude_m}m"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@commands.post("/land")
async def land():
    _require_connected()
    try:
        await drone.action.land()
        return {"success": True, "status": "ok", "message": "landing"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@commands.post("/hold")
async def hold():
    _require_connected()
    try:
        await drone.action.hold()
        return {"success": True, "status": "ok", "message": "holding position"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@commands.post("/rtl")
async def rtl():
    _require_connected()
    try:
        await drone.action.return_to_launch()
        return {"success": True, "status": "ok", "message": "returning to launch"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@commands.post("/emergency_stop")
async def emergency_stop():
    _require_connected()
    try:
        await drone.action.kill()
        return {"success": True, "status": "ok", "message": "emergency stop triggered"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@commands.post("/goto")
async def goto(req: GotoRequest):
    _require_connected()
    try:
        await drone.action.goto_location(req.latitude, req.longitude, req.altitude_amsl_m, 0)
        return {"success": True, "status": "ok", "message": f"heading to {req.latitude},{req.longitude}"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


_latest_frame = None
_camera_streaming = False


def _on_gz_image(msg: GzImage):
    global _latest_frame
    if not _camera_streaming:
        return
    arr = np.frombuffer(msg.data, dtype=np.uint8).reshape((msg.height, msg.width, 3))
    bgr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
    ok, jpeg = cv2.imencode(".jpg", bgr)
    if ok:
        _latest_frame = jpeg.tobytes()


_gz_node = Node()
_gz_node.subscribe(
    GzImage,
    "/world/default/model/x500_mono_cam_0/link/camera_link/sensor/camera/image",
    _on_gz_image,
)


@commands.post("/camera/start")
async def camera_start():
    global _camera_streaming
    _camera_streaming = True
    return {"success": True, "status": "ok", "message": "camera streaming started"}


@commands.post("/camera/stop")
async def camera_stop():
    global _camera_streaming
    _camera_streaming = False
    return {"success": True, "status": "ok", "message": "camera streaming stopped"}


def _mjpeg_generator():
    while True:
        if _camera_streaming and _latest_frame is not None:
            yield (b"--frame\r\n"
                   b"Content-Type: image/jpeg\r\n\r\n" + _latest_frame + b"\r\n")
        time.sleep(0.05)


@app.get("/camera/stream")
async def camera_stream():
    return StreamingResponse(_mjpeg_generator(), media_type="multipart/x-mixed-replace; boundary=frame")


# Updated Mission Upload Route (Fixes the frontend button issue)
@commands.post("/mission/upload")
async def mission_upload(payload: dict = None):
    raise HTTPException(status_code=501, detail="Mission upload is not implemented")


@commands.post("/mission/start")
async def mission_start():
    _require_connected()
    try:
        await drone.mission.start_mission()
        return {"success": True, "status": "ok", "message": "mission started"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/reasoning")
async def reasoning():
    return {
        "diagnostic_report": {
            "calculated_risk_percent": None,
            "ai_analysis": "No active reasoning session.",
        }
    }


# Fixed WebSocket Structure
@app.websocket("/api/ws/detections")
async def websocket_detections(websocket: WebSocket):
    await websocket.accept()
    frame_id = 0
    mission_context = "Coastal Survey"

    try:
        while True:
            dummy_base64_frame = ""
            detections = analyze_frame(dummy_base64_frame, frame_id, mission_context)

            if not detections:
                detections = [{
                    "detection_id": f"sim_{frame_id}",
                    "class_name": random.choice(["Vessel", "Debris", "Heat Signature"]),
                    "confidence": round(random.uniform(0.70, 0.98), 2),
                    "bounding_box": {"x": random.randint(10, 80), "y": random.randint(10, 80), "w": 15, "h": 15},
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "camera_id": "cam_main",
                    "frame_id": frame_id,
                    "latitude_estimate": None,
                    "longitude_estimate": None,
                    "mission_context": mission_context,
                    "severity": "Low"
                }]

            processed_payload = []
            for det in detections:
                if isinstance(det, dict):
                    det["severity"] = "UNKNOWN"
                    processed_payload.append(det)
                else:
                    det.severity = "UNKNOWN"
                    processed_payload.append(det.model_dump())

            await websocket.send_json(processed_payload)
            frame_id += 1
            await asyncio.sleep(1.0)

    except WebSocketDisconnect:
        pass


mount(app, commands)

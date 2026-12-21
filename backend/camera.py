"""Optional Gazebo Harmonic image transport. Never substitute synthetic frames."""

import io
import os
import subprocess
import threading
import time

try:
    from gz.msgs10.image_pb2 import Image as GzImage
    from gz.transport13 import Node
except (ImportError, OSError):
    Node = GzImage = None

MIME = "multipart/x-mixed-replace; boundary=frame"
DEFAULT_RGB = "/world/default/model/x500_depth_0/link/camera_link/sensor/IMX214/image"


def jpeg(msg, kind):
    import numpy as np
    from PIL import Image

    w, h = int(msg.width), int(msg.height)
    if not (1 <= w <= 4096 and 1 <= h <= 4096):
        raise ValueError("Invalid dimensions")
    enum = msg.DESCRIPTOR.fields_by_name["pixel_format_type"].enum_type
    fmt = enum.values_by_number[msg.pixel_format_type].name
    if kind == "depth":
        dtype = {"R_FLOAT32": "<f4", "L_INT16": "<u2", "L16": "<u2"}[fmt]
        step = msg.step or w * np.dtype(dtype).itemsize
        if step < w * np.dtype(dtype).itemsize:
            raise ValueError("Invalid depth stride")
        raw = np.ndarray(
            (h, w),
            dtype=dtype,
            buffer=msg.data,
            strides=(step, np.dtype(dtype).itemsize),
        )
        depth = raw if dtype == "<f4" else raw / 1000.0
        valid = np.isfinite(depth) & (depth > 0)
        values = np.zeros((h, w), dtype="uint8")
        values[valid] = 255 - np.clip(depth[valid] * 12, 0, 240).astype("uint8")
        image = Image.fromarray(values)
    else:
        order = {
            "RGB_INT8": "RGB",
            "BGR_INT8": "BGR",
            "RGBA_INT8": "RGBA",
            "BGRA_INT8": "BGRA",
        }[fmt]
        step = msg.step or w * len(order)
        if step < w * len(order):
            raise ValueError("Invalid RGB stride")
        image = Image.frombytes(
            "RGBA" if len(order) == 4 else "RGB", (w, h), msg.data, "raw", order, step
        ).convert("RGB")
    out = io.BytesIO()
    image.save(out, "JPEG", quality=79)
    return out.getvalue()


def topics(names, model):
    choices = {"rgb": [], "depth": []}
    for path in sorted(names):
        if (
            not path.startswith("/")
            or "/model/" in path
            and f"/model/{model}/" not in path
        ):
            continue
        tail = path.split("/sensor/")[-1].lower()
        if tail.endswith(
            ("/depth_camera", "/depth_image", "/depth_camera/image")
        ) or tail in {"depth_camera", "depth_camera/image", "depth_image"}:
            choices["depth"].append(path)
        elif tail.endswith("/image") and not any(
            x in tail for x in ("thermal", "segmentation", "depth_camera")
        ):
            choices["rgb"].append(path)
    rgb = DEFAULT_RGB.replace("x500_depth_0", model)
    if rgb in choices["rgb"]:
        choices["rgb"].insert(0, rgb)
    return {
        k: os.getenv(f"MARE_{k.upper()}_TOPIC")
        or (v[0] if v else rgb if k == "rgb" else "/depth_camera")
        for k, v in choices.items()
    }


class Cameras:
    def __init__(self):
        self.node = None
        self.lock = threading.Lock()
        self.subscribed = {}
        self.frames = {}
        self.last = {}
        self.generation = {}
        self.frame_lock = threading.Lock()
        self.scan = -100
        self.error = None
        self.stopped = False

    def capture(self, kind, path, msg, generation=None):
        if generation is None:
            generation = self.generation.get(kind, 0)
        if self.stopped or self.subscribed.get(kind) != path:
            return
        now = time.monotonic()
        if now - self.last.get(kind, -1) < 0.08:
            return
        self.last[kind] = now
        try:
            frame = jpeg(msg, kind)
            with self.frame_lock:
                if (
                    not self.stopped
                    and self.generation.get(kind, 0) == generation
                    and self.subscribed.get(kind) == path
                    and self.last.get(kind) == now
                ):
                    self.frames[kind] = (now, frame)
        except (
            ImportError,
            ValueError,
            TypeError,
            BufferError,
            KeyError,
            AttributeError,
            OSError,
        ):
            self.error = "Unsupported Gazebo image. Check format, Pillow and NumPy."

    def discover(self):
        with self.lock:
            now = time.monotonic()
            if self.stopped or now - self.scan < 5:
                return
            self.scan = now
            if Node is None:
                self.error = "Gazebo transport13 and msgs10 unavailable in this Python environment."
                return
            try:
                if self.node is None:
                    self.node = Node()
                try:
                    names = self.node.topic_list()
                except AttributeError:
                    names = subprocess.run(
                        ["gz", "topic", "-l"],
                        capture_output=True,
                        text=True,
                        timeout=2,
                        check=True,
                    ).stdout.splitlines()
                model = os.getenv("MARE_GZ_MODEL") or (
                    "x500_0"
                    if any("/model/x500_0/" in n for n in names)
                    and not any("/model/x500_depth_0/" in n for n in names)
                    else "x500_depth_0"
                )
                for kind, path in topics(names, model).items():
                    if path == self.subscribed.get(kind):
                        continue
                    with self.frame_lock:
                        self.generation[kind] = self.generation.get(kind, 0) + 1
                    if kind in self.subscribed:
                        self.node.unsubscribe(self.subscribed.pop(kind))
                        self.frames.pop(kind, None)

                    def handler(k, topic, generation):
                        def receive(msg):
                            self.capture(k, topic, msg, generation)

                        return receive

                    if self.node.subscribe(
                        GzImage, path, handler(kind, path, self.generation[kind])
                    ):
                        self.subscribed[kind] = path
            except (
                RuntimeError,
                OSError,
                AttributeError,
                TypeError,
                subprocess.SubprocessError,
            ):
                self.error = "Gazebo discovery failed. Check gz topic -l in this WSL distribution."

    def status(self):
        self.discover()
        return {
            "available": {k: self.fresh(k) for k in ("rgb", "depth")},
            "topics": dict(self.subscribed),
            "error": self.error,
        }

    def fresh(self, kind):
        frame = self.frames.get(kind)
        return frame is not None and time.monotonic() - frame[0] < 3

    def stream(self, kind):
        last = None
        while not self.stopped and self.fresh(kind):
            stamp, data = self.frames.get(kind, (None, None))
            if stamp is not None and stamp != last:
                last = stamp
                yield (
                    b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                    + str(len(data)).encode()
                    + b"\r\n\r\n"
                    + data
                    + b"\r\n"
                )
            time.sleep(0.05)

    def close(self):
        with self.lock:
            self.stopped = True
            for name in self.subscribed.values():
                try:
                    self.node.unsubscribe(name)
                except (RuntimeError, AttributeError):
                    pass
            self.frames.clear()
            self.node = None

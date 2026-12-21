"""Keyless forecast with a bounded per-location cache. No control decisions."""

import json
import math
import threading
import time
from urllib.parse import urlencode
from urllib.request import urlopen


def coordinates(v):
    if not v or (v["fix"] or 0) < 3 or not v["position"]:
        return None
    return tuple(round(v["position"][key], 2) for key in ("lat", "lon"))


def normalize(data):
    def metrics(row):
        fields = (
            "temperature_2m",
            "wind_speed_10m",
            "wind_gusts_10m",
            "precipitation",
            "weather_code",
        )
        temp, wind, gust, rain, code = (row[k] for k in fields)
        if not all(
            type(n) in (float, int) and math.isfinite(n)
            for n in (temp, wind, gust, rain, code)
        ):
            raise ValueError("Incomplete forecast")
        if not isinstance(row["time"], str) or min(rain, wind, gust) < 0:
            raise ValueError
        return {
            "time": row["time"],
            "temperature": temp,
            "wind": wind,
            "gust": gust,
            "rain": rain,
            "code": code,
        }

    current = metrics(data["current"])
    hourly = data["hourly"]
    hours = [metrics({k: v[i] for k, v in hourly.items()}) for i in range(8)]
    wind = max(current["wind"], current["gust"])
    risk = (
        "High weather risk"
        if wind >= 12 or current["rain"] >= 1 or current["code"] >= 95
        else "Caution"
        if wind >= 7 or current["rain"] > 0 or current["code"] >= 45
        else "Below weather thresholds"
    )
    return {"current": current, "hours": hours, "badge": risk}


class Weather:
    def __init__(self):
        self.lock = threading.Lock()
        self.key = self.data = None
        self.expires = 0

    def get(self, vehicle):
        key = coordinates(vehicle)
        if key is None:
            return {"error": "Waiting for a current 3D position."}
        with self.lock:
            if self.key == key and time.monotonic() < self.expires:
                return self.data
            fields = "temperature_2m,wind_speed_10m,wind_gusts_10m,precipitation,weather_code"
            query = urlencode(
                {
                    "latitude": key[0],
                    "longitude": key[1],
                    "current": fields,
                    "hourly": fields,
                    "forecast_hours": 8,
                    "wind_speed_unit": "ms",
                    "timezone": "UTC",
                }
            )
            try:
                with urlopen(
                    "https://api.open-meteo.com/v1/forecast?" + query, timeout=6
                ) as response:
                    data = normalize(json.loads(response.read(262144)))
                ttl = 480
            except (
                OSError,
                ValueError,
                TypeError,
                KeyError,
                IndexError,
                OverflowError,
            ):
                data = {"error": "Forecast unavailable. No flight assessment."}
                ttl = 45
            self.key, self.expires, self.data = key, time.monotonic() + ttl, data
            return data

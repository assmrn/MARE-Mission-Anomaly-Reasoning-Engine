"""Trusted modules in this package are discovered at runtime."""

import importlib
import pkgutil

from mare.schema import TelemetryAdapter


def plugins():
    result = {}
    for info in pkgutil.iter_modules(__path__):
        mod = importlib.import_module(f"{__name__}.{info.name}")
        for cls in vars(mod).values():
            if (
                isinstance(cls, type)
                and cls.__module__ == mod.__name__
                and issubclass(cls, TelemetryAdapter)
                and not cls.__abstractmethods__
            ):
                if cls.name in result:
                    raise ValueError(f"duplicate adapter {cls.name}")
                result[cls.name] = cls
    return result


def select(url, adapter="auto", timeout=5):
    available = plugins()
    if adapter == "auto" and url.startswith(("udp://", "tcp://", "serial://")):
        from .live import heartbeat, open_link

        link = open_link(url, timeout)
        try:
            hb = heartbeat(link, timeout)
            family = {12: "px4", 3: "ardupilot"}[hb.autopilot]
            return available[family](url, link=link, hb=hb)
        except BaseException:
            link.close()
            raise
    key = "replay" if adapter == "auto" else adapter
    if key not in available:
        raise ValueError(f"unknown adapter {key}")
    return available[key](url)

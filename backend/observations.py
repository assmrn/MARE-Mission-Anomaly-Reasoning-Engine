"""Fresh PX4 measurements. Separate the autopilot sequence space from companion traffic."""

from collections import deque


class Observations:
    def __init__(self):
        self.window = deque()
        self.sequence = None
        self.seen = set()
        self.probe = None
        self.rtt = None
        self.channels = {}
        self.cells = None
        self.reset_plan()

    def reset_plan(self):
        self.reached = None
        self.reached_at = None
        self.current = None
        self.nav = None

    def track(self, seq, now):
        # Unwrap 8-bit counters. Late arrivals fill holes. Ignore repeats and
        # ambiguous jumps instead of counting a reordered packet as 255 losses.
        if not self.window or now - self.window[-1][0] > 3:
            self.window.clear()
            self.seen.clear()
            self.sequence = seq
        else:
            advance = (seq - self.sequence + 128) % 256 - 128
            if advance < 0:
                old = self.sequence + advance
                if advance < -32:
                    self.window.clear()
                    self.seen.clear()
                    return
                if old >= self.window[0][1]:
                    self.seen.add(old)
                return
            if not advance:
                return
            self.sequence += advance
        self.seen.add(self.sequence)
        self.window.append((now, self.sequence))
        while len(self.window) > 1 and (
            now - self.window[0][0] > 10 or len(self.window) > 4096
        ):
            first = self.window.popleft()[1]
            self.seen.difference_update(range(first, self.window[0][1]))

    def ping(self, tx, now):
        if self.probe and now - self.probe[0] < 2:
            return
        seq = (self.probe[1] + 1) & 0xFFFFFFFF if self.probe else 1
        stamp = int(now * 1e6)
        self.probe = (now, seq, stamp)
        tx.ping_send(stamp, seq, 0, 0)

    def observe(self, m, now, gcs, comp):
        self.track(m.get_seq(), now)
        name = m.get_type()
        if name == "PING" and self.probe:
            t, seq, stamp = self.probe
            if (m.target_system, m.target_component, m.seq, m.time_usec) == (
                gcs,
                comp,
                seq,
                stamp,
            ) and 0 <= now - t < 2:
                self.rtt = (now, round((now - t) * 1000, 2))
        elif name == "MISSION_CURRENT":
            total = getattr(m, "total", 0)
            self.current = (now, m.seq, total if 0 < total < 65535 else None)
        elif name == "MISSION_ITEM_REACHED":
            self.reached = m.seq
            self.reached_at = now
        elif name == "NAV_CONTROLLER_OUTPUT":
            self.nav = (now, m.wp_dist)
        elif name == "SERVO_OUTPUT_RAW" and 0 <= m.port < 256:
            for i in range(1, 17):
                pwm = getattr(m, f"servo{i}_raw", 0)
                if 500 <= pwm <= 2500:
                    self.channels[(m.port, i)] = (now, pwm)
        elif name == "BATTERY_STATUS" and m.id == 0:
            cells = [v for v in [*m.voltages, *m.voltages_ext] if v not in (0, 65535)]
            self.cells = (
                (now, len(cells))
                if len(cells) > 1 and all(500 < v < 6000 for v in cells)
                else None
            )

    def fields(self, now, params, vehicle, points, elapsed):
        loss = None
        if len(self.window) > 1 and now - self.window[-1][0] < 3:
            expected = self.sequence - self.window[0][1] + 1
            loss = round(100 * (expected - len(self.seen)) / expected, 2)
        cells = params.get("BAT1_N_CELLS")
        if not isinstance(cells, int) or not 1 <= cells <= 32:
            cells = self.cells[1] if self.cells and now - self.cells[0] <= 3 else None
        pwm = {
            f"{port}:{i}": v
            for (port, i), (t, v) in self.channels.items()
            if now - t <= 1.5
        }
        current = total = distance = eta = progress = None
        if self.current and now - self.current[0] <= 3:
            _, seq, total = self.current
            if total is None and points:
                total = len(points)
            if seq < 65535 and (total is None or seq < total):
                current = seq
        reached = (
            self.reached
            if self.reached_at is not None and 0 <= now - self.reached_at <= 5
            else None
        )
        if current is not None and total:
            done = max(
                current,
                (reached + 1) if reached is not None and reached <= current else 0,
            )
            progress = round(min(100, done * 100 / total))
        if (
            self.nav
            and now - self.nav[0] <= 2.5
            and current is not None
            and vehicle["flight_mode"] == "Mission"
        ):
            distance = self.nav[1]
            speed = (vehicle.get("position") or {}).get("speed_ms")
            if speed and speed >= 0.5:
                eta = round(distance / speed)
        return {
            "cells": cells,
            "pwm": pwm,
            "loss_pct": loss,
            "rtt_ms": self.rtt[1] if self.rtt and now - self.rtt[0] <= 6 else None,
            "mission": {
                "current": current,
                "total": total,
                "reached": reached,
                "wp_dist": distance,
                "elapsed_s": elapsed,
                "eta_s": eta,
                "progress": progress,
            },
        }

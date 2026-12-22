"""Synthetic MAVLink packets. No aircraft, SITL or physical ESCs involved."""

import os
import socket
import struct
import time
import unittest
from unittest.mock import Mock, patch

from pymavlink.dialects.v20 import ardupilotmega as mav

from mare.adapters import select
from mare.adapters.live import ArduPilotAdapter, PX4LiveAdapter, Wire
from mare.diagnosis import Monitor, coverage
from mare.profile import VehicleProfile
from mare.schema import Telemetry


def packets(family=12, esc=True):
    pack = mav.MAVLink(None, srcSystem=42, srcComponent=1)
    items = [
        mav.MAVLink_heartbeat_message(2, family, 128, 0, 4, 3),
        mav.MAVLink_autopilot_version_message(
            16 if family == 12 else 131072,
            0x010F02FF,
            0,
            0,
            0,
            [0] * 8,
            [0] * 8,
            [0] * 8,
            0,
            0,
            12345,
        ),
        mav.MAVLink_extended_sys_state_message(0, 2),
        mav.MAVLink_battery_status_message(
            0, 0, 1, 32767, [4000] * 4 + [65535] * 6, 810, 0, 0, 1
        ),
        mav.MAVLink_vfr_hud_message(0, 0, 0, 50, 0, 0),
        mav.MAVLink_vibration_message(0, 3, 4, 0, 0, 0, 0),
    ]
    params = (
        {"CA_ROTOR_COUNT": 4, "BAT1_N_CELLS": 4, "SYS_AUTOSTART": 4001}
        if family == 12
        else {"FRAME_CLASS": 1, "FRAME_TYPE": 1}
    )
    for k, n in params.items():
        value = (
            struct.unpack("<f", struct.pack("<i", n))[0] if family == 12 else float(n)
        )
        items.append(
            mav.MAVLink_param_value_message(k.encode(), value, 6, len(params), 0)
        )
    if esc:
        items.append(
            mav.MAVLink_esc_telemetry_1_to_4_message(
                [0] * 4, [0] * 4, [0] * 4, [0] * 4, [5100] * 4, [2] * 4
            )
        )
    return b"".join(m.pack(pack) for m in items)


def fake(family=12, esc=True):
    link = Mock()
    messages = iter(mav.MAVLink(None).parse_buffer(packets(family, esc)))
    link.recv.side_effect = lambda timeout: next(messages, None)
    return link


class Discovery(unittest.TestCase):
    def scenario(self, family, esc=True):
        link = fake(family, esc)
        with (
            patch("mare.adapters.live.open_link", return_value=link),
            select("udp://:14540") as a,
        ):
            self.assertIsInstance(
                a, PX4LiveAdapter if family == 12 else ArduPilotAdapter
            )
            info = a.discover(0.5)
            row = next(a.samples())
            self.assertEqual(Telemetry(**row.json()), row)
            self.assertEqual(row.phase, "FLIGHT")
            self.assertEqual(
                (row.voltage_v, row.current_a, row.remaining_pct), (16, 8.1, 1)
            )
            self.assertEqual(row.vibration_m_s2, 0 if family == 12 else 5)
            self.assertEqual(info["firmware"], "1.15.2+type255")
            self.assertEqual(info["chemistry"], "LIPO")
            self.assertEqual(info["motor_count"], 4)
            self.assertEqual(info["battery_cells"], 4)
            self.assertIn("BATTERY_STATUS", info["messages"])
            self.assertTrue(link.mav.param_request_read_send.called)
            commands = {c.args[2] for c in link.mav.command_long_send.call_args_list}
            self.assertEqual(
                commands,
                {mav.MAV_CMD_REQUEST_MESSAGE, mav.MAV_CMD_SET_MESSAGE_INTERVAL},
            )
            self.assertEqual(
                {c[0] for c in link.mav.method_calls},
                {"command_long_send", "param_request_read_send"},
            )
            self.assertEqual("rpm" in info["channels"], esc)
            if esc:
                self.assertEqual(row.rpm, (5100,) * 4)
            return info, row

    def test_px4_quad(self):
        info, _ = self.scenario(12)
        self.assertEqual(info["frame"], 4001)

    def test_ardupilot_quad(self):
        info, _ = self.scenario(3)
        self.assertEqual((info["frame_class"], info["frame_type"]), (1, 1))

    def test_missing_esc_and_user_override(self):
        info, row = self.scenario(3, False)
        p = VehicleProfile.merge(
            info,
            {
                "battery_cells": {"value": 6, "origin": "USER_SET"},
                "channels": {"value": info["channels"] + ["rpm"], "origin": "USER_SET"},
            },
        )
        self.assertEqual(p.get("battery_cells"), 6)
        self.assertEqual(p.values["uid"]["origin"], "DETECTED")
        self.assertEqual(coverage(p)["propulsion"], ["rpm"])
        self.assertEqual(Monitor(p).assess(row)["rules"]["propulsion"], "UNKNOWN")

    def test_heartbeat_timeout(self):
        link = Mock()
        link.recv.return_value = None
        with self.assertRaises(TimeoutError):
            PX4LiveAdapter("", link=link).discover(0.01)

    def test_wrong_stack_and_foreign_sysid(self):
        with self.assertRaises(ValueError):
            PX4LiveAdapter("", link=fake(3)).discover(1)
        a = PX4LiveAdapter("", link=fake())
        a.discover(1)
        other = Mock()
        other.get_srcSystem.return_value = 43
        self.assertFalse(a.accept(other))

    def test_stale_heartbeat(self):
        a = PX4LiveAdapter("", link=fake())
        a.discover(1)
        a.last_heartbeat = time.monotonic() - 5
        self.assertFalse(next(a.samples()).channels())

    def test_udp_defaults_to_loopback_and_respects_explicit_bind(self):
        for host, want in (("", "127.0.0.1"), ("192.0.2.7", "192.0.2.7")):
            with (
                self.subTest(host=host),
                patch("mare.adapters.live.socket.socket") as opened,
            ):
                wire = Wire(f"udp://{host}:14540", 1)
                opened.return_value.bind.assert_called_once_with((want, 14540))
                wire.close()

        for host in ("0.0.0.0", "0", "0.0", "0x0", "000.0.0.0", "[::]", "[::1]"):
            with (
                self.subTest(host=host),
                patch("mare.adapters.live.socket.socket") as opened,
                self.assertRaisesRegex(ValueError, "wildcard bind|requires an IPv4"),
            ):
                Wire(f"udp://{host}:14540", 1)
            opened.assert_not_called()

    def test_udp_validates_resolved_address_before_binding(self):
        for address in ("0.0.0.0", "192.0.2.7"):
            with (
                self.subTest(address=address),
                patch(
                    "mare.adapters.live.socket.gethostbyname", return_value=address
                ) as resolve,
                patch("mare.adapters.live.socket.socket") as opened,
            ):
                if address == "0.0.0.0":
                    with self.assertRaisesRegex(ValueError, "wildcard bind"):
                        Wire("udp://telemetry.example:14540", 1)
                    opened.assert_not_called()
                else:
                    wire = Wire("udp://telemetry.example:14540", 1)
                    opened.return_value.bind.assert_called_once_with((address, 14540))
                    wire.close()
                resolve.assert_called_once_with("telemetry.example")

    def test_udp_invalid_ports_fail_before_opening_socket(self):
        for port in ("", "0", "65536", "0.0.0.0"):
            with (
                self.subTest(port=port),
                patch("mare.adapters.live.socket.socket") as opened,
                self.assertRaises(ValueError),
            ):
                Wire(f"udp://127.0.0.1:{port}", 1)
            opened.assert_not_called()

    def test_udp_discovery(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as source:
            source.bind(("127.0.0.1", 0))
            port = source.getsockname()[1]
        with (
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender,
            PX4LiveAdapter(f"udp://127.0.0.1:{port}") as a,
        ):
            a.link = Wire(a.url, 1)
            sender.sendto(packets(), ("127.0.0.1", port))
            self.assertIn("rpm", a.discover(0.1)["channels"])
            sender.settimeout(1)
            request = mav.MAVLink(None).parse_char(sender.recv(2048))
            self.assertEqual(request.command, mav.MAV_CMD_REQUEST_MESSAGE)

    def test_tcp(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            with ArduPilotAdapter(f"tcp://127.0.0.1:{sock.getsockname()[1]}") as a:
                a.link = Wire(a.url, 1)
                with sock.accept()[0] as peer:
                    peer.sendall(packets(3))
                    self.assertEqual(a.discover(0.1)["autopilot"], "ardupilot")

    @unittest.skipUnless(hasattr(os, "openpty"), "requires pseudo-terminal")
    def test_serial(self):
        master, slave = os.openpty()
        try:
            with PX4LiveAdapter(f"serial://{os.ttyname(slave)}:57600") as a:
                a.link = Wire(a.url, 1)
                os.write(master, packets())
                self.assertIn("rpm", a.discover(0.2)["channels"])
        finally:
            os.close(master)
            os.close(slave)

    def test_absent_battery_is_not_zero_and_pack_is_not_one_cell(self):
        from mare.adapters.live import decode
        from mare.schema import Cache

        c = Cache()
        meta = {}
        for values in ([65535] * 10, [16800] + [65535] * 9):
            msg = mav.MAVLink_battery_status_message(
                0, 0, 0, 32767, values, -1, -1, -1, -1
            )
            decode(c, 0, msg, meta)
            row = c.snapshot(0)
            self.assertIsNone(row.remaining_pct)
            self.assertIsNone(row.current_a)
            self.assertNotIn("battery_cells", meta)
            self.assertNotIn("chemistry", meta)
        self.assertEqual(row.voltage_v, 16.8)
        self.assertIsNone(c.snapshot(1.6).voltage_v)

    def test_parameter_values_override_vehicle_type_and_cell_inference(self):
        link = fake()
        a = PX4LiveAdapter("", link=link)
        messages = mav.MAVLink(None).parse_buffer(packets())
        pack = mav.MAVLink(None, srcSystem=42, srcComponent=1)
        for key in (b"CA_ROTOR_COUNT", b"BAT1_N_CELLS"):
            msg = mav.MAVLink_param_value_message(
                key, struct.unpack("<f", struct.pack("<i", 6))[0], 6, 2, 0
            )
            messages.append(mav.MAVLink(None).parse_char(msg.pack(pack)))
        it = iter(messages)
        link.recv.side_effect = lambda timeout: next(it, None)
        info = a.discover(1)
        self.assertEqual(info["battery_cells"], 6)
        self.assertEqual(info["motor_count"], 6)

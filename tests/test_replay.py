import struct
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from mare.adapters import plugins
from mare.adapters.replay import ReplayAdapter
from mare.diagnosis import WARNING, Monitor, calibrate
from mare.profile import VehicleProfile
from mare.schema import Telemetry


def sample(name):
    a = ReplayAdapter("samples/" + name + ".csv")
    return VehicleProfile.merge(a.discover(1)), list(a.samples())


def ulog():
    def record(letter, data):
        return struct.pack("<Hc", len(data), letter) + data

    name = b"battery_status"
    return (
        b"ULog\x01\x12\x35\x01"
        + struct.pack("<Q", 1000000)
        + record(
            b"F",
            name
            + b":uint64_t timestamp;float voltage_v;float current_a;float remaining;",
        )
        + record(b"A", struct.pack("<BH", 0, 1) + name)
        + record(b"D", struct.pack("<HQfff", 1, 1000000, 15, 10, 0.5))
    )


def dataflash():
    def fmt(index, size, name, spec, fields):
        return b"\xa3\x95\x80" + struct.pack(
            "<BB4s16s64s", index, size, name, spec, fields
        )

    return (
        fmt(128, 89, b"FMT", b"BBnNZ", b"Type,Length,Name,Format,Columns")
        + fmt(129, 19, b"BAT", b"Qff", b"TimeUS,Volt,Curr")
        + b"".join(
            b"\xa3\x95\x81" + struct.pack("<Qff", t, 16, 5)
            for t in (1000000, 1300000, 1600000)
        )
    )


class Replay(unittest.TestCase):
    def test_ulog_and_dataflash_binary(self):
        with TemporaryDirectory() as tmp:
            for ext, binary, expected in [
                ("ulg", ulog(), (15, 10, 50)),
                ("bin", dataflash(), (16, 5, None)),
            ]:
                p = Path(tmp) / ("fixture." + ext)
                p.write_bytes(binary)
                a = ReplayAdapter(str(p))
                a.discover(1)
                x = next(a.samples())
                self.assertEqual((x.voltage_v, x.current_a, x.remaining_pct), expected)
                self.assertEqual(Telemetry(**x.json()), x)

    def test_schema_and_registry(self):
        self.assertTrue({"px4", "ardupilot", "replay"} <= plugins().keys())
        for x in sample("nominal")[1]:
            self.assertEqual(Telemetry(**x.json()), x)
        for invalid in (
            {"voltage_v": -1},
            {"time_s": float("nan")},
            {"rpm": (None,)},
            {"command": 1.01},
        ):
            with self.assertRaises(ValueError):
                Telemetry(**{"time_s": 0, **invalid})

    def test_two_airframes(self):
        q, rows = sample("nominal")
        h, six = sample("hexa")
        self.assertEqual((q.get("battery_cells"), q.get("motor_count")), (4, 4))
        self.assertEqual((h.get("battery_cells"), h.get("motor_count")), (6, 6))
        a = calibrate([rows], q)
        b = calibrate([six], h)
        for base in (a, b):
            for phase in ("FLIGHT", "CLIMB"):
                for metric in ("power", "sag", "vibration", "propulsion"):
                    limit = base["phases"][phase][metric]
                    self.assertGreaterEqual(limit["n"], 10)
                    self.assertIn("date", limit)
        self.assertLess(
            a["phases"]["FLIGHT"]["power"]["upper"],
            b["phases"]["FLIGHT"]["power"]["upper"],
        )
        self.assertNotEqual(
            a["phases"]["FLIGHT"]["sag"]["slope"], b["phases"]["FLIGHT"]["sag"]["slope"]
        )
        self.assertEqual(Monitor(h, a).assess(six[1])["calibration"], WARNING)
        self.assertEqual(calibrate([rows] * 3, q)["flights"], 3)
        with self.assertRaises(ValueError):
            calibrate([rows] * 4, q)
        with self.assertRaises(ValueError):
            calibrate([rows[:3]], q)

    def test_fault_detection_and_lost_data(self):
        p, nominal = sample("nominal")
        m = Monitor(p, calibrate([nominal], p))
        for x in nominal:
            self.assertNotIn("ALERT", m.assess(x)["rules"].values())
        _, faulted = sample("faulted")
        results = [m.assess(x)["rules"] for x in faulted]
        self.assertEqual(results[12]["propulsion"], "ALERT")
        self.assertEqual(results[13]["vibration"], "ALERT")
        self.assertEqual(results[40]["sag"], "ALERT")
        self.assertEqual(results[40]["charge"], "ALERT")
        incomplete = Telemetry(11, "FLIGHT", rpm=(5100, None, 5200, 5300), command=0.5)
        self.assertEqual(m.assess(incomplete)["rules"]["propulsion"], "UNKNOWN")
        self.assertEqual(m.assess(Telemetry(12, "FLIGHT"))["coverage"], "0/5")

    def test_unobserved_esc_blocks_even_calibrated_rules(self):
        p, rows = sample("nominal")
        base = calibrate([rows], p)
        p.observed.remove("rpm")
        result = Monitor(p, base).assess(rows[0])
        self.assertEqual(result["rules"]["propulsion"], "UNKNOWN")
        self.assertIn("rpm", result["unknown_reasons"]["propulsion"])
        self.assertNotEqual(result["coverage"], "5/5")

    def test_pair_provenance_skew_and_demand_plausibility(self):
        profile, rows = sample("nominal")
        monitor = Monitor(profile, calibrate([rows], profile))
        for x in (
            replace(rows[10], current_time_s=1.74),
            replace(rows[10], current_source="other"),
        ):
            self.assertIsNone(x.power_w)
            rules = monitor.assess(x)["rules"]
            self.assertEqual((rules["power"], rules["sag"]), ("UNKNOWN", "UNKNOWN"))
        self.assertIsNotNone(replace(rows[10], current_time_s=1.75).power_w)
        for value in (0, 0.05):
            self.assertEqual(
                monitor.assess(replace(rows[10], current_a=value))["rules"]["power"],
                "ALERT",
            )
            self.assertNotEqual(
                monitor.assess(replace(rows[10], command=0, current_a=value))["rules"][
                    "power"
                ],
                "ALERT",
            )

    def test_legacy_mixed_units_and_duplicate_or_short_evidence(self):
        p, rows = sample("nominal")
        data = calibrate([rows], p)
        data.pop("version")
        self.assertEqual(Monitor(p, data).phases, {})
        for flight in (
            [rows[0]] * 15,
            list(reversed(rows)),
            [replace(x, time_s=i / 100) for i, x in enumerate(rows)],
            [
                replace(
                    x,
                    voltage_time_s=0,
                    current_time_s=0,
                    rpm_time_s=0,
                    vibration_time_s=0,
                )
                for x in rows
            ],
        ):
            with self.assertRaises(ValueError):
                calibrate([flight], p)

    def test_motor_command_basis_is_not_interchangeable(self):
        p, rows = sample("nominal")
        p.observed.add("actuator_commands")
        p.get("channels").append("actuator_commands")
        rows = [
            replace(
                x,
                actuator_commands=tuple(x.command * (1 - i * 0.05) for i in range(4)),
                command=None,
            )
            for x in rows
        ]
        m = Monitor(p, calibrate([rows], p))
        self.assertEqual(m.assess(rows[0])["rules"]["propulsion"], "IN_RANGE")
        self.assertEqual(
            m.assess(replace(rows[0], actuator_commands=None, command=0.4))["rules"][
                "propulsion"
            ],
            "UNKNOWN",
        )
        self.assertEqual(
            m.assess(
                replace(
                    rows[0], actuator_commands=(0.51, *rows[0].actuator_commands[1:])
                )
            )["rules"]["propulsion"],
            "ALERT",
        )
        with self.assertRaises(ValueError):
            replace(rows[0], actuator_commands=(float("nan"),))

    def test_corrupted_fit_abstains(self):
        p, rows = sample("nominal")
        data = calibrate([rows], p)
        data["phases"]["FLIGHT"]["propulsion"]["motors"][0]["slope"] = float("nan")
        self.assertFalse(Monitor(p, data).phases)

    def test_explanations_and_actuator_only_zero_delivery(self):
        p, rows = sample("nominal")
        p.observed.add("actuator_commands")
        p.get("channels").append("actuator_commands")
        m = Monitor(p, calibrate([rows], p))
        row = replace(rows[0], actuator_commands=(0.5,) * 4, command=None, current_a=0)
        result = m.assess(row)
        self.assertEqual(result["rules"]["power"], "ALERT")
        self.assertIn("0 A", result["evidence"]["power"])
        result = m.assess(rows[1])
        self.assertIn("Collective", result["evidence"]["propulsion"])
        self.assertEqual(set(result["evidence"]), set(result["rules"]))
        with self.assertRaises(ValueError):
            replace(row, voltage_source="")

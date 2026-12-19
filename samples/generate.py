"""Deterministic synthetic fixtures only. Run from any directory."""

import csv
from pathlib import Path


def generate(path, cells, count, fault=False):
    with path.open("w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(
            [
                "time_s",
                "phase",
                "voltage_v",
                "current_a",
                "remaining_pct",
                "command",
                "rpm",
                "vibration_m_s2",
                "motor_count",
                "battery_cells",
                "chemistry",
                "vehicle_type",
                "uid",
            ]
        )
        for i in range(48):
            phase = "FLIGHT" if i < 24 else "CLIMB"
            command = (40 + i % 8 * 3 + (10 if phase == "CLIMB" else 0)) / 100
            current = round(count * command * 4, 2)
            v = cells * (4 - current * 0.004)
            rpm = [round(command * 2500 * cells) + j * 10 for j in range(count)]
            vibration = 0.15 + (i % 4) * 0.01
            soc = 86 - i // 8
            if fault and 12 <= i < 21:
                rpm[2] = round(rpm[2] * 0.4)
                vibration = 1.3
            if fault and i >= 36:
                v -= 1.2
                soc = 18
            w.writerow(
                [
                    i / 5,
                    phase,
                    round(v, 4),
                    current,
                    soc,
                    command,
                    "|".join(map(str, rpm)),
                    round(vibration, 2),
                    count,
                    cells,
                    "LIPO",
                    "QUAD" if count == 4 else "HEXA",
                    f"synthetic-{cells}S",
                ]
            )


if __name__ == "__main__":
    base = Path(__file__).parent
    generate(base / "nominal.csv", 4, 4)
    generate(base / "faulted.csv", 4, 4, True)
    generate(base / "hexa.csv", 6, 6)

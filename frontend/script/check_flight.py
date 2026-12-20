"""Check the newest unlocked local operator session. No network or vehicle writes."""

import argparse
import json
from pathlib import Path


def verify(entries):
    session = None
    stage = 0
    expected = [
        "arm",
        "takeoff",
        "hold",
        "upload",
        "start",
        "emergency-rtl/land",
        "disarm",
    ]
    confirmations = {
        "arm": True,
        "takeoff": "Takeoff",
        "hold": "Hold",
        "start": "Mission",
        "emergency-rtl": "RTL",
        "emergency-land": "Land",
        "disarm": False,
    }
    for entry in entries:
        if entry["result"] == "UNLOCK":
            session = entry["session"]
            stage = 0
            continue
        if not session or entry["session"] != session or entry["result"] != "CONFIRMED":
            continue
        action = entry["command"]
        if action == "arm":
            stage = 0
        if stage >= len(expected):
            continue
        # PX4 can enter Hold automatically after climbing. A confirmed
        # upload now carries its observed mode and phase from the bridge.
        if (
            stage == 2
            and action == "upload"
            and entry.get("upload_mode") == "Hold"
            and entry.get("upload_phase") in ("FLIGHT", "HOVER")
        ):
            stage += 1
        if stage == 5:
            if action not in ("emergency-land", "emergency-rtl"):
                continue
        elif action != expected[stage]:
            continue
        if action == "upload":
            if entry["ack"] != "MAV_MISSION_ACCEPTED" or entry["confirmed"] != len(
                entry["params"]["points"]
            ):
                raise ValueError("Incomplete upload")
        elif (
            entry["ack"] != "MAV_RESULT_ACCEPTED"
            or entry["confirmed"] != confirmations[action]
        ):
            raise ValueError("Missing confirmation for " + action)
        stage += 1
    if stage < len(expected):
        raise ValueError(
            "Missing confirmed "
            + expected[stage]
            + " in the latest session. Check PX4 independently."
        )
    print(
        "Confirmed command sequence in the local audit. Check GROUND and disarmed independently."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "log", type=Path, nargs="?", default=Path.home() / ".mare" / "commands.jsonl"
    )
    args = parser.parse_args()
    try:
        with args.log.open(encoding="utf8") as f:
            verify(json.loads(line) for line in f)
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))

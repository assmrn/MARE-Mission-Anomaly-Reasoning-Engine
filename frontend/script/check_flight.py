"""Check the newest unlocked local operator session. No network or vehicle writes."""

import argparse
import json
from datetime import datetime
from pathlib import Path


def verify(entries):
    previous = None
    session = None
    events = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise TypeError("Malformed event")
        timestamp = datetime.fromisoformat(entry["at"])
        if not timestamp.tzinfo or (previous and timestamp < previous):
            raise ValueError("Audit clock reversal or missing timezone")
        previous = timestamp
        if entry["result"] == "UNLOCK":
            if (
                entry["command"] != "unlock"
                or not entry["session"]
                or not entry["system"]
                or not entry["epoch"]
            ):
                raise ValueError("Invalid session identity")
            session = (entry["session"], entry["system"], entry["epoch"])
            events = []
        elif session:
            if (entry["session"], entry["system"], entry["epoch"]) != session:
                raise ValueError("Mixed session or vehicle")
            events.append(entry)
    states = {
        "arm": True,
        "takeoff": "Takeoff",
        "hold": "Hold",
        "pause": "Hold",
        "start": "Mission",
        "emergency-hold": "Hold",
        "emergency-land": "Land",
        "emergency-rtl": "RTL",
        "land": "Land",
        "disarm": False,
    }
    sequence = [
        {"arm"},
        {"takeoff"},
        {"hold", "upload"},
        {"start"},
        {"pause", "emergency-hold", "emergency-rtl", "emergency-land"},
        {"land", "emergency-land", "disarm"},
        set(),
    ]
    stage = 0
    pending = None
    generation = -1
    plan = None
    closed = False
    sending = False
    for event in events:
        action = event["command"]
        result = event["result"]
        if closed:
            raise ValueError("Event after lock")
        if result == "LOCK" and action == "lock":
            closed = True
            continue
        if result == "REQUESTED" and not pending and action in sequence[stage]:
            if (
                type(event["generation"]) is not int
                or event["generation"] <= generation
            ):
                raise ValueError("Reused command generation")
            generation = event["generation"]
            pending = (action, event["params"])
            sending = False
            continue
        if (
            result == "SENDING"
            and pending
            and pending[0] == action == "start"
            and not sending
            and event["generation"] == generation
            and event["mav_cmd"] == 176
            and event["params"] == {"mode_args": [1, 4, 4]}
        ):
            sending = True
            continue
        if (
            result != "CONFIRMED"
            or pending != (action, event["params"])
            or generation != event["generation"]
        ):
            raise ValueError("Unexpected or unconfirmed command " + action)
        pending = None
        if action == "upload":
            plan = event["params"]["points"]
            if not isinstance(plan, list) or not 2 <= len(plan) <= 40:
                raise ValueError("Empty or invalid mission")
            for i, point in enumerate(plan):
                kind = (
                    "origin"
                    if not i
                    else "destination"
                    if i == len(plan) - 1
                    else "waypoint"
                )
                if (
                    not isinstance(point, dict)
                    or point.get("kind") != kind
                    or any(
                        type(point.get(k)) not in (int, float)
                        or not low <= point[k] <= high
                        for k, low, high in (
                            ("lat", -89.9, 89.9),
                            ("lng", -180, 180),
                            ("alt", 2, 30),
                        )
                    )
                ):
                    raise ValueError("Invalid waypoint")
            if (
                event["ack"] != "MAV_MISSION_ACCEPTED"
                or event["confirmed"] != len(plan)
                or event["upload_mode"] != "Hold"
                or event["upload_phase"] not in ("FLIGHT", "HOVER")
            ):
                raise ValueError("Missing airborne upload evidence")
            stage = 3
            continue
        if action == "start" and (
            not sending
            or event["params"].get("points") != plan
            or event["mav_cmd"] != 176
        ):
            raise ValueError("Mission identity changed")
        expected = states[action]
        if (
            event["ack"] != "MAV_RESULT_ACCEPTED"
            or type(event["confirmed"]) is not type(expected)
            or event["confirmed"] != expected
        ):
            raise ValueError("Missing confirmation for " + action)
        if action == "disarm" and event.get("observed_phase") != "GROUND":
            raise ValueError("Missing terminal GROUND evidence")
        if action not in ("pause", "emergency-hold", "hold", "land") and not (
            stage == 5 and action == "emergency-land"
        ):
            stage += 1
    if stage != 6 or pending:
        raise ValueError("Incomplete flight in latest session")
    print(
        "Confirmed audit sequence ending with disarmed GROUND evidence. Verify the PX4 log independently."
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
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        parser.error(str(error))

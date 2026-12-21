"""Terminal UI, offline HTML status and bounded nominal-flight recording."""

import argparse
import json
import sys
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from time import monotonic

import yaml

from .adapters import plugins, select
from .diagnosis import WARNING, Monitor, calibrate, coverage
from .profile import VehicleProfile, read, save
from .schema import CHANNELS, Telemetry, numeric


def dashboard(path, record):
    """Write a local status file. No HTTP listener or command surface."""
    data = record["assessment"]
    cards = "".join(
        f'<section class="{v}"><b>{k}</b><strong>{v}</strong><small>{escape(data["unknown_reasons"].get(k, ""))}</small></section>'
        for k, v in data["rules"].items()
    )
    save(
        path,
        f"""<!doctype html><meta charset=utf-8><meta http-equiv=refresh content=2>
<title>MARE advisory monitor</title>
<style>body{{font:16px system-ui;background:#101d2b;color:#ecf1fa;margin:6vw}}
main{{display:flex;gap:1rem;flex-wrap:wrap}}section{{background:#1c3147;padding:1rem;width:12rem;border-top:4px solid}}
strong,small{{display:block;margin-top:1rem}}strong{{font-size:1.4rem}}.ALERT{{color:#ff9c81}}
.IN_RANGE{{color:#84e9ce}}.UNKNOWN{{color:#b8c5da}}pre{{white-space:pre-wrap}}</style>
<h1>MARE / {escape(record["source"])}</h1>
<p>Advisory only · last snapshot · {escape(record["utc"])} · {escape(record["telemetry"]["phase"])}</p>
<h2>{escape(data["calibration"])}</h2><p>Rule coverage {data["coverage"]}</p>
<main>{cards}</main><pre>{escape(json.dumps(record["telemetry"], indent=2))}</pre>
<p>Snapshot may be stale after disconnect. Not for flight-safety use.</p>""",
    )


def run(args):
    if getattr(args, "limit", None) is not None and args.limit <= 0:
        raise ValueError("limit must be positive")
    if not numeric(args.timeout) or args.timeout <= 0:
        raise ValueError("timeout must be positive")
    root = Path(args.state)
    profile_file = root / "vehicle.yaml"
    baseline_file = root / "baselines.yaml"
    previous = read(profile_file)
    sources = args.url if args.action == "calibrate" else [args.url]
    if not 1 <= len(sources) <= 3:
        raise ValueError("provide 1 to 3 nominal flights")
    flights = []
    first = None
    for url in sources:
        with select(url, args.adapter, args.timeout) as adapter:
            info = adapter.discover(args.timeout)
            info["source_format"] = (
                adapter.name
                if adapter.name != "replay"
                else Path(url).suffix.lower().lstrip(".")
            )
            profile = VehicleProfile.merge(info, previous)
            if first and first.identity() != profile.identity():
                raise ValueError("flight profiles differ")
            if (
                previous.get("uid", {}).get("value")
                and info.get("uid")
                and previous["uid"]["value"] != info["uid"]
            ):
                raise ValueError(
                    "different vehicle UID, use a separate --state directory"
                )
            if first is None:
                first = profile
                save(profile_file, profile.dump())
            print(
                f"{adapter.name} | {profile_file} | observed: {', '.join(sorted(profile.observed)) or 'none'}",
                file=sys.stderr,
            )
            if args.action == "doctor":
                print(profile.dump(), end="")
                print(
                    "missing:",
                    ", ".join(sorted(set(CHANNELS) - profile.enabled)) or "none",
                )
                gates = coverage(profile)
                print(
                    f"rules with requested channels: {sum(not v for v in gates.values())}/{len(gates)}"
                )
                for rule, missing in gates.items():
                    print(
                        rule,
                        "UNKNOWN (missing " + ", ".join(missing) + ")"
                        if missing
                        else "input channels observed",
                    )
                if not Monitor(profile, read(baseline_file)).phases:
                    print(WARNING)
                return
            if (
                args.action == "calibrate"
                and adapter.name != "replay"
                and not args.duration
            ):
                raise ValueError("live recording requires --duration SECONDS")
            if args.duration is not None and (
                not numeric(args.duration) or args.duration <= 0
            ):
                raise ValueError("invalid duration")
            monitor = Monitor(profile, read(baseline_file))
            start = monotonic()
            rows = []
            last = None
            for index, x in enumerate(adapter.samples(), 1):
                if not isinstance(x, Telemetry) or (
                    last is not None and x.time_s < last
                ):
                    raise ValueError("adapter contract violation")
                last = x.time_s
                if args.action == "calibrate":
                    rows.append(x)
                else:
                    record = {
                        "source": adapter.name,
                        "utc": datetime.now(UTC).isoformat(),
                        "telemetry": {**x.json(), "power_w": x.power_w},
                        "assessment": monitor.assess(x),
                    }
                    print(json.dumps(record, allow_nan=False), flush=True)
                    if args.dashboard:
                        target = Path(args.dashboard)
                        if target.suffix.lower() not in {".html", ".htm"}:
                            raise ValueError(
                                "dashboard filename must end in .html or .htm"
                            )
                        dashboard(target, record)
                    if args.limit and index >= args.limit:
                        break
                if args.duration and monotonic() - start >= args.duration:
                    break
            if last is None:
                raise ValueError("no samples received")
            if args.action == "calibrate":
                flights.append(rows)
                first.observed.intersection_update(profile.observed)
    if flights:
        result = calibrate(flights, first)
        for i, rows in enumerate(flights, 1):
            save(
                root / f"nominal-{i}.jsonl",
                "".join(json.dumps(x.json()) + "\n" for x in rows),
            )
        save(baseline_file, yaml.safe_dump(result, sort_keys=False))
        print(baseline_file)


def main():
    parser = argparse.ArgumentParser(
        prog="mare", description="Advisory only. Not for flight-safety use."
    )
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("connect", "doctor", "calibrate"):
        p = commands.add_parser(name)
        p.add_argument(
            "--url",
            required=True,
            **({"action": "append"} if name == "calibrate" else {}),
        )
        p.add_argument(
            "--state",
            default=".mare",
            help="use a unique directory per vehicle and telemetry source",
        )
        p.add_argument("--timeout", type=float, default=5)
        p.add_argument("--adapter", choices=["auto", *plugins()], default="auto")
        if name != "doctor":
            p.add_argument("--duration", type=float)
        if name == "connect":
            p.add_argument("--dashboard", help="local HTML snapshot path")
            p.add_argument("--limit", type=int)
    args = parser.parse_args()
    try:
        run(args)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, TypeError, KeyError, yaml.YAMLError) as e:
        parser.exit(2, f"mare: {e}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

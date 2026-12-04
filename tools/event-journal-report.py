#!/usr/bin/env python3
"""
event-journal-report.py - measure the RBR event journal.

Reads <root>/<YYYY>/<MM>/<YYYY-MM-DD>.jsonl and prints bytes, events and
breakdowns by day and event type, plus a linear 30-day projection. Map
snapshots under <root>/maps/ are counted separately.

Usage:
  python3 tools/event-journal-report.py /data/rbr-events
  watch -n 10 python3 tools/event-journal-report.py /data/rbr-events
  python3 tools/event-journal-report.py /data/rbr-events --json
"""

import argparse
import datetime
import json
import pathlib
import sys
from collections import Counter, defaultdict


def journal_days(root):
    """Yield (date, path) for every daily JSONL file under root."""
    for path in sorted(pathlib.Path(root).glob("*/*/*.jsonl")):
        try:
            day = datetime.date.fromisoformat(path.stem)
        except ValueError:
            continue
        yield day, path


def measure(root, days=None):
    root = pathlib.Path(root)
    today = datetime.date.today()
    by_day = {}
    by_type = Counter()
    bytes_by_type = defaultdict(int)
    rooms = Counter()
    total_bytes = 0
    total_lines = 0
    bad_lines = 0
    uptime = {
        "samples": 0,
        "last": None,
        "sessions": 0,
        "stops": 0,
        "cleanRestarts": 0,
        "uncleanRestarts": 0,
        "hostBoots": [],
    }
    host_boots = {}

    def host_boot(boot):
        return host_boots.setdefault(boot, {"boot": boot})

    for day, path in journal_days(root):
        if days is not None and (today - day).days >= days:
            continue
        size = path.stat().st_size
        lines = 0
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if not line.strip():
                    continue
                lines += 1
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    bad_lines += 1
                    continue
                kind = event.get("type", "unknown")
                data = event.get("data") or {}
                by_type[kind] += 1
                bytes_by_type[kind] += len(line.encode("utf-8"))
                room = data.get("room")
                if room:
                    rooms[room] += 1
                if kind == "uptime.sample":
                    uptime["samples"] += 1
                    if "controllerUptimeSec" in data:
                        uptime["last"] = {
                            "ts": event.get("ts"),
                            "controllerUptimeSec": data["controllerUptimeSec"],
                        }
                        if "hostUptimeSec" in data:
                            uptime["last"]["hostUptimeSec"] = data["hostUptimeSec"]
                    boot = data.get("hostBoot")
                    if boot is not None:
                        host_boot(boot).setdefault("evidence", "uptime.sample")
                elif kind == "session.start":
                    uptime["sessions"] += 1
                    previous = data.get("previousSession") or {}
                    if previous.get("cleanStop") is True:
                        uptime["cleanRestarts"] += 1
                    elif previous.get("cleanStop") is False:
                        uptime["uncleanRestarts"] += 1
                    boot = data.get("hostBoot")
                    if boot is not None:
                        row = host_boot(boot)
                        for key in ("evidence", "cleanStop", "downtimeSec",
                                    "bootUptimeSec", "start", "end"):
                            if key in (data.get("previousBoot") or {}):
                                row[key] = data["previousBoot"][key]
                elif kind == "session.stop":
                    uptime["stops"] += 1
                    if "controllerUptimeSec" in data:
                        uptime["last"] = {
                            "ts": event.get("ts"),
                            "controllerUptimeSec": data["controllerUptimeSec"],
                        }
                        if "hostUptimeSec" in data:
                            uptime["last"]["hostUptimeSec"] = data["hostUptimeSec"]
        by_day[str(day)] = {"path": str(path), "bytes": size, "events": lines}
        total_bytes += size
        total_lines += lines

    uptime["hostBoots"] = list(host_boots.values())
    maps_dir = root / "maps"
    map_files = list(maps_dir.glob("*.json")) if maps_dir.is_dir() else []
    map_bytes = sum(p.stat().st_size for p in map_files)
    average = total_bytes / total_lines if total_lines else 0
    return {
        "root": str(root),
        "days": by_day,
        "totalBytes": total_bytes,
        "totalEvents": total_lines,
        "badLines": bad_lines,
        "averageBytesPerEvent": round(average, 1),
        "projected30DayBytes": round(average * total_lines / max(len(by_day), 1) * 30) if by_day else 0,
        "byType": dict(by_type.most_common()),
        "bytesByType": dict(sorted(bytes_by_type.items(), key=lambda item: item[1], reverse=True)),
        "topRooms": dict(rooms.most_common(12)),
        "maps": {"files": len(map_files), "bytes": map_bytes},
        "uptime": uptime,
    }


def human(size):
    value = float(size)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} GiB"


def human_duration(seconds):
    """A seconds count as days/hours, for an uptime a person reads."""
    try:
        seconds = int(seconds)
    except (TypeError, ValueError):
        return "unknown"
    days, rest = divmod(max(0, seconds), 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def print_uptime(uptime):
    print()
    print("uptime:")
    last = uptime.get("last")
    if last:
        print(f"  last {last.get('ts') or 'sample'}")
        if "controllerUptimeSec" in last:
            print(f"    controller up {human_duration(last['controllerUptimeSec'])}")
        if "hostUptimeSec" in last:
            print(f"    machine up {human_duration(last['hostUptimeSec'])}")
    elif not uptime.get("sessions") and not uptime.get("stops"):
        print("  no uptime records (the controller predates uptime.sample)")
        return
    clean = uptime.get("cleanRestarts", 0)
    unclean = uptime.get("uncleanRestarts", 0)
    unknown = max(0, uptime.get("sessions", 0) - clean - unclean)
    print(f"  controller starts {uptime.get('sessions', 0)}"
          f" ({clean} after a clean stop, {unclean} unclean, {unknown} unknown)")
    if uptime.get("stops"):
        print(f"  session.stop records {uptime['stops']}")
    boots = uptime.get("hostBoots") or []
    if boots:
        clean_boots = sum(1 for row in boots if row.get("cleanStop") is True)
        unclean_boots = sum(1 for row in boots if row.get("cleanStop") is False)
        unknown_boots = len(boots) - clean_boots - unclean_boots
        print(f"  machine boots {len(boots)}"
              f" ({clean_boots} after a clean shutdown, {unclean_boots} unclean,"
              f" {unknown_boots} unknown)")
        for row in boots:
            verdict = {True: "clean shutdown", False: "power loss or crash"}.get(
                row.get("cleanStop"), "unknown")
            detail = f"    {row.get('boot')}: {verdict}"
            if row.get("downtimeSec") is not None:
                detail += f", down {human_duration(row['downtimeSec'])}"
            print(detail)


def print_report(report):
    print(f"journal: {report['root']}")
    print(f"days: {len(report['days'])}  events: {report['totalEvents']}  bytes: {human(report['totalBytes'])}"
          f"  avg/event: {report['averageBytesPerEvent']} B")
    print(f"maps: {report['maps']['files']} file(s), {human(report['maps']['bytes'])}")
    if report["badLines"]:
        print(f"WARNING: {report['badLines']} unparseable line(s)")
    print(f"projected 30 days at this rate: {human(report['projected30DayBytes'])}")
    print()
    print("by day:")
    for day, row in report["days"].items():
        print(f"  {day}  {row['events']:>7} events  {human(row['bytes']):>10}")
    print()
    print("by event type:")
    for kind, count in report["byType"].items():
        print(f"  {kind:<24} {count:>8}  {human(report['bytesByType'].get(kind, 0)):>10}")
    if report["topRooms"]:
        print()
        print("busiest rooms:")
        for room, count in report["topRooms"].items():
            print(f"  {room:<24} {count:>8} events")
    print_uptime(report["uptime"])


def main(argv=None):
    parser = argparse.ArgumentParser(prog="event-journal-report.py",
                                     description="Measure the RBR event journal")
    parser.add_argument("root", help="journal root directory")
    parser.add_argument("--days", type=int, default=None,
                        help="only include days younger than N days")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)
    if not pathlib.Path(args.root).exists():
        print(f"event-journal-report.py: no such directory: {args.root}", file=sys.stderr)
        return 2
    report = measure(args.root, args.days)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print_report(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""journal-export.py - make a compact scenario bundle from one journal day.

Runs on the controller. Reads <journal-root>/<YYYY>/<MM>/<YYYY-MM-DD>.jsonl,
copies the map snapshots it references and the last snapshot before the day
(the map in force at midnight), drops repeated sensor readings that did not
change value, and writes a tar.gz bundle in the same format as the
RBR Studio importer:

    <journal-root>/exports/<system>-<YYYY-MM-DD>.tar.gz
    manifest.json
    events/<YYYY>/<MM>/<YYYY-MM-DD>.jsonl
    maps/<sha256>.json
    reports/heatlog/<room>/<YYYY>/<MM>/<DD>.csv

The bundle also carries the day's heating CSVs when heat logging is enabled,
so the same archive serves RBR Studio and the statistics role without a
second transfer. The raw journal stays local until retention removes it. Email
is opt-in through `journal-export-config.json` (see `load_config`) for the
daily timer, and `--email-now` sends one bundle regardless of that toggle.

`--start`/`--end` (HH:MM) narrow a day to a window, and the bundle then holds
only that window's events, named with the hours and based on the map in force
when the window began. `--request PATH` is the path the PWA's **Journal**
sheet uses: the controller writes the requester's address, a day offset (0 to
13) and an optional window there, and the exporter resolves them, writes
`journal-status.json` as it runs and when it finishes, and mails the bundle
to the request's own address. `--now` exports today's file as it stands, as a
partial bundle under `exports/requests/`. Run it as a systemd timer (see
rbr-journal-export.timer) or by hand:

    python3 journal-export.py --day 2026-11-06
    python3 journal-export.py --day 2026-11-06 --start 07:00 --end 07:45
    python3 journal-export.py --request journal-request.json
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import pathlib
import re
import shutil
import socket
import sys
import tarfile
import tempfile

# The mail merge rule is shared with rbr-backup.py so the two senders cannot
# disagree about which credentials value wins.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rbr_mail  # noqa: E402 - beside this script, not on the caller's path

BUNDLE_FORMAT = "rbr-journal-bundle"
BUNDLE_VERSION = 1
DEFAULT_KEEP = 14
CONFIG_NAME = "journal-export-config.json"
DEFAULT_MAX_EMAIL_MB = 25
TRUE_VALUES = {"1", "on", "true", "yes", "enabled"}
STATUS_NAME = "journal-status.json"
# The documented retention: a request may name a day up to this far back.
MAX_DAYS_BACK = DEFAULT_KEEP
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MODES = ("scenario", "summary", "full")


class ExportError(Exception):
    """A journal could not be produced (missing day, empty window, bad window)."""


class RequestError(Exception):
    """A requester's journal request is not usable."""


def resolve_root(cli_root):
    if cli_root:
        return pathlib.Path(cli_root).expanduser()
    for name in ("journal-root",):
        path = pathlib.Path(name)
        if path.is_file():
            value = path.read_text(encoding="utf-8").strip()
            if value:
                return pathlib.Path(value).expanduser()
    heatlog = pathlib.Path("heatlog-root")
    if heatlog.is_file():
        value = heatlog.read_text(encoding="utf-8").strip()
        if value:
            return pathlib.Path(value).expanduser() / "events"
    raise SystemExit("journal-export.py: no --root, journal-root or heatlog-root")


def day_path(root, day):
    return root / f"{day.year:04d}" / f"{day.month:02d}" / f"{day.isoformat()}.jsonl"


def last_map_before(root, day):
    """The newest map hash in a journal day before `day`, or "".

    A day whose journal has no `mapHash` event — the controller booted earlier
    and the map did not change — still needs a base map for the Studio. The
    last snapshot before the day is the map in force at midnight, so copying
    it makes the bundle stand alone. Days are visited newest first and the
    search stops at the first one that has a snapshot.
    """
    root = pathlib.Path(root)
    candidates = sorted(root.glob("[0-9][0-9][0-9][0-9]/[0-9][0-9]/*.jsonl"), reverse=True)
    for path in candidates:
        try:
            file_day = datetime.date.fromisoformat(path.stem)
        except ValueError:
            continue
        if file_day >= day:
            continue
        latest = None
        try:
            with path.open(encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    digest = (event.get("data") or {}).get("mapHash")
                    if not digest:
                        continue
                    key = (event.get("tsMs") or 0, event.get("seq") or 0)
                    if latest is None or key > latest[0]:
                        latest = (key, digest)
        except OSError:
            continue
        if latest:
            return latest[1]
    return ""


def map_before(root, day, before_ms=None):
    """The newest map hash at or before `before_ms`, else the map at midnight.

    A windowed bundle must start from the plan in force when the window began,
    not the plan at midnight: a schedule edit at 06:30 is what a 07:00 request
    should be read against. Falls back to the last snapshot before the day for
    a day whose journal predates every snapshot.
    """
    if before_ms is not None:
        path = day_path(root, day)
        if path.is_file():
            latest = None
            try:
                with path.open(encoding="utf-8", errors="replace") as handle:
                    for line in handle:
                        try:
                            event = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        digest = (event.get("data") or {}).get("mapHash")
                        if not digest:
                            continue
                        key = (event.get("tsMs") or 0, event.get("seq") or 0)
                        if key[0] > before_ms:
                            continue
                        if latest is None or key > latest[0]:
                            latest = (key, digest)
            except OSError:
                pass
            if latest:
                return latest[1]
    return last_map_before(root, day)


def _last_sensor(changed, event):
    data = event.get("data") or {}
    key = data.get("sensor") or data.get("room")
    previous = changed.get(key)
    current = (data.get("temp"), data.get("humidity"), data.get("battery"))
    if previous is None or previous != current:
        changed[key] = current
        return True
    return False


def filter_lines(lines, mode, start_ms=None, end_ms=None):
    """Yield the raw JSONL lines to keep, preserving the controller's own text.

    `start_ms`/`end_ms` bound a requested window in controller-local epoch
    milliseconds. An event with no numeric `tsMs` cannot be placed in a
    window, so a window drops it; a whole-day export keeps the day's file as
    it stands.
    """
    changed = {}
    for line in lines:
        text = line.strip()
        if not text:
            continue
        try:
            event = json.loads(text)
        except json.JSONDecodeError:
            continue
        if start_ms is not None or end_ms is not None:
            stamp = event.get("tsMs")
            if not isinstance(stamp, (int, float)):
                continue
            if start_ms is not None and stamp < start_ms:
                continue
            if end_ms is not None and stamp > end_ms:
                continue
        kind = event.get("type")
        if mode == "scenario" and kind == "sensor.reading":
            if not _last_sensor(changed, event):
                continue
        elif mode == "summary" and kind == "sensor.reading":
            continue
        yield text


def _sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _slug(text):
    value = re.sub(r"[^A-Za-z0-9._-]+", "-", str(text or "")).strip("-")
    return value or "rbr"


def resolve_heatlog_root(cli_root, journal_root):
    """Find the heating-CSV root: --heatlog-root, heatlog-root, then <root>/events."""
    if cli_root:
        return pathlib.Path(cli_root).expanduser()
    marker = pathlib.Path("heatlog-root")
    if marker.is_file():
        value = marker.read_text(encoding="utf-8").strip()
        if value:
            return pathlib.Path(value).expanduser()
    root = pathlib.Path(journal_root)
    if root.name == "events":
        candidate = root.parent
        if candidate.is_dir():
            return candidate
    return None


def heatlog_files(root, day):
    """Bundle-relative paths mapped to the day's heatlog CSVs, or {} if there are none."""
    if root is None:
        return {}
    root = pathlib.Path(root)
    if not root.is_dir():
        return {}
    relative_day = f"{day.year:04d}/{day.month:02d}/{day.day:02d}.csv"
    reports = {}
    for room in sorted(root.iterdir()):
        if not room.is_dir():
            continue
        source = room / relative_day
        if source.is_file():
            reports[f"reports/heatlog/{room.name}/{relative_day}"] = source
    return reports


def uptime_summary(events):
    """The day's uptime and restart account, for the bundle's manifest.

    Built from the whole day, not the requested window: a window may begin
    after a restart, but the day's stability is the context that makes the
    window readable. The controller writes `uptime.sample` once an hour and
    puts the boot facts on `session.start`; a version of the journal that
    predates the fields simply yields fewer keys here rather than invented
    ones.

    `cleanRestarts` counts starts whose previous controller session ended with
    a `session.stop`; `uncleanRestarts` counts those whose previous session
    simply stopped writing. `hostBoots` keeps one row per machine boot, with
    the wtmp verdict when a session recorded one (`cleanStop` true, false, or
    absent when wtmp could not answer).
    """
    last = None
    sessions = []
    stops = 0
    samples = 0
    clean_restarts = 0
    unclean_restarts = 0
    host_boots = {}

    def host_boot(boot):
        return host_boots.setdefault(boot, {"boot": boot})

    for event in events:
        kind = event.get("type")
        data = event.get("data") or {}
        if kind == "uptime.sample":
            samples += 1
            row = {"ts": event.get("ts")}
            for key in ("controllerUptimeSec", "hostUptimeSec"):
                if key in data:
                    row[key] = data[key]
            if len(row) > 1:
                last = row
            boot = data.get("hostBoot")
            if boot is not None:
                row_boot = host_boot(boot)
                row_boot.setdefault("evidence", "uptime.sample")
        elif kind == "session.start":
            previous = data.get("previousSession") or {}
            row = {"ts": event.get("ts"), "boot": event.get("boot")}
            for key in ("version", "controllerBoot", "hostBoot"):
                if key in data:
                    row[key] = data[key]
            if previous:
                row["previousSession"] = {
                    "cleanStop": previous.get("cleanStop"),
                    "reason": previous.get("reason"),
                    "lastType": previous.get("type"),
                }
                if previous.get("cleanStop") is True:
                    clean_restarts += 1
                elif previous.get("cleanStop") is False:
                    unclean_restarts += 1
            sessions.append(row)
            boot = data.get("hostBoot")
            if boot is not None:
                row_boot = host_boot(boot)
                previous_boot = data.get("previousBoot") or {}
                for key in ("evidence", "cleanStop", "downtimeSec",
                            "bootUptimeSec", "start", "end"):
                    if key in previous_boot:
                        row_boot[key] = previous_boot[key]
        elif kind == "session.stop":
            stops += 1
            row = {"ts": event.get("ts")}
            for key in ("reason", "controllerUptimeSec", "hostUptimeSec"):
                if key in data:
                    row[key] = data[key]
            if "controllerUptimeSec" in data:
                last = {"ts": event.get("ts"),
                        "controllerUptimeSec": data["controllerUptimeSec"]}
                if "hostUptimeSec" in data:
                    last["hostUptimeSec"] = data["hostUptimeSec"]
    return {
        "samples": samples,
        "last": last,
        "restarts": len(sessions),
        "cleanRestarts": clean_restarts,
        "uncleanRestarts": unclean_restarts,
        "stops": stops,
        "hostBoots": list(host_boots.values()),
        "sessions": sessions,
    }


def export_day(root, day, out, mode="scenario", keep=DEFAULT_KEEP, force=False,
               heatlog_root=None, mac=None, partial=False, label=None,
               requested_at=None, start_ms=None, end_ms=None,
               window_from=None, window_to=None, request_id=None):
    source = day_path(root, day)
    if not source.is_file():
        raise ExportError(f"journal-export.py: no journal day at {source}")
    original = source.read_text(encoding="utf-8", errors="replace").splitlines()
    kept = list(filter_lines(original, mode, start_ms, end_ms))
    if not kept:
        window = f" between {window_from} and {window_to}" if window_from else ""
        raise ExportError(f"journal-export.py: no events in {source}{window}")
    events = [json.loads(line) for line in kept]
    # The session context is read from the whole day, not the kept slice: a
    # window that starts after a restart still needs the system, profile and
    # version a Studio bundle carries. The filtered events stay the window's.
    # The uptime summary is built from the same whole-day events for the same
    # reason: the day's stability is the context for a window inside it.
    day_events = []
    for line in original:
        try:
            day_events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    session = next((event for event in day_events
                    if event.get("type") == "session.start"), {})
    session_data = session.get("data") or {}
    system = session_data.get("system") or "rbr"
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    if window_from and window_to:
        suffix = f"-{window_from.replace(':', '')}-{window_to.replace(':', '')}"
    elif partial and label:
        suffix = f"-{label.replace(':', '')}"
    else:
        suffix = ""
    archive = out / f"{_slug(system)}-{day.isoformat()}{suffix}.tar.gz"
    if archive.exists() and not force:
        raise ExportError(f"journal-export.py: {archive} exists (use --force)")

    with tempfile.TemporaryDirectory(prefix="rbr-journal-export-") as tmp:
        bundle = pathlib.Path(tmp)
        events_dir = bundle / "events" / f"{day.year:04d}" / f"{day.month:02d}"
        events_dir.mkdir(parents=True)
        day_file = events_dir / source.name
        day_file.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
        maps_dir = bundle / "maps"
        maps_dir.mkdir()
        hashes = []
        for event in events:
            value = (event.get("data") or {}).get("mapHash")
            if value and value not in hashes:
                hashes.append(value)
        # The map in force when the bundle's story starts is the base the
        # Studio begins from: the window's start for a windowed request, the
        # day's start otherwise. A snapshot later in the day must not become
        # the base, or the UI shows an edited schedule for the whole morning.
        base_map = map_before(root, day, start_ms)
        if base_map and base_map not in hashes:
            hashes.insert(0, base_map)
        map_rows = []
        for digest in hashes:
            source_map = root / "maps" / f"{digest}.json"
            if not source_map.is_file():
                continue
            shutil.copyfile(source_map, maps_dir / source_map.name)
            map_rows.append({"hash": digest, "bytes": source_map.stat().st_size,
                             "sha256": _sha(source_map)})
        report_rows = []
        report_sources = heatlog_files(heatlog_root, day)
        for relative, source_report in sorted(report_sources.items()):
            parts = pathlib.PurePosixPath(relative).parts
            target = bundle.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source_report, target)
            row = {"kind": "heatlog", "path": relative,
                   "bytes": source_report.stat().st_size, "sha256": _sha(source_report)}
            if len(parts) >= 3:
                row["room"] = parts[2]
            report_rows.append(row)
        first = events[0] if events else {}
        last = events[-1] if events else {}
        manifest = {
            "format": BUNDLE_FORMAT,
            "version": BUNDLE_VERSION,
            "createdAt": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "source": f"controller-export:{root}",
            "day": day.isoformat(),
            "mac": mac,
            "partial": bool(partial),
            "label": label,
            "requestedAt": requested_at,
            "requestId": request_id,
            "window": ({"from": window_from, "to": window_to}
                       if (window_from and window_to) else None),
            "events": len(events),
            "eventsBytes": day_file.stat().st_size,
            "eventsSha256": _sha(day_file),
            "firstSeq": first.get("seq"),
            "lastSeq": last.get("seq"),
            "firstTs": first.get("ts"),
            "lastTs": last.get("ts"),
            "system": session_data.get("system"),
            "profile": session_data.get("profile"),
            "profileIndex": session_data.get("profileIndex"),
            "baseMapHash": base_map or session_data.get("mapHash"),
            "tzOffsetMinutes": first.get("tzOffsetMinutes"),
            "maps": map_rows,
            "reports": report_rows,
            "uptime": uptime_summary(day_events),
            "eventsPath": day_file.relative_to(bundle).as_posix(),
            "mode": mode,
        }
        (bundle / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        with tarfile.open(archive, "w:gz") as tar:
            for name in ("manifest.json", "events", "maps"):
                tar.add(bundle / name, arcname=name)
            if (bundle / "reports").is_dir():
                tar.add(bundle / "reports", arcname="reports")

    _prune_exports(out, keep)
    return archive, manifest


def _prune_exports(out, keep):
    if keep <= 0:
        return
    archives = sorted((path for path in out.glob("*.tar.gz") if path.is_file()),
                      key=lambda path: path.stat().st_mtime, reverse=True)
    for path in archives[keep:]:
        try:
            path.unlink()
        except OSError:
            pass


def load_config(path):
    """Read the opt-in config, or {} when it is absent or unusable."""
    path = pathlib.Path(path)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        # Always visible: a config that exists but cannot be read would
        # otherwise look exactly like an opted-out installation.
        print(f"journal-export: cannot read {path}: {exc}", file=sys.stderr, flush=True)
        return {}
    return data if isinstance(data, dict) else {}


def config_enabled(config):
    value = config.get("enabled")
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in TRUE_VALUES


def _log(quiet):
    if quiet:
        return lambda message: None
    return lambda message: print(f"journal-export: {message}", flush=True)


def send_bundle(archive, manifest, config, rbr_dir, to="", smtp_port=0,
                max_email_mb=DEFAULT_MAX_EMAIL_MB, quiet=False):
    """Email one exported bundle. Returns (sent, error_message)."""
    log = _log(quiet)
    size = pathlib.Path(archive).stat().st_size
    if max_email_mb > 0 and size > max_email_mb * 1024 * 1024:
        return False, (f"{pathlib.Path(archive).name} is {size} bytes, over the "
                       f"{max_email_mb} MB mail limit — kept locally only")
    local = rbr_mail.load_local_credentials(rbr_dir, log)
    cloud = rbr_mail.fetch_cloud(rbr_dir, log)
    settings = rbr_mail.mail_settings(local, cloud)
    if smtp_port:
        settings["mail_port"] = smtp_port
    recipient = rbr_mail.resolve_recipient(
        to or config.get("address", ""), cloud, local)
    day = manifest.get("day") or "unknown day"
    system = manifest.get("system") or socket.gethostname()
    mac = str(manifest.get("mac") or "").strip()
    label = mac or system
    partial = bool(manifest.get("partial"))
    stamp = str(manifest.get("label") or "").strip()
    window = manifest.get("window") or {}
    window_from = str(window.get("from") or "").strip()
    window_to = str(window.get("to") or "").strip()
    if window_from and window_to:
        suffix = f" {window_from}-{window_to}"
        when = f", from {window_from} to {window_to}"
    elif partial and stamp:
        suffix = f" {stamp}"
        when = f", up to {stamp}"
    else:
        suffix = ""
        when = ""
    subject = f"RBR journal {label} {day}{suffix}"
    body = (
        f"Attached is the Room By Room journal bundle for {day} ({system}, {mac or 'MAC unknown'})"
        f"{when}.\n\n"
        f"{manifest.get('events', 0)} events, {len(manifest.get('maps') or [])} "
        f"map snapshot(s), {len(manifest.get('reports') or [])} heatlog CSV(s), "
        f"mode {manifest.get('mode') or 'scenario'}.\n\n"
        "It contains room and device identifiers, schedules, sensor readings "
        "and the UI requests the controller received. Keep it private.\n\n"
        "RBR Studio scans ~/RBR-journal at startup, so a mail filter can "
        "save this attachment there and the day will appear in its Journal "
        "group. The bundle can also be imported by hand with journal_ingest.py.\n")
    sent, error = rbr_mail.send_files(
        settings, recipient, subject, body, [archive], log=log)
    if not sent:
        print(f"journal-export: {error}", file=sys.stderr, flush=True)
    return sent, error


def _now_iso():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def valid_email(text):
    return bool(EMAIL_PATTERN.match(str(text or "").strip()))


def parse_hhmm(text):
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", str(text or "").strip())
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        return None
    return datetime.time(hour, minute)


def local_dt(day, clock):
    value = parse_hhmm(clock)
    if value is None:
        return None
    return datetime.datetime.combine(day, value).astimezone()


def load_request(path):
    try:
        data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RequestError(f"cannot read the request: {exc}")
    if not isinstance(data, dict):
        raise RequestError("the request is not an object")
    return data


def resolve_request(request):
    """Turn a request into export parameters, or raise RequestError."""
    email = str(request.get("email") or "").strip()
    if not valid_email(email):
        raise RequestError("a valid email address for the requester is required")
    mode = str(request.get("mode") or "scenario").strip().lower()
    if mode not in MODES:
        raise RequestError(f"unknown detail level: {mode or '(none)'}")
    try:
        offset = int(request.get("day_offset", 0))
    except (TypeError, ValueError):
        raise RequestError("day_offset must be a whole number of days")
    if offset < 0 or offset >= MAX_DAYS_BACK:
        raise RequestError(
            f"the journal keeps {MAX_DAYS_BACK} days; day_offset must be 0 to {MAX_DAYS_BACK - 1}")
    day = datetime.date.today() - datetime.timedelta(days=offset)
    from_text = str(request.get("from") or "").strip()
    to_text = str(request.get("to") or "").strip()
    if bool(from_text) != bool(to_text):
        raise RequestError("give both a start and an end time, or neither")
    partial = False
    label = None
    start_ms = end_ms = None
    now = datetime.datetime.now().astimezone()
    if from_text:
        start = local_dt(day, from_text)
        end = local_dt(day, to_text)
        if start is None or end is None:
            raise RequestError("times must be HH:MM")
        if end <= start:
            raise RequestError("the end time must be after the start time")
        if offset == 0 and end > now:
            end = now
            partial = True
            label = now.strftime("%H:%M:%S")
        start_ms = int(start.timestamp() * 1000)
        end_ms = int(end.timestamp() * 1000)
    elif offset == 0:
        day_start = datetime.datetime.combine(day, datetime.time(0, 0)).astimezone()
        start_ms = int(day_start.timestamp() * 1000)
        end_ms = int(now.timestamp() * 1000)
        partial = True
        label = now.strftime("%H:%M:%S")
    return {
        "email": email,
        "mode": mode,
        "day": day,
        "from": from_text or None,
        "to": to_text or None,
        "partial": partial,
        "label": label,
        "start_ms": start_ms,
        "end_ms": end_ms,
        "requested_at": str(request.get("requested_at") or _now_iso()),
        "id": str(request.get("id") or ""),
    }


def write_status(path, data):
    """Write the request status atomically, so the controller never reads half."""
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                         encoding="utf-8")
    os.replace(temporary, path)


def run_request(args, rbr_dir, root, heatlog_root):
    """Export and mail one requested journal, writing journal-status.json."""
    status_path = (pathlib.Path(args.status).expanduser() if args.status
                   else rbr_dir / STATUS_NAME)
    status = {"state": "running", "at": _now_iso()}
    write_status(status_path, status)
    try:
        request = load_request(args.request)
        status["email"] = str(request.get("email") or "").strip()
        resolved = resolve_request(request)
    except RequestError as exc:
        status.update(state="failed", error=str(exc), at=_now_iso())
        write_status(status_path, status)
        print(f"journal-export: {exc}", file=sys.stderr, flush=True)
        return 0
    status.update({
        "day": resolved["day"].isoformat(),
        "from": resolved["from"],
        "to": resolved["to"],
        "mode": resolved["mode"],
        "requested_at": resolved["requested_at"],
        "request_id": resolved["id"],
    })
    write_status(status_path, status)
    out = root / "exports" / "requests"
    mac = rbr_mail.local_mac(rbr_dir)
    try:
        archive, manifest = export_day(
            root, resolved["day"], out, resolved["mode"], args.keep, True,
            heatlog_root=heatlog_root, mac=mac, partial=resolved["partial"],
            label=resolved["label"], requested_at=resolved["requested_at"],
            start_ms=resolved["start_ms"], end_ms=resolved["end_ms"],
            window_from=resolved["from"], window_to=resolved["to"],
            request_id=resolved["id"])
    except ExportError as exc:
        status.update(state="unavailable", error=str(exc), at=_now_iso())
        write_status(status_path, status)
        print(f"journal-export: {exc}", file=sys.stderr, flush=True)
        return 0
    sent, error = send_bundle(
        archive, manifest, {}, rbr_dir, to=resolved["email"],
        max_email_mb=args.max_email_mb, quiet=args.quiet)
    size = pathlib.Path(archive).stat().st_size
    over = args.max_email_mb > 0 and size > args.max_email_mb * 1024 * 1024
    status.update({
        "state": "sent" if sent else ("kept" if over else "failed"),
        "error": "" if sent else error,
        "bytes": size,
        "sha256": _sha(pathlib.Path(archive)),
        "archive": str(archive),
        "events": manifest.get("events"),
        "at": _now_iso(),
    })
    write_status(status_path, status)
    if not args.quiet:
        print(f"journal-export.py: {archive} ({status['state']})")
    return 0


def main(argv=None):
    yesterday = datetime.date.today() - datetime.timedelta(days=1)
    parser = argparse.ArgumentParser(prog="journal-export.py",
                                     description="Export one journal day as an RBR Studio bundle")
    parser.add_argument("--root", help="journal root (default: journal-root, then <heatlog-root>/events)")
    parser.add_argument("--heatlog-root", help="heating-CSV root (default: heatlog-root, then <root>/.. for an events root)")
    parser.add_argument("--day", help="day to export (YYYY-MM-DD; default: yesterday)")
    parser.add_argument("--now", action="store_true",
                        help="export today's journal up to this moment, as a partial bundle")
    parser.add_argument("--start", help="start of a window to export (HH:MM; with --end)")
    parser.add_argument("--end", help="end of a window to export (HH:MM; with --start)")
    parser.add_argument("--request",
                        help="JSON request written by the controller "
                             "(email, day_offset, from, to, mode)")
    parser.add_argument("--status",
                        help=f"status file for --request (default: <dir>/{STATUS_NAME})")
    parser.add_argument("--out", help="export directory (default: <root>/exports, or "
                                      "<root>/exports/requests with --now or a window)")
    parser.add_argument("--mode", choices=("scenario", "summary", "full"), default="scenario",
                        help="scenario drops unchanged sensor repeats; summary drops sensors; full keeps all")
    parser.add_argument("--keep", type=int, default=DEFAULT_KEEP,
                        help="keep this many archives, newest first (0 disables; default: 14)")
    parser.add_argument("--force", action="store_true", help="overwrite an existing archive")
    parser.add_argument("--dir", help="controller directory holding credentials and the email config "
                                     "(default: the current directory)")
    parser.add_argument("--config", help=f"email config (default: <dir>/{CONFIG_NAME})")
    email = parser.add_mutually_exclusive_group()
    email.add_argument("--email-now", action="store_true",
                       help="email this bundle even when the config has email switched off")
    email.add_argument("--no-email", action="store_true", help="never email this run")
    parser.add_argument("--to", help="recipient, overriding the config, the cloud and `mail_to`")
    parser.add_argument("--smtp-port", type=int, default=0,
                        help="SMTP port, overriding mail_port (default: mail_port or 465)")
    parser.add_argument("--max-email-mb", type=int, default=DEFAULT_MAX_EMAIL_MB,
                        help=f"do not email bundles larger than this (0 disables; default: {DEFAULT_MAX_EMAIL_MB})")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    if args.now and args.day:
        parser.error("--now and --day cannot be used together")
    if bool(args.start) != bool(args.end):
        parser.error("--start and --end must be used together")
    root = resolve_root(args.root)
    heatlog_root = resolve_heatlog_root(args.heatlog_root, root)
    rbr_dir = pathlib.Path(args.dir).expanduser() if args.dir else pathlib.Path.cwd()
    if args.request:
        if args.now or args.day or args.start or args.end:
            parser.error("--request supplies the day and window; do not combine it with "
                         "--day, --now, --start or --end")
        return run_request(args, rbr_dir, root, heatlog_root)
    mac = rbr_mail.local_mac(rbr_dir)
    partial = bool(args.now)
    label = None
    requested_at = None
    start_ms = end_ms = None
    window_from = window_to = None
    if args.now:
        now = datetime.datetime.now().astimezone()
        day = now.date()
        label = now.strftime("%H:%M:%S")
        requested_at = now.isoformat(timespec="seconds")
    else:
        day = datetime.date.fromisoformat(args.day) if args.day else yesterday
    if args.start:
        start = local_dt(day, args.start)
        end = local_dt(day, args.end)
        if start is None or end is None:
            parser.error("times must be HH:MM")
        if end <= start:
            parser.error("--end must be after --start")
        if args.now:
            now = datetime.datetime.now().astimezone()
            if end > now:
                end = now
                partial = True
                label = now.strftime("%H:%M:%S")
            else:
                partial = False
        start_ms = int(start.timestamp() * 1000)
        end_ms = int(end.timestamp() * 1000)
        window_from, window_to = args.start, args.end
    if args.out:
        out = pathlib.Path(args.out).expanduser()
    elif partial or window_from:
        out = root / "exports" / "requests"
    else:
        out = root / "exports"
    try:
        archive, manifest = export_day(
            root, day, out, args.mode, args.keep, args.force,
            heatlog_root=heatlog_root, mac=mac, partial=partial, label=label,
            requested_at=requested_at, start_ms=start_ms, end_ms=end_ms,
            window_from=window_from, window_to=window_to)
    except ExportError as exc:
        print(exc, file=sys.stderr, flush=True)
        return 1
    if not args.quiet:
        print(f"journal-export.py: {archive}")
        print(f"  {manifest['events']} events, {len(manifest['maps'])} map(s), "
              f"{len(manifest['reports'])} heatlog CSV(s), mode {manifest['mode']}"
              + (f", partial to {label}" if partial else ""))

    config_path = (pathlib.Path(args.config).expanduser() if args.config
                   else rbr_dir / CONFIG_NAME)
    config = load_config(config_path)
    if args.no_email:
        wanted = False
    elif args.email_now:
        wanted = True
    else:
        wanted = config_enabled(config)
    if wanted:
        send_bundle(archive, manifest, config, rbr_dir, args.to, args.smtp_port,
                    args.max_email_mb, args.quiet)
    return 0


if __name__ == "__main__":
    sys.exit(main())

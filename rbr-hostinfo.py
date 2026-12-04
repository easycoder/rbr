#!/usr/bin/env python3
"""rbr-hostinfo.py - report the boot and uptime facts the journal records.

Runs as a short-lived child of the controller at start-up and prints one JSON
object on stdout. The controller folds it into `session.start` and carries the
boot identity through the session's hourly `uptime.sample` events:

    python3 rbr-hostinfo.py --journal-root /data/rbr-events

It answers two questions the controller cannot answer for itself:

  * When did this machine boot, and how long has it been up?  `/proc/uptime`
    gives the uptime, `/proc/stat` the `btime` instant, and
    `/proc/sys/kernel/random/boot_id` an identity that changes at every boot.
  * Did the previous boot end in a requested shutdown, or did the power (or
    the kernel) stop it?  wtmp has a BOOT_TIME record at each boot and a RUN_LVL
    record whose user is `shutdown` when the machine goes down cleanly.  A boot
    with no shutdown record before it was a power failure, a hard reset or a
    crash.  If wtmp is absent, rotated past the previous boot, or in a layout
    this parser does not know, the answer is `unknown` rather than a guess.

It also reads the last event in the journal, so a controller start can say
whether the previous *controller* session stopped with a `session.stop` (a
requested restart) or simply stopped writing (a kill, a crash or a watchdog
restart).

The controller is a Linux box, and the wtmp record is the `struct utmp` that
util-linux and glibc have kept at 384 bytes for the file's lifetime.  A file
whose size is not a multiple of that is treated as a layout this parser does
not know, never as a series of half-read records.

Only this script touches wtmp and /proc; the controller keeps the facts.  It
is read-only and is safe to run by hand:

    python3 rbr-hostinfo.py
    python3 rbr-hostinfo.py --wtmp /tmp/wtmp.copy --journal-root /data/rbr-events
"""

import argparse
import datetime
import json
import os
import pathlib
import struct
import sys
import time

# struct utmp, as written by glibc/util-linux on Linux (both 32- and 64-bit):
# type, pid, line[32], id[4], user[32], host[256], exit{2 shorts}, session,
# timeval{sec,usec}, addr_v6[4], unused[20].  The timeval fields are 32-bit
# even where time_t is 64-bit, to keep the on-disk format stable.
UTMP_RECORD = struct.Struct("<hxxi32s4s32s256s2hiii4i20s")
UTMP_SIZE = UTMP_RECORD.size
UTMP_BOOT_TIME = 2
UTMP_RUN_LVL = 1
SHUTDOWN_USER = b"shutdown"
# wtmp may be missing this boot's record for a moment after a very fast start,
# or the clock may have been corrected; allow this much skew when matching.
BOOT_MATCH_MS = 15 * 60 * 1000


def read_text(path):
    try:
        return pathlib.Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def host_boot_ms(proc_root):
    """The kernel's boot instant from /proc/stat `btime`, in epoch milliseconds."""
    for row in read_text(pathlib.Path(proc_root) / "stat").splitlines():
        if row.startswith("btime "):
            try:
                return int(row.split()[1]) * 1000
            except (IndexError, ValueError):
                return None
    return None


def uptime_seconds(proc_root):
    """Seconds since boot from /proc/uptime, or None."""
    pieces = read_text(pathlib.Path(proc_root) / "uptime").split()
    try:
        return round(float(pieces[0]), 3)
    except (IndexError, ValueError):
        return None


def boot_id(proc_root):
    value = read_text(pathlib.Path(proc_root) / "sys" / "kernel" / "random" / "boot_id")
    return value.strip() or None


def wtmp_boots_from_bytes(data):
    """Classify a wtmp payload; None when it is empty or not the known layout."""
    if not data or len(data) % UTMP_SIZE:
        return None
    boots = []
    for offset in range(0, len(data), UTMP_SIZE):
        fields = UTMP_RECORD.unpack_from(data, offset)
        kind = fields[0]
        user = fields[4].rstrip(b"\x00")
        seconds = fields[9]
        if kind == UTMP_BOOT_TIME:
            boots.append({"start": int(seconds) * 1000, "shutdown": None})
        elif kind == UTMP_RUN_LVL and user == SHUTDOWN_USER and boots:
            # A shutdown record belongs to the boot it ended.  A record before
            # the first BOOT_TIME belongs to a boot rotated out of the file.
            boots[-1]["shutdown"] = int(seconds) * 1000
    return boots


def wtmp_boots(path):
    """Boots recorded in wtmp, oldest first: [{"start": ms, "shutdown": ms|None}].

    `shutdown` is the instant a clean shutdown began.  None means the file has
    no shutdown record for that boot.  None is returned outright when the file
    is absent, empty, or not in the 384-byte layout.
    """
    try:
        data = pathlib.Path(path).read_bytes()
    except OSError:
        return None
    return wtmp_boots_from_bytes(data)


def previous_boot(boots, current_ms):
    """Classify the boot before this one from the wtmp records.

    Returns a small record with `evidence` set to `wtmp` when the answer comes
    from wtmp, or `unavailable`/`unknown` otherwise.  `cleanStop` is True only
    when a shutdown record lies inside the previous boot's lifetime; otherwise
    it is False when the previous boot was found and there is no record, and
    absent when the file cannot answer.
    """
    if boots is None:
        return {"evidence": "unavailable"}
    if not boots:
        return {"evidence": "unknown"}
    current = boots[-1]
    if abs(current["start"] - current_ms) > BOOT_MATCH_MS:
        # wtmp does not know this boot (a different mechanism writes it, or
        # the file was replaced).  Do not describe an older boot as "previous".
        return {"evidence": "unknown"}
    if len(boots) < 2:
        return {"evidence": "unknown", "currentStart": current["start"]}
    previous = boots[-2]
    result = {
        "evidence": "wtmp",
        "start": previous["start"],
        "cleanStop": previous["shutdown"] is not None,
    }
    if previous["shutdown"] is not None:
        result["end"] = previous["shutdown"]
        result["bootUptimeSec"] = round((previous["shutdown"] - previous["start"]) / 1000)
        result["downtimeSec"] = round((current["start"] - previous["shutdown"]) / 1000)
    return result


def last_json_line(path, tail_bytes=256 * 1024):
    """The last complete JSON line in a file, reading only its tail when possible."""
    try:
        with pathlib.Path(path).open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - tail_bytes))
            data = handle.read()
        lines = data.splitlines()
        if size > tail_bytes and lines:
            lines = lines[1:]          # the first may be a partial line
        for raw in reversed(lines):
            text = raw.strip()
            if not text:
                continue
            try:
                return json.loads(text.decode("utf-8", "replace"))
            except json.JSONDecodeError:
                continue
        if size > tail_bytes:
            # A single oversized line (an Update Profiles payload can be large):
            # fall back to the whole file rather than reporting nothing.
            return last_json_line(path, tail_bytes=size)
    except OSError:
        return None
    return None


def previous_session(journal_root, today):
    """The last journal event before this start, newest day first."""
    if not journal_root:
        return None
    root = pathlib.Path(journal_root)
    if not root.is_dir():
        return None
    candidates = []
    for path in root.glob("[0-9]*/[0-9]*/*.jsonl"):
        try:
            day = datetime.date.fromisoformat(path.stem)
        except ValueError:
            continue
        if day <= today:
            candidates.append((day, path))
    candidates.sort(reverse=True)
    for _day, path in candidates:
        event = last_json_line(path)
        if not isinstance(event, dict):
            continue
        data = event.get("data") or {}
        return {
            "boot": event.get("boot"),
            "ts": event.get("tsMs"),
            "type": event.get("type"),
            "cleanStop": event.get("type") == "session.stop",
            "reason": data.get("reason"),
        }
    return None


def host_info(args):
    proc_root = pathlib.Path(args.proc_root)
    boot = host_boot_ms(proc_root)
    record = {
        "v": 1,
        "capturedAt": int(time.time() * 1000),
        "host": {
            "boot": boot,
            "uptimeSec": uptime_seconds(proc_root),
            "bootId": boot_id(proc_root),
            "source": str(proc_root / "uptime"),
        },
    }
    if boot is not None:
        record["previousBoot"] = previous_boot(wtmp_boots(args.wtmp), boot)
    today = args.today or datetime.date.today()
    session = previous_session(args.journal_root, today)
    if session is not None:
        record["previousSession"] = session
    return record


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="rbr-hostinfo.py",
        description="Report host boot/uptime facts and classify the previous boot")
    parser.add_argument("--journal-root", default="",
                        help="journal root, to read the previous session's last event")
    parser.add_argument("--proc-root", default="/proc",
                        help="the proc filesystem to read (default /proc)")
    parser.add_argument("--wtmp", default="/var/log/wtmp",
                        help="the wtmp file to read (default /var/log/wtmp)")
    parser.add_argument("--today", type=datetime.date.fromisoformat, default=None,
                        help="today's local date (YYYY-MM-DD); defaults to the system date")
    args = parser.parse_args(argv)
    print(json.dumps(host_info(args), separators=(",", ":"), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())

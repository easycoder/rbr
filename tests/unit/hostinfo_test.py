#!/usr/bin/env python3
"""Tests for rbr-hostinfo.py - the boot and uptime record the journal keeps.

Uses a synthetic proc tree, a synthetic wtmp and a synthetic journal, so the
classification of a clean shutdown versus a power failure is exercised without
touching the test machine's own records.

Run directly:  python3 tests/unit/hostinfo_test.py
or as part of: tests/unit/run-unit-tests.sh
"""

import datetime
import importlib.util
import json
import pathlib
import struct
import subprocess
import sys
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent.parent
HELPER = REPO / "rbr-hostinfo.py"

spec = importlib.util.spec_from_file_location("rbr_hostinfo", HELPER)
hostinfo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hostinfo)

# The record layout the helper reads; kept here independently so a change to
# the helper's offsets fails a test rather than silently misreading wtmp.
UTMP = struct.Struct("<hxxi32s4s32s256s2hiii4i20s")
BOOT_TIME = 2
RUN_LVL = 1


def wtmp_record(kind, user, seconds):
    return UTMP.pack(kind, 0, b"~", b"~", user, b"", 0, 0, 0, seconds, 0,
                     0, 0, 0, 0, b"")


def boot(seconds):
    return wtmp_record(BOOT_TIME, b"reboot", seconds)


def shutdown(seconds):
    return wtmp_record(RUN_LVL, b"shutdown", seconds)


def runlevel(seconds):
    return wtmp_record(RUN_LVL, b"runlevel", seconds)


class BootClassificationTests(unittest.TestCase):
    def test_a_shutdown_record_makes_the_previous_boot_clean(self):
        data = boot(1000) + runlevel(1001) + shutdown(2000) + boot(2100)
        boots = hostinfo.wtmp_boots_from_bytes(data)
        record = hostinfo.previous_boot(boots, 2100 * 1000)
        self.assertEqual(record["evidence"], "wtmp")
        self.assertTrue(record["cleanStop"])
        self.assertEqual(record["end"], 2000 * 1000)
        self.assertEqual(record["bootUptimeSec"], 1000)
        self.assertEqual(record["downtimeSec"], 100)

    def test_no_shutdown_record_makes_the_previous_boot_unclean(self):
        data = boot(1000) + runlevel(1001) + boot(2100)
        boots = hostinfo.wtmp_boots_from_bytes(data)
        record = hostinfo.previous_boot(boots, 2100 * 1000)
        self.assertEqual(record["evidence"], "wtmp")
        self.assertFalse(record["cleanStop"])
        self.assertNotIn("end", record)

    def test_a_shutdown_before_the_first_boot_is_not_attributed_to_it(self):
        # wtmp rotation can begin with the shutdown of a boot no longer present.
        data = shutdown(100) + boot(2100)
        boots = hostinfo.wtmp_boots_from_bytes(data)
        record = hostinfo.previous_boot(boots, 2100 * 1000)
        self.assertEqual(record["evidence"], "unknown")
        self.assertNotIn("cleanStop", record)

    def test_a_wtmp_that_does_not_know_this_boot_is_unknown(self):
        data = boot(1000) + shutdown(2000) + boot(2100)
        boots = hostinfo.wtmp_boots_from_bytes(data)
        record = hostinfo.previous_boot(boots, (2100 + 3600) * 1000)
        self.assertEqual(record["evidence"], "unknown")
        self.assertNotIn("cleanStop", record)

    def test_missing_and_malformed_wtmp_are_unavailable(self):
        with tempfile.TemporaryDirectory(prefix="rbr-hostinfo-") as tmp:
            missing = pathlib.Path(tmp) / "no-wtmp"
            self.assertIsNone(hostinfo.wtmp_boots(missing))
            malformed = pathlib.Path(tmp) / "wtmp"
            malformed.write_bytes(b"\x01\x02\x03")
            self.assertIsNone(hostinfo.wtmp_boots(malformed))
        self.assertEqual(hostinfo.previous_boot(None, 0)["evidence"], "unavailable")


class PreviousSessionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="rbr-hostinfo-")
        self.root = pathlib.Path(self._tmp.name) / "events"
        self.today = datetime.date(2026, 12, 4)

    def tearDown(self):
        self._tmp.cleanup()

    def seed(self, day, events):
        directory = self.root / f"{day.year:04d}" / f"{day.month:02d}"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{day.isoformat()}.jsonl"
        path.write_text("\n".join(json.dumps(event) for event in events) + "\n",
                        encoding="utf-8")

    def test_a_session_stop_in_the_newest_day_is_a_clean_stop(self):
        self.seed(self.today, [
            {"v": 1, "tsMs": 1000, "seq": 1, "boot": 900, "type": "session.start", "data": {}},
            {"v": 1, "tsMs": 2000, "seq": 2, "boot": 900, "type": "session.stop",
             "data": {"reason": "controller restart"}},
        ])
        record = hostinfo.previous_session(self.root, self.today)
        self.assertEqual(record["type"], "session.stop")
        self.assertTrue(record["cleanStop"])
        self.assertEqual(record["reason"], "controller restart")
        self.assertEqual(record["boot"], 900)

    def test_a_last_room_state_is_an_unclean_stop(self):
        self.seed(self.today, [
            {"v": 1, "tsMs": 1000, "seq": 1, "boot": 900, "type": "session.start", "data": {}},
            {"v": 1, "tsMs": 2000, "seq": 2, "boot": 900, "type": "room.state", "data": {}},
        ])
        record = hostinfo.previous_session(self.root, self.today)
        self.assertFalse(record["cleanStop"])

    def test_yesterday_is_used_when_today_has_no_file(self):
        yesterday = self.today - datetime.timedelta(days=1)
        self.seed(yesterday, [
            {"v": 1, "tsMs": 1000, "seq": 1, "boot": 900, "type": "session.stop", "data": {}},
        ])
        record = hostinfo.previous_session(self.root, self.today)
        self.assertTrue(record["cleanStop"])

    def test_a_day_after_today_is_ignored(self):
        tomorrow = self.today + datetime.timedelta(days=1)
        self.seed(tomorrow, [
            {"v": 1, "tsMs": 1000, "seq": 1, "boot": 900, "type": "session.stop", "data": {}},
        ])
        self.assertIsNone(hostinfo.previous_session(self.root, self.today))

    def test_a_long_last_line_is_found_from_the_tail(self):
        payload = "x" * (300 * 1024)
        self.seed(self.today, [
            {"v": 1, "tsMs": 1000, "seq": 1, "boot": 900, "type": "session.stop",
             "data": {"reason": payload}},
        ])
        record = hostinfo.previous_session(self.root, self.today)
        self.assertTrue(record["cleanStop"])
        self.assertEqual(len(record["reason"]), len(payload))


class CliTests(unittest.TestCase):
    def test_the_cli_reports_proc_and_previous_boot(self):
        with tempfile.TemporaryDirectory(prefix="rbr-hostinfo-") as tmp:
            tmp = pathlib.Path(tmp)
            proc = tmp / "proc"
            (proc / "sys" / "kernel" / "random").mkdir(parents=True)
            btime = 1794911265
            (proc / "stat").write_text("cpu 1 2 3\nbtime %d\n" % btime, encoding="utf-8")
            (proc / "uptime").write_text("1234.5 987.6\n", encoding="utf-8")
            (proc / "sys" / "kernel" / "random" / "boot_id").write_text(
                "boot-one\n", encoding="utf-8")
            wtmp = tmp / "wtmp"
            wtmp.write_bytes(boot(btime - 5000) + runlevel(btime - 4000)
                             + shutdown(btime - 100) + boot(btime))
            result = subprocess.run(
                [sys.executable, str(HELPER), "--proc-root", str(proc),
                 "--wtmp", str(wtmp)],
                capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            record = json.loads(result.stdout)
            self.assertEqual(record["host"]["boot"], btime * 1000)
            self.assertEqual(record["host"]["uptimeSec"], 1234.5)
            self.assertEqual(record["host"]["bootId"], "boot-one")
            self.assertTrue(record["previousBoot"]["cleanStop"])
            self.assertEqual(record["previousBoot"]["downtimeSec"], 100)
            self.assertNotIn("previousSession", record)


if __name__ == "__main__":
    unittest.main()

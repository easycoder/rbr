#!/usr/bin/env python3
"""Tests for journal-export.py and its bundle compatibility with the importer."""

import datetime as dt
import importlib.util
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parent.parent.parent
STUDIO = REPO / "tools" / "rbr-studio"
sys.path.insert(0, str(STUDIO))
import journal_bundle  # noqa: E402

spec = importlib.util.spec_from_file_location("journal_export", REPO / "journal-export.py")
journal_export = importlib.util.module_from_spec(spec)
spec.loader.exec_module(journal_export)


class FakeSMTP:
    """The smallest SMTP client the sender touches, recording messages."""

    sent = []

    def __init__(self, host, port, timeout=None, context=None):
        self.host = host
        self.port = port

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, login, password):
        self.login_pair = (login, password)

    def starttls(self, context=None):
        pass

    def send_message(self, message):
        type(self).sent.append(message)


class ExportTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="rbr-export-test-")
        self.rbr_dir = pathlib.Path(self._tmp.name)
        self.root = pathlib.Path(self._tmp.name) / "events"
        self.out = pathlib.Path(self._tmp.name) / "exports"
        self.day = dt.date(2026, 11, 6)
        day_dir = self.root / "2026" / "11"
        day_dir.mkdir(parents=True)
        (self.root / "maps").mkdir()
        base = {"name": "Test", "profile": 0, "rooms": [], "profiles": [{"name": "Weekday", "rooms": {}}]}
        raw = json.dumps(base, sort_keys=True, separators=(",", ":")).encode()
        self.digest = __import__("hashlib").sha256(raw).hexdigest()
        (self.root / "maps" / f"{self.digest}.json").write_bytes(raw)
        start = int(dt.datetime(2026, 11, 6, 11, 0, tzinfo=dt.timezone.utc).timestamp() * 1000)
        events = [
            {"v": 1, "tsMs": start, "seq": 1, "type": "session.start",
             "data": {"system": "Test home", "profile": "Weekday", "profileIndex": 0, "mapHash": self.digest},
             "ts": "2026-11-06T11:00:00+00:00", "tzOffsetMinutes": 0},
            {"v": 1, "tsMs": start + 60000, "seq": 2, "type": "sensor.reading",
             "data": {"room": "Kitchen", "sensor": "k", "temp": 1840, "humidity": 50, "battery": 90},
             "ts": "2026-11-06T11:01:00+00:00", "tzOffsetMinutes": 0},
            {"v": 1, "tsMs": start + 120000, "seq": 3, "type": "sensor.reading",
             "data": {"room": "Kitchen", "sensor": "k", "temp": 1840, "humidity": 50, "battery": 90},
             "ts": "2026-11-06T11:02:00+00:00", "tzOffsetMinutes": 0},
            {"v": 1, "tsMs": start + 180000, "seq": 4, "type": "sensor.reading",
             "data": {"room": "Kitchen", "sensor": "k", "temp": 1850, "humidity": 50, "battery": 90},
             "ts": "2026-11-06T11:03:00+00:00", "tzOffsetMinutes": 0},
            {"v": 1, "tsMs": start + 240000, "seq": 5, "type": "room.state",
             "data": {"room": "Kitchen", "mode": "timed", "relay": "off"},
             "ts": "2026-11-06T11:04:00+00:00", "tzOffsetMinutes": 0},
        ]
        (day_dir / "2026-11-06.jsonl").write_text(
            "".join(json.dumps(event, separators=(",", ":")) + "\n" for event in events),
            encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_day_without_a_map_snapshot_carries_the_last_known_map(self):
        # The controller booted on an earlier day and the map did not change,
        # so this day's journal has no mapHash event of its own. The bundle
        # must still carry the map in force at midnight.
        day_dir = self.root / "2026" / "11"
        start = int(dt.datetime(2026, 11, 7, 0, 0, tzinfo=dt.timezone.utc).timestamp() * 1000)
        events = [
            {"v": 1, "tsMs": start, "seq": 10, "type": "room.state",
             "data": {"room": "Kitchen", "mode": "timed", "relay": "off"},
             "ts": "2026-11-07T00:00:00+00:00", "tzOffsetMinutes": 0},
            {"v": 1, "tsMs": start + 60000, "seq": 11, "type": "sensor.reading",
             "data": {"room": "Kitchen", "sensor": "k", "temp": 1850, "humidity": 50, "battery": 90},
             "ts": "2026-11-07T00:01:00+00:00", "tzOffsetMinutes": 0},
        ]
        (day_dir / "2026-11-07.jsonl").write_text(
            "".join(json.dumps(event, separators=(",", ":")) + "\n" for event in events),
            encoding="utf-8")
        archive, manifest = journal_export.export_day(
            self.root, dt.date(2026, 11, 7), self.out / "no-map", mode="scenario", keep=0)
        self.assertEqual([row["hash"] for row in manifest["maps"]], [self.digest])
        self.assertEqual(manifest["baseMapHash"], self.digest)
        opened = journal_bundle.open_bundle(archive)
        try:
            self.assertEqual(opened.load_map(self.digest)["name"], "Test")
        finally:
            opened.close()

    def test_bundle_starts_from_the_map_in_force_before_the_day(self):
        # A schedule edit on the day itself must not become the map the whole
        # day starts from: the bundle carries the previous day's last map as
        # its base, plus the day's own snapshots.
        day_dir = self.root / "2026" / "11"
        prior = {"name": "Prior", "profile": 0, "rooms": [], "profiles": [{"name": "Weekday", "rooms": {}}]}
        prior_raw = json.dumps(prior, sort_keys=True, separators=(",", ":")).encode()
        prior_digest = __import__("hashlib").sha256(prior_raw).hexdigest()
        (self.root / "maps" / f"{prior_digest}.json").write_bytes(prior_raw)
        start = int(dt.datetime(2026, 11, 5, 12, 0, tzinfo=dt.timezone.utc).timestamp() * 1000)
        (day_dir / "2026-11-05.jsonl").write_text(json.dumps({
            "v": 1, "tsMs": start, "seq": 1, "type": "plan.snapshot",
            "data": {"mapHash": prior_digest, "reason": "ui:reply"},
            "ts": "2026-11-05T12:00:00+00:00", "tzOffsetMinutes": 0,
        }) + "\n", encoding="utf-8")

        archive, manifest = journal_export.export_day(
            self.root, self.day, self.out / "with-base", mode="scenario", keep=0)
        hashes = [row["hash"] for row in manifest["maps"]]
        self.assertEqual(hashes[0], prior_digest)
        self.assertIn(self.digest, hashes)
        self.assertEqual(manifest["baseMapHash"], prior_digest)
        opened = journal_bundle.open_bundle(archive)
        try:
            self.assertEqual(opened.load_map(prior_digest)["name"], "Prior")
            self.assertEqual(opened.load_map(self.digest)["name"], "Test")
        finally:
            opened.close()

    def test_manifest_carries_the_uptime_and_restart_account(self):
        day = dt.date(2026, 11, 6)
        start = int(dt.datetime(2026, 11, 6, 0, 5, tzinfo=dt.timezone.utc).timestamp() * 1000)
        events = [
            {"v": 1, "tsMs": start, "seq": 1, "boot": start, "type": "session.start",
             "data": {"system": "Test home", "profile": "Weekday", "profileIndex": 0,
                      "mapHash": self.digest, "controllerBoot": start,
                      "hostBoot": start - 3600000, "hostUptimeSec": 3600,
                      "previousBoot": {"evidence": "wtmp", "cleanStop": True,
                                       "downtimeSec": 120, "bootUptimeSec": 86400},
                      "previousSession": {"type": "session.stop", "cleanStop": True,
                                          "reason": "update 1 -> 2"}},
             "ts": "2026-11-06T00:05:00+00:00", "tzOffsetMinutes": 0},
            {"v": 1, "tsMs": start + 3600000, "seq": 2, "boot": start,
             "type": "uptime.sample",
             "data": {"controllerBoot": start, "controllerUptimeSec": 3600,
                      "hostBoot": start - 3600000, "hostUptimeSec": 7200},
             "ts": "2026-11-06T01:05:00+00:00", "tzOffsetMinutes": 0},
            {"v": 1, "tsMs": start + 7200000, "seq": 3, "boot": start,
             "type": "session.stop",
             "data": {"reason": "update 2 -> 3", "controllerUptimeSec": 7200,
                      "hostUptimeSec": 10800},
             "ts": "2026-11-06T02:05:00+00:00", "tzOffsetMinutes": 0},
            # A restart with no session.stop before it: the previous session
            # was killed rather than asked to stop.
            {"v": 1, "tsMs": start + 7300000, "seq": 4, "boot": start + 7300000,
             "type": "session.start",
             "data": {"system": "Test home", "profile": "Weekday", "profileIndex": 0,
                      "mapHash": self.digest, "controllerBoot": start + 7300000,
                      "hostBoot": start - 3600000, "hostUptimeSec": 10900,
                      "previousSession": {"type": "room.state", "cleanStop": False}},
             "ts": "2026-11-06T02:06:40+00:00", "tzOffsetMinutes": 0},
            {"v": 1, "tsMs": start + 7300000, "seq": 5, "boot": start + 7300000,
             "type": "room.state",
             "data": {"room": "Kitchen", "mode": "timed", "relay": "off"},
             "ts": "2026-11-06T02:06:40+00:00", "tzOffsetMinutes": 0},
        ]
        self.seed_day(day, events)
        _, manifest = journal_export.export_day(self.root, day, self.out, keep=0)
        uptime = manifest["uptime"]
        self.assertEqual(uptime["samples"], 1)
        self.assertEqual(uptime["restarts"], 2)
        self.assertEqual(uptime["cleanRestarts"], 1)
        self.assertEqual(uptime["uncleanRestarts"], 1)
        self.assertEqual(uptime["stops"], 1)
        self.assertEqual(uptime["last"], {
            "ts": "2026-11-06T02:05:00+00:00",
            "controllerUptimeSec": 7200, "hostUptimeSec": 10800})
        self.assertEqual(len(uptime["hostBoots"]), 1)
        boot = uptime["hostBoots"][0]
        self.assertTrue(boot["cleanStop"])
        self.assertEqual(boot["downtimeSec"], 120)
        self.assertEqual(boot["evidence"], "wtmp")
        self.assertEqual(uptime["sessions"][0]["previousSession"]["reason"], "update 1 -> 2")

    def test_scenario_mode_drops_repeated_sensor_values_and_preserves_bundle(self):
        archive, manifest = journal_export.export_day(
            self.root, self.day, self.out, mode="scenario", keep=2)
        self.assertTrue(archive.is_file())
        self.assertEqual(manifest["events"], 4)  # session, 2 sensor values, room state
        opened = journal_bundle.open_bundle(archive)
        try:
            self.assertEqual(opened.manifest["day"], "2026-11-06")
            self.assertEqual(opened.manifest["system"], "Test home")
            self.assertEqual(opened.load_map(self.digest)["name"], "Test")
            events = journal_bundle.read_events(opened.events_path)
            self.assertEqual([event["type"] for event in events],
                             ["session.start", "sensor.reading", "sensor.reading", "room.state"])
            self.assertEqual([event["data"].get("temp") for event in events
                              if event["type"] == "sensor.reading"], [1840, 1850])
        finally:
            opened.close()

    def test_full_and_summary_modes(self):
        _, full = journal_export.export_day(self.root, self.day, self.out / "full",
                                           mode="full", keep=0)
        self.assertEqual(full["events"], 5)
        _, summary = journal_export.export_day(self.root, self.day, self.out / "summary",
                                              mode="summary", keep=0)
        self.assertEqual(summary["events"], 2)  # session and room state

    def test_export_retention_keeps_newest_archives(self):
        first = self.out / "old.tar.gz"
        second = self.out / "new.tar.gz"
        self.out.mkdir(parents=True)
        first.write_text("old", encoding="utf-8")
        second.write_text("new", encoding="utf-8")
        import os
        os.utime(first, (1, 1))
        os.utime(second, (2, 2))
        journal_export._prune_exports(self.out, 1)
        self.assertFalse(first.exists())
        self.assertTrue(second.exists())

    def test_now_exports_a_partial_bundle_into_the_requests_folder(self):
        today = dt.date.today()
        day_dir = self.root / f"{today.year:04d}" / f"{today.month:02d}"
        day_dir.mkdir(parents=True, exist_ok=True)
        source = self.root / "2026" / "11" / "2026-11-06.jsonl"
        target = day_dir / f"{today.isoformat()}.jsonl"
        target.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
        status = journal_export.main([
            "--root", str(self.root), "--now", "--no-email", "--dir", str(self.rbr_dir),
            "--quiet",
        ])
        self.assertEqual(status, 0)
        archives = list((self.root / "exports" / "requests").glob("*.tar.gz"))
        self.assertEqual(len(archives), 1, archives)
        opened = journal_bundle.open_bundle(archives[0])
        try:
            self.assertTrue(opened.manifest["partial"])
            self.assertRegex(opened.manifest["label"], r"^\d{2}:\d{2}:\d{2}$")
            self.assertEqual(opened.manifest["day"], today.isoformat())
        finally:
            opened.close()

    def test_partial_now_bundle_is_labelled_and_subject_carries_the_time(self):
        self.write_controller(None)
        archive, manifest = journal_export.export_day(
            self.root, self.day, self.out, partial=True, label="12:34:56",
            requested_at="2026-11-06T12:34:56+00:00", mac="00:e0:27:5b:31:40")
        self.assertTrue(archive.name.endswith("-123456.tar.gz"), archive.name)
        self.assertTrue(manifest["partial"])
        self.assertEqual(manifest["label"], "12:34:56")
        self.assertEqual(manifest["requestedAt"], "2026-11-06T12:34:56+00:00")
        with mock.patch.object(journal_export.rbr_mail, "fetch_cloud", return_value={}):
            with mock.patch.object(journal_export.rbr_mail, "send_files",
                                   return_value=(True, "")) as send:
                journal_export.send_bundle(
                    archive, manifest, {"address": "owner@example.com"},
                    self.rbr_dir, quiet=True)
        subject = send.call_args[0][2]
        self.assertEqual(subject,
                         "RBR journal 00:e0:27:5b:31:40 2026-11-06 12:34:56")

    def test_bundle_carries_the_day_heatlog_csvs(self):
        heatlog = pathlib.Path(self._tmp.name) / "heating-data"
        kitchen = heatlog / "Kitchen" / "2026" / "11"
        office = heatlog / "Office" / "2026" / "11"
        kitchen.mkdir(parents=True)
        office.mkdir(parents=True)
        (kitchen / "06.csv").write_text("30504123,207,205,p\n", encoding="utf-8")
        (office / "06.csv").write_text("30504123,200,190,c\n", encoding="utf-8")
        (kitchen / "05.csv").write_text("30504000,200,200,o\n", encoding="utf-8")

        archive, manifest = journal_export.export_day(
            self.root, self.day, self.out, heatlog_root=heatlog)
        self.assertEqual([row["room"] for row in manifest["reports"]], ["Kitchen", "Office"])
        self.assertTrue(all(row["kind"] == "heatlog" for row in manifest["reports"]))

        opened = journal_bundle.open_bundle(archive)
        try:
            self.assertEqual(
                (opened.reports_dir / "heatlog" / "Kitchen" / "2026" / "11" / "06.csv")
                .read_text(encoding="utf-8"),
                "30504123,207,205,p\n")
            self.assertFalse(
                (opened.reports_dir / "heatlog" / "Kitchen" / "2026" / "11" / "05.csv").exists())
        finally:
            opened.close()

    def test_bundle_without_heatlog_root_has_no_reports(self):
        _, manifest = journal_export.export_day(
            self.root, self.day, self.out, heatlog_root=None)
        self.assertEqual(manifest["reports"], [])

    # --- a requested window and the request mode ------------------------

    def seed_day(self, day, events):
        day_dir = self.root / f"{day.year:04d}" / f"{day.month:02d}"
        day_dir.mkdir(parents=True, exist_ok=True)
        (day_dir / f"{day.isoformat()}.jsonl").write_text(
            "".join(json.dumps(event, separators=(",", ":")) + "\n" for event in events),
            encoding="utf-8")

    def today_events(self):
        today = dt.date.today()
        start = int(dt.datetime.combine(today, dt.time(11, 0)).astimezone().timestamp() * 1000)

        def stamp(minutes):
            moment = dt.datetime.combine(today, dt.time(11, minutes)).astimezone()
            return moment.isoformat()

        return today, [
            {"v": 1, "tsMs": start, "seq": 1, "type": "session.start",
             "data": {"system": "Test home", "profile": "Weekday", "profileIndex": 0,
                      "mapHash": self.digest},
             "ts": stamp(0), "tzOffsetMinutes": 0},
            {"v": 1, "tsMs": start + 60000, "seq": 2, "type": "sensor.reading",
             "data": {"room": "Kitchen", "sensor": "k", "temp": 1840, "humidity": 50,
                      "battery": 90},
             "ts": stamp(1), "tzOffsetMinutes": 0},
            {"v": 1, "tsMs": start + 120000, "seq": 3, "type": "sensor.reading",
             "data": {"room": "Kitchen", "sensor": "k", "temp": 1840, "humidity": 50,
                      "battery": 90},
             "ts": stamp(2), "tzOffsetMinutes": 0},
            {"v": 1, "tsMs": start + 180000, "seq": 4, "type": "room.state",
             "data": {"room": "Kitchen", "mode": "timed", "relay": "off"},
             "ts": stamp(3), "tzOffsetMinutes": 0},
        ]

    def run_request(self, request):
        FakeSMTP.sent = []
        path = self.rbr_dir / "journal-request.json"
        path.write_text(json.dumps(request), encoding="utf-8")
        with mock.patch.object(journal_export.rbr_mail, "fetch_cloud", return_value={}):
            with mock.patch.object(journal_export.rbr_mail.smtplib, "SMTP", FakeSMTP):
                with mock.patch.object(journal_export.rbr_mail.smtplib, "SMTP_SSL", FakeSMTP):
                    return journal_export.main([
                        "--root", str(self.root), "--dir", str(self.rbr_dir),
                        "--request", str(path), "--quiet"])

    def status(self):
        return json.loads((self.rbr_dir / "journal-status.json").read_text(encoding="utf-8"))

    def test_an_hour_window_keeps_only_that_window(self):
        today, events = self.today_events()
        self.seed_day(today, events)
        start = int(dt.datetime.combine(today, dt.time(11, 1)).astimezone().timestamp() * 1000)
        end = int(dt.datetime.combine(today, dt.time(11, 2)).astimezone().timestamp() * 1000)
        archive, manifest = journal_export.export_day(
            self.root, today, self.out / "window", mode="scenario", keep=0,
            start_ms=start, end_ms=end, window_from="11:01", window_to="11:02")
        self.assertEqual(manifest["window"], {"from": "11:01", "to": "11:02"})
        # The 11:01 reading survives; the identical 11:02 reading is the repeat
        # scenario mode drops, and the session record outside the window is
        # context for the manifest only.
        self.assertEqual(manifest["events"], 1)
        self.assertEqual(manifest["system"], "Test home")
        self.assertIn("11:01", manifest["firstTs"])
        self.assertTrue(archive.name.endswith("-1101-1102.tar.gz"), archive.name)

    def test_a_request_exports_the_window_and_mails_the_requester(self):
        today, events = self.today_events()
        self.seed_day(today, events)
        self.write_controller(None)
        (self.rbr_dir / ".mac_override").write_text("00:e0:27:5b:31:40\n", encoding="utf-8")
        status = self.run_request({
            "email": "admin@example.com", "day_offset": 0,
            "from": "11:00", "to": "11:02", "mode": "scenario"})
        self.assertEqual(status, 0)
        result = self.status()
        self.assertEqual(result["state"], "sent")
        self.assertEqual(result["email"], "admin@example.com")
        self.assertEqual(result["day"], today.isoformat())
        self.assertEqual(result["from"], "11:00")
        self.assertEqual(result["to"], "11:02")
        self.assertEqual(result["events"], 2)
        self.assertGreater(result["bytes"], 0)
        self.assertEqual(len(FakeSMTP.sent), 1)
        message = FakeSMTP.sent[0]
        self.assertEqual(message["To"], "admin@example.com")
        self.assertIn(today.isoformat(), message["Subject"])
        self.assertIn("11:00-11:02", message["Subject"])
        attachments = list(message.iter_attachments())
        self.assertEqual(len(attachments), 1)
        self.assertTrue(attachments[0].get_filename().endswith("-1100-1102.tar.gz"),
                        attachments[0].get_filename())

    def test_a_request_without_a_usable_address_fails_and_says_so(self):
        self.write_controller(None)
        status = self.run_request({"email": "not-an-address", "day_offset": 0,
                                   "mode": "scenario"})
        self.assertEqual(status, 0)
        result = self.status()
        self.assertEqual(result["state"], "failed")
        self.assertIn("email", result["error"])
        self.assertEqual(FakeSMTP.sent, [])

    def test_a_request_for_a_day_that_is_gone_is_unavailable(self):
        self.write_controller(None)
        status = self.run_request({"email": "admin@example.com", "day_offset": 9,
                                   "mode": "scenario"})
        self.assertEqual(status, 0)
        self.assertEqual(self.status()["state"], "unavailable")
        self.assertIn("no journal day", self.status()["error"])

    def test_a_window_with_no_events_is_unavailable(self):
        today, events = self.today_events()
        self.seed_day(today, events)
        self.write_controller(None)
        status = self.run_request({"email": "admin@example.com", "day_offset": 0,
                                   "from": "22:00", "to": "22:30", "mode": "scenario"})
        self.assertEqual(status, 0)
        self.assertEqual(self.status()["state"], "unavailable")

    # --- email delivery -------------------------------------------------

    def write_controller(self, config=None, **credentials):
        base = {
            "mail_server": "smtp.example.net",
            "mail_port": 465,
            "mail_login": "login@example.net",
            "mail_password": "secret",
            "mail_from": "login@example.net",
        }
        base.update(credentials)
        (self.rbr_dir / "credentials").write_text(json.dumps(base), encoding="utf-8")
        path = self.rbr_dir / "journal-export-config.json"
        if config is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(json.dumps(config), encoding="utf-8")

    def run_export(self, *extra):
        FakeSMTP.sent = []
        arguments = ["--root", str(self.root), "--day", "2026-11-06",
                     "--out", str(self.out), "--dir", str(self.rbr_dir), "--quiet"]
        arguments.extend(extra)
        with mock.patch.object(journal_export.rbr_mail, "fetch_cloud", return_value={}):
            with mock.patch.object(journal_export.rbr_mail.smtplib, "SMTP", FakeSMTP):
                with mock.patch.object(journal_export.rbr_mail.smtplib, "SMTP_SSL", FakeSMTP):
                    return journal_export.main(arguments)

    def test_enabled_config_emails_the_exported_bundle(self):
        self.write_controller({"enabled": "yes", "address": "owner@example.com"})
        (self.rbr_dir / ".mac_override").write_text("00:e0:27:5b:31:40\n", encoding="utf-8")
        status = self.run_export()
        self.assertEqual(status, 0)
        self.assertEqual(len(FakeSMTP.sent), 1)
        message = FakeSMTP.sent[0]
        self.assertEqual(message["Subject"], "RBR journal 00:e0:27:5b:31:40 2026-11-06")
        self.assertEqual(message["To"], "owner@example.com")
        attachments = list(message.iter_attachments())
        self.assertEqual(len(attachments), 1)
        self.assertTrue(attachments[0].get_filename().endswith(".tar.gz"))
        archive = next(self.out.glob("*.tar.gz"))
        self.assertEqual(attachments[0].get_content(), archive.read_bytes())
        opened = journal_bundle.open_bundle(archive)
        try:
            self.assertEqual(opened.manifest["mac"], "00:e0:27:5b:31:40")
        finally:
            opened.close()

    def test_email_stays_off_without_an_enabled_config(self):
        self.write_controller(None)
        self.run_export()
        self.assertEqual(FakeSMTP.sent, [])
        self.write_controller({"enabled": "no", "address": "owner@example.com"})
        self.run_export("--force")
        self.assertEqual(FakeSMTP.sent, [])

    def test_flags_override_the_config(self):
        self.write_controller({"enabled": "no", "address": "owner@example.com"})
        self.run_export("--email-now")
        self.assertEqual(len(FakeSMTP.sent), 1)
        self.write_controller({"enabled": "yes", "address": "owner@example.com"})
        self.run_export("--no-email", "--force")
        self.assertEqual(FakeSMTP.sent, [])

    def test_a_send_failure_leaves_the_archive_and_exits_zero(self):
        self.write_controller({"enabled": "yes"})
        status = self.run_export()
        self.assertEqual(status, 0)
        self.assertEqual(FakeSMTP.sent, [])
        self.assertTrue(any(self.out.glob("*.tar.gz")))


if __name__ == "__main__":
    unittest.main()

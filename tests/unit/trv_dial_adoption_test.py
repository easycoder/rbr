#!/usr/bin/env python3
"""
trv_dial_adoption_test.py - a report is not a dial change until nothing else explains it.

Run directly:  python3 tests/unit/trv_dial_adoption_test.py
or as part of: tests/unit/run-unit-tests.sh

Why this exists. `SyncTrvLocalSetpoint` treats a valve setpoint that differs
from the last commanded one as a person turning the dial and writes it into the
room's schedule. A battery valve applies a queued command at its next wake and
reports the value being replaced until then, so the window after every command
looks exactly like a dial change. On 2026-11-24 that answered the wrong
question at every period boundary: the controller adopted the valve's
pre-command report, the plan bounced 20 -> 12 -> 20 -> 12, and map snapshots
caught period temperatures rewritten with it.

The report of 2026-11-29 set the policy: dial changes are rare and the user is
not trained to use them, so when in doubt, do not suspect interference. The
routine now records every report first and adopts only a value that has
changed since the last look, has stood still for ten minutes, differs by at
least a degree, and arrives while the plan is holding a target — a running
period, On or Boost. A Timed gap is at background and an Off room is out of
the system; neither takes a dial change.

The routine is extracted from controller.allspeak at run time, with the
converter it calls and a stub for ForceUpdate, so the test exercises the code
that ships.
"""

import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent.parent
CONTROLLER = REPO / "controller.allspeak"

ROUTINES = ("SyncTrvLocalSetpoint", "ForgetTrvReport", "ConvertTempToInt")

DECLARATIONS = """\
dictionary Room
dictionary ZigbeeTrvs
dictionary TrvState
dictionary TrvReportSeen
dictionary TrvReportSeenAt
variable TrvName
variable TrvReported
variable TrvReportedText
variable TrvStateMode
variable TrvSetpointWas
variable TrvReportedInt
variable TrvWasInt
variable TrvDelta
variable TrvPeriodIdx
list TrvPeriods
dictionary TrvPeriod
variable TrvSeenInt
variable TrvSeenSince
variable TrvSeenFor
variable TrvFallback
variable TrvBiasWas
variable Temp
variable Mode
variable MapHasChanged
variable TempText
variable S
"""

DRIVER = """\
gosub to ResetProbe

! A report never seen before is recorded, not adopted: a command of ours still
! waiting for the valve's next wake looks exactly like this.
set entry `trvsetpoint` of Room to `12.0`
set entry `target` of Room to 12
put `{"T1":{"setpoint":"20.0","system_mode":"heat"}}` into TempText
put json TempText into ZigbeeTrvs
gosub to SyncTrvLocalSetpoint
put entry `target` of Room into S
log `PROBE first-target=` cat S
put entry `T1` of TrvReportSeen into S
log `PROBE first-seen=` cat S

! A value that was only ever seeded can never be adopted, however long it
! stands: it may be the report our command is about to replace.
set entry `trvsetpoint` of Room to `12.0`
set entry `target` of Room to 12
put `{"T1":{"setpoint":"20.0","system_mode":"heat"}}` into TempText
put json TempText into ZigbeeTrvs
set entry `T1` of TrvReportSeen to 2000
set entry `T1` of TrvReportSeenAt to 0
gosub to SyncTrvLocalSetpoint
put entry `target` of Room into S
log `PROBE seeded-target=` cat S

! The report changing to the value we just commanded is our command landing.
set entry `trvsetpoint` of Room to `12.0`
set entry `target` of Room to 12
put `{"T1":{"setpoint":"12.0","system_mode":"heat"}}` into TempText
put json TempText into ZigbeeTrvs
set entry `T1` of TrvReportSeen to 2000
gosub to SeenLongAgo
gosub to SyncTrvLocalSetpoint
put entry `target` of Room into S
log `PROBE applied-target=` cat S
put entry `T1` of TrvReportSeen into S
log `PROBE applied-seen=` cat S

! A changed report that has only just arrived is held until it stands still.
set entry `trvsetpoint` of Room to `20.0`
set entry `target` of Room to 20
put `{"T1":{"setpoint":"22.0","system_mode":"heat"}}` into TempText
put json TempText into ZigbeeTrvs
set entry `T1` of TrvReportSeen to 2000
gosub to SeenRecently
gosub to SyncTrvLocalSetpoint
put entry `target` of Room into S
log `PROBE fresh-target=` cat S

! A changed report that has stood still is a dial change, and is adopted.
set entry `trvsetpoint` of Room to `20.0`
set entry `target` of Room to 20
set entry `period` of Room to 0
put `{"T1":{"setpoint":"22.0","system_mode":"heat"}}` into TempText
put json TempText into ZigbeeTrvs
set entry `T1` of TrvReportSeen to 2200
gosub to SeenLongAgo
gosub to SyncTrvLocalSetpoint
put entry `target` of Room into S
log `PROBE dial-target=` cat S
put entry `trvsetpoint` of Room into S
log `PROBE dial-setpoint=` cat S

! Under a degree is not a dial change, even when it has stood still.
set entry `trvsetpoint` of Room to `20.0`
set entry `target` of Room to 20
put `{"T1":{"setpoint":"20.5","system_mode":"heat"}}` into TempText
put json TempText into ZigbeeTrvs
set entry `T1` of TrvReportSeen to 2050
gosub to SeenLongAgo
gosub to SyncTrvLocalSetpoint
put entry `target` of Room into S
log `PROBE small-target=` cat S

! A valve reporting itself off is not a hand on the dial.
set entry `trvsetpoint` of Room to `20.0`
set entry `target` of Room to 20
put `{"T1":{"setpoint":"4.0","system_mode":"off"}}` into TempText
put json TempText into ZigbeeTrvs
set entry `T1` of TrvReportSeen to 400
gosub to SeenLongAgo
gosub to SyncTrvLocalSetpoint
put entry `target` of Room into S
log `PROBE frost-target=` cat S

! A Timed gap is at background, which RBR owns: a change there is ignored.
set entry `trvsetpoint` of Room to `20.0`
set entry `target` of Room to 20
set entry `period` of Room to -1
put `{"T1":{"setpoint":"22.0","system_mode":"heat"}}` into TempText
put json TempText into ZigbeeTrvs
set entry `T1` of TrvReportSeen to 2200
gosub to SeenLongAgo
gosub to SyncTrvLocalSetpoint
put entry `target` of Room into S
log `PROBE gap-target=` cat S

! An Off room is out of the system: a change does not switch it on.
set entry `trvsetpoint` of Room to `20.0`
set entry `target` of Room to 20
put `off` into Mode
put `{"T1":{"setpoint":"22.0","system_mode":"heat"}}` into TempText
put json TempText into ZigbeeTrvs
set entry `T1` of TrvReportSeen to 2200
gosub to SeenLongAgo
gosub to SyncTrvLocalSetpoint
put entry `target` of Room into S
log `PROBE off-target=` cat S
put `absent` into S
if Room has entry `mode` put entry `mode` of Room into S
log `PROBE off-mode=` cat S
put `timed` into Mode

! A null setpoint in zigbee-trv.json arrives as the text None; it must not
! reach the converter, which stops the controller on it.
set entry `trvsetpoint` of Room to `20.0`
set entry `target` of Room to 20
put `{"T1":{"setpoint":"None","system_mode":"heat"}}` into TempText
put json TempText into ZigbeeTrvs
set entry `T1` of TrvReportSeen to 2000
gosub to SeenLongAgo
gosub to SyncTrvLocalSetpoint
put entry `target` of Room into S
log `PROBE null-target=` cat S

! A setpoint change drops the record, so the report it replaces seeds afresh
! and cannot be adopted as soon as the plan moves.
set entry `trvsetpoint` of Room to `12.0`
set entry `target` of Room to 12
put `{"T1":{"setpoint":"20.0","system_mode":"heat"}}` into TempText
put json TempText into ZigbeeTrvs
set entry `T1` of TrvReportSeen to 2000
gosub to SeenLongAgo
gosub to ForgetTrvReport
gosub to SyncTrvLocalSetpoint
put entry `target` of Room into S
log `PROBE forgotten-target=` cat S
put entry `T1` of TrvReportSeenAt into S
log `PROBE forgotten-at=` cat S

! The fallback's shifted value is ours. It is recorded, not adopted, so it
! cannot look new when the fallback ends.
set entry `trvsetpoint` of Room to `20.0`
set entry `target` of Room to 20
set entry `period` of Room to 0
put `{"T1":{"setpoint":"21.2","system_mode":"heat"}}` into TempText
put json TempText into ZigbeeTrvs
set entry `T1` of TrvReportSeen to 2000
gosub to SeenLongAgo
set TrvFallback
gosub to SyncTrvLocalSetpoint
clear TrvFallback
put entry `target` of Room into S
log `PROBE fallback-target=` cat S
put entry `T1` of TrvReportSeen into S
log `PROBE fallback-seen=` cat S

! The exit cycle still reports the shifted value; it is not adopted either.
set TrvBiasWas to `yes`
gosub to SyncTrvLocalSetpoint
put entry `target` of Room into S
log `PROBE exit-target=` cat S
clear TrvBiasWas
stop

SeenLongAgo:
    put now into S
    take 600000 from S
    set entry `T1` of TrvReportSeenAt to S
    return

SeenRecently:
    put now into S
    take 60000 from S
    set entry `T1` of TrvReportSeenAt to S
    return

ResetProbe:
    reset Room
    reset ZigbeeTrvs
    reset TrvReportSeen
    reset TrvReportSeenAt
    put `T1` into TrvName
    set entry `trv` of Room to `T1`
    put `timed` into Mode
    clear TrvFallback
    put empty into TrvBiasWas
    clear MapHasChanged
    put empty into S
    return

ForceUpdate:
    set MapHasChanged
    return
"""


def extract_routine(source, label):
    lines = source.split("\n")
    try:
        start = lines.index(label + ":")
    except ValueError:
        raise AssertionError(
            f"routine '{label}:' not found in {CONTROLLER.name} at column 0 — "
            "the extractor relies on that convention; update this test if the "
            "file was reorganised")
    end = start + 1
    while end < len(lines) and not lines[end].startswith("!! "):
        end += 1
    return "\n".join(lines[start:end]).rstrip()


def build_probe():
    source = CONTROLLER.read_text(encoding="utf-8")
    return "\n".join([
        "info `trv dial adoption probe`",
        "",
        "script TrvDialProbe",
        "",
        DECLARATIONS.strip(),
        "",
        DRIVER.strip(),
        "",
        "\n\n".join(extract_routine(source, r) for r in ROUTINES),
        "",
        "script end",
        "",
    ])


def run_probe():
    binary = os.environ.get("ALLSPEAK", "allspeak")
    if not shutil.which(binary.split()[0]):
        raise unittest.SkipTest(f"{binary} not found — install AllSpeak to run this test")
    with tempfile.TemporaryDirectory() as tmp:
        probe = pathlib.Path(tmp) / "trv-dial-probe.allspeak"
        probe.write_text(build_probe(), encoding="utf-8")
        proc = subprocess.run([binary, str(probe)], capture_output=True, text=True, timeout=120)
    output = proc.stdout + proc.stderr
    if "Compile error" in output or "Runtime Error" in output:
        raise AssertionError("the probe did not run cleanly:\n" + output.strip())
    values = {}
    for line in output.splitlines():
        m = re.search(r"PROBE ([a-z-]+)=(.*)$", line)
        if m:
            values[m.group(1)] = m.group(2).strip()
    if not values:
        raise AssertionError("the probe produced no PROBE lines:\n" + output.strip())
    return values


class TrvDialAdoption(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.v = run_probe()

    def test_a_report_is_recorded_before_it_is_judged(self):
        self.assertEqual(self.v["first-target"], "12")
        self.assertEqual(self.v["first-seen"], "2000")

    def test_a_seeded_report_is_never_a_dial_change(self):
        self.assertEqual(self.v["seeded-target"], "12")

    def test_a_null_report_is_ignored(self):
        self.assertEqual(self.v["null-target"], "20")

    def test_a_setpoint_change_forgets_the_report_it_replaces(self):
        self.assertEqual(self.v["forgotten-target"], "12")
        self.assertEqual(self.v["forgotten-at"], "0")

    def test_our_own_value_landing_is_not_a_dial_change(self):
        self.assertEqual(self.v["applied-target"], "12")
        self.assertEqual(self.v["applied-seen"], "1200")

    def test_a_fresh_change_is_held_until_it_stands_still(self):
        self.assertEqual(self.v["fresh-target"], "20")

    def test_a_settled_change_is_adopted(self):
        self.assertEqual(self.v["dial-target"], "22.0")
        self.assertEqual(self.v["dial-setpoint"], "22.0")

    def test_a_small_difference_is_not_a_dial_change(self):
        self.assertEqual(self.v["small-target"], "20")

    def test_a_frost_setpoint_is_not_a_dial_change(self):
        self.assertEqual(self.v["frost-target"], "20")

    def test_a_timed_gap_does_not_take_a_dial_change(self):
        self.assertEqual(self.v["gap-target"], "20")

    def test_an_off_room_is_not_switched_on_by_a_dial_change(self):
        self.assertEqual(self.v["off-target"], "20")
        self.assertEqual(self.v["off-mode"], "absent")

    def test_the_shifted_setpoint_is_recorded_but_not_adopted(self):
        self.assertEqual(self.v["fallback-target"], "20")
        self.assertEqual(self.v["fallback-seen"], "2120")

    def test_the_shifted_setpoint_is_not_adopted_on_the_exit_cycle(self):
        self.assertEqual(self.v["exit-target"], "20")


if __name__ == "__main__":
    unittest.main(verbosity=2)

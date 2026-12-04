#!/usr/bin/env python3
"""
trv_setpoint_test.py - the valve is held at the same target the relay path decides on.

Run directly:  python3 tests/unit/trv_setpoint_test.py
or as part of: tests/unit/run-unit-tests.sh

Why this exists. Until 2026-11-29 a Timed room's valve was sent `Room.target`
whenever no period was running, and nothing writes the resolved background
target into that field. A gap therefore held the valve at the last stored
comfort temperature — the previous period's — so rooms stayed at 19-21 C all
night with the relay off, the heatlog at 12, and the card showing "Off until
08:30" beside the valve's own "heating" (the Newton12 report of that day).

The valve must follow the same number SetRelay compares against: the running
period's temperature, the background temperature in a gap, or the period an
Advance brings forward. On and Boost still hold the setpoint the user chose.

The routine is extracted from controller.allspeak at run time, with the
background-target routine and converter it calls, so the test exercises the
code that ships.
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

ROUTINES = ("ChooseTrvSetpoint", "PeriodsBackgroundTarget", "ConvertTempToInt")

DECLARATIONS = """\
dictionary Room
dictionary Map
variable Mode
variable Target
variable Temp
variable TrvSetpoint
variable TrvPeriodIdx
variable TrvTargetHundredths
variable TrvTargetWhole
variable TrvTargetDeg
variable TrvTargetFrac
"""

DRIVER = """\
gosub to ResetProbe

! A running period holds the period's temperature, which Target already carries.
set entry `period` of Room to 0
put 1950 into Target
gosub to ChooseTrvSetpoint
log `PROBE period=` cat TrvSetpoint

! A gap holds the background temperature, not the stale Room.target or Target.
set entry `period` of Room to -1
set entry `target` of Room to 21
put 2100 into Target
set entry `background-temp` of Map to 18
gosub to ChooseTrvSetpoint
log `PROBE gap=` cat TrvSetpoint

! A fractional background is carried to a tenth.
set entry `background-temp` of Map to `17.5`
gosub to ChooseTrvSetpoint
log `PROBE gapfrac=` cat TrvSetpoint

! No background configured falls back to 12 C.
reset Map
gosub to ChooseTrvSetpoint
log `PROBE gapdefault=` cat TrvSetpoint

! A Timed room with no periods entry at all is also a gap.
reset Room
put `timed` into Mode
set entry `background-temp` of Map to 18
gosub to ChooseTrvSetpoint
log `PROBE noperiod=` cat TrvSetpoint

! On holds the setpoint the user chose.
put `on` into Mode
set entry `target` of Room to `21.0`
gosub to ChooseTrvSetpoint
log `PROBE on=` cat TrvSetpoint

! Boost likewise, including a whole-number target.
put `boost` into Mode
set entry `target` of Room to 20
gosub to ChooseTrvSetpoint
log `PROBE boost=` cat TrvSetpoint

! Off with nothing held falls back to 20 C; the mode already says off.
put `off` into Mode
reset Room
gosub to ChooseTrvSetpoint
log `PROBE fallback=` cat TrvSetpoint
stop

ResetProbe:
    reset Room
    reset Map
    put `timed` into Mode
    put empty into Target
    put empty into TrvSetpoint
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
        "info `trv setpoint probe`",
        "",
        "script TrvSetpointProbe",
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
        probe = pathlib.Path(tmp) / "trv-setpoint-probe.allspeak"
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


class TrvSetpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.v = run_probe()

    def test_a_running_period_holds_its_temperature(self):
        self.assertEqual(self.v["period"], "19.5")

    def test_a_gap_holds_the_background_temperature(self):
        self.assertEqual(self.v["gap"], "18.0")

    def test_a_fractional_background_is_carried_to_a_tenth(self):
        self.assertEqual(self.v["gapfrac"], "17.5")

    def test_the_default_background_is_twelve(self):
        self.assertEqual(self.v["gapdefault"], "12.0")

    def test_a_room_with_no_periods_is_at_background(self):
        self.assertEqual(self.v["noperiod"], "18.0")

    def test_on_holds_the_chosen_setpoint(self):
        self.assertEqual(self.v["on"], "21.0")

    def test_boost_holds_the_chosen_setpoint(self):
        self.assertEqual(self.v["boost"], "20")

    def test_off_with_nothing_held_falls_back(self):
        self.assertEqual(self.v["fallback"], "20")


if __name__ == "__main__":
    unittest.main(verbosity=2)

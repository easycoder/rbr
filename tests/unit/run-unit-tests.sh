#!/bin/bash
#
# Run the AllSpeak unit tests in this directory (tests/unit/*.allspeak) using the
# new testing vocabulary (`check`, `test ... end test`, `allspeak --test`).
#
# Requires an AllSpeak runtime that implements the vocabulary — version
# 2608201436 or newer. Older runtimes treat `--test` as a script name and
# fail with a traceback; this runner detects that and says so.
#
# Usage:
#   ./tests/unit/run-unit-tests.sh
#
# The ALLSPEAK env var overrides the binary (e.g. to run a dev build:
#   ALLSPEAK="python3 -c '...'" — better: point PYTHONPATH at the runtime
#   repo and call allspeak through it).
#
# Exit codes: 0 all green, 1 tests failed, 2 wrong runtime / broken setup.

set -u

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ALLSPEAK_BIN="${ALLSPEAK:-allspeak}"

if ! command -v "${ALLSPEAK_BIN%% *}" >/dev/null 2>&1 && [ -z "${ALLSPEAK:-}" ]; then
    echo "Error: $ALLSPEAK_BIN not found — install AllSpeak (pip install allspeak-ai)."
    exit 2
fi

OUT="$("$ALLSPEAK_BIN" --test "$SCRIPT_DIR" 2>&1)"
AS_STATUS=$?

if echo "$OUT" | grep -q "Test suite:"; then
    echo "$OUT"
else
    echo "This AllSpeak runtime does not support the testing vocabulary (--test)."
    echo "It printed no 'Test suite:' summary. Need version >= 2608201436."
    echo "Update with: pip install -U allspeak-ai  (add --break-system-packages if pip refuses)"
    echo "Installed runtime reports:"
    "$ALLSPEAK_BIN" --version 2>&1 | head -1
    exit 2
fi

# The whole controller must compile before any routine test means anything.
# The AllSpeak compiler is single-pass with one global symbol table, and a
# duplicate declaration stops every controller that takes the release.
echo ""
echo "Compiling the whole controller..."
"$SCRIPT_DIR/controller-compile-check.sh"
CTL_STATUS=$?

# Python unit tests: the heating-data CSV writer (heatlog.py), the event-journal
# writer and its controller-side integration (eventlog.py, journal_test), the split
# between the controller's working room array and the profile state — the two
# aliasing traps that bit the shared room list on the live system (DIFF.md) —
# the bridge's TRV external-sensor command, the no-temperature-rise heating
# watchdog (heatwatch.py), and the period-start grace that lets a scheduled
# room heat on its last reading for its first 30 minutes, the TRV running-state
# gate (a decimal `last_seen` used to kill the controller every minute), the
# watchdog's controller health probe, and the backup/restore pair (archive
# contents, retention, checksums and a round trip onto a fresh dir).
echo ""
echo "Running Python tests (heatlog_test, eventlog_test, journal_test, journal_export_test, hostinfo_test, commit_roundtrip_test, identity_override_test, trv_external_test, trv_state_test, trv_fallback_test, trv_dial_adoption_test, trv_setpoint_test, setrelay_test, period_grace_test, on_limit_test, system_type_test, heat_watch_test, watchdog_probe_test, backup_test, bundle_copy_test, doctor_test, handover_test)..."
PY_OUT="$(cd "$SCRIPT_DIR" && python3 -m unittest heatlog_test eventlog_test journal_test journal_export_test hostinfo_test commit_roundtrip_test identity_override_test trv_external_test trv_state_test trv_fallback_test trv_dial_adoption_test trv_setpoint_test setrelay_test period_grace_test on_limit_test system_type_test heat_watch_test watchdog_probe_test bundle_copy_test doctor_test handover_test 2>&1)"
PY_STATUS=$?
echo "$PY_OUT"

if [ $AS_STATUS -eq 0 ] && [ $PY_STATUS -eq 0 ] && [ $CTL_STATUS -eq 0 ]; then
    echo ""
    echo "All unit tests passed."
    exit 0
fi
exit 1

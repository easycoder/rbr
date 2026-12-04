# 2026-12-04

## 14:18

I would like to monitor the long-term stability of the system. One useful statistic is the uptime of the system controller. It would be useful to add this to the daily journal. If we can also distinguish between requested restarts/shutdowns and power failures, that would also be helpful.

**Assistant**

The controller now records its uptime in the journal, and the journal classifies each restart.

**What is recorded**
- `session.start` gains `controllerBoot` (process start), `hostBoot`, `hostUptimeSec` and `bootId`.
- A new `uptime.sample` event is written at most once an hour with `controllerUptimeSec` and `hostUptimeSec`; `session.stop` now records both uptimes and names the version change when it is an update.
- `previousBoot` on `session.start` says whether the machine's previous boot ended with a shutdown record: clean (a requested shutdown/reboot, power button or UPS) or unclean (power loss, reset, crash), with `unknown` when wtmp cannot answer.
- `previousSession` says whether the previous controller session ended with a `session.stop` (a requested restart for the update path).

`rbr-hostinfo.py` does the reading of `/proc`, `/var/log/wtmp` and the last journal line at start-up; it is added to the deploy and updater file lists, so it arrives with the next release.

**Where to see it**
- The daily bundle's `manifest.json` has an `uptime` block: samples, last uptimes, clean/unclean restart counts, stop count, and one row per machine boot with its downtime.
- `python3 tools/event-journal-report.py <journal-root>` prints the same account, and `--json` carries it under `uptime`.

**Limits**
- A `systemctl restart controller` does not write `session.stop` (the controller has no SIGTERM hook), so it shows as an unclean controller stop even when requested; the host verdict and the gap distinguish the cases.
- wtmp cannot tell an operator's `reboot` from a power-button or UPS shutdown — all are clean.
- If wtmp is missing, rotated past the previous boot, or not in the 384-byte `utmp` layout, the answer is `unknown`, never a guess.

**Verification**
`tests/unit/run-unit-tests.sh` passes (261 Python tests, the AllSpeak suite and the controller compile); the new `tests/unit/hostinfo_test.py` covers clean, unclean, rotated and unknown wtmp plus previous-session handling; `journal_export_test.py` covers the manifest; `asdoc-check` has no errors in the changed blocks.

**Action:** deploy the release so the controller gets `rbr-hostinfo.py`; the first session after that is the first with the new fields. `DIFF.md` has the hand-off.

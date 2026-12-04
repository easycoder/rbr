# 2026-12-04 — The journal records uptime, and how the last restart ended

**Action:** deploy the release (`./deploy.sh --release`) so a controller receives `rbr-hostinfo.py`; the hourly updater can deliver it too. Nothing to configure, rebuild or install by hand. The controller restarts onto the new code, and the first session after that is the first with the uptime fields.

## What changed

- **Uptime.** `session.start` carries `controllerBoot`, `hostBoot`, `hostUptimeSec` and `bootId`; `session.stop` carries `controllerUptimeSec` and `hostUptimeSec` and names the version change on an update; a new `uptime.sample` event is written at most once an hour. A day without a restart therefore carries about 24 samples, so uptime is a series rather than one midnight figure.
- **Restart classification.** `rbr-hostinfo.py` reads `/proc`, `/var/log/wtmp` and the journal's last line at start-up. `previousBoot` says whether the machine's previous boot ended with a shutdown record — clean means a requested shutdown, reboot, power button or UPS; no record means a power failure, reset or kernel crash. It says `unknown` when wtmp cannot answer, and claims `downtimeSec`/`bootUptimeSec` only for a clean stop. `previousSession` says whether the previous controller session ended with a `session.stop` (a requested restart for an update) or simply stopped writing.
- **Daily export.** `manifest.json` gains an `uptime` block: sample count, last uptimes, restart counts split clean/unclean, stop count, one row per machine boot with the wtmp verdict, and the session log.
- **Report.** `tools/event-journal-report.py` prints the same account, and `--json` carries it under `uptime`.
- **Docs and packaging.** `doc/EVENT-JOURNAL.md`, `docs/technical/07-events-and-the-journal.md`, `doc/CONTROLLER-FILES.md`, `doc/UPDATE-MECHANISM.md` and `AGENTS.md` describe the fields and the classification. `rbr-hostinfo.py` is in the deploy and updater file lists and the unit-test runner.

## Checked

`tests/unit/run-unit-tests.sh` — all 261 Python tests, the AllSpeak suite and the controller compile. `tests/unit/hostinfo_test.py` exercises a clean shutdown, a boot with no shutdown record, wtmp rotation, an unknown layout, yesterday's session and the CLI against synthetic proc, wtmp and journal trees. `tests/unit/journal_test.py` runs a real helper beside the journal routines, and `journal_export_test.py` checks the manifest account. `asdoc-check` reports no errors in the new and edited blocks.

## Not changed

The controller does not catch SIGTERM, so a `systemctl restart controller` still leaves no `session.stop`; it is reported as an unclean controller stop even when it was requested. wtmp cannot distinguish an operator's `reboot` from a power-button or UPS shutdown — all three are clean. Both limits are recorded as unknown rather than guessed where the evidence runs out.

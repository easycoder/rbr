# Event journal

The controller records **events**, not only outcomes. The heating CSV in
`doc/HEATING-DATA.md` is a projection of this journal: it samples target,
actual and mode whenever they change. The journal keeps the inputs and
decisions that produced those rows, so a day can be replayed as a Scenario
Studio scenario instead of reconstructed from guessed causes.

## Where it lives

```
<journal-root>/<YYYY>/<MM>/<YYYY-MM-DD>.jsonl
<journal-root>/maps/<sha256>.json
```

All events for a local day share one append-only JSONL file, in event order.
`<journal-root>` is the one-line content of a `journal-root` file in the
controller's working directory. If that file is absent, a machine with
`heatlog-root` gets `<heatlog-root>/events`, so event recording starts with
the same release and no extra setup. If neither exists, the journal is off
and the controller says so at startup.

The root should be on the data partition (the same one as `heatlog-root` on
a controller) rather than the RAM directory. Old day files can be deleted or
compressed freely; nothing in the controller reads them back.

Map snapshots are stored once under `maps/` and referenced by `mapHash` from
the event line. A session-start snapshot is taken after the first control
cycle, and a `plan.snapshot` is taken after a request that changes the plan
(`System Name`, `Request Relay`, `Add Room`, `Update Rooms`, `Select
Profile`, `Update Profiles`, `Room Override`, `Backup`). Identical maps share
one file.

## Event envelope

Every line is one JSON object:

```json
{"v":1,"tsMs":1788177603421,"seq":10421,"boot":1788177000000,
 "type":"sensor.reading","data":{"room":"Kitchen","sensor":"Kitchen-thermometer",
 "temp":1840,"sourceTsMs":1788177588000,"source":"zigbee","humidity":58,"battery":90},
 "ts":"2026-11-06T07:12:03.421+00:00","tzOffsetMinutes":60}
```

| Field | Meaning |
|---|---|
| `v` | Journal schema version (`1`). |
| `tsMs` | Controller wall clock, epoch milliseconds. |
| `seq` | Monotonic within a boot. Together with `boot`, gives event order even when timestamps collide. |
| `boot` | Controller start instant; distinguishes a restart from a continuous run. |
| `type` | Event type (below). |
| `data` | Type-specific payload. |
| `ts` | Local ISO timestamp, added by `eventlog.py`. |
| `tzOffsetMinutes` | Local offset at `tsMs`, added by `eventlog.py`. The path's date and the controller's schedules both use local time. |

## Event types currently written

| Type | When | Principal fields |
|---|---|---|
| `session.start` | Startup, after the first control cycle | `version`, `system`, `profile`, `profileIndex`, `journalRoot`, `controllerBoot`, `hostBoot`, `hostUptimeSec`, `bootId`, `previousBoot` (the machine boot before this one, and whether it ended cleanly), `previousSession` (the previous controller session's last event), `map` (stored as `mapHash` + `mapBytes`) |
| `session.stop` | Before the controller exits for an update | `reason` (names the version change on an update), `controllerUptimeSec`, `hostUptimeSec` |
| `uptime.sample` | At most once an hour while the controller runs | `controllerBoot`, `controllerUptimeSec`, `hostBoot`, `hostUptimeSec` |
| `day.rollover` | Local date changes | `from`, `to` |
| `profile.change` | Calendar or UI changes the active profile | `from`, `to`, `toName` |
| `ui.first` | A UI asks for its first map | `client` |
| `ui.request` | A `uirequest` arrives, before it is applied | `client`, `action`, `payload` (the whole message), `source` (the PWA's provenance), `room` |
| `journal.export` | A Journal request was accepted | `dayOffset`, `from`, `to`, `mode`, `email` |
| `sensor.reading` | A changed reading, including a repeated value with a new source `ts` | `room`, `sensor`, `temp`, `sourceTsMs`, `source`, `humidity`, `battery` |
| `room.state` | A room's control/status plane changes | `room`, `profile`, `profileIndex`, `mode`, `target`, `period`, `advance`, `advanceuntil`, `until`, `prevmode`, `boostperiod`, `relay`, `status`, `statusMessage`, `relayMessage`, `relaysFailed`, `relaysTotal`, `relayfails`, `trvrunning`, `trvsetpoint`, `trvfails`, `trvfallback`, `trvfallbacktemp` |
| `plan.snapshot` | A plan-changing request was applied | `reason` (`ui:<Action>`), `profile`, `profileIndex`, `map` (stored as `mapHash` + `mapBytes`) |
| `request.relay` | The demand relay's own state changes | `name`, `state` |

`room.state` deliberately omits `temperature`, `humidity`, `battery` and
`sensorAge`. The first three arrive as `sensor.reading`; `sensorAge` changes
every five-second cycle, and including it would write a line per room per
cycle. Status messages and relay decisions are included because the page
shows them.

The PWA attaches a `Source` object to every outgoing request. It records the
screen, control and gesture that produced it, and the room when one is
involved:

```json
"Source":{"app":"pwa","screen":"home","control":"advance","gesture":"tap","room":"Office"}
```

`ui.request.data.source` is that object. The controller stores it unchanged;
it does not interpret it. A request from an older page, or from a probe,
simply has no `source`.

## Uptime, restarts and power failures

The journal records enough to answer two long-term stability questions: how long the controller and the machine have been up, and whether the previous boot ended because something asked it to.

At every start the controller runs `rbr-hostinfo.py`, a short-lived Python child that reads what AllSpeak cannot: `/proc/uptime`, the kernel's `btime` in `/proc/stat`, the boot id in `/proc/sys/kernel/random/boot_id`, the boot and shutdown records in `/var/log/wtmp`, and the last complete line of the journal. Its answer is folded into `session.start`. When the helper is missing — an older release, or a probe carrying only the journal routines — those fields are absent; the controller carries on rather than failing.

```json
{"type":"session.start","data":{
 "controllerBoot":1788177000000,
 "hostBoot":1788176900000,"hostUptimeSec":1734.2,"bootId":"8a6067ae-7269-4c9a-83cf-dfc03a606e47",
 "previousBoot":{"evidence":"wtmp","start":1788000000000,"end":1788176899000,
                 "cleanStop":true,"bootUptimeSec":489000,"downtimeSec":3600},
 "previousSession":{"type":"session.stop","cleanStop":true,"ts":1788176890000,
                    "reason":"update 2612031200 -> 2612041234"}}}
```

`controllerBoot` is the controller process's start instant, which is what `controllerUptimeSec` counts from; `hostBoot` and `hostUptimeSec` describe the machine. Both are repeated in `session.stop` (with the reason for the stop) and in `uptime.sample`, which is written once an hour. A day that never restarts therefore carries about 24 small samples rather than one uptime taken at midnight; a day that restarts carries the samples either side and a `session.start` and `session.stop` pair.

`previousBoot` classifies the **machine** boot before this one. wtmp has a `BOOT_TIME` record at each boot and a `RUN_LVL` record whose user is `shutdown` when the machine is going down cleanly. The previous boot is *clean* when a shutdown record lies between its boot and this one: someone ran `shutdown` or `systemctl reboot`, pressed the power button, or a UPS asked the machine to stop. It is *unclean* when there is no such record — the power went off, the reset button was pressed, or the kernel crashed. `evidence` is `unavailable` or `unknown` when wtmp is missing, not readable by the controller's user, has been rotated past the previous boot, or is not in the 384-byte `struct utmp` layout this parser knows; the journal records the doubt rather than guessing. `downtimeSec` and `bootUptimeSec` are present only for a clean stop, because wtmp has no record of when an unclean boot ended.

`previousSession` classifies the **controller** session before this one by its last journal line. `cleanStop` is true when that line is a `session.stop`, which the controller writes when it exits for an update. A `systemctl restart`, a watchdog restart, a kill and a crash all leave no stop record, so this field does not by itself distinguish a requested service restart from a crash; the host fields and the gap do that. A controller that restarts without the machine rebooting keeps the same `hostBoot`, and a machine reboot gives every later session a new one.

The daily bundle's `manifest.json` carries the day's account under `uptime`: `samples`, `last` (the latest sample's timestamp and both uptimes), `restarts`, `cleanRestarts`, `uncleanRestarts`, `stops`, one `hostBoots` row per machine boot with the wtmp verdict and downtime, and a `sessions` list with each start's `previousSession`. `tools/event-journal-report.py` prints the same summary from a journal root. Neither invents a value an older journal did not record; the keys are simply absent.

## How a batch is written

AllSpeak's `save` truncates, and spawning a process per event would be far
too expensive. The controller therefore buffers events in memory and flushes
a batch:

1. Write the batch to `<volatile-root>/journal-<boot>-<n>.json` (or the
   working directory when no `volatile-root` is configured).
2. Run `python3 eventlog.py --root <journal-root> --batch <file> --quiet`
   synchronously. It is a short append, and waiting keeps the lines of
   successive batches in order; a background writer would let a later batch
   overtake an earlier one.
3. `eventlog.py` splits the batch by each event's local date, appends compact
   lines with one `O_APPEND` write per day file, extracts map snapshots, and
   deletes the batch.

Flushes happen once a minute, immediately after a UI request, and before a
restart. A batch file left behind by a killed controller is harmless; it is
not replayed automatically, so a gap in the journal is a real gap. The
`seq` field is the authoritative order if a reader ever sees lines from a
manual replay interleaved with live traffic.

## Watching it grow

```bash
python3 tools/event-journal-report.py /data/rbr-events
watch -n 10 python3 tools/event-journal-report.py /data/rbr-events
```

The report prints bytes and events per day, a breakdown by event type and
the busiest rooms, the map-snapshot size, and a linear 30-day projection.
`--json` gives the same data for a script.

A useful first measurement: a house with N rooms and one sensor per room
produces at most about `N × 1440` `sensor.reading` events per day, because
the controller merges the bridge's readings once a minute. A repeated
reading with a new bridge `ts` is deliberately kept: it is what makes
staleness and heartbeat scenarios possible. `room.state` is change-driven, so
a steady room is nearly silent. UI requests are rare, but an `Update
Profiles` payload can carry every schedule, so a save can be tens of
kilobytes while a mode tap is a few hundred bytes.

A synthetic worst case — 20 rooms, one reading per room per minute, 1,200
room-state changes, 120 UI requests and five plan snapshots — measured
**7.9 MiB for the day**: 7.3 MiB of `sensor.reading`, 402 KiB of
`room.state`, 187 KiB of `ui.request`, and 13 KiB of map snapshots. At that
rate 30 days is about 237 MiB. Gesture provenance is inside the request line
and is negligible; the sensor stream is what dominates. If that is too much,
the first lever is to record a `sensor.reading` only when the value changes
rather than on every new bridge `ts`, at the cost of the staleness/heartbeat
detail.

## Importing and generating a scenario

RBR Studio carries two stdlib-only tools. `tools/rbr-studio/journal_import.py` copies one day and the map snapshots it references into a transport-neutral bundle from a local directory or mounted share. `tools/rbr-studio/journal_to_scenario.py` turns a bundle (or a raw day plus `--map`) into an ordinary scenario JSON for the existing runner. `tools/rbr-studio/journal_mbox.py` extracts valid bundles from an mbox mailbox into the Studio inbox when the mail client keeps the messages rather than saving attachments. Both accept a window with `--from`/`--to`, and the converter drops repeated sensor readings and duplicate room states, seeds the state that existed before the window, and writes controller steps plus visible expectations. It does not replay recorded UI requests as taps; their controller effects are included, but the gesture itself is not recoverable from the controller's side.

The Studio's **Import journal…** button runs `tools/rbr-studio/journal_ingest.py`, which accepts a bundle, a raw day or a local journal root, chains the importer and converter, and adds the result to the **Journal** group. Everything reads local files; no SSH or other network access to the controller is needed.

The `room.state` change detector uses a hash of the serialised record. The first version compared the JSON text directly, but AllSpeak normalises a JSON-looking string when it is stored in a dictionary, so every cycle looked different and wrote another identical row. A 25-minute live sample showed the difference clearly: 3,350 room-state rows became roughly one per room per minute once the comparison was hash-based. Existing journal files keep their duplicates; the converter suppresses them, and a controller running the fixed code stops writing them.

### Retention limits

`eventlog.py` keeps the journal under an absolute cap and a share of the filesystem's free space. The defaults are **1 GiB** and **10% of current free space**, whichever is smaller. After each flush it deletes the oldest complete day files until the journal fits, but always keeps the day just written; it then deletes map snapshots that no remaining day references. A current day larger than the cap is kept anyway, with a warning, because losing the day being written is worse than exceeding the limit.

Two optional one-line files in the controller's working directory override the defaults: `journal-max-bytes` accepts `1G`, `512M`, a byte count, or `0` to disable the absolute cap; `journal-max-free-percent` takes an integer percentage, or `0` to disable the free-space share. Both are machine-specific, git-ignored and included in the backup of configuration files. The writer prunes before and after appending, so a nearly full disk is relieved even when the batch itself is small.

At the synthetic worst case of 7.9 MiB/day, 1 GiB holds about 130 days. The free-space share usually binds first on a small disk: with 4 GB free, 10% caps the journal at about 400 MB, or roughly 50 days; with 1 GB free it caps at about 100 MB, or roughly 12 days.

## Daily export

`journal-export.py` runs on the controller and makes one compact bundle per day:

    python3 journal-export.py --day 2026-11-06
    python3 journal-export.py --day 2026-11-06 --start 07:00 --end 07:45
    python3 journal-export.py --request journal-request.json

It reads `<journal-root>/<YYYY>/<MM>/<day>.jsonl`, drops `sensor.reading` events whose temperature, humidity and battery are unchanged, copies the map snapshots the kept events reference, and writes `<journal-root>/exports/<system>-<day>.tar.gz` in the same format as the Studio importer. The default mode is `scenario`; `--mode full` keeps every event, and `--mode summary` drops the sensor stream entirely. `--keep` controls how many archives are retained (default 14, newest first). `--start` and `--end` (HH:MM) narrow a day to a window; `--request PATH` reads a request written by the controller and is the path the Journal sheet uses.

When heat logging is enabled, the bundle also carries the day's `<heatlog-root>/<room>/<YYYY>/<MM>/<DD>.csv` files under `reports/heatlog/`, and `manifest.reports` lists them with their rooms, sizes and hashes. `--heatlog-root` names the root; otherwise the `heatlog-root` file is read, and a journal root named `events` uses its parent. The day's outcomes therefore travel with the events that produced them, so one archive serves both RBR Studio and the statistics role. `journal_import.py --heatlog-root` does the same for a local import; the Studio's inbox keeps the extracted `reports/` tree beside the bundle. The manifest also records the controller's `mac` from `.mac_override`, which is what lets a mail filter and the Studio tell several systems apart.

`rbr-journal-export.timer` runs it daily at 03:30 local time. `rbr-setup.sh` installs the service and timer when `journal-export.py` is present. A manual run is safe and does not touch the journal.

The PWA's **Journal** row under the hamburger asks the controller for a chosen slice. The request carries the address the bundle goes to, a day counted back from the controller's own today (`DayOffset`, 0 to 13 — the 14-day export retention), an optional `From`/`Until` window on that day and a detail level (`scenario`, `summary` or `full`). The controller flushes the journal buffer, writes `journal-request.json` and runs `journal-export.py --request journal-request.json` in the background. The exporter keeps only events whose `tsMs` lies inside the window (the day's session record is not kept in the file but is read for the manifest's system and profile), bases the bundle on the map in force when the window began, writes `<journal-root>/exports/requests/<system>-<day>-<from>-<to>.tar.gz`, and mails it to the requester. A request with no window is the whole day; a request for today with no window is today up to now, as `--now` was.

The window is the point of the request: a fault seen at 07:32 is usually evidence from 07:00 to 07:45, not a whole day. The manifest carries the `window`, the `requestId` and the filtered `firstTs`/`lastTs`; the archive name and the mail subject carry the hours. The recipient is the requester's own address, supplied by the sheet and remembered on that device — never the system's registered address, which belongs to the owner. The controller records the intent in its own journal as a `journal.export` event (day offset, window, detail, recipient). The map publishes the outcome but not the address: it is broadcast to every paired device.

A requested export writes `journal-status.json` in the controller directory: `state` (`running`, `sent`, `failed`, `kept` when the bundle is over the mail limit, or `unavailable` when the day or window has no events), `at`, `requested_at`, `email`, `day`, `from`, `to`, `mode`, `events`, `bytes`, `sha256`, `archive` and `error`. The controller's `LoadJournalStatus` publishes all of it except `email` as `Map.journalStatus`, so the sheet shows "running" and then the result without asking again.

The daily export's email delivery is opt-in, because the bundle carries room names, schedules and the exact UI payloads the user sent. `rbr-setup.sh` asks during Step 6e and writes `journal-export-config.json`:

```json
{"enabled": "yes", "address": "owner@example.com"}
```

With the file absent, or `enabled` not on, the bundle stays local. `--email-now` sends one bundle regardless of the toggle, `--no-email` never sends, and `--to` overrides the recipient. The recipient is the config's `address`, then the address the cloud holds for this controller (via `.mqtt_token`), then `mail_to` in `credentials`. Mail uses the same `mail_*` settings as the backup, through the shared `rbr_mail.py`; a send failure is printed to stderr (the systemd journal) and does not remove the archive or mark the timer failed. The subject is `RBR journal <MAC> <YYYY-MM-DD>`, so a filter can match the system's MAC and direct that system's bundles to its own folder. The attachment is the same `.tar.gz` the exporter writes.

RBR Studio scans a mail-filter folder at startup with `journal_inbox.py`. The folder is `~/RBR-journal` by default, or the path in `studio-config.json` (written by `configure-studio.py`) or a one-line `fixtures/local/journal-inbox` file. The scan includes per-system subfolders such as `~/RBR-journal/00:e0:27:5b:31:40/`, so one filter rule per MAC can keep several systems apart. `studio-config.json`'s `systems` map gives a MAC a useful name (`./run-studio.sh` or `configure-studio.py --system 00:e0:27:5b:31:40=Home`); the name labels the scenario, while the MAC remains the stable folder key. Every unseen `.tar.gz` is extracted into `fixtures/local/journal/<MAC-or-system>-<day>/`, converted into a whole-day scenario and added to the **Journal** group. `fixtures/local/journal/inbox-seen.json` records each archive's SHA-256, so a rescan is a no-op; a corrected bundle has a new hash and is picked up. The same scanner runs by hand with `python3 journal_inbox.py --scan --inbox DIR`.

## Configuration, privacy and retention

- `journal-root` is machine-specific and git-ignored. On a controller with
  `heatlog-root`, the default is `<heatlog-root>/events`.
- The journal contains room names, sensor and relay ids, schedules, occupancy
  patterns and the exact UI payloads the user sent. Keep it local. Do not
  include it in AI prompts or remote drafts without redaction; the Scenario
  Studio prompt deliberately excludes device ids.
- `rbr-backup.py` backs up the `journal-root` *pointer* but not the journal
  itself. A month of events can be much larger than the plan; archive or
  delete day files on whatever schedule suits the installation.
- `eventlog.py` is shipped in the controller release and listed in
  `doc/CONTROLLER-FILES.md`. If it is missing, the controller disables the
  journal with a clear log line rather than failing every flush.

## Tests

- `tools/rbr-studio/tests/journal_check.py` — local import, bundle archive round-trip, mail-inbox import and deduplication, duplicate suppression, value formatting and scenario validation.
- `tools/rbr-studio/tests/mbox_check.py` — mbox attachment extraction into the per-MAC inbox, duplicate suppression, manifest-MAC fallback and opt-in removal.
- `tests/unit/journal_export_test.py` — daily export modes, retention, bundle compatibility, the `reports/heatlog` rows and the email opt-in, flag overrides and attachment, the request mode (an hour window, the status file, a bad address, a missing day and an empty window), and the manifest's `uptime` account (clean and unclean controller restarts, one row per machine boot).
- `tests/unit/eventlog_test.py` — the writer: local date paths, midnight and year boundaries, compact JSONL, cross-midnight batches, map content addressing, skipped invalid events and batch deletion.
- `tests/unit/journal_test.py` — extracts the controller's Journal* block and runs it through AllSpeak with a real `eventlog.py`, proving the event order, the provenance field, the map snapshot, the uptime sample and the batch writer together.
- `tests/unit/hostinfo_test.py` — `rbr-hostinfo.py` against a synthetic proc tree, wtmp and journal: a clean shutdown, a boot with no shutdown record, wtmp rotation and an unknown layout, yesterday's session, a restart with no `session.stop`, and the CLI's output.
- `tests/unit/controller-compile-check.sh` — the controller, with the journal routines, must compile.

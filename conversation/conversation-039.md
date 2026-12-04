# 2026-11-29

## 15:10

Can you look at the images in /home/graham/dev/rbr/various/Newton12/261129 and deduce why rooms are simultaneously showing as Heating and Off.

**Assistant**

**They are two different facts, and both are true.** "heating" is the radiator valve reporting that its own valve is open; "Off until 08:30" is the page projecting RBR's stored schedule, in which the room is between periods. On this system they coincide because, during a schedule gap, RBR leaves each valve holding a *comfort* setpoint instead of the background temperature it is actually planning against.

**What each label comes from** (release 2611192131 — the version the box runs):

| On the card | Where it comes from |
|---|---|
| `heating` tag | `shell.allspeak:3958-3982` paints it only when the room's `valve` is `heat`; `map-to-rooms.allspeak:359-364` copies that from the controller's `trvrunning`, i.e. the valve's own `running_state` in `zigbee-trv.json`. It is the valve's verdict, not RBR's. |
| `Off until 08:30` | `shell.allspeak:4034-4046` from `nextPrefix = "BG "`, set by `map-to-rooms.allspeak:635-646` when no stored period contains now; `nextTime` is the next period's start. A plan statement: "not on the comfort schedule until then". |
| `set 20°` chip | `shell.allspeak:4090-4100` shows it only when the controller's `trvmode` is `heat`; the number is `trvsetpoint`, the last setpoint RBR commanded. Every row in the 01:17 shot therefore says RBR has its valve in heat mode at that setpoint. |
| `Nothing calling for heat` | `status.allspeak:180-235` counts rooms whose `calling` is yes; `calling` is just `relay == on` (`map-to-rooms.allspeak:789-793`). These rooms have no relays at all (their backup shows `relays: []`, `relaysTotal: 0`, only a `trv`), so `relay` is RBR's computed demand and in a gap it is decided against the background target, so it is always off there. |

**Why the valve is really heating — the defect.** In Timed mode the controller resolves two targets in the same pass. `FindCurrentPeriod` sends a gap to `PeriodsBackgroundTarget`, which sets the `Target` variable to the map's background temp (12 °C when `background-temp` is absent) — `controller.allspeak:3237-3245`, `3350-3356`. That is what `SetRelay` compares against and what the heatlog records. But `ProcessTrv` (`controller.allspeak:2495-2520`) takes a period's temp inside a period and falls back to **`Room.target`** in a gap (2502-2513), and nothing ever writes the resolved background target into `Room.target`: the timed path only updates the variable, and `set entry target of Room` appears only in the mode-change handler (4162-4186) and the dial-adoption routine (2111).

`Room.target` in a gap is whatever was last stored. In the 2026-11-24 backup every Weekend room is at `period: -1` with targets Dining 20, KW 17.5, OB 19.5, Living Room 20 — exactly each room's last evening period temp. So at a period's end the valve is simply left at the comfort setpoint, in heat mode, and modulates the radiator to it all night.

Their own journal and heatlog show both halves at the same instants on 2026-11-24:

- 21:30:03 KW — `period -1, target 18.5, trvsetpoint 18.5, relay off, trvrunning heat`; heatlog 21:30 — `target 12.0, actual 19.0`.
- 21:30:03 OB — `period -1, target 19.5, set 19.5, relay off, trvrunning heat`; heatlog 21:30 — `target 12.0, actual 19.1`.
- 22:01 Living Room — same shape; heatlog `target 12.0`.

So in one cycle the controller believes and logs 12 while telling the valve 18.5-19.5. That is exactly the screenshots: rooms at 19-20.5 °C at 01:17 with every period off, because the valves were heating overnight. At 07:32 two rooms had just entered a period, so their setpoints are period temps and their temperatures are above them (KW 17.6 vs 17.5, OB 16.7 vs 14.0) — valves idle, no tag. Living Room was still in a gap holding 21 against 20.3 — still "heating". A valve can sit on either side of its setpoint (deadband), and a `running_state` up to 45 minutes old is accepted (`ProcessTrvState`), which is why OB reads 18.8 against 18.5 and still says heat.

The `set N°` chip next to "Off until" is the tell: a gap should say "set 12°" (background), not a comfort number.

**A second, related defect.** `SyncTrvLocalSetpoint` (`controller.allspeak:2060-2115`) treats any valve-reported setpoint differing from the last commanded one by ≥1.0 °C as a hand on the dial and writes it into `Room.target` and the active period's `temp`. A battery valve applies a queued command on its next wake, so the window after every command looks exactly like a dial change. Their map snapshots catch the schedule being rewritten — one has Dining's 20:00-07:45 period at 16.5 instead of 14, KW's 07:00-17:30 at 12 instead of 11.5, Dining's 11:00-19:45 at 19.0 instead of 5 — and the journal shows the flip-flop at 07:00-07:46 on the 24th: target 20 → 12 → 20 → 12, settling at 11.5. Two aggravating details: the check has no age guard, and `last_seen` in `zigbee-trv.json` is refreshed by *any* device message (`zigbee-bridge.py:312`), not by a setpoint report, so a setpoint value can be hours old and still look current.

**What I'd change.** (1) In `ProcessTrv`, take a Timed gap's setpoint from the resolved `Target` (background), not `Room.target`; the period end would then send 12, the valve close, the tag disappear, and the chip read "set 12°" (or be hidden, or say "BG 12°" — a display decision). (2) Make the adoption honest: don't adopt while our last command is in flight (the bridge already writes `last_command`), or require the report to be newer than `trvcommandat` and stable across cycles, and give the bridge a setpoint timestamp rather than reusing `last_seen`.

I can implement (1) with a test that a period ending commands the background setpoint whenever you want it; (2) needs a decision on which guard to use.

## 15:37

It's hard for me to be certain since I don't have any battery TRVs here., but the behaviour as seen by the user should be as far as possible the same whether the valve is mains powered or a self-contained TRV, and only report anomalies and errors. At present it signals an anomaly when there may not be one. As regards dial changes, these should be regarded as rare, since the user will not be trained to use that mechanism. So if there's any doubt, avoid suspecting manual interference unless there's really no other likely explanation.

**Assistant**

Both changes are in, built on that policy.

**The valve now follows the plan, like a relay room.** `ProcessTrv` takes its setpoint from a new `ChooseTrvSetpoint` routine, which uses the target the relay path already decides on: the running period's temperature, the background temperature in a gap, or the period an Advance brings forward. On and Boost still hold the chosen setpoint. In a gap the valve is therefore commanded to the background (12 °C by default), so at 20 °C it closes and reports idle — no "heating" tag beside "Off until 08:30", and no room quietly held at 19-21 °C overnight. The card will show "set 12°" in a gap; that is the valve's real instruction, not a comfort target. If you would rather hide the chip outside a period, that is a small UI change.

**A dial change is now hard to mistake.** The controller records every setpoint the valve reports. A value first seen is stored but can never be adopted; a setpoint command clears the record for the value it replaces; a change becomes a candidate only if it then stands still for ten minutes. Adoption also needs a difference of at least a degree (not the old tenth), and the room must be on its plan — a running period, On or Boost. A Timed gap and an Off room are RBR's: a changed report there is recorded and ignored, and an Off room is no longer switched on by a knob. That keeps a battery valve's queued command from being read as a hand on the dial, which is what made the plan bounce 20 → 12 → 20 → 12 at every boundary on 2026-11-24 and rewrote period temperatures in the map snapshots.

**What still reports an anomaly.** "Valve idle" remains: RBR calling while the valve reports closed is a genuine mismatch, and it is the one physical comparison a valve room can make that a relay room cannot. With the gap fix it no longer appears merely because the valve was holding a stale comfort setpoint.

**Trade-offs, stated plainly.** A real dial turn is now picked up about ten minutes late, and one made during a gap or in an Off room is overridden by the plan rather than obeyed. That is the "when in doubt, avoid" side of the instruction.

**Checked.** `tests/unit/run-unit-tests.sh` — 244 tests, all green, including the new `trv_setpoint_test` (period, gap, background default and fraction, no periods, On, Boost, Off) and a rewritten `trv_dial_adoption_test` (seeded values never adopted, a command forgetting the value it replaces, a fresh change held, a settled change adopted, the degree threshold, gap and Off refusals, the fallback's shift, and a null report ignored rather than stopping the controller). The controller compiles; doc blocks report 0 errors; `node tests/pwa-valve-state-check.js` 15/15 and `pwa-compile-check` 18/18.

`DIFF.md` has the action — `./deploy.sh`, nothing needed on the phone — and `docs/technical/01-architecture.md` now describes the setpoint and the dial rule. `AGENTS.md` and `REQUESTS.md` record one incidental find: a bare decimal literal in AllSpeak source is not a number (`set entry … to 17.5` silently stores `None` and later stops the controller at `scale`), so decimals are written as text or loaded from JSON.

## 16:36

The above is identifying a problem, that without the journal files it's hard to figure what happened at a given time, but these aren't available outside the premises. So let's look into some mechanism that will allow a remote administrator who is in possession of the credentials for an installation to retrieve a specified journal (or part of it). I can see 2 ways; one is via the website; the other is MQTT. Can you make some recommendations.

Then, mid-turn: A third way is of course email.

**Assistant**

**Recommendation:** these are three different jobs, not three alternatives. Separate them — **request and authorise**, **trigger**, **deliver** — and the choice becomes obvious.

- **Request and authorise:** reuse the website's credentials (`auth.php` → MAC + token, the same pair `credentials.php` already requires).
- **Trigger:** the controller is behind NAT, so it must be told. A website mailbox needs a small poll; MQTT is the one thing it is genuinely better at.
- **Deliver:** the administrator wants a `.tar.gz` for RBR Studio. Email and HTTP are good at that; MQTT is not.

So: **ship email for the owner's "day X" first, build the website mailbox as the administrator path, and use MQTT only for the request/notification if the poll is too slow.**

**What exists today.** The journal is `<root>/<YYYY>/<MM>/<YYYY-MM-DD>.jsonl`, about 1.8 MB a day raw; `journal-export.py` already makes a day's bundle with maps and heatlog CSVs, and the 2026-11-24 bundle measures **85 KB** compressed. It accepts `--day`, `--now`, `--mode` and `--to`. The app's Journal sheet already triggers `--now --email-now`, with the recipient fixed to the registered address and a 25 MB cap. The site has `auth.php`/`credentials.php` (MAC + 48-hex token, per-system broker account), and `handover.php` already demonstrates the pattern a mailbox needs: MAC + token, per-system state **above the web root**, owner-only actions via `owner_mac`, and rate limiting. The controller can authenticate with `.mqtt_token`. MQTT already runs request/reply: the app publishes to `<MAC>` and the controller replies on `<MAC>/reply-<random>` at QoS 1, on a broker account fenced to that system's topics.

| | Email | Website mailbox | MQTT |
| --- | --- | --- | --- |
| Request from a desk, app closed | No — app or CLI only | Yes (POST, MAC + token) | No |
| Trigger latency | Immediate when triggered; delivery async | Poll every 5 min (or an MQTT nudge) | Immediate |
| Specified day / part | `--day` yes; a range no | Yes, with validated caps | Yes |
| Delivery | Mailbox; spam, retention | HTTP download, resumable, curl-able | Chunks; the PWA has no file-save path today |
| Size | 85 KB/day, far under the cap | 85 KB/day; PHP limits are a range concern only | Fine for a day; ranges need chunking |
| Data at rest | In the owner's mailbox | On shared hosting — short retention or encryption | Broker buffers; no lifecycle control |
| Build | Already there; add a day picker | Moderate: endpoints, state, timer, upload | Moderate-high: chunking, app assembly, a runtime download capability |
| Best for | Owner's quick evidence, fallback | Administrators, past days, automation | "Now" from the phone, notification |

**The design I would build.**

*Website mailbox (primary).* `journal.php?action=request` (POST, MAC + token, owner-only by default) takes a day or range, a mode and a size cap, validated to something like 30 days and 25 MB, one pending request per system. State sits above the web root keyed by MAC: id, parameters, `requested|exporting|ready|failed`, bytes, sha256, created and expires (seven days, or after a download). A new `rbr-journal.timer` runs every five minutes and a small `journal-request.py` fetches the pending request with `.mqtt_token`, calls the existing export gained a range/window, PUTs the bundle, and reports `ready` or `failed`; it never touches the five-second control loop. `journal.php?action=download` serves the file with `Content-Disposition` and a short-lived token (or MAC + token), and the status carries size and sha256 so the administrator can verify it. Record a `journal.export` event in the installation's own journal — requester, range, bytes, hash — and an audit row on the site, so both sides agree that the data left.

*Email (ship first).* Add a day (or range) to the Journal sheet; the CLI already has `--day`. Keep the recipient fixed to the registered address: that is a safety property, and the owner can forward it. It is the answer when the site or the token is unavailable, and it needs no new infrastructure. Be honest about its failure modes — spam filtering, mailbox retention, no audit trail — and do not make it the only path.

*MQTT (trigger only).* If five minutes is too slow, have the app publish the same request to `<MAC>`; the controller exports, uploads to the mailbox, then publishes `journal-ready` with the id, bytes and hash. A pure MQTT transfer is possible for a day (85 KB) but the PWA has no file-download code today, so it would need a runtime capability (a `REQUESTS.md` entry) or a server to receive the chunks. I would not put the bulk on the broker that also carries the heating control loop.

**Decisions that are yours.** Who counts as an administrator — the owner only (recommended; `owner_mac` already exists), any paired device, or a time-boxed support grant? May the site hold a journal at all, for how long, and encrypted or not? Does the controller get its own long-lived token, or reuse `.mqtt_token`? (Rotating the system token unpairs every device and would break the poll until `.mqtt_token` is updated.) And what are the scope caps — days and megabytes per request?

**Before building.** Check the host's `post_max_size` and `upload_max_filesize` (only a range concern at 85 KB a day). Decide what a request for a day the journal has already deleted says — an honest "not available" beats an empty bundle. And remember the journal's retention is finite, so the request must be bounded by what still exists.

I can write this up as `doc/PROPOSAL-journal-retrieval.md` with the endpoints, the state shape, the flow and the tests, if you want to take it forward.

## 16:49

The administrator is anyone who has been given the "keys" to the installation - the MAC address and password that are needed to run the PWA. (A system email address shouldn't be needed as some occupiers won't even have email.)  The PWA already has the ability to manage multiple installations, so maybe we can add some further optional detail to the request mechanism that currently exists in Hamburger | Journal.

Then, mid-turn: I favour email for the delivery mechanism.

**Assistant**

**Email is a good fit, with one structural change: the request has to name the recipient.** The installation should not need an email of its own. What it needs is an SMTP account to *send* from, which is host-level and already vended by `credentials.php` (`mail_server`, `mail_login`, `mail_password`, `mail_from`). The address the journal goes *to* is supplied by the administrator in the Journal sheet, so MAC + password is enough and no occupier address is required.

That fits the existing machinery unusually well. `journal-export.py` already takes `--day`, `--mode` and `--to`, and `rbr_mail.send_files` already accepts several attachments. A day's bundle is **85 KB** (measured on the 2026-11-24 journal), so a 14-day range is about 1.2 MB — far under the 25 MB cap. The request already exists: Hamburger | Journal posts `Journal Now` over MQTT on the system topic and the controller runs the exporter in the background. No website endpoint, no polling, no bundle at rest, and nothing new needed in the browser runtime.

**What I would add to the Journal sheet** — all optional except the address:

- **Send to** — an input, prefilled from the address this *device* last used, then the system's registered address if `credentials.php` has one, otherwise empty. Remember the last one in browser storage, not on the controller. Ask for confirmation when it has changed: a typo sends the journal to a stranger.
- **Period** — Today so far (the default, so the one-tap action is unchanged), Yesterday, Pick a day, or Last N days (cap 14, matching the export retention).
- **Detail** — Scenario (default), Summary or Full, mapping to `--mode`.
- **Between times** — optional, single day, for example 07:00–08:30: the most useful slice for "what happened at 07:32".
- **Result line** — replace today's fire-and-forget notice with the outcome: sent to X, failed because Y, or kept on the controller because it exceeded the mail limit. Write `journal-status.json` in the exporter and read it in the controller exactly as `backup-status.json` is read, so the sheet shows the last run without another request.

**Controller side.** Read and validate the new fields from the `uirequest` — in the app *and* again in the controller. Pass the recipient through a small request file rather than interpolating it into the `system background` command line, because it is user input. Extend `journal-export.py` with a day range and a `--from/--to` window (`filter_lines` already walks the events), and keep one bundle per day: the manifest, the Studio importer and the mail-filter advice all assume a day, so a range is several bundles attached to one email when small, or one email per day when not. Write `journal-status.json` (recipient, days, bytes, sha256, result) and expose it in the map, stripped from disk like the backup status. Record a `journal.export` event in the installation's own journal — requester, period, recipient, bytes, hash, result — because the existing `ui.request` records the ask but not that data left.

**Guards worth having, now that the keys are the authority.** Anyone with MAC + password can send the journal anywhere. That is consistent with them controlling the heating and the broker, but it should be deliberate: confirm a changed recipient, allow one export at a time and a few per hour, cap the range and the bytes, and record the outcome on both sides. On failure keep the bundle locally (the exporter already does) and say so — with a named recipient, an unconfirmed "sent" is worse than "kept here, mail failed". If the host's SMTP is unconfigured, say that plainly: it is a host setting, not an occupant one.

**What email cannot do, and the fallback.** Delivery is asynchronous and outside your control — spam filters, mailbox retention — and some mail systems block `.tar.gz`. The subject already carries `RBR journal <MAC> <date>` so a filter can route it; a `.zip` option is the next step if that bites. The website mailbox stays the natural fallback for a very large range or a blocked attachment, and because the request now carries a period and a detail level, that route can be added later without changing the sheet.

**Decisions left to you.** The default recipient (remember-last, always type it, or registered-address-only), the range cap (14 days / 25 MB), whether the time window ships now, and whether an owner needs a switch that restricts delivery to the registered address.

I can write this up as `doc/PROPOSAL-journal-retrieval.md`, then implement the sheet, the controller plumbing and the exporter changes with tests.

## 17:13

The system must enable the owner to make a journal request, but also allow it to be done by a remote administrator. In some cases both will exist. I think the simplest is for all requests to include the email address of the requester (of the data). The PWA will hold this for its first (only) registered system, so a user without delegated control will always get their own mail. The system controller itself has no need to know who is requesting; it can trust the PWA to know what it's doing. No owner ever needs to be aware of any of this; they must trust their delegated administrator.
14 days is plenty. The ability to request a range of hours on any given day will save a lot of unnecessary data transfer. The time will often be known and faults can be screencapped as soon as they occur.
Is this logical?

**Assistant**

**Yes — the logic is sound, and it is simpler than the transport question it replaces.** It separates the two things that were tangled: **the keys authorise; the request addresses.** The controller never needs to know whether the requester is the owner or a delegate, and it never needs an installation email address. Owner and delegate use the identical path; when both exist, each request goes to whoever asked. That is the right shape.

Two corrections and one addition before it is buildable.

**1. The address is the requester's, so store it per device — and never fill it from the installation's registered address.** The address in `credentials.php` is the owner's. A delegate whose app pre-filled from it would send the journal to the owner's mailbox by mistake. Keep one "your email" on the device (browser storage), used for every system that device manages; prompt on first use and confirm it if it changes. That makes "a user without delegated control always gets their own mail" true by construction rather than by luck.

**2. The hours are the installation's clock, not the phone's.** The app's clock comes from the device — `FormatTodayString` uses `the hour` and `the minute` — while the journal, the schedules and the heatlog are in the controller's local time. A remote administrator in another timezone reading 07:32 from a screenshot would ask for the wrong window. Two small fixes: carry the controller's local time and offset in the map as display-only data, stripped from disk; show it in the Journal sheet next to the window; and for the common "it just happened" case, offer relative presets (last 15 / 60 minutes) that the *controller* resolves against its own clock when the request arrives. That makes the fault-now case timezone-proof and the absolute case explicit.

**3. The window itself.** Filter on `tsMs` in `filter_lines`; keep the day's base map; include the heatlog rows for the window (or the whole day's CSV, but say so in the manifest); record the window in the manifest. Decide cross-midnight: constrain to one day in v1, or emit two day bundles. 14 days is a good cap — it matches the export retention (`--keep 14`), and a full 14 days is about 1.2 MB. Note that the *live* journal has its own size cap and may have deleted a day sooner, so a request for a missing day must say "not available", not send an empty bundle.

**On trust, one refinement.** "The controller can trust the PWA" is right: the boundary is the system's MQTT credentials, and anyone who can publish the request can already control the heating. But the controller should still validate the address (it feeds a shell command and SMTP) and guard the mail path with a one-at-a-time or cooldown rule — not because it doubts the requester's identity, but because it is running user input. Keep the recipient out of the broadcast map, because other paired devices should not see a delegate's address; return the status to the requesting UI (the controller already has its `sender` record) or let the sheet show what it sent. Record the outcome in the journal (`journal.export`: period, recipient, bytes, hash, result) alongside the existing `ui.request`. "No owner needs to be aware" is true operationally; the journal is where it can be discovered, which is the right balance.

**One honesty point about email.** SMTP acceptance is not inbox delivery. Say "handed to the mail server", keep the bundle locally when the send fails, and confirm a changed address before sending — a typo can be accepted and then bounce to the host's `mail_from`, not to the requester.

So: logical, and the smallest design of the three. The requester-address rule and the controller clock are the two things to get right first.

## 17:50

Let's go with it.

**Assistant**

**Built and verified.** The Journal sheet is now the request mechanism we agreed on.

**In the app (Hamburger → Journal):** the recipient's address (remembered on this device only, never on the controller), a day control (Today so far / Yesterday / up to 13 days back), an optional from–to window in hours, and the detail level (Scenario / Summary / Full). The sheet shows the controller's own local time, because the phone's clock may be in another timezone. It sends `Journal Now` with `Email`, `DayOffset`, `From`, `Until` and `Mode`, and shows the outcome the controller publishes: running, sent, failed with the controller's reason, kept because it was over the mail limit, or unavailable because that day or window has no events. A changed address needs a second tap.

**On the controller:** the request is validated (address shape, day 0–13, both times or neither, a known detail level), written to `journal-request.json`, recorded as a `journal.export` event with the recipient in the installation's own journal, and handed to `journal-export.py --request` in the background. `journal-status.json` carries the result back, and the map publishes it as `journalStatus` without the address, because the map is broadcast to every paired device. The map also carries the controller's local `clock` for the sheet. Both are display-only and stripped from `map.json`.

**The exporter:** `--request` and `--start`/`--end`; a window keeps only the events in those hours, bases the bundle on the map in force when the window began, names the archive and the subject with the hours, and writes the status file atomically. A day's bundle is about 85 KB, so a 14-day span is about 1.2 MB, well under the 25 MB cap.

**Checked:** `tests/unit/run-unit-tests.sh` — 249 green, including five new exporter tests (an hour window, the request mode and its status, a bad address, a missing day, an empty window). `node tests/pwa-backup-sheet-check.js` — 21/21, including the sheet payload, the changed-address confirmation and the result line. `node tests/pwa-compile-check.js` — 18/18. The controller and the shell both report no doc-block errors.

**Action:** `./deploy.sh`, then reload the app. `DIFF.md` has the details; `doc/EVENT-JOURNAL.md`, `docs/technical/07-events-and-the-journal.md`, `docs/operation/01-the-interface.md`, `AI/MAP_FORMAT.md` and `doc/CONTROLLER-FILES.md` are updated. One incidental trap is now in `AGENTS.md`: `clear` on a string sets it to `false`, not to an empty string.

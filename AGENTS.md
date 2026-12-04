# AGENTS.md

This file provides guidance to agents when working with code in this repository.

## Project Summary

Room By Room (RBR) is an open-source smart central heating control system. It has three components:

1. **Controller** — Python/AllSpeak scripts running on Linux, that manage heating per-room via Zigbee thermometers and relays.
2. **UI** — A browser-based mobile webapp written in JavaScript/AllSpeak with Webson-rendered DOM, served from `index.html`
3. **REST server** — PHP on shared hosting (not in this repo)

Communication between controller and UI is via MQTT (broker: `rbrheating.duckdns.org`).

## Key Technologies

- **AllSpeak**: A high-level scripting language with both Python and JavaScript dialects. Scripts use the `.allspeak` extension. The Python runtime is in the AllSpeak repository. The JS runtime is loaded by the browser from this site's own `/dist/allspeak.js`, which is a **pinned build**: `pin-allspeak.sh` promotes a known-good bundle there, and the browser therefore runs that one, not the rolling CDN. This repository does not vendor a copy — `new-ui/index.html` names the URL, and `tests/pwa-compile-check.js` follows it. Upstream AllSpeak moves ahead of it deliberately and only when someone promotes a build, so **a command that exists in the AllSpeak curriculum may not exist here yet** — check the pinned copy before reaching for a new one (measured 2026-10-16: `loop` is upstream but absent from the pinned bundle, and upstream's "does not exist" list has been trimmed to match). `ALLSPEAK.md` contains essential primer information for using the language.
- **Webson**: JSON-based DOM rendering. Layout definitions are in `resources/webson/*.json`. Element IDs in Webson must stay in sync with `.allspeak` scripts that attach to them.
- **MQTT**: All controller-UI communication. Broker `rbrheating.duckdns.org` (port 8883 for Python/controller, port 443 for the JS/UI websocket). Two accounts per system: the bridge on the box, whose password lives only in `/etc/mosquitto/conf.d/rbr-local.conf`, and the account the UI pages use, fenced to that system's topics and vended by `credentials.php` only to a paired device (MAC + token). The system's identity is `~/.mac_override` (currently `00:e0:27:5b:31:40`), not the NIC's MAC, and it is the topic namespace as well as the registration key in `rbr-users.json`.
- **Zigbee**: Used for controller-to-device communication

## Feature requests (REQUESTS.md)

When a task needs a feature that the AllSpeak dialect or the pinned JS runtime does not provide, do not only work around it. Append an entry to `REQUESTS.md` as soon as the workaround is chosen — date, area, request, workaround, status — and mention it in the end-of-session summary. The list is the hand-off for arranging the feature; a wished-for feature must not live only in the conversation.

The AllSpeak repository's own `AGENTS.md` is the primary home for language and runtime requests; this list is the RBR-side record. Carry upstream requests there in an AllSpeak-anchored session rather than editing a mirrored copy.

## Running

```bash
# Run the controller (checks for existing instance)
allspeak controller.allspeak

# It runs until it exits: an applied version update in `.version`, a missing
# credential, an unreadable MAC, or a script error. controller.service runs it
# with Restart=always and RestartSec=5, so a crash loop still looks `active` in
# systemd — count the session starts in the journal instead. A healthy session
# logs `Load the system map` immediately after `Subscribed to topic`.
```

These checks run without a browser, a broker or the controller box, and all are cheap enough to run after any edit:

```bash
tests/unit/controller-compile-check.sh # the whole controller must compile (a duplicate symbol once stopped every controller)
tests/unit/run-unit-tests.sh          # the compile check + AllSpeak unit tests + Python tests (heatlog, eventlog, journal, journal export, host info, round-trip, overrides, SetRelay, heatwatch, TRV running state, TRV sensor fallback, watchdog probe)
node tests/pwa-compile-check.js       # compiles all eight new-ui modules in the browser runtime
node tests/pwa-device-editor-check.js # drives the Devices sheet: a rename keeps its room's own wiring
node tests/pwa-schedule-editor-check.js # drives the schedule's time fields: how a stop follows its start
node tests/pwa-schedule-save-check.js # a map push while a sheet editor is open must not swallow its reply
node tests/pwa-profile-sheet-check.js # a profile rename/delete keeps the calendar's day names in step
node tests/pwa-valve-state-check.js # the room tag follows a TRV's own running state, and unwired rooms say so
node tests/pwa-backup-sheet-check.js # the hamburger's Backups and Journal sheets ship their requests
node tests/pwa-handover-alert-check.js # the owner-only handover banner paints, and its Cancel posts the owner's MAC and token
python3 tools/rbr-studio/tests/journal_check.py # journal bundle, mail inbox, importer and scenario converter
python3 tools/rbr-studio/tests/mbox_check.py # mbox extraction into the per-MAC inbox
python3 tools/rbr-studio/tests/package_check.py # portable RBR Studio package and first-run inbox config
tools/rbr-studio/.venv/bin/python tools/rbr-studio/tests/show_check.py # Show fold/breakpoint/step protocol, stub driver, no browser
tools/rbr-studio/.venv/bin/python tools/rbr-studio/tests/view_check.py # frame endpoint and a live --view run (starts Chromium)
QT_QPA_PLATFORM=offscreen python3 tools/rbr-studio/tests/view_pane_check.py # the Studio's view-pane plugin and its frame fetch
python3 -m unittest tests/unit/journal_export_test.py # controller-side compact journal export
python3 -m unittest tests/unit/doctor_test.py         # the doctor's journal signature and MQTT probe contract
python3 -m unittest tests/unit/handover_test.py       # the controller switches site and broker only on an active, ready handover
```

The browser suite is separate, because it needs a browser:

```bash
npx playwright install chromium       # once per machine or CI runner
npm run test:ui                       # real Chromium, scripted MQTT, no broker or controller
```

`tests/ui/` serves the real PWA from the repository root, replaces `window.mqtt` with a scripted client (so a spec decides what the controller replies, or whether it replies at all), and asserts on what the page sends by reading that client's log. Nothing in the suite needs a broker, the controller box or the `allspeak` CLI. `tests/ui/README.md` describes the harness and the controller failures it exists to provoke.

`tests/ui/room-count.spec.js` exists because the home's row structure is built once, from the first map, and a later map with a different number of rooms used to be refreshed as though it had the same count — so Attach waited for a `room-N-name` that had never been rendered and the push ended in "Runtime error in 'Shell': No such element" (the 2026-11-19 report, whose page had grown from three rooms to eight). The spec pushes a small map then a larger one and expects the new rows with no dialog; it also proves a map landing while the reduced home's room card is open leaves that card wired, and that a card whose template never arrives falls back to the room list instead of raising an error on every push. The same report showed the card and the controller disagreeing about whether a room was heating; `tests/ui/special-override.spec.js` now also pushes an armed morning start and expects the moved period's colour and stop, because `map-to-rooms.allspeak` had projected the stored schedule while the controller heated to the override.

`tests/pwa-device-editor-check.js` is there because the Devices sheet's rename failed in a way nothing else could see: it renamed the right room and wrote another room's wiring over it. It loads the real module in the real runtime against a small map built in the test, opens the sheet the way the shell does, taps the picker and the keyboard, and compares the **whole** identity record and the whole list — not just the field that was meant to change.

`tests/pwa-schedule-editor-check.js` covers the schedule's two time fields (native `input type=time`, so a phone opens its own dial and a time can be set to the minute) and the rule between them: a period added in the session stops an hour after its start until its stop is picked, while a loaded period keeps its duration when the start moves (including across midnight). It also pins where **+ Add period** starts a new period — the end of a running period, otherwise the quarter hour nearest the clock — and reads the Save reply to prove the editing-only `offAuto` flag never reaches the stored `periods[]`.

`tests/pwa-schedule-save-check.js` exists because a sheet editor is opened with a blocking `send … and assign reply`, and the runtime keeps only one reply slot per program. A controller map push is handled by the same program, and applying it is another blocking send — so a map landing while the Schedule, Profiles or Devices sheet is open used to take the slot, drop the editor's reply, and leave the chrome up over hidden content with every tap going to a scrim nobody would answer (the 2026-10-24 report). The test runs the whole shell in the real runtime with a fake MQTT client in place of the broker, pushes a map mid-edit, and checks that the map is held, that Save still closes the sheet and ships `Update Profiles`, and that the held map is applied afterwards.

`tests/pwa-profile-sheet-check.js` exists because the calendar stores profile *names*, while the profile list stores the profiles themselves: a rename that changed only `profiles[].name` left every day pointing at the old name, and both the controller and the page then fell back to the selected profile in silence (the 2026-10-26 report — Mon–Fri still said "Monday-Friday" after that profile had been renamed "Weekday", so Monday ran "All Off"). The test opens the real sheet against a fixture built in the test, renames and deletes through the sheet's own buttons, and checks the whole `calendarData` array the shell would ship — plus that a day naming a profile that does not exist is shown as "(missing)".

`tests/unit/controller-compile-check.sh` exists because every other controller test works on extracted routines, and none of them compiles `controller.allspeak` as a whole. On 2026-10-26 a release added a second declaration of an existing list name; the AllSpeak compiler is single-pass with one global symbol table, so every controller that took the update stopped at `Compile error … Duplicate symbol name` and never connected to the broker. The check compiles the real file in a throwaway directory with a fake MAC and local credentials, so it cannot reach the live system; it fails only on a compiler error.

`tests/pwa-valve-state-check.js` exists because the room card's orange tag came from the controller's *demand* (`relay`), while a self-contained TRV decides for itself: on 2026-10-26 two rooms were "heating" in the app and every valve reported `running_state: idle`, so every radiator was cold. The shell now shows the valve's own `trvrunning` (`heat` / `idle`) and falls back to the demand only when no report has arrived; a room with no relay and no TRV shows "No radiator assigned" instead of a tag. It also covers the radiator-sensor fallback: a stale room whose valve is supplying the reading carries "Radiator sensor in use" and the Info sheet names the estimate. The test pushes a small map through the whole shell (fake MQTT, no broker) and reads the rendered tags and warn rows.

`tests/pwa-handover-alert-check.js` exists because the owner's only warning that a handover is pending is a banner in the app, and the window in which it can be cancelled is easy to lose. The server includes the `handover` object only when the requesting MAC is the configured owner; the test drives the whole shell with a fake MQTT client, checks that the banner paints and names the days left for the owner, and checks that it stays hidden when credentials.php supplies nothing. Tapping Cancel must post the owner's MAC and token to `/handover.php?action=cancel` and then stop offering the action.

`tests/pwa-compile-check.js` is the only compiler that understands the PWA's dialect: the `allspeak` CLI is a different implementation of the language, so pointing it at `new-ui/resources/allspeak/*.allspeak` reports dialect differences, not mistakes. It fetches the runtime from the URL `new-ui/index.html` names, so it follows the pin rather than carrying its own copy. `tests/unit/commit_roundtrip_test.py` extracts `MaterialiseRooms`, `CommitRooms` and `UpdateRooms` from `controller.allspeak` at run time and proves that a change made to a working room survives the next materialise and lands in the profile — the failure that made Advance, On and Off revert on the live system.

The UI is a static webapp — it has to be served over HTTP (not `file://`) because it fetches its scripts and Webson layouts by XHR, and it needs nothing else from a server. `allspeak viz [port]` starts the AllSpeak dev server (default port `8080`) if one is not already up, and opens the visualiser at `http://localhost:<port>/viz.html`; `allspeak server [port]` starts the same server and opens nothing, which is what you want when you are opening several pages yourself. Open `http://localhost:<port>/new-ui/index.html`. The page reads its broker details from a `credentials.json` beside it, then from `../credentials.php`, and otherwise falls into demo mode with a baked map; there is no prompt. Neither a deploy nor `rbr-setup.sh` puts a `credentials.json` there any more — it existed for a locally served interface, which went with the legacy retirement — so for local work write one in `new-ui/` from `credentials.example.json`, pointing at a broker that offers WebSocket (`ws://<host>:<port>`); the controller's own broker no longer opens one. A plain `python3 -m http.server <port>` serves the same files when all you want is to look at a page, since nothing here needs anything but static hosting.

## Repository Structure

- `controller.allspeak` — Main controller script (AllSpeak Python dialect)
- `eventlog.py` — Append-only writer for the controller event journal (`doc/EVENT-JOURNAL.md`)
- `deviceControl.allspeak` — Device control logic: turns the controller's per-room decisions into HTTP calls on the local Zigbee bridge
- `simulator.allspeak` — Controller simulator for testing without hardware
- `TODO-docs.md` — where the documentation programme stands and what is left. It points at `docs/README.md`, which is the only place a page's status is recorded.
- `docs-reader/` — the documentation reader served at `/docs`. It is a page, an AllSpeak script, a Webson layout and the brand mark; `deploy.sh` and the deploy workflow copy the whole of `docs/` beside it, and the reader fetches each page from the site as it is read and renders it with this runtime's markdown renderer. See `tests/docs-reader-check.js`.
- `new-ui/` — the PWA: `index.html`, `sw.js`, the manifest, `resources/allspeak/` (the five scripts) and `resources/webson/` (its layouts). It is the only UI; `/heat/` on the site is built from this directory.
- `handover/`, `handover.php`, `handover-lib.php` — the continuity channel: the public `/handover/` page, its endpoints, the request state above the web root, and the readiness check on a proposed new site. `doc/HANDOVER.md` is the design and operations guide; `CONTINUITY.md` is the plan it belongs to.
- `desktop/` — the PySide6 port, kept but secondary, and not yet on the shared-room-list format.
- `tools/rbr-studio/` — RBR Studio: specification, schema, examples, wireframe, v0 Python runner, the tabbed AllSpeak/PySide shell (Scenarios/Show/Statistics, embedded viewer, shared log panel; Run/Show wired), `studio_ui.py` for the view pane and table helpers, `snapshot-map.py` for local real-system maps, `journal_import.py`/`journal_to_scenario.py`/`journal_ingest.py` for controller-journal bundles, and `ai-draft.py`/`scenario_library.py` for AI-drafted, grouped, briefed local scenarios and `batch_runner.py` for sequential batches.
- `rbr-backup.py`, `rbr-restore.py` — monthly archive (controller state + Zigbee2MQTT data, optional email copy) and the script that restores one after a fresh install
- `map.json` — System map in the shared-room-list format: one `rooms[]` of identity (relays, thermometer, frost), plus each profile's schedules keyed by room name. `AI/MAP_FORMAT.md` is the format of record.
- `params.json`, `environment.csv` — Simulator configuration (per-room thermal parameters and the outdoor-conditions envelope)
- `thermometers.json` — Live temperature readings, written by the controller and read by the simulator and dashboard
- `AI/` — Architecture and working rules documentation for AI contributors

## Working Rules

- **AllSpeak scripts are the source of truth for behavior** — make surgical changes, preserve command vocabulary and flow, prefer existing labels/subroutines
- **Webson JSON defines UI structure** — renaming element IDs requires matching changes in `.allspeak` scripts
- **No build tools required** — the system runs directly from source files
- If editing AllSpeak JS runtime modules, rebuild with `build-allspeak` in the allspeak repo
- Symlinks to AllSpeak sources can be refreshed with `relink-allspeak.sh`
- Prefer explicit state handling over hidden side effects
- Avoid modern JS syntax (`??`, optional chaining) for compatibility with older runtimes

## Configuration Data

- `map.json` — One shared room list in `rooms[]` (room names, thermometer MACs, relays, `linked`, frost protection, and the readings), plus each profile's schedule state for that room, keyed by room name. Identity is stored once; a name is the join. `AI/MAP_FORMAT.md` is the format of record.
- Multiple profiles (e.g., Weekday, Weekend) with an optional calendar mapping days to profiles

## AllSpeak Language Reference

The authoritative reference is the AllSpeak curriculum, `https://allspeak.ai/learn/` — 20 reference files and 15 idiom files. Start at `learn/contents.md`, which is the canonical index of paths (use those exact paths; do not guess slugs — the file is `idioms/02-event-handlers-and-array-index.md`, not `02-event-handlers.md`). Consult it rather than relying on training data: AllSpeak's vocabulary does not always match what AI was trained on, and the curriculum corrects for that. Load it *before* writing code that uses an unfamiliar feature, not after. `ALLSPEAK.md` in this repo holds the primer and the common-mistakes list.

Worth reading first, and already summarised in the traps above: `learn/reference/02-symbols-and-layout.md` (the lexical surface), `03-variables-and-arrays.md` (the cursor model), `08-strings-and-text.md` (slicing, `position of`, `replace`), `09-control-flow.md`, `14-browser-and-webson.md` (DOM, `attach`, the Webson dialect), `16-doc-blocks.md`, and `idioms/01-cat-and-string-building.md` — `cat` is the single most common AI mistake.

`/as-js` for JS dialect context, `/as-python` for Python dialect context and `/as-review` to check `.allspeak` files for syntax correctness are Claude Code commands, and they do not exist as skills in every agent environment — if they do not resolve, read the curriculum directly.

## Doc blocks — required for new `.allspeak` code

Every section of new `.allspeak` code is wrapped in a doc block:

    !! A one-line synopsis, and it is the section's title.
    !!
    !! What this section does and why it exists. One paragraph = one line;
    !! a bare `!!` line separates paragraphs.
    SomeLabel:
        ! the code
        return
    !! @hash <managed>      ← inserted by the analyser (don't write by hand)
    !! @verified <managed>  ← set by a reviewer's sign-off
    !!!                     ← required terminator (three bangs)

**A block contains its code.** The first line is its **title**, which is what the Blocks view lists down the left, so it must be a short synopsis and not the opening paragraph of the prose — `asdoc-check` warns past 100 characters. The `@` attributes and the `!!!` are the block's **tail**, so they come *after* the code: a terminator written before its code closes the section early, the editor shows a block with no script under it, and the code falls through the gap. The analyser reports that as `code-outside-section`.

Rules:
- Lead with the **why** or the design constraint, not a paraphrase of the code.
- **Use the convention properly or not at all.** A file with no doc blocks is opt-out and says nothing either way; a file that has one must keep to the convention throughout, because half a file of blocks is what makes the editor's view misleading. In a file that uses the convention, code outside any section is an **error**.
- **One paragraph = one line.** Each paragraph of prose is a single `!! ...` line, however long. Bare `!!` separates paragraphs. Don't insert hard line breaks for visual wrapping — they render badly in Blocks mode (which word-wraps the doc pane) and they fight you when editing. The flat-mode editor will show very long source lines; that's accepted, since the prose is meant to be read in Blocks mode and AI tools don't care about line length.
- Don't start a prose line with `@hash` or `@verified` — the parser treats those as metadata. Quote them ("@verified") if you must mention the names.
- **Explanatory comments belong in the block's prose, not in its code.** The code region carries short remarks — one to four lines, read *at* the statement they are about — and nothing longer. Anything that is design reasoning, a measurement, a trap or a history goes into the block's prose as an **appendix entry**, and its place in the code is a marker:

        !! Appendix
        !!
        !! §1 A note, as one paragraph on one line.
        !!
        !! §2 Another note.
            ! §1
            put 14 into DocAperture

  `§N` numbers **within the block**: §1 is the first appendix entry of *the block you are reading*. A reference to another block's entry therefore names the site rather than the number — *"see the note where the panel's width is set"*. A marker belongs **inline** on the label or statement below it (`HandleClick: ! §3`, `while N is less than Limit ! §7`) where that is safe, and on a `! §N` line of its own otherwise; never inline onto a line carrying an `@` attribute, because `!` ends an attribute. A `! ---- the toolbar ----` signpost is navigation and stays in the code where it points.
- After any code change inside a block, refresh hashes with `--write` (see below). Verifies that go stale show up as warnings — review the change, then set the `@verified` hash by hand once you are satisfied.

### Where the analyser lives

The convention has three implementations, all validating the same spec:

- **Canonical and always current, upstream:** `https://allspeak.ai/code/tools/asdoc-check.txt`. AllSpeak *publishes* its checks rather than shipping them in the packs, so that a project never holds a copy that has gone stale unannounced — a `.py` travels as `.txt` because the site runs Python rather than serving it:

      curl -fsS https://allspeak.ai/code/tools/asdoc-check.txt -o /tmp/asdoc-check.py
      python3 /tmp/asdoc-check.py --write <file>

- **Here:** `./asdoc-check.py` (Python CLI, recursive over a directory) and `./asdoc-check-cli.allspeak` (runs under the Python AllSpeak runtime). These are a **pinned copy** and they do drift — refresh them from `~/dev/allspeak/tools/` rather than editing them, and prefer the published one when a check has to be trusted. Measured 2026-10-16: the copy here predates the title-line check and the `code-outside-section` error, which makes it *quieter* than upstream rather than different in kind.
- **Browser-side** parsing lived inline in `asedit.allspeak`, which went with the legacy retirement of 2026-10-17; a controller that wants an editor now carries `server.allspeak` and gets the current visualiser from the deploy.

`python3 ./asdoc-check.py <path>` lists the files that break the convention — existing files predating it are being fixed as they are found.

## Markdown documentation — one paragraph, one line

Applies to every `.md` file in this repo, and especially to the `docs/` tree.

The documentation is copied into a Doclet structure for easier (and remote) viewing, and the converter it uses renders each source line as its own HTML paragraph. A hard-wrapped paragraph therefore arrives as a column of one-line paragraphs instead of a single one.

- **One paragraph, one line.** A prose paragraph is a single unbroken line, however long; a blank line separates paragraphs. Never hard-wrap prose at a fixed column width.
- **One list item, one line.** Each bullet or numbered item is a single line, however long.
- **Keep the line structure that carries meaning.** Headings, tables (one row per line, plus the header separator), blockquotes and fenced code blocks each stay on their own lines.
- **The metadata blockquote is one line.** The `> **Audience:** … · **Status:** … · **Last verified:** …` line at the top of a document is a single blockquote line, not several hard-broken ones.

This is the Markdown counterpart of the `.allspeak` doc-block rule above ("One paragraph = one line"), and the reasoning is the same in both cases: the editor shows long lines, the reader sees real paragraphs, and the tools do not care about line length.

Existing `.md` files predate this rule and are still hard-wrapped. Reflow them as you touch them, taking care with indented code blocks, nested lists and callouts, whose layout must be preserved.

## Code review while documenting

When adding doc blocks to existing code, treat it as a review pass, not just a documentation pass. While reading each section closely enough to write its prose, also surface anything that looks off:

- **Unreachable symbols** — subroutines or labels with no caller; variables declared but never assigned, or assigned but never read.
- **Dead code** — branches that can never be taken; lines after an unconditional `stop`/`exit`/`return` that nothing jumps to.
- **Suspicious patterns** — duplicated logic that might want consolidating; hardcoded values that look like they should be variables; hidden coupling between sections (one writes a global the other quietly depends on).
- **Doc/code disagreement** — comments, names, or nearby docs that contradict what the code actually does.

Surface findings as a short list at the **start** of your response, separately from the doc-block edits. Don't silently fix them — let the user decide.

The point of the doc-block convention is to force close reading; reporting what that reading turned up is the natural payoff.

## Diagnostics while debugging

Reach for a log before reaching for a theory. `log` writes to the browser console, and the same line prints in the terminal runtime, so a script can tell you what it is actually doing rather than what you assume it is doing.

When the controller itself is suspect, run `sudo python3 rbr-doctor.py > rbr-doctor.txt` first. It is read-only apart from a 100-second throwaway MQTT sender: it reports every service and timer, the controller journal and the one signature that matters (a session that logged `Subscribed to topic` with no `Load the system map` after it has connected but never started, and the UI shows "Reconnecting..."), state-file freshness, a live round-trip to the controller, and the Linux environment (failed units, duplicate launch mechanisms, broker sockets, inodes, swap, interface errors, pending reboot, error-priority journal lines). It explains a refused journal read rather than leaving `No entries` to be misread.

The reason to prefer a log over a dialog box is not that it is cheap — it is that it is **copyable**. A copied line can be quoted into a conversation, a bug report or a commit message, compared against earlier output, and read by somebody else; a dialog box leaves you to paraphrase it from memory, and that is where wrong ideas take hold. Be liberal with them, and cheerful about intrusive ones — they are not permanent. Remove each one once the question it was asked has an answer, and have each line name its own subject (`rooms: 8  relays: 3`) so the copy still makes sense on its own.

## Traps worth knowing before editing

Standing knowledge rather than next steps. Every one of these has cost real time in the AllSpeak projects, and each applies to the browser and controller scripts here.

- **`or` on a `rest get` stops the thread.** The rest of the section is abandoned; use `on failure` when the script has to carry on — and prefer the fallback that reports honestly over the one that papers over (`on failure set Config to \`{}\`` lets everything downstream run on broken assumptions).
- **But `on failure` does not carry on in the AllSpeak build pinned here.** It runs its clause and then stops the thread, exactly as `or` does: the statement after the clause never runs and nothing is reported. Measured 2026-10-16 against the build pinned at `/dist/allspeak.js` — the same script run against the current build at `allspeak.ai` continues as the curriculum says it should, so this is the pinned build being old, not the language. Anything here that has to survive a failed fetch must be written `rest get X from URL or begin … go to Label … end`, which is the shape the controller scripts already use and which means the same thing on both builds. A script that silently stops at its first failure is the failure mode to watch for: the symptom is a blank pane and a quiet console, not an error.
- **A handler is registered by executing the line.** An `on click` or `on message` written *after* the `stop` that ends a script's linear flow is never registered — and a check that calls the handler by name will not notice. `new-ui/resources/allspeak/shell.allspeak` deliberately registers its handlers before the `stop` and put the runtime's own flow after it; keep that order when adding one.
- **`set the content of` writes `innerHTML`, so a message meant for a person must not carry markup.** A sentence that tells a reader to write `<page>` renders as nothing at all, because it is parsed as a tag and swallowed — the one thing the sentence exists for, silently gone. A placeholder in angle brackets wants a concrete example instead (`add '@app mypage.html' …`). And a check cannot see it: a stub element stores the string it is handed, while a browser parses it, so an assertion here has to be on what a reader *gets*.
- **`the text of` an element reads it by the *symbol's declared type*, not by the element's tag.** A `div` symbol takes `innerHTML` with every newline removed (a 2,700-line script read through one arrives as a *single line*); a `pre` keeps the newlines but returns escaped markup; a `textarea` reads `value`, which is the text and nothing else — that is what carries a script from an element into `run`.
- **A variable must be declared before the statement that *writes* it**, not merely before the section that reads it: the compiler is single-pass, so a declaration below the point where a handler is *registered* is not there yet. A duplicate declaration is an error.
- **A shared scratch record plus a `gosub` is a borrowed record.** All variables are global, so a routine that keeps a room in `RoomEntry` while calling another one is holding whatever that callee last left there. This cost a live room its wiring on 2026-10-17: the rename held the record, called a loop that checked for a duplicate name, and the loop ended with `RoomEntry` pointing at the last room it scanned, so the rename wrote *that* record into the renamed room's slot. Give any looping helper its own variable (`NameInUse` uses `NameRoom`), and re-read a record after a call you did not write.
- **All variables are global — there is no block-local scope.** A variable declared next to a label, or inside an `if`/`while` body, is still shared across the whole script.
- **`cat`'s right-hand side is the whole rest of the expression.** `left 4 of X cat newline` parses as `left 4 of (X cat newline)` — the newline is inside the value that `left 4 of` then truncates. Build a concatenation in steps when a value-producing keyword comes first.
- **A number that arrived as text stays text, and text compares lexically** — `9` is not less than `10`. Convert with `the value of`, or `add 0 to` when it is already in a variable. This bites hardest on values that came from a map, a form field or a URL.
- **A decimal written bare in AllSpeak source is not a number.** `put 17.5 into A` is a compile error ("Cannot get the value of"), and `set entry X of D to 17.5` compiles but stores *None*, which stops the controller later at `scale` ("'scale' expects a decimal string, got 'None'"). Write decimals as text (`` `17.5` ``) or load them from JSON; `cat`, `scale` and arithmetic then treat them normally. Measured 2026-11-29 on the CLI runtime.
- **`clear` on a string variable is not `put empty into`.** In the browser dialect `clear X` sets it to `false`, not to an empty string, so a later `if X is not <text>` compares a boolean with text and silently takes the wrong branch. Use `put empty into X` for strings; `clear` is for the boolean flags it reads like. Found in the Journal sheet's changed-address confirmation, 2026-11-29.
- **Whether an assignment copies or aliases depends on the *form*, not on the language.** Measured on the controller's own runtime, 2026-10-17: `put A into B`, `put entry K of D into V` and `put item I of L into V` all **alias**; `append A to L` and `set … to …` **copy**. Both halves of the shared room list were broken by assuming otherwise — a per-room change made to a working record that `append` had copied never reached the profile (so Advance, On and Off reverted a second after the tap), and building that working record straight from the stored one wrote relays, sensors and readings *into* every profile's plan. The copy idiom is `put prettify X into T`, then `put json T into Y`. `tests/unit/commit_roundtrip_test.py` holds the contract.
- **`index X to N` selects a *slot*; `item N of X` and `element N of X` read from inside a JSON array.** `put V into item N of X` is not a valid target, and the two never overlap.
- **`element N of X` parses the whole array, and stringifies what it returns.** A json variable is held as *text*, so each indexed read is `JSON.parse(<the whole array>)[N]` plus a `JSON.stringify` when the element is an object: measured 2026-10-06 in the AllSpeak repo at **~15 ms per access on a 435 KB recording**, which makes **any loop over a json array quadratic in what it walks**. A map of this size is nowhere near that, but the shape to remember is *read it once, and cache a filtered copy rather than re-walking the original*.
- **A status code does not mean the file arrived.** A dev server can answer an unknown path with `200` and its own HTML page, so a fetch that matters should check its body for a leading `<` rather than trusting the response alone.
- **CORS is by file type, and only on some hosts.** The runtime is loaded from a CDN, but `.allspeak` scripts are fetched from this site's own origin (`resources/allspeak/…`, `new-ui/resources/allspeak/…`) — keep them there, and remember that a `.md` fetched from a third party arrives only if that host sends the header.
- **Never redirect stderr on a check whose stderr is its verdict.**
- **A project's own `server.allspeak` shadows the published dev server, and a stale one takes the whole server down.** The CLI honours a `server.allspeak` beside the project deliberately — *"a project that pins its own is asking for that copy"* — and fetches the published one only when the file is absent, so a copy kept here governs every `allspeak viz` in this directory. This repository keeps one on purpose, for the editor on a controller (see `doc/CONTROLLER-FILES.md`), and the copy it kept until 2026-10-16 answered **`503 Server handler not ready` to every request, for ever, saying nothing else**. Its own start-up update check fetches `https://allspeak.ai/code/code-version`, a URL that no longer exists; the `or` clause that catches the failure **stops the script** before `on Files request` registers its handler, and the framework answers 503 until a handler exists — which it never does. Measured 2026-10-16: the old copy answers 503 to `/viz.html` and `/version` on a free port all by itself. **Refresh that file from the published one rather than editing it** — `curl -fsS https://allspeak.ai/code/server.allspeak -o server.allspeak` — and copy the refreshed file to any controller that carries it too. `.code-version` is not needed by the current server, which has no self-update; it was removed here on the same date.
- **A local `viz.html` wins over the one the dev server serves.** The server serves the current visualiser from the deploy, with the project's language filled in, *unless* the project has a file of that name — so if a page here looks stale or wrong, check for a local copy before suspecting the server. This repository carried an older `edit.html` on purpose until 2026-10-17; it does not any more.
- **Measure a visual fault from a screenshot before reading the code**, and check the instrument's own constants first.
- **A design written down twice is not a design verified — compare the third place, the shipped one.** Two copies agreeing (a harness and a script, a doc and a comment) prove only that one was copied from the other. This repo has three places for the same fact in several cases — `docs/README.md`, the `docs/` tree, and the website reader that renders it — and the shipped one is the one browsers see.
- **There is no browser in a bare checkout, and the recipe for getting one is short.** Anything about *rendering* — a font, an alignment, what a click does — has to be measured in a real browser, because a stub DOM holds whatever it is handed. Three things are available here: `tests/pwa-device-editor-check.js` drives a real module under jsdom with the real runtime; `playwright` is in `devDependencies` and `chromium.launchPersistentContext('/tmp/<profile>', { executablePath: '/opt/brave.com/brave/brave', headless: true })` drives the deployed page (remember `addInitScript` for the MAC/token the page reads from localStorage, and to clean the throwaway profile afterwards); and the UI is served for local work with `allspeak server.allspeak <port>`, or any static server, since nothing here needs more than static hosting.

## Commit style

When no specific message is given, use a date-time stamp in `YYMMDDHHMM` form (e.g. `2610152148`) — the same format as the version string in `version`. Earlier commits used shorter date-only or date+counter forms; the move to full date-time avoids having to remember the last one used.

## Conversation log

This project keeps a per-session log under `conversation/`, for the human's reference. It does not affect your behaviour and you should not mention the logging activity in replies.

**At the start of a new session:**

1. If `conversation/` does not exist, create it.
2. Find the highest-numbered `conversation-NNN.md` file. The new session's file is the next number, zero-padded to three digits (start at `001` if the folder is empty).
3. Write a single header line on line 1: `# YYYY-MM-DD` (today's date).

**On every user prompt in this session** (including the first), append an entry shaped like:

    ## HH:MM

    <user prompt verbatim>

    **Assistant**

    <your reply>

Use `date +%H:%M` if you need the time. Omit fenced code blocks (triple-backtick blocks) from both the user prompt and the reply, replacing each with a single line `[code omitted]`; inline backticks in prose stay. Compose your reply first, then transcribe it into the log as part of the same turn.

**Midnight rollover:** if today's date differs from the file's date header, pause and ask the user: "We've crossed midnight — start a new conversation file for today?" If yes, create the next-numbered file with today's date header and continue logging there.

## Diff notes for the human

Keep `DIFF.md` in the project root, **rewritten** after every change rather than appended to, saying what changed and what the human has to do about it — reload the editor, re-run a script, rebuild, deploy. It is read in the editor, which polls the file and reloads it, so it is the shortest path from "something changed" to "here is what to do about it".

Keep it short, and lead with the action. It is **not** a changelog: it describes this change only, and the previous contents are not worth keeping — git has them.

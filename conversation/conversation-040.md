# 2026-12-01

## 20:33

I've run rbr-setup.sh on a new build. The instructions I have refer to the 6-digit password generated at step 8, but the build goes no further than 7b. Where can I find this password?

**Assistant**

Nothing went wrong: `rbr-setup.sh` really does end at step 7b (the optional desktop-UI service). The "step 8" your instructions name is step 8 of `doc/setupRBR.md` — provisioning the system's account on the **web host** with `provision-system.py` — and it is deliberately not part of `rbr-setup.sh`, which runs on the controller and has no access to `rbr-users.json`. So the six-digit password was never generated on the box, and it is not stored anywhere on it.

Where it comes from, depending on how far step 8 got:

- **Not provisioned yet** — the password does not exist. On the web host, as the account that owns `/home/rbrheating/rbr-users.json`, run the provisioning tool with the box's MAC and the owner's email. It prints the six-digit password once, at the moment it creates the entry; running it again on a complete entry reports "already complete" and does not reprint it.
  [code omitted]
- **Provisioned but the password wasn't written down** — reissue one from the MAC plus the registration email with the site's `recover` endpoint; it returns a new six-digit code (the old one stops working). The plaintext is also in `/home/rbrheating/rbr-users.json` on the hosting server, one level above the web root, mode 600. `recover` only issues a code for a *verified* entry; an entry still pending answers `{"ok":true}` with no password, and needs provisioning instead.
  [code omitted]
- The MAC is on the box: `cat ~/rbr/.mac_override`.

It is not in `~/rbr/credentials` or `.mqtt_password` — those hold the MQTT password (longer, and rejected at pairing). If you don't hold the web-hosting account, this step is the installer's/maintainer's to run; nothing on the controller can create or retrieve it.

## 20:38

Does provision-system.py send an email to the address given?

**Assistant**

No. It never sends mail: there is no SMTP, `sendmail` or HTTP client in it — it imports only `socket`/`ssl` (for the MQTT CONNECT test over TLS) and writes the address into the entry's `email` field after validating it.

That field's only jobs are to be the second half of the `/recover` key (MAC + email) and to be recorded for the owner. The six-digit password is printed to the terminal once and exists nowhere else, which is why the checklist says to write it down — nothing emails it.

## 23:26

Now I have the title card and a series of 'refresh' messages in the browser console.
That made sense, given that only the 2 previous systems were listed, but do we have an automated system to create new entries? I don't recall ever doing it manually.

**Assistant**

Short answer: no. Nothing in the repository — or in its history — creates broker ACL entries. `provision-system.py`, the only provisioning tool (added 2026-10-17), writes `rbr-users.json` on the web host and explicitly cannot touch the broker, which is a separate machine. `git log --all -S 'aclfile'` and `-S 'topic readwrite'` find nothing, and no file in the tree mentions `/etc/mosquitto/aclfile`. So the two `user rbr` grants were added by hand, or by something that exists only on the broker host.

What is automated is the web-host half: `provision-system.py` creates the `rbr-users.json` entry, its token and its broker `credentials` block, and prints the six-digit password. The broker fence is a second, manual step that `doc/PROVISIONING.md`'s checklist does not mention and `doc/setupRBR.md` describes without naming a tool.

To find out where the two existing entries came from, check the broker host: the ACL file's mtime and backups, shell history for an editor or `mosquitto_passwd`, and any scripts in `/usr/local/bin` or the home directory.

The design also has a split that makes this easy to miss: `doc/setupRBR.md` describes two accounts per system (`rbr-bridge` with `readwrite #`, and a per-MAC-fenced UI account), and the aclfile confirms both exist. But `rbr-setup.sh` asks for one `MQTT username` (default `rbr`) and uses it for the bridge too, so both boxes bridge as the UI account — which is the `Denied PUBLISH … zigbee2mqtt/#` spam in the broker log.

What could be automated, smallest and safest first:

- Have `provision-system.py` print the exact ACL line to add and the broker-host instruction after it writes the entry, and add that step to the provisioning checklist. No broker access, no risk.
- Add a broker-side `tools/broker-grant.py`, run there as root: back up `aclfile`, insert `topic readwrite <MAC>/#` under `user rbr` idempotently, dry-run by default, reload and verify. Higher risk, because that file gates every customer.
- Change `rbr-setup.sh` to take the bridge account (`rbr-bridge`) separately from the UI account, so new boxes stop bridging as `rbr`.

Meanwhile, the manual line goes after the `40:b0:34:33:22:11/#` line, before the next `user` block: `topic readwrite 54:f6:c5:1b:e5:8f/#`, followed by a mosquitto reload.

## 23:41

Yes, for now - given that new systems are currently going to be pretty infrequent - option 1 is best, so let's do that.
Since memory fades, to avoid hunting each time I'll need to collect all the various credentials (IP addresses, passwords etc) into one place and save them somewhere safe. Maybe above the website root?

**Assistant**

Option 1 is in: `provision-system.py` now ends every run for a system with the broker grant, including a `--write` on an entry that is already complete (the case that would otherwise print "already complete" and hide the missing ACL). It prints the `user` block and `topic readwrite <MAC>/#`, says to reload mosquitto, and points at the checklist. `doc/PROVISIONING.md` gains the step in "Checklist for a new system", a bullet in the tool's section, and a corrected "What the tool cannot do" — the old text claimed separation rested on the UI knowing its MAC "rather than on an ACL", which is no longer true. `DIFF.md` is rewritten.

Checked: `python3 -m py_compile`, and three runs against a throwaway `rbr-users.json` (new entry `--write`, complete entry `--write`, dry run) — the fence prints after both writes, not in the dry run, and nothing written to the file changed. Copy `provision-system.py` to the web host by hand; `deploy.sh` does not carry it.

On the credentials store: above the web root is the right instinct for the two files that must be there already (`rbrheating.com.txt` and `rbr-users.json`), but a single all-secrets file there covers one of three machines, duplicates values that already exist on disk, and sits inside an account that PHP and any vulnerable endpoint can read. Values belong in a password manager; a no-secrets inventory belongs in the repo, listing what exists, which machine holds it, which file the software reads, and how to rotate it. Rotate the token pasted into this conversation if it counts as exposed.

## 23:50

That sounds useful, so yes.

**Assistant**

Added `doc/CREDENTIALS.md`: the operating map of every credential — the three machines, a table of what is where (file or account, whether it is readable from the machine, how to rotate it), rotation recipes for a system password (`/recover`), a token (`--rotate-token`), the UI and bridge broker accounts (`mosquitto_passwd` plus the host settings or `rbr-local.conf`), what must never be committed or mailed, how to recover from the loss of each machine, and a table of which reader reads which file. No values in it; it links `CONTINUITY.md` for the transfer view, and `CONTINUITY.md` now links back to it.

`doc/PROVISIONING.md` gains the token-rotation note and the link, and its `--force` bullet now says it covers the email only, because the tool does not change an existing password. `DIFF.md` is rewritten.

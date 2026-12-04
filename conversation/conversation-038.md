# 2026-11-26

## 12:16

I have a Debian 13 installation with AllSpeak ready for an RBR install. Can you point me to the current installation instructions.

**Assistant**

The current sequence is `doc/setupRBR.md` — twelve numbered steps, still the guide of record. The reader-facing recut in `docs/installation/` is only half written: page `06-what-the-setup-script-does.md` exists, and `docs/README.md` lists `01-installing-the-controller` through `05-unattended-operation` as "To write", so the site's install path stops short of the command-by-command detail.

[code omitted]

Alongside it:

- `docs/installation/06-what-the-setup-script-does.md` — read this with step 6: every action the script takes, what it asks, and what it deliberately does not do.
- `doc/PROVISIONING.md` — step 8, the web-host account.
- `doc/CONTROLLER-FILES.md` — the minimum file set on a controller.

With Debian 13 and AllSpeak already in place, steps 2, 3 and 5 are done. What remains:

[code omitted]

Two limits worth knowing before you start. Step 6 asks for the **MQTT password for the cloud broker account** (`rbr` by default) — that is a credential only the maintainer holds; there is no self-service route to it. And step 8 (`provision-system.py`) runs on the **web host**, as the account that owns `rbr-users.json`, not on the controller — it is what prints the six-digit system password, and nothing on the box creates it. So a self-install can get as far as a running controller but cannot pair the phone until those two arrive. `doc/PROVISIONING.md` describes the gap and why the app falls silently into demo mode without it.

The password trap: `~/rbr/credentials` holds the MQTT password, not the six-digit system password. The six-digit code is shown once by `provision-system.py`; if it is lost, `/recover` reissues it from MAC plus registration email.

Debian 13 specifics:

- `rbr-preflight.py` is not in the bootstrap pack (`deploy.sh` excludes it) — copy it from a clone for step 1.
- Zigbee2MQTT needs Node 22+; the script installs 22.x from NodeSource if the machine is older, and a failed download stops it rather than continuing.
- Plug the CP210x coordinator in before running the script, or the udev rule and `port:` are left as placeholders.
- `allspeak` must be on the user's PATH; the script also looks in `~/.local/bin`.
- Run the setup as root, from the controller directory, as the user who owns it.
- The install makes the journal volatile by default (`/etc/systemd/journald.conf.d/rbr.conf`) and puts `/data/rbr-heating` behind a symlink into your home if there is no partition for it.

# Credentials: where they live and how to rotate them #

> **Audience:** maintainer, installer · **Status:** living document · **Last verified:** 2026-12-01

This is the day-to-day map of Room By Room's credentials: which machine holds each one, which file the software reads, and how to replace it. It contains no secret values and must never gain any — the values live in the maintainer's password manager, and the machine-readable copies the software needs are the host settings file and the account register on the web host. [CONTINUITY.md](../CONTINUITY.md) is the other half: the inventory of what has to move when the system changes hands.

## The machines ##

| Role | Host and account | Why it is the key |
| --- | --- | --- |
| Web host | `rbrheating.com`, account `rbrheating`, site root `/home/rbrheating/rbrheating.com` | The PHP endpoints, the account register and the host settings. |
| Broker host | `rbrheating.duckdns.org` (`ubuntu-4gb-hel1-1`), account `rbr` | Mosquitto, its password file, its access rules and the WebSocket listener the app uses. |
| Each controller | For example host `rbr`, user `rbr`, install `~/rbr` | Its identity and its bridge to the broker. |

The site root is `/home/rbrheating/rbrheating.com`; everything above it (`/home/rbrheating/`) is outside the document root and is where the register, the host settings and `provision-system.py` live. Do not move them under the site root to tidy up.

## What is where ##

| Secret | Held on | File or account | Readable from the machine? | Rotation |
| --- | --- | --- | --- | --- |
| System six-digit password | Web host | `/home/rbrheating/rbr-users.json`, field `password`, plaintext | Yes | `POST /recover` with the MAC and registration email (verified entries only); `provision-system.py` prints one only when it generates it |
| System token | Web host | `/home/rbrheating/rbr-users.json`, field `token` | Yes | `provision-system.py --mac <MAC> --rotate-token --write`; unpairs every device |
| UI broker account (`rbr`) | Broker, hashed; web host, plaintext | `/etc/mosquitto/passwd`; host settings `username`/`password`, or the entry's `credentials` block | Only the host side | `mosquitto_passwd -b`, then update the host side; reload |
| Bridge account (`rbr-bridge`) | Broker, hashed; each controller, plaintext | `/etc/mosquitto/passwd`; `/etc/mosquitto/conf.d/rbr-local.conf` (`remote_username`, `remote_password`) | Controller side only | `mosquitto_passwd -b`, then `rbr-local.conf` on each box; restart mosquitto there |
| `doclets` and `chat` accounts | Broker, hashed | `/etc/mosquitto/passwd` | No | `mosquitto_passwd -b`; update the consumers |
| Broker access rules | Broker | `/etc/mosquitto/aclfile` | It is the file | Add or remove `topic readwrite <MAC>/#` under `user rbr`; reload |
| Host settings | Web host | `/home/rbrheating/rbrheating.com.txt` | It is the file | Edit it; `credentials.php` reads it per request, so no restart |
| SMTP password | Web host, plaintext; mailbox provider | Host settings `mail_password`; the mail account | Yes, host side | Reset at the provider, then update the host settings |
| Deployment key | Hosting account; GitHub secret | Authorised SSH key on `rbrheating@rbrheating.com`; `DEPLOY_SSH_KEY` in the deploy workflow | It is the key | Replace it on the host and in GitHub together |
| Controller login | Each controller | SSH key or account password | It is the login | Rotate as on any machine; RBR does not read it |
| Controller local `credentials` | Each controller | `~/rbr/credentials`, created by `rbr-setup.sh` and kept on a re-run | Yes | Edit by hand, or delete it and re-run setup |
| Controller `.mqtt_password` | Each controller | `~/rbr/.mqtt_password`, mode 600 | Yes | Delete it and re-run setup, or edit `credentials` |
| Zigbee network key | Each controller | `/opt/zigbee2mqtt/data/configuration.yaml` | Yes | Do not rotate casually: every device has to be re-paired |
| Backup archives | Each controller, and any copies | `backup/` | They are archives | They carry the controller's secrets and customer data; restore with `rbr-restore.py` |
| Handover passphrase | Web host | Host settings `handover.passphrase`, above the site root; sealed envelopes | Yes, host side | Edit it on the host and repeat the envelope process |
| DuckDNS token | DuckDNS account | The DuckDNS login and wherever the update runs | No | Rotate in DuckDNS, then update the updater |
| Provider logins | Registrar, hosting, mailbox, GitHub | Each provider's account | No | Password manager, two-factor authentication, recovery address |

## Rotation recipes ##

Reissuing a system password needs the MAC and the address the system registered with, and works only for a verified entry:

```
curl -s -X POST https://rbrheating.com/recover \
     -H 'Content-Type: application/json' \
     -d '{"mac":"<MAC>","email":"<registered address>"}'
```

An existing token keeps working after a password reissue, so a device already paired is not disturbed; the new password is needed only to pair another device.

Rotating a token, on the web host as the account that owns the register:

```
./provision-system.py --mac <MAC> --rotate-token --write
```

That unpairs every device holding the old token. Each pairs again with the six-digit password, which has not changed.

Rotating the UI broker account, on the broker host:

```
sudo mosquitto_passwd -b /etc/mosquitto/passwd rbr '<new password>'
sudo systemctl reload mosquitto
```

Then put the same value in the host settings (`username` and `password`) or in the system's `credentials` block. `credentials.php` sends `Cache-Control: no-store`, so a reloaded app picks it up; a page already open keeps the old password until it is reloaded.

Rotating the bridge account does the same on the broker, and then each controller's `rbr-local.conf` must be updated and its mosquitto restarted. One caveat: a handover reconciles the bridge from `credentials.php`, which serves the system's UI account, so a bridge account set by hand can be overwritten by that path — check it after a handover.

The Zigbee network key is the one credential that is not rotated: changing it means re-pairing every device. It travels in the monthly archive, and `restore-z2m-network-key.py` exists to put a lost key back.

## What must never be committed or mailed ##

The account register, the host settings, a controller's `credentials`, `.mqtt_password`, `.mqtt_token`, `rbr-local.conf`, the Zigbee2MQTT `configuration.yaml`, backup archives and journal bundles all contain secrets or customer data. `.gitignore` excludes the controller copies and `*.txt`, but it cannot protect the web host or the broker: files there must simply never be published or copied into the repository. Archive copies that are emailed are just as sensitive as the ones on disk.

## When a machine is lost ##

A controller is restored from its newest archive with `sudo python3 rbr-restore.py <archive>`; that carries `credentials`, `.mqtt_*`, the map and Zigbee2MQTT's data. The web host is restored from the maintainer's records of `rbr-users.json` and the host settings, then tested by fetching `credentials.php` for a known MAC and token. The broker is restored from the same records of `/etc/mosquitto/passwd` and `aclfile`. Treat every credential on a lost machine as exposed: rotate the UI account, the bridge account, the system tokens and the mail password, and revoke the deployment key.

## Where the software reads what ##

| Reader | Reads |
| --- | --- |
| `credentials.php` | `../rbr-users.json` and `../<HTTP_HOST>.txt` |
| `auth.php` | `../rbr-users.json` |
| `provision-system.py` | `--users-file` (default `/home/rbrheating/rbr-users.json`), `--host-file` (default `<its directory>/<host>.txt`), `--mqtt-password-file` |
| `rbr-setup.sh` | `.mqtt_password` in the install directory or in `~`, otherwise prompts; writes `credentials` and `rbr-local.conf` |
| `rbr-updater.py` | `.site_url` and `.handover`; rewrites the bridge `address`, `remote_username` and `remote_password` from `credentials.php` |
| `rbr-backup.py` and `rbr-restore.py` | `credentials`, `.mqtt_*`, `.site_url`, `.handover`, `map.json`, and Zigbee2MQTT's data directory |
| `handover-lib.php` | The host settings (`handover.passphrase`, `owner_mac`) and `rbr-handover.json` above the site root |
| The PWA | `credentials.json` beside it if present, otherwise `../credentials.php`; the MAC and token from browser storage |

## Adding a system ##

A new system needs an entry in the register on the web host and a grant in the broker's access rules on the broker host — two machines, two steps. `provision-system.py` prints both halves of what a new entry needs, and the checklist is in [PROVISIONING.md](PROVISIONING.md#checklist-for-a-new-system).

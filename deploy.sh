#!/usr/bin/env bash
# Deploy RBR web UI + controller files to rbrheating.com.
#
# Layout on the server:
#   /                   <- the site's own page: the marketing home page
#                          (index.html, with styles.css, script.js and
#                          assets/ beside it), plus the PHP endpoints the app
#                          needs: credentials.php, auth.php, handover.php and
#                          handover-lib.php, with .htaccess. The handover page
#                          lives at /handover/ and posts to handover.php.
#                          The legacy UI that used to live here, and its
#                          /resources/ tree and /new-ui/ copy, are gone —
#                          removed 2026-10-17 with the rest of the retirement.
#   /docs/              <- documentation reader — the page, the script and the
#                          layout — with a copy of every page under docs/. The
#                          reader fetches them from this site as they are read.
#   /dist/              <- pinned AllSpeak runtime, written by pin-allspeak.sh
#                          (not by this script)
#
#   /heat/              <- THE OPERATIONAL SET. Everything the controller and
#                          the UI need from this site, and the product's home
#                          from now on:
#     /heat/index.html, sw.js, manifest.webmanifest, icons/, resources/
#                          <- the PWA — built from new-ui/ in this repository
#     /heat/controller.allspeak, deviceControl.allspeak,
#     /heat/simulator.allspeak, diagnose.allspeak
#                          <- AllSpeak controller source
#     /heat/rbr-controller.tar.gz
#                          <- versioned bundle of ALL controller runtime
#                          files, pulled by the standalone updater
#                          (rbr-updater.py) — see doc/UPDATE-MECHANISM.md
#     /heat/rbr-controller.zip
#                          <- same files + rbr-setup.sh + VERSION: the
#                          install pack fetched by get-controller.sh when
#                          setting up a new controller
#     /heat/get-controller.sh
#                          <- bootstrap downloader: wget it, run it, it
#                          fetches and unpacks rbr-controller.zip
#     /heat/version        <- single-line version stamp; bumping this (with
#                          --release) makes controllers apply the tarball
#
# auth.php, credentials.php and .htaccess deliberately stay at the site root and
# are NOT copied into /heat/. They read ../rbr-users.json, which is kept outside
# the web root on purpose; one level deeper would put that file inside the tree
# that is served. Both UIs reach them by the same paths from either location —
# credentials.php is one level above the page, relative, and /verify, /register
# and /recover are absolute.
#
# Usage:
#   ./deploy.sh             upload UI + .allspeak files; do NOT bump the version.
#                           Customers keep their current version until you
#                           release. Safe to run during iteration; smoke-test
#                           on your own IXHUB by scp'ing controller.allspeak
#                           directly before publishing.
#
#   ./deploy.sh --release   upload everything as above, then bump and push
#                           the version stamp. IXHUBs pick up the new .allspeak
#                           files on their next hourly CheckForUpdate.
#
# The version file is uploaded LAST so a controller mid-check never sees a
# new version paired with stale source.
set -euo pipefail

REMOTE="rbrheating@rbrheating.com:/home/rbrheating/rbrheating.com"
HEAT="$REMOTE/heat"
LOCAL="$(cd "$(dirname "$0")" && pwd)"

# SSH connection multiplexing — share a single SSH session across all the
# rsync calls below. Without this, each rsync re-pays the SSH handshake
# cost (which can be 30+ s on a slow link); with it, only the first one
# pays. ControlPersist keeps the master alive briefly after the script
# exits so an immediate re-run is also fast.
SSH_CTL="/tmp/ssh-rbr-%r@%h:%p"
SSH_OPTS="ssh -o ControlMaster=auto -o ControlPath=$SSH_CTL -o ControlPersist=60"

RELEASE=0
for arg in "$@"; do
    case "$arg" in
        --release) RELEASE=1 ;;
        *) echo "Unknown argument: $arg"; echo "Usage: $0 [--release]"; exit 1 ;;
    esac
done

echo "Deploying RBR to ${REMOTE}..."

# Root-level web files: the site's own page and the endpoints the app calls.
# Note what is NOT here any more: the legacy UI's index.html and its
# resources/ tree. The root page is now the product's own — see index.html —
# and the app is served from /heat/ alone.
#
# index.html is the marketing home page; styles.css, script.js and assets/ are
# its own files and sit beside it at the root.
#
# `assets` has NO trailing slash: with several sources rsync copies the
# *contents* of a trailing-slash directory into the destination, which put the
# hero image at the site root and left /assets/living-room-hero.jpg a 404.
rsync -rvz --no-perms -e "$SSH_OPTS" \
    "$LOCAL/index.html" \
    "$LOCAL/styles.css" \
    "$LOCAL/script.js" \
    "$LOCAL/assets" \
    "$LOCAL/favicon.ico" \
    "$LOCAL/auth.php" \
    "$LOCAL/credentials.php" \
    "$LOCAL/handover-lib.php" \
    "$LOCAL/handover.php" \
    "$LOCAL/handover" \
    "$LOCAL/.htaccess" \
    "$REMOTE/"

# Two files from the page's staging period are now dead: /home.html was the
# temporary address the page was developed at, and the first upload left a
# copy of the hero image at the site root instead of in /assets/. Rsync never
# deletes, so remove them by name rather than adding --delete to a directory
# that also holds files this script does not own. `rm -f` keeps this safe to
# run on every deploy.
REMOTE_HOST="${REMOTE%%:*}"
REMOTE_PATH="${REMOTE#*:}"
$SSH_OPTS "$REMOTE_HOST" "rm -f '$REMOTE_PATH/home.html' '$REMOTE_PATH/living-room-hero.jpg'"

# The documentation reader and the documentation itself, published together at
# /docs: the page, the script, the layout and the brand mark, with the whole
# docs/ tree copied beside them. The reader reads those pages from this site as
# they are opened, so a documentation change is published by running this
# script (or the deploy workflow) rather than by pushing to main.
#
# One staging directory keeps `--delete` from treating the reader and the
# documentation as two trees that should replace each other.
echo "Deploying docs-reader/ and docs/ to /docs/..."
DOCS_BUILD="$(mktemp -d)"
trap 'rm -rf "$DOCS_BUILD"' EXIT
cp -R "$LOCAL/docs-reader/." "$DOCS_BUILD/"
cp -R "$LOCAL/docs/." "$DOCS_BUILD/"
rsync -rvz --no-perms --delete -e "$SSH_OPTS" \
    "$DOCS_BUILD/" \
    "$REMOTE/docs/"
rm -rf "$DOCS_BUILD"

# Controller AllSpeak source files, the update tarball and the install pack all
# go into /heat/ — see upload_heat() below. The old root copies are left on the
# server as they are; nothing refreshes them.

# Controller files shipped in BOTH the updater tarball and the bootstrap zip.
# rbr-setup.sh is here so an existing controller can re-run the current
# installer; the updater replaces it but never runs it. VERSION (the deploy
# stamp) is added separately.
CONTROLLER_FILES=(controller.allspeak deviceControl.allspeak simulator.allspeak \
                  diagnose.allspeak zigbee-bridge.py zigbee-pair.py zigbee-mesh.py \
                  rbr-dashboard.py heatlog.py eventlog.py rbr-hostinfo.py journal-export.py dashboard.txt rbr-updater.py \
                  rbr-watchdog.sh heatwatch.py rbr-mapbackup.py rbr-backup.py rbr_mail.py \
                  rbr-restore.py rbr-setup.sh rbr-doctor.py rbr-mail-test.py)

# Versioned controller tarball for the standalone updater (rbr-updater.py).
# Contains the controller runtime files with a VERSION stamp embedded;
# controllers only apply it when the stamp is newer than their local
# .version. Built after the version stamp is final so a --release tarball
# carries the new stamp. See doc/UPDATE-MECHANISM.md.
build_controller_tarball() {
    local BUILD_DIR
    BUILD_DIR="$(mktemp -d)"
    for f in "${CONTROLLER_FILES[@]}"; do
        cp "$LOCAL/$f" "$BUILD_DIR/"
    done
    cp "$LOCAL/version" "$BUILD_DIR/VERSION"
    tar -C "$BUILD_DIR" -czf "$LOCAL/rbr-controller.tar.gz" .
    rm -rf "$BUILD_DIR"
    echo "  → $LOCAL/rbr-controller.tar.gz (version $(cat "$LOCAL/version"))"
}

upload_controller_tarball() {
    echo "Building controller update tarball..."
    build_controller_tarball
}

# Assemble /heat/ locally, then push it as one tree.
#
# The PWA and the controller files share the directory and the sync is
# --delete, so the tree is built in a temp dir first: rsyncing new-ui/ straight
# into /heat/ would delete the controller files already sitting there, and
# rsyncing those back afterwards would then defeat the pruning.
#
# `version` is excluded from the tree sync and uploaded on its own afterwards,
# so a controller mid-check never sees a fresh stamp paired with stale source —
# the guarantee the old script got by uploading /version last.
upload_heat() {
    local BUILD_DIR
    BUILD_DIR="$(mktemp -d)"
    mkdir -p "$BUILD_DIR/heat"
    # The PWA — the only copy on the site now.
    rsync -a "$LOCAL/new-ui/" "$BUILD_DIR/heat/"
    # Controller source and the artifacts fetched from this site.
    cp "$LOCAL/controller.allspeak" \
       "$LOCAL/deviceControl.allspeak" \
       "$LOCAL/simulator.allspeak" \
       "$LOCAL/diagnose.allspeak" \
       "$LOCAL/rbr-doctor.py" \
       "$LOCAL/rbr-controller.tar.gz" \
       "$LOCAL/rbr-controller.zip" \
       "$LOCAL/get-controller.sh" \
       "$BUILD_DIR/heat/"
    echo "Uploading /heat/ (PWA + controller files)..."
    # -p with --chmod, not --no-perms: --chmod has no effect on a file that
    # already exists on the receiver unless permissions are being set. The chmod
    # makes the result deterministic — files 0644, directories 0755 — whatever
    # the sending side happens to hold, so a stray 0640 file cannot leave a page
    # unreadable behind a 403.
    rsync -rz -p --delete --exclude=version --chmod=F644,D755 -e "$SSH_OPTS" \
        "$BUILD_DIR/heat/" "$HEAT/"
    rm -rf "$BUILD_DIR"
}

upload_heat_version() {
    rsync -vz --no-perms -e "$SSH_OPTS" "$LOCAL/version" "$HEAT/"
}

# Bootstrap install pack: the same runtime files plus rbr-setup.sh (so a
# fresh machine can install the services) and the VERSION stamp. Fetched
# by get-controller.sh when setting up a new controller.
build_controller_zip() {
    local BUILD_DIR
    BUILD_DIR="$(mktemp -d)"
    for f in "${CONTROLLER_FILES[@]}"; do
        cp "$LOCAL/$f" "$BUILD_DIR/"
    done
    cp "$LOCAL/version" "$BUILD_DIR/VERSION"
    (cd "$BUILD_DIR" && zip -q "$LOCAL/rbr-controller.zip" \
        "${CONTROLLER_FILES[@]}" VERSION)
    rm -rf "$BUILD_DIR"
    echo "  → $LOCAL/rbr-controller.zip (version $(cat "$LOCAL/version"))"
}

upload_controller_pack() {
    echo "Building controller install pack..."
    build_controller_zip
}

if [[ $RELEASE -eq 1 ]]; then
    # Bump and publish the version stamp. Format YYMMDDHHMM gives multiple
    # releases per day distinct, monotonically-increasing values that
    # compare correctly as integers in rbr-updater.py.
    NEW_VERSION="$(date +%y%m%d%H%M)"
    echo "$NEW_VERSION" > "$LOCAL/version"
    echo "Releasing version $NEW_VERSION..."
    # The tarball/zip are built AFTER the bump so they embed the new stamp,
    # and /heat/version is uploaded after the tree so mid-check controllers
    # never see a new stamp paired with stale .allspeak source.
    upload_controller_tarball
    upload_controller_pack
    upload_heat
    upload_heat_version
    echo "Done. Controllers will pick up version $NEW_VERSION on their next hourly check."
else
    # No version bump: the tarball keeps the last release stamp, so
    # controllers that already have it will skip it. Safe to iterate.
    upload_controller_tarball
    upload_controller_pack
    upload_heat
    echo "Done. Files uploaded; version stamp unchanged. Run with --release to publish to customers."
fi

cat <<'EOF'

Reminders:
- The documentation reader at /docs follows the AllSpeak build pinned at
  /dist/allspeak.js. After a pin, bump the ?v= in docs-reader/index.html as
  well as the one in index.html, or a browser can hold the old runtime.
- The reader's pages are deployed with it, from docs/, so a documentation
  change reaches /docs/ only when this script (or the deploy workflow) runs.
  The page list still comes from docs/README.md, so adding a document means
  adding it to that map as well.
EOF

#!/usr/bin/env bash
# TEMPORARY dev helper until the config manager (manager/) exists: render the config on
# this machine, install it on an already-prepared Pi, restart the services.
#
# Usage: scripts/deploy.sh pi@192.168.2.2
#
# Needs: .venv (scripts/requirements.txt), wifi.passphrase in config/local.json, and a Pi
# prepared as in build/desc.md, with key-based ssh and passwordless sudo.
# No rollback: keeping a last-known-good config and restoring it is the manager's job.
# Restarting hostapd briefly disconnects Wi-Fi clients.
set -euo pipefail
cd "$(dirname "$0")/.."
HOST="${1:?usage: scripts/deploy.sh user@host}"

# 1. Validate and render into build/out/. An invalid config stops here; the Pi is untouched.
.venv/bin/python scripts/render.py

# 2. On the Pi, as root: unpack into a private temp dir, check the new files there, and only
#    then install them, so a file that fails its check never reaches /etc. The files hold the
#    Wi-Fi passphrase, so the temp dir is always removed. File modes (0600 for the passphrase)
#    come from render.py. NetworkManager is NOT restarted: that can drop eth0 and this SSH session.
REMOTE=$(cat << 'EOF'
set -euo pipefail
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
tar -xf - -C "$stage" --no-same-owner
nft -c -f "$stage/etc/nftables.conf"
dnsmasq --test -C "$stage/etc/dnsmasq.d/router.conf"
cd "$stage"
find etc -type f | while read -r f; do
  install -D -m "$(stat -c %a "$f")" "$f" "/$f"
  echo "  installed /$f"
done
sysctl --system > /dev/null
systemctl daemon-reload
systemctl restart hostapd dnsmasq
nft -f /etc/nftables.conf
echo "Done."
EOF
)
# tar reads the files from stdin; the script travels as an argument, quoted by printf %q.
# --no-xattrs: keep macOS file metadata out of the archive (GNU tar on the Pi warns about it).
COPYFILE_DISABLE=1 tar --no-xattrs -C build/out -cf - etc |
  ssh -o BatchMode=yes -o ConnectTimeout=8 "$HOST" "sudo bash -c $(printf %q "$REMOTE")"

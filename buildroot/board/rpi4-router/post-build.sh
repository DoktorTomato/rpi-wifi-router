#!/usr/bin/env bash
set -euo pipefail

TARGET_DIR="${1:?TARGET_DIR is required}"

# 1. Ensure /boot/firmware mountpoint exists (matches manager/paths.py DEFAULT_RESET_FLAG)
install -d -m 0755 "${TARGET_DIR}/boot/firmware"

# 2. Verify required networking binaries and /usr/sbin paths used by templates & units
ensure_usr_sbin() {
    local bin="$1"
    if [ -e "${TARGET_DIR}/usr/sbin/${bin}" ]; then
        return 0
    fi
    if [ -e "${TARGET_DIR}/usr/bin/${bin}" ]; then
        ln -sf "../bin/${bin}" "${TARGET_DIR}/usr/sbin/${bin}"
        return 0
    fi
    echo "ERROR: required binary '${bin}' not found in target rootfs (/usr/sbin or /usr/bin)" >&2
    exit 1
}

for required_bin in nft ip hostapd hostapd_cli dnsmasq nmcli iw rfkill sysctl ss; do
    if [ "${required_bin}" = "nft" ] || [ "${required_bin}" = "ip" ] || \
       [ "${required_bin}" = "hostapd" ] || [ "${required_bin}" = "rfkill" ] || \
       [ "${required_bin}" = "iw" ]; then
        ensure_usr_sbin "${required_bin}"
    else
        if [ ! -e "${TARGET_DIR}/usr/sbin/${required_bin}" ] && [ ! -e "${TARGET_DIR}/usr/bin/${required_bin}" ]; then
            echo "ERROR: required binary '${required_bin}' not found in target rootfs" >&2
            exit 1
        fi
    fi
done

# 3. Verify required systemd unit files exist in target rootfs
for required_unit in \
    NetworkManager.service \
    wpa_supplicant.service \
    hostapd.service \
    dnsmasq.service \
    nftables.service \
    sshd.service \
    rpi-wifi-unblock.service \
    rpi-router-manager.service \
    rpi-router-webui.service; do
    if [ ! -e "${TARGET_DIR}/etc/systemd/system/${required_unit}" ] && \
       [ ! -e "${TARGET_DIR}/usr/lib/systemd/system/${required_unit}" ]; then
        echo "ERROR: required systemd unit '${required_unit}' not found in target rootfs" >&2
        exit 1
    fi
done

# 4. Enable rpi-wifi-unblock.service and ensure manager-owned services start disabled on first boot
install -d -m 0755 "${TARGET_DIR}/etc/systemd/system/multi-user.target.wants"
ln -sf /etc/systemd/system/rpi-wifi-unblock.service \
    "${TARGET_DIR}/etc/systemd/system/multi-user.target.wants/rpi-wifi-unblock.service"

for unit in hostapd.service dnsmasq.service nftables.service; do
    rm -f "${TARGET_DIR}/etc/systemd/system/multi-user.target.wants/${unit}"
    rm -f "${TARGET_DIR}/etc/systemd/system/sysinit.target.wants/${unit}"
done

# 4. Configure SSH access and optional root password from build-time environment variables
SSHD_CONFIG="${TARGET_DIR}/etc/ssh/sshd_config"
SSHD_DROPIN_DIR="${TARGET_DIR}/etc/ssh/sshd_config.d"
SSHD_DROPIN="${SSHD_DROPIN_DIR}/10-rpi-router.conf"

if [ -f "${SSHD_CONFIG}" ]; then
    install -d -m 0755 "${SSHD_DROPIN_DIR}"
    if ! grep -q '^Include /etc/ssh/sshd_config\.d/\*\.conf' "${SSHD_CONFIG}"; then
        tmp_sshd="$(mktemp)"
        printf 'Include /etc/ssh/sshd_config.d/*.conf\n\n' > "${tmp_sshd}"
        cat "${SSHD_CONFIG}" >> "${tmp_sshd}"
        mv "${tmp_sshd}" "${SSHD_CONFIG}"
        chmod 0600 "${SSHD_CONFIG}"
    fi
fi

HAS_SSH_KEYS=0
if [ -n "${SSH_AUTHORIZED_KEYS:-}" ]; then
    install -d -m 0700 "${TARGET_DIR}/root/.ssh"
    if [ -f "${SSH_AUTHORIZED_KEYS}" ]; then
        install -m 0600 "${SSH_AUTHORIZED_KEYS}" "${TARGET_DIR}/root/.ssh/authorized_keys"
    else
        printf '%s\n' "${SSH_AUTHORIZED_KEYS}" > "${TARGET_DIR}/root/.ssh/authorized_keys"
        chmod 0600 "${TARGET_DIR}/root/.ssh/authorized_keys"
    fi
    HAS_SSH_KEYS=1
    echo ">>> Installed build-time SSH authorized_keys for root"
fi

HAS_ROOT_PASSWORD=0
if [ -n "${ROOT_PASSWORD:-}" ]; then
    if ! command -v openssl >/dev/null 2>&1; then
        echo "ERROR: openssl is required on the build host to hash ROOT_PASSWORD" >&2
        exit 1
    fi
    HASHED_PW="$(printf '%s' "${ROOT_PASSWORD}" | openssl passwd -6 -stdin)"
    python3 - "${TARGET_DIR}/etc/shadow" "${HASHED_PW}" <<'PY'
import sys
from pathlib import Path

shadow_path = Path(sys.argv[1])
hashed = sys.argv[2]
lines = shadow_path.read_text(encoding="utf-8").splitlines()
out = []
replaced = False
for line in lines:
    if line.startswith("root:"):
        parts = line.split(":")
        parts[1] = hashed
        out.append(":".join(parts))
        replaced = True
    else:
        out.append(line)
if not replaced:
    raise SystemExit("root entry not found in /etc/shadow")
shadow_path.write_text("\n".join(out) + "\n", encoding="utf-8")
PY
    chmod 0600 "${TARGET_DIR}/etc/shadow"
    HAS_ROOT_PASSWORD=1
    echo ">>> Configured build-time root password hash in /etc/shadow"
fi

if [ -f "${SSHD_CONFIG}" ]; then
    if [ "${HAS_SSH_KEYS}" -eq 1 ] && [ "${ALLOW_SSH_PASSWORD:-0}" != "1" ]; then
        cat > "${SSHD_DROPIN}" <<'EOF'
# Managed by buildroot post-build.sh (key-based root SSH enabled, password auth disabled)
PermitRootLogin prohibit-password
PubkeyAuthentication yes
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitEmptyPasswords no
EOF
    elif [ "${HAS_ROOT_PASSWORD}" -eq 1 ]; then
        cat > "${SSHD_DROPIN}" <<'EOF'
# Managed by buildroot post-build.sh (explicit ROOT_PASSWORD configured)
PermitRootLogin yes
PubkeyAuthentication yes
PasswordAuthentication yes
PermitEmptyPasswords no
EOF
    else
        cat > "${SSHD_DROPIN}" <<'EOF'
# Managed by buildroot post-build.sh (safe default: no SSH keys or root password provided)
PermitRootLogin prohibit-password
PubkeyAuthentication yes
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitEmptyPasswords no
EOF
        echo ">>> NOTE: Neither SSH_AUTHORIZED_KEYS nor ROOT_PASSWORD was set."
        echo ">>> SSH password login is disabled by default; Web UI and UART serial remain available."
    fi
    chmod 0644 "${SSHD_DROPIN}"
fi

# 6. Replace Buildroot's dangling /etc/resolv.conf -> ../tmp/resolv.conf symlink
#    with a regular file so NetworkManager (rc-manager=file) populates WAN DNS for dnsmasq.
rm -f "${TARGET_DIR}/etc/resolv.conf"
: > "${TARGET_DIR}/etc/resolv.conf"
chmod 0644 "${TARGET_DIR}/etc/resolv.conf"

# 7. Remove empty default /etc/hostapd.conf if upstream installed one; manager renders it on boot
rm -f "${TARGET_DIR}/etc/hostapd.conf"

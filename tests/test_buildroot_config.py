"""Contract and sanity tests for the Buildroot RPi 4 image builder."""
from __future__ import annotations

import re
from pathlib import Path

from manager.adapters.linux import DNSMASQ_LEASES_PATH
from manager.paths import DEFAULT_RESET_FLAG

REPO_ROOT = Path(__file__).resolve().parent.parent
BR_ROOT = REPO_ROOT / "buildroot"
BOARD_DIR = BR_ROOT / "board" / "rpi4-router"
OVERLAY_DIR = BOARD_DIR / "rootfs_overlay"
DEFCONFIG_PATH = BR_ROOT / "configs" / "rpi4_router_defconfig"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_external_tree_metadata_and_pinned_version():
    desc = _read(BR_ROOT / "external.desc")
    assert "name: RPI_WIFI_ROUTER" in desc

    version_env = _read(BR_ROOT / "version.env")
    ver_match = re.search(r'^BUILDROOT_VERSION="([^"]+)"', version_env, re.MULTILINE)
    assert ver_match and ver_match.group(1).startswith("2025.02")

    sha_match = re.search(r'^BUILDROOT_SHA256="([0-9a-f]{64})"', version_env, re.MULTILINE)
    assert sha_match, "BUILDROOT_SHA256 must be pinned to a 64-char hex SHA-256 checksum"


def test_defconfig_enables_required_router_stack():
    cfg = _read(DEFCONFIG_PATH)

    required = [
        "BR2_aarch64=y",
        "BR2_TOOLCHAIN_EXTERNAL_ARM_AARCH64=y",
        "BR2_INIT_SYSTEMD=y",
        "BR2_LINUX_KERNEL=y",
        "BR2_PACKAGE_RPI_FIRMWARE=y",
        "BR2_PACKAGE_RPI_FIRMWARE_INSTALL_DTB_OVERLAYS=y",
        "BR2_PACKAGE_LINUX_FIRMWARE=y",
        "BR2_PACKAGE_LINUX_FIRMWARE_BRCM_BCM43XXX=y",
        "BR2_PACKAGE_WIRELESS_REGDB=y",
        "BR2_PACKAGE_IPROUTE2=y",
        "BR2_PACKAGE_PROCPS_NG=y",
        "BR2_PACKAGE_UTIL_LINUX_RFKILL=y",
        "BR2_PACKAGE_NETWORK_MANAGER=y",
        "BR2_PACKAGE_NETWORK_MANAGER_CLI=y",
        "BR2_PACKAGE_HOSTAPD=y",
        "BR2_PACKAGE_DNSMASQ=y",
        "BR2_PACKAGE_JANSSON=y",
        "BR2_PACKAGE_NFTABLES=y",
        "BR2_PACKAGE_IW=y",
        "BR2_PACKAGE_LIBCURL_CURL=y",
        "BR2_PACKAGE_OPENSSH=y",
        "BR2_PACKAGE_PYTHON3=y",
        "BR2_PACKAGE_PYTHON3_SQLITE=y",
        "BR2_PACKAGE_PYTHON3_SSL=y",
        "BR2_PACKAGE_PYTHON_JINJA2=y",
        "BR2_PACKAGE_PYTHON_JSONSCHEMA=y",
        "BR2_PACKAGE_PYTHON_FASTAPI=y",
        "BR2_PACKAGE_PYTHON_UVICORN=y",
        "BR2_PACKAGE_PYTHON_PYDANTIC=y",
        "BR2_PACKAGE_RPI_WIFI_ROUTER=y",
        "BR2_TARGET_ROOTFS_EXT2_4=y",
    ]
    for line in required:
        assert line in cfg, f"missing {line} in {DEFCONFIG_PATH}"

    assert "# BR2_PACKAGE_SYSTEMD_NETWORKD is not set" in cfg
    assert "# BR2_PACKAGE_SYSTEMD_RESOLVED is not set" in cfg


def test_boot_and_mount_alignment_with_manager():
    cmdline = _read(BOARD_DIR / "cmdline.txt")
    assert "net.ifnames=0" in cmdline, "eth0/wlan0 naming requires net.ifnames=0 under systemd"
    assert "root=/dev/mmcblk0p2" in cmdline

    config_txt = _read(BOARD_DIR / "config.txt")
    assert "arm_64bit=1" in config_txt
    assert "enable_uart=1" in config_txt

    fstab = _read(OVERLAY_DIR / "etc" / "fstab")
    boot_mount = str(DEFAULT_RESET_FLAG.parent.as_posix())
    assert boot_mount in fstab, f"fstab must mount FAT boot partition at {boot_mount}"


def test_service_overlays_align_with_manager_adapters():
    dnsmasq_conf = _read(OVERLAY_DIR / "etc" / "dnsmasq.conf")
    assert "conf-dir=/etc/dnsmasq.d/" in dnsmasq_conf
    assert f"dhcp-leasefile={DNSMASQ_LEASES_PATH.as_posix()}" in dnsmasq_conf

    dnsmasq_unit = _read(OVERLAY_DIR / "etc" / "systemd" / "system" / "dnsmasq.service")
    assert "ExecStart=/usr/sbin/dnsmasq --keep-in-foreground" in dnsmasq_unit
    assert "--user=dnsmasq" in dnsmasq_unit
    assert "ExecReload=/bin/kill -HUP $MAINPID" in dnsmasq_unit

    dnsmasq_tmpfiles = _read(OVERLAY_DIR / "etc" / "tmpfiles.d" / "dnsmasq.conf")
    assert "/var/lib/misc" in dnsmasq_tmpfiles and "dnsmasq" in dnsmasq_tmpfiles

    hostapd_unit = _read(OVERLAY_DIR / "etc" / "systemd" / "system" / "hostapd.service")
    assert "EnvironmentFile=-/etc/default/hostapd" in hostapd_unit
    assert "Type=forking" in hostapd_unit
    assert "/usr/sbin/hostapd -B" in hostapd_unit
    assert "/usr/sbin/iw dev wlan0 set power_save off" in hostapd_unit

    nm_conf = _read(OVERLAY_DIR / "etc" / "NetworkManager" / "NetworkManager.conf")
    assert "rc-manager=file" in nm_conf

    brcm_modprobe = _read(OVERLAY_DIR / "etc" / "modprobe.d" / "brcmfmac.conf")
    assert "roamoff=1" in brcm_modprobe
    assert "feature_disable=0x82000" in brcm_modprobe

    post_build = _read(BOARD_DIR / "post-build.sh")
    assert 'rm -f "${TARGET_DIR}/etc/resolv.conf"' in post_build

    nft_unit = _read(OVERLAY_DIR / "etc" / "systemd" / "system" / "nftables.service")
    assert "ExecStart=/usr/sbin/nft -f /etc/nftables.conf" in nft_unit

    preset = _read(OVERLAY_DIR / "etc" / "systemd" / "system-preset" / "50-rpi-router.preset")
    assert "enable rpi-router-manager.service" in preset
    assert "enable rpi-router-webui.service" in preset
    assert "disable hostapd.service" in preset
    assert "disable dnsmasq.service" in preset
    assert "disable nftables.service" in preset


def test_users_table_and_package_mk_align_with_systemd_units():
    users = _read(BOARD_DIR / "users.txt")
    assert re.search(r"^router-web\s+", users, re.MULTILINE)
    assert re.search(r"^dnsmasq\s+", users, re.MULTILINE)

    linux_frag = _read(BOARD_DIR / "linux.fragment")
    assert "CONFIG_NF_TABLES_ARP=y" in linux_frag
    assert "CONFIG_NFT_FIB_INET=y" in linux_frag

    pkg_mk = _read(BR_ROOT / "package" / "rpi-wifi-router" / "rpi-wifi-router.mk")
    assert "RPI_WIFI_ROUTER_SOURCE =" in pkg_mk
    assert "/opt/rpi-wifi-router" in pkg_mk
    assert "/usr/bin/python3" in pkg_mk
    assert "webui/static/index.html" in pkg_mk

    # Ensure repo's RPi OS .venv systemd units were not broken
    mgr_unit = _read(REPO_ROOT / "system" / "rpi-router-manager.service")
    web_unit = _read(REPO_ROOT / "system" / "rpi-router-webui.service")
    assert ".venv/bin/python" in mgr_unit
    assert ".venv/bin/python" in web_unit


def test_shell_scripts_use_lf_line_endings():
    shell_files = [
        REPO_ROOT / "scripts" / "build-image.sh",
        BOARD_DIR / "post-build.sh",
        BOARD_DIR / "post-image.sh",
        BR_ROOT / "version.env",
        DEFCONFIG_PATH,
    ]
    for path in shell_files:
        raw = path.read_bytes()
        assert b"\r\n" not in raw, f"{path} contains CRLF line endings"

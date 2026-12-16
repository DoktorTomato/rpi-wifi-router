#!/usr/bin/env bash
set -euo pipefail

BINARIES_DIR="${1:?BINARIES_DIR is required}"
BOARD_DIR="$(dirname "$0")"
GENIMAGE_CFG="${BOARD_DIR}/genimage-rpi4-router.cfg"
GENIMAGE_TMP="${BUILD_DIR}/genimage.tmp"

# Install router-specific Raspberry Pi 4 boot configuration (net.ifnames=0, UART, 64-bit)
install -d -m 0755 "${BINARIES_DIR}/rpi-firmware"
install -m 0644 "${BOARD_DIR}/config.txt" "${BINARIES_DIR}/rpi-firmware/config.txt"
install -m 0644 "${BOARD_DIR}/cmdline.txt" "${BINARIES_DIR}/rpi-firmware/cmdline.txt"

# Use an empty rootpath so genimage does not duplicate the 512 MB TARGET_DIR unnecessarily;
# rootfs.ext4 is already pre-built in BINARIES_DIR.
ROOTPATH_TMP="$(mktemp -d)"
trap 'rm -rf "${ROOTPATH_TMP}"' EXIT

rm -rf "${GENIMAGE_TMP}"
genimage \
    --rootpath "${ROOTPATH_TMP}" \
    --tmppath "${GENIMAGE_TMP}" \
    --inputpath "${BINARIES_DIR}" \
    --outputpath "${BINARIES_DIR}" \
    --config "${GENIMAGE_CFG}"

echo ">>> Generated flashable SD card image: ${BINARIES_DIR}/sdcard.img"

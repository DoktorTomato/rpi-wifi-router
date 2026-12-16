#!/usr/bin/env bash
# Automated Buildroot firmware image builder for Raspberry Pi 4 Wi-Fi Router.
#
# Runs natively on Linux / WSL2 (on a native Linux filesystem) or inside Docker
# (--docker) from Windows, macOS, or Linux.
#
# Examples:
#   scripts/build-image.sh --docker --check-config
#   SSH_AUTHORIZED_KEYS="$HOME/.ssh/id_ed25519.pub" scripts/build-image.sh --docker
#   scripts/build-image.sh --check-config
#   scripts/build-image.sh --rebuild-app
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
BR_EXTERNAL="${REPO_DIR}/buildroot"

# shellcheck source=../buildroot/version.env
source "${BR_EXTERNAL}/version.env"

DEFCONFIG_NAME="rpi4_router_defconfig"
DOCKER_IMAGE="${DOCKER_IMAGE:-rpi-wifi-router-builder:2025.02}"

USE_DOCKER=0
CHECK_CONFIG=0
SKIP_UI_BUILD=0
REBUILD_APP=0
RUN_MENUCONFIG=0
NO_COMPRESS=0
WORK_DIR="${RPI_BR_WORK_DIR:-}"
OUTPUT_DIR="${REPO_DIR}/dist"
IMAGE_BASENAME="${IMAGE_BASENAME:-rpi4-router-sdcard}"

usage() {
    cat <<'EOF'
Usage: scripts/build-image.sh [OPTIONS]

Options:
  --docker             Build inside the pinned Docker builder container (uses Linux volumes)
  --check-config       Validate defconfig resolution & required symbols without compiling
  --skip-ui-build      Reuse existing webui/static/ instead of running npm ci && npm run build
  --rebuild-app        Fast incremental rebuild of rpi-wifi-router package + image
  --menuconfig         Launch interactive Buildroot menuconfig
  --no-compress        Keep raw sdcard.img only (skip .img.xz compression)
  --work-dir DIR       Linux working directory for Buildroot src/dl/out (must be on ext4/Linux FS)
  --output-dir DIR     Directory for final image artifacts (default: ./dist)
  --image-name NAME    Base filename for artifacts (default: rpi4-router-sdcard)
  -h, --help           Show this help

Environment variables:
  SSH_AUTHORIZED_KEYS  Path to an SSH public key file or raw public key text for root login
  ROOT_PASSWORD        Optional build-time root password (hashed via SHA-512)
  ALLOW_SSH_PASSWORD   Set to 1 to keep SSH password auth enabled alongside SSH keys
  BR2_JLEVEL           Parallel build jobs (defaults to nproc)
EOF
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --docker) USE_DOCKER=1 ;;
        --check-config|--validate-only) CHECK_CONFIG=1 ;;
        --skip-ui-build) SKIP_UI_BUILD=1 ;;
        --rebuild-app) REBUILD_APP=1 ;;
        --menuconfig) RUN_MENUCONFIG=1 ;;
        --no-compress) NO_COMPRESS=1 ;;
        --work-dir)
            shift
            WORK_DIR="${1:?--work-dir requires a path}"
            ;;
        --output-dir)
            shift
            OUTPUT_DIR="${1:?--output-dir requires a path}"
            ;;
        --image-name)
            shift
            IMAGE_BASENAME="${1:?--image-name requires a value}"
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "ERROR: unknown argument: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
    shift
done

# --- Docker wrapper mode ---
if [ "${USE_DOCKER}" -eq 1 ] && [ "${RPI_BR_IN_DOCKER:-0}" != "1" ]; then
    if ! command -v docker >/dev/null 2>&1; then
        echo "ERROR: docker is not installed or not in PATH." >&2
        exit 1
    fi

    echo ">>> Building Docker builder image (${DOCKER_IMAGE})..."
    docker build -t "${DOCKER_IMAGE}" -f "${BR_EXTERNAL}/docker/Dockerfile" "${BR_EXTERNAL}/docker"

    docker volume create rpi-router-br-src >/dev/null
    docker volume create rpi-router-br-dl >/dev/null
    docker volume create rpi-router-br-out >/dev/null
    docker volume create rpi-router-br-ui >/dev/null

    DOCKER_ENV_ARGS=()
    if [ -n "${SSH_AUTHORIZED_KEYS:-}" ]; then
        if [ -f "${SSH_AUTHORIZED_KEYS}" ]; then
            SSH_KEY_CONTENT="$(cat "${SSH_AUTHORIZED_KEYS}")"
            DOCKER_ENV_ARGS+=(-e "SSH_AUTHORIZED_KEYS=${SSH_KEY_CONTENT}")
        else
            DOCKER_ENV_ARGS+=(-e "SSH_AUTHORIZED_KEYS=${SSH_AUTHORIZED_KEYS}")
        fi
    fi
    for var in ROOT_PASSWORD ALLOW_SSH_PASSWORD BR2_JLEVEL IMAGE_BASENAME; do
        if [ -n "${!var:-}" ]; then
            DOCKER_ENV_ARGS+=(-e "${var}=${!var}")
        fi
    done

    INNER_ARGS=(--work-dir /br --output-dir /workspace/dist --image-name "${IMAGE_BASENAME}")
    [ "${CHECK_CONFIG}" -eq 1 ] && INNER_ARGS+=(--check-config)
    [ "${SKIP_UI_BUILD}" -eq 1 ] && INNER_ARGS+=(--skip-ui-build)
    [ "${REBUILD_APP}" -eq 1 ] && INNER_ARGS+=(--rebuild-app)
    [ "${RUN_MENUCONFIG}" -eq 1 ] && INNER_ARGS+=(--menuconfig)
    [ "${NO_COMPRESS}" -eq 1 ] && INNER_ARGS+=(--no-compress)

    TTY_ARGS=()
    if [ "${RUN_MENUCONFIG}" -eq 1 ] && [ -t 0 ] && [ -t 1 ]; then
        TTY_ARGS=(-it)
    fi

    # Fix volume ownership once if Docker created fresh root-owned named volumes
    docker run --rm --user root \
        -v rpi-router-br-src:/br/src \
        -v rpi-router-br-dl:/br/dl \
        -v rpi-router-br-out:/br/out \
        -v rpi-router-br-ui:/br/ui-build \
        "${DOCKER_IMAGE}" \
        chown -R builder:builder /br/src /br/dl /br/out /br/ui-build

    echo ">>> Running Buildroot inside Docker..."
    exec docker run --rm "${TTY_ARGS[@]}" \
        -v "${REPO_DIR}:/workspace" \
        -v rpi-router-br-src:/br/src \
        -v rpi-router-br-dl:/br/dl \
        -v rpi-router-br-out:/br/out \
        -v rpi-router-br-ui:/br/ui-build \
        "${DOCKER_ENV_ARGS[@]}" \
        "${DOCKER_IMAGE}" \
        bash /workspace/scripts/build-image.sh "${INNER_ARGS[@]}"
fi

# --- Native Linux / Inside-Docker execution ---
if [ -z "${WORK_DIR}" ]; then
    if [ "${RPI_BR_IN_DOCKER:-0}" = "1" ]; then
        WORK_DIR="/br"
    else
        WORK_DIR="${REPO_DIR}/.buildroot-work"
    fi
fi

# Warn/fail if running directly on a Windows NTFS mount inside WSL2 (/mnt/c/...)
case "${WORK_DIR}" in
    /mnt/[a-zA-Z]/*)
        echo "ERROR: WORK_DIR (${WORK_DIR}) is on a Windows mount (/mnt/...)." >&2
        echo "Buildroot requires a native Linux filesystem (e.g. --work-dir \"\$HOME/rpi-br-work\" or --docker)." >&2
        exit 1
        ;;
esac

SRC_ROOT="${WORK_DIR}/src"
DL_DIR="${WORK_DIR}/dl"
OUT_DIR="${WORK_DIR}/out"
UI_STAGE="${WORK_DIR}/ui-build"
BR_DIR="${SRC_ROOT}/buildroot-${BUILDROOT_VERSION}"
TARBALL="${DL_DIR}/buildroot-${BUILDROOT_VERSION}.tar.xz"

mkdir -p "${SRC_ROOT}" "${DL_DIR}" "${OUT_DIR}" "${UI_STAGE}"

# 1. Build React Web UI frontend into webui/static/ using a clean Linux staging copy
build_frontend() {
    if [ "${SKIP_UI_BUILD}" -eq 1 ]; then
        if [ ! -f "${REPO_DIR}/webui/static/index.html" ]; then
            echo "ERROR: --skip-ui-build specified, but ${REPO_DIR}/webui/static/index.html is missing." >&2
            exit 1
        fi
        echo ">>> Reusing existing webui/static/ bundle (--skip-ui-build)"
        return 0
    fi

    if ! command -v npm >/dev/null 2>&1; then
        echo "ERROR: npm is not installed. Install Node.js 18+/22+ or pass --skip-ui-build." >&2
        exit 1
    fi

    echo ">>> Building Web UI frontend in Linux staging directory..."
    mkdir -p "${UI_STAGE}/frontend"
    rsync -a --delete \
        --exclude node_modules \
        --exclude .vite \
        "${REPO_DIR}/webui/frontend/" "${UI_STAGE}/frontend/"

    (
        cd "${UI_STAGE}/frontend"
        npm ci --no-audit --no-fund
        npm run build
    )

    mkdir -p "${REPO_DIR}/webui/static"
    rsync -a --delete "${UI_STAGE}/static/" "${REPO_DIR}/webui/static/"
    echo ">>> Frontend built into ${REPO_DIR}/webui/static/"
}

# 2. Fetch and verify pinned Buildroot LTS tarball
fetch_buildroot() {
    if [ ! -f "${TARBALL}" ]; then
        echo ">>> Downloading Buildroot ${BUILDROOT_VERSION} from ${BUILDROOT_URL}..."
        curl -fL --retry 3 --retry-delay 5 -o "${TARBALL}.tmp" "${BUILDROOT_URL}"
        mv "${TARBALL}.tmp" "${TARBALL}"
    fi

    if [ -n "${BUILDROOT_SHA256:-}" ]; then
        echo ">>> Verifying SHA-256 checksum of buildroot-${BUILDROOT_VERSION}.tar.xz..."
        echo "${BUILDROOT_SHA256}  ${TARBALL}" | sha256sum -c -
    else
        echo ">>> WARNING: BUILDROOT_SHA256 is unset in buildroot/version.env; skipping checksum verification." >&2
    fi

    if [ ! -f "${BR_DIR}/Makefile" ]; then
        echo ">>> Extracting buildroot-${BUILDROOT_VERSION}.tar.xz..."
        rm -rf "${BR_DIR}"
        tar -xf "${TARBALL}" -C "${SRC_ROOT}"
    fi
}

# 3. Validate that all mandatory config symbols resolved cleanly in .config
validate_config() {
    local dotconfig="${OUT_DIR}/.config"
    local required_symbols=(
        BR2_aarch64
        BR2_INIT_SYSTEMD
        BR2_TOOLCHAIN_EXTERNAL_ARM_AARCH64
        BR2_LINUX_KERNEL
        BR2_PACKAGE_RPI_FIRMWARE
        BR2_PACKAGE_RPI_FIRMWARE_INSTALL_DTB_OVERLAYS
        BR2_PACKAGE_LINUX_FIRMWARE_BRCM_BCM43XXX
        BR2_PACKAGE_WIRELESS_REGDB
        BR2_PACKAGE_IPROUTE2
        BR2_PACKAGE_PROCPS_NG
        BR2_PACKAGE_UTIL_LINUX_RFKILL
        BR2_PACKAGE_NETWORK_MANAGER
        BR2_PACKAGE_NETWORK_MANAGER_CLI
        BR2_PACKAGE_HOSTAPD
        BR2_PACKAGE_DNSMASQ
        BR2_PACKAGE_JANSSON
        BR2_PACKAGE_NFTABLES
        BR2_PACKAGE_IW
        BR2_PACKAGE_LIBCURL_CURL
        BR2_PACKAGE_OPENSSH
        BR2_PACKAGE_PYTHON3
        BR2_PACKAGE_PYTHON3_SQLITE
        BR2_PACKAGE_PYTHON3_SSL
        BR2_PACKAGE_PYTHON_JINJA2
        BR2_PACKAGE_PYTHON_JSONSCHEMA
        BR2_PACKAGE_PYTHON_FASTAPI
        BR2_PACKAGE_PYTHON_UVICORN
        BR2_PACKAGE_PYTHON_PYDANTIC
        BR2_PACKAGE_RPI_WIFI_ROUTER
        BR2_TARGET_ROOTFS_EXT2_4
    )
    local forbidden_symbols=(
        BR2_PACKAGE_SYSTEMD_NETWORKD
        BR2_PACKAGE_SYSTEMD_RESOLVED
    )

    local failed=0
    for sym in "${required_symbols[@]}"; do
        if ! grep -q "^${sym}=y$" "${dotconfig}"; then
            echo "ERROR: required Buildroot option not enabled after defconfig resolution: ${sym}" >&2
            failed=1
        fi
    done
    for sym in "${forbidden_symbols[@]}"; do
        if grep -q "^${sym}=y$" "${dotconfig}"; then
            echo "ERROR: conflicting Buildroot option unexpectedly enabled: ${sym}" >&2
            failed=1
        fi
    done
    if [ "${failed}" -ne 0 ]; then
        exit 1
    fi
    echo ">>> All ${#required_symbols[@]} required Buildroot config symbols verified cleanly."
}

MAKE_COMMON=(
    -C "${BR_DIR}"
    "O=${OUT_DIR}"
    "BR2_EXTERNAL=${BR_EXTERNAL}"
    "BR2_DL_DIR=${DL_DIR}"
)

if [ -n "${BR2_JLEVEL:-}" ]; then
    MAKE_COMMON+=("BR2_JLEVEL=${BR2_JLEVEL}")
fi

# Strip Windows PATH entries if running under WSL2 (spaces/parens in /mnt/c PATH break Buildroot)
if grep -qi microsoft /proc/version 2>/dev/null; then
    PATH="$(printf '%s' "${PATH}" | tr ':' '\n' | grep -v '^/mnt/' | paste -sd ':' -)"
    export PATH
fi

# Ensure board hook scripts are executable even when checked out on Windows without +x mode
chmod +x \
    "${BR_EXTERNAL}/board/rpi4-router/post-build.sh" \
    "${BR_EXTERNAL}/board/rpi4-router/post-image.sh"

fetch_buildroot

if [ "${RUN_MENUCONFIG}" -eq 1 ]; then
    if [ ! -f "${OUT_DIR}/.config" ]; then
        make "${MAKE_COMMON[@]}" "${DEFCONFIG_NAME}"
    fi
    make "${MAKE_COMMON[@]}" menuconfig
    echo ">>> To save changes back to ${DEFCONFIG_NAME}, run:"
    echo "    make -C ${BR_DIR} O=${OUT_DIR} BR2_EXTERNAL=${BR_EXTERNAL} savedefconfig"
    exit 0
fi

build_frontend

echo ">>> Applying ${DEFCONFIG_NAME}..."
make "${MAKE_COMMON[@]}" "${DEFCONFIG_NAME}"
validate_config
make "${MAKE_COMMON[@]}" rpi-wifi-router-show-depends >/dev/null

if [ "${CHECK_CONFIG}" -eq 1 ]; then
    echo ">>> Configuration validation succeeded (--check-config)."
    exit 0
fi

if [ "${REBUILD_APP}" -eq 1 ]; then
    echo ">>> Rebuilding rpi-wifi-router package and regenerating image..."
    make "${MAKE_COMMON[@]}" rpi-wifi-router-rebuild
fi

echo ">>> Building Buildroot firmware image (this may take 30-60+ minutes on a cold build)..."
make "${MAKE_COMMON[@]}"

IMG_SRC="${OUT_DIR}/images/sdcard.img"
if [ ! -f "${IMG_SRC}" ]; then
    echo "ERROR: expected output image not found: ${IMG_SRC}" >&2
    exit 1
fi

mkdir -p "${OUTPUT_DIR}"
cp -f "${IMG_SRC}" "${OUTPUT_DIR}/${IMAGE_BASENAME}.img"
(
    cd "${OUTPUT_DIR}"
    sha256sum "${IMAGE_BASENAME}.img" > "${IMAGE_BASENAME}.img.sha256"
)

if [ "${NO_COMPRESS}" -eq 0 ]; then
    echo ">>> Compressing image to ${OUTPUT_DIR}/${IMAGE_BASENAME}.img.xz..."
    xz -T0 -6 -k -f "${OUTPUT_DIR}/${IMAGE_BASENAME}.img"
    (
        cd "${OUTPUT_DIR}"
        sha256sum "${IMAGE_BASENAME}.img.xz" > "${IMAGE_BASENAME}.img.xz.sha256"
    )
    echo ">>> Build complete! Flashable artifact: ${OUTPUT_DIR}/${IMAGE_BASENAME}.img.xz"
else
    echo ">>> Build complete! Flashable artifact: ${OUTPUT_DIR}/${IMAGE_BASENAME}.img"
fi

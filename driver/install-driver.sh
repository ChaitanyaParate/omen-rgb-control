#!/usr/bin/env bash
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
    echo "Error: Please run as root (e.g., sudo ./driver/install-driver.sh)" >&2
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODNAME="hp-wmi-rgb"
MODVER="1.0.0"
SRC_DEST="/usr/src/${MODNAME}-${MODVER}"
KVER="$(uname -r)"

if ! command -v dkms >/dev/null 2>&1; then
    echo "Error: dkms is not installed. Install it with: sudo apt install dkms" >&2
    exit 1
fi

if [[ ! -d "/lib/modules/${KVER}/build" ]]; then
    echo "Error: Kernel headers not found at /lib/modules/${KVER}/build" >&2
    echo "Install them with: sudo apt install linux-headers-${KVER}" >&2
    exit 1
fi

echo "=== Installing ${MODNAME}/${MODVER} companion RGB driver (DKMS) ==="
echo "Note: hp-wmi-extended (hp-wmi-patched) will NOT be modified."

# Remove any previous installation of hp-wmi-rgb/1.0.0
if dkms status -m "${MODNAME}" -v "${MODVER}" 2>/dev/null | grep -q "${MODNAME}"; then
    echo "[1/5] Removing existing ${MODNAME}/${MODVER} from DKMS..."
    dkms remove -m "${MODNAME}" -v "${MODVER}" --all || true
fi
rm -rf "${SRC_DEST}"

# Copy source files to /usr/src
echo "[2/5] Copying driver source to ${SRC_DEST}..."
mkdir -p "${SRC_DEST}"
cp "${SCRIPT_DIR}/hp-wmi-rgb.c" "${SCRIPT_DIR}/Makefile" "${SCRIPT_DIR}/dkms.conf" "${SRC_DEST}/"

# Build and install via DKMS
echo "[3/5] Building and installing ${MODNAME}/${MODVER} via DKMS..."
dkms add -m "${MODNAME}" -v "${MODVER}"
dkms build -m "${MODNAME}" -v "${MODVER}"
dkms install -m "${MODNAME}" -v "${MODVER}" --force

# Configure autoload on boot
echo "[4/5] Enabling autoload via /etc/modules-load.d/${MODNAME}.conf..."
echo "${MODNAME}" > "/etc/modules-load.d/${MODNAME}.conf"

# Load module now
echo "[5/5] Loading ${MODNAME} and refreshing LED udev permissions..."
modprobe -r "${MODNAME}" 2>/dev/null || true
modprobe "${MODNAME}"

udevadm trigger --subsystem-match=leds 2>/dev/null || true
if [[ -f /etc/udev/rules.d/99-omen-rgb.rules ]]; then
    chmod 0666 /sys/class/leds/hp::kbd_zoned_backlight-*/brightness /sys/class/leds/hp::kbd_zoned_backlight-*/multi_intensity 2>/dev/null || true
fi

echo ""
echo "DKMS status:"
dkms status
echo ""
echo "Detected keyboard RGB LED nodes:"
ls -la /sys/class/leds/hp::kbd_zoned_backlight-* 2>/dev/null || echo "  (none found — check dmesg | grep hp_wmi_rgb)"
echo ""
echo "Done! You can now run: python3 main.py"

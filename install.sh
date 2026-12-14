#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RULES_SRC="${SCRIPT_DIR}/data/99-omen-rgb.rules"
RULES_DEST="/etc/udev/rules.d/99-omen-rgb.rules"

ICON_SRC="${SCRIPT_DIR}/data/omen-rgb-control.svg"
ICON_DIR="${HOME}/.local/share/icons/hicolor/scalable/apps"
ICON_DEST="${ICON_DIR}/omen-rgb-control.svg"

DESKTOP_IN="${SCRIPT_DIR}/data/omen-rgb-control.desktop.in"
APPS_DIR="${HOME}/.local/share/applications"
DESKTOP_DEST="${APPS_DIR}/omen-rgb-control.desktop"

AUTOSTART_DIR="${HOME}/.config/autostart"
AUTOSTART_DEST="${AUTOSTART_DIR}/omen-rgb-restore.desktop"

echo "=== OMEN RGB Control Installer ==="
echo "Project directory: ${SCRIPT_DIR}"
echo ""

# 1. Install required GUI runtime dependency (PyGObject Cairo bindings)
echo "[1/4] Installing required dependency (python3-gi-cairo) (requires sudo)..."
sudo apt update && sudo apt install -y python3-gi-cairo

# 2. Install udev rule for passwordless RGB control
echo "[2/4] Installing udev rule to ${RULES_DEST} (requires sudo)..."
sudo cp "${RULES_SRC}" "${RULES_DEST}"
sudo chmod 0644 "${RULES_DEST}"
sudo udevadm control --reload-rules
sudo chmod 0666 /sys/class/leds/hp::kbd_zoned_backlight-*/brightness /sys/class/leds/hp::kbd_zoned_backlight-*/multi_intensity 2>/dev/null || true

# 3. Install desktop launcher & icon
echo "[3/4] Installing desktop entry and icon for current user..."
mkdir -p "${ICON_DIR}" "${APPS_DIR}"
cp "${ICON_SRC}" "${ICON_DEST}"
sed "s|@EXEC_PATH@|python3 ${SCRIPT_DIR}/main.py|g" "${DESKTOP_IN}" > "${DESKTOP_DEST}"
chmod +x "${SCRIPT_DIR}/main.py"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "${APPS_DIR}" 2>/dev/null || true
fi

# 4. Optional login autostart to restore last saved RGB colors
echo "[4/4] Autostart setup"
read -r -p "Restore your saved RGB lighting automatically on login? [y/N] " reply
if [[ "${reply}" =~ ^[Yy]$ ]]; then
    mkdir -p "${AUTOSTART_DIR}"
    cat > "${AUTOSTART_DEST}" <<EOF
[Desktop Entry]
Type=Application
Name=OMEN RGB Restore
Comment=Restore saved HP OMEN keyboard RGB backlight on login
Exec=python3 ${SCRIPT_DIR}/main.py --restore
Icon=omen-rgb-control
Terminal=false
X-GNOME-Autostart-enabled=true
EOF
    echo "Enabled autostart at ${AUTOSTART_DEST}"
else
    echo "Skipped autostart."
fi

echo ""
echo "Installation complete! Launch 'OMEN RGB Control' from your app menu or run:"
echo "  python3 ${SCRIPT_DIR}/main.py"


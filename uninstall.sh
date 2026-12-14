#!/usr/bin/env bash
set -euo pipefail

RULES_DEST="/etc/udev/rules.d/99-omen-rgb.rules"
ICON_DEST="${HOME}/.local/share/icons/hicolor/scalable/apps/omen-rgb-control.svg"
DESKTOP_DEST="${HOME}/.local/share/applications/omen-rgb-control.desktop"
AUTOSTART_DEST="${HOME}/.config/autostart/omen-rgb-restore.desktop"

echo "=== OMEN RGB Control Uninstaller ==="

if [[ -f "${RULES_DEST}" ]]; then
    echo "Removing ${RULES_DEST} (requires sudo)..."
    sudo rm -f "${RULES_DEST}"
    sudo udevadm control --reload-rules
fi

rm -f "${ICON_DEST}" "${DESKTOP_DEST}" "${AUTOSTART_DEST}"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "${HOME}/.local/share/applications" 2>/dev/null || true
fi

echo "Removed OMEN RGB Control desktop integration and udev rule."
echo "Note: User profiles in ~/.config/omen-rgb-control/ were kept."


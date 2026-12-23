#!/usr/bin/env bash
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
    echo "Error: Please run as root (e.g., sudo ./driver/uninstall-driver.sh)" >&2
    exit 1
fi

MODNAME="hp-wmi-rgb"
MODVER="1.0.0"
SRC_DEST="/usr/src/${MODNAME}-${MODVER}"

echo "=== Uninstalling ${MODNAME}/${MODVER} companion RGB driver ==="
modprobe -r "${MODNAME}" 2>/dev/null || true
rm -f "/etc/modules-load.d/${MODNAME}.conf"
if dkms status -m "${MODNAME}" -v "${MODVER}" 2>/dev/null | grep -q "${MODNAME}"; then
    dkms remove -m "${MODNAME}" -v "${MODVER}" --all || true
fi
rm -rf "${SRC_DEST}"

echo "Uninstalled ${MODNAME}/${MODVER}. hp-wmi-extended was not touched."

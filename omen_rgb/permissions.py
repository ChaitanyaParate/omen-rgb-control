"""Permission diagnostics and Polkit/udev rule installation helper."""

from __future__ import annotations

import logging
import shlex
import subprocess
import threading
from pathlib import Path
from typing import Callable

logger = logging.getLogger(__name__)

UDEV_RULE_DEST = Path("/etc/udev/rules.d/99-omen-rgb.rules")


def default_rules_source() -> Path:
    """Return path to bundled 99-omen-rgb.rules inside the project data directory."""
    return Path(__file__).resolve().parent.parent / "data" / "99-omen-rgb.rules"


def install_udev_rule_sync(rules_src: Path) -> tuple[bool, str]:
    """Install udev rule and chmod active LED sysfs nodes via pkexec."""
    if not rules_src.exists():
        return False, f"Rules file not found: {rules_src}"

    quoted_src = shlex.quote(str(rules_src))
    quoted_dest = shlex.quote(str(UDEV_RULE_DEST))

    shell_cmd = (
        f"cp {quoted_src} {quoted_dest} && "
        f"chmod 0644 {quoted_dest} && "
        f"udevadm control --reload-rules && "
        f"chmod 0666 /sys/class/leds/hp::kbd_zoned_backlight-*/brightness "
        f"/sys/class/leds/hp::kbd_zoned_backlight-*/multi_intensity"
    )

    try:
        proc = subprocess.run(
            ["pkexec", "/bin/sh", "-c", shell_cmd],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except FileNotFoundError:
        return (
            False,
            "pkexec is not available. Run ./install.sh in a terminal to grant permissions.",
        )
    except subprocess.TimeoutExpired:
        return False, "Authentication timed out."
    except OSError as exc:
        return False, f"Failed to invoke pkexec: {exc}"

    if proc.returncode == 0:
        return True, "Keyboard RGB permissions granted successfully."
    if proc.returncode in (126, 127):
        return False, "Authentication cancelled by user."

    stderr = (proc.stderr or "").strip()
    return False, stderr or f"Permission setup failed (exit code {proc.returncode})."


def install_udev_rule_async(
    rules_src: Path,
    on_complete: Callable[[bool, str], None],
) -> None:
    """Run install_udev_rule_sync in a background thread and deliver result on GLib loop."""

    def _worker() -> None:
        ok, message = install_udev_rule_sync(rules_src)
        try:
            from gi.repository import GLib

            GLib.idle_add(lambda: on_complete(ok, message) and False)
        except Exception:
            on_complete(ok, message)

    thread = threading.Thread(
        target=_worker,
        name="omen-rgb-pkexec",
        daemon=True,
    )
    thread.start()


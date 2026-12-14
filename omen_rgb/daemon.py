"""Lightweight headless background daemon for animated HP OMEN RGB effects."""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

from .backend import AsyncHardwareWriter, OmenRGBController, RGBColor, ZONES
from .effects import ANIMATED_MODES, EffectsEngine
from .profiles import DEFAULT_CONFIG_PATH, ProfileManager

logger = logging.getLogger(__name__)


def pid_file_for_config(config_path: Optional[Path] = None) -> Path:
    """Return the PID file path paired with the given config path."""
    cfg = Path(config_path) if config_path is not None else DEFAULT_CONFIG_PATH
    return cfg.parent / "daemon.pid"


def _read_pid(pid_path: Path) -> Optional[int]:
    try:
        raw = pid_path.read_text(encoding="utf-8").strip()
        pid = int(raw)
        return pid if pid > 0 else None
    except (OSError, ValueError):
        return None


def _is_our_daemon_pid(pid: int) -> bool:
    """Verify via /proc/<pid>/cmdline that pid belongs to our --daemon process."""
    cmdline_path = Path(f"/proc/{pid}/cmdline")
    try:
        raw = cmdline_path.read_bytes()
    except OSError:
        return False
    args = [part.decode("utf-8", errors="ignore") for part in raw.split(b"\x00") if part]
    if "--daemon" not in args:
        return False
    return any("main.py" in a or "omen_rgb" in a for a in args)


def is_daemon_running(pid_path: Path) -> bool:
    """Check whether the background RGB daemon for pid_path is currently alive."""
    pid = _read_pid(pid_path)
    if pid is None:
        return False
    return _is_our_daemon_pid(pid)


def _remove_pid_if_owned(pid_path: Path, expected_pid: int) -> None:
    try:
        if _read_pid(pid_path) == expected_pid:
            pid_path.unlink(missing_ok=True)
    except OSError:
        pass


def stop_daemon(pid_path: Path, timeout: float = 1.5) -> bool:
    """Stop any running background RGB daemon tracked by pid_path."""
    pid = _read_pid(pid_path)
    if pid is None:
        pid_path.unlink(missing_ok=True)
        return False

    if pid == os.getpid() or not _is_our_daemon_pid(pid):
        if pid != os.getpid():
            pid_path.unlink(missing_ok=True)
        return False

    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pid_path.unlink(missing_ok=True)
        return False
    except OSError as exc:
        logger.warning("Failed sending SIGTERM to daemon pid %d: %s", pid, exc)
        return False

    deadline = time.monotonic() + max(0.1, float(timeout))
    while time.monotonic() < deadline:
        if not _is_our_daemon_pid(pid):
            _remove_pid_if_owned(pid_path, pid)
            return True
        time.sleep(0.05)

    try:
        os.kill(pid, signal.SIGKILL)
        time.sleep(0.05)
    except OSError:
        pass
    _remove_pid_if_owned(pid_path, pid)
    return True


def spawn_daemon(
    main_script: Path,
    leds_base_path: Path,
    config_path: Optional[Path] = None,
) -> bool:
    """Spawn detached background --daemon process to sustain animated effects."""
    cfg = Path(config_path) if config_path is not None else DEFAULT_CONFIG_PATH
    cmd = [
        sys.executable,
        str(main_script),
        "--daemon",
        "--leds-path",
        str(leds_base_path),
        "--config",
        str(cfg),
    ]
    try:
        subprocess.Popen(
            cmd,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
        return True
    except OSError as exc:
        logger.error("Failed spawning RGB background daemon: %s", exc)
        return False


def run_daemon(
    leds_base_path: Path,
    config_path: Optional[Path] = None,
) -> int:
    """Run foreground daemon loop driving animated RGB effects until SIGTERM/SIGINT."""
    cfg = Path(config_path) if config_path is not None else DEFAULT_CONFIG_PATH
    pid_path = pid_file_for_config(cfg)
    stop_daemon(pid_path)

    cfg.parent.mkdir(parents=True, exist_ok=True)
    my_pid = os.getpid()
    pid_path.write_text(f"{my_pid}\n", encoding="utf-8")

    controller = OmenRGBController(leds_base_path=leds_base_path)
    profile_mgr = ProfileManager(cfg)
    state = profile_mgr.active_state

    try:
        if not controller.available_zones or not controller.has_write_permission():
            return 1

        mode = str(state["mode"])
        power_on = bool(state["power_on"])
        brightness = int(state["brightness"])
        zone_colors = {z: RGBColor.from_hex(state["zones"][z]) for z in ZONES}
        primary = RGBColor.from_hex(state["primary_color"])
        secondary = RGBColor.from_hex(state["secondary_color"])
        speed = float(state["speed"])
        direction = int(state["direction"])

        if not power_on or mode not in ANIMATED_MODES:
            ok = controller.write_all(
                zone_colors, brightness, power_on=power_on, force=True
            )
            return 0 if ok else 2

        stop_event = threading.Event()

        def _handle_sig(_signum: int, _frame) -> None:
            stop_event.set()

        signal.signal(signal.SIGTERM, _handle_sig)
        signal.signal(signal.SIGINT, _handle_sig)

        writer = AsyncHardwareWriter(controller)
        engine = EffectsEngine(
            on_frame=lambda frame: writer.submit(frame, brightness, power_on=True),
            fps=16.0,
        )
        try:
            engine.configure(
                mode=mode,
                zone_colors=zone_colors,
                primary_color=primary,
                secondary_color=secondary,
                speed=speed,
                direction=direction,
                power_on=True,
            )
            while not stop_event.is_set():
                stop_event.wait(timeout=0.5)
        finally:
            engine.stop()
            writer.stop()

        return 0
    finally:
        _remove_pid_if_owned(pid_path, my_pid)


#!/usr/bin/env python3
"""Entry point and CLI for HP OMEN 4-zone RGB keyboard control."""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path
from typing import Dict, Optional

from omen_rgb.backend import OmenRGBController, RGBColor, ZONES, create_mock_sysfs
from omen_rgb.daemon import pid_file_for_config, run_daemon, spawn_daemon, stop_daemon
from omen_rgb.effects import ANIMATED_MODES
from omen_rgb.profiles import ProfileManager, normalize_state


def apply_state_headless(
    controller: OmenRGBController,
    state: Dict,
    force_off: bool = False,
) -> int:
    """Apply a state dictionary directly to LED sysfs without launching the GUI."""
    if not controller.available_zones:
        print("Error: No HP OMEN RGB LED devices found in sysfs.", file=sys.stderr)
        return 1

    normalized = normalize_state(state)
    colors = {z: RGBColor.from_hex(normalized["zones"][z]) for z in ZONES}
    power_on = False if force_off else bool(normalized["power_on"])
    brightness = int(normalized["brightness"])

    ok = controller.write_all(colors, brightness, power_on=power_on, force=True)
    if not ok:
        print(
            f"Error writing RGB state: {controller.last_error or 'permission denied'}",
            file=sys.stderr,
        )
        return 2
    return 0


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="omen-rgb-control",
        description="HP OMEN 4-Zone RGB Keyboard Backlight Controller",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Run against a temporary mock sysfs directory (safe for testing without hardware)",
    )
    parser.add_argument(
        "--leds-path",
        type=Path,
        default=None,
        help="Custom LED sysfs base path (default: /sys/class/leds)",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Custom config JSON path",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--restore",
        action="store_true",
        help="Headlessly restore the last saved lighting state and exit",
    )
    group.add_argument(
        "--profile",
        metavar="NAME",
        help="Headlessly apply a saved profile or built-in preset by name and exit",
    )
    group.add_argument(
        "--off",
        action="store_true",
        help="Headlessly turn off all keyboard RGB zones and exit",
    )
    group.add_argument(
        "--daemon",
        action="store_true",
        help="Run background daemon to sustain animated RGB effects",
    )
    group.add_argument(
        "--stop-daemon",
        action="store_true",
        help="Stop any running background RGB daemon and exit",
    )
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)

    temp_dir_ctx = None
    leds_path = args.leds_path or Path("/sys/class/leds")
    if args.mock and args.leds_path is None:
        temp_dir_ctx = tempfile.TemporaryDirectory(prefix="omen-rgb-mock-")
        leds_path = create_mock_sysfs(Path(temp_dir_ctx.name))

    try:
        pid_path = pid_file_for_config(args.config)

        if args.stop_daemon:
            stop_daemon(pid_path)
            return 0

        if args.daemon:
            return run_daemon(leds_path, args.config)

        if args.restore or args.profile or args.off:
            stop_daemon(pid_path)
            controller = OmenRGBController(leds_base_path=leds_path)
            profile_mgr = (
                ProfileManager(args.config) if args.config else ProfileManager()
            )

            if args.off:
                rc = apply_state_headless(
                    controller, profile_mgr.active_state, force_off=True
                )
                if rc == 0:
                    updated = dict(profile_mgr.active_state)
                    updated["power_on"] = False
                    profile_mgr.save(updated)
                return rc

            if args.profile:
                prof = profile_mgr.get_profile(args.profile)
                if prof is None:
                    print(
                        f"Error: Profile or preset {args.profile!r} not found.",
                        file=sys.stderr,
                    )
                    return 1
                if prof["power_on"] and prof["mode"] in ANIMATED_MODES:
                    if not controller.available_zones:
                        print("Error: No HP OMEN RGB LED devices found in sysfs.", file=sys.stderr)
                        return 1
                    if not controller.has_write_permission():
                        print("Error: Missing write permission on LED sysfs nodes.", file=sys.stderr)
                        return 2
                    profile_mgr.save(prof)
                    spawn_daemon(Path(__file__).resolve(), leds_path, profile_mgr.config_path)
                    return 0
                rc = apply_state_headless(controller, prof)
                if rc == 0:
                    profile_mgr.save(prof)
                return rc

            if args.restore:
                state = profile_mgr.active_state
                if state["power_on"] and state["mode"] in ANIMATED_MODES:
                    if not controller.available_zones:
                        print("Error: No HP OMEN RGB LED devices found in sysfs.", file=sys.stderr)
                        return 1
                    if not controller.has_write_permission():
                        print("Error: Missing write permission on LED sysfs nodes.", file=sys.stderr)
                        return 2
                    spawn_daemon(Path(__file__).resolve(), leds_path, profile_mgr.config_path)
                    return 0
                return apply_state_headless(controller, state)

        from omen_rgb.app import OmenRGBApplication

        app = OmenRGBApplication(
            leds_base_path=leds_path,
            config_path=args.config,
            mock_mode=args.mock,
        )
        return app.run(None)
    finally:
        if temp_dir_ctx is not None:
            temp_dir_ctx.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())


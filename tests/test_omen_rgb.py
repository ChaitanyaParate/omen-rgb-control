"""Unit and integration tests for OMEN RGB Control."""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import main as cli_main
from omen_rgb.backend import (
    AsyncHardwareWriter,
    LED_PREFIX,
    OmenRGBController,
    RGBColor,
    ZONES,
    create_mock_sysfs,
)
from omen_rgb.effects import (
    EFFECT_MODES,
    EffectParams,
    EffectsEngine,
    compute_effect_frame,
)
from omen_rgb.profiles import BUILTIN_PRESETS, ProfileManager


class TestBackend(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.leds_dir = create_mock_sysfs(Path(self.tmp.name))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_discovery_and_read_all(self) -> None:
        ctrl = OmenRGBController(self.leds_dir)
        self.assertEqual(ctrl.available_zones, ZONES)
        self.assertTrue(ctrl.has_write_permission())

        states = ctrl.read_all()
        self.assertEqual(set(states.keys()), set(ZONES))
        self.assertEqual(states["wasd"].color, RGBColor(255, 0, 34))
        self.assertEqual(states["wasd"].brightness, 255)

    def test_write_order_intensity_before_brightness(self) -> None:
        ctrl = OmenRGBController(self.leds_dir)
        ok = ctrl.write_zone("wasd", RGBColor(12, 34, 56), 180)
        self.assertTrue(ok)

        wasd_dir = self.leds_dir / f"{LED_PREFIX}wasd"
        intensity_mtime = (wasd_dir / "multi_intensity").stat().st_mtime_ns
        brightness_mtime = (wasd_dir / "brightness").stat().st_mtime_ns
        self.assertLessEqual(intensity_mtime, brightness_mtime)

        state = ctrl.read_zone("wasd")
        assert state is not None
        self.assertEqual(state.color, RGBColor(12, 34, 56))
        self.assertEqual(state.brightness, 180)

    def test_non_default_multi_index_and_clamping(self) -> None:
        # Simulate kernel reporting blue green red order
        wasd_dir = self.leds_dir / f"{LED_PREFIX}wasd"
        (wasd_dir / "multi_index").write_text("blue green red\n", encoding="utf-8")

        ctrl = OmenRGBController(self.leds_dir)
        color = RGBColor(300, -10, 42)  # clamped to (255, 0, 42)
        self.assertEqual(color, RGBColor(255, 0, 42))
        self.assertTrue(ctrl.write_zone("wasd", color, 999))

        raw_intensity = (wasd_dir / "multi_intensity").read_text(encoding="utf-8").strip()
        self.assertEqual(raw_intensity, "42 0 255")
        raw_brightness = (wasd_dir / "brightness").read_text(encoding="utf-8").strip()
        self.assertEqual(raw_brightness, "255")

        state = ctrl.read_zone("wasd")
        assert state is not None
        self.assertEqual(state.color, RGBColor(255, 0, 42))

    def test_write_deduplication_and_power_off(self) -> None:
        ctrl = OmenRGBController(self.leds_dir)
        colors = {z: RGBColor(10, 20, 30) for z in ZONES}
        self.assertTrue(ctrl.write_all(colors, 200, power_on=True))

        # Modify file externally to verify deduplication skips identical write
        wasd_bri = self.leds_dir / f"{LED_PREFIX}wasd" / "brightness"
        wasd_bri.write_text("123\n", encoding="utf-8")
        self.assertTrue(ctrl.write_all(colors, 200, power_on=True))
        self.assertEqual(wasd_bri.read_text(encoding="utf-8").strip(), "123")

        # Power off sets brightness to 0
        self.assertTrue(ctrl.write_all(colors, 200, power_on=False))
        self.assertEqual(wasd_bri.read_text(encoding="utf-8").strip(), "0")

    def test_permission_denied_handled_gracefully(self) -> None:
        if os.geteuid() == 0:
            self.skipTest("Skipping chmod read-only check as root")
        wasd_bri = self.leds_dir / f"{LED_PREFIX}wasd" / "brightness"
        wasd_bri.chmod(stat.S_IRUSR)
        try:
            ctrl = OmenRGBController(self.leds_dir)
            self.assertFalse(ctrl.has_write_permission())
            ok = ctrl.write_zone("wasd", RGBColor(1, 2, 3), 100)
            self.assertFalse(ok)
            self.assertIsNotNone(ctrl.last_error)
        finally:
            wasd_bri.chmod(stat.S_IRUSR | stat.S_IWUSR)

    def test_async_hardware_writer_coalescing(self) -> None:
        ctrl = OmenRGBController(self.leds_dir)
        writer = AsyncHardwareWriter(ctrl, min_interval=0.02)
        try:
            for i in range(15):
                writer.submit({z: RGBColor(i * 10, 50, 100) for z in ZONES}, 220, True)
            time.sleep(0.15)
        finally:
            writer.stop()

        states = ctrl.read_all()
        self.assertEqual(states["left"].color, RGBColor(140, 50, 100))
        self.assertEqual(states["right"].brightness, 220)


class TestEffects(unittest.TestCase):
    def test_all_effect_modes_valid_and_distinct(self) -> None:
        params = EffectParams(
            zone_colors={
                "left": RGBColor(255, 0, 0),
                "wasd": RGBColor(0, 255, 0),
                "center": RGBColor(0, 0, 255),
                "right": RGBColor(255, 255, 0),
            },
            primary_color=RGBColor(255, 0, 64),
            secondary_color=RGBColor(0, 229, 255),
            speed=0.7,
            direction=1,
            power_on=True,
        )
        for mode_id, _label in EFFECT_MODES:
            frame = compute_effect_frame(mode_id, 0.85, params)
            self.assertEqual(set(frame.keys()), set(ZONES))
            for col in frame.values():
                self.assertIsInstance(col, RGBColor)
                self.assertTrue(0 <= col.r <= 255)
                self.assertTrue(0 <= col.g <= 255)
                self.assertTrue(0 <= col.b <= 255)

        # Power off produces black
        params.power_on = False
        off_frame = compute_effect_frame("rainbow_wave", 1.2, params)
        for col in off_frame.values():
            self.assertEqual(col, RGBColor(0, 0, 0))

    def test_effects_engine_lifecycle(self) -> None:
        frames = []
        event = threading.Event()

        def on_frame(frame):
            frames.append(frame)
            if len(frames) >= 3:
                event.set()

        engine = EffectsEngine(on_frame=on_frame, fps=30.0)
        engine.configure(mode="color_cycle", speed=0.8, power_on=True)
        self.assertTrue(engine.is_running)
        self.assertTrue(event.wait(timeout=1.5))

        engine.configure(mode="static", power_on=True)
        self.assertFalse(engine.is_running)
        engine.stop()


class TestProfilesAndCLI(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.leds_dir = create_mock_sysfs(self.tmp_path / "leds")
        self.config_path = self.tmp_path / "config.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_profile_save_load_delete_and_builtin_lookup(self) -> None:
        mgr = ProfileManager(self.config_path)
        self.assertFalse(mgr.has_saved_config)
        self.assertIsNotNone(mgr.get_profile("cyberpunk"))
        self.assertEqual(len(BUILTIN_PRESETS), 8)

        state = {
            "mode": "static",
            "power_on": True,
            "brightness": 190,
            "speed": 0.6,
            "direction": -1,
            "primary_color": "#112233",
            "secondary_color": "#445566",
            "zones": {
                "left": "#112233",
                "wasd": "#FF00AA",
                "center": "#00FF88",
                "right": "#0099FF",
            },
        }
        mgr.save_profile("My Gaming", state)
        self.assertTrue(mgr.has_saved_config)

        mgr2 = ProfileManager(self.config_path)
        self.assertTrue(mgr2.has_saved_config)
        self.assertIn("My Gaming", mgr2.list_custom_profiles())
        loaded = mgr2.get_profile("my gaming")
        assert loaded is not None
        self.assertEqual(loaded["zones"]["wasd"], "#FF00AA")
        self.assertEqual(loaded["brightness"], 190)

        self.assertTrue(mgr2.delete_profile("My Gaming"))
        self.assertIsNone(mgr2.get_profile("My Gaming"))

    def test_cli_profile_and_off_and_restore(self) -> None:
        rc = cli_main.main(
            [
                "--leds-path",
                str(self.leds_dir),
                "--config",
                str(self.config_path),
                "--profile",
                "Cyberpunk",
            ]
        )
        self.assertEqual(rc, 0)

        ctrl = OmenRGBController(self.leds_dir)
        states = ctrl.read_all()
        self.assertEqual(states["wasd"].color, RGBColor.from_hex("#FFE600"))
        self.assertEqual(states["right"].color, RGBColor.from_hex("#00E5FF"))

        # Simulate hardware reset, then verify --restore reapplies saved state
        ctrl.write_all({z: RGBColor(0, 0, 0) for z in ZONES}, 0, power_on=False, force=True)
        self.assertEqual(ctrl.read_all()["wasd"].brightness, 0)

        rc_restore = cli_main.main(
            [
                "--leds-path",
                str(self.leds_dir),
                "--config",
                str(self.config_path),
                "--restore",
            ]
        )
        self.assertEqual(rc_restore, 0)
        restored = ctrl.read_all()
        self.assertEqual(restored["wasd"].brightness, 255)
        self.assertEqual(restored["wasd"].color, RGBColor.from_hex("#FFE600"))

        rc_off = cli_main.main(
            [
                "--leds-path",
                str(self.leds_dir),
                "--config",
                str(self.config_path),
                "--off",
            ]
        )
        self.assertEqual(rc_off, 0)
        self.assertEqual(ctrl.read_all()["wasd"].brightness, 0)
        self.assertFalse(ProfileManager(self.config_path).active_state["power_on"])


class TestDaemon(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.leds_dir = create_mock_sysfs(self.tmp_path / "leds")
        self.config_path = self.tmp_path / "config.json"

    def tearDown(self) -> None:
        from omen_rgb.daemon import pid_file_for_config, stop_daemon

        stop_daemon(pid_file_for_config(self.config_path))
        self.tmp.cleanup()

    def test_daemon_spawn_animates_and_stops_cleanly(self) -> None:
        from omen_rgb.daemon import is_daemon_running, pid_file_for_config, spawn_daemon, stop_daemon

        pid_path = pid_file_for_config(self.config_path)
        mgr = ProfileManager(self.config_path)
        mgr.save(
            {
                "mode": "rainbow_wave",
                "power_on": True,
                "brightness": 220,
                "speed": 0.9,
                "direction": 1,
                "primary_color": "#FF0022",
                "secondary_color": "#00E5FF",
                "zones": {z: "#FF0022" for z in ZONES},
            }
        )

        self.assertTrue(
            spawn_daemon(PROJECT_ROOT / "main.py", self.leds_dir, self.config_path)
        )

        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not is_daemon_running(pid_path):
            time.sleep(0.05)
        self.assertTrue(is_daemon_running(pid_path))

        ctrl = OmenRGBController(self.leds_dir)
        first = ctrl.read_all()["wasd"].color
        changed = False
        frame_deadline = time.monotonic() + 2.0
        while time.monotonic() < frame_deadline:
            time.sleep(0.1)
            cur = ctrl.read_all()["wasd"].color
            if cur != first:
                changed = True
                break
        self.assertTrue(changed, "Daemon did not update animated frames in sysfs")

        self.assertTrue(stop_daemon(pid_path))
        self.assertFalse(is_daemon_running(pid_path))
        self.assertFalse(pid_path.exists())

    def test_cli_animated_profile_spawns_daemon_and_off_stops_it(self) -> None:
        from omen_rgb.daemon import is_daemon_running, pid_file_for_config

        pid_path = pid_file_for_config(self.config_path)
        rc = cli_main.main(
            [
                "--leds-path",
                str(self.leds_dir),
                "--config",
                str(self.config_path),
                "--profile",
                "Rainbow Wave",
            ]
        )
        self.assertEqual(rc, 0)

        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not is_daemon_running(pid_path):
            time.sleep(0.05)
        self.assertTrue(is_daemon_running(pid_path))

        rc_off = cli_main.main(
            [
                "--leds-path",
                str(self.leds_dir),
                "--config",
                str(self.config_path),
                "--off",
            ]
        )
        self.assertEqual(rc_off, 0)
        self.assertFalse(is_daemon_running(pid_path))
        self.assertEqual(OmenRGBController(self.leds_dir).read_all()["wasd"].brightness, 0)


class TestKeyboardLayout(unittest.TestCase):
    def test_no_overlapping_keys_spacebar_and_flush_alignment(self) -> None:
        from omen_rgb.widgets.keyboard_view import _build_omen_layout

        keys, total_w, total_h = _build_omen_layout()
        self.assertGreaterEqual(total_h, 6.40)

        rows: dict[int, list] = {}
        for k in keys:
            rows.setdefault(k.row, []).append(k)

        self.assertEqual(set(rows.keys()), {0, 1, 2, 3, 4, 5})
        self.assertTrue(
            any(k.label == "" and k.width >= 5.0 for k in rows[5]),
            "Spacebar should be present on row 5",
        )

        for row_idx, row_keys in rows.items():
            ordered = sorted(row_keys, key=lambda k: k.x)
            for a, b in zip(ordered, ordered[1:]):
                gap = b.x - (a.x + a.width)
                self.assertGreaterEqual(
                    gap,
                    0.10,
                    f"Overlap or insufficient gap on row {row_idx} between {a.label!r} and {b.label!r}: gap={gap}",
                )
            row_end = ordered[-1].x + ordered[-1].width
            self.assertAlmostEqual(
                row_end,
                total_w,
                places=5,
                msg=f"Row {row_idx} does not align flush to {total_w}",
            )


if __name__ == "__main__":
    unittest.main()


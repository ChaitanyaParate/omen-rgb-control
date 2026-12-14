"""Sysfs hardware backend for HP OMEN 4-zone RGB keyboard backlight."""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Tuple

logger = logging.getLogger(__name__)

ZONES: Tuple[str, ...] = ("left", "wasd", "center", "right")
ZONE_LABELS: Dict[str, str] = {
    "left": "Left",
    "wasd": "WASD",
    "center": "Center",
    "right": "Right",
}
LED_PREFIX = "hp::kbd_zoned_backlight-"


def clamp_byte(value: int) -> int:
    """Clamp an integer to the 0..255 range."""
    return max(0, min(255, int(value)))


@dataclass(frozen=True)
class RGBColor:
    """Immutable RGB color with 0..255 channel values."""

    r: int
    g: int
    b: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "r", clamp_byte(self.r))
        object.__setattr__(self, "g", clamp_byte(self.g))
        object.__setattr__(self, "b", clamp_byte(self.b))

    def to_hex(self) -> str:
        """Return uppercase #RRGGBB hex string."""
        return f"#{self.r:02X}{self.g:02X}{self.b:02X}"

    @classmethod
    def from_hex(cls, hex_str: str) -> RGBColor:
        """Parse a #RRGGBB or RRGGBB hex string into RGBColor."""
        cleaned = hex_str.strip().lstrip("#")
        if len(cleaned) != 6:
            raise ValueError(f"Invalid hex color: {hex_str!r}")
        return cls(
            int(cleaned[0:2], 16),
            int(cleaned[2:4], 16),
            int(cleaned[4:6], 16),
        )

    def as_tuple(self) -> Tuple[int, int, int]:
        """Return (r, g, b) tuple."""
        return (self.r, self.g, self.b)

    def scaled(self, factor: float) -> RGBColor:
        """Scale all RGB channels by factor (0.0..1.0+)."""
        f = max(0.0, float(factor))
        return RGBColor(
            round(self.r * f),
            round(self.g * f),
            round(self.b * f),
        )

    def lerp(self, other: RGBColor, t: float) -> RGBColor:
        """Linearly interpolate between self and other at factor t in [0, 1]."""
        clamped_t = max(0.0, min(1.0, float(t)))
        return RGBColor(
            round(self.r + (other.r - self.r) * clamped_t),
            round(self.g + (other.g - self.g) * clamped_t),
            round(self.b + (other.b - self.b) * clamped_t),
        )


@dataclass(frozen=True)
class ZoneState:
    """Current hardware state for a single keyboard RGB zone."""

    zone: str
    color: RGBColor
    brightness: int
    max_brightness: int = 255


class OmenRGBController:
    """Direct sysfs controller for HP OMEN 4-zone multicolor LED devices."""

    def __init__(self, leds_base_path: Path = Path("/sys/class/leds")) -> None:
        self.leds_base_path = Path(leds_base_path)
        self.zone_paths: Dict[str, Path] = {}
        self.multi_indices: Dict[str, Tuple[str, ...]] = {}
        self.max_brightnesses: Dict[str, int] = {}
        self._last_written: Dict[str, Tuple[RGBColor, int]] = {}
        self.last_error: Optional[str] = None
        self.discover_zones()

    def discover_zones(self) -> Dict[str, Path]:
        """Discover available hp::kbd_zoned_backlight-* LED sysfs directories."""
        self.zone_paths.clear()
        self.multi_indices.clear()
        self.max_brightnesses.clear()

        for zone in ZONES:
            zone_dir = self.leds_base_path / f"{LED_PREFIX}{zone}"
            if not zone_dir.exists():
                continue
            self.zone_paths[zone] = zone_dir
            self.multi_indices[zone] = self._read_multi_index(zone_dir)
            self.max_brightnesses[zone] = self._read_max_brightness(zone_dir)

        return dict(self.zone_paths)

    @property
    def available_zones(self) -> Tuple[str, ...]:
        """Return tuple of discovered zone identifiers in canonical order."""
        return tuple(z for z in ZONES if z in self.zone_paths)

    def _read_multi_index(self, zone_dir: Path) -> Tuple[str, ...]:
        index_path = zone_dir / "multi_index"
        try:
            tokens = index_path.read_text(encoding="utf-8").strip().split()
            if len(tokens) == 3 and set(tokens) == {"red", "green", "blue"}:
                return tuple(tokens)
        except OSError as exc:
            logger.debug("Could not read %s: %s", index_path, exc)
        return ("red", "green", "blue")

    def _read_max_brightness(self, zone_dir: Path) -> int:
        max_path = zone_dir / "max_brightness"
        try:
            val = int(max_path.read_text(encoding="utf-8").strip())
            return max(1, val)
        except (OSError, ValueError) as exc:
            logger.debug("Could not read %s: %s", max_path, exc)
        return 255

    def has_write_permission(self) -> bool:
        """Check if current user can write brightness and multi_intensity for all zones."""
        if not self.zone_paths:
            return False
        for zone_dir in self.zone_paths.values():
            brightness_file = zone_dir / "brightness"
            intensity_file = zone_dir / "multi_intensity"
            if not (
                os.access(brightness_file, os.W_OK)
                and os.access(intensity_file, os.W_OK)
            ):
                return False
        return True

    def read_zone(self, zone: str) -> Optional[ZoneState]:
        """Read current RGB color and brightness of a single zone from sysfs."""
        zone_dir = self.zone_paths.get(zone)
        if zone_dir is None:
            return None

        max_b = self.max_brightnesses.get(zone, 255)
        order = self.multi_indices.get(zone, ("red", "green", "blue"))

        try:
            raw_intensity = (zone_dir / "multi_intensity").read_text(
                encoding="utf-8"
            ).strip()
            parts = [int(x) for x in raw_intensity.split()]
            if len(parts) != 3:
                raise ValueError(f"Unexpected multi_intensity format: {raw_intensity!r}")
            channel_map = dict(zip(order, parts))
            color = RGBColor(
                channel_map.get("red", 0),
                channel_map.get("green", 0),
                channel_map.get("blue", 0),
            )

            raw_brightness = (zone_dir / "brightness").read_text(
                encoding="utf-8"
            ).strip()
            brightness = max(0, min(max_b, int(raw_brightness)))

            return ZoneState(
                zone=zone,
                color=color,
                brightness=brightness,
                max_brightness=max_b,
            )
        except (OSError, ValueError) as exc:
            self.last_error = str(exc)
            logger.warning("Failed reading zone %s: %s", zone, exc)
            return None

    def read_all(self) -> Dict[str, ZoneState]:
        """Read current hardware state for all discovered zones."""
        states: Dict[str, ZoneState] = {}
        for zone in self.available_zones:
            state = self.read_zone(zone)
            if state is not None:
                states[zone] = state
        return states

    def write_zone(
        self,
        zone: str,
        color: RGBColor,
        brightness: int,
        force: bool = False,
    ) -> bool:
        """Write multi_intensity first, then brightness to commit color to EC."""
        zone_dir = self.zone_paths.get(zone)
        if zone_dir is None:
            self.last_error = f"Zone not found: {zone}"
            return False

        max_b = self.max_brightnesses.get(zone, 255)
        clamped_brightness = max(0, min(max_b, int(brightness)))
        clamped_color = RGBColor(color.r, color.g, color.b)

        if not force and self._last_written.get(zone) == (
            clamped_color,
            clamped_brightness,
        ):
            return True

        order = self.multi_indices.get(zone, ("red", "green", "blue"))
        channel_values = {
            "red": clamped_color.r,
            "green": clamped_color.g,
            "blue": clamped_color.b,
        }
        intensity_str = " ".join(str(channel_values[ch]) for ch in order) + "\n"
        brightness_str = f"{clamped_brightness}\n"

        try:
            # Kernel led-class-multicolor commits multi_intensity on brightness write.
            (zone_dir / "multi_intensity").write_text(
                intensity_str, encoding="utf-8"
            )
            (zone_dir / "brightness").write_text(
                brightness_str, encoding="utf-8"
            )
            self._last_written[zone] = (clamped_color, clamped_brightness)
            self.last_error = None
            return True
        except OSError as exc:
            self.last_error = str(exc)
            logger.debug("Failed writing zone %s: %s", zone, exc)
            return False

    def write_all(
        self,
        colors: Dict[str, RGBColor],
        brightness: int,
        power_on: bool = True,
        force: bool = False,
    ) -> bool:
        """Write colors and effective brightness across all discovered zones."""
        effective_brightness = int(brightness) if power_on else 0
        all_ok = True
        for zone in self.available_zones:
            color = colors.get(zone, RGBColor(0, 0, 0))
            if not self.write_zone(zone, color, effective_brightness, force=force):
                all_ok = False
        return all_ok

    def invalidate_cache(self) -> None:
        """Clear last-written deduplication cache."""
        self._last_written.clear()


class AsyncHardwareWriter:
    """Coalescing, rate-limited background thread for non-blocking sysfs writes."""

    def __init__(
        self,
        controller: OmenRGBController,
        min_interval: float = 0.045,
    ) -> None:
        self._controller = controller
        self._min_interval = max(0.01, float(min_interval))
        self._cond = threading.Condition()
        self._pending: Optional[Tuple[Dict[str, RGBColor], int, bool, bool]] = None
        self._stopped = False
        self._last_write_time = 0.0
        self._thread = threading.Thread(
            target=self._run,
            name="omen-rgb-hw-writer",
            daemon=True,
        )
        self._thread.start()

    def submit(
        self,
        colors: Dict[str, RGBColor],
        brightness: int,
        power_on: bool = True,
        force: bool = False,
    ) -> None:
        """Queue the latest LED state snapshot, replacing any unstarted snapshot."""
        snapshot = (dict(colors), int(brightness), bool(power_on), bool(force))
        with self._cond:
            if self._stopped:
                return
            if self._pending is not None and self._pending[3]:
                # Preserve force flag if an unforced update supersedes a forced one.
                snapshot = (snapshot[0], snapshot[1], snapshot[2], True)
            self._pending = snapshot
            self._cond.notify()

    def _run(self) -> None:
        while True:
            with self._cond:
                while self._pending is None and not self._stopped:
                    self._cond.wait()
                if self._stopped and self._pending is None:
                    return
                snapshot = self._pending
                self._pending = None

            now = time.monotonic()
            elapsed = now - self._last_write_time
            if elapsed < self._min_interval:
                time.sleep(self._min_interval - elapsed)

            # Grab any fresher snapshot that arrived during the rate-limit sleep.
            with self._cond:
                if self._pending is not None:
                    force_flag = snapshot[3] or self._pending[3]
                    snapshot = (
                        self._pending[0],
                        self._pending[1],
                        self._pending[2],
                        force_flag,
                    )
                    self._pending = None

            colors, brightness, power_on, force = snapshot
            self._controller.write_all(
                colors, brightness, power_on=power_on, force=force
            )
            self._last_write_time = time.monotonic()

            with self._cond:
                if self._stopped and self._pending is None:
                    return

    def stop(self, timeout: float = 1.0) -> None:
        """Flush pending state and stop the worker thread."""
        with self._cond:
            self._stopped = True
            self._cond.notify_all()
        if self._thread.is_alive():
            self._thread.join(timeout=timeout)


def create_mock_sysfs(base_dir: Path) -> Path:
    """Create a realistic mock /sys/class/leds directory for testing and --mock mode."""
    base_dir = Path(base_dir)
    base_dir.mkdir(parents=True, exist_ok=True)
    initial_colors = {
        "left": "204 0 24",
        "wasd": "255 0 34",
        "center": "170 0 20",
        "right": "204 0 24",
    }
    for zone in ZONES:
        zone_dir = base_dir / f"{LED_PREFIX}{zone}"
        zone_dir.mkdir(parents=True, exist_ok=True)
        (zone_dir / "multi_index").write_text("red green blue\n", encoding="utf-8")
        (zone_dir / "max_brightness").write_text("255\n", encoding="utf-8")
        (zone_dir / "multi_intensity").write_text(
            initial_colors[zone] + "\n", encoding="utf-8"
        )
        (zone_dir / "brightness").write_text("255\n", encoding="utf-8")
    return base_dir


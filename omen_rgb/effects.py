"""Lighting effects engine for HP OMEN 4-zone RGB keyboard."""

from __future__ import annotations

import colorsys
import math
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, Optional, Tuple

from .backend import RGBColor, ZONES

EFFECT_MODES: Tuple[Tuple[str, str], ...] = (
    ("static", "Static"),
    ("breathing", "Breathing"),
    ("rainbow_wave", "Rainbow Wave"),
    ("color_cycle", "Color Cycle"),
    ("dual_gradient", "Dual Wave"),
    ("pulse", "Neon Pulse"),
)

ANIMATED_MODES = frozenset(
    {"breathing", "rainbow_wave", "color_cycle", "dual_gradient", "pulse"}
)

ZONE_X_POSITIONS: Dict[str, float] = {
    "left": 0.12,
    "wasd": 0.24,
    "center": 0.55,
    "right": 0.88,
}


def hsv_to_rgb_color(h: float, s: float, v: float) -> RGBColor:
    """Convert HSV (h in any real range, s/v in 0..1) to RGBColor."""
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, max(0.0, min(1.0, s)), max(0.0, min(1.0, v)))
    return RGBColor(round(r * 255), round(g * 255), round(b * 255))


@dataclass
class EffectParams:
    """Snapshot of parameters controlling frame calculation."""

    mode: str = "static"
    zone_colors: Dict[str, RGBColor] = field(
        default_factory=lambda: {z: RGBColor(255, 0, 34) for z in ZONES}
    )
    primary_color: RGBColor = field(default_factory=lambda: RGBColor(255, 0, 34))
    secondary_color: RGBColor = field(default_factory=lambda: RGBColor(0, 229, 255))
    speed: float = 0.5  # 0.0 (slow) .. 1.0 (fast)
    direction: int = 1  # 1 = Left->Right, -1 = Right->Left
    power_on: bool = True


def compute_effect_frame(
    mode: str,
    t: float,
    params: EffectParams,
) -> Dict[str, RGBColor]:
    """Compute deterministic per-zone RGB colors at time t (seconds)."""
    if not params.power_on:
        return {z: RGBColor(0, 0, 0) for z in ZONES}

    speed_clamped = max(0.05, min(1.0, float(params.speed)))
    rate = 0.25 + speed_clamped * 1.75  # 0.34 .. 2.0 cycles/sec factor
    direction = 1 if params.direction >= 0 else -1

    if mode == "static":
        return {
            z: params.zone_colors.get(z, params.primary_color)
            for z in ZONES
        }

    if mode == "breathing":
        phase = t * rate * math.pi
        # Smooth cosine wave between 0.08 and 1.0
        factor = 0.08 + 0.92 * (0.5 - 0.5 * math.cos(phase))
        return {
            z: params.zone_colors.get(z, params.primary_color).scaled(factor)
            for z in ZONES
        }

    if mode == "rainbow_wave":
        # Full spectrum travels across the keyboard width
        _, sat, val = colorsys.rgb_to_hsv(
            params.primary_color.r / 255.0,
            params.primary_color.g / 255.0,
            params.primary_color.b / 255.0,
        )
        # Ensure vivid rainbow even if user currently picked white/black
        saturation = max(0.85, sat) if val > 0.05 else 1.0
        value = max(0.65, val) if val > 0.05 else 1.0
        base_shift = t * rate * 0.35 * (-direction)
        return {
            z: hsv_to_rgb_color(
                ZONE_X_POSITIONS[z] * 0.75 + base_shift,
                saturation,
                value,
            )
            for z in ZONES
        }

    if mode == "color_cycle":
        hue = (t * rate * 0.22) % 1.0
        color = hsv_to_rgb_color(hue, 1.0, 1.0)
        return {z: color for z in ZONES}

    if mode == "dual_gradient":
        shift = t * rate * 0.65 * (-direction)
        result: Dict[str, RGBColor] = {}
        for z in ZONES:
            wave = 0.5 + 0.5 * math.sin(
                (ZONE_X_POSITIONS[z] * 1.4 + shift) * 2.0 * math.pi
            )
            result[z] = params.primary_color.lerp(params.secondary_color, wave)
        return result

    if mode == "pulse":
        # Energetic alternating pulse between WASD and surrounding zones
        beat = t * rate * 1.35 * math.pi
        wasd_factor = 0.18 + 0.82 * (0.5 + 0.5 * math.sin(beat))
        outer_factor = 0.18 + 0.82 * (0.5 + 0.5 * math.sin(beat + math.pi * 0.85))
        return {
            "wasd": params.primary_color.scaled(wasd_factor),
            "left": params.secondary_color.scaled(outer_factor),
            "center": params.secondary_color.scaled(outer_factor * 0.88),
            "right": params.secondary_color.scaled(outer_factor),
        }

    # Fallback to static
    return {
        z: params.zone_colors.get(z, params.primary_color)
        for z in ZONES
    }


class EffectsEngine:
    """Background animation engine driving dynamic RGB effects at ~16 FPS."""

    def __init__(
        self,
        on_frame: Callable[[Dict[str, RGBColor]], None],
        fps: float = 16.0,
    ) -> None:
        self._on_frame = on_frame
        self._frame_interval = 1.0 / max(1.0, float(fps))
        self._lock = threading.Lock()
        self._params = EffectParams()
        self._stop_event = threading.Event()
        self._wakeup_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._start_time = time.monotonic()

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def configure(
        self,
        mode: Optional[str] = None,
        zone_colors: Optional[Dict[str, RGBColor]] = None,
        primary_color: Optional[RGBColor] = None,
        secondary_color: Optional[RGBColor] = None,
        speed: Optional[float] = None,
        direction: Optional[int] = None,
        power_on: Optional[bool] = None,
    ) -> None:
        """Update effect parameters and start/stop background loop as needed."""
        with self._lock:
            if mode is not None:
                self._params.mode = mode
            if zone_colors is not None:
                self._params.zone_colors = dict(zone_colors)
            if primary_color is not None:
                self._params.primary_color = primary_color
            if secondary_color is not None:
                self._params.secondary_color = secondary_color
            if speed is not None:
                self._params.speed = max(0.05, min(1.0, float(speed)))
            if direction is not None:
                self._params.direction = 1 if direction >= 0 else -1
            if power_on is not None:
                self._params.power_on = bool(power_on)

            should_animate = (
                self._params.power_on and self._params.mode in ANIMATED_MODES
            )
            snapshot = EffectParams(
                mode=self._params.mode,
                zone_colors=dict(self._params.zone_colors),
                primary_color=self._params.primary_color,
                secondary_color=self._params.secondary_color,
                speed=self._params.speed,
                direction=self._params.direction,
                power_on=self._params.power_on,
            )

        if should_animate:
            self.start()
            self._wakeup_event.set()
        else:
            self.stop()
            frame = compute_effect_frame(snapshot.mode, 0.0, snapshot)
            self._on_frame(frame)

    def current_frame(self) -> Dict[str, RGBColor]:
        """Evaluate the current frame immediately."""
        with self._lock:
            snapshot = EffectParams(
                mode=self._params.mode,
                zone_colors=dict(self._params.zone_colors),
                primary_color=self._params.primary_color,
                secondary_color=self._params.secondary_color,
                speed=self._params.speed,
                direction=self._params.direction,
                power_on=self._params.power_on,
            )
        elapsed = time.monotonic() - self._start_time
        return compute_effect_frame(snapshot.mode, elapsed, snapshot)

    def start(self) -> None:
        """Start the animation thread if not already running."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._wakeup_event.clear()
            self._start_time = time.monotonic()
            self._thread = threading.Thread(
                target=self._loop,
                name="omen-rgb-effects",
                daemon=True,
            )
            self._thread.start()

    def stop(self, timeout: float = 1.0) -> None:
        """Stop the animation thread cleanly."""
        with self._lock:
            thread = self._thread
            self._stop_event.set()
            self._wakeup_event.set()
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=timeout)
        with self._lock:
            if self._thread is thread:
                self._thread = None

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            tick_start = time.monotonic()
            frame = self.current_frame()
            self._on_frame(frame)
            spent = time.monotonic() - tick_start
            wait_time = max(0.005, self._frame_interval - spent)
            if self._wakeup_event.wait(timeout=wait_time):
                self._wakeup_event.clear()


"""Interactive Cairo HP OMEN 4-zone laptop keyboard visualizer."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

import cairo
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gtk

from ..backend import RGBColor, ZONES, ZONE_LABELS


@dataclass(frozen=True)
class KeyDef:
    """Definition of a single keycap in normalized keyboard grid units."""

    label: str
    row: int
    x: float
    width: float
    zone: str
    height: float = 1.0
    is_wasd: bool = False


def _rounded_rect(
    cr: cairo.Context, x: float, y: float, w: float, h: float, r: float
) -> None:
    r = min(r, w / 2.0, h / 2.0)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2.0, 0.0)
    cr.arc(x + w - r, y + h - r, r, 0.0, math.pi / 2.0)
    cr.arc(x + r, y + h - r, r, math.pi / 2.0, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3.0 * math.pi / 2.0)
    cr.close_path()


def _build_omen_layout() -> Tuple[List[KeyDef], float, float]:
    """Build a realistic HP OMEN 16/15 keyboard with 4 RGB zones + numpad."""
    keys: List[KeyDef] = []

    def add_row(
        row: int,
        specs: List[Tuple[str, float, str]],
        start_x: float = 0.0,
        gap: float = 0.14,
        height: float = 1.0,
    ) -> float:
        cx = start_x
        for label, w, z in specs:
            if label is not None:
                keys.append(
                    KeyDef(
                        label=label,
                        row=row,
                        x=cx,
                        width=w,
                        zone=z,
                        height=height,
                        is_wasd=(z == "wasd"),
                    )
                )
            cx += w + gap
        return cx

    # Main deck spans 0.00..16.64 (6 rows, 0.14u gap); numpad sits at 17.06..21.24
    numpad_x = 17.06

    # Row 0: Function keys (slightly shorter)
    fn_specs = [
        ("ESC", 1.22, "left"),
        ("F1", 1.03, "left"),
        ("F2", 1.03, "left"),
        ("F3", 1.03, "left"),
        ("F4", 1.03, "left"),
        ("F5", 1.03, "center"),
        ("F6", 1.03, "center"),
        ("F7", 1.03, "center"),
        ("F8", 1.03, "center"),
        ("F9", 1.03, "center"),
        ("F10", 1.03, "right"),
        ("F11", 1.03, "right"),
        ("F12", 1.03, "right"),
        ("DEL", 1.24, "right"),
    ]
    add_row(0, fn_specs, height=0.72)

    # Numpad top row
    add_row(
        0,
        [
            ("HOME", 0.94, "right"),
            ("END", 0.94, "right"),
            ("PGUP", 0.94, "right"),
            ("PGDN", 0.94, "right"),
        ],
        start_x=numpad_x,
        height=0.72,
    )

    # Row 1: Number row
    row1 = [
        ("`", 1.0, "left"),
        ("1", 1.0, "left"),
        ("2", 1.0, "left"),
        ("3", 1.0, "left"),
        ("4", 1.0, "left"),
        ("5", 1.0, "center"),
        ("6", 1.0, "center"),
        ("7", 1.0, "center"),
        ("8", 1.0, "center"),
        ("9", 1.0, "center"),
        ("0", 1.0, "right"),
        ("-", 1.0, "right"),
        ("=", 1.0, "right"),
        ("BKSP", 1.82, "right"),
    ]
    add_row(1, row1)
    add_row(
        1,
        [
            ("NUM", 0.94, "right"),
            ("/", 0.94, "right"),
            ("*", 0.94, "right"),
            ("-", 0.94, "right"),
        ],
        start_x=numpad_x,
    )

    # Row 2: QWERTY (W is WASD zone)
    row2 = [
        ("TAB", 1.48, "left"),
        ("Q", 1.0, "left"),
        ("W", 1.0, "wasd"),
        ("E", 1.0, "left"),
        ("R", 1.0, "left"),
        ("T", 1.0, "center"),
        ("Y", 1.0, "center"),
        ("U", 1.0, "center"),
        ("I", 1.0, "center"),
        ("O", 1.0, "center"),
        ("P", 1.0, "right"),
        ("[", 1.0, "right"),
        ("]", 1.0, "right"),
        ("\\", 1.34, "right"),
    ]
    add_row(2, row2)
    add_row(
        2,
        [
            ("7", 0.94, "right"),
            ("8", 0.94, "right"),
            ("9", 0.94, "right"),
            ("+", 0.94, "right"),
        ],
        start_x=numpad_x,
    )

    # Row 3: Home row (A, S, D are WASD zone)
    row3 = [
        ("CAPS", 1.72, "left"),
        ("A", 1.0, "wasd"),
        ("S", 1.0, "wasd"),
        ("D", 1.0, "wasd"),
        ("F", 1.0, "center"),
        ("G", 1.0, "center"),
        ("H", 1.0, "center"),
        ("J", 1.0, "center"),
        ("K", 1.0, "center"),
        ("L", 1.0, "right"),
        (";", 1.0, "right"),
        ("'", 1.0, "right"),
        ("ENTER", 2.24, "right"),
    ]
    add_row(3, row3)
    add_row(
        3,
        [
            ("4", 0.94, "right"),
            ("5", 0.94, "right"),
            ("6", 0.94, "right"),
            ("OMEN", 0.94, "right"),
        ],
        start_x=numpad_x,
    )

    # Row 4: Shift row
    row4 = [
        ("SHIFT", 2.22, "left"),
        ("Z", 1.0, "left"),
        ("X", 1.0, "left"),
        ("C", 1.0, "center"),
        ("V", 1.0, "center"),
        ("B", 1.0, "center"),
        ("N", 1.0, "center"),
        ("M", 1.0, "center"),
        (",", 1.0, "right"),
        (".", 1.0, "right"),
        ("/", 1.0, "right"),
        ("SHIFT", 2.88, "right"),
    ]
    add_row(4, row4)
    add_row(
        4,
        [
            ("1", 0.94, "right"),
            ("2", 0.94, "right"),
            ("3", 0.94, "right"),
            ("ENT", 0.94, "right"),
        ],
        start_x=numpad_x,
    )

    # Row 5: Bottom / space / arrows / numpad 0
    row5 = [
        ("CTRL", 1.28, "left"),
        ("FN", 1.0, "left"),
        ("WIN", 1.0, "left"),
        ("ALT", 1.2, "left"),
        ("", 6.05, "center"),  # Spacebar
        ("ALT", 1.15, "right"),
        ("CTRL", 1.15, "right"),
        ("◀", 0.85, "right"),
        ("▲▼", 0.85, "right"),
        ("▶", 0.85, "right"),
    ]
    add_row(5, row5)
    add_row(
        5,
        [
            ("0", 2.02, "right"),
            (".", 0.94, "right"),
            ("+", 0.94, "right"),
        ],
        start_x=numpad_x,
    )

    total_units_w = max(k.x + k.width for k in keys)
    total_units_h = 6.40
    return keys, total_units_w, total_units_h


class KeyboardView(Gtk.DrawingArea):
    """Interactive Cairo drawing of the 4-zone HP OMEN laptop keyboard."""

    def __init__(
        self,
        on_zone_selected: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__()
        self._on_zone_selected = on_zone_selected
        self._keys, self._grid_w, self._grid_h = _build_omen_layout()

        self._zone_colors: Dict[str, RGBColor] = {
            "left": RGBColor(204, 0, 24),
            "wasd": RGBColor(255, 0, 34),
            "center": RGBColor(170, 0, 20),
            "right": RGBColor(204, 0, 24),
        }
        self._brightness: int = 255
        self._power_on: bool = True
        self._selected_zone: str = "all"
        self._hovered_zone: Optional[str] = None
        self._key_boxes: List[Tuple[float, float, float, float, str]] = []

        self.set_hexpand(True)
        self.set_vexpand(False)
        self.set_content_height(232)
        self.set_size_request(560, 210)
        self.set_draw_func(self._on_draw)

        click = Gtk.GestureClick.new()
        click.connect("pressed", self._on_pressed)
        self.add_controller(click)

        motion = Gtk.EventControllerMotion.new()
        motion.connect("motion", self._on_motion)
        motion.connect("leave", self._on_leave)
        self.add_controller(motion)

    def set_zone_colors(
        self,
        colors: Dict[str, RGBColor],
        brightness: int,
        power_on: bool = True,
    ) -> None:
        """Update displayed zone colors and brightness and trigger redraw."""
        for z in ZONES:
            if z in colors:
                self._zone_colors[z] = colors[z]
        self._brightness = max(0, min(255, int(brightness)))
        self._power_on = bool(power_on)
        self.queue_draw()

    def set_selected_zone(self, zone: str) -> None:
        """Highlight the selected zone ('all', 'left', 'wasd', 'center', 'right')."""
        if self._selected_zone != zone:
            self._selected_zone = zone
            self.queue_draw()

    def _hit_test(self, px: float, py: float) -> Optional[str]:
        for x, y, w, h, zone in self._key_boxes:
            if x - 3 <= px <= x + w + 3 and y - 3 <= py <= y + h + 3:
                return zone
        return None

    def _on_pressed(
        self, _gesture: Gtk.GestureClick, _n_press: int, x: float, y: float
    ) -> None:
        zone = self._hit_test(x, y)
        if zone is not None:
            self.set_selected_zone(zone)
            if self._on_zone_selected is not None:
                self._on_zone_selected(zone)

    def _on_motion(
        self, _controller: Gtk.EventControllerMotion, x: float, y: float
    ) -> None:
        zone = self._hit_test(x, y)
        if zone != self._hovered_zone:
            self._hovered_zone = zone
            cursor_name = "pointer" if zone is not None else "default"
            self.set_cursor(Gdk.Cursor.new_from_name(cursor_name, None))
            self.queue_draw()

    def _on_leave(self, _controller: Gtk.EventControllerMotion) -> None:
        if self._hovered_zone is not None:
            self._hovered_zone = None
            self.set_cursor(None)
            self.queue_draw()

    def _effective_color(self, zone: str) -> Tuple[float, float, float, float]:
        """Return normalized (r, g, b, intensity_factor) for a zone."""
        if not self._power_on or self._brightness <= 0:
            return (0.0, 0.0, 0.0, 0.0)
        c = self._zone_colors.get(zone, RGBColor(0, 0, 0))
        factor = self._brightness / 255.0
        return (c.r / 255.0, c.g / 255.0, c.b / 255.0, factor)

    def _on_draw(
        self, _area: Gtk.DrawingArea, cr: cairo.Context, width: int, height: int
    ) -> None:
        if width <= 20 or height <= 20:
            return

        pad_x = 16.0
        pad_y = 18.0
        inner_w = width - pad_x * 2.0
        inner_h = height - pad_y * 2.0

        # Scale unit grid cleanly while keeping crisp aspect ratio
        scale = min(inner_w / self._grid_w, inner_h / self._grid_h)
        deck_w = self._grid_w * scale
        deck_h = self._grid_h * scale
        origin_x = (width - deck_w) / 2.0
        origin_y = (height - deck_h) / 2.0

        # Chassis background frame
        chassis_pad = 10.0
        _rounded_rect(
            cr,
            origin_x - chassis_pad,
            origin_y - chassis_pad,
            deck_w + chassis_pad * 2.0,
            deck_h + chassis_pad * 2.0,
            14.0,
        )
        grad = cairo.LinearGradient(0, origin_y - chassis_pad, 0, origin_y + deck_h + chassis_pad)
        grad.add_color_stop_rgb(0.0, 0.095, 0.11, 0.15)
        grad.add_color_stop_rgb(1.0, 0.055, 0.065, 0.09)
        cr.set_source(grad)
        cr.fill_preserve()

        cr.set_source_rgba(1.0, 1.0, 1.0, 0.08)
        cr.set_line_width(1.2)
        cr.stroke()

        # Subtle recessed keyboard well
        _rounded_rect(
            cr,
            origin_x - 4.0,
            origin_y - 4.0,
            deck_w + 8.0,
            deck_h + 8.0,
            9.0,
        )
        cr.set_source_rgb(0.035, 0.04, 0.055)
        cr.fill()

        # Row Y offsets (row 0 is shorter F-key row)
        row_offsets = [0.0, 0.88, 2.02, 3.16, 4.30, 5.44]
        row_heights = [0.70, 0.96, 0.96, 0.96, 0.96, 0.96]

        self._key_boxes.clear()
        zone_bounds: Dict[str, List[float]] = {}

        # First pass: compute pixel boxes & ambient RGB glow under keycaps
        computed_keys: List[Tuple[KeyDef, float, float, float, float]] = []
        for k in self._keys:
            kx = origin_x + k.x * scale
            ky = origin_y + row_offsets[k.row] * scale
            kw = k.width * scale
            kh = row_heights[k.row] * scale
            computed_keys.append((k, kx, ky, kw, kh))
            self._key_boxes.append((kx, ky, kw, kh, k.zone))

            if k.zone not in zone_bounds:
                zone_bounds[k.zone] = [kx, ky, kx + kw, ky + kh]
            else:
                b = zone_bounds[k.zone]
                b[0] = min(b[0], kx)
                b[1] = min(b[1], ky)
                b[2] = max(b[2], kx + kw)
                b[3] = max(b[3], ky + kh)

        # Ambient under-key RGB bloom
        for k, kx, ky, kw, kh in computed_keys:
            r, g, b, factor = self._effective_color(k.zone)
            if factor <= 0.01 or (r == 0.0 and g == 0.0 and b == 0.0):
                continue
            cx = kx + kw / 2.0
            cy = ky + kh / 2.0
            rad = max(kw, kh) * 0.92
            pat = cairo.RadialGradient(cx, cy, 1.0, cx, cy, rad)
            alpha = 0.42 * factor
            pat.add_color_stop_rgba(0.0, r, g, b, alpha)
            pat.add_color_stop_rgba(0.65, r, g, b, alpha * 0.35)
            pat.add_color_stop_rgba(1.0, r, g, b, 0.0)
            cr.set_source(pat)
            cr.rectangle(kx - rad * 0.4, ky - rad * 0.4, kw + rad * 0.8, kh + rad * 0.8)
            cr.fill()

        # Second pass: draw crisp keycaps with edge backlight and legends
        for k, kx, ky, kw, kh in computed_keys:
            r, g, b, factor = self._effective_color(k.zone)
            is_selected = self._selected_zone in ("all", k.zone)
            is_hovered = self._hovered_zone == k.zone
            lit = factor > 0.01 and (r > 0.0 or g > 0.0 or b > 0.0)

            # Key backplate rim glow
            _rounded_rect(cr, kx - 0.8, ky - 0.8, kw + 1.6, kh + 1.6, 5.0)
            if lit:
                cr.set_source_rgba(r, g, b, 0.48 * factor)
            else:
                cr.set_source_rgba(0.18, 0.21, 0.27, 0.45)
            cr.fill()

            # Dark matte keycap top
            _rounded_rect(cr, kx + 0.5, ky + 0.5, kw - 1.0, kh - 1.0, 4.2)
            cap_grad = cairo.LinearGradient(0, ky, 0, ky + kh)
            if is_hovered:
                cap_grad.add_color_stop_rgb(0.0, 0.16, 0.19, 0.25)
                cap_grad.add_color_stop_rgb(1.0, 0.11, 0.13, 0.18)
            else:
                cap_grad.add_color_stop_rgb(0.0, 0.115, 0.13, 0.175)
                cap_grad.add_color_stop_rgb(1.0, 0.075, 0.085, 0.115)
            cr.set_source(cap_grad)
            cr.fill_preserve()

            # Subtle keycap border (WASD has signature white accent outline like HP OMEN)
            if k.is_wasd:
                if lit:
                    cr.set_source_rgba(
                        min(1.0, r * 0.65 + 0.35),
                        min(1.0, g * 0.65 + 0.35),
                        min(1.0, b * 0.65 + 0.35),
                        0.85,
                    )
                else:
                    cr.set_source_rgba(0.75, 0.78, 0.85, 0.45)
                cr.set_line_width(1.35)
            elif is_selected and self._selected_zone != "all":
                cr.set_source_rgba(1.0, 1.0, 1.0, 0.42)
                cr.set_line_width(1.1)
            else:
                cr.set_source_rgba(1.0, 1.0, 1.0, 0.08)
                cr.set_line_width(0.8)
            cr.stroke()

            # Spacebar LED bar detail
            if k.label == "":
                bar_w = kw * 0.42
                bar_h = 2.4
                bx = kx + (kw - bar_w) / 2.0
                by = ky + kh / 2.0 - bar_h / 2.0
                _rounded_rect(cr, bx, by, bar_w, bar_h, 1.2)
                if lit:
                    cr.set_source_rgba(
                        min(1.0, r + 0.25),
                        min(1.0, g + 0.25),
                        min(1.0, b + 0.25),
                        0.92 * factor,
                    )
                else:
                    cr.set_source_rgba(0.35, 0.38, 0.45, 0.5)
                cr.fill()
                continue

            # Key legend
            font_size = max(7.0, min(10.5, scale * (0.24 if len(k.label) > 2 else 0.32)))
            cr.select_font_face(
                "Sans",
                cairo.FONT_SLANT_NORMAL,
                cairo.FONT_WEIGHT_BOLD if k.is_wasd else cairo.FONT_WEIGHT_NORMAL,
            )
            cr.set_font_size(font_size)
            ext = cr.text_extents(k.label)
            tx = kx + (kw - ext.width) / 2.0 - ext.x_bearing
            ty = ky + (kh - ext.height) / 2.0 - ext.y_bearing

            if lit:
                # Tint legend brightly toward white for legibility
                lr = min(1.0, r * 0.78 + 0.22)
                lg = min(1.0, g * 0.78 + 0.22)
                lb = min(1.0, b * 0.78 + 0.22)
                cr.set_source_rgba(lr, lg, lb, max(0.32, factor))
            else:
                cr.set_source_rgba(0.45, 0.49, 0.58, 0.55)

            cr.move_to(tx, ty)
            cr.show_text(k.label)

        # Zone selection/hover indicator pill at bottom-right of hovered or single-selected zone
        active_badge_zone = self._hovered_zone or (
            self._selected_zone if self._selected_zone != "all" else None
        )
        if active_badge_zone and active_badge_zone in ZONE_LABELS:
            badge_text = f"ZONE: {ZONE_LABELS[active_badge_zone].upper()}"
            cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(9.5)
            ext = cr.text_extents(badge_text)
            bw = ext.width + 16.0
            bh = 18.0
            bx = origin_x + deck_w - bw
            by = max(2.0, origin_y - bh - 2.0)
            _rounded_rect(cr, bx, by, bw, bh, 5.0)
            cr.set_source_rgba(0.90, 0.0, 0.16, 0.85)
            cr.fill()
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.96)
            cr.move_to(bx + 8.0 - ext.x_bearing, by + (bh - ext.height) / 2.0 - ext.y_bearing)
            cr.show_text(badge_text)


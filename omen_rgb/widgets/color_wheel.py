"""Smooth Cairo HSV Color Wheel and RGB/Hex/Swatch control panel."""

from __future__ import annotations

import colorsys
import math
from typing import Callable, Optional, Tuple

import cairo
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

from ..backend import RGBColor

QUICK_SWATCHES: Tuple[Tuple[str, str], ...] = (
    ("OMEN Crimson", "#FF0022"),
    ("Electric Cyan", "#00E5FF"),
    ("Neon Purple", "#A855F7"),
    ("Toxic Green", "#76FF03"),
    ("Solar Gold", "#FFD600"),
    ("Blaze Orange", "#FF6D00"),
    ("Cobalt Blue", "#2979FF"),
    ("Pure White", "#FFFFFF"),
    ("Off", "#000000"),
)


class ColorWheel(Gtk.DrawingArea):
    """Cached Cairo HSV color wheel with smooth click-and-drag selection."""

    def __init__(
        self,
        on_color_changed: Optional[Callable[[RGBColor], None]] = None,
    ) -> None:
        super().__init__()
        self._on_color_changed = on_color_changed
        self._hue: float = 0.97  # 0..1
        self._sat: float = 1.0  # 0..1
        self._val: float = 1.0  # 0..1

        self._surface: Optional[cairo.ImageSurface] = None
        self._surface_size: int = 0
        self._surface_val: float = -1.0
        self._drag_origin: Tuple[float, float] = (0.0, 0.0)

        self.set_size_request(196, 196)
        self.set_hexpand(False)
        self.set_vexpand(False)
        self.set_draw_func(self._on_draw)

        click = Gtk.GestureClick.new()
        click.connect("pressed", self._on_pressed)
        self.add_controller(click)

        drag = Gtk.GestureDrag.new()
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        self.add_controller(drag)

    def get_color(self) -> RGBColor:
        r, g, b = colorsys.hsv_to_rgb(self._hue, self._sat, self._val)
        return RGBColor(round(r * 255), round(g * 255), round(b * 255))

    def get_value(self) -> float:
        return self._val

    def set_color(self, color: RGBColor) -> None:
        """Set wheel position from RGBColor without firing callback."""
        h, s, v = colorsys.rgb_to_hsv(color.r / 255.0, color.g / 255.0, color.b / 255.0)
        if v > 0.01:
            self._hue = h if s > 0.01 else self._hue
            self._sat = s
        self._val = v
        self.queue_draw()

    def set_value(self, value: float, emit: bool = False) -> None:
        """Update HSV brightness/value component (0.0..1.0)."""
        self._val = max(0.0, min(1.0, float(value)))
        self.queue_draw()
        if emit and self._on_color_changed is not None:
            self._on_color_changed(self.get_color())

    def _wheel_geometry(self) -> Tuple[float, float, float]:
        w = max(1, self.get_width())
        h = max(1, self.get_height())
        cx = w / 2.0
        cy = h / 2.0
        radius = max(10.0, min(w, h) / 2.0 - 10.0)
        return cx, cy, radius

    def _pick_at(self, px: float, py: float) -> None:
        cx, cy, radius = self._wheel_geometry()
        dx = px - cx
        dy = py - cy
        dist = math.hypot(dx, dy)
        sat = min(1.0, dist / radius)
        angle = math.atan2(dy, dx)
        hue = (angle / (2.0 * math.pi)) % 1.0
        self._hue = hue
        self._sat = sat
        # If wheel was completely black (V=0), raise V so picking a hue is immediately visible
        if self._val < 0.02:
            self._val = 1.0
        self.queue_draw()
        if self._on_color_changed is not None:
            self._on_color_changed(self.get_color())

    def _on_pressed(
        self, _gesture: Gtk.GestureClick, _n_press: int, x: float, y: float
    ) -> None:
        self._pick_at(x, y)

    def _on_drag_begin(
        self, _gesture: Gtk.GestureDrag, start_x: float, start_y: float
    ) -> None:
        self._drag_origin = (start_x, start_y)
        self._pick_at(start_x, start_y)

    def _on_drag_update(
        self, _gesture: Gtk.GestureDrag, offset_x: float, offset_y: float
    ) -> None:
        self._pick_at(self._drag_origin[0] + offset_x, self._drag_origin[1] + offset_y)

    def _ensure_surface(self, radius: float) -> cairo.ImageSurface:
        diameter = max(20, int(math.ceil(radius * 2.0)) + 2)
        val_key = round(self._val, 2)
        if (
            self._surface is not None
            and self._surface_size == diameter
            and self._surface_val == val_key
        ):
            return self._surface

        buf = bytearray(diameter * diameter * 4)
        half = diameter / 2.0
        r_limit = radius
        val = max(0.05, self._val)
        two_pi = 2.0 * math.pi

        for py in range(diameter):
            dy = py - half + 0.5
            row_offset = py * diameter * 4
            for px in range(diameter):
                dx = px - half + 0.5
                dist = math.hypot(dx, dy)
                if dist <= r_limit + 1.0:
                    sat = min(1.0, dist / r_limit)
                    hue = (math.atan2(dy, dx) / two_pi) % 1.0
                    rf, gf, bf = colorsys.hsv_to_rgb(hue, sat, val)
                    alpha = 255
                    if dist > r_limit - 1.0:
                        alpha = max(0, min(255, int((r_limit + 1.0 - dist) * 128)))
                    # Cairo ARGB32 on little-endian stores bytes as B, G, R, A (premultiplied)
                    a_norm = alpha / 255.0
                    idx = row_offset + px * 4
                    buf[idx] = int(bf * 255.0 * a_norm)
                    buf[idx + 1] = int(gf * 255.0 * a_norm)
                    buf[idx + 2] = int(rf * 255.0 * a_norm)
                    buf[idx + 3] = alpha

        self._surface_buf = buf
        self._surface = cairo.ImageSurface.create_for_data(
            self._surface_buf, cairo.FORMAT_ARGB32, diameter, diameter
        )
        self._surface_size = diameter
        self._surface_val = val_key
        return self._surface

    def _on_draw(
        self, _area: Gtk.DrawingArea, cr: cairo.Context, width: int, height: int
    ) -> None:
        cx, cy, radius = self._wheel_geometry()

        # Dark subtle bezel ring
        cr.arc(cx, cy, radius + 3.5, 0, 2.0 * math.pi)
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.08)
        cr.set_line_width(2.0)
        cr.stroke()

        # Paint cached HSV disc
        surf = self._ensure_surface(radius)
        sw = surf.get_width()
        sh = surf.get_height()
        cr.set_source_surface(surf, cx - sw / 2.0, cy - sh / 2.0)
        cr.paint()

        # Selection indicator ring
        angle = self._hue * 2.0 * math.pi
        sel_r = self._sat * radius
        sx = cx + math.cos(angle) * sel_r
        sy = cy + math.sin(angle) * sel_r

        col = self.get_color()
        cr.arc(sx, sy, 8.5, 0, 2.0 * math.pi)
        cr.set_source_rgb(col.r / 255.0, col.g / 255.0, col.b / 255.0)
        cr.fill_preserve()
        cr.set_source_rgba(0.0, 0.0, 0.0, 0.75)
        cr.set_line_width(3.0)
        cr.stroke_preserve()
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.96)
        cr.set_line_width(1.6)
        cr.stroke()


class ColorControlPanel(Gtk.Box):
    """Composite color picker: HSV ColorWheel, Hex entry, RGB & Value sliders, and swatches."""

    def __init__(
        self,
        on_color_changed: Optional[Callable[[RGBColor], None]] = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._on_color_changed = on_color_changed
        self._updating = False
        self._color = RGBColor(255, 0, 34)

        # Top split: Wheel on left, Hex + RGB + Value sliders on right
        top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        top_row.set_valign(Gtk.Align.CENTER)
        self.append(top_row)

        self.wheel = ColorWheel(on_color_changed=self._on_wheel_changed)
        self.wheel.set_valign(Gtk.Align.CENTER)
        top_row.append(self.wheel)

        sliders_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        sliders_box.set_hexpand(True)
        sliders_box.set_valign(Gtk.Align.CENTER)
        top_row.append(sliders_box)

        # Preview dot + Hex input row
        hex_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        sliders_box.append(hex_row)

        self._preview_area = Gtk.DrawingArea()
        self._preview_area.set_size_request(32, 32)
        self._preview_area.set_draw_func(self._draw_preview)
        hex_row.append(self._preview_area)

        hex_label = Gtk.Label(label="Hex")
        hex_label.add_css_class("dim-label")
        hex_row.append(hex_label)

        self._hex_entry = Gtk.Entry()
        self._hex_entry.set_max_length(7)
        self._hex_entry.set_width_chars(9)
        self._hex_entry.set_hexpand(True)
        self._hex_entry.add_css_class("monospace")
        self._hex_entry.set_text(self._color.to_hex())
        self._hex_entry.connect("activate", self._on_hex_activated)
        self._hex_entry.connect("changed", self._on_hex_changed)
        hex_row.append(self._hex_entry)

        # R, G, B sliders
        self._r_scale, self._r_val = self._make_channel_row("R", 255, "red-slider", sliders_box)
        self._g_scale, self._g_val = self._make_channel_row("G", 255, "green-slider", sliders_box)
        self._b_scale, self._b_val = self._make_channel_row("B", 255, "blue-slider", sliders_box)
        self._v_scale, self._v_val = self._make_channel_row("V", 100, "value-slider", sliders_box)

        # Quick Swatches row
        swatches_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        swatches_box.set_halign(Gtk.Align.CENTER)
        swatches_box.add_css_class("swatch-row")
        self.append(swatches_box)

        for name, hex_code in QUICK_SWATCHES:
            btn = Gtk.Button()
            btn.set_tooltip_text(f"{name} ({hex_code})")
            btn.add_css_class("swatch-button")
            btn.set_size_request(28, 28)

            swatch_dot = Gtk.DrawingArea()
            swatch_dot.set_size_request(20, 20)
            c = RGBColor.from_hex(hex_code)
            swatch_dot.set_draw_func(self._make_swatch_drawer(c))
            btn.set_child(swatch_dot)
            btn.connect("clicked", lambda _b, col=c: self._apply_swatch(col))
            swatches_box.append(btn)

        self.set_color(self._color)

    @staticmethod
    def _make_swatch_drawer(c: RGBColor):
        def _draw(_area: Gtk.DrawingArea, cr: cairo.Context, w: int, h: int) -> None:
            cx, cy = w / 2.0, h / 2.0
            rad = min(w, h) / 2.0 - 1.5
            cr.arc(cx, cy, rad, 0, 2.0 * math.pi)
            cr.set_source_rgb(c.r / 255.0, c.g / 255.0, c.b / 255.0)
            cr.fill_preserve()
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.25)
            cr.set_line_width(1.2)
            cr.stroke()

        return _draw

    def _make_channel_row(
        self, label_text: str, upper: int, css_class: str, parent: Gtk.Box
    ) -> Tuple[Gtk.Scale, Gtk.Label]:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl = Gtk.Label(label=label_text)
        lbl.set_width_chars(2)
        lbl.add_css_class("channel-label")
        row.append(lbl)

        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, upper, 1)
        scale.set_draw_value(False)
        scale.set_hexpand(True)
        scale.add_css_class(css_class)
        scale.connect("value-changed", self._on_slider_changed, label_text)
        row.append(scale)

        val_lbl = Gtk.Label(label="0")
        val_lbl.set_width_chars(4)
        val_lbl.set_xalign(1.0)
        val_lbl.add_css_class("monospace")
        val_lbl.add_css_class("dim-label")
        row.append(val_lbl)

        parent.append(row)
        return scale, val_lbl

    def _draw_preview(
        self, _area: Gtk.DrawingArea, cr: cairo.Context, w: int, h: int
    ) -> None:
        r = min(w, h) / 2.0 - 2.0
        cr.arc(w / 2.0, h / 2.0, r, 0, 2.0 * math.pi)
        cr.set_source_rgb(self._color.r / 255.0, self._color.g / 255.0, self._color.b / 255.0)
        cr.fill_preserve()
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.35)
        cr.set_line_width(1.5)
        cr.stroke()

    def get_color(self) -> RGBColor:
        return self._color

    def set_color(self, color: RGBColor) -> None:
        """Programmatically sync all controls to color without emitting callback."""
        self._updating = True
        try:
            self._color = color
            self.wheel.set_color(color)
            self._r_scale.set_value(color.r)
            self._g_scale.set_value(color.g)
            self._b_scale.set_value(color.b)
            self._r_val.set_text(str(color.r))
            self._g_val.set_text(str(color.g))
            self._b_val.set_text(str(color.b))

            val_pct = round(self.wheel.get_value() * 100)
            self._v_scale.set_value(val_pct)
            self._v_val.set_text(f"{val_pct}%")

            hex_text = color.to_hex()
            if self._hex_entry.get_text().upper() != hex_text:
                self._hex_entry.set_text(hex_text)
            self._preview_area.queue_draw()
        finally:
            self._updating = False

    def _emit_color(self, color: RGBColor) -> None:
        self.set_color(color)
        if self._on_color_changed is not None:
            self._on_color_changed(color)

    def _on_wheel_changed(self, color: RGBColor) -> None:
        if self._updating:
            return
        self._emit_color(color)

    def _on_slider_changed(self, _scale: Gtk.Scale, channel: str) -> None:
        if self._updating:
            return
        if channel == "V":
            val = self._v_scale.get_value() / 100.0
            self._updating = True
            self.wheel.set_value(val, emit=False)
            new_color = self.wheel.get_color()
            self._updating = False
            self._emit_color(new_color)
        else:
            new_color = RGBColor(
                round(self._r_scale.get_value()),
                round(self._g_scale.get_value()),
                round(self._b_scale.get_value()),
            )
            self._emit_color(new_color)

    def _on_hex_changed(self, entry: Gtk.Entry) -> None:
        if self._updating:
            return
        text = entry.get_text().strip()
        cleaned = text.lstrip("#")
        if len(cleaned) == 6:
            try:
                color = RGBColor.from_hex(cleaned)
                self._emit_color(color)
            except ValueError:
                pass

    def _on_hex_activated(self, entry: Gtk.Entry) -> None:
        if self._updating:
            return
        try:
            color = RGBColor.from_hex(entry.get_text())
            self._emit_color(color)
        except ValueError:
            self._updating = True
            entry.set_text(self._color.to_hex())
            self._updating = False

    def _apply_swatch(self, color: RGBColor) -> None:
        self._emit_color(color)

"""Main GTK4 + Libadwaita window for OMEN RGB Control."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Callable, Dict, Optional

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk

from .backend import AsyncHardwareWriter, OmenRGBController, RGBColor, ZONES, ZONE_LABELS
from .daemon import pid_file_for_config, spawn_daemon, stop_daemon
from .effects import ANIMATED_MODES, EFFECT_MODES, EffectsEngine
from .permissions import default_rules_source, install_udev_rule_async
from .profiles import BUILTIN_PRESETS, ProfileManager, normalize_state
from .widgets.color_wheel import ColorControlPanel
from .widgets.keyboard_view import KeyboardView


class OmenRGBWindow(Adw.ApplicationWindow):
    """Main application window controlling the 4-zone HP OMEN RGB keyboard."""

    def __init__(
        self,
        application: Adw.Application,
        controller: OmenRGBController,
        profile_manager: ProfileManager,
        mock_mode: bool = False,
    ) -> None:
        super().__init__(application=application)
        self.controller = controller
        self.profile_manager = profile_manager
        self.mock_mode = mock_mode

        self._closing = False
        self._syncing_ui = False
        self._save_timer_id: Optional[int] = None

        # Core lighting state
        self._selected_zone: str = "all"
        self._mode: str = "static"
        self._power_on: bool = True
        self._brightness: int = 255
        self._speed: float = 0.5
        self._direction: int = 1
        self._active_color_slot: str = "primary"  # "primary" or "secondary"
        self._primary_color: RGBColor = RGBColor(255, 0, 34)
        self._secondary_color: RGBColor = RGBColor(0, 229, 255)
        self._zone_colors: Dict[str, RGBColor] = {
            "left": RGBColor(204, 0, 24),
            "wasd": RGBColor(255, 0, 34),
            "center": RGBColor(170, 0, 20),
            "right": RGBColor(204, 0, 24),
        }
        self._display_colors: Dict[str, RGBColor] = dict(self._zone_colors)

        self._hw_writer = AsyncHardwareWriter(self.controller)
        self._effects = EffectsEngine(on_frame=self._on_effect_frame, fps=16.0)

        self._zone_buttons: Dict[str, Gtk.ToggleButton] = {}
        self._zone_dots: Dict[str, Gtk.DrawingArea] = {}
        self._mode_buttons: Dict[str, Gtk.ToggleButton] = {}

        self.set_title("OMEN RGB Control")
        self.set_default_size(940, 740)
        self.set_size_request(760, 620)
        self.add_css_class("omen-window")
        self.connect("close-request", self._on_close_request)

        self._build_actions()
        self._build_ui()
        self._init_from_hardware_and_config()

    def _build_actions(self) -> None:
        sync_action = Gio.SimpleAction.new("sync-hw", None)
        sync_action.connect("activate", lambda *_: self._sync_from_hardware(notify=True))
        self.add_action(sync_action)

        perm_action = Gio.SimpleAction.new("grant-perms", None)
        perm_action.connect("activate", lambda *_: self._on_grant_permissions())
        self.add_action(perm_action)

        about_action = Gio.SimpleAction.new("about", None)
        about_action.connect("activate", lambda *_: self._show_about())
        self.add_action(about_action)

    def _build_ui(self) -> None:
        self._toast_overlay = Adw.ToastOverlay()
        self.set_content(self._toast_overlay)

        toolbar_view = Adw.ToolbarView()
        self._toast_overlay.set_child(toolbar_view)

        # Header Bar
        header = Adw.HeaderBar()
        header.add_css_class("omen-header")
        toolbar_view.add_top_bar(header)

        title_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title_box.set_valign(Gtk.Align.CENTER)
        title_lbl = Gtk.Label(label="OMEN RGB Control")
        title_lbl.add_css_class("omen-title-badge")
        title_box.append(title_lbl)

        if self.mock_mode:
            mock_pill = Gtk.Label(label="MOCK")
            mock_pill.add_css_class("caption")
            mock_pill.add_css_class("dim-label")
            title_box.append(mock_pill)

        header.set_title_widget(title_box)

        # Header right controls: Brightness + Power + Menu
        header_controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        header_controls.set_valign(Gtk.Align.CENTER)
        header.pack_end(header_controls)

        bri_icon = Gtk.Image.new_from_icon_name("display-brightness-symbolic")
        bri_icon.set_tooltip_text("Master Keyboard Brightness")
        header_controls.append(bri_icon)

        self._brightness_scale = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, 0, 100, 1
        )
        self._brightness_scale.set_size_request(125, -1)
        self._brightness_scale.set_draw_value(False)
        self._brightness_scale.add_css_class("omen-accent-slider")
        self._brightness_scale.set_tooltip_text("Master Brightness (0–100%)")
        self._brightness_scale.connect("value-changed", self._on_brightness_changed)
        header_controls.append(self._brightness_scale)

        self._brightness_lbl = Gtk.Label(label="100%")
        self._brightness_lbl.set_width_chars(4)
        self._brightness_lbl.set_xalign(1.0)
        self._brightness_lbl.add_css_class("monospace")
        self._brightness_lbl.add_css_class("dim-label")
        header_controls.append(self._brightness_lbl)

        self._power_switch = Gtk.Switch()
        self._power_switch.set_valign(Gtk.Align.CENTER)
        self._power_switch.add_css_class("omen-power-switch")
        self._power_switch.set_tooltip_text("Toggle Keyboard Backlight")
        self._power_switch.connect("state-set", self._on_power_toggled)
        header_controls.append(self._power_switch)

        menu = Gio.Menu()
        menu.append("Sync from Hardware", "win.sync-hw")
        menu.append("Grant RGB Permissions", "win.grant-perms")
        menu.append("About OMEN RGB Control", "win.about")

        menu_btn = Gtk.MenuButton()
        menu_btn.set_icon_name("open-menu-symbolic")
        menu_btn.set_menu_model(menu)
        header_controls.append(menu_btn)

        # Permission Banner
        self._perm_banner = Adw.Banner()
        self._perm_banner.set_title(
            "Write permission required for keyboard LED sysfs nodes (no udev rule active)"
        )
        self._perm_banner.set_button_label("Grant Permissions")
        self._perm_banner.connect("button-clicked", lambda *_: self._on_grant_permissions())
        toolbar_view.add_top_bar(self._perm_banner)

        # Scrollable Main Body
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_vexpand(True)
        toolbar_view.set_content(scrolled)

        clamp = Adw.Clamp()
        clamp.set_maximum_size(1060)
        clamp.set_tightening_threshold(800)
        scrolled.set_child(clamp)

        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        main_box.set_margin_top(16)
        main_box.set_margin_bottom(20)
        main_box.set_margin_start(18)
        main_box.set_margin_end(18)
        clamp.set_child(main_box)

        # 1. Interactive Keyboard Visualizer Card
        kbd_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        kbd_card.add_css_class("omen-card")
        main_box.append(kbd_card)

        self._keyboard_view = KeyboardView(on_zone_selected=self._on_keyboard_zone_clicked)
        kbd_card.append(self._keyboard_view)

        zone_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        zone_bar.set_halign(Gtk.Align.CENTER)
        kbd_card.append(zone_bar)

        first_zone_btn: Optional[Gtk.ToggleButton] = None
        for zone_id, label in [("all", "All Zones")] + [(z, ZONE_LABELS[z]) for z in ZONES]:
            btn = Gtk.ToggleButton()
            btn.add_css_class("zone-pill")
            if first_zone_btn is None:
                first_zone_btn = btn
                btn.set_active(True)
            else:
                btn.set_group(first_zone_btn)

            btn_content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            if zone_id != "all":
                dot = Gtk.DrawingArea()
                dot.set_size_request(10, 10)
                dot.set_valign(Gtk.Align.CENTER)
                dot.set_draw_func(self._make_zone_dot_drawer(zone_id))
                self._zone_dots[zone_id] = dot
                btn_content.append(dot)

            lbl = Gtk.Label(label=label)
            btn_content.append(lbl)
            btn.set_child(btn_content)
            btn.connect("toggled", self._on_zone_pill_toggled, zone_id)
            self._zone_buttons[zone_id] = btn
            zone_bar.append(btn)

        # 2. Two-Column Controls Row
        columns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        columns.set_hexpand(True)
        main_box.append(columns)

        # Left Column: Lighting Mode + Effect Options + Color Picker
        left_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        left_card.add_css_class("omen-card")
        left_card.set_hexpand(True)
        columns.append(left_card)

        mode_header = Gtk.Label(label="LIGHTING MODE")
        mode_header.set_xalign(0.0)
        mode_header.add_css_class("section-title")
        left_card.append(mode_header)

        mode_flow = Gtk.FlowBox()
        mode_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        mode_flow.set_max_children_per_line(3)
        mode_flow.set_min_children_per_line(3)
        mode_flow.set_row_spacing(6)
        mode_flow.set_column_spacing(6)
        mode_flow.set_homogeneous(True)
        left_card.append(mode_flow)

        first_mode_btn: Optional[Gtk.ToggleButton] = None
        for mode_id, mode_label in EFFECT_MODES:
            btn = Gtk.ToggleButton(label=mode_label)
            btn.add_css_class("mode-pill")
            if first_mode_btn is None:
                first_mode_btn = btn
                btn.set_active(True)
            else:
                btn.set_group(first_mode_btn)
            btn.connect("toggled", self._on_mode_toggled, mode_id)
            self._mode_buttons[mode_id] = btn
            mode_flow.append(btn)

        # Contextual Effect Parameters Box
        self._effect_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self._effect_box.add_css_class("effect-controls-box")
        left_card.append(self._effect_box)

        speed_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self._effect_box.append(speed_row)
        speed_lbl = Gtk.Label(label="Speed")
        speed_lbl.set_width_chars(7)
        speed_lbl.set_xalign(0.0)
        speed_lbl.add_css_class("dim-label")
        speed_row.append(speed_lbl)

        self._speed_scale = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, 5, 100, 1
        )
        self._speed_scale.set_value(50)
        self._speed_scale.set_draw_value(False)
        self._speed_scale.set_hexpand(True)
        self._speed_scale.add_css_class("omen-accent-slider")
        self._speed_scale.connect("value-changed", self._on_speed_changed)
        speed_row.append(self._speed_scale)

        self._speed_val_lbl = Gtk.Label(label="50%")
        self._speed_val_lbl.set_width_chars(4)
        self._speed_val_lbl.set_xalign(1.0)
        self._speed_val_lbl.add_css_class("monospace")
        self._speed_val_lbl.add_css_class("dim-label")
        speed_row.append(self._speed_val_lbl)

        # Direction & Color A/B sub-row
        self._extra_effect_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=10
        )
        self._effect_box.append(self._extra_effect_row)

        self._dir_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        dir_lbl = Gtk.Label(label="Direction")
        dir_lbl.add_css_class("dim-label")
        self._dir_box.append(dir_lbl)
        self._dir_lr_btn = Gtk.ToggleButton(label="L → R")
        self._dir_lr_btn.add_css_class("sub-pill")
        self._dir_lr_btn.set_active(True)
        self._dir_lr_btn.connect("toggled", self._on_direction_toggled, 1)
        self._dir_rl_btn = Gtk.ToggleButton(label="R → L")
        self._dir_rl_btn.add_css_class("sub-pill")
        self._dir_rl_btn.set_group(self._dir_lr_btn)
        self._dir_rl_btn.connect("toggled", self._on_direction_toggled, -1)
        self._dir_box.append(self._dir_lr_btn)
        self._dir_box.append(self._dir_rl_btn)
        self._extra_effect_row.append(self._dir_box)

        self._slot_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._slot_box.set_hexpand(True)
        self._slot_box.set_halign(Gtk.Align.END)
        slot_lbl = Gtk.Label(label="Edit")
        slot_lbl.add_css_class("dim-label")
        self._slot_box.append(slot_lbl)
        self._slot_a_btn = Gtk.ToggleButton(label="Color A")
        self._slot_a_btn.add_css_class("sub-pill")
        self._slot_a_btn.set_active(True)
        self._slot_a_btn.connect("toggled", self._on_color_slot_toggled, "primary")
        self._slot_b_btn = Gtk.ToggleButton(label="Color B")
        self._slot_b_btn.add_css_class("sub-pill")
        self._slot_b_btn.set_group(self._slot_a_btn)
        self._slot_b_btn.connect("toggled", self._on_color_slot_toggled, "secondary")
        self._slot_box.append(self._slot_a_btn)
        self._slot_box.append(self._slot_b_btn)
        self._extra_effect_row.append(self._slot_box)

        # Color Wheel + RGB/Hex/Swatches
        self._color_title = Gtk.Label(label="COLOR PICKER — ALL ZONES")
        self._color_title.set_xalign(0.0)
        self._color_title.add_css_class("section-title")
        left_card.append(self._color_title)

        self._color_panel = ColorControlPanel(
            on_color_changed=self._on_color_picker_changed
        )
        left_card.append(self._color_panel)

        # Right Column: Built-in Presets & Saved Profiles
        right_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        right_card.add_css_class("omen-card")
        right_card.set_size_request(330, -1)
        columns.append(right_card)

        presets_hdr = Gtk.Label(label="BUILT-IN PRESETS")
        presets_hdr.set_xalign(0.0)
        presets_hdr.add_css_class("section-title")
        right_card.append(presets_hdr)

        preset_grid = Gtk.Grid()
        preset_grid.set_row_spacing(8)
        preset_grid.set_column_spacing(8)
        preset_grid.set_column_homogeneous(True)
        right_card.append(preset_grid)

        for idx, preset in enumerate(BUILTIN_PRESETS):
            btn = self._build_preset_button(preset)
            preset_grid.attach(btn, idx % 2, idx // 2, 1, 1)

        sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        sep.set_margin_top(4)
        sep.set_margin_bottom(2)
        right_card.append(sep)

        profiles_hdr = Gtk.Label(label="MY PROFILES")
        profiles_hdr.set_xalign(0.0)
        profiles_hdr.add_css_class("section-title")
        right_card.append(profiles_hdr)

        save_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        right_card.append(save_row)

        self._profile_entry = Gtk.Entry()
        self._profile_entry.set_placeholder_text("New profile name...")
        self._profile_entry.set_hexpand(True)
        self._profile_entry.connect("activate", lambda *_: self._on_save_profile_clicked())
        save_row.append(self._profile_entry)

        save_btn = Gtk.Button(label="Save")
        save_btn.add_css_class("omen-primary-btn")
        save_btn.connect("clicked", lambda *_: self._on_save_profile_clicked())
        save_row.append(save_btn)

        prof_scroll = Gtk.ScrolledWindow()
        prof_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        prof_scroll.set_min_content_height(130)
        prof_scroll.set_vexpand(True)
        right_card.append(prof_scroll)

        self._profiles_list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        prof_scroll.set_child(self._profiles_list_box)

    def _make_zone_dot_drawer(self, zone_id: str) -> Callable:
        def _draw(_area: Gtk.DrawingArea, cr: cairo.Context, w: int, h: int) -> None:
            c = self._display_colors.get(zone_id, RGBColor(0, 0, 0))
            rad = min(w, h) / 2.0 - 0.5
            cr.arc(w / 2.0, h / 2.0, rad, 0, 2.0 * math.pi)
            if self._power_on and self._brightness > 0:
                cr.set_source_rgb(c.r / 255.0, c.g / 255.0, c.b / 255.0)
            else:
                cr.set_source_rgb(0.25, 0.27, 0.32)
            cr.fill()

        return _draw

    def _build_preset_button(self, preset: Dict[str, Any]) -> Gtk.Button:
        btn = Gtk.Button()
        btn.add_css_class("preset-btn")
        btn.set_tooltip_text(preset.get("description", preset["name"]))

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        btn.set_child(box)

        strip = Gtk.DrawingArea()
        strip.set_content_height(7)
        strip.set_hexpand(True)
        zone_cols = [
            RGBColor.from_hex(preset["zones"][z]) for z in ZONES
        ]
        strip.set_draw_func(self._make_strip_drawer(zone_cols))
        box.append(strip)

        lbl = Gtk.Label(label=preset["name"])
        lbl.set_xalign(0.0)
        lbl.add_css_class("preset-name")
        box.append(lbl)

        btn.connect("clicked", lambda *_: self._apply_state_dict(preset, toast_name=preset["name"]))
        return btn

    @staticmethod
    def _make_strip_drawer(colors: list[RGBColor]) -> Callable:
        def _draw(_area: Gtk.DrawingArea, cr: cairo.Context, w: int, h: int) -> None:
            seg_w = w / max(1, len(colors))
            for idx, col in enumerate(colors):
                cr.rectangle(idx * seg_w, 0, seg_w + 0.5, h)
                cr.set_source_rgb(col.r / 255.0, col.g / 255.0, col.b / 255.0)
                cr.fill()

        return _draw

    def _refresh_permission_banner(self) -> None:
        if self.mock_mode:
            self._perm_banner.set_revealed(False)
            return
        has_perm = self.controller.has_write_permission()
        self._perm_banner.set_revealed(not has_perm)

    def _init_from_hardware_and_config(self) -> None:
        if not self.mock_mode:
            stop_daemon(pid_file_for_config(self.profile_manager.config_path))
        self._refresh_permission_banner()

        if self.profile_manager.has_saved_config:
            saved = self.profile_manager.active_state
            self._mode = str(saved.get("mode", "static"))
            self._power_on = bool(saved.get("power_on", True))
            self._brightness = int(saved.get("brightness", 255))
            self._speed = float(saved.get("speed", 0.5))
            self._direction = int(saved.get("direction", 1))
            self._primary_color = RGBColor.from_hex(saved.get("primary_color", "#FF0022"))
            self._secondary_color = RGBColor.from_hex(saved.get("secondary_color", "#00E5FF"))
            saved_zones = saved.get("zones", {})
            for z in ZONES:
                self._zone_colors[z] = RGBColor.from_hex(
                    saved_zones.get(z, self._zone_colors[z].to_hex())
                )
            self._sync_ui_widgets()
            self._apply_to_engine_and_hardware()
            self._update_keyboard_preview(self._effects.current_frame())
        else:
            self._sync_from_hardware(notify=False)

        self._refresh_custom_profiles_list()

    def _sync_from_hardware(self, notify: bool = False) -> None:
        """Read live RGB colors and brightness from sysfs without overwriting hardware."""
        states = self.controller.read_all()
        if states:
            max_b = 0
            for z, st in states.items():
                self._zone_colors[z] = st.color
                max_b = max(max_b, st.brightness)
            if max_b == 0:
                self._power_on = False
                saved_b = int(self.profile_manager.active_state.get("brightness", 255))
                self._brightness = saved_b if saved_b > 0 else 255
            else:
                self._power_on = True
                self._brightness = max_b

        self._effects.stop()
        self._mode = "static"
        self._sync_ui_widgets()
        self._update_keyboard_preview(self._zone_colors)

        if notify:
            self.show_toast("Synced colors from keyboard hardware")

    def _sync_ui_widgets(self) -> None:
        self._syncing_ui = True
        try:
            bri_pct = round((self._brightness / 255.0) * 100)
            self._brightness_scale.set_value(bri_pct)
            self._brightness_lbl.set_text(f"{bri_pct}%")
            self._power_switch.set_active(self._power_on)
            self._power_switch.set_state(self._power_on)

            if self._mode in self._mode_buttons:
                self._mode_buttons[self._mode].set_active(True)

            spd_pct = round(self._speed * 100)
            self._speed_scale.set_value(spd_pct)
            self._speed_val_lbl.set_text(f"{spd_pct}%")

            if self._direction >= 0:
                self._dir_lr_btn.set_active(True)
            else:
                self._dir_rl_btn.set_active(True)

            self._update_contextual_controls()
            self._sync_color_picker_to_selection()
        finally:
            self._syncing_ui = False

    def _update_contextual_controls(self) -> None:
        is_animated = self._mode in ANIMATED_MODES
        self._effect_box.set_visible(is_animated)
        self._dir_box.set_visible(self._mode in ("rainbow_wave", "dual_gradient"))
        self._slot_box.set_visible(self._mode in ("dual_gradient", "pulse"))
        self._extra_effect_row.set_visible(
            self._dir_box.get_visible() or self._slot_box.get_visible()
        )

        # Update color picker section heading
        if self._mode in ("dual_gradient", "pulse"):
            slot_name = "COLOR A" if self._active_color_slot == "primary" else "COLOR B"
            self._color_title.set_text(f"EFFECT {slot_name}")
        elif self._mode == "rainbow_wave":
            self._color_title.set_text("SPECTRUM BRIGHTNESS / TINT")
        elif self._mode == "color_cycle":
            self._color_title.set_text("COLOR PREVIEW (AUTO-CYCLING)")
        elif self._selected_zone == "all":
            self._color_title.set_text("COLOR PICKER — ALL ZONES")
        else:
            lbl = ZONE_LABELS.get(self._selected_zone, self._selected_zone).upper()
            self._color_title.set_text(f"COLOR PICKER — {lbl} ZONE")

    def _sync_color_picker_to_selection(self) -> None:
        if self._mode in ("dual_gradient", "pulse"):
            target = (
                self._primary_color
                if self._active_color_slot == "primary"
                else self._secondary_color
            )
        elif self._selected_zone == "all":
            target = self._zone_colors.get("wasd", self._primary_color)
        else:
            target = self._zone_colors.get(self._selected_zone, self._primary_color)
        self._color_panel.set_color(target)

    def _schedule_save(self) -> None:
        if self._closing:
            return
        if self._save_timer_id is not None:
            GLib.source_remove(self._save_timer_id)
        self._save_timer_id = GLib.timeout_add(300, self._flush_debounced_save)

    def _flush_debounced_save(self) -> bool:
        self._save_timer_id = None
        if not self._closing:
            self.profile_manager.save(self._current_state_dict())
        return False

    def _apply_to_engine_and_hardware(self) -> None:
        self._effects.configure(
            mode=self._mode,
            zone_colors=self._zone_colors,
            primary_color=self._primary_color,
            secondary_color=self._secondary_color,
            speed=self._speed,
            direction=self._direction,
            power_on=self._power_on,
        )

    def _on_effect_frame(self, frame_colors: Dict[str, RGBColor]) -> None:
        """Called by EffectsEngine on static updates or animation ticks."""
        self._hw_writer.submit(
            frame_colors,
            self._brightness,
            power_on=self._power_on,
        )
        if not self._closing:
            colors_copy = dict(frame_colors)
            GLib.idle_add(lambda: self._update_keyboard_preview(colors_copy) or False)

    def _update_keyboard_preview(self, colors: Dict[str, RGBColor]) -> bool:
        if self._closing:
            return False
        self._display_colors = dict(colors)
        self._keyboard_view.set_zone_colors(
            colors, self._brightness, power_on=self._power_on
        )
        for dot in self._zone_dots.values():
            dot.queue_draw()
        return False

    def _on_keyboard_zone_clicked(self, zone: str) -> None:
        if zone in self._zone_buttons:
            self._zone_buttons[zone].set_active(True)

    def _on_zone_pill_toggled(self, btn: Gtk.ToggleButton, zone_id: str) -> None:
        if not btn.get_active() or self._syncing_ui:
            return
        self._selected_zone = zone_id
        self._keyboard_view.set_selected_zone(zone_id)
        self._syncing_ui = True
        try:
            self._update_contextual_controls()
            self._sync_color_picker_to_selection()
        finally:
            self._syncing_ui = False

    def _on_mode_toggled(self, btn: Gtk.ToggleButton, mode_id: str) -> None:
        if not btn.get_active() or self._syncing_ui:
            return
        self._mode = mode_id
        self._syncing_ui = True
        try:
            self._update_contextual_controls()
            self._sync_color_picker_to_selection()
        finally:
            self._syncing_ui = False
        self._apply_to_engine_and_hardware()
        self._schedule_save()

    def _on_brightness_changed(self, scale: Gtk.Scale) -> None:
        if self._syncing_ui:
            return
        pct = round(scale.get_value())
        self._brightness = max(0, min(255, round(pct * 255 / 100.0)))
        self._brightness_lbl.set_text(f"{pct}%")

        if self._brightness > 0 and not self._power_on:
            self._power_on = True
            self._syncing_ui = True
            self._power_switch.set_active(True)
            self._power_switch.set_state(True)
            self._syncing_ui = False

        if self._mode in ANIMATED_MODES and self._power_on:
            # Animation ticks will pick up new brightness immediately on next frame
            self._update_keyboard_preview(self._effects.current_frame())
        else:
            self._apply_to_engine_and_hardware()
        self._schedule_save()

    def _on_power_toggled(self, switch: Gtk.Switch, state: bool) -> bool:
        if self._syncing_ui:
            switch.set_state(state)
            return True
        self._power_on = bool(state)
        switch.set_state(self._power_on)
        self._apply_to_engine_and_hardware()
        self._schedule_save()
        return True

    def _on_speed_changed(self, scale: Gtk.Scale) -> None:
        if self._syncing_ui:
            return
        pct = round(scale.get_value())
        self._speed = max(0.05, min(1.0, pct / 100.0))
        self._speed_val_lbl.set_text(f"{pct}%")
        self._apply_to_engine_and_hardware()
        self._schedule_save()

    def _on_direction_toggled(self, btn: Gtk.ToggleButton, direction: int) -> None:
        if not btn.get_active() or self._syncing_ui:
            return
        self._direction = direction
        self._apply_to_engine_and_hardware()
        self._schedule_save()

    def _on_color_slot_toggled(self, btn: Gtk.ToggleButton, slot: str) -> None:
        if not btn.get_active() or self._syncing_ui:
            return
        self._active_color_slot = slot
        self._syncing_ui = True
        try:
            self._update_contextual_controls()
            self._sync_color_picker_to_selection()
        finally:
            self._syncing_ui = False

    def _on_color_picker_changed(self, color: RGBColor) -> None:
        if self._syncing_ui:
            return

        if self._mode in ("dual_gradient", "pulse"):
            if self._active_color_slot == "primary":
                self._primary_color = color
            else:
                self._secondary_color = color
        elif self._mode == "rainbow_wave":
            self._primary_color = color
        else:
            self._primary_color = color
            if self._selected_zone == "all":
                for z in ZONES:
                    self._zone_colors[z] = color
            else:
                self._zone_colors[self._selected_zone] = color

        self._apply_to_engine_and_hardware()
        self._schedule_save()

    def _current_state_dict(self) -> Dict[str, Any]:
        return {
            "mode": self._mode,
            "power_on": self._power_on,
            "brightness": self._brightness,
            "speed": self._speed,
            "direction": self._direction,
            "primary_color": self._primary_color.to_hex(),
            "secondary_color": self._secondary_color.to_hex(),
            "zones": {z: self._zone_colors[z].to_hex() for z in ZONES},
        }

    def _apply_state_dict(
        self, raw_state: Dict[str, Any], toast_name: Optional[str] = None
    ) -> None:
        st = normalize_state(raw_state)
        self._mode = st["mode"]
        self._power_on = st["power_on"]
        self._brightness = st["brightness"]
        self._speed = st["speed"]
        self._direction = st["direction"]
        self._primary_color = RGBColor.from_hex(st["primary_color"])
        self._secondary_color = RGBColor.from_hex(st["secondary_color"])
        for z in ZONES:
            self._zone_colors[z] = RGBColor.from_hex(st["zones"][z])

        self._sync_ui_widgets()
        self._apply_to_engine_and_hardware()
        self._schedule_save()

        if toast_name:
            self.show_toast(f"Applied “{toast_name}”")

    def _on_save_profile_clicked(self) -> None:
        name = self._profile_entry.get_text().strip()
        if not name:
            self.show_toast("Enter a profile name first")
            return
        saved_name = self.profile_manager.save_profile(name, self._current_state_dict())
        self._profile_entry.set_text("")
        self._refresh_custom_profiles_list()
        self.show_toast(f"Saved profile “{saved_name}”")

    def _refresh_custom_profiles_list(self) -> None:
        child = self._profiles_list_box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._profiles_list_box.remove(child)
            child = nxt

        names = self.profile_manager.list_custom_profiles()
        if not names:
            empty_lbl = Gtk.Label(
                label="No saved profiles yet.\nCustomize your colors and save one above."
            )
            empty_lbl.set_justify(Gtk.Justification.CENTER)
            empty_lbl.add_css_class("dim-label")
            empty_lbl.set_margin_top(16)
            self._profiles_list_box.append(empty_lbl)
            return

        for name in names:
            prof = self.profile_manager.custom_profiles[name]
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.add_css_class("profile-row")

            strip = Gtk.DrawingArea()
            strip.set_size_request(36, 16)
            strip.set_valign(Gtk.Align.CENTER)
            cols = [RGBColor.from_hex(prof["zones"][z]) for z in ZONES]
            strip.set_draw_func(self._make_strip_drawer(cols))
            row.append(strip)

            apply_btn = Gtk.Button(label=name)
            apply_btn.add_css_class("flat")
            apply_btn.set_hexpand(True)
            apply_btn.get_child().set_xalign(0.0)
            apply_btn.connect(
                "clicked",
                lambda _b, n=name, p=prof: self._apply_state_dict(p, toast_name=n),
            )
            row.append(apply_btn)

            del_btn = Gtk.Button.new_from_icon_name("user-trash-symbolic")
            del_btn.add_css_class("flat")
            del_btn.set_tooltip_text(f"Delete {name}")
            del_btn.connect("clicked", lambda _b, n=name: self._on_delete_profile(n))
            row.append(del_btn)

            self._profiles_list_box.append(row)

    def _on_delete_profile(self, name: str) -> None:
        if self.profile_manager.delete_profile(name):
            self._refresh_custom_profiles_list()
            self.show_toast(f"Deleted profile “{name}”")

    def _on_grant_permissions(self) -> None:
        if self.mock_mode:
            self.show_toast("Running in mock hardware mode")
            return
        self._perm_banner.set_button_label("Authorizing...")
        install_udev_rule_async(default_rules_source(), self._on_permissions_result)

    def _on_permissions_result(self, ok: bool, message: str) -> None:
        self._perm_banner.set_button_label("Grant Permissions")
        self._refresh_permission_banner()
        self.show_toast(message)
        if ok:
            self.controller.invalidate_cache()
            self._apply_to_engine_and_hardware()

    def _show_about(self) -> None:
        about = Adw.AboutWindow(
            transient_for=self,
            application_name="OMEN RGB Control",
            application_icon="omen-rgb-control",
            version="1.0.0",
            developer_name="OMEN Linux Community",
            comments=(
                "Native 4-zone RGB keyboard backlight controller for HP OMEN laptops "
                "using the Linux multicolor LED sysfs interface."
            ),
            license_type=Gtk.License.GPL_3_0,
        )
        about.present()

    def show_toast(self, message: str) -> None:
        toast = Adw.Toast.new(message)
        toast.set_timeout(3)
        self._toast_overlay.add_toast(toast)

    def _on_close_request(self, _window: Gtk.Window) -> bool:
        if self._save_timer_id is not None:
            GLib.source_remove(self._save_timer_id)
            self._save_timer_id = None
        self._closing = True
        self._effects.stop()
        self.profile_manager.save(self._current_state_dict())
        self._hw_writer.stop()

        if not self.mock_mode and self.controller.has_write_permission():
            if self._power_on and self._mode in ANIMATED_MODES:
                main_script = Path(__file__).resolve().parent.parent / "main.py"
                spawn_daemon(
                    main_script,
                    self.controller.leds_base_path,
                    self.profile_manager.config_path,
                )
            else:
                self.controller.write_all(
                    self._zone_colors,
                    self._brightness,
                    power_on=self._power_on,
                    force=True,
                )
        return False


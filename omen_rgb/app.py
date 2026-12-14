"""GTK4 / Libadwaita application lifecycle for OMEN RGB Control."""

from __future__ import annotations

import os
import signal
from pathlib import Path
from typing import Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk

from .backend import OmenRGBController
from .profiles import ProfileManager
from .window import OmenRGBWindow

APP_ID = "com.omen.RgbControl"


class OmenRGBApplication(Adw.Application):
    """Main Adw.Application managing styling, icon search path, and main window."""

    def __init__(
        self,
        leds_base_path: Optional[Path] = None,
        config_path: Optional[Path] = None,
        mock_mode: bool = False,
    ) -> None:
        super().__init__(application_id=APP_ID)
        self.leds_base_path = leds_base_path or Path("/sys/class/leds")
        self.config_path = config_path
        self.mock_mode = mock_mode
        self._window: Optional[OmenRGBWindow] = None

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        style_mgr = Adw.StyleManager.get_default()
        style_mgr.set_color_scheme(Adw.ColorScheme.FORCE_DARK)

        data_dir = Path(__file__).resolve().parent.parent / "data"
        css_path = data_dir / "style.css"
        if css_path.exists():
            provider = Gtk.CssProvider()
            provider.load_from_path(str(css_path))
            display = Gdk.Display.get_default()
            if display is not None:
                Gtk.StyleContext.add_provider_for_display(
                    display,
                    provider,
                    Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
                )

        display = Gdk.Display.get_default()
        if display is not None:
            icon_theme = Gtk.IconTheme.get_for_display(display)
            icon_theme.add_search_path(str(data_dir))
        Gtk.Window.set_default_icon_name("omen-rgb-control")
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, self._on_unix_signal)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self._on_unix_signal)

    def _on_unix_signal(self) -> bool:
        if self._window is not None:
            self._window.close()
        else:
            self.quit()
        return False

    def do_activate(self) -> None:
        if self._window is None:
            controller = OmenRGBController(leds_base_path=self.leds_base_path)
            profile_mgr = (
                ProfileManager(self.config_path)
                if self.config_path is not None
                else ProfileManager()
            )
            self._window = OmenRGBWindow(
                application=self,
                controller=controller,
                profile_manager=profile_mgr,
                mock_mode=self.mock_mode,
            )
        self._window.present()


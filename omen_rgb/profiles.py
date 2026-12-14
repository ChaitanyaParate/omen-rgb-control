"""Profile management, built-in presets, and JSON config persistence."""

from __future__ import annotations

import copy
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from .backend import RGBColor, ZONES

logger = logging.getLogger(__name__)

DEFAULT_CONFIG_PATH = Path.home() / ".config" / "omen-rgb-control" / "config.json"


def default_state() -> Dict[str, Any]:
    """Return default active lighting state (OMEN Classic)."""
    return {
        "mode": "static",
        "power_on": True,
        "brightness": 255,
        "speed": 0.5,
        "direction": 1,
        "primary_color": "#FF0022",
        "secondary_color": "#00E5FF",
        "zones": {
            "left": "#CC0018",
            "wasd": "#FF0022",
            "center": "#AA0014",
            "right": "#CC0018",
        },
    }


BUILTIN_PRESETS: List[Dict[str, Any]] = [
    {
        "name": "OMEN Classic",
        "description": "Signature crimson red with bright WASD accent",
        "mode": "static",
        "brightness": 255,
        "speed": 0.5,
        "direction": 1,
        "primary_color": "#FF0022",
        "secondary_color": "#880012",
        "zones": {
            "left": "#CC0018",
            "wasd": "#FF0022",
            "center": "#AA0014",
            "right": "#CC0018",
        },
    },
    {
        "name": "Cyberpunk",
        "description": "Neon yellow WASD with magenta & cyber cyan",
        "mode": "static",
        "brightness": 255,
        "speed": 0.5,
        "direction": 1,
        "primary_color": "#FFE600",
        "secondary_color": "#00E5FF",
        "zones": {
            "left": "#FF0088",
            "wasd": "#FFE600",
            "center": "#D500F9",
            "right": "#00E5FF",
        },
    },
    {
        "name": "Ocean Breeze",
        "description": "Deep cobalt, aqua WASD, and ice blue gradient",
        "mode": "static",
        "brightness": 255,
        "speed": 0.5,
        "direction": 1,
        "primary_color": "#00FFFF",
        "secondary_color": "#0044FF",
        "zones": {
            "left": "#0044FF",
            "wasd": "#00FFFF",
            "center": "#00A8CC",
            "right": "#38BDF8",
        },
    },
    {
        "name": "Toxic Gaming",
        "description": "Acid green WASD with emerald & mint surrounds",
        "mode": "static",
        "brightness": 255,
        "speed": 0.5,
        "direction": 1,
        "primary_color": "#76FF03",
        "secondary_color": "#00BFA5",
        "zones": {
            "left": "#00C853",
            "wasd": "#76FF03",
            "center": "#00E676",
            "right": "#00BFA5",
        },
    },
    {
        "name": "Vaporwave",
        "description": "Retro synthwave violet, aqua, and hot rose",
        "mode": "static",
        "brightness": 255,
        "speed": 0.5,
        "direction": 1,
        "primary_color": "#22D3EE",
        "secondary_color": "#F43F5E",
        "zones": {
            "left": "#7C3AED",
            "wasd": "#22D3EE",
            "center": "#F43F5E",
            "right": "#A855F7",
        },
    },
    {
        "name": "Sunset Blaze",
        "description": "Fiery crimson, solar gold, amber, and magenta",
        "mode": "static",
        "brightness": 255,
        "speed": 0.5,
        "direction": 1,
        "primary_color": "#FFD600",
        "secondary_color": "#FF1744",
        "zones": {
            "left": "#FF1744",
            "wasd": "#FFD600",
            "center": "#FF6D00",
            "right": "#D500F9",
        },
    },
    {
        "name": "Stealth White",
        "description": "Clean cool-white illumination across all zones",
        "mode": "static",
        "brightness": 230,
        "speed": 0.5,
        "direction": 1,
        "primary_color": "#E8F0FF",
        "secondary_color": "#94A3B8",
        "zones": {
            "left": "#E8F0FF",
            "wasd": "#FFFFFF",
            "center": "#E8F0FF",
            "right": "#E8F0FF",
        },
    },
    {
        "name": "Rainbow Wave",
        "description": "Animated spectrum sweeping across the deck",
        "mode": "rainbow_wave",
        "brightness": 255,
        "speed": 0.55,
        "direction": 1,
        "primary_color": "#FF0022",
        "secondary_color": "#00E5FF",
        "zones": {
            "left": "#FF0040",
            "wasd": "#FFE600",
            "center": "#00FF88",
            "right": "#0099FF",
        },
    },
]


def _normalize_hex(value: Any, fallback: str) -> str:
    try:
        return RGBColor.from_hex(str(value)).to_hex()
    except ValueError:
        return fallback


def normalize_state(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Validate and normalize a state/profile dictionary with safe defaults."""
    base = default_state()
    if not isinstance(raw, dict):
        return base

    base["mode"] = str(raw.get("mode", base["mode"]))
    base["power_on"] = bool(raw.get("power_on", base["power_on"]))
    try:
        base["brightness"] = max(0, min(255, int(raw.get("brightness", base["brightness"]))))
    except (TypeError, ValueError):
        pass
    try:
        base["speed"] = max(0.05, min(1.0, float(raw.get("speed", base["speed"]))))
    except (TypeError, ValueError):
        pass
    try:
        base["direction"] = 1 if int(raw.get("direction", base["direction"])) >= 0 else -1
    except (TypeError, ValueError):
        pass

    base["primary_color"] = _normalize_hex(
        raw.get("primary_color"), base["primary_color"]
    )
    base["secondary_color"] = _normalize_hex(
        raw.get("secondary_color"), base["secondary_color"]
    )

    raw_zones = raw.get("zones", {})
    if isinstance(raw_zones, dict):
        for z in ZONES:
            base["zones"][z] = _normalize_hex(raw_zones.get(z), base["zones"][z])

    return base


class ProfileManager:
    """Manages active state persistence, built-in presets, and user profiles."""

    def __init__(self, config_path: Path = DEFAULT_CONFIG_PATH) -> None:
        self.config_path = Path(config_path)
        self.has_saved_config: bool = False
        self.active_state: Dict[str, Any] = default_state()
        self.custom_profiles: Dict[str, Dict[str, Any]] = {}
        self.load()

    def load(self) -> Dict[str, Any]:
        """Load config JSON from disk, falling back cleanly on missing/corrupt file."""
        if not self.config_path.exists():
            self.has_saved_config = False
            self.active_state = default_state()
            self.custom_profiles = {}
            return copy.deepcopy(self.active_state)

        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Config root must be a JSON object")
            self.active_state = normalize_state(data.get("active"))
            raw_profiles = data.get("profiles", {})
            loaded_profiles: Dict[str, Dict[str, Any]] = {}
            if isinstance(raw_profiles, dict):
                for name, prof_data in raw_profiles.items():
                    clean_name = str(name).strip()
                    if clean_name:
                        loaded_profiles[clean_name] = normalize_state(prof_data)
            self.custom_profiles = loaded_profiles
            self.has_saved_config = True
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            logger.warning("Could not load config %s: %s", self.config_path, exc)
            self.has_saved_config = False
            self.active_state = default_state()
            self.custom_profiles = {}

        return copy.deepcopy(self.active_state)

    def save(self, active_state: Optional[Dict[str, Any]] = None) -> bool:
        """Persist active state and custom profiles atomically to disk."""
        if active_state is not None:
            self.active_state = normalize_state(active_state)

        payload = {
            "version": 1,
            "active": self.active_state,
            "profiles": self.custom_profiles,
        }
        try:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self.config_path.with_suffix(".tmp")
            tmp_path.write_text(
                json.dumps(payload, indent=2) + "\n", encoding="utf-8"
            )
            tmp_path.replace(self.config_path)
            self.has_saved_config = True
            return True
        except OSError as exc:
            logger.error("Failed saving config to %s: %s", self.config_path, exc)
            return False

    def save_profile(self, name: str, state: Dict[str, Any]) -> str:
        """Save or update a named custom profile and persist config."""
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Profile name cannot be empty")
        self.custom_profiles[clean_name] = normalize_state(state)
        self.save()
        return clean_name

    def delete_profile(self, name: str) -> bool:
        """Delete a custom profile by name and persist config."""
        if name in self.custom_profiles:
            del self.custom_profiles[name]
            self.save()
            return True
        return False

    def list_custom_profiles(self) -> List[str]:
        """Return sorted list of saved user profile names."""
        return sorted(self.custom_profiles.keys(), key=str.casefold)

    def get_profile(self, name: str) -> Optional[Dict[str, Any]]:
        """Look up a profile by name (custom profiles first, then built-in presets)."""
        target = name.strip().casefold()
        if not target:
            return None

        for prof_name, prof_data in self.custom_profiles.items():
            if prof_name.casefold() == target:
                return copy.deepcopy(prof_data)

        for preset in BUILTIN_PRESETS:
            if preset["name"].casefold() == target:
                return normalize_state(preset)

        return None


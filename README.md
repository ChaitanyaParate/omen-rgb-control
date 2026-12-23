# OMEN RGB Control

A native GTK4 + Libadwaita desktop GUI to control the 4-zone RGB keyboard backlight (`left`, `wasd`, `center`, `right`) on HP OMEN laptops via Linux multicolor LED sysfs (`/sys/class/leds/hp::kbd_zoned_backlight-*`).

Completely independent of `omen-fan-control` and `hp-wmi-extended` — it only reads/writes keyboard LED sysfs nodes and never touches fan, GPU, or thermal controls.

## Features

- **Interactive 4-Zone Keyboard Visualizer**: Click any key/zone (`Left`, `WASD`, `Center`, `Right`) directly on the keyboard graphic or use the zone selector pills (`All Zones`, `Left`, `WASD`, `Center`, `Right`).
- **Smooth Color Picker**: Cached HSV Color Wheel, `#RRGGBB` Hex entry, R/G/B/Value sliders, and quick color swatches.
- **6 Lighting Modes**:
  - **Static** — Independent per-zone custom colors
  - **Breathing** — Smooth sinusoidal breathing
  - **Rainbow Wave** — Spectrum sweeping across zones (`L → R` / `R → L`)
  - **Color Cycle** — Synchronized 360° hue rotation
  - **Dual Wave** — Two-color spatial gradient wave (`Color A` / `Color B`)
  - **Neon Pulse** — Alternating rhythmic pulse between `WASD` and outer zones
- **Master Brightness & Power Toggle**: Instant brightness scaling (`0–100%`) and on/off switch in the header bar.
- **Built-in Presets & Custom Profiles**: 8 curated presets (`OMEN Classic`, `Cyberpunk`, `Ocean Breeze`, `Toxic Gaming`, `Vaporwave`, `Sunset Blaze`, `Stealth White`, `Rainbow Wave`) plus save/apply/delete custom profiles in `~/.config/omen-rgb-control/config.json`.
- **One-Click Permission Setup**: Built-in Polkit (`pkexec`) banner installs `/etc/udev/rules.d/99-omen-rgb.rules` so no `sudo` is needed after setup.

## Requirements & Kernel Driver

- **Required for RGB**: A Linux kernel / WMI module with `led_class_multicolor` that exposes the 4-zone sysfs LED devices:
  - `/sys/class/leds/hp::kbd_zoned_backlight-left`
  - `/sys/class/leds/hp::kbd_zoned_backlight-wasd`
  - `/sys/class/leds/hp::kbd_zoned_backlight-center`
  - `/sys/class/leds/hp::kbd_zoned_backlight-right`

  This is provided by any of the following:
  - **Bundled `hp-wmi-rgb` companion DKMS driver (`driver/`)** — Recommended if you use [`omenspace/hp-wmi-extended`](https://github.com/omenspace/hp-wmi-extended) (which does not include keyboard RGB LED support). `hp-wmi-rgb` runs alongside `hp-wmi-extended` without replacing or modifying it, and coordinates WMI calls through `hp-wmi-extended`'s exported `hp_wmi_mutex` when present.
  - A patched `hp-wmi-omen` DKMS module (such as the one bundled with [`arfelious/omen-fan-control`](https://github.com/arfelious/omen-fan-control)).
  - A stock Linux kernel if upstream `hp_wmi` already supports your laptop's DMI board ID.
- **How to check**:
  ```bash
  ls /sys/class/leds/ | grep kbd_zoned_backlight
  ```
- **Not required for RGB**: You do **not** need the full `omen-fan-control` fan service (`omen-fan-control.service`), its Python CLI, or `acpi-call` — OMEN RGB Control talks directly to `/sys/class/leds/` and runs completely independently alongside `omen-fan-control` and `hp-wmi-extended` without interfering with them.
- **Driver Build Dependencies** (only if installing the bundled `hp-wmi-rgb` driver): `dkms` and `linux-headers-$(uname -r)`.
- **GUI Runtime**: Python 3.10+, PyGObject (`gi`), GTK 4, Libadwaita, PyCairo, and `python3-gi-cairo` (installed automatically by `./install.sh`).

## Installation

### 1. Install the companion RGB kernel driver (if LED devices are missing)

If `ls /sys/class/leds/ | grep kbd_zoned_backlight` returns nothing (for example, when using `hp-wmi-extended`), install the bundled `hp-wmi-rgb` DKMS companion module:

```bash
sudo ./driver/install-driver.sh
```

This builds and installs `hp-wmi-rgb` via DKMS, enables autoload on boot via `/etc/modules-load.d/hp-wmi-rgb.conf`, loads the module immediately, and refreshes LED permissions without touching `hp-wmi-extended`.

Verify the driver loaded and the LED nodes appeared:

```bash
dmesg | grep hp_wmi_rgb
ls /sys/class/leds/ | grep kbd_zoned_backlight
```

To remove only the companion RGB driver:

```bash
sudo ./driver/uninstall-driver.sh
```

### 2. Install app dependencies, udev rule, and desktop launcher

Run the installer script to install `python3-gi-cairo`, configure the udev rule for passwordless RGB access, and register the desktop launcher:

```bash
./install.sh
```

To remove the desktop launcher and udev rule:

```bash
./uninstall.sh
```

## Running

```bash
python3 main.py
```

### CLI Options

- `python3 main.py --mock` — Run GUI against a temporary mock sysfs directory
- `python3 main.py --restore` — Headlessly restore the last saved lighting state (launches background animation daemon if an animated mode is active)
- `python3 main.py --profile "Cyberpunk"` — Headlessly apply a preset or custom profile
- `python3 main.py --off` — Headlessly turn off all keyboard RGB zones and stop any active effect daemon
- `python3 main.py --daemon` — Run the lightweight background effect daemon directly
- `python3 main.py --stop-daemon` — Stop any running background effect daemon

> Note: When closing the GUI while an animated effect (e.g., `Rainbow Wave`) is active, a lightweight background `--daemon` process automatically keeps the animation running and hands control back cleanly when you reopen `main.py`.

## Tests

```bash
python3 -m unittest discover -s tests -v
```


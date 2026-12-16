<h1 align="center">
  <img src="data/icon_full.svg" width="21%">
  <br/>
  VirtScreen
</h1>

<h4 align="center">
  Make your iPad/tablet/computer as a secondary monitor on Linux (X11 &amp; Wayland).
</h4>

<div align="center">
  <a href="https://github.com/ryuk205/VirtScreen">
    <img src="https://raw.githubusercontent.com/kbumsik/VirtScreen/master/data/gif_example.gif" alt="VirtScreen" width="80%">
  </a>
</div>

> **Note:** This fork is a **vibecoded** project updated for modern Linux distributions (including **Linux Mint 22.3** on X11 and **Linux Mint 27+** / Wayland sessions).

## Description

VirtScreen is an easy-to-use Linux GUI app that creates a virtual secondary screen and shares it through VNC.

VirtScreen is built with [PyQt5](https://www.riverbankcomputing.com/software/pyqt/intro) and supports both:
* **X11 (Linux Mint 22.3 / Xorg)**: uses `xrandr` + `x11vnc` (with native Cinnamon, MATE, XFCE, GNOME, KDE, and ARandR display settings integration).
* **Wayland (Linux Mint 27+ / Wayland compositors)**: uses `wlr-randr` (wlroots/Sway/Wayfire), `kscreen-doctor` (KDE Plasma), or `gnome-randr` (GNOME/Cinnamon) + `wayvnc`.

## Features

* No more typing commands - create a second VNC screen with a few clicks from the GUI.
* Command-line options for CLI lovers (`--auto`, `--left`, `--right`, `--above`, `--below`, `--portrait`, `--hidpi`, `--x11`, `--wayland`).
* Highly configurable - resolutions, portrait mode, and HiDPI mode.
* Works on **Linux Mint 22.3 (X11)** and **Linux Mint 27+ (Wayland)**, as well as Ubuntu/Debian/Arch-based distros.
* Lightweight with native `QProcess` / `asyncio` subprocess handling (no `Quamash` dependency, Python 3.12+ compatible).
* System Tray Icon.

## What Changed for Linux Mint 22.3 (X11) & Linux Mint 27+ (Wayland)

### Issues on Modern Distributions & Steps to Replicate
1. **Python 3.12+ / `Quamash` breakage (Linux Mint 22.3)**:
   * **How to replicate:** On Linux Mint 22.3 (Python 3.12), installing or running upstream VirtScreen v0.3.1 fails because `Quamash>=0.6.0` is incompatible with Python 3.10+/3.12 `asyncio` internals, and `main_gui()` called `sys.exit(app.exec_())` before `loop.run_forever()`.
   * **Fix:** Replaced hard `Quamash` dependency with native `QProcess` in Qt GUI mode (with optional `qasync` support) and `asyncio` in CLI mode, and fixed the `SIGINT`/`SIGTERM` signal handler signature in `virtscreen/__main__.py`.
2. **`netifaces` build & `SyntaxWarning`s (Python 3.12)**:
   * **How to replicate:** `pip install virtscreen` fails on systems without `python3-dev` when building `netifaces`, and `qt_backend.py` emitted `SyntaxWarning: "is not" with a literal`.
   * **Fix:** Made `netifaces` optional with an `ip -4 -o addr show` fallback, and replaced `is not 0` with `!= 0`.
3. **Linux Mint Desktop Environments (`X-Cinnamon`, `XFCE`, `MATE`)**:
   * **How to replicate:** Clicking **Open Display Setting** on Linux Mint 22.3 Cinnamon failed to auto-detect `cinnamon-settings display` because `data.json` only listed GNOME, KDE, and ARandR.
   * **Fix:** Added Cinnamon (`cinnamon-settings display`), XFCE (`xfce4-display-settings`), and MATE (`mate-display-properties`) to `virtscreen/assets/data.json`.
4. **Wayland Blocking (Linux Mint 27+ / Wayland)**:
   * **How to replicate:** Running upstream VirtScreen under a Wayland session (`XDG_SESSION_TYPE=wayland`) immediately exited with `"Currently Wayland is not supported"`.
   * **Fix:** Added `virtscreen/wayland.py` (`WaylandDisplay`) supporting `wlr-randr`, `kscreen-doctor`, and `gnome-randr`, plus `wayvnc` integration (including password auth via `~/.config/virtscreen/wayvnc.conf`) and `--x11` / `--wayland` CLI overrides.

## How to use

1. Run the app (`virtscreen` or `python3 -m virtscreen`).
2. Set options (resolution, portrait, HiDPI) and enable the virtual screen.
   * *Tip for X11 (Linux Mint 22.3):* If `VIRTUAL1` is not present (e.g., on the `modesetting` driver), select any disconnected output (such as `HDMI-1` or `DP-1`) under **Display -> Virtual Display -> Advanced**.
   * *Tip for Wayland (Linux Mint 27+):* Ensure `wayvnc` and your compositor's display tool (`wlr-randr`, `kscreen-doctor`, or `gnome-randr`) are installed.
3. Go to the **VNC** tab and start the VNC server.
4. Connect your VNC client app on your iPad/tablet/secondary device to the IP address and port shown in the app.

### CLI-only option

```bash
usage: virtscreen [-h] [--auto] [--left] [--right] [--above] [--below]
                  [--portrait] [--hidpi] [--x11 | --wayland] [--log LOG]
```

Examples:
```bash
virtscreen                      # GUI mode
virtscreen --auto               # CLI mode using previous settings
virtscreen --left               # Virtual screen left of primary monitor
virtscreen --wayland --right    # Force Wayland backend, right of primary
virtscreen --x11 --below --hidpi
```

## Installation

### Linux Mint 22.3 (X11) / Ubuntu 24.04+
```bash
sudo apt-get update
sudo apt-get install -y python3-pyqt5 python3-pyqt5.qtquick qml-module-qtquick-controls2 qml-module-qtquick-dialogs qml-module-qt-labs-platform x11vnc x11-xserver-utils
pip install --break-system-packages git+https://github.com/ryuk205/VirtScreen.git
```

### Linux Mint 27+ / Wayland
```bash
sudo apt-get update
sudo apt-get install -y python3-pyqt5 python3-pyqt5.qtquick qml-module-qtquick-controls2 qml-module-qtquick-dialogs qml-module-qt-labs-platform wayvnc wlr-randr
pip install --break-system-packages git+https://github.com/ryuk205/VirtScreen.git
```
*(Use `kscreen-doctor` on KDE Plasma or `gnome-randr` on GNOME/Cinnamon Wayland instead of `wlr-randr`.)*

## Contributors

* **Bumsik Kim** (`kbumsik`) — Original author of VirtScreen
* **ryuk205** — Fork maintainer
* **Antigravity** — AI coding assistant (vibecoded Linux Mint 22.3 X11 & Linux Mint 27+ Wayland support, Python 3.12 compatibility, and documentation)

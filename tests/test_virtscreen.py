"""Unit and integration tests for VirtScreen (X11/Mint 22.3 and Wayland/Mint 27+)."""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PyQt5.QtCore import QCoreApplication, QTimer

_QT_APP = QCoreApplication.instance() or QCoreApplication(sys.argv)

from virtscreen.process import AsyncSubprocess
from virtscreen.qt_backend import Backend, Network
from virtscreen.wayland import WaylandDisplay, is_wayland_session
from virtscreen.xrandr import XRandR


SAMPLE_XRANDR = """\
Screen 0: minimum 320 x 200, current 1920 x 1080, maximum 16384 x 16384
eDP-1 connected primary 1920x1080+0+0 (normal left inverted right x axis y axis) 344mm x 194mm
   1920x1080     60.00*+
HDMI-1 disconnected (normal left inverted right x axis y axis)
VIRTUAL1 disconnected (normal left inverted right x axis y axis)
"""

SAMPLE_CVT = """\
# 1368x1024 59.88 Hz (CVT) hsync: 63.65 kHz; pclk: 117.25 MHz
Modeline "1368x1024_60.00"  117.25  1368 1456 1600 1832  1024 1027 1037 1063 -hsync +vsync
"""

SAMPLE_WLR_RANDR = """\
eDP-1 "Built-in Display"
  Enabled: yes
  Modes:
    1920x1080 px, 60.000000 Hz (preferred, current)
  Position: 0,0
HEADLESS-1 "Headless output 1"
  Enabled: no
  Position: 0,0
"""

SAMPLE_KSCREEN_DOCTOR = """\
Output: 1 eDP-1
        enabled
        connected
        priority 1
        Geometry: 0,0 1920x1080
Output: 2 HEADLESS-1
        disabled
        connected
        Geometry: 0,0 0x0
"""

SAMPLE_GNOME_RANDR = """\
eDP-1 connected primary 1920x1080+0+0
VIRTUAL-1 disconnected
"""


class TestXRandR(unittest.TestCase):
    def test_parse_and_create_virtual_screen(self):
        commands = []

        def fake_run(self_obj, arg, input=None, check=False):
            commands.append(arg)
            if arg == "xrandr":
                return SAMPLE_XRANDR
            if arg.startswith("cvt "):
                return SAMPLE_CVT
            return ""

        def fake_check_output(self_obj, arg):
            commands.append(arg)
            if "--addmode" in arg and "1368x1024_virt" in arg and not any("--newmode" in c for c in commands):
                raise subprocess.CalledProcessError(1, arg, output=b"xrandr: cannot find mode")
            return ""

        with patch.object(XRandR, "run", fake_run), \
             patch.object(XRandR, "check_output", fake_check_output), \
             patch("virtscreen.xrandr.time.sleep"):
            xr = XRandR()
            self.assertEqual(xr.primary.name, "eDP-1")
            self.assertEqual(len(xr.screens), 3)
            xr.virt_name = "VIRTUAL1"
            xr.create_virtual_screen(1368, 1024, portrait=False, hidpi=False, pos="right")
            self.assertTrue(any("--newmode 1368x1024_virt" in c for c in commands))
            self.assertTrue(any("--right-of eDP-1" in c for c in commands))
            xr.delete_virtual_screen()
            self.assertTrue(any("--delmode VIRTUAL1 1368x1024_virt" in c for c in commands))

    def test_crtc_failure_falls_back_to_setmonitor(self):
        commands = []

        def fake_run(self_obj, arg, input=None, check=False):
            commands.append(arg)
            if arg == "xrandr":
                return SAMPLE_XRANDR
            if arg.startswith("cvt "):
                return SAMPLE_CVT
            return ""

        def fake_check_output(self_obj, arg):
            commands.append(arg)
            if "--output DP-1-1 --mode" in arg or "--output HDMI-1 --mode" in arg:
                raise subprocess.CalledProcessError(1, arg, output=b"xrandr: Configure crtc 2 failed")
            return ""

        with patch.object(XRandR, "run", fake_run), \
             patch.object(XRandR, "check_output", fake_check_output), \
             patch("virtscreen.xrandr.time.sleep"):
            xr = XRandR()
            xr.virt_name = "HDMI-1"
            xr.create_virtual_screen(1368, 1024, portrait=False, hidpi=False, pos="right")
            self.assertTrue(any("--fb 3288x1080" in c for c in commands))
            self.assertTrue(any("--setmonitor VirtScreen_HDMI-1 1368/" in c for c in commands))
            virt = xr.get_virtual_screen()
            self.assertEqual((virt.width, virt.height, virt.x_offset, virt.y_offset), (1368, 1024, 1920, 0))
            xr.delete_virtual_screen()
            self.assertTrue(any("--delmonitor VirtScreen_HDMI-1" in c for c in commands))


class TestWaylandDisplay(unittest.TestCase):
    def test_session_detection(self):
        with patch.dict(os.environ, {"XDG_SESSION_TYPE": "wayland"}, clear=False):
            self.assertTrue(is_wayland_session())
        with patch.dict(os.environ, {"XDG_SESSION_TYPE": "x11"}, clear=False):
            self.assertFalse(is_wayland_session())

    def test_wlr_randr_parse_and_create(self):
        commands = []

        def fake_run(self_obj, arg, input=None, check=False):
            commands.append(arg)
            return SAMPLE_WLR_RANDR

        def fake_check_output(self_obj, arg):
            commands.append(arg)
            return ""

        with patch.object(WaylandDisplay, "run", fake_run), \
             patch.object(WaylandDisplay, "check_output", fake_check_output):
            wd = WaylandDisplay(tool="wlr-randr")
            self.assertEqual(wd.primary.name, "eDP-1")
            self.assertEqual(wd.primary.width, 1920)
            wd.virt_name = "HEADLESS-1"
            wd.create_virtual_screen(1280, 720, portrait=True, hidpi=True, pos="right")
            # portrait + hidpi -> 720*2 x 1280*2 = 1440x2560 at 1920,0
            self.assertTrue(
                any("--custom-mode 1440x2560 --pos 1920,0" in c for c in commands),
                f"Expected custom-mode in {commands}",
            )
            wd.delete_virtual_screen()
            self.assertTrue(any("wlr-randr --output HEADLESS-1 --off" in c for c in commands))

    def test_kscreen_doctor_parse(self):
        with patch.object(WaylandDisplay, "run", return_value=SAMPLE_KSCREEN_DOCTOR):
            wd = WaylandDisplay(tool="kscreen-doctor")
            self.assertEqual(wd.primary.name, "eDP-1")
            self.assertEqual(len(wd.screens), 2)
            self.assertEqual(wd.screens[1].name, "HEADLESS-1")

    def test_gnome_randr_parse(self):
        with patch.object(WaylandDisplay, "run", return_value=SAMPLE_GNOME_RANDR):
            wd = WaylandDisplay(tool="gnome-randr")
            self.assertEqual(wd.primary.name, "eDP-1")
            self.assertEqual(wd.screens[1].name, "VIRTUAL-1")


class TestBackendAndNetwork(unittest.TestCase):
    def test_mint_cinnamon_config_init_and_wayland_password(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = os.path.join(tmpdir, "config.json")
            pw = os.path.join(tmpdir, "wayvnc_passwd")
            wcfg = os.path.join(tmpdir, "wayvnc.conf")
            with patch("virtscreen.qt_backend.CONFIG_PATH", cfg), \
                 patch("virtscreen.qt_backend.WAYVNC_PASSWORD_PATH", pw), \
                 patch("virtscreen.qt_backend.WAYVNC_CONFIG_PATH", wcfg), \
                 patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "X-Cinnamon"}), \
                 patch.object(WaylandDisplay, "run", return_value=SAMPLE_WLR_RANDR), \
                 patch("virtscreen.wayland.detect_wayland_tool", return_value="wlr-randr"):
                backend = Backend(use_wayland=True)
                with open(cfg, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                self.assertEqual(loaded["displaySettingApp"], "cinnamon")
                backend.createVNCPassword("secret123")
                self.assertTrue(backend.vncUsePassword)
                self.assertTrue(os.path.isfile(wcfg))
                backend.deleteVNCPassword()
                self.assertFalse(backend.vncUsePassword)
                self.assertFalse(os.path.isfile(wcfg))

    def test_network_ip_fallback(self):
        with patch("virtscreen.qt_backend._HAS_NETIFACES", False):
            net = Network()
            ips = list(net.ipAddresses)
            self.assertIsInstance(ips, list)


class TestAsyncSubprocess(unittest.TestCase):
    def test_qprocess_backend_runs_in_qt(self):
        app = QCoreApplication.instance() or QCoreApplication(sys.argv)
        outputs = []
        exit_codes = []

        proc = AsyncSubprocess(
            connected=lambda: None,
            out_recevied=lambda data: outputs.append(data.decode("utf-8")),
            err_recevied=lambda data: None,
            ended=lambda code: (exit_codes.append(code), app.quit()),
        )
        proc.run(f"{sys.executable} -c \"print('virtscreen_ok')\"")
        QTimer.singleShot(3000, app.quit)
        app.exec_()
        self.assertEqual(exit_codes, [0])
        self.assertIn("virtscreen_ok", "".join(outputs))

    def test_asyncio_backend_runs_in_cli(self):
        async def _run():
            outputs = []
            done = asyncio.Event()
            proc = AsyncSubprocess(
                connected=lambda: None,
                out_recevied=lambda data: outputs.append(data.decode("utf-8")),
                err_recevied=lambda data: None,
                ended=lambda code: done.set(),
            )
            proc.run(f"{sys.executable} -c \"print('cli_ok')\"")
            await asyncio.wait_for(done.wait(), timeout=3.0)
            self.assertIn("cli_ok", "".join(outputs))

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()

"""Wayland display manager and wayvnc integration"""

import atexit
import logging
import os
import re
import shutil
import subprocess
from typing import List, Optional

from .display import Display
from .process import SubprocessWrapper

VIRT_SCREEN_SUFFIX = "_virt"


def is_wayland_session() -> bool:
    """Return True if the active session is Wayland."""
    session_type = os.environ.get("XDG_SESSION_TYPE", "").strip().lower()
    if session_type == "wayland":
        return True
    if session_type == "x11":
        return False
    return bool(os.environ.get("WAYLAND_DISPLAY")) and not bool(os.environ.get("DISPLAY"))


def detect_wayland_tool() -> Optional[str]:
    """Detect an available Wayland output configuration tool."""
    for tool in ("wlr-randr", "kscreen-doctor", "gnome-randr"):
        if shutil.which(tool):
            return tool
    return None


class WaylandDisplay(SubprocessWrapper):
    """Wayland display parser and virtual screen manager.

    Mirrors the XRandR interface so Backend can drive both X11 and Wayland
    sessions uniformly.
    """

    def __init__(self, tool: Optional[str] = None):
        super().__init__()
        self.tool: Optional[str] = tool or detect_wayland_tool()
        if not self.tool:
            raise RuntimeError(
                "No supported Wayland display tool found.\n"
                "Install one of: wlr-randr (wlroots/Sway/Wayfire), "
                "kscreen-doctor (KDE Plasma), or gnome-randr (GNOME/Cinnamon)."
            )
        self.mode_name: str = ""
        self.screens: List[Display] = []
        self.virt: Optional[Display] = None
        self.primary: Optional[Display] = None
        self.virt_name: str = ""
        self.virt_idx: Optional[int] = None
        self.primary_idx: Optional[int] = None
        self._created_headless: bool = False
        self._update_screens()

    def _parse_wlr_randr(self, output: str) -> List[Display]:
        """Parse `wlr-randr` output into Display objects."""
        screens: List[Display] = []
        current: Optional[Display] = None
        for line in output.splitlines():
            header_match = re.match(r"^(\S+)\s+\"([^\"]*)\"", line)
            if header_match:
                if current is not None:
                    screens.append(current)
                current = Display()
                current.name = header_match.group(1)
                current.connected = True
                current.active = False
                continue
            if current is None:
                continue
            stripped = line.strip()
            if stripped.startswith("Enabled:"):
                current.active = stripped.split(":", 1)[1].strip().lower() == "yes"
            elif stripped.startswith("Position:"):
                pos_str = stripped.split(":", 1)[1].strip()
                pos_match = re.match(r"(-?\d+),(-?\d+)", pos_str)
                if pos_match:
                    current.x_offset = int(pos_match.group(1))
                    current.y_offset = int(pos_match.group(2))
            elif re.search(r"\([^)]*\bcurrent\b[^)]*\)", stripped):
                mode_match = re.match(r"(\d+)x(\d+)\s+px", stripped)
                if mode_match:
                    current.width = int(mode_match.group(1))
                    current.height = int(mode_match.group(2))
                    current.active = True
        if current is not None:
            screens.append(current)
        # wlr-randr has no explicit 'primary' flag; pick the first active output
        for screen in screens:
            if screen.active:
                screen.primary = True
                break
        return screens

    def _parse_kscreen_doctor(self, output: str) -> List[Display]:
        """Parse `kscreen-doctor -o` output into Display objects."""
        # Strip ANSI escape codes if present
        clean = re.sub(r"\x1b\[[0-9;]*m", "", output)
        screens: List[Display] = []
        current: Optional[Display] = None
        for line in clean.splitlines():
            out_match = re.match(r"^Output:\s+\d+\s+(\S+)", line.strip())
            if out_match:
                if current is not None:
                    screens.append(current)
                current = Display()
                current.name = out_match.group(1)
                continue
            if current is None:
                continue
            stripped = line.strip()
            if stripped.startswith("enabled"):
                current.active = True
                current.connected = True
            elif stripped.startswith("disabled"):
                current.active = False
                current.connected = True
            elif stripped.startswith("connected"):
                current.connected = True
            elif stripped.startswith("disconnected"):
                current.connected = False
            elif stripped.startswith("priority 1"):
                current.primary = True
            elif stripped.startswith("Geometry:"):
                geo = re.search(r"(-?\d+),(-?\d+)\s+(\d+)x(\d+)", stripped)
                if geo:
                    current.x_offset = int(geo.group(1))
                    current.y_offset = int(geo.group(2))
                    current.width = int(geo.group(3))
                    current.height = int(geo.group(4))
        if current is not None:
            screens.append(current)
        if screens and not any(s.primary for s in screens):
            for s in screens:
                if s.active:
                    s.primary = True
                    break
        return screens

    def _parse_gnome_randr(self, output: str) -> List[Display]:
        """Parse `gnome-randr` output into Display objects."""
        screens: List[Display] = []
        pattern = re.compile(
            r"^(\S+)\s+(connected|disconnected)?\s*(primary)?\s*"
            r"(?:(\d+)x(\d+)\+(-?\d+)\+(-?\d+))?",
            re.M,
        )
        for line in output.splitlines():
            if not line or line[0].isspace():
                continue
            m = pattern.match(line)
            if not m:
                continue
            screen = Display()
            screen.name = m.group(1)
            screen.connected = (m.group(2) != "disconnected")
            screen.primary = bool(m.group(3))
            if m.group(4):
                screen.active = True
                screen.width = int(m.group(4))
                screen.height = int(m.group(5))
                screen.x_offset = int(m.group(6))
                screen.y_offset = int(m.group(7))
            screens.append(screen)
        if screens and not any(s.primary for s in screens):
            for s in screens:
                if s.active:
                    s.primary = True
                    break
        return screens

    def _update_screens(self) -> None:
        self.primary = None
        self.virt = None
        self.screens = []
        self.virt_idx = None
        self.primary_idx = None

        if self.tool == "wlr-randr":
            output = self.run("wlr-randr")
            self.screens = self._parse_wlr_randr(output)
        elif self.tool == "kscreen-doctor":
            output = self.run("kscreen-doctor -o")
            self.screens = self._parse_kscreen_doctor(output)
        elif self.tool == "gnome-randr":
            output = self.run("gnome-randr")
            self.screens = self._parse_gnome_randr(output)
        else:
            raise RuntimeError(f"Unsupported Wayland tool: {self.tool}")

        for idx, screen in enumerate(self.screens):
            if self.virt_name and screen.name == self.virt_name:
                self.virt_idx = idx
            if screen.primary and self.primary_idx is None:
                self.primary_idx = idx

        logging.info("Wayland display information:")
        for s in self.screens:
            logging.info(f"\t{s}")

        if self.primary_idx is None:
            raise RuntimeError(
                "There is no primary/active Wayland screen detected.\n"
                "Check your compositor display settings."
            )
        if self.virt_idx is not None and self.virt_idx == self.primary_idx:
            raise RuntimeError("Virtual screen must be selected other than the primary screen")
        if self.virt_idx is not None:
            self.virt = self.screens[self.virt_idx]
        elif self.virt_name and self.virt_idx is None:
            raise RuntimeError(f"Virtual screen output '{self.virt_name}' not found")
        self.primary = self.screens[self.primary_idx]

    def _ensure_headless_output(self) -> None:
        """Create a headless Wayland output if supported and not already selected."""
        if self.virt is not None:
            return
        if shutil.which("swaymsg"):
            self.check_output("swaymsg create_output")
            self._created_headless = True
            self._update_screens()
            for s in self.screens:
                if s.name.startswith("HEADLESS-"):
                    self.virt_name = s.name
                    self.virt = s
                    return
        elif shutil.which("hyprctl"):
            self.check_output("hyprctl output create headless")
            self._created_headless = True
            self._update_screens()
            for s in self.screens:
                if s.name.startswith("HEADLESS-"):
                    self.virt_name = s.name
                    self.virt = s
                    return

    def _compute_position(self, pos: str, width: int, height: int) -> tuple[int, int]:
        """Calculate (x, y) position relative to the primary display."""
        p = self.primary
        if pos == "left":
            return p.x_offset - width, p.y_offset
        if pos == "right":
            return p.x_offset + p.width, p.y_offset
        if pos == "above":
            return p.x_offset, p.y_offset - height
        if pos == "below":
            return p.x_offset, p.y_offset + p.height
        if not pos:
            return p.x_offset + p.width, p.y_offset
        raise RuntimeError("Incorrect position option selected.")

    def get_primary_screen(self) -> Display:
        self._update_screens()
        return self.primary

    def get_virtual_screen(self) -> Display:
        self._update_screens()
        return self.virt

    def create_virtual_screen(self, width, height, portrait=False, hidpi=False, pos="") -> None:
        self._update_screens()
        if not self.virt_name:
            # Try auto-creating a headless output on Sway/Hyprland if none selected
            self._ensure_headless_output()
        if not self.virt or not self.virt_name:
            raise RuntimeError(
                "No virtual Wayland output selected.\n"
                "Select a headless/disconnected output in Display -> Virtual Display -> Advanced."
            )

        target_w = height if portrait else width
        target_h = width if portrait else height
        if hidpi:
            target_w *= 2
            target_h *= 2

        self.mode_name = f"{target_w}x{target_h}{VIRT_SCREEN_SUFFIX}"
        x_pos, y_pos = self._compute_position(pos, target_w, target_h)

        if self.tool == "wlr-randr":
            self.check_output(
                f"wlr-randr --output {self.virt.name} --on "
                f"--custom-mode {target_w}x{target_h} --pos {x_pos},{y_pos}"
            )
        elif self.tool == "kscreen-doctor":
            self.check_output(
                f"kscreen-doctor output.{self.virt.name}.enable "
                f"output.{self.virt.name}.mode.{target_w}x{target_h}@60 "
                f"output.{self.virt.name}.position.{x_pos},{y_pos}"
            )
        elif self.tool == "gnome-randr":
            self.check_output(
                f"gnome-randr modify {self.virt.name} "
                f"--mode {target_w}x{target_h} --pos {x_pos},{y_pos}"
            )

        atexit.register(self.delete_virtual_screen)
        self._update_screens()

    def delete_virtual_screen(self) -> None:
        if not self.virt_name:
            return
        try:
            if self.tool == "wlr-randr":
                self.run(f"wlr-randr --output {self.virt_name} --off")
                if self._created_headless and shutil.which("swaymsg"):
                    self.run(f"swaymsg output {self.virt_name} unplug")
                elif self._created_headless and shutil.which("hyprctl"):
                    self.run(f"hyprctl output remove {self.virt_name}")
            elif self.tool == "kscreen-doctor":
                self.run(f"kscreen-doctor output.{self.virt_name}.disable")
            elif self.tool == "gnome-randr":
                self.run(f"gnome-randr modify {self.virt_name} --off")
        finally:
            self._created_headless = False
            atexit.unregister(self.delete_virtual_screen)
            try:
                self._update_screens()
            except RuntimeError:
                pass

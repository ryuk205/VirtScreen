"""GUI backend"""

import json
import re
import subprocess
import os
import shutil
import atexit
import time
import logging
from typing import Callable, Optional

from PyQt5.QtCore import QObject, pyqtProperty, pyqtSlot, pyqtSignal, Q_ENUMS
from PyQt5.QtGui import QCursor
from PyQt5.QtQml import QQmlListProperty
from PyQt5.QtWidgets import QApplication

try:
    from netifaces import interfaces, ifaddresses, AF_INET
    _HAS_NETIFACES = True
except ImportError:
    _HAS_NETIFACES = False

from .display import DisplayProperty
from .xrandr import XRandR
from .wayland import WaylandDisplay, is_wayland_session
from .process import AsyncSubprocess, SubprocessWrapper
from .path import (DATA_PATH, CONFIG_PATH, DEFAULT_CONFIG_PATH,
                  X11VNC_PASSWORD_PATH, X11VNC_LOG_PATH,
                  WAYVNC_CONFIG_PATH, WAYVNC_LOG_PATH, WAYVNC_PASSWORD_PATH)


class Backend(QObject):
    """ Backend class for QML frontend """

    class VNCState:
        """ Enum to indicate a state of the VNC server """
        OFF = 0
        ERROR = 1
        WAITING = 2
        CONNECTED = 3

    Q_ENUMS(VNCState)

    # Signals
    onVirtScreenCreatedChanged = pyqtSignal(bool)
    onVncUsePasswordChanged = pyqtSignal(bool)
    onVncStateChanged = pyqtSignal(VNCState)
    onDisplaySettingClosed = pyqtSignal()
    onError = pyqtSignal(str)

    def __init__(self, parent=None, logger=logging.info, error_logger=logging.error,
                 use_wayland: Optional[bool] = None):
        super(Backend, self).__init__(parent)
        self.use_wayland: bool = is_wayland_session() if use_wayland is None else use_wayland
        # Virtual screen properties
        self.xrandr = WaylandDisplay() if self.use_wayland else XRandR()
        self._virtScreenCreated: bool = False
        # VNC server properties
        self._vncUsePassword: bool = False
        self._vncState: self.VNCState = self.VNCState.OFF
        # Primary screen and mouse posistion
        self.vncServer: AsyncSubprocess
        # Info/error logger
        self.log: Callable[[str], None] = logger
        self.log_error: Callable[[str], None] = error_logger
        # Check config file
        # and initialize if needed
        need_init = False
        if not os.path.exists(CONFIG_PATH):
            shutil.copy(DEFAULT_CONFIG_PATH, CONFIG_PATH)
            need_init = True
        # Version check
        file_match = True
        with open(CONFIG_PATH, 'r') as f_config, open(DATA_PATH, 'r') as f_data:
            config = json.load(f_config)
            data = json.load(f_data)
            if config['version'] != data['version']:
                file_match = False
        # Override config with default when version doesn't match
        if not file_match:
            shutil.copy(DEFAULT_CONFIG_PATH, CONFIG_PATH)
            need_init = True
        # initialize config file
        if need_init:
            # 1. Available x11vnc options
            options = ()
            if shutil.which('x11vnc'):
                p = SubprocessWrapper()
                ret = p.run('x11vnc -opts')
                options = tuple(m.group(1) for m in re.finditer(r"\s*(-\w+)\s+", ret))
            # Set/unset available x11vnc options flags in config
            with open(CONFIG_PATH, 'r') as f, open(DATA_PATH, 'r') as f_data:
                config = json.load(f)
                data = json.load(f_data)
                for key, value in config["x11vncOptions"].items():
                    value["available"] = key in options
                # Default Display settings app for a Desktop Environment
                desktop_environs = [
                    d.strip().lower()
                    for d in os.environ.get('XDG_CURRENT_DESKTOP', '').split(':')
                    if d.strip()
                ]
                for key, value in data['displaySettingApps'].items():
                    if any(d in value['XDG_CURRENT_DESKTOP'] for d in desktop_environs):
                        config["displaySettingApp"] = key
                        break
            # Save the new config
            with open(CONFIG_PATH, 'w') as f:
                f.write(json.dumps(config, indent=4, sort_keys=True))

    def promptError(self, msg):
        self.log_error(msg)
        self.onError.emit(msg)

    # Qt properties
    @pyqtProperty(str, constant=True)
    def settings(self):
        with open(CONFIG_PATH, "r") as f:
            return f.read()

    @settings.setter
    def settings(self, json_str):
        with open(CONFIG_PATH, "w") as f:
            f.write(json_str)

    @pyqtProperty(bool, notify=onVirtScreenCreatedChanged)
    def virtScreenCreated(self):
        return self._virtScreenCreated

    @virtScreenCreated.setter
    def virtScreenCreated(self, value):
        self._virtScreenCreated = value
        self.onVirtScreenCreatedChanged.emit(value)

    @pyqtProperty(QQmlListProperty, constant=True)
    def screens(self):
        try:
            return QQmlListProperty(DisplayProperty, self, [DisplayProperty(x) for x in self.xrandr.screens])
        except RuntimeError as e:
            self.promptError(str(e))
            return QQmlListProperty(DisplayProperty, self, [])

    @pyqtProperty(bool, notify=onVncUsePasswordChanged)
    def vncUsePassword(self):
        pw_path = WAYVNC_PASSWORD_PATH if self.use_wayland else X11VNC_PASSWORD_PATH
        if os.path.isfile(pw_path):
            self._vncUsePassword = True
        else:
            if self._vncUsePassword:
                self.vncUsePassword = False
        return self._vncUsePassword

    @vncUsePassword.setter
    def vncUsePassword(self, use):
        self._vncUsePassword = use
        self.onVncUsePasswordChanged.emit(use)

    @pyqtProperty(VNCState, notify=onVncStateChanged)
    def vncState(self):
        return self._vncState

    @vncState.setter
    def vncState(self, state):
        self._vncState = state
        self.onVncStateChanged.emit(self._vncState)

    # Qt Slots
    @pyqtSlot(str, int, int, bool, bool)
    def createVirtScreen(self, device, width, height, portrait, hidpi, pos=''):
        self.xrandr.virt_name = device
        self.log("Creating a Virtual Screen...")
        try:
            self.xrandr.create_virtual_screen(width, height, portrait, hidpi, pos)
        except subprocess.CalledProcessError as e:
            self.promptError(str(e.cmd) + '\n' + e.stdout.decode('utf-8'))
            return
        except RuntimeError as e:
            self.promptError(str(e))
            return
        self.virtScreenCreated = True
        self.log("The Virtual Screen successfully created.")

    @pyqtSlot()
    def deleteVirtScreen(self):
        self.log("Deleting the Virtual Screen...")
        if self.vncState is not self.VNCState.OFF:
            self.promptError("Turn off the VNC server first")
            self.virtScreenCreated = True
            return
        try:
            self.xrandr.delete_virtual_screen()
        except RuntimeError as e:
            self.promptError(str(e))
            return
        self.virtScreenCreated = False

    @pyqtSlot(str)
    def createVNCPassword(self, password):
        if password:
            if self.use_wayland:
                with open(WAYVNC_PASSWORD_PATH, "w", encoding="utf-8") as f:
                    f.write(password)
                os.chmod(WAYVNC_PASSWORD_PATH, 0o600)
                with open(WAYVNC_CONFIG_PATH, "w", encoding="utf-8") as f:
                    f.write(
                        "enable_auth=true\n"
                        "username=virtscreen\n"
                        f"password={password}\n"
                    )
                os.chmod(WAYVNC_CONFIG_PATH, 0o600)
                self.vncUsePassword = True
                return
            password += '\n' + password + '\n\n'  # verify + confirm
            p = SubprocessWrapper()
            try:
                p.run(f"x11vnc -storepasswd {X11VNC_PASSWORD_PATH}", input=password, check=True)
            except subprocess.CalledProcessError as e:
                self.promptError(str(e.cmd) + '\n' + e.stdout.decode('utf-8'))
                return
            self.vncUsePassword = True
        else:
            self.promptError("Empty password")

    @pyqtSlot()
    def deleteVNCPassword(self):
        pw_path = WAYVNC_PASSWORD_PATH if self.use_wayland else X11VNC_PASSWORD_PATH
        if os.path.isfile(pw_path):
            os.remove(pw_path)
            if self.use_wayland and os.path.isfile(WAYVNC_CONFIG_PATH):
                os.remove(WAYVNC_CONFIG_PATH)
            self.vncUsePassword = False
        else:
            self.promptError("Failed deleting the password file")

    @pyqtSlot(int)
    def startVNC(self, port):
        # Check if a virtual screen created
        if not self.virtScreenCreated:
            self.promptError("Virtual Screen not crated.")
            return
        if self.vncState is not self.VNCState.OFF:
            self.promptError("VNC Server is already running.")
            return
        # regex used in callbacks
        if self.use_wayland:
            patter_connected = re.compile(r"^.*(New client connection|Client connected).*$", re.M | re.I)
            patter_disconnected = re.compile(r"^.*(Client disconnected|0 clients).*$", re.M | re.I)
        else:
            patter_connected = re.compile(r"^.*Got connection from client.*$", re.M)
            patter_disconnected = re.compile(r"^.*client_count: 0*$", re.M)

        # define callbacks
        def _connected():
            self.log(f"VNC started. Now connect a VNC client to port {port}.")
            self.vncState = self.VNCState.WAITING

        def _received(data):
            data = data.decode("utf-8", errors="replace")
            if (self._vncState is not self.VNCState.CONNECTED) and patter_connected.search(data):
                self.log("VNC connected.")
                self.vncState = self.VNCState.CONNECTED
            if (self._vncState is self.VNCState.CONNECTED) and patter_disconnected.search(data):
                self.log("VNC disconnected.")
                self.vncState = self.VNCState.WAITING

        def _ended(exitCode):
            if exitCode != 0:
                self.vncState = self.VNCState.ERROR
                server_name = 'WayVNC' if self.use_wayland else 'X11VNC'
                self.promptError(f'{server_name}: Error occurred.\n'
                                  'Double check if the port is already used.')
                self.vncState = self.VNCState.OFF  # TODO: better handling error state
            else:
                self.vncState = self.VNCState.OFF
            self.log("VNC Exited.")
            atexit.unregister(self.stopVNC)
        # load settings
        with open(CONFIG_PATH, 'r') as f:
            config = json.load(f)
        log_path = WAYVNC_LOG_PATH if self.use_wayland else X11VNC_LOG_PATH
        logfile = open(log_path, "wb")
        self.vncServer = AsyncSubprocess(_connected, _received, _received, _ended, logfile)
        try:
            virt = self.xrandr.get_virtual_screen()
        except RuntimeError as e:
            self.promptError(str(e))
            return
        if self.use_wayland:
            arg = f"wayvnc --output={virt.name}"
            if self.vncUsePassword and os.path.isfile(WAYVNC_CONFIG_PATH):
                arg += f" --config={WAYVNC_CONFIG_PATH}"
            arg += f" 0.0.0.0 {port}"
        else:
            options = ''
            if config['customX11vncArgs']['enabled']:
                options = config['customX11vncArgs']['value']
            else:
                for key, value in config['x11vncOptions'].items():
                    if value['available'] and value['enabled']:
                        options += key + ' '
                        if value['arg'] is not None:
                            options += str(value['arg']) + ' '
            clip = f"{virt.width}x{virt.height}+{virt.x_offset}+{virt.y_offset}"
            arg = f"x11vnc -rfbport {port} -clip {clip} {options}"
            if self.vncUsePassword:
                arg += f" -rfbauth {X11VNC_PASSWORD_PATH}"
        self.vncServer.run(arg)
        # auto stop on exit
        atexit.register(self.stopVNC, force=True)

    @pyqtSlot(str)
    def openDisplaySetting(self, app: str = "arandr"):
        # define callbacks
        def _connected():
            self.log("External Display Setting opened.")

        def _received(data):
            pass

        def _ended(exitCode):
            self.log("External Display Setting closed.")
            self.onDisplaySettingClosed.emit()
            if exitCode != 0:
                self.promptError(f'Error opening "{running_program}".')
        with open(DATA_PATH, 'r') as f:
            data = json.load(f)['displaySettingApps']
            if app not in data:
                self.promptError('Wrong display settings program')
                return
        program_list = [data[app]['args'], "arandr"]
        program = AsyncSubprocess(_connected, _received, _received, _ended, None)
        running_program = ''
        for arg in program_list:
            if not shutil.which(arg.split()[0]):
                continue
            running_program = arg
            program.run(arg)
            return
        self.promptError('Failed to find a display settings program.\n'
                         'Please install ARandR package.\n'
                         '(e.g. sudo apt-get install arandr)\n'
                         'Please issue a feature request\n'
                         'if you wish to add a display settings\n'
                         'program for your Desktop Environment.')

    @pyqtSlot()
    def stopVNC(self, force=False):
        vnc_server = getattr(self, 'vncServer', None)
        if force:
            if vnc_server is not None:
                vnc_server.close()
            self._vncState = self.VNCState.OFF
            return
        if self._vncState in (self.VNCState.WAITING, self.VNCState.CONNECTED):
            if vnc_server is not None:
                vnc_server.close()
        else:
            self.promptError("stopVNC called while it is not running")

    @pyqtSlot()
    def clearCache(self):
        # engine.clearComponentCache()
        pass

    @pyqtSlot()
    def quitProgram(self):
        self.blockSignals(True)  # This will prevent invoking auto-restart or etc.
        if self._vncState in (self.VNCState.WAITING, self.VNCState.CONNECTED):
            self.stopVNC(force=True)
        if self._virtScreenCreated:
            try:
                self.xrandr.delete_virtual_screen()
            except RuntimeError:
                pass
            self._virtScreenCreated = False
        QApplication.instance().quit()


class Cursor(QObject):
    """ Global mouse cursor position """

    def __init__(self, parent=None):
        super(Cursor, self).__init__(parent)

    @pyqtProperty(int)
    def x(self):
        cursor = QCursor().pos()
        return cursor.x()

    @pyqtProperty(int)
    def y(self):
        cursor = QCursor().pos()
        return cursor.y()


class Network(QObject):
    """ Backend class for network interfaces """
    onIPAddressesChanged = pyqtSignal()

    def __init__(self, parent=None):
        super(Network, self).__init__(parent)

    @pyqtProperty('QStringList', notify=onIPAddressesChanged)
    def ipAddresses(self):
        if _HAS_NETIFACES:
            for interface in interfaces():
                if interface == 'lo':
                    continue
                addresses = ifaddresses(interface).get(AF_INET, None)
                if addresses is None:
                    continue
                for link in addresses:
                    if link is not None:
                        yield link['addr']
            return
        # Fallback using `ip` command when netifaces is unavailable
        try:
            out = subprocess.check_output(
                ["ip", "-4", "-o", "addr", "show"],
                stderr=subprocess.DEVNULL,
                text=True,
            )
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 4 and parts[1] != "lo":
                    yield parts[3].split("/")[0]
        except Exception:
            pass

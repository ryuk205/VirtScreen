"""Subprocess wrapper"""

import subprocess
import asyncio
import signal
import shlex
import os
import logging


class SubprocessWrapper:
    """Subprocess wrapper class"""
    def __init__(self):
        pass

    def check_output(self, arg) -> str:
        return subprocess.check_output(shlex.split(arg), stderr=subprocess.STDOUT).decode('utf-8')

    def run(self, arg: str, input: str = None, check=False) -> str:
        if input:
            input = input.encode('utf-8')
        return subprocess.run(shlex.split(arg), input=input, stdout=subprocess.PIPE,
                              check=check, stderr=subprocess.STDOUT).stdout.decode('utf-8')


class _Protocol(asyncio.SubprocessProtocol):
    """SubprocessProtocol implementation"""

    def __init__(self, outer):
        self.outer = outer
        self.transport: asyncio.SubprocessTransport

    def connection_made(self, transport):
        logging.info("connectionMade!")
        self.outer.connected()
        self.transport = transport
        stdin_transport = transport.get_pipe_transport(0)
        if stdin_transport is not None:
            stdin_transport.close()  # No more input

    def pipe_data_received(self, fd, data):
        if fd == 1:  # stdout
            self.outer.out_recevied(data)
            if self.outer.logfile is not None:
                self.outer.logfile.write(data)
                self.outer.logfile.flush()
        elif fd == 2:  # stderr
            self.outer.err_recevied(data)
            if self.outer.logfile is not None:
                self.outer.logfile.write(data)
                self.outer.logfile.flush()

    def pipe_connection_lost(self, fd, exc):
        if fd == 0:
            logging.info("stdin is closed. (we probably did it)")
        elif fd == 1:
            logging.info("The child closed their stdout.")
        elif fd == 2:
            logging.info("The child closed their stderr.")

    def connection_lost(self, exc):
        logging.info("Subprocess connection lost.")

    def process_exited(self):
        if self.outer.logfile is not None:
            self.outer.logfile.close()
        self.transport.close()
        return_code = self.transport.get_returncode()
        if return_code is None:
            logging.error("Unknown exit")
            self.outer.ended(1)
            return
        logging.info(f"processEnded, status {return_code}")
        self.outer.ended(return_code)


class AsyncSubprocess:
    """Asynchronous subprocess wrapper class supporting both asyncio and Qt QProcess."""

    def __init__(self, connected, out_recevied, err_recevied, ended, logfile=None):
        self.connected = connected
        self.out_recevied = out_recevied
        self.err_recevied = err_recevied
        self.ended = ended
        self.logfile = logfile
        self.transport = None
        self.protocol = None
        self._qprocess = None

    async def _run(self, arg: str, loop: asyncio.AbstractEventLoop):
        self.transport, self.protocol = await loop.subprocess_exec(
            lambda: _Protocol(self), *shlex.split(arg), env=os.environ)

    def _run_qprocess(self, arg: str):
        from PyQt5.QtCore import QProcess, QProcessEnvironment
        parts = shlex.split(arg)
        proc = QProcess()
        env = QProcessEnvironment.systemEnvironment()
        proc.setProcessEnvironment(env)

        def on_started():
            logging.info("QProcess started!")
            self.connected()

        def on_stdout():
            data = bytes(proc.readAllStandardOutput())
            if data:
                self.out_recevied(data)
                if self.logfile is not None:
                    self.logfile.write(data)
                    self.logfile.flush()

        def on_stderr():
            data = bytes(proc.readAllStandardError())
            if data:
                self.err_recevied(data)
                if self.logfile is not None:
                    self.logfile.write(data)
                    self.logfile.flush()

        def on_finished(exit_code, _exit_status):
            if self.logfile is not None:
                self.logfile.close()
                self.logfile = None
            self._qprocess = None
            proc.deleteLater()
            logging.info(f"QProcess ended, status {exit_code}")
            self.ended(exit_code)

        proc.started.connect(on_started)
        proc.readyReadStandardOutput.connect(on_stdout)
        proc.readyReadStandardError.connect(on_stderr)
        proc.finished.connect(on_finished)
        self._qprocess = proc
        proc.start(parts[0], parts[1:])

    def run(self, arg: str):
        """Spawn a process.

        Arguments:
            arg {str} -- arguments in string
        """
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self._run(arg, loop))
            return
        except RuntimeError:
            pass

        # If no asyncio loop is running, prefer QProcess when a Qt app is active
        try:
            from PyQt5.QtCore import QCoreApplication
            if QCoreApplication.instance() is not None:
                self._run_qprocess(arg)
                return
        except ImportError:
            pass

        loop = asyncio.get_event_loop()
        loop.create_task(self._run(arg, loop))

    def close(self):
        """Kill a spawned process."""
        if self._qprocess is not None:
            proc = self._qprocess
            self._qprocess = None
            from PyQt5.QtCore import QProcess
            if proc.state() != QProcess.NotRunning:
                proc.terminate()
                if not proc.waitForFinished(2000):
                    proc.kill()
                    proc.waitForFinished(1000)
            return
        if self.transport is not None:
            self.transport.send_signal(signal.SIGINT)

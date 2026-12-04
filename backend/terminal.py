"""Interactive terminal session for the hub (a real PTY, not a fake shell).

The TERM tile in the dashboard talks to ``WS /ws/term``. Each socket gets its
own pseudo-terminal running the operator's login shell, so anything typed in
the browser behaves like a local terminal: full-screen programs (vim, htop) and
``claude`` (Claude Code) render properly through xterm.js.

Security posture (read before changing):
* The shell runs as the hub's OS user with that user's privileges. The hub
  binds loopback only, and the WebSocket enforces the same Origin allowlist as
  the rest of the API, so no other web page can attach to it.
* A concurrent-session cap limits how many shells one kiosk can open.
* The shell lives exactly as long as its WebSocket: closing the socket sends
  SIGHUP to the shell's process group and reaps it.
"""

from __future__ import annotations

import fcntl
import os
import pty
import shlex
import signal
import struct
import termios
import time
from typing import Sequence

DEFAULT_COLS = 80
DEFAULT_ROWS = 24


def default_shell_argv() -> list[str]:
    """The operator's login shell, or ``YEETUZX_TERM_CMD`` when it is set."""
    override = os.environ.get("YEETUZX_TERM_CMD", "").strip()
    if override:
        return shlex.split(override)
    return [os.environ.get("SHELL") or "/bin/bash", "-l"]


class PtyTerminal:
    """One shell attached to a pseudo-terminal master file descriptor."""

    def __init__(
        self,
        argv: Sequence[str] | None = None,
        *,
        cwd: str | None = None,
        cols: int = DEFAULT_COLS,
        rows: int = DEFAULT_ROWS,
    ) -> None:
        argv = list(argv) if argv else default_shell_argv()
        env = dict(os.environ)
        env["TERM"] = "xterm-256color"
        env["COLORTERM"] = "truecolor"
        workdir = cwd or os.path.expanduser("~")

        pid, fd = pty.fork()
        if pid == 0:  # child: becomes session leader with the pty as controlling tty
            # Never let an exception escape here: after a failed exec the child
            # would otherwise keep running a copy of the hub server.
            try:
                os.chdir(workdir)
            except OSError:
                pass
            try:
                os.execvpe(argv[0], argv, env)  # never returns on success
            except OSError as exc:
                os.write(2, f"[hub] could not start {argv[0]}: {exc}\r\n".encode())
                os._exit(127)
        self.pid = pid
        self.fd = fd
        self._closed = False
        self.resize(cols, rows)

    def read(self, size: int = 4096) -> bytes:
        """Blocking read of shell output. Returns b"" once the shell has exited."""
        try:
            return os.read(self.fd, size)
        except OSError:  # EIO on Linux when the child side closes
            return b""

    def write(self, data: bytes) -> None:
        if self._closed:
            return
        try:
            os.write(self.fd, data)
        except OSError:
            pass

    def resize(self, cols: int, rows: int) -> None:
        cols = max(10, min(int(cols), 400))
        rows = max(4, min(int(rows), 200))
        if self._closed:
            return
        try:
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        except OSError:
            pass

    def close(self) -> None:
        """Hang up the shell's process group and reap it. Safe to call twice."""
        if self._closed:
            return
        self._closed = True
        try:
            os.killpg(self.pid, signal.SIGHUP)
        except OSError:
            pass
        try:
            os.close(self.fd)
        except OSError:
            pass
        # Reap without blocking forever: give the shell a moment to exit on
        # SIGHUP, then SIGKILL the group if it ignored the hangup.
        for _ in range(20):
            try:
                done, _status = os.waitpid(self.pid, os.WNOHANG)
            except OSError:
                return
            if done:
                return
            time.sleep(0.05)
        try:
            os.killpg(self.pid, signal.SIGKILL)
            os.waitpid(self.pid, 0)
        except OSError:
            pass

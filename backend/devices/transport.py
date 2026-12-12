"""Line-oriented serial transport used by device adapters.

SerialTransport talks to real hardware through pyserial. FakeTransport is a
scripted stand-in for tests and must not import pyserial.
"""

from collections import deque
from typing import Protocol


_CONTROL_CHARS = ("\r", "\n", "\x00")


def _reject_control(s: str) -> None:
    """Refuse a command line that would be split or truncated on the wire."""
    if any(c in s for c in _CONTROL_CHARS):
        raise ValueError("embedded control character in command line")


class TransportGone(Exception):
    """Raised when the underlying device has disappeared (e.g. unplugged)."""


class Transport(Protocol):
    def write_line(self, s: str) -> None: ...

    def read_line(self, timeout: float) -> str | None:
        """Return the next line, or None if nothing arrives within timeout."""
        ...

    def reset_input(self) -> None:
        """Discard any buffered or pending input so the next read starts clean."""
        ...

    def reopen(self) -> None:
        """Re-establish the underlying connection; raise TransportGone on failure.

        Lets an adapter keep ONE stable transport object across an unplug/replug:
        the handle is torn down and re-opened in place, and buffered input is
        cleared, so the next read starts clean.
        """
        ...

    def close(self) -> None: ...

    @property
    def is_open(self) -> bool: ...


class SerialTransport:
    def __init__(self, port: str, baud: int = 115200, eol: str = "\n") -> None:
        import serial  # imported here so FakeTransport works without pyserial
        # Line terminator sent after each command. ESP firmware reads "\n";
        # the Flipper CLI only executes a line ended by "\r" (LF is echoed, never run).
        self._eol = eol

        self._serial = serial
        self._serial_error = serial.SerialException
        self._port = port
        self._baud = baud
        self._buf = b""  # partial line carried over between read_line calls
        self._ser = None
        # Boot tolerance: a satellite absent at startup must register
        # DISCONNECTED, not crash the hub. Attempt the open now but swallow a
        # TransportGone so construction never hard-fails; is_open stays False
        # and the manager drives a later reopen() when the device appears.
        try:
            self.open()
        except TransportGone:
            self._ser = None

    def open(self) -> None:
        """Open the underlying serial handle. Raises TransportGone on failure."""
        if self._ser is not None and self._ser.is_open:
            return
        try:
            self._ser = self._serial.Serial(
                port=self._port, baudrate=self._baud, timeout=0
            )
        except self._serial_error as exc:
            self._ser = None
            raise TransportGone(str(exc)) from exc
        self._buf = b""

    def reopen(self) -> None:
        """Tear down any existing handle and open a fresh one (TransportGone on failure)."""
        if self._ser is not None:
            try:
                self._ser.close()
            except self._serial_error:
                pass
        self._ser = None
        self._buf = b""
        self.open()

    def _require_open(self) -> None:
        if self._ser is None:
            raise TransportGone("serial port is not open")

    def write_line(self, s: str) -> None:
        _reject_control(s)
        self._require_open()
        try:
            self._ser.write((s + self._eol).encode("utf-8"))
        except self._serial_error as exc:
            raise TransportGone(str(exc)) from exc

    def reset_input(self) -> None:
        self._require_open()
        try:
            self._ser.reset_input_buffer()
        except self._serial_error as exc:
            raise TransportGone(str(exc)) from exc
        self._buf = b""

    def read_line(self, timeout: float) -> str | None:
        self._require_open()
        try:
            self._ser.timeout = timeout
            self._buf += self._ser.readline()
        except self._serial_error as exc:
            raise TransportGone(str(exc)) from exc
        if not self._buf.endswith(b"\n"):
            return None  # timed out mid-line; keep the partial for the next call
        line, self._buf = self._buf, b""
        return line.decode("utf-8", errors="replace").rstrip("\r\n")

    def close(self) -> None:
        if self._ser is not None:
            self._ser.close()

    @property
    def is_open(self) -> bool:
        return self._ser is not None and self._ser.is_open


class FakeTransport:
    """Scripted transport: writing a trigger line queues its response lines.

    Key "" holds unsolicited lines, which are queued immediately.
    """

    def __init__(
        self, scripted: list[tuple[str, list[str]]], *, dead: bool = False
    ) -> None:
        self._script = scripted
        self._pending: deque[str] = deque()
        # ``dead`` models a device absent at boot: is_open is False and reopen()
        # fails until make_available() is called (the device is plugged in).
        self._dead = dead
        self._open = not dead
        self._reopen_ok = not dead
        self._queue_unsolicited()

    def _queue_unsolicited(self) -> None:
        for trigger, lines in self._script:
            if trigger == "":
                self._pending.extend(lines)

    def write_line(self, s: str) -> None:
        _reject_control(s)
        self._check_alive()
        for trigger, lines in self._script:
            if trigger == s and trigger != "":
                self._pending.extend(lines)

    def read_line(self, timeout: float) -> str | None:
        self._check_alive()
        return self._pending.popleft() if self._pending else None

    def reset_input(self) -> None:
        self._check_alive()
        self._pending.clear()

    def reopen(self) -> None:
        """Re-arm a dead fake, or raise TransportGone if it is still absent."""
        if not self._reopen_ok:
            raise TransportGone("fake device still absent")
        self._dead = False
        self._open = True
        self._pending.clear()
        self._queue_unsolicited()

    def close(self) -> None:
        self._open = False

    @property
    def is_open(self) -> bool:
        return self._open and not self._dead

    def die(self) -> None:
        """Simulate unplugging: all I/O raises TransportGone and reopen() fails."""
        self._dead = True
        self._reopen_ok = False

    def make_available(self) -> None:
        """Test hook: simulate (re)plugging the device so the next reopen() succeeds."""
        self._reopen_ok = True

    def _check_alive(self) -> None:
        if self._dead:
            raise TransportGone("fake device unplugged")

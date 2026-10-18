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

    def close(self) -> None: ...

    @property
    def is_open(self) -> bool: ...


class SerialTransport:
    def __init__(self, port: str, baud: int = 115200) -> None:
        import serial  # imported here so FakeTransport works without pyserial

        self._serial_error = serial.SerialException
        self._buf = b""  # partial line carried over between read_line calls
        try:
            self._ser = serial.Serial(port=port, baudrate=baud, timeout=0)
        except serial.SerialException as exc:
            raise TransportGone(str(exc)) from exc

    def write_line(self, s: str) -> None:
        _reject_control(s)
        try:
            self._ser.write((s + "\n").encode("utf-8"))
        except self._serial_error as exc:
            raise TransportGone(str(exc)) from exc

    def reset_input(self) -> None:
        try:
            self._ser.reset_input_buffer()
        except self._serial_error as exc:
            raise TransportGone(str(exc)) from exc
        self._buf = b""

    def read_line(self, timeout: float) -> str | None:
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
        self._ser.close()

    @property
    def is_open(self) -> bool:
        return self._ser.is_open


class FakeTransport:
    """Scripted transport: writing a trigger line queues its response lines.

    Key "" holds unsolicited lines, which are queued immediately.
    """

    def __init__(self, scripted: list[tuple[str, list[str]]]) -> None:
        self._script = scripted
        self._pending: deque[str] = deque()
        self._dead = False
        self._open = True
        for trigger, lines in scripted:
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

    def close(self) -> None:
        self._open = False

    @property
    def is_open(self) -> bool:
        return self._open and not self._dead

    def die(self) -> None:
        """Simulate unplugging the device: all further I/O raises TransportGone."""
        self._dead = True

    def _check_alive(self) -> None:
        if self._dead:
            raise TransportGone("fake device unplugged")

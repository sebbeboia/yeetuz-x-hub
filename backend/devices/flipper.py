"""Flipper Zero adapter over its USB-serial CLI.

Probe, info, and directory listing are read-only. Operator control goes through
``run`` (a CLI allowlist), ``read_text`` (text files only, for loot pulls) and
``open_app`` (launch an installed FAP). Every read is bounded by READ_TIMEOUT;
a silent device yields None/empty rather than a hang. TransportGone is not
caught here; the monitor layer marks the device DISCONNECTED.
"""

from __future__ import annotations

import re
import time

from backend.devices.transport import Transport

READ_TIMEOUT = 0.3  # seconds of silence that end a CLI response
MAX_READ_SECONDS = 2.0  # total wall-clock cap on one response, even if lines keep coming
MAX_TEXT_LINES = 2000  # cap on one text pull so a huge file cannot wedge the hub

_FW_LINE = re.compile(r"^fw:\s*(\S+)")


def _parse_info(lines: list[str]) -> dict[str, str]:
    """Parse ``info device`` key/value lines (``key : value``); echo and prompt lines are skipped."""
    info: dict[str, str] = {}
    for line in lines:
        key, sep, value = line.partition(":")
        if sep and " " not in key.strip():
            info[key.strip()] = value.strip()
    return info


_STORAGE_ENTRY = re.compile(r"^\[([DF])\] (.+)$")
# Size suffix the Flipper prints on files, e.g. "176935b", "4.5k", "12M".
_SIZE_TOKEN = re.compile(r"\d+(?:\.\d+)?[bBkKmMgG]?")
_APP_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_ .-]{0,63}")

# Verbs the operator may send through the hub. Anything that writes, removes,
# formats, updates, or transmits is absent on purpose: destructive storage
# verbs and RF commands must be done on the device itself.
ALLOWED_CLI_VERBS: tuple[str, ...] = (
    "help",
    "info",
    "power info",
    "storage info",
    "storage list",
    "storage stat",
    "storage read",
    "loader list",
    "loader info",
    "loader open",
    "loader close",
)

# Text-only pulls. Binary formats (.bm, .fap, .png) would be corrupted by the
# line-oriented CLI, so they are refused rather than silently mangled.
TEXT_EXTENSIONS: tuple[str, ...] = (
    ".txt", ".log", ".csv", ".json", ".md",
    ".nfc", ".sub", ".ibtn", ".rfid", ".ir",
)


class CommandNotAllowed(ValueError):
    """Raised for a CLI line, path, or app name the hub refuses to send."""


class TruncatedResponse(RuntimeError):
    """The device response hit a deadline or line cap; the data is incomplete."""


# Printable ASCII only. Any control character (CR/LF splits a line into a second
# command; tab, ESC and friends can change how the CLI parses it) is refused
# before the allowlist is even consulted, so the check and the write see the
# same string.
_PRINTABLE_ASCII = re.compile(r"[\x20-\x7e]+")


def is_allowed_cli(line: str) -> bool:
    """True when ``line`` is printable ASCII and an allowlisted verb (plus arguments)."""
    text = line.strip()
    if not _PRINTABLE_ASCII.fullmatch(text):
        return False
    return any(text == verb or text.startswith(verb + " ") for verb in ALLOWED_CLI_VERBS)


def _check_path(path: str) -> None:
    if not re.fullmatch(r"/[A-Za-z0-9_./ -]*", path) or ".." in path:
        raise CommandNotAllowed("invalid flipper path")


class FlipperAdapter:
    def __init__(self, transport: Transport) -> None:
        self._transport = transport
        # Firmware version from the last successful `info device`. The liveness
        # sweep runs every tick, so the heavy info dump is only sent when unknown.
        self._firmware: str | None = None

    def probe(self) -> str | None:
        """Liveness + firmware version, or None when the device is silent.

        Real Flipper firmware (format 3.x) does not print a ``fw:`` banner. A
        bare Enter only returns the ``>:`` prompt, so the version is read from
        ``info device`` (``firmware.version``), which is the only reliable
        source. The ``fw:`` banner is still honoured when a build emits one.
        """
        self._transport.write_line("")  # bare enter wakes the CLI prompt
        lines, truncated = self._read_response()
        if truncated:
            return None
        for line in lines:
            match = _FW_LINE.match(line)
            if match:
                return match.group(1)
        if self._firmware is not None:
            if lines:
                return self._firmware  # answered the wake and version already known
            self._firmware = None  # silent: forget it, a replug may be different firmware
            return None
        self._transport.write_line("info device")
        lines, truncated = self._read_response()
        if truncated:
            return None
        info = _parse_info(lines)
        if "hardware.model" in info and info.get("firmware.version"):
            self._firmware = info["firmware.version"]
            return self._firmware
        return None

    def info(self) -> dict[str, str]:
        self._transport.write_line("info device")
        lines, truncated = self._read_response()
        if truncated:
            return {}
        return _parse_info(lines)

    def run(self, line: str) -> tuple[list[str], bool]:
        """Send one allowlisted CLI line; return (response lines, truncated)."""
        if not is_allowed_cli(line):
            raise CommandNotAllowed("command not allowed from the hub")
        text = line.strip()
        self._transport.write_line(text)
        return self._read_response()

    def read_text(self, path: str) -> list[str]:
        """Return the lines of a text file on the SD card (CommandNotAllowed if refused).

        Raises TruncatedResponse when the device stops answering mid-file, so a
        partial capture is never saved as if it were complete.
        """
        _check_path(path)
        if not path.lower().endswith(TEXT_EXTENSIONS):
            raise CommandNotAllowed("only text files can be pulled")
        self._transport.write_line(f"storage read {path}")
        lines, truncated = self._read_response(max_lines=MAX_TEXT_LINES)
        if truncated:
            raise TruncatedResponse("flipper response was cut short")
        # `storage read` may echo a size header first; keep only the content.
        if lines and lines[0].lower().startswith("size:"):
            lines = lines[1:]
        return lines

    def open_app(self, name: str) -> bool:
        """Launch an installed FAP by name. Returns False on an invalid name."""
        if not _APP_NAME.fullmatch(name) or not _PRINTABLE_ASCII.fullmatch(name):
            raise CommandNotAllowed("invalid app name")
        lines, truncated = self.run(f"loader open {name}")
        return not truncated

    def list_dir(self, path: str) -> list[str]:
        _check_path(path)
        self._transport.write_line(f"storage list {path}")
        names: list[str] = []
        lines, truncated = self._read_response()
        if truncated:
            return []
        for line in lines:
            # Entries arrive tab-indented ("\t[D] apps"); the command echo does not match.
            match = _STORAGE_ENTRY.match(line.strip())
            if not match:
                continue
            kind, rest = match.groups()
            if kind == "D":
                names.append(rest + "/")
            else:
                name, _, size = rest.rpartition(" ")
                name = name if _SIZE_TOKEN.fullmatch(size) else rest
                if not name:
                    continue
                names.append(name)
        return names

    def _read_response(self, max_lines: int | None = None) -> tuple[list[str], bool]:
        """Return (lines, truncated). truncated means the deadline or line cap hit mid-stream."""
        lines: list[str] = []
        deadline = time.monotonic() + MAX_READ_SECONDS
        while time.monotonic() < deadline:
            if max_lines is not None and len(lines) >= max_lines:
                break
            line = self._transport.read_line(READ_TIMEOUT)
            if line is None:
                return lines, False
            lines.append(line)
        self._resync(deadline=time.monotonic() + MAX_READ_SECONDS)
        return lines, True

    def _resync(self, deadline: float) -> None:
        """Drop leftover output so it cannot be attributed to the next command."""
        self._transport.reset_input()
        while time.monotonic() < deadline and self._transport.read_line(READ_TIMEOUT) is not None:
            pass

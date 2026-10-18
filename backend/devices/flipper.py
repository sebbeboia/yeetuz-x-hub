"""Flipper Zero adapter over its USB-serial CLI.

Read-only helpers: probe the firmware, parse `info device`, parse
`storage list <path>`. Every read is bounded by READ_TIMEOUT; a silent device
yields None/empty rather than a hang. TransportGone is not caught here; the
monitor layer marks the device DISCONNECTED.
"""

from __future__ import annotations

import re
import time

from backend.devices.transport import Transport

READ_TIMEOUT = 0.3  # seconds of silence that end a CLI response
MAX_READ_SECONDS = 2.0  # total wall-clock cap on one response, even if lines keep coming

_FW_LINE = re.compile(r"^fw:\s*(\S+)")
_STORAGE_ENTRY = re.compile(r"^\[([DF])\] (.+)$")


class FlipperAdapter:
    def __init__(self, transport: Transport) -> None:
        self._transport = transport

    def probe(self) -> str | None:
        self._transport.write_line("")  # bare enter wakes the CLI prompt
        lines, truncated = self._read_response()
        if truncated:
            return None
        for line in lines:
            match = _FW_LINE.match(line)
            if match:
                return match.group(1)
        return None

    def info(self) -> dict[str, str]:
        self._transport.write_line("info device")
        info: dict[str, str] = {}
        lines, truncated = self._read_response()
        if truncated:
            return {}
        for line in lines:
            key, sep, value = line.partition(":")
            if sep:
                info[key.strip()] = value.strip()
        return info

    def list_dir(self, path: str) -> list[str]:
        if not re.fullmatch(r"/[A-Za-z0-9_./ -]*", path) or ".." in path:
            raise ValueError("invalid flipper path")
        self._transport.write_line(f"storage list {path}")
        names: list[str] = []
        lines, truncated = self._read_response()
        if truncated:
            return []
        for line in lines:
            match = _STORAGE_ENTRY.match(line)
            if not match:
                continue
            kind, rest = match.groups()
            if kind == "D":
                names.append(rest + "/")
            else:
                name, _, size = rest.rpartition(" ")
                name = name if size.isdigit() else rest
                if not name:
                    continue
                names.append(name)
        return names

    def _read_response(self) -> tuple[list[str], bool]:
        """Return (lines, truncated). truncated means the total deadline hit mid-stream."""
        lines: list[str] = []
        deadline = time.monotonic() + MAX_READ_SECONDS
        while time.monotonic() < deadline:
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

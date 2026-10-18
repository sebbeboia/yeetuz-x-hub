"""ESP8266 pentool adapter over its USB-serial CLI.

Plan 1 scope: probe the firmware and parse recon scans into ApSightings.
Every read is bounded by READ_TIMEOUT per line and MAX_READ_SECONDS in total,
so a never-silent device cannot hang the caller. Lines outside the defined AP
format are skipped. TransportGone is not caught here; the monitor layer marks
the device DISCONNECTED.
"""

from __future__ import annotations

import re
import time

from backend.devices.transport import Transport
from backend.models import ApSighting

READ_TIMEOUT = 0.3  # seconds of silence that end a CLI response
MAX_READ_SECONDS = 2.0  # total wall-clock cap on one response, even if lines keep coming

_BANNER = re.compile(r"^== YEETUZ-X Redteam Multitool v(\S+) ==")
_AP_LINE = re.compile(
    r"^AP \d+ \| (.+?) \| ([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}) \| ch(\d+) \| "
    r"(-?\d+) \| (.+?) \| (\d+)$"
)


class EspAdapter:
    def __init__(self, transport: Transport) -> None:
        self._transport = transport

    def probe(self) -> str | None:
        self._transport.write_line("")  # bare enter wakes the CLI
        lines, truncated = self._read_response()
        if truncated:
            return None
        for line in lines:
            match = _BANNER.match(line)
            if match:
                return match.group(1)
        return None

    def scan(self) -> list[ApSighting]:
        self._transport.write_line("scan")
        lines, truncated = self._read_response()
        if truncated:
            return []
        sightings: list[ApSighting] = []
        for line in lines:
            match = _AP_LINE.match(line)
            if not match:
                continue
            ssid, bssid, channel, rssi, enc, clients = match.groups()
            sightings.append(
                ApSighting(
                    ssid=ssid,
                    bssid=bssid,
                    channel=int(channel),
                    rssi=int(rssi),
                    enc=enc,
                    clients=int(clients),
                )
            )
        return sightings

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

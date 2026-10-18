"""ESP8266 pentool adapter over its USB-serial CLI.

Plan 1 scope: probe the firmware (`ping` -> `PONG`) and parse recon scans
(`scan` -> `SCAN n`, `NET idx ch rssi ssid` lines, `OK`). `ERR busy` means the
device is mid-capture and yields no sightings. Every read is bounded by
READ_TIMEOUT per line and MAX_READ_SECONDS in total, so a never-silent device
cannot hang the caller. Unrecognized lines are skipped. TransportGone is not
caught here; the monitor layer marks the device DISCONNECTED.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable

from backend.devices.transport import Transport
from backend.models import ApSighting

READ_TIMEOUT = 0.3  # seconds of silence that end a CLI response
MAX_READ_SECONDS = 2.0  # total wall-clock cap on one response, even if lines keep coming

_PONG = "PONG"
_SCAN_END = "OK"
_BUSY = "ERR busy"
_NET_LINE = re.compile(r"^NET (\d+) (\d+) (-?\d+) (.+)$")
_AP_LINE = re.compile(
    r"^AP \d+ \| (.+?) \| ([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}) \| ch(\d+) \| "
    r"(-?\d+) \| (.+?) \| (\d+)$"
)


class EspAdapter:
    def __init__(self, transport: Transport) -> None:
        self._transport = transport

    def probe(self) -> str | None:
        self._transport.write_line("ping")
        lines, truncated = self._read_response(done=lambda line: line == _PONG)
        if truncated or _PONG not in lines:
            return None
        return "esp8266-pentool"

    def scan(self) -> list[ApSighting]:
        self._transport.write_line("scan")
        lines, truncated = self._read_response(done=lambda line: line in (_SCAN_END, _BUSY))
        if truncated or _BUSY in lines:
            return []
        sightings: list[ApSighting] = []
        for line in lines:
            sighting = _parse_sighting(line)
            if sighting is not None:
                sightings.append(sighting)
        return sightings

    def _read_response(self, done: Callable[[str], bool]) -> tuple[list[str], bool]:
        """Return (lines, truncated). Stops early on a line where done() is true.

        truncated means the total deadline hit mid-stream.
        """
        lines: list[str] = []
        deadline = time.monotonic() + MAX_READ_SECONDS
        while time.monotonic() < deadline:
            line = self._transport.read_line(READ_TIMEOUT)
            if line is None:
                return lines, False
            lines.append(line)
            if done(line):
                return lines, False
        self._resync(deadline=time.monotonic() + MAX_READ_SECONDS)
        return lines, True

    def _resync(self, deadline: float) -> None:
        """Drop leftover output so it cannot be attributed to the next command."""
        self._transport.reset_input()
        while time.monotonic() < deadline and self._transport.read_line(READ_TIMEOUT) is not None:
            pass


def _parse_sighting(line: str) -> ApSighting | None:
    """Parse one `NET` firmware line or one Pi-contract `AP` line; anything else is None."""
    net = _NET_LINE.match(line)
    if net:
        _idx, channel, rssi, ssid = net.groups()
        return ApSighting(
            ssid=ssid, bssid="", channel=int(channel), rssi=int(rssi), enc="", clients=0
        )
    ap = _AP_LINE.match(line)
    if ap:
        ssid, bssid, channel, rssi, enc, clients = ap.groups()
        return ApSighting(
            ssid=ssid,
            bssid=bssid,
            channel=int(channel),
            rssi=int(rssi),
            enc=enc,
            clients=int(clients),
        )
    return None

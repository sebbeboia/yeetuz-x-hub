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
_NOSEL = "ERR nosel"
_LOOT_HEADER = re.compile(r"^LOOT \d+$")
_KV = re.compile(r"^([A-Za-z_][\w.-]*)[=:](.*)$")
_INT = re.compile(r"^-?\d+$")
# Firmware-accepted capture durations (out-of-range values are clamped here
# so the device never silently substitutes its own default).
_SURVEY_RANGE = (10, 120)
_SNIFF_RANGE = (5, 300)
_NET_LINE = re.compile(r"^NET (\d+) (\d+) (-?\d+) (.+)$")
_AP_LINE = re.compile(
    r"^AP \d+ \| (.+?) \| ([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}) \| ch(\d+) \| "
    r"(-?\d+) \| (.+?) \| (\d+)$"
)


class EspError(Exception):
    """Base error for a firmware CLI failure (ERR reply or no/invalid reply)."""


class EspBusy(EspError):
    """The ESP is mid-capture (`ERR busy`) and refused the command."""


class EspNoSelection(EspError):
    """An action needs a selected target but none is selected (`ERR nosel`)."""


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

    def select(self, indices: list[int]) -> None:
        self._command("selc")
        for idx in indices:
            self._command(f"sel {int(idx)}")

    def clear_select(self) -> None:
        self._command("selc")

    def deauth(self) -> str:
        return self._command("deauth")

    def beacon(self) -> str:
        return self._command("beacon")

    def beacon_pnl(self) -> str:
        return self._command("pnl")

    def stop(self) -> str:
        return self._command("stop")

    def evil_twin(self) -> str:
        return self._command("evil")

    def sniff(self, secs: int) -> str:
        lo, hi = _SNIFF_RANGE
        return self._command(f"sniff {min(max(int(secs), lo), hi)}")

    def survey(self, secs: int) -> str:
        lo, hi = _SURVEY_RANGE
        return self._command(f"survey {min(max(int(secs), lo), hi)}")

    def status(self) -> dict:
        self._transport.write_line("status")
        lines, truncated = self._read_response(
            done=lambda line: line.startswith("STATUS ") or line.startswith("ERR ")
        )
        status_lines = [line for line in lines if line.startswith("STATUS ")]
        if truncated or not status_lines:
            raise EspError("no status reply from device")
        return _parse_status(status_lines[-1])

    def loot(self) -> list[str]:
        self._transport.write_line("loot")
        lines, truncated = self._read_response(done=lambda line: line == _SCAN_END)
        if truncated or not lines or lines[-1] != _SCAN_END:
            raise EspError("loot listing had no terminator")
        creds = lines[:-1]
        if creds and _LOOT_HEADER.match(creds[0]):
            creds = creds[1:]
        return creds

    def clear_loot(self) -> None:
        self._command("lootc")

    def _command(self, line: str) -> str:
        """Send one command and map its reply. Returns the OK payload.

        `OK <payload>` returns the payload; `ERR busy`, `ERR nosel` and any
        other ERR (e.g. `ERR idx`) raise the matching EspError subclass. A
        silent or truncated device raises EspError rather than hanging.
        """
        self._transport.write_line(line)
        lines, truncated = self._read_response(
            done=lambda reply: reply == _SCAN_END
            or reply.startswith("OK ")
            or reply.startswith("ERR ")
        )
        final = lines[-1] if lines else ""
        if truncated or not (final == _SCAN_END or final.startswith(("OK ", "ERR "))):
            raise EspError(f"no reply to {line!r}")
        if final == _BUSY:
            raise EspBusy(f"device busy, refused {line!r}")
        if final == _NOSEL:
            raise EspNoSelection(f"no target selected for {line!r}")
        if final.startswith("ERR"):
            raise EspError(f"device rejected {line!r}: {final}")
        return final[3:]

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


def _parse_status(line: str) -> dict:
    """Parse `STATUS k=v k2=v2`; accepts `k:v` too and skips bare tokens."""
    result: dict = {}
    for token in line[len("STATUS "):].split():
        pair = _KV.match(token)
        if pair is None:
            continue
        key, value = pair.groups()
        result[key] = int(value) if _INT.match(value) else value
    return result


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

"""ESP32 Marauder adapter over its USB-serial CLI.

The Marauder speaks a different dialect from the ESP8266 pentool (backend/
devices/esp.py). Key differences, which shape this adapter:

* **No OK/ERR handshake.** Commands are ``\\n``-terminated; the device simply
  streams human-readable lines until a ``stopscan``. So a command method is
  fire-and-forget: it writes the line and returns the exact string it sent
  (there is no payload to parse). ``scan()`` reads a bounded time *window*
  rather than waiting for a terminator.
* **Liveness is not ping/PONG.** ``probe()`` sends ``channel`` and treats any
  reply line within the window as "this is a Marauder".
* **Value sanitization is mandatory.** The Marauder treats a newline as a
  command separator, so every UI-supplied value (SSID, HTML filename, MAC,
  channel) is passed through ``sanitize_value`` first — a ``Free_WiFi\\nreboot``
  can then only ever be a single argument. (The SerialTransport also rejects
  control chars defensively, but sanitizing here keeps the value usable.)

The AP-line regexes (``_SCAN_RE`` / ``_LIST_RE``, including the trailing-
``Beacon:`` handling) and ``sanitize_value`` are ported verbatim from the
user's own ``~/headless-marauder-gui/marauder_core/{parsing,commands}.py``,
which track the official ESP32 Marauder CLI. TransportGone is NOT caught here
(PF-3): the monitor layer marks the device DISCONNECTED.
"""

from __future__ import annotations

import re
import time

from backend.devices.transport import Transport
from backend.models import ApSighting

# Total wall-clock cap on one scan window, and the per-line silence that ends a
# response early. Mirrors esp.py's bounded read so a never-silent device cannot
# hang the caller.
READ_TIMEOUT = 0.3
DEFAULT_SCAN_WINDOW = 2.0

_MAC = r"[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}"

# --- Ported verbatim from marauder_core.parsing ------------------------------
# scanap stream line. Only a genuine *trailing* "Beacon: <n>" stat is stripped
# (the firmware ends the line right after that integer), so an SSID that merely
# CONTAINS "Beacon: <digit>" mid-string is preserved: the trailing group needs
# the number to be the final token (\d+\s*$), which a mid-string hit is not.
_SCAN_RE = re.compile(
    r"RSSI:\s*(-?\d+)\s+Ch:\s*(\d+)\s+BSSID:\s*(" + _MAC + r")\s+ESSID:\s*(.*?)(?:\s+Beacon:\s*\d+\s*)?$"
)
# list -a / list -c dump line:  [0][CH:5] <name or mac> -54
_LIST_RE = re.compile(r"^\s*\[(\d+)\]\[CH:\s*(\d+)\]\s+(.*?)\s+(-?\d+)\s*$")


class MarauderError(Exception):
    """Base error for a Marauder CLI/transport failure."""


def sanitize_value(v: str) -> str:
    """Neutralize serial-command injection in a user-supplied value.

    Ported verbatim from ``marauder_core.commands._sanitize_value``. Every C0
    control char (incl. CR/LF/TAB) and DEL becomes a space, so the value can
    only ever be a single serial argument; printable ASCII and non-ASCII (e.g.
    an accented SSID) are preserved.
    """
    return "".join(" " if (ch < " " or ch == "\x7f") else ch for ch in str(v))


def parse_aps(lines: list[str]) -> list[ApSighting]:
    """Parse Marauder AP output into ApSighting rows.

    Handles both shapes: a ``scanap`` stream line (carries BSSID) and a
    ``list -a`` dump line (no BSSID -> ``bssid=""``). ``enc`` and ``clients``
    are not reported by these lines, so they default to ``""`` / ``0``. Any
    line that matches neither shape is skipped.
    """
    sightings: list[ApSighting] = []
    for line in lines:
        if not line:
            continue
        dump = _LIST_RE.match(line)
        if dump:
            _idx, channel, name, rssi = dump.groups()
            sightings.append(
                ApSighting(
                    ssid=name.strip(), bssid="", channel=int(channel),
                    rssi=int(rssi), enc="", clients=0,
                )
            )
            continue
        stream = _SCAN_RE.search(line)
        if stream:
            rssi, channel, bssid, ssid = stream.groups()
            sightings.append(
                ApSighting(
                    ssid=ssid.strip(), bssid=bssid.lower(), channel=int(channel),
                    rssi=int(rssi), enc="", clients=0,
                )
            )
    return sightings


class MarauderAdapter:
    """Drives one ESP32 Marauder over a line-oriented Transport.

    Every command method writes a single ``\\n``-terminated line (with all
    user-supplied values sanitized) and returns the exact string it sent, since
    the device streams output rather than acking. ``scan()`` is the one method
    that reads back: it streams for a bounded window and parses AP rows.
    """

    def __init__(self, transport: Transport, *, scan_window: float = DEFAULT_SCAN_WINDOW) -> None:
        self._transport = transport
        self._scan_window = scan_window

    # --- liveness -------------------------------------------------------------

    def probe(self) -> str | None:
        """Ask ``channel``; any reply line within the window means "Marauder".

        Returns ``"esp32-marauder"`` on an answer, ``None`` on silence.
        TransportGone propagates (PF-3) so the monitor marks it DISCONNECTED.
        """
        self._transport.write_line("channel")
        line = self._transport.read_line(READ_TIMEOUT)
        return "esp32-marauder" if line is not None else None

    # --- recon ----------------------------------------------------------------

    def scan(self, window: float | None = None) -> list[ApSighting]:
        """Run ``scanap`` for a bounded window, then ``stopscan``; parse rows.

        The radio is always released (``stopscan``) even if parsing finds
        nothing, so a scan can never leave the device streaming.
        """
        self._send("scanap")
        lines = self._read_window(self._scan_window if window is None else window)
        self._send("stopscan")
        return parse_aps(lines)

    def select(self, indices: list[int]) -> None:
        """``select -a <csv>`` — select APs by their list index."""
        csv = ",".join(str(int(i)) for i in indices)
        self._send(f"select -a {csv}")

    # --- attacks / transmit (gating lives in MarauderService) -----------------

    def deauth(self) -> str:
        return self._send("attack -t deauth")

    def beacon(self, mode: str = "r") -> str:
        return self._send(f"attack -t beacon -{sanitize_value(mode)}")

    def probe_flood(self) -> str:
        return self._send("attack -t probe")

    def rickroll(self) -> str:
        return self._send("attack -t rickroll")

    def evil_portal(self, html: str = "") -> str:
        base = "evilportal -c start"
        if html:
            base += f" -w {sanitize_value(html)}"
        return self._send(base)

    # --- device-occupying recon (lease, no TX) --------------------------------

    def wardrive(self) -> str:
        return self._send("wardrive")

    def packet_monitor(self) -> str:
        return self._send("packetcount")

    def capture_pmkid(
        self, channel: int | None = None, deauth: bool = False, targeted: bool = False
    ) -> str:
        """Enable SavePCAP, then ``sniffpmkid`` with the requested flags.

        ``deauth=True`` adds ``-d`` (transmits deauth to force handshakes); the
        service gates that path behind ARMED. Returns the sniff command string.
        """
        self._send("settings -s SavePCAP enable")
        cmd = "sniffpmkid"
        if channel is not None:
            cmd += f" -c {int(channel)}"
        if deauth:
            cmd += " -d"
        if targeted:
            cmd += " -l"
        return self._send(cmd)

    # --- safety release -------------------------------------------------------

    def stop(self) -> str:
        """``stopscan -f`` — force-stop any running scan/attack."""
        return self._send("stopscan -f")

    # --- internals ------------------------------------------------------------

    def _send(self, line: str) -> str:
        """Write one command line and return it (fire-and-forget: no ack)."""
        self._transport.write_line(line)
        return line

    def _read_window(self, seconds: float) -> list[str]:
        """Collect streamed lines until ``seconds`` elapse or the device falls
        silent. A ``read_line`` returning None (a quiet gap) ends the window
        early so a sparse scan does not always burn the full budget."""
        lines: list[str] = []
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            line = self._transport.read_line(READ_TIMEOUT)
            if line is None:
                break
            lines.append(line)
        return lines

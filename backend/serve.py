"""Uvicorn entrypoint: wire the real hub and serve it on 127.0.0.1:8080.

This is the production composition root. It builds the real ``DeviceManager``,
opens a serial transport per satellite (sharing each transport between the
manager's registry and that device's adapter so there is exactly one serial
connection per port), assembles the ``LiveMonitor``, and hands them to
``create_app`` together with the real ``read_power``.

Fully local/offline: binds only to the loopback interface, never a routable
address. A satellite that is not plugged in simply registers DISCONNECTED and
is skipped by the monitor; the hub still boots.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

# Make `python backend/serve.py` work too (the systemd unit and the README use
# that form). Running a script puts backend/ on sys.path, not the repo root, so
# `import backend.*` would otherwise fail and the hub would never start.
_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import uvicorn  # noqa: E402

from backend.app import create_app  # noqa: E402
from backend.devices.esp import EspAdapter
from backend.devices.flipper import FlipperAdapter
from backend.devices.manager import DeviceManager
from backend.devices.marauder import MarauderAdapter
from backend.devices.ports import identify_ports
from backend.devices.transport import SerialTransport, Transport, TransportGone
from backend.marauder import MarauderService
from backend.models import DeviceKind
from backend.monitor import LiveMonitor
from backend.status import read_power
from backend.terminal import PtyTerminal
from backend.wifi import WifiService

logger = logging.getLogger(__name__)

PORT = 8080
# Loopback by default: the kiosk dashboard is the only client. Remote access
# (the phone PWA) is opt-in: set YEETUZX_BIND to the Pi's LAN address and
# YEETUZX_TOKEN to a secret. Without a token a routable bind is refused.
HOST = os.environ.get("YEETUZX_BIND", "127.0.0.1")
API_TOKEN = os.environ.get("YEETUZX_TOKEN", "").strip() or None
# Extra Host / Origin values the phone may use (comma-separated), e.g.
# "yeetuz-x.local,192.168.1.50" and "http://192.168.1.50:8080".
EXTRA_HOSTS = [h.strip() for h in os.environ.get("YEETUZX_HOSTS", "").split(",") if h.strip()]
EXTRA_ORIGINS = [o.strip() for o in os.environ.get("YEETUZX_ORIGINS", "").split(",") if o.strip()]
LOOPBACK_BINDS = frozenset({"127.0.0.1", "localhost", "::1"})

# Captured credentials land under the repo's loot/ dir (created on first write;
# save_wifi_loot makes it 0700). Overridable so an operator can redirect it.
LOOT_BASE = Path(os.environ.get("YEETUZX_LOOT_DIR", Path(__file__).resolve().parent.parent / "loot"))

# Serial ports are overridable so the hub adapts to whatever enumeration the Pi
# gives the satellites. Defaults match the design (Flipper: ACM, ESP/Marauder:
# USB). The ESP8266 and ESP32 Marauder can share a USB-serial VID:PID, so their
# ports are disambiguated by a firmware PROBE (identify_ports), never by the
# /dev path or enumeration order — the env values are only the candidate pool
# plus the fallback each registers on when its probe finds nothing at boot.
ESP_PORT = os.environ.get("YEETUZX_ESP_PORT", "/dev/ttyUSB0")
MARAUDER_PORT = os.environ.get("YEETUZX_MARAUDER_PORT", "/dev/ttyUSB1")
FLIPPER_PORT = os.environ.get("YEETUZX_FLIPPER_PORT", "/dev/ttyACM0")


def _probe_identify() -> dict[DeviceKind, str]:
    """Probe the candidate USB-serial ports to bind ESP vs MARAUDER by firmware.

    Each candidate is opened once and asked: a ``ping``->``PONG`` answer is the
    ESP8266 pentool; a Marauder-shaped ``channel`` reply is the ESP32 Marauder.
    Every opened transport is closed by identify_ports. A candidate that cannot
    be opened (device absent) is simply skipped. Returns {kind: port} for the
    kinds that answered.
    """

    def esp_probe(t: Transport) -> bool:
        # A probe that finds the port dead (device absent) must not match; let a
        # TransportGone propagate so identify_ports skips that port for this kind.
        return bool(EspAdapter(t).probe())

    def marauder_probe(t: Transport) -> bool:
        return bool(MarauderAdapter(t).probe())

    def opener(port: str) -> Transport:
        # SerialTransport swallows a boot-time open failure (is_open stays False)
        # so construction never hard-fails; surface that here as TransportGone so
        # identify_ports treats an absent port as skippable, not as a live probe.
        t = SerialTransport(port)
        if not t.is_open:
            t.close()
            raise TransportGone(f"{port} did not open")
        return t

    candidates = list(dict.fromkeys([ESP_PORT, MARAUDER_PORT]))  # de-dup, keep order
    return identify_ports(
        candidates,
        {DeviceKind.ESP: esp_probe, DeviceKind.MARAUDER: marauder_probe},
        opener=opener,
    )


def _register_serial(
    manager: DeviceManager, kind: DeviceKind, port: str, eol: str = "\n"
) -> Transport | None:
    """Open one serial transport and register ``kind`` with it.

    The same transport instance is shared with the device's adapter. A
    SerialTransport defers/​tolerates a failed open, so a satellite absent at
    boot does not crash startup: it constructs (not open), the manager records
    it DISCONNECTED, and the monitor's recovery pass later calls reopen() on
    this same transport when the device is attached. The transport is always
    returned (never None) so the adapter keeps one stable handle across replugs.
    """
    holder: dict[str, Transport] = {}

    def factory() -> Transport:
        transport = SerialTransport(port, eol=eol)
        holder["transport"] = transport
        return transport

    manager.register(kind, factory)
    return holder.get("transport")


def build_app():
    """Assemble the real manager, adapters, monitor, and FastAPI app."""
    manager = DeviceManager()

    # Firmware-probe the two USB-serial candidates (they may share a VID:PID),
    # then register each on its identified port. A radio whose probe found
    # nothing falls back to its configured default so it still registers
    # DISCONNECTED and the monitor's recovery pass can reopen it when attached.
    try:
        identified = _probe_identify()
    except Exception:  # noqa: BLE001 - a probe failure must not crash boot
        logger.exception("USB probe-identify failed; using default port mapping")
        identified = {}
    esp_port = identified.get(DeviceKind.ESP, ESP_PORT)
    marauder_port = identified.get(DeviceKind.MARAUDER, MARAUDER_PORT)

    esp_transport = _register_serial(manager, DeviceKind.ESP, esp_port)
    marauder_transport = _register_serial(manager, DeviceKind.MARAUDER, marauder_port)
    flipper_transport = _register_serial(
        manager, DeviceKind.FLIPPER, FLIPPER_PORT, eol="\r"  # Flipper CLI needs CR
    )

    # Adapters only hold the transport; a None (absent device) is harmless
    # because the monitor skips any non-READY device before polling it.
    esp = EspAdapter(esp_transport)
    marauder = MarauderAdapter(marauder_transport)
    flipper = FlipperAdapter(flipper_transport)

    monitor = LiveMonitor(manager, esp, flipper, marauder=marauder)

    # Each radio's service drives the same adapter the monitor polls; the shared
    # DeviceManager lease guarantees recon and attacks never collide on a port.
    wifi_service = WifiService(manager, esp)
    marauder_service = MarauderService(manager, marauder)
    return create_app(
        manager,
        monitor,
        read_power,
        wifi_service=wifi_service,
        marauder_service=marauder_service,
        flipper=flipper,
        loot_base=LOOT_BASE,
        terminal_factory=PtyTerminal,
        allowed_hosts=("127.0.0.1", "localhost", *EXTRA_HOSTS),
        allowed_origins=(
            "http://127.0.0.1:8080",
            "http://localhost:8080",
            *EXTRA_ORIGINS,
        ),
        api_token=API_TOKEN,
    )


def main() -> None:
    if HOST not in LOOPBACK_BINDS and not API_TOKEN:
        raise SystemExit(
            f"refusing to bind {HOST}: set YEETUZX_TOKEN before enabling remote access"
        )
    uvicorn.run(build_app(), host=HOST, port=PORT)


if __name__ == "__main__":
    main()

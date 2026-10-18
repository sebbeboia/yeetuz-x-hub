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

import os

import uvicorn

from backend.app import create_app
from backend.devices.esp import EspAdapter
from backend.devices.flipper import FlipperAdapter
from backend.devices.manager import DeviceManager
from backend.devices.transport import SerialTransport, Transport
from backend.models import DeviceKind
from backend.monitor import LiveMonitor
from backend.status import read_power

HOST = "127.0.0.1"
PORT = 8080

# Serial ports are overridable so the hub adapts to whatever enumeration the Pi
# gives the satellites. Defaults match the design (Flipper: ACM, ESP: USB).
ESP_PORT = os.environ.get("YEETUZX_ESP_PORT", "/dev/ttyUSB0")
FLIPPER_PORT = os.environ.get("YEETUZX_FLIPPER_PORT", "/dev/ttyACM0")


def _register_serial(
    manager: DeviceManager, kind: DeviceKind, port: str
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
        transport = SerialTransport(port)
        holder["transport"] = transport
        return transport

    manager.register(kind, factory)
    return holder.get("transport")


def build_app():
    """Assemble the real manager, adapters, monitor, and FastAPI app."""
    manager = DeviceManager()

    esp_transport = _register_serial(manager, DeviceKind.ESP, ESP_PORT)
    flipper_transport = _register_serial(manager, DeviceKind.FLIPPER, FLIPPER_PORT)

    # Adapters only hold the transport; a None (absent device) is harmless
    # because the monitor skips any non-READY device before polling it.
    esp = EspAdapter(esp_transport)
    flipper = FlipperAdapter(flipper_transport)

    monitor = LiveMonitor(manager, esp, flipper)
    return create_app(manager, monitor, read_power)


def main() -> None:
    uvicorn.run(build_app(), host=HOST, port=PORT)


if __name__ == "__main__":
    main()

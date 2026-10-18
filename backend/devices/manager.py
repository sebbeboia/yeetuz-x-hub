"""Device registry, per-device lock, and the global armed master-safety.

This is the safety-critical core: it owns which USB device is granted to which
job and the single "armed" flag that gates every transmit/attack action. The
lock is a per-kind re-entrancy-free flag for a single-process event loop (no
threads), so no threading primitives are used here.
"""

from __future__ import annotations

from typing import Callable

from backend.devices.transport import Transport, TransportGone
from backend.models import DeviceKind, DeviceState, DeviceStatus


class DeviceBusy(Exception):
    """Raised by acquire() when the device's lock is already held."""


class NotArmed(Exception):
    """Raised by require_armed() when the master-safety is disarmed."""


class ArmedState:
    """Global master-safety. Disarming fires every registered abort callback."""

    def __init__(self) -> None:
        self.armed = False
        self._callbacks: list[Callable[[], None]] = []

    def arm(self) -> None:
        self.armed = True

    def disarm(self) -> None:
        # Fail-safe ordering: clear armed first, then abort every in-flight job.
        self.armed = False
        # Snapshot so a callback registering another on_disarm can't mutate the
        # list mid-iteration; run every callback even if some raise, so one bad
        # abort hook can't leave other jobs un-aborted.
        for cb in list(self._callbacks):
            try:
                cb()
            except Exception:  # noqa: BLE001 - every hook must be tried
                pass

    def on_disarm(self, cb: Callable[[], None]) -> None:
        self._callbacks.append(cb)


class _Device:
    """Internal registry entry: one USB device kind and its live transport."""

    def __init__(self, kind: DeviceKind) -> None:
        self.kind = kind
        self.transport: Transport | None = None
        self.state = DeviceState.DISCONNECTED
        self.port: str | None = None
        self.firmware: str | None = None
        self.locked = False


class Lease:
    """Context manager for a held device lock.

    Exiting releases the lock and restores the device to READY (unless the
    device was disconnected in the meantime, which clears the lock itself).
    """

    def __init__(self, manager: DeviceManager, kind: DeviceKind, job: str) -> None:
        self._manager = manager
        self.kind = kind
        self.job = job

    def __enter__(self) -> Lease:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self._manager._release(self.kind)


class DeviceManager:
    """Owns the device registry, per-device locks, and the armed state."""

    def __init__(self) -> None:
        self._devices: dict[DeviceKind, _Device] = {}
        self.armed = ArmedState()

    def register(
        self, kind: DeviceKind, transport_factory: Callable[[], Transport]
    ) -> None:
        """Open a transport via the factory and register the device.

        Success marks the device READY; a factory raising TransportGone marks
        it DISCONNECTED. Registering always starts from an unlocked device.
        """
        device = self._devices.setdefault(kind, _Device(kind))
        device.locked = False
        try:
            device.transport = transport_factory()
        except TransportGone:
            device.transport = None
            device.state = DeviceState.DISCONNECTED
            return
        device.state = DeviceState.READY

    def status(self, kind: DeviceKind) -> DeviceStatus:
        device = self._require(kind)
        return DeviceStatus(
            kind=device.kind,
            port=device.port,
            state=device.state,
            firmware=device.firmware,
        )

    def all_status(self) -> list[DeviceStatus]:
        return [self.status(kind) for kind in self._devices]

    def acquire(self, kind: DeviceKind, job: str) -> Lease:
        """Grant the device's lock to a job, or raise DeviceBusy if held."""
        device = self._require(kind)
        if device.locked:
            raise DeviceBusy(f"{kind.name} is already in use")
        device.locked = True
        device.state = DeviceState.BUSY
        return Lease(self, kind, job)

    def on_disconnect(self, kind: DeviceKind) -> None:
        """Handle a vanished device (Ruling PF-3: called by monitor/app layer).

        Clears any held lock and marks the device DISCONNECTED.
        """
        device = self._require(kind)
        device.locked = False
        device.transport = None
        device.state = DeviceState.DISCONNECTED

    def require_armed(self) -> None:
        """Gate a transmit/attack action; raise NotArmed when disarmed."""
        if not self.armed.armed:
            raise NotArmed("master-safety is disarmed")

    def _release(self, kind: DeviceKind) -> None:
        device = self._require(kind)
        if not device.locked:
            return  # already released (e.g. by on_disconnect)
        device.locked = False
        device.state = DeviceState.READY

    def _require(self, kind: DeviceKind) -> _Device:
        device = self._devices.get(kind)
        if device is None:
            raise KeyError(f"device {kind.name} is not registered")
        return device

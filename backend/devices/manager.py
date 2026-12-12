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
        self.factory: Callable[[], Transport] | None = None  # retained for reconnect
        self.state = DeviceState.DISCONNECTED
        self.port: str | None = None
        self.firmware: str | None = None
        self.locked = False
        self.owner_token = 0  # bumped each (re-)register, acquire, and disconnect


class Lease:
    """Context manager for a held device lock.

    Exiting releases the lock and restores the device to READY (unless the
    device was disconnected in the meantime, which clears the lock itself).
    """

    def __init__(
        self, manager: DeviceManager, kind: DeviceKind, job: str, token: int
    ) -> None:
        self._manager = manager
        self.kind = kind
        self.job = job
        self._token = token  # identifies this owner generation; stale once bumped

    def __enter__(self) -> Lease:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self._manager._release(self.kind, self._token)


class DeviceManager:
    """Owns the device registry, per-device locks, and the armed state."""

    def __init__(self) -> None:
        self._devices: dict[DeviceKind, _Device] = {}
        self._token_seq = 0
        self.armed = ArmedState()

    def _next_token(self) -> int:
        self._token_seq += 1
        return self._token_seq

    def register(
        self, kind: DeviceKind, transport_factory: Callable[[], Transport]
    ) -> None:
        """Open a transport via the factory and register the device.

        A transport that opens (``is_open``) marks the device READY; a factory
        raising TransportGone, or a transport that cannot open yet (device
        absent at boot), marks it DISCONNECTED while retaining the factory and
        any transport so a later ``reconnect`` can recover it. Refuses with
        DeviceBusy if the kind currently holds a live lock, so a re-register can
        never steal an active lease. Each (re-)register begins a fresh owner
        generation (new token), which also invalidates any outstanding stale
        lease.
        """
        device = self._devices.setdefault(kind, _Device(kind))
        if device.locked:
            raise DeviceBusy(f"{kind.name} is in use; cannot re-register")
        device.owner_token = self._next_token()
        device.factory = transport_factory
        try:
            device.transport = transport_factory()
        except TransportGone:
            device.transport = None
            device.state = DeviceState.DISCONNECTED
            return
        device.state = (
            DeviceState.READY if device.transport.is_open else DeviceState.DISCONNECTED
        )

    def reconnect(self, kind: DeviceKind) -> bool:
        """Try to bring a DISCONNECTED device back to READY. Returns success.

        Re-opens the retained transport in place (``reopen``) so the device's
        adapter keeps its one stable transport object; if no transport was ever
        built (the boot factory raised), the factory is re-run. A TransportGone
        (still absent) leaves the device DISCONNECTED and never propagates. A
        successful reconnect begins a fresh owner generation.
        """
        device = self._require(kind)
        if device.state is not DeviceState.DISCONNECTED:
            return False
        try:
            if device.transport is not None:
                device.transport.reopen()
            elif device.factory is not None:
                device.transport = device.factory()
            else:
                return False
        except TransportGone:
            return False
        if device.transport is None or not device.transport.is_open:
            return False
        device.owner_token = self._next_token()
        device.state = DeviceState.READY
        return True

    def mark_unavailable(self, kind: DeviceKind) -> None:
        """Flag a present-but-silent device (probe returned no response).

        Only a READY device becomes UNAVAILABLE; BUSY/DISCONNECTED are left
        untouched so this can never disturb a held lease or a vanished device.
        """
        device = self._require(kind)
        # BUSY here means the liveness sweep holds the lease (acquire refuses
        # an API/operator job on a held device), so it is safe to flag it; the
        # lease release then keeps UNAVAILABLE rather than restoring READY.
        if device.state in (DeviceState.READY, DeviceState.BUSY):
            device.state = DeviceState.UNAVAILABLE

    def mark_available(self, kind: DeviceKind) -> None:
        """Restore an UNAVAILABLE device to READY once it answers again."""
        device = self._require(kind)
        if device.state is DeviceState.UNAVAILABLE:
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

    def acquire(self, kind: DeviceKind, job: str, *, allow_unavailable: bool = False) -> Lease:
        """Grant the device's lock to a job, or raise DeviceBusy if held.

        ``allow_unavailable`` is for the liveness sweep only: a present-but-silent
        device must still be probed so it can recover to READY.
        """
        device = self._require(kind)
        if device.locked:
            raise DeviceBusy(f"{kind.name} is already in use")
        ready = {DeviceState.READY}
        if allow_unavailable:
            ready.add(DeviceState.UNAVAILABLE)
        if device.state not in ready:
            # A DISCONNECTED/UNAVAILABLE device must never be marked BUSY: there
            # is nothing live to grant, so refuse rather than hand out a lock.
            raise DeviceBusy(
                f"{kind.name} is not ready to acquire (state {device.state.name})"
            )
        device.locked = True
        device.owner_token = self._next_token()
        device.state = DeviceState.BUSY
        return Lease(self, kind, job, device.owner_token)

    def on_disconnect(self, kind: DeviceKind) -> None:
        """Handle a vanished device (Ruling PF-3: called by monitor/app layer).

        Clears any held lock and marks the device DISCONNECTED. Bumps the owner
        token so any outstanding Lease becomes stale and can never match. The
        transport reference is RETAINED (not nulled) so ``reconnect`` can
        reopen() that same handle in place -- the device's adapter keeps one
        stable transport object across an unplug/replug.
        """
        device = self._require(kind)
        device.locked = False
        device.owner_token = self._next_token()
        device.state = DeviceState.DISCONNECTED

    def require_armed(self) -> None:
        """Gate a transmit/attack action; raise NotArmed when disarmed."""
        if not self.armed.armed:
            raise NotArmed("master-safety is disarmed")

    def _release(self, kind: DeviceKind, token: int) -> None:
        device = self._require(kind)
        # Only the current owner may release: a stale lease (token bumped by a
        # disconnect or a newer acquire) is a no-op and cannot free/flip the
        # current owner's lock.
        if not device.locked or device.owner_token != token:
            return
        device.locked = False
        if device.state is DeviceState.BUSY:
            # Idempotent/no-clobber: never flip DISCONNECTED or UNAVAILABLE back to READY.
            device.state = DeviceState.READY

    def _require(self, kind: DeviceKind) -> _Device:
        device = self._devices.get(kind)
        if device is None:
            raise KeyError(f"device {kind.name} is not registered")
        return device

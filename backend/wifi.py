"""WifiService: the safety-gating layer around the ESP WiFi adapter.

Recon is read-only and runs freely (no armed, no device lease). Every
transmit/attack action is refused server-side unless the master-safety is
ARMED and must hold the ESP device lease for its whole run, so it can never
collide with the live monitor or another job. `stop()` is the one exception:
it is a safety release, allowed while disarmed and taken without the lease so
it can end an in-flight action even while that action holds the lock.

Error convention (chosen, consistent, documented for the Task-4 API)
--------------------------------------------------------------------
Every attack *refusal* is surfaced as a single ``WifiRefused`` exception whose
``reason`` is one of the four strings the API must distinguish:

    "not_armed"   - master-safety disarmed (from DeviceManager.NotArmed)
    "busy"        - ESP lock already held, or the adapter reported `ERR busy`
    "no_selection"- an action needs a selected target but none is set
    "not_ready"   - the ESP is DISCONNECTED/UNAVAILABLE (nothing to grant)

Per Controller Ruling P2-1, Plan-1 ``acquire`` raises ``DeviceBusy`` for BOTH
an already-held lock AND a non-READY device; there is no ``DeviceNotReady``.
WifiService catches that one ``DeviceBusy`` and consults the device's current
state to split it into "busy" vs "not_ready". The API layer renders a refusal
by mapping ``WifiRefused.reason`` straight onto ``{"error": reason}``.

A genuine firmware/transport failure (base ``EspError`` that is not busy/nosel)
is NOT a policy refusal, so it propagates unchanged for the API to treat as a
500-class error. The lease is still released on that path.
"""

from __future__ import annotations

from backend.devices.esp import EspAdapter, EspBusy, EspNoSelection
from backend.devices.manager import DeviceBusy, DeviceManager, NotArmed
from backend.models import ApSighting, DeviceKind, DeviceState

_KIND = DeviceKind.ESP


class WifiRefused(Exception):
    """A policy refusal of an attack action, carrying a machine-readable reason.

    ``reason`` is one of: "not_armed", "busy", "no_selection", "not_ready".
    """

    def __init__(self, reason: str, message: str = "") -> None:
        self.reason = reason
        super().__init__(message or reason)


class WifiService:
    def __init__(self, manager: DeviceManager, esp: EspAdapter) -> None:
        self._manager = manager
        self._esp = esp

    # --- Recon: read-only, no armed, no lease --------------------------------

    def scan(self) -> list[ApSighting]:
        return self._esp.scan()

    def select(self, indices) -> None:
        self._esp.select(indices)

    def status(self) -> dict:
        return self._esp.status()

    def loot(self) -> list[str]:
        # Read-only listing. Never clears loot -- clear_loot() is explicit.
        return self._esp.loot()

    def clear_loot(self) -> None:
        """Explicit, destructive loot wipe. Never called from loot()."""
        self._esp.clear_loot()

    # --- Attack: require_armed + hold the ESP lease --------------------------

    def deauth(self) -> str:
        return self._attack("deauth", self._esp.deauth)

    def beacon(self) -> str:
        return self._attack("beacon", self._esp.beacon)

    def beacon_pnl(self) -> str:
        return self._attack("beacon_pnl", self._esp.beacon_pnl)

    def evil_twin(self) -> str:
        return self._attack("evil_twin", self._esp.evil_twin)

    def sniff(self, secs: int) -> str:
        return self._attack("sniff", lambda: self._esp.sniff(secs))

    # --- stop(): safety release, no armed, no lease --------------------------

    def stop(self) -> str:
        """End an in-flight action. Allowed disarmed; takes no lease.

        The ESP lock is typically held BUSY by the action being stopped, so
        stop() must NOT acquire -- it talks to the device directly to abort.
        """
        return self._esp.stop()

    # --- internals -----------------------------------------------------------

    def _attack(self, job: str, run):
        # 1) Master-safety first; never touch the adapter when disarmed.
        try:
            self._manager.require_armed()
        except NotArmed as exc:
            raise WifiRefused("not_armed", str(exc)) from exc

        # 2) Grab the ESP lease (refuses a held or non-READY device).
        try:
            lease = self._manager.acquire(_KIND, job)
        except DeviceBusy as exc:
            raise self._busy_or_not_ready(exc) from exc

        # 3) Run under the lease; release on EVERY exit (success or exception).
        with lease:
            try:
                return run()
            except EspBusy as exc:
                raise WifiRefused("busy", str(exc)) from exc
            except EspNoSelection as exc:
                raise WifiRefused("no_selection", str(exc)) from exc

    def _busy_or_not_ready(self, exc: DeviceBusy) -> WifiRefused:
        """Split one DeviceBusy (Ruling P2-1) into busy vs not_ready by state."""
        state = self._manager.status(_KIND).state
        reason = "busy" if state is DeviceState.BUSY else "not_ready"
        return WifiRefused(reason, str(exc))

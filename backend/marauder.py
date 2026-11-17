"""MarauderService: the safety-gating layer around the ESP32 Marauder adapter.

A sibling of ``WifiService`` (backend/wifi.py) for the second WiFi radio. It
reuses the same master-safety model, so the two radios obey one consistent
policy. Three tiers:

* **Recon** (``scan`` / ``select``): read-only, no armed, no device lease.
* **Hold** (``wardrive`` / ``packet_monitor`` / clientless ``capture_pmkid``):
  device-occupying recon that transmits nothing, so it takes the MARAUDER lease
  (to stay off the live monitor's back) but does NOT require armed. This is the
  spec-sanctioned clientless-capture path (Ruling 3).
* **Attack** (``deauth`` / ``beacon`` / ``probe_flood`` / ``rickroll`` /
  ``evil_portal`` / ``capture_handshake``): require_armed FIRST, then hold the
  lease for the whole run. ``capture_handshake`` is a PMKID capture WITH deauth
  (``-d``), which transmits, so it lives here — never on the hold path.

``stop()`` is the one ungated exception: a safety release, allowed disarmed and
taken without the lease so it can abort an in-flight action even while that
action holds the lock.

Refusals surface as a single ``MarauderRefused`` whose ``reason`` is one of the
four strings the API maps via ``_REFUSAL_STATUS``: ``not_armed`` / ``busy`` /
``no_selection`` / ``not_ready``. (The Marauder adapter never raises a selection
error, so ``no_selection`` is declared for parity but not produced here.) As in
WifiService, Plan-1 ``acquire`` raises one ``DeviceBusy`` for BOTH a held lock
and a non-READY device; this splits it into ``busy`` vs ``not_ready`` by state.
"""

from __future__ import annotations

from backend.devices.manager import DeviceBusy, DeviceManager, NotArmed
from backend.models import ApSighting, DeviceKind, DeviceState

_KIND = DeviceKind.MARAUDER


class MarauderRefused(Exception):
    """A policy refusal, carrying a machine-readable ``reason``.

    ``reason`` is one of: "not_armed", "busy", "no_selection", "not_ready".
    """

    def __init__(self, reason: str, message: str = "") -> None:
        self.reason = reason
        super().__init__(message or reason)


class MarauderService:
    def __init__(self, manager: DeviceManager, marauder) -> None:
        self._manager = manager
        self._marauder = marauder

    # --- Recon: no armed, no lease --------------------------------------------

    def scan(self) -> list[ApSighting]:
        return self._marauder.scan()

    def select(self, indices) -> None:
        self._marauder.select(indices)

    # --- Hold: lease WITHOUT armed (device-occupying recon, no TX) ------------

    def wardrive(self) -> str:
        return self._hold("wardrive", self._marauder.wardrive)

    def packet_monitor(self) -> str:
        return self._hold("packet_monitor", self._marauder.packet_monitor)

    def capture_pmkid(self, channel=None, targeted=False) -> str:
        """Clientless PMKID capture: occupies the radio but transmits nothing."""
        return self._hold(
            "capture_pmkid",
            lambda: self._marauder.capture_pmkid(
                channel=channel, deauth=False, targeted=targeted
            ),
        )

    # --- Attack: require_armed + hold the lease -------------------------------

    def deauth(self) -> str:
        return self._attack("deauth", self._marauder.deauth)

    def beacon(self, mode: str = "r") -> str:
        return self._attack("beacon", lambda: self._marauder.beacon(mode))

    def probe_flood(self) -> str:
        return self._attack("probe_flood", self._marauder.probe_flood)

    def rickroll(self) -> str:
        return self._attack("rickroll", self._marauder.rickroll)

    def evil_portal(self, html: str = "") -> str:
        return self._attack("evil_portal", lambda: self._marauder.evil_portal(html))

    def capture_handshake(self, channel=None, targeted=False) -> str:
        """PMKID capture WITH deauth (-d): it transmits, so it is armed-gated."""
        return self._attack(
            "capture_handshake",
            lambda: self._marauder.capture_pmkid(
                channel=channel, deauth=True, targeted=targeted
            ),
        )

    # --- stop(): safety release, no armed, no lease ---------------------------

    def stop(self) -> str:
        """End an in-flight action. Allowed disarmed; takes no lease."""
        return self._marauder.stop()

    # --- internals ------------------------------------------------------------

    def _hold(self, job: str, run):
        """Lease-only path: acquire the device, run, always release. No armed.

        For device-occupying recon that sends nothing (wardrive, packet count,
        clientless PMKID). It still needs the lease so it can't collide with the
        live monitor or another job.
        """
        try:
            lease = self._manager.acquire(_KIND, job)
        except DeviceBusy as exc:
            raise self._busy_or_not_ready(exc) from exc
        with lease:
            return run()

    def _attack(self, job: str, run):
        """Armed+lease path: master-safety first, then the device lease."""
        # 1) Master-safety first; never touch the adapter when disarmed.
        try:
            self._manager.require_armed()
        except NotArmed as exc:
            raise MarauderRefused("not_armed", str(exc)) from exc
        # 2) Grab the MARAUDER lease (refuses a held or non-READY device).
        try:
            lease = self._manager.acquire(_KIND, job)
        except DeviceBusy as exc:
            raise self._busy_or_not_ready(exc) from exc
        # 3) Run under the lease; release on EVERY exit.
        with lease:
            return run()

    def _busy_or_not_ready(self, exc: DeviceBusy) -> MarauderRefused:
        """Split one DeviceBusy (Ruling P2-1) into busy vs not_ready by state."""
        state = self._manager.status(_KIND).state
        reason = "busy" if state is DeviceState.BUSY else "not_ready"
        return MarauderRefused(reason, str(exc))

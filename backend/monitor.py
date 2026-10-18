"""Live monitor aggregator: one ambient passive sweep per tick.

The LiveMonitor polls each READY device for passive data and emits MonitorEvents
for the dashboard's live monitor. It honors the device-arbitration rule: a device
a foreground job currently holds (BUSY) is NOT polled -- its monitor lane is
paused and a ``kind="paused"`` event is emitted instead. That is what makes the
live monitor safe to run alongside an active attack.

Ruling PF-3: adapters re-raise TransportGone; the LiveMonitor catches it here,
calls ``manager.on_disconnect(kind)``, and the sweep continues for the rest. A
mid-sweep unplug therefore degrades gracefully instead of aborting the sweep.
"""

from __future__ import annotations

import time
from collections import deque

from backend.devices.manager import DeviceManager
from backend.devices.transport import TransportGone
from backend.models import ApSighting, DeviceKind, DeviceState, MonitorEvent

RF_WINDOW_SECONDS = 60.0  # trailing window for summary()'s rf_hits_60s


class LiveMonitor:
    """Aggregates one passive sweep across all registered devices per tick()."""

    def __init__(self, manager: DeviceManager, esp, flipper) -> None:
        self._manager = manager
        self._esp = esp
        self._flipper = flipper
        self._last_sweep_aps: list[ApSighting] = []
        self._rf_hits: deque[float] = deque()  # ap-sighting timestamps, pruned to 60s

    async def tick(self) -> list[MonitorEvent]:
        """Run one ambient sweep and return the events it produced."""
        now = time.time()
        events: list[MonitorEvent] = []
        sweep_aps: list[ApSighting] = []

        for status in self._manager.all_status():
            kind = status.kind
            if status.state is DeviceState.BUSY:
                # A foreground job holds this device: its lane is paused.
                events.append(
                    MonitorEvent(
                        source=kind,
                        kind="paused",
                        label="paused",
                        detail="held by an active job",
                        ts=now,
                    )
                )
                continue
            if status.state is not DeviceState.READY:
                # DISCONNECTED / UNAVAILABLE: nothing to poll (kept minimal).
                continue
            try:
                events.extend(self._poll(kind, status.firmware, now, sweep_aps))
            except TransportGone:
                # PF-3: the device vanished mid-sweep -- drop it out and go on.
                self._manager.on_disconnect(kind)

        self._last_sweep_aps = sweep_aps
        for ap in sweep_aps:
            self._rf_hits.append(now)
        self._prune_rf_hits(now)
        return events

    def summary(self) -> dict:
        """Counts for the passive-scan box, derived from the latest sweep."""
        self._prune_rf_hits(time.time())
        return {
            "aps": len(self._last_sweep_aps),
            "clients": sum(ap.clients for ap in self._last_sweep_aps),
            "rf_hits_60s": len(self._rf_hits),
        }

    def _poll(
        self, kind: DeviceKind, firmware: str | None, now: float, sweep_aps: list[ApSighting]
    ) -> list[MonitorEvent]:
        """Poll one READY device's passive source and return its events."""
        if kind is DeviceKind.ESP:
            events: list[MonitorEvent] = []
            for ap in self._esp.scan():
                sweep_aps.append(ap)
                events.append(
                    MonitorEvent(
                        source=kind,
                        kind="ap",
                        label=ap.ssid or "<hidden>",
                        detail=f"ch{ap.channel} {ap.rssi}dBm {ap.enc}".strip(),
                        ts=now,
                    )
                )
            return events
        if kind is DeviceKind.FLIPPER:
            fw = self._flipper.probe()
            return [
                MonitorEvent(
                    source=kind,
                    kind="link",
                    label="connected" if fw else "no response",
                    detail=fw or "",
                    ts=now,
                )
            ]
        # No adapter (e.g. PICO): report connection state only.
        return [
            MonitorEvent(
                source=kind,
                kind="link",
                label="connected",
                detail=firmware or "",
                ts=now,
            )
        ]

    def _prune_rf_hits(self, now: float) -> None:
        cutoff = now - RF_WINDOW_SECONDS
        while self._rf_hits and self._rf_hits[0] < cutoff:
            self._rf_hits.popleft()

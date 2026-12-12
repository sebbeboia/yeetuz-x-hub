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

import asyncio
import time
from collections import deque

from backend.devices.manager import DeviceBusy, DeviceManager
from backend.devices.transport import TransportGone
from backend.models import ApSighting, DeviceKind, DeviceState, MonitorEvent

RF_WINDOW_SECONDS = 60.0  # trailing window for summary()'s rf_hits_60s


class LiveMonitor:
    """Aggregates one passive sweep across all registered devices per tick()."""

    def __init__(self, manager: DeviceManager, esp, flipper, marauder=None) -> None:
        self._manager = manager
        self._esp = esp
        self._flipper = flipper
        self._marauder = marauder
        self._last_sweep_aps: list[ApSighting] = []
        self._rf_hits: deque[float] = deque()  # ap-sighting timestamps, pruned to 60s

    async def tick(self) -> list[MonitorEvent]:
        """Run one ambient sweep and return the events it produced."""
        now = time.time()
        events: list[MonitorEvent] = []
        sweep_aps: list[ApSighting] = []

        # Recovery pass: before polling, try to re-open any DISCONNECTED device
        # so a satellite plugged in (or replugged) returns to READY within a
        # sweep or two. A failed reopen just leaves it DISCONNECTED -- the
        # blocking open runs off the loop and never raises out of the sweep.
        for status in self._manager.all_status():
            if status.state is DeviceState.DISCONNECTED:
                try:
                    await asyncio.to_thread(self._manager.reconnect, status.kind)
                except Exception:  # noqa: BLE001 - reconnect is best-effort
                    pass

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
            if status.state not in (DeviceState.READY, DeviceState.UNAVAILABLE):
                # DISCONNECTED: nothing to poll (recovery handled above).
                continue
            # Hold the device lease for the whole poll. The serial port is shared
            # with operator/API jobs; without the lease their commands and the
            # sweep's reads interleave on the same line. If a job already holds
            # it, skip this device for this sweep (the API gets its turn).
            try:
                lease = self._manager.acquire(kind, "monitor", allow_unavailable=True)
            except DeviceBusy:
                continue
            with lease:
                try:
                    events.extend(await self._poll(kind, status.state, status.firmware, now, sweep_aps))
                except TransportGone:
                    # PF-3: the device vanished mid-sweep -- drop it out and go on.
                    self._manager.on_disconnect(kind)
                except Exception as exc:  # noqa: BLE001 - one device's fault must not blank the console
                    # A parse/logic fault is NOT a disconnect: isolate this device for
                    # this sweep (grey out its category) and keep sweeping the rest.
                    events.append(
                        MonitorEvent(
                            source=kind,
                            kind="error",
                            label="error",
                            detail=str(exc),
                            ts=now,
                        )
                    )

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

    async def _poll(
        self,
        kind: DeviceKind,
        prev_state: DeviceState,
        firmware: str | None,
        now: float,
        sweep_aps: list[ApSighting],
    ) -> list[MonitorEvent]:
        """Probe one device for liveness, then poll its passive source.

        Each adapter call does blocking serial I/O (up to ~MAX_READ_SECONDS), so
        it runs off the event loop via asyncio.to_thread; polls stay sequential
        (awaited in turn) so a device is never accessed concurrently. A
        TransportGone raised in the worker thread still propagates out of await.

        probe() is the liveness check: ``None`` (silent, NO TransportGone) means
        present-but-not-answering -> the device is marked UNAVAILABLE and not
        polled noisily; an answer restores READY. TransportGone still means the
        device vanished (handled by tick() -> on_disconnect).
        """
        adapter = self._adapter_for(kind)
        if adapter is None:
            # No adapter (e.g. PICO): no liveness probe possible -- report link.
            return [
                MonitorEvent(
                    source=kind,
                    kind="link",
                    label="connected",
                    detail=firmware or "",
                    ts=now,
                )
            ]

        alive = await asyncio.to_thread(adapter.probe)
        if not alive:
            # Present but silent: mark UNAVAILABLE (from READY) and stop here so
            # we don't hammer a non-answering device with a full scan each tick.
            self._manager.mark_unavailable(kind)
            return [
                MonitorEvent(
                    source=kind,
                    kind="link",
                    label="no response",
                    detail="",
                    ts=now,
                )
            ]
        # Answered: if it had gone silent, restore it to READY.
        self._manager.mark_available(kind)

        if kind in (DeviceKind.ESP, DeviceKind.MARAUDER):
            # Any scanning radio (ESP8266 or ESP32 Marauder) feeds the sweep.
            events: list[MonitorEvent] = []
            if prev_state is DeviceState.UNAVAILABLE:
                # Surface the recovery in the live feed (an empty scan is valid).
                events.append(
                    MonitorEvent(
                        source=kind, kind="link", label="connected", detail="", ts=now
                    )
                )
            for ap in await asyncio.to_thread(adapter.scan):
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
        # FLIPPER (and any other probe-only adapter): the probe answer is the link.
        return [
            MonitorEvent(
                source=kind,
                kind="link",
                label="connected",
                detail=alive if isinstance(alive, str) else (firmware or ""),
                ts=now,
            )
        ]

    def _adapter_for(self, kind: DeviceKind):
        """Return the adapter whose probe()/scan() drives this device kind, or None."""
        if kind is DeviceKind.ESP:
            return self._esp
        if kind is DeviceKind.MARAUDER:
            return self._marauder
        if kind is DeviceKind.FLIPPER:
            return self._flipper
        return None

    def _prune_rf_hits(self, now: float) -> None:
        cutoff = now - RF_WINDOW_SECONDS
        while self._rf_hits and self._rf_hits[0] < cutoff:
            self._rf_hits.popleft()

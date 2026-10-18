from backend.devices.manager import DeviceManager
from backend.devices.transport import FakeTransport, TransportGone
from backend.models import ApSighting, DeviceKind, DeviceState
from backend.monitor import LiveMonitor


def fake_ready_factory() -> FakeTransport:
    """A transport factory that always opens, so the device registers READY."""
    return FakeTransport([])


class StubEsp:
    """Minimal ESP adapter stand-in: scan() yields a fixed list of sightings."""

    def __init__(self, aps: list[ApSighting] | None = None) -> None:
        self._aps = aps or []
        self.scans = 0

    def scan(self) -> list[ApSighting]:
        self.scans += 1
        return self._aps


class StubFlipper:
    """Minimal Flipper adapter stand-in: probe() reports firmware."""

    def __init__(self, firmware: str | None = "momentum") -> None:
        self._firmware = firmware
        self.probes = 0

    def probe(self) -> str | None:
        self.probes += 1
        return self._firmware


class DyingEsp:
    """ESP stand-in whose scan() mimics a mid-sweep unplug."""

    def scan(self) -> list[ApSighting]:
        raise TransportGone("esp vanished")


class FaultyEsp:
    """ESP stand-in whose scan() raises a generic (non-TransportGone) fault."""

    def scan(self) -> list[ApSighting]:
        raise ValueError("garbled frame")


def _manager(*kinds: DeviceKind) -> DeviceManager:
    m = DeviceManager()
    for kind in kinds:
        m.register(kind, fake_ready_factory)
    return m


def _ap(ssid: str, clients: int = 0) -> ApSighting:
    return ApSighting(ssid=ssid, bssid="", channel=6, rssi=-50, enc="WPA2", clients=clients)


async def test_tick_skips_busy_device():
    # ESP acquired by a job -> its lane is paused, not scanned.
    m = _manager(DeviceKind.ESP, DeviceKind.FLIPPER)
    esp = StubEsp([_ap("ShouldNotAppear")])
    m.acquire(DeviceKind.ESP, "deauth").__enter__()
    events = await LiveMonitor(m, esp, StubFlipper()).tick()
    assert any(e.source is DeviceKind.ESP and e.kind == "paused" for e in events)
    assert not any(e.kind == "ap" for e in events)
    assert esp.scans == 0  # a paused lane is never polled


async def test_tick_emits_ap_events_when_ready():
    m = _manager(DeviceKind.ESP, DeviceKind.FLIPPER)
    esp_with_two_aps = StubEsp([_ap("Net-A"), _ap("Net-B")])
    events = await LiveMonitor(m, esp_with_two_aps, StubFlipper()).tick()
    assert sum(e.kind == "ap" for e in events) == 2


async def test_tick_disconnect_calls_on_disconnect_and_continues():
    # PF-3: a TransportGone mid-sweep degrades gracefully -- the device drops
    # out via on_disconnect and the sweep continues for the others.
    m = _manager(DeviceKind.ESP, DeviceKind.FLIPPER)
    flipper = StubFlipper()
    events = await LiveMonitor(m, DyingEsp(), flipper).tick()
    assert m.status(DeviceKind.ESP).state is DeviceState.DISCONNECTED
    assert flipper.probes == 1  # the sweep carried on to the Flipper
    assert any(e.source is DeviceKind.FLIPPER for e in events)
    assert not any(e.source is DeviceKind.ESP and e.kind == "ap" for e in events)


async def test_tick_isolates_generic_fault_without_disconnect():
    # Anti-goal: a device that fails greys out its category, it does not crash
    # the console. A non-TransportGone fault must be isolated to that device.
    m = _manager(DeviceKind.ESP, DeviceKind.FLIPPER)
    flipper = StubFlipper()
    events = await LiveMonitor(m, FaultyEsp(), flipper).tick()
    # Faulty device: an error event, and it is NOT disconnected (not a disconnect).
    assert any(e.source is DeviceKind.ESP and e.kind == "error" for e in events)
    assert m.status(DeviceKind.ESP).state is DeviceState.READY
    # The other device was still polled normally; tick() did not raise.
    assert flipper.probes == 1
    assert any(e.source is DeviceKind.FLIPPER for e in events)


async def test_disconnected_device_is_not_polled():
    m = DeviceManager()
    # register() with a factory that raises -> device stays DISCONNECTED.
    def dead_factory() -> FakeTransport:
        raise TransportGone("no device")

    m.register(DeviceKind.ESP, dead_factory)
    esp = StubEsp([_ap("X")])
    events = await LiveMonitor(m, esp, StubFlipper()).tick()
    assert esp.scans == 0
    assert not any(e.kind == "ap" for e in events)


async def test_summary_counts_from_latest_sweep():
    m = _manager(DeviceKind.ESP)
    esp = StubEsp([_ap("A", clients=3), _ap("B", clients=2)])
    monitor = LiveMonitor(m, esp, StubFlipper())
    await monitor.tick()
    summary = monitor.summary()
    assert summary == {"aps": 2, "clients": 5, "rf_hits_60s": 2}


async def test_summary_before_any_tick_is_zeroed():
    m = _manager(DeviceKind.ESP)
    assert LiveMonitor(m, StubEsp(), StubFlipper()).summary() == {
        "aps": 0,
        "clients": 0,
        "rf_hits_60s": 0,
    }

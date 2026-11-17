from backend.devices.esp import EspAdapter
from backend.devices.manager import DeviceManager
from backend.devices.transport import FakeTransport, TransportGone
from backend.models import ApSighting, DeviceKind, DeviceState
from backend.monitor import LiveMonitor


def fake_ready_factory() -> FakeTransport:
    """A transport factory that always opens, so the device registers READY."""
    return FakeTransport([])


class StubEsp:
    """Minimal ESP adapter stand-in: probe() reports liveness, scan() sightings."""

    def __init__(
        self, aps: list[ApSighting] | None = None, firmware: str | None = "esp8266-pentool"
    ) -> None:
        self._aps = aps or []
        self._firmware = firmware
        self.scans = 0
        self.probes = 0

    def probe(self) -> str | None:
        self.probes += 1
        return self._firmware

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
    """ESP stand-in whose probe() mimics a mid-sweep unplug."""

    def probe(self) -> str | None:
        raise TransportGone("esp vanished")

    def scan(self) -> list[ApSighting]:
        raise TransportGone("esp vanished")


class FaultyEsp:
    """ESP stand-in that is alive (probe ok) but whose scan() raises a generic fault."""

    def probe(self) -> str | None:
        return "esp8266-pentool"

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


# --- FIX 2: present-but-silent -> UNAVAILABLE (via probe liveness) ----------


class SilentableEsp:
    """ESP stand-in whose probe() answer is toggled to simulate going silent."""

    def __init__(self, answer: str | None = None) -> None:
        self.answer = answer  # None => silent (no response, no TransportGone)
        self.scans = 0

    def probe(self) -> str | None:
        return self.answer

    def scan(self) -> list[ApSighting]:
        self.scans += 1
        return []


async def test_ready_device_goes_unavailable_on_silent_probe():
    # A probe() that returns None (silent, not TransportGone) means present but
    # not answering: the device becomes UNAVAILABLE and is NOT scanned noisily.
    m = _manager(DeviceKind.ESP)
    esp = SilentableEsp(answer=None)
    events = await LiveMonitor(m, esp, StubFlipper()).tick()
    assert m.status(DeviceKind.ESP).state is DeviceState.UNAVAILABLE
    assert any(
        e.source is DeviceKind.ESP and e.kind == "link" and e.label == "no response"
        for e in events
    )
    assert esp.scans == 0  # silent device is not polled for a full scan


async def test_unavailable_device_recovers_to_ready_when_probe_answers():
    m = _manager(DeviceKind.ESP)
    esp = SilentableEsp(answer=None)
    monitor = LiveMonitor(m, esp, StubFlipper())
    await monitor.tick()
    assert m.status(DeviceKind.ESP).state is DeviceState.UNAVAILABLE
    # Device answers again on the next sweep -> back to READY, recovery surfaced.
    esp.answer = "esp8266-pentool"
    events = await monitor.tick()
    assert m.status(DeviceKind.ESP).state is DeviceState.READY
    assert any(
        e.source is DeviceKind.ESP and e.kind == "link" and e.label == "connected"
        for e in events
    )


async def test_empty_scan_does_not_mark_unavailable():
    # An empty scan (no APs) with a live probe is valid -> device stays READY.
    m = _manager(DeviceKind.ESP)
    esp = StubEsp(aps=[])  # probe answers, scan returns []
    await LiveMonitor(m, esp, StubFlipper()).tick()
    assert m.status(DeviceKind.ESP).state is DeviceState.READY


# --- FIX 1: automatic reconnect / re-probe ----------------------------------


async def test_dead_at_boot_device_reconnects_on_tick():
    # A satellite absent at boot registers DISCONNECTED and stays so until it is
    # attached; a later tick then reopens it in place to READY.
    m = DeviceManager()
    t = FakeTransport([("ping", ["PONG"]), ("scan", ["OK"])], dead=True)
    m.register(DeviceKind.ESP, lambda: t)
    assert m.status(DeviceKind.ESP).state is DeviceState.DISCONNECTED
    monitor = LiveMonitor(m, EspAdapter(t), StubFlipper())

    await monitor.tick()  # still absent -> cannot reconnect
    assert m.status(DeviceKind.ESP).state is DeviceState.DISCONNECTED

    t.make_available()  # device plugged in
    await monitor.tick()
    assert m.status(DeviceKind.ESP).state is DeviceState.READY


# --- Task 5: the Marauder lane ----------------------------------------------


class StubMarauder:
    """Marauder adapter stand-in: probe() truthy, scan() returns sightings."""

    def __init__(self, aps: list[ApSighting] | None = None) -> None:
        self._aps = aps or []
        self.scans = 0
        self.probes = 0

    def probe(self) -> str | None:
        self.probes += 1
        return "esp32-marauder"

    def scan(self) -> list[ApSighting]:
        self.scans += 1
        return self._aps


async def test_marauder_ready_emits_ap_events_tagged_marauder():
    m = _manager(DeviceKind.MARAUDER)
    marauder = StubMarauder([_ap("Nabo5G"), _ap("TestNet-A")])
    monitor = LiveMonitor(m, StubEsp(), StubFlipper(), marauder=marauder)
    events = await monitor.tick()
    ap_events = [e for e in events if e.kind == "ap"]
    assert len(ap_events) == 2
    assert all(e.source is DeviceKind.MARAUDER for e in ap_events)
    assert monitor.summary()["aps"] == 2
    assert marauder.scans == 1


async def test_busy_marauder_is_paused_not_polled():
    m = _manager(DeviceKind.MARAUDER)
    marauder = StubMarauder([_ap("ShouldNotAppear")])
    m.acquire(DeviceKind.MARAUDER, "deauth").__enter__()
    events = await LiveMonitor(m, StubEsp(), StubFlipper(), marauder=marauder).tick()
    assert any(e.source is DeviceKind.MARAUDER and e.kind == "paused" for e in events)
    assert not any(e.kind == "ap" for e in events)
    assert marauder.scans == 0


async def test_both_radios_feed_the_sweep():
    m = _manager(DeviceKind.ESP, DeviceKind.MARAUDER)
    esp = StubEsp([_ap("EspNet")])
    marauder = StubMarauder([_ap("MarNet-A"), _ap("MarNet-B")])
    monitor = LiveMonitor(m, esp, StubFlipper(), marauder=marauder)
    events = await monitor.tick()
    srcs = {e.source for e in events if e.kind == "ap"}
    assert srcs == {DeviceKind.ESP, DeviceKind.MARAUDER}
    assert monitor.summary()["aps"] == 3  # 1 ESP + 2 Marauder


async def test_monitor_without_marauder_still_ticks():
    # marauder=None keeps Plan-1/2 behavior (a MARAUDER lane simply never exists).
    m = _manager(DeviceKind.ESP)
    events = await LiveMonitor(m, StubEsp([_ap("X")]), StubFlipper()).tick()
    assert any(e.kind == "ap" for e in events)


async def test_ready_device_gone_then_reconnects():
    # READY -> TransportGone mid-sweep -> DISCONNECTED; after replug a later tick
    # reopens the SAME transport the adapter holds and returns it to READY.
    m = DeviceManager()
    t = FakeTransport([("ping", ["PONG"]), ("scan", ["OK"])])
    m.register(DeviceKind.ESP, lambda: t)
    assert m.status(DeviceKind.ESP).state is DeviceState.READY
    monitor = LiveMonitor(m, EspAdapter(t), StubFlipper())

    await monitor.tick()
    assert m.status(DeviceKind.ESP).state is DeviceState.READY

    t.die()  # unplugged mid-session
    await monitor.tick()
    assert m.status(DeviceKind.ESP).state is DeviceState.DISCONNECTED

    t.make_available()  # replugged
    await monitor.tick()
    assert m.status(DeviceKind.ESP).state is DeviceState.READY

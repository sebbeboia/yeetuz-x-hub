"""Task 3: MarauderService — armed-gating + device lease around the adapter.

Mirrors tests/test_wifi.py. Fake DeviceManager + fake MarauderAdapter (no real
serial). Three gating tiers:
  * Recon (scan/select): no armed, no lease.
  * Hold (wardrive/packet_monitor/clientless capture_pmkid): lease but NOT armed
    — device-occupying recon that transmits nothing.
  * Attack (deauth/beacon/probe_flood/rickroll/evil_portal/capture_handshake):
    require_armed THEN acquire the MARAUDER lease.
  * stop(): ungated safety release, takes no lease.
"""

import pytest

from backend.devices.manager import DeviceBusy, NotArmed
from backend.marauder import MarauderRefused, MarauderService
from backend.models import ApSighting, DeviceKind, DeviceState, DeviceStatus


class FakeLease:
    def __init__(self, manager: "FakeManager") -> None:
        self._manager = manager

    def __enter__(self) -> "FakeLease":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self._manager.released += 1
        self._manager.locked = False
        self._manager.state = DeviceState.READY


class FakeManager:
    def __init__(self, armed=True, state=DeviceState.READY, locked=False) -> None:
        self._armed = armed
        self.state = state
        self.locked = locked
        self.acquired: list[tuple] = []
        self.released = 0
        self.armed_checks = 0

    def require_armed(self) -> None:
        self.armed_checks += 1
        if not self._armed:
            raise NotArmed("master-safety is disarmed")

    def acquire(self, kind: DeviceKind, job: str) -> FakeLease:
        if self.locked:
            raise DeviceBusy(f"{kind.name} is already in use")
        if self.state is not DeviceState.READY:
            raise DeviceBusy(f"{kind.name} is not ready (state {self.state.name})")
        self.locked = True
        self.state = DeviceState.BUSY
        self.acquired.append((kind, job))
        return FakeLease(self)

    def status(self, kind: DeviceKind) -> DeviceStatus:
        return DeviceStatus(kind=kind, port=None, state=self.state, firmware=None)


class FakeAdapter:
    def __init__(self) -> None:
        self.calls: list = []

    def scan(self) -> list[ApSighting]:
        self.calls.append("scan")
        return [ApSighting(ssid="Nabo", bssid="", channel=1, rssi=-40, enc="", clients=0)]

    def select(self, indices) -> None:
        self.calls.append(("select", list(indices)))

    def deauth(self) -> str:
        self.calls.append("deauth")
        return "attack -t deauth"

    def beacon(self, mode="r") -> str:
        self.calls.append(("beacon", mode))
        return f"attack -t beacon -{mode}"

    def probe_flood(self) -> str:
        self.calls.append("probe_flood")
        return "attack -t probe"

    def rickroll(self) -> str:
        self.calls.append("rickroll")
        return "attack -t rickroll"

    def evil_portal(self, html="") -> str:
        self.calls.append(("evil_portal", html))
        return "evilportal -c start"

    def wardrive(self) -> str:
        self.calls.append("wardrive")
        return "wardrive"

    def packet_monitor(self) -> str:
        self.calls.append("packet_monitor")
        return "packetcount"

    def capture_pmkid(self, channel=None, deauth=False, targeted=False) -> str:
        self.calls.append(("capture_pmkid", channel, deauth, targeted))
        return "sniffpmkid"

    def stop(self) -> str:
        self.calls.append("stop")
        return "stopscan -f"


def make(armed=True, state=DeviceState.READY, locked=False):
    mgr = FakeManager(armed=armed, state=state, locked=locked)
    adapter = FakeAdapter()
    return MarauderService(mgr, adapter), mgr, adapter


# --- Recon: no armed, no lease ------------------------------------------------

def test_scan_works_disarmed_and_takes_no_lease():
    svc, mgr, a = make(armed=False)
    aps = svc.scan()
    assert aps and aps[0].ssid == "Nabo"
    assert a.calls == ["scan"]
    assert mgr.acquired == []


def test_select_works_disarmed_and_takes_no_lease():
    svc, mgr, a = make(armed=False)
    svc.select([0, 2])
    assert a.calls == [("select", [0, 2])]
    assert mgr.acquired == []


# --- Attack: require_armed first ----------------------------------------------

def test_deauth_refused_disarmed_and_adapter_untouched():
    svc, mgr, a = make(armed=False)
    with pytest.raises(MarauderRefused) as ei:
        svc.deauth()
    assert ei.value.reason == "not_armed"
    assert a.calls == []
    assert mgr.acquired == []


def test_capture_handshake_refused_disarmed_and_adapter_untouched():
    svc, mgr, a = make(armed=False)
    with pytest.raises(MarauderRefused) as ei:
        svc.capture_handshake(channel=6)
    assert ei.value.reason == "not_armed"
    assert a.calls == []  # NEVER commanded to deauth while disarmed (Review Focus)


def test_every_attack_refused_when_disarmed():
    for name, call in [
        ("deauth", lambda s: s.deauth()),
        ("beacon", lambda s: s.beacon()),
        ("probe_flood", lambda s: s.probe_flood()),
        ("rickroll", lambda s: s.rickroll()),
        ("evil_portal", lambda s: s.evil_portal()),
        ("capture_handshake", lambda s: s.capture_handshake()),
    ]:
        svc, mgr, a = make(armed=False)
        with pytest.raises(MarauderRefused) as ei:
            call(svc)
        assert ei.value.reason == "not_armed", name
        assert a.calls == [], name


def test_deauth_armed_acquires_runs_releases():
    svc, mgr, a = make(armed=True)
    assert svc.deauth() == "attack -t deauth"
    assert mgr.acquired == [(DeviceKind.MARAUDER, "deauth")]
    assert a.calls == ["deauth"]
    assert mgr.released == 1
    assert mgr.state is DeviceState.READY


def test_capture_handshake_armed_forces_deauth_pmkid():
    svc, mgr, a = make(armed=True)
    svc.capture_handshake(channel=6, targeted=True)
    assert mgr.acquired == [(DeviceKind.MARAUDER, "capture_handshake")]
    # handshake capture is PMKID WITH deauth=True (it transmits).
    assert a.calls == [("capture_pmkid", 6, True, True)]
    assert mgr.released == 1


def test_beacon_passes_mode_through():
    svc, mgr, a = make(armed=True)
    svc.beacon("l")
    assert a.calls == [("beacon", "l")]
    assert mgr.released == 1


# --- Hold: lease WITHOUT armed (device-occupying recon, no TX) ----------------

def test_capture_pmkid_clientless_runs_disarmed_but_takes_lease():
    svc, mgr, a = make(armed=False)
    svc.capture_pmkid(channel=11)
    # require_armed is NOT consulted for clientless PMKID (Ruling 3)...
    assert mgr.armed_checks == 0
    # ...but it DOES occupy the device (lease acquired + released) and never deauths.
    assert mgr.acquired == [(DeviceKind.MARAUDER, "capture_pmkid")]
    assert a.calls == [("capture_pmkid", 11, False, False)]
    assert mgr.released == 1


def test_wardrive_and_packet_monitor_hold_lease_without_armed():
    for name, call, label in [
        ("wardrive", lambda s: s.wardrive(), "wardrive"),
        ("packet_monitor", lambda s: s.packet_monitor(), "packet_monitor"),
    ]:
        svc, mgr, a = make(armed=False)
        call(svc)
        assert mgr.armed_checks == 0, name
        assert mgr.acquired == [(DeviceKind.MARAUDER, name)], name
        assert a.calls == [label], name
        assert mgr.released == 1, name


# --- stop(): ungated safety release -------------------------------------------

def test_stop_works_disarmed_and_takes_no_lease():
    svc, mgr, a = make(armed=False)
    assert svc.stop() == "stopscan -f"
    assert a.calls == ["stop"]
    assert mgr.acquired == []


def test_stop_does_not_acquire_even_when_device_busy():
    svc, mgr, a = make(armed=True, state=DeviceState.BUSY, locked=True)
    assert svc.stop() == "stopscan -f"
    assert a.calls == ["stop"]
    assert mgr.acquired == []


# --- acquire refusals: busy vs not_ready --------------------------------------

def test_non_ready_device_is_not_ready_and_adapter_untouched():
    svc, mgr, a = make(armed=True, state=DeviceState.DISCONNECTED)
    with pytest.raises(MarauderRefused) as ei:
        svc.deauth()
    assert ei.value.reason == "not_ready"
    assert a.calls == []
    assert mgr.released == 0


def test_held_device_is_busy_and_adapter_untouched():
    svc, mgr, a = make(armed=True, state=DeviceState.BUSY, locked=True)
    with pytest.raises(MarauderRefused) as ei:
        svc.probe_flood()
    assert ei.value.reason == "busy"
    assert a.calls == []
    assert mgr.released == 0


def test_hold_path_also_splits_busy_vs_not_ready():
    # A clientless PMKID on a non-READY device refuses not_ready (no deauth).
    svc, mgr, a = make(armed=False, state=DeviceState.DISCONNECTED)
    with pytest.raises(MarauderRefused) as ei:
        svc.capture_pmkid()
    assert ei.value.reason == "not_ready"
    assert a.calls == []

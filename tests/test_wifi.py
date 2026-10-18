"""Tests for WifiService: armed-gating + device-lease around the ESP adapter.

Uses a FAKE DeviceManager and a FAKE EspAdapter (no real serial). The fakes
mirror the Plan-1 manager contract that binds this task:
  - require_armed() raises NotArmed when disarmed.
  - acquire() raises DeviceBusy for BOTH an already-held lock AND a non-READY
    device (Controller Ruling P2-1); on success it flips state to BUSY and
    returns a Lease context manager that restores READY on exit.
"""

import pytest

from backend.devices.esp import EspBusy, EspError, EspNoSelection
from backend.devices.manager import DeviceBusy, NotArmed
from backend.models import ApSighting, DeviceKind, DeviceState, DeviceStatus
from backend.wifi import WifiRefused, WifiService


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
    """Mimics the parts of DeviceManager that WifiService consumes."""

    def __init__(
        self,
        armed: bool = True,
        state: DeviceState = DeviceState.READY,
        locked: bool = False,
    ) -> None:
        self._armed = armed
        self.state = state
        self.locked = locked
        self.acquired: list[tuple] = []
        self.released = 0

    def require_armed(self) -> None:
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
    """Records every call; can be primed to raise on a given method."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.raise_on: dict[str, Exception] = {}

    def _run(self, name: str):
        self.calls.append(name)
        if name in self.raise_on:
            raise self.raise_on[name]
        return f"{name}-ok"

    def scan(self) -> list[ApSighting]:
        self.calls.append("scan")
        return [ApSighting(ssid="Home", bssid="", channel=1, rssi=-40, enc="", clients=0)]

    def select(self, indices):
        self.calls.append(f"select:{list(indices)}")

    def clear_select(self):
        self.calls.append("clear_select")

    def status(self) -> dict:
        self.calls.append("status")
        return {"mode": "idle"}

    def loot(self) -> list[str]:
        self.calls.append("loot")
        return ["ssid:pass"]

    def clear_loot(self):
        self.calls.append("clear_loot")

    def deauth(self):
        return self._run("deauth")

    def beacon(self):
        return self._run("beacon")

    def beacon_pnl(self):
        return self._run("beacon_pnl")

    def evil_twin(self):
        return self._run("evil_twin")

    def sniff(self, secs):
        self.calls.append(f"sniff:{secs}")
        if "sniff" in self.raise_on:
            raise self.raise_on["sniff"]
        return "sniff-ok"

    def stop(self):
        return self._run("stop")


def make(armed=True, state=DeviceState.READY, locked=False):
    mgr = FakeManager(armed=armed, state=state, locked=locked)
    esp = FakeAdapter()
    return WifiService(mgr, esp), mgr, esp


# --- Recon: no armed, no lease -------------------------------------------------

def test_scan_works_while_disarmed_and_takes_no_lease():
    svc, mgr, esp = make(armed=False)
    aps = svc.scan()
    assert aps and aps[0].ssid == "Home"
    assert esp.calls == ["scan"]
    assert mgr.acquired == []  # recon never grabs the lease


def test_select_works_while_disarmed():
    svc, mgr, esp = make(armed=False)
    svc.select([0, 2])
    assert esp.calls == ["select:[0, 2]"]
    assert mgr.acquired == []


def test_status_works_while_disarmed():
    svc, mgr, esp = make(armed=False)
    assert svc.status() == {"mode": "idle"}
    assert mgr.acquired == []


def test_loot_works_while_disarmed_and_never_clears():
    svc, mgr, esp = make(armed=False)
    assert svc.loot() == ["ssid:pass"]
    assert esp.calls == ["loot"]
    assert "clear_loot" not in esp.calls  # loot() must NEVER clear loot


def test_clear_loot_is_distinct_explicit_call():
    svc, mgr, esp = make(armed=False)
    svc.clear_loot()
    assert esp.calls == ["clear_loot"]


# --- Attack: require_armed first ----------------------------------------------

def test_deauth_refused_when_disarmed_and_adapter_untouched():
    svc, mgr, esp = make(armed=False)
    with pytest.raises(WifiRefused) as ei:
        svc.deauth()
    assert ei.value.reason == "not_armed"
    assert esp.calls == []  # adapter must NOT be called when disarmed
    assert mgr.acquired == []


def test_every_attack_refused_when_disarmed():
    for name, call in [
        ("deauth", lambda s: s.deauth()),
        ("beacon", lambda s: s.beacon()),
        ("evil_twin", lambda s: s.evil_twin()),
        ("beacon_pnl", lambda s: s.beacon_pnl()),
        ("sniff", lambda s: s.sniff(10)),
    ]:
        svc, mgr, esp = make(armed=False)
        with pytest.raises(WifiRefused) as ei:
            call(svc)
        assert ei.value.reason == "not_armed", name
        assert esp.calls == [], name


# --- Attack: armed path acquires, runs, releases ------------------------------

def test_deauth_armed_acquires_runs_releases():
    svc, mgr, esp = make(armed=True)
    assert svc.deauth() == "deauth-ok"
    assert mgr.acquired == [(DeviceKind.ESP, "deauth")]
    assert esp.calls == ["deauth"]
    assert mgr.released == 1  # lease released on success
    assert mgr.state is DeviceState.READY  # back to READY


def test_sniff_passes_secs_through():
    svc, mgr, esp = make(armed=True)
    assert svc.sniff(42) == "sniff-ok"
    assert esp.calls == ["sniff:42"]
    assert mgr.released == 1


def test_lease_released_even_when_adapter_raises_generic_esperror():
    svc, mgr, esp = make(armed=True)
    esp.raise_on["deauth"] = EspError("device rejected")
    with pytest.raises(EspError):
        svc.deauth()
    assert mgr.released == 1  # no leaked lease
    assert mgr.state is DeviceState.READY


# --- Attack: adapter error mapping --------------------------------------------

def test_evil_twin_surfaces_no_selection_and_releases():
    svc, mgr, esp = make(armed=True)
    esp.raise_on["evil_twin"] = EspNoSelection("no target selected")
    with pytest.raises(WifiRefused) as ei:
        svc.evil_twin()
    assert ei.value.reason == "no_selection"
    assert mgr.released == 1  # lease still released


def test_esp_busy_mapped_to_busy_and_releases():
    svc, mgr, esp = make(armed=True)
    esp.raise_on["beacon"] = EspBusy("mid-capture")
    with pytest.raises(WifiRefused) as ei:
        svc.beacon()
    assert ei.value.reason == "busy"
    assert mgr.released == 1


# --- Attack: acquire refusals (Controller Ruling P2-1) ------------------------

def test_non_ready_device_is_not_ready_and_adapter_untouched():
    svc, mgr, esp = make(armed=True, state=DeviceState.DISCONNECTED)
    with pytest.raises(WifiRefused) as ei:
        svc.deauth()
    assert ei.value.reason == "not_ready"
    assert esp.calls == []  # never touched the adapter
    assert mgr.released == 0  # no lease ever granted


def test_held_device_is_busy_and_adapter_untouched():
    svc, mgr, esp = make(armed=True, state=DeviceState.BUSY, locked=True)
    with pytest.raises(WifiRefused) as ei:
        svc.beacon()
    assert ei.value.reason == "busy"
    assert esp.calls == []
    assert mgr.released == 0


# --- stop(): safety release, no armed required --------------------------------

def test_stop_works_while_disarmed():
    svc, mgr, esp = make(armed=False)
    assert svc.stop() == "stop-ok"
    assert esp.calls == ["stop"]


def test_stop_does_not_require_or_hold_the_lease():
    # stop must end an in-flight action even while the ESP lock is held BUSY.
    svc, mgr, esp = make(armed=True, state=DeviceState.BUSY, locked=True)
    assert svc.stop() == "stop-ok"
    assert esp.calls == ["stop"]
    assert mgr.acquired == []  # stop never calls acquire

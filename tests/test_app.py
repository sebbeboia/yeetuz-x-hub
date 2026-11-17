"""Task 8: FastAPI surface — REST status, armed toggle, live WebSocket.

Uses the sync FastAPI/Starlette TestClient (built on httpx) with injected fakes
so no real hardware or network is touched. The TestClient is entered as a
context manager so the app's lifespan (the background monitor-tick task) runs.
A tiny tick_interval keeps the WebSocket test fast and hang-free.

The client uses base_url ``http://localhost`` so its Host header matches the
TrustedHostMiddleware allowlist (default {127.0.0.1, localhost}).
"""

import asyncio
from pathlib import Path

import pytest
from fastapi import WebSocketDisconnect
from fastapi.testclient import TestClient

from backend.app import _enqueue, create_app
from backend.devices.manager import DeviceManager
from backend.devices.transport import FakeTransport
from backend.models import DeviceKind, MonitorEvent, PowerStatus

ALLOWED_ORIGIN = "http://localhost:8080"
BAD_ORIGIN = "http://evil.example"

# The TestClient hardwires Host "testserver" on WebSocket upgrades regardless of
# base_url, so WS tests set Host explicitly to satisfy TrustedHostMiddleware.
WS_HOST = {"host": "localhost"}


def _ready_factory() -> FakeTransport:
    """A transport factory that always opens, so the device registers READY."""
    return FakeTransport([])


def _make_manager() -> DeviceManager:
    manager = DeviceManager()
    manager.register(DeviceKind.ESP, _ready_factory)
    return manager


def _event() -> MonitorEvent:
    return MonitorEvent(
        source=DeviceKind.ESP, kind="ap", label="Net-A", detail="ch6", ts=1.0
    )


class FakeMonitor:
    """Monitor stand-in: tick() yields one event batch; summary() a fixed dict."""

    def __init__(self) -> None:
        self.ticks = 0

    async def tick(self) -> list[MonitorEvent]:
        self.ticks += 1
        return [_event()]

    def summary(self) -> dict:
        return {"aps": 1, "clients": 0, "rf_hits_60s": 1}


class FlakyMonitor:
    """tick() raises on its first call, then succeeds — proves the loop survives."""

    def __init__(self) -> None:
        self.ticks = 0

    async def tick(self) -> list[MonitorEvent]:
        self.ticks += 1
        if self.ticks == 1:
            raise RuntimeError("transient tick fault")
        return [_event()]

    def summary(self) -> dict:
        return {"aps": 0, "clients": 0, "rf_hits_60s": 0}


_CLEAN_POWER = PowerStatus(source="WALL", throttled=False, undervolt=False, flags=0)


def _make_app(monitor=None):
    return create_app(
        _make_manager(),
        monitor or FakeMonitor(),
        lambda: _CLEAN_POWER,
        tick_interval=0.01,
    )


def _client(app=None) -> TestClient:
    return TestClient(app or _make_app(), base_url="http://localhost")


def test_status_endpoint_shape():
    with _client() as client:
        body = client.get("/api/status").json()
    assert "devices" in body and "power" in body and "summary" in body


def test_arm_disarm_toggles():
    with _client() as client:
        assert client.post("/api/arm").json() == {"armed": True}
        assert client.post("/api/disarm").json() == {"armed": False}


def test_ws_sends_snapshot_then_events():
    with _client() as client:
        with client.websocket_connect("/ws", headers=WS_HOST) as ws:
            snap = ws.receive_json()
            assert snap["type"] == "snapshot"
            evt = ws.receive_json()
            assert evt["type"] == "events"


# --- Fix round 1 -----------------------------------------------------------


def test_monitor_loop_survives_raising_tick():
    # A tick() that raises once must not stop the live monitor, and the raised
    # exception must not surface at startup/shutdown.
    monitor = FlakyMonitor()
    with _client(_make_app(monitor)) as client:
        with client.websocket_connect("/ws", headers=WS_HOST) as ws:
            assert ws.receive_json()["type"] == "snapshot"
            # The first tick raised; later ticks still broadcast events.
            assert ws.receive_json()["type"] == "events"
    assert monitor.ticks >= 2  # the loop kept going past the raising tick


def test_arm_disarm_reject_cross_site_origin():
    with _client() as client:
        assert client.post("/api/arm", headers={"origin": BAD_ORIGIN}).status_code == 403
        assert (
            client.post("/api/disarm", headers={"origin": BAD_ORIGIN}).status_code == 403
        )
        # Allowed origin and absent origin both work.
        assert client.post("/api/arm", headers={"origin": ALLOWED_ORIGIN}).json() == {
            "armed": True
        }
        assert client.post("/api/disarm").json() == {"armed": False}


def test_ws_rejects_cross_site_origin():
    with _client() as client:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(
                "/ws", headers={**WS_HOST, "origin": BAD_ORIGIN}
            ) as ws:
                ws.receive_json()
        # An allowed origin still gets the snapshot.
        with client.websocket_connect(
            "/ws", headers={**WS_HOST, "origin": ALLOWED_ORIGIN}
        ) as ws:
            assert ws.receive_json()["type"] == "snapshot"


def test_trusted_host_rejects_foreign_host():
    app = _make_app()
    with TestClient(app, base_url="http://evil.example") as bad:
        assert bad.get("/api/status").status_code == 400
    with TestClient(app, base_url="http://127.0.0.1") as good:
        assert good.get("/api/status").status_code == 200


async def test_enqueue_drops_oldest_when_full():
    queue: asyncio.Queue = asyncio.Queue(maxsize=2)
    _enqueue(queue, "a")
    _enqueue(queue, "b")
    _enqueue(queue, "c")  # full -> oldest ("a") dropped
    assert queue.qsize() == 2
    assert queue.get_nowait() == "b"
    assert queue.get_nowait() == "c"


# --- Task 4: WiFi REST + WS wiring -----------------------------------------

from backend.devices.esp import EspNoSelection  # noqa: E402
from backend.models import ApSighting  # noqa: E402
from backend.wifi import WifiService  # noqa: E402


class FakeEsp:
    """ESP adapter stand-in that records every command it is given.

    Lets tests assert the ESP was (or was NOT) commanded, which is how we prove
    a disarmed attack never reaches the hardware. ``evil_twin`` raises
    ``EspNoSelection`` until a target is selected, driving the no_selection path.
    """

    def __init__(self) -> None:
        self.calls: list = []
        self.selected = False
        self._loot = ["Net-A,alice,hunter2"]

    def scan(self) -> list[ApSighting]:
        self.calls.append("scan")
        return [
            ApSighting(
                ssid="Net-A", bssid="aa:bb:cc:dd:ee:ff", channel=6, rssi=-42,
                enc="WPA2", clients=2,
            )
        ]

    def select(self, indices) -> None:
        self.calls.append(("select", list(indices)))
        self.selected = True

    def status(self) -> dict:
        self.calls.append("status")
        return {"state": "idle", "selected": self.selected}

    def loot(self) -> list[str]:
        self.calls.append("loot")
        return list(self._loot)

    def clear_loot(self) -> None:
        self.calls.append("clear_loot")
        self._loot = []

    def deauth(self) -> str:
        self.calls.append("deauth")
        return "deauth-started"

    def beacon(self) -> str:
        self.calls.append("beacon")
        return "beacon-started"

    def beacon_pnl(self) -> str:
        self.calls.append("beacon_pnl")
        return "pnl-started"

    def evil_twin(self) -> str:
        self.calls.append("evil_twin")
        if not self.selected:
            raise EspNoSelection("no target selected")
        return "evil-started"

    def sniff(self, secs: int) -> str:
        self.calls.append(("sniff", secs))
        return f"sniff-{secs}"

    def stop(self) -> str:
        self.calls.append("stop")
        return "stopped"


def _make_wifi_app(esp=None, loot_base=None):
    """Build an app wired to a REAL WifiService over a FakeEsp + real manager.

    Returns (app, manager, esp) so tests can arm/disarm and inspect esp.calls.
    """
    esp = esp or FakeEsp()
    manager = _make_manager()
    wifi = WifiService(manager, esp)
    app = create_app(
        manager,
        FakeMonitor(),
        lambda: _CLEAN_POWER,
        tick_interval=0.01,
        wifi_service=wifi,
        loot_base=loot_base,
    )
    return app, manager, esp


def test_wifi_scan_returns_ap_list():
    app, _manager, esp = _make_wifi_app()
    with TestClient(app, base_url="http://localhost") as client:
        body = client.post("/api/wifi/scan").json()
    assert "aps" in body and len(body["aps"]) == 1
    assert body["aps"][0]["ssid"] == "Net-A"
    assert "scan" in esp.calls


def test_wifi_deauth_disarmed_is_refused_and_esp_untouched():
    app, manager, esp = _make_wifi_app()
    assert manager.armed.armed is False
    with TestClient(app, base_url="http://localhost") as client:
        resp = client.post("/api/wifi/deauth")
    assert resp.status_code == 409
    assert resp.json() == {"error": "not_armed"}
    # The ESP must never have been commanded while disarmed.
    assert "deauth" not in esp.calls


def test_wifi_deauth_armed_succeeds():
    app, manager, esp = _make_wifi_app()
    with TestClient(app, base_url="http://localhost") as client:
        client.post("/api/arm")
        resp = client.post("/api/wifi/deauth")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "result": "deauth-started"}
    assert "deauth" in esp.calls


def test_wifi_evil_no_selection_returns_structured_error():
    app, manager, esp = _make_wifi_app()
    with TestClient(app, base_url="http://localhost") as client:
        client.post("/api/arm")
        resp = client.post("/api/wifi/evil")
    assert resp.status_code == 400
    assert resp.json() == {"error": "no_selection"}


def test_wifi_select_then_evil_succeeds():
    app, manager, esp = _make_wifi_app()
    with TestClient(app, base_url="http://localhost") as client:
        client.post("/api/arm")
        assert client.post("/api/wifi/select", json={"indices": [0]}).json() == {
            "ok": True
        }
        resp = client.post("/api/wifi/evil")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "result": "evil-started"}


def test_wifi_sniff_passes_secs():
    app, manager, esp = _make_wifi_app()
    with TestClient(app, base_url="http://localhost") as client:
        client.post("/api/arm")
        resp = client.post("/api/wifi/sniff", json={"secs": 7})
    assert resp.json() == {"ok": True, "result": "sniff-7"}
    assert ("sniff", 7) in esp.calls


def test_wifi_stop_works_disarmed():
    app, manager, esp = _make_wifi_app()
    with TestClient(app, base_url="http://localhost") as client:
        resp = client.post("/api/wifi/stop")
    assert resp.json() == {"ok": True}
    assert "stop" in esp.calls


def test_wifi_status_returns_status(tmp_path):
    app, _manager, esp = _make_wifi_app()
    with TestClient(app, base_url="http://localhost") as client:
        body = client.post("/api/wifi/status").json()
    assert "status" in body and body["status"]["state"] == "idle"


def test_wifi_loot_returns_lines_and_writes_dir_without_clearing(tmp_path):
    esp = FakeEsp()
    app, _manager, esp = _make_wifi_app(esp=esp, loot_base=tmp_path)
    with TestClient(app, base_url="http://localhost") as client:
        body = client.post("/api/wifi/loot", json={"label": "job7"}).json()
    assert body["lines"] == ["Net-A,alice,hunter2"]
    saved = Path(body["saved"])
    assert saved.is_dir()
    assert (saved / "creds.log").read_text().strip() == "Net-A,alice,hunter2"
    # loot() must NOT clear the device.
    assert "clear_loot" not in esp.calls


def test_wifi_loot_clear_is_the_only_clearer():
    app, _manager, esp = _make_wifi_app()
    with TestClient(app, base_url="http://localhost") as client:
        assert client.post("/api/wifi/loot/clear").json() == {"ok": True}
    assert "clear_loot" in esp.calls


def test_wifi_attack_rejects_cross_site_origin():
    app, manager, esp = _make_wifi_app()
    with TestClient(app, base_url="http://localhost") as client:
        client.post("/api/arm")
        resp = client.post("/api/wifi/deauth", headers={"origin": BAD_ORIGIN})
    assert resp.status_code == 403
    # Guard runs before the service, so the ESP is untouched.
    assert "deauth" not in esp.calls


# --- Task 6: Marauder REST + crack endpoint + crackable snapshot ------------

from backend.marauder import MarauderService  # noqa: E402


class FakeMarauder:
    """Marauder adapter stand-in recording every command it is given."""

    def __init__(self) -> None:
        self.calls: list = []

    def scan(self) -> list[ApSighting]:
        self.calls.append("scan")
        return [ApSighting(ssid="Nabo5G", bssid="", channel=3, rssi=-57, enc="", clients=0)]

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


def _make_marauder_app(loot_base=None):
    """App wired to a REAL MarauderService over a FakeMarauder + real manager.

    The manager registers the MARAUDER kind READY so the lease can be granted.
    """
    adapter = FakeMarauder()
    manager = DeviceManager()
    manager.register(DeviceKind.MARAUDER, _ready_factory)
    svc = MarauderService(manager, adapter)
    app = create_app(
        manager,
        FakeMonitor(),
        lambda: _CLEAN_POWER,
        tick_interval=0.01,
        marauder_service=svc,
        loot_base=loot_base,
    )
    return app, manager, adapter


def test_marauder_scan_returns_ap_list():
    app, _m, a = _make_marauder_app()
    with TestClient(app, base_url="http://localhost") as client:
        body = client.post("/api/marauder/scan").json()
    assert "aps" in body and body["aps"][0]["ssid"] == "Nabo5G"
    assert "scan" in a.calls


def test_marauder_handshake_disarmed_refused_and_adapter_untouched():
    app, manager, a = _make_marauder_app()
    assert manager.armed.armed is False
    with TestClient(app, base_url="http://localhost") as client:
        resp = client.post("/api/marauder/handshake", json={"channel": 6})
    assert resp.status_code == 409
    assert resp.json() == {"error": "not_armed"}
    assert a.calls == []  # never commanded to deauth while disarmed (Review Focus)


def test_marauder_handshake_armed_succeeds_with_deauth():
    app, manager, a = _make_marauder_app()
    with TestClient(app, base_url="http://localhost") as client:
        client.post("/api/arm")
        resp = client.post("/api/marauder/handshake", json={"channel": 6, "targeted": True})
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert a.calls == [("capture_pmkid", 6, True, True)]


def test_marauder_pmkid_works_disarmed_clientless():
    app, manager, a = _make_marauder_app()
    with TestClient(app, base_url="http://localhost") as client:
        resp = client.post("/api/marauder/pmkid", json={"channel": 11})
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    # clientless: deauth flag is False.
    assert a.calls == [("capture_pmkid", 11, False, False)]


def test_marauder_deauth_rejects_cross_site_origin():
    app, manager, a = _make_marauder_app()
    with TestClient(app, base_url="http://localhost") as client:
        client.post("/api/arm")
        resp = client.post("/api/marauder/deauth", headers={"origin": BAD_ORIGIN})
    assert resp.status_code == 403
    assert a.calls == []


def test_status_payload_has_crackable_field(tmp_path):
    app, _m, _a = _make_marauder_app(loot_base=tmp_path)
    with TestClient(app, base_url="http://localhost") as client:
        body = client.get("/api/status").json()
    assert body["crackable"] == 0


def test_lab_crack_no_loot_returns_400(tmp_path):
    app, _m, _a = _make_marauder_app(loot_base=tmp_path)
    with TestClient(app, base_url="http://localhost") as client:
        resp = client.post("/api/lab/crack")
    assert resp.status_code == 400
    assert resp.json() == {"error": "no_loot"}


def test_lab_crack_with_loot_starts(tmp_path):
    from backend.loot import save_capture

    cap = save_capture(b"\x00", "net", base=tmp_path)
    (cap / "net.hc22000").write_bytes(b"WPA*02*deadbeef")
    app, _m, _a = _make_marauder_app(loot_base=tmp_path)
    with TestClient(app, base_url="http://localhost") as client:
        resp = client.post("/api/lab/crack")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert isinstance(body["started"], bool)  # True iff hashcat is present


def test_lab_crack_without_loot_base_is_400():
    # No loot_base configured -> nothing crackable -> clean 400, never a crash.
    app, _m, _a = _make_marauder_app(loot_base=None)
    with TestClient(app, base_url="http://localhost") as client:
        resp = client.post("/api/lab/crack")
    assert resp.status_code == 400
    assert resp.json() == {"error": "no_loot"}

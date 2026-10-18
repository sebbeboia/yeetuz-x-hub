"""Task 8: FastAPI surface — REST status, armed toggle, live WebSocket.

Uses the sync FastAPI/Starlette TestClient (built on httpx) with injected fakes
so no real hardware or network is touched. The TestClient is entered as a
context manager so the app's lifespan (the background monitor-tick task) runs.
A tiny tick_interval keeps the WebSocket test fast and hang-free.

The client uses base_url ``http://localhost`` so its Host header matches the
TrustedHostMiddleware allowlist (default {127.0.0.1, localhost}).
"""

import asyncio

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

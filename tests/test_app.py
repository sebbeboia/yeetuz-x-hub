"""Task 8: FastAPI surface — REST status, armed toggle, live WebSocket.

Uses the sync FastAPI/Starlette TestClient (built on httpx) with injected fakes
so no real hardware or network is touched. The TestClient is entered as a
context manager so the app's lifespan (the background monitor-tick task) runs.
A tiny tick_interval keeps the WebSocket test fast and hang-free.
"""

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.devices.manager import DeviceManager
from backend.devices.transport import FakeTransport
from backend.models import DeviceKind, MonitorEvent, PowerStatus


def _ready_factory() -> FakeTransport:
    """A transport factory that always opens, so the device registers READY."""
    return FakeTransport([])


def _make_manager() -> DeviceManager:
    manager = DeviceManager()
    manager.register(DeviceKind.ESP, _ready_factory)
    return manager


class FakeMonitor:
    """Monitor stand-in: tick() yields one event batch; summary() a fixed dict."""

    def __init__(self) -> None:
        self.ticks = 0

    async def tick(self) -> list[MonitorEvent]:
        self.ticks += 1
        return [
            MonitorEvent(
                source=DeviceKind.ESP, kind="ap", label="Net-A", detail="ch6", ts=1.0
            )
        ]

    def summary(self) -> dict:
        return {"aps": 1, "clients": 0, "rf_hits_60s": 1}


_CLEAN_POWER = PowerStatus(source="WALL", throttled=False, undervolt=False, flags=0)


def _make_app():
    return create_app(
        _make_manager(),
        FakeMonitor(),
        lambda: _CLEAN_POWER,
        tick_interval=0.01,
    )


def test_status_endpoint_shape():
    with TestClient(_make_app()) as client:
        body = client.get("/api/status").json()
    assert "devices" in body and "power" in body and "summary" in body


def test_arm_disarm_toggles():
    with TestClient(_make_app()) as client:
        assert client.post("/api/arm").json() == {"armed": True}
        assert client.post("/api/disarm").json() == {"armed": False}


def test_ws_sends_snapshot_then_events():
    with TestClient(_make_app()) as client:
        with client.websocket_connect("/ws") as ws:
            snap = ws.receive_json()
            assert snap["type"] == "snapshot"
            evt = ws.receive_json()
            assert evt["type"] == "events"

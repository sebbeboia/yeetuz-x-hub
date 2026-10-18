"""FastAPI web surface for the YEETUZ-X Hub.

This is the backend's only HTTP/WebSocket face. It serves the dashboard and
exposes three things the GUI needs:

* ``GET /api/status`` — a one-shot snapshot of every device, the Pi's power
  state, and the live-monitor summary.
* ``POST /api/arm`` / ``POST /api/disarm`` — flip the global master-safety.
* ``WS /ws`` — a live channel that pushes a full snapshot on connect, then
  streams monitor-event batches each tick plus device-status changes.

``create_app`` is a factory so tests can inject fakes; ``serve.py`` wires the
real ``DeviceManager`` + adapters + ``LiveMonitor`` + ``read_power``.

A single background task drives ``monitor.tick()`` on an interval and fans the
results out to every connected WebSocket via a per-client queue, so one slow or
dead client can never stall the sweep or another client. The task is owned by
the app's lifespan, so it starts on startup and is cancelled cleanly on
shutdown — tests that enter the TestClient context never hang on it.
"""

from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path
from typing import Any, Callable, Protocol

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

from backend.models import PowerStatus

# Default refresh cadence for the live monitor (seconds). serve.py accepts the
# default; tests pass a tiny value to stay fast.
DEFAULT_TICK_INTERVAL = 2.0

# Task 9 creates frontend/. Per Ruling PF-2 the app must tolerate its absence:
# the static files are mounted only when the directory exists.
DEFAULT_FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


class _Monitor(Protocol):
    async def tick(self) -> list: ...

    def summary(self) -> dict: ...


def create_app(
    manager,
    monitor: _Monitor,
    power_source: Callable[[], PowerStatus],
    *,
    tick_interval: float = DEFAULT_TICK_INTERVAL,
    frontend_dir: Path | str = DEFAULT_FRONTEND_DIR,
) -> FastAPI:
    """Build the hub's FastAPI app around injected collaborators.

    ``manager`` is a ``DeviceManager`` (its ``armed`` is the master-safety),
    ``monitor`` a ``LiveMonitor``, and ``power_source`` a zero-arg callable
    returning a ``PowerStatus`` (so the real ``read_power`` or a fake slots in).
    """
    clients: set[asyncio.Queue[dict[str, Any]]] = set()

    def status_payload() -> dict[str, Any]:
        return {
            "devices": [d.to_dict() for d in manager.all_status()],
            "power": power_source().to_dict(),
            "summary": monitor.summary(),
            "armed": manager.armed.armed,
        }

    def broadcast(message: dict[str, Any]) -> None:
        # put_nowait on an unbounded queue never blocks, so the sweep is never
        # held up by a client that is slow to drain.
        for queue in clients:
            queue.put_nowait(message)

    async def monitor_loop() -> None:
        """Tick the monitor on an interval and broadcast events + status deltas."""
        last_devices: list[dict[str, Any]] | None = None
        while True:
            events = await monitor.tick()
            broadcast(
                {"type": "events", "events": [event.to_dict() for event in events]}
            )
            devices = [d.to_dict() for d in manager.all_status()]
            if devices != last_devices:
                last_devices = devices
                broadcast(
                    {
                        "type": "status",
                        "devices": devices,
                        "armed": manager.armed.armed,
                    }
                )
            await asyncio.sleep(tick_interval)

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI):
        task = asyncio.create_task(monitor_loop())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    app = FastAPI(title="YEETUZ-X Hub", lifespan=lifespan)

    @app.get("/api/status")
    async def get_status() -> dict[str, Any]:
        return status_payload()

    @app.post("/api/arm")
    async def arm() -> dict[str, bool]:
        manager.armed.arm()
        return {"armed": manager.armed.armed}

    @app.post("/api/disarm")
    async def disarm() -> dict[str, bool]:
        manager.armed.disarm()
        return {"armed": manager.armed.armed}

    @app.websocket("/ws")
    async def ws(websocket: WebSocket) -> None:
        await websocket.accept()
        # 1) Full snapshot up front so a fresh client renders immediately.
        await websocket.send_json({"type": "snapshot", **status_payload()})
        # 2) Then stream broadcasts via this client's own queue.
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        clients.add(queue)

        async def pump() -> None:
            while True:
                await websocket.send_json(await queue.get())

        pump_task = asyncio.create_task(pump())
        try:
            # Block on inbound frames purely to detect disconnect; the client
            # sends none in normal operation.
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            pump_task.cancel()
            clients.discard(queue)
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await pump_task

    # Mount the SPA last so the explicit /api and /ws routes win; mount only if
    # the directory exists (PF-2) so a missing frontend/ cannot hard-fail boot.
    frontend_path = Path(frontend_dir)
    if frontend_path.is_dir():
        app.mount(
            "/", StaticFiles(directory=str(frontend_path), html=True), name="frontend"
        )

    return app

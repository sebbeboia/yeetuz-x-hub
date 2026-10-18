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
results out to every connected WebSocket via a per-client **bounded** queue, so
one slow or dead client can never stall the sweep, starve a peer, or grow
memory without bound. The task is owned by the app's lifespan, so it starts on
startup and is cancelled cleanly on shutdown — tests that enter the TestClient
context never hang on it.

Local-only hardening (the hub binds loopback and has no auth of its own):
* ``TrustedHostMiddleware`` rejects Host headers outside the allowlist, which
  blunts DNS-rebinding against the loopback service.
* State-changing POSTs and the WebSocket upgrade reject a cross-site ``Origin``.
  Browsers always send ``Origin`` on cross-site POST/WS, so this stops a random
  web page from flipping the master-safety or tapping the live feed. A request
  with **no** ``Origin`` (non-browser clients, the test client) is allowed.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from pathlib import Path
from typing import Any, Callable, Iterable, Protocol

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from backend.models import PowerStatus

logger = logging.getLogger(__name__)

# Default refresh cadence for the live monitor (seconds). serve.py accepts the
# default; tests pass a tiny value to stay fast.
DEFAULT_TICK_INTERVAL = 2.0

# Per-client send buffer cap. Beyond this a slow/dead client drops its OLDEST
# queued message rather than letting its queue grow without bound.
CLIENT_QUEUE_MAXSIZE = 256

# Task 9 creates frontend/. Per Ruling PF-2 the app must tolerate its absence:
# the static files are mounted only when the directory exists.
DEFAULT_FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

# Loopback origins the GUI is served from. Configurable via create_app.
DEFAULT_ALLOWED_ORIGINS = ("http://127.0.0.1:8080", "http://localhost:8080")
DEFAULT_ALLOWED_HOSTS = ("127.0.0.1", "localhost")


class _Monitor(Protocol):
    async def tick(self) -> list: ...

    def summary(self) -> dict: ...


def _enqueue(queue: "asyncio.Queue[dict[str, Any]]", message: dict[str, Any]) -> None:
    """Put ``message`` on a bounded queue, dropping the oldest entry if full.

    Never blocks and never raises, so it is safe to call from the sweep: a
    client that stops draining caps its memory at the queue bound instead of
    stalling the broadcaster or its peers.
    """
    try:
        queue.put_nowait(message)
    except asyncio.QueueFull:
        with contextlib.suppress(asyncio.QueueEmpty):
            queue.get_nowait()  # discard the oldest
        with contextlib.suppress(asyncio.QueueFull):
            queue.put_nowait(message)


def create_app(
    manager,
    monitor: _Monitor,
    power_source: Callable[[], PowerStatus],
    *,
    tick_interval: float = DEFAULT_TICK_INTERVAL,
    frontend_dir: Path | str = DEFAULT_FRONTEND_DIR,
    allowed_origins: Iterable[str] = DEFAULT_ALLOWED_ORIGINS,
    allowed_hosts: Iterable[str] = DEFAULT_ALLOWED_HOSTS,
) -> FastAPI:
    """Build the hub's FastAPI app around injected collaborators.

    ``manager`` is a ``DeviceManager`` (its ``armed`` is the master-safety),
    ``monitor`` a ``LiveMonitor``, and ``power_source`` a zero-arg callable
    returning a ``PowerStatus`` (so the real ``read_power`` or a fake slots in).
    ``allowed_origins`` / ``allowed_hosts`` are the loopback allowlists used for
    CSRF/cross-site and DNS-rebinding defence (kept configurable for testing).
    """
    origins = set(allowed_origins)
    hosts = list(allowed_hosts)
    clients: set[asyncio.Queue[dict[str, Any]]] = set()

    def origin_allowed(origin: str | None) -> bool:
        # Absent Origin (non-browser clients, the test client) is allowed;
        # a present Origin must be in the loopback allowlist.
        return origin is None or origin in origins

    async def require_origin(request: Request) -> None:
        if not origin_allowed(request.headers.get("origin")):
            raise HTTPException(status_code=403, detail="cross-origin request refused")

    def status_payload() -> dict[str, Any]:
        return {
            "devices": [d.to_dict() for d in manager.all_status()],
            "power": power_source().to_dict(),
            "summary": monitor.summary(),
            "armed": manager.armed.armed,
        }

    def broadcast(message: dict[str, Any]) -> None:
        for queue in clients:
            _enqueue(queue, message)

    async def monitor_loop() -> None:
        """Tick the monitor on an interval and broadcast events + status deltas.

        Each tick is guarded: a transient ``tick()`` fault is logged and the
        loop keeps running (one bad sweep must not kill the live monitor for the
        rest of the session). ``CancelledError`` is a BaseException, so it is
        never swallowed here and shutdown stays clean.
        """
        last_devices: list[dict[str, Any]] | None = None
        while True:
            try:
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
            except Exception:  # noqa: BLE001 - one bad tick must not stop the loop
                logger.exception("monitor tick failed; continuing")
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
    # DNS-rebinding defence: refuse Host headers outside the loopback allowlist.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts)

    @app.get("/api/status")
    async def get_status() -> dict[str, Any]:
        return status_payload()

    @app.post("/api/arm", dependencies=[Depends(require_origin)])
    async def arm() -> dict[str, bool]:
        manager.armed.arm()
        return {"armed": manager.armed.armed}

    @app.post("/api/disarm", dependencies=[Depends(require_origin)])
    async def disarm() -> dict[str, bool]:
        manager.armed.disarm()
        return {"armed": manager.armed.armed}

    @app.websocket("/ws")
    async def ws(websocket: WebSocket) -> None:
        # Cross-Site WebSocket Hijacking defence: reject a cross-site Origin
        # before accepting. Absent Origin is allowed (non-browser clients).
        if not origin_allowed(websocket.headers.get("origin")):
            await websocket.close(code=1008)  # policy violation
            return
        await websocket.accept()
        # 1) Full snapshot up front so a fresh client renders immediately.
        await websocket.send_json({"type": "snapshot", **status_payload()})
        # 2) Then stream broadcasts via this client's own bounded queue.
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=CLIENT_QUEUE_MAXSIZE)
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

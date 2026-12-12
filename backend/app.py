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
import codecs
import contextlib
import logging
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable, Iterable, Protocol

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from backend.devices.flipper import CommandNotAllowed, FlipperAdapter, TruncatedResponse
from backend.devices.manager import DeviceBusy, NotArmed
from backend.devices.transport import TransportGone
from backend.loot import list_crackable, save_flipper_pull, save_wifi_loot
from backend.marauder import MarauderRefused
from backend.models import DeviceKind, PowerStatus
from backend.remote_auth import TokenGate, negotiated_subprotocol
from backend.wifi import WifiRefused

# Both radios refuse through a reason-carrying exception; _attack maps either.
_Refused = (WifiRefused, MarauderRefused)

# A WiFi attack refusal maps onto an HTTP status by its machine-readable reason.
# not_armed/busy/not_ready are "try again once the precondition holds" → 409;
# no_selection is a bad/empty request (no target chosen) → 400. not_armed MUST
# be 4xx AND (guaranteed by WifiService) the ESP is never commanded.
_REFUSAL_STATUS = {
    "not_armed": 409,
    "busy": 409,
    "not_ready": 409,
    "no_selection": 400,
}

logger = logging.getLogger(__name__)

# Default refresh cadence for the live monitor (seconds). serve.py accepts the
# default; tests pass a tiny value to stay fast.
DEFAULT_TICK_INTERVAL = 2.0

# Per-client send buffer cap. Beyond this a slow/dead client drops its OLDEST
# queued message rather than letting its queue grow without bound.
CLIENT_QUEUE_MAXSIZE = 256

# Concurrent interactive shells the TERM tile may hold open at once.
MAX_TERMINALS = 2

# Task 9 creates frontend/. Per Ruling PF-2 the app must tolerate its absence:
# the static files are mounted only when the directory exists.
DEFAULT_FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

# Plan 4a: the baked ORBITAL // RECON globe (orbital/index.html, git-ignored,
# generated on the dev host and copied to the Pi). Mounted only when present.
DEFAULT_ORBITAL_DIR = Path(__file__).resolve().parent.parent / "orbital"
# The phone PWA (installable, served under /m/). Separate from the 7" kiosk UI.
DEFAULT_MOBILE_DIR = Path(__file__).resolve().parent.parent / "mobile"

# Loopback origins the GUI is served from. Configurable via create_app.
DEFAULT_ALLOWED_ORIGINS = ("http://127.0.0.1:8080", "http://localhost:8080")
DEFAULT_ALLOWED_HOSTS = ("127.0.0.1", "localhost")


class _Monitor(Protocol):
    async def tick(self) -> list: ...

    def summary(self) -> dict: ...


async def _json(request: Request) -> dict[str, Any]:
    """Best-effort JSON body as a dict; an empty or malformed body yields ``{}``.

    Keeps the WiFi routes tolerant of a bodyless POST (curl, the test client)
    without a 422, while still reading a provided ``{"indices":...}`` / etc.
    """
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001 - absent/invalid body is treated as empty
        return {}
    return body if isinstance(body, dict) else {}


# A couple of common wordlist locations on Kali; the first that exists is used.
# None of them are required — a crack with no wordlist still launches (hashcat
# will prompt/exit) and the point here is the fire-and-forget local-compute hook.
_WORDLISTS = (
    "/usr/share/wordlists/rockyou.txt",
    "/usr/share/wordlists/rockyou.txt.gz",
)


def _start_hashcat(crackable: list[Path]) -> bool:
    """Best-effort: launch a detached hashcat WPA (mode 22000) run. Returns
    whether a process was started.

    Fire-and-forget by design — the hub does not block on or stream the crack.
    If hashcat is not installed, or launching fails for any reason, it returns
    False instead of raising, so the route degrades to ``started=False``.
    """
    hashcat = shutil.which("hashcat")
    if hashcat is None or not crackable:
        return False
    cmd = [hashcat, "-m", "22000", str(crackable[0])]
    for wl in _WORDLISTS:
        if Path(wl).exists():
            cmd.append(wl)
            break
    try:
        subprocess.Popen(  # noqa: S603 - fixed argv, no shell, operator-local
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception:  # noqa: BLE001 - a failed launch must never 500 the route
        logger.exception("hashcat launch failed")
        return False
    return True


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
    orbital_dir: Path | str = DEFAULT_ORBITAL_DIR,
    mobile_dir: Path | str = DEFAULT_MOBILE_DIR,
    api_token: str | None = None,
    allowed_origins: Iterable[str] = DEFAULT_ALLOWED_ORIGINS,
    allowed_hosts: Iterable[str] = DEFAULT_ALLOWED_HOSTS,
    wifi_service=None,
    marauder_service=None,
    flipper: FlipperAdapter | None = None,
    loot_base: Path | str | None = None,
    terminal_factory: Callable[[], Any] | None = None,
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
    term_sessions = {"count": 0}  # live /ws/term shells (capped at MAX_TERMINALS)

    def origin_allowed(origin: str | None) -> bool:
        # Absent Origin (non-browser clients, the test client) is allowed;
        # a present Origin must be in the loopback allowlist.
        return origin is None or origin in origins

    async def require_origin(request: Request) -> None:
        if not origin_allowed(request.headers.get("origin")):
            raise HTTPException(status_code=403, detail="cross-origin request refused")

    def crackable_count() -> int:
        """Number of hashcat-ready captures under loot/ (0 when no loot_base)."""
        if loot_base is None:
            return 0
        return len(list_crackable(Path(loot_base)))

    def status_payload() -> dict[str, Any]:
        return {
            "devices": [d.to_dict() for d in manager.all_status()],
            "power": power_source().to_dict(),
            "summary": monitor.summary(),
            "armed": manager.armed.armed,
            "crackable": crackable_count(),
        }

    def broadcast(message: dict[str, Any]) -> None:
        for queue in clients:
            _enqueue(queue, message)

    async def _attack(job: str, call, after=None) -> Any:
        """Run a gated attack/hold, mapping a refusal onto a structured 4xx.

        Shared by both radios: WifiRefused and MarauderRefused both carry a
        ``.reason`` mapped via ``_REFUSAL_STATUS``. On success it broadcasts the
        action and, when given, awaits ``after`` (e.g. a loot/crackable count
        push). The blocking service call runs off the loop via to_thread.
        """
        try:
            result = await asyncio.to_thread(call)
        except _Refused as exc:
            status = _REFUSAL_STATUS.get(exc.reason, 409)
            return JSONResponse({"error": exc.reason}, status_code=status)
        broadcast({"type": "wifi", "action": job, "ok": True, "result": result})
        if after is not None:
            await after()
        return {"ok": True, "result": result}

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
                # Summary every tick so the APs/clients/RF counters and the RF
                # sparkline are live, not just the snapshot taken on connect.
                broadcast({"type": "summary", "summary": monitor.summary()})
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
    # Remote access only: when a token is configured, /api and /ws demand it.
    # Added after TrustedHost so it runs first (outermost).
    if api_token:
        app.add_middleware(TokenGate, token=api_token)

    # The dashboard files must revalidate on every load, so a redeployed
    # app.js / theme.css is never shadowed by a stale browser cache (the kiosk
    # browser keeps its cache across reboots and updates).
    @app.middleware("http")
    async def revalidate_frontend(request: Request, call_next):
        response = await call_next(request)
        if not request.url.path.startswith("/api"):
            response.headers["Cache-Control"] = "no-cache"
        return response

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

    # --- WiFi: recon + gated attack surface (Task 4) -------------------------
    # Registered only when a WifiService is injected (serve.py wires the real
    # one). Every state-changing route reuses the Plan-1 same-origin guard; the
    # ARMED gate + device lease live INSIDE WifiService, so the ESP is never
    # commanded on a disarmed/refused attack. Service calls run in a worker
    # thread so blocking serial I/O never stalls the monitor loop.
    if wifi_service is not None:

        async def _wifi_broadcast() -> None:
            """Push the current loot count so dashboards track captures live."""
            try:
                count = len(await asyncio.to_thread(wifi_service.loot))
            except Exception:  # noqa: BLE001 - a loot read must never fail a route
                logger.exception("wifi loot count read failed; skipping broadcast")
                return
            broadcast({"type": "wifi", "loot": count})

        @app.post("/api/wifi/scan", dependencies=[Depends(require_origin)])
        async def wifi_scan() -> dict[str, Any]:
            aps = await asyncio.to_thread(wifi_service.scan)
            return {"aps": [ap.to_dict() for ap in aps]}

        @app.post("/api/wifi/select", dependencies=[Depends(require_origin)])
        async def wifi_select(request: Request) -> dict[str, bool]:
            body = await _json(request)
            await asyncio.to_thread(wifi_service.select, body.get("indices", []))
            return {"ok": True}

        @app.get("/api/wifi/status")
        @app.post("/api/wifi/status", dependencies=[Depends(require_origin)])
        async def wifi_status() -> dict[str, Any]:
            return {"status": await asyncio.to_thread(wifi_service.status)}

        @app.post("/api/wifi/deauth", dependencies=[Depends(require_origin)])
        async def wifi_deauth() -> Any:
            return await _attack("deauth", wifi_service.deauth, after=_wifi_broadcast)

        @app.post("/api/wifi/beacon", dependencies=[Depends(require_origin)])
        async def wifi_beacon() -> Any:
            return await _attack("beacon", wifi_service.beacon, after=_wifi_broadcast)

        @app.post("/api/wifi/evil", dependencies=[Depends(require_origin)])
        async def wifi_evil() -> Any:
            return await _attack("evil_twin", wifi_service.evil_twin, after=_wifi_broadcast)

        @app.post("/api/wifi/pnl", dependencies=[Depends(require_origin)])
        async def wifi_pnl() -> Any:
            return await _attack("beacon_pnl", wifi_service.beacon_pnl, after=_wifi_broadcast)

        @app.post("/api/wifi/sniff", dependencies=[Depends(require_origin)])
        async def wifi_sniff(request: Request) -> Any:
            body = await _json(request)
            secs = int(body.get("secs", 0))
            return await _attack("sniff", lambda: wifi_service.sniff(secs), after=_wifi_broadcast)

        @app.post("/api/wifi/stop", dependencies=[Depends(require_origin)])
        async def wifi_stop() -> dict[str, bool]:
            # Ungated safety release: works while disarmed and takes no lease.
            await asyncio.to_thread(wifi_service.stop)
            broadcast({"type": "wifi", "action": "stop", "ok": True})
            return {"ok": True}

        @app.post("/api/wifi/loot", dependencies=[Depends(require_origin)])
        async def wifi_loot(request: Request) -> dict[str, Any]:
            # Read-only listing + persistence. MUST NOT clear the device.
            body = await _json(request)
            label = str(body.get("label") or "wifi")
            lines = await asyncio.to_thread(wifi_service.loot)
            payload: dict[str, Any] = {"lines": lines}
            if loot_base is not None:
                saved = await asyncio.to_thread(
                    save_wifi_loot, lines, label, base=Path(loot_base)
                )
                payload["saved"] = str(saved)
            broadcast({"type": "wifi", "loot": len(lines)})
            return payload

        @app.post("/api/wifi/loot/clear", dependencies=[Depends(require_origin)])
        async def wifi_loot_clear() -> dict[str, bool]:
            # The ONLY route that clears loot on the device (explicit wipe).
            await asyncio.to_thread(wifi_service.clear_loot)
            broadcast({"type": "wifi", "loot": 0})
            return {"ok": True}

    # --- Marauder: 2nd WiFi radio (recon + hold + gated attack) --------------
    # Same safety model as the WiFi block: require_origin on every route, the
    # ARMED gate + device lease live INSIDE MarauderService, and blocking serial
    # I/O runs off the loop. Registered only when a MarauderService is injected.
    if marauder_service is not None:

        async def _crackable_broadcast() -> None:
            """Push the live hashcat-ready capture count after a capture run."""
            broadcast({"type": "wifi", "crackable": crackable_count()})

        @app.post("/api/marauder/scan", dependencies=[Depends(require_origin)])
        async def marauder_scan() -> dict[str, Any]:
            aps = await asyncio.to_thread(marauder_service.scan)
            return {"aps": [ap.to_dict() for ap in aps]}

        @app.post("/api/marauder/select", dependencies=[Depends(require_origin)])
        async def marauder_select(request: Request) -> dict[str, bool]:
            body = await _json(request)
            await asyncio.to_thread(marauder_service.select, body.get("indices", []))
            return {"ok": True}

        # Gated attacks (armed + lease, mapped refusals).
        @app.post("/api/marauder/deauth", dependencies=[Depends(require_origin)])
        async def marauder_deauth() -> Any:
            return await _attack("marauder_deauth", marauder_service.deauth)

        @app.post("/api/marauder/beacon", dependencies=[Depends(require_origin)])
        async def marauder_beacon(request: Request) -> Any:
            body = await _json(request)
            mode = str(body.get("mode", "r"))
            return await _attack("marauder_beacon", lambda: marauder_service.beacon(mode))

        @app.post("/api/marauder/probe", dependencies=[Depends(require_origin)])
        async def marauder_probe() -> Any:
            return await _attack("marauder_probe", marauder_service.probe_flood)

        @app.post("/api/marauder/rickroll", dependencies=[Depends(require_origin)])
        async def marauder_rickroll() -> Any:
            return await _attack("marauder_rickroll", marauder_service.rickroll)

        @app.post("/api/marauder/evil", dependencies=[Depends(require_origin)])
        async def marauder_evil(request: Request) -> Any:
            body = await _json(request)
            html = str(body.get("html", ""))
            return await _attack("marauder_evil", lambda: marauder_service.evil_portal(html))

        @app.post("/api/marauder/handshake", dependencies=[Depends(require_origin)])
        async def marauder_handshake(request: Request) -> Any:
            # Handshake capture TRANSMITS deauth -> armed-gated inside the service.
            body = await _json(request)
            channel = body.get("channel")
            targeted = bool(body.get("targeted", False))
            return await _attack(
                "marauder_handshake",
                lambda: marauder_service.capture_handshake(
                    channel=channel, targeted=targeted
                ),
                after=_crackable_broadcast,
            )

        # Lease-only recon (occupies the radio, transmits nothing; runs disarmed).
        @app.post("/api/marauder/wardrive", dependencies=[Depends(require_origin)])
        async def marauder_wardrive() -> Any:
            return await _attack("marauder_wardrive", marauder_service.wardrive)

        @app.post("/api/marauder/monitor", dependencies=[Depends(require_origin)])
        async def marauder_monitor() -> Any:
            return await _attack("marauder_monitor", marauder_service.packet_monitor)

        @app.post("/api/marauder/pmkid", dependencies=[Depends(require_origin)])
        async def marauder_pmkid(request: Request) -> Any:
            # Clientless PMKID: lease but no armed, no deauth.
            body = await _json(request)
            channel = body.get("channel")
            targeted = bool(body.get("targeted", False))
            return await _attack(
                "marauder_pmkid",
                lambda: marauder_service.capture_pmkid(
                    channel=channel, targeted=targeted
                ),
                after=_crackable_broadcast,
            )

        @app.post("/api/marauder/stop", dependencies=[Depends(require_origin)])
        async def marauder_stop() -> dict[str, bool]:
            # Ungated safety release.
            await asyncio.to_thread(marauder_service.stop)
            broadcast({"type": "wifi", "action": "marauder_stop", "ok": True})
            return {"ok": True}

    # --- FLIPPER: operator control over the USB-serial CLI -------------------
    # Each op takes the FLIPPER lease (busy → 409) and runs off the loop. Only
    # allowlisted CLI verbs reach the device (see backend.devices.flipper), pulls
    # are text-only and land in loot/flipper/, and nothing here transmits RF.
    if flipper is not None:

        def _with_lease(op: Callable[[], Any]) -> Any:
            with manager.acquire(DeviceKind.FLIPPER, "flipper-api"):
                return op()

        def _require_arm_for_launch(line: str) -> None:
            # A launched FAP can transmit (subbrute, replay, USB-HID...), so starting
            # one is armed-gated exactly like any other TX. Checked here, not only
            # on the named /launch route, so `loader open` via /cmd cannot bypass it.
            if line.strip().startswith("loader open"):
                try:
                    manager.require_armed()
                except NotArmed as exc:
                    raise HTTPException(status_code=409, detail="not_armed") from exc

        async def _flipper_op(op: Callable[[], Any]) -> Any:
            try:
                return await asyncio.to_thread(_with_lease, op)
            except NotArmed as exc:
                raise HTTPException(status_code=409, detail="not_armed") from exc
            except DeviceBusy as exc:
                raise HTTPException(status_code=409, detail="busy") from exc
            except CommandNotAllowed as exc:
                raise HTTPException(status_code=400, detail="not_allowed") from exc
            except TruncatedResponse as exc:
                raise HTTPException(status_code=502, detail="truncated") from exc
            except TransportGone as exc:
                raise HTTPException(status_code=503, detail="unplugged") from exc
            except ValueError as exc:  # transport refused a control character
                raise HTTPException(status_code=400, detail="not_allowed") from exc

        @app.get("/api/flipper/info")
        async def flipper_info() -> dict[str, Any]:
            return {"info": await _flipper_op(flipper.info)}

        @app.post("/api/flipper/ls", dependencies=[Depends(require_origin)])
        async def flipper_ls(request: Request) -> dict[str, Any]:
            body = await _json(request)
            path = body.get("path")
            if not isinstance(path, str):
                raise HTTPException(status_code=400, detail="path_required")
            return {"entries": await _flipper_op(lambda: flipper.list_dir(path))}

        @app.post("/api/flipper/cmd", dependencies=[Depends(require_origin)])
        async def flipper_cmd(request: Request) -> dict[str, Any]:
            body = await _json(request)
            line = body.get("line")
            if not isinstance(line, str) or not line.strip():
                raise HTTPException(status_code=400, detail="line_required")
            _require_arm_for_launch(line)
            lines, truncated = await _flipper_op(lambda: flipper.run(line))
            return {"lines": lines, "truncated": truncated}

        @app.post("/api/flipper/launch", dependencies=[Depends(require_origin)])
        async def flipper_launch(request: Request) -> dict[str, Any]:
            body = await _json(request)
            name = body.get("app")
            if not isinstance(name, str):
                raise HTTPException(status_code=400, detail="app_required")
            _require_arm_for_launch("loader open")
            return {"ok": await _flipper_op(lambda: flipper.open_app(name))}

        @app.post("/api/flipper/pull", dependencies=[Depends(require_origin)])
        async def flipper_pull(request: Request) -> dict[str, Any]:
            if loot_base is None:
                raise HTTPException(status_code=503, detail="no_loot_dir")
            body = await _json(request)
            path = body.get("path")
            if not isinstance(path, str):
                raise HTTPException(status_code=400, detail="path_required")
            lines = await _flipper_op(lambda: flipper.read_text(path))
            name = path.rsplit("/", 1)[-1]
            saved = await asyncio.to_thread(
                save_flipper_pull, lines, name, base=Path(loot_base)
            )
            return {"saved": saved.relative_to(Path(loot_base)).as_posix(), "lines": len(lines)}

    # --- LAB: WPA crack (local compute, no TX, gated on real loot) -----------
    # Enabled strictly on real .hc22000 loot, never on radio presence. Not armed-
    # gated (it transmits nothing). Best-effort: if hashcat is absent it reports
    # started=False rather than erroring, so the UI can still reflect the attempt.
    @app.post("/api/lab/crack", dependencies=[Depends(require_origin)])
    async def lab_crack() -> Any:
        crackable = (
            await asyncio.to_thread(list_crackable, Path(loot_base))
            if loot_base is not None
            else []
        )
        if not crackable:
            return JSONResponse({"error": "no_loot"}, status_code=400)
        started = await asyncio.to_thread(_start_hashcat, crackable)
        return {"ok": True, "started": started}

    @app.websocket("/ws")
    async def ws(websocket: WebSocket) -> None:
        # Cross-Site WebSocket Hijacking defence: reject a cross-site Origin
        # before accepting. Absent Origin is allowed (non-browser clients).
        if not origin_allowed(websocket.headers.get("origin")):
            await websocket.close(code=1008)  # policy violation
            return
        await websocket.accept(subprotocol=negotiated_subprotocol(websocket.scope))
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

    # --- TERM: interactive shell over a WebSocket (see backend/terminal.py) ----
    # Registered only when a terminal_factory is injected (serve.py wires the
    # real PtyTerminal). Same Origin defence as /ws. Each socket owns exactly
    # one shell; the shell dies with its socket.
    if terminal_factory is not None:

        @app.websocket("/ws/term")
        async def ws_term(websocket: WebSocket) -> None:
            # A shell must come from a browser page we trust: refuse a missing
            # Origin as well as a foreign one (non-browser clients send none).
            origin = websocket.headers.get("origin")
            if origin is None or not origin_allowed(origin):
                await websocket.close(code=1008)
                return
            if term_sessions["count"] >= MAX_TERMINALS:
                await websocket.close(code=1013)  # try again later
                return
            await websocket.accept(subprotocol=negotiated_subprotocol(websocket.scope))
            term_sessions["count"] += 1
            term = None
            try:
                term = terminal_factory()  # forks a pty; cheap, keep off worker threads
                loop = asyncio.get_running_loop()
                out: asyncio.Queue[bytes | None] = asyncio.Queue()
                decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")

                def on_readable() -> None:
                    data = term.read()
                    if data:
                        out.put_nowait(data)
                    else:  # shell exited or fd closed
                        loop.remove_reader(term.fd)
                        out.put_nowait(None)

                loop.add_reader(term.fd, on_readable)

                async def pump() -> None:
                    # Output is plain text frames. A shell exit ends the pump,
                    # which closes the socket with code 1000 (no JSON in-band).
                    while True:
                        chunk = await out.get()
                        if chunk is None:
                            return
                        await websocket.send_text(decoder.decode(chunk))

                async def receive() -> None:
                    while True:
                        frame = await websocket.receive_json()
                        if not isinstance(frame, dict):
                            continue
                        if frame.get("t") == "in" and isinstance(frame.get("d"), str):
                            term.write(frame["d"].encode("utf-8", "replace"))
                        elif frame.get("t") == "resize":
                            term.resize(frame.get("cols", 80), frame.get("rows", 24))

                pump_task = asyncio.create_task(pump())
                recv_task = asyncio.create_task(receive())
                try:
                    # Whichever ends first (shell exited, or client went away)
                    # ends the session; the other side is cancelled below.
                    await asyncio.wait(
                        {pump_task, recv_task}, return_when=asyncio.FIRST_COMPLETED
                    )
                finally:
                    for task in (pump_task, recv_task):
                        task.cancel()
                    for task in (pump_task, recv_task):
                        with contextlib.suppress(asyncio.CancelledError, Exception):
                            await task
                    with contextlib.suppress(Exception):
                        loop.remove_reader(term.fd)
                    with contextlib.suppress(Exception):
                        await websocket.close(code=1000)
            except WebSocketDisconnect:
                pass
            except Exception:  # noqa: BLE001 - a broken shell must not crash the app
                logger.exception("terminal session failed")
            finally:
                if term is not None:
                    await asyncio.to_thread(term.close)
                term_sessions["count"] -= 1

    # Mount the SPA last so the explicit /api and /ws routes win; mount only if
    # the directory exists (PF-2) so a missing frontend/ cannot hard-fail boot.
    orbital_path = Path(orbital_dir)
    if orbital_path.is_dir():
        app.mount(
            "/orbital",
            StaticFiles(directory=str(orbital_path), html=True),
            name="orbital",
        )

    mobile_path = Path(mobile_dir)
    if mobile_path.is_dir():
        app.mount("/m", StaticFiles(directory=str(mobile_path), html=True), name="mobile")

    frontend_path = Path(frontend_dir)
    if frontend_path.is_dir():
        app.mount(
            "/", StaticFiles(directory=str(frontend_path), html=True), name="frontend"
        )

    return app

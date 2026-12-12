"""Phone PWA + remote token gate.

Covers: the /m/ PWA shell is served and installable (manifest, service worker,
icon), /api and /ws demand the token once the hub is reached remotely, direct
loopback (the kiosk) stays unauthenticated, forwarded requests (tailscale serve)
are not mistaken for loopback, and serve.py refuses a routable bind without a
token.
"""

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.app import create_app
from backend.devices.manager import DeviceManager
from backend.devices.transport import FakeTransport
from backend.models import DeviceKind, MonitorEvent, PowerStatus
from backend.remote_auth import TokenGate

MOBILE_DIR = __import__("pathlib").Path(__file__).resolve().parent.parent / "mobile"
TOKEN = "s3cret-token-for-tests"
REMOTE = ("192.168.1.50", 40000)
LOCAL = ("127.0.0.1", 40000)
HOST = {"host": "localhost"}
ORIGIN = {"origin": "http://localhost:8080"}


class _Monitor:
    async def tick(self):
        return [
            MonitorEvent(source=DeviceKind.ESP, kind="ap", label="Net", detail="ch1", ts=1.0)
        ]

    def summary(self):
        return {"aps": 0, "clients": 0, "rf_hits_60s": 0}


def _app(token=TOKEN):
    manager = DeviceManager()
    manager.register(DeviceKind.ESP, lambda: FakeTransport([]))
    return create_app(
        manager,
        _Monitor(),
        lambda: PowerStatus(source="WALL", throttled=False, undervolt=False, flags=0),
        tick_interval=60.0,
        frontend_dir=MOBILE_DIR.parent / "frontend",
        orbital_dir=MOBILE_DIR.parent / "orbital",
        mobile_dir=MOBILE_DIR,
        api_token=token,
        # The shell route is only registered when a terminal factory exists.
        terminal_factory=lambda: None,
    )


def _client(app, client):
    return TestClient(app, base_url="http://localhost", client=client)


# ---- PWA shell -----------------------------------------------------------------

def test_mobile_shell_is_served_under_m():
    with _client(_app(), LOCAL) as c:
        r = c.get("/m/")
        assert r.status_code == 200
        assert "YEETUZ-X" in r.text
        assert 'href="manifest.webmanifest"' in r.text
        assert 'src="app.js"' in r.text


@pytest.mark.parametrize("name", ["manifest.webmanifest", "sw.js", "app.js", "style.css", "icon.svg"])
def test_pwa_assets_are_served_without_token(name):
    # The shell must load before the user has typed the token.
    with _client(_app(), REMOTE) as c:
        assert c.get(f"/m/{name}").status_code == 200


def test_manifest_is_standalone_and_points_at_icon():
    with _client(_app(), LOCAL) as c:
        manifest = c.get("/m/manifest.webmanifest").json()
    assert manifest["display"] == "standalone"
    assert manifest["start_url"] == "./"
    assert any(i["src"] == "icon.svg" for i in manifest["icons"])


def test_service_worker_never_caches_api_or_ws():
    text = (MOBILE_DIR / "sw.js").read_text(encoding="utf-8")
    assert '"/api/"' in text and '"/ws"' in text
    assert "return;" in text  # the bypass branch exists


def test_mobile_dir_missing_does_not_break_boot(tmp_path):
    manager = DeviceManager()
    manager.register(DeviceKind.ESP, lambda: FakeTransport([]))
    app2 = create_app(
        manager,
        _Monitor(),
        lambda: PowerStatus(source="WALL", throttled=False, undervolt=False, flags=0),
        tick_interval=60.0,
        frontend_dir=MOBILE_DIR.parent / "frontend",
        orbital_dir=MOBILE_DIR.parent / "orbital",
        mobile_dir=tmp_path / "nope",
    )
    with TestClient(app2, base_url="http://localhost") as c:
        assert c.get("/m/").status_code == 404


# ---- token gate -----------------------------------------------------------------

def test_remote_api_without_token_is_401():
    with _client(_app(), REMOTE) as c:
        r = c.get("/api/status", headers=dict(HOST))
        assert r.status_code == 401
        assert r.json() == {"error": "unauthorized"}


def test_remote_api_with_wrong_token_is_401():
    with _client(_app(), REMOTE) as c:
        r = c.get("/api/status", headers={**HOST, "Authorization": "Bearer nope"})
        assert r.status_code == 401


def test_remote_api_with_bearer_token_is_200():
    with _client(_app(), REMOTE) as c:
        r = c.get("/api/status", headers={**HOST, "Authorization": f"Bearer {TOKEN}"})
        assert r.status_code == 200
        assert "devices" in r.json()


def test_remote_post_needs_token_too():
    with _client(_app(), REMOTE) as c:
        assert c.post("/api/arm", headers={**HOST, **ORIGIN}).status_code == 401
        ok = c.post(
            "/api/arm",
            headers={**HOST, **ORIGIN, "Authorization": f"Bearer {TOKEN}"},
        )
        assert ok.status_code == 200 and ok.json() == {"armed": True}


def test_remote_websocket_without_token_is_refused():
    with _client(_app(), REMOTE) as c:
        with pytest.raises(WebSocketDisconnect) as exc:
            with c.websocket_connect("/ws", headers=dict(HOST)):
                pass
        assert exc.value.code == 1008


def test_remote_websocket_with_subprotocol_token_streams_snapshot():
    with _client(_app(), REMOTE) as c:
        with c.websocket_connect(
            "/ws", headers=dict(HOST), subprotocols=["yzx-auth", TOKEN]
        ) as ws:
            assert ws.accepted_subprotocol == "yzx-auth"
            assert ws.receive_json()["type"] == "snapshot"


def test_websocket_token_in_query_string_is_refused():
    # Query strings end up in access logs; the token must not be accepted there.
    with _client(_app(), REMOTE) as c:
        with pytest.raises(WebSocketDisconnect) as exc:
            with c.websocket_connect(f"/ws?token={TOKEN}", headers=dict(HOST)):
                pass
        assert exc.value.code == 1008


def test_shell_is_not_trusted_on_loopback_alone():
    # /ws/term is an interactive shell: loopback must present the token too.
    with _client(_app(), LOCAL) as c:
        with pytest.raises(WebSocketDisconnect) as exc:
            with c.websocket_connect("/ws/term", headers={**HOST, **ORIGIN}):
                pass
        assert exc.value.code == 1008


def test_shell_refused_without_origin_even_with_token():
    # Non-browser clients send no Origin; the shell does not accept them.
    with _client(_app(), REMOTE) as c:
        with pytest.raises(WebSocketDisconnect) as exc:
            with c.websocket_connect(
                "/ws/term", headers=dict(HOST), subprotocols=["yzx-auth", TOKEN]
            ):
                pass
        assert exc.value.code == 1008


def test_direct_loopback_stays_unauthenticated():
    # The kiosk dashboard runs on the Pi itself and must keep working.
    with _client(_app(), LOCAL) as c:
        assert c.get("/api/status", headers=dict(HOST)).status_code == 200


def test_loopback_behind_a_proxy_must_authenticate():
    # tailscale serve connects from 127.0.0.1 but adds forwarding headers.
    with _client(_app(), LOCAL) as c:
        r = c.get("/api/status", headers={**HOST, "X-Forwarded-For": "100.64.0.9"})
        assert r.status_code == 401


def test_static_frontend_is_not_guarded():
    with _client(_app(), REMOTE) as c:
        assert c.get("/", headers=dict(HOST)).status_code == 200


def test_no_token_configured_means_no_gate():
    # Default behaviour is unchanged: loopback-only, no token gate installed.
    with _client(_app(token=None), REMOTE) as c:
        assert c.get("/api/status", headers=dict(HOST)).status_code == 200


def test_token_gate_rejects_empty_token():
    with pytest.raises(ValueError):
        TokenGate(lambda *a: None, "")


# ---- serve.py bind guard ----------------------------------------------------------

def test_serve_refuses_routable_bind_without_token(monkeypatch):
    import backend.serve as serve

    called = {}
    monkeypatch.setattr(serve, "HOST", "192.168.1.50")
    monkeypatch.setattr(serve, "API_TOKEN", None)
    monkeypatch.setattr(serve, "build_app", lambda: called.setdefault("built", True))
    with pytest.raises(SystemExit) as exc:
        serve.main()
    assert "YEETUZX_TOKEN" in str(exc.value)
    assert "built" not in called


def test_serve_allows_routable_bind_with_token(monkeypatch):
    import backend.serve as serve

    seen = {}
    monkeypatch.setattr(serve, "HOST", "192.168.1.50")
    monkeypatch.setattr(serve, "API_TOKEN", TOKEN)
    monkeypatch.setattr(serve, "build_app", lambda: "APP")
    monkeypatch.setattr(serve.uvicorn, "run", lambda app, host, port: seen.update(host=host, app=app))
    serve.main()
    assert seen == {"host": "192.168.1.50", "app": "APP"}

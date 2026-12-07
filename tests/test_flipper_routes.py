"""Flipper operator routes: lease, CLI allowlist, text-only loot pulls.

Hardware-free: the Flipper is a scripted FakeTransport registered on a real
DeviceManager, so the lease and state machine are the production ones.
"""

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.devices.flipper import FlipperAdapter
from backend.devices.manager import DeviceManager
from backend.devices.transport import FakeTransport
from backend.models import DeviceKind, PowerStatus
from tests.test_app import FakeMonitor, _CLEAN_POWER

BAD_ORIGIN = "http://evil.example"


def _app(tmp_path, script):
    transport = FakeTransport(script)
    manager = DeviceManager()
    manager.register(DeviceKind.FLIPPER, lambda: transport)
    app = create_app(
        manager,
        FakeMonitor(),
        lambda: _CLEAN_POWER,
        tick_interval=0.01,
        flipper=FlipperAdapter(transport),
        loot_base=tmp_path / "loot",
    )
    return app, manager


def _client(app):
    return TestClient(app, base_url="http://localhost")


def test_info_route_returns_parsed_device_info(tmp_path):
    app, _ = _app(tmp_path, [("info device", ["hardware_model: Flipper Zero"])])
    with _client(app) as c:
        body = c.get("/api/flipper/info").json()
    assert body == {"info": {"hardware_model": "Flipper Zero"}}


def test_cmd_refuses_destructive_verb_with_400(tmp_path):
    app, _ = _app(tmp_path, [("storage remove /ext/x", ["gone"])])
    with _client(app) as c:
        r = c.post("/api/flipper/cmd", json={"line": "storage remove /ext/x"})
    assert r.status_code == 400 and r.json()["detail"] == "not_allowed"


def test_cmd_allowed_verb_returns_lines(tmp_path):
    app, _ = _app(tmp_path, [("power info", ["charge: 88"])])
    with _client(app) as c:
        r = c.post("/api/flipper/cmd", json={"line": "power info"})
    assert r.status_code == 200
    assert r.json() == {"lines": ["charge: 88"], "truncated": False}


def test_cmd_missing_line_is_400(tmp_path):
    app, _ = _app(tmp_path, [])
    with _client(app) as c:
        assert c.post("/api/flipper/cmd", json={}).status_code == 400


def test_pull_saves_text_under_loot_flipper(tmp_path):
    app, _ = _app(tmp_path, [("storage read /ext/nfc/card.nfc", ["Size: 9", "UID: 01"])])
    with _client(app) as c:
        r = c.post("/api/flipper/pull", json={"path": "/ext/nfc/card.nfc"})
    assert r.status_code == 200
    saved = r.json()["saved"]
    assert saved.startswith("flipper/") and saved.endswith(".txt")
    assert (tmp_path / "loot" / saved).read_text(encoding="utf-8") == "UID: 01\n"


def test_pull_binary_refused_and_nothing_written(tmp_path):
    app, _ = _app(tmp_path, [])
    with _client(app) as c:
        r = c.post("/api/flipper/pull", json={"path": "/ext/fap/app.fap"})
    assert r.status_code == 400
    assert not (tmp_path / "loot" / "flipper").exists()


def test_busy_device_returns_409(tmp_path):
    app, manager = _app(tmp_path, [("info device", ["hardware_model: x"])])
    lease = manager.acquire(DeviceKind.FLIPPER, "someone-else")
    try:
        with _client(app) as c:
            r = c.get("/api/flipper/info")
        assert r.status_code == 409 and r.json()["detail"] == "busy"
    finally:
        lease.__exit__(None, None, None)


def test_mutating_flipper_route_rejects_cross_site_origin(tmp_path):
    app, _ = _app(tmp_path, [("power info", ["x"])])
    with _client(app) as c:
        r = c.post("/api/flipper/cmd", json={"line": "power info"},
                   headers={"origin": BAD_ORIGIN})
    assert r.status_code == 403


def test_flipper_routes_absent_without_adapter(tmp_path):
    manager = DeviceManager()
    app = create_app(manager, FakeMonitor(), lambda: _CLEAN_POWER, tick_interval=0.01)
    with _client(app) as c:
        assert c.get("/api/flipper/info").status_code == 404


def test_launch_refused_while_disarmed_via_named_route(tmp_path):
    app, _ = _app(tmp_path, [("loader open Snake", ["started"])])
    with _client(app) as c:
        r = c.post("/api/flipper/launch", json={"app": "Snake"})
    assert r.status_code == 409 and r.json()["detail"] == "not_armed"


def test_launch_refused_while_disarmed_via_cmd_route(tmp_path):
    # /cmd must not be a back door around the ARMED gate for `loader open`.
    app, _ = _app(tmp_path, [("loader open Snake", ["started"])])
    with _client(app) as c:
        r = c.post("/api/flipper/cmd", json={"line": "loader open Snake"})
    assert r.status_code == 409 and r.json()["detail"] == "not_armed"


def test_loader_list_is_not_gated_by_arm(tmp_path):
    app, _ = _app(tmp_path, [("loader list", ["Snake"])])
    with _client(app) as c:
        r = c.post("/api/flipper/cmd", json={"line": "loader list"})
    assert r.status_code == 200 and r.json()["lines"] == ["Snake"]


def test_launch_proceeds_when_armed(tmp_path):
    app, manager = _app(tmp_path, [("loader open Snake", ["started"])])
    manager.armed.arm()
    with _client(app) as c:
        r = c.post("/api/flipper/launch", json={"app": "Snake"})
    assert r.status_code == 200 and r.json() == {"ok": True}


def test_embedded_newline_cannot_smuggle_second_command(tmp_path):
    # "power info" is allowlisted, but the newline would start a second command.
    app, _ = _app(tmp_path, [("power info\nstorage remove /ext/x", ["ok"])])
    with _client(app) as c:
        r = c.post("/api/flipper/cmd", json={"line": "power info\nstorage remove /ext/x"})
    assert r.status_code == 400 and r.json()["detail"] == "not_allowed"


@pytest.mark.parametrize("line", ["power\tinfo", "power info\x1b[0m", "power info\rx"])
def test_control_characters_refused(tmp_path, line):
    app, _ = _app(tmp_path, [])
    with _client(app) as c:
        r = c.post("/api/flipper/cmd", json={"line": line})
    assert r.status_code == 400

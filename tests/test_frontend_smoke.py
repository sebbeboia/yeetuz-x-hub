"""Task 9: frontend shell smoke test.

Serves the real ``frontend/`` directory through ``create_app`` (StaticFiles,
``html=True``) and asserts the dashboard shell is actually wired up: the page
loads, carries the YEETUZ-X brand, pulls in ``theme.css`` + ``app.js``, exposes
all six category-rail items, and contains the ``#live-monitor`` and
``#passive-scan`` containers the WebSocket feed drives.

This is a structural smoke test only — visual/touch correctness on the 5"
screen is verified on the Pi in Task 10. It deliberately points ``frontend_dir``
at the real directory so the shipped HTML (not a fixture) is what is checked.
"""

import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.devices.manager import DeviceManager
from backend.devices.transport import FakeTransport
from backend.models import DeviceKind, MonitorEvent, PowerStatus

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

# The six approved layout-B category rail items, plus Flipper console, TERM, GLOBE.
RAIL_ITEMS = ("WiFi", "Sub-GHz", "NFC/RFID", "Flipper", "HW", "Nett", "LAB", "TERM", "GLOBE")


class _FakeMonitor:
    async def tick(self) -> list[MonitorEvent]:
        return []

    def summary(self) -> dict:
        return {"aps": 0, "clients": 0, "rf_hits_60s": 0}


def _make_app():
    manager = DeviceManager()
    manager.register(DeviceKind.ESP, lambda: FakeTransport([]))
    return create_app(
        manager,
        _FakeMonitor(),
        lambda: PowerStatus(source="WALL", throttled=False, undervolt=False, flags=0),
        tick_interval=0.01,
        frontend_dir=FRONTEND_DIR,
    )


def _index_html() -> str:
    with TestClient(_make_app(), base_url="http://localhost") as client:
        resp = client.get("/")
    assert resp.status_code == 200
    return resp.text


def test_assets_are_served():
    # The backend must actually serve the referenced static assets, not just
    # mention them in the HTML.
    with TestClient(_make_app(), base_url="http://localhost") as client:
        for asset in ("/theme.css", "/app.js", "/boot.js"):
            assert client.get(asset).status_code == 200, f"not served: {asset}"


def test_index_served_and_branded():
    html = _index_html()
    assert "YEETUZ-X" in html


def test_index_references_theme_and_app():
    html = _index_html()
    assert "theme.css" in html
    assert "app.js" in html


def test_index_has_eight_rail_items():
    html = _index_html()
    # Exactly nine rail items (six layout-B + Flipper console + TERM + GLOBE).
    assert html.count('class="rail__item"') == 9
    for label in RAIL_ITEMS:
        assert label in html, f"missing category rail item: {label}"


def test_globe_overlay_is_wired():
    html = _index_html()
    assert 'data-category="globe"' in html
    assert 'id="globe-overlay"' in html
    assert 'id="globe-frame"' in html
    assert 'id="globe-close"' in html


def test_index_has_live_and_passive_containers():
    html = _index_html()
    assert 'id="live-monitor"' in html
    assert 'id="passive-scan"' in html


def test_rail_items_carry_device_status_dots():
    # FIX 3: every rail tile has a status indicator the device reducer drives.
    html = _index_html()
    assert html.count('class="rail__status"') == 9


def test_app_js_renders_device_state():
    # FIX 3: the dead state.devices field now drives real UI (rail greying).
    with TestClient(_make_app(), base_url="http://localhost") as client:
        app_js = client.get("/app.js").text
    assert "renderDevices" in app_js
    assert "rail__item--offline" in app_js
    assert "renderDevices(state.devices)" in app_js


def _app_js() -> str:
    with TestClient(_make_app(), base_url="http://localhost") as client:
        return client.get("/app.js").text


def _theme_css() -> str:
    with TestClient(_make_app(), base_url="http://localhost") as client:
        return client.get("/theme.css").text


# --- Task 7: 1024x600 three-column layout + persistent aside -----------------

def test_index_has_persistent_aside():
    # The 7" layout adds a persistent right-hand action panel; the narrow build
    # keeps the overlay (#drilldown) as a fallback.
    html = _index_html()
    assert 'id="aside"' in html
    assert 'id="aside-body"' in html
    assert 'id="drilldown"' in html  # overlay kept for the 800x480 fallback


def test_theme_has_three_column_grid_and_narrow_fallback():
    css = _theme_css()
    # A three-track grid (three values, including a minmax() aside track).
    assert "grid-template-columns: 172px 1fr minmax(" in css
    # The 800x480 (5") fallback hides the aside below 960px.
    assert "max-width: 959px" in css
    # The aside rules exist.
    assert ".aside" in css


def test_app_js_routes_by_viewport_width():
    # The panel is rendered into the aside when wide, the overlay when narrow.
    app_js = _app_js()
    assert "min-width: 960px" in app_js
    assert "panelTarget" in app_js


def test_attack_buttons_still_gated_after_layout_change():
    # The layout change must not drop the Plan-1 attack gate hook.
    app_js = _app_js()
    assert "action--attack" in app_js


# --- Task 8: WiFi source toggle, capture group, loot-gated crack ------------

def test_app_js_has_source_toggle_and_marauder_endpoints():
    app_js = _app_js()
    assert "src-toggle" in app_js
    assert "src-btn" in app_js
    assert "/api/marauder/" in app_js
    # The capture group's two endpoints (clientless PMKID + deauth handshake).
    assert "/api/marauder/pmkid" in app_js
    assert "/api/marauder/handshake" in app_js


def test_app_js_has_loot_gated_crack_control():
    app_js = _app_js()
    assert "/api/lab/crack" in app_js
    # The crack button is gated on the crackable count, not on radio presence.
    assert "crackable" in app_js


APP_JS = Path(__file__).resolve().parent.parent / "frontend" / "app.js"


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_reducer_tracks_crackable_count():
    # Pure-reducer assertions, run in node against the real app.js exports:
    #   initialState().crackable === 0
    #   a snapshot sets crackable
    #   a {"type":"wifi","crackable":n} frame updates it
    script = (
        "const m = require(process.argv[1]);"
        "const a = require('assert');"
        "a.strictEqual(m.initialState().crackable, 0);"
        "a.strictEqual("
        "  m.applyEvent(m.initialState(), {type:'snapshot', crackable:2,"
        "    armed:false, power:{}, summary:{}, devices:[]}).crackable, 2);"
        "const s = m.initialState();"
        "a.strictEqual(m.applyEvent(s, {type:'wifi', crackable:3}).crackable, 3);"
        "console.log('OK');"
    )
    out = subprocess.run(
        ["node", "-e", script, str(APP_JS)],
        capture_output=True, text=True, timeout=30,
    )
    assert out.returncode == 0, out.stderr
    assert "OK" in out.stdout


def test_wifi_drilldown_has_recon_and_scan():
    # Tapping WiFi opens a drill-down with an always-on RECON group whose Scan
    # control hits POST /api/wifi/scan and an AP-list container to render into.
    app_js = _app_js()
    assert "wifi-scan" in app_js, "missing WiFi scan control"
    assert "/api/wifi/scan" in app_js
    assert "wifi-aps" in app_js, "missing AP-list container"
    # Status + Loot recon actions are wired too.
    assert "/api/wifi/status" in app_js
    assert "/api/wifi/loot" in app_js


def test_wifi_drilldown_attack_buttons_are_gated():
    # Attack buttons MUST carry the action--attack class the Plan-1 gate targets,
    # so they disable whenever !(connected && armed). Each POSTs its endpoint.
    app_js = _app_js()
    assert "action--attack" in app_js, "attack buttons not tagged for gating"
    for endpoint in ("/api/wifi/deauth", "/api/wifi/beacon", "/api/wifi/evil", "/api/wifi/sniff"):
        assert endpoint in app_js, f"missing attack endpoint wiring: {endpoint}"
    # The Plan-1 gate selects .action--attack and disables when disconnected/disarmed.
    assert ".action--attack" in app_js


def test_wifi_drilldown_select_and_stop():
    # Selecting AP rows POSTs chosen indices; Stop is a reachable safety release.
    app_js = _app_js()
    assert "/api/wifi/select" in app_js
    assert "/api/wifi/stop" in app_js


def test_wifi_drilldown_loot_view_with_clear():
    # A loot view lists credential lines with an explicit Clear control that is
    # the ONLY clearer (POST /api/wifi/loot/clear), distinct from viewing loot.
    app_js = _app_js()
    assert "wifi-loot-clear" in app_js, "missing loot Clear control"
    assert "/api/wifi/loot/clear" in app_js


def test_wifi_callers_treat_non_ok_as_error():
    # Success MUST be gated on the HTTP status, not merely the absence of an
    # {"error":...} body — otherwise a 403 ({"detail":...}) or a 500 with a
    # non-JSON body slips through as success (shows "ok", wipes the AP list).
    app_js = _app_js()
    # wifiFetch exposes the HTTP status...
    assert "status: r.status" in app_js
    # ...and the callers guard on a non-ok response before acting.
    assert "wifiFailed" in app_js
    assert "!res.ok" in app_js or "res.ok" in app_js
    # The generic non-structured failure message exists.
    assert "request failed" in app_js


def test_wifi_drilldown_renders_device_fields_safely():
    # Device-supplied AP/loot text must go in via textContent, never an
    # innerHTML assignment/read (the XSS sink).
    app_js = _app_js()
    assert ".innerHTML" not in app_js, "innerHTML is an XSS risk for device fields"
    assert "textContent" in app_js

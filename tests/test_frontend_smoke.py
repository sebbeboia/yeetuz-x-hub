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

from pathlib import Path

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.devices.manager import DeviceManager
from backend.devices.transport import FakeTransport
from backend.models import DeviceKind, MonitorEvent, PowerStatus

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

# The six approved layout-B category rail items (verbatim labels).
RAIL_ITEMS = ("WiFi", "Sub-GHz", "NFC/RFID", "HW", "Nett", "LAB")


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


def test_index_has_six_rail_items():
    html = _index_html()
    # Exactly six rail items (count the class, not fragile substrings).
    assert html.count('class="rail__item"') == 6
    for label in RAIL_ITEMS:
        assert label in html, f"missing category rail item: {label}"


def test_index_has_live_and_passive_containers():
    html = _index_html()
    assert 'id="live-monitor"' in html
    assert 'id="passive-scan"' in html


def test_rail_items_carry_device_status_dots():
    # FIX 3: every rail tile has a status indicator the device reducer drives.
    html = _index_html()
    assert html.count('class="rail__status"') == 6


def test_app_js_renders_device_state():
    # FIX 3: the dead state.devices field now drives real UI (rail greying).
    with TestClient(_make_app(), base_url="http://localhost") as client:
        app_js = client.get("/app.js").text
    assert "renderDevices" in app_js
    assert "rail__item--offline" in app_js
    assert "renderDevices(state.devices)" in app_js

"""Plan 4a: the ORBITAL // RECON globe is served under /orbital when present.

The baked page (``orbital/index.html``) is generated on the dev host and copied
to the Pi, so the directory is git-ignored and may be absent. Serving must be
conditional, the same as the frontend mount, so a missing dir cannot break boot.
"""

from pathlib import Path

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.devices.manager import DeviceManager
from backend.models import PowerStatus

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


class _FakeMonitor:
    async def tick(self):
        return []

    def summary(self) -> dict:
        return {"aps": 0, "clients": 0, "rf_hits_60s": 0}


def _app(orbital_dir: Path):
    return create_app(
        DeviceManager(),
        _FakeMonitor(),
        lambda: PowerStatus(source="WALL", throttled=False, undervolt=False, flags=0),
        tick_interval=0.01,
        frontend_dir=FRONTEND_DIR,
        orbital_dir=orbital_dir,
    )


def test_orbital_page_served_when_dir_exists(tmp_path):
    orbital = tmp_path / "orbital"
    orbital.mkdir()
    (orbital / "index.html").write_text("<html>GLOBE-MARKER</html>")
    with TestClient(_app(orbital), base_url="http://localhost") as client:
        resp = client.get("/orbital/index.html")
    assert resp.status_code == 200
    assert "GLOBE-MARKER" in resp.text


def test_orbital_not_mounted_when_dir_missing(tmp_path):
    missing = tmp_path / "nope"
    with TestClient(_app(missing), base_url="http://localhost") as client:
        resp = client.get("/orbital/index.html")
        # The dashboard still boots and serves its own shell.
        assert client.get("/").status_code == 200
    assert resp.status_code == 404

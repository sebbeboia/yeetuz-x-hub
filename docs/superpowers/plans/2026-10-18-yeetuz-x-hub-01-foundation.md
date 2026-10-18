# YEETUZ-X Hub — Plan 1: Foundation & Live Shell

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Raspberry Pi 5 that boots straight into the YEETUZ-X touch dashboard, detects the Flipper/ESP/Pico over USB, and shows a live monitor + passive-scan feed — with the device-arbitration and armed-safety framework in place for later attack plans to build on.

**Architecture:** A Python/FastAPI backend owns all device I/O through a `DeviceManager` (serial transport, per-device locks, global armed state) and pushes state to the browser over a WebSocket. A single-page web app in the YEETUZ-X lime theme renders the dashboard and runs full-screen in Chromium kiosk, started by systemd at boot. Pure logic is TDD'd with a fake serial transport on the dev host (Kali); hardware-dependent steps (DSI display, kiosk, real serial) are verified on the Pi.

**Tech Stack:** Raspberry Pi OS 64-bit (Bookworm), Python 3.11, FastAPI + uvicorn, pyserial, pytest (+ pytest-asyncio, httpx), vanilla HTML/CSS/JS, Chromium kiosk, systemd, Plymouth.

**Spec:** `docs/superpowers/specs/2026-10-18-yeetuz-x-hub-design.md`

## Global Constraints

- OS: Raspberry Pi OS **64-bit (Bookworm)**; Python **3.11**.
- Display: Waveshare **5" DSI**, **800×480**, touch; touch-first, large tap targets.
- Backend: **FastAPI + uvicorn**, device I/O via **pyserial**; fully **local/offline**, no cloud.
- Frontend: single-page web app in the **YEETUZ-X lime "operator" theme** (reuse the existing design tokens), rendered in **Chromium kiosk** at boot.
- All three satellites connect **independently to the Pi's USB** — no GPIO chaining.
- **Armed** = global master safety: no TX/attack while disarmed; disarming aborts in-flight TX; destructive actions also need a per-fire confirm. Monitor/passive scan are read-only and run regardless.
- **Device arbitration:** a foreground job suspends that device's contribution to the live monitor, then resumes it; a device can hold only one foreground job at a time.
- **No BLE in v1.** WiFi handshake capture/crack is **out of v1**.
- Autostart as a **systemd service**; kiosk autostart at boot.
- Loot path: `~/yeetuz-x-hub/loot/<category>/<timestamp>-<label>/`.

## Review Focus

- **Satellite unplugged / USB reset mid-session:** manager detects the disconnect, releases any held lock, marks the device `DISCONNECTED`, and the WebSocket keeps serving — no crash, no wedged lock. → Task 3.
- **Garbled / wrong-mode serial output** (ESP sitting in web-UI mode, Flipper at a boot prompt): adapter reads time out and the device is marked `UNAVAILABLE` instead of hanging. → Tasks 5, 6.
- **DISARM pressed during an in-flight action:** the action is aborted, the lock released, and the device's monitor lane resumes. → Task 3.
- **Two foreground jobs contend for one device:** the second acquire is rejected while the first holds the lock (no concurrent use). → Task 3.
- **Undervoltage / brownout on the power bank:** the power indicator reflects the Pi's throttle flag and the service keeps running. → Task 4.

---

### Task 1: Project scaffolding, models, and test harness

**Files:**
- Create: `backend/__init__.py`, `backend/models.py`
- Create: `pyproject.toml`, `requirements.txt`, `pytest.ini`
- Create: `loot/.gitkeep`
- Test: `tests/test_models.py`

**Interfaces:**
- Produces: dataclasses in `backend/models.py`:
  - `DeviceKind` (Enum): `FLIPPER`, `ESP`, `PICO`.
  - `DeviceState` (Enum): `DISCONNECTED`, `UNAVAILABLE`, `READY`, `BUSY`.
  - `DeviceStatus(kind: DeviceKind, port: str | None, state: DeviceState, firmware: str | None)`.
  - `ApSighting(ssid: str, bssid: str, channel: int, rssi: int, enc: str, clients: int)`.
  - `MonitorEvent(source: DeviceKind, kind: str, label: str, detail: str, ts: float)`.
  - `PowerStatus(source: str, throttled: bool, undervolt: bool, flags: int)` where `source` is `"WALL"` or `"PACK"`.

- [ ] **Step 1: Write the failing test** — `tests/test_models.py`

```python
def test_devicestatus_defaults_and_roundtrip():
    s = DeviceStatus(kind=DeviceKind.FLIPPER, port=None, state=DeviceState.DISCONNECTED, firmware=None)
    assert s.kind is DeviceKind.FLIPPER and s.state is DeviceState.DISCONNECTED
    assert asdict(s)["kind"] == "FLIPPER"  # serializes via to_dict()

def test_apsighting_fields():
    ap = ApSighting(ssid="TestNet-C", bssid="aa:bb:cc:dd:ee:ff", channel=36, rssi=-42, enc="WPA2", clients=3)
    assert ap.channel == 36 and ap.rssi == -42
```

- [ ] **Step 2: Run test to verify it fails** — `pytest tests/test_models.py -v` → FAIL (module/classes undefined).
- [ ] **Step 3: Implement the dataclasses and a `to_dict()`/`asdict` helper** in `backend/models.py`. Enums serialize to their `.name`. Add `pyproject.toml`/`requirements.txt` (fastapi, uvicorn[standard], pyserial, pytest, pytest-asyncio, httpx) and `pytest.ini` (`asyncio_mode = auto`).
- [ ] **Step 4: Run test to verify it passes** — `pytest tests/test_models.py -v` → PASS.
- [ ] **Step 5: Commit** — `feat: project scaffolding and core models`.

---

### Task 2: Serial transport (real + fake)

**Files:**
- Create: `backend/devices/__init__.py`, `backend/devices/transport.py`
- Test: `tests/devices/test_transport.py`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `class Transport(Protocol)` with `write_line(s: str) -> None`, `read_line(timeout: float) -> str | None` (returns `None` on timeout), `close() -> None`, property `is_open: bool`.
  - `SerialTransport(port: str, baud: int = 115200)` — pyserial-backed, implements `Transport`.
  - `FakeTransport(scripted: list[tuple[str, list[str]]])` — maps a written line (or `""` for unsolicited) to the lines it will emit on subsequent reads; raises `TransportGone` to simulate unplug.
  - `class TransportGone(Exception)`.

- [ ] **Step 1: Write the failing test** — `tests/devices/test_transport.py`

```python
def test_fake_transport_scripts_responses():
    t = FakeTransport([("info", ["model: flipper", "fw: 1.0"])])
    t.write_line("info")
    assert t.read_line(0.1) == "model: flipper"
    assert t.read_line(0.1) == "fw: 1.0"
    assert t.read_line(0.1) is None  # drained -> timeout

def test_fake_transport_gone_raises():
    t = FakeTransport([]); t.die()
    with pytest.raises(TransportGone):
        t.write_line("x")
```

- [ ] **Step 2: Run test to verify it fails** — expected FAIL (undefined).
- [ ] **Step 3: Implement `transport.py`.** `FakeTransport` holds a response queue; `die()` flips a flag so reads/writes raise `TransportGone`. `SerialTransport` wraps `serial.Serial`, translating `serial.SerialException` to `TransportGone`.
- [ ] **Step 4: Run test to verify it passes.**
- [ ] **Step 5: Commit** — `feat: serial transport with fake for tests`.

---

### Task 3: Device manager — registry, per-device lock, armed state

**Files:**
- Create: `backend/devices/manager.py`
- Test: `tests/devices/test_manager.py`

**Interfaces:**
- Consumes: `Transport`, `TransportGone` (Task 2); `DeviceKind`, `DeviceState`, `DeviceStatus` (Task 1).
- Produces:
  - `class ArmedState` with `armed: bool`, `arm()`, `disarm()` (disarm triggers registered abort callbacks), `on_disarm(cb: Callable[[], None])`.
  - `class DeviceManager`:
    - `register(kind, transport_factory: Callable[[], Transport])`.
    - `status(kind) -> DeviceStatus`, `all_status() -> list[DeviceStatus]`.
    - `acquire(kind, job: str) -> Lease` — raises `DeviceBusy` if already held; marks device `BUSY`; a context manager whose exit releases and restores `READY`.
    - `on_disconnect(kind)` — called by adapters on `TransportGone`; releases lock, sets `DISCONNECTED`.
    - `require_armed()` — raises `NotArmed` if disarmed (called by TX actions).
  - Exceptions `DeviceBusy`, `NotArmed`.

- [ ] **Step 1: Write the failing tests** — `tests/devices/test_manager.py`

```python
def test_acquire_blocks_second_job():
    m = DeviceManager(); m.register(DeviceKind.ESP, fake_ready_factory)
    with m.acquire(DeviceKind.ESP, "deauth"):
        assert m.status(DeviceKind.ESP).state is DeviceState.BUSY
        with pytest.raises(DeviceBusy):
            m.acquire(DeviceKind.ESP, "scan")
    assert m.status(DeviceKind.ESP).state is DeviceState.READY  # released

def test_disconnect_releases_lock_and_marks_state():
    m = DeviceManager(); m.register(DeviceKind.ESP, fake_ready_factory)
    lease = m.acquire(DeviceKind.ESP, "deauth").__enter__()
    m.on_disconnect(DeviceKind.ESP)
    assert m.status(DeviceKind.ESP).state is DeviceState.DISCONNECTED
    # lock is free again:
    m.register(DeviceKind.ESP, fake_ready_factory)
    with m.acquire(DeviceKind.ESP, "scan"):
        pass

def test_require_armed_and_disarm_aborts():
    m = DeviceManager(); armed = m.armed
    aborted = []
    armed.on_disarm(lambda: aborted.append(True))
    with pytest.raises(NotArmed):
        m.require_armed()
    armed.arm(); m.require_armed()  # no raise
    armed.disarm()
    assert aborted == [True]
```

- [ ] **Step 2: Run tests to verify they fail.**
- [ ] **Step 3: Implement `manager.py`.** Lock is a per-kind re-entrancy-free flag; `acquire` returns a `Lease` context manager. `DeviceManager` owns an `ArmedState` as `.armed`. Disconnect clears the flag and records state. No real I/O here — transports come from the injected factory.
- [ ] **Step 4: Run tests to verify they pass.**
- [ ] **Step 5: Commit** — `feat: device manager with locks and armed-state safety`.

---

### Task 4: Power/health status

**Files:**
- Create: `backend/status.py`
- Test: `tests/test_status.py`

**Interfaces:**
- Consumes: `PowerStatus` (Task 1).
- Produces: `read_power(get_throttled: Callable[[], int] = _vcgencmd_throttled, source: str = "WALL") -> PowerStatus` — decodes the Pi's `get_throttled` bitmask (bit 0 = under-voltage now, bit 2 = currently throttled) into `PowerStatus`. `source` is injected ("WALL"/"PACK").

- [ ] **Step 1: Write the failing test** — `tests/test_status.py`

```python
def test_undervoltage_bit_detected():
    ps = read_power(get_throttled=lambda: 0x1, source="PACK")
    assert ps.undervolt is True and ps.source == "PACK"

def test_clean_power():
    ps = read_power(get_throttled=lambda: 0x0)
    assert ps.undervolt is False and ps.throttled is False
```

- [ ] **Step 2: Run test to verify it fails.**
- [ ] **Step 3: Implement `status.py`.** `_vcgencmd_throttled()` shells `vcgencmd get_throttled` and parses `throttled=0x...`; on any error returns `0`. Decode bits per spec.
- [ ] **Step 4: Run test to verify it passes.**
- [ ] **Step 5: Commit** — `feat: power/throttle health readout`.

---

### Task 5: Flipper adapter (detect / info / storage list)

**Files:**
- Create: `backend/devices/flipper.py`
- Test: `tests/devices/test_flipper.py`

**Interfaces:**
- Consumes: `Transport`, `TransportGone` (Task 2); `DeviceManager` (Task 3).
- Produces: `class FlipperAdapter(transport: Transport)` with
  - `probe() -> str | None` — sends `\r`, reads banner/prompt; returns firmware string or `None` if not a Flipper / times out.
  - `info() -> dict` — runs `info device` via CLI, parses `key: value` lines.
  - `list_dir(path: str) -> list[str]` — runs `storage list <path>`, parses entries.
  - All reads use a bounded timeout; on `TransportGone` the adapter re-raises so the manager can mark `DISCONNECTED`.

- [ ] **Step 1: Write the failing tests** — using `FakeTransport` with recorded Flipper CLI output.

```python
def test_probe_returns_firmware():
    t = FakeTransport([("", ["Flipper Device CLI", "fw: 1.0.1"])])
    assert FlipperAdapter(t).probe() == "1.0.1"

def test_list_dir_parses_entries():
    t = FakeTransport([("storage list /ext/nfc", ["[D] saved", "[F] card.nfc 512"])])
    assert FlipperAdapter(t).list_dir("/ext/nfc") == ["saved/", "card.nfc"]

def test_timeout_marks_unavailable():
    t = FakeTransport([])  # never answers
    assert FlipperAdapter(t).probe() is None
```

- [ ] **Step 2: Run tests to verify they fail.**
- [ ] **Step 3: Implement `flipper.py`** parsing the Flipper CLI line formats above.
- [ ] **Step 4: Run tests to verify they pass.**
- [ ] **Step 5: Commit** — `feat: flipper adapter (probe/info/storage)`.

---

### Task 6: ESP adapter (recon: scan / sniff parse)

**Files:**
- Create: `backend/devices/esp.py`
- Test: `tests/devices/test_esp.py`

**Interfaces:**
- Consumes: `Transport`, `TransportGone` (Task 2); `ApSighting` (Task 1).
- Produces: `class EspAdapter(transport: Transport)` with
  - `probe() -> str | None` — detects the pentool firmware banner over serial; `None` on timeout/garble.
  - `scan() -> list[ApSighting]` — issues the existing recon command and parses the AP table into `ApSighting`s. (Uses the firmware's existing serial recon output; attack commands are Plan 2.)
  - Reads are bounded; garbled/non-matching lines are skipped, not fatal.

- [ ] **Step 1: Write the failing tests** — recorded ESP serial output.

```python
def test_scan_parses_ap_table():
    lines = ["AP 0 | TestNet-C | aa:bb:cc:dd:ee:ff | ch36 | -42 | WPA2 | 3"]
    t = FakeTransport([("scan", lines)])
    aps = EspAdapter(t).scan()
    assert aps[0].ssid == "TestNet-C" and aps[0].channel == 36 and aps[0].clients == 3

def test_garbled_line_skipped():
    t = FakeTransport([("scan", ["<<<web-ui-mode>>>", "garbage"])])
    assert EspAdapter(t).scan() == []
```

- [ ] **Step 2: Run tests to verify they fail.**
- [ ] **Step 3: Implement `esp.py`.** Confirm the exact recon command/format against `~/esp8266-pentool/esp8266-pentool.ino` (`sel`/`survey`/`sniff` parser) and match the real output; adjust the test's recorded lines to the firmware's actual format if it differs.
- [ ] **Step 4: Run tests to verify they pass.**
- [ ] **Step 5: Commit** — `feat: esp adapter (recon scan parse)`.

---

### Task 7: Live monitor aggregator

**Files:**
- Create: `backend/monitor.py`
- Test: `tests/test_monitor.py`

**Interfaces:**
- Consumes: `DeviceManager` (Task 3), `FlipperAdapter` (Task 5), `EspAdapter` (Task 6), `MonitorEvent`/`ApSighting` (Task 1).
- Produces: `class LiveMonitor(manager, esp, flipper)` with
  - `async def tick() -> list[MonitorEvent]` — one ambient sweep: for each device that is `READY` (not `BUSY`), poll its passive source and emit events (ESP → AP sightings; Flipper → connection/status; USB status for all). A device that is `BUSY` is **skipped** (its lane is paused) and a `kind="paused"` event is emitted for it.
  - `summary() -> dict` — counts for the passive-scan box (e.g. `{"aps": 23, "clients": 11, "rf_hits_60s": 3}`).

- [ ] **Step 1: Write the failing tests**

```python
async def test_tick_skips_busy_device():
    # ESP acquired by a job -> its lane is paused, not scanned
    m.acquire(DeviceKind.ESP, "deauth").__enter__()
    events = await LiveMonitor(m, esp, flipper).tick()
    assert any(e.source is DeviceKind.ESP and e.kind == "paused" for e in events)
    assert not any(e.kind == "ap" for e in events)

async def test_tick_emits_ap_events_when_ready():
    events = await LiveMonitor(m, esp_with_two_aps, flipper).tick()
    assert sum(e.kind == "ap" for e in events) == 2
```

- [ ] **Step 2: Run tests to verify they fail.**
- [ ] **Step 3: Implement `monitor.py`** honoring the arbitration rule (skip `BUSY`).
- [ ] **Step 4: Run tests to verify they pass.**
- [ ] **Step 5: Commit** — `feat: live monitor aggregator with arbitration-aware pausing`.

---

### Task 8: FastAPI app + WebSocket live channel + REST status

**Files:**
- Create: `backend/app.py`
- Create: `backend/serve.py` (uvicorn entrypoint)
- Test: `tests/test_app.py`

**Interfaces:**
- Consumes: everything above.
- Produces:
  - `GET /api/status` → `{"devices": [...], "power": {...}, "summary": {...}}` (JSON of statuses).
  - `POST /api/arm` / `POST /api/disarm` → toggles `ArmedState`; returns `{"armed": bool}`.
  - `WS /ws` → on connect sends a full status snapshot, then streams `MonitorEvent` batches each monitor tick and device-status changes.
  - Static mount of `frontend/` at `/`.
  - `create_app(manager, monitor, power_source) -> FastAPI` (factory so tests inject fakes).

- [ ] **Step 1: Write the failing tests** — httpx + FastAPI test client.

```python
async def test_status_endpoint_shape():
    app = create_app(fake_manager, fake_monitor, lambda: clean_power)
    r = await client.get("/api/status")
    body = r.json()
    assert "devices" in body and "power" in body and "summary" in body

async def test_arm_disarm_toggles():
    assert (await client.post("/api/arm")).json() == {"armed": True}
    assert (await client.post("/api/disarm")).json() == {"armed": False}

async def test_ws_sends_snapshot_then_events():
    async with client.websocket_connect("/ws") as ws:
        snap = await ws.receive_json()
        assert snap["type"] == "snapshot"
        evt = await ws.receive_json()
        assert evt["type"] == "events"
```

- [ ] **Step 2: Run tests to verify they fail.**
- [ ] **Step 3: Implement `app.py`** with the factory, routes, and a background task that calls `monitor.tick()` on an interval and broadcasts. `serve.py` wires real `DeviceManager`/adapters/`LiveMonitor` and runs uvicorn on `127.0.0.1:8080`.
- [ ] **Step 4: Run tests to verify they pass.**
- [ ] **Step 5: Commit** — `feat: FastAPI app, REST status, armed toggle, live WebSocket`.

---

### Task 9: GUI shell — boot animation + dashboard (layout B) + live/passive panels

**Files:**
- Create: `frontend/index.html`, `frontend/theme.css`, `frontend/app.js`, `frontend/boot.js`
- Test: `tests/test_frontend_smoke.py`

**Interfaces:**
- Consumes: `/ws`, `/api/status`, `/api/arm`, `/api/disarm` (Task 8).
- Produces: the approved **layout B** at 800×480 — top bar (brand, ARMED toggle, clock, WALL/PACK + power-health), left category rail (WiFi, Sub-GHz, NFC/RFID, HW, Nett, LAB), large central live monitor, small passive-scan box beneath. Categories open a drill-down placeholder panel (actions wired in Plans 2–5). YEETUZ-X lime theme via `theme.css` tokens. `boot.js` plays the YEETUZ-X intro, then reveals the dashboard. `app.js` holds a small state reducer `applyEvent(state, event) -> state` driving the DOM.

- [ ] **Step 1: Write the failing smoke test** — `tests/test_frontend_smoke.py`: serve `frontend/` via the app and assert `GET /` returns 200, contains `YEETUZ-X`, references `theme.css` and `app.js`, and that `index.html` has the six rail items and the `#live-monitor` / `#passive-scan` containers.
- [ ] **Step 2: Run test to verify it fails.**
- [ ] **Step 3: Implement the frontend.** Reuse the YEETUZ-X lime tokens (pull the operator-theme token values). Match the approved mockup structure; wire the WebSocket to `applyEvent`; the ARMED toggle calls `/api/arm`//`/api/disarm` and visibly gates attack buttons (greyed when disarmed). Keep tap targets large for 800×480.
- [ ] **Step 4: Run test to verify it passes.** (Visual/touch correctness is verified on the Pi in Task 10.)
- [ ] **Step 5: Commit** — `feat: YEETUZ-X dashboard shell with live monitor and armed toggle`.

---

### Task 10: Provisioning — SD-flash guide, installer, DSI, kiosk, systemd, Plymouth

**Files:**
- Create: `provision/FLASH-SD.md`, `provision/install.sh`, `provision/yeetuz-x-hub.service`, `provision/kiosk.sh`, `provision/config-dsi.snippet`, `provision/plymouth/` (theme), `README.md`
- Test: `tests/test_install_shellcheck.py` (dev-host) + on-Pi manual verification checklist.

**Interfaces:**
- Consumes: the built backend/frontend.
- Produces: a one-command install on the Pi and a boot-to-kiosk experience.

- [ ] **Step 1: Write `provision/FLASH-SD.md`** — exact Raspberry Pi Imager steps: image = Raspberry Pi OS (64-bit, Bookworm); in Imager settings set **hostname**, **enable SSH (key)**, **WiFi + locale**; the one physical step the user performs. Record the hostname/IP + SSH user here once known.
- [ ] **Step 2: Write the failing dev-host test** — `tests/test_install_shellcheck.py`: asserts `shellcheck provision/install.sh provision/kiosk.sh` exits 0 and that `yeetuz-x-hub.service` contains `ExecStart=` pointing at `serve.py` and `WantedBy=graphical.target`.
- [ ] **Step 3: Run it to verify it fails** (script not written / shellcheck errors).
- [ ] **Step 4: Implement provisioning.** `install.sh`: apt deps (python3-venv, chromium-browser, plymouth, shellcheck, nmap, libnfc-bin, aircrack-ng, hcxtools — tools used by later plans), create venv + `pip install -r requirements.txt`, append `config-dsi.snippet` to `/boot/firmware/config.txt` for the Waveshare DSI overlay (exact overlay confirmed against the panel model), install the Plymouth YEETUZ-X theme, install + enable `yeetuz-x-hub.service`, install `kiosk.sh` autostart launching `chromium-browser --kiosk --app=http://127.0.0.1:8080`. `kiosk.sh` waits for the backend health endpoint before launching.
- [ ] **Step 5: Run the dev-host test to verify it passes.**
- [ ] **Step 6: Deploy + on-Pi verification.** Over SSH to the flashed Pi: `git clone`/`rsync` the repo, run `install.sh`, reboot. Verify against the checklist in `README.md`: (a) Plymouth YEETUZ-X splash shows on boot; (b) dashboard appears full-screen on the 5" DSI, touch works and is correctly rotated; (c) plugging in Flipper/ESP/Pico flips their rail status to READY within a few seconds; (d) unplugging one marks it DISCONNECTED without crashing; (e) ARMED toggle works; (f) passive-scan box populates from the ESP.
- [ ] **Step 7: Commit** — `feat: provisioning (SD guide, installer, DSI, kiosk, systemd, plymouth)`.

---

## Self-Review

**Spec coverage (§ of design doc → task):** boot animation + dashboard layout B (§2) → T9/T10; live monitor + passive scan + arbitration (§2, §6) → T7; armed state (§6) → T3/T9; device roles over USB-serial (§1, §6) → T5/T6 (Flipper/ESP; Pico adapter stubbed, full in Plan 4); loot folders (§2) → T1 scaffolds `loot/`, populated by later plans; power indicator (§5) → T4/T9; stack/systemd/kiosk/DSI/Plymouth (§6) → T10; non-goals (headless boot-to-app, no cloud, no GPIO chaining) → honored by T8/T10. **Deferred by design to later plans:** all attack/scan/crack/flash *actions* (WiFi, Sub-GHz, NFC/RFID, HW tools, nmap, LAB) — this plan builds the frame they plug into. No spec requirement for v1 is left without a home across Plans 1–5.

**Step scan:** each step names one test (with assertions) or one signature to implement; code blocks are test assertions only, no implementation bodies the signatures already determine.

**Type consistency:** `DeviceKind`/`DeviceState`/`DeviceStatus`/`ApSighting`/`MonitorEvent`/`PowerStatus` defined in T1 and used unchanged in T3–T9; `Transport`/`TransportGone` from T2 used in T3/T5/T6; `DeviceManager.acquire/status/require_armed` consumed consistently by T7/T8.

**Review Focus:** all five items have an owning task with a test (unplug → T3 `test_disconnect_releases_lock_and_marks_state`; garble/timeout → T5 `test_timeout_marks_unavailable`, T6 `test_garbled_line_skipped`; disarm-aborts → T3 `test_require_armed_and_disarm_aborts`; two-job contention → T3 `test_acquire_blocks_second_job`; undervoltage → T4 `test_undervoltage_bit_detected`).

**Proportion:** plan is in the range of the spec; code blocks are confined to test assertions and interface signatures.

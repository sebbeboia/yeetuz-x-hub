# YEETUZ-X Hub — Plan 3: 7" layout + ESP32 Marauder Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move the dashboard to a 7" 1024×600 panel with a persistent per-category action panel (no more monitor-covering overlay), and add the ESP32 Marauder as a second WiFi radio under the WiFi tile — unlocking handshake/PMKID capture and, with it, the LAB WPA-crack feature that shipped disabled in v1.

**Architecture:** A delta on the merged foundation + WiFi plans. Backend gains a `DeviceKind.MARAUDER`, a `MarauderAdapter` (serial CLI, ported from the user's own `marauder_core`), a `MarauderService` (same armed+lease gating as `WifiService`), monitor wiring so the Marauder feeds the live monitor in parallel with the ESP8266, and `/api/marauder/*` routes plus a loot-gated `/api/lab/crack`. Frontend widens the grid from 2 to 3 columns, renders the category controls into a fixed right panel (falling back to the existing overlay below 960px), and adds the ESP8266↔Marauder source toggle, the capture group, and the crack button driven by real loot. The two radios are disambiguated on USB by a firmware probe, since they can share a VID:PID.

**Tech Stack:** Python 3.11 / FastAPI (existing backend); vanilla JS/CSS (existing frontend, no build step); ESP32 Marauder v6 over USB-serial. Protocol + parsers ported from `~/headless-marauder-gui/marauder_core/`. Builds on Plan 1 (foundation) and Plan 2 (WiFi/ESP8266).

**Spec:** `docs/superpowers/specs/2026-11-16-yeetuz-x-hub-7inch-marauder-design.md` (a delta on `2026-10-18-yeetuz-x-hub-design.md`).

## Global Constraints

- Python 3.11-compatible; backend in `backend/`, tests in `tests/`, run via `.venv/bin/python -m pytest -q`. Fully local/offline, no new network deps.
- **Marauder serial protocol (authoritative — ported from the user's own `~/headless-marauder-gui/marauder_core/commands.py` + `parsing.py`, which track the ESP32 Marauder CLI):**
  - Commands are `\n`-terminated. **There is NO `OK`/`ERR` handshake** — the device streams human-readable lines until `stopscan` (`stopscan -f` to force). Liveness is NOT `ping`/`PONG` (that is the ESP8266 pentool).
  - Scan: `scanap` streams `RSSI: -57 Ch: 3 BSSID: 02:00:00:00:00:01 ESSID: TestNet-A Beacon: 12`; `list -a` dumps `[0][CH:5] TestNet-B -54`; `list -c` dumps the same shape for stations. `select -a <csv|all>` selects by the list index.
  - Attacks: `attack -t deauth` (`-c` = selected clients), `attack -t beacon -l|-r|-a`, `attack -t probe`, `attack -t rickroll`, `evilportal -c start -w <html>`.
  - Capture: `settings -s SavePCAP enable`, then `sniffpmkid` (`-c <ch>`, `-d` = deauth-to-force-handshake, `-l` = targeted) → writes a `.pcap` to the Marauder's own SD card.
  - Housekeeping: `stopscan [-f]`, `channel [-s <n>]`, `gpsdata`, `wardrive [-s]`, `packetcount`/`sigmon`, `ls <dir>`.
  - **Value sanitization (safety):** every UI-supplied value (SSID, html filename, MAC, channel) has all C0 control chars + DEL replaced with a space before it reaches the serial line, because the Marauder treats `\n` as a command separator (port `_sanitize_value` verbatim). The AP/station line regexes (`_SCAN_RE`, `_LIST_RE`, including the trailing-`Beacon:` handling) are ported verbatim from `parsing.py`.
- **ARMED is enforced server-side (mirrors Plan 2).** require_armed + MARAUDER lease: `attack -t deauth|beacon|probe|rickroll`, `evilportal`, and **handshake capture** (`sniffpmkid -d`, which transmits deauth). Lease but NOT armed (device-occupying recon, no TX): `scanap`/`list`, **clientless PMKID** (`sniffpmkid` without `-d`), `wardrive`, `packetcount`/`sigmon`. Ungated + no lease: `stopscan` (safety release).
- **USB identity:** the ESP8266 and ESP32 Marauder can share a USB-serial VID:PID (both are often CP2102 `10c4:ea60`), so ports are disambiguated by a **firmware probe**, never by VID:PID or `ttyUSBn` order: a port answering the ESP pentool `ping`→`PONG` is the ESP; a port whose `channel`/`help` output is Marauder-shaped is the Marauder.
- **Capture → crack:** the Marauder writes `.pcap` to its own SD. Pulling it to the Pi over serial is **best-effort** (serial file transfer is flaky; the SD-card-reader path stays the reliable operator fallback). A `.pcap` reaching `loot/wifi/<UTC ts>-<label>/` is converted to `hc22000` via `hcxpcapngtool` when present. LAB "Crack WPA" is enabled **iff ≥1 `.hc22000` exists under `loot/wifi/`** — never merely because the Marauder is connected.
- **Display:** primary target 1024×600 landscape. At viewport width ≥ 960px the persistent right **aside** is shown; below it the aside is hidden and the category controls fall back to the existing overlay drill-down, so the 800×480 (5") build does not regress.
- ESP8266 keeps `/api/wifi/*` unchanged; the Marauder gets `/api/marauder/*`. Both are 2.4 GHz WiFi radios under the single **WiFi** rail tile, and both feed the LiveMonitor.
- Same-origin + TrustedHost protections from Plan 1 apply to every new route; new state-changing POSTs use the existing `require_origin` dependency. Blocking serial I/O runs in a worker thread (`asyncio.to_thread`) so it never stalls the monitor loop.

## Review Focus

- **Handshake capture (TX) while DISARMED** → `/api/marauder/handshake` returns 409 `{"error":"not_armed"}` and the Marauder is never commanded to deauth. → Task 3 + Task 6 tests.
- **Both radios enumerate on the same `ttyUSB` / share a VID:PID** → the probe assigns each port to the right kind, and an unidentifiable port is left DISCONNECTED rather than mis-bound to the wrong radio. → Task 2 tests.
- **LAB "Crack WPA" with no capture present** → enabled strictly on real `.hc22000` loot, not on Marauder presence; `/api/lab/crack` with no loot returns a clear 400. → Task 4 + Task 6 + Task 8 tests.
- **800×480 fallback** → below 960px the aside is hidden and the category controls still open (overlay), so the 5" build keeps working. → Task 7 smoke test.
- **Marauder DISCONNECTED/BUSY mid-capture** → a clear refusal (not_ready/busy), no hang, lease never leaked; the live monitor pauses the Marauder lane instead of fighting it. → Task 3 + Task 5 tests.
- **Injection via a UI-supplied SSID/HTML value** (`Free_WiFi\nreboot`) → sanitized to a single serial argument before it reaches the device. → Task 1 test.

---

### Task 1: Marauder adapter + `DeviceKind.MARAUDER`

**Files:**
- Modify: `backend/models.py` (add the enum member)
- Create: `backend/devices/marauder.py`
- Test: `tests/devices/test_marauder.py`

**Interfaces:**
- Consumes: `Transport`/`TransportGone` (Plan 1), `ApSighting`, the bounded read-window pattern from `backend/devices/esp.py`.
- Produces:
  - `DeviceKind.MARAUDER` (value `"MARAUDER"`) in `backend/models.py`.
  - `backend/devices/marauder.py`:
    - `MarauderError(Exception)`.
    - `sanitize_value(v: str) -> str` — ported from `marauder_core.commands._sanitize_value`.
    - `parse_aps(lines: list[str]) -> list[ApSighting]` — ported from `marauder_core.parsing` (`_SCAN_RE` + `_LIST_RE`); `scanap` rows set `bssid`, `list -a` rows leave `bssid=""`; `enc=""`, `clients=0` for both.
    - `class MarauderAdapter(transport, *, scan_window: float = 2.0)` with: `probe() -> str | None` (send `channel`, a reply line within the window ⇒ return `"esp32-marauder"`, silence ⇒ `None`, `TransportGone` propagates); `scan(window: float | None = None) -> list[ApSighting]` (`scanap`, read for the window, `stopscan`, `parse_aps`); `select(indices: list[int]) -> None` (`select -a <csv>`); `deauth() -> str`; `beacon(mode: str = "r") -> str` (`attack -t beacon -<mode>`); `probe_flood() -> str`; `rickroll() -> str`; `evil_portal(html: str = "") -> str`; `wardrive() -> str`; `packet_monitor() -> str`; `capture_pmkid(channel: int | None = None, deauth: bool = False, targeted: bool = False) -> str` (sends `settings -s SavePCAP enable` then `sniffpmkid` with the flags); `stop() -> str` (`stopscan -f`). Each command method returns a short status string (the sent command) since there is no OK payload; all values pass through `sanitize_value`.

- [ ] **Step 1: Write failing tests** (FakeTransport with scripted stream lines):
  - `parse_aps(["RSSI: -57 Ch: 3 BSSID: 02:00:00:00:00:01 ESSID: TestNet-A Beacon: 12"])` == `[ApSighting(ssid="TestNet-A", bssid="02:00:00:00:00:01", channel=3, rssi=-57, enc="", clients=0)]`.
  - `parse_aps(["[0][CH:5] TestNet-B -54"])` == `[ApSighting(ssid="TestNet-B", bssid="", channel=5, rssi=-54, enc="", clients=0)]`.
  - An SSID containing `Beacon: 5` mid-string is preserved (not truncated).
  - `sanitize_value("Free_WiFi\nreboot")` == `"Free_WiFi reboot"`.
  - `select([0, 2, 5])` writes the single line `select -a 0,2,5`; `evil_portal("login.html")` writes `evilportal -c start -w login.html`; `deauth()` writes `attack -t deauth`; `stop()` writes `stopscan -f`; `capture_pmkid(channel=6, deauth=True)` writes `settings -s SavePCAP enable` then `sniffpmkid -c 6 -d`.
  - `probe()` returns a truthy id when a line is scripted within the window and `None` when the fake stays silent.
- [ ] **Step 2: Run tests, verify they fail.** Run: `.venv/bin/python -m pytest tests/devices/test_marauder.py -v` — Expected: FAIL (module/member missing).
- [ ] **Step 3: Implement** `DeviceKind.MARAUDER` and `backend/devices/marauder.py`, porting the regexes + sanitizer from `~/headless-marauder-gui/marauder_core/{parsing,commands}.py` and reusing the esp.py bounded read loop. Re-raise `TransportGone` (PF-3); never require armed here (gating is Task 3).
- [ ] **Step 4: Run tests, verify pass.**
- [ ] **Step 5: Commit** — `feat: esp32 marauder adapter and MARAUDER device kind`.

---

### Task 2: Probe-based USB port identification

**Files:**
- Create: `backend/devices/ports.py`
- Test: `tests/devices/test_ports.py`

**Interfaces:**
- Consumes: `DeviceKind`, `Transport`/`TransportGone`.
- Produces: `identify_ports(candidates: list[str], probes: dict[DeviceKind, Callable[[Transport], bool]], *, opener: Callable[[str], Transport]) -> dict[DeviceKind, str]` — opens each candidate via `opener`; for each kind in `probes` (in dict order) assigns the first not-yet-taken port whose probe returns truthy; each port is assigned to at most one kind; a port that raises `TransportGone` on open is skipped; a kind with no match is omitted from the result. Closes every transport it opened.

- [ ] **Step 1: Write failing tests** (fake opener returning fake transports; fake probes keyed to the "port"): two candidates where the ESP probe matches one and the Marauder probe matches the other → `{ESP: portA, MARAUDER: portB}`, neither port reused; a candidate whose opener raises `TransportGone` is skipped; when only the Marauder answers, the result has `MARAUDER` only (ESP absent).
- [ ] **Step 2: Run tests, verify they fail.** Run: `.venv/bin/python -m pytest tests/devices/test_ports.py -v`.
- [ ] **Step 3: Implement `identify_ports`** (first-match-wins, each port taken once, transports always closed).
- [ ] **Step 4: Run tests, verify pass.**
- [ ] **Step 5: Commit** — `feat: probe-based serial port identification`.

---

### Task 3: MarauderService — armed-gating + device lease

**Files:**
- Create: `backend/marauder.py`
- Test: `tests/test_marauder.py`

**Interfaces:**
- Consumes: `DeviceManager` (`require_armed`/`acquire`/`status`, Plan 1), `MarauderAdapter` (Task 1), `DeviceKind.MARAUDER`, `DeviceState`.
- Produces: `class MarauderService(manager, marauder)` and `MarauderRefused(reason)` (reasons `"not_armed"|"busy"|"no_selection"|"not_ready"`, matching the app's `_REFUSAL_STATUS`):
  - Recon, no armed + no lease: `scan() -> list[ApSighting]`, `select(indices) -> None`.
  - Device-occupying recon, lease but no armed (internal `_hold(job, run)`: `acquire` only): `wardrive() -> str`, `packet_monitor() -> str`, `capture_pmkid(channel=None, targeted=False) -> str`.
  - Attack, armed + lease (internal `_attack(job, run)`: `require_armed` then `acquire`, mirroring `WifiService._attack`): `deauth()`, `beacon(mode="r")`, `probe_flood()`, `rickroll()`, `evil_portal(html="")`, `capture_handshake(channel=None, targeted=False)` (→ `marauder.capture_pmkid(..., deauth=True)`).
  - `stop() -> str` — ungated, no lease (safety release), mirrors `WifiService.stop`.
  - `_busy_or_not_ready` splits one `DeviceBusy` into `busy` vs `not_ready` by device state (copy the `WifiService` helper).

- [ ] **Step 1: Write failing tests** (fake manager + fake adapter, mirroring `tests/test_wifi.py`): `capture_handshake()` and `deauth()` raise `MarauderRefused(reason="not_armed")` while disarmed and leave the adapter untouched; armed, `deauth()` acquires the MARAUDER lease, calls the adapter, and releases (state back to READY); `capture_pmkid()` (clientless) runs **while DISARMED** but still acquires+releases the lease (assert `require_armed` not consulted, `acquire` called); `scan()`/`select()` take no lease; `stop()` works disarmed and never calls `acquire`; a non-READY device → `not_ready` (adapter untouched); a held device → `busy`.
- [ ] **Step 2: Run tests, verify they fail.** Run: `.venv/bin/python -m pytest tests/test_marauder.py -v`.
- [ ] **Step 3: Implement `MarauderService`** with the two internal paths (`_hold` = lease-only, `_attack` = armed+lease) and the ungated `stop`; release the lease on every exit.
- [ ] **Step 4: Run tests, verify pass.**
- [ ] **Step 5: Commit** — `feat: marauder service with armed-gating and device lease`.

---

### Task 4: Capture loot + crack-readiness

**Files:**
- Modify: `backend/loot.py`
- Test: `tests/test_loot.py`

**Interfaces:**
- Consumes: the existing `_slug`/`_open_text`/mode constants in `loot.py`.
- Produces:
  - `save_capture(data: bytes, label: str, *, base: Path, ext: str = "pcap") -> Path` — writes `<base>/wifi/<UTC ts>-<slug>/capture.<ext>` (file 0600, dirs 0700, numeric suffix on collision like `save_wifi_loot`); returns the capture directory.
  - `list_crackable(base: Path) -> list[Path]` — returns the sorted list of `*.hc22000` files anywhere under `<base>/wifi/`; empty list when `<base>/wifi/` is absent or holds none.

- [ ] **Step 1: Write failing tests:** `save_capture(b"\x00pcap", "evil Get-2G", base=tmp)` creates `tmp/wifi/<ts>-evil-get-2g/capture.pcap` with those bytes and 0600 perms; `list_crackable(tmp)` is `[]` when only a `.pcap` exists, and returns the file once a `foo.hc22000` is placed under `tmp/wifi/...`; `list_crackable(tmp)` on an empty/absent base is `[]`.
- [ ] **Step 2: Run tests, verify they fail.** Run: `.venv/bin/python -m pytest tests/test_loot.py -v`.
- [ ] **Step 3: Implement** `save_capture` (reuse the `save_wifi_loot` dir/suffix logic; write bytes) and `list_crackable` (`Path.rglob("*.hc22000")`).
- [ ] **Step 4: Run tests, verify pass.**
- [ ] **Step 5: Commit** — `feat: capture loot persistence and crack-readiness query`.

---

### Task 5: LiveMonitor feeds the Marauder lane

**Files:**
- Modify: `backend/monitor.py`
- Test: `tests/test_monitor.py`

**Interfaces:**
- Consumes: `MarauderAdapter` (Task 1), `DeviceKind.MARAUDER`.
- Produces: `LiveMonitor(manager, esp, flipper, marauder=None)`. `_adapter_for` returns `marauder` for `MARAUDER`; the scan→`ap`-event branch generalizes so **any** scanning radio (`ESP` or `MARAUDER`) emits `ap` events + feeds `sweep_aps`. A BUSY Marauder yields the existing `paused` event; `marauder=None` keeps Plan-1/2 behavior.

- [ ] **Step 1: Write/extend failing tests** (fake marauder adapter whose `scan()` returns one `ApSighting`, `probe()` truthy): a tick with MARAUDER READY emits an `ap` event with `source == DeviceKind.MARAUDER` and `summary()["aps"]` counts it; a BUSY MARAUDER emits a `paused` event and is not polled; constructing `LiveMonitor` without `marauder` still ticks without error.
- [ ] **Step 2: Run tests, verify they fail.** Run: `.venv/bin/python -m pytest tests/test_monitor.py -v`.
- [ ] **Step 3: Implement** the generalized scan branch + `_adapter_for(MARAUDER)`; keep `marauder=None` safe.
- [ ] **Step 4: Run tests, verify pass.**
- [ ] **Step 5: Commit** — `feat: live monitor aggregates the marauder lane`.

---

### Task 6: REST + WS + serve wiring

**Files:**
- Modify: `backend/app.py`, `backend/serve.py`
- Test: `tests/test_app.py`

**Interfaces:**
- Consumes: `MarauderService` (Task 3), `list_crackable` (Task 4), `identify_ports` (Task 2), the existing `require_origin`/`_attack`/`_json`/`broadcast` helpers and `_REFUSAL_STATUS` (Plan 2).
- Produces:
  - `create_app(..., marauder_service=None)`. When set, register (all behind `require_origin`, bodies/calls via `to_thread`): `POST /api/marauder/scan` → `{"aps":[...]}`; `/select` (body `{"indices":[...]}`); gated attacks `/deauth`, `/beacon` (body `{"mode":"r"|"l"|"a"}`), `/probe`, `/rickroll`, `/evil` (body `{"html":...}`), `/handshake` (body `{"channel":N,"targeted":bool}`); lease-only recon `/wardrive`, `/monitor`, `/pmkid` (body `{"channel":N,"targeted":bool}`); ungated `/stop`. Attacks + holds reuse the `_attack`/to_thread pattern and map `MarauderRefused.reason` through the existing `_REFUSAL_STATUS` (so `MarauderRefused` must be importable alongside `WifiRefused`, or `_attack` catches both).
  - `status_payload()` gains `"crackable": len(list_crackable(Path(loot_base)))` (0 when `loot_base` is None), included in `/api/status` and the WS snapshot.
  - `POST /api/lab/crack` (require_origin): 400 `{"error":"no_loot"}` when `list_crackable` is empty; otherwise start a best-effort `hashcat` run via `to_thread` and return `{"ok":true,"started":true}`. Not armed-gated (local compute, no TX). The exact hashcat invocation + wordlist is the builder's (guard: skip gracefully if `hashcat` is absent, returning `{"ok":true,"started":false}`).
  - After a successful capture/handshake, broadcast `{"type":"wifi","crackable":n}`.
  - `serve.py`: add `MARAUDER_PORT` env override; call `identify_ports` over the candidate ports using `EspAdapter.probe`/`MarauderAdapter.probe` to bind ESP vs MARAUDER; register `DeviceKind.MARAUDER`; build `MarauderAdapter` + `MarauderService`; pass `marauder` to `LiveMonitor(...)` and `marauder_service=` + the existing `wifi_service=` to `create_app`.

- [ ] **Step 1: Write failing tests** (TestClient + fakes, `base_url="http://localhost"`): `/api/marauder/scan` returns the AP list; `/api/marauder/handshake` while disarmed → 409 `{"error":"not_armed"}` and the fake adapter is never called; armed → `{"ok":true}`; `/api/marauder/pmkid` works while disarmed (clientless); `/api/status` payload contains `"crackable"`; `/api/lab/crack` with an empty loot base → 400 `{"error":"no_loot"}`, and with a placed `.hc22000` → `{"ok":true,"started":...}`; a cross-site `Origin` on `/api/marauder/deauth` → 403.
- [ ] **Step 2: Run tests, verify they fail.** Run: `.venv/bin/python -m pytest tests/test_app.py -v`.
- [ ] **Step 3: Implement** the routes (mirror the WiFi block; have `_attack` catch `MarauderRefused` too), the `crackable` field, `/api/lab/crack`, and the `serve.py` probe-identify + wiring.
- [ ] **Step 4: Run tests, verify pass.**
- [ ] **Step 5: Commit** — `feat: marauder REST/WS routes, crack endpoint, probe-identified serve wiring`.

---

### Task 7: Frontend — 1024×600 three-column layout + persistent aside

**Files:**
- Modify: `frontend/theme.css`, `frontend/index.html`, `frontend/app.js`
- Test: `tests/test_frontend_smoke.py`

**Interfaces:**
- Consumes: the existing drill-down renderer + rail wiring (Plan 2).
- Produces:
  - `theme.css`: `html,body` and `#app` sized 1024×600; `#app` grid `grid-template-columns: 172px 1fr minmax(0, 318px)` with areas `"topbar topbar topbar" / "rail main aside"`; a `@media (max-width: 959px)` block restores `148px 1fr` (two columns), hides `.aside`, and leaves the overlay path active. New `.aside`/`.aside__head/__title/__sub/__body` rules built from existing tokens.
  - `index.html`: add `<aside class="aside" id="aside">` (`#aside-title`, `#aside-sub`, `#aside-body`); keep `#drilldown` for the narrow fallback.
  - `app.js`: `isWide()` = `window.matchMedia("(min-width: 960px)").matches`; `openDrilldown(cat)` renders the category panel into `#aside-body` when wide (no overlay, monitor stays visible) and into the overlay when narrow; selecting a category updates the aside header; the Plan-2 WiFi drill-down renderer now targets whichever container `panelTarget()` returns.
- Consumes from later task: Task 8 fills the WiFi source toggle + Marauder actions into this same panel.

- [ ] **Step 1: Write/extend the failing smoke test:** the served `index.html` contains `id="aside"`; `theme.css` contains a three-track `grid-template-columns` (three values incl. `minmax(`) and a `max-width: 959px` fallback; `app.js` references `min-width: 960px`; attack buttons still carry `action--attack`.
- [ ] **Step 2: Run test, verify it fails.** Run: `.venv/bin/python -m pytest tests/test_frontend_smoke.py -v`.
- [ ] **Step 3: Implement** the grid, the aside markup, and the aside-vs-overlay routing in the existing vanilla structure + tokens; `node --check frontend/app.js`.
- [ ] **Step 4: Run test, verify pass.** (Touch/visual correctness verified on the Pi.)
- [ ] **Step 5: Commit** — `feat: 1024x600 three-column layout with persistent action panel`.

---

### Task 8: Frontend — WiFi source toggle, capture group, LAB crack enable

**Files:**
- Modify: `frontend/app.js` (and `frontend/index.html` if a static node is needed)
- Test: `tests/test_frontend_smoke.py`, plus a `node -e` reducer assertion

**Interfaces:**
- Consumes: the aside/overlay panel (Task 7), `/api/wifi/*` (Plan 2), `/api/marauder/*` + the `crackable` snapshot field (Task 6), the `applyEvent` reducer (Plan 1).
- Produces:
  - A WiFi **source toggle** (`esp` / `marauder`) at the top of the WiFi panel; actions adapt to the source and POST to `/api/wifi/*` (esp) or `/api/marauder/*` (marauder). Marauder adds a **Capture → LAB** group: PMKID (recon, `/api/marauder/pmkid`) and Handshake (attack, `action--attack`, `/api/marauder/handshake`).
  - `CATEGORY_DEVICE`/rail: the WiFi tile is online when **either** `ESP` or `MARAUDER` is READY/BUSY; the toggle disables a source whose backing device is offline.
  - `applyEvent`: a `snapshot` sets `state.crackable` (int, default 0); a `{"type":"wifi","crackable":n}` frame updates it. The LAB **"Crack WPA (hashcat)"** action is enabled iff `STATE.crackable > 0` and POSTs `/api/lab/crack`.

- [ ] **Step 1: Write the failing tests:** smoke — `app.js` contains the source-toggle markers (`src-toggle`/`src-btn`), the string `/api/marauder/`, and a crack control POSTing `/api/lab/crack`. Node reducer — `node -e` requires `frontend/app.js` and asserts `initialState().crackable === 0`, `applyEvent(initialState(), {type:"snapshot", crackable:2, armed:false, power:{}, summary:{}, devices:[]}).crackable === 2`, and `applyEvent(s, {type:"wifi", crackable:3}).crackable === 3`.
- [ ] **Step 2: Run tests, verify they fail.** Run: `.venv/bin/python -m pytest tests/test_frontend_smoke.py -v` and the `node -e` line.
- [ ] **Step 3: Implement** the source toggle, Marauder action sets + capture group, the two-device rail liveness, and the `crackable` reducer handling + crack-button gating; `node --check frontend/app.js`.
- [ ] **Step 4: Run tests, verify pass.**
- [ ] **Step 5: Commit** — `feat: wifi source toggle, marauder capture group, loot-gated crack`.

---

### Task 9: Provisioning — 1024×600 DSI panel variant

**Files:**
- Modify: `provision/config-dsi.snippet`
- Test: `tests/test_install_shellcheck.py` (must stay green)

**Interfaces:**
- Produces: a documented 1024×600 overlay variant beside the existing 800×480 one (e.g. the Waveshare/1024×600 DSI overlay name as a confirmed-per-model comment), plus the KMS `video=DSI-1:1024x600@60,rotate=…` cmdline note for rotation; the idempotent install marker is preserved. No runtime code changes.

- [ ] **Step 1:** Edit the snippet to add the 1024×600 panel overlay example + the 1024×600 cmdline-rotation note, keeping the "confirm your exact panel model" warning and the idempotent marker.
- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/test_install_shellcheck.py -v` — Expected: still PASS (snippet is comments/overlay lines; no shell syntax regression).
- [ ] **Step 3: Commit** — `docs: 1024x600 DSI panel provisioning variant`.

---

## Self-Review

**Spec coverage:** 7" 1024×600 3-column layout + persistent aside → T7; aside↔overlay 800×480 fallback → T7 (Review Focus). Marauder as 2nd WiFi radio under the WiFi tile → adapter T1, service T3, monitor T5, routes T6, frontend toggle T8. Marauder recon/attacks (scan/wardrive/packet-monitor/deauth/beacon/evil-portal) → T1/T3/T6/T8. Handshake+PMKID capture → T1/T3/T6/T8. Capture→loot (hc22000) + crack enablement → T4/T6/T8. Parallel radios + arbitration → T3/T5 (lease) + Global Constraints. USB disambiguation → T2/T6 (Review Focus). Provisioning → T9. Armed model reused unchanged → T3 (Global Constraints). Anti-goals (crack gates on real loot; no silent dual-TX; sanitized values) → T4/T6/T8, T3, T1.

**Step scan:** each step names one test (with exact command strings / field values) or one signature; the only verbatim bodies are the ported regex/sanitizer (exact by design) and the exact Marauder command strings. No "TBD"/"handle edge cases" lines.

**Type consistency:** `MarauderAdapter` methods (T1) are consumed by `MarauderService` (T3) and `LiveMonitor` (T5) by the same names; `MarauderService` methods + `MarauderRefused` (T3) are consumed by the routes (T6); `save_capture`/`list_crackable` (T4) are consumed by T6; `identify_ports` (T2) by T6; `crackable` snapshot field (T6) by the T8 reducer; `ApSighting` (Plan-1 model) is produced by `parse_aps` (T1) and rendered via the existing WiFi list (T8). `DeviceKind.MARAUDER` (T1) is used by T3/T5/T6.

**Review Focus:** disarmed handshake (T3 + T6 tests), VID:PID/ttyUSB collision (T2 tests), crack-with-no-loot (T4 `list_crackable` + T6 `/api/lab/crack` 400 + T8 gating), 800×480 fallback (T7 smoke), Marauder disconnected/busy (T3 not_ready/busy + T5 paused), SSID/HTML injection (T1 `sanitize_value`). Each has an owning task test.

**Proportion:** plan is in range of the spec; code blocks are confined to test names/assertions, the exact Marauder command strings, and ported-verbatim parse/sanitize references.

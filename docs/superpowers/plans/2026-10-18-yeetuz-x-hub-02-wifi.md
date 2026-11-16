# YEETUZ-X Hub — Plan 2: WiFi (ESP8266)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the dashboard's WiFi category a working recon-and-attack surface driven over USB-serial: scan APs, select targets, deauth / beacon-flood / evil-twin + captive-portal, trigger probe-sniff, pull evil-twin credentials into loot — all gated by the ARMED master-safety and the device lease.

**Architecture:** The ESP8266 already exposes the full command set over its serial CLI (`scan`, `sel`/`selc`, `deauth`, `beacon`, `evil`, `stop`, `sniff`, `survey`, `pnl`, `status`, `loot`/`lootc`), each replying `OK ...` or `ERR busy|nosel|idx`. Plan 2 extends the Plan-1 `EspAdapter` with these action methods (transport-level, no gating), adds a `WifiService` that wraps them with device-lease acquisition + `require_armed()` for transmit actions, persists loot, exposes them as same-origin REST endpoints, and wires the WiFi drill-down in the dashboard. A small optional firmware tweak enriches the `scan` `NET` line with BSSID + encryption so targets are fully identified.

**Tech Stack:** Python 3.11 / FastAPI (existing backend); vanilla JS (existing frontend); ESP8266 Arduino firmware at `~/esp8266-pentool` (arduino-cli). Builds on Plan 1 (merged on `main`).

**Spec:** `docs/superpowers/specs/2026-10-18-yeetuz-x-hub-design.md` (WiFi category + §Non-Goals: handshake capture/crack is out of v1).

## Global Constraints

- Python 3.11-compatible; backend `backend/`, tests `tests/`, run via `.venv/bin/python -m pytest -q`. Fully local/offline.
- **ESP serial protocol (authoritative, confirmed from firmware):** commands are lowercase, `\n`-terminated; replies are lines. `scan` → `SCAN <n>` + per-AP `NET <idx> <ch> <rssi> <ssid>` + `OK`. `sel <N>` → `OK sel <N>` or `ERR idx`; `selc` → `OK selc`. `deauth`/`beacon`/`stop`/`pnl` → `OK <cmd>`. `evil` → `OK evil <idx>` or `ERR nosel`. `sniff <secs>`/`survey <secs>` → `OK sniff <secs>` / `OK survey <secs>`. Any command while the ESP is capturing → `ERR busy`. `loot` → credential lines then a terminator; `lootc` → `OK lootc`. `status`/`ping` for liveness.
- **ARMED is enforced server-side, not just in the UI:** every transmit/attack action (`deauth`, `beacon`, `evil`, `sniff`, `pnl`) calls `manager.require_armed()` and runs under a device lease (`manager.acquire(ESP, job)`); recon (`scan`, `sel`/`selc`, `status`, `loot`) does not require armed. Destructive actions still carry an explicit per-fire request from the UI.
- **Arbitration:** a WiFi action holds the ESP lease for its duration; the live monitor already skips a BUSY device (Plan 1). `stop` releases; disarm aborts in-flight TX (Plan 1 armed-abort hook).
- Loot path: `loot/wifi/<UTC-timestamp>-<label>/…`. `lootc` (clear on the device) only on an explicit user clear action, never automatically.
- Same-origin + TrustedHost protections from Plan 1 apply to all new routes; new state-changing POSTs use the existing origin dependency.
- **Out of scope (deferred):** WPA handshake capture/crack (`hs`) — no monitor-mode adapter in v1; pcap retrieval of `sniff`/`survey` output (binary on ESP flash, only via the ESP's HTTP `/download`, which needs Pi↔ESP WiFi association) — Plan 2 triggers the capture and reports status; fetching the `.pcap` is deferred/best-effort.

## Review Focus

- **Attack POST while DISARMED** → server returns a clear 4xx (NotArmed), the ESP is never commanded to transmit. → Task 3/4.
- **Attack while the ESP is DISCONNECTED/UNAVAILABLE/BUSY** → clear error, no hang, lease not leaked. → Task 2/3.
- **`evil` with no target selected** → firmware replies `ERR nosel`; surfaced as a clear error, not a hang or a success. → Task 1/3.
- **A long `sniff`/`survey` holds the ESP** → concurrent WiFi actions get `ERR busy` / are refused by the lease; the live monitor pauses the ESP lane rather than fighting it. → Task 2/3.
- **`lootc` / clear** must require an explicit user action and never run as a side effect of reading loot. → Task 3/4.
- **`stop` / disarm mid-attack** actually halts TX and releases the lease. → Task 2/3.

---

### Task 1: ESP adapter — action & loot commands

**Files:**
- Modify: `backend/devices/esp.py`
- Test: `tests/devices/test_esp.py`

**Interfaces:**
- Consumes: `Transport`/`TransportGone` (Plan 1), the bounded read loop already in `esp.py`.
- Produces on `EspAdapter` (each sends the command and reads the reply; returns a structured result; raises `TransportGone` only on a dead link; never requires armed — gating is Task 2):
  - `select(indices: list[int]) -> None` — issues `selc` then `sel <i>` for each; raises `EspError` on `ERR idx`.
  - `clear_select() -> None` — `selc`.
  - `deauth() -> str`, `beacon() -> str`, `stop() -> str`, `beacon_pnl() -> str` — issue the command, return the `OK <cmd>` payload; raise `EspBusy` on `ERR busy`.
  - `evil_twin() -> str` — `evil`; raise `EspNoSelection` on `ERR nosel`, `EspBusy` on `ERR busy`.
  - `sniff(secs: int) -> str`, `survey(secs: int) -> str` — clamp secs to the firmware's range, issue, return `OK` payload; raise `EspBusy` on `ERR busy`.
  - `status() -> dict` — `status`, parse the reply into a dict.
  - `loot() -> list[str]` — `loot`, collect credential lines until the terminator/`OK`.
  - `clear_loot() -> None` — `lootc`.
  - New exceptions `EspError`, `EspBusy`, `EspNoSelection` (subclasses of a common base).

- [ ] **Step 1: Write failing tests** (FakeTransport with recorded replies) for: `select([0,2])` issues `selc`+`sel 0`+`sel 2`; `evil_twin()` on `ERR nosel` raises `EspNoSelection`; `deauth()` on `ERR busy` raises `EspBusy`; `deauth()` on `OK deauth` returns `"deauth"`; `loot()` parses two credential lines; `status()` parses its reply.
- [ ] **Step 2: Run tests, verify they fail.**
- [ ] **Step 3: Implement the methods** reusing the existing bounded `_read_response`; map `ERR busy|nosel|idx` to the exceptions; keep `TransportGone` re-raising (PF-3).
- [ ] **Step 4: Run tests, verify pass.**
- [ ] **Step 5: Commit** — `feat: esp adapter wifi action and loot commands`.

---

### Task 2: WifiService — lease + armed gating

**Files:**
- Create: `backend/wifi.py`
- Test: `tests/test_wifi.py`

**Interfaces:**
- Consumes: `DeviceManager` (acquire/require_armed/status, Plan 1), `EspAdapter` (Task 1), `DeviceKind.ESP`, `DeviceState`.
- Produces `class WifiService(manager, esp)`:
  - Recon (no armed): `scan() -> list[ApSighting]`, `select(indices)`, `status() -> dict`, `loot() -> list[str]`.
  - Attack (require_armed + lease): `deauth()`, `beacon()`, `evil_twin()`, `sniff(secs)`, `beacon_pnl()`, `stop()`.
  - Each attack: calls `manager.require_armed()` (raises `NotArmed`), acquires `manager.acquire(ESP, "<job>")` (raises `DeviceBusy` if held / `DeviceNotReady` if the device is not READY — see Task note), runs the adapter method, releases the lease on exit. `stop()` is allowed without armed (safety release) and ends an in-flight action.
  - `clear_loot()` is a distinct explicit method (never called by `loot()`).
  - Maps `EspBusy`/`EspNoSelection` to a structured error result the API layer can render.

- [ ] **Step 1: Write failing tests** (fake manager + fake adapter): `deauth()` raises `NotArmed` when disarmed; when armed, it acquires the ESP lease, calls `esp.deauth()`, and releases (status returns to READY); `deauth()` on a non-READY ESP raises the not-ready/busy error without calling the adapter; `evil_twin()` surfaces `EspNoSelection`; `scan()`/`loot()` work while DISARMED; `clear_loot()` is never triggered by `loot()`.
- [ ] **Step 2: Run tests, verify fail.**
- [ ] **Step 3: Implement `WifiService`.** Use the Plan-1 `acquire` which (per the final-fix) already refuses a non-READY device — surface that as a clear error. Ensure the lease is released on every path (context manager).
- [ ] **Step 4: Run tests, verify pass.**
- [ ] **Step 5: Commit** — `feat: wifi service with armed-gating and device lease`.

---

### Task 3: Loot persistence

**Files:**
- Create: `backend/loot.py`
- Test: `tests/test_loot.py`

**Interfaces:**
- Consumes: nothing from devices (pure fs); a base loot dir (injectable for tests).
- Produces:
  - `save_wifi_loot(lines: list[str], label: str, *, base: Path) -> Path` — writes the credential lines to `loot/wifi/<UTC-timestamp>-<slug(label)>/creds.log`, returns the directory. Timestamp is `YYYYmmdd-HHMMSS` UTC; label slugified (safe chars only). Creates dirs as needed.
  - `save_action_log(entry: dict, *, base: Path) -> Path` — appends a JSON line to `loot/wifi/actions.log` recording an action (ts, job, result) for the reporting trail.

- [ ] **Step 1: Write failing tests:** `save_wifi_loot(["user:pass"], "evil Get-2G", base=tmp)` creates a timestamped dir under `tmp/wifi/` containing `creds.log` with the line; label is slugified (no spaces/traversal); `save_action_log` appends one JSON line per call.
- [ ] **Step 2: Run tests, verify fail.**
- [ ] **Step 3: Implement `loot.py`** (pathlib; reject `..`/separators in the slug).
- [ ] **Step 4: Run tests, verify pass.**
- [ ] **Step 5: Commit** — `feat: wifi loot persistence`.

---

### Task 4: REST + WS wiring for WiFi actions

**Files:**
- Modify: `backend/app.py`, `backend/serve.py`
- Test: `tests/test_app.py` (add a WiFi section)

**Interfaces:**
- Consumes: `WifiService` (Task 2), the loot functions (Task 3), the existing origin dependency + armed state + broadcast (Plan 1).
- Produces routes (all under the same-origin dependency; attack routes additionally surface NotArmed as HTTP 409/403):
  - `POST /api/wifi/scan` → `{"aps":[ApSighting...]}` (recon).
  - `POST /api/wifi/select` body `{"indices":[...]}` → `{"ok":true}`.
  - `POST /api/wifi/deauth` | `/beacon` | `/evil` | `/sniff` (body `{"secs":N}`) | `/pnl` | `/stop` → `{"ok":bool,"result":...}` or a structured error (`{"error":"not_armed"|"busy"|"no_selection"|"not_ready"}`) with the right status code.
  - `POST /api/wifi/loot` → `{"lines":[...]}` and persists via Task 3 (returns the loot dir path); `POST /api/wifi/loot/clear` → clears on device (explicit).
  - Action outcomes and the `loot` count are also broadcast over the existing WS so the dashboard updates live.
  - `serve.py` constructs the `WifiService` from the real manager + ESP adapter and injects it into `create_app`.

- [ ] **Step 1: Write failing tests** (TestClient + fakes, `base_url="http://localhost"`): `/api/wifi/scan` returns the AP list; `/api/wifi/deauth` while disarmed → 409 `{"error":"not_armed"}` and the adapter is never called; armed → `{"ok":true}`; `/api/wifi/evil` with no selection → `{"error":"no_selection"}`; `/api/wifi/loot` returns lines and writes a loot dir; a cross-site Origin on an attack POST → 403 (reuses Plan-1 guard).
- [ ] **Step 2: Run tests, verify fail.**
- [ ] **Step 3: Implement the routes** in `create_app` (inject `wifi_service` + loot base), wire `serve.py`, broadcast outcomes.
- [ ] **Step 4: Run tests, verify pass.**
- [ ] **Step 5: Commit** — `feat: wifi REST endpoints and live broadcast`.

---

### Task 5: Frontend WiFi drill-down

**Files:**
- Modify: `frontend/app.js`, `frontend/index.html`, `frontend/theme.css`
- Test: `tests/test_frontend_smoke.py` (extend)

**Interfaces:**
- Consumes: the `/api/wifi/*` routes (Task 4), the existing armed/connected state + `applyEvent` reducer (Plan 1).
- Produces: tapping the **WiFi** rail category opens a drill-down panel: a **Scan** button → an AP list (ssid / bssid / ch / rssi / enc) with per-row select toggles; a **RECON** group (Scan, Status, Loot view) always available; an **ATTACK** group (Deauth selected, Beacon, Evil-twin, Probe-sniff, Stop) whose buttons are **disabled whenever `!(connected && armed)`** (reusing the Plan-1 `.action--attack` gating) and each POSTs its endpoint; a loot view listing captured credential lines with an explicit **Clear** button. Errors (`not_armed`/`busy`/`no_selection`/`not_ready`) render as a short inline status, device fields via `textContent` (no innerHTML).

- [ ] **Step 1: Write/extend the failing smoke test:** `GET /` (or the WiFi partial) exposes a WiFi drill-down with a scan control, an AP-list container, attack buttons carrying `action--attack`, and a loot/clear control; assert attack buttons are gated (carry the attack class the gating targets).
- [ ] **Step 2: Run test, verify fail.**
- [ ] **Step 3: Implement the drill-down** in the existing vanilla-JS structure + theme tokens; wire fetches; render AP list + loot; keep `applyEvent` pure; reflect armed/connected gating; `node --check` the JS.
- [ ] **Step 4: Run test, verify pass.** (Visual/touch correctness verified on the Pi.)
- [ ] **Step 5: Commit** — `feat: wifi drill-down in the dashboard`.

---

### Task 6: Firmware — enrich `scan` NET line with BSSID + encryption (optional, in `~/esp8266-pentool`)

**Files:**
- Modify: `~/esp8266-pentool/esp8266-pentool.ino` (the `scan` command block)
- Modify: `backend/devices/esp.py` (parser), `tests/devices/test_esp.py`

**Interfaces:**
- Produces: the firmware's `scan` emits `NET <idx> <ch> <rssi> <bssid> <enc> <ssid>` (BSSID via the existing `macStr(apBssid[i])`, enc via the existing `encStr(apEnc[i])`; SSID stays last so it may contain spaces). The Pi-side `EspAdapter.scan()` parses the enriched line into a fully-populated `ApSighting` (bssid + enc set) AND still accepts the old 4-field `NET` and the Pi-contract `AP ...` line (back-compat).

- [ ] **Step 1: Write failing parser test** — `NET 0 36 -42 aa:bb:cc:dd:ee:ff WPA2 Tenda 5G` → `ApSighting(ssid="Tenda 5G", bssid="aa:bb:cc:dd:ee:ff", channel=36, rssi=-42, enc="WPA2", clients=0)`; the old 4-field `NET 0 36 -42 TestNet-C` still parses (bssid/enc empty).
- [ ] **Step 2: Run test, verify fail.**
- [ ] **Step 3: Edit the firmware `scan` printf** to add bssid+enc before the ssid; update `EspAdapter.scan()` to parse 6-field and 4-field `NET`. If `arduino-cli` is available on the dev host, verify the firmware COMPILES (`arduino-cli compile --fqbn esp8266:esp8266:nodemcuv2 ~/esp8266-pentool`); if not, note that flashing/compile happens on the user's setup.
- [ ] **Step 4: Run the parser test, verify pass.**
- [ ] **Step 5: Commit** — `feat: enrich esp scan with bssid+enc` (hub repo). Note in the report that the firmware must be reflashed to the ESP (arduino-cli, per the firmware README) for the hardware to emit the new line; the parser is back-compatible until then.

---

## Self-Review

**Spec coverage:** WiFi recon (scan/select/status) → T1/T2/T4/T5; attacks (deauth/beacon/evil-twin/probe-sniff/beacon-PNL/stop) → T1/T2/T4/T5; evil-twin credential loot → T1(loot)/T3/T4/T5; ARMED server-side enforcement + lease arbitration → T2 (Global Constraints + Review Focus); target identification (bssid/enc) → T6. Handshake capture/crack and pcap retrieval are explicitly deferred (Global Constraints) — not left silently unimplemented.

**Step scan:** each step names one test (with the exact `OK`/`ERR` strings and field values) or one signature; no step decides nothing; no code bodies beyond the firmware printf edit (which is exact).

**Type consistency:** `EspAdapter` action methods (T1) are consumed by `WifiService` (T2) by the same names; `WifiService` methods are consumed by the routes (T4); `ApSighting` fields (Plan-1 model) are populated by T1/T6 and rendered by T5; loot functions (T3) consumed by T4.

**Review Focus:** disarmed-attack (T4 test: 409 not_armed, adapter not called), not-ready/disconnected ESP (T2 test), evil-no-selection (T1 + T4 tests), sniff-holds-device/busy (T1 EspBusy + T2 lease), explicit-clear-only (T2/T3/T4 tests), stop/disarm-aborts (T2 + Plan-1 armed-abort). Each has an owning task test.

**Proportion:** plan is in range of the spec; code blocks confined to the one firmware printf and to test string/field values.

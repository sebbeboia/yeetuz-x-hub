# YEETUZ-X Hub — 7" layout + ESP32 Marauder — Design

**Date:** 2026-11-16
**Status:** Draft (pending human approval)
**Owner:** yeetuz-x
**Builds on:** [2026-10-18-yeetuz-x-hub-design.md](2026-10-18-yeetuz-x-hub-design.md) (the 5" / 800×480 foundation). This doc is a **delta**: everything in the base design still holds unless contradicted here.

A small-to-medium change to the existing hub: move the dashboard from a 5" 800×480 panel to a **7" 1024×600** panel, use the extra width for a **persistent per-category action panel**, and add the **ESP32 Marauder** as a second WiFi radio alongside the ESP8266 — which unlocks WPA handshake/PMKID capture and, with it, the LAB crack feature that shipped disabled in v1.

A clickable mockup of the approved layout (both variants, Marauder wired in) was built and reacted to during brainstorming: https://claude.ai/artifact/2vEhury79FnneiXvccgCPK

---

## 1. Intent & Why

Two things changed since the foundation shipped:

1. **The screen grew.** On 800×480 the category drill-down is a modal that covers the live monitor, so the operator loses situational awareness the moment they start working. A 7" 1024×600 panel has ~60% more pixels — enough for a third column that holds the controls permanently, next to a monitor that keeps running.
2. **The Marauder is in the kit.** The user has a mature ESP32 Marauder toolchain (`~/marauder-lab`, `~/marauder-bridge`, evil-portal templates, flasher scripts). The Marauder is a far more capable 2.4 GHz radio than the ESP8266 pentool and — critically — **can capture WPA handshakes and PMKID**, which the ESP8266 cannot. The base design explicitly deferred handshake capture + cracking to "v1.5, when a capture source exists" (base §5). The Marauder *is* that source.

So this change makes the console both easier to operate (persistent controls) and materially more capable (handshake capture → on-device crack).

## 2. Goals

- **Target a 7" 1024×600 landscape panel.** The dashboard shell moves from a hard-locked 800×480 grid to 1024×600.
- **Three-column dashboard (approved: Variant A).** Top bar across the top; then left **category rail** (unchanged, 6 tiles) · center **live monitor + passive-scan stats** · right **persistent action panel**. Tapping a category fills the right panel with that category's recon/attack/analysis controls **without covering the monitor**.
- **The ESP32 Marauder is a first-class WiFi radio**, living under the existing **WiFi** rail tile (not a new tile). The WiFi panel gets a **source toggle: ESP8266 ↔ Marauder**. Actions adapt to the selected radio.
  - **ESP8266** keeps its current role: light, always-on ambient sniffer feeding the live monitor (scan, probe-sniff, deauth, beacon, evil-twin + captive portal — the existing `backend/wifi.py` surface).
  - **Marauder** adds the heavier foreground jobs: AP/station scan, probe sniff, **wardrive (GPS)**, packet monitor, deauth, beacon flood, evil-portal, and a dedicated **Capture** group: **PMKID capture** (clientless, recon) and **Handshake capture via deauth** (attack-gated).
- **Capture → crack loop.** Marauder captures are written to loot in a hashcat-ready format (`hc22000`). The **LAB → "Crack WPA (hashcat)"** action — greyed out in the ESP8266-only v1 — becomes active whenever captured handshake/PMKID material exists.
- **Both radios usable in parallel.** Per-device arbitration (base §6) already allows this: the ESP8266 can feed the ambient monitor while the Marauder runs a foreground job on its own serial link. The source toggle only chooses which radio the **foreground WiFi panel** drives.
- **Top bar uses the extra width** for at-a-glance status chips: LINK (WS state), DEV (n/total satellites up), PWR (WALL/PACK + health), plus the clock. These replace the need for a separate "dashboard" widget mode.
- **No regression on 800×480.** At panel widths below the 3-column threshold, the right panel collapses and the category controls fall back to the **existing overlay drill-down**, so the current 5" build keeps working from the same codebase.

## 3. Non-Goals

- Not a separate "Marauder" rail tile — it lives under WiFi (see Approaches). The rail stays at 6 tiles.
- Not driving the Marauder through the Flipper (the `~/marauder-bridge` FAP topology is out here — same rationale as base §3: satellites attach independently to the Pi's USB).
- Not reimplementing Marauder functionality — the hub drives the **Marauder firmware's own serial CLI** over USB, exactly as the base design drives the Flipper CLI and the ESP8266 pentool.
- Not a pixel-perfect dual-resolution design — 1024×600 is the primary target; 800×480 is a graceful fallback, not a co-equal layout.
- No GPU cracking — on-device hashcat is CPU-only and best-effort (base §5), unchanged.

## 4. Anti-Goals (failure even if it "works")

- A right panel so wide the live monitor becomes unreadably narrow, or so narrow the controls are cramped — the monitor must stay the center of attention.
- A source toggle that silently leaves both radios transmitting, or lets switching radios fire an action — switching is a UI choice only; no TX without an explicit armed action + per-fire confirm (base §6 armed model is unchanged and still governs both radios).
- Handshake capture that saves loot the cracker can't read (wrong format) — capture output must be hashcat `hc22000`.
- The 3→2 column fallback breaking the existing 5" build.
- "Crack WPA" appearing active when there is no capture to crack (it must gate on real loot, not just on the Marauder being present).

## 5. Constraints

- **Display:** 7" 1024×600 landscape, DSI (assumed, matching the existing wiring) — **exact panel model TBD**; its DSI overlay name and touch rotation differ from the Waveshare 5" and must be confirmed on-device (`provision/config-dsi.snippet` gains a 1024×600 variant; see Open Items).
- **Marauder hardware:** ESP32 Marauder v6, classic ESP32-WROOM, 2.4 GHz only, on **`/dev/ttyUSB0`** via USB-serial. (The ESP8266 pentool is also USB-serial — the two must be told apart reliably; see "Left to the builder".)
- **Marauder capability:** captures WPA handshakes + PMKID and does GPS wardriving (if a GPS module is attached); it is **2.4 GHz only** — no 5 GHz capture. PMKID is clientless; handshake capture needs a deauth, so it is armed-gated.
- **Power/USB:** a 7" panel + Pi 5 + now **up to four** USB satellites (Flipper, ESP8266, Marauder, Pico 2) raises the power budget — the 27 W USB-C PSU recommendation from base §5 is now a firm requirement; a power bank is marginal under full load.
- **Scope/authorization:** unchanged from base §5 — the hub is for the user's own and explicitly authorized engagements; armed state + per-fire confirm keep every transmit an explicit act.

## 6. Approaches

### Axis 1 — what the new third column is

- **A. Persistent action panel (CHOSEN).** Right column *is* the selected category's control panel, always visible; the monitor never gets covered. Fixes the single biggest 5" pain point. Reuses the existing drill-down controls almost verbatim — they just render in a fixed pane instead of an overlay.
- **B. Glanceable widget dashboard.** Right column is live widgets (power, device cards, RF sparkline, loot count); categories still open the overlay. Better as a wall display, worse as something you operate. **Rejected** for a field console you sit and work at — but its widgets survive as the top-bar status chips, and the overlay it relies on is exactly the 800×480 fallback path.

### Axis 2 — how the Marauder relates to WiFi

- **Toggle inside the WiFi tile (CHOSEN).** One WiFi tile, a source switch picks ESP8266 or Marauder, actions adapt. Keeps the rail at 6 tiles, reflects that both are 2.4 GHz WiFi radios, and the persistent panel (Axis 1-A) is the natural home for the switch. Marauder-only actions (capture, wardrive) appear only when it's selected.
- **Separate Marauder rail tile.** A 7th tile. More direct but crowds the rail and duplicates most of the WiFi UI. **Rejected.**
- **Marauder replaces the ESP8266.** Loses the ESP8266's value as a cheap always-on ambient sniffer running in parallel. **Rejected.**

## 7. The How (decided)

- **Frontend.** Change the `#app` grid in `frontend/theme.css` from `148px 1fr` / 800×480 to `172px 1fr 318px` / 1024×600, add the `aside` grid area, and move the WiFi drill-down renderer so it can target either the fixed aside (≥ ~960px) or the existing overlay (narrow fallback). Add the source-toggle control and the Marauder action sets + the "Capture → LAB" group to `frontend/app.js`. All vanilla JS/CSS, kiosk-safe, no build step — unchanged from base.
- **Backend — new Marauder device driver.** A new `backend/devices/marauder.py` alongside `esp.py`/`flipper.py`, using the existing `transport.py`/`manager.py` serial + per-device-lock machinery. It speaks the Marauder firmware's serial CLI. New WiFi endpoints are namespaced by source (e.g. the existing `/api/wifi/*` stays ESP8266; Marauder actions get their own routes, or `/api/wifi/*` grows a `source` field — builder's call, see below).
- **Capture pipeline.** Marauder capture commands stream their result to `loot/wifi/<timestamp>-<label>/`, converted to hashcat `hc22000`. LAB's crack action scans that loot tree; it is enabled iff ≥1 crackable capture exists (not merely iff the Marauder is connected).
- **Armed model.** Unchanged (base §6). It already gates every `.action--attack` globally; Marauder attack + handshake-capture buttons carry that class and inherit the gate for free. Recon (scan, PMKID) and the crack action (local compute, no TX) are not gated.
- **Provisioning.** `provision/config-dsi.snippet` gains a documented 1024×600 overlay variant; `install.sh` keeps its idempotent marker approach. Marauder flashing can reuse the user's existing flasher scripts, surfaced later via the HW/flash flow (not required for this change).

## 8. Left to the Builder

- **Exact Marauder serial command framing** — read from the user's existing firmware/toolchain in `~/marauder-lab` (and `~/marauder-bridge`) at build time, the same way the base design read the ESP8266 pentool's serial parser. Do not guess the command set.
- **Telling the ESP8266 and Marauder apart on USB** — both enumerate as USB-serial. Use stable identification (USB VID:PID, by-id symlink, or a firmware `?`/version probe) rather than assuming `ttyUSB0`/`ttyUSB1` ordering, which is not stable across replug.
- **API shape** for Marauder actions (separate routes vs. a `source` field on `/api/wifi/*`) — whichever keeps `backend/wifi.py` cleanest; the frontend contract is small either way.
- **The precise 1024×600 CSS** (exact column widths, monitor row heights, where the 3→2 column breakpoint sits) within the token system — the mockup's `172 / 1fr / 318` is a starting point, not a mandate.
- **hc22000 conversion detail** (hcxtools invocation / on-device vs. post-process) and which wordlists LAB crack uses by default.
- Error/empty/disconnected states for the Marauder lane and the capture/crack flow (must exist; copy + styling are the builder's).

## 9. Open Items to Confirm During Build

- **Exact 7" panel model** → correct DSI overlay name and touch calibration/rotation for 1024×600. (Same class of open item as the 5" panel in the base design; can only be settled on the Pi.)
- Whether a GPS module is present for Marauder wardrive (feature degrades gracefully to non-GPS scan if not).
- Real serial + capture validation can only happen on the Pi with the Marauder attached.

**Carried over from base, still open:** OS flashed by the user via Raspberry Pi Imager; hostname/IP + SSH key for deploy; on-device serial/device validation.

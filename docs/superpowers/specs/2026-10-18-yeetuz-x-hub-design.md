# YEETUZ-X Hub — Design

**Date:** 2026-10-18
**Status:** Draft (pending human approval)
**Owner:** yeetuz-x

A Raspberry Pi 5–based red-team field console with a 5" touchscreen GUI that
orchestrates a Flipper Zero, an ESP8266, and a Raspberry Pi Pico 2 as a single
pentest toolkit. Boots into a YEETUZ-X splash, then a touch dashboard with a live
monitor, passive recon, and per-category scan/attack/analysis actions.

---

## 1. Intent & Why

The user owns a Flipper Zero, a Pico 2, an ESP8266, a Pi 5, a Waveshare 5" DSI
touchscreen, and jumper cables. Today these are separate tools driven from a
laptop or the Flipper itself. The goal is to **fuse them into one standalone,
touch-driven console**: sit in front of the Pi, power on, and have a single
operator UI that can see what's around (WiFi, RF, devices), run recon and
attacks per capability, flash/manage the satellite devices, and keep all
captures organized for later analysis and reporting.

The device roles were chosen so each covers a distinct layer with no overlap:

- **Pi 5** — the brain: GUI, orchestration, loot storage, heavy compute
  (cracking, analysis).
- **Flipper Zero** — RF layer: Sub-GHz, NFC, RFID (125 kHz), Infrared, iButton,
  BadUSB. Driven over USB-serial via the Flipper CLI.
- **ESP8266** — WiFi (2.4 GHz / 802.11): deauth, beacon spam, probe sniffing,
  evil-twin + captive portal. Runs the user's existing pentool firmware.
- **Pico 2** — wired hardware multitool: logic analyzer, UART/SPI/I2C bridge,
  flash dumping, optional BadUSB/HID. This is the one layer the others can't do,
  and it's what the jumper cables are for (connecting to target boards' headers).

All three satellites connect **independently to the Pi's USB ports** — not
chained to each other or to the Flipper. "Working with the Flipper" happens in
software (the GUI orchestrates them together), which keeps all three usable in
parallel and avoids fragile GPIO wiring. (Explicitly chosen over the
Marauder-style "ESP on Flipper GPIO" topology.)

## 2. Goals

- Single touch GUI on the 5" screen that boots automatically into a YEETUZ-X
  branded splash/animation, then the dashboard.
- **Layout (approved via mockups):** thin left category rail + large central
  **live monitor** showing WiFi / RF / devices together + a small persistent
  **passive-scan** box beneath it. Top bar shows brand, armed status, clock,
  battery/power.
- Categories in the rail, each drilling down into grouped sub-actions
  (scan / attack / analyze style):
  - **📡 WiFi** (ESP8266) — scan APs/clients, deauth, beacon, probe sniff,
    evil-twin + portal, handshake capture.
  - **📻 Sub-GHz** (Flipper) — scan/read, replay, saved captures.
  - **💳 NFC/RFID** (Flipper) — read/emulate NFC and 125 kHz, save dumps.
  - **🔌 HW / Pico 2** — **flash/firmware** (1-click reflash to Logic Analyzer /
    UART-SPI-I2C bridge / BadUSB), **tools** (logic capture, dump SPI flash,
    UART console, I2C/SPI scan, write-back, run HID payload), **helpers**
    (pinout + wiring diagram, auto-baud detect, 3V3/5V voltage-safety check).
  - **🌐 Network** (Pi) — host/port scan (nmap), service enumeration of the
    local network.
  - **🧪 LAB / CRACK** — three groups:
    - *Flipper files:* **push to Flipper** (IR libraries, Sub-GHz, NFC, apps,
      asset packs → SD) and **pull from Flipper** (captures → loot folders).
    - *Decrypt/analyze:* NFC/MIFARE dumps → plaintext (known keys,
      nested/darkside). WiFi handshake cracking (hashcat/aircrack + wordlist)
      is **present but disabled in v1** — the UI shows the action greyed out
      because there is no handshake data source until a monitor-mode USB
      adapter is added (see §5). It lights up automatically when one is present.
    - *Bruteforce:* keys/PINs (MIFARE keys, iButton), Sub-GHz code guessing
      (De Bruijn) against captured protocols.
- **Live monitor + passive scan always running** while the dashboard is up:
  ambient WiFi/RF/device activity surfaced without the operator starting a job.
- **Loot organization:** each category has its own folder on the Pi; captures,
  dumps, and handshakes are saved there automatically, timestamped, and these
  folders double as evidence for reporting.
- **1-click flashing** of ESP8266 (esptool) and Pico 2 (picotool / UF2) from the
  GUI, with current-firmware display and auto-detection of flash/BOOTSEL mode.
- Runs headless-capable as a **systemd service**; the GUI auto-starts in
  Chromium kiosk at boot with no login/desktop interaction needed.

## 3. Non-Goals

- Not a general-purpose desktop — the Pi boots straight into the console.
- Not controlling the ESP *through* the Flipper (Marauder GPIO topology is out).
- No cloud/remote backend — fully local and offline-capable.
- Not a mouse/keyboard-first app — touch-first, though a keyboard works.
- Not reimplementing what the satellite firmwares already do — the Flipper CLI,
  the existing ESP pentool firmware, and standard Linux tools (aircrack-ng,
  hashcat, nmap, libnfc) are invoked, not rewritten.

## 4. Anti-Goals (what makes this a failure even if it "works")

- A UI too dense or small-tapped to use on 800×480 by touch.
- A brittle serial layer that wedges when a device is unplugged/replugged — the
  hub must detect, reconnect, and degrade gracefully (a missing device greys out
  its category, it does not crash the console).
- Flashing that can brick a device without a clear recovery path.
- Loot scattered or unlabeled so it's useless for reporting.
- Attacks firing without the operator clearly choosing them (no "live monitor"
  action silently transmitting).

## 5. Constraints

- **Display:** Waveshare 5" DSI touchscreen, 800×480, connected via DSI flex
  (not HDMI). Needs the correct Pi OS DSI overlay/driver (exact Waveshare model
  TBD — confirm during build; affects `config.txt` overlay and touch rotation).
- **OS:** SD card is blank. Raspberry Pi OS (64-bit, Bookworm) will be flashed by
  the **user** with Raspberry Pi Imager (SSH + WiFi + hostname pre-configured in
  Imager settings). This is the one physical step the agent cannot do; exact
  steps are provided.
- **Compute/RAM:** Pi 5 is capable, but on-device hashcat is CPU-only and slow;
  cracking is best-effort with wordlists, not a GPU farm. (Consistent with the
  user's pattern of RAM-aware tooling.)
- **Power/USB:** Pi 5 + DSI touch + 3 USB devices needs an adequate PSU
  (official 5V/5A 27W USB-C recommended) to avoid brownouts/USB resets.
  Powered from wall (27W USB-C) or a **20,000 mAh USB power bank** for
  portability. A plain USB power bank reports no state-of-charge to the Pi, so
  the top-bar power indicator shows **power health** (undervoltage/throttle
  flags from the Pi's PMIC via `vcgencmd get_throttled` / sysfs) and a
  **WALL / PACK** label — not a true battery percentage. A real percentage
  would require a fuel-gauge UPS HAT, which is not in scope.
- **WiFi capability (confirmed against the user's firmware):** WiFi recon and
  attacks ride on the **ESP8266** — its firmware does passive sniff, probe
  capture, channel survey, deauth/disassoc, beacon flood, and evil-twin +
  captive portal. The ESP **cannot reliably capture WPA handshakes/PMKID**
  (promiscuous data frames are unreliable on the ESP8266 — stated in the
  firmware's own README), and neither the Pi's internal WiFi nor the ESP
  supports monitor mode. Therefore **WiFi handshake capture + cracking is out
  of v1**. If the user later adds a monitor-mode USB adapter (e.g. Alfa
  AWUS036NHA/AR9271 or AWUS036ACM/MT7612U), the Pi runs the full
  hcxdumptool/hcxpcapngtool/aircrack chain itself (a port of the user's existing
  `kali-handshake.sh`), and the greyed-out crack feature activates. v1 ships
  without it.
- **Scope/authorization:** Red-team tooling intended for the user's own and
  explicitly authorized engagements. The UI's "armed" state and deliberate
  action selection are there so transmitting/attacking is always an explicit act.

## 6. Architecture (decided)

```
                 ┌───────────────────────────────┐
                 │  Raspberry Pi 5 (Raspberry Pi  │
                 │  OS 64-bit, Bookworm)          │
                 │                                │
  Waveshare 5"   │  ┌──────────────┐  Chromium    │
  DSI touch ─────┼──│ YEETUZ-X GUI │  kiosk        │
                 │  │ (local web)  │               │
                 │  └──────┬───────┘               │
                 │         │ HTTP/WebSocket (local)│
                 │  ┌──────┴───────┐               │
                 │  │ Python backend│  systemd svc  │
                 │  │ (FastAPI)     │               │
                 │  └──┬────┬────┬──┘               │
                 └─────┼────┼────┼──────────────────┘
          USB-serial   │    │    │  USB-serial / USB
            ┌──────────┘    │    └──────────┐
       ┌────┴────┐    ┌─────┴─────┐    ┌────┴─────┐
       │ Flipper │    │  ESP8266  │    │  Pico 2  │
       │  (CLI)  │    │ (pentool  │    │ (HW multi│
       │         │    │ firmware) │    │  -tool)  │
       └─────────┘    └───────────┘    └────┬─────┘
                                     jumper │ to target
                                       cables│ UART/SPI/I2C
                                       ┌─────┴─────┐
                                       │  target   │
                                       │  board    │
                                       └───────────┘
```

**Stack (agent's calls, open to override):**

- **OS:** Raspberry Pi OS 64-bit (Bookworm).
- **Frontend:** Local single-page web app in the existing **YEETUZ-X lime
  "operator" theme** (reuse the design tokens from the Yeetuz-X desktop/site
  theme). Rendered by **Chromium in kiosk mode**, launched at boot. Boot splash
  via **Plymouth** (YEETUZ-X logo) handing off to the app's own intro animation.
- **Backend:** **Python + FastAPI**, serving the app and a WebSocket for live
  updates. Talks to devices with **pyserial**; runs tools via subprocess.
- **Device I/O:**
  - Flipper: Flipper **CLI over USB-serial** (`/dev/ttyACMx`) — `storage`,
    `subghz`, `nfc`, `ir`, `ibutton`, etc. File push/pull via the CLI `storage`
    commands.
  - ESP8266: driven over **USB-serial**. The user's existing firmware
    (`~/esp8266-pentool/esp8266-pentool.ino`) already exposes recon commands on
    serial (`sel`, `survey`, `sniff`, `detect`, `track`) but drives its attacks
    from a hosted web UI. **Build task:** extend the firmware's serial parser to
    add attack commands (deauth / beacon / evil-twin / stop) so the Pi
    orchestrates everything over USB; the firmware's own web UI is kept as a
    fallback. Reflash via **esptool.py** / arduino-cli from the hub's HW/flash
    flow.
  - Pico 2: serial for tool modes; flash via **picotool** / mounting the
    `RPI-RP2` mass-storage in BOOTSEL and copying the UF2.
- **External tools invoked:** aircrack-ng / hashcat (handshakes), libnfc +
  mfoc/mfcuk or equivalent (MIFARE), nmap (network), sigrok/Pulse-style capture
  or a custom PIO logic-capture reader (Pico logic analyzer), plus the Flipper's
  own protocol handling for RF.
- **Service/boot:** systemd unit starts the backend; a kiosk autostart launches
  Chromium full-screen pointed at `localhost`. Device hot-plug handled via udev
  + reconnect logic; a missing device greys out its category.
- **Loot:** `~/yeetuz-x-hub/loot/<category>/<timestamp>-<label>/…` on the Pi,
  one subtree per category, auto-populated and labeled for reporting.

**Behavior decisions (agent's calls):**

- **Device arbitration.** Each satellite is a single radio/serial link that can
  only be in one mode at a time, so the ambient live monitor cannot run *on the
  same device* as a foreground job. The backend owns a per-device lock: starting
  an on-demand action (deauth, Sub-GHz replay, NFC read, …) **suspends** that
  device's contribution to the live monitor, grants it to the job, and
  **resumes** the ambient scan when the job ends. The UI marks that lane as
  "paused — job running." Devices not in use keep feeding the monitor. (So the
  monitor is "always on" in aggregate, honestly reflecting per-device pauses.)
- **"Armed" state.** The top-bar ARMED toggle is a **global master safety**:
  while DISARMED, no action that transmits or attacks can fire (recon/read-only
  actions still work). **Disarming aborts any in-flight TX/attack.** Arming is
  necessary but not sufficient for destructive actions — those (deauth,
  beacon, evil-twin, SPI/I2C write-back, HID payload) still require a per-fire
  confirm. The live monitor and passive scan are read-only and run regardless of
  armed state.
- **"Devices" feed.** The live monitor's device stream is sourced from: WiFi
  clients/stations seen by the ESP recon, NFC/RFID tags read by the Flipper, and
  USB connection status of the three satellites. **No BLE in v1** — none of the
  hardware (ESP8266 is 2.4 GHz WiFi only; Pico 2 is non-wireless; Flipper BLE
  over CLI is limited) provides a reliable BLE scan source.

**Repo & deployment (agent's call):** Built here as a git repo at
`~/yeetuz-x-hub` with an `install.sh` that provisions everything on the Pi
(packages, DSI driver, Python env, systemd service, kiosk autostart, loot dirs).
Flow: user flashes the SD and enables SSH → agent deploys over SSH and runs the
installer → first boot comes up straight into the console.

## 7. Left to the Builder

- Exact internal module/file structure of the backend and frontend.
- The precise serial command framing for the ESP pentool (read from the existing
  firmware/repo the user already has).
- Choice of logic-analyzer implementation detail on the Pico (sigrok-compatible
  firmware vs. custom PIO reader) — pick whichever is most reliable at build time.
- Visual micro-details, transitions, and the exact boot animation, within the
  YEETUZ-X theme.
- Error/empty/disconnected states for each panel (must exist; exact copy and
  styling are the builder's).
- Which wordlists ship by default and where they live.

## 8. Open Items to Confirm During Build

- Exact Waveshare 5" model → correct DSI overlay and touch calibration/rotation.
- Pi hostname/IP and SSH key for the deploy step (set in Raspberry Pi Imager
  when flashing the SD). Serial/device integration can only be fully validated
  on the Pi with the satellites attached.

**Resolved since first draft:**

- ESP firmware located and read (`~/esp8266-pentool`); serial parser exists and
  will be extended for attacks (§6). Its web UI is the current attack surface.
- WiFi handshake capture/crack is **out of v1** (ESP can't capture; no
  monitor-mode adapter). Feature ships disabled, activates if an adapter is
  added later.
- Power: wall 27W USB-C or 20,000 mAh USB power bank; indicator = power health +
  WALL/PACK, not a true percentage (no fuel-gauge HAT).

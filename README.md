# YEETUZ-X Hub

A boot-to-dashboard pentest console for the Raspberry Pi 5. A FastAPI backend
(bound to `127.0.0.1:8080`) drives a full-screen Chromium kiosk on a **7"
1024×600 DSI touchscreen** (the 5" 800×480 panel is a supported fallback — the
layout drops to two columns below 960px). Satellites (Flipper Zero, ESP8266,
**ESP32 Marauder**, Pico) attach over USB-serial; the dashboard shows their live
rail status, a global **ARMED** master-safety, a power indicator, and a
passive-scan feed from both WiFi radios.

The **WiFi** tile carries two radios under one rail item — the ESP8266 pentool
and the ESP32 Marauder — switchable from a source toggle. The Marauder adds
PMKID/handshake capture, which feeds the **LAB → Crack WPA (hashcat)** action;
that button is enabled only when a real `.hc22000` capture exists under `loot/`,
never merely because the radio is connected. Every transmit/attack action
(deauth, beacon, evil-portal, handshake-with-deauth) is refused server-side
unless **ARMED**; clientless recon (scan, PMKID, wardrive, packet-monitor) runs
disarmed. The two WiFi radios can share a USB VID:PID, so the hub disambiguates
them by a **firmware probe**, not by the `/dev` path.

Fully local and offline: the service binds the loopback interface only, and the
only network access in the whole stack is `apt` + `pip` during install.

---

## Repository layout

```
backend/            FastAPI app, device manager, adapters, live monitor
  serve.py          production entrypoint — uvicorn on 127.0.0.1:8080, serves frontend at /
frontend/           dashboard shell (index.html, theme.css, app.js, boot.js)
requirements.txt    Python deps (installed into .venv on the Pi)
provision/          everything that turns a flashed Pi into the hub:
  FLASH-SD.md       the one manual step — flashing Raspberry Pi OS with Imager
  install.sh        idempotent on-Pi installer (apt, venv, DSI, Plymouth, service, kiosk)
  yeetuz-x-hub.service   systemd unit (runs serve.py in the venv as the pi user)
  kiosk.sh          waits for the backend probe, then launches Chromium --kiosk
  config-dsi.snippet     Waveshare DSI overlay — 5" 800x480 default + 7" 1024x600 variant
  plymouth/yeetuz-x/     lime-on-black boot splash theme (script module, no binaries)
tests/              dev-host test suite (pytest)
loot/               capture/output folders (wifi/<ts>-<label>/ holds creds + captures)
```

## How it fits together

1. **Flash** the SD card once by hand (`provision/FLASH-SD.md`).
2. **Deploy** the repo to the Pi and run `provision/install.sh` (below).
3. On reboot: Plymouth shows the YEETUZ-X splash → the desktop session starts →
   `yeetuz-x-hub.service` launches the backend → the kiosk autostart runs
   `kiosk.sh`, which waits for `GET /api/status` to return 200 and then opens
   Chromium full-screen on `http://127.0.0.1:8080`.

---

## DEPLOY (run from your dev host, targeting the flashed Pi)

> Prerequisite: the Pi is flashed and reachable — see `provision/FLASH-SD.md`
> and the recorded hostname/IP/user there. Replace `pi@yeetuz-x-hub.local`
> with your recorded values.
>
> **OS:** Raspberry Pi OS (64-bit Bookworm) is the primary target, but
> `install.sh` also runs on **Kali ARM** (and other 64-bit Debian-based Pi
> images): it auto-detects the user (`pi`/`kali`/…), the chromium binary, and
> the boot-config path. On Kali the user is `kali`, so the repo lives at
> `/home/kali/yeetuz-x-hub`.
>
> **Auto-login (opt-in):** on images that boot to a greeter (Kali ARM), the
> kiosk only appears after someone logs in. To start it unattended, run the
> installer with `sudo YEETUZX_AUTOLOGIN=1 ./provision/install.sh`. This is
> **off by default on purpose**: the kiosk account is sudo-capable, so
> auto-login makes physical access to the panel equivalent to root. Enable it
> only on a physically trusted appliance; for a hardened kiosk, run the desktop
> session as a dedicated non-sudo user. Re-running without the flag removes the
> auto-login drop-in again.

**Option 0 — `deploy.sh` (recommended one-shot, run from the dev host):**

```sh
./deploy.sh pi@yeetuz-x-hub.local
```

Rsyncs the repo to the Pi (excluding `.venv`, `.git`, caches, and `loot/`), then
runs `provision/install.sh` and reboots. Flags: `--dry-run` (preview only),
`--no-install` (copy only), `--no-reboot`. Re-run it any time to push updates —
the installer is idempotent. For the 7" panel it warns if the DSI overlay is
still set to 5". `./deploy.sh --help` lists everything.

**Option A — git clone on the Pi** (if the repo is reachable from the Pi):

```sh
ssh pi@yeetuz-x-hub.local
git clone <your-repo-url> ~/yeetuz-x-hub
cd ~/yeetuz-x-hub
sudo ./provision/install.sh
sudo reboot
```

**Option B — rsync from the dev host** (no git on the Pi):

```sh
# from the repo root on your dev host:
rsync -av --exclude '.venv' --exclude '.git' --exclude '__pycache__' \
    ./ pi@yeetuz-x-hub.local:~/yeetuz-x-hub/
ssh pi@yeetuz-x-hub.local 'cd ~/yeetuz-x-hub && sudo ./provision/install.sh && sudo reboot'
```

`install.sh` is **idempotent** — re-run it after pulling updates; it won't
duplicate the boot-config overlay, re-enable an already-enabled service, or
rebuild an existing venv.

> **Serial ports:** you do **not** need to pin which USB port is which radio.
> `serve.py` firmware-probes the candidate ports and binds the ESP8266 vs the
> ESP32 Marauder by their responses (they can share a CP2102 VID:PID). The env
> overrides `YEETUZX_ESP_PORT` (default `/dev/ttyUSB0`), `YEETUZX_MARAUDER_PORT`
> (default `/dev/ttyUSB1`) and `YEETUZX_FLIPPER_PORT` (default `/dev/ttyACM0`)
> are just the candidate pool / fallback when a probe finds nothing at boot.

> **DSI overlay (7" panel):** `config-dsi.snippet` ships the 5" 800x480 overlay
> as the *active default* and the **7" 1024×600 variant commented out below it**.
> For the 7" build you must, after confirming your exact panel model against the
> Waveshare wiki (`ls /boot/firmware/overlays | grep -i dsi`): comment out the
> `vc4-kms-dsi-waveshare-800x480` line, uncomment exactly one 7" panel overlay
> (e.g. `vc4-kms-dsi-waveshare-panel,7_0_inch`), and set the KMS rotation on the
> `/boot/firmware/cmdline.txt` line (`video=DSI-1:1024x600@60,rotate=90`) — the
> legacy `display_lcd_rotate` knob is a no-op under KMS. Edit the snippet before
> the first `install.sh`, or edit `/boot/firmware/config.txt` + `cmdline.txt` on
> the Pi and reboot. The snippet documents each step inline.

---

## ON-PI VERIFICATION CHECKLIST  ← run on the Pi after deploy + reboot

> These require the physical Pi, the DSI panel, and the satellites, so they are
> **not** run on the dev host. Walk through them after the first boot.

- [ ] **Boot splash:** the lime-on-black **YEETUZ-X** Plymouth splash appears
      during boot (not the default rainbow/Pi splash).
- [ ] **Dashboard full-screen (7" layout):** the dashboard fills the 7" 1024×600
      DSI panel in the kiosk (no desktop, no browser chrome, no scrollbars), and
      the **right-hand action aside is visible** beside the live monitor (the
      three-column layout). On an 800×480 fallback panel the aside is hidden and
      the category controls open as an overlay instead — both must work.
- [ ] **Touch works + correctly rotated:** tapping rail items / the ARMED toggle
      registers at the right spot; touch axes are not mirrored or 90° off. (If
      off, fix the rotation/`invx`/`invy`/`swapxy` flags in
      `config-dsi.snippet` and re-run the installer.)
- [ ] **Flipper → READY:** plug in the Flipper Zero; its rail flips to **READY**
      within a few seconds.
- [ ] **ESP8266 → READY:** plug in the ESP8266; the WiFi rail tile lights.
- [ ] **ESP32 Marauder → READY + correct port binding:** plug in the Marauder
      (its own USB port). The WiFi tile stays lit, and in the WiFi panel the
      **source toggle** can switch to **Marauder** (it is only enabled when the
      Marauder is up). Critically, with BOTH the ESP8266 and Marauder plugged in,
      each binds to the right radio even though they can share a VID:PID — scan
      on each source returns that radio's APs, not the other's.
- [ ] **ARMED gating (both radios):** with **DISARMED**, every `action--attack`
      button (deauth/beacon/evil/handshake) is disabled; recon (scan, PMKID,
      wardrive) still works. Arming enables the attacks; disarming aborts them.
- [ ] **Capture → crack enablement:** run a Marauder **PMKID**/**Handshake**
      capture; after a `.pcap` is pulled to `loot/wifi/.../` and converted to
      `.hc22000` (via `hcxpcapngtool`, or copied in over the SD reader), the LAB
      **Crack WPA (hashcat)** button enables. It must stay **disabled** when no
      `.hc22000` exists — connection alone never enables it.
- [ ] **Flipper console:** with the Flipper READY, the **FLIPPER** rail tile opens
      the console. **INFO** prints device info; **BROWSE SD** lists `/ext`, and
      **PULL** on a text file (`.txt .log .csv .json .md .nfc .sub .ibtn .rfid .ir`)
      writes it to `loot/flipper/`. A binary file (`.fap`, `.bm`) is refused. Send
      `power info` from the CLI line; send `storage remove /ext/x` and confirm it
      is refused (400, not_allowed). **LAUNCH** with an installed app name (e.g.
      `Snake Game`) opens it on the device. Launch is **ARMED-gated** (409 while
      DISARMED, on both LAUNCH and `loader open` via CLI), since an app can transmit. Unverified until run on hardware:
      the exact `storage read` header format and whether `loader open` takes
      app names with spaces.
- [ ] **Pico:** _not wired in this plan._ `serve.py` registers Flipper, ESP, and
      Marauder; the HW tile stays dimmed/DISCONNECTED until Pico wiring arrives
      in a later plan — do not expect it to flip to READY yet.
- [ ] **Unplug → DISCONNECTED, no crash:** unplug one satellite; its rail marks
      **DISCONNECTED** and the hub keeps running (service does not crash; the
      others are unaffected).
- [ ] **Passive scan populates:** with a WiFi radio READY, the passive-scan box
      populates with AP sightings from the live monitor.

### Handy service checks on the Pi

```sh
systemctl status yeetuz-x-hub.service          # should be active (running)
journalctl -u yeetuz-x-hub.service -f          # live backend logs
curl -s http://127.0.0.1:8080/api/status       # readiness probe → JSON, 200
```

---

## Dev-host tests

From the repo root on the dev host:

```sh
.venv/bin/python -m pytest -q
```

`tests/test_install_shellcheck.py` lints the provisioning scripts
(`shellcheck`, falling back to `bash -n` if shellcheck is absent) and asserts
the systemd unit and DSI snippet invariants. It does **not** touch the Pi.

## Phone PWA (`/m/`)

A mobile console for the same hub: Status, Flipper, ESP8266 WiFi and Marauder tabs,
with the same ARM gate and scope rules as the kiosk. Source is in `mobile/`.

Local only (default, kiosk-safe):

    http://127.0.0.1:8080/m/

Remote access from the phone (opt-in, token required):

    export YEETUZX_TOKEN="$(openssl rand -hex 24)"   # keep this secret
    export YEETUZX_BIND=192.168.1.50                  # the Pi's LAN address
    export YEETUZX_HOSTS="192.168.1.50,yeetuz-x.local"
    export YEETUZX_ORIGINS="http://192.168.1.50:8080"
    .venv/bin/python backend/serve.py

Open `http://192.168.1.50:8080/m/` on the S23+ and log in with the token. The hub
refuses to bind a non-loopback address unless `YEETUZX_TOKEN` is set.

Notes:
- With a token set, `/api/*` and `/ws` require it (`Authorization: Bearer …` for
  HTTP; `Sec-WebSocket-Protocol: yzx-auth, <token>` for the WebSocket, so the token
  is never in a URL or an access log). Direct loopback clients (the kiosk) are exempt
  from `/api` and `/ws` only. Any request carrying `X-Forwarded-For` / `Forwarded`
  must authenticate. The interactive shell `/ws/term` always needs the token when one
  is set, and refuses requests without an `Origin` header.
- Service workers and "install to home screen" need a secure context. Plain
  `http://<LAN-IP>` gives the page and the login, but not offline caching. For a
  proper install, serve it over HTTPS, for example with `tailscale serve`, and
  add that host to `YEETUZX_HOSTS` and `YEETUZX_ORIGINS`.
- Keep this to the Pi's LAN or a Tailscale tailnet. Do not port-forward it to the internet.

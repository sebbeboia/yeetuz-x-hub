# YEETUZ-X Hub

A boot-to-dashboard pentest console for the Raspberry Pi. A FastAPI backend
(bound to `127.0.0.1:8080`) drives a full-screen Chromium kiosk on a 5" Waveshare
DSI touchscreen. Satellites (Flipper Zero, ESP8266, Pico) attach over USB-serial;
the dashboard shows their live rail status, a global **ARMED** master-safety, a
power indicator, and a passive-scan feed from the ESP.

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
  config-dsi.snippet     Waveshare DSI overlay (DEFAULT — confirm for your panel)
  plymouth/yeetuz-x/     lime-on-black boot splash theme (script module, no binaries)
tests/              dev-host test suite (pytest)
loot/               capture/output folders (populated by later plans)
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

> **DSI overlay:** `config-dsi.snippet` ships a *sane default* overlay line for
> the common Waveshare 5" DSI (800x480). **Confirm it against your exact panel
> model** before trusting it — the snippet documents how. If the display is
> blank or touch is rotated after boot, adjust the overlay / rotation there and
> re-run the installer (or edit `/boot/firmware/config.txt` directly).

---

## ON-PI VERIFICATION CHECKLIST  ← run on the Pi after deploy + reboot

> These require the physical Pi, the DSI panel, and the satellites, so they are
> **not** run on the dev host. Walk through them after the first boot.

- [ ] **Boot splash:** the lime-on-black **YEETUZ-X** Plymouth splash appears
      during boot (not the default rainbow/Pi splash).
- [ ] **Dashboard full-screen:** the dashboard fills the 5" DSI panel in the
      kiosk (no desktop, no browser chrome, no scrollbars).
- [ ] **Touch works + correctly rotated:** tapping rail items / the ARMED toggle
      registers at the right spot; touch axes are not mirrored or 90° off. (If
      off, fix the rotation/`invx`/`invy`/`swapxy` flags in
      `config-dsi.snippet` and re-run the installer.)
- [ ] **Flipper → READY:** plug in the Flipper Zero; its rail flips to **READY**
      within a few seconds.
- [ ] **ESP → READY:** plug in the ESP8266; its rail flips to **READY**.
- [ ] **Pico:** _not wired in this plan._ `serve.py` registers only the Flipper
      and ESP satellites, so the HW tile stays dimmed/DISCONNECTED until Pico
      wiring arrives in a later plan — do not expect it to flip to READY yet.
- [ ] **Unplug → DISCONNECTED, no crash:** unplug one satellite; its rail marks
      **DISCONNECTED** and the hub keeps running (service does not crash; the
      others are unaffected).
- [ ] **ARMED toggle:** toggling **ARMED** flips the global master-safety state
      and the UI reflects it; disarming aborts an armed action.
- [ ] **Passive scan populates:** with the ESP READY, the passive-scan box
      populates with AP sightings from the ESP feed.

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

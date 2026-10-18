# FLASH-SD — prepare the SD card for the YEETUZ-X Hub

This is the **one physical step you perform by hand.** Everything after flashing
is automated by `provision/install.sh` running on the Pi.

You flash **Raspberry Pi OS (64-bit, Bookworm)** to the SD card with Raspberry Pi
Imager, preconfiguring hostname, SSH, WiFi and locale so the Pi comes up
headless and reachable over the network for the first deploy.

---

## 1. Install Raspberry Pi Imager

Get it from <https://www.raspberrypi.com/software/> (Linux: `sudo apt install
rpi-imager`, or the AppImage). Insert the target SD card (8 GB minimum; 16 GB+
recommended).

## 2. Choose the OS

In Imager:

- **Device:** your Pi model (e.g. Raspberry Pi 4 / 5).
- **Operating System → Raspberry Pi OS (other) → `Raspberry Pi OS (64-bit)`**
  — the full desktop Bookworm image. **Do NOT pick Lite** (the kiosk needs a
  desktop session) and **do NOT pick a 32-bit image** (the hub targets 64-bit).

## 3. Open the advanced / OS customisation settings

Click the **gear / "Edit Settings"** (Imager asks "Would you like to apply OS
customisation settings?" → **Edit Settings**). Set ALL of the following:

### General tab
- [ ] **Set hostname:** `yeetuz-x-hub` (or your choice — record it below).
- [ ] **Set username and password:** username `pi` (the installer defaults to
      the `pi` user; if you choose another, that's fine — the installer detects
      the actual owner). Set a strong password.
- [ ] **Configure wireless LAN:** your WiFi **SSID + password**, and set the
      **Wireless LAN country** (e.g. `NO`) so the radio is enabled.
- [ ] **Set locale settings:** your **time zone** (e.g. `Europe/Oslo`) and
      **keyboard layout** (e.g. `no`).

### Services tab
- [ ] **Enable SSH** → **"Allow public-key authentication only"** (preferred).
      Paste your public key (`cat ~/.ssh/id_ed25519.pub`). If you have no key,
      "Use password authentication" works but is weaker.

### Options tab
- [ ] Leave eject-when-finished enabled; telemetry off is fine.

## 4. Write

**Save** the settings, then **Write**. Confirm the erase prompt and wait for
"Write Successful". Eject.

## 5. First boot

Insert the SD card into the Pi, connect the **5" Waveshare DSI panel** (ribbon to
the DSI port, power/GND per the panel wiki), and power on. Give it ~1–2 minutes
to join WiFi on first boot.

Find the Pi on the network:

```sh
ping yeetuz-x-hub.local                 # mDNS, if your network supports it
# or discover its IP from your router's DHCP leases / an nmap sweep:
nmap -sn 192.168.1.0/24
```

---

## 6. RECORD THE PI DETAILS HERE  ← fill this in once known

> Fill these in after first boot; the deploy steps in `../README.md` use them.

| Field                  | Value                                   |
| ---------------------- | --------------------------------------- |
| Hostname               | `________________________`  (e.g. yeetuz-x-hub) |
| IP address             | `________________________`              |
| SSH user               | `________________________`  (e.g. pi)   |
| SSH auth               | ☐ public key   ☐ password               |
| Waveshare panel model  | `________________________`  (confirm DSI overlay!) |
| Date flashed           | `________________________`              |

---

Next: SSH in and follow **DEPLOY** in [`../README.md`](../README.md).

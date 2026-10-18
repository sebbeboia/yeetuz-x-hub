#!/usr/bin/env bash
# YEETUZ-X Hub — on-Pi installer.
#
# Run this ON the Raspberry Pi *after* flashing Raspberry Pi OS (64-bit,
# Bookworm) and cloning/rsyncing this repo onto it. It is idempotent: every
# step guards against duplicate work, so re-running it is safe.
#
#   sudo ./provision/install.sh
#
# What it does:
#   1. apt-get installs system packages (Python venv, Chromium, Plymouth, and
#      the pentest tools later plans use).
#   2. Creates a Python venv at the repo root and installs requirements.txt.
#   3. Appends the Waveshare DSI overlay to the boot config (guarded).
#   4. Installs + selects the YEETUZ-X Plymouth boot theme.
#   5. Installs + enables the systemd service (templated to this repo + user).
#   6. Installs the Chromium kiosk autostart for the desktop session.
#
# Nothing here reaches the network except apt + pip; the hub itself is fully
# local and binds 127.0.0.1 only.
set -euo pipefail

# --- resolve paths and the owning (non-root) user -----------------------------
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null 2>&1 && pwd)"
REPO_DIR="$(cd -- "${SCRIPT_DIR}/.." >/dev/null 2>&1 && pwd)"

log() { printf '\033[38;2;157;255;0m[yeetuz-x-install]\033[0m %s\n' "$*"; }
warn() { printf '[yeetuz-x-install] WARNING: %s\n' "$*" >&2; }
die() { printf '[yeetuz-x-install] ERROR: %s\n' "$*" >&2; exit 1; }

# This script must run as root (apt, /boot, /etc/systemd, /usr/share/plymouth).
if [ "$(id -u)" -ne 0 ]; then
    die "must run as root — re-run with: sudo $0"
fi

# The user who should own the venv and run the service / kiosk. Prefer the
# invoking sudo user; otherwise the owner of the repo; never 'root'.
RUN_USER="${SUDO_USER:-}"
if [ -z "${RUN_USER}" ] || [ "${RUN_USER}" = "root" ]; then
    RUN_USER="$(stat -c '%U' "${REPO_DIR}")"
fi
if [ "${RUN_USER}" = "root" ]; then
    die "could not determine a non-root owner for ${REPO_DIR}; run via sudo as the pi user"
fi
RUN_HOME="$(getent passwd "${RUN_USER}" | cut -d: -f6)"
[ -n "${RUN_HOME}" ] || die "could not resolve home directory for ${RUN_USER}"

log "repo:    ${REPO_DIR}"
log "user:    ${RUN_USER} (home: ${RUN_HOME})"

# --- 1. system packages -------------------------------------------------------
# Chromium is 'chromium-browser' on older Pi OS and 'chromium' on Bookworm;
# ask for whichever apt knows about so the install does not abort.
CHROMIUM_PKG="chromium-browser"
if ! apt-cache show chromium-browser >/dev/null 2>&1; then
    CHROMIUM_PKG="chromium"
fi

PACKAGES=(
    python3-venv
    python3-pip
    curl
    "${CHROMIUM_PKG}"
    plymouth
    plymouth-themes
    nmap
    libnfc-bin
    aircrack-ng
    hcxtools
    shellcheck
)

log "installing apt packages: ${PACKAGES[*]}"
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
# Do not abort the whole run if an optional tool is unavailable on this release;
# install what we can and report the rest.
if ! apt-get install -y --no-install-recommends "${PACKAGES[@]}"; then
    warn "a package failed to install in one batch; retrying individually"
    for pkg in "${PACKAGES[@]}"; do
        apt-get install -y --no-install-recommends "${pkg}" \
            || warn "could not install '${pkg}' — continuing"
    done
fi

# --- 2. python venv + requirements -------------------------------------------
VENV_DIR="${REPO_DIR}/.venv"
if [ ! -x "${VENV_DIR}/bin/python" ]; then
    log "creating venv at ${VENV_DIR}"
    sudo -u "${RUN_USER}" python3 -m venv "${VENV_DIR}"
else
    log "venv already present at ${VENV_DIR}"
fi

log "installing Python requirements into the venv"
sudo -u "${RUN_USER}" "${VENV_DIR}/bin/python" -m pip install --upgrade pip
sudo -u "${RUN_USER}" "${VENV_DIR}/bin/python" -m pip install -r "${REPO_DIR}/requirements.txt"

# --- 3. Waveshare DSI overlay in the boot config -----------------------------
# Bookworm moved the config to /boot/firmware/config.txt; fall back to the old
# path on older images.
BOOT_CONFIG="/boot/firmware/config.txt"
if [ ! -f "${BOOT_CONFIG}" ]; then
    BOOT_CONFIG="/boot/config.txt"
fi
DSI_MARKER="# === YEETUZ-X Hub — Waveshare 5\" DSI display"

if [ ! -f "${BOOT_CONFIG}" ]; then
    warn "no boot config found (${BOOT_CONFIG}); skipping DSI overlay — add config-dsi.snippet manually"
elif grep -qF "${DSI_MARKER}" "${BOOT_CONFIG}"; then
    log "DSI overlay already present in ${BOOT_CONFIG}; leaving it untouched"
else
    log "appending DSI overlay to ${BOOT_CONFIG} (confirm the overlay for your panel!)"
    printf '\n' >>"${BOOT_CONFIG}"
    cat "${SCRIPT_DIR}/config-dsi.snippet" >>"${BOOT_CONFIG}"
    warn "DSI overlay uses a DEFAULT line — confirm it matches your Waveshare model (see config-dsi.snippet)"
fi

# --- 4. Plymouth boot theme ---------------------------------------------------
PLYMOUTH_SRC="${SCRIPT_DIR}/plymouth/yeetuz-x"
PLYMOUTH_DST="/usr/share/plymouth/themes/yeetuz-x"
if [ -d "${PLYMOUTH_SRC}" ]; then
    log "installing Plymouth theme to ${PLYMOUTH_DST}"
    mkdir -p "${PLYMOUTH_DST}"
    cp -f "${PLYMOUTH_SRC}/"* "${PLYMOUTH_DST}/"

    if command -v plymouth-set-default-theme >/dev/null 2>&1; then
        # -R rebuilds the initramfs so the theme is used at next boot.
        log "selecting YEETUZ-X Plymouth theme (rebuilding initramfs)"
        plymouth-set-default-theme -R yeetuz-x || warn "plymouth-set-default-theme failed"
    else
        warn "plymouth-set-default-theme not found; theme copied but not selected"
    fi
else
    warn "Plymouth theme source missing at ${PLYMOUTH_SRC}; skipping"
fi

# --- 5. systemd service -------------------------------------------------------
# Template the shipped unit to this repo path, venv, and user so the service is
# correct wherever the repo was cloned.
SERVICE_SRC="${SCRIPT_DIR}/yeetuz-x-hub.service"
SERVICE_DST="/etc/systemd/system/yeetuz-x-hub.service"
log "installing systemd unit to ${SERVICE_DST}"
sed \
    -e "s#^User=.*#User=${RUN_USER}#" \
    -e "s#^Group=.*#Group=${RUN_USER}#" \
    -e "s#^WorkingDirectory=.*#WorkingDirectory=${REPO_DIR}#" \
    -e "s#^ExecStart=.*#ExecStart=${VENV_DIR}/bin/python backend/serve.py#" \
    -e "s#^Documentation=.*#Documentation=file://${REPO_DIR}/README.md#" \
    "${SERVICE_SRC}" >"${SERVICE_DST}"

systemctl daemon-reload
systemctl enable yeetuz-x-hub.service
log "service enabled (starts on next boot into graphical.target)"

# --- 6. Chromium kiosk autostart ---------------------------------------------
# XDG autostart .desktop in the user's session launches kiosk.sh once the
# desktop (labwc/wayfire/LXDE) is up. kiosk.sh waits for the backend probe.
chmod +x "${SCRIPT_DIR}/kiosk.sh"
AUTOSTART_DIR="${RUN_HOME}/.config/autostart"
AUTOSTART_FILE="${AUTOSTART_DIR}/yeetuz-x-kiosk.desktop"
log "installing kiosk autostart to ${AUTOSTART_FILE}"
sudo -u "${RUN_USER}" mkdir -p "${AUTOSTART_DIR}"
sudo -u "${RUN_USER}" tee "${AUTOSTART_FILE}" >/dev/null <<EOF
[Desktop Entry]
Type=Application
Name=YEETUZ-X Hub Kiosk
Comment=Launch the hub dashboard full-screen once the backend is ready
Exec=${SCRIPT_DIR}/kiosk.sh
X-GNOME-Autostart-enabled=true
NoDisplay=true
EOF

log "done. Reboot the Pi to boot into the YEETUZ-X Hub kiosk."
log "verify against the checklist in ${REPO_DIR}/README.md"

#!/usr/bin/env bash
# YEETUZ-X Hub — one-shot deploy from the dev host to the Raspberry Pi.
#
# This repo has NO git remote, so deployment is file-based: it rsyncs the repo
# to the Pi and runs the on-Pi installer. Run it FROM this dev host (not on the
# Pi), targeting a Pi that is already flashed (Raspberry Pi OS 64-bit Bookworm,
# desktop) and reachable over SSH — see provision/FLASH-SD.md.
#
#   ./deploy.sh pi@yeetuz-x-hub.local
#   ./deploy.sh pi@192.168.1.42 ~/yeetuz-x-hub
#   HOST=yeetuz-x-hub.local USER=pi ./deploy.sh
#
# Flags:
#   --no-install   rsync only; do not run provision/install.sh on the Pi
#   --no-reboot    run the installer but do not reboot afterwards
#   --dry-run      show what rsync would transfer, change nothing
#   --delete       mirror: delete Pi-side files absent here (NEVER touches the
#                  excludes below, so captured loot and the Pi venv are safe)
#   -h, --help     this help
#
# It never pushes .venv (built for this host), .git, caches, the local SDD
# ledger, or loot/ (the Pi's captures are the real ones — never clobber them).
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null 2>&1 && pwd)"
REPO_DIR="${SCRIPT_DIR}"

log() { printf '\033[38;2;157;255;0m[yeetuz-x-deploy]\033[0m %s\n' "$*"; }
warn() { printf '[yeetuz-x-deploy] WARNING: %s\n' "$*" >&2; }
die() { printf '[yeetuz-x-deploy] ERROR: %s\n' "$*" >&2; exit 1; }

# Print the comment header (everything after the shebang up to the first
# non-comment line), stripped of the leading "# ".
usage() {
    awk 'NR==1{next} /^#/{sub(/^# ?/,""); print; next} {exit}' "${BASH_SOURCE[0]}"
    exit "${1:-0}"
}

# --- parse args ---------------------------------------------------------------
TARGET=""
DEST="${DEST:-\$HOME/yeetuz-x-hub}"   # remote path; default to the Pi user's home
RUN_INSTALL=1
DO_REBOOT=1
DRY_RUN=0
MIRROR=0
SSH_PORT="${SSH_PORT:-22}"

for arg in "$@"; do
    case "${arg}" in
        --no-install) RUN_INSTALL=0 ;;
        --no-reboot)  DO_REBOOT=0 ;;
        --dry-run)    DRY_RUN=1 ;;
        --delete)     MIRROR=1 ;;
        -h|--help)    usage 0 ;;
        -*)           die "unknown flag: ${arg} (try --help)" ;;
        *)
            if [ -z "${TARGET}" ]; then
                TARGET="${arg}"
            else
                DEST="${arg}"   # second positional arg is the remote dest path
            fi
            ;;
    esac
done

# Target may come from the arg or from HOST (+ optional USER) env vars.
if [ -z "${TARGET}" ]; then
    [ -n "${HOST:-}" ] || die "no target. Pass [user@]host, or set HOST=... (see --help)"
    if [ -n "${USER_OVERRIDE:-${REMOTE_USER:-}}" ]; then
        TARGET="${USER_OVERRIDE:-${REMOTE_USER}}@${HOST}"
    elif [ -n "${USER:-}" ] && [ "${USER}" != "root" ]; then
        # $USER is this host's login; only use it if it looks intentional.
        TARGET="${USER}@${HOST}"
    else
        TARGET="${HOST}"
    fi
fi

SSH_OPTS=(-p "${SSH_PORT}" -o ConnectTimeout=10)
RSYNC_SSH="ssh -p ${SSH_PORT} -o ConnectTimeout=10"

log "source:  ${REPO_DIR}/"
log "target:  ${TARGET}:${DEST}  (ssh port ${SSH_PORT})"

# --- preflight: is the Pi reachable over SSH? ---------------------------------
if [ "${DRY_RUN}" -eq 0 ]; then
    log "checking SSH reachability…"
    if ! ssh "${SSH_OPTS[@]}" "${TARGET}" true 2>/dev/null; then
        die "cannot SSH to ${TARGET}. Is the Pi booted, on the network, and SSH-enabled? (provision/FLASH-SD.md)"
    fi
fi

# --- preflight: 7\" panel overlay reminder (non-fatal) ------------------------
SNIPPET="${REPO_DIR}/provision/config-dsi.snippet"
if [ -f "${SNIPPET}" ]; then
    # The 5\" overlay is the active default; the 7\" overlays are commented out.
    if grep -Eq '^[[:space:]]*dtoverlay=vc4-kms-dsi-waveshare-800x480' "${SNIPPET}" \
       && ! grep -Eq '^[[:space:]]*dtoverlay=vc4-kms-dsi-waveshare-panel' "${SNIPPET}"; then
        warn "config-dsi.snippet still has the 5\" 800x480 overlay active and the 7\" overlay commented."
        warn "For the 7\" 1024x600 panel, edit provision/config-dsi.snippet BEFORE install (see README 'DSI overlay')."
    fi
fi

# --- rsync the repo to the Pi -------------------------------------------------
RSYNC_FLAGS=(-a --human-readable --info=progress2)
[ "${DRY_RUN}" -eq 1 ] && RSYNC_FLAGS+=(--dry-run)
[ "${MIRROR}" -eq 1 ]  && RSYNC_FLAGS+=(--delete)

# Never transfer host-specific, VCS, cache, local-only, or capture dirs.
EXCLUDES=(
    --exclude '.venv/'
    --exclude '.git/'
    --exclude '__pycache__/'
    --exclude '*.pyc'
    --exclude '.pytest_cache/'
    --exclude '.superpowers/'
    --exclude '.worktrees/'
    --exclude 'loot/'
)

log "rsyncing…"
rsync "${RSYNC_FLAGS[@]}" "${EXCLUDES[@]}" -e "${RSYNC_SSH}" \
    "${REPO_DIR}/" "${TARGET}:${DEST}/"

if [ "${DRY_RUN}" -eq 1 ]; then
    log "dry-run complete — nothing was changed."
    exit 0
fi

if [ "${RUN_INSTALL}" -eq 0 ]; then
    log "files transferred. Skipping install (--no-install)."
    log "Next, on the Pi:  cd ${DEST} && sudo ./provision/install.sh && sudo reboot"
    exit 0
fi

# --- run the on-Pi installer (and optionally reboot) --------------------------
log "running provision/install.sh on the Pi (sudo)…"
REMOTE_CMD="cd \"${DEST}\" && sudo ./provision/install.sh"
if [ "${DO_REBOOT}" -eq 1 ]; then
    REMOTE_CMD="${REMOTE_CMD} && echo '[yeetuz-x-deploy] rebooting…' && sudo reboot"
fi
# -t gives sudo a TTY for a password prompt if the Pi uses one.
ssh -t "${SSH_OPTS[@]}" "${TARGET}" "${REMOTE_CMD}" || {
    # A reboot drops the SSH connection, which ssh reports as a non-zero exit —
    # that is expected and not a failure when we asked for a reboot.
    rc=$?
    if [ "${DO_REBOOT}" -eq 1 ]; then
        log "install done; the Pi is rebooting (SSH dropped as expected)."
    else
        die "remote install failed (exit ${rc})."
    fi
}

log "deploy complete."
if [ "${DO_REBOOT}" -eq 1 ]; then
    log "After reboot: kiosk opens the dashboard on the panel. Walk the checklist in README.md."
else
    log "Reboot the Pi to start the kiosk:  ssh ${TARGET} sudo reboot"
fi

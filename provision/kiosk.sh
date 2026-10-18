#!/usr/bin/env bash
# YEETUZ-X Hub — kiosk launcher.
#
# Autostarted in the graphical session (see install.sh). Waits (bounded) for the
# backend readiness probe, then launches Chromium full-screen against the local
# hub. Handles the `chromium` vs `chromium-browser` binary-name split between
# Raspberry Pi OS releases.
set -euo pipefail

URL="http://127.0.0.1:8080"
PROBE="${URL}/api/status"

# Bounded readiness wait: poll the probe up to MAX_TRIES times (~MAX_TRIES sec).
MAX_TRIES=60
SLEEP_SECS=1

log() { printf '[yeetuz-x-kiosk] %s\n' "$*"; }

wait_for_backend() {
    local tries=0
    while [ "${tries}" -lt "${MAX_TRIES}" ]; do
        if curl -fsS -o /dev/null --max-time 2 "${PROBE}"; then
            log "backend ready after ${tries}s"
            return 0
        fi
        tries=$((tries + 1))
        sleep "${SLEEP_SECS}"
    done
    log "backend did not become ready within ${MAX_TRIES}s; launching anyway"
    return 1
}

pick_chromium() {
    # Prefer chromium-browser (older Pi OS), fall back to chromium (Bookworm).
    if command -v chromium-browser >/dev/null 2>&1; then
        echo "chromium-browser"
    elif command -v chromium >/dev/null 2>&1; then
        echo "chromium"
    else
        log "no chromium binary found (install chromium or chromium-browser)" >&2
        return 1
    fi
}

main() {
    wait_for_backend || true

    local browser
    browser="$(pick_chromium)"

    log "launching ${browser} in kiosk mode -> ${URL}"
    # --app gives a chromeless window; --kiosk forces full-screen. The flags
    # after suppress first-run prompts and session-restore bubbles that would
    # otherwise steal focus on an unattended console.
    exec "${browser}" \
        --kiosk \
        --app="${URL}" \
        --noerrdialogs \
        --disable-infobars \
        --disable-session-crashed-bubble \
        --disable-features=TranslateUI \
        --no-first-run \
        --check-for-update-interval=31536000 \
        --overscroll-history-navigation=0
}

main "$@"

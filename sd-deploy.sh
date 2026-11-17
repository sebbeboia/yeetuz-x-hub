#!/usr/bin/env bash
# YEETUZ-X Hub — offline deploy by copying the repo onto the Pi's SD card.
#
# Use this instead of deploy.sh when you want NO network transfer: put the
# already-flashed SD card (Raspberry Pi OS 64-bit) into a reader on this dev
# host and copy the repo straight into the Pi user's home on the card's rootfs.
# Needs root (mounting ext4 + fixing ownership).
#
#   sudo ./sd-deploy.sh /dev/sdb        # whole disk: auto-pick the ext4 rootfs
#   sudo ./sd-deploy.sh /dev/sdb2       # or name the rootfs partition directly
#   sudo ./sd-deploy.sh /dev/sdb --yes  # skip the confirmation prompt
#
# What it does:
#   1. Verifies the target is a REMOVABLE disk (never your system disk).
#   2. Mounts the ext4 rootfs, confirms it is a Debian/Raspberry Pi OS root.
#   3. rsyncs the repo into <home>/yeetuz-x-hub (same excludes as deploy.sh).
#   4. Fixes ownership to the Pi user, syncs, and unmounts cleanly.
#
# NOTE: this moves only FILES offline. On first boot the Pi still needs network
# ONCE for provision/install.sh's apt step (Chromium, venv, plymouth, tools).
# For the 7" panel, edit provision/config-dsi.snippet BEFORE running this.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null 2>&1 && pwd)"
REPO_DIR="${SCRIPT_DIR}"

log() { printf '\033[38;2;157;255;0m[yeetuz-x-sd]\033[0m %s\n' "$*"; }
warn() { printf '[yeetuz-x-sd] WARNING: %s\n' "$*" >&2; }
die() { printf '[yeetuz-x-sd] ERROR: %s\n' "$*" >&2; exit 1; }

usage() {
    awk 'NR==1{next} /^#/{sub(/^# ?/,""); print; next} {exit}' "${BASH_SOURCE[0]}"
    exit "${1:-0}"
}

# --- parse args ---------------------------------------------------------------
DEVICE=""
ASSUME_YES=0
for arg in "$@"; do
    case "${arg}" in
        --yes|-y)  ASSUME_YES=1 ;;
        -h|--help) usage 0 ;;
        -*)        die "unknown flag: ${arg} (try --help)" ;;
        *)         if [ -z "${DEVICE}" ]; then DEVICE="${arg}"; else die "unexpected arg: ${arg}"; fi ;;
    esac
done

[ "$(id -u)" -eq 0 ] || die "must run as root — re-run with: sudo $0 ${*:-<device>}"
[ -n "${DEVICE}" ] || die "no device. Pass the SD card, e.g. sudo $0 /dev/sdb (see --help)"
[ -b "${DEVICE}" ] || die "${DEVICE} is not a block device. Check 'lsblk'."

# --- resolve the rootfs partition ---------------------------------------------
# If the arg is a whole disk, pick its ext4 partition (Pi OS rootfs). If it is
# already a partition, use it as-is. Derive the parent DISK for the removable
# check either way.
PART=""
if lsblk -dnro TYPE "${DEVICE}" | grep -q '^disk$'; then
    DISK="${DEVICE}"
    # Collect ext4 partitions on this disk; the rootfs is the (largest) ext4 one.
    mapfile -t EXT4_PARTS < <(
        lsblk -nro NAME,FSTYPE "${DEVICE}" | awk '$2=="ext4"{print "/dev/"$1}'
    )
    [ "${#EXT4_PARTS[@]}" -gt 0 ] || die "no ext4 partition found on ${DEVICE}; is it a flashed Pi OS card?"
    PART="${EXT4_PARTS[-1]}"   # Pi OS layout: rootfs is the last/largest ext4 part
else
    PART="${DEVICE}"
    DISK="/dev/$(lsblk -nro PKNAME "${DEVICE}" | head -n1)"
fi

# --- safety: the DISK must be removable (never touch the system disk) ---------
RM_FLAG="$(lsblk -dnro RM "${DISK}" 2>/dev/null | head -n1)"
[ "${RM_FLAG}" = "1" ] || die "${DISK} is not a removable disk (RM=${RM_FLAG:-?}). Refusing — this looks like a fixed/system disk."

FS="$(lsblk -nro FSTYPE "${PART}" | head -n1)"
[ "${FS}" = "ext4" ] || die "${PART} is ${FS:-unknown}, not ext4. That is not the Pi rootfs partition."

log "disk:    ${DISK} (removable)"
log "rootfs:  ${PART} (ext4)"

# --- confirm --------------------------------------------------------------------
if [ "${ASSUME_YES}" -ne 1 ]; then
    lsblk -o NAME,SIZE,FSTYPE,LABEL "${DISK}"
    printf '[yeetuz-x-sd] Copy the repo onto %s ? Type yes to proceed: ' "${PART}"
    read -r REPLY
    [ "${REPLY}" = "yes" ] || die "aborted (you did not type 'yes')."
fi

# --- mount (with guaranteed cleanup) ------------------------------------------
MNT="$(mktemp -d /tmp/yeetuz-x-sd.XXXXXX)"
cleanup() {
    if mountpoint -q "${MNT}" 2>/dev/null; then
        sync
        umount "${MNT}" || warn "could not unmount ${MNT} — do it manually before removing the card"
    fi
    rmdir "${MNT}" 2>/dev/null || true
}
trap cleanup EXIT

log "mounting ${PART} …"
mount "${PART}" "${MNT}" || die "mount failed for ${PART}"

# --- verify it is a Debian / Raspberry Pi OS rootfs ---------------------------
[ -d "${MNT}/home" ] && [ -d "${MNT}/etc" ] && [ -d "${MNT}/bin" ] \
    || die "${PART} does not look like a Linux root filesystem (no /home,/etc,/bin). Wrong partition?"
if [ -f "${MNT}/etc/os-release" ] && ! grep -qiE 'debian|raspbian|raspberry' "${MNT}/etc/os-release"; then
    warn "etc/os-release does not mention Debian/Raspberry Pi — continuing, but double-check this is the right card."
fi

# --- find the target user's home ----------------------------------------------
# Prefer an existing /home/<user>; fall back to 'pi' with uid/gid 1000 if the
# card has not booted yet (the first-boot userconf creates the home then).
TARGET_USER=""
if [ -d "${MNT}/home/pi" ]; then
    TARGET_USER="pi"
else
    TARGET_USER="$(find "${MNT}/home" -mindepth 1 -maxdepth 1 -type d -printf '%f\n' 2>/dev/null | head -n1)"
fi

if [ -n "${TARGET_USER}" ] && [ -d "${MNT}/home/${TARGET_USER}" ]; then
    HOME_DIR="${MNT}/home/${TARGET_USER}"
    OWNER_UID="$(stat -c '%u' "${HOME_DIR}")"
    OWNER_GID="$(stat -c '%g' "${HOME_DIR}")"
else
    TARGET_USER="pi"
    HOME_DIR="${MNT}/home/pi"
    OWNER_UID=1000
    OWNER_GID=1000
    warn "no user home on the card yet (never booted). Staging to /home/pi owned by 1000:1000."
    warn "If your Pi username is NOT 'pi', run install from the real home after first boot instead."
    mkdir -p "${HOME_DIR}"
fi

DEST="${HOME_DIR}/yeetuz-x-hub"
log "user:    ${TARGET_USER} (uid ${OWNER_UID}, gid ${OWNER_GID})"
log "dest:    ${DEST#"${MNT}"}  (on the card)"

# --- copy ---------------------------------------------------------------------
log "copying repo …"
rsync -a --human-readable --info=stats1 \
    --exclude '.venv/' --exclude '.git/' --exclude '__pycache__/' --exclude '*.pyc' \
    --exclude '.pytest_cache/' --exclude '.superpowers/' --exclude '.worktrees/' --exclude 'loot/' \
    "${REPO_DIR}/" "${DEST}/"

log "fixing ownership to ${OWNER_UID}:${OWNER_GID} …"
chown -R "${OWNER_UID}:${OWNER_GID}" "${DEST}"

sync
log "done — unmounting."
# cleanup() (trap) unmounts and removes the temp mountpoint.

cat <<EOF

[yeetuz-x-sd] Next:
  1. Eject the card and put it in the Pi; power on (needs network ONCE for apt).
  2. SSH in (or use a keyboard/screen) and run:
       cd ~/yeetuz-x-hub && sudo ./provision/install.sh && sudo reboot
  3. After reboot, walk the checklist in README.md on the panel.
EOF

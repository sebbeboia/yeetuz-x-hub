# YEETUZ-X Hub — Orbital Recon globe (Plan 4a)

Status: DRAFT, awaiting approval. Not built yet.

## Intent

Put the ORBITAL // RECON attack-surface globe (`~/orbital-recon`) on the 7" hub
as a one-tap view, so the Pi 5 hub shows the globe next to its Flipper,
Marauder and WiFi tools. Read-only viewer: it adds no transmit or attack
capability.

Later (Plan 4b, separate spec): feed hub hardware findings (Marauder scans,
Flipper results) into the globe as events. Not part of this doc.

## Goals

- A "GLOBE" entry in the left rail opens the globe full-screen on the 5" panel (800×480).
- Closing it returns to the hub dashboard with the live monitor still running.
- Works fully offline on the Pi (no network calls from the page).

## Non-goals

- No live Shodan/NVD fetching on the Pi. The hub stays offline by design.
- No changes to orbital-recon's own HTML or its bridge script.
- No hardware events on the globe yet (Plan 4b).

## Anti-goals

- The globe must not weaken the hub's safety model. No ARMED bypass, no new
  write endpoints, and the backend stays bound to 127.0.0.1.
- The globe must not slow the live monitor or the device links on the Pi.

## Constraints

- 5" touch panel, 800×480. The globe must be usable at that size. (The hub also
  supports 7" at 1024×600; the layout is the same, only the overlay is used
  below 960 px width.)
- The baked orbital file is about 1.1 MB and is generated, so it is not committed.
- Pi 5 WebGL performance is unmeasured. Frame rate must be checked on the device.
- Repo `~/yeetuz-x-hub` has uncommitted work from another change (`hashcrack.py`,
  edits to `app.py`, `app.js`, `theme.css`). This plan must not commit or
  overwrite those files.

## Approaches

1. **Full-screen overlay from a rail item (chosen).** A rail item opens an
   iframe at `/orbital/` covering the whole screen, with a close button. On
   the 5" panel the hub is already in its narrow layout, where the aside is
   hidden and the drill-down overlay is used, so this matches existing behaviour.
2. Embed the globe in the aside panel. Too narrow for a useful globe.
3. Separate kiosk process. Loses the hub integration and needs a second
   Chromium.

Chosen: approach 1. Reason: the globe needs the full width, and an overlay
keeps the hub's structure unchanged.

## Design

**Data:** On the dev host, run
`python3 shodan_bridge.py --internetdb --cap 40 --nvd-dates --satellite --host ... --authorized ... --patch orbital-recon.html`
to produce `orbital-recon.live.html`. Copy it to the Pi at
`<repo>/orbital/index.html`. The `orbital/` directory is git-ignored.

**Offline prep (deploy step):** remove the Google Fonts `<link>` from the copied
file so the page makes no outbound requests. Fonts fall back to system fonts.

**Serving:** `backend/app.py` mounts `<repo>/orbital/` at `/orbital` as static
files, only if the directory exists, before the SPA mount at `/`. Same pattern as
the existing frontend mount.

**Frontend:**
- A new rail item `GLOBE` in `frontend/index.html`, with the same markup as the
  other rail items.
- Tapping it shows an overlay containing an `<iframe src="/orbital/">` and a
  close button, reusing the existing drill-down overlay pattern.
- Live monitor and device polling keep running underneath.

**Tests:** a backend test that `/orbital/` is served when the directory exists
and is absent otherwise. A frontend smoke test that the GLOBE rail item exists.

## What's left to the builder

- Exact rail layout: six items fit today. Check whether a seventh fits the 480 px
  height of the 5" panel, and if not, make the rail item scroll or fold `GLOBE`
  into an existing group.
- Iframe sandboxing details, provided the globe still runs.
- Deploy script wording (`provision/` or `sd-deploy.sh` step to copy `orbital/`).

## Decisions I made (check these)

- Full-screen overlay, not aside (see Approaches).
- Baked data is copied by hand or by a deploy step, not fetched on the Pi.
- The Google Fonts link is stripped on the Pi copy only, not in the source
  `orbital-recon.html`.

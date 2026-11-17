# Plan 3 — build-it-yourself guide (blocked tasks)

This is the **process** map for finishing Plan 3 by hand. The implementation
detail (exact Marauder command strings, function signatures, and test cases)
already lives in the plan — this guide does not repeat it, it points at it:

- Plan:  `docs/superpowers/plans/2026-11-16-yeetuz-x-hub-03-7inch-marauder.md`
- Spec:  `docs/superpowers/specs/2026-11-16-yeetuz-x-hub-7inch-marauder-design.md`
- Ledger (decisions + carry-forward notes): `.superpowers/sdd/2026-11-16-yeetuz-x-hub-03-7inch-marauder/progress.md`

Why by hand: the automated subagents run on a model whose real-time cyber
safeguards stop the offensive-security tasks. These tasks are for your own
authorized hardware; you build them directly, the plan is detailed enough that
it is close to transcription.

## Workspace

Everything is on branch `plan-03-7inch-marauder` (worktree at
`.worktrees/plan-03-7inch-marauder`, forked from `plan-02-wifi`).

```bash
cd ~/yeetuz-x-hub/.worktrees/plan-03-7inch-marauder
./.venv/bin/python -m pytest -q        # baseline: 174 passing, clean
```

Done already: **Task 2** (USB probe port-ID, `backend/devices/ports.py`) and
**Task 9** (1024×600 DSI provisioning). Remaining: Task 1, 3, 4, 5, 6, 7, 8.

## The per-task loop (TDD — same as the plan's steps)

For each task below:

1. Open the matching `### Task N` section in the plan — it lists the exact
   files, the interface (names/signatures), and every test with its exact
   values. That section is your source of truth.
2. Write the failing test(s) first (`tests/...`), then run them and confirm
   they fail for the expected reason:
   `./.venv/bin/python -m pytest tests/<file>::<test> -v`
3. Implement the minimal code to pass.
4. Run the full suite once before committing — it must stay green:
   `./.venv/bin/python -m pytest -q`
5. For any JS change also run `node --check frontend/app.js`.
6. Commit with the task's Step-5 message. End the commit body with:
   `Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>` only if you want the
   attribution; your own commits need no co-author line.

## Recommended order (respects the interface dependencies)

```
Task 1  →  Task 3  →  Task 5  →  Task 4  →  Task 6  →  Task 7  →  Task 8
(adapter) (service)  (monitor)  (loot)    (routes)  (layout)   (marauder UI)
```
Task 4 and Task 7 have no offensive-code dependency and can be done at any
point; Task 8 needs Task 6 (the `crackable` field) and Task 7 (the panel).

## Task-by-task pointers (detail is in the plan section named)

- **Task 1 — Marauder adapter + `DeviceKind.MARAUDER`** (`backend/devices/marauder.py`, `backend/models.py`).
  Port the parse regexes + the value sanitizer from your own
  `~/headless-marauder-gui/marauder_core/parsing.py` and `commands.py`
  (credit the source in a comment). Mirror the bounded read loop in
  `backend/devices/esp.py`. Key difference from the ESP: the Marauder has **no
  OK/ERR handshake** — commands stream lines until `stopscan`; `scan()` reads a
  bounded window then stops; `probe()` treats any line in the window as alive.
  Exact command strings + the test parse cases are in plan §Task 1.

- **Task 3 — `MarauderService`** (`backend/marauder.py`). Mirror `backend/wifi.py`
  (`WifiService`) exactly — same armed+lease pattern, same `*Refused(reason)`
  strings. The one new wrinkle: a **lease-without-armed** path (`_hold`) for
  device-occupying recon (clientless PMKID / wardrive / packet-monitor) vs the
  armed `_attack` path. See plan §Task 3 + Global Constraints for which method
  goes in which bucket. Copy `tests/test_wifi.py`'s structure for the tests.

- **Task 4 — capture loot** (`backend/loot.py`). Add `save_capture(...)` (reuse
  `save_wifi_loot`'s timestamped-dir + collision-suffix logic, write **bytes**
  at 0600) and `list_crackable(base)` (`rglob("*.hc22000")`). Plan §Task 4.

- **Task 5 — monitor** (`backend/monitor.py`). Add `marauder=None` to
  `LiveMonitor.__init__`; generalize the ESP scan→`ap`-event branch so a
  MARAUDER with a `scan()` feeds the monitor the same way; BUSY → `paused`.
  Plan §Task 5.

- **Task 6 — routes + serve** (`backend/app.py`, `backend/serve.py`). Mirror the
  WiFi route block for `/api/marauder/*`; add `"crackable"` to `status_payload`;
  add `/api/lab/crack` (400 when `list_crackable` empty, else best-effort
  hashcat). In `serve.py` use `identify_ports` (Task 2) to bind ESP vs MARAUDER.
  **Carry-forward (important):** the probe callables you pass to `identify_ports`
  must call `transport.reset_input()` first — all probes share one open
  transport now, so leftover bytes from one probe could otherwise mislead the
  next (wrong-radio binding). Have the app's `_attack` helper catch
  `MarauderRefused` as well as `WifiRefused`. Plan §Task 6.

- **Task 7 — 1024×600 layout** (`frontend/theme.css`, `index.html`, `app.js`).
  Pure layout/routing: grid → `172px 1fr minmax(0,318px)` + an `aside` area;
  `@media (max-width:959px)` restores the 2-col grid, hides the aside, keeps the
  overlay. `isWide()` via `matchMedia("(min-width:960px)")`; render the existing
  category panel into `#aside-body` when wide, the overlay when narrow. No new
  behavior. Plan §Task 7.

- **Task 8 — source toggle + capture UI + crack button** (`frontend/app.js`).
  ESP8266↔Marauder toggle in the WiFi panel; capture group; the `applyEvent`
  reducer tracks `crackable`; LAB "Crack WPA" enabled iff `crackable > 0`.
  Plan §Task 8.

## Carry-forward fix notes (from the ledger, Minor)

- `backend/devices/ports.py`: the `except Exception: pass` around `close()` has
  no debug log; a test for the `reset_input()`→`TransportGone` branch would pin
  it. Both Minor.
- `provision/config-dsi.snippet`: the 7" block's "uncomment ONE" label is
  slightly misleading (`vc4-kms-v3d` is a prerequisite, not an alternative).

## Finishing

When the remaining tasks pass, do a whole-branch review, then integrate
`plan-03-7inch-marauder` the way you merged `plan-02-wifi`. The mockup of the
approved layout (for reference while building the frontend) is the artifact
from the design discussion.

"""Filesystem persistence for WiFi loot and the action trail.

Pure stdlib, offline. ``base`` is the loot root (e.g. ``loot/``) and is
injected so callers and tests control where files land.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

_FALLBACK_SLUG = "loot"
_NON_SLUG = re.compile(r"[^a-z0-9]+")


def _slug(label: str) -> str:
    """Reduce ``label`` to lowercase ``[a-z0-9]`` runs joined by ``-``.

    Every separator, dot and other punctuation becomes a dash, so the result
    can never contain path separators or ``..``.
    """
    slug = _NON_SLUG.sub("-", label.lower()).strip("-")
    return slug or _FALLBACK_SLUG


def save_wifi_loot(lines: list[str], label: str, *, base: Path) -> Path:
    """Write credential ``lines`` to ``<base>/wifi/<UTC ts>-<slug>/creds.log``.

    If that directory already exists (same second, same label) a numeric
    suffix is added so earlier evidence is never overwritten.
    """
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    wifi_dir = Path(base) / "wifi"
    wifi_dir.mkdir(parents=True, exist_ok=True)

    stem = f"{stamp}-{_slug(label)}"
    target = wifi_dir / stem
    n = 1
    while True:
        try:
            target.mkdir()
            break
        except FileExistsError:
            n += 1
            target = wifi_dir / f"{stem}-{n}"

    text = "".join(f"{line}\n" for line in lines)
    (target / "creds.log").write_text(text, encoding="utf-8")
    return target


def save_action_log(entry: dict, *, base: Path) -> Path:
    """Append ``entry`` as one JSON line to ``<base>/wifi/actions.log``."""
    wifi_dir = Path(base) / "wifi"
    wifi_dir.mkdir(parents=True, exist_ok=True)
    path = wifi_dir / "actions.log"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")
    return path

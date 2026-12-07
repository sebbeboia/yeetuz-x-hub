"""Filesystem persistence for WiFi loot and the action trail.

Pure stdlib, offline. ``base`` is the loot root (e.g. ``loot/``) and is
injected so callers and tests control where files land.

Loot is captured plaintext credentials, so directories are created 0700 and
files 0600 (owner-only).
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import IO

_FALLBACK_SLUG = "loot"
_NON_SLUG = re.compile(r"[^a-z0-9]+")
# Every character Python's str.splitlines() treats as a line break, so one
# input line can never become two lines in the output file.
_LINE_BREAKS = re.compile(r"[\r\n\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029]")
_DIR_MODE = 0o700
_FILE_MODE = 0o600


def _slug(label: str) -> str:
    """Reduce ``label`` to lowercase ``[a-z0-9]`` runs joined by ``-``.

    Every separator, dot and other punctuation becomes a dash, so the result
    can never contain path separators or ``..``.
    """
    slug = _NON_SLUG.sub("-", label.lower()).strip("-")
    return slug or _FALLBACK_SLUG


def _sanitize_line(line: str) -> str:
    """Replace embedded line breaks with a space so the line stays one entry."""
    return _LINE_BREAKS.sub(" ", line)


def _open_text(path: Path, flags: int) -> IO[str]:
    fd = os.open(path, flags, _FILE_MODE)
    return open(fd, "w", encoding="utf-8")


def save_wifi_loot(lines: list[str], label: str, *, base: Path) -> Path:
    """Write credential ``lines`` to ``<base>/wifi/<UTC ts>-<slug>/creds.log``.

    Each input line becomes exactly one output line; embedded CR/LF (and other
    line-break characters) are replaced with spaces. If the capture directory
    already exists (same second, same label) a numeric suffix is added so
    earlier evidence is never overwritten.
    """
    target = _new_capture_dir(Path(base), label)
    text = "".join(f"{_sanitize_line(line)}\n" for line in lines)
    with _open_text(target / "creds.log", os.O_WRONLY | os.O_CREAT | os.O_TRUNC) as fh:
        fh.write(text)
    return target


def save_flipper_pull(lines: list[str], name: str, *, base: Path) -> Path:
    """Write a text file pulled from the Flipper SD to ``<base>/flipper/<ts>-<slug>.txt``.

    ``name`` is only used for the slug (the device path is never trusted as a
    filesystem path). Collision-safe like the other loot writers.
    """
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    flipper_dir = Path(base) / "flipper"
    flipper_dir.mkdir(mode=_DIR_MODE, parents=True, exist_ok=True)
    stem = f"{stamp}-{_slug(name)}"
    target = flipper_dir / f"{stem}.txt"
    n = 1
    while target.exists():
        target = flipper_dir / f"{stem}-{n}.txt"
        n += 1
    text = "".join(f"{_sanitize_line(line)}\n" for line in lines)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, _FILE_MODE)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    return target


def _new_capture_dir(base: Path, label: str) -> Path:
    """Create a fresh ``<base>/wifi/<UTC ts>-<slug>`` dir (0700), suffix on clash.

    Shared by ``save_wifi_loot`` and ``save_capture`` so both get the same
    collision-safe, slug-sanitized, owner-only directory.
    """
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    wifi_dir = Path(base) / "wifi"
    wifi_dir.mkdir(mode=_DIR_MODE, parents=True, exist_ok=True)

    stem = f"{stamp}-{_slug(label)}"
    target = wifi_dir / stem
    n = 1
    while True:
        try:
            target.mkdir(mode=_DIR_MODE)
            return target
        except FileExistsError:
            n += 1
            target = wifi_dir / f"{stem}-{n}"


def save_capture(data: bytes, label: str, *, base: Path, ext: str = "pcap") -> Path:
    """Write raw capture ``data`` to ``<base>/wifi/<UTC ts>-<slug>/capture.<ext>``.

    Captures are evidence, so the directory is 0700 and the file 0600. A same-
    second, same-label collision gets a numeric suffix (never overwrites). The
    bytes are written verbatim (binary ``.pcap`` / ``.hc22000``). Returns the
    capture directory so the caller can drop a converted ``.hc22000`` beside it.
    """
    target = _new_capture_dir(Path(base), label)
    fd = os.open(target / f"capture.{ext}", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, _FILE_MODE)
    with open(fd, "wb") as fh:
        fh.write(data)
    return target


def list_crackable(base: Path) -> list[Path]:
    """Return the sorted list of ``*.hc22000`` files anywhere under ``<base>/wifi/``.

    Empty when the wifi dir is absent or holds none. This is the sole signal for
    enabling the LAB crack feature: a hashcat-ready hash exists, not merely a
    connected radio.
    """
    wifi_dir = Path(base) / "wifi"
    if not wifi_dir.is_dir():
        return []
    return sorted(wifi_dir.rglob("*.hc22000"))


def save_action_log(entry: dict, *, base: Path) -> Path:
    """Append ``entry`` as one JSON line to ``<base>/wifi/actions.log``.

    The entry is serialized before the file is touched, so a non-serializable
    entry raises without leaving an empty or partial log behind.
    """
    payload = json.dumps(entry) + "\n"
    wifi_dir = Path(base) / "wifi"
    wifi_dir.mkdir(mode=_DIR_MODE, parents=True, exist_ok=True)
    path = wifi_dir / "actions.log"
    with _open_text(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND) as fh:
        fh.write(payload)
    return path

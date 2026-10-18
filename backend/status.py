import re
import subprocess
from collections.abc import Callable
from typing import Literal

from backend.models import PowerStatus

UNDERVOLT_BIT = 0x1
THROTTLED_BIT = 0x4

_THROTTLED_RE = re.compile(r"throttled=(0x[0-9a-fA-F]+)")


def _vcgencmd_throttled() -> int:
    """Return the Pi's get_throttled bitmask, or 0 if it cannot be read (e.g. off a Pi)."""
    try:
        out = subprocess.run(
            ["vcgencmd", "get_throttled"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        ).stdout
        match = _THROTTLED_RE.search(out)
        return int(match.group(1), 16) if match else 0
    except Exception:
        return 0


def read_power(
    get_throttled: Callable[[], int] = _vcgencmd_throttled,
    source: Literal["WALL", "PACK"] = "WALL",
) -> PowerStatus:
    flags = get_throttled()
    return PowerStatus(
        source=source,
        throttled=bool(flags & THROTTLED_BIT),
        undervolt=bool(flags & UNDERVOLT_BIT),
        flags=flags,
    )

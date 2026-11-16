"""Probe-based serial port identification.

Two USB-serial boards can share a VID:PID, so the /dev path alone does not say
which device is which. Each candidate is opened and asked via a liveness probe.
"""

from collections.abc import Callable

from backend.devices.transport import Transport, TransportGone
from backend.models import DeviceKind


def identify_ports(
    candidates: list[str],
    probes: dict[DeviceKind, Callable[[Transport], bool]],
    *,
    opener: Callable[[str], Transport],
) -> dict[DeviceKind, str]:
    """Map each kind in `probes` (dict order) to the first untaken matching port.

    A port is assigned to at most one kind; candidates that raise TransportGone
    on open are skipped; kinds with no match are omitted. Every opened
    transport is closed.
    """
    result: dict[DeviceKind, str] = {}
    taken: set[str] = set()
    for kind, probe in probes.items():
        for port in candidates:
            if port in taken:
                continue
            try:
                transport = opener(port)
            except TransportGone:
                continue
            try:
                matched = bool(probe(transport))
            finally:
                transport.close()
            if matched:
                result[kind] = port
                taken.add(port)
                break
    return result

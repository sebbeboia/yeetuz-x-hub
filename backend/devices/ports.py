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
    # One transport per candidate, opened lazily at most once (re-opening can
    # reset boards via DTR); None marks a port that raised TransportGone.
    opened: dict[str, Transport | None] = {}
    try:
        for kind, probe in probes.items():
            for port in candidates:
                if port in taken:
                    continue
                if port not in opened:
                    try:
                        opened[port] = opener(port)
                    except TransportGone:
                        opened[port] = None
                transport = opened[port]
                if transport is None:
                    continue
                if probe(transport):
                    result[kind] = port
                    taken.add(port)
                    break
    finally:
        for transport in opened.values():
            if transport is not None:
                transport.close()
    return result

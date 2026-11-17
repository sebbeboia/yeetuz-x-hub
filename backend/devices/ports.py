"""Probe-based serial port identification.

Two USB-serial boards can share a VID:PID, so the /dev path alone does not say
which device is which. Each candidate is opened and asked via a liveness probe.
"""

import logging
from collections.abc import Callable

from backend.devices.transport import Transport, TransportGone
from backend.models import DeviceKind

logger = logging.getLogger(__name__)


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
    # Only successful opens are cached, so a port is opened at most once (re-opening
    # can reset boards via DTR). A failed open caches nothing and may be retried.
    opened: dict[str, Transport] = {}
    used: set[str] = set()  # ports already handed to a probe once
    try:
        for kind, probe in probes.items():
            for port in candidates:
                if port in taken:
                    continue
                transport = opened.get(port)
                if transport is None:
                    try:
                        transport = opener(port)
                    except TransportGone:
                        continue
                    opened[port] = transport
                elif port in used:
                    # Drop bytes a previous probe left behind so they cannot
                    # make this kind's probe match the wrong device.
                    try:
                        transport.reset_input()
                    except TransportGone:
                        del opened[port]
                        try:
                            transport.close()
                        except Exception:
                            logger.debug("closing transport for %s failed", port, exc_info=True)
                        continue
                used.add(port)
                if probe(transport):
                    result[kind] = port
                    taken.add(port)
                    break
    finally:
        for port, transport in opened.items():
            try:
                transport.close()
            except Exception:
                logger.debug("closing transport for %s failed", port, exc_info=True)
    return result

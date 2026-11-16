import pytest

from backend.devices.ports import identify_ports
from backend.devices.transport import TransportGone
from backend.models import DeviceKind


class _T:
    def __init__(self, port):
        self.port = port
        self.is_open = True

    def close(self):
        self.is_open = False


class _Opener:
    def __init__(self, gone=()):
        self.gone = set(gone)
        self.opened = []
        self.calls = {}

    def __call__(self, port):
        self.calls[port] = self.calls.get(port, 0) + 1
        if port in self.gone:
            raise TransportGone(port)
        t = _T(port)
        self.opened.append(t)
        return t


def _probe(*ports):
    return lambda t: t.port in ports


def test_two_devices_each_port_used_once():
    op = _Opener()
    probes = {DeviceKind.ESP: _probe("/dev/A"), DeviceKind.FLIPPER: _probe("/dev/B")}
    out = identify_ports(["/dev/A", "/dev/B"], probes, opener=op)
    assert out == {DeviceKind.ESP: "/dev/A", DeviceKind.FLIPPER: "/dev/B"}
    assert all(not t.is_open for t in op.opened)


def test_port_not_reused_when_both_probes_match():
    op = _Opener()
    probes = {DeviceKind.ESP: _probe("/dev/A", "/dev/B"),
              DeviceKind.FLIPPER: _probe("/dev/A", "/dev/B")}
    out = identify_ports(["/dev/A", "/dev/B"], probes, opener=op)
    assert out == {DeviceKind.ESP: "/dev/A", DeviceKind.FLIPPER: "/dev/B"}


def test_transport_gone_candidate_skipped():
    op = _Opener(gone=["/dev/A"])
    probes = {DeviceKind.ESP: _probe("/dev/A", "/dev/B")}
    out = identify_ports(["/dev/A", "/dev/B"], probes, opener=op)
    assert out == {DeviceKind.ESP: "/dev/B"}
    assert all(not t.is_open for t in op.opened)


def test_only_one_device_answers():
    op = _Opener()
    probes = {DeviceKind.ESP: _probe(), DeviceKind.FLIPPER: _probe("/dev/B")}
    out = identify_ports(["/dev/A", "/dev/B"], probes, opener=op)
    assert out == {DeviceKind.FLIPPER: "/dev/B"}
    assert DeviceKind.ESP not in out
    assert all(not t.is_open for t in op.opened)


def test_transport_closed_even_if_probe_raises():
    op = _Opener()
    def boom(t):
        raise RuntimeError("x")
    with pytest.raises(RuntimeError):
        identify_ports(["/dev/A"], {DeviceKind.ESP: boom}, opener=op)
    assert all(not t.is_open for t in op.opened)


def test_each_candidate_opened_at_most_once():
    op = _Opener(gone=["/dev/C"])
    probes = {DeviceKind.ESP: _probe("/dev/B"), DeviceKind.FLIPPER: _probe("/dev/A")}
    out = identify_ports(["/dev/A", "/dev/B", "/dev/C"], probes, opener=op)
    assert out == {DeviceKind.ESP: "/dev/B", DeviceKind.FLIPPER: "/dev/A"}
    assert all(n == 1 for n in op.calls.values())
    assert all(not t.is_open for t in op.opened)

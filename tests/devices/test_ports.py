import pytest

from backend.devices.ports import identify_ports
from backend.devices.transport import TransportGone
from backend.models import DeviceKind


class _T:
    def __init__(self, port):
        self.port = port
        self.is_open = True
        self.events = []

    def reset_input(self):
        self.events.append('reset')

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
    assert op.calls["/dev/A"] == 1 and op.calls["/dev/B"] == 1
    assert all(not t.is_open for t in op.opened)


def test_reset_input_before_probe_on_reused_transport():
    op = _Opener()
    seen = {}

    def mk(kind):
        def probe(t):
            seen.setdefault(kind, []).append(list(t.events))
            t.events.append("probe")
            return False
        return probe

    probes = {DeviceKind.ESP: mk(DeviceKind.ESP), DeviceKind.FLIPPER: mk(DeviceKind.FLIPPER)}
    identify_ports(["/dev/A"], probes, opener=op)
    assert seen[DeviceKind.ESP] == [[]]  # first probe: no reset
    assert seen[DeviceKind.FLIPPER] == [["probe", "reset"]]


def test_failed_open_retried_for_later_kind():
    state = {"n": 0}
    good = _Opener()

    def flaky(port):
        state["n"] += 1
        if state["n"] == 1:
            raise TransportGone(port)
        return good(port)

    probes = {DeviceKind.ESP: _probe("/dev/A"), DeviceKind.FLIPPER: _probe("/dev/A")}
    out = identify_ports(["/dev/A"], probes, opener=flaky)
    assert out == {DeviceKind.FLIPPER: "/dev/A"}
    assert good.calls["/dev/A"] == 1


def test_one_failing_close_does_not_skip_others():
    op = _Opener()
    orig = _T.close

    def bad_close(self):
        orig(self)
        if self.port == "/dev/A":
            raise OSError("boom")

    _T.close = bad_close
    try:
        identify_ports(["/dev/A", "/dev/B"], {DeviceKind.ESP: _probe(), DeviceKind.FLIPPER: _probe()}, opener=op)
    finally:
        _T.close = orig
    assert all(not t.is_open for t in op.opened)


def test_reset_input_transport_gone_drops_and_closes_port():
    class _Gone(_T):
        def reset_input(self):
            raise TransportGone(self.port)

    made = []

    def opener(port):
        t = _Gone(port)
        made.append(t)
        return t

    probes = {DeviceKind.ESP: _probe(), DeviceKind.FLIPPER: _probe("/dev/A")}
    out = identify_ports(["/dev/A"], probes, opener=opener)
    assert out == {}  # second probe never ran on the dropped port
    assert len(made) == 1 and not made[0].is_open

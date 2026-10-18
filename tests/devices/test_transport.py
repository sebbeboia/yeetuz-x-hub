import pytest

from backend.devices.transport import FakeTransport, TransportGone


def test_fake_transport_scripts_responses():
    t = FakeTransport([("info", ["model: flipper", "fw: 1.0"])])
    t.write_line("info")
    assert t.read_line(0.1) == "model: flipper"
    assert t.read_line(0.1) == "fw: 1.0"
    assert t.read_line(0.1) is None  # drained -> timeout


def test_fake_transport_gone_raises():
    t = FakeTransport([])
    t.die()
    with pytest.raises(TransportGone):
        t.write_line("x")

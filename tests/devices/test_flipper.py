import pytest

from backend.devices.flipper import FlipperAdapter
from backend.devices.transport import FakeTransport, TransportGone


def test_probe_returns_firmware():
    t = FakeTransport([("", ["Flipper Device CLI", "fw: 1.0.1"])])
    assert FlipperAdapter(t).probe() == "1.0.1"


def test_list_dir_parses_entries():
    t = FakeTransport([("storage list /ext/nfc", ["[D] saved", "[F] card.nfc 512"])])
    assert FlipperAdapter(t).list_dir("/ext/nfc") == ["saved/", "card.nfc"]


def test_timeout_marks_unavailable():
    t = FakeTransport([])  # never answers
    assert FlipperAdapter(t).probe() is None


def test_info_parses_key_value_lines():
    t = FakeTransport([("info device", ["hardware_model: Flipper Zero", "firmware_version: 1.0.1"])])
    assert FlipperAdapter(t).info() == {
        "hardware_model": "Flipper Zero",
        "firmware_version": "1.0.1",
    }


def test_transport_gone_is_reraised():
    t = FakeTransport([])
    t.die()
    with pytest.raises(TransportGone):
        FlipperAdapter(t).probe()

import time

import pytest

from backend.devices import flipper
from backend.devices.flipper import FlipperAdapter
from backend.devices.transport import FakeTransport, TransportGone


def test_probe_returns_firmware():
    t = FakeTransport([("", ["Flipper Device CLI", "fw: 1.0.1"])])
    assert FlipperAdapter(t).probe() == "1.0.1"


def test_list_dir_parses_entries():
    t = FakeTransport([("storage list /ext/nfc", ["[D] saved", "[F] card.nfc 512"])])
    assert FlipperAdapter(t).list_dir("/ext/nfc") == ["saved/", "card.nfc"]


def test_probe_returns_none_when_silent():
    # A silent device yields None from probe() (NO TransportGone). The
    # READY->UNAVAILABLE transition this drives is covered at the monitor level
    # (tests/test_monitor.py), which is where device state actually changes.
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


def test_list_dir_skips_entry_with_empty_name():
    t = FakeTransport([("storage list /ext", ["[F] 512", "[F] card.nfc 512"])])
    assert FlipperAdapter(t).list_dir("/ext") == ["card.nfc"]


class _EndlessTransport:
    """Never goes silent: every read returns another line."""

    def __init__(self):
        self.reads = 0
        self.resets = 0

    def write_line(self, s):
        pass

    def read_line(self, timeout):
        self.reads += 1
        return "noise"

    def reset_input(self):
        self.resets += 1

    def close(self):
        pass

    @property
    def is_open(self):
        return True


def test_endless_stream_returns_within_total_bound(monkeypatch):
    monkeypatch.setattr(flipper, "MAX_READ_SECONDS", 0.05)
    t = _EndlessTransport()
    start = time.monotonic()
    assert FlipperAdapter(t).probe() is None
    assert time.monotonic() - start < 1.0
    assert t.reads > 0


def test_truncated_probe_resyncs_transport(monkeypatch):
    monkeypatch.setattr(flipper, "MAX_READ_SECONDS", 0.05)
    t = _EndlessTransport()
    assert FlipperAdapter(t).probe() is None
    assert t.resets == 1


def test_truncated_info_returns_empty_and_resyncs(monkeypatch):
    monkeypatch.setattr(flipper, "MAX_READ_SECONDS", 0.05)
    t = _EndlessTransport()
    assert FlipperAdapter(t).info() == {}
    assert t.resets == 1


def test_truncated_list_dir_returns_empty_and_resyncs(monkeypatch):
    monkeypatch.setattr(flipper, "MAX_READ_SECONDS", 0.05)
    t = _EndlessTransport()
    assert FlipperAdapter(t).list_dir("/ext") == []
    assert t.resets == 1


def test_list_dir_happy_path_unchanged():
    t = FakeTransport([("storage list /ext/nfc", ["[D] saved", "[F] card.nfc 512"])])
    assert FlipperAdapter(t).list_dir("/ext/nfc") == ["saved/", "card.nfc"]


def test_list_dir_rejects_embedded_newline_path():
    t = FakeTransport([])
    with pytest.raises(ValueError):
        FlipperAdapter(t).list_dir("/ext\nstorage remove /x")


def test_list_dir_rejects_parent_traversal():
    t = FakeTransport([])
    with pytest.raises(ValueError):
        FlipperAdapter(t).list_dir("/ext/../secret")

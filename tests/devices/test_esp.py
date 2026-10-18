import time

import pytest

from backend.devices import esp
from backend.devices.esp import EspAdapter
from backend.devices.transport import FakeTransport, TransportGone


def test_scan_parses_ap_table():
    lines = ["AP 0 | TestNet-C | aa:bb:cc:dd:ee:ff | ch36 | -42 | WPA2 | 3"]
    t = FakeTransport([("scan", lines)])
    aps = EspAdapter(t).scan()
    assert aps[0].ssid == "TestNet-C" and aps[0].channel == 36 and aps[0].clients == 3


def test_garbled_line_skipped():
    t = FakeTransport([("scan", ["<<<web-ui-mode>>>", "garbage"])])
    assert EspAdapter(t).scan() == []


def test_scan_parses_all_fields_and_zero_clients():
    lines = [
        "AP 0 | Cafe Guest | 00:11:22:33:44:55 | ch6 | -71 | OPEN | 0",
        "<<<web-ui-mode>>>",
        "AP 1 | Home | 66:77:88:99:aa:bb | ch11 | -30 | WPA2 | 2",
    ]
    t = FakeTransport([("scan", lines)])
    aps = EspAdapter(t).scan()
    assert [(a.ssid, a.bssid, a.channel, a.rssi, a.enc, a.clients) for a in aps] == [
        ("Cafe Guest", "00:11:22:33:44:55", 6, -71, "OPEN", 0),
        ("Home", "66:77:88:99:aa:bb", 11, -30, "WPA2", 2),
    ]


def test_probe_returns_firmware_version():
    t = FakeTransport([("", ["== YEETUZ-X Redteam Multitool v3 =="])])
    assert EspAdapter(t).probe() == "3"


def test_probe_timeout_returns_none():
    assert EspAdapter(FakeTransport([])).probe() is None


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


def test_endless_scan_returns_within_total_bound_and_resyncs(monkeypatch):
    monkeypatch.setattr(esp, "MAX_READ_SECONDS", 0.05)
    t = _EndlessTransport()
    start = time.monotonic()
    assert EspAdapter(t).scan() == []
    assert time.monotonic() - start < 1.0
    assert t.reads > 0
    assert t.resets == 1


def test_endless_probe_returns_within_total_bound_and_resyncs(monkeypatch):
    monkeypatch.setattr(esp, "MAX_READ_SECONDS", 0.05)
    t = _EndlessTransport()
    assert EspAdapter(t).probe() is None
    assert t.resets == 1


def test_transport_gone_reraised_by_scan():
    t = FakeTransport([])
    t.die()
    with pytest.raises(TransportGone):
        EspAdapter(t).scan()


def test_transport_gone_reraised_by_probe():
    t = FakeTransport([])
    t.die()
    with pytest.raises(TransportGone):
        EspAdapter(t).probe()

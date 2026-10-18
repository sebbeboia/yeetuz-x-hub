import time

import pytest

from backend.devices import esp
from backend.devices.esp import EspAdapter
from backend.devices.transport import FakeTransport, TransportGone
from backend.models import ApSighting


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


def test_probe_returns_marker_on_pong():
    t = FakeTransport([("ping", ["PONG"])])
    assert EspAdapter(t).probe() == "esp8266-pentool"


def test_probe_without_pong_returns_none():
    t = FakeTransport([("ping", ["ERR unknown"])])
    assert EspAdapter(t).probe() is None


def test_probe_timeout_returns_none():
    assert EspAdapter(FakeTransport([])).probe() is None


def test_scan_real_firmware_format_preserves_spaces_in_ssid():
    lines = ["SCAN 2", "NET 0 36 -42 TestNet-C", "NET 1 1 -61 Telenor 1F", "OK"]
    aps = EspAdapter(FakeTransport([("scan", lines)])).scan()
    assert len(aps) == 2
    assert aps[0] == ApSighting(ssid="TestNet-C", bssid="", channel=36, rssi=-42, enc="", clients=0)
    assert aps[1].ssid == "Telenor 1F"
    assert aps[1].channel == 1 and aps[1].rssi == -61
    assert aps[1].bssid == "" and aps[1].enc == "" and aps[1].clients == 0


def test_scan_busy_returns_empty():
    assert EspAdapter(FakeTransport([("scan", ["ERR busy"])])).scan() == []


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

"""Task 1: ESP32 Marauder adapter + DeviceKind.MARAUDER.

Uses the scripted FakeTransport (no real serial). The Marauder has NO OK/ERR
handshake: it streams human-readable lines until `stopscan`, so the adapter
reads a bounded time window per scan and returns the sent command string for
each fire-and-forget command. The AP-line regexes and the value sanitizer are
ported verbatim from the user's own ~/headless-marauder-gui/marauder_core.
"""

from backend.devices.marauder import (
    MarauderAdapter,
    MarauderError,
    parse_aps,
    sanitize_value,
)
from backend.devices.transport import FakeTransport, TransportGone
from backend.models import ApSighting, DeviceKind


# --- DeviceKind ---------------------------------------------------------------

def test_marauder_device_kind_exists():
    assert DeviceKind.MARAUDER.value == "MARAUDER"


# --- parse_aps: scanap stream + list dump ------------------------------------

def test_parse_scanap_stream_line():
    assert parse_aps(
        ["RSSI: -57 Ch: 3 BSSID: 02:00:00:00:00:01 ESSID: TestNet-A Beacon: 12"]
    ) == [
        ApSighting(
            ssid="TestNet-A", bssid="02:00:00:00:00:01", channel=3, rssi=-57,
            enc="", clients=0,
        )
    ]


def test_parse_list_dump_line_leaves_bssid_empty():
    assert parse_aps(["[0][CH:5] TestNet-B -54"]) == [
        ApSighting(
            ssid="TestNet-B", bssid="", channel=5, rssi=-54,
            enc="", clients=0,
        )
    ]


def test_parse_aps_preserves_beacon_substring_mid_ssid():
    # A trailing "Beacon: <n>" stat is stripped, but "Beacon: 5" MID-string is
    # part of the SSID and must be preserved (the firmware ends the line right
    # after the final integer, so only a trailing match is a stat).
    aps = parse_aps(
        ["RSSI: -40 Ch: 1 BSSID: aa:bb:cc:dd:ee:ff ESSID: xfinity Beacon: 5 area Beacon: 9"]
    )
    assert len(aps) == 1
    assert aps[0].ssid == "xfinity Beacon: 5 area"


def test_parse_aps_skips_noise_lines():
    assert parse_aps(["", ">> scanap", "garbage without a shape", "[tag]"]) == []


# --- sanitize_value: serial-injection neutralization -------------------------

def test_sanitize_value_neutralizes_newline_injection():
    assert sanitize_value("Free_WiFi\nreboot") == "Free_WiFi reboot"


def test_sanitize_value_replaces_all_control_chars_and_del():
    assert sanitize_value("a\r\tb\x00c\x7fd") == "a  b c d"


def test_sanitize_value_preserves_printable_and_nonascii():
    assert sanitize_value("Café-2G!") == "Café-2G!"


# --- MarauderAdapter: exact command strings ----------------------------------

class Recorder(FakeTransport):
    """FakeTransport that also records every line written, in order."""

    def __init__(self, scripted=None):
        super().__init__(scripted or [])
        self.written: list[str] = []

    def write_line(self, s: str) -> None:
        self.written.append(s)
        super().write_line(s)


def test_select_writes_single_csv_line():
    t = Recorder()
    MarauderAdapter(t).select([0, 2, 5])
    assert t.written == ["select -a 0,2,5"]


def test_evil_portal_writes_start_with_html():
    t = Recorder()
    MarauderAdapter(t).evil_portal("login.html")
    assert t.written == ["evilportal -c start -w login.html"]


def test_deauth_writes_attack_deauth():
    t = Recorder()
    assert MarauderAdapter(t).deauth() == "attack -t deauth"
    assert t.written == ["attack -t deauth"]


def test_beacon_mode_is_applied():
    t = Recorder()
    MarauderAdapter(t).beacon("l")
    assert t.written == ["attack -t beacon -l"]


def test_probe_flood_and_rickroll():
    t = Recorder()
    a = MarauderAdapter(t)
    a.probe_flood()
    a.rickroll()
    assert t.written == ["attack -t probe", "attack -t rickroll"]


def test_stop_forces_disconnect():
    t = Recorder()
    assert MarauderAdapter(t).stop() == "stopscan -f"
    assert t.written == ["stopscan -f"]


def test_capture_pmkid_enables_savepcap_then_sniffs_with_flags():
    t = Recorder()
    MarauderAdapter(t).capture_pmkid(channel=6, deauth=True)
    assert t.written == ["settings -s SavePCAP enable", "sniffpmkid -c 6 -d"]


def test_capture_pmkid_clientless_has_no_deauth_flag():
    t = Recorder()
    MarauderAdapter(t).capture_pmkid()
    assert t.written == ["settings -s SavePCAP enable", "sniffpmkid"]


def test_capture_pmkid_targeted_adds_l_flag():
    t = Recorder()
    MarauderAdapter(t).capture_pmkid(channel=11, deauth=True, targeted=True)
    assert t.written == ["settings -s SavePCAP enable", "sniffpmkid -c 11 -d -l"]


def test_evil_portal_sanitizes_injection_in_html_value():
    t = Recorder()
    MarauderAdapter(t).evil_portal("x.html\nreboot")
    # The newline is neutralized BEFORE it reaches the transport, so it stays
    # one argument (the transport would otherwise reject the control char).
    assert t.written == ["evilportal -c start -w x.html reboot"]


# --- MarauderAdapter: windowed scan ------------------------------------------

def test_scan_runs_scanap_reads_stream_and_stops():
    stream = [
        "RSSI: -57 Ch: 3 BSSID: 02:00:00:00:00:01 ESSID: TestNet-A Beacon: 12",
        "RSSI: -61 Ch: 6 BSSID: aa:bb:cc:dd:ee:01 ESSID: Nabo5G Beacon: 3",
    ]
    t = Recorder([("scanap", stream)])
    aps = MarauderAdapter(t).scan(window=0.05)
    assert [ap.ssid for ap in aps] == ["TestNet-A", "Nabo5G"]
    assert "scanap" in t.written
    assert t.written[-1] == "stopscan"  # scan always releases the radio


# --- MarauderAdapter: probe liveness -----------------------------------------

def test_probe_returns_id_when_a_line_arrives():
    t = Recorder([("channel", ["Channel: 1"])])
    assert MarauderAdapter(t).probe() == "esp32-marauder"


def test_probe_returns_none_when_silent():
    t = Recorder()  # nothing scripted -> read_line yields None
    assert MarauderAdapter(t).probe() is None


def test_probe_propagates_transport_gone():
    t = Recorder()
    t.die()
    import pytest

    with pytest.raises(TransportGone):
        MarauderAdapter(t).probe()


def test_marauder_error_is_available():
    assert issubclass(MarauderError, Exception)

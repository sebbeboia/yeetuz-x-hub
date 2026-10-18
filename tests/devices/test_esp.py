import time

import pytest

from backend.devices import esp
from backend.devices.esp import EspAdapter, EspBusy, EspError, EspNoSelection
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


# --- Plan 2 Task 1: WiFi action & loot commands -------------------------------

class _RecFake(FakeTransport):
    """FakeTransport that also records every command line written."""

    def __init__(self, scripted, **kw):
        super().__init__(scripted, **kw)
        self.sent: list[str] = []

    def write_line(self, s):
        self.sent.append(s)
        super().write_line(s)


def test_select_issues_selc_then_each_sel():
    t = _RecFake([("selc", ["OK selc"]), ("sel 0", ["OK sel 0"]), ("sel 2", ["OK sel 2"])])
    EspAdapter(t).select([0, 2])
    assert t.sent == ["selc", "sel 0", "sel 2"]


def test_select_out_of_range_raises_esp_error():
    t = _RecFake([("selc", ["OK selc"]), ("sel 9", ["ERR idx"])])
    with pytest.raises(EspError):
        EspAdapter(t).select([9])


def test_clear_select_sends_selc():
    t = _RecFake([("selc", ["OK selc"])])
    EspAdapter(t).clear_select()
    assert t.sent == ["selc"]


def test_deauth_returns_ok_payload():
    t = _RecFake([("deauth", ["OK deauth"])])
    assert EspAdapter(t).deauth() == "deauth"


def test_deauth_busy_raises_esp_busy():
    t = _RecFake([("deauth", ["ERR busy"])])
    with pytest.raises(EspBusy):
        EspAdapter(t).deauth()


def test_beacon_stop_and_pnl_return_payloads():
    t = _RecFake(
        [("beacon", ["OK beacon"]), ("stop", ["OK stop"]), ("pnl", ["OK pnl"])]
    )
    a = EspAdapter(t)
    assert a.beacon() == "beacon"
    assert a.stop() == "stop"
    assert a.beacon_pnl() == "pnl"


@pytest.mark.parametrize("method", ["beacon", "stop", "beacon_pnl"])
def test_other_actions_busy_raise_esp_busy(method):
    cmd = {"beacon": "beacon", "stop": "stop", "beacon_pnl": "pnl"}[method]
    t = _RecFake([(cmd, ["ERR busy"])])
    with pytest.raises(EspBusy):
        getattr(EspAdapter(t), method)()


def test_evil_twin_returns_payload_with_index():
    t = _RecFake([("evil", ["OK evil 1"])])
    assert EspAdapter(t).evil_twin() == "evil 1"


def test_evil_twin_nosel_raises_no_selection():
    t = _RecFake([("evil", ["ERR nosel"])])
    with pytest.raises(EspNoSelection):
        EspAdapter(t).evil_twin()


def test_evil_twin_busy_raises_esp_busy():
    t = _RecFake([("evil", ["ERR busy"])])
    with pytest.raises(EspBusy):
        EspAdapter(t).evil_twin()


def test_no_selection_is_an_esp_error():
    assert issubclass(EspNoSelection, EspError)
    assert issubclass(EspBusy, EspError)


def test_sniff_sends_integer_and_returns_payload():
    t = _RecFake([("sniff 60", ["OK sniff 60"])])
    assert EspAdapter(t).sniff(60) == "sniff 60"


def test_survey_sends_integer_and_returns_payload():
    t = _RecFake([("survey 45", ["OK survey 45"])])
    assert EspAdapter(t).survey(45) == "survey 45"


def test_sniff_and_survey_clamp_to_firmware_range():
    t = _RecFake(
        [("sniff 300", ["OK sniff 300"]), ("survey 10", ["OK survey 10"])]
    )
    a = EspAdapter(t)
    assert a.sniff(9999) == "sniff 300"
    assert a.survey(1) == "survey 10"
    assert t.sent == ["sniff 300", "survey 10"]


def test_sniff_busy_raises_esp_busy():
    t = _RecFake([("sniff 30", ["ERR busy"])])
    with pytest.raises(EspBusy):
        EspAdapter(t).sniff(30)


def test_survey_busy_raises_esp_busy():
    t = _RecFake([("survey 30", ["ERR busy"])])
    with pytest.raises(EspBusy):
        EspAdapter(t).survey(30)


def test_loot_parses_creds_and_stops_at_terminator():
    lines = [
        "LOOT 2",
        "user1 | pass1 | TestNet-C",
        "user2 | pass2 | Home",
        "OK",
        "<<<web-ui-mode>>>",
    ]
    t = _RecFake([("loot", lines)])
    assert EspAdapter(t).loot() == [
        "user1 | pass1 | TestNet-C",
        "user2 | pass2 | Home",
    ]


def test_loot_empty_returns_empty_list():
    t = _RecFake([("loot", ["LOOT 0", "OK"])])
    assert EspAdapter(t).loot() == []


def test_loot_without_terminator_raises_esp_error():
    t = _RecFake([("loot", ["cred"])])
    with pytest.raises(EspError):
        EspAdapter(t).loot()


def test_clear_loot_sends_lootc():
    t = _RecFake([("lootc", ["OK lootc"])])
    EspAdapter(t).clear_loot()
    assert t.sent == ["lootc"]


def test_status_parses_key_value_pairs():
    t = _RecFake(
        [("status", ["STATUS mode=2 evil=0 apN=5 nsel=1 busy=0"])]
    )
    assert EspAdapter(t).status() == {
        "mode": 2,
        "evil": 0,
        "apN": 5,
        "nsel": 1,
        "busy": 0,
    }


def test_status_is_lenient_about_colon_pairs_and_noise():
    t = _RecFake(
        [("status", ["<<<web-ui-mode>>>", "STATUS mode:idle busy:0 note=ok"])]
    )
    assert EspAdapter(t).status() == {"mode": "idle", "busy": 0, "note": "ok"}


def test_status_without_reply_raises_esp_error():
    with pytest.raises(EspError):
        EspAdapter(_RecFake([])).status()


def test_action_transport_gone_propagates():
    t = _RecFake([])
    t.die()
    with pytest.raises(TransportGone):
        EspAdapter(t).deauth()


def test_loot_transport_gone_propagates():
    t = _RecFake([])
    t.die()
    with pytest.raises(TransportGone):
        EspAdapter(t).loot()


def test_endless_action_returns_within_bound(monkeypatch):
    monkeypatch.setattr(esp, "MAX_READ_SECONDS", 0.05)
    t = _EndlessTransport()
    start = time.monotonic()
    with pytest.raises(EspError):
        EspAdapter(t).deauth()
    assert time.monotonic() - start < 1.0
    assert t.resets == 1

import json
import re
from pathlib import Path

from backend.loot import (
    list_crackable,
    save_action_log,
    save_capture,
    save_wifi_loot,
)

TS_RE = re.compile(r"^\d{8}-\d{6}")


def test_save_wifi_loot_writes_creds_in_timestamped_dir(tmp_path):
    out = save_wifi_loot(["user:pass"], "evil Get-2G!", base=tmp_path)
    assert out.is_dir()
    assert out.parent == tmp_path / "wifi"
    assert TS_RE.match(out.name)
    assert out.name.endswith("-evil-get-2g")
    assert (out / "creds.log").read_text() == "user:pass\n"


def test_save_wifi_loot_one_line_per_entry(tmp_path):
    out = save_wifi_loot(["a:1", "b:2"], "x", base=tmp_path)
    assert (out / "creds.log").read_text() == "a:1\nb:2\n"


def test_label_slug_has_no_special_chars(tmp_path):
    out = save_wifi_loot(["k"], "  Weird  Ssid ** @#  ", base=tmp_path)
    assert re.fullmatch(r"\d{8}-\d{6}-[a-z0-9]+(-[a-z0-9]+)*", out.name)


def test_traversal_labels_cannot_escape_wifi_dir(tmp_path):
    base = tmp_path / "loot"
    for label in ["../../etc", "a/b", "..\\..\\x", "..", "/abs/path"]:
        out = save_wifi_loot(["k"], label, base=base).resolve()
        assert out.is_relative_to((base / "wifi").resolve()), label
        assert ".." not in out.name and "/" not in out.name


def test_empty_label_gets_fallback_name(tmp_path):
    out = save_wifi_loot(["k"], "!!!", base=tmp_path)
    assert out.is_dir() and out.parent == tmp_path / "wifi"
    assert (out / "creds.log").exists()


def test_same_second_same_label_does_not_clobber(tmp_path):
    a = save_wifi_loot(["first"], "net", base=tmp_path)
    b = save_wifi_loot(["second"], "net", base=tmp_path)
    assert a != b
    assert (a / "creds.log").read_text() == "first\n"
    assert (b / "creds.log").read_text() == "second\n"


def test_save_action_log_appends_one_json_line_per_call(tmp_path):
    p = save_action_log({"job": "deauth", "result": "ok"}, base=tmp_path)
    assert p == tmp_path / "wifi" / "actions.log"
    assert len(p.read_text().splitlines()) == 1
    save_action_log({"job": "beacon", "result": "fail"}, base=tmp_path)
    lines = p.read_text().splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0]) == {"job": "deauth", "result": "ok"}
    assert json.loads(lines[1]) == {"job": "beacon", "result": "fail"}


def test_creds_log_is_owner_only(tmp_path):
    out = save_wifi_loot(["u:p"], "net", base=tmp_path)
    assert oct((out / "creds.log").stat().st_mode & 0o777) == "0o600"


def test_capture_dir_and_wifi_dir_are_owner_only(tmp_path):
    out = save_wifi_loot(["u:p"], "net", base=tmp_path)
    assert oct(out.stat().st_mode & 0o777) == "0o700"
    assert oct((tmp_path / "wifi").stat().st_mode & 0o777) == "0o700"


def test_actions_log_is_owner_only(tmp_path):
    p = save_action_log({"job": "x"}, base=tmp_path)
    assert oct(p.stat().st_mode & 0o777) == "0o600"


def test_embedded_newlines_do_not_split_cred_entries(tmp_path):
    out = save_wifi_loot(["a:1\nINJECT", "b:2\r\nc", "d:\x0b4"], "net", base=tmp_path)
    text = (out / "creds.log").read_text()
    assert text == "a:1 INJECT\nb:2  c\nd: 4\n"
    assert len(text.splitlines()) == 3


def test_non_serializable_action_entry_raises_and_writes_nothing(tmp_path):
    import pytest

    with pytest.raises(TypeError):
        save_action_log({"job": object()}, base=tmp_path)
    assert not (tmp_path / "wifi" / "actions.log").exists()


# --- Task 4: capture bytes + crack-readiness ---------------------------------

def test_save_capture_writes_bytes_in_timestamped_dir(tmp_path):
    out = save_capture(b"\x00pcap", "evil Get-2G", base=tmp_path)
    assert out.is_dir()
    assert out.parent == tmp_path / "wifi"
    assert TS_RE.match(out.name)
    assert out.name.endswith("-evil-get-2g")
    assert (out / "capture.pcap").read_bytes() == b"\x00pcap"


def test_save_capture_file_is_owner_only(tmp_path):
    out = save_capture(b"x", "net", base=tmp_path)
    assert oct((out / "capture.pcap").stat().st_mode & 0o777) == "0o600"
    assert oct(out.stat().st_mode & 0o777) == "0o700"


def test_save_capture_custom_ext(tmp_path):
    out = save_capture(b"abc", "net", base=tmp_path, ext="hc22000")
    assert (out / "capture.hc22000").read_bytes() == b"abc"


def test_save_capture_same_second_same_label_does_not_clobber(tmp_path):
    a = save_capture(b"first", "net", base=tmp_path)
    b = save_capture(b"second", "net", base=tmp_path)
    assert a != b
    assert (a / "capture.pcap").read_bytes() == b"first"
    assert (b / "capture.pcap").read_bytes() == b"second"


def test_list_crackable_empty_when_absent_or_only_pcap(tmp_path):
    assert list_crackable(tmp_path) == []  # no wifi/ dir at all
    save_capture(b"\x00pcap", "net", base=tmp_path)  # only a .pcap exists
    assert list_crackable(tmp_path) == []


def test_list_crackable_finds_hc22000_anywhere_under_wifi(tmp_path):
    cap = save_capture(b"\x00pcap", "net", base=tmp_path)
    hc = cap / "net.hc22000"
    hc.write_bytes(b"WPA*02*...")
    found = list_crackable(tmp_path)
    assert found == [hc]


def test_list_crackable_is_sorted(tmp_path):
    wifi = tmp_path / "wifi"
    wifi.mkdir(parents=True)
    (wifi / "b.hc22000").write_bytes(b"b")
    (wifi / "a.hc22000").write_bytes(b"a")
    assert [p.name for p in list_crackable(tmp_path)] == ["a.hc22000", "b.hc22000"]

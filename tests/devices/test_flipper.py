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


# --- operator control: CLI allowlist, text pulls, app launch -----------------

from backend.devices.flipper import CommandNotAllowed, TruncatedResponse  # noqa: E402


@pytest.mark.parametrize(
    "line",
    ["storage remove /ext/x", "storage format /ext", "update", "factory_reset",
     "subghz tx 433920000", "storage write /ext/a", "storagex list /ext", ""],
)
def test_run_refuses_destructive_or_unknown_verbs(line):
    t = FakeTransport([(line, ["should never be returned"])])
    with pytest.raises(CommandNotAllowed):
        FlipperAdapter(t).run(line)


def test_run_allowed_verb_returns_lines():
    t = FakeTransport([("power info", ["charge: 88"])])
    lines, truncated = FlipperAdapter(t).run("power info")
    assert lines == ["charge: 88"] and truncated is False


def test_read_text_strips_size_header():
    t = FakeTransport([("storage read /ext/nfc/card.nfc", ["Size: 12", "Filetype: X", "UID: 01"])])
    assert FlipperAdapter(t).read_text("/ext/nfc/card.nfc") == ["Filetype: X", "UID: 01"]


@pytest.mark.parametrize("path", ["/ext/fap/app.fap", "/ext/bm/a.bm", "/ext/x.png"])
def test_read_text_refuses_binary_extensions(path):
    t = FakeTransport([])
    with pytest.raises(CommandNotAllowed):
        FlipperAdapter(t).read_text(path)


def test_read_text_rejects_traversal():
    with pytest.raises(CommandNotAllowed):
        FlipperAdapter(FakeTransport([])).read_text("/ext/../etc/passwd.txt")


def test_read_text_truncated_raises_instead_of_partial(monkeypatch):
    monkeypatch.setattr(flipper, "MAX_TEXT_LINES", 2)
    t = FakeTransport([("storage read /ext/a.log", ["l1", "l2", "l3", "l4"])])
    with pytest.raises(TruncatedResponse):
        FlipperAdapter(t).read_text("/ext/a.log")


@pytest.mark.parametrize("name", ["", "x;rm -rf", "a\nb", "../evil"])
def test_open_app_rejects_bad_names(name):
    with pytest.raises(CommandNotAllowed):
        FlipperAdapter(FakeTransport([])).open_app(name)


def test_open_app_sends_loader_open():
    t = FakeTransport([("loader open Snake Game", ["started"])])
    assert FlipperAdapter(t).open_app("Snake Game") is True


def test_probe_reads_firmware_version_from_info_device():
    # Real Flipper firmware prints no "fw:" banner; the version lives in info device.
    t = FakeTransport([
        ("info device", [
            "info device",
            "hardware.model                : Flipper Zero",
            "firmware.version              : 0.99.0",
            "firmware.branch.name          : dev",
        ]),
    ])
    assert FlipperAdapter(t).probe() == "0.99.0"


def test_probe_none_when_info_has_no_model():
    t = FakeTransport([("info device", ["info device", "something: else"])])
    assert FlipperAdapter(t).probe() is None


def test_list_dir_parses_tab_indented_flipper_entries():
    # Real output: tab-indented entries, files carry a size token like "176935b".
    t = FakeTransport([(
        "storage list /ext",
        [
            "storage list /ext",
            "\t[D] apps",
            "\t[F] Manifest 176935b",
            "\t[F] my file 4.5k",
        ],
    )])
    assert FlipperAdapter(t).list_dir("/ext") == ["apps/", "Manifest", "my file"]

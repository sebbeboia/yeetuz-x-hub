import subprocess
from types import SimpleNamespace

from backend import status
from backend.status import _vcgencmd_throttled, read_power


def test_undervoltage_bit_detected():
    ps = read_power(get_throttled=lambda: 0x1, source="PACK")
    assert ps.undervolt is True and ps.source == "PACK"


def test_clean_power():
    ps = read_power(get_throttled=lambda: 0x0)
    assert ps.undervolt is False and ps.throttled is False


def test_throttled_bit_detected():
    ps = read_power(get_throttled=lambda: 0x4)
    assert ps.throttled is True and ps.undervolt is False


def test_combined_flags_decoded_and_preserved():
    ps = read_power(get_throttled=lambda: 0x5)
    assert ps.throttled is True and ps.undervolt is True
    assert ps.flags == 0x5


def test_vcgencmd_missing_binary_returns_zero(monkeypatch):
    def boom(*args, **kwargs):
        raise FileNotFoundError("vcgencmd")

    monkeypatch.setattr(status.subprocess, "run", boom)
    assert _vcgencmd_throttled() == 0


def test_vcgencmd_timeout_returns_zero(monkeypatch):
    def slow(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="vcgencmd", timeout=2)

    monkeypatch.setattr(status.subprocess, "run", slow)
    assert _vcgencmd_throttled() == 0


def test_vcgencmd_parses_throttled_hex(monkeypatch):
    fake = SimpleNamespace(stdout="throttled=0x50005\n")
    monkeypatch.setattr(status.subprocess, "run", lambda *a, **k: fake)
    assert _vcgencmd_throttled() == 0x50005


def test_vcgencmd_no_match_returns_zero(monkeypatch):
    fake = SimpleNamespace(stdout="unexpected output\n")
    monkeypatch.setattr(status.subprocess, "run", lambda *a, **k: fake)
    assert _vcgencmd_throttled() == 0

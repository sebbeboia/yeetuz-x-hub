from backend.status import read_power


def test_undervoltage_bit_detected():
    ps = read_power(get_throttled=lambda: 0x1, source="PACK")
    assert ps.undervolt is True and ps.source == "PACK"


def test_clean_power():
    ps = read_power(get_throttled=lambda: 0x0)
    assert ps.undervolt is False and ps.throttled is False

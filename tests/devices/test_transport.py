import pytest

from backend.devices.transport import FakeTransport, TransportGone


def test_fake_transport_scripts_responses():
    t = FakeTransport([("info", ["model: flipper", "fw: 1.0"])])
    t.write_line("info")
    assert t.read_line(0.1) == "model: flipper"
    assert t.read_line(0.1) == "fw: 1.0"
    assert t.read_line(0.1) is None  # drained -> timeout


def test_fake_transport_gone_raises():
    t = FakeTransport([])
    t.die()
    with pytest.raises(TransportGone):
        t.write_line("x")


class _StubSerial:
    """Stands in for serial.Serial: readline() pops scripted chunks, '' means timeout."""

    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.timeout = None
        self.is_open = True
        self.resets = 0

    def readline(self):
        item = self.chunks.pop(0) if self.chunks else b""
        if isinstance(item, Exception):
            raise item
        return item

    def write(self, data):
        return len(data)

    def reset_input_buffer(self):
        self.resets += 1

    def close(self):
        self.is_open = False


def _serial_transport_with(monkeypatch, chunks):
    import serial

    stub = _StubSerial(chunks)
    monkeypatch.setattr(serial, "Serial", lambda **kwargs: stub)
    from backend.devices.transport import SerialTransport

    return SerialTransport("/dev/fake")


def test_serial_partial_line_before_timeout_returns_none_then_full_line(monkeypatch):
    t = _serial_transport_with(monkeypatch, [b"model: fl", b"ipper\r\n"])
    assert t.read_line(0.1) is None  # timed out mid-line: no partial returned
    assert t.read_line(0.1) == "model: flipper"  # completed once newline arrives
    assert t.read_line(0.1) is None  # nothing left


def test_serial_exception_becomes_transport_gone(monkeypatch):
    import serial

    t = _serial_transport_with(monkeypatch, [serial.SerialException("unplugged")])
    with pytest.raises(TransportGone):
        t.read_line(0.1)


def test_fake_transport_rejects_embedded_newline():
    t = FakeTransport([])
    with pytest.raises(ValueError):
        t.write_line("info\nstorage remove /x")


def test_fake_transport_rejects_carriage_return_and_nul():
    t = FakeTransport([])
    with pytest.raises(ValueError):
        t.write_line("info\rx")
    with pytest.raises(ValueError):
        t.write_line("info\x00x")


def test_fake_transport_writes_normal_line():
    t = FakeTransport([("info device", ["fw: 1.0"])])
    t.write_line("info device")
    assert t.read_line(0.1) == "fw: 1.0"


def test_serial_transport_rejects_embedded_newline(monkeypatch):
    t = _serial_transport_with(monkeypatch, [])
    with pytest.raises(ValueError):
        t.write_line("info\nstorage remove /x")


def test_serial_transport_rejects_nul(monkeypatch):
    t = _serial_transport_with(monkeypatch, [])
    with pytest.raises(ValueError):
        t.write_line("info\x00")


def test_serial_transport_writes_normal_line(monkeypatch):
    import serial

    written = []
    stub = _StubSerial([])
    stub.write = lambda data: written.append(data) or len(data)
    monkeypatch.setattr(serial, "Serial", lambda **kwargs: stub)
    from backend.devices.transport import SerialTransport

    SerialTransport("/dev/fake").write_line("info device")
    assert written == [b"info device\n"]


def test_fake_transport_reset_input_empties_pending():
    t = FakeTransport([("", ["stale 1", "stale 2"])])
    t.reset_input()
    assert t.read_line(0.1) is None


def test_serial_transport_reset_input_clears_buffer_and_device(monkeypatch):
    import serial

    stub = _StubSerial([b"partial"])
    monkeypatch.setattr(serial, "Serial", lambda **kwargs: stub)
    from backend.devices.transport import SerialTransport

    t = SerialTransport("/dev/fake")
    assert t.read_line(0.1) is None  # leaves "partial" buffered
    t.reset_input()
    assert stub.resets == 1
    assert t._buf == b""
    assert t.read_line(0.1) is None

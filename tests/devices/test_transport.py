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


def test_fake_transport_dead_at_boot_then_reopen():
    t = FakeTransport([("ping", ["PONG"])], dead=True)
    assert t.is_open is False
    with pytest.raises(TransportGone):
        t.reopen()  # still absent
    t.make_available()
    t.reopen()
    assert t.is_open is True
    t.write_line("ping")
    assert t.read_line(0.1) == "PONG"


def test_fake_transport_reopen_after_die_rearms():
    t = FakeTransport([("", ["banner"])])
    assert t.read_line(0.1) == "banner"
    t.die()
    assert t.is_open is False
    t.make_available()
    t.reopen()
    assert t.is_open is True
    assert t.read_line(0.1) == "banner"  # unsolicited lines re-queued


def test_serial_transport_absent_port_constructs_disconnected(monkeypatch):
    import serial

    def boom(**kwargs):
        raise serial.SerialException("no such port")

    monkeypatch.setattr(serial, "Serial", boom)
    from backend.devices.transport import SerialTransport

    t = SerialTransport("/dev/absent")  # must NOT raise at construction
    assert t.is_open is False
    with pytest.raises(TransportGone):
        t.read_line(0.1)  # I/O on an unopened handle fails cleanly


def test_serial_transport_reopen_recreates_handle(monkeypatch):
    import serial

    created = []

    def make(**kwargs):
        stub = _StubSerial([b"line\r\n"])
        created.append(stub)
        return stub

    monkeypatch.setattr(serial, "Serial", make)
    from backend.devices.transport import SerialTransport

    t = SerialTransport("/dev/fake")
    assert t.is_open is True
    assert len(created) == 1
    t.reopen()
    assert len(created) == 2  # a fresh handle was built
    assert created[0].is_open is False  # the old one was closed
    assert t.is_open is True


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


def test_serial_transport_default_eol_is_lf_and_flipper_uses_cr():
    # Flipper CLI executes only lines ended by CR; ESP firmware expects LF.
    import backend.devices.transport as transport_mod

    class _Ser:
        is_open = True
        def __init__(self): self.written = []
        def write(self, data): self.written.append(data)
        def close(self): pass

    class _Mod:
        SerialException = OSError
        def __init__(self, ser): self.ser = ser
        def Serial(self, **kwargs): return self.ser

    for eol, expected in (("\n", b"info device\n"), ("\r", b"info device\r")):
        ser = _Ser()
        t = object.__new__(transport_mod.SerialTransport)
        t._serial = _Mod(ser); t._serial_error = OSError
        t._port = "x"; t._baud = 115200; t._buf = b""; t._ser = ser; t._eol = eol
        t.write_line("info device")
        assert ser.written == [expected]

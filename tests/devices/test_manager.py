import pytest

from backend.devices.manager import DeviceBusy, DeviceManager, NotArmed
from backend.devices.transport import FakeTransport
from backend.models import DeviceKind, DeviceState


def fake_ready_factory() -> FakeTransport:
    """A transport factory that always opens, so the device registers as READY."""
    return FakeTransport([])


def test_acquire_blocks_second_job():
    m = DeviceManager()
    m.register(DeviceKind.ESP, fake_ready_factory)
    with m.acquire(DeviceKind.ESP, "deauth"):
        assert m.status(DeviceKind.ESP).state is DeviceState.BUSY
        with pytest.raises(DeviceBusy):
            m.acquire(DeviceKind.ESP, "scan")
    assert m.status(DeviceKind.ESP).state is DeviceState.READY  # released


def test_disconnect_releases_lock_and_marks_state():
    m = DeviceManager()
    m.register(DeviceKind.ESP, fake_ready_factory)
    lease = m.acquire(DeviceKind.ESP, "deauth").__enter__()
    m.on_disconnect(DeviceKind.ESP)
    assert m.status(DeviceKind.ESP).state is DeviceState.DISCONNECTED
    # lock is free again:
    m.register(DeviceKind.ESP, fake_ready_factory)
    with m.acquire(DeviceKind.ESP, "scan"):
        pass


def test_require_armed_and_disarm_aborts():
    m = DeviceManager()
    armed = m.armed
    aborted = []
    armed.on_disarm(lambda: aborted.append(True))
    with pytest.raises(NotArmed):
        m.require_armed()
    armed.arm()
    m.require_armed()  # no raise
    armed.disarm()
    assert aborted == [True]


def test_disarm_runs_every_callback_even_if_one_raises():
    m = DeviceManager()
    armed = m.armed
    ran = []

    def boom():
        ran.append("first")
        raise RuntimeError("abort hook failed")

    armed.on_disarm(boom)
    armed.on_disarm(lambda: ran.append("second"))
    armed.arm()
    armed.disarm()
    # the failing first hook must not skip the second, and armed must stay False
    assert ran == ["first", "second"]
    assert armed.armed is False


def test_stale_lease_cannot_release_new_owner():
    m = DeviceManager()
    m.register(DeviceKind.ESP, fake_ready_factory)
    lease_a = m.acquire(DeviceKind.ESP, "deauth")
    # device vanishes and comes back; a new owner takes the lock
    m.on_disconnect(DeviceKind.ESP)
    m.register(DeviceKind.ESP, fake_ready_factory)
    lease_b = m.acquire(DeviceKind.ESP, "scan")
    assert m.status(DeviceKind.ESP).state is DeviceState.BUSY
    # the stale lease must NOT free lease_b's lock
    lease_a.__exit__(None, None, None)
    assert m.status(DeviceKind.ESP).state is DeviceState.BUSY
    # the real owner still releases normally
    lease_b.__exit__(None, None, None)
    assert m.status(DeviceKind.ESP).state is DeviceState.READY


def test_acquire_refuses_disconnected_device():
    # A DISCONNECTED/UNAVAILABLE device must never be marked BUSY.
    m = DeviceManager()

    def dead_factory() -> FakeTransport:
        from backend.devices.transport import TransportGone

        raise TransportGone("absent")

    m.register(DeviceKind.ESP, dead_factory)
    assert m.status(DeviceKind.ESP).state is DeviceState.DISCONNECTED
    with pytest.raises(DeviceBusy):
        m.acquire(DeviceKind.ESP, "scan")
    # State is unchanged by the refused acquire.
    assert m.status(DeviceKind.ESP).state is DeviceState.DISCONNECTED


def test_register_absent_transport_is_disconnected_then_reconnects():
    # A transport that constructs but cannot open yet (device absent at boot)
    # registers DISCONNECTED (not a crash); reconnect() reopens it to READY.
    m = DeviceManager()
    t = FakeTransport([], dead=True)
    m.register(DeviceKind.ESP, lambda: t)
    assert m.status(DeviceKind.ESP).state is DeviceState.DISCONNECTED

    assert m.reconnect(DeviceKind.ESP) is False  # still absent
    assert m.status(DeviceKind.ESP).state is DeviceState.DISCONNECTED

    t.make_available()
    assert m.reconnect(DeviceKind.ESP) is True
    assert m.status(DeviceKind.ESP).state is DeviceState.READY


def test_reconnect_is_noop_when_not_disconnected():
    m = DeviceManager()
    m.register(DeviceKind.ESP, fake_ready_factory)
    assert m.status(DeviceKind.ESP).state is DeviceState.READY
    assert m.reconnect(DeviceKind.ESP) is False  # already READY -> no-op


def test_register_refuses_held_device():
    m = DeviceManager()
    m.register(DeviceKind.ESP, fake_ready_factory)
    with m.acquire(DeviceKind.ESP, "deauth"):
        with pytest.raises(DeviceBusy):
            m.register(DeviceKind.ESP, fake_ready_factory)
        # the live lock is untouched by the refused re-register
        assert m.status(DeviceKind.ESP).state is DeviceState.BUSY



def test_sweep_lease_flags_silent_device_then_recovers():
    # The liveness sweep holds the lease while probing: a silent device must end
    # UNAVAILABLE (release must not restore READY), operator jobs must be refused
    # both while the sweep holds the port and while the device is UNAVAILABLE,
    # and a later answering sweep must bring the device back to READY.
    from backend.devices.manager import DeviceBusy, DeviceManager
    from backend.devices.transport import FakeTransport
    from backend.models import DeviceKind, DeviceState

    m = DeviceManager()
    m.register(DeviceKind.FLIPPER, lambda: FakeTransport([]))

    def api_refused() -> bool:
        try:
            m.acquire(DeviceKind.FLIPPER, "flipper-api")
        except DeviceBusy:
            return True
        return False

    # Silent sweep: probe finds nothing and flags the device.
    with m.acquire(DeviceKind.FLIPPER, "monitor", allow_unavailable=True):
        assert api_refused()
        m.mark_unavailable(DeviceKind.FLIPPER)
    assert m.status(DeviceKind.FLIPPER).state is DeviceState.UNAVAILABLE
    assert api_refused()

    # Answering sweep: nothing flagged, lease release restores READY.
    with m.acquire(DeviceKind.FLIPPER, "monitor", allow_unavailable=True):
        assert api_refused()
    assert m.status(DeviceKind.FLIPPER).state is DeviceState.READY

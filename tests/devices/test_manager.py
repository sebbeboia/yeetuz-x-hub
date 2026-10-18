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

"""TERM: the PTY session and the /ws/term WebSocket.

The real PtyTerminal is exercised once against /bin/sh (a genuine pseudo-
terminal, no mocks). The WebSocket flow is tested with a pipe-backed fake so
the routing, Origin refusal, resize/input forwarding and shell-exit close are
checked without spawning a shell per test.
"""

import os
import time

import pytest
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketDenialResponse
from starlette.websockets import WebSocketDisconnect

from backend.app import create_app
from backend.devices.manager import DeviceManager
from backend.devices.transport import FakeTransport
from backend.models import DeviceKind, PowerStatus
from backend.terminal import PtyTerminal, default_shell_argv

ALLOWED = "http://localhost:8080"
WS = {"host": "localhost", "origin": ALLOWED}
REFUSED = (WebSocketDisconnect, WebSocketDenialResponse)


class _Monitor:
    async def tick(self):
        return []

    def summary(self) -> dict:
        return {"aps": 0, "clients": 0, "rf_hits_60s": 0}


class PipeTerminal:
    """Stands in for PtyTerminal: a real fd (for add_reader), no shell."""

    instances: list["PipeTerminal"] = []

    def __init__(self) -> None:
        self.r, self.w = os.pipe()
        self.fd = self.r
        self.written: list[bytes] = []
        self.sizes: list[tuple[int, int]] = []
        self.closed = False
        PipeTerminal.instances.append(self)

    def read(self, size: int = 4096) -> bytes:
        try:
            return os.read(self.r, size)
        except OSError:
            return b""

    def write(self, data: bytes) -> None:
        self.written.append(data)

    def resize(self, cols: int, rows: int) -> None:
        self.sizes.append((cols, rows))

    def output(self, data: bytes) -> None:
        os.write(self.w, data)

    def finish(self) -> None:
        os.close(self.w)  # reader sees EOF: the "shell" exited

    def close(self) -> None:
        self.closed = True
        for fd in (self.r, self.w):
            try:
                os.close(fd)
            except OSError:
                pass


def _app(factory):
    manager = DeviceManager()
    manager.register(DeviceKind.ESP, lambda: FakeTransport([]))
    return create_app(
        manager,
        _Monitor(),
        lambda: PowerStatus(source="WALL", throttled=False, undervolt=False, flags=0),
        tick_interval=0.01,
        terminal_factory=factory,
    )


def test_pty_terminal_runs_a_real_shell_and_reads_output():
    term = PtyTerminal(["/bin/sh", "-c", "echo YXHUB_PTY_OK"], cwd="/tmp")
    try:
        buf = b""
        deadline = time.time() + 5
        while time.time() < deadline:
            chunk = term.read()
            if not chunk:
                break
            buf += chunk
        assert b"YXHUB_PTY_OK" in buf
    finally:
        term.close()


def test_pty_terminal_default_shell_is_login_shell(monkeypatch):
    monkeypatch.delenv("YEETUZX_TERM_CMD", raising=False)
    monkeypatch.setenv("SHELL", "/bin/zsh")
    assert default_shell_argv() == ["/bin/zsh", "-l"]
    monkeypatch.setenv("YEETUZX_TERM_CMD", "/bin/bash --norc")
    assert default_shell_argv() == ["/bin/bash", "--norc"]


def test_term_route_absent_without_factory():
    with TestClient(_app(None), base_url="http://localhost") as client:
        with pytest.raises(REFUSED):
            with client.websocket_connect("/ws/term", headers=WS):
                pass


def test_term_refuses_cross_site_origin():
    with TestClient(_app(PipeTerminal), base_url="http://localhost") as client:
        with pytest.raises(REFUSED):
            with client.websocket_connect(
                "/ws/term", headers={"host": "localhost", "origin": "https://evil.example"}
            ):
                pass


def test_term_forwards_input_resize_and_output_then_closes_on_exit():
    PipeTerminal.instances.clear()
    with TestClient(_app(PipeTerminal), base_url="http://localhost") as client:
        with client.websocket_connect("/ws/term", headers=WS) as ws:
            term = PipeTerminal.instances[-1]
            ws.send_json({"t": "resize", "cols": 100, "rows": 30})
            ws.send_json({"t": "in", "d": "ls\n"})
            term.output(b"hello")
            assert ws.receive_text() == "hello"
            term.finish()  # shell exits -> server closes the socket
            with pytest.raises(WebSocketDisconnect) as exc:
                ws.receive_text()
            assert exc.value.code == 1000
        # Input and resize reached the terminal; the session was torn down.
        assert term.written == [b"ls\n"]
        assert (100, 30) in term.sizes
        assert term.closed is True


def test_term_session_cap_refuses_extra_shells(monkeypatch):
    import backend.app as app_mod

    monkeypatch.setattr(app_mod, "MAX_TERMINALS", 0)
    with TestClient(_app(PipeTerminal), base_url="http://localhost") as client:
        with pytest.raises(REFUSED):
            with client.websocket_connect("/ws/term", headers=WS):
                pass


def test_pty_terminal_failed_exec_reports_and_exits_without_forking_server():
    # A missing shell must end the child with a message, not let the forked
    # child run on as a copy of the hub. Reaching the assertions proves the
    # child exited (os._exit), since the test process would otherwise fork.
    term = PtyTerminal(["/nonexistent/yeetuz-no-such-shell"], cwd="/tmp")
    try:
        buf = b""
        deadline = time.time() + 5
        while time.time() < deadline:
            chunk = term.read()
            if not chunk:
                break
            buf += chunk
        assert b"could not start" in buf
    finally:
        term.close()

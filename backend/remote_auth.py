"""Bearer-token gate for the hub's API when it is reached over the network.

The hub is loopback-only by default and needs no auth there. When the operator
opts into remote access (``YEETUZX_BIND`` set to a routable address, e.g. the
Pi's LAN IP for the phone PWA), every ``/api`` and ``/ws`` request must present
``YEETUZX_TOKEN``:

* HTTP:       ``Authorization: Bearer <token>``
* WebSocket:  ``Sec-WebSocket-Protocol: yzx-auth, <token>`` (browsers cannot set
  headers on a WS upgrade, but they can offer subprotocols). The token is never
  in the URL, so access logs do not record it.

Direct loopback clients (the kiosk dashboard on the Pi itself) are exempt from
the token on ``/api`` and ``/ws`` only, and only when they carry no forwarding
headers. A reverse proxy such as ``tailscale serve`` connects from 127.0.0.1
too, so its requests are recognised by the headers it adds and must
authenticate. ``/ws/term`` (an interactive shell) is never exempt: it always
needs the token when one is configured.

Static files (the PWA shell, the dashboard) are not guarded: they hold no
secrets, and the shell needs to load before the user has typed the token.
"""

from __future__ import annotations

import hmac
import json
from typing import Any

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
FORWARDING_HEADERS = frozenset({b"forwarded", b"x-forwarded-for", b"x-real-ip"})
GUARDED_PREFIXES = ("/api", "/ws")
SHELL_PATH = "/ws/term"
WS_AUTH_PROTOCOL = "yzx-auth"


def _is_guarded(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") for p in GUARDED_PREFIXES)


def _is_direct_loopback(scope: dict[str, Any]) -> bool:
    if scope.get("path") == SHELL_PATH:
        return False  # the shell is never trusted on loopback alone
    client = scope.get("client")
    if not client or client[0] not in LOOPBACK_HOSTS:
        return False
    return not any(name in FORWARDING_HEADERS for name, _ in scope.get("headers", []))


def _requested_protocols(scope: dict[str, Any]) -> list[str]:
    for name, value in scope.get("headers", []):
        if name == b"sec-websocket-protocol":
            return [p.strip() for p in value.decode("latin-1").split(",") if p.strip()]
    return []


def negotiated_subprotocol(scope: dict[str, Any]) -> str | None:
    """Subprotocol to echo on accept: the auth marker, if the client offered it.

    Browsers abort the handshake when the server accepts with a protocol that
    was not offered, so this must mirror exactly what the client sent.
    """
    return WS_AUTH_PROTOCOL if WS_AUTH_PROTOCOL in _requested_protocols(scope) else None


def _presented_token(scope: dict[str, Any]) -> str | None:
    for name, value in scope.get("headers", []):
        if name == b"authorization":
            text = value.decode("latin-1")
            scheme, _, token = text.partition(" ")
            if scheme.lower() == "bearer" and token:
                return token.strip()
    if scope["type"] == "websocket":
        protocols = _requested_protocols(scope)
        if len(protocols) >= 2 and protocols[0] == WS_AUTH_PROTOCOL:
            return protocols[1]
    return None


class TokenGate:
    """ASGI middleware: refuse guarded requests that lack the configured token."""

    def __init__(self, app, token: str) -> None:
        if not token:
            raise ValueError("TokenGate needs a non-empty token")
        self.app = app
        self._token = token

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket") or not _is_guarded(scope.get("path", "")):
            await self.app(scope, receive, send)
            return
        if _is_direct_loopback(scope):
            await self.app(scope, receive, send)
            return
        presented = _presented_token(scope)
        if presented is not None and hmac.compare_digest(
            presented.encode("utf-8"), self._token.encode("utf-8")
        ):
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        body = json.dumps({"error": "unauthorized"}).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"www-authenticate", b"Bearer"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

"""Bearer-token gate for the hub's API when it is reached over the network.

The hub is loopback-only by default and needs no auth there. When the operator
opts into remote access (``YEETUZX_BIND`` set to a routable address, e.g. the
Pi's LAN IP for the phone PWA), every ``/api`` and ``/ws`` request must present
``YEETUZX_TOKEN``:

* HTTP:       ``Authorization: Bearer <token>``
* WebSocket:  ``?token=<token>`` (browsers cannot set headers on WS upgrades)

Direct loopback clients (the kiosk dashboard on the Pi itself) are exempt, but
only when they carry no forwarding headers. A reverse proxy such as
``tailscale serve`` connects from 127.0.0.1 too, so its requests are recognised
by the headers it adds and still have to authenticate.

Static files (the PWA shell, the dashboard) are not guarded: they hold no
secrets, and the shell needs to load before the user has typed the token.
"""

from __future__ import annotations

import hmac
import json
from typing import Any
from urllib.parse import parse_qs

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
FORWARDING_HEADERS = frozenset({b"forwarded", b"x-forwarded-for", b"x-real-ip"})
GUARDED_PREFIXES = ("/api", "/ws")


def _is_guarded(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") for p in GUARDED_PREFIXES)


def _is_direct_loopback(scope: dict[str, Any]) -> bool:
    client = scope.get("client")
    if not client or client[0] not in LOOPBACK_HOSTS:
        return False
    return not any(name in FORWARDING_HEADERS for name, _ in scope.get("headers", []))


def _presented_token(scope: dict[str, Any]) -> str | None:
    for name, value in scope.get("headers", []):
        if name == b"authorization":
            text = value.decode("latin-1")
            scheme, _, token = text.partition(" ")
            if scheme.lower() == "bearer" and token:
                return token.strip()
    if scope["type"] == "websocket":
        query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
        values = query.get("token")
        if values:
            return values[0]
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

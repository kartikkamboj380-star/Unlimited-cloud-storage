"""Traffic accounting for the HTTP boundary of the application.

The most important number of a storage platform is how many *file* bytes the
server actually moves. SkyVault can relay a file (server -> client) or hand
out only the catalogue so that the device pulls the bytes out of Telegram by
itself (client <- Telegram). The second way costs the operator nothing, and
this module makes that difference measurable instead of a claim.

The meter counts the bytes that really cross the socket (body only, the
headers are negligible) and groups them by route, so

    GET /api/files/{id}/download            -> the relayed file bytes
    GET /api/uploads/direct/download/{id}   -> a few hundred bytes of JSON

can be compared directly.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send


class RouteStat:
    """The traffic of one route."""

    __slots__ = ("requests", "sent", "received")

    def __init__(self) -> None:
        self.requests = 0
        self.sent = 0
        self.received = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "requests": self.requests,
            "sent_bytes": self.sent,
            "received_bytes": self.received,
        }


class TrafficMeter:
    """Counts the bytes that the application sends and receives."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._routes: dict[str, RouteStat] = {}
        self._sent = 0
        self._received = 0
        self._requests = 0
        self._started = time.time()

    async def record(self, route: str, sent: int, received: int) -> None:
        async with self._lock:
            self._sent += sent
            self._received += received
            self._requests += 1
            stat = self._routes.get(route)
            if stat is None:
                stat = self._routes[route] = RouteStat()
            stat.requests += 1
            stat.sent += sent
            stat.received += received

    def reset(self) -> None:
        """Forget everything that was counted so far."""
        self._routes.clear()
        self._sent = 0
        self._received = 0
        self._requests = 0
        self._started = time.time()

    def snapshot(self) -> dict[str, Any]:
        return {
            "uptime_seconds": round(time.time() - self._started, 3),
            "requests": self._requests,
            "sent_bytes": self._sent,
            "received_bytes": self._received,
            "routes": {
                route: stat.as_dict()
                for route, stat in sorted(
                    self._routes.items(), key=lambda item: item[1].sent, reverse=True
                )
            },
        }

    @property
    def sent_bytes(self) -> int:
        return self._sent

    @property
    def received_bytes(self) -> int:
        return self._received


def _route_key(scope: Scope) -> str:
    """The route template (`/api/files/{file_id}/download`) of a request."""
    route = scope.get("route")
    path = getattr(route, "path", None)
    if path:
        return str(path)
    return str(scope.get("path", "unknown"))


class TrafficMiddleware:
    """ASGI middleware that feeds the meter with the real body bytes."""

    def __init__(self, app: ASGIApp, meter: TrafficMeter) -> None:
        self.app = app
        self.meter = meter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        sent = 0
        received = 0

        async def counting_receive() -> Message:
            nonlocal received
            message = await receive()
            if message.get("type") == "http.request":
                received += len(message.get("body", b""))
            return message

        async def counting_send(message: Message) -> None:
            nonlocal sent
            if message.get("type") == "http.response.body":
                sent += len(message.get("body", b""))
            await send(message)

        try:
            await self.app(scope, counting_receive, counting_send)
        finally:
            await self.meter.record(_route_key(scope), sent, received)

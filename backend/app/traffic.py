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
import re
import time
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

#: more distinct routes than this are grouped into "other" - a scanner that
#: hits a million random URLs must not blow up the report
MAX_ROUTE_KEYS = 200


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
                if len(self._routes) >= MAX_ROUTE_KEYS:
                    # a flood of unknown URLs must not grow the report forever
                    route = "other"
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


def _template_to_regex(template: str) -> str:
    """Turn an OpenAPI path template into a regular expression."""
    out = ["^"]
    for part in re.split(r"(\{[^}]+\})", template):
        if not part:
            continue
        if part.startswith("{") and part.endswith("}"):
            name = part[1:-1]
            if ":" in name:
                name, _, converter = name.partition(":")
                out.append(".+" if converter == "path" else "[^/]+")
            else:
                out.append("[^/]+")
        else:
            out.append(re.escape(part))
    out.append("$")
    return "".join(out)


class RouteMatcher:
    """Maps a concrete request path onto the public route template.

    FastAPI keeps the *original* route object in the scope, and its path
    does not contain the prefix the router was mounted under (`/files`
    instead of `/api/files`). The OpenAPI schema does contain the public
    path, so it is used to recover the URL that the operator sees in the
    access log - otherwise the report would name routes that do not exist.
    """

    def __init__(self) -> None:
        self._patterns: list[tuple[re.Pattern[str], str]] = []
        self._built = False

    def build(self, app: Any) -> None:
        """Read the route templates out of the OpenAPI schema (once)."""
        templates: list[str] = []
        try:
            paths = app.openapi().get("paths", {}) or {}
            templates = [str(template) for template in paths]
        except Exception:  # noqa: BLE001 - the meter must never break a request
            templates = []
        # the longer template wins: /api/files/upload before /api/files/{file_id}
        templates.sort(key=len, reverse=True)
        self._patterns = [
            (re.compile(_template_to_regex(template)), template) for template in templates
        ]
        self._built = True

    def match(self, path: str) -> str | None:
        for pattern, template in self._patterns:
            if pattern.match(path):
                return template
        return None


class TrafficMiddleware:
    """ASGI middleware that feeds the meter with the real body bytes."""

    def __init__(self, app: ASGIApp, meter: TrafficMeter) -> None:
        self.app = app
        self.meter = meter
        self._matcher = RouteMatcher()

    def _route_key(self, scope: Scope) -> str:
        """The public route template (`/api/files/{file_id}/download`)."""
        path = str(scope.get("path") or "")
        if not self._matcher._built:
            app = scope.get("app")
            if app is not None:
                self._matcher.build(app)
        template = self._matcher.match(path) if path else None
        if template:
            return template
        # not part of the API (the SPA, the docs, a 404) - keep the keys few
        route = scope.get("route")
        route_path = getattr(route, "path", None)
        if route_path:
            return str(route_path)
        return "unmatched"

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
            await self.meter.record(self._route_key(scope), sent, received)

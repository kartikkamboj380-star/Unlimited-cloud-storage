"""Tests for the security headers of the served application.

The headers are the last line of defence: they are what keeps a file that
a user uploaded from running in the browser of another user.
"""
from __future__ import annotations

import pytest

from .conftest import make_client

pytestmark = pytest.mark.asyncio


async def test_the_csp_of_the_app_allows_the_telegram_websockets():
    """The CSP that the browser gets for the app itself."""
    from app.config import Settings
    from app.main import build_csp

    csp = build_csp(Settings(jwt_secret="x" * 32))
    assert "wss://*.web.telegram.org" in csp
    # and the app itself stays restricted
    assert "default-src 'self'" in csp
    assert "object-src 'none'" in csp
    assert "frame-ancestors 'self'" in csp
    assert "base-uri 'none'" in csp
    assert "script-src 'self'" in csp


async def test_the_security_headers_are_set(app_factory):
    """Every response carries the headers that stop the usual attacks."""
    async with make_client(app_factory()) as c:
        resp = await c.get("/api/health")
        assert resp.headers["x-content-type-options"] == "nosniff"
        assert resp.headers["x-frame-options"] == "SAMEORIGIN"
        assert resp.headers["referrer-policy"] == "strict-origin-when-cross-origin"
        assert "geolocation=()" in resp.headers["permissions-policy"]

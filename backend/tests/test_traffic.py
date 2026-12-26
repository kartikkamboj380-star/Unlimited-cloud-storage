"""Tests for the traffic meter - the number that decides the running cost.

The whole point of the direct download path is that the server moves *no*
file bytes. That claim is only worth something if it is measured, so the
middleware counts the body bytes of every request and groups them by route.

These tests pin down three things:

* the counters are real (a streamed download counts its whole body),
* the routes are separated (a direct plan must not be mixed up with a
  relayed download),
* the numbers can be reset (the benchmarks need a clean measurement).
"""
from __future__ import annotations

import pytest

from .conftest import make_client, register

pytestmark = pytest.mark.asyncio


async def test_traffic_counts_the_bytes_of_a_request(client):
    """The meter sees the body that the client sent and the server sent."""
    await register(client)
    resp = await client.get("/api/files")
    assert resp.status_code == 200, resp.text

    meter = client._transport.app.state.traffic
    snapshot = meter.snapshot()
    assert snapshot["requests"] >= 1
    assert snapshot["sent_bytes"] >= len(resp.content)
    assert "/api/files" in snapshot["routes"]
    assert snapshot["routes"]["/api/files"]["requests"] >= 1
    assert snapshot["routes"]["/api/files"]["sent_bytes"] >= len(resp.content)


async def test_traffic_separates_the_routes(app_factory):
    """A direct plan and a relayed download are counted separately.

    This is the measurement the whole "the operator pays for the metadata,
    not for the gigabytes" argument rests on.
    """
    app = app_factory()
    async with make_client(app) as c:
        await register(c)
        user = (await c.get("/api/auth/me")).json()

        # a file that lives in the private channel of the user
        from app.models import File, FilePart, User

        async with app.state.sessionmaker() as db:
            row = await db.get(User, user["id"])
            row.telegram_chat_id = 777
            file_row = File(
                owner_id=user["id"],
                name="plan.bin",
                mime="application/octet-stream",
                size=1024,
                status="ready",
                sha256="b" * 64,
                parts=1,
            )
            db.add(file_row)
            await db.flush()
            db.add(FilePart(file_id=file_row.id, idx=0, ref=42, size=1024, chat_id=777))
            await db.commit()

        plan = await c.get(f"/api/uploads/direct/download/{file_row.id}")
        assert plan.status_code == 200, plan.text

        snapshot = app.state.traffic.snapshot()
        routes = snapshot["routes"]
        assert "/api/uploads/direct/download/{file_id}" in routes
        direct_bytes = routes["/api/uploads/direct/download/{file_id}"]["sent_bytes"]
        # the plan is a few hundred bytes, never the size of the file
        assert 0 < direct_bytes < 1024, direct_bytes
        assert direct_bytes == len(plan.content)


async def test_traffic_counts_a_streamed_download(app_factory):
    """A relayed download moves the whole file through the server."""
    app = app_factory()
    async with make_client(app) as c:
        await register(c)
        payload = b"x" * (256 * 1024)

        created = await c.post(
            f"/api/files/upload?name=payload.bin&size={len(payload)}",
            content=payload,
        )
        assert created.status_code == 201, created.text
        file_id = created.json()["id"]

        before = app.state.traffic.snapshot()["sent_bytes"]
        resp = await c.get(f"/api/files/{file_id}/download")
        assert resp.status_code == 200, resp.text
        assert len(resp.content) == len(payload)
        after = app.state.traffic.snapshot()["sent_bytes"]

        # the server really sent the file, not only the headers
        assert after - before >= len(payload)


async def test_traffic_reset_clears_the_counters(app_factory):
    """The benchmarks need a clean measurement window."""
    app = app_factory()
    async with make_client(app) as c:
        await register(c)
        await c.get("/api/files")
        assert app.state.traffic.snapshot()["requests"] >= 1

        app.state.traffic.reset()
        snapshot = app.state.traffic.snapshot()
        assert snapshot["requests"] == 0
        assert snapshot["sent_bytes"] == 0
        assert snapshot["received_bytes"] == 0
        assert snapshot["routes"] == {}


async def test_admin_can_read_and_reset_the_traffic(app_factory):
    """Only an admin sees the numbers - they are the operating cost."""
    app = app_factory(ADMIN_EMAILS="boss@example.com")
    async with make_client(app) as c:
        await register(c, email="boss@example.com")
        await c.get("/api/files")

        resp = await c.get("/api/admin/traffic")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["requests"] >= 1
        assert "/api/files" in body["routes"]

        reset = await c.post("/api/admin/traffic/reset")
        assert reset.status_code == 200, reset.text
        assert reset.json() == {"ok": True}


async def test_traffic_is_not_public(app_factory):
    """A normal user must not be able to read the traffic of the operator.

    Note: the *first* account of an instance becomes an administrator (that
    is how a fresh installation is bootstrapped), so the check uses the
    second account.
    """
    async with make_client(app_factory()) as c:
        await register(c, email="boss@example.com")
        await register(c, email="nobody@example.com")
        resp = await c.get("/api/admin/traffic")
        assert resp.status_code == 403, resp.text

        resp = await c.post("/api/admin/traffic/reset")
        assert resp.status_code == 403, resp.text

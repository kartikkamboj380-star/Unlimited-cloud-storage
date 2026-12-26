"""Tests for the direct download plan (device <- Telegram).

The endpoint hands out catalogue data only: which document lives in which
message of the private channel of the caller. The bytes never pass through
the server, so the endpoint must never leak anything about files that live in
another channel or belong to another account.
"""
from __future__ import annotations

import pytest

from .conftest import make_client, register

pytestmark = pytest.mark.asyncio

CHAT_ID = 424242


async def _store_file(app, owner_id: str, *, chat_id: int = CHAT_ID, parts: int = 2):
    """Create a ready file with stored parts (direct DB access)."""
    from app.models import File, FilePart, User

    async with app.state.sessionmaker() as db:
        user = await db.get(User, owner_id)
        user.telegram_chat_id = chat_id
        file_row = File(
            owner_id=owner_id,
            name="direct.bin",
            mime="application/octet-stream",
            size=1024 * parts,
            status="ready",
            sha256="a" * 64,
            parts=parts,
        )
        db.add(file_row)
        await db.flush()
        for index in range(parts):
            db.add(
                FilePart(
                    file_id=file_row.id,
                    idx=index,
                    ref=1000 + index,
                    size=1024,
                    chat_id=chat_id,
                )
            )
        await db.commit()
        return file_row.id


async def test_direct_download_plan_requires_authentication(app_factory):
    async with make_client(app_factory()) as c:
        resp = await c.get("/api/uploads/direct/download/abcdef")
        assert resp.status_code in (401, 422), resp.text


async def test_direct_download_plan_describes_the_own_channel(auth_env):
    """The caller gets the catalogue entries of their own private channel."""
    c, app = auth_env
    user = (await c.get("/api/auth/me")).json()
    file_id = await _store_file(app, user["id"])

    resp = await c.get(f"/api/uploads/direct/download/{file_id}")
    assert resp.status_code == 200, resp.text
    plan = resp.json()
    assert plan["chat_id"] == CHAT_ID
    assert plan["size"] == 2048
    assert [part["message_id"] for part in plan["parts"]] == [1000, 1001]
    assert [part["index"] for part in plan["parts"]] == [0, 1]
    # the answer is metadata only - it must not carry the session or the hash
    assert "session" not in plan and "api_hash" not in plan


async def test_direct_download_plan_refuses_a_foreign_channel(auth_env):
    """A file that lives in the shared channel cannot be read by the account."""
    c, app = auth_env
    user = (await c.get("/api/auth/me")).json()
    file_id = await _store_file(app, user["id"], chat_id=0)

    resp = await c.get(f"/api/uploads/direct/download/{file_id}")
    assert resp.status_code == 409, resp.text
    assert "private channel" in resp.json()["detail"]


async def test_direct_download_plan_refuses_without_a_channel(auth_env):
    """Without a connected Telegram account there is nothing to download from."""
    c, _app = auth_env
    user = (await c.get("/api/auth/me")).json()
    resp = await c.get(f"/api/uploads/direct/download/{user['id']}")
    assert resp.status_code in (404, 409), resp.text


async def test_direct_download_plan_hides_files_of_other_users(app_factory):
    """The plan of a foreign file is not even acknowledged."""
    async with make_client(app_factory()) as c:
        await register(c, email="owner@example.com")
        owner = (await c.get("/api/auth/me")).json()
        app = c._transport.app  # the ASGI app behind the test client
        file_id = await _store_file(app, owner["id"])

        await register(c, email="other@example.com")
        resp = await c.get(f"/api/uploads/direct/download/{file_id}")
        assert resp.status_code == 404, resp.text

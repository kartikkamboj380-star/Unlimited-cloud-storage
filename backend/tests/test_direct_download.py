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


async def _store_file(
    app,
    owner_id: str,
    *,
    chat_id: int = CHAT_ID,
    parts: int = 2,
    status: str = "ready",
    part_size: int = 1024,
    file_size: int | None = None,
):
    """Create a ready file with stored parts (direct DB access)."""
    from app.models import File, FilePart, User

    async with app.state.sessionmaker() as db:
        user = await db.get(User, owner_id)
        user.telegram_chat_id = chat_id
        file_row = File(
            owner_id=owner_id,
            name="direct.bin",
            mime="application/octet-stream",
            size=file_size if file_size is not None else part_size * parts,
            status=status,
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
                    size=part_size,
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


async def test_direct_download_plan_refuses_a_file_that_is_not_ready(auth_env):
    """A file that is still being uploaded cannot be pulled out of Telegram."""
    c, app = auth_env
    user = (await c.get("/api/auth/me")).json()
    file_id = await _store_file(app, user["id"], status="uploading")

    resp = await c.get(f"/api/uploads/direct/download/{file_id}")
    assert resp.status_code == 409, resp.text
    assert "not ready" in resp.json()["detail"]


async def test_direct_download_plan_refuses_a_trashed_file(auth_env):
    """A file in the trash is not handed out either."""
    c, app = auth_env
    user = (await c.get("/api/auth/me")).json()
    file_id = await _store_file(app, user["id"], status="trashed")

    resp = await c.get(f"/api/uploads/direct/download/{file_id}")
    assert resp.status_code == 409, resp.text
    assert "not ready" in resp.json()["detail"]


async def test_direct_download_plan_refuses_an_inconsistent_catalogue(auth_env):
    """The parts must add up to the announced size of the file.

    A catalogue whose parts do not add up would make the device write a
    file that is *not* the file that was uploaded - the plan has to be
    refused instead of being served.
    """
    c, app = auth_env
    user = (await c.get("/api/auth/me")).json()
    # two parts of 1 KiB, but the file announces 4 KiB
    file_id = await _store_file(app, user["id"], parts=2, part_size=1024, file_size=4096)

    resp = await c.get(f"/api/uploads/direct/download/{file_id}")
    assert resp.status_code == 409, resp.text
    assert "inconsistent" in resp.json()["detail"]


async def test_direct_download_plan_refuses_a_file_without_parts(auth_env):
    """A file without documents in the channel cannot be downloaded."""
    c, app = auth_env
    user = (await c.get("/api/auth/me")).json()
    file_id = await _store_file(app, user["id"], parts=0)

    resp = await c.get(f"/api/uploads/direct/download/{file_id}")
    assert resp.status_code == 409, resp.text
    assert "no stored parts" in resp.json()["detail"]


async def test_direct_download_plan_is_metadata_only(auth_env):
    """The plan must stay small - it is the whole point of the direct path."""
    c, app = auth_env
    user = (await c.get("/api/auth/me")).json()
    file_id = await _store_file(app, user["id"], parts=2)

    resp = await c.get(f"/api/uploads/direct/download/{file_id}")
    assert resp.status_code == 200, resp.text
    # a plan for a 2 KiB file is a few hundred bytes, never the file itself
    assert len(resp.content) < 1024, len(resp.content)
    plan = resp.json()
    assert plan["parts"][0]["message_id"] == 1000
    assert plan["parts"][1]["message_id"] == 1001
    assert plan["sha256"] == "a" * 64

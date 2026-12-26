"""The complete "direct" flow against the mock backend.

The flow is the one the browser performs:

    prepare -> the device posts the documents into the private channel ->
    commit -> the catalogue knows the file -> the download plan tells the
    device where the documents are -> the device pulls the bytes itself.

The point of the test is that the *server* never sees a file byte: the
upload goes straight into the channel and the download plan is metadata only.
"""
from __future__ import annotations

import base64

import pytest

from .conftest import make_client, register

pytestmark = pytest.mark.asyncio


async def test_direct_flow_never_moves_file_bytes_through_the_server(app_factory):
    async with make_client(app_factory()) as c:
        await register(c)

        # 0) the account gets its own private channel
        channel = await c.get("/api/uploads/direct/channel")
        assert channel.status_code == 200, channel.text
        assert channel.json()["chat_id"] > 0

        # 1) the server describes how the file is split - metadata only
        payload = b"skyvault direct payload" * 512
        prep = await c.post(
            "/api/uploads/direct/prepare",
            json={"name": "direct.bin", "size": len(payload), "mime": "application/octet-stream"},
        )
        assert prep.status_code == 200, prep.text
        plan = prep.json()
        assert plan["total_parts"] == 1
        assert plan["chat_id"] > 0

        # 2) the device posts the document into the private channel
        #    (the mock backend stands in for telegram)
        upload = await c.post(
            "/api/uploads/direct/mock-upload",
            json={
                "file_id": plan["file_id"],
                "index": 0,
                "message_id": 4242,
                "data": base64.b64encode(payload).decode(),
            },
        )
        assert upload.status_code == 200, upload.text
        assert upload.json()["size"] == len(payload)

        # 3) the server registers the document in the catalogue
        commit = await c.post(
            "/api/uploads/direct/commit",
            json={
                "file_id": plan["file_id"],
                "parts": [{"index": 0, "message_id": 4242, "size": len(payload)}],
                "sha256": None,
            },
        )
        assert commit.status_code == 200, commit.text
        assert commit.json()["file"]["status"] == "ready"

        # 4) the download plan is metadata only - the bytes stay in the channel
        download = await c.get(f"/api/uploads/direct/download/{plan['file_id']}")
        assert download.status_code == 200, download.text
        body = download.json()
        assert body["chat_id"] == plan["chat_id"]
        assert body["parts"] == [{"index": 0, "message_id": 4242, "size": len(payload)}]
        # the answer is a few hundred bytes - not the file
        assert len(download.content) < 1024
        assert payload not in download.content


async def test_direct_plan_is_refused_for_a_relayed_file(auth_env):
    """A file that was uploaded through the server is not in the channel."""
    c, _app = auth_env
    payload = b"x" * 4096
    upload = await c.post(
        f"/api/files/upload?name=relayed.bin&size={len(payload)}&mime=application/octet-stream",
        content=payload,
    )
    assert upload.status_code == 201, upload.text
    file_id = upload.json()["id"]
    resp = await c.get(f"/api/uploads/direct/download/{file_id}")
    assert resp.status_code == 409, resp.text


async def test_direct_commit_rejects_a_document_of_another_channel(auth_env):
    """A document that is not in the channel of the account is refused."""
    c, _app = auth_env
    assert (await c.get("/api/uploads/direct/channel")).status_code == 200
    prep = await c.post(
        "/api/uploads/direct/prepare",
        json={"name": "direct.bin", "size": 16},
    )
    plan = prep.json()
    resp = await c.post(
        "/api/uploads/direct/commit",
        json={
            "file_id": plan["file_id"],
            "parts": [{"index": 0, "message_id": 999, "size": 16}],
        },
    )
    assert resp.status_code == 400, resp.text
    assert "not found in the private channel" in resp.json()["detail"]


async def test_mock_upload_is_disabled_without_the_mock_backend(app_factory):
    """The helper must never exist in a real deployment."""
    async with make_client(app_factory(TELEGRAM_MOCK=None)) as c:
        await register(c)
        resp = await c.post(
            "/api/uploads/direct/mock-upload",
            json={"file_id": "abcdefgh", "index": 0, "message_id": 1, "data": ""},
        )
        assert resp.status_code in (404, 500), resp.text


async def test_direct_login_is_rate_limited(app_factory):
    """The Telegram login broker must not be usable to spam phone numbers.

    The broker sends a login code to a number that the caller names - it
    talks to Telegram with the credentials of the operator. Without a limit
    the endpoint could be used to harass strangers or to burn the quota of
    the account, so the attempts of a user are limited.
    """
    async with make_client(app_factory(RATE_DIRECT_LOGIN_PER_MIN="2")) as c:
        await register(c)
        # the mock backend has no Telegram credentials, so the broker refuses
        # the login - but the limit is checked *before* that
        for _ in range(2):
            r = await c.post("/api/uploads/direct/auth/code", json={"phone": "+4915112345678"})
            assert r.status_code in (400, 429), r.text
        r = await c.post("/api/uploads/direct/auth/code", json={"phone": "+4915112345678"})
        assert r.status_code == 429, r.text


async def test_direct_login_needs_an_account(app_factory):
    """The broker is only available for a signed in user."""
    async with make_client(app_factory()) as c:
        r = await c.post("/api/uploads/direct/auth/code", json={"phone": "+4915112345678"})
        assert r.status_code in (401, 422), r.text

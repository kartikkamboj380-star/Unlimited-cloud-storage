"""Tests for the resumable upload API.

The upload must survive an interrupted transfer, keep every byte intact and
stay completely isolated between accounts.
"""
from __future__ import annotations

import hashlib

import pytest

from .conftest import make_client, register

pytestmark = pytest.mark.asyncio


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


async def _init(c, name="big.bin", size=0, sha=None, folder=None):
    payload = {"name": name, "size": size}
    if sha:
        payload["sha256"] = sha
    if folder:
        payload["folder_id"] = folder
    r = await c.post("/api/uploads", json=payload)
    assert r.status_code == 201, r.text
    return r.json()


async def _put(c, upload_id: str, index: int, data: bytes, sha: str | None = None):
    headers = {}
    if sha:
        headers["X-Content-SHA256"] = sha
    return await c.put(f"/api/uploads/{upload_id}/segments/{index}", content=data, headers=headers)


async def test_chunk_checksum_covers_every_segment_of_the_chunk(app_factory):
    """A chunk is assembled from several segments.

    The storage backend needs the checksum of the *whole* chunk (Telegram
    verifies it for every chunk below 10 MiB), so it has to be accumulated
    over all segments that belong to the chunk.
    """
    app = app_factory(PART_SIZE_MB="4", SEGMENT_SIZE_MB="1")
    digests: list[bytes | None] = []
    storage = app.state.storage
    original_finish = type(storage).open_chunk

    async def open_chunk(meta, chunk_size, chunk_index, state=None):
        writer = await original_finish(storage, meta, chunk_size, chunk_index, state)
        real_finish = writer.finish

        async def finish(digest=None):
            digests.append(digest)
            return await real_finish(digest)

        writer.finish = finish  # type: ignore[method-assign]
        return writer

    storage.open_chunk = open_chunk  # type: ignore[method-assign]

    async with make_client(app) as c:
        await register(c)
        payload = b"C" * (5 * 1024 * 1024 + 11)
        init = await _init(c, size=len(payload), sha=_sha(payload))
        assert init["total_chunks"] == 2
        segment = init["segment_size"]
        for index in range(init["total_segments"]):
            piece = payload[index * segment : (index + 1) * segment]
            r = await _put(c, init["upload_id"], index, piece, sha=_sha(piece))
            assert r.status_code == 200, r.text
        r = await c.post(f"/api/uploads/{init['upload_id']}/complete", json={"sha256": _sha(payload)})
        assert r.status_code == 200, r.text

    assert len(digests) == 2, "every chunk must be finished exactly once"
    chunk_size = 4 * 1024 * 1024
    assert digests[0] == hashlib.md5(payload[:chunk_size]).digest()
    assert digests[1] == hashlib.md5(payload[chunk_size:]).digest()


async def test_resumable_upload_roundtrip(app_factory):
    async with make_client(app_factory(Segment_SIZE_MB="1")) as c:
        await register(c)
        payload = b"B" * (3 * 1024 * 1024 + 7)
        init = await _init(c, size=len(payload), sha=_sha(payload))
        assert init["total_segments"] == 4
        assert init["received"] == []
        offset = 0
        segment = init["segment_size"]
        for index in range(init["total_segments"]):
            piece = payload[offset : offset + segment]
            r = await _put(c, init["upload_id"], index, piece, sha=_sha(piece))
            assert r.status_code == 200, r.text
            assert r.json()["status"] == "ok"
            offset += len(piece)
        r = await c.post(f"/api/uploads/{init['upload_id']}/complete", json={"sha256": _sha(payload)})
        assert r.status_code == 200, r.text
        body = r.json()["file"]
        assert body["status"] == "ready"
        assert body["size"] == len(payload)
        assert body["parts"] == init["total_chunks"]

        # the user sees exactly ONE file with the original content
        listing = await c.get("/api/files")
        assert listing.json()["total"] == 1
        r = await c.get(f"/api/files/{body['id']}/download")
        assert r.status_code == 200
        assert r.content == payload
        assert hashlib.sha256(r.content).hexdigest() == _sha(payload)


async def test_upload_can_resume_after_an_interruption(app_factory):
    async with make_client(app_factory(Segment_SIZE_MB="1")) as c:
        await register(c)
        payload = b"C" * (2 * 1024 * 1024 + 11)
        init = await _init(c, size=len(payload))
        segment = init["segment_size"]

        # only the first segment arrives - then the connection dies
        r = await _put(c, init["upload_id"], 0, payload[:segment])
        assert r.status_code == 200

        state = await c.get(f"/api/uploads/{init['upload_id']}")
        assert state.status_code == 200
        body = state.json()
        assert body["received"] == [0]
        assert body["missing"] == list(range(1, init["total_segments"]))

        # the client continues with the missing segments only
        offset = segment
        for index in body["missing"]:
            piece = payload[offset : offset + segment]
            r = await _put(c, init["upload_id"], index, piece)
            assert r.status_code == 200, r.text
            offset += len(piece)

        r = await c.post(f"/api/uploads/{init['upload_id']}/complete", json={})
        assert r.status_code == 200, r.text
        file_id = r.json()["file"]["id"]
        r = await c.get(f"/api/files/{file_id}/download")
        assert r.content == payload


async def test_repeated_segment_is_idempotent(app_factory):
    async with make_client(app_factory(Segment_SIZE_MB="1")) as c:
        await register(c)
        payload = b"D" * 1024
        init = await _init(c, size=len(payload))
        first = await _put(c, init["upload_id"], 0, payload)
        assert first.status_code == 200
        again = await _put(c, init["upload_id"], 0, payload)
        assert again.status_code == 200
        assert again.json()["status"] == "already"
        r = await c.post(f"/api/uploads/{init['upload_id']}/complete", json={})
        assert r.status_code == 200
        r = await c.get(f"/api/files/{r.json()['file']['id']}/download")
        assert r.content == payload


async def test_segment_checksum_mismatch_is_rejected(app_factory):
    async with make_client(app_factory(Segment_SIZE_MB="1")) as c:
        await register(c)
        payload = b"E" * 2048
        init = await _init(c, size=len(payload))
        r = await _put(c, init["upload_id"], 0, payload, sha="0" * 64)
        assert r.status_code == 400
        # the segment must not be marked as received
        state = await c.get(f"/api/uploads/{init['upload_id']}")
        assert state.json()["received"] == []


async def test_segments_must_arrive_in_order(app_factory):
    async with make_client(app_factory(Segment_SIZE_MB="1")) as c:
        await register(c)
        payload = b"F" * (2 * 1024 * 1024)
        init = await _init(c, size=len(payload))
        segment = init["segment_size"]
        r = await _put(c, init["upload_id"], 1, payload[segment:])
        assert r.status_code == 409
        assert "in order" in r.json()["detail"]


async def test_wrong_segment_length_is_rejected(app_factory):
    async with make_client(app_factory(Segment_SIZE_MB="1")) as c:
        await register(c)
        init = await _init(c, size=2 * 1024 * 1024)
        r = await c.put(
            f"/api/uploads/{init['upload_id']}/segments/0",
            content=b"short",
            headers={"Content-Length": "5"},
        )
        assert r.status_code in (400, 422)


async def test_upload_sessions_are_private(app_factory):
    async with make_client(app_factory(Segment_SIZE_MB="1")) as c:
        await register(c, email="a@example.com")
        init = await _init(c, size=1024)

        # a second account must not see or touch the session
        r = await c.post("/api/auth/register", json={"email": "b@example.com", "password": "strongpass1"})
        assert r.status_code == 201
        c.headers["Authorization"] = f"Bearer {r.json()['token']}"

        assert (await c.get(f"/api/uploads/{init['upload_id']}")).status_code == 404
        assert (await c.put(f"/api/uploads/{init['upload_id']}/segments/0", content=b"x" * 1024)).status_code == 404
        assert (await c.post(f"/api/uploads/{init['upload_id']}/complete", json={})).status_code == 404
        assert (await c.delete(f"/api/uploads/{init['upload_id']}")).status_code == 404
        assert (await c.get("/api/uploads")).json() == []


async def test_abort_removes_the_file(app_factory):
    async with make_client(app_factory(Segment_SIZE_MB="1")) as c:
        await register(c)
        payload = b"G" * 1024
        init = await _init(c, size=len(payload))
        await _put(c, init["upload_id"], 0, payload)
        r = await c.delete(f"/api/uploads/{init['upload_id']}")
        assert r.status_code == 204
        listing = await c.get("/api/files")
        assert listing.json()["total"] == 0
        assert (await c.get("/api/auth/me/usage")).json()["file_count"] == 0


async def test_incomplete_upload_cannot_be_completed(app_factory):
    async with make_client(app_factory(Segment_SIZE_MB="1")) as c:
        await register(c)
        payload = b"H" * (2 * 1024 * 1024)
        init = await _init(c, size=len(payload))
        await _put(c, init["upload_id"], 0, payload[: init["segment_size"]])
        r = await c.post(f"/api/uploads/{init['upload_id']}/complete", json={})
        assert r.status_code == 409
        assert r.json()["missing_segments"]


async def test_upload_respects_the_size_limit(app_factory):
    async with make_client(app_factory(MAX_FILE_SIZE_GB="0.000001")) as c:
        await register(c)
        r = await c.post("/api/uploads", json={"name": "x.bin", "size": 10 * 1024 * 1024})
        assert r.status_code == 413


async def test_server_computes_the_file_checksum(app_factory):
    """The server hashes the bytes it received - the client cannot lie about it."""
    async with make_client(app_factory(Segment_SIZE_MB="1")) as c:
        await register(c)
        payload = b"I" * (1024 * 1024 + 3)
        init = await _init(c, size=len(payload))
        segment = init["segment_size"]
        offset = 0
        for index in range(init["total_segments"]):
            piece = payload[offset : offset + segment]
            r = await _put(c, init["upload_id"], index, piece)
            assert r.status_code == 200
            offset += len(piece)
        r = await c.post(f"/api/uploads/{init['upload_id']}/complete", json={})
        assert r.status_code == 200
        assert r.json()["file"]["sha256"] == _sha(payload)


async def test_wrong_announced_checksum_is_rejected(app_factory):
    async with make_client(app_factory(Segment_SIZE_MB="1")) as c:
        await register(c)
        payload = b"J" * 4096
        init = await _init(c, size=len(payload), sha="a" * 64)
        r = await _put(c, init["upload_id"], 0, payload)
        assert r.status_code == 200
        r = await c.post(f"/api/uploads/{init['upload_id']}/complete", json={})
        assert r.status_code == 400
        assert "checksum" in r.json()["detail"].lower()


async def test_direct_upload_endpoints_require_authentication(app_factory):
    """The direct (device -> Telegram) API is protected like every other route."""
    async with make_client(app_factory()) as c:
        for method, path, body in (
            ("POST", "/api/uploads/direct/auth/code", {"phone": "+4915112345678"}),
            ("POST", "/api/uploads/direct/auth/signin", {"phone": "+49", "code": "1",
                                                        "phone_code_hash": "abcd"}),
            ("GET", "/api/uploads/direct/channel", None),
            ("POST", "/api/uploads/direct/prepare", {"name": "a.bin", "size": 10}),
            ("POST", "/api/uploads/direct/commit", {"file_id": "x" * 16, "parts": []}),
        ):
            resp = await c.request(method, path, json=body)
            assert resp.status_code in (401, 422), f"{path} -> {resp.status_code}"


async def test_direct_upload_reports_a_missing_telegram_account(app_factory):
    """Without a connected Telegram account the direct upload is refused."""
    async with make_client(app_factory()) as c:
        await register(c)
        resp = await c.post("/api/uploads/direct/prepare", json={"name": "a.bin", "size": 10})
        assert resp.status_code in (409, 501, 503), resp.text

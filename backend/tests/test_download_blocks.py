"""Regression tests for the Telegram download path.

* ``upload.getFile`` answers with a ``types.upload.File`` object - the raw
  bytes have to be extracted from it,
* the request offset/limit must be multiples of 4096 bytes (Telegram rejects
  anything else),
* the planned blocks must reproduce the requested byte range exactly.
"""
from __future__ import annotations

import hashlib
import os
from types import SimpleNamespace

import pytest
from telethon import functions, types
from telethon.errors import FileMigrateError, FileReferenceExpiredError

from app.config import Settings
from app.models import FilePart
from app.services.file_service import CHUNK_ALIGN, plan_blocks
from app.services.storage_base import StorageError
from app.services.storage_telegram import TelegramStorage, _TgPartHandle

pytestmark = pytest.mark.asyncio


def _part(idx: int, size: int, ref: int = 100) -> FilePart:
    return FilePart(id=idx + 1, file_id="f" * 32, idx=idx, ref=ref, size=size)


def _storage(tmp_path, **overrides) -> TelegramStorage:
    values = {
        "data_dir": str(tmp_path),
        "jwt_secret": "x" * 40,
        "telegram_api_id": 1,
        "telegram_api_hash": "h",
        "telegram_session": "s",
        "telegram_channel_id": 6019000945,
    }
    values.update(overrides)
    return TelegramStorage(Settings(**values))


class FakePool:
    """Pool that answers getFile requests with a real upload.File object."""

    def __init__(self, payload: bytes, dc_id: int = 2) -> None:
        self.payload = payload
        self.dc_id = dc_id
        self.requests: list[object] = []

    async def send(self, request):
        self.requests.append(request)
        offset = request.offset
        limit = request.limit
        data = self.payload[offset : offset + limit]
        return types.upload.File(type=types.storage.FilePartial(), mtime=0, bytes=data)


# --------------------------------------------------------------------- plans


async def test_block_plan_requests_are_4096_aligned():
    parts = [_part(0, 100_000), _part(1, 70_000)]
    plans = plan_blocks(parts, 0, 169_999, 64 * 1024)
    assert plans
    for plan in plans:
        assert plan.fetch_off % CHUNK_ALIGN == 0, plan
        assert plan.fetch_len % CHUNK_ALIGN == 0, plan


async def test_block_plan_reproduces_the_requested_range():
    data = os.urandom(170_000)
    parts = [_part(0, 100_000), _part(1, 70_000)]
    for start, end in ((0, 169_999), (1, 50_000), (99_999, 100_001), (150_000, 169_999)):
        plans = plan_blocks(parts, start, end, 64 * 1024)
        offsets = {0: 0, 1: 100_000}
        out = bytearray()
        for plan in plans:
            base = offsets[plan.part.idx]
            block = data[base + plan.fetch_off : base + plan.fetch_off + plan.fetch_len]
            out.extend(block[plan.trim : plan.trim + plan.take])
        assert bytes(out) == data[start : end + 1], (start, end)


async def test_block_plan_handles_unaligned_ranges():
    data = os.urandom(50_000)
    parts = [_part(0, 50_000)]
    plans = plan_blocks(parts, 1234, 40_000, 64 * 1024)
    out = bytearray()
    for plan in plans:
        block = data[plan.fetch_off : plan.fetch_off + plan.fetch_len]
        out.extend(block[plan.trim : plan.trim + plan.take])
    assert bytes(out) == data[1234:40_001]
    for plan in plans:
        assert plan.fetch_off % CHUNK_ALIGN == 0
        assert plan.fetch_len % CHUNK_ALIGN == 0


# ------------------------------------------------------------------ read_block


async def test_read_block_unwraps_the_upload_file_response(tmp_path, monkeypatch):
    storage = _storage(tmp_path)
    storage._client = object()  # type: ignore[assignment]
    payload = os.urandom(8192)
    pool = FakePool(payload)

    async def fake_pool_for_dc(dc_id):
        return pool

    monkeypatch.setattr(storage, "_pool_for_dc", fake_pool_for_dc)

    handle = _TgPartHandle(ref=42, size=len(payload), loc="loc", dc_id=2)
    data = await storage.read_block(handle, 0, 4096)
    assert data == payload[:4096]
    request = pool.requests[0]
    assert isinstance(request, functions.upload.GetFileRequest)
    assert request.offset % CHUNK_ALIGN == 0
    assert request.limit % CHUNK_ALIGN == 0


async def test_read_block_retries_on_the_migrated_dc(tmp_path, monkeypatch):
    storage = _storage(tmp_path)
    storage._client = object()  # type: ignore[assignment]
    payload = os.urandom(4096)
    pools: dict[int, FakePool] = {}

    class MigratingPool(FakePool):
        async def send(self, request):
            if self.dc_id == 2:
                raise FileMigrateError(request=None, capture=4)
            return await super().send(request)

    pools[2] = MigratingPool(payload, dc_id=2)
    pools[4] = FakePool(payload, dc_id=4)

    async def fake_pool_for_dc(dc_id):
        return pools[dc_id]

    monkeypatch.setattr(storage, "_pool_for_dc", fake_pool_for_dc)

    handle = _TgPartHandle(ref=42, size=len(payload), loc="loc", dc_id=2)
    data = await storage.read_block(handle, 0, 4096)
    assert data == payload
    assert handle.dc_id == 4


async def test_read_block_refreshes_an_expired_file_reference(tmp_path, monkeypatch):
    storage = _storage(tmp_path)
    storage._client = object()  # type: ignore[assignment]
    payload = os.urandom(4096)
    state = {"calls": 0}

    class ExpiringPool(FakePool):
        async def send(self, request):
            state["calls"] += 1
            if state["calls"] == 1:
                raise FileReferenceExpiredError(request=None)
            return await super().send(request)

    pool = ExpiringPool(payload)

    async def fake_pool_for_dc(dc_id):
        return pool

    async def fake_open_part(ref):
        return _TgPartHandle(ref=ref, size=len(payload), loc="fresh-loc", dc_id=2)

    monkeypatch.setattr(storage, "_pool_for_dc", fake_pool_for_dc)
    monkeypatch.setattr(storage, "open_part", fake_open_part)

    handle = _TgPartHandle(ref=42, size=len(payload), loc="stale-loc", dc_id=2)
    data = await storage.read_block(handle, 0, 4096)
    assert data == payload
    assert handle.loc == "fresh-loc"


async def test_read_block_rejects_unexpected_responses(tmp_path, monkeypatch):
    storage = _storage(tmp_path)
    storage._client = object()  # type: ignore[assignment]

    class BadPool:
        async def send(self, request):
            return "not-a-file"

    async def fake_pool_for_dc(dc_id):
        return BadPool()

    monkeypatch.setattr(storage, "_pool_for_dc", fake_pool_for_dc)

    handle = _TgPartHandle(ref=42, size=4096, loc="loc", dc_id=2)
    with pytest.raises(StorageError):
        await storage.read_block(handle, 0, 4096)


async def test_downloaded_bytes_match_the_stored_checksum(tmp_path, monkeypatch):
    """End-to-end sanity check of the reconstruction maths."""
    storage = _storage(tmp_path)
    storage._client = object()  # type: ignore[assignment]
    payload = os.urandom(200_000)
    pool = FakePool(payload)

    async def fake_pool_for_dc(dc_id):
        return pool

    monkeypatch.setattr(storage, "_pool_for_dc", fake_pool_for_dc)

    handle = _TgPartHandle(ref=42, size=len(payload), loc="loc", dc_id=2)
    parts = [_part(0, len(payload))]
    out = bytearray()
    for plan in plan_blocks(parts, 0, len(payload) - 1, 64 * 1024):
        block = await storage.read_block(handle, plan.fetch_off, plan.fetch_len)
        out.extend(block[plan.trim : plan.trim + plan.take])
    assert hashlib.sha256(bytes(out)).hexdigest() == hashlib.sha256(payload).hexdigest()


# -------------------------------------------------------------------- open_part


class FakeMessageClient:
    """Client whose get_messages() behaves like Telethon's (a list for ids=[...])."""

    def __init__(self, messages):
        self.session = SimpleNamespace(dc_id=5)
        self._messages = messages
        self.calls: list[object] = []

    async def get_messages(self, entity, ids=None):
        self.calls.append(ids)
        return list(self._messages)


def _document(size: int = 1234, dc_id: int = 2):
    return SimpleNamespace(
        id=999, access_hash=111, file_reference=b"ref", dc_id=dc_id, size=size
    )


async def test_open_part_unwraps_the_message_list(tmp_path):
    """Telethon returns a list when ids is a list - the message is inside it."""
    storage = _storage(tmp_path)
    message = SimpleNamespace(document=_document(), media="document")
    storage._client = FakeMessageClient([message])  # type: ignore[assignment]
    storage._entity = "channel"

    handle = await storage.open_part(204)
    assert handle.ref == 204
    assert handle.size == 1234
    assert handle.dc_id == 2
    assert handle.loc.id == 999


async def test_open_part_accepts_a_single_message(tmp_path):
    storage = _storage(tmp_path)
    message = SimpleNamespace(document=_document(), media="document")
    storage._client = FakeMessageClient([])  # type: ignore[assignment]
    storage._client.get_messages = lambda entity, ids=None: _single(message)  # type: ignore[assignment]
    storage._entity = "channel"

    handle = await storage.open_part(204)
    assert handle.size == 1234


async def test_open_part_reports_a_missing_message(tmp_path):
    storage = _storage(tmp_path)
    storage._client = FakeMessageClient([])  # type: ignore[assignment]
    storage._entity = "channel"

    with pytest.raises(StorageError):
        await storage.open_part(204)


async def test_open_part_reports_a_message_without_document(tmp_path):
    storage = _storage(tmp_path)
    storage._client = FakeMessageClient([SimpleNamespace(document=None, media=None)])  # type: ignore[assignment]
    storage._entity = "channel"

    with pytest.raises(StorageError):
        await storage.open_part(204)


async def _single(value):
    return value

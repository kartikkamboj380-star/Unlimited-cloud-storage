"""Regression tests for the streaming Telegram uploader.

Covered here:
* the MD5 checksum Telegram verifies for files <= 10 MiB must match the file
  byte order (parallel block uploads must not influence the checksum),
* the small-file request must be ``SaveFilePartRequest(file_id, part, bytes)``,
* files > 10 MiB must use the big-file request variant,
* ``FILE_MIGRATE_X`` must be handled by re-uploading to the requested DC,
* the streaming writer must never keep more than one block in memory.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
from types import SimpleNamespace

import pytest
from telethon import functions
from telethon.errors import FileMigrateError

from app.config import Settings
from app.services.storage_base import StorageError
from app.services.storage_telegram import PART_BLOCK, TelegramStorage

pytestmark = pytest.mark.asyncio


class RecordingPool:
    """Fake sender pool that records the parts it is asked to upload."""

    def __init__(self, dc_id: int = 2, slow_first: bool = False) -> None:
        self.dc_id = dc_id
        self.requests: list[object] = []
        self._slow_first = slow_first

    async def send(self, request):
        self.requests.append(request)
        if self._slow_first and len(self.requests) == 1:
            # let the other workers finish first -> out-of-order completion
            await asyncio.sleep(0.05)
        return True


class FakeClient:
    """Minimal TelegramClient stand-in for the migration tests."""

    def __init__(self, dc_id: int = 5, migrate_to: int | None = None) -> None:
        self.session = SimpleNamespace(dc_id=dc_id)
        self._sender = "original-sender"
        self.sent: list[dict] = []
        self.borrowed: list[int] = []
        self.returned: list[object] = []
        self._migrate_to = migrate_to
        self._attempts = 0

    async def _borrow_exported_sender(self, dc_id):
        self.borrowed.append(dc_id)
        return f"exported-sender-{dc_id}"

    async def _return_exported_sender(self, sender):
        self.returned.append(sender)

    async def send_file(self, entity, file, **kwargs):
        self._attempts += 1
        if self._migrate_to is not None and self._attempts == 1:
            raise FileMigrateError(request=None, capture=self._migrate_to)
        self.sent.append({"entity": entity, "file": file, **kwargs})
        return SimpleNamespace(id=4242)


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


async def _write_chunk(storage: TelegramStorage, pool: RecordingPool, data: bytes, size: int | None = None):
    """Stream ``data`` through the chunk writer and return the input file."""
    writer = await storage.open_chunk({"i": 0}, size or len(data), 0)
    async def fake_pool(dc_id):
        return pool

    storage._pool_for_dc = fake_pool  # type: ignore[assignment]
    for offset in range(0, len(data), 64 * 1024):
        await writer.write(data[offset : offset + 64 * 1024])
    await writer.sync()
    return writer


async def test_md5_matches_file_byte_order(tmp_path, monkeypatch):
    """The checksum must match the file even when blocks finish out of order."""
    storage = _storage(tmp_path)
    data = os.urandom(3 * 1024 * 1024 + 12_345)
    pool = RecordingPool(slow_first=True)
    writer = await _write_chunk(storage, pool, data)

    expected = hashlib.md5(data).hexdigest()
    assert writer._md5.hexdigest() == expected, "checksum was computed out of file order"
    assert writer._part_count == (len(data) + PART_BLOCK - 1) // PART_BLOCK


async def test_uploaded_parts_reassemble_into_the_original_file(tmp_path):
    storage = _storage(tmp_path)
    data = os.urandom(2 * PART_BLOCK + 999)
    pool = RecordingPool(slow_first=True)
    await _write_chunk(storage, pool, data)

    parts: dict[int, bytes] = {}
    for request in pool.requests:
        assert isinstance(request, functions.upload.SaveFilePartRequest)
        parts[request.file_part] = request.bytes
    assert sorted(parts) == list(range(len(parts)))
    assert b"".join(parts[index] for index in sorted(parts)) == data


async def test_small_files_use_the_three_argument_request(tmp_path):
    """SaveFilePartRequest takes (file_id, file_part, bytes) - no part count."""
    storage = _storage(tmp_path)
    data = os.urandom(1024)
    pool = RecordingPool()
    await _write_chunk(storage, pool, data)

    assert len(pool.requests) == 1
    request = pool.requests[0]
    assert isinstance(request, functions.upload.SaveFilePartRequest)
    assert request.bytes == data
    assert request.file_part == 0


async def test_large_files_use_the_big_request_variant(tmp_path):
    storage = _storage(tmp_path)
    data = os.urandom(11 * 1024 * 1024)
    pool = RecordingPool()
    writer = await _write_chunk(storage, pool, data)

    assert all(isinstance(r, functions.upload.SaveBigFilePartRequest) for r in pool.requests)
    expected_parts = (len(data) + PART_BLOCK - 1) // PART_BLOCK
    assert pool.requests[0].file_total_parts == expected_parts
    assert writer._part_count == expected_parts


async def test_stream_never_buffers_the_whole_chunk(tmp_path):
    """The writer hands the bytes to Telegram block by block (no full buffer)."""
    storage = _storage(tmp_path)
    data = os.urandom(4 * PART_BLOCK)
    pool = RecordingPool()
    writer = await storage.open_chunk({"i": 0}, len(data), 0)
    async def fake_pool(dc_id):
        return pool

    storage._pool_for_dc = fake_pool  # type: ignore[assignment]
    for offset in range(0, len(data), PART_BLOCK):
        await writer.write(data[offset : offset + PART_BLOCK])
    await writer.sync()
    # the writer keeps no copy of the payload - only the block counter
    assert writer._written == len(data)
    assert not hasattr(writer, "_buffer") or writer._buffer is None
    assert len(pool.requests) == 4


async def test_file_migrate_error_reuploads_on_the_requested_dc(tmp_path, monkeypatch):
    storage = _storage(tmp_path)
    client = FakeClient(dc_id=5, migrate_to=2)
    storage._client = client  # type: ignore[assignment]
    storage._entity = "channel"

    data = os.urandom(1024)
    path = tmp_path / "migrate.bin"
    path.write_bytes(data)

    used_dcs: list[int] = []

    async def fake_pool_for_dc(dc_id):
        used_dcs.append(dc_id)
        return RecordingPool(dc_id=dc_id)

    monkeypatch.setattr(storage, "_pool_for_dc", fake_pool_for_dc)

    msg_id = await storage.upload_part(str(path), {"i": 0}, len(data))

    assert msg_id == 4242
    assert used_dcs == [5, 2], "the chunk must be re-uploaded to the requested DC"
    assert client.borrowed == [2]
    assert client.returned == ["exported-sender-2"]
    # the message must have been sent through the exported sender of DC 2
    assert client._sender == "original-sender"
    assert len(client.sent) == 1


async def test_upload_part_uses_the_session_dc_normally(tmp_path, monkeypatch):
    storage = _storage(tmp_path)
    client = FakeClient(dc_id=5)
    storage._client = client  # type: ignore[assignment]
    storage._entity = "channel"

    data = os.urandom(512)
    path = tmp_path / "plain.bin"
    path.write_bytes(data)

    used_dcs: list[int] = []

    async def fake_pool_for_dc(dc_id):
        used_dcs.append(dc_id)
        return RecordingPool(dc_id=dc_id)

    monkeypatch.setattr(storage, "_pool_for_dc", fake_pool_for_dc)

    msg_id = await storage.upload_part(str(path), {"i": 0}, len(data))

    assert msg_id == 4242
    assert used_dcs == [5]
    assert client.borrowed == []
    assert len(client.sent) == 1
    assert client.sent[0]["caption"]


async def test_constant_migration_raises_storage_error(tmp_path, monkeypatch):
    storage = _storage(tmp_path)
    client = FakeClient(dc_id=5, migrate_to=2)
    client.send_file = lambda *a, **k: _always_migrate()  # type: ignore[assignment]
    storage._client = client  # type: ignore[assignment]
    storage._entity = "channel"

    data = os.urandom(64)
    path = tmp_path / "loop.bin"
    path.write_bytes(data)

    async def fake_pool_for_dc(dc_id):
        return RecordingPool(dc_id=dc_id)

    monkeypatch.setattr(storage, "_pool_for_dc", fake_pool_for_dc)

    with pytest.raises(StorageError):
        await storage.upload_part(str(path), {"i": 0}, len(data))


async def _always_migrate():
    raise FileMigrateError(request=None, capture=2)

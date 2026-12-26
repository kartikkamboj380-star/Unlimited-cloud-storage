"""Local-filesystem storage backend with the exact same interface as TelegramStorage.

Used for unit/integration tests, local dev and the sandbox preview. Parts are stored
as plain files plus a JSON sidecar (mirrors the Telegram caption metadata), so the
disaster-recovery rebuild works identically in mock mode.
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

from .storage_base import ByteFeeder, ChunkState, ChunkWriter, PartHandle, StorageBackend


class MockChunkWriter(ChunkWriter):
    """Streams a chunk into a spool file that becomes the stored part on finish."""

    def __init__(self, base_dir: Path, meta: dict, state: ChunkState | None = None) -> None:
        self._dir = base_dir
        self._spool_dir = base_dir / "spool"
        self._spool_dir.mkdir(parents=True, exist_ok=True)
        self._meta = meta
        self._token = state.token if state else uuid.uuid4().hex
        self._path = self._spool_dir / f"{self._token}.bin"
        self._written = state.size if state else 0
        self._handle = open(self._path, "ab" if self._path.exists() else "wb")
        if self._written:
            self._handle.truncate(self._written)

    @property
    def token(self) -> str:
        return self._token

    @property
    def blocks(self) -> int:
        return 0

    async def sync(self) -> None:
        return None

    async def write(self, data: bytes) -> None:
        if not data:
            return
        self._handle.write(data)
        self._written += len(data)

    async def finish(self, digest: bytes | None = None) -> int:
        self._handle.flush()
        os.fsync(self._handle.fileno())
        self._handle.close()
        ref = random.randint(10**9, 10**10)
        dest = self._dir / f"part-{ref}.bin"
        self._path.replace(dest)
        (self._dir / f"part-{ref}.json").write_text(json.dumps(self._meta))
        return ref

    async def abort(self) -> None:
        try:
            if not self._handle.closed:
                self._handle.close()
        except OSError:
            pass
        self._path.unlink(missing_ok=True)


class MockStorage(StorageBackend):
    mode = "mock"

    def __init__(self, base_dir: Path) -> None:
        self._dir = base_dir
        self._dir.mkdir(parents=True, exist_ok=True)
        self._lock = asyncio.Lock()
        # the mock hands out private channels like the telegram backend
        self._next_chat_id = 9_000_000_000

    def _part_path(self, ref: int) -> Path:
        return self._dir / f"part-{ref}.bin"

    def _meta_path(self, ref: int) -> Path:
        return self._dir / f"part-{ref}.json"

    async def start(self) -> None:  # nothing to do
        return None

    async def stop(self) -> None:
        return None

    async def health(self) -> dict:
        return {"mode": self.mode, "connected": True, "detail": "local mock storage (dev/demo)"}

    async def open_chunk(
        self,
        meta: dict,
        chunk_size: int,
        chunk_index: int,
        state: ChunkState | None = None,
    ) -> MockChunkWriter:
        return MockChunkWriter(self._dir, meta, state)

    async def upload_stream(
        self,
        chunks: AsyncIterator[bytes],
        meta: dict,
        total_size: int,
        chunk_size: int,
    ) -> list[int]:
        refs: list[int] = []
        offset = 0
        chunk_index = 0
        feeder = ByteFeeder(chunks.__aiter__())
        try:
            while offset < total_size:
                this_size = min(chunk_size, total_size - offset)
                writer = await self.open_chunk(dict(meta, i=chunk_index), this_size, chunk_index)
                remaining = this_size
                while remaining > 0:
                    try:
                        data = await feeder.next_block(remaining)
                    except StopAsyncIteration:
                        raise RuntimeError(
                            f"upload stream ended after {offset} of {total_size} bytes"
                        ) from None
                    if not data:
                        continue
                    await writer.write(data)
                    remaining -= len(data)
                refs.append(await writer.finish())
                offset += this_size
                chunk_index += 1
        finally:
            await feeder.close()
        return refs

    async def upload_part(self, path: str, meta: dict, size: int) -> int:
        ref = random.randint(10**9, 10**10)
        dest = self._part_path(ref)
        async with self._lock:
            with open(path, "rb") as src, open(dest, "wb") as dst:
                while True:
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    dst.write(chunk)
            self._meta_path(ref).write_text(json.dumps(meta))
        return ref

    async def open_part(self, ref: int, chat_id: int | None = None) -> PartHandle:
        p = self._part_path(ref)
        if not p.exists():
            raise FileNotFoundError(f"mock part {ref} missing")
        return PartHandle(ref=ref, size=p.stat().st_size)

    async def read_block(self, handle: PartHandle, offset: int, length: int) -> bytes:
        p = self._part_path(handle.ref)

        def _read() -> bytes:
            with open(p, "rb") as f:
                f.seek(offset)
                return f.read(length)

        return await asyncio.to_thread(_read)

    async def delete_parts(self, refs: list[int], chat_id: int | None = None) -> None:
        for ref in refs:
            self._part_path(ref).unlink(missing_ok=True)
            self._meta_path(ref).unlink(missing_ok=True)

    async def iter_captions(self, chat_id: int | None = None) -> AsyncIterator[tuple[int, int, dict]]:
        for meta_file in sorted(self._dir.glob("part-*.json")):
            try:
                meta = json.loads(meta_file.read_text())
                ref = int(meta_file.stem.split("-")[1])
                yield ref, self._part_path(ref).stat().st_size, meta
            except (OSError, ValueError, json.JSONDecodeError):
                continue

    # ------------------------------------------------------------------
    # Private channels (the "direct" mode).
    #
    # The mock backend behaves like the telegram one: every account gets its
    # own channel, the parts remember in which channel they live and the
    # server can look up the size of a document. That makes the whole direct
    # flow testable without a Telegram account.
    # ------------------------------------------------------------------

    async def create_user_channel(self, title: str) -> tuple[int, str]:
        async with self._lock:
            self._next_chat_id += 1
            chat_id = self._next_chat_id
        return chat_id, f"https://t.me/+mock{chat_id}"

    async def export_invite_link(self, chat_id: int) -> str:
        return f"https://t.me/+mock{chat_id}"

    async def describe_parts(self, chat_id: int, message_ids: list[int]) -> list[dict]:
        out: list[dict] = []
        for message_id in message_ids:
            meta_file = self._meta_path(message_id)
            part = self._part_path(message_id)
            if not meta_file.exists() or not part.exists():
                continue
            try:
                meta = json.loads(meta_file.read_text())
            except (OSError, ValueError, json.JSONDecodeError):
                continue
            # a document only exists in the channel it was posted into
            if int(meta.get("chat_id", 0)) != int(chat_id):
                continue
            out.append(
                {
                    "message_id": int(message_id),
                    "size": part.stat().st_size,
                    "caption": str(meta.get("caption", ""))[:1000],
                }
            )
        return out

    async def store_document(
        self, chat_id: int, message_id: int, data: bytes, caption: str = ""
    ) -> dict:
        """Pretend that a device posted a document into the private channel."""
        ref = int(message_id)
        async with self._lock:
            self._part_path(ref).write_bytes(data)
            self._meta_path(ref).write_text(
                json.dumps({"chat_id": int(chat_id), "caption": caption})
            )
        return {"message_id": ref, "size": len(data)}

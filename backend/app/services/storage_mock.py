"""Local-filesystem storage backend with the exact same interface as TelegramStorage.

Used for unit/integration tests, local dev and the sandbox preview. Parts are stored
as plain files plus a JSON sidecar (mirrors the Telegram caption metadata), so the
disaster-recovery rebuild works identically in mock mode.
"""
from __future__ import annotations

import asyncio
import json
import random
from collections.abc import AsyncIterator
from pathlib import Path

from .storage_base import PartHandle, StorageBackend


class MockStorage(StorageBackend):
    mode = "mock"

    def __init__(self, base_dir: Path) -> None:
        self._dir = base_dir
        self._dir.mkdir(parents=True, exist_ok=True)
        self._lock = asyncio.Lock()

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

    async def open_part(self, ref: int) -> PartHandle:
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

    async def delete_parts(self, refs: list[int]) -> None:
        for ref in refs:
            self._part_path(ref).unlink(missing_ok=True)
            self._meta_path(ref).unlink(missing_ok=True)

    async def iter_captions(self) -> AsyncIterator[tuple[int, int, dict]]:
        for meta_file in sorted(self._dir.glob("part-*.json")):
            try:
                meta = json.loads(meta_file.read_text())
                ref = int(meta_file.stem.split("-")[1])
                yield ref, self._part_path(ref).stat().st_size, meta
            except (OSError, ValueError, json.JSONDecodeError):
                continue

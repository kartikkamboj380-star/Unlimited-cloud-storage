"""File transfer service: parallel download streaming, block planning, trash purge."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import shutil
import tempfile
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import delete, func, select

from ..config import Settings
from ..db import AsyncSession
from ..models import File, FilePart, Share, User, utcnow
from .storage_base import StorageBackend, StorageError

log = logging.getLogger("skyvault.files")

CHUNK_ALIGN = 4096  # Telegram requires offset and limit to be multiples of 4096


@dataclass(frozen=True)
class _BlockPlan:
    part: FilePart
    fetch_off: int
    fetch_len: int
    trim: int  # bytes to drop from the front of the fetched block
    take: int  # max bytes this block contributes to the stream


def plan_blocks(parts: list[FilePart], start: int, end: int, block_size: int) -> list[_BlockPlan]:
    """Map a global [start, end] byte range onto per-part aligned fetch blocks.

    Telegram's ``upload.getFile`` only accepts an offset and a limit that are
    multiples of 4096 bytes, so every request is aligned; the requested length
    is rounded *up* to the next multiple of 4096 and Telegram clamps the
    answer to the end of the file.
    """
    plans: list[_BlockPlan] = []
    block = max(CHUNK_ALIGN, (block_size // CHUNK_ALIGN) * CHUNK_ALIGN)
    gpos = 0
    for part in sorted(parts, key=lambda p: p.idx):
        psize = part.size
        p_start, p_end = gpos, gpos + psize - 1
        gpos += psize
        if p_end < start or p_start > end:
            continue
        s = max(start, p_start)
        e = min(end, p_end)
        off = s - p_start
        remaining = e - s + 1
        fetch_off = (off // CHUNK_ALIGN) * CHUNK_ALIGN
        trim = off - fetch_off
        while remaining > 0:
            needed = trim + remaining
            # round the request up to the next 4096 byte boundary
            fetch_len = min(block, ((needed + CHUNK_ALIGN - 1) // CHUNK_ALIGN) * CHUNK_ALIGN)
            if fetch_len <= 0:
                break
            take = min(fetch_len - trim, remaining)
            plans.append(_BlockPlan(part, fetch_off, fetch_len, trim, take))
            remaining -= take
            fetch_off += fetch_len
            trim = 0
    return plans


class FileService:
    def __init__(self, storage: StorageBackend, settings: Settings) -> None:
        self.storage = storage
        self.settings = settings

    # ------------------------------------------------------------- downloads

    async def stream_download(
        self, file_row: File, parts: list[FilePart], start: int, end: int
    ) -> AsyncIterator[bytes]:
        """Stream [start, end] (inclusive) of a reconstructed file with parallel prefetch."""
        if not parts:
            return
        plans = plan_blocks(parts, start, end, self.settings.block_size)
        if not plans:
            return

        handles: dict[int, asyncio.Future] = {}
        handle_lock = asyncio.Lock()

        async def get_handle(part: FilePart):
            if part.idx in handles:
                return await handles[part.idx]
            async with handle_lock:
                if part.idx in handles:
                    return await handles[part.idx]
                fut = asyncio.ensure_future(self.storage.open_part(part.ref))
                handles[part.idx] = fut
                return await fut

        async def fetch(plan: _BlockPlan) -> bytes:
            handle = await get_handle(plan.part)
            data = await self.storage.read_block(handle, plan.fetch_off, plan.fetch_len)
            log.debug(
                "block part=%s off=%s len=%s got=%s take=%s trim=%s",
                plan.part.idx,
                plan.fetch_off,
                plan.fetch_len,
                len(data),
                plan.take,
                plan.trim,
            )
            if plan.trim:
                data = data[plan.trim :]
            return data[: plan.take]

        window = max(2, self.settings.download_prefetch)
        inflight: deque[asyncio.Future] = deque()
        pushed = 0
        try:
            while pushed < len(plans) and len(inflight) < window:
                inflight.append(asyncio.ensure_future(fetch(plans[pushed])))
                pushed += 1
            delivered = 0
            total = end - start + 1
            while inflight:
                data = await inflight.popleft()
                if pushed < len(plans):
                    inflight.append(asyncio.ensure_future(fetch(plans[pushed])))
                    pushed += 1
                if data:
                    delivered += len(data)
                    yield data
            if delivered != total:
                log.error(
                    "incomplete reconstruction for file %s: got %s of %s bytes "
                    "(%s blocks, parts=%s)",
                    file_row.id,
                    delivered,
                    total,
                    len(plans),
                    [(p.part.idx, p.fetch_off, p.fetch_len, p.take) for p in plans][:8],
                )
                raise StorageError(
                    f"incomplete reconstruction: got {delivered} of {total} bytes"
                )
        except Exception:
            log.exception(
                "download of file %s failed (range %s-%s, %s blocks)",
                file_row.id,
                start,
                end,
                len(plans),
            )
            raise
        finally:
            for fut in inflight:
                if not fut.done():
                    fut.cancel()
            for fut in handles.values():
                if not fut.done():
                    fut.cancel()

    async def hash_download(self, file_row: File, parts: list[FilePart]) -> str:
        """Stream the whole file computing sha256 (integrity verification)."""
        h = hashlib.sha256()
        async for chunk in self.stream_download(file_row, parts, 0, file_row.size - 1):
            h.update(chunk)
        return h.hexdigest()

    # ----------------------------------------------------------- temp/spool

    def new_tmp_dir(self) -> Path:
        d = self.settings.data_path / "tmp"
        d.mkdir(parents=True, exist_ok=True)
        return Path(tempfile.mkdtemp(prefix="up-", dir=d))

    def cleanup_tmp_dir(self, d: Path) -> None:
        shutil.rmtree(d, ignore_errors=True)

    # ---------------------------------------------------------- maintenance

    async def purge_expired_trash(self, db: AsyncSession, retention_days: int) -> int:
        from datetime import timedelta

        cutoff = utcnow() - timedelta(days=retention_days)
        stmt = select(File).where(File.status == "trashed")
        rows = (await db.execute(stmt)).scalars().all()
        purged = 0
        for row in rows:
            created = row.trashed_at or row.updated_at
            if created and created < cutoff:
                await self.hard_delete(db, row)
                purged += 1
        await db.commit()
        return purged

    async def hard_delete(self, db: AsyncSession, file_row: File) -> None:
        part_rows = (
            (await db.execute(select(FilePart).where(FilePart.file_id == file_row.id)))
            .scalars()
            .all()
        )
        if part_rows:
            await self.storage.delete_parts([p.ref for p in part_rows])
            await db.execute(delete(FilePart).where(FilePart.file_id == file_row.id))
        await db.execute(delete(Share).where(Share.file_id == file_row.id))
        user = await db.get(User, file_row.owner_id)
        if user and file_row.status in ("ready", "trashed"):
            user.used_bytes = max(0, user.used_bytes - file_row.size)
        await db.execute(delete(File).where(File.id == file_row.id))
        thumb = self.settings.data_path / "thumbs" / f"{file_row.id}.jpg"
        thumb.unlink(missing_ok=True)

    async def recompute_used_bytes(self, db: AsyncSession) -> None:
        users = (await db.execute(select(User))).scalars().all()
        for user in users:
            total = (
                await db.execute(
                    select(func.coalesce(func.sum(File.size), 0)).where(
                        File.owner_id == user.id, File.status.in_(("ready", "trashed"))
                    )
                )
            ).scalar_one()
            user.used_bytes = int(total)
        await db.commit()

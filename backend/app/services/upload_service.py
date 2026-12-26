"""Resumable upload sessions.

The client asks for a session, then streams the file in *segments*. Every
segment is forwarded to the storage backend block by block, so the server
never holds more than one 512 KiB block in memory. If the connection drops the
client simply asks which segments are missing and continues - the file is
reassembled transparently and the user only ever sees one file.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import delete, select

from ..config import Settings
from ..db import AsyncSession
from ..models import File, FilePart, Folder, UploadChunk, UploadSegment, UploadSession, User, utcnow
from .storage_base import ChunkState, StorageBackend, StorageError, StorageRestart

log = logging.getLogger("skyvault.uploads")

SESSION_TTL_HOURS = 72


class UploadError(Exception):
    """Upload problem that must be reported to the client."""

    def __init__(self, message: str, status_code: int = 400, payload: dict | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload or {}


class _HashState:
    """Running sha256 of a whole file while its segments arrive in order."""

    def __init__(self) -> None:
        self.hasher = hashlib.sha256()
        self.next_index = 0


class _ChunkHash:
    """Running MD5 of one stored chunk (Telegram verifies it below 10 MiB)."""

    def __init__(self) -> None:
        self.hasher = hashlib.md5()
        self.size = 0


@dataclass
class SegmentPlan:
    index: int
    start: int
    length: int
    chunk_index: int
    chunk_start: int
    chunk_bytes: int
    chunk_offset: int  # byte offset of this segment inside its chunk


@dataclass
class SessionState:
    session: UploadSession
    chunk_rows: dict[int, UploadChunk]
    received: set[int]


class UploadService:
    """Owns the lifecycle of resumable uploads."""

    def __init__(self, storage: StorageBackend, settings: Settings) -> None:
        self.storage = storage
        self.settings = settings
        self._locks: dict[str, asyncio.Lock] = {}
        # running whole-file hash per session
        self._hashers: dict[str, _HashState] = {}
        # running chunk hash per (session, chunk) - Telegram verifies the MD5
        # of every chunk that is smaller than 10 MiB
        self._chunk_hashers: dict[tuple[str, int], _ChunkHash] = {}

    # ------------------------------------------------------------------ locks

    def _chunk_lock(self, session_id: str, chunk_index: int) -> asyncio.Lock:
        key = f"{session_id}:{chunk_index}"
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    def _release_locks(self, session_id: str) -> None:
        for key in [k for k in self._locks if k.startswith(f"{session_id}:")]:
            self._locks.pop(key, None)

    # ------------------------------------------------------------------- init

    def plan_segment(self, session: UploadSession, index: int) -> SegmentPlan:
        if index < 0 or index >= session.total_segments:
            raise UploadError("Segment index out of range", 416)
        start = index * session.segment_size
        length = min(session.segment_size, session.size - start)
        chunk_index = start // session.chunk_size
        chunk_start = chunk_index * session.chunk_size
        chunk_bytes = min(session.chunk_size, session.size - chunk_start)
        return SegmentPlan(
            index=index,
            start=start,
            length=length,
            chunk_index=chunk_index,
            chunk_start=chunk_start,
            chunk_bytes=chunk_bytes,
            chunk_offset=start - chunk_start,
        )

    async def create_session(
        self,
        db: AsyncSession,
        user: User,
        *,
        name: str,
        size: int,
        mime: str,
        folder_id: str | None,
        sha256: str | None,
    ) -> UploadSession:
        if size < 0:
            raise UploadError("Invalid size")
        cap = user.max_upload_bytes if user.max_upload_bytes else self.settings.max_file_size
        if size > cap:
            raise UploadError(
                f"File exceeds your maximum upload size of {cap / (1 << 30):.1f} GiB", 413
            )
        if folder_id:
            folder = await db.get(Folder, folder_id)
            if folder is None or folder.owner_id != user.id:
                raise UploadError("Destination folder not found", 404)
        chunk_size = self.settings.part_size
        segment_size = self.settings.segment_size
        total_segments = max(1, (size + segment_size - 1) // segment_size)
        total_chunks = max(1, (size + chunk_size - 1) // chunk_size)
        file_id = uuid.uuid4().hex
        session = UploadSession(
            id=uuid.uuid4().hex,
            owner_id=user.id,
            file_id=file_id,
            name=name,
            mime=mime,
            size=size,
            folder_id=folder_id,
            sha256=sha256,
            chunk_size=chunk_size,
            segment_size=segment_size,
            total_segments=total_segments,
            total_chunks=total_chunks,
            status="active",
        )
        db.add(session)
        row = File(
            id=file_id,
            owner_id=user.id,
            name=name,
            mime=mime,
            size=size,
            status="uploading",
            folder_id=folder_id,
        )
        db.add(row)
        await db.commit()
        await db.refresh(session)
        return session

    # ------------------------------------------------------------------ state

    async def load(self, db: AsyncSession, session_id: str, user: User) -> UploadSession:
        session = (
            await db.execute(
                select(UploadSession).where(
                    UploadSession.id == session_id, UploadSession.owner_id == user.id
                )
            )
        ).scalar_one_or_none()
        if session is None:
            raise UploadError("Upload session not found", 404)
        return session

    async def state(self, db: AsyncSession, session: UploadSession) -> SessionState:
        chunk_rows = (
            await db.execute(select(UploadChunk).where(UploadChunk.session_id == session.id))
        ).scalars().all()
        received = {
            s.idx
            for s in (
                await db.execute(select(UploadSegment).where(UploadSegment.session_id == session.id))
            ).scalars().all()
        }
        return SessionState(
            session=session,
            chunk_rows={c.idx: c for c in chunk_rows},
            received=received,
        )

    def missing_segments(self, state: SessionState) -> list[int]:
        total = state.session.total_segments
        return [i for i in range(total) if i not in state.received]

    # --------------------------------------------------------------- segments

    async def put_segment(
        self,
        db: AsyncSession,
        session: UploadSession,
        index: int,
        chunks,
        declared_length: int | None = None,
        expected_sha256: str | None = None,
    ) -> dict:
        """Accept one segment. ``chunks`` is an async iterator of byte blocks."""
        if session.status != "active":
            raise UploadError("Upload session is not active", 409)
        plan = self.plan_segment(session, index)
        if declared_length is not None and declared_length != plan.length:
            raise UploadError(
                f"Segment {index} must be exactly {plan.length} bytes (got {declared_length})", 400
            )
        lock = self._chunk_lock(session.id, plan.chunk_index)
        async with lock:
            return await self._put_segment_locked(db, session, plan, chunks, expected_sha256)

    async def _put_segment_locked(
        self,
        db: AsyncSession,
        session: UploadSession,
        plan: SegmentPlan,
        chunks,
        expected_sha256: str | None,
    ) -> dict:
        state = await self.state(db, session)
        chunk_row = state.chunk_rows.get(plan.chunk_index)
        if plan.index in state.received:
            # already stored - idempotent retry
            return {
                "status": "already",
                "index": plan.index,
                "received": len(state.received),
                "total_segments": session.total_segments,
            }
        expected_offset = chunk_row.size if chunk_row is not None else 0
        if plan.chunk_offset != expected_offset:
            raise UploadError(
                "Segments must be uploaded in order",
                409,
                {"expected_chunk_offset": expected_offset, "chunk_index": plan.chunk_index},
            )

        meta = self._part_meta(session, plan.chunk_index)
        resume: ChunkState | None = None
        if chunk_row is not None and not chunk_row.done:
            resume = ChunkState(token=chunk_row.token, size=chunk_row.size, blocks=chunk_row.blocks)

        writer = await self.storage.open_chunk(meta, plan.chunk_bytes, plan.chunk_index, resume)
        digest = hashlib.sha256()
        received = 0
        # The whole file hash can only be computed while the segments arrive
        # in order - a resent segment invalidates it.
        run = self._hashers.get(session.id)
        if run is None and plan.index == 0:
            run = _HashState()
            self._hashers[session.id] = run
        hash_ok = run is not None and plan.index == run.next_index
        # The chunk hash covers the whole chunk: it is spread over several
        # segments and the backend needs it to store small chunks.
        chunk_key = (session.id, plan.chunk_index)
        chunk_hash = self._chunk_hashers.get(chunk_key)
        if chunk_hash is None:
            chunk_hash = _ChunkHash()
            self._chunk_hashers[chunk_key] = chunk_hash
        chunk_hash_ok = chunk_hash.size == plan.chunk_offset
        try:
            async for block in chunks:
                if not block:
                    continue
                if received + len(block) > plan.length:
                    raise UploadError("Segment is larger than announced", 400)
                digest.update(block)
                if hash_ok and run is not None:
                    run.hasher.update(block)
                if chunk_hash_ok:
                    chunk_hash.hasher.update(block)
                    chunk_hash.size += len(block)
                received += len(block)
                await writer.write(block)
            if received != plan.length:
                raise UploadError(
                    f"Segment {plan.index} incomplete: got {received} of {plan.length} bytes", 400
                )
            await writer.sync()
        except StorageRestart as exc:
            await writer.abort()
            await self._reset_chunk(db, session, plan.chunk_index)
            raise UploadError(
                "Telegram moved the upload to another data centre - resend this chunk",
                409,
                {"retry_chunk": plan.chunk_index},
            ) from exc
        except BaseException:
            await writer.abort()
            # The chunk is now inconsistent: drop it so it is uploaded again
            # from its first segment.
            await self._reset_chunk(db, session, plan.chunk_index)
            raise

        segment_sha = digest.hexdigest()
        if expected_sha256 and expected_sha256.lower() != segment_sha:
            await self._reset_chunk(db, session, plan.chunk_index)
            raise UploadError("Segment checksum mismatch", 400)

        # Persist the chunk progress and the segment receipt.
        if chunk_row is None:
            chunk_row = UploadChunk(
                session_id=session.id,
                idx=plan.chunk_index,
                token=writer.token,
                size=plan.chunk_offset + received,
                blocks=writer.blocks,
                chunk_bytes=plan.chunk_bytes,
            )
            db.add(chunk_row)
        else:
            chunk_row.size = plan.chunk_offset + received
            chunk_row.blocks = writer.blocks
            chunk_row.chunk_bytes = plan.chunk_bytes
        chunk_done = chunk_row.size >= plan.chunk_bytes
        part_ref: int | None = None
        if chunk_done:
            chunk_digest = (
                chunk_hash.hasher.digest()
                if chunk_hash.size == plan.chunk_bytes
                else None
            )
            if chunk_digest is None and writer.requires_digest:
                # The chunk was continued after a restart, so its checksum can
                # no longer be proven - upload it again from its first segment.
                await writer.abort()
                await self._reset_chunk(db, session, plan.chunk_index)
                raise UploadError(
                    "Chunk has to be uploaded again",
                    409,
                    {"retry_chunk": plan.chunk_index},
                )
            part_ref = await writer.finish(chunk_digest)
            chunk_row.done = True
            chunk_row.ref = part_ref
            db.add(
                FilePart(
                    file_id=session.file_id,
                    idx=plan.chunk_index,
                    ref=part_ref,
                    size=plan.chunk_bytes,
                )
            )
        seg = (
            await db.execute(
                select(UploadSegment).where(
                    UploadSegment.session_id == session.id, UploadSegment.idx == plan.index
                )
            )
        ).scalar_one_or_none()
        if seg is None:
            db.add(
                UploadSegment(
                    session_id=session.id, idx=plan.index, size=received, sha256=segment_sha
                )
            )
        else:
            seg.size = received
            seg.sha256 = segment_sha
        if hash_ok and run is not None:
            run.next_index = plan.index + 1
        session.updated_at = utcnow()
        await db.commit()
        state = await self.state(db, session)
        return {
            "status": "ok",
            "index": plan.index,
            "received": len(state.received),
            "total_segments": session.total_segments,
            "chunk_done": chunk_done,
            "part_ref": part_ref,
        }

    async def _reset_chunk(self, db: AsyncSession, session: UploadSession, chunk_index: int) -> None:
        """Forget a broken chunk so it is uploaded again from its first segment."""
        # The whole file hash cannot survive a resent segment.
        self._hashers.pop(session.id, None)
        # ... and neither can the checksum of the chunk itself.
        self._chunk_hashers.pop((session.id, chunk_index), None)
        chunk_row = (
            await db.execute(
                select(UploadChunk).where(
                    UploadChunk.session_id == session.id, UploadChunk.idx == chunk_index
                )
            )
        ).scalar_one_or_none()
        if chunk_row is not None:
            await db.delete(chunk_row)
        first = chunk_index * (session.chunk_size // session.segment_size)
        last = first + (session.chunk_size // session.segment_size)
        await db.execute(
            delete(UploadSegment).where(
                UploadSegment.session_id == session.id,
                UploadSegment.idx >= first,
                UploadSegment.idx < last,
            )
        )
        await db.commit()

    def _part_meta(self, session: UploadSession, chunk_index: int) -> dict:
        return {
            "v": 1,
            "f": session.file_id,
            "i": chunk_index,
            "n": session.total_chunks,
            "t": session.size,
            "nm": session.name[:120],
            "m": session.mime,
            "ts": int(utcnow().timestamp()),
        }

    # --------------------------------------------------------------- complete

    async def complete(self, db: AsyncSession, session: UploadSession, sha256: str | None = None) -> File:
        state = await self.state(db, session)
        missing = self.missing_segments(state)
        if missing:
            raise UploadError(
                "Upload is incomplete", 409, {"missing_segments": missing[:2000]}
            )
        chunks = state.chunk_rows
        for idx in range(session.total_chunks):
            row = chunks.get(idx)
            if row is None or not row.done or row.ref is None:
                raise UploadError("Upload is incomplete", 409, {"missing_segments": missing[:2000]})
        total = sum((chunks[i].chunk_bytes or 0) for i in chunks)
        if total != session.size:
            raise UploadError("Stored size does not match the announced size", 409)
        file_row = await db.get(File, session.file_id)
        if file_row is None:
            raise UploadError("File record disappeared", 500)
        declared = session.sha256 or sha256
        computed: str | None = None
        run = self._hashers.get(session.id)
        if run is not None and run.next_index == session.total_segments:
            computed = run.hasher.hexdigest()
        if computed and declared and computed.lower() != declared.lower():
            raise UploadError(
                "Integrity check failed: the uploaded bytes do not match the announced checksum",
                400,
            )
        file_row.status = "ready"
        file_row.sha256 = computed or declared
        file_row.parts = session.total_chunks
        file_row.size = session.size
        file_row.updated_at = utcnow()
        session.status = "done"
        session.updated_at = utcnow()
        self._hashers.pop(session.id, None)
        user = await db.get(User, session.owner_id)
        if user is not None:
            user.used_bytes += session.size
        await db.commit()
        self._release_locks(session.id)
        return file_row

    # ------------------------------------------------------------------ abort

    async def abort(self, db: AsyncSession, session: UploadSession) -> int:
        refs: list[int] = []
        chunk_rows = (
            await db.execute(select(UploadChunk).where(UploadChunk.session_id == session.id))
        ).scalars().all()
        for row in chunk_rows:
            if row.ref is not None:
                refs.append(row.ref)
        if refs:
            await self.storage.delete_parts(refs)
        part_rows = (
            await db.execute(select(FilePart).where(FilePart.file_id == session.file_id))
        ).scalars().all()
        for row in part_rows:
            if row.ref not in refs:
                refs.append(row.ref)
        if refs:
            await self.storage.delete_parts(refs)
        await db.execute(delete(FilePart).where(FilePart.file_id == session.file_id))
        await db.execute(delete(UploadChunk).where(UploadChunk.session_id == session.id))
        await db.execute(delete(UploadSegment).where(UploadSegment.session_id == session.id))
        file_row = await db.get(File, session.file_id)
        if file_row is not None and file_row.status == "uploading":
            await db.delete(file_row)
        session.status = "aborted"
        session.updated_at = utcnow()
        await db.commit()
        self._release_locks(session.id)
        return len(refs)

    # ------------------------------------------------------------- maintenance

    async def purge_stale(self, db: AsyncSession, older_than_hours: int = SESSION_TTL_HOURS) -> int:
        """Drop abandoned upload sessions and their (never completed) file rows."""
        from datetime import timedelta

        cutoff = utcnow() - timedelta(hours=older_than_hours)
        rows = (
            await db.execute(
                select(UploadSession).where(UploadSession.status == "active", UploadSession.updated_at < cutoff)
            )
        ).scalars().all()
        purged = 0
        for row in rows:
            try:
                await self.abort(db, row)
                purged += 1
            except Exception:  # noqa: BLE001
                log.warning("Could not purge upload session %s", row.id)
        return purged


def storage_error(exc: StorageError) -> UploadError:
    return UploadError(str(exc), 502)


def default_data_path(settings: Settings) -> Path:
    return settings.data_path

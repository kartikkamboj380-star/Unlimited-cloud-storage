"""File management routes: streaming upload, chunked storage, range downloads, thumbnails."""
from __future__ import annotations

import asyncio
import hashlib
from collections.abc import AsyncIterator

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, func, or_, select, update

from ..deps import Db, FilesDep, SettingsDep, StorageDep, UserDep, require_storage_ready
from ..models import File, FilePart, Folder, User, utcnow
from ..schemas import BatchIn, DedupeIn, DedupeOut, FileListOut, FileOut, FilePatch, VerifyOut
from ..security import client_ip
from ..utils import (
    audit,
    content_disposition,
    guess_mime,
    is_image,
    safe_mime,
    sanitize_name,
)

router = APIRouter(prefix="/files", tags=["files"])

THUMB_MAX_BYTES = 25 * 1024 * 1024

TYPE_PREFIXES: dict[str, list[str]] = {
    "image": ["image/"],
    "video": ["video/"],
    "audio": ["audio/"],
    "document": [
        "text/",
        "application/pdf",
        "application/json",
        "application/msword",
        "application/vnd.",
        "application/rtf",
    ],
    "archive": ["application/zip", "application/x-tar", "application/x-rar", "application/x-7z", "application/gzip"],
}


def _file_out(f: File) -> FileOut:
    return FileOut(
        id=f.id, name=f.name, mime=f.mime, size=f.size, status=f.status, folder_id=f.folder_id,
        starred=f.starred, sha256=f.sha256, parts=f.parts, thumb=f.thumb,
        created_at=f.created_at, updated_at=f.updated_at,
    )


class TransferAborted(Exception):
    pass


class _Spooler:
    """Reads the request body into rotating temp files so a part can be uploaded
    to Telegram while the next part is still being received (pipelined)."""

    def __init__(self, request: Request, tmp_dir, total: int, part_size: int, hasher, depth: int = 2) -> None:
        self._request = request
        self._tmp = tmp_dir
        self._total = total
        self._part_size = part_size
        self._hasher = hasher
        self._q: asyncio.Queue = asyncio.Queue(maxsize=depth)
        self.paths: list = []
        self.received = 0
        self.error: BaseException | None = None
        self.task: asyncio.Task | None = None

    def start(self) -> None:
        self.task = asyncio.ensure_future(self._run())

    async def _run(self) -> None:
        f = None
        try:
            idx = 0
            written = 0
            path = self._tmp / f"part-{idx:04d}.bin"
            self.paths.append(path)
            f = open(path, "wb")
            async for chunk in self._request.stream():
                self._hasher.update(chunk)
                self.received += len(chunk)
                if self.received > self._total:
                    raise TransferAborted("request body larger than declared size")
                view = memoryview(chunk)
                while view:
                    space = self._part_size - written
                    take = min(space, len(view))
                    f.write(view[:take])
                    written += take
                    view = view[take:]
                    if written == self._part_size:
                        f.close()
                        await self._q.put((path, written, idx))
                        idx += 1
                        path = self._tmp / f"part-{idx:04d}.bin"
                        self.paths.append(path)
                        f = open(path, "wb")
                        written = 0
            if written > 0 or idx == 0:
                f.close()
                await self._q.put((path, written, idx))
            else:
                f.close()
        except BaseException as exc:  # noqa: BLE001 - transfer errors surface to consumer
            self.error = exc
            if f and not f.closed:
                f.close()
        finally:
            await self._q.put(None)

    async def parts(self) -> AsyncIterator[tuple]:
        while True:
            item = await self._q.get()
            if item is None:
                if self.error is not None:
                    raise self.error
                return
            yield item

    async def cleanup(self) -> None:
        if self.task and not self.task.done():
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        for p in self.paths:
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass


async def _make_thumbnail(src_path, dest_path: str) -> bool:
    try:
        from PIL import Image

        def work() -> bool:
            with Image.open(src_path) as img:
                img.thumbnail((320, 320))
                img.convert("RGB").save(dest_path, "JPEG", quality=80)
            return True

        return await asyncio.to_thread(work)
    except Exception:  # noqa: BLE001 - thumbnails are best-effort
        return False


@router.post("/dedupe", response_model=DedupeOut)
async def dedupe(payload: DedupeIn, request: Request, user: UserDep) -> DedupeOut:
    async with Db(request) as db:
        row = (
            await db.execute(
                select(File)
                .where(File.owner_id == user.id, File.status == "ready", File.sha256 == payload.sha256)
                .order_by(File.created_at.asc())
            )
        ).scalars().first()
        if row and row.size == payload.size:
            return DedupeOut(duplicate=True, file_id=row.id, file_name=row.name)
        return DedupeOut(duplicate=False)


@router.post("/upload", response_model=FileOut, status_code=201)
async def upload(
    request: Request,
    name: str = Query(..., max_length=300),
    size: int = Query(..., ge=0),
    mime: str | None = Query(None),
    folderId: str | None = Query(None, alias="folderId"),
    sha256: str | None = Query(None, alias="sha256", min_length=64, max_length=64),
    user: UserDep = None,
    files: FilesDep = None,
    settings: SettingsDep = None,
    storage: StorageDep = None,
) -> FileOut:
    request.app.state.limiter.check(f"user:{user.id}", "upload", settings.rate_upload_per_min)
    await require_storage_ready(storage)

    content_length = request.headers.get("content-length")
    if content_length is not None and int(content_length) != size:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Declared size does not match content length")

    clean = sanitize_name(name)
    mime_val = guess_mime(clean, mime)
    cap = user.max_upload_bytes if user.max_upload_bytes else settings.max_file_size
    if size > cap:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            f"File exceeds your maximum upload size of {cap / (1 << 30):.1f} GiB",
        )

    async with Db(request) as db:
        folder_ok = True
        if folderId:
            folder = await db.get(Folder, folderId)
            folder_ok = folder is not None and folder.owner_id == user.id
        if not folder_ok:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Destination folder not found")

        row = File(
            owner_id=user.id, name=clean, mime=mime_val, size=size, status="uploading", folder_id=folderId,
        )
        db.add(row)
        await db.commit()
        file_id = row.id

    hasher = hashlib.sha256()
    tmp_dir = files.new_tmp_dir()
    spooler = _Spooler(request, tmp_dir, size, settings.part_size, hasher)
    sessionmaker = request.app.state.sessionmaker
    thumb_path = settings.data_path / "thumbs" / f"{file_id}.jpg"
    thumb_path.parent.mkdir(parents=True, exist_ok=True)
    uploaded_refs: list[int] = []
    try:
        if size == 0:
            # metadata-only empty file; channel cannot hold 0-byte documents
            async with sessionmaker() as s:
                await s.execute(
                    update(File)
                    .where(File.id == file_id)
                    .values(status="ready", sha256=hashlib.sha256(b"").hexdigest(), parts=0, updated_at=utcnow())
                )
                await s.execute(
                    update(User).where(User.id == user.id).values(used_bytes=User.used_bytes)
                )
                await s.commit()
        else:
            spooler.start()
            meta_base = {
                "v": 1,
                "f": file_id,
                "n": (size + settings.part_size - 1) // settings.part_size,
                "t": size,
                "o": user.id,
                "nm": clean[:120],
                "m": mime_val,
                "ts": int(utcnow().timestamp()),
            }
            idx = 0
            async for path, part_len, part_idx in spooler.parts():
                if idx == 0 and is_image(mime_val) and size <= THUMB_MAX_BYTES:
                    await _make_thumbnail(path, str(thumb_path))
                meta = dict(meta_base, i=part_idx)
                ref = await storage.upload_part(str(path), meta, part_len)
                uploaded_refs.append(ref)
                async with sessionmaker() as s:
                    s.add(FilePart(file_id=file_id, idx=part_idx, ref=ref, size=part_len))
                    await s.commit()
                idx += 1
            if spooler.received != size:
                raise TransferAborted(
                    f"received {spooler.received} of {size} bytes (client disconnected?)"
                )
            computed = hasher.hexdigest()
            if sha256 and sha256.lower() != computed:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST, "Integrity check failed: checksum mismatch"
                )
            made_thumb = thumb_path.exists()
            async with sessionmaker() as s:
                await s.execute(
                    update(File)
                    .where(File.id == file_id)
                    .values(status="ready", sha256=computed, parts=idx, thumb=made_thumb, updated_at=utcnow())
                )
                await s.execute(
                    update(User).where(User.id == user.id).values(used_bytes=User.used_bytes + size)
                )
                await s.commit()
                await audit(s, user.id, "upload", f"{clean} ({size} B)", client_ip(request))
                await s.commit()
        async with sessionmaker() as s:
            final = await s.get(File, file_id)
            out = _file_out(final)
        return out
    except HTTPException:
        await _abort_upload(sessionmaker, file_id, uploaded_refs, files, tmp_dir, spooler)
        raise
    except (TransferAborted, asyncio.CancelledError, ConnectionError):
        await _abort_upload(sessionmaker, file_id, uploaded_refs, files, tmp_dir, spooler)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Upload aborted") from None
    except Exception as exc:  # noqa: BLE001
        await _abort_upload(sessionmaker, file_id, uploaded_refs, files, tmp_dir, spooler)
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"Storage upload failed: {exc}" if storage.mode == "mock" else "Storage upload failed, please retry",
        ) from exc
    finally:
        await spooler.cleanup()
        files.cleanup_tmp_dir(tmp_dir)


async def _abort_upload(sessionmaker, file_id, uploaded_refs, files, tmp_dir, spooler) -> None:
    try:
        await files.storage.delete_parts(uploaded_refs)
    except Exception:  # noqa: BLE001
        pass
    try:
        async with sessionmaker() as s:
            await s.execute(
                update(File).where(File.id == file_id, File.status == "uploading").values(
                    status="trashed", size=0, trashed_at=utcnow()
                )
            )
            await s.execute(delete(FilePart).where(FilePart.file_id == file_id))
            await s.commit()
    except Exception:  # noqa: BLE001
        pass


def _safe_int(raw: str) -> int:
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise HTTPException(status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE, "Malformed range") from None


def parse_range(range_header: str | None, total: int) -> tuple[int, int, int, str | None]:
    """Parse a single-range header. Returns (start, end, status_code, content_range)."""
    if not range_header:
        return 0, max(total - 1, 0), 200, None
    header = range_header.strip()
    if not header.startswith("bytes="):
        raise HTTPException(status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE, "Unsupported range unit")
    spec = header[6:].split(",")[0].strip()
    if "-" not in spec:
        raise HTTPException(status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE, "Malformed range")
    first, last = spec.split("-", 1)
    if first == "":
        if last == "":
            raise HTTPException(status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE, "Malformed range")
        suffix = _safe_int(last)
        if suffix == 0:
            raise HTTPException(status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE, "Empty suffix range")
        start = max(0, total - suffix)
        end = total - 1
    else:
        start = _safe_int(first)
        end = _safe_int(last) if last != "" else total - 1
        if end >= total:
            end = total - 1
    if start < 0 or start > end or start >= total:
        raise HTTPException(
            status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE,
            "Requested range not satisfiable",
            {"Content-Range": f"bytes */{total}"},
        )
    return start, end, 206, f"bytes {start}-{end}/{total}"


def _stream_headers(file_row: File, inline: bool, length: int, content_range: str | None) -> dict:
    headers = {
        "Content-Disposition": content_disposition("inline" if inline else "attachment", file_row.name),
        "Accept-Ranges": "bytes",
        "Content-Length": str(length),
        "Cache-Control": "private, max-age=0, no-store",
        "X-Content-Type-Options": "nosniff",
    }
    if content_range:
        headers["Content-Range"] = content_range
    return headers


class TicketStore:
    """Short-lived single-use download tickets so browsers can stream large files
    with native download managers (no auth headers possible on <a href> clicks)."""

    def __init__(self, ttl_seconds: int = 120) -> None:
        self._ttl = ttl_seconds
        self._tickets: dict[str, tuple[str, str, float]] = {}

    def issue(self, user_id: str, file_id: str) -> str:
        import secrets
        import time

        ticket = secrets.token_urlsafe(24)
        self._tickets[ticket] = (user_id, file_id, time.monotonic() + self._ttl)
        # opportunistic cleanup
        now = time.monotonic()
        for key in [k for k, v in self._tickets.items() if v[2] < now]:
            self._tickets.pop(key, None)
        return ticket

    def consume(self, ticket: str, file_id: str) -> str | None:
        import time

        entry = self._tickets.pop(ticket, None)
        if entry is None:
            return None
        user_id, ticket_file, exp = entry
        if exp < time.monotonic() or ticket_file != file_id:
            return None
        return user_id


@router.post("/{file_id}/download-ticket")
async def download_ticket(request: Request, file_id: str, user: UserDep):
    async with Db(request) as db:
        row = (
            await db.execute(
                select(File).where(File.id == file_id, File.owner_id == user.id, File.status == "ready")
            )
        ).scalar_one_or_none()
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")
    return {"ticket": request.app.state.tickets.issue(user.id, file_id), "url": f"/api/files/{file_id}/download"}


async def _resolve_download_user(request: Request, file_id: str, ticket: str | None):
    """Bearer token or single-use ticket; returns (db, file_row, parts)."""
    if ticket:
        user_id = request.app.state.tickets.consume(ticket, file_id)
        if user_id is None:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Invalid or expired download ticket")
    else:
        auth = request.headers.get("authorization", "")
        if not auth.lower().startswith("bearer "):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Authentication required")
        from ..security import decode_token

        user_id = decode_token(request.app.state.settings, auth[7:].strip())
    db = request.app.state.sessionmaker()
    try:
        from ..models import User

        user = await db.get(User, user_id)
        if user is None or user.disabled:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Account unavailable")
        file_row = (
            await db.execute(
                select(File).where(File.id == file_id, File.owner_id == user.id, File.status == "ready")
            )
        ).scalar_one_or_none()
        if file_row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")
        parts = (
            await db.execute(select(FilePart).where(FilePart.file_id == file_id).order_by(FilePart.idx))
        ).scalars().all()
        return file_row, list(parts)
    finally:
        # the session outlives this function only via row objects; close it
        await db.close()


@router.get("/{file_id}/download")
async def download(
    request: Request,
    file_id: str,
    inline: int = Query(0),
    ticket: str | None = Query(None),
    range_header: str | None = Query(None, alias="range"),
    files: FilesDep = None,
    settings: SettingsDep = None,
    storage: StorageDep = None,
):
    await require_storage_ready(storage)
    file_row, parts = await _resolve_download_user(request, file_id, ticket)
    request.app.state.limiter.check(f"user:{file_row.owner_id}", "download", settings.rate_download_per_min)
    total = file_row.size
    if range_header is None:
        range_header = request.headers.get("range")
    start, end, code, content_range = parse_range(range_header, total)
    gen = files.stream_download(file_row, parts, start, end)
    return StreamingResponse(
        gen,
        status_code=code,
        media_type=safe_mime(file_row.mime),
        headers=_stream_headers(file_row, bool(inline), end - start + 1, content_range),
    )


@router.get("/{file_id}/thumbnail")
async def thumbnail(request: Request, file_id: str, user: UserDep, settings: SettingsDep):
    async with Db(request) as db:
        row = (
            await db.execute(
                select(File).where(
                    File.id == file_id, File.owner_id == user.id, File.status == "ready", File.thumb.is_(True)
                )
            )
        ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No thumbnail")
    path = settings.data_path / "thumbs" / f"{file_id}.jpg"
    if not path.exists():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No thumbnail")
    return Response(
        content=path.read_bytes(),
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/{file_id}/verify", response_model=VerifyOut)
async def verify(
    request: Request, file_id: str, user: UserDep, files: FilesDep, settings: SettingsDep, storage: StorageDep
) -> VerifyOut:
    request.app.state.limiter.check(f"user:{user.id}", "verify", 5)
    await require_storage_ready(storage)
    async with Db(request) as db:
        file_row = (
            await db.execute(
                select(File).where(File.id == file_id, File.owner_id == user.id, File.status == "ready")
            )
        ).scalar_one_or_none()
        if file_row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")
        parts = (
            await db.execute(select(FilePart).where(FilePart.file_id == file_id).order_by(FilePart.idx))
        ).scalars().all()
    computed = await files.hash_download(file_row, list(parts))
    return VerifyOut(ok=file_row.sha256 is None or computed == file_row.sha256,
                     stored_sha256=file_row.sha256, computed_sha256=computed)


def _type_filter(type_key: str):
    prefixes = TYPE_PREFIXES.get(type_key)
    if not prefixes:
        return None
    return or_(*[File.mime.like(f"{p}%") for p in prefixes])


@router.get("", response_model=FileListOut)
async def list_files(
    request: Request,
    user: UserDep,
    folderId: str | None = Query(None, alias="folderId"),
    search: str | None = Query(None, max_length=120),
    type: str | None = Query(None),
    starred: bool | None = Query(None),
    trashed: bool = Query(False),
    sort: str = Query("updated", pattern="^(name|size|updated|created)$"),
    order: str = Query("desc", pattern="^(asc|desc)$"),
    page: int = Query(1, ge=1),
    pageSize: int = Query(50, ge=1, le=100),
) -> FileListOut:
    async with Db(request) as db:
        conditions = [File.owner_id == user.id]
        conditions.append(File.status == "trashed" if trashed else File.status == "ready")
        if trashed:
            pass
        elif folderId is not None:
            if folderId == "root":
                conditions.append(File.folder_id.is_(None))
            else:
                conditions.append(File.folder_id == folderId)
        if search:
            esc = search.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
            conditions.append(File.name.like(f"%{esc}%", escape="\\"))
        if starred:
            conditions.append(File.starred.is_(True))
        type_cond = _type_filter(type) if type else None
        if type_cond is not None:
            conditions.append(type_cond)
        stmt = select(File).where(*conditions)
        count_stmt = select(func.count()).select_from(File).where(*conditions)
        col = {"name": File.name, "size": File.size, "updated": File.updated_at, "created": File.created_at}[sort]
        stmt = stmt.order_by(col.desc() if order == "desc" else col.asc())
        stmt = stmt.offset((page - 1) * pageSize).limit(pageSize)
        rows = (await db.execute(stmt)).scalars().all()
        total = int((await db.execute(count_stmt)).scalar_one())
        return FileListOut(items=[_file_out(r) for r in rows], total=total, page=page, page_size=pageSize)


@router.get("/{file_id}", response_model=FileOut)
async def get_file(request: Request, file_id: str, user: UserDep) -> FileOut:
    async with Db(request) as db:
        row = (
            await db.execute(select(File).where(File.id == file_id, File.owner_id == user.id))
        ).scalar_one_or_none()
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")
        return _file_out(row)


@router.patch("/{file_id}", response_model=FileOut)
async def patch_file(request: Request, file_id: str, payload: FilePatch, user: UserDep) -> FileOut:
    async with Db(request) as db:
        row = (
            await db.execute(select(File).where(File.id == file_id, File.owner_id == user.id))
        ).scalar_one_or_none()
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")
        if payload.name is not None:
            row.name = sanitize_name(payload.name)
        if payload.starred is not None:
            row.starred = payload.starred
        if payload.folder_id is not None:
            if payload.folder_id != "":
                folder = await db.get(Folder, payload.folder_id)
                if folder is None or folder.owner_id != user.id:
                    raise HTTPException(status.HTTP_404_NOT_FOUND, "Destination folder not found")
                row.folder_id = payload.folder_id
            else:
                row.folder_id = None
        row.updated_at = utcnow()
        await db.commit()
        return _file_out(row)


@router.post("/{file_id}/trash", response_model=FileOut)
async def trash_file(request: Request, file_id: str, user: UserDep) -> FileOut:
    async with Db(request) as db:
        row = (
            await db.execute(
                select(File).where(File.id == file_id, File.owner_id == user.id, File.status == "ready")
            )
        ).scalar_one_or_none()
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")
        row.status = "trashed"
        row.trashed_at = utcnow()
        await db.commit()
        await audit(db, user.id, "trash", row.name, client_ip(request))
        await db.commit()
        return _file_out(row)


@router.post("/{file_id}/restore", response_model=FileOut)
async def restore_file(request: Request, file_id: str, user: UserDep) -> FileOut:
    async with Db(request) as db:
        row = (
            await db.execute(
                select(File).where(File.id == file_id, File.owner_id == user.id, File.status == "trashed")
            )
        ).scalar_one_or_none()
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found in trash")
        row.status = "ready"
        row.trashed_at = None
        await db.commit()
        return _file_out(row)


@router.delete("/{file_id}", status_code=204)
async def delete_file(request: Request, file_id: str, user: UserDep, files: FilesDep) -> Response:
    async with Db(request) as db:
        row = (
            await db.execute(select(File).where(File.id == file_id, File.owner_id == user.id))
        ).scalar_one_or_none()
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")
        await files.hard_delete(db, row)
        await audit(db, user.id, "delete", row.name, client_ip(request))
        await db.commit()
    return Response(status_code=204)


async def _batch_rows(db, ids: list[str], user: User, statuses: tuple[str, ...]):
    rows = (
        await db.execute(select(File).where(File.id.in_(ids), File.owner_id == user.id))
    ).scalars().all()
    found = {r.id for r in rows}
    if found != set(ids):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Some selected files were not found")
    return [r for r in rows if r.status in statuses]


@router.post("/batch-trash", status_code=204)
async def batch_trash(payload: BatchIn, request: Request, user: UserDep) -> Response:
    async with Db(request) as db:
        rows = await _batch_rows(db, payload.ids, user, ("ready", "uploading"))
        now = utcnow()
        for row in rows:
            row.status = "trashed"
            row.trashed_at = now
            if row.status == "uploading":
                row.size = 0
        await db.commit()
    return Response(status_code=204)


@router.post("/batch-restore", status_code=204)
async def batch_restore(payload: BatchIn, request: Request, user: UserDep) -> Response:
    async with Db(request) as db:
        rows = await _batch_rows(db, payload.ids, user, ("trashed",))
        for row in rows:
            row.status = "ready"
            row.trashed_at = None
        await db.commit()
    return Response(status_code=204)


@router.post("/batch-delete", status_code=204)
async def batch_delete(payload: BatchIn, request: Request, user: UserDep, files: FilesDep) -> Response:
    async with Db(request) as db:
        rows = await _batch_rows(db, payload.ids, user, ("ready", "trashed", "uploading"))
        for row in rows:
            await files.hard_delete(db, row)
        await audit(db, user.id, "batch_delete", f"{len(rows)} files", client_ip(request))
        await db.commit()
    return Response(status_code=204)


@router.post("/batch-move", status_code=204)
async def batch_move(payload: BatchIn, request: Request, user: UserDep) -> Response:
    async with Db(request) as db:
        target = payload.folder_id
        if target:
            folder = await db.get(Folder, target)
            if folder is None or folder.owner_id != user.id:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Destination folder not found")
        rows = await _batch_rows(db, payload.ids, user, ("ready",))
        for row in rows:
            row.folder_id = target or None
            row.updated_at = utcnow()
        await db.commit()
    return Response(status_code=204)

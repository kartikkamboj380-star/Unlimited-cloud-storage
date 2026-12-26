"""Resumable upload API.

The client creates a session, streams the file in segments and finally marks
it complete. Every segment is verified, every chunk is stored as one Telegram
document and the user only ever sees a single reconstructed file.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Request, Response
from sqlalchemy import select

from ..deps import Db, SettingsDep, StorageDep, UploadServiceDep, UserDep, require_storage_ready
from ..models import File, FilePart, UploadSession
from ..schemas import (
    UploadCompleteIn,
    UploadCompleteOut,
    UploadInitIn,
    UploadInitOut,
    UploadSegmentOut,
    UploadStateOut,
)
from ..security import client_ip
from ..utils import audit, guess_mime, sanitize_name

log = logging.getLogger("skyvault.uploads")

router = APIRouter(prefix="/uploads", tags=["uploads"])


def _file_out(f: File, parts: int = 0) -> dict:
    return {
        "id": f.id,
        "name": f.name,
        "mime": f.mime,
        "size": f.size,
        "status": f.status,
        "folder_id": f.folder_id,
        "starred": f.starred,
        "sha256": f.sha256,
        "parts": parts or f.parts,
        "thumb": f.thumb,
        "created_at": f.created_at,
        "updated_at": f.updated_at,
    }


@router.post("", response_model=UploadInitOut, status_code=201)
async def init_upload(
    payload: UploadInitIn,
    request: Request,
    user: UserDep,
    settings: SettingsDep,
    storage: StorageDep,
    uploads: UploadServiceDep,
) -> UploadInitOut:
    request.app.state.limiter.check(f"user:{user.id}", "upload", settings.rate_upload_per_min)
    await require_storage_ready(storage)
    name = sanitize_name(payload.name)
    mime = guess_mime(name, payload.mime)
    async with Db(request) as db:
        session = await uploads.create_session(
            db,
            user,
            name=name,
            size=payload.size,
            mime=mime,
            folder_id=payload.folder_id,
            sha256=payload.sha256.lower() if payload.sha256 else None,
        )
        return UploadInitOut(
            upload_id=session.id,
            file_id=session.file_id,
            segment_size=session.segment_size,
            chunk_size=session.chunk_size,
            total_segments=session.total_segments,
            total_chunks=session.total_chunks,
            received=[],
        )


@router.get("/{upload_id}", response_model=UploadStateOut)
async def upload_state(
    request: Request,
    upload_id: str,
    user: UserDep,
    uploads: UploadServiceDep,
) -> UploadStateOut:
    async with Db(request) as db:
        session = await uploads.load(db, upload_id, user)
        state = await uploads.state(db, session)
        missing = uploads.missing_segments(state)
        return UploadStateOut(
            upload_id=session.id,
            file_id=session.file_id,
            status=session.status,
            size=session.size,
            segment_size=session.segment_size,
            chunk_size=session.chunk_size,
            total_segments=session.total_segments,
            total_chunks=session.total_chunks,
            received=sorted(state.received),
            missing=missing,
        )


@router.put("/{upload_id}/segments/{index}", response_model=UploadSegmentOut)
async def upload_segment(
    request: Request,
    upload_id: str,
    index: int,
    user: UserDep,
    settings: SettingsDep,
    storage: StorageDep,
    uploads: UploadServiceDep,
):
    request.app.state.limiter.check(f"user:{user.id}", "upload_part", settings.rate_upload_part_per_min)
    await require_storage_ready(storage)
    declared = request.headers.get("content-length")
    declared_len = int(declared) if declared and declared.isdigit() else None
    expected_sha = request.headers.get("x-content-sha256")
    async with Db(request) as db:
        session = await uploads.load(db, upload_id, user)
        return await uploads.put_segment(
            db,
            session,
            index,
            request.stream(),
            declared_length=declared_len,
            expected_sha256=expected_sha,
        )


@router.post("/{upload_id}/complete", response_model=UploadCompleteOut)
async def complete_upload(
    payload: UploadCompleteIn | None,
    request: Request,
    upload_id: str,
    user: UserDep,
    settings: SettingsDep,
    storage: StorageDep,
    uploads: UploadServiceDep,
) -> UploadCompleteOut:
    request.app.state.limiter.check(f"user:{user.id}", "upload", settings.rate_upload_per_min)
    await require_storage_ready(storage)
    async with Db(request) as db:
        session = await uploads.load(db, upload_id, user)
        file_row = await uploads.complete(db, session, payload.sha256 if payload else None)
        parts = (
            await db.execute(select(FilePart).where(FilePart.file_id == file_row.id))
        ).scalars().all()
        await audit(db, user.id, "upload", f"{file_row.name} ({file_row.size} B)", client_ip(request))
        await db.commit()
        return UploadCompleteOut(file=_file_out(file_row, len(parts)))


@router.delete("/{upload_id}", status_code=204)
async def abort_upload(
    request: Request,
    upload_id: str,
    user: UserDep,
    uploads: UploadServiceDep,
) -> Response:
    async with Db(request) as db:
        session = await uploads.load(db, upload_id, user)
        await uploads.abort(db, session)
    return Response(status_code=204)


@router.get("", response_model=list[UploadStateOut])
async def list_uploads(request: Request, user: UserDep, uploads: UploadServiceDep):
    """List the caller's unfinished uploads (used to resume after a reload)."""
    async with Db(request) as db:
        rows = (
            await db.execute(
                select(UploadSession)
                .where(UploadSession.owner_id == user.id, UploadSession.status == "active")
                .order_by(UploadSession.updated_at.desc())
                .limit(50)
            )
        ).scalars().all()
        out: list[UploadStateOut] = []
        for row in rows:
            state = await uploads.state(db, row)
            out.append(
                UploadStateOut(
                    upload_id=row.id,
                    file_id=row.file_id,
                    status=row.status,
                    size=row.size,
                    segment_size=row.segment_size,
                    chunk_size=row.chunk_size,
                    total_segments=row.total_segments,
                    total_chunks=row.total_chunks,
                    received=sorted(state.received),
                    missing=uploads.missing_segments(state),
                )
            )
        return out

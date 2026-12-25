"""Public (unauthenticated) share download routes — the only publicly exposed surface."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from ..deps import Db, FilesDep, SettingsDep, StorageDep, require_storage_ready
from ..models import File, FilePart, Share, utcnow
from ..schemas import PublicShareOut, ShareDownloadIn
from ..security import client_ip, verify_password
from ..utils import content_disposition, safe_mime, sha256_hex
from .files import parse_range

router = APIRouter(prefix="/public", tags=["public"])


async def _load_valid_share(db, token: str) -> tuple[Share, File]:
    share = (
        await db.execute(select(Share).where(Share.token_hash == sha256_hex(token.encode())))
    ).scalar_one_or_none()
    if share is None or share.revoked:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Share link not found or revoked")
    if share.expires_at is not None and share.expires_at < utcnow():
        raise HTTPException(status.HTTP_410_GONE, "This share link has expired")
    if share.max_downloads is not None and share.downloads >= share.max_downloads:
        raise HTTPException(status.HTTP_410_GONE, "This share link has reached its download limit")
    file_row = await db.get(File, share.file_id)
    if file_row is None or file_row.status != "ready":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "The shared file is no longer available")
    return share, file_row


@router.get("/shares/{token}", response_model=PublicShareOut)
async def share_meta(request: Request, token: str, settings: SettingsDep) -> PublicShareOut:
    request.app.state.limiter.check(f"ip:{client_ip(request)}", "public", settings.rate_public_per_min)
    async with Db(request) as db:
        share, file_row = await _load_valid_share(db, token)
        return PublicShareOut(
            name=file_row.name,
            mime=safe_mime(file_row.mime),
            size=file_row.size,
            expires_at=share.expires_at,
            has_password=share.password_hash is not None,
            downloads=share.downloads,
        )


async def _serve_share(
    request: Request,
    token: str,
    password: str | None,
    inline: int,
    files: FilesDep,
    settings: SettingsDep,
    storage: StorageDep,
):
    request.app.state.limiter.check(f"ip:{client_ip(request)}", "public", settings.rate_public_per_min)
    await require_storage_ready(storage)
    async with Db(request) as db:
        share, file_row = await _load_valid_share(db, token)
        if share.password_hash is not None:
            if not verify_password(share.password_hash, password or ""):
                raise HTTPException(status.HTTP_403_FORBIDDEN, "Incorrect share password")
        parts = (
            await db.execute(select(FilePart).where(FilePart.file_id == file_row.id).order_by(FilePart.idx))
        ).scalars().all()
        total = file_row.size
        range_header = request.headers.get("range")
        start, end, code, content_range = parse_range(range_header, total)
        share.downloads += 1
        await db.commit()
    gen = files.stream_download(file_row, list(parts), start, end)
    headers = {
        "Content-Disposition": content_disposition("inline" if inline else "attachment", file_row.name),
        "Accept-Ranges": "bytes",
        "Content-Length": str(end - start + 1),
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    }
    if content_range:
        headers["Content-Range"] = content_range
    return StreamingResponse(gen, status_code=code, media_type=safe_mime(file_row.mime), headers=headers)


@router.post("/shares/{token}/download")
async def share_download(
    request: Request,
    token: str,
    payload: ShareDownloadIn | None = None,
    inline: int = Query(0),
    files: FilesDep = None,
    settings: SettingsDep = None,
    storage: StorageDep = None,
):
    password = (payload.password if payload else None) or request.query_params.get("password")
    return await _serve_share(request, token, password, inline, files, settings, storage)


@router.get("/shares/{token}/download")
async def share_download_get(
    request: Request,
    token: str,
    password: str | None = Query(None),
    inline: int = Query(0),
    files: FilesDep = None,
    settings: SettingsDep = None,
    storage: StorageDep = None,
):
    """Anchor-friendly GET variant so browsers can stream large shares natively."""
    return await _serve_share(request, token, password, inline, files, settings, storage)

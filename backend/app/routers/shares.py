"""Share link management (owner-side)."""
from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy import select

from ..deps import Db, UserDep
from ..models import File, Share, utcnow
from ..schemas import ShareIn, ShareOut
from ..security import client_ip, hash_password
from ..utils import audit, new_token, sha256_hex

router = APIRouter(prefix="/shares", tags=["shares"])


def _out(share: Share, file_name: str) -> ShareOut:
    return ShareOut(
        id=share.id,
        file_id=share.file_id,
        file_name=file_name,
        token="",  # raw token is only returned at creation
        expires_at=share.expires_at,
        has_password=share.password_hash is not None,
        max_downloads=share.max_downloads,
        downloads=share.downloads,
        revoked=share.revoked,
        created_at=share.created_at,
    )


@router.post("", response_model=ShareOut, status_code=201)
async def create_share(payload: ShareIn, request: Request, user: UserDep) -> ShareOut:
    async with Db(request) as db:
        file_row = (
            await db.execute(
                select(File).where(File.id == payload.file_id, File.owner_id == user.id, File.status == "ready")
            )
        ).scalar_one_or_none()
        if file_row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")
        expires = None
        if payload.expires_days is not None and payload.expires_days > 0:
            expires = utcnow() + timedelta(days=payload.expires_days)
        token = new_token()
        share = Share(
            file_id=file_row.id,
            owner_id=user.id,
            token_hash=sha256_hex(token.encode()),
            expires_at=expires,
            password_hash=hash_password(payload.password) if payload.password else None,
            max_downloads=payload.max_downloads,
        )
        db.add(share)
        await db.commit()
        await db.refresh(share)
        await audit(db, user.id, "share_create", file_row.name, client_ip(request))
        await db.commit()
        out = _out(share, file_row.name)
        out.token = token  # type: ignore[assignment]
        return out


@router.get("", response_model=list[ShareOut])
async def list_shares(request: Request, user: UserDep) -> list[ShareOut]:
    async with Db(request) as db:
        rows = (
            await db.execute(
                select(Share, File.name)
                .join(File, File.id == Share.file_id)
                .where(Share.owner_id == user.id)
                .order_by(Share.created_at.desc())
            )
        ).all()
        return [_out(share, name) for share, name in rows]


@router.delete("/{share_id}", status_code=204)
async def revoke_share(request: Request, share_id: str, user: UserDep) -> Response:
    async with Db(request) as db:
        share = (await db.execute(select(Share).where(Share.id == share_id, Share.owner_id == user.id))).scalar_one_or_none()
        if share is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Share not found")
        share.revoked = True
        await db.commit()
    return Response(status_code=204)

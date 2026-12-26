"""Direct upload API (device -> Telegram, without the server in the path).

The browser logs the user account of Telegram in (the login is brokered by the
server, the API credentials never leave it), joins its own private storage
channel and posts the documents there. The server only registers the finished
documents - it never sees a byte of the file.
"""
from __future__ import annotations

import json
import logging
import time

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..deps import Db, SettingsDep, StorageDep, UserDep, require_storage_ready
from ..models import File, FilePart, User, new_id
from ..security import client_ip
from ..services.direct_auth import LoginError, TelegramLoginBroker
from ..utils import audit, guess_mime, sanitize_name

log = logging.getLogger("skyvault.direct")

router = APIRouter(prefix="/uploads/direct", tags=["uploads"])


class PhoneIn(BaseModel):
    phone: str = Field(min_length=4, max_length=32)


class CodeIn(BaseModel):
    phone: str = Field(min_length=4, max_length=32)
    code: str = Field(min_length=1, max_length=16)
    phone_code_hash: str = Field(min_length=4, max_length=256)
    password: str | None = Field(default=None, max_length=256)


class PrepareIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    size: int = Field(ge=0)
    mime: str | None = None
    folder_id: str | None = None
    sha256: str | None = None


class DirectPart(BaseModel):
    index: int = Field(ge=0)
    message_id: int
    size: int = Field(ge=0)


class CommitIn(BaseModel):
    file_id: str = Field(min_length=8, max_length=64)
    parts: list[DirectPart] = Field(min_length=1, max_length=4096)
    sha256: str | None = None


class MockUploadIn(BaseModel):
    """A document that a device would post into the private channel."""

    file_id: str = Field(min_length=8, max_length=64)
    index: int = Field(ge=0)
    message_id: int = Field(ge=1)
    data: str = Field(default="", max_length=4_000_000)
    encoding: str = Field(default="base64", pattern="^(base64|utf-8)$")
    # a document of this size is generated when no data is sent - that keeps
    # the request small even for very large files
    size: int = Field(default=0, ge=0, le=1 << 40)


def _file_out(f: File) -> dict:
    return {
        "id": f.id,
        "name": f.name,
        "mime": f.mime,
        "size": f.size,
        "status": f.status,
        "folder_id": f.folder_id,
        "sha256": f.sha256,
        "parts": f.parts,
        "created_at": f.created_at.isoformat() if f.created_at else None,
    }


@router.post("/auth/code")
async def request_code(
    payload: PhoneIn,
    request: Request,
    settings: SettingsDep,
    storage: StorageDep,
    user: UserDep,
):
    """Ask Telegram to send a login code to the user's phone."""
    await require_storage_ready(storage)
    # the broker sends a code to a phone number - without a limit the
    # endpoint could be used to spam strangers or to burn the quota of the
    # Telegram account of the operator
    request.app.state.limiter.check(
        f"user:{user.id}", "direct_login", settings.rate_direct_login_per_min
    )
    broker = TelegramLoginBroker(settings)
    try:
        phone_code_hash = await broker.request_code(payload.phone)
    except LoginError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    return {"phone_code_hash": phone_code_hash, "sent": True}


@router.post("/auth/signin")
async def sign_in(
    payload: CodeIn,
    request: Request,
    settings: SettingsDep,
    storage: StorageDep,
    user: UserDep,
):
    """Finish the Telegram login and return the session for the browser."""
    await require_storage_ready(storage)
    # a login code is short - the attempts against it have to be limited
    request.app.state.limiter.check(
        f"user:{user.id}", "direct_login", settings.rate_direct_login_per_min
    )
    broker = TelegramLoginBroker(settings)
    try:
        session = await broker.sign_in(
            payload.phone, payload.code, payload.phone_code_hash, payload.password
        )
    except LoginError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    # The session is handed to the browser once - the server keeps no copy.
    # The api id/hash identify the *application* (they ship inside every
    # Telegram client); the client needs them for the MTProto handshake.
    return {
        "session": session,
        "api_id": settings.telegram_api_id,
        "api_hash": settings.telegram_api_hash,
    }


@router.get("/channel")
async def channel(request: Request, user: UserDep, storage: StorageDep, settings: SettingsDep):
    """Return (and create on demand) the private channel of the account."""
    await require_storage_ready(storage)
    creator = getattr(storage, "create_user_channel", None)
    if creator is None:
        raise HTTPException(
            status.HTTP_501_NOT_IMPLEMENTED,
            "the storage backend does not support private channels",
        )
    async with Db(request) as db:
        row = await db.get(User, user.id)
        chat_id = row.telegram_chat_id if row else None
        if not chat_id:
            chat_id, link = await creator(f"SkyVault-{row.email.split('@')[0][:24]}")
            row.telegram_chat_id = chat_id
            await db.commit()
        else:
            link = await _invite_link(storage, chat_id)
        return {"chat_id": chat_id, "invite_link": link, "title": "private storage"}


async def _invite_link(storage, chat_id: int) -> str:
    """Export a fresh (single use) invite link for a private channel."""
    exporter = getattr(storage, "export_invite_link", None)
    if exporter is None:
        return ""
    return await exporter(chat_id)


@router.post("/prepare")
async def prepare(
    payload: PrepareIn,
    request: Request,
    user: UserDep,
    storage: StorageDep,
    settings: SettingsDep,
):
    """Create the catalogue entry and describe how the file is split."""
    await require_storage_ready(storage)
    name = sanitize_name(payload.name)
    mime = guess_mime(name, payload.mime)
    cap = user.max_upload_bytes if user.max_upload_bytes else settings.max_file_size
    if payload.size > cap:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            f"file exceeds your maximum upload size of {cap / (1 << 30):.1f} GiB",
        )
    async with Db(request) as db:
        row = await db.get(User, user.id)
        chat_id = row.telegram_chat_id if row else None
        if not chat_id:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "connect your Telegram account before uploading directly",
            )
        part_size = settings.part_size
        total_parts = max(1, (payload.size + part_size - 1) // part_size)
        file_id = new_id()
        file_row = File(
            id=file_id,
            owner_id=user.id,
            name=name,
            mime=mime,
            size=payload.size,
            status="uploading",
            folder_id=payload.folder_id,
        )
        db.add(file_row)
        await db.commit()
        parts = []
        for index in range(total_parts):
            length = min(part_size, payload.size - index * part_size)
            meta = {
                "v": 1,
                "f": file_id,
                "i": index,
                "n": total_parts,
                "t": payload.size,
                "o": user.id,
                "nm": name[:120],
                "m": mime,
                "ts": int(time.time()),
            }
            parts.append(
                {
                    "index": index,
                    "offset": index * part_size,
                    "length": length,
                    "caption": json.dumps(meta, separators=(",", ":"), ensure_ascii=True)[:1000],
                }
            )
        await audit(db, user.id, "upload.direct", f"{name} ({payload.size} B)", client_ip(request))
        await db.commit()
    return {
        "file_id": file_id,
        "chat_id": chat_id,
        "part_size": part_size,
        "total_parts": total_parts,
        "parts": parts,
        "sha256": payload.sha256,
    }


@router.post("/commit")
async def commit(
    payload: CommitIn,
    request: Request,
    user: UserDep,
    storage: StorageDep,
):
    """Register the documents that the device uploaded straight to Telegram."""
    await require_storage_ready(storage)
    async with Db(request) as db:
        file_row = await db.get(File, payload.file_id)
        if file_row is None or file_row.owner_id != user.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "file not found")
        owner = await db.get(User, user.id)
        chat_id = owner.telegram_chat_id if owner else None
        if not chat_id:
            raise HTTPException(status.HTTP_409_CONFLICT, "no private channel for this account")
        stored = await _verify_parts(storage, chat_id, payload.parts)
        total = 0
        for part in stored:
            db.add(
                FilePart(
                    file_id=file_row.id,
                    idx=part["index"],
                    ref=part["message_id"],
                    size=part["size"],
                    chat_id=chat_id,
                )
            )
            total += part["size"]
        if total != file_row.size:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "the uploaded documents do not match the announced size",
            )
        file_row.status = "ready"
        file_row.sha256 = payload.sha256
        file_row.parts = len(stored)
        owner.used_bytes += file_row.size
        await db.commit()
        await audit(
            db, user.id, "upload.direct.commit", f"{file_row.name} ({file_row.size} B)",
            client_ip(request),
        )
        await db.commit()
        return {"file": _file_out(file_row)}


class DirectDownloadPart(BaseModel):
    index: int = Field(ge=0)
    message_id: int
    size: int = Field(ge=0)


@router.post("/mock-upload")
async def mock_upload(
    payload: MockUploadIn,
    request: Request,
    user: UserDep,
    storage: StorageDep,
    settings: SettingsDep,
):
    """Store a document in the private channel of the account.

    This is the mock backend's stand-in for the device that posts a document
    into the channel with MTProto. It only exists when the application runs
    with the mock storage, so that the whole direct flow (and the bandwidth
    benchmark) can be exercised without a Telegram account.
    """
    if not settings.telegram_mock:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
    await require_storage_ready(storage)
    storer = getattr(storage, "store_document", None)
    if storer is None:
        raise HTTPException(
            status.HTTP_501_NOT_IMPLEMENTED,
            "the storage backend cannot store documents directly",
        )
    async with Db(request) as db:
        row = await db.get(User, user.id)
        chat_id = row.telegram_chat_id if row else None
        if not chat_id:
            creator = getattr(storage, "create_user_channel", None)
            if creator is None:
                raise HTTPException(
                    status.HTTP_501_NOT_IMPLEMENTED,
                    "the storage backend does not support private channels",
                )
            chat_id, link = await creator(f"SkyVault-{row.email.split('@')[0][:24]}")
            row.telegram_chat_id = chat_id
            await db.commit()
        file_row = await db.get(File, payload.file_id)
        if file_row is None or file_row.owner_id != user.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "file not found")
        if not payload.data and payload.size:
            data = b"\0" * payload.size
        elif payload.encoding == "base64":
            import base64

            try:
                data = base64.b64decode(payload.data, validate=True)
            except Exception:  # noqa: BLE001
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST, "the payload is not valid base64"
                ) from None
        else:
            data = payload.data.encode("utf-8")
        stored = await storer(chat_id, payload.message_id, data, payload.file_id)
        return {"chat_id": chat_id, **stored}


@router.get("/download/{file_id}")
async def download_plan(file_id: str, request: Request, user: UserDep):
    """Describe how the device can pull a file straight out of Telegram.

    The answer contains nothing but catalogue data (which document lives in
    which message of which channel). The bytes travel from the account of the
    user to their device - the server never sees them.

    A file that is not stored in the private channel of the caller (for
    example a file that was uploaded through the server) is answered with
    ``409`` so that the client can fall back to the relayed download.
    """
    async with Db(request) as db:
        file_row = await db.get(File, file_id)
        if file_row is None or file_row.owner_id != user.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "file not found")
        if file_row.status != "ready":
            raise HTTPException(status.HTTP_409_CONFLICT, "the file is not ready")
        owner = await db.get(User, user.id)
        chat_id = owner.telegram_chat_id if owner else None
        if not chat_id:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "this file is not stored in your private channel",
            )
        parts = (
            await db.execute(
                select(FilePart).where(FilePart.file_id == file_id).order_by(FilePart.idx)
            )
        ).scalars().all()
        if not parts:
            raise HTTPException(status.HTTP_409_CONFLICT, "the file has no stored parts")
        if any(int(part.chat_id or 0) != int(chat_id) for part in parts):
            # the account of the user is not a member of the channel that holds
            # this file - it cannot read it, so it must not be told about it
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "this file is not stored in your private channel",
            )
        total = sum(int(part.size) for part in parts)
        if total != int(file_row.size):
            raise HTTPException(
                status.HTTP_409_CONFLICT, "the catalogue of this file is inconsistent"
            )
        return {
            "file_id": file_row.id,
            "name": file_row.name,
            "mime": file_row.mime,
            "size": int(file_row.size),
            "sha256": file_row.sha256,
            "chat_id": int(chat_id),
            "parts": [
                {
                    "index": int(part.idx),
                    "message_id": int(part.ref),
                    "size": int(part.size),
                }
                for part in parts
            ],
        }


async def _verify_parts(storage, chat_id: int, parts: list[DirectPart]) -> list[dict]:
    """Check that every document really exists in the private channel."""
    verifier = getattr(storage, "describe_parts", None)
    if verifier is None:
        raise HTTPException(
            status.HTTP_501_NOT_IMPLEMENTED,
            "the storage backend cannot verify directly uploaded documents",
        )
    try:
        found = await verifier(chat_id, [part.message_id for part in parts])
    except Exception as exc:  # noqa: BLE001
        log.warning("could not verify the uploaded documents: %s", exc)
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "the storage backend could not verify the upload"
        ) from None
    by_id = {int(item["message_id"]): item for item in found}
    out: list[dict] = []
    for part in sorted(parts, key=lambda p: p.index):
        item = by_id.get(int(part.message_id))
        if item is None:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"document {part.message_id} was not found in the private channel",
            )
        if int(item["size"]) != int(part.size):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"document {part.message_id} has the wrong size",
            )
        out.append(
            {
                "index": part.index,
                "message_id": int(part.message_id),
                "size": int(item["size"]),
            }
        )
    return out

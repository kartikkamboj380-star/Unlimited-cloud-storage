"""SQLAlchemy models (SQLite, WAL mode)."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    """Naive UTC timestamp (SQLite stores/compares naive datetimes consistently)."""
    return datetime.now(UTC).replace(tzinfo=None)


def new_id() -> str:
    return uuid.uuid4().hex


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120), default="")
    password_hash: Mapped[str] = mapped_column(String(255))
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    max_upload_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    used_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    # Identity providers: "password" (default), "google" or "telegram".
    provider: Mapped[str] = mapped_column(String(16), default="password")
    provider_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    avatar_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    # Private Telegram channel of this account (used by the direct upload).
    telegram_chat_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_login: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Folder(Base):
    __tablename__ = "folders"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    owner_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id"), index=True)
    parent_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("folders.id"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class File(Base):
    __tablename__ = "files"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    owner_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id"), index=True)
    folder_id: Mapped[str | None] = mapped_column(String(32), ForeignKey("folders.id"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(255))
    mime: Mapped[str] = mapped_column(String(120), default="application/octet-stream")
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    status: Mapped[str] = mapped_column(String(16), default="uploading", index=True)  # uploading|ready|trashed
    starred: Mapped[bool] = mapped_column(Boolean, default=False)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    parts: Mapped[int] = mapped_column(Integer, default=0)
    thumb: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    trashed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class FilePart(Base):
    __tablename__ = "file_parts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    file_id: Mapped[str] = mapped_column(String(32), ForeignKey("files.id"), index=True)
    idx: Mapped[int] = mapped_column(Integer)
    ref: Mapped[int] = mapped_column(BigInteger)  # Telegram message id (or mock ref)
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    # Chat the part lives in. 0 = the shared storage channel, otherwise the id
    # of the private channel that belongs to the owner of the file.
    chat_id: Mapped[int] = mapped_column(BigInteger, default=0, index=True)


class UploadSession(Base):
    """A resumable upload. The client may stop at any time and continue later."""

    __tablename__ = "upload_sessions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    owner_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id"), index=True)
    file_id: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255))
    mime: Mapped[str] = mapped_column(String(120), default="application/octet-stream")
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    folder_id: Mapped[str | None] = mapped_column(String(32), ForeignKey("folders.id"), nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    chunk_size: Mapped[int] = mapped_column(BigInteger, default=0)
    segment_size: Mapped[int] = mapped_column(BigInteger, default=0)
    total_segments: Mapped[int] = mapped_column(Integer, default=0)
    total_chunks: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)  # active|done|aborted
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class UploadChunk(Base):
    """One stored part of an in-flight upload (survives a server restart)."""

    __tablename__ = "upload_chunks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(32), ForeignKey("upload_sessions.id"), index=True)
    idx: Mapped[int] = mapped_column(Integer)
    token: Mapped[str] = mapped_column(String(64))          # backend resume token
    size: Mapped[int] = mapped_column(BigInteger, default=0)  # bytes accepted so far
    blocks: Mapped[int] = mapped_column(Integer, default=0)   # blocks sent to the backend
    chunk_bytes: Mapped[int] = mapped_column(BigInteger, default=0)  # final size of this chunk
    done: Mapped[bool] = mapped_column(Boolean, default=False)
    ref: Mapped[int | None] = mapped_column(BigInteger, nullable=True)  # part ref once finalised
    __table_args__ = (UniqueConstraint("session_id", "idx", name="uq_upload_chunk"),)


class UploadSegment(Base):
    """Tracks which segments of an upload were already accepted (resume state)."""

    __tablename__ = "upload_segments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(32), ForeignKey("upload_sessions.id"), index=True)
    idx: Mapped[int] = mapped_column(Integer)
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    __table_args__ = (UniqueConstraint("session_id", "idx", name="uq_upload_segment"),)


class Share(Base):
    __tablename__ = "shares"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    file_id: Mapped[str] = mapped_column(String(32), ForeignKey("files.id"), index=True)
    owner_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)  # sha256(token)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    max_downloads: Mapped[int | None] = mapped_column(Integer, nullable=True)
    downloads: Mapped[int] = mapped_column(Integer, default=0)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(48))
    detail: Mapped[str] = mapped_column(Text, default="")
    ip: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)

"""Pydantic request/response schemas."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class RegisterIn(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=8, max_length=128)
    name: str = Field(default="", max_length=120)


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=128)


class PasswordChangeIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class UserOut(BaseModel):
    id: str
    email: str
    name: str
    is_admin: bool
    disabled: bool
    used_bytes: int
    max_upload_bytes: int | None
    created_at: datetime

    class Config:
        from_attributes = True


class TokenOut(BaseModel):
    token: str
    user: UserOut


class FolderOut(BaseModel):
    id: str
    name: str
    parent_id: str | None
    created_at: datetime

    class Config:
        from_attributes = True


class FolderIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    parent_id: str | None = None


class FolderPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    parent_id: str | None = None


class FileOut(BaseModel):
    id: str
    name: str
    mime: str
    size: int
    status: str
    folder_id: str | None
    starred: bool
    sha256: str | None
    parts: int
    thumb: bool
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class FileListOut(BaseModel):
    items: list[FileOut]
    total: int
    page: int
    page_size: int


class FilePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    starred: bool | None = None
    folder_id: str | None = None


class BatchIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=200)
    folder_id: str | None = None


class DedupeIn(BaseModel):
    sha256: str = Field(min_length=64, max_length=64)
    size: int = Field(ge=0)


class DedupeOut(BaseModel):
    duplicate: bool
    file_id: str | None = None
    file_name: str | None = None


class ShareIn(BaseModel):
    file_id: str
    expires_days: int | None = Field(default=None, ge=0, le=3650)
    password: str | None = Field(default=None, max_length=128)
    max_downloads: int | None = Field(default=None, ge=1, le=100000)


class ShareOut(BaseModel):
    id: str
    file_id: str
    file_name: str
    token: str
    expires_at: datetime | None
    has_password: bool
    max_downloads: int | None
    downloads: int
    revoked: bool
    created_at: datetime


class PublicShareOut(BaseModel):
    name: str
    mime: str
    size: int
    expires_at: datetime | None
    has_password: bool
    downloads: int


class ShareDownloadIn(BaseModel):
    password: str | None = None


class AdminUserPatch(BaseModel):
    disabled: bool | None = None
    is_admin: bool | None = None
    max_upload_gb: float | None = Field(default=None, ge=0, le=1024*100)


class UsageOut(BaseModel):
    used_bytes: int
    file_count: int
    trash_count: int
    share_count: int


class VerifyOut(BaseModel):
    ok: bool
    stored_sha256: str | None
    computed_sha256: str


class RebuildOut(BaseModel):
    scanned_parts: int
    created_files: int
    skipped_existing: int

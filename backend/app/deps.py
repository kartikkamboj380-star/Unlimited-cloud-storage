"""FastAPI dependency accessors."""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from .config import Settings
from .models import User
from .security import get_admin_user, get_current_user  # noqa: F401 (re-exported)
from .services.file_service import FileService
from .services.storage_base import StorageBackend
from .services.upload_service import UploadService


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_storage(request: Request) -> StorageBackend:
    return request.app.state.storage


def get_file_service(request: Request) -> FileService:
    return request.app.state.file_service


def get_upload_service(request: Request) -> UploadService:
    return request.app.state.upload_service


def get_db(request: Request) -> AsyncSession:
    """Fresh session per request; closed by the router helper."""
    return request.app.state.sessionmaker()


SettingsDep = Annotated[Settings, Depends(get_settings)]
StorageDep = Annotated[StorageBackend, Depends(get_storage)]
FilesDep = Annotated[FileService, Depends(get_file_service)]
UploadServiceDep = Annotated[UploadService, Depends(get_upload_service)]
UserDep = Annotated[User, Depends(get_current_user)]
AdminDep = Annotated[User, Depends(get_admin_user)]


class Db:
    """Context manager so routers always close the session (even on exceptions)."""

    def __init__(self, request: Request) -> None:
        self._session: AsyncSession = request.app.state.sessionmaker()

    async def __aenter__(self) -> AsyncSession:
        return self._session

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self._session.close()


async def require_storage_ready(storage: StorageDep) -> None:
    if storage.mode == "telegram":
        health = await storage.health()
        if not health.get("connected"):
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "Storage backend is offline. Check Telegram credentials in the deployment.",
            )

"""SkyVault application assembly."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import Settings
from .db import build_engine, build_sessionmaker, init_db
from .rate_limit import RateLimiter
from .routers import admin, auth, files, folders, public, shares
from .services.file_service import FileService
from .services.storage_base import StorageError
from .services.storage_telegram import build_storage

log = logging.getLogger("skyvault")

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
    "media-src 'self' blob:; connect-src 'self'; font-src 'self' data:; frame-src 'self' blob:; "
    "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self'"
)


async def _maintenance_loop(app: FastAPI) -> None:
    """Hourly housekeeping: purge expired trash, clean stale temp dirs."""
    settings: Settings = app.state.settings
    while True:
        try:
            await asyncio.sleep(3600)
            tmp_dir = settings.data_path / "tmp"
            if tmp_dir.exists():
                now = asyncio.get_event_loop().time()
                for child in tmp_dir.iterdir():
                    try:
                        if child.is_dir() and child.stat().st_mtime < now - 86400:
                            await asyncio.to_thread(_rm, child)
                    except OSError:
                        continue
            async with app.state.sessionmaker() as db:
                purged = await app.state.file_service.purge_expired_trash(
                    db, settings.trash_retention_days
                )
            if purged:
                log.info("Maintenance purged %d expired trashed files", purged)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("Maintenance cycle failed: %s", exc)


def _rm(path: Path) -> None:
    import shutil

    shutil.rmtree(path, ignore_errors=True)


async def _storage_supervisor(app: FastAPI) -> None:
    """Keep the storage backend connected.

    Telegram connections can drop (network blips, DC migration, a bot session
    revoked upstream). Instead of leaving the instance permanently degraded we
    retry the connection in the background until it succeeds.
    """
    while True:
        try:
            await asyncio.sleep(20)
            health = await app.state.storage.health()
            if health.get("connected"):
                if app.state.storage_error:
                    app.state.storage_error = None
                    log.info("Storage backend recovered")
                continue
            await app.state.storage.start()
            app.state.storage_error = None
            log.info("Storage backend reconnected successfully")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            app.state.storage_error = str(exc)
            log.warning("Storage reconnect attempt failed: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db(app.state.engine)
    app.state.storage_error = None
    try:
        await app.state.storage.start()
        log.info("Storage backend '%s' ready", app.state.storage.mode)
    except StorageError as exc:
        app.state.storage_error = str(exc)
        log.error("Storage backend unavailable: %s", exc)
    except Exception as exc:  # noqa: BLE001
        app.state.storage_error = str(exc)
        log.error("Storage backend failed to start: %s", exc)
    maint = asyncio.create_task(_maintenance_loop(app))
    supervisor = asyncio.create_task(_storage_supervisor(app))
    try:
        yield
    finally:
        maint.cancel()
        supervisor.cancel()
        for task in (maint, supervisor):
            try:
                await task
            except asyncio.CancelledError:
                pass
        await app.state.storage.stop()
        await app.state.engine.dispose()


def create_app() -> FastAPI:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    settings = Settings()
    settings.ensure_jwt_secret()

    app = FastAPI(
        title=settings.app_name,
        version=settings.version,
        description="Multi-user unlimited cloud storage backed by a private Telegram channel",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.storage_error = None
    app.state.engine = build_engine(settings.data_path / "app.db")
    app.state.sessionmaker = build_sessionmaker(app.state.engine)
    app.state.storage = build_storage(settings)
    app.state.file_service = FileService(app.state.storage, settings)
    app.state.limiter = RateLimiter()
    from .routers.files import TicketStore

    app.state.tickets = TicketStore()

    if settings.cors_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_list,
            allow_methods=["GET", "POST", "PATCH", "DELETE", "HEAD", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "Range"],
            expose_headers=["Content-Length", "Content-Range", "Accept-Ranges", "Content-Disposition"],
            max_age=600,
        )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if response.headers.get("content-type", "").startswith("text/html"):
            response.headers.setdefault("Content-Security-Policy", CSP)
        return response

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_request: Request, exc: StarletteHTTPException):
        return JSONResponse(
            {"detail": exc.detail},
            status_code=exc.status_code,
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(Exception)
    async def unexpected_error(_request: Request, exc: Exception):
        log.exception("Unhandled error: %s", exc)
        return JSONResponse(
            {"detail": "Internal server error"}, status_code=status.HTTP_500_INTERNAL_SERVER_ERROR
        )

    for router in (auth.router, files.router, folders.router, shares.router, public.router, admin.router):
        app.include_router(router, prefix="/api")

    @app.get("/api/health", include_in_schema=False)
    async def health():
        try:
            storage_health = await app.state.storage.health()
        except Exception as exc:  # noqa: BLE001
            storage_health = {"mode": "unknown", "connected": False, "detail": str(exc)}
        return {
            "status": "ok" if storage_health.get("connected") else "degraded",
            "version": settings.version,
            "storage": storage_health,
            "storage_error": app.state.storage_error,
            "registration_enabled": settings.registration_enabled,
        }

    _mount_frontend(app, settings)
    return app


def _mount_frontend(app: FastAPI, settings: Settings) -> None:
    if not settings.serve_frontend:
        return
    dist = (
        Path(settings.frontend_dist)
        if settings.frontend_dist
        else Path(__file__).resolve().parents[2] / "frontend" / "dist"
    )
    if not (dist / "index.html").exists():
        log.info("Frontend build not found at %s; serving API only", dist)
        return

    assets = dist / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str):
        if full_path.startswith("api"):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        candidate = (dist / full_path).resolve()
        if full_path and candidate.is_file() and str(candidate).startswith(str(dist.resolve())):
            return FileResponse(candidate)
        return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})


app = create_app()

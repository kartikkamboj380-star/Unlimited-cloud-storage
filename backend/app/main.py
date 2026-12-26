"""SkyVault application assembly."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import Settings
from .db import build_engine, build_sessionmaker, init_db
from .rate_limit import RateLimiter
from .routers import admin, auth, direct, files, folders, public, shares, uploads
from .services.file_service import FileService
from .services.storage_base import StorageError
from .services.storage_telegram import build_storage
from .services.upload_service import UploadService
from .traffic import TrafficMeter, TrafficMiddleware

log = logging.getLogger("skyvault")

CSP_BASE = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
    "media-src 'self' blob:; connect-src 'self'; font-src 'self' data:; frame-src 'self' blob:; "
    "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self'"
)

# Third party origins that are only allowed when the matching login method is
# enabled. Nothing is added to the policy unless the feature is configured.
GOOGLE_ORIGINS = ("https://accounts.google.com",)
TELEGRAM_ORIGINS = ("https://telegram.org",)


# The direct mode talks to Telegram from the browser over MTProto. The
# library uses the WebSocket addresses of Telegram ("pluto.web.telegram.org"
# and its siblings) - without them in `connect-src` the browser would block
# every connection of the direct mode.
TELEGRAM_WEBSOCKET_HOSTS = ["wss://*.web.telegram.org"]


def build_csp(settings: Settings) -> str:
    script = ["'self'"]
    style = ["'self'"]
    img = ["'self'", "data:", "blob:"]
    connect = ["'self'", *TELEGRAM_WEBSOCKET_HOSTS]
    frame = ["'self'", "blob:"]
    if settings.google_login_enabled:
        script.append("https://accounts.google.com")
        frame.append("https://accounts.google.com")
        connect.append("https://accounts.google.com")
        img.append("https://lh3.googleusercontent.com")
    if settings.telegram_login_enabled:
        script.append("https://telegram.org")
        frame.append("https://telegram.org")
        img.append("https://telegram.org")
    return (
        "default-src 'self'; "
        f"script-src {' '.join(script)}; "
        f"style-src {' '.join(style)}; "
        f"img-src {' '.join(img)}; "
        "media-src 'self' blob:; "
        f"connect-src {' '.join(connect)}; "
        "font-src 'self' data:; "
        f"frame-src {' '.join(frame)}; "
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
                stale = await app.state.upload_service.purge_stale(db)
            if purged:
                log.info("Maintenance purged %d expired trashed files", purged)
            if stale:
                log.info("Maintenance dropped %d abandoned upload sessions", stale)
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
    app.state.upload_service = UploadService(app.state.storage, settings)
    app.state.limiter = RateLimiter()
    app.state.traffic = TrafficMeter()
    from .routers.files import TicketStore

    app.state.tickets = TicketStore()
    # the meter sits outside the router, so it sees the real body bytes of
    # every request - including the streamed downloads
    app.add_middleware(TrafficMiddleware, meter=app.state.traffic)

    if settings.cors_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_list,
            allow_methods=["GET", "POST", "PATCH", "DELETE", "HEAD", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "Range", "X-HTTP-Method-Override"],
            expose_headers=["Content-Length", "Content-Range", "Accept-Ranges", "Content-Disposition"],
            max_age=600,
        )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        response.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        response.headers.setdefault("X-DNS-Prefetch-Control", "off")
        if request.url.scheme == "https" or settings.public_base_url.startswith("https"):
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        if response.headers.get("content-type", "").startswith("text/html"):
            response.headers.setdefault("Content-Security-Policy", build_csp(settings))
        return response

    # The `HttpURLConnection` of Java only knows a fixed list of methods and
    # refuses PATCH with "Invalid HTTP method: PATCH", so a native client that
    # wants to patch sends the request as POST and names the method it meant in
    # this header. Only the three methods the API really exposes are accepted,
    # and only under /api/, so a request cannot be turned into something the
    # server would not have routed on its own.
    overridable = {"PATCH", "PUT", "DELETE"}

    @app.middleware("http")
    async def method_override(request: Request, call_next):
        wanted = request.headers.get("x-http-method-override", "").strip().upper()
        if (
            request.method == "POST"
            and wanted in overridable
            and request.url.path.startswith("/api/")
        ):
            request.scope["method"] = wanted
        return await call_next(request)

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

    from .services.upload_service import UploadError

    @app.exception_handler(UploadError)
    async def upload_error(_request: Request, exc: UploadError):
        payload = dict(exc.payload or {})
        payload["detail"] = str(exc)
        return JSONResponse(payload, status_code=exc.status_code)

    for router in (
        auth.router,
        files.router,
        folders.router,
        shares.router,
        public.router,
        admin.router,
        uploads.router,
        direct.router,
    ):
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

    @app.get("/api/metrics", include_in_schema=False)
    async def metrics():
        """Prometheus style metrics (no secrets, no user data)."""
        from sqlalchemy import func, select

        from .models import File, Share, UploadSession, User

        async with app.state.sessionmaker() as db:
            users = int((await db.execute(select(func.count()).select_from(User))).scalar_one())
            files = int(
                (await db.execute(select(func.count()).select_from(File))).scalar_one()
            )
            stored = int(
                (
                    await db.execute(
                        select(func.coalesce(func.sum(File.size), 0)).where(
                            File.status.in_(("ready", "trashed"))
                        )
                    )
                ).scalar_one()
            )
            shares = int((await db.execute(select(func.count()).select_from(Share))).scalar_one())
            pending = int(
                (
                    await db.execute(
                        select(func.count()).select_from(UploadSession).where(
                            UploadSession.status == "active"
                        )
                    )
                ).scalar_one()
            )
        lines = [
            "# HELP skyvault_users Registered accounts",
            "# TYPE skyvault_users gauge",
            f"skyvault_users {users}",
            "# HELP skyvault_files Stored file records",
            "# TYPE skyvault_files gauge",
            f"skyvault_files {files}",
            "# HELP skyvault_stored_bytes Bytes referenced by the storage layer",
            "# TYPE skyvault_stored_bytes gauge",
            f"skyvault_stored_bytes {stored}",
            "# HELP skyvault_shares Share links",
            "# TYPE skyvault_shares gauge",
            f"skyvault_shares {shares}",
            "# HELP skyvault_pending_uploads Active upload sessions",
            "# TYPE skyvault_pending_uploads gauge",
            f"skyvault_pending_uploads {pending}",
            f"skyvault_build_info{{version=\"{settings.version}\"}} 1",
        ]
        return Response("\n".join(lines) + "\n", media_type="text/plain; version=0.0.4")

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

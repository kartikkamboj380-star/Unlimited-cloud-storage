"""Shared pytest fixtures: app instances with MockStorage backend and temp data dirs."""
from __future__ import annotations

import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

BACKEND_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture()
def data_dir(tmp_path: Path) -> Path:
    return tmp_path


@pytest.fixture()
def app_factory(data_dir: Path):
    """Create a fresh app instance bound to a temp data dir (mock storage)."""

    def _make(**overrides):
        # reset every setting-related env var so tests never leak configuration
        env_defaults = {
            "TELEGRAM_MOCK": "1",
            "DATA_DIR": str(data_dir),
            "JWT_SECRET": "test-secret-key-for-ci-only-0123456789",
            "PART_SIZE_MB": "512",
            "SEGMENT_SIZE_MB": "32",
            "MAX_FILE_SIZE_GB": "20",
            "REGISTRATION_ENABLED": "true",
            "TRASH_RETENTION_DAYS": "30",
        }
        for prefix in (
            "TELEGRAM_API_ID", "TELEGRAM_API_HASH", "TELEGRAM_SESSION", "TELEGRAM_CHANNEL_ID",
            "ADMIN_EMAILS", "CORS_ORIGINS", "FRONTEND_DIST", "SERVE_FRONTEND",
            "GOOGLE_CLIENT_ID", "GOOGLE_ALLOWED_DOMAINS", "TELEGRAM_BOT_TOKEN", "TELEGRAM_BOT_NAME",
        ):
            os.environ.pop(prefix, None)
        for key, value in env_defaults.items():
            os.environ[key] = value
        for key, value in overrides.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        # NOTE: the app modules are intentionally *not* removed from
        # sys.modules - reloading them would create duplicate class objects
        # (StorageError & co) and make identity based assertions flaky.
        # create_app() reads the environment on every call, so resetting the
        # environment is enough to isolate the tests.
        if str(BACKEND_DIR) not in sys.path:
            sys.path.insert(0, str(BACKEND_DIR))
        from app.main import create_app

        return create_app()

    return _make


@asynccontextmanager
async def make_client(app):
    """AsyncClient wired to `app`, with its lifespan (DB init) executed."""
    transport = ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=transport, base_url="http://testserver") as c:
            yield c


@pytest_asyncio.fixture()
async def client(app_factory):
    async with make_client(app_factory()) as c:
        yield c


async def register(client, email="owner@example.com", password="strongpass1", **share_kwargs):
    r = await client.post(
        "/api/auth/register", json={"email": email, "password": password, "name": "Owner", **share_kwargs}
    )
    assert r.status_code == 201, r.text
    token = r.json()["token"]
    client.headers["Authorization"] = f"Bearer {token}"
    return r.json()["user"]


@pytest_asyncio.fixture()
async def auth_client(app_factory):
    async with make_client(app_factory()) as c:
        await register(c)
        yield c


@pytest_asyncio.fixture()
async def auth_env(app_factory):
    """Client + the underlying app (for direct DB access in tests)."""
    app = app_factory()
    async with make_client(app) as c:
        await register(c)
        yield c, app

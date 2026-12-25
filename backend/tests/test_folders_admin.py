"""Tests for folders, admin surface and disaster-recovery rebuild."""
from __future__ import annotations

import hashlib

import pytest
from sqlalchemy import delete

from .conftest import make_client, register

pytestmark = pytest.mark.asyncio


async def test_folder_lifecycle(auth_client):
    r = await auth_client.post("/api/folders", json={"name": "Photos"})
    assert r.status_code == 201
    folder = r.json()
    assert folder["parent_id"] is None

    r = await auth_client.post("/api/folders", json={"name": "2024", "parent_id": folder["id"]})
    sub = r.json()
    assert sub["parent_id"] == folder["id"]

    r = await auth_client.get("/api/folders")
    assert len(r.json()) == 2

    r = await auth_client.patch(f"/api/folders/{folder['id']}", json={"name": "Pictures"})
    assert r.json()["name"] == "Pictures"

    # moving a folder into its own subtree must fail
    r = await auth_client.patch(f"/api/folders/{folder['id']}", json={"parent_id": sub["id"]})
    assert r.status_code == 400

    # upload into folder, then delete folder -> file goes to trash, never hard-deleted
    r = await auth_client.post(
        f"/api/files/upload?name=pic.jpg&size=5&mime=image/jpeg&folderId={folder['id']}", content=b"JPGxx"
    )
    assert r.status_code == 201
    r = await auth_client.delete(f"/api/folders/{folder['id']}")
    assert r.status_code == 204
    r = await auth_client.get("/api/folders")
    assert len(r.json()) == 0
    r = await auth_client.get("/api/files", params={"trashed": "true"})
    assert r.json()["total"] == 1


async def test_folder_ownership_enforced(app_factory):
    async with make_client(app_factory()) as c:
        await register(c, "f1x@example.com")
        r = await c.post("/api/folders", json={"name": "Mine"})
        folder_id = r.json()["id"]
        r2 = await c.post("/api/auth/register", json={"email": "f2x@example.com", "password": "strongpass1"})
        c.headers["Authorization"] = f"Bearer {r2.json()['token']}"
        r = await c.patch(f"/api/folders/{folder_id}", json={"name": "Stolen"})
        assert r.status_code == 404
        r = await c.delete(f"/api/folders/{folder_id}")
        assert r.status_code == 404


async def test_admin_routes(auth_client):
    r = await auth_client.get("/api/admin/stats")
    assert r.status_code == 200
    assert "users" in r.json()
    r = await auth_client.get("/api/admin/users")
    assert r.status_code == 200
    assert len(r.json()) >= 1


async def test_admin_requires_admin(app_factory):
    async with make_client(app_factory()) as c:
        await register(c, "adm@example.com")
        r = await c.post("/api/auth/register", json={"email": "usr@example.com", "password": "strongpass1"})
        user_token = r.json()["token"]
        c.headers["Authorization"] = f"Bearer {user_token}"
        r = await c.get("/api/admin/users")
        assert r.status_code == 403


async def test_rebuild_recreates_files_from_channel(app_factory):
    """Delete DB rows, then rebuild from channel captions (disaster recovery)."""
    async with make_client(app_factory(PART_SIZE_MB="1")) as c:
        await register(c, "adm@example.com")
        payload = b"R" * (2 * 1024 * 1024 + 7)
        r = await c.post(f"/api/files/upload?name=recover.bin&size={len(payload)}", content=payload)
        fid = r.json()["id"]
        assert r.json()["parts"] == 3

        # wipe the DB rows but keep the mock channel data
        app = c._transport.app
        async with app.state.sessionmaker() as db:
            from app.models import File, FilePart

            await db.execute(delete(FilePart))
            await db.execute(delete(File))
            await db.commit()

        r = await c.get("/api/files")
        assert r.json()["total"] == 0

        r = await c.post("/api/admin/rebuild")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["scanned_parts"] == 3
        assert body["created_files"] == 1

        r = await c.get("/api/files")
        assert r.json()["total"] == 1
        item = r.json()["items"][0]
        assert item["id"] == fid
        assert item["name"] == "recover.bin"
        assert item["size"] == len(payload)

        # the file must still be downloadable after rebuild
        r = await c.get(f"/api/files/{fid}/download")
        assert r.status_code == 200
        assert hashlib.sha256(r.content).hexdigest() == hashlib.sha256(payload).hexdigest()


async def test_unsafe_serving(auth_client):
    """HTML content must never be served as text/html (stored-XSS protection)."""
    r = await auth_client.post(
        "/api/files/upload?name=evil.html&size=25&mime=text/html",
        content=b"<script>alert(1)</script>",
    )
    assert r.status_code == 201, r.text
    fid = r.json()["id"]
    r = await auth_client.get(f"/api/files/{fid}/download", params={"inline": "1"})
    assert r.headers["content-type"].startswith("text/plain")


async def test_svg_serving_neutralized(auth_client):
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    r = await auth_client.post(
        f"/api/files/upload?name=evil.svg&size={len(svg)}&mime=image%2Fsvg%2Bxml", content=svg
    )
    assert r.status_code == 201
    fid = r.json()["id"]
    r = await auth_client.get(f"/api/files/{fid}/download", params={"inline": "1"})
    assert r.headers["content-type"] == "application/octet-stream"


async def test_maintenance_purge(app_factory):
    from datetime import timedelta

    async with make_client(app_factory(TRASH_RETENTION_DAYS="0")) as c:
        await register(c, "purge@example.com")
        payload = b"to be purged"
        r = await c.post(f"/api/files/upload?name=p.txt&size={len(payload)}", content=payload)
        fid = r.json()["id"]
        await c.post(f"/api/files/{fid}/trash")

        # force-expire the trash timestamp, then run the purge directly
        app = c._transport.app
        async with app.state.sessionmaker() as db:
            from app.models import File, utcnow

            row = await db.get(File, fid)
            row.trashed_at = utcnow() - timedelta(days=1)
            await db.commit()
        async with app.state.sessionmaker() as db:
            purged = await app.state.file_service.purge_expired_trash(db, 0)
            assert purged == 1
        r = await c.get("/api/files", params={"trashed": "true"})
        assert r.json()["total"] == 0
        # storage must be freed too
        r = await c.get("/api/auth/me/usage")
        assert r.json()["used_bytes"] == 0

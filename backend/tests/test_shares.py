"""Tests for share links and the public download surface."""
from __future__ import annotations

import hashlib
from datetime import timedelta

import pytest
from sqlalchemy import update

pytestmark = pytest.mark.asyncio


async def _setup(auth_client):
    payload = b"shared file content" * 100
    r = await auth_client.post(f"/api/files/upload?name=shared.txt&size={len(payload)}", content=payload)
    fid = r.json()["id"]
    r = await auth_client.post("/api/shares", json={"file_id": fid})
    assert r.status_code == 201
    return payload, fid, r.json()["token"]


async def test_public_share_roundtrip(auth_client):
    payload, fid, token = await _setup(auth_client)
    client = auth_client
    client.headers.pop("Authorization")
    r = await client.get(f"/api/public/shares/{token}")
    assert r.status_code == 200
    meta = r.json()
    assert meta["name"] == "shared.txt"
    assert meta["has_password"] is False
    r = await client.post(f"/api/public/shares/{token}/download")
    assert hashlib.sha256(r.content).hexdigest() == hashlib.sha256(payload).hexdigest()


async def test_invalid_token_404(client):
    r = await client.get("/api/public/shares/not-a-real-token")
    assert r.status_code == 404


async def test_password_protected_share(auth_client):
    payload = b"secret share"
    r = await auth_client.post(f"/api/files/upload?name=s.txt&size={len(payload)}", content=payload)
    fid = r.json()["id"]
    r = await auth_client.post("/api/shares", json={"file_id": fid, "password": "linkpw123"})
    token = r.json()["token"]
    r = await auth_client.get(f"/api/public/shares/{token}")
    assert r.json()["has_password"] is True
    r = await auth_client.post(f"/api/public/shares/{token}/download", json={"password": "wrong"})
    assert r.status_code == 403
    r = await auth_client.post(f"/api/public/shares/{token}/download", json={"password": "linkpw123"})
    assert r.status_code == 200


async def test_share_revocation(auth_client):
    payload, fid, token = await _setup(auth_client)
    shares = (await auth_client.get("/api/shares")).json()
    share_id = shares[0]["id"]
    r = await auth_client.delete(f"/api/shares/{share_id}")
    assert r.status_code == 204
    auth_client.headers.pop("Authorization")
    r = await auth_client.post(f"/api/public/shares/{token}/download")
    assert r.status_code == 404


async def test_share_max_downloads(auth_client):
    payload, fid, token = await _setup(auth_client)
    shares = (await auth_client.get("/api/shares")).json()
    await auth_client.delete(f"/api/shares/{shares[0]['id']}")
    r = await auth_client.post("/api/shares", json={"file_id": fid, "max_downloads": 1})
    token = r.json()["token"]
    auth_client.headers.pop("Authorization")
    r = await auth_client.post(f"/api/public/shares/{token}/download")
    assert r.status_code == 200
    r = await auth_client.post(f"/api/public/shares/{token}/download")
    assert r.status_code == 410


async def test_share_of_trashed_file_blocked(auth_client):
    payload, fid, token = await _setup(auth_client)
    await auth_client.post(f"/api/files/{fid}/trash")
    r = await auth_client.post(f"/api/public/shares/{token}/download")
    assert r.status_code == 404


async def test_share_expiry(auth_env):
    client, app = auth_env
    payload, fid, token = await _setup(client)
    async with app.state.sessionmaker() as db:
        from app.models import Share, utcnow

        await db.execute(
            update(Share)
            .where(Share.token_hash == hashlib.sha256(token.encode()).hexdigest())
            .values(expires_at=utcnow() - timedelta(days=1))
        )
        await db.commit()
    client.headers.pop("Authorization")
    r = await client.post(f"/api/public/shares/{token}/download")
    assert r.status_code == 410


async def test_public_share_range(auth_client):
    payload, fid, token = await _setup(auth_client)
    auth_client.headers.pop("Authorization")
    r = await auth_client.post(f"/api/public/shares/{token}/download", headers={"Range": "bytes=0-9"})
    assert r.status_code == 206
    assert r.content == payload[:10]

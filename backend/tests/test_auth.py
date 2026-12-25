"""Integration tests for the auth and account surface."""
from __future__ import annotations

import pytest

from .conftest import make_client, register

pytestmark = pytest.mark.asyncio


async def test_health_endpoint(client):
    r = await client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["storage"]["mode"] == "mock"
    assert body["storage"]["connected"] is True


async def test_register_login_me(client):
    r = await client.post(
        "/api/auth/register", json={"email": "User@Example.com ", "password": "strongpass1", "name": "User One"}
    )
    assert r.status_code == 201
    user = r.json()["user"]
    assert user["email"] == "user@example.com"  # normalized lowercase
    assert user["is_admin"] is True  # first user becomes admin
    token = r.json()["token"]

    r = await client.post("/api/auth/login", json={"email": "user@example.com", "password": "strongpass1"})
    assert r.status_code == 200
    assert r.json()["token"]

    client.headers["Authorization"] = f"Bearer {token}"
    r = await client.get("/api/auth/me")
    assert r.status_code == 200
    assert r.json()["email"] == "user@example.com"

    r = await client.get("/api/auth/me/usage")
    assert r.status_code == 200
    assert r.json()["used_bytes"] == 0


async def test_register_validation(client):
    r = await client.post("/api/auth/register", json={"email": "not-an-email", "password": "strongpass1"})
    assert r.status_code == 400
    r = await client.post("/api/auth/register", json={"email": "a@b.co", "password": "short"})
    assert r.status_code == 422


async def test_duplicate_register_conflict(client):
    await client.post("/api/auth/register", json={"email": "dup@example.com", "password": "strongpass1"})
    r = await client.post("/api/auth/register", json={"email": "dup@example.com", "password": "otherpass1"})
    assert r.status_code == 409


async def test_login_wrong_password(client):
    await client.post("/api/auth/register", json={"email": "wrong@example.com", "password": "strongpass1"})
    r = await client.post("/api/auth/login", json={"email": "wrong@example.com", "password": "badpassword"})
    assert r.status_code == 401


async def test_login_lockout_after_burst(client):
    await client.post("/api/auth/register", json={"email": "lock@example.com", "password": "strongpass1"})
    for _ in range(5):
        r = await client.post("/api/auth/login", json={"email": "lock@example.com", "password": "badpassword"})
        assert r.status_code == 401
    r = await client.post("/api/auth/login", json={"email": "lock@example.com", "password": "badpassword"})
    assert r.status_code == 429


async def test_password_change(client):
    r = await client.post("/api/auth/register", json={"email": "pw@example.com", "password": "oldpassword1"})
    token = r.json()["token"]
    client.headers["Authorization"] = f"Bearer {token}"
    r = await client.patch(
        "/api/auth/me", json={"current_password": "oldpassword1", "new_password": "newpassword1"}
    )
    assert r.status_code == 200
    client.headers.pop("Authorization")
    r = await client.post("/api/auth/login", json={"email": "pw@example.com", "password": "newpassword1"})
    assert r.status_code == 200


async def test_registration_disabled(app_factory):
    async with make_client(app_factory(REGISTRATION_ENABLED="false")) as c:
        r = await c.post("/api/auth/register", json={"email": "x@example.com", "password": "strongpass1"})
        assert r.status_code == 403


async def test_disabled_account_rejected(app_factory):
    async with make_client(app_factory()) as c:
        r = await register(c, "adm@example.com")
        assert r["is_admin"] is True
        r = await c.post("/api/auth/register", json={"email": "victim@example.com", "password": "strongpass1"})
        victim_token = r.json()["token"]
        users = (await c.get("/api/admin/users")).json()
        victim_id = next(u["id"] for u in users if u["email"] == "victim@example.com")
        r = await c.patch(f"/api/admin/users/{victim_id}", json={"disabled": True})
        assert r.status_code == 200
        c.headers["Authorization"] = f"Bearer {victim_token}"
        r = await c.get("/api/files")
        assert r.status_code == 403


async def test_missing_token_unauthorized(client):
    r = await client.get("/api/files")
    assert r.status_code == 401

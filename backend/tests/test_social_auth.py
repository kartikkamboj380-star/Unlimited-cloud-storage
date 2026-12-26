"""Tests for the optional social login providers (Google, Telegram)."""
from __future__ import annotations

import hashlib
import hmac
import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from .conftest import make_client

pytestmark = pytest.mark.asyncio

GOOGLE_CLIENT_ID = "1234567890-abc.apps.googleusercontent.com"
BOT_TOKEN = "123456:TESTTOKEN"


def _google_token(claims: dict | None = None) -> tuple[str, object]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = int(time.time())
    payload = {
        "iss": "https://accounts.google.com",
        "aud": GOOGLE_CLIENT_ID,
        "sub": "google-sub-123",
        "email": "person@example.com",
        "email_verified": True,
        "name": "Test Person",
        "picture": "https://lh3.googleusercontent.com/a/avatar",
        "iat": now,
        "exp": now + 3600,
    }
    if claims:
        payload.update(claims)
    token = jwt.encode(payload, key, algorithm="RS256")
    return token, key.public_key()


def _patch_jwks(monkeypatch, public_key) -> None:
    from app.services import social_auth

    class FakeSigningKey:
        def __init__(self, key) -> None:
            self.key = key

    class FakeJWKClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def get_signing_key_from_jwt(self, token):
            return FakeSigningKey(public_key)

    monkeypatch.setattr(social_auth, "_jwks", lambda: FakeJWKClient())


def _telegram_payload(bot_token: str = BOT_TOKEN, **overrides) -> dict:
    data = {
        "id": 424242,
        "first_name": "Telegram",
        "last_name": "User",
        "username": "tguser",
        "auth_date": int(time.time()),
    }
    data.update(overrides)
    check = {k: v for k, v in data.items() if k != "hash" and v not in (None, "")}
    data_check = "\n".join(f"{k}={check[k]}" for k in sorted(check))
    secret = hashlib.sha256(bot_token.encode()).digest()
    data["hash"] = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
    return data


async def test_google_signin_creates_and_reuses_the_account(app_factory, monkeypatch):
    token, public_key = _google_token()
    _patch_jwks(monkeypatch, public_key)
    async with make_client(app_factory(GOOGLE_CLIENT_ID=GOOGLE_CLIENT_ID)) as c:
        r = await c.post("/api/auth/google", json={"credential": token})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["user"]["email"] == "person@example.com"
        assert body["user"]["provider"] == "google"
        assert body["user"]["email_verified"] is True
        first_id = body["user"]["id"]

        # signing in again must return the same account
        r = await c.post("/api/auth/google", json={"credential": token})
        assert r.status_code == 200
        assert r.json()["user"]["id"] == first_id


async def test_google_signin_rejects_a_foreign_audience(app_factory, monkeypatch):
    token, public_key = _google_token({"aud": "someone-else.apps.googleusercontent.com"})
    _patch_jwks(monkeypatch, public_key)
    async with make_client(app_factory(GOOGLE_CLIENT_ID=GOOGLE_CLIENT_ID)) as c:
        r = await c.post("/api/auth/google", json={"credential": token})
        assert r.status_code == 401


async def test_google_signin_rejects_unverified_email(app_factory, monkeypatch):
    token, public_key = _google_token({"email_verified": False})
    _patch_jwks(monkeypatch, public_key)
    async with make_client(app_factory(GOOGLE_CLIENT_ID=GOOGLE_CLIENT_ID)) as c:
        r = await c.post("/api/auth/google", json={"credential": token})
        assert r.status_code == 401


async def test_google_signin_is_disabled_without_configuration(app_factory):
    async with make_client(app_factory()) as c:
        r = await c.post("/api/auth/google", json={"credential": "x" * 40})
        assert r.status_code == 404


async def test_telegram_signin_creates_and_reuses_the_account(app_factory):
    async with make_client(app_factory(TELEGRAM_BOT_TOKEN=BOT_TOKEN, TELEGRAM_BOT_NAME="skyvaultbot")) as c:
        payload = _telegram_payload()
        r = await c.post("/api/auth/telegram", json=payload)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["user"]["provider"] == "telegram"
        assert body["user"]["name"] == "Telegram User"
        assert body["user"]["email"].startswith("tg-424242@")

        r = await c.post("/api/auth/telegram", json=payload)
        assert r.status_code == 200
        assert r.json()["user"]["id"] == body["user"]["id"]


async def test_telegram_signin_rejects_a_wrong_signature(app_factory):
    async with make_client(app_factory(TELEGRAM_BOT_TOKEN=BOT_TOKEN, TELEGRAM_BOT_NAME="skyvaultbot")) as c:
        payload = _telegram_payload()
        payload["hash"] = "0" * 64
        r = await c.post("/api/auth/telegram", json=payload)
        assert r.status_code == 401


async def test_telegram_signin_rejects_a_tampered_name(app_factory):
    async with make_client(app_factory(TELEGRAM_BOT_TOKEN=BOT_TOKEN, TELEGRAM_BOT_NAME="skyvaultbot")) as c:
        payload = _telegram_payload()
        payload["first_name"] = "Mallory"
        r = await c.post("/api/auth/telegram", json=payload)
        assert r.status_code == 401


async def test_telegram_signin_rejects_an_old_payload(app_factory):
    async with make_client(app_factory(TELEGRAM_BOT_TOKEN=BOT_TOKEN, TELEGRAM_BOT_NAME="skyvaultbot")) as c:
        payload = _telegram_payload(auth_date=int(time.time()) - 10 * 86400)
        r = await c.post("/api/auth/telegram", json=payload)
        assert r.status_code == 401


async def test_social_login_can_be_linked_to_a_password_account(app_factory, monkeypatch):
    token, public_key = _google_token()
    _patch_jwks(monkeypatch, public_key)
    async with make_client(app_factory(GOOGLE_CLIENT_ID=GOOGLE_CLIENT_ID)) as c:
        r = await c.post(
            "/api/auth/register",
            json={"email": "person@example.com", "password": "strongpass1"},
        )
        assert r.status_code == 201
        original_id = r.json()["user"]["id"]

        r = await c.post("/api/auth/google", json={"credential": token})
        assert r.status_code == 200
        assert r.json()["user"]["id"] == original_id
        assert r.json()["user"]["provider"] == "google"


async def test_auth_config_advertises_the_enabled_providers(app_factory):
    async with make_client(
        app_factory(GOOGLE_CLIENT_ID=GOOGLE_CLIENT_ID, TELEGRAM_BOT_TOKEN=BOT_TOKEN, TELEGRAM_BOT_NAME="skyvaultbot")
    ) as c:
        r = await c.get("/api/auth/config")
        assert r.status_code == 200
        body = r.json()
        assert body["google_login"] is True
        assert body["google_client_id"] == GOOGLE_CLIENT_ID
        assert body["telegram_login"] is True
        assert body["telegram_bot_name"] == "skyvaultbot"
        assert body["max_file_size"] > 0
        assert body["segment_size"] > 0
        # the bot token must never be exposed
        assert BOT_TOKEN not in json.dumps(body)

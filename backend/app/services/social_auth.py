"""Verification of third party identity tokens (Google ID token, Telegram Login).

Both providers are optional: when they are not configured the corresponding
endpoints stay disabled and the app falls back to email + password.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import time
from dataclasses import dataclass

import jwt
from jwt import PyJWKClient

from ..config import Settings

log = logging.getLogger("skyvault.social")

GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = ("accounts.google.com", "https://accounts.google.com")
TELEGRAM_AUTH_MAX_AGE = 86400  # a login payload is valid for one day

_jwk_client: PyJWKClient | None = None
_jwk_client_url: str | None = None


class SocialAuthError(Exception):
    """The identity token could not be verified."""


@dataclass
class SocialIdentity:
    provider: str
    provider_id: str
    email: str | None
    name: str
    avatar_url: str | None
    email_verified: bool


def _jwks() -> PyJWKClient:
    global _jwk_client, _jwk_client_url
    if _jwk_client is None or _jwk_client_url != GOOGLE_JWKS_URL:
        _jwk_client = PyJWKClient(GOOGLE_JWKS_URL, cache_keys=True, lifespan=300)
        _jwk_client_url = GOOGLE_JWKS_URL
    return _jwk_client


def verify_google_token(settings: Settings, credential: str) -> SocialIdentity:
    """Verify a Google ID token (RS256) and return the identity it carries."""
    if not settings.google_client_id:
        raise SocialAuthError("Google sign-in is not enabled")
    try:
        signing_key = _jwks().get_signing_key_from_jwt(credential)
    except Exception as exc:  # noqa: BLE001
        raise SocialAuthError("Could not verify the Google token") from exc
    try:
        claims = jwt.decode(
            credential,
            signing_key.key,
            algorithms=["RS256"],
            audience=settings.google_client_id,
            issuer=list(GOOGLE_ISSUERS),
            leeway=30,
            options={"require": ["exp", "iat", "sub"]},
        )
    except jwt.PyJWTError as exc:
        raise SocialAuthError("Invalid Google token") from exc
    email = str(claims.get("email") or "").strip().lower()
    if not email:
        raise SocialAuthError("Google account has no email address")
    if not claims.get("email_verified"):
        raise SocialAuthError("Google account email is not verified")
    allowed = settings.google_domain_set()
    if allowed and email.split("@")[-1] not in allowed:
        raise SocialAuthError("This Google account is not allowed to sign in")
    name = str(claims.get("name") or email.split("@")[0])[:120]
    picture = claims.get("picture")
    return SocialIdentity(
        provider="google",
        provider_id=str(claims["sub"]),
        email=email,
        name=name,
        avatar_url=str(picture)[:512] if picture else None,
        email_verified=True,
    )


def verify_telegram_login(settings: Settings, payload: dict) -> SocialIdentity:
    """Verify the Telegram Login Widget payload (HMAC-SHA256 over the bot token)."""
    if not settings.telegram_bot_token:
        raise SocialAuthError("Telegram login is not enabled")
    raw_hash = str(payload.get("hash") or "")
    auth_date = int(payload.get("auth_date") or 0)
    telegram_id = str(payload.get("id") or "")
    if not raw_hash or not telegram_id or not auth_date:
        raise SocialAuthError("Incomplete Telegram login payload")
    if abs(int(time.time()) - auth_date) > TELEGRAM_AUTH_MAX_AGE:
        raise SocialAuthError("Telegram login payload expired")
    check = {k: v for k, v in payload.items() if k != "hash" and v not in (None, "")}
    data_check_string = "\n".join(f"{k}={check[k]}" for k in sorted(check))
    secret = hashlib.sha256(settings.telegram_bot_token.encode()).digest()
    computed = hmac.new(secret, data_check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(computed, raw_hash):
        raise SocialAuthError("Telegram login signature mismatch")
    name = " ".join(
        part for part in (payload.get("first_name"), payload.get("last_name")) if part
    ).strip()
    if not name:
        name = str(payload.get("username") or f"Telegram {telegram_id}")
    return SocialIdentity(
        provider="telegram",
        provider_id=telegram_id,
        email=None,
        name=name[:120],
        avatar_url=str(payload.get("photo_url"))[:512] if payload.get("photo_url") else None,
        email_verified=False,
    )


def telegram_email(telegram_id: str) -> str:
    """Synthetic mailbox for accounts that sign in with Telegram."""
    return f"tg-{telegram_id}@users.telegram.skyvault"

"""Authentication & account routes (password, Google, Telegram)."""
from __future__ import annotations

import logging
import secrets

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import func, select

from ..deps import Db, SettingsDep, UserDep
from ..models import File, Share, User, utcnow
from ..schemas import (
    AuthConfigOut,
    GoogleLoginIn,
    LoginIn,
    PasswordChangeIn,
    RegisterIn,
    TelegramLoginIn,
    TokenOut,
    UsageOut,
    UserOut,
)
from ..security import client_ip, create_token, hash_password, verify_password
from ..services.social_auth import (
    SocialAuthError,
    SocialIdentity,
    telegram_email,
    verify_google_token,
    verify_telegram_login,
)
from ..utils import audit, sanitize_name, valid_email

router = APIRouter(prefix="/auth", tags=["auth"])
log = logging.getLogger("skyvault.auth")


def _user_out(user: User) -> UserOut:
    return UserOut(
        id=user.id,
        email=user.email,
        name=user.name,
        is_admin=user.is_admin,
        disabled=user.disabled,
        used_bytes=user.used_bytes,
        max_upload_bytes=user.max_upload_bytes,
        provider=user.provider or "password",
        avatar_url=user.avatar_url,
        email_verified=bool(user.email_verified),
        created_at=user.created_at,
    )


@router.post("/register", response_model=TokenOut, status_code=201)
async def register(payload: RegisterIn, request: Request) -> TokenOut:
    settings: SettingsDep = request.app.state.settings  # type: ignore[assignment]
    limiter = request.app.state.limiter
    limiter.check(f"ip:{client_ip(request)}", "auth", settings.rate_auth_per_min)
    email = payload.email.strip().lower()
    if not valid_email(email):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Enter a valid email address")
    name = sanitize_name(payload.name or email.split("@")[0], 120)
    async with Db(request) as db:
        settings = request.app.state.settings
        if not settings.registration_enabled:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Registration is disabled")
        existing = (
            await db.execute(select(User).where(User.email == email))
        ).scalar_one_or_none()
        if existing:
            raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists")
        total_users = (await db.execute(select(func.count()).select_from(User))).scalar_one()
        user = User(
            email=email,
            name=name,
            password_hash=hash_password(payload.password),
            is_admin=total_users == 0 or email in settings.admin_email_set(),
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        await audit(db, user.id, "register", email, client_ip(request))
        await db.commit()
        token = create_token(settings, user.id)
        return TokenOut(token=token, user=_user_out(user))


@router.post("/login", response_model=TokenOut)
async def login(payload: LoginIn, request: Request) -> TokenOut:
    settings: SettingsDep = request.app.state.settings  # type: ignore[assignment]
    limiter = request.app.state.limiter
    ip = client_ip(request)
    limiter.check(f"ip:{ip}", "auth", settings.rate_auth_per_min)
    email = payload.email.strip().lower()
    async with Db(request) as db:
        settings = request.app.state.settings
        user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
        if user is None or not verify_password(user.password_hash, payload.password):
            limiter.check(f"login:{email}", "auth", 5)  # per-account lockout: 5/min
            await audit(db, None, "login_failed", email, ip)
            await db.commit()
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Incorrect email or password")
        if user.disabled:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Account disabled")
        user.last_login = utcnow()
        await audit(db, user.id, "login", "", ip)
        await db.commit()
        token = create_token(settings, user.id)
        return TokenOut(token=token, user=_user_out(user))


@router.get("/me", response_model=UserOut)
async def me(user: UserDep) -> UserOut:
    return _user_out(user)


@router.get("/config", response_model=AuthConfigOut)
async def auth_config(request: Request) -> AuthConfigOut:
    """Public configuration for the login screen (no secrets)."""
    settings: SettingsDep = request.app.state.settings  # type: ignore[assignment]
    return AuthConfigOut(
        google_client_id=settings.google_client_id,
        google_login=settings.google_login_enabled,
        telegram_login=settings.telegram_login_enabled,
        telegram_bot_name=settings.telegram_bot_name,
        registration_enabled=settings.registration_enabled,
        max_file_size=settings.max_file_size,
        part_size=settings.part_size,
        segment_size=settings.segment_size,
        version=settings.version,
    )


async def _login_with_identity(
    request: Request, db, identity: SocialIdentity
) -> TokenOut:
    """Create or load the account behind a verified social identity."""
    settings: SettingsDep = request.app.state.settings  # type: ignore[assignment]
    limiter = request.app.state.limiter
    limiter.check(f"ip:{client_ip(request)}", "auth", settings.rate_auth_per_min)

    user: User | None = None
    if identity.email:
        user = (
            await db.execute(select(User).where(User.email == identity.email))
        ).scalar_one_or_none()
    if user is None:
        user = (
            await db.execute(
                select(User).where(
                    User.provider == identity.provider,
                    User.provider_id == identity.provider_id,
                )
            )
        ).scalar_one_or_none()
    if user is None:
        if not settings.registration_enabled:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Registration is disabled")
        email = identity.email or telegram_email(identity.provider_id)
        total_users = (await db.execute(select(func.count()).select_from(User))).scalar_one()
        user = User(
            email=email,
            name=sanitize_name(identity.name, 120),
            # Social accounts have no password: store an unusable random hash.
            password_hash=hash_password(secrets.token_urlsafe(32)),
            is_admin=total_users == 0,
            provider=identity.provider,
            provider_id=identity.provider_id,
            avatar_url=identity.avatar_url,
            email_verified=identity.email_verified,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        await audit(db, user.id, "register", f"{identity.provider}:{identity.provider_id}", client_ip(request))
    else:
        if user.disabled:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Account disabled")
        # Link the provider to an existing (password) account with the same,
        # already verified email address.
        if user.provider in (None, "", "password") and identity.provider != "password":
            user.provider = identity.provider
            user.provider_id = identity.provider_id
        if identity.avatar_url:
            user.avatar_url = identity.avatar_url
        if identity.email_verified:
            user.email_verified = True
        if not user.name:
            user.name = sanitize_name(identity.name, 120)
    user.last_login = utcnow()
    await audit(db, user.id, "login", identity.provider, client_ip(request))
    await db.commit()
    return TokenOut(token=create_token(settings, user.id), user=_user_out(user))


@router.post("/google", response_model=TokenOut)
async def login_google(payload: GoogleLoginIn, request: Request) -> TokenOut:
    settings: SettingsDep = request.app.state.settings  # type: ignore[assignment]
    if not settings.google_login_enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Google sign-in is not enabled")
    try:
        identity = verify_google_token(settings, payload.credential)
    except SocialAuthError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from None
    async with Db(request) as db:
        return await _login_with_identity(request, db, identity)


@router.post("/telegram", response_model=TokenOut)
async def login_telegram(payload: TelegramLoginIn, request: Request) -> TokenOut:
    settings: SettingsDep = request.app.state.settings  # type: ignore[assignment]
    if not settings.telegram_login_enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Telegram sign-in is not enabled")
    data = payload.model_dump(exclude_none=True)
    try:
        identity = verify_telegram_login(settings, data)
    except SocialAuthError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from None
    async with Db(request) as db:
        return await _login_with_identity(request, db, identity)


@router.patch("/me", response_model=UserOut)
async def update_me(payload: PasswordChangeIn, request: Request, user: UserDep) -> UserOut:
    async with Db(request) as db:
        fresh = await db.get(User, user.id)
        if fresh is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired")
        if not verify_password(fresh.password_hash, payload.current_password):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Current password is incorrect")
        fresh.password_hash = hash_password(payload.new_password)
        await audit(db, fresh.id, "password_change", "", client_ip(request))
        await db.commit()
        return _user_out(fresh)


@router.get("/me/usage", response_model=UsageOut)
async def usage(request: Request, user: UserDep) -> UsageOut:
    async with Db(request) as db:
        file_count = (
            await db.execute(
                select(func.count()).select_from(File).where(File.owner_id == user.id, File.status == "ready")
            )
        ).scalar_one()
        trash_count = (
            await db.execute(
                select(func.count()).select_from(File).where(File.owner_id == user.id, File.status == "trashed")
            )
        ).scalar_one()
        share_count = (
            await db.execute(
                select(func.count()).select_from(Share).where(Share.owner_id == user.id, Share.revoked.is_(False))
            )
        ).scalar_one()
        return UsageOut(
            used_bytes=user.used_bytes,
            file_count=int(file_count),
            trash_count=int(trash_count),
            share_count=int(share_count),
        )

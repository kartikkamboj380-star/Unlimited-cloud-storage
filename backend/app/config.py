"""Application configuration via environment variables (12-factor)."""
from __future__ import annotations

import secrets
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BLOCK = 512 * 1024  # MTProto upload block size (Telegram requires 512 KiB multiples)


def normalize_channel_id(raw: int | str) -> int:
    """Accept -100xxxxxxxxxx / -xxxxxxxxxx / 100xxxxxxxxxx and return the bare channel id."""
    try:
        val = int(str(raw).strip())
    except (TypeError, ValueError):
        return 0
    if val < 0:
        val = -val
    if val > 1000000000000:
        val -= 1000000000000
    return val


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "SkyVault"
    version: str = "1.1.0"
    data_dir: str = "./data"

    # Auth / security
    jwt_secret: str = ""  # auto-generated and persisted when empty
    jwt_expiry_days: int = 7
    registration_enabled: bool = True
    admin_emails: str = ""  # comma separated; those users become admin at register

    # Social login (optional - the app works without them)
    google_client_id: str = ""       # OAuth client id (web application)
    telegram_bot_token: str = ""      # bot token for the Telegram Login Widget
    telegram_bot_name: str = ""       # bot username shown in the login widget
    google_allowed_domains: str = ""  # optional: restrict sign-in to these hd domains

    # Telegram storage (injected via GitHub Actions secrets at deploy time)
    telegram_api_id: int = 0
    telegram_api_hash: str = ""
    telegram_session: str = ""
    telegram_channel_id: int = 0
    telegram_mock: bool = False  # local-filesystem storage backend for dev/tests/demo

    # Chunking / transfer tuning
    part_size_mb: int = 512          # size of one stored part (Telegram document)
    segment_size_mb: int = 32        # resumable upload segment size
    block_size_kb: int = 1024        # download fetch block (<=1MB, multiple of 4KB)
    download_prefetch: int = 8       # concurrent parallel block fetches per download
    upload_workers: int = 8          # parallel MTProto connections per chunk upload
    upload_max_concurrency: int = 3  # simultaneous chunk uploads per user
    max_file_size_gb: float = 100.0  # per-file cap (server-side protection)
    default_quota_gb: float = 0.0    # per-user storage quota (0 = unlimited)
    trash_retention_days: int = 30

    # Rate limiting (requests per minute)
    rate_auth_per_min: int = 30
    rate_upload_per_min: int = 20
    rate_upload_part_per_min: int = 240
    rate_download_per_min: int = 120
    rate_public_per_min: int = 30
    # the direct login broker talks to Telegram on behalf of the user - it
    # must not be usable to spam phone numbers or to brute force a code
    rate_direct_login_per_min: int = 10

    # Serving
    cors_origins: str = ""           # comma separated extra origins (frontend usually same-origin)
    serve_frontend: bool = True
    frontend_dist: str = ""          # defaults to <repo>/frontend/dist
    public_base_url: str = ""        # absolute base url (used for share links)

    # ---------------------------------------------------------------- helpers

    @property
    def data_path(self) -> Path:
        p = Path(self.data_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def max_file_size(self) -> int:
        return int(self.max_file_size_gb * 1024 * 1024 * 1024)

    @property
    def part_size(self) -> int:
        """Size of one stored part. Telegram's hard limit is 2 GB per file."""
        mb = max(1, min(self.part_size_mb, 1900))
        size = mb * 1024 * 1024
        return max(BLOCK, size - (size % BLOCK))

    @property
    def segment_size(self) -> int:
        """Resumable upload segment size.

        The value is rounded so that it divides :attr:`part_size` exactly (so
        segment and chunk boundaries always line up) and is always a multiple
        of the 512 KiB MTProto block size.
        """
        part_blocks = self.part_size // BLOCK
        requested_blocks = max(
            1, (max(1, min(self.segment_size_mb, self.part_size_mb)) * 1024 * 1024) // BLOCK
        )
        segments_per_chunk = max(1, -(-part_blocks // requested_blocks))  # ceil division
        return max(BLOCK, (part_blocks // segments_per_chunk) * BLOCK)

    @property
    def block_size(self) -> int:
        return max(4096, min(self.block_size_kb, 1024) * 1024)

    @property
    def cors_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def telegram_login_enabled(self) -> bool:
        return bool(self.telegram_bot_token and self.telegram_bot_name)

    @property
    def google_login_enabled(self) -> bool:
        return bool(self.google_client_id)

    def admin_email_set(self) -> set[str]:
        return {e.strip().lower() for e in self.admin_emails.split(",") if e.strip()}

    def google_domain_set(self) -> set[str]:
        return {e.strip().lower() for e in self.google_allowed_domains.split(",") if e.strip()}

    def ensure_jwt_secret(self) -> str:
        """Persist an auto-generated secret so restarts do not invalidate tokens."""
        if self.jwt_secret:
            return self.jwt_secret
        secret_file = self.data_path / ".jwt_secret"
        if secret_file.exists():
            self.jwt_secret = secret_file.read_text().strip()
        else:
            self.jwt_secret = secrets.token_urlsafe(48)
            secret_file.write_text(self.jwt_secret)
            try:
                secret_file.chmod(0o600)
            except OSError:
                pass
        return self.jwt_secret

    @property
    def channel_id(self) -> int:
        return normalize_channel_id(self.telegram_channel_id)

"""Application configuration via environment variables (12-factor)."""
from __future__ import annotations

import secrets
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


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
    version: str = "1.0.0"
    data_dir: str = "./data"

    # Auth / security
    jwt_secret: str = ""  # auto-generated and persisted when empty
    jwt_expiry_days: int = 7
    registration_enabled: bool = True
    admin_emails: str = ""  # comma separated; those users become admin at register

    # Telegram storage (injected via GitHub Actions secrets at deploy time)
    telegram_api_id: int = 0
    telegram_api_hash: str = ""
    telegram_session: str = ""
    telegram_channel_id: int = 0
    telegram_mock: bool = False  # local-filesystem storage backend for dev/tests/demo

    # Chunking / transfer tuning
    part_size_mb: int = 512          # each Telegram part is capped at this size
    block_size_kb: int = 512         # download fetch block (<=1MB, multiple of 4KB)
    download_prefetch: int = 8       # concurrent parallel block fetches per download
    upload_workers: int = 8          # parallel MTProto connections per part upload
    max_file_size_gb: float = 20.0   # per-file cap (server-side protection)
    trash_retention_days: int = 30

    # Rate limiting (requests per minute)
    rate_auth_per_min: int = 10
    rate_upload_per_min: int = 20
    rate_download_per_min: int = 120
    rate_public_per_min: int = 30

    # Serving
    cors_origins: str = ""           # comma separated extra origins (frontend usually same-origin)
    serve_frontend: bool = True
    frontend_dist: str = ""          # defaults to <repo>/frontend/dist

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
        # Telegram hard limit: 2GB per uploaded file; stay comfortably below.
        return min(self.part_size_mb, 1900) * 1024 * 1024

    @property
    def block_size(self) -> int:
        return max(4096, min(self.block_size_kb, 1024) * 1024)

    @property
    def cors_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def admin_email_set(self) -> set[str]:
        return {e.strip().lower() for e in self.admin_emails.split(",") if e.strip()}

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

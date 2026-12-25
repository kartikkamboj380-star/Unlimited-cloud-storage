"""Small helpers: name sanitization, mime detection, audit logging."""
from __future__ import annotations

import hashlib
import mimetypes
import re
import secrets
from pathlib import Path

from .db import AsyncSession
from .models import AuditLog

NAME_FORBIDDEN = re.compile(r"[\x00-\x1f/\\\x7f]")
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
MIME_RE = re.compile(r"^[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*$")

# Extensions that are risky to serve inline
DANGEROUS_MIME = {
    "text/html": "text/plain",
    "application/xhtml+xml": "text/plain",
    "image/svg+xml": "application/octet-stream",
    "application/x-httpd-php": "application/octet-stream",
}


def sanitize_name(raw: str, max_len: int = 255) -> str:
    name = NAME_FORBIDDEN.sub(" ", (raw or "").strip())
    name = name.lstrip(". ")
    if len(name) > max_len:
        name = name[:max_len].rstrip()
    return name or "file"


def valid_email(email: str) -> bool:
    return bool(EMAIL_RE.match(email or ""))


def guess_mime(name: str, provided: str | None) -> str:
    if provided:
        mime = provided.split(";")[0].strip().lower()
        if len(mime) <= 120 and MIME_RE.match(mime) and mime != "application/octet-stream":
            return mime
    guessed, _ = mimetypes.guess_type(name)
    return guessed or "application/octet-stream"


def safe_mime(mime: str) -> str:
    """Never serve content types that browsers execute."""
    return DANGEROUS_MIME.get(mime, mime)


def is_image(mime: str) -> bool:
    return mime.startswith("image/") and mime != "image/svg+xml"


def new_token() -> str:
    return secrets.token_urlsafe(32)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path, chunk: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def content_disposition(kind: str, filename: str) -> str:
    from urllib.parse import quote

    safe_ascii = filename.encode("ascii", "ignore").decode() or "download"
    return f"{kind}; filename=\"{safe_ascii}\"; filename*=UTF-8''{quote(filename)}"


async def audit(db: AsyncSession, user_id: str | None, action: str, detail: str = "", ip: str = "") -> None:
    db.add(AuditLog(user_id=user_id, action=action, detail=detail[:400], ip=ip[:64]))

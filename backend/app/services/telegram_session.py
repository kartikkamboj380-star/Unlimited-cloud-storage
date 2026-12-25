"""Tolerant Telegram session-string loader.

Telethon's own ``StringSession`` decides the payload layout from the *string
length* (``len(payload) == 352`` -> IPv4 layout, anything else -> IPv6 layout).
That heuristic breaks on perfectly valid sessions whose base64 padding was
trimmed while being copied (351 chars instead of 352) and on sessions produced
by other libraries (Pyrogram). The result is a confusing
``unpack requires a buffer of 275 bytes`` error.

This module decodes the payload first and then picks the layout from the
*decoded* size, so every common session flavour loads:

* Telethon classic (``>B4sH256s``  -> 263 bytes) — all Telethon 1.x versions
* Telethon IPv6    (``>B16sH256s`` -> 275 bytes)
* Pyrogram        (``>BI?256sI4sH`` -> 272 bytes)

Only structural metadata is ever logged (layout, size, DC id) — never any part
of the secret itself.
"""
from __future__ import annotations

import base64
import binascii
import ipaddress
import struct

from telethon.crypto import AuthKey
from telethon.sessions import StringSession
from telethon.sessions.string import CURRENT_VERSION

# layout name -> (struct format, expected decoded size)
_LAYOUTS: tuple[tuple[str, str, int], ...] = (
    ("telethon-ipv4", ">B4sH256s", 263),
    ("telethon-ipv6", ">B16sH256s", 275),
)

_PYROGRAM_SIZE = 271  # dc_id(1) + test_mode(4) + auth_key(256) + takeout(4) + ip(4) + port(2)


class SessionFormatError(ValueError):
    """Raised when a session string cannot be decoded into a usable session."""


def _b64decode(raw: str) -> bytes:
    """Decode base64 tolerantly (missing padding, url-safe or standard alphabet)."""
    cleaned = "".join(raw.split())
    if not cleaned:
        raise SessionFormatError("session payload is empty")
    padded = cleaned + "=" * (-len(cleaned) % 4)
    for decoder in (base64.urlsafe_b64decode, base64.b64decode):
        try:
            return decoder(padded)
        except (binascii.Error, ValueError):
            continue
    raise SessionFormatError("session payload is not valid base64")


def parse_session(value: str) -> tuple[int, str, int, bytes, str]:
    """Return ``(dc_id, server_address, port, auth_key, layout)`` for a session string."""
    raw = (value or "").strip()
    if not raw:
        raise SessionFormatError("telegram session string is empty")
    if raw[0] == CURRENT_VERSION:
        raw = raw[1:]

    data = _b64decode(raw)

    if len(data) == _PYROGRAM_SIZE:
        # Pyrogram layout: dc_id, test_mode, auth_key, takeout_id, ip, port
        dc_id = data[0]
        test_mode = struct.unpack(">I", data[1:5])[0]
        key = data[5:261]
        ip = data[265:269]
        port = struct.unpack(">H", data[269:271])[0]
        if test_mode:
            raise SessionFormatError(
                "session was created against Telegram's test environment (test DC keys "
                "are rejected by production servers)"
            )
        return dc_id, ipaddress.ip_address(ip).compressed, port, key, "pyrogram"

    for name, fmt, size in _LAYOUTS:
        if len(data) != size:
            continue
        dc_id, ip, port, key = struct.unpack(fmt, data)
        return dc_id, ipaddress.ip_address(ip).compressed, port, key, name

    raise SessionFormatError(
        f"unsupported telegram session payload size ({len(data)} bytes); "
        "expected a Telethon string session"
    )


def build_session(value: str) -> StringSession:
    """Build a Telethon ``StringSession`` from any supported session string."""
    dc_id, address, port, key, _layout = parse_session(value)
    session = StringSession()
    session._dc_id = dc_id
    session._server_address = address
    session._port = port
    session._auth_key = AuthKey(key)
    return session


def describe_session(value: str) -> dict:
    """Non-sensitive description of a session string (safe to log)."""
    try:
        dc_id, address, port, _key, layout = parse_session(value)
    except SessionFormatError as exc:
        return {"ok": False, "error": str(exc)}
    return {
        "ok": True,
        "layout": layout,
        "dc_id": dc_id,
        "server_address": address,
        "port": port,
        "auth_key_bytes": 256,
    }

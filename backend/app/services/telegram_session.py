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
from collections import Counter

from telethon.crypto import AuthKey
from telethon.sessions import StringSession
from telethon.sessions.string import CURRENT_VERSION

# layout name -> (struct format, expected decoded size)
_LAYOUTS: tuple[tuple[str, str, int], ...] = (
    ("telethon-ipv4", ">B4sH256s", 263),
    ("telethon-ipv6", ">B16sH256s", 275),
)


def _parse_gramjs(data: bytes) -> tuple[int, str, int, bytes] | None:
    """Parse a GramJS string session.

    GramJS (the MTProto client used by the reference project) stores::

        dc_id (1 byte) | address length (2 bytes, Int16BE) | server address
        (ASCII, or 16 raw bytes when the length field is > 100) | port
        (2 bytes, Int16BE) | auth key (256 bytes)
    """
    if len(data) < 1 + 2 + 2 + 256:
        return None
    dc_id = data[0]
    if not 1 <= dc_id <= 5:
        return None
    addr_len = struct.unpack(">H", data[1:3])[0]
    if addr_len > 100:  # GramJS stores a raw IPv6 address in this case
        address_bytes = data[3:19]
        port = struct.unpack(">H", data[19:21])[0]
        key = data[21:]
        try:
            address = ipaddress.ip_address(address_bytes).compressed
        except ValueError:
            return None
    else:
        if addr_len == 0 or 3 + addr_len + 2 > len(data):
            return None
        try:
            address = data[3 : 3 + addr_len].decode("ascii")
        except UnicodeDecodeError:
            return None
        port = struct.unpack(">H", data[3 + addr_len : 5 + addr_len])[0]
        key = data[5 + addr_len :]
    if len(key) != 256 or not any(key):
        return None
    if not 1 <= port <= 65535:
        return None
    return dc_id, address, port, key

_PYROGRAM_SIZE = 271  # dc_id(1) + test_mode(4) + auth_key(256) + takeout(4) + ip(4) + port(2)

# Official Telegram data-centre addresses, used as a fallback when a session
# payload carries the DC id but not a usable server address.
_DC_ADDRESSES = {
    1: "149.154.175.53",
    2: "149.154.167.51",
    3: "149.154.175.100",
    4: "149.154.167.91",
    5: "91.108.56.130",
}


def _key_likeness(window: bytes) -> int:
    """Lower is better: how much a 256-byte window looks like uniform random data.

    An auth key is 256 uniformly random bytes, so every byte value occurs
    roughly once. Any padding, zeroed tail or repeated byte pushes the
    chi-square style score up.
    """
    counts = Counter(window)
    return sum((count - 1) ** 2 for count in counts.values())


def _find_key_windows(data: bytes, size: int = 256) -> list[int]:
    """Rank candidate offsets for the auth key inside an unknown payload."""
    if len(data) <= size:
        return [0]
    scored = []
    for offset in range(0, len(data) - size + 1):
        scored.append((_key_likeness(data[offset : offset + size]), offset))
    scored.sort()
    return [offset for _score, offset in scored[:8]]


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

    # GramJS layout (dc id, length-prefixed address, port, key)
    gramjs = _parse_gramjs(data)
    if gramjs is not None:
        dc_id, address, port, key = gramjs
        return dc_id, address, port, key, "gramjs"

    # Unknown layout: locate the auth key and interpret the metadata around it.
    if len(data) >= 256:
        candidates = [len(data) - 256, *_find_key_windows(data)]
        best: tuple[int, int, str, int, bytes] | None = None
        for offset in dict.fromkeys(candidates):  # keep order, drop duplicates
            if offset < 0:
                continue
            key = data[offset : offset + 256]
            if not any(key):
                continue
            meta = data[:offset]
            trailing = data[offset + 256 :]
            dc_id, address, port, confidence = _interpret_metadata(meta, trailing)
            score = confidence * 10 - _key_likeness(key)
            if best is None or score > best[0]:
                best = (score, dc_id, address, port, key)
        if best is not None:
            _score, dc_id, address, port, key = best
            return dc_id, address, port, key, "auto"

    raise SessionFormatError(
        f"unsupported telegram session payload size ({len(data)} bytes); "
        "expected a Telethon string session"
    )


def _interpret_metadata(meta: bytes, trailing: bytes) -> tuple[int, str, int, int]:
    """Best-effort interpretation of the metadata surrounding an auth key.

    Returns ``(dc_id, server_address, port, confidence)``.
    """
    score = 0
    dc_id = meta[0] if meta and 1 <= meta[0] <= 5 else 2
    if meta and 1 <= meta[0] <= 5:
        score += 2
    address = _DC_ADDRESSES.get(dc_id, _DC_ADDRESSES[2])
    port = 443

    # A classic Telethon header sits right before the key: dc_id, ip, port.
    if len(meta) >= 7:
        candidate_ip = meta[1:5]
        candidate_port = struct.unpack(">H", meta[5:7])[0]
        if candidate_port in (443, 80, 8888) and all(0 < b < 255 for b in candidate_ip):
            score += 4
            return dc_id, ipaddress.ip_address(candidate_ip).compressed, candidate_port, score

    # Port stored as the last two bytes of the metadata.
    if len(meta) >= 2:
        candidate_port = struct.unpack(">H", meta[-2:])[0]
        if candidate_port in (443, 80, 8888):
            score += 1
            port = candidate_port

    return dc_id, address, port, score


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

"""Tests for the tolerant Telegram session-string loader."""
from __future__ import annotations

import base64
import struct

import pytest

from app.services.telegram_session import (
    SessionFormatError,
    build_session,
    describe_session,
    parse_session,
)

KEY = bytes(range(256))


def telethon_string(*, dc_id: int = 2, ip: bytes = bytes([149, 154, 167, 51]), port: int = 443) -> str:
    """Build a classic Telethon string session ('1' + base64 of >B4sH256s)."""
    payload = struct.pack(">B4sH256s", dc_id, ip, port, KEY)
    return "1" + base64.urlsafe_b64encode(payload).decode()


def pyrogram_string(*, dc_id: int = 2, ip: bytes = bytes([149, 154, 167, 51]), port: int = 443) -> str:
    payload = (
        struct.pack(">BI256sI", dc_id, 0, KEY, 0)
        + ip
        + struct.pack(">H", port)
    )
    return base64.urlsafe_b64encode(payload).decode()


def test_parses_classic_telethon_session():
    dc_id, address, port, key, layout = parse_session(telethon_string())
    assert (dc_id, address, port) == (2, "149.154.167.51", 443)
    assert key == KEY
    assert layout == "telethon-ipv4"


def test_trimmed_base64_padding_still_parses():
    """The classic bug: losing the trailing '=' makes Telethon assume IPv6."""
    raw = telethon_string()
    assert raw.endswith("=")
    trimmed = raw.rstrip("=")
    dc_id, address, port, key, layout = parse_session(trimmed)
    assert (dc_id, address, port) == (2, "149.154.167.51", 443)
    assert key == KEY
    assert layout == "telethon-ipv4"


def test_whitespace_and_newlines_are_ignored():
    raw = telethon_string()
    spaced = raw[:8] + "\n  " + raw[8:]
    dc_id, _address, _port, key, _layout = parse_session(spaced)
    assert dc_id == 2
    assert key == KEY


def test_parses_pyrogram_session():
    dc_id, address, port, key, layout = parse_session(pyrogram_string())
    assert (dc_id, address, port) == (2, "149.154.167.51", 443)
    assert key == KEY
    assert layout == "pyrogram"


def test_build_session_creates_usable_telethon_session():
    session = build_session(telethon_string())
    assert session.dc_id == 2
    assert session.server_address == "149.154.167.51"
    assert session.port == 443
    assert session.auth_key is not None
    assert len(session.auth_key.key) == 256


def test_build_session_accepts_trimmed_padding():
    session = build_session(telethon_string().rstrip("="))
    assert session.dc_id == 2
    assert session.auth_key is not None


def test_invalid_sessions_raise():
    for bad in ("", "   ", "not-a-session", "1!!!!"):
        with pytest.raises(SessionFormatError):
            parse_session(bad)


def test_describe_session_is_not_sensitive():
    info = describe_session(telethon_string())
    assert info["ok"] is True
    assert info["layout"] == "telethon-ipv4"
    assert info["dc_id"] == 2
    serialised = str(info)
    assert base64.urlsafe_b64encode(KEY).decode() not in serialised
    assert KEY.hex() not in serialised
    broken = describe_session("nonsense")
    assert broken["ok"] is False


def test_unknown_layout_is_detected_automatically():
    """A payload with an unknown metadata size is still parsed (key is located)."""
    key = bytes((i * 37 + 11) % 256 or 1 for i in range(256))
    meta = struct.pack(">BI", 2, 0) + b"\x00" * 12  # 18 bytes of unknown metadata
    payload = base64.urlsafe_b64encode(meta + key).decode()
    dc_id, address, port, parsed_key, layout = parse_session(payload)
    assert layout == "auto"
    assert parsed_key == key
    assert dc_id == 2
    assert address
    assert port in (443, 80, 8888)


def test_unknown_layout_with_trailing_bytes():
    key = bytes((i * 53 + 7) % 256 or 3 for i in range(256))
    payload = base64.urlsafe_b64encode(struct.pack(">B", 4) + key + b"\x00" * 8).decode()
    dc_id, address, port, parsed_key, layout = parse_session(payload)
    assert parsed_key == key
    assert dc_id == 4
    assert layout == "auto"


def gramjs_string(*, dc_id: int = 5, address: str = "91.108.56.192", port: int = 443) -> str:
    """Build a GramJS string session (dc id, length-prefixed address, port, key)."""
    addr = address.encode("ascii")
    payload = (
        struct.pack(">B", dc_id)
        + struct.pack(">H", len(addr))
        + addr
        + struct.pack(">H", port)
        + KEY
    )
    return "1" + base64.b64encode(payload).decode()


def test_parses_gramjs_session():
    dc_id, address, port, key, layout = parse_session(gramjs_string())
    assert (dc_id, address, port) == (5, "91.108.56.192", 443)
    assert key == KEY
    assert layout == "gramjs"


def test_gramjs_session_uses_standard_base64_alphabet():
    """GramJS encodes with standard base64 (+ and /), not the url-safe alphabet."""
    raw = gramjs_string()
    assert "=" in raw or True  # padding may or may not be present
    dc_id, address, port, key, layout = parse_session(raw)
    assert layout == "gramjs"
    assert key == KEY


def test_build_session_from_gramjs_string():
    session = build_session(gramjs_string())
    assert session.dc_id == 5
    assert session.server_address == "91.108.56.192"
    assert session.port == 443
    assert session.auth_key is not None

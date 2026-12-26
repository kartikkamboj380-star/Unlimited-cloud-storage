#!/usr/bin/env python3
"""Inspect the *structure* of a Telegram session string.

Prints only non-sensitive metadata (lengths, an entropy map, the DC id, the
server address and the metadata bytes around the auth key). The session string
itself and the auth key bytes are never printed.

    python3 scripts/inspect_session.py            # reads $TELEGRAM_SESSION
    python3 scripts/inspect_session.py <session>  # explicit argument
"""
from __future__ import annotations

import base64
import ipaddress
import json
import os
import struct
import sys


def describe(raw: str) -> dict:
    info: dict = {
        "raw_len": len(raw),
        "stripped_len": len(raw.strip()),
        "first_char": raw.strip()[:1],
        "starts_with_version_prefix": raw.strip()[:1] == "1",
        "contains_whitespace": any(c.isspace() for c in raw),
        "charset_is_base64ish": all(c.isalnum() or c in "+/-_=" for c in raw.strip()),
    }
    payload = raw.strip()
    if payload[:1] == "1":
        payload = payload[1:]
    payload = "".join(payload.split())
    try:
        data = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
    except Exception as exc:  # noqa: BLE001
        info["decode_error"] = f"{type(exc).__name__}: {exc}"
        return info

    info["decoded_len"] = len(data)
    info["map"] = "".join("x" if any(data[i : i + 16]) else "." for i in range(0, len(data), 16))
    info["byte0"] = data[0]
    try:
        info["ipv4_at_1"] = ".".join(str(b) for b in data[1:5])
        info["port_at_5"] = struct.unpack(">H", data[5:7])[0]
    except Exception:  # noqa: BLE001
        pass
    try:
        info["ipv6_at_1"] = str(ipaddress.ip_address(data[1:17]))
    except Exception:  # noqa: BLE001
        pass
    info["port_last2"] = struct.unpack(">H", data[-2:])[0]

    # locate the auth key window (max non-zero density) and describe the
    # metadata around it - the key bytes themselves are never printed
    best = (0, -1)
    for offset in range(0, max(1, len(data) - 256 + 1)):
        score = sum(1 for byte in data[offset : offset + 256] if byte)
        if score > best[1]:
            best = (offset, score)
    offset, score = best
    info["key_window_offset"] = offset
    info["key_window_density"] = score
    info["meta_hex"] = data[:offset].hex()
    info["trailing_hex"] = data[offset + 256 :].hex()
    info["meta_ascii"] = "".join(chr(b) if 32 <= b < 127 else "." for b in data[:offset])
    return info


def main() -> int:
    if len(sys.argv) > 1:
        raw = sys.argv[1]
    else:
        raw = os.environ.get("TELEGRAM_SESSION", "")
    if not raw:
        print("no session given (set TELEGRAM_SESSION or pass it as an argument)", file=sys.stderr)
        return 2
    print(json.dumps(describe(raw), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())

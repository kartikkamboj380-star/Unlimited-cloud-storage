#!/usr/bin/env python3
"""Encrypt the deployment secrets with the repository's public key.

The script runs inside GitHub Actions, where the Telegram credentials are
available as environment variables. It never prints a secret: the plaintext is
encrypted with RSA-OAEP (SHA-256) for the public key that is committed to the
repository, so only the deployment host (which holds the matching private key)
can read it.

Usage::

    python3 scripts/deploy/encrypt_payload.py --public-key deploy/deploy_public_key.pem --out payload.b64
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys

try:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
except ImportError:  # pragma: no cover
    print("cryptography is required: pip install 'PyJWT[crypto]'", file=sys.stderr)
    raise

# Secrets and settings that are transferred to the deployment host.
FIELDS = (
    "TELEGRAM_API_ID",
    "TELEGRAM_API_HASH",
    "TELEGRAM_SESSION",
    "TELEGRAM_CHANNEL_ID",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_BOT_NAME",
    "GOOGLE_CLIENT_ID",
    "REGISTRATION_ENABLED",
    "PUBLIC_BASE_URL",
    "DATA_DIR",
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--public-key", default="deploy/deploy_public_key.pem")
    parser.add_argument("--out", default="payload.b64")
    args = parser.parse_args()

    payload = {name: os.environ.get(name, "") for name in FIELDS}
    payload["JWT_SECRET"] = os.environ.get("JWT_SECRET") or base64.urlsafe_b64encode(os.urandom(48)).decode()
    missing = [k for k in ("TELEGRAM_API_ID", "TELEGRAM_API_HASH", "TELEGRAM_SESSION") if not payload[k]]
    if missing:
        print(f"missing required secrets: {', '.join(missing)}", file=sys.stderr)
        return 1

    with open(args.public_key, "rb") as handle:
        public_key = serialization.load_pem_public_key(handle.read())

    plaintext = json.dumps(payload).encode()
    ciphertext = public_key.encrypt(  # type: ignore[union-attr]
        plaintext,
        padding.OAEP(mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(), label=None),
    )
    encoded = base64.b64encode(ciphertext).decode()
    with open(args.out, "w", encoding="utf-8") as handle:
        handle.write(encoded)
    # only structural information - never a value
    print(f"encrypted {len(payload)} settings ({len(plaintext)} bytes -> {len(ciphertext)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

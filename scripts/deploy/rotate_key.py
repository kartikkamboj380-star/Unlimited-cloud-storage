#!/usr/bin/env python3
"""Rotate the deployment key pair.

The deployment host holds the private key, the repository holds the matching
public key. If the private key is lost the published payload can no longer be
read - this script creates a new pair so a fresh payload can be published.

The private key is written to ``deploy/keys/deploy_private.pem`` (mode 0600).
That directory is git-ignored, so the private key never reaches the
repository; only ``deploy/deploy_public_key.pem`` is committed.

Usage::

    python3 scripts/deploy/rotate_key.py
    install -m 600 deploy/keys/deploy_private.pem ~/.skyvault/deploy_private.pem
"""
from __future__ import annotations

import argparse
import os
import pathlib
import stat

try:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
except ImportError:  # pragma: no cover
    print("cryptography is required: pip install 'PyJWT[crypto]'", flush=True)
    raise


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--private-key", default="deploy/keys/deploy_private.pem")
    parser.add_argument("--public-key", default="deploy/deploy_public_key.pem")
    parser.add_argument("--bits", type=int, default=4096)
    args = parser.parse_args()

    key = rsa.generate_private_key(public_exponent=65537, key_size=args.bits)
    private_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_pem = key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )

    private_path = pathlib.Path(args.private_key)
    private_path.parent.mkdir(parents=True, exist_ok=True)
    private_path.write_bytes(private_pem)
    os.chmod(private_path, stat.S_IRUSR | stat.S_IWUSR)

    public_path = pathlib.Path(args.public_key)
    public_path.parent.mkdir(parents=True, exist_ok=True)
    public_path.write_bytes(public_pem)
    os.chmod(public_path, 0o644)

    # only structural information - never a value
    print(f"wrote the private key to {private_path} (mode 0600, git-ignored)")
    print(f"wrote the public key to {public_path} (commit this file)")
    print("copy the private key to the host, then commit and push the public key")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

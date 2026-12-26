#!/usr/bin/env python3
"""Fetch and decrypt the deployment payload on the deployment host.

The host holds the RSA private key that matches the public key in the
repository. The payload itself is fetched from the ``deploy-payload`` branch,
decrypted locally and written to a private environment file (mode 0600).

No secret is ever printed: only the *names* of the transferred settings are
reported.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import pathlib
import stat
import sys
import urllib.error
import urllib.request

try:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
except ImportError:  # pragma: no cover
    print("cryptography is required: pip install 'PyJWT[crypto]'", file=sys.stderr)
    raise

API = "https://api.github.com"
FORMAT = b"SV1"


def fetch(repo: str, branch: str, path: str, token: str | None) -> str:
    url = f"{API}/repos/{repo}/contents/{path}?ref={branch}"
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read())
    if data.get("encoding") == "base64":
        return base64.b64decode(data["content"]).decode()
    return data["content"]


def decrypt(private_key, blob: bytes) -> bytes:
    """Decrypt a payload that was encrypted by ``encrypt_payload.py``."""
    if not blob.startswith(FORMAT):
        raise ValueError("unknown payload format")
    offset = len(FORMAT)
    key_len = int.from_bytes(blob[offset : offset + 2], "big")
    offset += 2
    wrapped = blob[offset : offset + key_len]
    offset += key_len
    nonce = blob[offset : offset + 12]
    offset += 12
    sealed = blob[offset:]
    key = private_key.decrypt(  # type: ignore[union-attr]
        wrapped,
        padding.OAEP(
            mgf=padding.MGF1(algorithm=hashes.SHA256()),
            algorithm=hashes.SHA256(),
            label=None,
        ),
    )
    return AESGCM(key).decrypt(nonce, sealed, None)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", default=os.environ.get("DEPLOY_REPO", ""))
    parser.add_argument("--branch", default="deploy-payload")
    parser.add_argument("--path", default="deploy/payload.b64")
    parser.add_argument(
        "--private-key", default=str(pathlib.Path.home() / ".skyvault" / "deploy_private.pem")
    )
    parser.add_argument("--out", default=str(pathlib.Path.home() / ".skyvault" / "app.env"))
    parser.add_argument("--token", default=os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "")
    args = parser.parse_args()

    if not args.repo:
        print("--repo is required", file=sys.stderr)
        return 1

    encoded = fetch(args.repo, args.branch, args.path, args.token or None).strip()
    blob = base64.b64decode(encoded)

    with open(args.private_key, "rb") as handle:
        private_key = serialization.load_pem_private_key(handle.read(), password=None)

    settings = json.loads(decrypt(private_key, blob))

    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for key, value in settings.items():
        if value in (None, ""):
            continue
        lines.append(f"{key}={json.dumps(str(value))}")
    out.write_text("\n".join(lines) + "\n")
    os.chmod(out, stat.S_IRUSR | stat.S_IWUSR)
    print(f"wrote {len(lines)} settings to {out} (mode 0600)")
    print("settings: " + ", ".join(sorted(settings)))
    return 0


if __name__ == "__main__":
    sys.exit(main())

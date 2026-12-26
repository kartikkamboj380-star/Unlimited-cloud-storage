#!/usr/bin/env python3
"""End-to-end deployment verification for SkyVault.

Runs a full user journey against a *running* deployment and verifies the
integrity of the data that comes back out of Telegram:

* health / storage mode
* two independent users
* small file upload -> download -> md5 + sha256 match (plus range + ticket)
* large file (> 10 MiB, Telegram's big-file path) -> download -> hash match
* duplicate detection (instant "already stored" path)
* interrupted upload (client disconnects mid-body) -> no orphan file
* multi-user isolation (user B cannot see, read or delete user A's files)
* public share link -> download matches
* cleanup -> quota back to zero

Usage::

    python3 scripts/verify_deployment.py [--base-url http://localhost:8000]

Exit code 0 means every check passed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

CHECKS: list[tuple[str, bool, str]] = []


def record(name: str, ok: bool, detail: str = "") -> bool:
    CHECKS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}{(' - ' + detail) if detail else ''}", flush=True)
    if not ok and os.environ.get("GITHUB_ACTIONS"):
        message = f"{name} - {detail}".replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::error title=E2E check failed::{message}", flush=True)
    return ok


class Client:
    def __init__(self, base_url: str) -> None:
        self.base = base_url.rstrip("/")
        self.token: str | None = None

    def request(
        self,
        path: str,
        method: str = "GET",
        body: bytes | None = None,
        token: str | None = None,
        headers: dict[str, str] | None = None,
        timeout: int = 900,
    ) -> tuple[int, bytes, dict[str, str]]:
        hdrs = dict(headers or {})
        data = body
        if body is not None and "Content-Type" not in hdrs:
            hdrs["Content-Type"] = "application/octet-stream"
        auth = token if token is not None else self.token
        if auth:
            hdrs["Authorization"] = f"Bearer {auth}"
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read(), dict(resp.headers)
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read(), dict(exc.headers or {})

    def json_request(self, path: str, method: str = "GET", payload: dict | None = None, **kwargs):
        body = json.dumps(payload).encode() if payload is not None else None
        status, raw, _ = self.request(
            path, method=method, body=body, headers={"Content-Type": "application/json"}, **kwargs
        )
        try:
            parsed = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            parsed = {"raw": raw[:200].decode("utf-8", "replace")}
        return status, parsed


def upload(client: Client, name: str, payload: bytes, sha256: str | None = None) -> tuple[int, dict]:
    digest = sha256 or hashlib.sha256(payload).hexdigest()
    status, body, _ = client.request(
        f"/api/files/upload?name={name}&size={len(payload)}&sha256={digest}",
        method="POST",
        body=payload,
    )
    try:
        parsed = json.loads(body) if body else {}
    except json.JSONDecodeError:
        parsed = {"raw": body[:200].decode("utf-8", "replace")}
    return status, parsed


def download(client: Client, file_id: str, token: str | None = None) -> tuple[int, bytes]:
    status, body, _ = client.request(f"/api/files/{file_id}/download", token=token)
    return status, body


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default=os.environ.get("SKYVAULT_URL", "http://localhost:8000"))
    parser.add_argument("--expect-telegram", action="store_true", default=os.environ.get("EXPECT_TELEGRAM") == "1")
    parser.add_argument("--large-size-mb", type=int, default=12)
    args = parser.parse_args()

    client = Client(args.base_url)

    # ---------------------------------------------------------------- health
    status, health = client.json_request("/api/health")
    storage = health.get("storage", {}) if isinstance(health, dict) else {}
    record(
        "health endpoint responds",
        status == 200,
        f"status={status} mode={storage.get('mode')} connected={storage.get('connected')}",
    )
    if args.expect_telegram:
        record(
            "storage backend is real Telegram and connected",
            storage.get("mode") == "telegram" and storage.get("connected") is True,
            f"mode={storage.get('mode')} connected={storage.get('connected')} channel={storage.get('channel')}",
        )
    if not record("storage backend connected", storage.get("connected") is True, str(storage.get("detail", ""))):
        return 1

    # ----------------------------------------------------------------- users
    stamp = uuid.uuid4().hex[:10]
    user_a = f"e2e-a-{stamp}@verify.local"
    user_b = f"e2e-b-{stamp}@verify.local"
    status, reg_a = client.json_request(
        "/api/auth/register", "POST", {"email": user_a, "password": "Verify12345"}
    )
    if not record("register user A", status == 201, f"status={status}"):
        return 1
    status, reg_b = client.json_request(
        "/api/auth/register", "POST", {"email": user_b, "password": "Verify12345"}
    )
    if not record("register user B", status == 201, f"status={status}"):
        return 1
    token_a, token_b = reg_a["token"], reg_b["token"]
    client.token = token_a

    # ------------------------------------------------------------ small file
    small = os.urandom(1024 * 1024 + 4321)  # ~1 MiB, several MTProto blocks
    small_md5 = hashlib.md5(small).hexdigest()
    small_sha = hashlib.sha256(small).hexdigest()
    status, meta = upload(client, "e2e-small.bin", small)
    if not record("upload small file", status == 201 and meta.get("status") == "ready", f"status={status} {meta}"):
        return 1
    small_id = meta["id"]
    record("small file has parts", meta.get("parts", 0) >= 1, f"parts={meta.get('parts')}")
    record("server stored the uploaded sha256", meta.get("sha256") == small_sha, f"stored={meta.get('sha256')}")

    status, body = download(client, small_id, token_a)
    record(
        "download small file: bytes identical",
        status == 200 and body == small,
        f"status={status} bytes={len(body)}",
    )
    record(
        "download small file: md5 matches original",
        hashlib.md5(body).hexdigest() == small_md5,
        f"md5={hashlib.md5(body).hexdigest()} expected={small_md5}",
    )
    record(
        "download small file: sha256 matches original",
        hashlib.sha256(body).hexdigest() == small_sha,
    )

    # range request (seek / resume support)
    req = urllib.request.Request(
        client.base + f"/api/files/{small_id}/download",
        headers={"Authorization": f"Bearer {token_a}", "Range": "bytes=100-1099"},
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            ranged_status, ranged = resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        ranged_status, ranged = exc.code, exc.read()
    record(
        "range request returns 206 with the right bytes",
        ranged_status == 206 and ranged == small[100:1100],
        f"status={ranged_status} bytes={len(ranged)}",
    )

    # single use download ticket (native browser download path)
    status, ticket = client.json_request(f"/api/files/{small_id}/download-ticket", "POST", token=token_a)
    record("download ticket issued", status == 200 and bool(ticket.get("ticket")), f"status={status}")
    if status == 200:
        status, body, _ = client.request(
            f"/api/files/{small_id}/download?ticket={ticket['ticket']}", token=None
        )
        record("ticket download returns the file", status == 200 and body == small, f"status={status}")
        status, _, _ = client.request(f"/api/files/{small_id}/download?ticket={ticket['ticket']}", token=None)
        record("ticket is single use (reuse rejected)", status == 403, f"status={status}")

    # ------------------------------------------------------------- large file
    large_mb = max(1, args.large_size_mb)
    large = os.urandom(large_mb * 1024 * 1024 + 7)
    large_md5 = hashlib.md5(large).hexdigest()
    large_sha = hashlib.sha256(large).hexdigest()
    status, meta_l = upload(client, "e2e-large.bin", large)
    record(
        "upload large file (Telegram big-file path)",
        status == 201 and meta_l.get("status") == "ready",
        f"status={status} size={len(large)} parts={meta_l.get('parts')}",
    )
    if status == 201:
        large_id = meta_l["id"]
        status, body = download(client, large_id, token_a)
        record(
            "download large file: bytes identical",
            status == 200 and body == large,
            f"status={status} bytes={len(body)}/{len(large)}",
        )
        record(
            "download large file: md5 matches original",
            hashlib.md5(body).hexdigest() == large_md5,
        )
        record(
            "download large file: sha256 matches original",
            hashlib.sha256(body).hexdigest() == large_sha,
        )
        # server side integrity verification endpoint
        status, verified = client.json_request(f"/api/files/{large_id}/verify", "POST", token=token_a)
        record(
            "server side verify endpoint agrees",
            status == 200 and verified.get("ok") is True and verified.get("computed_sha256") == large_sha,
            f"status={status} {verified}",
        )
        client.json_request(f"/api/files/{large_id}", "DELETE", token=token_a)

    # --------------------------------------------------------- dedupe/retry
    status, dedupe = client.json_request(
        "/api/files/dedupe", "POST", {"sha256": small_sha, "size": len(small)}, token=token_a
    )
    record(
        "dedupe detects the already stored file",
        status == 200 and dedupe.get("duplicate") is True and dedupe.get("file_id") == small_id,
        f"status={status} {dedupe}",
    )
    # retry the same upload: must succeed again (idempotent behaviour)
    status, meta_retry = upload(client, "e2e-small.bin", small)
    record(
        "re-uploading identical content succeeds again",
        status == 201 and meta_retry.get("status") == "ready",
        f"status={status}",
    )
    if status == 201 and meta_retry.get("id") != small_id:
        client.json_request(f"/api/files/{meta_retry['id']}", "DELETE", token=token_a)

    # ----------------------------------------------------- interrupted upload
    before = client.json_request("/api/auth/me/usage", token=token_a)[1]
    interrupted_name = "e2e-interrupted.bin"
    declared = 5 * 1024 * 1024
    parsed_url = urllib.parse.urlparse(client.base)
    host = parsed_url.hostname or "localhost"
    port = parsed_url.port or (443 if parsed_url.scheme == "https" else 80)
    sock = socket.create_connection((host, port), timeout=30)
    try:
        head = (
            f"POST /api/files/upload?name={interrupted_name}&size={declared} HTTP/1.1\r\n"
            f"Host: {parsed_url.netloc}\r\n"
            f"Authorization: Bearer {token_a}\r\n"
            "Content-Type: application/octet-stream\r\n"
            f"Content-Length: {declared}\r\n"
            "Connection: close\r\n\r\n"
        ).encode()
        sock.sendall(head + os.urandom(64 * 1024))
    finally:
        sock.close()
    time.sleep(3)
    status, listing = client.json_request("/api/files?search=e2e-interrupted", token=token_a)
    names = [item["name"] for item in listing.get("items", [])]
    record(
        "interrupted upload leaves no ready file",
        interrupted_name not in names,
        f"found={names}",
    )
    after = client.json_request("/api/auth/me/usage", token=token_a)[1]
    record(
        "interrupted upload does not consume quota",
        after.get("used_bytes", 0) == before.get("used_bytes", 0),
        f"before={before.get('used_bytes')} after={after.get('used_bytes')}",
    )

    # ------------------------------------------------------- user isolation
    status, _, _ = client.request(f"/api/files/{small_id}", token=token_b)
    record("user B cannot read user A's file", status == 404, f"status={status}")
    status, _, _ = client.request(f"/api/files/{small_id}/download", token=token_b)
    record("user B cannot download user A's file", status == 404, f"status={status}")
    status, _, _ = client.request(f"/api/files/{small_id}", "DELETE", token=token_b)
    record("user B cannot delete user A's file", status == 404, f"status={status}")
    status, b_listing = client.json_request("/api/files", token=token_b)
    record(
        "user B's file list does not contain user A's files",
        all(item["name"] != "e2e-small.bin" for item in b_listing.get("items", [])),
        f"items={[item['name'] for item in b_listing.get('items', [])]}",
    )

    # ------------------------------------------------------------ share link
    status, share = client.json_request(
        "/api/shares", "POST", {"file_id": small_id, "expires_days": 1}, token=token_a
    )
    record("share link created", status == 201 and bool(share.get("token")), f"status={status}")
    if status == 201:
        share_token = share["token"]
        status, meta_share = client.json_request(f"/api/public/shares/{share_token}")
        record(
            "public share metadata is readable",
            status == 200 and meta_share.get("name") == "e2e-small.bin",
            f"status={status}",
        )
        status, body, _ = client.request(f"/api/public/shares/{share_token}/download")
        record(
            "public share download matches the original bytes",
            status == 200 and body == small,
            f"status={status} bytes={len(body)}",
        )

    # ---------------------------------------------------------------- cleanup
    client.json_request(f"/api/files/{small_id}", "DELETE", token=token_a)
    usage = client.json_request("/api/auth/me/usage", token=token_a)[1]
    record(
        "cleanup restores the quota",
        usage.get("used_bytes", 0) == 0,
        f"used_bytes={usage.get('used_bytes')}",
    )

    failed = [name for name, ok, _ in CHECKS if not ok]
    print("\n" + "=" * 62)
    print(f"{len(CHECKS) - len(failed)}/{len(CHECKS)} checks passed")
    if failed:
        print("FAILED: " + ", ".join(failed))
    print("=" * 62)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

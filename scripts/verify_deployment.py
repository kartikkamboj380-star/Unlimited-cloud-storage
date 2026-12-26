#!/usr/bin/env python3
"""End-to-end deployment verification for SkyVault.

Runs a full user journey against a *running* deployment and verifies the
integrity of the data that comes back out of Telegram:

* health / storage mode
* two independent users
* small file upload -> download -> md5 + sha256 match (plus range + ticket)
* resumable upload (init -> segments -> complete) and resuming after an
  interrupted transfer
* multi chunk file (spans several Telegram documents) -> reconstructed file
* optional giant file stress test (``--giant-size-mb``)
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
        timeout: int = 3600,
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
        """JSON request that transparently waits out a rate limit."""
        body = json.dumps(payload).encode() if payload is not None else None
        for attempt in range(6):
            status, raw, _ = self.request(
                path, method=method, body=body, headers={"Content-Type": "application/json"}, **kwargs
            )
            if status != 429:
                break
            time.sleep(10)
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


def resumable_upload(
    client: Client,
    name: str,
    payload: bytes,
    sha256: str | None = None,
    stop_after: int | None = None,
) -> tuple[int, dict]:
    """Upload ``payload`` with the resumable API.

    ``stop_after`` stops after N segments (simulating a dropped connection)
    and returns the session id so the caller can resume it.
    """
    digest = sha256 or hashlib.sha256(payload).hexdigest()
    status, init = client.json_request(
        "/api/uploads",
        "POST",
        {"name": name, "size": len(payload), "sha256": digest},
    )
    if status != 201:
        return status, init
    upload_id = init["upload_id"]
    segment_size = init["segment_size"]
    total = init["total_segments"]
    sent = 0
    for index in range(total):
        if stop_after is not None and sent >= stop_after:
            return 200, {"upload_id": upload_id, "partial": True, "init": init}
        start = index * segment_size
        piece = payload[start : start + segment_size]
        st, body, _ = client.request(
            f"/api/uploads/{upload_id}/segments/{index}",
            method="PUT",
            body=piece,
            headers={"Content-Type": "application/octet-stream"},
        )
        if st != 200:
            return st, {"detail": body[:200].decode("utf-8", "replace"), "segment": index}
        sent += 1
    st, done = client.json_request(
        f"/api/uploads/{upload_id}/complete", "POST", {"sha256": digest}
    )
    return st, done


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default=os.environ.get("SKYVAULT_URL", "http://localhost:8000"))
    parser.add_argument("--expect-telegram", action="store_true", default=os.environ.get("EXPECT_TELEGRAM") == "1")
    parser.add_argument("--large-size-mb", type=int, default=12)
    parser.add_argument(
        "--giant-size-mb",
        type=int,
        default=int(os.environ.get("GIANT_SIZE_MB", "0")),
        help="optional multi gigabyte stress test",
    )
    parser.add_argument("--keep", action="store_true", help="do not delete the test files")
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

    status, config = client.json_request("/api/auth/config")
    record(
        "auth config is public and safe",
        status == 200 and "google_client_id" in config and "telegram_bot_token" not in json.dumps(config),
        f"status={status}",
    )
    part_size = int(config.get("part_size") or 0)
    segment_size = int(config.get("segment_size") or 0)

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
    t0 = time.time()
    status, meta = upload(client, "e2e-small.bin", small)
    upload_time = time.time() - t0
    if not record("upload small file", status == 201 and meta.get("status") == "ready", f"status={status} {meta}"):
        return 1
    small_id = meta["id"]
    record("small file has parts", meta.get("parts", 0) >= 1, f"parts={meta.get('parts')}")
    record("server stored the uploaded sha256", meta.get("sha256") == small_sha, f"stored={meta.get('sha256')}")
    print(
        f"      upload speed: {len(small) / max(upload_time, 0.001) / 1024 / 1024:.2f} MiB/s "
        f"({len(small)} bytes in {upload_time:.2f}s)"
    )

    t0 = time.time()
    status, body = download(client, small_id, token_a)
    download_time = time.time() - t0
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
    print(
        f"      download speed: {len(body) / max(download_time, 0.001) / 1024 / 1024:.2f} MiB/s "
        f"({len(body)} bytes in {download_time:.2f}s)"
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

    # -------------------------------------------------------- resumable API
    medium = os.urandom(3 * 1024 * 1024 + 99)
    medium_sha = hashlib.sha256(medium).hexdigest()
    t0 = time.time()
    status, done = resumable_upload(client, "e2e-resumable.bin", medium, medium_sha)
    record(
        "resumable upload completes",
        status == 200 and done.get("file", {}).get("status") == "ready",
        f"status={status} {done if status != 200 else done.get('file', {}).get('size')}",
    )
    print(f"      resumable upload speed: {len(medium) / max(time.time() - t0, 0.001) / 1024 / 1024:.2f} MiB/s")
    if status == 200:
        resumable_id = done["file"]["id"]
        record(
            "resumable upload stores the server side checksum",
            done["file"].get("sha256") == medium_sha,
            f"stored={done['file'].get('sha256')}",
        )
        status, body = download(client, resumable_id, token_a)
        record(
            "resumable upload downloads byte identical",
            status == 200 and body == medium,
            f"status={status} bytes={len(body)}/{len(medium)}",
        )
        client.json_request(f"/api/files/{resumable_id}", "DELETE", token=token_a)

    # ------------------------------------------- resume after an interruption
    # the payload must span at least two segments so the transfer can break
    resume_size = max(4 * 1024 * 1024 + 17, (segment_size or 4 * 1024 * 1024) + 1024 * 1024)
    partial = os.urandom(resume_size)
    partial_sha = hashlib.sha256(partial).hexdigest()
    status, info = resumable_upload(client, "e2e-resume.bin", partial, partial_sha, stop_after=1)
    record("interrupted resumable upload keeps the session", status == 200 and info.get("partial"), f"{status} {info}")
    if status == 200 and info.get("partial"):
        upload_id = info["upload_id"]
        status, state = client.json_request(f"/api/uploads/{upload_id}")
        record(
            "resume state lists the missing segments",
            status == 200 and len(state.get("missing", [])) >= 1,
            f"status={status} received={state.get('received')} missing={state.get('missing')}",
        )
        segment = int(state.get("segment_size") or segment_size or 1)
        for index in state.get("missing", []):
            start = index * segment
            piece = partial[start : start + segment]
            st, _, _ = client.request(
                f"/api/uploads/{upload_id}/segments/{index}",
                method="PUT",
                body=piece,
                headers={"Content-Type": "application/octet-stream"},
            )
            if st != 200:
                record("resumed segment upload", False, f"segment {index} status={st}")
                break
        else:
            record("resumed segment upload", True)
        status, done = client.json_request(
            f"/api/uploads/{upload_id}/complete", "POST", {"sha256": partial_sha}
        )
        record(
            "resumed upload completes",
            status == 200 and done.get("file", {}).get("status") == "ready",
            f"status={status}",
        )
        if status == 200:
            resumed_id = done["file"]["id"]
            status, body = download(client, resumed_id, token_a)
            record(
                "resumed upload downloads byte identical",
                status == 200 and body == partial,
                f"status={status} bytes={len(body)}/{len(partial)}",
            )
            client.json_request(f"/api/files/{resumed_id}", "DELETE", token=token_a)

    # ------------------------------------------------------------- large file
    large_mb = max(1, args.large_size_mb)
    large = os.urandom(large_mb * 1024 * 1024 + 7)
    large_md5 = hashlib.md5(large).hexdigest()
    large_sha = hashlib.sha256(large).hexdigest()
    t0 = time.time()
    status, meta_l = upload(client, "e2e-large.bin", large)
    large_upload_time = time.time() - t0
    record(
        "upload large file (Telegram big-file path)",
        status == 201 and meta_l.get("status") == "ready",
        f"status={status} size={len(large)} parts={meta_l.get('parts')}",
    )
    print(
        f"      large upload speed: {len(large) / max(large_upload_time, 0.001) / 1024 / 1024:.2f} MiB/s "
        f"({len(large)} bytes in {large_upload_time:.2f}s)"
    )
    if status == 201:
        large_id = meta_l["id"]
        t0 = time.time()
        status, body = download(client, large_id, token_a)
        large_download_time = time.time() - t0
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
        print(
            f"      large download speed: {len(body) / max(large_download_time, 0.001) / 1024 / 1024:.2f} MiB/s "
            f"({len(body)} bytes in {large_download_time:.2f}s)"
        )
        # server side integrity verification endpoint
        status, verified = client.json_request(f"/api/files/{large_id}/verify", "POST", token=token_a)
        record(
            "server side verify endpoint agrees",
            status == 200 and verified.get("ok") is True and verified.get("computed_sha256") == large_sha,
            f"status={status} {verified}",
        )
        client.json_request(f"/api/files/{large_id}", "DELETE", token=token_a)

    # -------------------------------------------------- multi chunk (per part)
    if part_size and part_size <= large_mb * 1024 * 1024:
        multi = os.urandom(part_size + 1024 * 1024)
        multi_sha = hashlib.sha256(multi).hexdigest()
        status, meta_m = upload(client, "e2e-multichunk.bin", multi)
        record(
            "multi chunk upload creates several parts",
            status == 201 and meta_m.get("parts", 0) >= 2,
            f"status={status} parts={meta_m.get('parts')} part_size={part_size}",
        )
        if status == 201:
            status, body = download(client, meta_m["id"], token_a)
            record(
                "multi chunk download is byte identical",
                status == 200 and body == multi,
                f"status={status} bytes={len(body)}/{len(multi)}",
            )
            client.json_request(f"/api/files/{meta_m['id']}", "DELETE", token=token_a)

    # ------------------------------------------------------ giant stress test
    if args.giant_size_mb > 0:
        giant_mb = args.giant_size_mb
        print(f"      generating {giant_mb} MiB of random data ...", flush=True)
        giant = os.urandom(giant_mb * 1024 * 1024)
        giant_sha = hashlib.sha256(giant).hexdigest()
        t0 = time.time()
        status, meta_g = upload(client, f"e2e-giant-{giant_mb}mb.bin", giant)
        giant_upload_time = time.time() - t0
        record(
            f"upload giant file ({giant_mb} MiB)",
            status == 201 and meta_g.get("status") == "ready",
            f"status={status} parts={meta_g.get('parts')}",
        )
        print(
            f"      giant upload speed: {giant_mb / max(giant_upload_time, 0.001):.2f} MiB/s "
            f"({giant_mb} MiB in {giant_upload_time:.1f}s)"
        )
        if status == 201:
            t0 = time.time()
            status, body = download(client, meta_g["id"], token_a)
            giant_download_time = time.time() - t0
            record(
                f"download giant file ({giant_mb} MiB) is byte identical",
                status == 200 and hashlib.sha256(body).hexdigest() == giant_sha,
                f"status={status} bytes={len(body)}/{len(giant)}",
            )
            print(
                f"      giant download speed: {giant_mb / max(giant_download_time, 0.001):.2f} MiB/s "
                f"({giant_mb} MiB in {giant_download_time:.1f}s)"
            )
            client.json_request(f"/api/files/{meta_g['id']}", "DELETE", token=token_a)
        del giant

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
    status, b_sessions = client.json_request("/api/uploads", token=token_b)
    record("user B sees no upload session of user A", status == 200 and not b_sessions, f"status={status} {b_sessions}")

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
    if not args.keep:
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

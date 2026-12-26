#!/usr/bin/env python3
"""Measure how many bytes the application server really moves.

Two ways to get a file out of SkyVault:

``relayed``
    The server downloads the file from the storage backend and streams it to
    the device. The server transfers the whole file - that is the bandwidth
    the operator has to pay for.

``direct``
    The server hands out catalogue data only (which document lives in which
    message of the private channel of the caller) and the device pulls the
    bytes out of the storage backend by itself. The server transfers a few
    hundred bytes of JSON.

The script measures both paths with the same file and prints the difference.
It is the number behind the "the server transfers no file bytes" claim.

Usage:
    python3 scripts/benchmark_traffic.py --base-url http://localhost:8000 \\
        --size-mb 64 --email bench@example.com --password strongpass1
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

MIB = 1024 * 1024


def request(
    url: str,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    method: str = "GET",
) -> tuple[int, bytes, float]:
    """Perform one HTTP request and return (status, body, seconds)."""
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=600) as resp:
            body = resp.read()
            status = resp.status
    except urllib.error.HTTPError as exc:
        body = exc.read()
        status = exc.code
    return status, body, time.perf_counter() - started


def json_request(
    url: str,
    payload: dict | None = None,
    token: str | None = None,
    method: str | None = None,
) -> tuple[int, dict | list | str, bytes, float]:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
    verb = method or ("POST" if data else "GET")
    status, body, seconds = request(url, data=data, headers=headers, method=verb)
    try:
        parsed = json.loads(body) if body else {}
    except json.JSONDecodeError:
        parsed = body.decode(errors="replace")
    return status, parsed, body, seconds


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--size-mb", type=int, default=64)
    parser.add_argument("--email", default=os.environ.get("BENCH_EMAIL", "bench@example.com"))
    parser.add_argument("--password", default=os.environ.get("BENCH_PASSWORD", "strongpass1"))
    parser.add_argument("--json", action="store_true", help="print the raw numbers as JSON")
    parser.add_argument(
        "--require-direct",
        action="store_true",
        help="fail when the direct path is missing or does not save the file bytes",
    )
    args = parser.parse_args()
    base = args.base_url.rstrip("/")
    size = args.size_mb * MIB

    report: dict[str, object] = {"size_bytes": size, "size_mib": args.size_mb}

    # ---------------------------------------------------------------- login
    status, body, _, _ = json_request(
        f"{base}/api/auth/register",
        {"email": args.email, "password": args.password, "name": "Benchmark"},
    )
    if status == 409:
        status, body, _, _ = json_request(
            f"{base}/api/auth/login", {"email": args.email, "password": args.password}
        )
    if status not in (200, 201) or not isinstance(body, dict) or "token" not in body:
        print(f"could not log in: {status} {body}", file=sys.stderr)
        return 2
    token = body["token"]
    auth = {"Authorization": f"Bearer {token}"}
    report["account"] = body.get("user", {}).get("email", args.email)

    # ------------------------------------------------- the relayed download
    payload = os.urandom(size)
    status, uploaded_body, upload_seconds = request(
        f"{base}/api/files/upload?name=benchmark.bin&size={size}&mime=application/octet-stream",
        data=payload,
        headers={**auth, "Content-Type": "application/octet-stream"},
        method="POST",
    )
    try:
        uploaded = json.loads(uploaded_body) if uploaded_body else {}
    except json.JSONDecodeError:
        uploaded = {"error": uploaded_body[:200].decode(errors="replace")}
    if status != 201:
        print(f"the upload failed: {status} {uploaded}", file=sys.stderr)
        return 2
    file_id = uploaded["id"]
    report["upload"] = {
        "seconds": round(upload_seconds, 3),
        "mib_per_second": round(size / MIB / max(upload_seconds, 1e-6), 2),
        "server_received_bytes": size,
    }

    status, ticket, _, _ = json_request(
        f"{base}/api/files/{file_id}/download-ticket", None, token, method="POST"
    )
    if status != 200:
        print(f"could not get a download ticket: {status} {ticket}", file=sys.stderr)
        return 2
    status, body, download_seconds = request(
        f"{base}{ticket['url']}?ticket={ticket['ticket']}", headers=auth
    )
    if status != 200:
        print(f"the download failed: {status}", file=sys.stderr)
        return 2
    report["relayed_download"] = {
        "seconds": round(download_seconds, 3),
        "mib_per_second": round(size / MIB / max(download_seconds, 1e-6), 2),
        "server_sent_bytes": len(body),
        "integrity_ok": len(body) == size,
    }

    # ---------------------------------------------------- the direct download
    # the account needs its own private channel first
    channel_status, channel, _, _ = json_request(
        f"{base}/api/uploads/direct/channel", None, token
    )
    status, plan, plan_body, _ = (0, {}, b"", 0.0)
    if channel_status == 200:
        status, plan, plan_body, _ = json_request(
            f"{base}/api/uploads/direct/prepare",
            {"name": "benchmark-direct.bin", "size": size, "mime": "application/octet-stream"},
            token,
        )
    if channel_status != 200:
        report["direct_download"] = {
            "available": False,
            "reason": f"no private channel ({channel_status})",
        }
    elif status != 200:
        report["direct_download"] = {"available": False, "reason": f"prepare failed ({status})"}
    else:
            import base64

            # the mock backend stands in for the device that posts the document
            # into the private channel (real deployments do that with MTProto)
            status, stored, _, _ = json_request(
                f"{base}/api/uploads/direct/mock-upload",
                {
                    "file_id": plan["file_id"],
                    "index": 0,
                    "message_id": 424242,
                    # the bytes of the document never travel through the server -
                    # that is exactly what this benchmark measures
                    "size": size,
                },
                token,
            )
            if status != 200:
                report["direct_download"] = {
                    "available": False,
                    "reason": f"the mock upload is not available ({status})",
                }
            else:
                status, committed, _, _ = json_request(
                    f"{base}/api/uploads/direct/commit",
                    {
                        "file_id": plan["file_id"],
                        "parts": [
                            {"index": 0, "message_id": 424242, "size": size}
                        ],
                    },
                    token,
                )
                if status != 200:
                    report["direct_download"] = {
                        "available": False,
                        "reason": f"the commit failed ({status})",
                    }
                else:
                    status, direct_plan, direct_body, plan_seconds = json_request(
                        f"{base}/api/uploads/direct/download/{plan['file_id']}", None, token
                    )
                    if status != 200:
                        report["direct_download"] = {
                            "available": False,
                            "reason": f"the plan failed ({status})",
                        }
                    else:
                        report["direct_download"] = {
                            "available": True,
                            "seconds": round(plan_seconds, 4),
                            "server_sent_bytes": len(direct_body),
                            "parts": len(direct_plan.get("parts", [])),
                        }

    relayed = report.get("relayed_download", {}).get("server_sent_bytes", 0)
    direct = report.get("direct_download", {}).get("server_sent_bytes", 0)
    if isinstance(relayed, int) and isinstance(direct, int) and direct:
        report["saving"] = {
            "server_bytes_saved": relayed - direct,
            "percent": round(100.0 * (1 - direct / max(relayed, 1)), 4),
            "factor": round(relayed / max(direct, 1), 1),
        }

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print("=" * 68)
        print(f"SkyVault traffic benchmark  ({args.size_mb} MiB file)")
        print("=" * 68)
        upload = report.get("upload", {})
        print(
            f"  upload (relayed)     {upload.get('server_received_bytes', 0):>12,} B"
            f"   {upload.get('mib_per_second', 0):>8} MiB/s"
        )
        relayed_out = report.get("relayed_download", {})
        print(
            f"  download (relayed)   {relayed_out.get('server_sent_bytes', 0):>12,} B"
            f"   {relayed_out.get('mib_per_second', 0):>8} MiB/s   <- the server pays for this"
        )
        direct = report.get("direct_download", {})
        if direct.get("available"):
            print(
                f"  download (direct)    {direct.get('server_sent_bytes', 0):>12,} B"
                f"   {'':>8}          <- the server pays for nothing"
            )
            saving = report.get("saving", {})
            print(
                f"  saved                {saving.get('server_bytes_saved', 0):>12,} B"
                f"   {saving.get('percent', 0):>7}% less, {saving.get('factor', 0)}x better"
            )
        else:
            print(f"  download (direct)    not available: {direct.get('reason')}")
        print("=" * 68)

    if args.require_direct:
        direct = report.get("direct_download", {})
        if not direct.get("available"):
            print(f"FAIL  the direct path is not available: {direct.get('reason')}", file=sys.stderr)
            return 1
        if direct.get("server_sent_bytes", 1 << 30) > 4096:
            print(
                f"FAIL  the direct plan must stay small, got {direct['server_sent_bytes']} bytes",
                file=sys.stderr,
            )
            return 1
        saving = report.get("saving", {})
        if saving.get("percent", 0) < 99.0:
            print(f"FAIL  the direct path only saved {saving.get('percent')}%", file=sys.stderr)
            return 1
        print(
            f"OK  the server moved {direct['server_sent_bytes']} bytes instead of "
            f"{relayed} ({saving.get('percent')}% less)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

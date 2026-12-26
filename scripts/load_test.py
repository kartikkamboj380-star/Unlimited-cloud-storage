#!/usr/bin/env python3
"""Load test for the SkyVault backend.

The workload is a *drive* workload, not a "hello world" benchmark:

* listing the catalogue (metadata heavy - this is what a drive does all day)
* uploading a small file (the write path with the checksum)
* downloading it again through the relay (the read path)
* fetching the download plan of a file (metadata only)

The script ramps the concurrency up, measures the latency distribution, the
throughput and the error rate and - if the server runs on this machine -
samples its CPU and RSS from ``/proc``.

Usage:
    python3 scripts/load_test.py --base-url http://localhost:8000 \\
        --ramp 1,5,10,20 --requests-per-client 40 --size-kb 64
"""
from __future__ import annotations

import argparse
import json
import os
import random
import statistics
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

MIB = 1024 * 1024


def http(
    url: str,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    method: str = "GET",
    timeout: float = 120.0,
) -> tuple[int, bytes, float]:
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            status = resp.status
    except urllib.error.HTTPError as exc:
        body = exc.read()
        status = exc.code
    except Exception as exc:  # noqa: BLE001
        return 0, str(exc).encode(), time.perf_counter() - started
    return status, body, time.perf_counter() - started


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(round((pct / 100.0) * (len(ordered) - 1))))
    return ordered[index]


class ServerSample:
    """CPU and RSS of the server process (only when it runs locally)."""

    def __init__(self, pid: int | None) -> None:
        self.pid = pid
        self.ok = pid is not None and Path(f"/proc/{pid}").exists()

    def read(self) -> tuple[float | None, float | None]:
        if not self.ok or self.pid is None:
            return None, None
        try:
            status = Path(f"/proc/{self.pid}/status").read_text()
            rss = None
            for line in status.splitlines():
                if line.startswith("VmRSS:"):
                    rss = float(line.split()[1]) * 1024
            stat = Path(f"/proc/{self.pid}/stat").read_text().rsplit(") ", 1)[-1].split()
            # after the comm field: state is 0, utime is 11, stime is 12
            ticks = os.sysconf("SC_CLK_TCK")
            cpu = (int(stat[11]) + int(stat[12])) / ticks
            return cpu, rss
        except (OSError, ValueError, IndexError):
            return None, None


def worker(
    base: str,
    token: str,
    file_id: str,
    payload: bytes,
    count: int,
    index: int,
    actions: tuple[str, ...],
) -> list[dict]:
    headers = {"Authorization": f"Bearer {token}"}
    rng = random.Random(index)
    out: list[dict] = []
    for step in range(count):
        action = rng.choice(actions)
        if action == "list":
            status, body, seconds = http(f"{base}/api/files?limit=100", headers=headers)
        elif action == "download":
            status, body, seconds = http(f"{base}/api/files/{file_id}/download", headers=headers)
        elif action == "plan":
            status, body, seconds = http(
                f"{base}/api/uploads/direct/download/{file_id}", headers=headers
            )
        else:
            status, body, seconds = http(
                f"{base}/api/files/upload?name=load-{index}-{step}.bin&size={len(payload)}",
                data=payload,
                headers={**headers, "Content-Type": "application/octet-stream"},
                method="POST",
            )
        out.append({"action": action, "status": status, "seconds": seconds, "bytes": len(body)})
    return out


def run_phase(
    base: str,
    token: str,
    file_id: str,
    payload: bytes,
    concurrency: int,
    per_client: int,
    sample: ServerSample,
    actions: tuple[str, ...],
) -> dict:
    cpu_before, rss_before = sample.read()
    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = [
            pool.submit(worker, base, token, file_id, payload, per_client, index, actions)
            for index in range(concurrency)
        ]
        results: list[dict] = []
        for future in futures:
            results.extend(future.result())
    elapsed = time.perf_counter() - started
    cpu_after, rss_after = sample.read()

    latencies = [r["seconds"] for r in results]
    # a 429 is the rate limiter and a 409 is the deduplication - both are the
    # application working as designed, not server failures
    limited = [r for r in results if r["status"] == 429]
    deduplicated = [r for r in results if r["status"] == 409]
    errors = [r for r in results if r["status"] not in (200, 201, 409, 429)]
    transferred = sum(r["bytes"] for r in results)
    cpu_used = None
    if cpu_before is not None and cpu_after is not None:
        cpu_used = round(cpu_after - cpu_before, 3)
    return {
        "concurrency": concurrency,
        "requests": len(results),
        "errors": len(errors),
        "rate_limited": len(limited),
        "deduplicated": len(deduplicated),
        "error_rate": round(100.0 * len(errors) / max(1, len(results)), 3),
        "seconds": round(elapsed, 3),
        "requests_per_second": round(len(results) / max(elapsed, 1e-6), 1),
        "latency_ms": {
            "p50": round(percentile(latencies, 50) * 1000, 2),
            "p95": round(percentile(latencies, 95) * 1000, 2),
            "p99": round(percentile(latencies, 99) * 1000, 2),
            "max": round(max(latencies, default=0.0) * 1000, 2),
            "mean": round(statistics.fmean(latencies) * 1000, 2) if latencies else 0.0,
        },
        "bytes_out": transferred,
        "mib_per_second": round(transferred / MIB / max(elapsed, 1e-6), 2),
        "server_cpu_seconds": cpu_used,
        "server_cpu_percent": (
            round(100.0 * cpu_used / max(elapsed, 1e-6), 1) if cpu_used is not None else None
        ),
        "server_rss_bytes": rss_after,
        "server_rss_delta_bytes": (
            rss_after - rss_before if rss_after is not None and rss_before is not None else None
        ),
        "status_codes": {
            str(code): sum(1 for r in results if r["status"] == code)
            for code in sorted({r["status"] for r in results})
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--ramp", default="1,5,10,20,40")
    parser.add_argument("--requests-per-client", type=int, default=40)
    parser.add_argument("--size-kb", type=int, default=64)
    parser.add_argument("--email", default=os.environ.get("LOAD_EMAIL", "load@example.com"))
    parser.add_argument("--password", default=os.environ.get("LOAD_PASSWORD", "strongpass1"))
    parser.add_argument("--pid", type=int, default=None, help="the pid of the server process")
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--actions",
        default="list,list,list,download,download,plan,upload",
        help="the workload mix (comma separated)",
    )
    args = parser.parse_args()
    base = args.base_url.rstrip("/")

    # ---------------------------------------------------------------- login
    status, body, _ = http(
        f"{base}/api/auth/register",
        json.dumps({"email": args.email, "password": args.password, "name": "Load"}).encode(),
        {"Content-Type": "application/json"},
        "POST",
    )
    if status == 409:
        status, body, _ = http(
            f"{base}/api/auth/login",
            json.dumps({"email": args.email, "password": args.password}).encode(),
            {"Content-Type": "application/json"},
            "POST",
        )
    if status not in (200, 201):
        print(f"could not log in: {status} {body[:200]!r}", file=os.sys.stderr)
        return 2
    token = json.loads(body)["token"]
    headers = {"Authorization": f"Bearer {token}"}

    # a file that is downloaded again and again
    payload = os.urandom(args.size_kb * 1024)
    status, body, _ = http(
        f"{base}/api/files/upload?name=load.bin&size={len(payload)}",
        data=payload,
        headers={**headers, "Content-Type": "application/octet-stream"},
        method="POST",
    )
    if status != 201:
        print(f"the upload failed: {status} {body[:200]!r}", file=os.sys.stderr)
        return 2
    file_id = json.loads(body)["id"]

    # the workload mix: a drive is mostly reads and catalogue work; uploads
    # are rate limited by design (20/min per user) and are reported apart
    actions = tuple(args.actions.split(","))
    sample = ServerSample(args.pid)
    ramp = [int(value) for value in args.ramp.split(",") if value.strip()]
    phases = []
    print(f"load test against {base} ({args.size_kb} KiB objects)")
    for concurrency in ramp:
        phase = run_phase(
            base, token, file_id, payload, concurrency, args.requests_per_client, sample, actions
        )
        phases.append(phase)
        print(
            f"  concurrency {concurrency:>3}  {phase['requests_per_second']:>8} req/s  "
            f"p50 {phase['latency_ms']['p50']:>7} ms  p95 {phase['latency_ms']['p95']:>7} ms  "
            f"p99 {phase['latency_ms']['p99']:>7} ms  errors {phase['errors']}"
            f"  429 {phase['rate_limited']}  dedup {phase['deduplicated']}"
        )

    report = {"base_url": base, "size_kb": args.size_kb, "phases": phases}
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print("=" * 100)
        print(
            f"{'conc':>6} {'req/s':>9} {'p50 ms':>9} {'p95 ms':>9} {'p99 ms':>9} "
            f"{'errors':>7} {'429':>6} {'dedup':>6} {'cpu %':>7} {'rss MiB':>9} {'MiB/s':>8}"
        )
        for phase in phases:
            rss = phase["server_rss_bytes"]
            print(
                f"{phase['concurrency']:>6} {phase['requests_per_second']:>9} "
                f"{phase['latency_ms']['p50']:>9} {phase['latency_ms']['p95']:>9} "
                f"{phase['latency_ms']['p99']:>9} {phase['errors']:>7} "
                f"{phase['rate_limited']:>6} {phase['deduplicated']:>6} "
                f"{str(phase['server_cpu_percent'] if phase['server_cpu_percent'] is not None else '-'):>7} "
                f"{round(rss / MIB, 1) if rss else '-':>9} {phase['mib_per_second']:>8}"
            )
        print("=" * 100)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

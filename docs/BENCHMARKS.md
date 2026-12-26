# Measured numbers

Everything in this document was **measured on this repository's code**, not
estimated. The commands are in the repository, so the numbers can be
reproduced.

* Environment: the sandbox this project was built in — a shared x86-64
  container, Python 3.11, `uvicorn` single process, SQLite (WAL) on local
  disk, **mock** storage backend (`TELEGRAM_MOCK=1`).
* The Telegram-specific numbers come from the CI workflow
  (`Build, Deploy & Verify`), which runs against the **real** Telegram
  account and the **real** channel.

> The mock backend reads and writes local files, so the absolute throughput
> below is *not* what Telegram delivers. The **byte counts** are exact,
> because they are a property of the protocol and not of the backend.

---

## 1. How many bytes does the server move?

`scripts/benchmark_traffic.py` uploads the same file twice: once through the
server (the *relay* path) and once straight into the private channel of the
account (the *direct* path). Then it measures what the server sends in both
cases.

```
python3 scripts/benchmark_traffic.py --base-url http://localhost:8000 --size-mb 64
```

| File size | relay: bytes the server sends | direct: bytes the server sends | saved |
| ---: | ---: | ---: | ---: |
| 1 MiB | 1,048,576 B | **217 B** | 99.979 % |
| 8 MiB | 8,388,608 B | **217 B** | 99.997 % |
| 32 MiB | 33,554,432 B | **219 B** | 99.9993 % |
| 64 MiB | 67,108,864 B | **219 B** | 99.9997 % |
| 256 MiB | 268,435,456 B | **221 B** | 99.9999 % |

**The direct path costs the operator 217–221 bytes per download** — the JSON
plan with the message ids of the documents. For a 256 MiB file that is
**1,214,640× less** traffic than the relay path.

The server side of the same measurement lives in the application itself:
`GET /api/admin/traffic` returns the byte counters per route, and
`POST /api/admin/traffic/reset` starts a new measurement. The counters sit
*outside* the router, so streamed downloads are counted as well.

### Why the numbers are what they are

| Path | Telegram → server | server → device | billable egress |
| --- | ---: | ---: | ---: |
| relay | full file | full file | **2 × file size** |
| direct | — (the device talks to Telegram) | — | **0** |

In the direct path the bytes travel *Telegram → device*. The server is
replaced by a 200 byte JSON document.

---

## 2. Throughput and latency

### Relay path (mock storage, local disk)

| Operation | Size | Throughput |
| --- | ---: | ---: |
| upload (server → Telegram, streamed) | 256 MiB | 73.5 MiB/s |
| upload | 32 MiB | 313 MiB/s |
| download (Telegram → server → device) | 256 MiB | 644.7 MiB/s |
| download | 64 MiB | 787.8 MiB/s |

The upload is slower than the download because the server hashes every byte
(SHA-256) while it streams, and because the mock backend writes every chunk
to disk before it is accepted.

### Single request latency (concurrency 1)

| Endpoint | Latency |
| --- | ---: |
| `GET /api/health` | 0.67 ms |
| `GET /api/auth/me` | 1.92 ms |
| `GET /api/files?limit=100` | 3.46 ms |

---

## 3. Load test

`scripts/load_test.py` drives a *drive* workload: three catalogue reads, two
downloads, one download plan and one upload per round (the upload and the
plan are rate limited by design, so the 429s and the deduplication hits are
reported separately).

```
python3 scripts/load_test.py --base-url http://localhost:8000 --pid <server pid> \
    --ramp 1,5,10,20,40,80 --requests-per-client 30 --size-kb 64
```

| concurrency | req/s | p50 | p95 | p99 | errors | 429 (rate limit) | dedup | CPU | RSS |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 203.0 | 3.7 ms | 9.1 ms | 9.4 ms | **0** | 0 | 1 | 95 % | 160 MiB |
| 5 | 220.2 | 20.4 ms | 48.1 ms | 58.2 ms | **0** | 18 | 15 | 103 % | 160 MiB |
| 10 | 252.9 | 40.8 ms | 50.2 ms | 56.2 ms | **0** | 78 | 35 | 108 % | 160 MiB |
| 20 | 256.2 | 75.0 ms | 111.7 ms | 143.7 ms | **0** | 256 | 80 | 107 % | 161 MiB |
| 40 | 255.9 | 130.7 ms | 300.2 ms | 420.9 ms | **0** | 505 | 171 | 108 % | 161 MiB |
| 80 | 249.0 | 235.1 ms | 712.7 ms | 1033.0 ms | **0** | 1018 | 344 | 107 % | 163 MiB |

**Read the honest part of this table:**

* **Zero errors** at every level — the rate limiter (429) and the
  deduplication (409) absorb the abuse instead of failing.
* The throughput **plateaus at ~250 req/s** and the CPU sits at ~105 %: the
  single Python process is the bottleneck on this CPU. The p95 latency grows
  linearly with the concurrency above 10 because the requests queue.
* The RSS is **flat at ~160 MiB** — the server does not grow with the load,
  because it never buffers a file.
* A pure metadata workload (`list`/`plan` only) shows the same ~260 req/s
  ceiling, so the limit is the framework, not the storage.

**What this means for the design:** the architecture targets a small
deployment (a few hundred active users on a 1–2 GB box). Scaling past that
means more processes behind a load balancer plus Postgres — the seams are
documented in [`ARCHITECTURE.md`](ARCHITECTURE.md#scaling-notes).

---

## 4. The cost that matters

| Item | Relay path | Direct path |
| --- | ---: | ---: |
| Server egress per GB downloaded | 1 GB | **0 B** |
| Server egress per 1 TB downloaded | 1 TB | **0 B** |
| Effect on the free host's 5 GB/month bandwidth (Render) | exhausted after 5 GB | never touched |

---

## 5. Browser hashing

The direct path can verify the downloaded bytes against the SHA-256 of the
catalogue. The browser implementation is a small, dependency-free SHA-256
(`frontend/src/lib/sha256.ts`) that hashes in bounded memory.

| Implementation | Throughput over 256 MiB |
| --- | ---: |
| `frontend/src/lib/sha256.ts` (browser) | **44.2 MiB/s** (5.79 s) |
| Node's native `crypto` | 1532.9 MiB/s |

The pure-JS implementation is 35× slower than the native one, so the app
verifies files up to 256 MiB (`VERIFY_LIMIT`) and skips the check above
that. On a modern phone the native WebCrypto API is used instead where it
is available.

---

## 6. The proofs against the real Telegram account

The byte counts above are a property of the protocol; the proofs are what
shows that the whole path really works against Telegram. The deploy workflow
(`Build, Deploy & Verify`) runs them with the secrets of the repository:

| Proof | What it shows |
| --- | --- |
| `Telegram session structure` | the storage account is logged in, the channel is reachable and the session can be rebuilt |
| `Direct phone-to-Telegram upload (no backend relay)` | the device posts the documents into the private channel over MTProto and the server registers them — the file bytes never pass through the server |
| `Direct Telegram-to-phone download (no backend relay)` | the device pulls the documents out of the channel again, **every byte** is compared with the announced size and the SHA-256 of the catalogue is verified |
| `Verify deployment (real Telegram E2E)` | the whole application against the real account: upload → sha256-verified download → range request → resumable upload → resume after an interruption → isolation between two accounts → share link → cleanup |
| `Publish encrypted deployment payload` | the payload that goes to a host is encrypted with RSA-OAEP — the repository only ever contains ciphertext |
| `Verify the public deployment` | the deployed instance answers |

The direct download proof caught a real defect that no unit test could have
found: the telegram library closes its writer target after **every
document**, so the first implementation silently dropped every document
after the first one. The proof compares the received bytes with the
announced size of the file — which is why it failed with
`1048835 of 3146505 bytes arrived` and now passes.

---

## 7. Reproducing everything

| What | Command |
| --- | --- |
| bandwidth (relay vs. direct) | `python3 scripts/benchmark_traffic.py --base-url http://localhost:8000 --size-mb 64 --require-direct` |
| load test | `python3 scripts/load_test.py --base-url http://localhost:8000 --pid <pid> --ramp 1,5,10,20,40,80` |
| end-to-end suite | `python3 scripts/verify_deployment.py --base-url http://localhost:8000 --expect-telegram` |
| real Telegram upload proof | `node --import tsx scripts/verify_direct_upload.ts` |
| real Telegram download proof | `node --import tsx scripts/verify_direct_download.ts` |

The CI workflow runs the bandwidth benchmark on every build, and the deploy
workflow runs the end-to-end suite plus both Telegram proofs.

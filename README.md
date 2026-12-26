# SkyVault — Unlimited Cloud Storage

**A production-ready, multi-user cloud storage app that turns a private Telegram channel into an unlimited drive — with a Google-Drive-class web experience and (in direct mode) **zero file bytes** through your own server.**

[![CI](https://github.com/kartikkamboj380-star/Unlimited-cloud-storage/actions/workflows/ci.yml/badge.svg)](https://github.com/kartikkamboj380-star/Unlimited-cloud-storage/actions/workflows/ci.yml)
[![Deploy & Verify](https://github.com/kartikkamboj380-star/Unlimited-cloud-storage/actions/workflows/deploy.yml/badge.svg)](https://github.com/kartikkamboj380-star/Unlimited-cloud-storage/actions/workflows/deploy.yml)
[![Android](https://github.com/kartikkamboj380-star/Unlimited-cloud-storage/actions/workflows/android.yml/badge.svg)](https://github.com/kartikkamboj380-star/Unlimited-cloud-storage/actions/workflows/android.yml)

---

## What this is

SkyVault streams your files **between your device and a private Telegram
channel** over MTProto (Telegram's encrypted protocol). Files up to **100 GB**
are transparently split into documents, stored in the channel and stitched
back into the *original single file* on download — invisible to the user.

There are two ways to move the bytes, and the difference is the whole point:

| | Path | File bytes through the server | Resumable | Use it when |
| --- | --- | --- | --- | --- |
| **Relay** (default) | device → app server → Telegram | **yes** (streamed, never buffered) | yes, per segment | you do not want to give the app your Telegram account |
| **Direct** | device ↔ Telegram | **no — 221 bytes instead of 268,435,456** | per document | you connect your own Telegram account |

The direct mode is what makes a **₹0 recurring cost** realistic: the operator
pays for the metadata, never for the gigabytes. The number is measured, not
claimed — see [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md).

- 🌐 **Multi-user web app** — open it on any device, no install. Every account's files are **completely isolated**: every file, folder, share and upload session is ACL-checked server-side and Telegram message ids never leave the backend.
- ⚡ **Streaming by design** — the server forwards every byte to Telegram **block by block** (512 KiB per MTProto request, 8 parallel connections). It never writes the file to disk and never holds more than a few megabytes in RAM.
- ⬇️ **Direct download** — a file that lives in *your* private channel is pulled by your device straight out of Telegram. The server answers with ~220 bytes of JSON. It streams into the staging area of the browser (disk backed, resumable across a reload or a restart), verifies the SHA-256, shows the progress and falls back to the relayed download if anything goes wrong.
- 🔁 **Resumable uploads** — the browser slices the file into segments; every segment is checksum-verified and retried independently. If the connection drops, the upload continues **exactly where it stopped** (the session survives a page reload and even a server restart).
- 🧩 **Real chunking** — 100 GB files work on free Telegram accounts (2 GB/document MTProto limit) with zero user-visible complexity.
- 🔒 **Strong security** — argon2id passwords, JWT auth, single-use signed download tickets, rate limiting, login lockout, strict CSP + security headers, stored-XSS neutralization, sha256 integrity verification (client → server → Telegram → back).
- 🔑 **Flexible sign-in** — email/password, **Google Sign-In** (OIDC, JWKS-verified) and **Telegram Login** (HMAC-verified widget) — each one optional and enabled by configuration.
- 🎨 **Drive-class UX** — folders, drag & drop (incl. whole folders), live progress with speed, pause/resume, star, trash + restore, search, type filters, grid/list, dark mode, image/video/audio/PDF/text preview, PWA install.
- 📱 **Native Android app** — a real app (not a web view), plain Java, **no dependency at all**, an APK of 121 kB, Android 7.0+ and tested on **Android 12**. Sign in, the drive, uploads through the system picker, downloads into *Downloads*, public links, transfers in a foreground service that survive an interruption — and the token encrypted in the **Android keystore**. [Download it from the releases](https://github.com/kartikkamboj380-star/Unlimited-cloud-storage/releases).
- 🤝 **Sharing** — public links with optional password, expiry and download limits; revocable anytime.
- 🔁 **Dedupe** — instant "already exists" skip via a memory-bounded client-side sha256.
- 🛟 **Disaster recovery** — every document carries a metadata caption; the admin panel can rebuild the whole database from the channel alone.
- 📊 **You can see what it costs** — `GET /api/admin/traffic` reports the bytes the server really moved, per route.
- 🪶 **Extremely lightweight** — ~96 KB gzipped for the first paint (90 KB JS + 6 KB CSS), single Python process, SQLite (WAL) storage. The Telegram library (~460 KB gzipped) is only fetched when the direct mode is used. Runs comfortably on a 1 GB VPS.

## Quick start

### Run with Docker (recommended)

```bash
cp .env.example .env      # fill in the four TELEGRAM_* values + JWT_SECRET
docker compose up -d      # http://localhost:8000
```

The four Telegram values come from your GitHub Actions secrets in CI:

| Secret | Meaning |
| --- | --- |
| `TELEGRAM_API_ID` | API id from my.telegram.org |
| `TELEGRAM_API_HASH` | API hash from my.telegram.org |
| `TELEGRAM_SESSION` | Telethon **StringSession** of the storage account |
| `TELEGRAM_CHANNEL_ID` | Private storage channel id (e.g. `-1006019000945`) |

> The session account must be a member of the channel (owner or admin recommended).
> The channel is used purely as storage; the app never exposes message links to users.

### Optional sign-in providers

| Variable | Meaning |
| --- | --- |
| `GOOGLE_CLIENT_ID` | OAuth client id of a *Web application* → enables the Google button |
| `TELEGRAM_BOT_TOKEN` | Bot token → enables the Telegram Login widget |
| `TELEGRAM_BOT_NAME` | Bot username shown in the Telegram widget |
| `GOOGLE_ALLOWED_DOMAINS` | Optional: restrict Google sign-in to these domains |

Both providers are off by default; when a variable is missing the button simply does not appear.

### Run from source (dev)

```bash
# backend
cd backend
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest tests -q            # full test suite (uses mock storage)
uvicorn app.main:app --reload --port 8000

# frontend (second terminal)
cd frontend
npm install
npm run dev                # http://localhost:5173 (proxies /api to :8000)
```

Without Telegram credentials the app starts in **mock storage mode** (`TELEGRAM_MOCK=1`), which behaves identically using a local folder — perfect for development and CI.

### Install the Android app

The signed package is an asset of [the release](https://github.com/kartikkamboj380-star/Unlimited-cloud-storage/releases) — `skyvault-1.1.0.apk` (123,638 bytes, Android 7.0 and newer):

```bash
adb install -r skyvault-1.1.0.apk        # or: open the APK on the phone and allow it
```

Then enter the address of your SkyVault server, your e-mail and your password. The app asks for **no permission on the storage**: it uploads through the picker of the system and downloads into *Downloads* through the media store. Everything about it — how it is built without Gradle, how it is tested on an Android 12 emulator, how the token is kept — is in [`android/README.md`](android/README.md).

### Generate a Telegram session string

```bash
python -m venv .venv && . .venv/bin/activate && pip install telethon
python - <<'EOF'
from telethon.sync import TelegramClient
from telethon.sessions import StringSession
api_id = int(input("API ID: "))
api_hash = input("API HASH: ")
with TelegramClient(StringSession(), api_id, api_hash) as c:
    print("TELEGRAM_SESSION =", c.session.save())
EOF
```

## The two paths in detail

### Relay (default)

```
device  ──file bytes──▶  application server  ──file bytes──▶  Telegram
device  ◀─file bytes──  application server  ◀─file bytes──  Telegram
```

The server is a pure stream: it never writes the file to disk, never holds
more than a few hundred kilobytes in RAM and can be restarted at any time
without losing an upload.

### Direct (device ↔ Telegram)

```
device  ──file bytes──▶  Telegram              (the server is not involved)
device  ◀──catalogue──  application server      (~220 bytes of JSON)
```

1. The user enters their phone number. The **server brokers the login**
   (`auth.sendCode` / `auth.signIn` + the 2FA password) with its own
   api id/hash, so the credentials never reach the browser. The session is
   handed to the browser once.
2. The server creates a **private channel for that account** (with a single
   use invite link). The device joins it with the user's own account, so the
   channel contains exactly two members: the storage account and the owner.
   The isolation between the accounts is preserved.
3. The device posts the documents into that channel over MTProto (WebSocket
   transport) in 512 KiB parts, with the same recovery caption as the relay
   path.
4. `POST /api/uploads/direct/commit` verifies every document (it must exist
   in the channel and have the announced size) and registers it in the
   catalogue.
5. For a download the server answers `GET /api/uploads/direct/download/{id}`
   with the catalogue entry only. The device pulls the documents out of
   Telegram itself — into a file on disk when the browser supports it,
   otherwise into a bounded memory buffer — and verifies the SHA-256.
6. **The download can be continued.** The bytes land in the origin private
   file system of the browser (disk backed, survives a reload of the page
   and a restart of the browser), every document has a fixed offset in the
   file and a small progress record remembers what has already arrived. If
   the file changed in the meantime, the record is dropped and the download
   starts over — stale bytes never end up in a file.

**Measured** (same file, same server):

| File | relay: bytes the server sends | direct: bytes the server sends |
| ---: | ---: | ---: |
| 8 MiB | 8,388,608 B | **217 B** |
| 64 MiB | 67,108,864 B | **219 B** |
| 256 MiB | 268,435,456 B | **221 B** |

## Architecture

```
Browser (SPA, ~96 KB gz for the first paint)
   │  segmented, resumable upload (XHR per segment, no local buffering)
   │  ── or ── direct: MTProto over WebSocket, device ↔ Telegram
   ▼
FastAPI (single async process)
   ├── Auth: argon2id + JWT, Google OIDC, Telegram Login, rate limits, lockout
   ├── SQLite (WAL): users / folders / files / parts / upload sessions / shares / audit
   ├── Upload engine: segment → 512 KiB MTProto blocks → parallel saveBigFilePart
   │        └── one Telegram document per chunk (caption = JSON recovery metadata)
   ├── Range-aware download: sliding-window parallel GetFile prefetch
   ├── Traffic meter: the bytes per route that decide the running cost
   ├── Tickets: single-use signed URLs for native/resumable browser downloads
   └── Static SPA serving + strict security headers
   ▼
Telegram MTProto (your private channel)
   └── chunk 0..N as documents, each captioned with JSON recovery metadata
```

Details: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) · deployment guide:
[`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) · features:
[`docs/FEATURES.md`](docs/FEATURES.md) · measured numbers:
[`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) · provider & cost decision:
[`docs/PROVIDERS.md`](docs/PROVIDERS.md) · API reference: run the server and
open **`/api/docs`** (interactive OpenAPI/Swagger).

### Upload protocol (resumable)

| Step | Endpoint | Purpose |
| --- | --- | --- |
| 1 | `POST /api/uploads` | Create a session → returns `segment_size`, `total_segments`, `upload_id` |
| 2 | `PUT /api/uploads/{id}/segments/{n}` | Send one segment (raw bytes, optional `X-Content-SHA256`) |
| 3 | `GET /api/uploads/{id}` | Ask which segments are still missing → resume |
| 4 | `POST /api/uploads/{id}/complete` | Verify size + whole-file sha256 → the file becomes visible |
| — | `DELETE /api/uploads/{id}` | Abort and delete the partially uploaded data |

`POST /api/files/upload` (single shot) is still available and uses the same streaming engine.

## CI/CD

| Workflow | What it does |
| --- | --- |
| **CI** (`ci.yml`) | ruff lint · **138 pytest tests** · frontend build + **22 vitest tests** · type-check of the verification scripts · Docker image build · in-container smoke test and the **41-check end-to-end suite** (mock storage) · multi-chunk test with a 4 MiB part size · **bandwidth benchmark** (the direct path must stay below 4 KiB and save more than 99 %) |
| **Deploy & Verify** (`deploy.yml`) | builds & publishes `ghcr.io/<owner>/<repo>:latest` → **pulls the published image and runs a real end-to-end verification against Telegram with your secrets** (multi-chunk upload → sha256-verified download → range → resumable upload → resume-after-interruption → isolation → share → cleanup) → **uploads a file straight into Telegram without the server (direct upload proof)** → **pulls a file straight out of Telegram into the device (direct download proof)** → **bandwidth benchmark against the real storage** → publishes an **encrypted** deployment payload → checks that the public deployment answers · optional SSH deploy when `SSH_HOST`/`SSH_USER`/`SSH_KEY` secrets are added |

Secrets are used only as container environment variables and are never logged or echoed. The deployment payload that is transferred to a host is encrypted with RSA-OAEP for the host's public key — the repository only ever contains ciphertext.

## Measured numbers

| Metric | Value | How it was measured |
| --- | ---: | --- |
| Server bytes per direct download | **217–221 B** | `scripts/benchmark_traffic.py` |
| Server bytes per relayed download | the full file | same |
| Metadata throughput (single process) | ~250 req/s | `scripts/load_test.py` |
| Latency at concurrency 1 | p50 3.7 ms / p95 9.1 ms | same |
| Errors at concurrency 1…80 | **0** | same |
| RSS under load | flat at ~160 MiB | same |
| Browser SHA-256 | 44.2 MiB/s | `frontend/src/lib/sha256.ts` |

Full tables, the environment and the reproduction commands:
[`docs/BENCHMARKS.md`](docs/BENCHMARKS.md).

## Feature parity & honest limits

| | SkyVault | Google Drive | TeleDrive (reference) |
| --- | --- | --- | --- |
| Model | multi-user web app | multi-user web app | single-user desktop (Tauri) app |
| Max file | 100 GiB per upload (configurable), chunked | 5 TB (paid) | MTProto 2 GB limit |
| Sign-in | email/password, Google, Telegram | many providers | Telegram account |
| Server disk used | none for uploads | — | none |
| Share links | password/expiry/max-downloads/revocable | similar | basic |
| Server cost | ~free (Telegram storage + tiny VPS) | paid | desktop only |

Honest technical limits (not faked):

- **In the relay mode the backend sits in the data path.** MTProto requires the account's auth key, which must never reach a browser, so the bytes travel browser → backend → Telegram. The backend is a pure stream (no temp files, ~a few MB of RAM) and never stores a second copy. The **direct mode** removes it from the path — at the price of the user connecting their own Telegram account.
- Telegram's MTProto protocol uses 512 KiB upload blocks and 512 KiB download blocks, so a 100 GB download is ~200 000 range requests (8 are fetched in parallel).
- Telegram rate-limits message creation (FloodWait). A 100 GB file becomes ~200 channel documents; the uploader sleeps and retries instead of failing.
- One server process owns the Telegram session; heavy horizontal scaling would need a queue/Postgres (documented in ARCHITECTURE). The measured ceiling of the single process is ~250 req/s.
- Telegram publishes **no storage quota** for the cloud. "Unlimited" is Telegram's own wording, and their terms can change without notice — see [`docs/PROVIDERS.md`](docs/PROVIDERS.md).
- Client-side dedupe hashing is capped at 64 MB files (the browser hashes chunk by chunk, so memory stays flat); the server always records the sha256 of every file.
- Trash retention is 30 days (configurable), after which the documents are permanently deleted from the channel.
- The direct download verifies the SHA-256 up to 256 MiB (above that the pure-JS hash in the browser is too slow, ~44 MiB/s).

## Security

Report anything to [`SECURITY.md`](SECURITY.md). Highlights: argon2id password hashing, HS256 JWT (7-day), per-IP + per-user sliding-window rate limits, login lockout, single-use download tickets, strict CSP (no inline scripts), `nosniff` everywhere, HSTS/Permissions-Policy, HTML/SVG uploads neutralized on inline serve, ownership checks on every file/folder/share/upload-session query, and channel message ids never leave the backend.

## License

MIT — see [LICENSE](LICENSE).

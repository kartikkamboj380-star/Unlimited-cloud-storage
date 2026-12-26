# SkyVault — Unlimited Cloud Storage

**A production-ready, multi-user cloud storage app that turns a private Telegram channel into an unlimited, encrypted drive — with a Google-Drive-class web experience.**

[![CI](https://github.com/kartikkamboj380-star/Unlimited-cloud-storage/actions/workflows/ci.yml/badge.svg)](https://github.com/kartikkamboj380-star/Unlimited-cloud-storage/actions/workflows/ci.yml)
[![Deploy & Verify](https://github.com/kartikkamboj380-star/Unlimited-cloud-storage/actions/workflows/deploy.yml/badge.svg)](https://github.com/kartikkamboj380-star/Unlimited-cloud-storage/actions/workflows/deploy.yml)

---

## What this is

SkyVault streams your files **from your browser into a private Telegram channel** over MTProto (Telegram's encrypted protocol). Files up to **100 GB** are transparently split into chunks, stored as channel documents and stitched back into the *original single file* on download — completely invisible to the user.

- 🌐 **Multi-user web app** — open it on any device, no install. Every account's files are **completely isolated** and private: every file, folder, share and upload session is ACL-checked server-side and Telegram message ids never leave the backend.
- ⚡ **Streaming by design** — the server forwards every byte to Telegram **block by block** (512 KiB per MTProto request, 8 parallel connections). It never writes the file to disk and never holds more than a few megabytes in RAM, no matter how large the file is.
- 🔁 **Resumable uploads** — the browser slices the file into segments; every segment is checksum-verified and retried independently. If the connection drops, the upload continues **exactly where it stopped** (the session survives a page reload and even a server restart).
- 🧩 **Real chunking** — 100 GB files work on free Telegram accounts (2 GB/file MTProto limit) with zero user-visible complexity. Chunks are stored as ordinary channel documents with embedded recovery metadata.
- 🔒 **Strong security** — argon2id passwords, JWT auth, single-use signed download tickets, rate limiting, login lockout, strict CSP + security headers, stored-XSS neutralization, sha256 integrity verification (client → server → Telegram → back).
- 🔑 **Flexible sign-in** — email/password, **Google Sign-In** (OIDC, JWKS-verified) and **Telegram Login** (HMAC-verified widget) — each one optional and enabled by configuration.
- 🎨 **Drive-class UX** — folders, drag & drop (incl. whole folders), live progress with speed, pause/resume, star, trash + restore, search, type filters, grid/list, dark mode, image/video/audio/PDF/text preview, PWA install.
- 🤝 **Sharing** — public links with optional password, expiry and download limits; revocable anytime.
- 🔁 **Dedupe** — instant "already exists" skip via a memory-bounded client-side sha256.
- 🛟 **Disaster recovery** — every chunk carries a metadata caption; the admin panel can rebuild the whole database from the channel alone.
- 🪶 **Extremely lightweight** — ~77 KB gzipped frontend, single Python process, SQLite (WAL) storage. Runs comfortably on a 1 GB VPS.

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

## Two upload paths

| | Path | Bytes through the server | Resumable | Use it when |
| --- | --- | --- | --- | --- |
| **Relay** (default) | device → app server → Telegram | yes (streamed, never buffered) | yes, per segment | you do not want to give the app your Telegram account |
| **Direct** | device → Telegram (MTProto over WebSocket) | **no** | per document | you connect your own Telegram account - the server only registers the finished documents |

The direct mode needs a Telegram account of your own: the app brokers the
login (the Telegram API credentials never leave the server), creates a
**private channel for your account** and hands you a single use invite link.
Your device posts the documents into that channel, so a member of the channel
can only ever see the files of that one account - the isolation between the
accounts is preserved.

## Architecture

```
Browser (SPA, ~77 KB gz)
   │  segmented, resumable upload (XHR per segment, no local buffering)
   ▼
FastAPI (single async process)
   ├── Auth: argon2id + JWT, Google OIDC, Telegram Login, rate limits, lockout
   ├── SQLite (WAL): users / folders / files / parts / upload sessions / shares / audit
   ├── Upload engine: segment → 512 KiB MTProto blocks → parallel saveBigFilePart
   │        └── one Telegram document per chunk (caption = JSON recovery metadata)
   ├── Range-aware download: sliding-window parallel GetFile prefetch
   ├── Tickets: single-use signed URLs for native/resumable browser downloads
   └── Static SPA serving + strict security headers
   ▼
Telegram MTProto (your private channel)
   └── chunk 0..N as documents, each captioned with JSON recovery metadata
```

Details: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) · deployment guide: [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) · API reference: run the server and open **`/api/docs`** (interactive OpenAPI/Swagger).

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
| **CI** (`ci.yml`) | ruff lint · **114 pytest tests** · frontend build + vitest · Docker image build · in-container smoke test and the **41-check end-to-end suite** (mock storage) · multi-chunk test with a 4 MiB part size |
| **Deploy & Verify** (`deploy.yml`) | builds & publishes `ghcr.io/<owner>/<repo>:latest` → **pulls the published image and runs a real end-to-end verification against Telegram with your secrets** (multi-chunk upload → sha256-verified download → range → resumable upload → resume-after-interruption → isolation → share → cleanup) → **uploads a file straight into Telegram without the server (direct mode proof)** → publishes an **encrypted** deployment payload → checks that the public deployment answers · optional SSH deploy when `SSH_HOST`/`SSH_USER`/`SSH_KEY` secrets are added |

Secrets are used only as container environment variables and are never logged or echoed. The deployment payload that is transferred to a host is encrypted with RSA-OAEP for the host's public key — the repository only ever contains ciphertext.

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
- **The backend sits in the data path.** MTProto requires the account's auth key, which must never reach a browser, so the bytes travel browser → backend → Telegram. The backend is a pure stream (no temp files, ~a few MB of RAM) and never stores a second copy.
- Telegram's MTProto protocol uses 512 KiB upload blocks and 1 MiB download blocks, so a 100 GB download is ~100 000 range requests (8 are fetched in parallel).
- Telegram rate-limits message creation (FloodWait). A 100 GB file becomes ~200 channel documents; the uploader sleeps and retries instead of failing.
- One server process owns the Telegram session; heavy horizontal scaling would need a queue/Postgres (documented in ARCHITECTURE).
- Client-side dedupe hashing is capped at 64 MB files (the browser hashes chunk by chunk, so memory stays flat); the server always records the sha256 of every file.
- Trash retention is 30 days (configurable), after which chunks are permanently deleted from the channel.

## Security

Report anything to [`SECURITY.md`](SECURITY.md). Highlights: argon2id password hashing, HS256 JWT (7-day), per-IP + per-user sliding-window rate limits, login lockout, single-use download tickets, strict CSP (no inline scripts), `nosniff` everywhere, HSTS/Permissions-Policy, HTML/SVG uploads neutralized on inline serve, ownership checks on every file/folder/share/upload-session query, and channel message ids never leave the backend.

## License

MIT — see [LICENSE](LICENSE).

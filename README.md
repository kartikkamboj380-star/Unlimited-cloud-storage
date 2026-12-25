# SkyVault — Unlimited Cloud Storage

**A production-ready, multi-user cloud storage app that turns a private Telegram channel into an unlimited, encrypted drive — with a Google-Drive-class web experience.**

[![CI](https://github.com/kartikkamboj380-star/Unlimited-cloud-storage/actions/workflows/ci.yml/badge.svg)](https://github.com/kartikkamboj380-star/Unlimited-cloud-storage/actions/workflows/ci.yml)
[![Deploy & Verify](https://github.com/kartikkamboj380-star/Unlimited-cloud-storage/actions/workflows/deploy.yml/badge.svg)](https://github.com/kartikkamboj380-star/Unlimited-cloud-storage/actions/workflows/deploy.yml)

---

## What this is

SkyVault streams your files **directly from the browser into a private Telegram channel** over MTProto (Telegram's encrypted protocol). Files never sit on your phone. Files up to **20 GB** are transparently split into chunks, stored as channel documents with embedded recovery metadata, and stitched back into the *original single file* on download — completely invisible to the user.

- 🌐 **Multi-user web app** — open it on any device, no install. Every account's files are **completely isolated** and private; nothing is ever mixed (files are ACL-checked server-side and message links are never exposed to users).
- ⚡ **Maximum transfer speed** — custom parallel MTProto uploaders (8 concurrent datacenter connections per chunk) and a sliding-window parallel downloader, because Telethon's built-in transfer is sequential.
- 🧩 **Real chunking** — 20 GB files work on free Telegram accounts (2 GB/file MTProto limit) with zero user-visible complexity.
- 🔒 **Strong security** — argon2id passwords, JWT auth, single-use signed download tickets, rate limiting, login lockout, strict security headers + CSP, stored-XSS neutralization, sha256 integrity verification.
- 🎨 **Drive-class UX** — folders, drag & drop (incl. whole folders), paste upload, live progress with speed, star, trash + restore, search, type filters, grid/list, dark mode, image/video/audio/PDF/text preview with seeking, PWA install.
- 🤝 **Sharing** — public links with optional password, expiry and download limits; revocable anytime.
- 🔁 **Dedupe** — instant "already exists" skip via client-side sha256 (same behavior as Drive).
- 🛟 **Disaster recovery** — every chunk carries a metadata caption; the admin panel can rebuild the whole database from the channel alone.
- 🪶 **Extremely lightweight** — ~74 KB gzipped frontend, single Python process, SQLite (WAL) storage. Runs comfortably on a 1 GB VPS.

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

## Architecture

```
Browser (SPA, ~74 KB gz)
   │  streaming upload (XHR, no local buffering)
   ▼
FastAPI (single async process)
   ├── Auth: argon2id + JWT, rate limits, lockout, audit log
   ├── SQLite (WAL): users / folders / files / parts / shares / audit
   ├── Pipelined chunk spooler (part N uploads while N+1 streams in)
   │        └── parallel MTProto upload: 8 exported-auth senders → SaveBigFilePart
   ├── Range-aware download: sliding-window parallel GetFile prefetch
   ├── Tickets: single-use signed URLs for native/resumable browser downloads
   └── Static SPA serving + strict security headers
   ▼
Telegram MTProto (your private channel)
   └── chunk 0..N as documents, each captioned with JSON recovery metadata
```

Details: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) · deployment guide: [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) · API reference: run the server and open **`/api/docs`** (interactive OpenAPI/Swagger).

## CI/CD

| Workflow | What it does |
| --- | --- |
| **CI** (`ci.yml`) | ruff lint · 42 pytest integration tests · frontend build + vitest · Docker image build + in-container smoke test (register → upload → download → byte-compare) |
| **Deploy & Verify** (`deploy.yml`) | builds & publishes `ghcr.io/<owner>/<repo>:latest` → **pulls the published image and runs a real end-to-end verification against Telegram with your secrets** (multi-chunk upload → sha256-verified download → range → share → cleanup) → optional SSH deploy when `SSH_HOST`/`SSH_USER`/`SSH_KEY` secrets are added |

Secrets are used only as container environment variables and are never logged or echoed.

## Feature parity & honest limits

| | SkyVault | Google Drive | TeleDrive (reference) |
| --- | --- | --- | --- |
| Model | multi-user web app | multi-user web app | single-user desktop (Tauri) app |
| Max file | 20 GB per upload (configurable), chunked | 5 TB (paid) | MTProto 2 GB limit |
| Mobile storage used | none (browser streams) | none | none |
| Share links | password/expiry/max-downloads/revocable | similar | basic |
| Server cost | ~free (Telegram storage + tiny VPS) | paid | desktop only |

Honest technical limits (not faked):
- One server process owns the Telegram session; heavy horizontal scaling would need a queue/Postgres (documented in ARCHITECTURE).
- Client-side dedupe hashing is capped at 64 MB files (memory-bounded); server always records sha256 for larger files.
- Telegram uploads via user sessions are ~2 GB per MTProto file; chunking hides this but each chunk is a separate channel message.
- Trash retention is 30 days (configurable), after which chunks are permanently deleted from the channel.

## Security

Report anything to [`SECURITY.md`](SECURITY.md). Highlights: argon2id password hashing, HS256 JWT (7-day), per-IP + per-user sliding-window rate limits, login lockout, single-use download tickets, strict CSP (no inline scripts), `nosniff` everywhere, HTML/SVG uploads neutralized on inline serve, ownership checks on every file/folder/share query, and channel message ids never leave the backend.

## License

MIT — see [LICENSE](LICENSE).

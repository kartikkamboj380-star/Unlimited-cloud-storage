# Architecture

## Components

```
frontend/        React 18 + Vite + TS + Tailwind SPA (~74 KB gzip)
backend/app/     FastAPI application (single async process)
  main.py        app assembly, security headers, static SPA, maintenance loop
  config.py      pydantic-settings (env-driven, 12-factor)
  models.py      SQLAlchemy 2.0 models (SQLite WAL)
  security.py    argon2id hashing, HS256 JWT, FastAPI deps
  rate_limit.py  in-memory sliding-window limiter
  routers/       auth, files, folders, shares, public, admin
  services/
    storage_base.py       storage interface
    storage_telegram.py   MTProto backend (parallel senders, captions, rebuild scan)
    storage_mock.py       identical interface on local disk (tests/dev/demo)
    file_service.py       chunk planning, parallel prefetch streaming, trash purge
```

## Storage model

Every user file is split into chunks of `PART_SIZE_MB` (default 512 MiB, hard-capped at 1.9 GB to respect MTProto's 2 GB single-file limit). Each chunk is uploaded to the private channel as a **document** whose caption carries compact JSON:

```json
{"v":1,"f":"<file uuid>","i":2,"n":5,"t":10485760,"o":"<owner uuid>","nm":"movie.mkv","m":"video/x-matroska","ts":1790000000}
```

This makes the channel self-describing: the admin "rebuild" endpoint scans captions and reconstructs missing database rows (owner, name, ordering, sizes) — a genuine disaster-recovery path.

The SQLite database (`$DATA_DIR/app.db`) owns the logical mapping (`files` + `file_parts`), ACLs and share tokens (hashed at rest). Users never receive Telegram message ids or direct links — **all** reads go through authenticated proxy endpoints.

## Upload pipeline (speed)

1. Browser sends the file as one streamed `POST /api/files/upload` (XHR streams from disk; nothing is buffered client-side).
2. The **pipelined spooler** writes rotating temp files so chunk *N+1* keeps streaming from the client while chunk *N* uploads to Telegram (bounded disk: ≤ ~2 chunks).
3. Each chunk uploads through **K parallel MTProto senders** (default 8) created via `auth.exportAuthorization` to the file DC, each pushing 512 KB `SaveBigFilePart` parts concurrently — Telethon's built-in `upload_file` is sequential, so this is a custom path with automatic fallback.
4. The server computes sha256 while streaming; a client-supplied checksum is verified at completion (mismatch → upload rejected and purged).
5. On failure/disconnect: uploaded channel messages are deleted, temp files removed, DB rows cleaned.

## Download pipeline (speed + correctness)

1. Range-aware HTTP endpoint (single-range 206s; `Accept-Ranges: bytes`) enables video seeking and resumable managers.
2. The global byte range is planned across chunk boundaries (`plan_blocks`) and fetched with a **sliding window of parallel `upload.GetFile` requests** (default 8 in flight, 512 KB blocks, 4 KB alignment as MTProto requires).
3. Bytes are yielded strictly in order and reassembled into one seamless stream; a short-count mismatch raises an explicit integrity error.
4. `<a href>` downloads and video/audio src use **single-use short-lived tickets** (`POST /files/{id}/download-ticket`) so native browser streaming works without embedding credentials.

## Security model

- Passwords: argon2id; sessions: HS256 JWT (7 days, `iss`/`exp`/`leeway` enforced).
- Per-IP and per-user sliding-window rate limits on auth/upload/download/public/verify scopes; login lockout (5/min per account).
- Strict CSP with `script-src 'self'` (no inline scripts in the SPA), `nosniff`, `X-Frame-Options`, `Referrer-Policy`.
- Serving safety: `text/html`, `image/svg+xml` and executable types are downgraded to inert types when served inline; content-disposition is attachment by default; thumbnails are server-generated JPEGs.
- Ownership: every files/folders/shares query filters by owner id; missing resources return 404 (no existence leak).
- Secrets: Telegram credentials and `JWT_SECRET` are env-only, never logged; share tokens stored as sha256 digests; download tickets are single-use and expire in 2 minutes.

## Scaling notes

- The design target is a small VPS (1–2 cores, 1–2 GB RAM) with a single process; asyncio + parallel MTProto connections saturate most links.
- SQLite WAL comfortably serves the metadata workload of this design. For multi-node scale you would swap to Postgres (SQLAlchemy makes this a one-line engine change) and move the Telegram session behind an internal transfer service — deliberately out of scope here to stay lightweight and honest.

## Mock storage mode

`TELEGRAM_MOCK=1` swaps the storage backend to a local-folder implementation with identical semantics (captions become sidecar JSON files). It powers the full test suite, local development, and preview deployments without Telegram credentials.

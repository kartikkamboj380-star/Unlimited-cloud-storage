# Architecture

## Components

```
frontend/        React 18 + Vite + TS + Tailwind SPA (~77 KB gzip)
backend/app/     FastAPI application (single async process)
  main.py        app assembly, security headers, static SPA, maintenance loop, metrics
  config.py      pydantic-settings (env-driven, 12-factor)
  models.py      SQLAlchemy 2.0 models (SQLite WAL)
  security.py    argon2id hashing, HS256 JWT, FastAPI deps
  rate_limit.py  in-memory sliding-window limiter
  routers/       auth, files, folders, shares, public, admin, uploads
  services/
    storage_base.py       storage interface (chunk writer + streaming)
    storage_telegram.py   MTProto backend (parallel senders, captions, rebuild scan)
    storage_mock.py       identical interface on local disk (tests/dev/demo)
    file_service.py       chunk planning, parallel prefetch streaming, trash purge
    upload_service.py     resumable upload sessions (segments, resume, checksums)
    social_auth.py        Google OIDC + Telegram Login verification
```

## Storage model

Every user file is split into chunks of `PART_SIZE_MB` (default 512 MiB, hard-capped at 1.9 GB to respect MTProto's 2 GB single-file limit). Each chunk is uploaded to the private channel as a **document** whose caption carries compact JSON:

```json
{"v":1,"f":"<file uuid>","i":2,"n":5,"t":10485760,"o":"<owner uuid>","nm":"movie.mkv","m":"video/x-matroska","ts":1790000000}
```

This makes the channel self-describing: the admin "rebuild" endpoint scans captions and reconstructs missing database rows (owner, name, ordering, sizes) — a genuine disaster-recovery path.

The SQLite database (`$DATA_DIR/app.db`) owns the logical mapping (`files` + `file_parts`), the resumable upload sessions (`upload_sessions` + `upload_chunks` + `upload_segments`), ACLs and share tokens (hashed at rest). Users never receive Telegram message ids or direct links — **all** reads go through authenticated proxy endpoints.

## Upload pipeline (speed + resumability)

The server is a **stream**, never a buffer: it never writes an upload to disk and never holds more than a few hundred kilobytes of the payload in RAM.

1. The browser creates a session (`POST /api/uploads`). The server answers with the segment size, the segment count and the chunk count.
2. The browser slices the file into segments of `SEGMENT_SIZE_MB` (default 32 MiB) and sends them with `PUT /api/uploads/{id}/segments/{n}` (XHR streams from disk; nothing is buffered client-side).
3. Every segment is forwarded to Telegram **block by block**: the bytes are cut into 512 KiB MTProto blocks and dispatched through **K parallel MTProto senders** (default 8, created via `auth.exportAuthorization` to the file DC). Telethon's built-in `upload_file` is sequential, so this is a custom path with an automatic fallback.
4. When the last block of a chunk has been accepted, the chunk is materialised with one `messages.sendMedia` call and becomes a channel document.
5. The server hashes every segment (sha256) and, while the segments arrive in order, the **whole file hash** as well. The client may announce a checksum; a mismatch aborts the upload.
6. `POST /api/uploads/{id}/complete` verifies size + checksum and only then makes the file visible. The user sees **one** file, no matter how many documents are behind it.
7. **Resume:** `GET /api/uploads/{id}` returns the segments that are still missing. A dropped connection, a closed tab or a server restart never costs more than one segment — the client simply sends what is missing.
8. On failure the partially uploaded documents are deleted from the channel and the database rows are cleaned up. Abandoned sessions are purged automatically (72 h).

`POST /api/files/upload` (single shot) is still available and uses the same streaming engine.

## The direct upload path (device -> Telegram)

The relay path is the default, but the browser can also talk to Telegram
itself:

1. The user enters the phone number of their Telegram account. The **server
   brokers the login** (`auth.sendCode` / `auth.signIn`, plus the two factor
   password) with its own api id/hash, so the credentials never reach the
   browser. The resulting session is handed to the browser once.
2. The storage account creates a **private channel for that account** (with a
   single use invite link). The browser joins it with the user's own account,
   so the channel contains exactly two members: the storage account and the
   owner. The isolation between the accounts is therefore preserved.
3. The browser uploads the file to that channel over MTProto (WebSocket
   transport) in 512 KiB parts and posts it as a document with the same
   recovery caption as the relay path.
4. `POST /api/uploads/direct/commit` verifies every document (it must exist
   in the channel and have the announced size) and registers it in the
   catalogue. The `file_parts` rows remember the channel, so the download,
   the trash and the purge work for these files as well.

The bytes never touch the application server in this mode. The Telegram
library is only downloaded by the browser when the mode is used, so the
regular bundle stays small.

## Download pipeline (speed + correctness)

1. Range-aware HTTP endpoint (single-range 206s; `Accept-Ranges: bytes`) enables video seeking and resumable managers.
2. The global byte range is planned across chunk boundaries (`plan_blocks`) and fetched with a **sliding window of parallel `upload.GetFile` requests** (default 8 in flight, 1 MiB blocks, 4 KB alignment as MTProto requires).
3. Bytes are yielded strictly in order and reassembled into one seamless stream; a short-count mismatch raises an explicit integrity error.
4. `<a href>` downloads and video/audio src use **single-use short-lived tickets** (`POST /files/{id}/download-ticket`) so native browser streaming works without embedding credentials.

## Security model

- Passwords: argon2id; sessions: HS256 JWT (7 days, `iss`/`exp`/`leeway` enforced).
- Google sign-in verifies the OIDC id token against Google's JWKS (RS256, audience + issuer + `email_verified`); Telegram sign-in verifies the widget's HMAC-SHA256 signature and the payload age.
- Per-IP and per-user sliding-window rate limits on auth/upload/upload-part/download/public/verify scopes; login lockout (5/min per account).
- Strict CSP with `script-src 'self'` (no inline scripts in the SPA); the Google/Telegram origins are only added when the matching provider is enabled. `nosniff`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, `Cross-Origin-*` and HSTS (on https) are set for every response.
- Serving safety: `text/html`, `image/svg+xml` and executable types are downgraded to inert types when served inline; content-disposition is attachment by default; thumbnails are server-generated JPEGs.
- Ownership: every files/folders/shares/upload-session query filters by owner id; missing resources return 404 (no existence leak).
- Secrets: Telegram credentials and `JWT_SECRET` are env-only, never logged; share tokens stored as sha256 digests; download tickets are single-use and expire in 2 minutes.

## Scaling notes

- The design target is a small VPS (1–2 cores, 1–2 GB RAM) with a single process; asyncio + parallel MTProto connections saturate most links.
- SQLite WAL comfortably serves the metadata workload of this design. For multi-node scale you would swap to Postgres (SQLAlchemy makes this a one-line engine change) and move the Telegram session behind an internal transfer service — deliberately out of scope here to stay lightweight and honest.
- In the **relay** mode the backend stays in the data path: MTProto needs the storage account's auth key, which must never be handed to a browser. The backend keeps no copy of the data and can be restarted at any time without losing an upload.
- In the **direct** mode the backend is out of the data path, but the user has to give the app their own Telegram account (the session stays in the browser) and their account has to be a member of the private channel of the account.

# Architecture

## Components

```
frontend/        React 18 + Vite + TS + Tailwind SPA (~96 KB gzip for the
                 first paint; the telegram library is loaded on demand)
backend/app/     FastAPI application (single async process)
  main.py        app assembly, security headers, static SPA, maintenance loop, metrics
  config.py      pydantic-settings (env-driven, 12-factor)
  models.py      SQLAlchemy 2.0 models (SQLite WAL)
  security.py    argon2id hashing, HS256 JWT, FastAPI deps
  rate_limit.py  in-memory sliding-window limiter
  routers/       auth, files, folders, shares, public, admin, uploads, direct
  traffic.py     byte counters per route (what the server really moves)
  services/
    storage_base.py       storage interface (chunk writer + streaming)
    storage_telegram.py   MTProto backend (parallel senders, captions, rebuild scan)
    storage_mock.py       identical interface on local disk (tests/dev/demo)
    file_service.py       chunk planning, parallel prefetch streaming, trash purge
    upload_service.py     resumable upload sessions (segments, resume, checksums)
    social_auth.py        Google OIDC + Telegram Login verification
    direct_auth.py        brokers the Telegram login of the *user* (MTProto)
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

## The direct download path (device <- Telegram)

The relay path is the default, but a file that lives in the **private
channel of the user** can also be pulled into the device without the server:

1. The device asks the server for the plan of a file:
   `GET /api/uploads/direct/download/{file_id}`. The server checks that the
   caller owns the file, that it is `ready` and that **every part lives in
   the private channel of the caller** (`file_parts.chat_id`). The answer is
   catalogue data only: the name, the size, the checksum and the message ids
   of the documents. **No file byte and no session** is part of it.
2. The device connects to Telegram with the user's own session
   (MTProto over the WebSocket transport - the same code path as the direct
   upload), resolves the channel and fetches the messages by id.
3. Every document is downloaded into a **sink**:
   * the File System Access API (`showSaveFilePicker`) writes straight to a
     file the user picks - the bytes never pass through the RAM of the
     browser,
   * otherwise a bounded memory buffer (512 MiB cap) collects the file and
     the browser downloads it as a blob.
4. The sink counts the bytes it received. The download **fails loudly** if
   fewer bytes arrive than the catalogue announces - a truncated transfer is
   never mistaken for a complete file.
5. The optional SHA-256 of the catalogue is verified while the bytes flow
   through the sink (up to 256 MiB, where the pure-JS hash is still fast
   enough).
6. If anything fails - no session, an expired session, a missing document -
   the app falls back to the relayed download.

**The contract with the Telegram library** is worth spelling out, because it
is easy to get wrong: the library writes every document through its own
*writer target* and closes that target when the **document** is done. A sink
therefore has to distinguish `close()` (*one* document is done, the file
stays open) from `finish()` (*the file is complete*). Closing the file
handle on the first `close()` silently drops every document after the first
one - which is exactly what the first implementation did, until the
end-to-end proof against the real Telegram account caught it.

**A direct download can be continued.** The bytes are written into the
origin private file system (OPFS) of the browser - a disk backed storage
that belongs to the origin and survives a reload of the page and a restart
of the browser. Every document has a fixed offset in the file (the sizes of
the catalogue add up), so a document that is already there is simply
skipped. After every document a small progress record (which documents are
on the device, how many bytes, and a *fingerprint* of the plan) is written
into `localStorage`. When the download is started again, the plan is
compared with the fingerprint: if the file changed in the meantime the
stale bytes are dropped and the download starts over, otherwise only the
missing documents are pulled out of Telegram. When the last document has
arrived, the file is handed to the user from the staging area - it never
has to fit into the memory of the tab.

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

## Measuring what the server moves

`backend/app/traffic.py` is an ASGI middleware that counts the body bytes of
every request and groups them by route. It sits *outside* the router, so
streamed downloads are counted as well.

| Route | What it means |
| --- | --- |
| `GET /api/files/{file_id}/download` | the relay path - the server moves the whole file |
| `GET /api/uploads/direct/download/{file_id}` | the direct path - a few hundred bytes of JSON |
| `GET /api/files` | catalogue traffic |

`GET /api/admin/traffic` returns the counters, `POST /api/admin/traffic/reset`
starts a new measurement. `scripts/benchmark_traffic.py` uses them to
compare the two paths with the same file: **33,554,432 bytes vs. 219 bytes**
for a 32 MiB file.

## Scaling notes

- The design target is a small VPS (1–2 cores, 1–2 GB RAM) with a single process; asyncio + parallel MTProto connections saturate most links.
- **Measured ceiling:** the single process saturates at ~250 req/s on the
  reference machine (metadata only), the RSS stays flat at ~160 MiB and the
  latency queues linearly above a concurrency of ~10. Scaling past that means
  more processes plus Postgres - see [`BENCHMARKS.md`](BENCHMARKS.md) for the
  numbers and [`PROVIDERS.md`](PROVIDERS.md) for the cost of the alternatives.
- SQLite WAL comfortably serves the metadata workload of this design. For multi-node scale you would swap to Postgres (SQLAlchemy makes this a one-line engine change) and move the Telegram session behind an internal transfer service — deliberately out of scope here to stay lightweight and honest.
- In the **relay** mode the backend stays in the data path: MTProto needs the storage account's auth key, which must never be handed to a browser. The backend keeps no copy of the data and can be restarted at any time without losing an upload.
- In the **direct** mode the backend is out of the data path (0 file bytes,
  measured), but the user has to give the app their own Telegram account (the
  session stays in the browser) and their account has to be a member of the
  private channel of the account.

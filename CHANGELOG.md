# Changelog

All notable changes to this project are documented in this file. The format
follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the
project uses [semantic versioning](https://semver.org/spec/v2.0.0.html).

---

## [1.0.0] — 2026-12-26

The first release. SkyVault turns a private Telegram channel into a
multi-user cloud drive with a Drive-class web experience — and, in the
direct mode, without moving a single file byte through the server.

### Added — the direct path (device ↔ Telegram)

- **Direct download**: the server hands out catalogue data only (which
  document lives in which message of the private channel of the caller) and
  the device pulls the bytes out of Telegram itself.
  *Measured: **217–221 bytes** of server traffic instead of the full file
  (33,554,432 B → 219 B for a 32 MiB file — 99.9999 % less, a factor of
  153,000).*
- **Resumable direct downloads**: the bytes land in the origin private file
  system of the browser (disk backed, survives a reload and a restart), every
  document has a fixed offset in the file and a progress record with a
  fingerprint of the plan remembers what has already arrived. A plan that
  changed in the meantime invalidates the record, so stale bytes are never
  written into a file.
- **Integrity**: the catalogue carries the SHA-256 of the file, the device
  verifies the bytes it received and a truncated transfer is never mistaken
  for a complete one (the byte counters are compared with the announced
  size of every document).
- **Fallback**: every failure (no session, expired session, a missing
  document, a browser without the needed APIs) falls back to the relayed
  download automatically.

### Added — the traffic meter

- `GET /api/admin/traffic` reports how many bytes the server really moved,
  grouped by the public route — the number that decides the running cost.
- `POST /api/admin/traffic/reset` starts a new measurement.
- `scripts/benchmark_traffic.py` compares the relayed and the direct path
  with the same file and prints the difference.

### Added — the direct upload

- The user connects **their own** Telegram account (the server brokers the
  login, the API credentials never leave it) and gets **its own private
  channel**; the device posts the documents into that channel over MTProto
  (WebSocket transport) and the server only registers the finished
  documents.
- `POST /api/uploads/direct/commit` verifies every document — it has to
  exist in the private channel of the caller and has to have the announced
  size — before the file becomes visible.

### Added — the app itself

- Multi-user web app with folders, drag & drop (including whole folders),
  live progress, pause/resume, favourites, trash with restore, search,
  type filters, grid/list, dark mode, previews for images/video/audio/PDF
  and text, and a PWA install.
- Sign-in: email/password (argon2id), Google (OIDC, JWKS verified) and
  Telegram Login (HMAC verified) — each one optional.
- Sharing: public links with an optional password, an expiry and a
  download limit; revocable at any time.
- Quotas per account, an admin panel, an audit log and a disaster recovery
  that rebuilds the whole database from the captions of the channel.
- Streamed, resumable uploads (segments with checksums) and range-aware
  parallel downloads.

### Added — the proofs and the measurements

- `scripts/verify_direct_upload.ts` and `scripts/verify_direct_download.ts`
  prove the complete direct path against the **real** Telegram account in
  the deploy workflow.
- `scripts/verify_deployment.py` — 41 end-to-end checks against a running
  container.
- `scripts/load_test.py` — a concurrency ramp: **~250 req/s** with **0
  errors** at a concurrency of 1…80, a flat RSS of ~160 MiB and a p50 of
  3.7 ms at a concurrency of 1.
- `docs/BENCHMARKS.md`, `docs/PROVIDERS.md` — the measured numbers and the
  honest comparison of the hosting, storage and database options.

### Fixed

- The direct download lost every document after the first one: the telegram
  library closes its writer target after **each document**, not after the
  file. The sink now distinguishes `close()` (one document is done) from
  `finish()` (the file is complete) and counts the bytes it received.
- The traffic meter reported the inner route (`/files`) instead of the
  public one (`/api/files`).
- The Content-Security-Policy blocked the WebSockets of the direct mode —
  the browser could not talk to Telegram at all.
- The Telegram login broker had no rate limit.
- The Telegram session of the user was kept in `localStorage`; it now lives
  in the `sessionStorage` of the tab unless the user asks the device to
  remember it.

### Security

- argon2id password hashing, HS256 JWT with a 7-day expiry, per-IP and
  per-user sliding-window rate limits, a login lockout.
- Single-use, short-lived download tickets for native browser streaming.
- Ownership checks on every file, folder, share and upload session; a
  foreign object is answered with 404, not 403, so nothing leaks.
- Uploaded HTML/SVG/executable content is downgraded to an inert media type
  when it is served inline (stored-XSS neutralization).
- Share links are stored as hashes and support a password, an expiry and a
  download cap.
- The deployment payload that is transferred to a host is encrypted with
  RSA-OAEP for the public key of the host — the repository only ever
  contains ciphertext.

### Known limits

- In the relay mode the backend sits in the data path (the MTProto auth key
  of the storage account must never reach a browser). The backend is a pure
  stream: no temporary files, a few megabytes of RAM.
- The single process saturates at ~250 req/s; scaling beyond that means
  more processes and a database server.
- Telegram rate-limits the creation of messages (FloodWait) — the uploader
  waits and retries instead of failing.
- Telegram publishes no storage quota. "Unlimited" is Telegram's own
  wording and their terms can change without notice.
- The direct mode verifies the SHA-256 up to 256 MiB; above that the
  pure-JS hash in the browser is too slow (44 MiB/s).

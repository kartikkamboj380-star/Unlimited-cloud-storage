# Features

A tour of what the application actually does, grouped by what the user sees.
Every claim in this document is backed by a test in `backend/tests/` or
`frontend/src/**/*.test.ts`, or by a script in `scripts/` that runs against
the real services.

---

## 1. Accounts and sign-in

| Feature | How it works |
| --- | --- |
| Email + password | argon2id hashing, HS256 JWT (7 days, `iss`/`exp`/`leeway` enforced) |
| Google sign-in | OIDC id token verified against Google's JWKS (RS256, audience, issuer, `email_verified`) — only offered when `GOOGLE_CLIENT_ID` is set |
| Telegram sign-in | the login widget's HMAC-SHA256 signature and the payload age are verified — only offered when `TELEGRAM_BOT_TOKEN` is set |
| Open registration | on by default, switchable with `REGISTRATION_ENABLED` |
| Password change | the current password is required, the new one is hashed with a fresh salt |
| Rate limiting | sliding window per IP **and** per user on auth, upload, upload-part, download and public scopes; 5 login attempts per minute per account, then a lockout |
| Privacy | the API never returns the password hash, the Telegram session or the message ids of a file that belongs to somebody else |

---

## 2. The drive

| Feature | Notes |
| --- | --- |
| Folders | create, rename, move (drag & drop), breadcrumb navigation, per-folder quotas are global |
| Upload | drag & drop of files *and* whole folders, multi-select, live progress with the speed |
| Resumable uploads | the session survives a page reload and a server restart: the client asks `GET /api/uploads/{id}` which segments are missing and sends exactly those |
| Chunking | every file is split into `PART_SIZE_MB` documents and stitched back into **one** file on download |
| Checksum | the server hashes every segment and the whole file; the client may announce a SHA-256, a mismatch aborts the upload |
| Preview | images, video, audio, PDF and text are previewed in the app; everything else gets a download |
| Search | full-text on the file name, with type filters (image / video / audio / document / archive) |
| Sort | name, size, created and updated, ascending or descending |
| Grid and list view | with a live progress bar for a running direct download |
| Star | mark a file as important |
| Trash | 30 days (configurable) before the documents are deleted from the channel, restore in between |
| Selection | multi-select with a floating action bar (download, move, trash, delete) |
| Keyboard | `Esc` closes a dialog, `Ctrl/⌘+A` selects everything in the current view |

---

## 3. Two ways to move the bytes

This is the heart of the project.

### Relay (default)

```
device  ──file bytes──▶  application server  ──file bytes──▶  Telegram
device  ◀─file bytes──  application server  ◀─file bytes──  Telegram
```

* The server never writes the file to disk and never holds more than a few
  hundred kilobytes in RAM.
* Upload and download are **resumable** (segment level / HTTP range level).
* The server pays for the bandwidth — twice, in fact (Telegram → server and
  server → device).

### Direct (device ↔ Telegram)

```
device  ──file bytes──▶  Telegram        (the server is not involved)
device  ◀──catalogue──  application server  (a few hundred bytes of JSON)
```

* The user connects **their own** Telegram account (the server brokers the
  login, the API credentials never leave it).
* The account gets **its own private channel**; the device joins it and
  posts / reads the documents there.
* The server moves **zero** file bytes: 217–221 bytes per download
  (measured, see [`BENCHMARKS.md`](BENCHMARKS.md)).
* Integrity: the catalogue carries the SHA-256 of the file and the device
  verifies the bytes it received (up to 256 MiB, where the pure-JS hash is
  still fast enough).
* The download streams into a file on disk (File System Access API) when the
  browser supports it, otherwise into a bounded memory buffer.
* **The download can be continued.** The bytes land in the origin private
  file system of the browser (disk backed, survives a reload and a restart),
  every document has a fixed offset in the file and a small progress record
  in `localStorage` remembers which documents are already there. A plan that
  changed in the meantime invalidates the record, so stale bytes are never
  written into the file.
* If anything fails (no session, expired session, missing document), the app
  falls back to the relay path automatically.

---

## 4. Sharing

| Feature | Notes |
| --- | --- |
| Public link | every file can get a share link |
| Password | optional; the password is hashed (argon2id) at rest |
| Expiry | optional, checked on every request |
| Download limit | optional number of downloads |
| Revoke | the link can be disabled at any time |
| Audit | every download through a share is written to the audit log with the IP |

---

## 5. Administration

| Feature | Notes |
| --- | --- |
| User list | with the used bytes, the quota and the account status |
| Quotas | a per-user maximum upload size can be set |
| Disable | an account can be switched off without deleting its data |
| Statistics | users, files, stored bytes, shares, storage mode |
| **Traffic** | `GET /api/admin/traffic` — the bytes the server really moved, per route. This is the number that decides the running cost. |
| **Rebuild** | the admin can rebuild the whole catalogue from the channel: every document carries its recovery metadata in the caption, so a lost database is recoverable |
| Audit log | every administrative and security relevant action is recorded |

---

## 6. Reliability and recovery

| Situation | What happens |
| --- | --- |
| The connection drops during an upload | the client asks the server which segments are missing and continues — nothing is lost, nothing is uploaded twice |
| The server restarts | the upload session is in the database, the client resumes; the storage backend reconnects in the background |
| Telegram drops the connection | the supervisor retries every 20 s, the health endpoint reports the state |
| Telegram rate limits (FloodWait) | the uploader sleeps and retries instead of failing |
| The database is lost | `POST /api/admin/rebuild` reconstructs it from the captions in the channel |
| A download is interrupted | the browser's range requests resume the file where it stopped |
| A **direct** download is interrupted | the bytes that already arrived stay on the device (the staging area of the browser), the next attempt continues with the missing documents — a reload of the page or a restart of the browser does not throw them away |
| A file is deleted | the documents are removed from the channel and the quota is released |

---

## 7. Security

See [`SECURITY.md`](../SECURITY.md) for the full model. In short:

* argon2id password hashing, per-IP and per-user rate limits, login lockout
* ownership checks on **every** file, folder, share and upload session query;
  a missing resource returns `404`, never `403`, so nothing leaks
* single-use, signed, short-lived download tickets
* strict CSP (`script-src 'self'`), `nosniff`, HSTS, `Permissions-Policy`,
  `Cross-Origin-Opener-Policy`, `Cross-Origin-Resource-Policy`
* the Telegram login broker (the direct mode) is rate limited per user
* the Telegram session of the user stays in the `sessionStorage` of the tab
  unless the user asks the device to remember it
* uploads of `text/html` and `image/svg+xml` are neutralised when they are
  served inline, everything else is served as an attachment
* the Telegram credentials, the JWT secret and the sessions never reach a
  log, a client or the repository
* the deployment payload is encrypted (RSA-OAEP + AES-GCM) for the host

---

## 8. Mobile and PWA

* The whole application is a responsive single page app — it works on a
  phone without an install.
* It can be installed as a PWA (manifest + service worker) and then opens
  like a native app.
* The direct mode is the interesting one on mobile: the file never travels
  through the server, so a 5 GB download does not eat the operator's
  bandwidth and does not need a server-side temp file.

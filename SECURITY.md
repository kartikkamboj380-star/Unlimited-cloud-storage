# Security Policy

## Reporting

Please open a GitHub issue for anything non-sensitive, or contact the repository owner
directly for sensitive reports. Do not include credentials or other users' data in reports.

## Handling of credentials

- `TELEGRAM_API_ID`, `TELEGRAM_API_HASH`, `TELEGRAM_SESSION`, `TELEGRAM_CHANNEL_ID` are read
  from environment variables only (GitHub Actions secrets in CI). They are **never** logged,
  echoed, persisted to disk, or exposed through the API.
- The Telegram session is treated as a root credential: anyone holding it can read the storage
  channel. Rotate it if it ever leaks (revoke the session in Telegram → Settings → Devices,
  then generate a new string session).
- `JWT_SECRET` is env-only; when unset it is auto-generated once and persisted with `0600`
  permissions inside the data directory.

## Built-in protections

- argon2id password hashing; HS256 JWT with 7-day expiry.
- Per-IP and per-user sliding-window rate limits; login lockout.
- Single-use, short-lived download tickets for native browser streaming.
- Strict Content-Security-Policy (`script-src 'self'`), `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: strict-origin-when-cross-origin`.
- Uploaded HTML/SVG/executable content is downgraded to inert media types when served inline
  (stored-XSS neutralization); default disposition is `attachment`.
- Ownership checks on every file/folder/share query; 404 (not 403) to avoid existence leaks.
- Share links are stored as sha256 hashes, support optional passwords (argon2id), expiry and
  download caps, and are revocable.
- Upload integrity: server-computed sha256, client checksum verification, chunk-level failure
  cleanup (orphan channel messages are deleted).

## Scope notes

The storage channel content is encrypted in transit by MTProto and at rest by Telegram's
infrastructure, exactly as any Telegram chat. Server operators can read stored files by
design (they hold the session) — treat the deployment host as the trust boundary.

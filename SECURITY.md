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
- The **Telegram login broker** (the direct mode) is rate limited per user
  (`RATE_DIRECT_LOGIN_PER_MIN`, default 10/minute): without the limit the
  endpoint could be used to send login codes to strangers or to brute force a
  code, and it would burn the quota of the Telegram account of the operator.
- Single-use, short-lived download tickets for native browser streaming.
- Strict Content-Security-Policy (`script-src 'self'`), `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: strict-origin-when-cross-origin`.
  `connect-src` contains `wss://*.web.telegram.org` - the direct mode talks to
  Telegram from the browser over MTProto and the browser would block the
  transfer otherwise. No other third party is allowed to receive data.
- Uploaded HTML/SVG/executable content is downgraded to inert media types when served inline
  (stored-XSS neutralization); default disposition is `attachment`.
- Ownership checks on every file/folder/share query; 404 (not 403) to avoid existence leaks.
- Share links are stored as sha256 hashes, support optional passwords (argon2id), expiry and
  download caps, and are revocable.
- Upload integrity: server-computed sha256, client checksum verification, chunk-level failure
  cleanup (orphan channel messages are deleted).

## The Telegram session in the browser (direct mode)

In the direct mode the user connects **their own** Telegram account. The
session is as good as the password of that account, so it is handled like a
credential:

- it is kept in the `sessionStorage` of the tab by default - a reload keeps
  it, closing the tab throws it away,
- the user can explicitly ask the device to remember it ("Remember this
  device"); then it lives in the `localStorage` of the browser until the
  account is disconnected,
- the server keeps **no copy** of it - the session is handed to the browser
  exactly once, at the login,
- the login happens on the server (the Telegram API credentials never leave
  it), but the api id/hash of the application are part of the answer: they
  are needed for the MTProto handshake of the browser and they identify the
  *application*, not an account.

## The first account is an administrator

The first account that registers on a fresh instance becomes an administrator
(that is how a new installation is bootstrapped). **Before the instance is
public**: set `ADMIN_EMAILS` to the addresses that should be administrators,
or disable the registration (`REGISTRATION_ENABLED=false`) until you have
registered yourself - otherwise whoever registers first is an administrator.

## Scope notes

The storage channel content is encrypted in transit by MTProto and at rest by Telegram's
infrastructure, exactly as any Telegram chat. Server operators can read stored files by
design (they hold the session) — treat the deployment host as the trust boundary.

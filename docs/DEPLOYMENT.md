# Deployment guide

## 1. What you need

- A private Telegram **channel** (the storage channel) — the session account must be able to post there.
- `api_id` + `api_hash` from [my.telegram.org](https://my.telegram.org) → API development tools.
- A Telethon **string session** for the storage account (see README for the generator snippet).
- The channel id like `-1006019000945` (from Telegram's chat link `https://t.me/c/6019000945/...`).

## 2. Deploy with Docker Compose (any VPS)

```bash
git clone https://github.com/kartikkamboj380-star/Unlimited-cloud-storage skyvault && cd skyvault
cp .env.example .env && nano .env      # fill TELEGRAM_* + JWT_SECRET (openssl rand -hex 32)
docker compose up -d
```

App is live on port **8000**. For HTTPS, uncomment the `caddy` service in `docker-compose.yml`,
create a `Caddyfile` domain mapping (template provided) and set `DOMAIN` + `ACME_EMAIL`.
Caddy issues and renews certificates automatically.

Update later:

```bash
docker compose pull && docker compose up -d
```

## 3. Deploy via GitHub Actions

The `Deploy & Verify` workflow runs on every push to `main`:

1. Builds the multi-stage image and pushes `ghcr.io/kartikkamboj380-star/unlimited-cloud-storage:latest` (uses the built-in `GITHUB_TOKEN`; no extra secrets needed).
2. **Verifies the actual deployment**: pulls that exact published image, boots it with your `TELEGRAM_*` secrets, waits for a healthy `/api/health` (real Telegram connection), then performs a full round trip — register → multi-chunk upload → sha256-verified download → range request → public share → cleanup. The job fails (red ❌) if the real deployment is broken.
3. **Optional SSH deploy**: add repository secrets `SSH_HOST`, `SSH_USER`, `SSH_KEY` (and optionally `SSH_PORT`) pointing to a Linux server with Docker + the `~/skyvault` compose directory, and step 3 will pull and restart the container on your server automatically.

## 4. One-click platform deploys

- **Render**: a `render.yaml` blueprint is included — create a Blueprint instance from the repo, then paste the four `TELEGRAM_*` values into the dashboard.
- **Fly.io**: `fly launch --no-deploy && fly secrets set TELEGRAM_API_ID=... TELEGRAM_API_HASH=... TELEGRAM_SESSION=... TELEGRAM_CHANNEL_ID=... && fly deploy` (a persistent volume is declared in `fly.toml`).

## 5. Verifying a deployment yourself

`scripts/verify_deployment.py` runs a full user journey against a running
deployment and checks the data that comes back out of Telegram (md5 + sha256 of
every downloaded byte range, range requests, download tickets, duplicate
detection, interrupted uploads, multi-user isolation, share links, cleanup):

```bash
python3 scripts/verify_deployment.py --base-url https://your-domain --expect-telegram
```

It prints one `PASS`/`FAIL` line per check and exits non-zero if anything
failed. The same script runs automatically in CI against the container image
(mock storage) and in the *Deploy & Verify* workflow against the real channel.

## 6. Post-deploy checklist

- [ ] `GET /api/health` returns `"status":"ok"` and `"mode":"telegram"`.
- [ ] First registered user becomes admin (subsequent users are members; disable open registration with `REGISTRATION_ENABLED=false` if you want an invite-only instance).
- [ ] Upload a small file and confirm it appears in the Telegram channel as a document.
- [ ] Set a strong `JWT_SECRET` (leave empty only for throwaway installs; it is auto-generated and persisted otherwise).
- [ ] Put the app behind HTTPS (Caddy/Render/Fly handle TLS).

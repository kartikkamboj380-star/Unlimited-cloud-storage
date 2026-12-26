# Deployment guide

## 1. What you need

- A private Telegram **channel** (the storage channel) — the session account must be able to post there.
- `api_id` + `api_hash` from [my.telegram.org](https://my.telegram.org) → API development tools.
- A Telethon **string session** for the storage account (see README for the generator snippet).
- The channel id like `-1006019000945` (from Telegram's chat link `https://t.me/c/6019000945/...`).

Optional, for the extra sign-in buttons:

- A Google OAuth client id (web application) → `GOOGLE_CLIENT_ID`.
- A bot token + bot name from [@BotFather](https://t.me/BotFather) → `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_NAME`
  (the domain must be registered with the bot for the Telegram widget to work).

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
2. **Verifies the actual deployment**: pulls that exact published image, boots it with your `TELEGRAM_*` secrets, waits for a healthy `/api/health` (real Telegram connection), then performs a full round trip — register → upload → sha256-verified download → range request → **resumable upload** → **resume after an interruption** → **multi-user isolation** → public share → cleanup. The job fails (red ❌) if the real deployment is broken. A second container with a 4 MiB part size verifies that a file which spans several Telegram documents is reconstructed correctly.
3. **Publishes an encrypted deployment payload**: the four Telegram secrets (plus optional provider settings) are encrypted for the public key in `deploy/deploy_public_key.pem` (hybrid: a random AES-256-GCM key, wrapped with RSA-OAEP) and pushed to the `deploy-payload` branch as ciphertext. Only a host holding the matching private key can read it — the repository never contains a secret in clear.
4. **Checks the public deployment**: the `PUBLIC_DEPLOY_URL` repository variable is fetched from the outside world and the workflow fails if the app does not answer. Without that variable the check is skipped; a URL can also be passed per run with the `public_url` input (a comma separated list of candidates is accepted) and the number of polls with `public_retries`.
5. **Optional SSH deploy**: add repository secrets `SSH_HOST`, `SSH_USER`, `SSH_KEY` (and optionally `SSH_PORT`) pointing to a Linux server with Docker + the `~/skyvault` compose directory, and step 5 will pull and restart the container on your server automatically.

### Running the app on a host that pulls the encrypted payload

```bash
# on the host (once): fetch + decrypt the payload
python3 scripts/deploy/receive_payload.py --repo <owner>/<repo> --out ~/.skyvault/app.env
# start (and keep) the app
bash scripts/deploy/run_server.sh
```

The payload file is written with mode `0600`; the process reads it and never prints it.

### The deployment key pair

The host key lives in `~/.skyvault/deploy_private.pem` (mode `0600`), the matching
public key is committed as `deploy/deploy_public_key.pem`. The private key is
never in the repository (`deploy/keys/` and `*.pem` are git-ignored).

If the private key is lost the payload cannot be read any more — rotate the
pair and let the workflow publish a new payload:

```bash
# 1. a new pair (4096 bit RSA)
python3 scripts/deploy/rotate_key.py

# 2. copy the private key to the host
install -d -m 700 ~/.skyvault
install -m 600 deploy/keys/deploy_private.pem ~/.skyvault/deploy_private.pem

# 3. commit the new public key and push -> the workflow publishes a new payload
git add deploy/deploy_public_key.pem
git commit -m "chore(deploy): rotate the deployment key pair"
git push

# 4. on the host: fetch + decrypt the new payload again
python3 scripts/deploy/receive_payload.py --repo <owner>/<repo>
```

## 4. The direct mode (no file bytes through the server)

The relay path needs nothing but the four `TELEGRAM_*` values above. The
**direct** path is optional and gives every user their own private Telegram
channel, so that the file bytes travel between Telegram and the device
without ever touching the server.

Nothing has to be configured for it — the storage account creates the private
channel of a user on demand (`GET /api/uploads/direct/channel`) and exports a
single use invite link. The user connects **their own** Telegram account in
the web app; the server brokers the login (the API credentials never leave
it) and hands the session to the browser once.

What to check after enabling it:

```bash
# the plan of a direct file is metadata only
curl -H "Authorization: Bearer $TOKEN" \
     https://your-domain/api/uploads/direct/download/<file_id>

# how many bytes did the server really move?
curl -H "Authorization: Bearer $ADMIN_TOKEN" \
     https://your-domain/api/admin/traffic
```

The proof that the whole path works against the real Telegram account runs
in the deploy workflow (`node --import tsx scripts/verify_direct_download.ts`)
and can be run by hand with the four `TELEGRAM_*` values in the environment.

## 5. One-click platform deploys

- **Render**: a `render.yaml` blueprint is included — create a Blueprint instance from the repo, then paste the four `TELEGRAM_*` values into the dashboard.
- **Fly.io**: `fly launch --no-deploy && fly secrets set TELEGRAM_API_ID=... TELEGRAM_API_HASH=... TELEGRAM_SESSION=... TELEGRAM_CHANNEL_ID=... && fly deploy` (a persistent volume is declared in `fly.toml`).

> **Read the free tiers before you pick one.** Render's free web service has
> an **ephemeral filesystem** (the SQLite catalogue is lost on every
> spin-down), sleeps after 15 minutes and includes only 5 GB of bandwidth per
> month; Fly's free plan needs a credit card and turns into pay-as-you-go
> above $5. The honest comparison of the hosting, storage and database
> options — with the real quotas — is in
> [`PROVIDERS.md`](PROVIDERS.md).

## 6. Verifying a deployment yourself

`scripts/verify_deployment.py` runs a full user journey against a running
deployment and checks the data that comes back out of Telegram (md5 + sha256 of
every downloaded byte range, range requests, download tickets, duplicate
detection, interrupted uploads, resumable uploads and resuming, multi-user
isolation, share links, cleanup):

```bash
python3 scripts/verify_deployment.py --base-url https://your-domain --expect-telegram
```

Stress test with a multi gigabyte file (this really uploads and downloads it):

```bash
python3 scripts/verify_deployment.py --base-url https://your-domain --expect-telegram --giant-size-mb 10240
```

The same script runs in CI — the `Deploy & Verify` workflow accepts a
`giant_size_mb` input (`workflow_dispatch`) for the 10 GiB round trip.

## 7. Operating the app

| Endpoint | Purpose |
| --- | --- |
| `GET /api/health` | liveness + storage state (used by the platform health checks) |
| `GET /api/metrics` | Prometheus-style counters (users, files, bytes, shares, pending uploads) |
| `GET /api/docs` | interactive OpenAPI documentation |
| `POST /api/admin/rebuild` | rebuild the database from the channel captions (disaster recovery) |
| `GET /api/admin/traffic` | the bytes the server really moved, per route (the running cost) |
| `POST /api/admin/traffic/reset` | start the traffic measurement over |

### Measuring the bandwidth

```bash
python3 scripts/benchmark_traffic.py --base-url https://your-domain --size-mb 64
```

The script compares the relayed and the direct path with the same file and
prints how many bytes the server sent in each case. On a real deployment the
direct path needs the `mock-upload` helper, which only exists with the mock
backend — the byte counts of the plan itself are the same in both cases
(about 220 bytes).

Housekeeping runs hourly: trashed files are purged after `TRASH_RETENTION_DAYS`
and abandoned upload sessions are dropped after 72 hours.

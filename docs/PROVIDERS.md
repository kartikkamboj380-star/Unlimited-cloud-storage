# Providers & cost decision record

*Verified on 2026-12-26 against the providers' own pricing and limit pages.
Free tiers change often — every number below carries the date it was read and
the page it came from. Re-check before you rely on it.*

The goal of SkyVault is a **₹0 recurring cost** for a real multi-user
deployment. That is only possible when the *bytes never pass through the
operator's own infrastructure*. This document records which providers were
evaluated, what their real limits are, and why the project ended up where it
did.

---

## 1. The decision in one table

| Layer | Choice | Why |
| --- | --- | --- |
| File bytes | **Telegram Cloud (MTProto)** | Unlimited free storage, no per-GB price, no egress fee. The only free "object store" without a card or a quota that can be deleted. |
| Application server | **Oracle Cloud Always Free** (2 OCPU / 12 GB ARM) or any small VPS | The server only handles metadata when the direct path is used. A 1 GB RAM box is enough. |
| Database | **SQLite (WAL) on that server** | No per-query fee, no storage quota, no cold start, no second service to pay for. |
| CDN / egress | **none needed** | With the direct path the server sends a few hundred bytes of JSON per download. |
| CI/CD | **GitHub Actions** | Standard hosted runners are *free and unlimited* for public repositories. |
| Secrets | GitHub Actions secrets + an encrypted payload | The repository only ever contains ciphertext. |

---

## 2. Storage — where do the bytes live?

### Telegram Cloud — the actual storage layer

> "Any user can upload large files and media, each up to **2 GB** in size and
> enjoy **unlimited storage in the Telegram Cloud for free**."
> — [telegram.org/faq](https://telegram.org/faq)

* **2 GB per file** for a normal account, **4 GB with Telegram Premium**.
* **No total storage limit**, no per-GB price, no egress fee.
* SkyVault therefore **chunks every file** into documents of `PART_SIZE_MB`
  (default 512 MiB, hard-capped below Telegram's 2 GB limit) and stitches
  them back together on download. A 100 GB file becomes ~200 channel
  documents; the user still sees one file.

**Why MTProto and not the hosted Bot API:** the hosted Bot API limits bots to
**50 MB upload and 20 MB download** ([core.telegram.org/bots/api](https://core.telegram.org/bots/api)).
That is useless for a drive. Only a *user* session (MTProto) can move
gigabytes, so SkyVault speaks MTProto in the backend and — in the direct
mode — in the browser.

**Honest limits of this choice:**

* Telegram is a messaging service, not an object store. The files live in a
  channel; the API is not a stable storage contract and Telegram can change
  limits without notice (they publish no storage quota at all).
* A document is only readable by a **member of the channel**. That is exactly
  what gives SkyVault its per-account isolation, but it also means the
  storage account must stay in the channel.
* FloodWait: Telegram throttles message creation. The uploader sleeps and
  retries instead of failing (a 100 GB file creates ~200 documents).
* The backend holds the storage account's auth key, so it **cannot** be
  handed to a browser. The direct mode solves this by giving every *user*
  their own channel and their own session.

### Object storage — the honest comparison

| | Cloudflare R2 | Backblaze B2 | SkyVault's answer |
| --- | --- | --- | --- |
| Free storage | **10 GB-month** (Standard) | **first 10 GB** always free | unlimited (Telegram) |
| Free egress | **unlimited** (S3 API, Workers API, r2.dev) | free up to **3× the average monthly stored data**, then **$0.01/GB** | 0 (direct path) / one file per download (relay path) |
| Operations | 1 M Class A + 10 M Class B free per month | Class A/B/C **free** for pay-as-you-go | – |
| Price above the free tier | $0.015/GB-month, **$0.0185 from 2027** for new subscriptions | $6.95/TB/month | – |
| Card required | yes | yes (public buckets need a payment history) | – |
| Practical limit | **10 GB** | **10 GB** (and 30 GB of egress) | the storage limit is the account's own Telegram quota |

Sources: [developers.cloudflare.com/r2/pricing](https://developers.cloudflare.com/r2/pricing/),
[backblaze.com/cloud-storage/pricing](https://www.backblaze.com/cloud-storage/pricing/).

**Conclusion:** object storage at a free tier tops out at **10 GB**. That is
a demo, not a drive. R2's *unlimited free egress* is the most interesting
number in the whole comparison — if a deployment ever outgrows Telegram, the
migration target is R2 (the code only touches the storage through
`app/services/storage_base.py`).

---

## 3. The application server — where does the code run?

The server does three things: authentication, the catalogue, and (only in the
*relay* mode) the file bytes. With the **direct** mode it does metadata
only, so a very small box is enough.

| Provider | Free offer | The catch |
| --- | --- | --- |
| **Oracle Cloud Always Free** | 2 OCPU / 12 GB RAM (Ampere A1), 200 GB block volume, ~10–50 Mbps | The allowance was **halved from 4 OCPU / 24 GB in June 2026** and is enforced since 2026-08-18. Idle instances (95th percentile CPU < 20 % over 7 days) **may be reclaimed**. Card required. |
| **Render (free web service)** | 0.1 CPU / 512 MB, 750 instance hours/month | **Spins down after 15 min**, and the filesystem is **ephemeral — the SQLite database is lost** on every spin-down/redeploy. Only **5 GB/month** bandwidth, then $0.15/GB. Free Postgres **expires after 30 days**. Render itself says free instances are not for production. |
| **Fly.io (Free plan, back since 2026-11-23)** | $5 of usage per month, 3 Machines, 5 GB volumes | **A card is required** and the allowance is *not* a cap: above $5 the whole month is billed as PAYG. Egress $0.02/GB. |
| **Koyeb** | 1 free web service (512 MB, 2 GB SSD) for existing orgs | **Closed to new users since 2026-02-26** — new sign-ups must buy Pro ($29/mo). Card required. |
| **Railway** | $5/month credit, 1 vCPU / 0.5 GB, 0.5 GB volume | Tiny; not a real disk. |
| **Replit / Heroku** | Starter / free dynos **withdrawn** for new users in 2026 | – |

Sources: [docs.oracle.com/…/freetier_topic-Always_Free_Resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm),
[render.com/docs/free](https://render.com/docs/free), [docs.fly.io/about/free-plan](https://docs.fly.io/about/free-plan/),
[koyeb.com/docs/faqs/pricing](https://www.koyeb.com/docs/faqs/pricing).

**Conclusion:** Oracle Always Free is the only *always-on* free host with
enough RAM to run the backend plus its MTProto connections. A 2 OCPU / 12 GB
ARM instance is ~10× more than SkyVault needs. Render/Koyeb/Fly are fine for
a **demo**, but their ephemeral filesystem or sleep behaviour breaks the
SQLite catalogue, and Render's 5 GB/month of bandwidth is exactly the cost
the direct path exists to avoid.

### The number that decides it

The monthly cost of a deployment is dominated by **egress**, not by the
compute. A 512 MB / 0.1 CPU box is free anywhere; but a single user who
downloads 20 GB per month through the relay path already exceeds Render's
free bandwidth. With the direct path the same user costs the operator
**219 bytes** of server traffic per download (measured — see
[`docs/BENCHMARKS.md`](BENCHMARKS.md)).

---

## 4. The database

| Option | Free offer | The catch |
| --- | --- | --- |
| **SQLite (WAL) on the same box** | unlimited rows, no per-query fee, no network hop | one writer at a time; horizontal scaling needs a migration |
| Supabase Free | 500 MB/project | **pauses after inactivity**, 2 projects max |
| Neon Free | 100 CU-hours, 1 GB | scales to zero, cold starts |
| Turso Free | 5 GB, 500 M reads, 10 M writes/month | read/write quotas |
| Cloudflare D1 | 500 MB/database, 5 M reads + 100 K writes/day | daily quotas |

Sources: [supabase.com/pricing](https://supabase.com/pricing),
[neon.com/pricing](https://neon.com/pricing), [turso.tech/pricing](https://turso.tech/pricing),
[developers.cloudflare.com/d1/platform/limits](https://developers.cloudflare.com/d1/platform/limits/).

**Conclusion:** SkyVault stores **metadata only** (users, folders, file
records, part lists, upload sessions, shares, audit log). That is kilobytes
per user, not gigabytes. SQLite in WAL mode is the simplest thing that works
and it removes an entire service from the cost model. `db.py` keeps the
engine in one place so a Postgres swap is a one-line change.

---

## 5. P2P, compression and dedupe — what was *not* used and why

| Idea | Verdict | Reason |
| --- | --- | --- |
| **WebRTC data channels** | not used | They avoid the server only while *both* peers are online; a TURN fallback relays the bytes anyway. A drive must be reachable when the other side is asleep. Telegram already provides that, asynchronously. |
| **Compression** | not used | The bytes are stored in Telegram as documents, which are already compressed media. Compressing user data twice costs CPU on both ends and breaks the "the file comes back byte-identical" guarantee. |
| **Deduplication** | partly | A client-side SHA-256 check skips an upload of a file that is already in the account (bounded to 64 MiB in the browser so memory stays flat). A content-addressed global store would leak *who* has what across accounts and would break the isolation guarantee. |
| **CDN** | not used | With the direct path there is nothing to cache at the edge. |
| **Hosted Bot API** | rejected | 50 MB up / 20 MB down. |
| **Telegram Premium** | not required | It only raises the per-file limit to 4 GB; SkyVault chunks at 512 MiB, so Premium changes nothing. |

---

## 6. What ₹0 really means

**₹0 is reached when:**

* the application runs on a free always-on host (Oracle Always Free) **or**
  on hardware you already own, **and**
* the users use the **direct** path, so the server moves no file bytes, **and**
* the CI runs on GitHub Actions (free and unlimited for public repositories),
  **and**
* the deployment payload is delivered through GitHub Actions secrets (free).

**₹0 stops being true when:**

| Trigger | Consequence |
| --- | --- |
| Users only use the **relay** path | every download costs the operator the full file size in egress |
| The deployment leaves the free host | $3–7/month for a small VPS is the realistic floor |
| The catalogue outgrows SQLite | a managed database ($0–19/month) |
| The free host reclaims the instance (Oracle idle rule) | the service is down until it is restarted |
| Storage outgrows Telegram's practical limits | R2 at $0.015–0.0185/GB-month above 10 GB |

**The unavoidable overage, calculated honestly:** a deployment that serves
more than the free host's 12 GB of RAM needs (it does not), or that keeps
more than 10 GB of *metadata* (it does not), pays nothing. The only line
item that scales with usage is **egress**, and the direct path removes it
from the operator's bill entirely — the bytes travel between Telegram and
the user's device, never across a billable link.

---

## 7. Re-verification checklist

Before every release, re-read the primary sources:

1. <https://developers.cloudflare.com/r2/pricing/> — free storage, egress, operation quotas
2. <https://www.backblaze.com/cloud-storage/pricing> — first 10 GB, egress multiplier
3. <https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm> — OCPU/GB hours, block volume, idle reclamation
4. <https://render.com/docs/free> — instance hours, bandwidth, ephemeral filesystem
5. <https://docs.fly.io/about/free-plan/> — $5 allowance, card requirement
6. <https://telegram.org/faq> — 2 GB per file, unlimited cloud storage
7. <https://docs.github.com/billing/managing-billing-for-github-actions/about-billing-for-github-actions> — free runners for public repositories

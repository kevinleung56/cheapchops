# Hosting options for cheapchop (API, Postgres, ingestion, raw snapshots and PWA)

**Checked:** 2026-12-26 (Australia/Sydney). **Method:** desk research against provider pricing, limits and documentation pages; no accounts were created, nothing was deployed, no payment details were entered, and no repository code was changed by this research. Prices are in **USD** unless stated, exclude tax/GST, and are for new accounts on the checked date. "Free" below means a standing free tier or allowance, not a time-limited trial, unless stated otherwise. Public APIs were queried for Northflank regions/plans and Vultr/Linode plan prices. Third-party pages are cited only where marked as secondary; advertising and sponsored results were ignored.

**Caveats:** free-tier eligibility, regional capacity, prices and limits change often. Some official pages contradict each other (noted below), and some Sandbox/overage behaviour is simply not documented. Treat the cost figures as planning estimates and re-check at signup. "Sydney" means the provider's Sydney region; nearby Australian regions are flagged separately.

**Repo state note:** this research was carried out while the PWA was being added, then reconciled with the finished working tree: `web/` (HTML/CSS/JS PWA, manifest, service worker, icons), `CHEAPCHOP_CORS_ORIGINS`, `CHEAPCHOP_WEB_DIR`, the StaticFiles mount in `cheapchop/api/app.py`, and `COPY web ./web` in the `Dockerfile` are now present (not yet deployed or pushed when this note was written). The hosting recommendations below have not been re-verified against the deployed image, and nothing was signed up, deployed or billed.

**Scheduler update (2026-12-26):** the repo now schedules ingestion with `cheapchop ingest tick --source all` every 15–30 minutes, not a twice-daily `ingest run --source all`. The tick is cheap and makes no retailer request unless a source is due; it stores due times/cooldowns in `source_schedules`. ALDI runs its full plan every 12 h when due; Coles is adaptive (at most one robots-allowed request per due event, with persisted 4h → 12h → 24h → 48h challenge cooldowns). Alerts/health are visible through `/v1/sources` (`schedule` field) and `cheapchop sources status`. The Northflank recipe and practical scheduling rules below are updated for this; a few cost/alternative notes still mention the earlier twice-daily model.

## Bottom line

| Need | Best free-if-possible pick | Low-cost fallback |
| --- | --- | --- |
| API compute + HTTPS | **Northflank Developer Sandbox** service, region `australia-southeast` (**Melbourne**, not Sydney) | Vultr Cloud Compute 1 GB in **Sydney**, US$5/mo |
| PWA hosting | **Same FastAPI container** via `StaticFiles` (one origin, no CORS) — or Cloudflare Pages free if the PWA is split out | Caddy on the same VPS serving PWA + API |
| PostgreSQL 16 | Northflank Postgres 16 addon (inside the US$20/mo Sandbox allowance); **Neon Free** in Sydney if using another compute host | Postgres 16 container on the VPS |
| Persistent raw snapshots | Northflank persistent volume mounted at `/data` on API service and ingest job | VPS disk |
| Scheduled ingestion (adaptive tick) | Northflank cron job running `cheapchop ingest tick --source all` every 15–30 minutes (usually a no-op; only due sources fetch) | `cron`/systemd timer on the VPS |
| Approximate cost | **US$0** if resource usage stays under US$20/mo; card required for identity checks | ~US$5/mo + optional domain |

**Recommendation:** start with **Northflank Sandbox**, with one Docker image serving both the API and the PWA at `/`, one Postgres 16 addon, one persistent volume at `/data`, and one cron job using the same image and volume. It is the only candidate checked that combines an always-on Docker service, managed PostgreSQL, a precise timezone-aware scheduler and persistent storage in a standing free allowance, on one platform, for a small personal project. Its two important compromises are that the managed Australian region is **Melbourne** (GCP `australia-southeast2`, per Northflank's public regions API), not Sydney, and that the US$20/mo allowance requires a card and its overage enforcement is not fully documented.

- **Runner-up if you want truly zero usage cap and Sydney:** **Oracle Cloud Always Free** with a VM in Sydney (`ap-sydney-1` as home region), Docker Compose, Postgres 16 in a container, Caddy and a timezone-aware timer, PWA served same-origin. It is free indefinitely and self-managed, but Oracle may reclaim idle Always Free instances, A1 capacity is not guaranteed ("out of host capacity" is a documented error), and you own backups/security/upgrades.
- **Runner-up if Northflank's cap/card is unacceptable:** **Google Cloud Run (Sydney) + Neon Free (Sydney) + Cloud Scheduler + a GCS bucket mounted at `/data`**. This uses always-free allowances that do not expire, but needs a billing account and is "near-free", not guaranteed zero: Sydney is Tier 2, GCS free tier is US-only, and egress/overage is billed.
- **Low-cost fallback:** a US$5/mo **Vultr Cloud Compute 1 GB in Sydney** (also Linode Nanode 1 GB, US$5/mo list) running Docker Compose with Caddy, Postgres 16, a PWA served same-origin and a Sydney-timezone systemd timer. This is the lowest-friction, closest-to-local-compose fallback and costs less than a Hetzner Singapore VM.

Do not rely on Render Free, Koyeb Free or Railway Free for this workload (reasons below).

## What must be hosted

- **API:** Python 3.12 / FastAPI, built from the existing `Dockerfile`, default command `cheapchop serve --host 0.0.0.0 --port 8000`. Read-only `/v1/*` endpoints plus open `/health`.
- **PWA:** static HTML/CSS/JS, manifest, service worker and icons in `web/`, copied into the Docker image at `/app/web` and served at `/`. The hosting steps below describe what the host must provide.
- **PostgreSQL 16:** schema managed by Alembic; `cheapchop db upgrade` finds `alembic.ini` and `migrations/` in `/app` in the Docker image. `cheapchop seed load` upserts seed data, then `cheapchop mappings import` loads active confirmed mappings from `config/mappings.yml` and bootstraps missing SKUs.
- **Database URL format:** SQLAlchemy + psycopg 3, so the URL must start with `postgresql+psycopg://`. Managed providers commonly hand out `postgresql://` or `postgres://`; rewrite the scheme. URL-encode special characters in the password.
- **Scheduled ingestion:** `cheapchop ingest tick --source all` every 15–30 minutes. Tick state is persisted, so most ticks make no request: ALDI runs when its ~12 h interval is due; Coles makes at most one request per due event and backs off on challenges. `cheapchop ingest run --source all` remains an explicit full run for ad-hoc use. A tick exits non-zero only when an attempted source fails.
- **Raw snapshots:** `CHEAPCHOP_RAW_DATA_DIR` (set to `/data/raw` in the image). Snapshots are content-addressed local files written by ingestion; `cheapchop ingest replay <run-id>` needs those files on the machine running the replay. The database stores references to them. Nothing in the app writes raw snapshots to object storage.
- **Authentication:** binding off-loopback requires `CHEAPCHOP_API_TOKEN`; the middleware returns 401 for `/v1/*` without `Authorization: Bearer <token>`. `/health` is open. There is still **no unauthenticated public read mode** (`cheapchop serve` refuses to start off-loopback without a token). CORS is off by default and is enabled only when `CHEAPCHOP_CORS_ORIGINS` is set (see the PWA section).

## Compute and app platforms

| Option | What "free" actually is (checked 2026-12-26) | Sydney region? | Sleep / cold start | Persistent disk on free tier | Scheduler on free tier | Egress / main limit | Fit |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **Northflank Developer Sandbox** | US$0; 2 services, 2 jobs, 1 database; up to **US$20/mo** of Northflank Cloud resources; card required; no expiry stated | **No** — `australia-southeast` maps to GCP `australia-southeast2` (**Melbourne**); no `ap-sydney-2`-style option on managed cloud | None; "Always on, no sleeping" | Yes; volumes, including Multi Read/Write shared across services and jobs, billed within the US$20 allowance | 2 cron jobs; IANA `timeZone` and concurrency policy | US$0.06/GB egress counts toward the US$20 allowance; "No unexpected charges" claimed, overage mechanics not documented | **Best free-if-possible** |
| **Fly.io Free** | US$0 plan: without card, US$1 one-time credit valid 7 days and machines stop after 5 min; **with card, US$5 usage every month**; max 3 Machines, 5 GB per volume, 1 member, one Managed Postgres cluster on the US$4 Developer plan | Yes (`syd`) | Configurable auto-stop/auto-start; without card each Machine stops after 5 min even if busy | Yes; volumes US$0.15/GB-month, max 5 GB each | No precise built-in cron: "scheduled Machines" are fuzzy hourly/daily/weekly/monthly; use Supercronic in-container or an external trigger | APAC egress US$0.04/GB; **if US$5 is used up the org moves to Developer and the whole month is billed from the first cent** | Possible with Neon, but tight and has a billing cliff |
| **Oracle Cloud Always Free** | Free for life of account in home region; trial US$300 for 30 days; phone + card required at signup, card not charged unless upgraded | **Yes**, if Sydney (`ap-sydney-1`) is chosen as home region at signup; home region cannot be changed later | None, but **idle instances may be reclaimed** | 200 GB block storage total (boot + block volumes) and 5 volume backups | Full cron/systemd on the VM | 10 TB/month outbound; 2 AMD micro VMs (1/8 OCPU, 1 GB, 50 Mbps each) or A1 **2 OCPU / 12 GB** total | Best zero-cap free path; self-managed; reclaim/capacity risk |
| **Google Cloud Run** | Always-free monthly allowances + US$300/90-day trial; billing account/card needed. Request-based services: 180k vCPU-s, 360k GiB-s, 2M requests; jobs: 240k vCPU-s, 450k GiB-s; instance-based services: 240k/450k. Free tier is applied as a spending discount **using Tier 1 pricing** | Yes (`australia-southeast1`), but **Tier 2** pricing means the free allowance buys less | Scale to zero; cold starts; no sleep problem for API | No local persistent disk; GCS bucket can be mounted at `/data` via Cloud Storage FUSE | Cloud Scheduler: **3 jobs/month free per billing account** (paused jobs count), timezone supported | 1 GB/month free outbound only from North America; Sydney egress and Sydney GCS are paid; free tier has no end date but can change with 30 days' notice | Good runner-up if a split stack and billing account are acceptable |
| **Render** | Free web service 0.1 CPU / 512 MB, 750 instance-hours/workspace/month; Free Postgres 1 GB | **No** — regions are Oregon, Ohio, Virginia, Frankfurt, Singapore | Free web spins down after 15 min without inbound traffic; ~1 min wake | **No** — free web filesystem is ephemeral, no persistent disks | **No** — cron jobs start at US$1/mo minimum; background workers paid | Hobby workspace 5 GB/month bandwidth; free services may be suspended for high outbound use | Not viable as the backend; static PWA only |
| **Koyeb** | Docs still list one free web service (0.1 vCPU, 512 MB, 2 GB SSD) and free Postgres (5 active hours/mo, 1 GB), but since Feb 2026 **new users can only sign up for paid Pro (US$29/mo) or above** and must add a card | **No** — Frankfurt, Washington DC, Singapore, Tokyo, Paris, N. Virginia; free service only Frankfurt or Washington DC | Free instance scales to zero when idle (idle timer not stated on the official pages fetched) | No volumes on the free instance | No Worker service on free instance | 100 GB/month outbound | **Not free for new accounts** |
| **Railway** | Free plan: US$0, US$5 of resource usage/month, no card; services **sleep when idle**; cron jobs and region choice **not available on Free** (30-day Trial only). Hobby US$5/mo includes US$5 usage and always-on | **No** — US West, US East, Amsterdam, Singapore | Free services sleep; Hobby always-on | Free: one volume, 0.5 GB; Hobby: up to 5 GB | Not on Free; Hobby cron exists but schedules are evaluated in UTC and minimum interval is 5 min | Usage-based; no Sydney | Not suitable on Free |
| **Vultr / Linode Sydney VPS** (fallback) | No free tier; Vultr Cloud Compute 1 vCPU / 1 GB / 25 GB / 1 TB at **US$5/mo** in `syd` and `mel`; Linode Nanode 1 GB at US$5/mo list | **Yes** (Vultr `syd` verified in public plans API; confirm Linode Sydney stock at order) | None | 25 GB SSD | Full cron/systemd | 1 TB/month included | **Best low-cost fallback** (~US$5/mo) |
| **Hetzner** (comparison) | No free tier | **No** — Germany, Finland, USA, Singapore | None | 20–40 GB NVMe | Full cron/systemd | Singapore includes 0.5 TB on small plans | Singapore CPX12 is €15.99/mo excl. VAT, so a US$5 Sydney VPS is cheaper and closer |

### Platform notes and gotchas

**Northflank**
- [Pricing](https://northflank.com/pricing) lists Sandbox as free, 2 services, 2 jobs, 1 database, up to **US$20/mo of resources on Northflank Cloud**, "Always on, no sleeping", and "No unexpected charges"; a valid payment method is required to prevent abuse. The [billing docs](https://northflank.com/docs/v1/application/billing/pricing-on-northflank) confirm 2 services, 2 jobs, 1 addon and say the free tier "should not be used for production applications".
- The public [regions API](https://api.northflank.com/v1/regions) maps `australia-southeast` to `{"id":"gcp","region":"australia-southeast2"}`, which is **Melbourne**, not Sydney. Northflank's docs explicitly say the project region cannot be changed after creation ([deploy to a region](https://northflank.com/docs/v1/application/run/deploy-to-a-region)). Latency Melbourne–Sydney is low, so this is acceptable for an Australian personal app, but do not describe it as Sydney hosting.
- Compute plan prices from Northflank's public [plans API](https://api.northflank.com/v1/plans): `nf-compute-10` (0.1 vCPU / 256 MB) US$2.70/mo, `nf-compute-20` (0.2 / 512 MB) US$5.40/mo, `nf-compute-50` (0.5 / 1 GB) US$12/mo. Other rates: memory US$0.00833/GB-hour, persistent disk US$0.11657/GiB-month, egress US$0.06/GB ([pricing](https://northflank.com/pricing)).
- **Uncertainty:** the pricing comparison labels Sandbox compute as "Limited", and no page states the maximum compute plan or exactly what happens when the US$20/mo resource value is reached. "No unexpected charges" suggests workloads stop rather than surprise-bill, but this is not spelled out. Keep the stack around US$10–US$16/mo by list rates and set a billing alert; confirm the cap behaviour in the console or with support before depending on it.
- Cron jobs are real recurring jobs: job settings accept an IANA `timeZone`, `schedule`, `concurrencyPolicy` (`forbid` = do not start the next run while one is active) and `activeDeadlineSeconds` ([API job schema](https://northflank.com/docs/v1/api/project/jobs/create-job)). Free jobs allow one active run at a time ([quotas](https://northflank.com/docs/v1/application/billing/resource-plans-and-quotas)).
- Persistent volumes support Single Read/Write or **Multi Read/Write across services, jobs and replicas** ([add a volume](https://northflank.com/docs/v1/application/databases-and-persistence/add-a-volume)). The volumes API allows attaching a volume to an object of type `service` or `job` ([attach volume](https://northflank.com/docs/v1/api/project/volumes/attach-volume)).
- PostgreSQL versions 18 through 12 are available, including **16**; backups are listed as included ([deploy a database](https://northflank.com/docs/v1/application/databases-and-persistence/deploy-a-database)).

**Fly.io**
- The [Free plan doc](https://docs.fly.io/about/free-plan) is explicit: every new account starts Free; without a card you get US$1 that expires after 7 days and *each Machine stops after 5 minutes of continuous runtime even if busy*; with a card you get US$5 of usage on the 1st of each month, 3 Machines, 5 GB maximum per volume, 3 Sprites, one Managed Postgres cluster on the US$4 Developer plan. If the US$5 runs out, the organisation is automatically moved to Developer and **the whole month is billed at standard rates from the first cent**. That is a free tier with a cliff, not a hard cap.
- [Resource pricing](https://docs.fly.io/about/pricing): shared-cpu-1x Machines in Ashburn (`iad`) are US$2.19/mo at 256 MB, US$3.69/mo at 512 MB, US$6.70/mo at 1 GB; prices vary by region (the official example prices Singapore 1 GB at US$8.50 vs US$6.70 in Ashburn). Sydney (`syd`) is listed in the [regions reference](https://docs.fly.io/reference/regions), but I did not find a published Sydney-specific monthly figure; treat Sydney as higher than Ashburn. Add volumes at US$0.15/GB-month and APAC egress at US$0.04/GB. A 512 MB Sydney Machine plus a volume is likely close to the full US$5; a US$4 Managed Postgres cluster plus a Machine in Sydney is not comfortably inside US$5.
- Scheduling: `fly machine run --schedule` only accepts fuzzy `hourly`, `daily`, `weekly` or `monthly` intervals counted from first start; it is explicitly not for precise timing and scheduled Machines cannot be started manually via the API ([Machines docs](https://docs.fly.io/machines/flyctl/fly-machine-run)). For 06:00/18:00 you would run Supercronic inside an always-on container (needs a small entrypoint change) or use an external trigger. The existing `fly.toml` has `auto_stop_machines = "stop"` and `min_machines_running = 0`, so an in-container scheduler would not run while the Machine is stopped; set it always-on or move the schedule out.
- Verdict: technically a free path exists with a card (256/512 MB Fly Machine in `syd` + volume + **Neon Free** for PostgreSQL, scheduled by Supercronic or GitHub Actions), but the margin under US$5 is thin and the overage rule is harsh. It is a reasonable experiment, not the top recommendation.

**Oracle Cloud Always Free**
- Official [Free Tier docs](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier.htm): the trial gives US$300 for up to 30 days; most users need a mobile number and a credit card to sign up, and the card is not charged unless you upgrade. Always Free resources remain after the trial. Choose the **home region** carefully: Always Free compute can only be created in the home region, and it cannot be changed later.
- Current [Always Free resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm) (the allowance was **reduced in 2026**; older guides saying 4 OCPU / 24 GB are stale): Ampere A1 `VM.Standard.A1.Flex` gets 1,500 OCPU-hours and 9,000 GB-hours per month, equivalent to **2 OCPUs and 12 GB** for Always Free tenancies; up to two AMD `VM.Standard.E2.1.Micro` instances (1/8 OCPU, 1 GB, 50 Mbps internet); 200 GB block volume storage **including boot volumes**; five volume backups; 10 TB/month outbound; 20 GB object storage. A1 capacity is not guaranteed: "out of host capacity" is a documented normal condition and the docs suggest trying another availability domain, waiting, or upgrading to Pay As You Go.
- **Idle reclamation:** Oracle "may reclaim" Always Free compute instances that are idle over a 7-day period: CPU 95th percentile under 20%, network under 20%, and (A1 only) memory under 20%. cheapchop's small scheduled ticks and low-traffic API may fall under those thresholds. Reclamation is a real risk for this workload; do not assume a small cron keeps the VM "active enough".
- There is no free managed PostgreSQL on Oracle; the free databases are Oracle Autonomous AI Database, NoSQL and MySQL HeatWave. PostgreSQL 16 would be a container on the VM, which keeps costs at zero but makes you responsible for backups, upgrades and TLS.

**Google Cloud Run**
- [Cloud Run pricing](https://cloud.google.com/run/pricing): free allowances are per billing account, reset monthly, and are applied as a spending-based discount using Tier 1 pricing. Sydney (`australia-southeast1`) and Melbourne are Tier 2, so the same dollar allowance covers less usage. Services (request-based) get 180k vCPU-s, 360k GiB-s and 2M requests; jobs get 240k vCPU-s and 450k GiB-s; instance-based services get 240k/450k. The [Free Tier docs](https://docs.cloud.google.com/free/docs/free-cloud-features) say the free tier has no end date but Google may change it with 30 days' notice; a billing account is required, and usage above the limits is billed. New customers get a 90-day US$300 trial, which is not a long-term free tier.
- Cloud Run scales to zero and has no persistent local disk. **Cloud Storage volume mounts** solve raw snapshots: both services and jobs can mount a GCS bucket (Cloud Storage FUSE) at a path without changing the container ([job volume mounts](https://docs.cloud.google.com/run/docs/configuring/jobs/cloud-storage-volume-mounts)). GCS's 5 GB free tier applies only to `us-east1`, `us-west1`, `us-central1`; a Sydney bucket is paid (small for this data, but not zero).
- Cloud Scheduler gives **3 jobs/month free per billing account**, then US$0.10/job/month ([pricing](https://cloud.google.com/scheduler/pricing)). It supports time zones and can invoke a Cloud Run job with OAuth ([run jobs on a schedule](https://docs.cloud.google.com/run/docs/execute/jobs-on-schedule)). The free tier for Cloud Run outbound data is 1 GB/month from North America only; Sydney egress is charged.
- Artifact Registry has a 0.5 GB/month free allowance and Cloud Build has 2,500 e2-standard-2 build-minutes/month free in the default pool ([free features](https://docs.cloud.google.com/free/docs/free-cloud-features)). A small Python image fits, but check the allowance if you add layers or keep many tags.
- Verdict: reliable and scale-to-zero, but it is a four-service stack (Cloud Run service + job + Scheduler + GCS, plus external Neon) with a billing account. Good runner-up, not the simplest "free" answer.

**Render**
- [Free deployment docs](https://render.com/docs/free): free web services have 0.1 CPU, 512 MB, 750 instance-hours per workspace per calendar month, spin down after 15 minutes without inbound traffic and take about a minute to wake; free web services have an ephemeral filesystem, cannot attach persistent disks, cannot receive private network traffic, and support shell access not at all. Free Postgres is limited to one database per workspace, 1 GB, **expires 30 days after creation**; after expiry there is a 14-day grace period to upgrade before the database and data are deleted; no backups, no connection pooling.
- [Cron jobs](https://render.com/docs/cronjobs) have a US$1/month minimum per cron job service; [pricing](https://render.com/pricing) shows free web US$0, paid web from US$7/mo, Postgres from US$6/mo, cron billed per minute. [Regions](https://render.com/docs/regions) are Oregon, Ohio, Virginia, Frankfurt and Singapore — no Sydney. Hobby includes 5 GB/month bandwidth.
- Verdict: a Free Render Postgres and an in-process schedule on a Free web service cannot meet the requirement; Render Static Sites could host the PWA, but Cloudflare Pages is better for a purely static PWA.

**Koyeb**
- Koyeb's [pricing FAQ](https://www.koyeb.com/docs/faqs/pricing) (last updated May 2026) still lists one free web Service in Frankfurt or Washington DC (512 MB, 0.1 vCPU, 2 GB SSD) and one free PostgreSQL database limited to **5 active hours per month** and 1 GB. Its [regions](https://www.koyeb.com/docs/reference/regions) are Frankfurt, Washington DC, Singapore, Tokyo, Paris, N. Virginia and preview San Francisco — no Sydney.
- Koyeb's February 2026 [announcement](https://koyeb.com/blog/koyeb-is-joining-mistral-ai-to-build-the-future-of-ai-infrastructure) says new users can only sign up for Pro/Scale/Enterprise and must add a valid payment method; Pro is US$29/mo with US$10 of compute included. Koyeb's docs note the free instance scales to zero and offers no volumes or Worker service ([pricing FAQ](https://www.koyeb.com/docs/faqs/pricing); [instances](https://www.koyeb.com/docs/reference/instances)).
- Verdict: not a free option for a new account, and not suitable for scheduled ingestion regardless.

**Railway**
- The [Free plan docs](https://docs.railway.com/pricing/free-plan) say Free costs US$0 and includes US$5 of resource usage each month with no credit card, but services **sleep when idle**, and **cron jobs and region choice are not included** (those are Trial-only). New accounts get a 30-day Trial with US$5 once; a [volume](https://docs.railway.com/volumes/reference) is 0.5 GB on Free/Trial. Hobby is US$5/month including US$5 of usage; cron jobs exist on Hobby but are evaluated in UTC with a 5-minute minimum ([cron](https://docs.railway.com/cron-jobs)). [Regions](https://docs.railway.com/deployments/regions) are California, Virginia, Amsterdam and Singapore — no Sydney.
- Verdict: not free for an always-on app with scheduled ingestion. Hobby is a plausible paid PaaS fallback, but Singapore is the nearest region and cron is UTC-only.

**VPS fallback and Hetzner**
- Vultr's public plans API (`https://api.vultr.com/v2/plans?type=vc2`, queried 2026-12-26) lists `vc2-1c-1gb`: 1 vCPU, 1024 MB RAM, 25 GB disk, 1024 GB bandwidth, **US$5/mo**, available in `syd` and `mel`. Linode's public types API lists Nanode 1 GB at US$5/mo (25 GB disk, 1 TB transfer); confirm Sydney stock at order. [Vultr pricing](https://www.vultr.com/pricing/), [Linode pricing](https://www.linode.com/pricing/).
- Hetzner has no Sydney region; its [Singapore page](https://www.hetzner.com/cloud-singapore) shows CPX12 (1 vCPU / 2 GB / 40 GB, 0.5 TB) at €15.99/mo excl. VAT, so it is neither cheaper nor closer than a US$5 Sydney VPS. Hetzner's cheaper EU plans are far from Australia.
- A 1 GB VPS is enough for Postgres 16 + FastAPI + Caddy + cron if memory is kept tight (set Postgres `shared_buffers` low, e.g. 128 MB). It is the only option here that reproduces local `docker compose` almost exactly.

## PostgreSQL options

| Option | Free allowance | Expiry / pause behaviour | Sydney | Card | Verdict |
| --- | --- | --- | --- | --- | --- |
| **Northflank Postgres 16 addon** | Counted inside Sandbox's US$20/mo resource allowance; smallest addon (e.g. 0.1 vCPU / 256 MB / 10 GB) estimated ~US$3.90/mo at published rates | No expiry stated for the addon; stays with the Sandbox; backups supported | No (Melbourne region) | Yes (Sandbox) | Best integrated option |
| **Neon Free** | 1 GB storage per project (20 GB account cap), 100 CU-hours per project/month, 5 GB public network transfer per project/month, up to 2 CU (8 GB RAM), 100 projects, 10 branches | No inactivity pause. Compute sleeps after **5 min idle** (cannot disable on Free) and wakes on next query; if compute or transfer allowance is exhausted, compute is suspended until next billing period, data not deleted. Instant restore 6 h (up to 1 GB changes); 1 manual snapshot; no scheduled backups on Free | **Yes** (`aws-ap-southeast-2`) | No | Best standalone free Postgres |
| **Supabase Free** | 500 MB database per project, 2 active projects, shared CPU / 500 MB RAM, 5 GB egress + 5 GB cached egress, 1 GB file storage | **Paused after 7 days of low activity**; a few DB requests per day usually prevents it. No automatic backups. Can restore a paused project from the dashboard | **Yes** (`ap-southeast-2`) | No | Acceptable backup DB, but 500 MB and pause risk make Neon preferable |
| **Render Free Postgres** | 1 GB storage, 256 MB RAM, 100 connections, one free DB per workspace | **Expires 30 days after creation**; 14-day grace then deleted | No (Singapore nearest) | Not required for free DB | Not viable ongoing |
| **Aiven Free** | 1 CPU, 1 GB RAM, 1 GB disk per service; no time limit | Aiven may power off an idle free service (can be powered back on); single backup for disaster recovery | Region chosen by Aiven (not selectable; don't assume Sydney) | No | Not recommended when region matters; 1 GB is tight |
| **Fly Managed Postgres Developer** | US$4/mo cluster, counts toward Free plan's US$5/mo usage; two-node cluster, up to 5 GB storage, 20 connections | Pauses only when there are no client connections; a live app connection keeps it awake | **Yes** (MPG available in `syd`) | Yes (Free plan) | Leaves only US$1 for app compute, so not a full free stack in Sydney |
| **Oracle self-hosted PostgreSQL 16** | Runs in a container on the Always Free VM; uses the 200 GB block storage | No managed expiry, but you own backups/upgrades | **Yes** if Sydney is home region | Yes (signup) | Good only as part of the Oracle VM path |
| **Railway / Cloud SQL / most "free" managed DBs** | Railway is usage-based (Hobby US$5/mo minimum); Cloud SQL has no always-free PostgreSQL (30-day trial instance only) | — | Cloud SQL yes, for a price | — | Not free |

Sources and details:

- **Northflank:** [PostgreSQL addon versions and backups](https://northflank.com/docs/v1/application/databases-and-persistence/deploy-a-database); rates from [pricing](https://northflank.com/pricing). Cost estimate from published rates: 0.1 vCPU × 720 h × US$0.01667 + 0.25 GB × 720 h × US$0.00833 + 10 GiB × US$0.11657 ≈ **US$3.87/mo** before any egress. The 10 GiB disk size comes from Northflank's calculator/independent calculations; confirm the minimum disk at creation. Backups are available, with up to three schedules (hourly/daily/weekly) per database ([backup docs](https://northflank.com/docs/v1/application/databases-and-persistence/backup-restore-and-import-data)).
- **Neon:** [plans and limits](https://neon.com/docs/introduction/plans) (updated 2026-12-23), [no inactivity pause](https://neon.com/faqs/does-neon-pause-inactive-projects), [Postgres versions supported](https://neon.com/docs/postgresql/postgres-version-support) (14–19; choose **16** when creating the project — 18 is the default), [regions](https://neon.com/docs/introduction/regions) (Sydney `aws-ap-southeast-2`). No credit card is required on Free.
- **Supabase:** [pricing](https://supabase.com/pricing), [billing limits](https://supabase.com/docs/guides/platform/billing-on-supabase), [free project pausing](https://supabase.com/docs/guides/platform/free-project-pausing), [regions](https://supabase.com/docs/guides/platform/regions).
- **Render:** [Free Postgres limits](https://render.com/docs/free).
- **Aiven:** [free PostgreSQL](https://aiven.io/docs/products/postgresql/concepts/pg-free-tier), [pricing](https://aiven.io/pricing), [free plans](https://aiven.io/docs/platform/concepts/free-plan).
- **Fly:** [Free plan](https://docs.fly.io/about/free-plan) (one Managed Postgres cluster on the US$4 Developer plan).

For cheapchop's current size, hundreds to tens of thousands of offers will fit comfortably in a 1 GB database; 500 MB (Supabase) is probably enough but leaves little headroom for indexes and future price history. Neon's 100 CU-hours is ample: at the minimum 0.25 CU, that is 400 active hours per month, and the twice-daily ingestion plus low-traffic API queries use only minutes per day.

## Scheduled ingestion options

| Option | Free? | Schedule precision / timezone | Raw snapshot persistence | Gotchas |
| --- | --- | --- | --- | --- |
| **Northflank cron job** | Yes, 2 jobs within Sandbox | 5-field cron, IANA `timeZone` (`Australia/Sydney`), concurrency policy | Attach the RWX volume at `/data` to the job | Free jobs allow one active run; overrun skipped with `forbid`; job counts against US$20 allowance only while running |
| **Oracle VM cron/systemd timer** | Yes | Exact cron; set `CRON_TZ=Australia/Sydney` or systemd `OnCalendar=*-*-* 06,18:00:00 Australia/Sydney` | Local block volume | VM may be reclaimed if idle; you own alerting |
| **GCP Cloud Scheduler + Cloud Run job** | 3 scheduler jobs/month per billing account; job compute within Cloud Run jobs free allowance (Tier 1 basis) | Cron with timezone; can trigger Cloud Run job via OAuth | Mount GCS bucket at `/data` on the job | Scheduler retries can duplicate runs; set retry policy; Sydney job compute/egress is Tier 2 billed beyond allowance |
| **GitHub Actions scheduled workflow** | Free for standard GitHub-hosted runners on **public** repositories; private Free gets 2,000 min/mo | Cron supports optional IANA `timezone` now (default UTC), minimum 5 min; runs only from the default branch | **None** — runner filesystem is ephemeral; raw snapshots are lost unless uploaded elsewhere | Runs can be delayed (worst at the start of an hour) and queued jobs may be dropped; in a public repo, scheduled workflows are **disabled after 60 days without repository activity**. Not a durable home for raw `/data/raw` |
| **Fly scheduled Machines** | Within US$5/free allowance | No cron syntax: fuzzy `hourly`/`daily`/`weekly`/`monthly`, counted from creation; no timezone | Attach the Fly volume to the scheduled Machine | Not for precise 06:00/18:00; scheduled Machines cannot be manually started via API; an external trigger or Supercronic in an always-on container is needed |
| **Railway cron** | Not on Free; Hobby from US$5/mo | Cron in UTC, min 5 min | Volume attachable on paid plans | DST changes shift 06:00/18:00 Sydney relative to UTC |
| **Render cron** | No; US$1/mo minimum per cron service | Cron expressions | No free persistent disk to hold snapshots | Also no Sydney region |
| **Oracle/other VPS cron** | Yes with VPS | Exact, timezone-aware | Local disk | Self-managed |

Sources:

- Northflank cron job IANA timezone and concurrency: [API job schema](https://northflank.com/docs/v1/api/project/jobs/create-job), [jobs guide](https://northflank.com/docs/v1/application/run/run-an-image-once-or-on-a-schedule).
- GitHub Actions: [schedule event docs](https://docs.github.com/en/actions/reference/events-that-trigger-workflows#schedule) (cron, optional `timezone`, 5-minute minimum, delay/drop warning, default branch only, 60-day public-repo inactivity disable) and [billing docs](https://docs.github.com/en/billing/concepts/product-billing/github-actions) (public repos with standard hosted runners are free). Also [disabling/enabling workflows](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows).
- GCP: [Cloud Scheduler pricing](https://cloud.google.com/scheduler/pricing), [execute Cloud Run jobs on a schedule](https://docs.cloud.google.com/run/docs/execute/jobs-on-schedule).
- Fly: [scheduled Machines](https://docs.fly.io/machines/flyctl/fly-machine-run).
- Railway: [Free plan](https://docs.railway.com/pricing/free-plan), [cron jobs](https://docs.railway.com/cron-jobs).

**Practical scheduling rules for cheapchop:**

1. Use a scheduler with a reliable timezone for whatever fixed local windows you want (for example alert timestamps), and run `cheapchop ingest tick --source all` every 15–30 minutes. Tick due times are persisted instants, so a daylight-saving change does not shift an interval cadence; if you run the command from UTC-only cron, it still works for tick. Northflank and Cloud Scheduler offer IANA timezone fields; systemd timers support timezone suffixes; GitHub Actions schedules support an optional `timezone`.
2. Run ingestion where the raw volume lives. GitHub Actions can trigger a job or run it as a backup, but an ephemeral runner cannot be the only place raw snapshots are written. If you ever run ingestion in GitHub Actions, you must copy `data/raw` to durable storage and restore it before replay; the repo's `.gitignore` correctly excludes `data/raw` from Git.
3. Keep the schedule fail-safe: `cheapchop ingest tick --source all` makes no request when nothing is due, exits non-zero only when an attempted source fails, and stores backoff/cooldown in Postgres. Set a concurrency policy that prevents overlapping runs (the scheduler also claims a due source with a short in-flight hold), and check `/v1/sources` (`schedule` field) or `cheapchop sources status` for next due time, cooldown and run counters. A sleeping app cannot run an in-process cron; none of the recommended platforms sleep, but Render Free and Railway Free do.
4. Use `cheapchop ingest run --source <id>` only for explicit ad-hoc/full runs. It ignores scheduler cadence and can issue a whole request plan; don't point the frequent cron at it. `CHEAPCHOP_SCHEDULE_TIMEZONE` is not used for tick due times; anything requiring a Sydney wall-clock schedule needs the platform scheduler's timezone setting.

## PWA / web UI hosting

### What the PWA needs from any host

- **HTTPS** (or `localhost`/`127.0.0.1` for local development). Service workers and installability require a secure context; all recommended platforms provide TLS on their default domains and custom domains.
- **Web app manifest** served as JSON (prefer `Content-Type: application/manifest+json`) with at least `name`/`short_name`, `start_url`, `display` (`standalone`, `fullscreen`, `minimal-ui` or `window-controls-overlay`), and **192×192 and 512×512 icons**; `prefer_related_applications` absent or `false`. Add `id`, `scope`, `theme_color`, `background_color`, `description` and screenshots for a better install experience ([web.dev install criteria](https://web.dev/articles/install-criteria), [MDN: making PWAs installable](https://developer.mozilla.org/en-US/docs/Web/Progressive_web_apps/Guides/Making_PWAs_installable)).
- **Service worker at the root of the scope**, normally `/sw.js` registered with scope `/`. By default a worker's scope is its own directory; to control a wider scope from a nested file you need the `Service-Worker-Allowed` response header ([MDN: using service workers](https://developer.mozilla.org/en-US/docs/Web/API/Service_Worker_API/Using_Service_Workers#why_is_my_service_worker_failing_to_register)). A project site on GitHub Pages at `https://user.github.io/repo/` is rooted at `/repo/`, so plan paths/scope accordingly or use a custom domain/user site for root scope.
- **Offline/app-shell caching and update story:** precache index, core CSS/JS, manifest, icons and an offline fallback; use a versioned cache and clean old caches on `activate`; provide a navigation fallback for client-side routes (or use hash routing so deep links never need a server rewrite). For API data, prefer network-first with an explicit offline state; do not blindly cache authenticated responses. `cache.addAll` fails the whole install if any URL is missing, so keep the precache list small and correct.
- **iOS/Apple details:** include `<link rel="apple-touch-icon" sizes="180x180" href="...">`, `<meta name="theme-color" ...>` and optionally `apple-mobile-web-app-capable`/`apple-mobile-web-app-status-bar-style`/`apple-mobile-web-app-title`. Manifest `theme_color` covers many browsers; the meta tag lets you override per light/dark scheme ([MDN theme_color](https://developer.mozilla.org/en-US/docs/Web/Progressive_web_apps/Manifest/Reference/theme_color)). On iOS, users add the PWA via Share → Add to Home Screen; on iOS 16.4+ this is available from Safari, Chrome, Edge, Firefox and Orion, while desktop Firefox does not install PWAs from a manifest ([MDN installability](https://developer.mozilla.org/en-US/docs/Web/Progressive_web_apps/Guides/Making_PWAs_installable)). Chrome's install promotion also requires user engagement heuristics (at least one click and 30 seconds on the page).
- **Asset paths and MIME types:** `start_url`, `scope`, icon `src` and service-worker registration must resolve correctly under the deployed origin/base path. Avoid absolute `/...` URLs if the app might live under a subpath (e.g. a GitHub Pages project site). Verify `.webmanifest` is served as `application/manifest+json`; if a host/StaticFiles guesses `application/octet-stream`, rename to `manifest.json` or set the type explicitly. Serve `sw.js` with `Cache-Control: no-cache` so updates are picked up, and fingerprint/cache-bust hashed assets.
- **No PWA-specific server runtime is required.** All hosts below are static file/CDN hosts plus HTTPS; the "PWA support" differences come down to HTTPS, custom headers, SPA fallback, path/scope handling and CDN caching.

### Hosting options compared

| Host | Free limits (2026-12-26) | HTTPS / custom domain / previews | PWA fit and gotchas | API / auth implications |
| --- | --- | --- | --- | --- |
| **Same FastAPI container** (StaticFiles, recommended primary) | No extra host cost; shares the API service's plan/allowance | HTTPS from the platform ingress or Caddy; one domain; "previews" are whatever your backend deploy flow provides | Root-scoped service worker at `/`; `web/` is copied into the image by `COPY web ./web`; the StaticFiles mount is added after API routes; `RevalidatingStaticFiles` sends `Cache-Control: no-cache` so updates revalidate; does not shadow `/v1/*` or `/health` | **Same origin: no CORS, no preflight.** Static shell is outside the bearer middleware; `/v1/*` still needs the bearer token. Simplest auth story |
| **Cloudflare Pages** | Free: static asset requests **free and unlimited**; 500 builds/month, 1 concurrent build; 20,000 files; 25 MiB per file; deployments kept 30 days/100 recent | Free custom domains (100 per project), automatic TLS, preview deployment per branch/PR with HTTPS | Excellent static PWA host; `_headers` (100 rules) can set `Cache-Control: no-cache` on `/sw.js` and `Service-Worker-Allowed`; `_redirects` supports SPA-style 200 proxying to relative paths; root scope on `*.pages.dev` | Separate origin by default → needs CORS, API base URL and browser token handling (see below) |
| **Netlify** | Free: **300 credits/month hard limit**, shared by 15 credits per production deploy, 20 credits/GB bandwidth, 2 credits/10k requests (new credit-based accounts since Sep 2025). At most ~15 GB bandwidth if you never deploy; previews and branch deploys cost 0 credits | Custom domains + SSL; unlimited deploy previews; global CDN | `_headers`/`_redirects` supported; good PWA mechanics, but the 300-credit hard limit can pause every site mid-month after a few deploys plus traffic | Separate origin → CORS/token handling |
| **Vercel (Hobby)** | Free: first 100 GB fast data transfer, 1M CDN requests, 100 deployments/day, 200 projects, 50 domains/project | Custom domains, automatic TLS, preview deployments | Static PWA files work; headers/rewrites via `vercel.json`; CDN caching is good. Exceeding Hobby limits can pause the team until the cycle resets | Separate origin → CORS/token handling; personal/non-commercial project fits Hobby |
| **GitHub Pages** | Free for public repos: 1 GB published site, 100 GB/month **soft** bandwidth, soft 10 builds/hour (waived with custom Actions workflow) | HTTPS automatic on `github.io`; custom domains supported with enforced HTTPS (up to ~1 h cert provisioning) | Works as a plain static host, but **no custom response headers** (`_headers`-style), no server-side redirects/rewrites, and project sites live under `/repo/` (subpath scope). Use hash routing/relative URLs or a user site/custom domain | Separate origin → CORS/token handling; public repo is fine for cheapchop |
| **Render Static Sites** | Free static site; Hobby workspace 5 GB/month bandwidth | Custom domains + TLS; single-service previews | CDN-hosted static files; no server runtime. Fine as a fallback, but Cloudflare Pages has no bandwidth credit pool | Separate origin → CORS/token handling |

Sources: Cloudflare [limits](https://developers.cloudflare.com/pages/platform/limits/), [static asset pricing](https://developers.cloudflare.com/pages/functions/pricing/), [headers](https://developers.cloudflare.com/pages/configuration/headers/), [redirects](https://developers.cloudflare.com/pages/configuration/redirects/), [custom domains](https://developers.cloudflare.com/pages/configuration/custom-domains), [previews](https://developers.cloudflare.com/pages/platform/preview-deployments). Netlify [pricing](https://www.netlify.com/pricing/), [how credits work](https://docs.netlify.com/manage/accounts-and-billing/billing/billing-for-credit-based-plans/how-credits-work), [credit-based plans](https://docs.netlify.com/manage/accounts-and-billing/billing/billing-for-credit-based-plans/credit-based-pricing-plans). Vercel [Hobby plan](https://vercel.com/docs/plans/hobby), [limits](https://vercel.com/docs/limits), [fair use guidelines](https://vercel.com/docs/limits/fair-use-guidelines). GitHub Pages [limits](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits), [HTTPS](https://docs.github.com/en/pages/getting-started-with-github-pages/securing-your-github-pages-site-with-https), [site types/subpaths](https://docs.github.com/en/pages/getting-started-with-github-pages/what-is-github-pages), [custom-domain troubleshooting](https://docs.github.com/en/pages/configuring-a-custom-domain-for-your-github-pages-site/troubleshooting-custom-domains-and-github-pages). Render [static sites](https://render.com/docs/static-sites) and [pricing](https://render.com/pricing).

**What I recommend for the PWA:**

1. **Primary: serve the PWA from the same FastAPI container at `/`.** It keeps one origin, one deployment, one domain and no CORS; the service worker gets root scope; the API remains at `/v1/*`. This is the least moving-parts setup and requires no third-party static host. The repo has the PWA, StaticFiles mount, `COPY web ./web` and no-cache revalidation; the remaining deployment work is actually creating the host, secrets and volume.
2. **If you want the PWA decoupled or CDN-hosted: Cloudflare Pages.** Static asset requests are free and unlimited and the 500 builds/month limit is ample. Its `_headers` and `_redirects` cover the PWA-specific headers and SPA fallback. Netlify is now credit-constrained, Vercel is fine but has a 100 GB transfer cap, and GitHub Pages is workable but lacks custom headers and complicates root scope on project sites.
3. **Custom domain is optional.** `*.code.run` (Northflank), `*.pages.dev`, `*.github.io`, `*.vercel.app` and `*.fly.dev` all provide HTTPS and are secure contexts for a PWA. A custom domain costs a separate registration/renewal fee, not included in any free tier above.

### Same-origin versus separate origin: CORS and bearer-token implications

**Current app behaviour (verified in `cheapchop/api/app.py` and `cheapchop/cli.py`):**

- `cheapchop serve` refuses to bind to a non-loopback host unless `CHEAPCHOP_API_TOKEN` is set.
- When the token is set, a middleware rejects any request whose path starts with `/v1/` unless `Authorization` exactly equals `Bearer <token>`. `OPTIONS` is exempted so a CORS preflight can succeed; all other methods still need the token. `/health` and static files at `/` are not checked by this middleware.
- `CORSMiddleware` is installed only when `CHEAPCHOP_CORS_ORIGINS` is non-empty (comma-separated origins); it permits `GET` and `OPTIONS`, allows the `Authorization` header, and exposes `X-Cheapchop-Cache`. Confirm the deployed revision includes this code before splitting origins.
- `create_app()` mounts `web/` at `/` after all API routes when an `index.html` is found under `CHEAPCHOP_WEB_DIR` (default `web`). `Dockerfile` copies `web/` into `/app/web`; the mount does not shadow `/health`, `/docs`, `/openapi.json` or `/v1/*`. Static responses carry `Cache-Control: no-cache` for ETag revalidation.

**Implications:**

- **Same origin (PWA served at `/` by the API):** the browser makes same-origin requests to `/v1/...`; no CORS preflight, no API base URL to configure, no `CHEAPCHOP_CORS_ORIGINS`. The PWA asks the user for the API token (personal use), keeps it in `localStorage`/`IndexedDB` (or session-only) and sends `Authorization: Bearer <token>` on `/v1/*`. The static shell at `/`, `/sw.js` and `/manifest.webmanifest` is publicly reachable by anyone with the URL, but contains no data; the data endpoints still require the token. If the UI itself must be private, the host/platform must provide the access gate (for example a private network, VPN, or an identity-aware proxy) — the app's bearer middleware does not protect static files.
  - **Service-worker API cache caution:** `web/sw.js` caches successful `/v1/` GET responses network-first in a separate cache (`cheapchop-api-v1`). Cache Storage keys are based on the request URL/method, not the `Authorization` header, so an offline copy of price data would survive a token change. The PWA now deletes `cheapchop-api-v1` whenever a token is saved or cleared; token rotation on the server still requires re-entering/changing the token for that cleanup to run. Avoid shared browser profiles if that matters, or exclude `/v1/` from service-worker caching if you do not want any local copy beyond the browser HTTP cache.
- **Separate static host (e.g. Cloudflare Pages `https://cheapchop.pages.dev` → API `https://cheapchop-api.code.run`):**
  - Set `CHEAPCHOP_CORS_ORIGINS` on the API service to the exact PWA origins, comma-separated, without trailing slashes (production and any preview origins you use). This enables `CORSMiddleware` with `GET`/`OPTIONS` and the `Authorization` request header; the bearer middleware exempts `OPTIONS`, and the CORS middleware is added after it so preflight/auth errors are wrapped correctly. If the PWA starts sending other request headers (for example `Content-Type`), add them to the middleware. Do not use wildcard origins for this personal app.
  - In the copy deployed to the static host, set `apiBase` in `web/config.js` (the current PWA's runtime config file) to the API origin, e.g. `window.CHEAPCHOP_CONFIG = { apiBase: "https://cheapchop-api.code.run" }`. Keep the repo default (`apiBase: ""`) for same-origin use, or override the file in the Pages build/deploy step. `config.js` is public; it must contain no secrets.
  - **Never embed the bearer token in static JS, HTML, a service worker or the repo.** Static assets are public and downloadable. For a personal single-user PWA, prompt for the token on first use and store it locally; this does not make it secret from someone using that browser profile, but it keeps it out of public code. Token rotation means updating the server env and re-entering the token in the PWA.
  - **For a public read-only UI, the current all-`/v1/*` bearer requirement is a blocker.** Options: (a) keep token entry and treat it as a personal tool (no code change), (b) make a future code change that allows unauthenticated `GET` on the read-only `/v1/*` endpoints while retaining the option to require a token, plus rate limiting/WAF, or (c) put the UI and API behind an external access-control layer so only authorized users reach either. Do not ship a shared token in the PWA as a workaround.
  - Service worker scope does not extend across origins. The PWA's service worker can cache app-shell files from its own origin; cross-origin API calls go to the API origin with CORS. The worker's `/v1/` branch matches by URL path, so it also caches cross-origin API responses network-first in the PWA's Cache Storage; decide deliberately whether that is acceptable (it is useful for offline reading, but see the API-cache caution above) and do not let shared/CDN caches store authenticated JSON.
  - PWA manifest `start_url`, `scope` and `id` belong to the **PWA origin** (the static host), not the API origin. The install prompt appears for the static site; API origin is only a fetch target.

## Concrete recipe: Northflank Sandbox (recommended free-if-possible path)

> Status: **plan only, not executed.** The repo has the PWA, StaticFiles/CORS code and `COPY web ./web` in the `Dockerfile`; no host has been created. Northflank UI labels may differ slightly; use the console/API docs where in doubt.

### 0. Prerequisites

- A GitHub-connected Northflank account on the **Developer Sandbox** plan with a valid payment method. A card is required for identity checks even though the plan is US$0.
- A unique project name, e.g. `cheapchop`, and region **`australia-southeast`** (Melbourne).
- `openssl rand -hex 32` output for `CHEAPCHOP_API_TOKEN` (store in a password manager; do not commit it).

### 1. Create the project and database

1. Create a Northflank project `cheapchop` with region **Australia Southeast**.
2. Add a PostgreSQL addon named `cheapchop-db`, version **16**, smallest compute plan (0.1 vCPU / 256 MB is enough for this data volume), disk 10 GiB unless a smaller minimum is offered. Keep TLS enabled.
3. Copy the connection details. Build the app URL:
   ```
   CHEAPCHOP_DATABASE_URL=postgresql+psycopg://<user>:<urlencoded-password>@<internal-host>:<port>/<database>?sslmode=require
   ```
   Use the project-internal hostname from the API service and jobs in the same project. `sslmode=require` if the endpoint requires TLS. Never commit this URL.
4. Note the addon name for service/job env references if using Northflank's secret groups/references.

### 2. Create the persistent raw-snapshot volume

1. Create a volume named `cheapchop-data`, **Multi Read/Write** access mode (so both the API service and the ingest job can mount it), size 1–2 GB to start. Raw snapshots are content-addressed and the database is small; 1 GB is likely ample for a long time, 2 GB gives headroom for roughly US$0.12–0.23/mo at the published disk rate.
2. Mount path on every workload that needs it: **`/data`**. The image already sets `CHEAPCHOP_RAW_DATA_DIR=/data/raw`, so snapshots land at `/data/raw`.
3. Attach it to the API service (for simple access/future replay) and to the ingest/replay jobs. If you prefer a Single Read/Write volume, attach it only to jobs and treat replay as a sequential maintenance job; do not run it while ingestion is active.

### 3. Environment and secrets

Put these in a Northflank secret group (or per-service environment), not in Git:

| Variable | Value | Used by |
| --- | --- | --- |
| `CHEAPCHOP_DATABASE_URL` | `postgresql+psycopg://...` from step 1 | all app workloads |
| `CHEAPCHOP_API_TOKEN` | long random secret, e.g. 64 hex chars | API service, PWA users |
| `CHEAPCHOP_RAW_DATA_DIR` | `/data/raw` | API service, ingest/replay jobs |
| `CHEAPCHOP_CONFIG_DIR` | `/app/config` | all (matches the image; explicit avoids cwd surprises) |
| `CHEAPCHOP_FETCH_MIN_DELAY_SECONDS` | `1.5` | ingest job |
| `CHEAPCHOP_FETCH_MAX_RETRIES` | `2` | ingest job |
| `CHEAPCHOP_STALE_AFTER_MINUTES` | `2160` (default 36 h) | API service |
| `CHEAPCHOP_WEB_DIR` | `web` (default; resolved to `/app/web` when the image contains it) | API service |
| `CHEAPCHOP_CORS_ORIGINS` | empty for same-origin; if the PWA is on Pages, the Pages origin(s), comma-separated | API service only |
| `TZ` | `Australia/Sydney` | optional, for log timestamps; does **not** set job cron timezone |

Do not set `POSTGRES_*` variables in production; those are only for the local Docker Compose database. The ingest job does not need `CHEAPCHOP_API_TOKEN`.

### 4. API + PWA service

- **Source:** build from `kevinleung56/cheapchops` using the repo `Dockerfile`.
- **Command:** container default `cheapchop serve --host 0.0.0.0 --port 8000` — no override.
- **Port / health check:** HTTP port **8000**, health check path **`/health`**. The health endpoint returns JSON and does not require the token.
- **Plan:** start with **`nf-compute-20`** (0.2 vCPU / 512 MB, US$5.40/mo). Move to `nf-compute-50` (0.5 vCPU / 1 GB, US$12/mo) only if you see memory pressure or slow responses. One instance is enough.
- **Scaling:** 1 instance; Sandbox has no horizontal autoscaling. Northflank does not sleep idle services.
- **Volume:** attach `cheapchop-data` at `/data` with RWX.
- **Networking:** expose HTTP port 8000; Northflank provides an HTTPS `*.code.run` domain. Add a custom domain in the service's network settings if desired; TLS is automatic.
- **PWA:** the repo image copies `web/` to `/app/web`; `create_app()` mounts StaticFiles at `/` after `/health`, `/docs`, `/openapi.json` and `/v1/*` when `index.html` is found under `CHEAPCHOP_WEB_DIR` (default `web`, also resolved from `/app` when the process cwd is `/app`), so API routes keep priority. The same-origin setup needs no CORS or `apiBase` override. Static files are served with `Cache-Control: no-cache` for ETag revalidation, and the service worker's navigation/API branches use network-first with cache fallback. Verify after the first deploy that `/` returns the PWA, `/manifest.webmanifest` has `application/manifest+json`, `/sw.js` has `no-cache`, and `/v1/items` still requires the bearer token. If you instead deploy `web/` to Cloudflare Pages, set `apiBase` in `web/config.js` and `CHEAPCHOP_CORS_ORIGINS` as described above.

### 5. Database migration and seed (manual job)

Create a manual job `cheapchop-migrate` from the same image:

- **Command:** `sh -c "cheapchop db upgrade && cheapchop seed load && cheapchop mappings import"` (workdir `/app`).
- **Plan:** `nf-compute-10` (0.1 vCPU / 256 MB) is sufficient; it runs only during releases and costs cents.
- **Env:** same `CHEAPCHOP_DATABASE_URL` and `CHEAPCHOP_CONFIG_DIR`; no volume or API token needed.
- **When:** run once before the first API start, and after every deploy that includes new Alembic migrations or mapping changes. If a migration fails, do not roll the API forward. `cheapchop db upgrade` uses `alembic.ini` and `/app/migrations` copied by the Dockerfile; `seed load` and `mappings import` are idempotent.
- **Smoke test:** run a second manual job with `cheapchop runs list` or rely on `curl https://<api-domain>/health` (open) and an authenticated `curl -H "Authorization: Bearer $TOKEN" https://<api-domain>/v1/items`.

### 6. Ingestion cron job

Create a cron job `cheapchop-ingest` from the same image:

- **Command override:** `cheapchop ingest tick --source all`
- **Plan:** `nf-compute-20` (0.2 vCPU / 512 MB, US$5.40/mo if it ran continuously; frequent very short ticks cost only cents).
- **Schedule:** `*/15 * * * *` (15-minute cadence; the tick itself does nothing and exits quickly when no source is due). A `*/30 * * * *` cadence is also fine if you want fewer cold starts; Coles's default spacing is 60 minutes.
- **Time zone:** `Australia/Sydney` (IANA timezone field in the job's cron settings; follows daylight saving)
- **Concurrency policy:** `forbid` — if a tick is still active at the next slot, skip the new slot instead of overlapping. Coles also claims a due source with a short in-flight hold in Postgres.
- **Deadline / retries:** set an active deadline of e.g. 900–1800 seconds; keep retries low (0 or 1). Cooldowns and due times are persisted, so a missed tick is retried on the next tick without duplicate requests.
- **Volume:** attach `cheapchop-data` at `/data` (RWX) so raw snapshots and DB references stay together.
- **Env:** `CHEAPCHOP_DATABASE_URL`, `CHEAPCHOP_CONFIG_DIR`, `CHEAPCHOP_RAW_DATA_DIR=/data/raw`, fetch delay/retry settings. No API token.
- **Expected behaviour:** ALDI runs its full plan when due (~12 hourly); Coles is adaptive and enabled, making at most one robots-allowed request per due event and entering persisted 4h/12h/24h/48h cooldowns on a challenge. Manual entries are an interval source (12 h default). Each adapter failure is isolated and recorded in source health plus the `schedule` fields; the job exits non-zero when an attempted source fails. `config/sources.yml` is baked into the image by the Dockerfile; changing it requires a new image/build.
- **Monitoring:** check the job's run history after the first few scheduled executions; query `/v1/sources` (including `schedule.next_attempt_at`/`cooldown_until`/counters) with the bearer token or run `cheapchop sources status`. Offers age out to stale after 36 h; Coles cooldowns deliberately leave Coles offers stale rather than bypassing a challenge.

### 7. Raw snapshots, replay and backups

- **Normal ingestion:** the cron job writes fetched documents under `/data/raw`; the database records raw-document IDs and run IDs. Because the volume is shared and the env var is identical everywhere, replay works from any job/service mounting `/data`.
- **Replay:** create a manual job `cheapchop-replay` with the same image, env and `/data` mount.
  - Find a run ID via a manual job `cheapchop runs list --json` or from the database; ingestion output also prints the run UUID.
  - Dry run first: `cheapchop ingest replay <run-id> --dry-run`
  - Then apply: `cheapchop ingest replay <run-id>`
  - Replay never extends freshness; it reparses stored documents with the current parser and supersedes corrected observations. Do not run replay concurrently with a scheduled ingest run.
- **Backups:**
  - Configure Northflank's built-in backup schedule on `cheapchop-db` (e.g. daily; up to three schedules per database are supported). Periodically test a restore.
  - Back up the raw-snapshot volume too (Northflank volume backups, or an occasional archive copy) because the database alone is not enough to replay from raw snapshots after data loss.
  - Backup storage may count as "other services" in the Sandbox usage page; watch it against the US$20 allowance.

### 8. PWA auth flow and optional Cloudflare Pages split

- **With the PWA in the FastAPI image:** the user opens `https://<api-domain>/`, the app prompts for the token once, stores it in `localStorage` (with a "forget token" action) and sends it on every `/v1/*` request. No CORS to configure. `/health` can be used for uptime checks without a token. The draft service worker caches app-shell files and keeps network-first copies of successful `/v1/` GETs (`cheapchop-api-v1`); clear that cache on "forget token"/rotation, because Cache Storage does not partition by `Authorization`.
- **Cloudflare Pages variant (until the PWA is in the Docker image, or if you prefer a CDN):**
  1. Create a Pages project from the public repo with build output directory `web/` (or direct-upload with `wrangler pages deploy web`). No server-side build is needed once `web/` contains all assets and icons referenced by the manifest/service worker.
  2. Add a custom domain or use `<project>.pages.dev`; HTTPS is automatic. Previews are created per branch/PR.
  3. In `web/_headers`, set `Cache-Control: no-cache` for `/sw.js` (and optionally `manifest.webmanifest`); cache fingerprinted `/assets/*` aggressively with `immutable`. If the PWA uses relative URLs and is served at the root of `pages.dev`, the service worker gets root scope without `Service-Worker-Allowed`.
  4. Prefer hash routing so no rewrite is needed; otherwise add Cloudflare's documented SPA fallback rule for client-side routes. **GitHub Pages project sites** would be at `/repo/` and cannot set `_headers`, so use relative URLs and hash routing if you choose that host.
  5. In the copy deployed to Pages, set `window.CHEAPCHOP_CONFIG.apiBase` in `web/config.js` to `https://<api-domain>` (or replace `config.js` in the Pages build step); keep the repo default `""` for same-origin. `start_url`/`scope`/`id` stay on the Pages origin.
  6. Set `CHEAPCHOP_CORS_ORIGINS` on the API service to the exact Pages origin(s), e.g. `https://<project>.pages.dev` plus any custom domain/preview origins, and redeploy/restart so middleware picks it up. the current code then allows `GET`/`OPTIONS` and the `Authorization` header and handles preflight; verify the deployed API revision has it (older code returns 401 to `OPTIONS`). Public read-only access still needs the future code change discussed above; otherwise token entry is required. Never put the token in Pages env vars that are exposed to the client, in `config.js`, or in static files.
  7. Optionally set `X-Content-Type-Options: nosniff`, a restrictive `Content-Security-Policy` (allowing `connect-src` to `<api-domain>` and `'self'`), and `X-Frame-Options: DENY` in `_headers`.

### 9. Budget check for the Northflank stack

Using Northflank's published rates and the smallest sensible plans (all estimates before tax; backup/build/log charges to be confirmed):

| Item | Estimate / month |
| --- | --- |
| API service `nf-compute-20` (0.2 vCPU / 512 MB, always on) | US$5.40 |
| Ingestion cron `nf-compute-20`, ticks every 15–30 min (mostly no-op) | < US$0.50 |
| PostgreSQL 16 addon (0.1 vCPU / 256 MB, 10 GiB disk) | ~US$3.87 |
| Persistent volume 1–2 GB | ~US$0.12–0.23 |
| Egress (assume a few GB at US$0.06/GB) | ~US$0.10–0.30 |
| **Total** | **~US$9.6–10.0** |
| Alternative with API `nf-compute-50` (0.5 vCPU / 1 GB) | **~US$16.2–16.6** |

Both fit under the US$20 Sandbox allowance, but the `nf-compute-20` start leaves roughly US$10/mo of headroom for egress spikes, backups or build/log charges. Set a billing/usage alert and check the usage page after the first week. If you need more headroom, keep the cheaper API plan or move PostgreSQL to Neon Free and keep only the API + cron + volume on Northflank (~US$5.6/mo plus egress).

## Runner-up free recipes (brief)

**Oracle Cloud Always Free in Sydney**

1. Sign up choosing **Sydney (`ap-sydney-1`)** as the home region; add a card/phone for verification. Do not select a different home region hoping to move later.
2. Create an Always Free A1 instance (2 OCPU / 12 GB total allowance) if capacity is available, or an AMD micro (1/8 OCPU, 1 GB) as fallback. Boot volume 50 GB leaves 150 GB of the 200 GB block allowance. Ubuntu image, SSH key only.
3. Install Docker Engine + Compose plugin. Copy the repo, create `.env` with `CHEAPCHOP_DATABASE_URL=postgresql+psycopg://cheapchop:<strong-password>@db:5432/cheapchop`, `CHEAPCHOP_API_TOKEN`, `CHEAPCHOP_RAW_DATA_DIR=/data/raw`, fetch settings. Add an `api` service built from `Dockerfile`, a Caddy reverse proxy (automatic Let's Encrypt TLS) serving the PWA + API on one domain, and Postgres 16; bind-mount a host directory at `/data` for raw snapshots and a named volume for Postgres.
4. Run `docker compose run --rm api cheapchop db upgrade && docker compose run --rm api cheapchop seed load && docker compose run --rm api cheapchop mappings import` (or `docker compose exec api ...`).
5. Add a systemd timer or cron running `docker compose exec -T api cheapchop ingest tick --source all` every 15–30 minutes. Example systemd timer: `OnCalendar=*:0/15` (the tick itself decides what is due; no Sydney wall-clock windows are needed).
6. Schedule nightly `pg_dump` and raw-directory backup to another location. Accept that Oracle may reclaim the VM if it stays below the idle thresholds; keep the recipe in version control and backups restorable so you can recreate it.
7. PWA is served by Caddy from a static directory on the same origin as the API; no CORS. Auth works the same way as the Northflank recipe.

**Google Cloud Run + Neon Free + Cloud Scheduler + GCS**

1. Create a GCP project with a billing account; enable Cloud Run, Cloud Scheduler, Artifact Registry and Cloud Storage APIs. Create an Artifact Registry Docker repo and a GCS bucket in `australia-southeast1`.
2. Create a Neon Free project in **AWS Sydney (`aws-ap-southeast-2`)**, PostgreSQL **16**; copy the pooled/direct connection string and rewrite it to `postgresql+psycopg://`.
3. Build/push the image to Artifact Registry (within the 0.5 GB free allowance). Deploy a Cloud Run service `cheapchop-api` in `australia-southeast1`: port 8000, 512 MiB, request-based billing, min instances 0, max instances 2, env/secrets for DB URL and API token. If the PWA is in the image, it is served from the same `*.run.app` origin (no CORS); otherwise deploy the PWA to Cloudflare Pages and add CORS.
4. Create a Cloud Run **job** `cheapchop-ingest` from the same image, command override `cheapchop ingest tick --source all`, region `australia-southeast1`, env DB URL and raw dir `/data/raw`, and a Cloud Storage volume mount at `/data` (`gcloud run jobs update ... --add-volume mount-path=/data,type=cloud-storage,bucket=<bucket>`); set a task timeout such as 300 seconds.
5. Create a Cloud Scheduler job for `*/15 * * * *` with timezone `Australia/Sydney`, target the Cloud Run job's `:run` endpoint with OAuth as a service account holding `roles/run.invoker`. Disable retries or set a short retry policy to avoid duplicate ticks; the tick persists due times/cooldowns.
6. Run migrations/seeding as a one-off Cloud Run job (same image, command `cheapchop db upgrade && cheapchop seed load && cheapchop mappings import`, no GCS mount) before first traffic. Replay is a manual Cloud Run job execution with `cheapchop ingest replay <run-id>` and the same GCS mount.
7. Costs: Cloud Run API/job compute, Scheduler and small GCS usage will likely fit or nearly fit the always-free allowances, but **Sydney is Tier 2 and GCS Sydney is not in the US-only free tier**; expect a small nonzero bill (cents to low dollars per month) and configure a budget alert. Neon Free stays free for this workload.

**Low-cost fallback: Sydney VPS (Vultr/Linode, ~US$5/mo)**

1. Create an Ubuntu 24.04 VPS in Sydney with a 1 GB plan (Vultr `vc2-1c-1gb`, US$5/mo; or equivalent Linode Nanode). Add your SSH key; firewall allow only SSH, 80 and 443 (and restrict SSH by key/source).
2. Point a domain's A/AAAA records at the VPS. Install Docker + Compose and Caddy (or run Caddy in Compose) for automatic TLS.
3. Deploy the same pattern as Oracle: Postgres 16 + API (PWA at `/`) + Caddy + host-mounted `/data`. Run migrations and seed once.
4. Add `cron` calling `docker compose exec -T api cheapchop ingest tick --source all` every 15–30 minutes.
5. Back up nightly: `pg_dump` and a tar of `/data/raw`, copied off the VPS (provider snapshot or object storage). Monitor disk and memory; tune Postgres `shared_buffers` to ~128 MB to fit in 1 GB.
6. Total: ~US$5/mo + optional domain registration. If you need more RAM, a 2 GB VPS is usually ~US$10–12/mo.

## What is not feasible for free (and why)

- **A fully managed, always-on, Sydney-region stack with managed Postgres, scheduled jobs, persistent disk and no card, no trial and no usage cap:** not offered by any provider checked. The closest are Northflank (Melbourne, card, US$20/mo allowance with unclear overage mechanics), Oracle (Sydney, self-managed, no usage cap but idle-reclaim and capacity risk) and GCP (Sydney, always-free allowances but split services, billing account and Tier 2/GCS charges).
- **Render Free as the backend:** free Postgres expires after 30 days (then deleted after a 14-day grace period), free web services sleep after 15 minutes and have no persistent disk, cron jobs cost at least US$1/mo, and there is no Sydney region.
- **Koyeb Free for a new account:** the free instance still exists in the docs, but new users must subscribe to Pro (US$29/mo) and add a card; free Postgres is limited to 5 active hours/month; no Sydney, no volumes or workers on the free instance.
- **Railway Free for scheduled ingestion:** cron jobs, region choice and always-on service are not included on Free; new accounts get a 30-day Trial and then revert to the sleeping Free plan. Hobby is US$5/mo but has no Sydney region and UTC-only cron.
- **Fly.io Free plus its own Managed Postgres in Sydney:** the US$4/mo Managed Postgres Developer cluster leaves US$1 of the US$5 allowance, which does not cover a Sydney Machine plus volume; exceeding US$5 triggers whole-month billing. Fly can work free-ish only with an external free DB (Neon), a small always-on-ish Machine and careful scheduling.
- **GitHub Actions as the only host for ingestion plus raw snapshots:** runners are ephemeral, so `data/raw` disappears after the job unless you add an external store and restore step; schedules can be late or dropped, and public-repo schedules are disabled after 60 days without repository activity. Actions is excellent free CI (the repo's CI already uses PostgreSQL 16 on public runners) and can be a trigger, not the raw-snapshot home.
- **GCP Cloud SQL, or a free Sydney VM from GCP/AWS/Azure:** Cloud SQL has no always-free PostgreSQL (only a 30-day trial instance); GCP's always-free e2-micro is US-only; AWS's new-account free plan is credit/6-month based, and Azure's free VM is 12 months/credit based. These are trials, not ongoing free tiers.
- **Public unauthenticated read API with the current code:** `/v1/*` requires the bearer token whenever `CHEAPCHOP_API_TOKEN` is set, and `serve` refuses to bind off-loopback without it. A public PWA cannot call the API without either a token entered by the user or a future code change for public read-only access.
- **Free managed Postgres with no expiry, Sydney region and generous storage:** Neon Free is the only clean match; Supabase Free works but pauses after a week of low activity and caps at 500 MB; Render expires; Aiven does not let you pick Sydney and may power off idle services.
- **A PWA is not blocked by any of this:** all static hosts above and same-origin FastAPI serve HTTPS and can host a PWA for free (domain registration optional). The only PWA-specific paid item is a custom domain, which is optional.

## Open items to verify at signup

- **Northflank:** exact enforcement when the US$20/mo Sandbox allowance is reached; which compute plans Sandbox permits ("Limited" is not quantified); whether builds, backups, logs or metrics count against the US$20 and by how much; current minimum Postgres disk size. Confirm with Northflank support or the billing page before relying on the free cap.
- **Northflank region latency:** Melbourne (`australia-southeast`) is not Sydney; check actual latency from your location if that matters.
- **Fly.io:** the exact monthly Machine price for `syd` (region-priced; not exposed on the docs page fetched); total Sydney cost for a 256/512 MB Machine plus 1 GB volume.
- **GCP:** exact Sydney GCS storage/operation charges and egress for your PWA/API usage; effective free allowance after the Tier 1-pricing discount is applied to Tier 2 usage; Cloud Scheduler region availability confirmed in console.
- **Oracle:** whether A1 capacity is available in Sydney at signup; whether Oracle gives any warning before idle reclamation; current home-region availability for new accounts.
- **PWA:** once the UI exists, test installability on Android Chrome and iOS Safari (Lighthouse/DevTools Application panel), service-worker offline behaviour, manifest MIME type, and `sw.js` cache headers in the actual host before sharing the URL.
- **Domains:** any custom domain is a separate annual cost; the free platform subdomains are sufficient for a personal PWA.

## Primary sources checked

Provider pricing and limits change frequently; these are the pages read on 2026-12-26 (some fetched via their Markdown/LLM-friendly variants):

- **Northflank:** [pricing](https://northflank.com/pricing), [billing/pricing docs](https://northflank.com/docs/v1/application/billing/pricing-on-northflank), [compute plans and quotas](https://northflank.com/docs/v1/application/billing/resource-plans-and-quotas), [regions docs](https://northflank.com/docs/v1/application/run/deploy-to-a-region), [public regions API](https://api.northflank.com/v1/regions), [public plans API](https://api.northflank.com/v1/plans), [volumes](https://northflank.com/docs/v1/application/databases-and-persistence/add-a-volume), [attach volume API](https://northflank.com/docs/v1/api/project/volumes/attach-volume), [job API schema](https://northflank.com/docs/v1/api/project/jobs/create-job), [jobs guide](https://northflank.com/docs/v1/application/run/run-an-image-once-or-on-a-schedule), [databases](https://northflank.com/docs/v1/application/databases-and-persistence/deploy-a-database), [backups](https://northflank.com/docs/v1/application/databases-and-persistence/backup-restore-and-import-data).
- **Fly.io:** [Free plan](https://docs.fly.io/about/free-plan), [pricing](https://fly.io/pricing), [resource pricing](https://docs.fly.io/about/pricing), [regions](https://docs.fly.io/reference/regions), [scheduled Machines](https://docs.fly.io/machines/flyctl/fly-machine-run).
- **Oracle Cloud:** [Free Tier](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier.htm), [Always Free resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm).
- **Google Cloud:** [Cloud Run pricing](https://cloud.google.com/run/pricing), [free cloud features](https://docs.cloud.google.com/free/docs/free-cloud-features), [Cloud Scheduler pricing](https://cloud.google.com/scheduler/pricing), [Cloud Run jobs on a schedule](https://docs.cloud.google.com/run/docs/execute/jobs-on-schedule), [GCS volume mounts for jobs](https://docs.cloud.google.com/run/docs/configuring/jobs/cloud-storage-volume-mounts).
- **Render:** [free deployment limits](https://render.com/docs/free), [pricing](https://render.com/pricing), [regions](https://render.com/docs/regions), [cron jobs](https://render.com/docs/cronjobs).
- **Koyeb:** [pricing FAQ](https://www.koyeb.com/docs/faqs/pricing), [regions](https://www.koyeb.com/docs/reference/regions), [instances](https://www.koyeb.com/docs/reference/instances), [February 2026 announcement](https://koyeb.com/blog/koyeb-is-joining-mistral-ai-to-build-the-future-of-ai-infrastructure).
- **Railway:** [Free plan](https://docs.railway.com/pricing/free-plan), [plans](https://docs.railway.com/pricing/plans), [regions](https://docs.railway.com/deployments/regions), [volumes](https://docs.railway.com/volumes/reference), [cron jobs](https://docs.railway.com/cron-jobs).
- **Neon:** [plans](https://neon.com/docs/introduction/plans), [No inactivity pause](https://neon.com/faqs/does-neon-pause-inactive-projects), [Postgres versions](https://neon.com/docs/postgresql/postgres-version-support), [regions](https://neon.com/docs/introduction/regions).
- **Supabase:** [pricing](https://supabase.com/pricing), [billing](https://supabase.com/docs/guides/platform/billing-on-supabase), [free project pausing](https://supabase.com/docs/guides/platform/free-project-pausing), [regions](https://supabase.com/docs/guides/platform/regions).
- **Aiven:** [free PostgreSQL](https://aiven.io/docs/products/postgresql/concepts/pg-free-tier), [pricing](https://aiven.io/pricing), [free plans](https://aiven.io/docs/platform/concepts/free-plan).
- **GitHub:** [workflow events / schedule](https://docs.github.com/en/actions/reference/events-that-trigger-workflows#schedule), [disabling and enabling workflows](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows), [Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions).
- **Cloudflare Pages:** [limits](https://developers.cloudflare.com/pages/platform/limits/), [static asset pricing](https://developers.cloudflare.com/pages/functions/pricing/), [headers](https://developers.cloudflare.com/pages/configuration/headers/), [redirects](https://developers.cloudflare.com/pages/configuration/redirects/), [custom domains](https://developers.cloudflare.com/pages/configuration/custom-domains), [preview deployments](https://developers.cloudflare.com/pages/platform/preview-deployments).
- **Netlify:** [pricing](https://www.netlify.com/pricing/), [how credits work](https://docs.netlify.com/manage/accounts-and-billing/billing/billing-for-credit-based-plans/how-credits-work), [credit-based pricing plans](https://docs.netlify.com/manage/accounts-and-billing/billing/billing-for-credit-based-plans/credit-based-pricing-plans).
- **Vercel:** [Hobby plan](https://vercel.com/docs/plans/hobby), [limits](https://vercel.com/docs/limits), [fair use guidelines](https://vercel.com/docs/limits/fair-use-guidelines).
- **GitHub Pages:** [limits](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits), [HTTPS](https://docs.github.com/en/pages/getting-started-with-github-pages/securing-your-github-pages-site-with-https), [site types](https://docs.github.com/en/pages/getting-started-with-github-pages/what-is-github-pages), [custom domain troubleshooting](https://docs.github.com/en/pages/configuring-a-custom-domain-for-your-github-pages-site/troubleshooting-custom-domains-and-github-pages).
- **VPS:** [Vultr plans API](https://api.vultr.com/v2/plans?type=vc2), [Vultr pricing](https://www.vultr.com/pricing/), [Linode types API](https://api.linode.com/v4/linode/types), [Linode pricing](https://www.linode.com/pricing/), [Hetzner Singapore](https://www.hetzner.com/cloud-singapore).
- **PWA:** [web.dev install criteria](https://web.dev/articles/install-criteria), [MDN: making PWAs installable](https://developer.mozilla.org/en-US/docs/Web/Progressive_web_apps/Guides/Making_PWAs_installable), [MDN: using service workers](https://developer.mozilla.org/en-US/docs/Web/API/Service_Worker_API/Using_Service_Workers), [MDN: theme_color](https://developer.mozilla.org/en-US/docs/Web/Progressive_web_apps/Manifest/Reference/theme_color).

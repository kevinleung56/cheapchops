# cheapchop — project memory for agents

This file is the entry point for anyone (human or agent) working in this repo. Keep it short and current; put detailed designs in `docs/specs/` and operational detail in `docs/`.

## What this is

cheapchop is a catalogue-first grocery price data layer for Australia (personal, non-commercial) plus an installable PWA. It ingests retailer product/pricing pages and manual entries into PostgreSQL, records provenance/freshness, normalises pack sizes and serves a read-only API + PWA.

- **Repo:** https://github.com/kevinleung56/cheapchops (public; keep secrets/raw snapshots/personal paths out)
- **Stack:** Python 3.12, FastAPI, SQLAlchemy 2, Alembic, psycopg 3, Pydantic v2, httpx, selectolax, Typer, pytest, PostgreSQL 16. PWA is plain HTML/CSS/JS with no build step.
- **Retailers:** ALDI, Coles, manual YAML fallback. Woolworths/IGA are not implemented.

## Current deployed state (as of 2026-12-26)

- Runs on an **Oracle Cloud Always Free** VM in **Sydney (`ap-sydney-1`)** — currently the Always Free AMD micro fallback (`cheapchop-amd`) because the A1 2 OCPU/12 GB request was still queued with Oracle. A1 capacity can appear later; check Oracle before assuming which shape is live.
- VM path: `/opt/cheapchops`; stack: `docker-compose.prod.yml` (Postgres 16 + API/PWA container + Caddy TLS, only 80/443 public, Postgres internal).
- Public hostname is currently the temporary sslip.io host; a custom domain is pending. Caddy reads `CHEAPCHOP_DOMAIN` from `/opt/cheapchops/.env`.
- Production secrets live only in `/opt/cheapchops/.env` on the VM and `~/.config/cheapchop/oracle.env` on the operator Mac (mode 600). Never commit them. The PWA uses a bearer token entered by the user.
- SSH key for the VM: `~/.ssh/cheapchop_oracle_ed25519`. Oracle console access is available through the official `oracle-oci` MCP server (`~/.config/opencode/opencode.json`, OCI profile `DEFAULT`, region `ap-sydney-1`).
- A 15-minute user cron on the VM runs `docker compose -f docker-compose.prod.yml exec -T api cheapchop ingest tick --source all`; logs go to `/home/ubuntu/cheapchop-tick.log`.
- No custom domain, no off-host backup yet.

## Repo layout

- `cheapchop/` — Python package: adapters (`adapters/`), ingestion runner/replay/scheduler (`ingestion/`), catalogue queries/matching/seed/mapping I/O (`catalogue/`), FastAPI app (`api/app.py`), CLI (`cli.py`), models (`models.py`), settings.
- `web/` — PWA: `index.html`, `styles.css`, `app.js`, `config.js`, `manifest.webmanifest`, `sw.js`, icons. Served by FastAPI at `/`. Cached assets use `cheapchop-shell-v2`.
- `migrations/` — Alembic; head is `9b7f2c4d1a6e` (adds `source_schedules`).
- `config/` — `sources.yml` (adapter + schedule config), `seed/canonical_items.yml` (24 canonical items), `mappings.yml` (versioned confirmed mappings: 15 active — 6 ALDI + 9 Coles), `manual_prices.yml`.
- `deploy/Caddyfile`, `docker-compose.prod.yml`, `Dockerfile`, `.dockerignore`, `fly.toml` (optional template).
- `tests/` — 98 offline tests (unit, fixtures, runner/replay/scheduler, API, web, migrations). Requires Postgres 16.
- `docs/specs/` — design docs. `docs/plans/` — implementation plans. `docs/hosting-options.md` — hosting research. `docs/phase0-report.md` — live Coles/ALDI access probes.

## Commands

```bash
# Local (needs PostgreSQL 16; tests default to postgresql+psycopg://cheapchop:cheapchop@localhost:5432/cheapchop_test)
.venv/bin/python -m pytest -q
node --check web/app.js && node --check web/sw.js

# Database / data
.venv/bin/cheapchop db upgrade
.venv/bin/cheapchop seed load
.venv/bin/cheapchop mappings import [path]     # versioned mappings; bootstraps missing SKUs
.venv/bin/cheapchop mappings export [-o path] # active mappings -> config/mappings.yml
.venv/bin/cheapchop match add --item <slug> --retailer <retailer> --sku <sku> --base-quantity <qty> --base-unit <kg|L|each> [--notes ...]
.venv/bin/cheapchop match list --item <slug> --json
.venv/bin/cheapchop skus list --retailer <retailer> [--unmapped] [--json]

# Ingestion
.venv/bin/cheapchop ingest run --source <aldi|coles|manual> [--dry-run]  # forced full plan
.venv/bin/cheapchop ingest tick --source all [--json]                    # scheduled cadence; skips when not due
.venv/bin/cheapchop ingest replay <run-id> [--dry-run]
.venv/bin/cheapchop sources status [--json]
.venv/bin/cheapchop serve --host 127.0.0.1 --port 8000

# Production VM (from local Mac)
ssh -i ~/.ssh/cheapchop_oracle_ed25519 ubuntu@<vm-ip>
cd /opt/cheapchops && docker compose -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.prod.yml exec -T api cheapchop db upgrade
docker compose -f docker-compose.prod.yml exec -T api cheapchop seed load
docker compose -f docker-compose.prod.yml exec -T api cheapchop mappings import
docker compose -f docker-compose.prod.yml exec -T api cheapchop ingest tick --source all
```

## Current architecture and invariants

- **Canonical-first (v1, deployed):** canonical items → confirmed `sku_matches` → `retailer_skus` → `price_observations` → `current_prices`. The PWA/API only show canonical items and their confirmed mapped offers.
- **Money:** integer cents; unit price normalised per canonical base unit (`kg`, `L`, `each`). Never floats for money.
- **Freshness:** automated offers fresh for source window (36h default) from `last_checked_at`; manual offers fresh through `valid_until` otherwise `observed_at + 14 days`; unchanged re-import never extends freshness. Promotions without source end date expire Tuesday 23:59 Sydney. Stale/expired offers stay visible in item details but are excluded from comparisons/plans.
- **Provenance:** raw snapshots under `data/raw/` (local, gitignored; `/data/raw` volume in prod) + DB references; replay uses `supersedes_observation_id` and never extends freshness.
- **Mappings:** only confirmed mappings make prices appear. Pack-size change suspends mapping (`pack_size_changed`). `config/mappings.yml` is the portable record; re-export after CLI changes and commit it. Approximate-weight products are flagged in mapping notes (e.g. Kent pumpkin, yellow nectarines).
- **Scheduler:** `ingest tick` is persisted in `source_schedules`. ALDI/manual use interval mode (~720 min) with failure backoff. Coles uses adaptive mode: at most one robots-allowed request per due event, discovery every 12h, mapped product refresh after 24h, minimum 60m spacing, challenge → `blocked` + persisted cooldown 4h→12h→24h→48h (jitter, cap), step down one tier per success. Never retry in a burst.
- **Source/risk posture:** personal use; honest UA; polite throttling; **no challenge/CAPTCHA/login/paywall bypass**, no headless browser. Coles `/search/` and ALDI `/results` are robots-disallowed and search remains disabled. A challenge is a recorded failed source run, not something to defeat. Public/commercial use needs licensed/official data or consent.
- **PWA auth:** if `CHEAPCHOP_API_TOKEN` is set, `/v1/*` requires `Authorization: Bearer <token>` (`/health` and static shell are open). `serve` refuses non-loopback without a token. PWA stores the token in browser localStorage and clears the API cache when token changes. `web/config.js` has `apiBase` only; optional `CHEAPCHOP_CORS_ORIGINS` for split hosting.
- **Provenance/API:** `/v1/sources` returns source health + `latest_run` + `schedule`; `/v1/items` has `mapped_offer_count`; `/v1/items/{slug}/prices`, `/v1/compare`, `/v1/products/{public_id}`. See the API table in `README.md`.
- **Tests:** tests run offline (no live retailer calls). Add/adjust tests for behaviour changes; run full suite before pushing. Commit/push to `main` (repo is public).

## Agreed design direction — product-first catalogue with semantic grouping (not yet implemented)

Triggered by a yoghurt search: the live catalogue showed one unpriced canonical “Greek yoghurt” while ALDI sells many yoghurts. The current 24-item canonical list and manual mappings are a bottleneck for a broader “search groceries, compare prices” product.

Agreed direction (full detail: `docs/specs/2026-12-26-product-first-semantic-catalogue-design.md`):

- **Retailer products are primary.** Every discoverable product can be stored/searched without pre-creating a canonical item.
- **Semantic grouping is an overlay:** categories/hierarchy, product groups (e.g. plain Greek yoghurt), facets (brand, flavour, fat, protein, organic, pack size). Pack sizes remain separate products inside a group, compared by unit price.
- **Grouping confidence matters:** GTIN + deterministic attributes + semantic/LLM suggestions; high-confidence = eligible for “cheapest equivalent”; low-confidence = “similar products” only; user corrections override. No false equivalence.
- **Pipeline split:** broad low-frequency discovery → lightweight product inventory + latest prices; narrow adaptive refresh for grouped/tracked products → full history; derived grouping pass (must not increase retailer request volume). Keep current no-bypass/Coles adaptive scheduler rules.
- **Source reality:** ALDI deeper discovery needs subcategory/pagination investigation; Coles remains limited to `/on-special` + seeded product URLs (no full-catalogue source without official/licensed access); Woolworths/IGA future.
- **Open questions:** grouping engine/model/cost, confidence thresholds, price-history policy for broad catalogue (latest-only vs change-only vs retention), migration from `canonical_items`/`sku_matches` to groups/memberships, API/PWA UX.
- **Immediate next step:** bounded ALDI dairy/yoghurt discovery + semantic grouping pilot before any schema/API rewrite.

The old v1 design is in `docs/specs/2026-12-25-cheapchop-catalogue-design.md`; the adaptive scheduler design is in `docs/specs/2026-12-26-adaptive-ingestion-scheduler-design.md`. The deployed system still implements v1 canonical-first until this pivot is designed and migrated.

## Working agreements

- Keep this file and `docs/` updated when a durable decision or operational fact changes.
- Preserve public-repo hygiene: never commit `.env`, tokens, OCI keys, raw snapshots (`data/raw/`), local scratch, or personal paths.
- Do not deploy or change production without checking with the user; use the `oracle-oci` MCP/SSH only for approved work and don't print secrets.
- Keep changes minimal and consistent with existing structure; add tests and verify before pushing.

# cheapchop

A product-first grocery price catalogue for Australia, with a responsive installable web app (PWA).

Retailer products are stored and searchable directly, with deterministic semantic grouping layered over them as a confidence-scored overlay. The backend ingests retailer offers and manual entries into PostgreSQL, normalises pack sizes, records provenance and freshness, and serves a read-only API for comparing comparable products and showing lower-confidence matches as “similar”. The PWA in `web/` consumes that same API, works on desktop and mobile, and can be installed and read offline.

> **Personal project, not affiliated with any retailer.** Data is compiled from public pages and manual entries. Check retailer terms and your local obligations before using it publicly or commercially. See [Data and terms](#data-and-terms) below.

## What is in this repository

- `AGENTS.md` — project memory: current state, invariants, deploy commands and agreed design direction.
- `cheapchop/` — Python package: adapters, ingestion pipeline, catalogue queries, FastAPI read API and Typer CLI.
- `web/` — responsive no-build PWA: catalogue, item price sheets, saved shopping list with plan estimates, source health, API token dialog, offline caching, manifest, service worker and icons.
- `migrations/` — Alembic schema migrations (PostgreSQL 16).
- `config/` — adapter config, the 24-item seed catalogue, confirmed mappings (`config/mappings.yml`) and manual price template.
- `tests/` — unit, adapter fixture, pipeline, replay, API, PWA asset and migration tests (all run offline).
- `scripts/` — launchd scheduler template and Phase 0 probe.
- `prototype/` — the original no-build design-concept prototype (`prototype/index.html`).
- `docs/specs/2026-12-25-cheapchop-catalogue-design.md` — v1 approved design (currently deployed canonical-first system).
- `docs/specs/2026-12-26-product-first-semantic-catalogue-design.md` — product-first catalogue + semantic grouping direction; first pass implemented 2026-12-26.
- `docs/plans/2026-12-26-cheapchop-catalogue-v1.md` — implementation plan.
- `docs/plans/2026-12-26-adaptive-ingestion-scheduler.md` — adaptive scheduler implementation plan.
- `docs/hosting-options.md` — 2026 desk research on free/low-cost hosting for API, Postgres, scheduler and PWA.
- `docs/phase0-report.md` — live access probes (including time-separated pass 2) and coverage notes.

## Architecture

```
config/sources.yml ─▸ scheduled CLI (`cheapchop ingest tick --source all`)
                         │
                         ├─ adapters: Coles, ALDI, Manual YAML
                         ├─ raw snapshots → data/raw/ (content-addressed, local)
                         ├─ parse → validate → dedupe (product page wins)
                         └─ PostgreSQL: products, matches, prices, provenance, health
                                             │
                                             ▼
                         read-only FastAPI (`/v1/...`) + PWA at `/` + CLI
```

- **Stack:** Python 3.12, FastAPI, SQLAlchemy 2, Alembic, psycopg 3, Pydantic v2, httpx, selectolax, Typer, pytest, PostgreSQL 16. Frontend is plain HTML/CSS/JS with no build step or external runtime dependencies.
- **One codebase:** API process, static PWA and CLI. No queue, search cluster, object store or frontend bundler in v1.
- **Source isolation:** one adapter per retailer behind `SourceAdapter`. A blocked or broken source fails its own run and is reported in source health.
- **Catalogue levels:** retailer products (`retailer_skus`) are primary and searchable without canonical setup. Derived groups (`product_groups` + `product_group_memberships`) overlay them with confidence; only memberships at/above `0.75` are comparable. Legacy curated `canonical_items` / confirmed `sku_matches` remain as high-confidence curated groups for backward compatibility.

## Quick start (local)

Requires Python 3.12+ and PostgreSQL 16 (Docker Compose is provided).

```bash
cp .env.example .env
docker compose up -d db

python3.12 -m venv .venv
.venv/bin/pip install -e ".[dev]"

.venv/bin/cheapchop db upgrade
.venv/bin/cheapchop seed load
.venv/bin/cheapchop recipes seed
.venv/bin/cheapchop mappings import
```

`mappings import` loads the versioned confirmed mappings from `config/mappings.yml` (bootstrapping missing SKUs from embedded metadata), so a fresh database starts with the known ALDI mappings. It is idempotent and creates no price observations.

Optional manual entries live in `config/manual_prices.yml` (see the commented example). Then run what you want:

```bash
# Safe check first (fetch + parse + validate, no database writes)
.venv/bin/cheapchop ingest run --source aldi --dry-run

# Real ingestion (explicit full runs; ALDI and manual)
.venv/bin/cheapchop ingest run --source manual
.venv/bin/cheapchop ingest run --source aldi

# Scheduler tick (safe to run often; only due sources make requests)
.venv/bin/cheapchop ingest tick --source all
```

> **Coles uses adaptive scheduling.** It is enabled in `config/sources.yml` with `schedule.mode: adaptive`. A tick makes at most one robots-allowed request (discovery `/on-special` or one mapped product page) when due, and stops with a persisted cooldown (4h → 12h → 24h → 48h, with jitter) when Coles serves its JS challenge; the level only steps down after 24h without another challenge. Coles steady spacing is ~1 request/hour, with no accelerated backfill. The parser has been verified against live Coles responses, but Coles availability is intermittent and no challenge is bypassed. Use `ingest tick --source coles` for scheduled-style checks; `ingest run --source coles` is a forced full run for ad hoc testing. Manual entries remain the fallback for gaps. See `docs/specs/2026-12-26-adaptive-ingestion-scheduler-design.md`.

Inspect what was ingested and confirm mappings:

```bash
.venv/bin/cheapchop products search mango --retailer coles
.venv/bin/cheapchop skus list --retailer coles --unmapped
.venv/bin/cheapchop match add --item mangoes --retailer coles --sku 409499 --base-quantity 1 --base-unit each
.venv/bin/cheapchop match list --item mangoes
.venv/bin/cheapchop prices show mangoes
# Confirm mappings, derive groups and prune old data
.venv/bin/cheapchop groups rebuild
.venv/bin/cheapchop groups list --q yogurt
.venv/bin/cheapchop groups show greek-yoghurt
.venv/bin/cheapchop maintenance prune --observation-months 6 --raw-days 30 --dry-run
.venv/bin/cheapchop sources status
.venv/bin/cheapchop runs list
```

`groups rebuild` runs automatically inside every successful ingestion/replay — incrementally for single-page/product runs and fully when a catalogue sweep completes. It derives groups for all active products from title/category/pack size and preserves confirmed canonical mappings as curated groups at confidence `1.0`. Low-confidence groups stay searchable but are shown only as similar products, never as equivalent cheapest offers.

`maintenance prune` enforces retention: price observations older than six months are removed unless referenced by `current_prices`; unreferenced raw snapshots older than 30 days are removed with their blobs. New raw snapshots are gzip-compressed on disk (legacy uncompressed snapshots remain readable).

### Versioned mappings

Confirmed mappings are database-independent data and live in `config/mappings.yml`.

```bash
# After confirming/updating mappings with the CLI, refresh the repo file:
.venv/bin/cheapchop mappings export

# On a fresh or deployed database, recreate SKUs + confirmed mappings:
.venv/bin/cheapchop mappings import

# Use a different file:
.venv/bin/cheapchop mappings export --output /tmp/mappings.yml
.venv/bin/cheapchop mappings import /tmp/mappings.yml
```

- Export includes **active** mappings only, ordered by item/retailer/SKU, plus SKU bootstrap metadata (`name`, `product_url`, pack size, brand, GTIN).
- Import validates the whole file atomically through the same rules as `match add` (canonical item, base unit/quantity, positive values). Missing SKUs are created from the embedded metadata; existing SKU metadata is never overwritten. Importing also reactivates suspended mappings in the file and does not create prices.
- The file is safe to commit (public product URLs/names, no secrets). Re-run `mappings export` after changing mappings on the local database.

If a mapped SKU's pack size changes, ingestion suspends its mapping (`pack_size_changed`). Confirm the new conversion to reactivate it:

```bash
.venv/bin/cheapchop match update --item mangoes --retailer coles --sku 409499 --base-quantity 2 --base-unit each --notes "confirmed 2-pack"
```

Replay stored raw snapshots with the current parser (old data never gets fresher; corrected observations supersede previous ones):

```bash
.venv/bin/cheapchop ingest replay <run-id> --dry-run
.venv/bin/cheapchop ingest replay <run-id>
```

Run the API and web app locally (binds `127.0.0.1:8000`):

```bash
.venv/bin/cheapchop serve
# Open the PWA:  http://127.0.0.1:8000/
# OpenAPI docs:  http://127.0.0.1:8000/docs
```

The PWA is served at `/` by the same FastAPI process. If `CHEAPCHOP_API_TOKEN` is set, the app shows a token gate and stores the token you enter in that browser's local storage; it is sent as `Authorization: Bearer <token>` only to `/v1/*`. In the production Cloudflare Tunnel deployment, Caddy injects the internal token upstream so visitors do not need to enter one.

## API (v1, read-only)

| Endpoint | Purpose |
| --- | --- |
| `GET /health` | Liveness |
| `GET /v1/sources` | Health per `(source_id, retailer_id)` row; manual rows are separate; includes `latest_sweep` progress (ALDI, Coles, IGA Shop `igashop`/`iga`) |
| `GET /v1/groups` | Derived product groups (`category`, `q`, `limit`, `offset`), SQL-paginated; auto groups without a comparable current offer are hidden while curated groups stay listed; returns top-level `summary` (`listed_groups`, `comparable_groups`, `comparable_offers`); `collapse_units=true` collapses unit-suffix siblings into one family card with `unit_variants` |
| `GET /v1/groups/{slug}/prices` | Comparable offers (`confidence >= 0.75`), separate `similar` offers below threshold, `cheapest`, and `group.unit_variants` for switching pack units |
| `GET /v1/specials` | Fresh comparable promotions with a real discount, label or multibuy signal (`retailer`, `category`, `q`, `sort` = `discount`/`unit`/`ending`, `limit`, `offset`), with discount cents/percent, group link, image and **scoped** retailer/category facets; same-price/discount variant buckets collapse into one card with `variant_count` |
| `GET /v1/recipes` | Active recipes with live retailer-specific ingredient offers, featured seasonal/special items and both estimated pack total (`estimated_total_cents`) and recipe-portion total (`estimated_portion_total_cents`) |
| `GET /v1/recipes/{slug}` | One recipe with enriched ingredients and method |
| `GET /v1/products` | Search active retailer products by name/brand/size/SKU with relevance ordering (`q`, `retailer`, `limit`, `offset`), joined current price and group info |
| `GET /v1/products/{public_id}/history` | Recorded price observations (`days`, default 180) with pack and normalised unit prices |
| `GET /v1/products/{public_id}` | One ingested retailer product (e.g. `coles_409499`), including withdrawn products with category path, group info and lifecycle fields (`lifecycle_status`, `last_seen_at`, `missing_since`, `missing_sweeps`, `withdrawn_at`, `removal_reason`) |
| `GET /v1/items` | Legacy canonical ingredient list (`category`, `q`, `limit`, `offset`) |
| `GET /v1/items/{slug}/prices` | Confirmed canonical offers, with unit price, freshness, store context, multibuy fields and provenance |
| `GET /v1/compare?items=slug1,slug2` | Cheapest fresh comparable offer per group (falls back to group offers for group slugs; excludes low-confidence similar offers) |

```bash
curl 'http://127.0.0.1:8000/v1/groups?q=yogurt'
curl 'http://127.0.0.1:8000/v1/groups/greek-yoghurt/prices'
curl 'http://127.0.0.1:8000/v1/products?q=yogurt'
curl 'http://127.0.0.1:8000/v1/compare?items=truss-tomatoes&include_stale=true'
```

- Money is integer cents; `unit_price_cents` is normalised per canonical base unit (`kg`, `L`, `each`).
- Offers carry `freshness_tier`: `tracked` (normal short window, confirmed mapped SKUs), `manual`, or `catalogue` (source window, bulk-browse snapshot). Catalogue offers older than 7 days have `is_comparable: false` and cannot win cheapest/plans. The PWA labels catalogue snapshots explicitly.
- If `CHEAPCHOP_API_TOKEN` is set, every `/v1/*` request requires `Authorization: Bearer <token>`; `/health` stays open. `cheapchop serve` refuses to bind beyond localhost without a token. Behind the production Caddy/Cloudflare Tunnel setup, Caddy supplies the internal bearer token upstream, so browser visitors need no token and there is no Authelia layer.
- `compare` ranks by unit price, then pack price, then fixed retailer order; multibuy offers are returned but ignored.
- Every offer carries `freshness` (`fresh` / `stale` / `expired` / `unavailable`) and `is_stale`, plus `observed_at`, `last_checked_at`, `raw_document_id`, `run_id`, `source_type` and product URL.
- Low-confidence group memberships (`confidence < 0.75`) are returned in `similar` and never in `offers`/`cheapest`.
- Deferred endpoints: `/v1/runs`, equivalents history, 30-day stats, favourites, server-side price target delivery.

### Freshness rules

- **Automated offers:** fresh while `last_checked_at` is within the source window (default 36 h; Coles 21 days for the full-catalogue browse crawl, IGA Shop 4 days, mapped Coles SKUs refresh daily). A failed run is shown in `/v1/sources`; offers age out after the window. Catalogue-tier offers older than 7 days remain visible but have `is_comparable: false` and are excluded from cheapest comparisons/plans.
- **Manual offers:** fresh through `valid_until` if set, otherwise `observed_at + 14 days`. Re-importing unchanged YAML does not extend freshness; update `observed_at` to re-verify.
- Campaign promotions without a source end date expire at the next Tuesday 23:59 Australia/Sydney (catalogue-week default).
- **SKU lifecycle and removal:** `retailer_skus.lifecycle_status` is `active`, `missing` or `withdrawn`. Coles browse requests carry `catalog_scope: coles:browse:all`; completed sweeps update `catalog_sku_presence`, and previously-seen SKUs absent from two consecutive complete sweeps trigger a direct `verify` product-page request. HTTP 404/410 marks the SKU withdrawn (excluded from search/groups, history retained); HTTP 200 clears missing; blocked stays unresolved. Partial/blocked/failed sweeps never mark absence. Mapped product direct 404/410 also withdraws.

## Web app (PWA)

`web/` is served at `/` by `cheapchop serve` and the Docker image:

- **Catalogue** — server-paginated, searchable product groups (60 per page with Load more) with category filters; hero totals come from the `/v1/groups` `summary`; cards collapse unit-suffix siblings into one family card (e.g. Bread / Bread (each)), show formatted pack sizes and a “Watching ≤ $X” marker when watched; group sheets include a pack-unit selector backed by `unit_variants` plus a sticky in-sheet toolbar (search, sort, store/variant chips), a restrained top-picks block (best overall + cheapest by store, hidden when filtered or for small groups), compact ranked offer rows rendered in chunks (12 then “Show 25 more”), and collapsed similar products (auto-opened when filters match only similar). Search shows the top 4 matching retailer products above group cards with “Show all”, and opening a group from a special/recipe/list/product result presets the store and highlights that exact offer. Cards show comparable/similar counts, cheapest fresh comparable offer and remote product-image thumbnails (emoji fallback) directly from `/v1/groups`. Search also queries `/v1/products` live for matching retailer products with relevance-ranked results.
- **Specials** — `#/specials` shows fresh comparable promotions by store/category with discount breakdown, images, expiry per offer and load-more, sourced from `/v1/specials`; supports search (`q`), sort (biggest discount / lowest unit price / ending soon), scoped filter counts, and “View at store” links; collapsed variant groups show an “N options at this price” chip.
- **Recipes** — `#/recipes` shows one seasonal/specials-led recipe per shop (Coles, IGA, ALDI), with real group links and live retailer-specific ingredient prices from `/v1/recipes`; cards show both a **Recipe portion ≈ $X** estimate and the full **Pack cost ≈ $Y** basis, plus an “Add ingredients to my list” action (missing count / all-in-list state). Seeded with `cheapchop recipes seed` and structured for later LLM regeneration.
- **Family grouping** — automatic groups are product families (type + meaningful style/variety), not one group per flavor/qualifier: e.g. Greek / Natural / Flavoured Yoghurt, separate cheese varieties, Potato / Corn Chips, Bread, Pasta Sauce. Head-noun guards avoid compound false merges (e.g. Butter Chicken is not Butter, egg pasta is not Eggs, ice cream/protein shakes are not Brownies/Snack Bars); non-food/other unit variants are not split out, and auto groups without comparable offers are hidden from the default catalogue (similar-only groups appear only in explicit search results). Flavor, claims, form and variety are stored as variants and shown as filters/labels in group sheets; unknown product types stay searchable but ungrouped. The catalogue collapses unit-suffix siblings (e.g. Bread / Bread (each)) into one family card with `unit_variants` and an in-sheet pack-unit selector; the underlying slugs remain distinct so recipes and links keep working. Collapsed listing/search visibility aggregates member and comparable-offer counts across variants (while still excluding unmeasured auto siblings), so split produce families like Shallots (kg) + Shallots (each) remain findable.
- **Category sheet / groups** — product groups carry 6-month price history, and corrections can be retained via `groups assign`, `groups unassign` and `groups merge`; `groups audit` reports grouping quality metrics. Shared GTINs create exact cross-retailer groups at confidence 0.99.
- **Group sheets** — comparable offers with pack price, normalised unit price, freshness, promotion/multibuy notes, store context, variant labels/filter facets (flavor, variety, form, attributes), last-checked time and a link to the retailer page. Lower-confidence matches appear in a separate **Similar products** section and are never ranked as equivalent. Stale/expired offers remain visible for reference.
- **Product detail/history** — search results open `#/product/<public_id>` with lifecycle status, current price/tier, group info, 6-month SVG price-history chart and a local watch-price target (toast/browser notification when the target is met).
- **My list / watchlist** — saved in `localStorage` on that device. Compares fresh offers, switches between best two-stop, cheapest split and best one-stop plans, supports per-item removal and list copying, and shows a Price watches panel. Watches also appear in Data with nav count badges and catalogue-card “Watching ≤ $X” markers; targets use an accessible dialog and alert on the device (toast plus browser Notification if granted) when a fresh comparable price meets the target; scheduled server-side email/Telegram digest delivery remains to be connected to a channel.
- **Data** — source health and latest-run stats from `/v1/sources`, plus freshness rules and token/install controls.
- **PWA** — installable manifest and icons, standalone display, service worker app-shell precache, network-first API reads with offline fallback and a clear "saved data" banner. Offline copies live in browser Cache Storage on that device; saving or clearing a token clears the API cache.

**Runtime config:** `web/config.js` contains only `apiBase` (empty = same origin) and no secrets. For separate static hosting (for example Cloudflare Pages), set `apiBase` to the API origin, set `CHEAPCHOP_CORS_ORIGINS` on the API to the exact PWA origin(s), and redeploy. Never put an API token in `config.js` or any static file.

**Files:** `web/index.html`, `web/styles.css`, `web/app.js`, `web/config.js`, `web/manifest.webmanifest`, `web/sw.js`, `web/favicon.svg`, `web/icons/`. Static responses use `Cache-Control: no-cache` for ETag revalidation. The app is hash-routed (`#/`, `#/item/<slug>`, `#/specials`, `#/recipes`, `#/list`, `#/data`), so no server rewrite/fallback is needed.

## Adapters

- **Coles** (`cheapchop/adapters/coles.py`): parses embedded `__NEXT_DATA__` from `/on-special`, robots-allowed `/browse/<category>` pages (including `?page=N`), optional `/search/products?q=...` (disabled) and `/product/...` pages. Maps relative `imageUris` against the page's `assetsUrl` CDN base. Mapped SKUs are refreshed by direct product-page requests. Challenge/bot-check pages raise `SourceBlockedError` (recorded as `blocked`, never bypassed). Store context defaults to `network_default` unless configured. **Enabled with adaptive scheduling** across `/on-special`, mapped SKU pages and the full robots-allowed `/browse` catalogue tree (22 top-level categories, ~709 pages, 21-day freshness window, 7-day catalogue comparison cap, background page refresh 14 days). Access can be intermittent; persisted cooldowns and source health expose blocks.
- **ALDI** (`cheapchop/adapters/aldi.py`): parses category product tiles (category sitemap URLs) and direct product pages; optional `/results?query=...` search stays disabled. When `follow_links: true` (default in `config/sources.yml`), a run follows same-aisle subcategory links and `?page=N` pagination found on category pages, bounded by `max_category_pages` (6) and `max_requests` (120). Pack sizes handled for `g`, `kg`, `mL`, `L`, `each`, and per-kg items.
- **IGA Shop** (`cheapchop/adapters/igashop.py`): store-specific source pinned to Locali by Romeo's IGA, 388 George St Sydney 2000 (`retailerStoreId=82212`, Pickup mode). Uses IGA Shop's public `/api/storefront` endpoints under a 5-minute-tick adaptive sweep (100-item pages, ~100 pages); parsed pack/unit prices, promos, availability and store-specific prices, with `locali-george-st` seeded as the IGA default location. Product URLs are public IGA Shop pages; missing-SKU verification uses the product API endpoint.
- **Manual** (`cheapchop/adapters/manual.py`): one YAML run can span retailers; updates only `(manual, retailer_id)` health rows and never overwrites automated health. Entries without `location` use the retailer's default location.

Configuration lives in `config/sources.yml`. Search endpoints are disabled by default; enabling them is an explicit accepted-risk choice under the personal-use posture.

### Data and terms

This is a personal, non-commercial project. It is not affiliated with or endorsed by Coles, ALDI, Woolworths, IGA or any other retailer.

- Coles `robots.txt` disallows `/search/`; ALDI disallows `/results`. Retailer terms restrict copying/automated access. This repository treats terms/robots as accepted risk for personal use and records that decision in the design — that is not legal advice and grants no rights to redistribute data.
- No captcha/bot-check bypass, no login/paywall circumvention. A blocked page fails the request and falls back to configured pages/manual entries.
- For public or commercial use, use official APIs, licensed data or written consent. The ACCC's 2025 supermarkets inquiry recommended dynamic price APIs from Coles and Woolworths; no public API was available to this project as of December 2026.
- Prices are catalogue/listing prices with timestamps, not binding offers or guaranteed local stock.

**Public repository hygiene:** `.env`, raw snapshots (`data/raw/`), virtualenvs and local caches are gitignored. No credentials or personal addresses belong in this repo.

## Scheduling

macOS: edit `scripts/com.cheapchop.ingest.plist` (replace `/Users/YOU/cheapchops` and log paths), copy to `~/Library/LaunchAgents/`, then:

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.cheapchop.ingest.plist
```

It runs `cheapchop ingest tick --source all` every 15 minutes via `StartInterval`; the tick reads persisted due times and makes no retailer request when nothing is due. On Linux run the same command from cron or a systemd timer every 15–30 minutes. `cheapchop ingest run --source all` remains an explicit full run for ad hoc testing and is not the scheduled command.

**How the scheduler behaves**

- **Interval sources** (ALDI; manual defaults to the same): run the adapter's full request plan when due, normally every 720 minutes, then back off (15m → 30m → 60m → 120m → 360m + jitter) on failure.
- **Adaptive Coles:** makes at most one request per due tick. Priority is `/on-special` discovery → daily `/browse` index (`catalog_scopes` refresh) → mapped product pages due after 24h → missing-SKU verification → full-catalogue `/browse/<category>` pages (refresh after 14 days). Coles steady spacing is ~1 request/hour (`min_spacing_minutes: 60`); there is no accelerated backfill for Coles after live challenges at 5m and ~15m spacing. Unvisited pages in a running sweep take priority over due page refreshes.
- **Full Coles browse coverage:** `/browse` is robots-allowed and server-rendered; a daily `/browse` index updates the category/page plan in `catalog_scopes` (22 categories, ~33,498 products, 48/page, ~709 pages measured 2026-12-26), with `config/sources.yml` `browse_paths` as fallback. At one request per hour, a full sweep takes roughly 50–60 days after mapped-SKU priorities, so full-catalogue freshness is partial; `sweep_max_age_minutes: 129600` lets the sweep complete without repeated 20-day aborts. Coles offers use a 21-day freshness window; catalogue snapshots older than 7 days are excluded from cheapest comparisons; mapped Coles items are still refreshed daily.
- **Sweeps and removal:** each full traverse is recorded in `catalog_sweeps` / `catalog_sweep_pages`; only a complete sweep updates `catalog_sku_presence`. Baseline sweep learns presence; later complete sweeps mark previously-seen absence as `missing` (counted), and after 2 missing sweeps a direct verify request decides active vs `withdrawn` (404/410). Partial or challenged sweeps never trigger absence. A running sweep older than `sweep_max_age_minutes` (20 days default) is failed and restarted; browse 404/410 beyond a shrunk category is treated as an empty page; unvisited pages in a running sweep are due immediately.
- **Retention and backups:** raw snapshots are compressed gzip on disk; `cheapchop maintenance prune` keeps price observations for 6 months (current observations always kept) and prunes unreferenced raw snapshots after 30 days. The VM cron runs this daily; `scripts/backup.sh` writes rotated local Postgres dumps and can rsync to `CHEAPCHOP_BACKUP_RSYNC` once an off-host target is configured. Log rotation template: `deploy/logrotate-cheapchop`.
- **Scaling:** product/group search lists use SQL pagination and joined queries (no per-row N+1); trigram GIN indexes cover names/brands/size/category/group search text; single-run grouping updates only touched SKUs while sweep completion/CLI does a full reconcile.
- **Challenges:** the first challenge stops the attempt (`blocked`) and starts a persisted cooldown. The cooldown level increases 4h → 12h → 24h → 48h on repeated challenges (capped at 48h, ±10% jitter) and only steps down one tier after 24h without another challenge (`cooldown_step_down_minutes`); a single quick success does not reset escalation.
- **State** lives in `source_schedules` (due time, cooldown level/until/decay time, last request, consecutive successes/failures and run counters), survives restarts, and is shown by `cheapchop sources status` and the `/v1/sources` API/PWA Data view. An overlapping tick claims a due source with a short in-flight hold, so it cannot double-fetch.
- **No bypass:** Coles `/search/` stays disabled; only robots-allowed discovery and product pages are used.

**Coles access caveat:** Phase 0 pass 1 was challenge-blocked; pass 2 (~9.4 hours later) recovered intermittently, and later live checks showed the same pattern (valid HTML parsed into 58 offers, then challenges after a burst). The adaptive mode is designed for that reality and is the default Coles path, but it has not yet been proven over days on a cloud IP. If it stays blocked, entries age stale and manual Coles prices cover gaps. A full 24-hour probe is still useful before relying on unattended Coles coverage: `.venv/bin/python scripts/phase0_probe.py --delay 1.5`.

## Deploying the production stack (single VM)

`docker-compose.prod.yml` runs PostgreSQL 16, the API + PWA container, an internal Caddy server (HTTP only, security headers, compression) and a `cloudflared` Cloudflare Tunnel connector on one Ubuntu Docker host. Nothing publishes inbound ports; Cloudflare terminates TLS at the edge and forwards `CHEAPCHOP_DOMAIN` through the tunnel to `caddy:80`. Caddy injects `CHEAPCHOP_API_TOKEN` upstream so public visitors need no token; add Authelia or Cloudflare Access separately if you want a login gate.

1. Create a remotely-managed Cloudflare Tunnel and configure public hostname `shop.kevinleung.me` → `http://caddy:80` (fallback `http_status:404`), plus a proxied DNS CNAME `shop.kevinleung.me` → `<tunnel-id>.cfargotunnel.com`. No inbound 80/443 needs to be open; keep SSH restricted.
2. Clone the repo and create `.env` from `.env.example`. Set:
   - `POSTGRES_PASSWORD` — URL-safe random value, e.g. `openssl rand -hex 24`
   - `CHEAPCHOP_API_TOKEN` — e.g. `openssl rand -hex 32` (internal only; Caddy injects it upstream)
   - `CHEAPCHOP_DOMAIN` — the public hostname, e.g. `shop.kevinleung.me`
   - `CLOUDFLARE_TUNNEL_TOKEN` — connector token from the Cloudflare Tunnel (secret)
   - keep `POSTGRES_USER` / `POSTGRES_DB` as `cheapchop` unless you also change the URL builder in `docker-compose.prod.yml`
3. Start the stack and initialise the database:
   ```bash
   docker compose -f docker-compose.prod.yml up -d --build
   docker compose -f docker-compose.prod.yml exec api cheapchop db upgrade
   docker compose -f docker-compose.prod.yml exec api cheapchop seed load
   docker compose -f docker-compose.prod.yml exec api cheapchop mappings import
   ```
4. Add a user cron entry for the scheduler tick (and one for backups):
   ```cron
   */15 * * * * cd /opt/cheapchops && docker compose -f docker-compose.prod.yml exec -T api cheapchop ingest tick --source all >> /var/log/cheapchop-tick.log 2>&1
   ```
   `ingest tick` persists due times/cooldowns; it makes no retailer request when nothing is due. Check `docker compose -f docker-compose.prod.yml exec api cheapchop sources status` or the PWA Data page.
5. Back up Postgres and the raw volume, e.g. nightly `pg_dump` via `docker compose -f docker-compose.prod.yml exec -T db pg_dump -U cheapchop cheapchop | gzip > ...` and copy off-host; raw snapshots live in the `cheapchop_data` volume (`/data/raw`).

## Tests

```bash
# Uses TEST_DATABASE_URL (default: cheapchop_test on localhost:5432)
.venv/bin/pytest -q
```

CI (`.github/workflows/ci.yml`) runs the same tests against PostgreSQL 16 on free public-repo runners. Live network behaviour is not part of the default suite; see `docs/phase0-report.md` and `scripts/phase0_probe.py`.

## Free / low-cost hosting

See **`docs/hosting-options.md`** for the checked 2026 comparison, caveats and step-by-step recipes. The short version:


- **Recommended free-if-possible:** Northflank Developer Sandbox in Melbourne (`australia-southeast`), one Docker service serving API + PWA at `/`, Postgres 16 addon, persistent volume at `/data` for raw snapshots, and a Sydney-timezone cron job running `cheapchop ingest tick --source all` every 15–30 minutes. It has a US$20/mo resource allowance but needs a card and its overage behaviour is not fully documented. Plan only — nothing has been signed up or deployed.
- **Truly zero-cap runner-up:** Oracle Cloud Always Free VM in Sydney (self-managed; idle-reclaim and capacity caveats), or GCP Cloud Run + Neon Free + Scheduler + GCS as a billing-account-based near-free split.
- **Low-cost fallback:** Vultr Sydney 1 GB VPS at about US$5/mo running Docker Compose + Caddy.
- **Static PWA split:** Cloudflare Pages Free is the best static host if decoupled; set `apiBase` in `web/config.js` and `CHEAPCHOP_CORS_ORIGINS` on the API.
- **In this repo:** `Dockerfile` copies `web/` and serves API + PWA on port 8000; `docker-compose.yml` binds local Postgres to `127.0.0.1` only; `.github/workflows/ci.yml` runs tests on free public-repo runners; `fly.toml` remains an optional template (free-tier eligibility and sleeping behaviour need re-checking before relying on it).
- **API token:** set `CHEAPCHOP_API_TOKEN` as a secret when binding off-loopback. The PWA prompts for the token and stores it in the browser; it is never baked into the public repo. The production Cloudflare Tunnel stack keeps the token internal and has Caddy inject it upstream for public visitors.
- **Raw snapshots:** if ingestion runs in a job with `/data` mounted, replay works there. Ingestion run from another machine writes `data/raw/` locally; copy that directory or add object storage before replaying elsewhere. Nothing is deployed or billed automatically by this repository.

## Original prototype

Open `prototype/index.html` directly in a browser. It remains a static design artifact: three weekly-basket experiences (The Weekly Edit, The Market Table, Week, Sorted) with draft price data. The production-facing app lives in `web/` and uses real API data; these two directories are intentionally separate.

# cheapchop — project memory for agents

This file is the entry point for anyone (human or agent) working in this repo. Keep it short and current; put detailed designs in `docs/specs/` and operational detail in `docs/`.

## What this is

cheapchop is a product-first grocery price catalogue for Australia (personal, non-commercial) plus an installable PWA. Retailer products are stored and searchable without pre-creating canonical items; deterministic semantic grouping is layered over them with confidence. It ingests retailer product/pricing pages and manual entries into PostgreSQL, records provenance/freshness, normalises pack sizes and serves a read-only API + PWA.

- **Repo:** https://github.com/kevinleung56/cheapchops (public; keep secrets/raw snapshots/personal paths out)
- **Stack:** Python 3.12, FastAPI, SQLAlchemy 2, Alembic, psycopg 3, Pydantic v2, httpx, selectolax, Typer, pytest, PostgreSQL 16. PWA is plain HTML/CSS/JS with no build step.
- **Retailers:** ALDI, Coles, IGA Shop Online pinned to Locali by Romeo's IGA George St (store `82212`), manual YAML fallback. Woolworths is not implemented.

## Current deployed state (as of 2026-12-26)

- Runs on an **Oracle Cloud Always Free** VM in **Sydney (`ap-sydney-1`)** — currently the Always Free AMD micro fallback (`cheapchop-amd`) because the A1 2 OCPU/12 GB request was still queued with Oracle. A1 capacity can appear later; check Oracle before assuming which shape is live.
- VM path: `/opt/cheapchops`; stack: `docker-compose.prod.yml` (Postgres 16 + API/PWA container + Caddy TLS, only 80/443 public, Postgres internal).
- Public hostname is currently the temporary sslip.io host; a custom domain is pending. Caddy reads `CHEAPCHOP_DOMAIN` from `/opt/cheapchops/.env`.
- Production secrets live only in `/opt/cheapchops/.env` on the VM and `~/.config/cheapchop/oracle.env` on the operator Mac (mode 600). Never commit them. The PWA uses a bearer token entered by the user.
- SSH key for the VM: `~/.ssh/cheapchop_oracle_ed25519`. Oracle console access is available through the official `oracle-oci` MCP server (`~/.config/opencode/opencode.json`, OCI profile `DEFAULT`, region `ap-sydney-1`).
- **Product-first deployment (2026-12-26):** migrations `b4e8c2a1d9f0`, `c9d1e2f3a4b5`, `d2e3f4a5b6c7`, `e3f4a5b6c7d8`, and `f4a5b6c7d8e9` applied on the VM; live stack rebuilt at commit `56c52fd`. ALDI broad discovery succeeded (120 requests, 1,756 offers); Coles `/browse` crawl/lifecycle/sweep ledger live with 21-day freshness (SourceHealth updated live), 7-day catalogue comparison cap (`is_comparable: false` beyond 7d), 14-day browse refresh, daily `/browse` index scope refresh, 90-day sweep max age, 5-minute cron, and steady Coles spacing of 60m (~1 request/hour, no accelerated backfill). Live Coles testing challenged both the 5m cadence (~4 requests) and ~15m spacing (after 5 requests, 20:05 AEDT); Coles is paused 48h until 2026-12-28 21:24 AEDT, with 24h-gated cooldown escalation deployed. Optimisation pass live: SQL-paginated groups/products, incremental grouping, singleton-auto hiding (audit at 14:55 AEDT: 1,706 active groups, 149 listed, 1,901/1,910 products grouped), gzip raw snapshots, 6-month observation/30-day raw retention, daily maintenance + local Postgres backup cron, logrotate, GTIN groups, audit/correction CLI, product history API, freshness tiers (`tracked` vs `catalogue` vs `manual`), PWA product detail/sparkline/watch targets/category facets. **Feature pass live (commit `56c52fd`):** remote product-image thumbnails in PWA/Specials/Recipes with emoji fallback (Coles `imageUris` resolved against `pageProps.assetsUrl`; existing images backfilled from parsed raw snapshots), weekly specials API/PWA (`/v1/specials`, 965 fresh comparable promotions: Coles 178, IGA 787), and 3 agent-seeded recipes one each Coles/IGA/ALDI grounded in live grouped offers (all ingredient offers resolved). **IGA Shop live:** adapter pinned to Locali by Romeo's IGA, 388 George St Sydney 2000 (`retailerStoreId=82212`, Locali `locali-george-st` seeded default IGA location); first tick succeeded with 100 offers, 0 errors, sweep `igashop:store:82212:grocery` running 1/100 pages; `igashop`/`iga` source health succeeded. Woolworths live scraping not added (site disrupted after reported hack).
- A 5-minute user cron on the VM runs `docker compose -f docker-compose.prod.yml exec -T api cheapchop ingest tick --source all`; logs go to `/home/ubuntu/cheapchop-tick.log`. (Coles steady spacing is ~1 request/hour; ALDI/IGA cadences are unaffected.)
- No custom domain, no off-host backup yet.

## Repo layout

- `cheapchop/` — Python package: adapters (`adapters/`), ingestion runner/replay/scheduler (`ingestion/`), catalogue queries/grouping/seed/matching/mapping I/O (`catalogue/`), FastAPI app (`api/app.py`), CLI (`cli.py`), models (`models.py`), settings.
- `web/` — PWA: `index.html`, `styles.css`, `app.js`, `config.js`, `manifest.webmanifest`, `sw.js`, icons. Served by FastAPI at `/`. Catalogue shows derived product groups with inline cheapest prices, product thumbnails from remote `image_url`, plus live retailer-product search; Specials and Recipes views are served from `/v1/specials` and `/v1/recipes`. Cached assets use `cheapchop-shell-v3` and API cache `cheapchop-api-v1`.
- `migrations/` — Alembic; head is `a5b6c7d8e9f0` (adds `product_group_memberships.attributes` for variant metadata; previous `f4a5b6c7d8e9` added `recipes`, `e3f4a5b6c7d8` added `source_schedules.cooldown_decay_at`, `d2e3f4a5b6c7` added `catalog_scopes` and trigram/scan indexes, `c9d1e2f3a4b5` sweeps/lifecycle, `b4e8c2a1d9f0` groups).
- `config/` — `sources.yml` (adapter + schedule config), `seed/canonical_items.yml` (legacy 24 canonical items), `mappings.yml` (versioned confirmed mappings: 15 active — 6 ALDI + 9 Coles), `manual_prices.yml`.
- `deploy/Caddyfile`, `docker-compose.prod.yml`, `Dockerfile`, `.dockerignore`, `fly.toml` (optional template).
- `tests/` — 145 offline tests (unit, fixtures, grouping/GTIN/corrections/families, lifecycle/sweeps, IGA Shop adapter/seed, maintenance/blob retention, runner/replay/scheduler, API/history/freshness/specials/recipes, web, migrations). Requires Postgres 16.
- `docs/specs/` — design docs. `docs/plans/` — implementation plans. `docs/hosting-options.md` — hosting research. `docs/phase0-report.md` — live Coles/ALDI access probes.

## Commands

```bash
# Local (needs PostgreSQL 16; tests default to postgresql+psycopg://cheapchop:cheapchop@localhost:5432/cheapchop_test)
.venv/bin/python -m pytest -q
node --check web/app.js && node --check web/sw.js

# Database / data
.venv/bin/cheapchop db upgrade
.venv/bin/cheapchop seed load
.venv/bin/cheapchop recipes seed [--path config/seed/recipes.yml]  # upsert one seed recipe per shop
.venv/bin/cheapchop mappings import [path]     # versioned mappings; bootstraps missing SKUs
.venv/bin/cheapchop mappings export [-o path] # active mappings -> config/mappings.yml
.venv/bin/cheapchop match add --item <slug> --retailer <retailer> --sku <sku> --base-quantity <qty> --base-unit <kg|L|each> [--notes ...]
.venv/bin/cheapchop match list --item <slug> --json
.venv/bin/cheapchop skus list --retailer <retailer> [--unmapped] [--json]
.venv/bin/cheapchop groups rebuild
.venv/bin/cheapchop groups audit [--json]
.venv/bin/cheapchop groups assign --sku <public-id> --group <slug> [--notes ...]
.venv/bin/cheapchop groups unassign --sku <public-id>
.venv/bin/cheapchop groups merge --source <slug> --target <slug>
.venv/bin/cheapchop groups list [--q ...] [--category ...] [--json]
.venv/bin/cheapchop groups show <slug> [--json]
.venv/bin/cheapchop maintenance prune [--observation-months 6] [--raw-days 30] [--dry-run] [--json]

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
docker compose -f docker-compose.prod.yml exec -T api cheapchop recipes seed
docker compose -f docker-compose.prod.yml exec -T api cheapchop mappings import
docker compose -f docker-compose.prod.yml exec -T api cheapchop groups rebuild
docker compose -f docker-compose.prod.yml exec -T api cheapchop ingest tick --source all
```

## Current architecture and invariants

- **Product-first (implemented):** `retailer_skus` are primary searchable products; every ingested product is stored/searchable without canonical setup. `product_groups` + `product_group_memberships` are a derived overlay with confidence/facets; grouping rebuild runs automatically after every live ingestion/replay and via `cheapchop groups rebuild`.
- **Confidence:** deterministic title/category/pack-size rules (`catalogue/grouping.py`) assign `0.80` to known product types with a category, `0.65` to uncertain matches, and `1.00` to existing confirmed canonical mappings (curated groups). Membership threshold `COMPARABLE_CONFIDENCE = 0.75`: offers at/above threshold participate in comparable price rankings; lower-confidence offers are returned only as `similar`, never as cheapest/equivalent. `canonical_items`/`sku_matches` and `/v1/items` remain for backward compatibility and curated mappings. LLM/GTIN-assisted grouping and price-history tiering remain future work.
- **Money:** integer cents; unit price normalised per canonical base unit (`kg`, `L`, `each`). Never floats for money.
- **Freshness:** automated offers fresh for source window (36h default from `last_checked_at`); Coles uses a 21-day window (`stale_after_minutes: 30240`) to cover its full-catalogue crawl, while mapped Coles SKUs refresh daily; IGA Shop Locali uses 4 days; manual offers fresh through `valid_until` otherwise `observed_at + 14 days`; unchanged re-import never extends freshness. Promotions without source end date expire Tuesday 23:59 Sydney. Stale/expired offers stay visible in group details but are excluded from comparisons/plans. `catalogue`-tier offers older than `catalogue_compare_minutes` (7 days; `is_comparable: false`) stay visible for reference/provenance but cannot win cheapest comparisons or shopping plans; only `tracked` (36h) and `manual` offers bypass that 7-day cap.
- **Read path/scalability:** `/v1/groups` now paginates/filters in SQL and loads offers for the page's groups in one query (no per-group N+1); auto groups with fewer than 2 active measurable memberships are hidden from the default list (curated groups stay listed; all products remain searchable via `/v1/products`, whose list query joins current price/group in one query). PWA requests 60 groups at a time, supports server-side search/category filters and "Load more groups". Trigram GIN indexes cover product name/brand/size/category/SKU and group name/search_terms; raw lookups and observation timestamps have composite/simple indexes.
- **Grouping maintenance:** single-page/product runs rebuild groups incrementally for touched SKUs only; a completed sweep or any run with ≥20 requests does a full reconciliation. Natural-language qualifier fillers and Coles category leaves are expanded to reduce singleton fragmentation.
- **Retention/storage:** new raw snapshots are gzip-compressed on disk (`LocalBlobStore` reads legacy uncompressed files transparently). `cheapchop maintenance prune` keeps price observations for 6 months (calendar months; current-price observations always retained; deleted supersede links cleared) and removes raw documents older than 30 days unless referenced by remaining observations, deleting only unreferenced blobs. VM cron runs this daily; log rotation file is `deploy/logrotate-cheapchop`; `scripts/backup.sh` writes rotated local Postgres dumps and optionally rsyncs to `CHEAPCHOP_BACKUP_RSYNC` (off-host destination still needs configuring).
- **Dynamic Coles scope/self-healing:** Coles daily `/browse` index (`browse_index`) refreshes `catalog_scopes` page counts so `browse_paths` need not be hand-maintained. Running sweeps older than `sweep_max_age_minutes: 28800` are marked failed and restarted; browse HTTP 404/410 pages count as empty success; unvisited pages in a running sweep are due immediately.
- **Provenance:** raw snapshots under `data/raw/` (local, gitignored; `/data/raw` volume in prod) + DB references; replay uses `supersedes_observation_id` and never extends freshness.
- **Mappings:** confirmed mappings become curated high-confidence group memberships. Pack-size change suspends mapping (`pack_size_changed`); the product remains searchable and may still join an auto group. `config/mappings.yml` is the portable record; re-export after CLI changes and commit it. Approximate-weight products are flagged in mapping notes (e.g. Kent pumpkin, yellow nectarines).
- **ALDI discovery:** `sources.yml` roots major aisles with `follow_links: true`; within one run the adapter follows same-aisle subcategory links and `?page=N` pagination discovered on category pages, bounded by `max_category_pages: 6` and `max_requests: 120` (no `/results` or search).
- **Retailer products are primary** and carry an explicit lifecycle: `retailer_skus.lifecycle_status` = `active` / `missing` / `withdrawn` (plus `missing_since`, `missing_sweeps`, `withdrawn_at`, `removal_reason`, `last_verified_at`). Product search/group comparisons use active SKUs; withdrawn SKUs stay retrievable by `public_id` with lifecycle metadata. Price freshness is separate from lifecycle.
- **Catalogue sweeps:** browse pages carry a `catalog_scope` (Coles: `coles:browse:all`). Only a completed sweep where every configured page parsed successfully is reconciled: SKUs seen update `catalog_sku_presence`; seen in the baseline sweep is required before absence counts. On each complete sweep, previously-seen-but-absent SKUs increment `missing_sweeps` and become `missing`; failed/partial/blocked pages never mark absence. First pass requires `withdraw_after_missing_sweeps: 2` then a direct product-page verification request (`kind=verify`): HTTP 404/410 marks `withdrawn` (deactivates group memberships/mappings), HTTP 200 reactivates/clears missing, blocked/unresolved stays missing. Mapped product pages returning 404/410 are also recorded as `not_found` outcomes and withdraw that SKU. Overlapping scopes count as a union.
- **Coles full-catalogue discovery:** robots-allowed `/browse` tree exposes 22 top-level categories (33,498 products, 48/page = 709 browse pages, measured 2026-12-26). `sources.yml` lists fallback `/browse/<category>` page counts; a daily `/browse` index (`browse_index_path: /browse`) updates `catalog_scopes` dynamically. Requests use kind `browse`, `catalog_scope: coles:browse:all`, same `searchResults` parser as listings. Adaptive scheduler priority is `/on-special` discovery → daily `/browse` index → due mapped product pages (24h) → verification of `missing` candidates → browse pages; browse pages refresh after 14 days (`browse_refresh_minutes: 20160`). Coles stays on steady `min_spacing_minutes: 60` (~1 request/hour with the 5-minute cron; no accelerated backfill). At that pace a full 709-page sweep takes roughly 50–60 days alongside mapped SKU refreshes; `sweep_max_age_minutes: 129600` (90 days) prevents premature aborts, and running-sweep unvisited pages take priority over 14-day page refreshes. Coles freshness window is 21 days (`stale_after_minutes: 30240`); catalogue snapshots older than 7 days are `is_comparable: false` and excluded from cheapest comparisons; mapped SKUs stay refreshed daily. Full-catalogue freshness is therefore partial; mapped SKUs and other retailers cover comparisons.
- **Scheduler:** `ingest tick` is persisted in `source_schedules`. ALDI/manual use interval mode (~720 min) with failure backoff. Coles uses adaptive mode: priority `/on-special` discovery → daily `/browse` index (`browse_index`) → mapped product refresh (24h) → missing verification → browse pages; at most one robots-allowed request per due tick, configurable spacing, challenge → `blocked` + persisted cooldown 4h→12h→24h→48h (jitter, cap). `cooldown_level` only steps down one tier after `cooldown_step_down_minutes` (24h) without another challenge; one quick success no longer resets escalation. Never retry in a burst. VM cron ticks every 5 minutes; ALDI's 12h schedule is unaffected.
- **Source/risk posture:** personal use; honest UA; polite throttling; **no challenge/CAPTCHA/login/paywall bypass**, no headless browser. Coles `/search/` and ALDI `/results` are robots-disallowed and search remains disabled. A challenge is a recorded failed source run, not something to defeat. Public/commercial use needs licensed/official data or consent.
- **PWA auth:** if `CHEAPCHOP_API_TOKEN` is set, `/v1/*` requires `Authorization: Bearer <token>` (`/health` and static shell are open). `serve` refuses non-loopback without a token. PWA stores the token in browser localStorage and clears the API cache when token changes. `web/config.js` has `apiBase` only; optional `CHEAPCHOP_CORS_ORIGINS` for split hosting.
- **Provenance/API:** `/v1/sources` returns source health + `latest_run` + `schedule` + `latest_sweep`; `/v1/groups` (q/category/limit/offset) lists derived groups with inline cheapest comparable offer; `/v1/groups/{slug}/prices` returns `offers`, `similar` and `cheapest`; `/v1/products` searches active retailer products and `/v1/products/{public_id}` returns one product (including withdrawn) with group info and lifecycle fields (`lifecycle_status`, `missing_sweeps`, `missing_since`, `last_seen_at`, `last_verified_at`, `withdrawn_at`, `removal_reason`); `/v1/specials` returns fresh comparable promotions with discount %, retailer/category facets, group links and images; `/v1/recipes` and `/v1/recipes/{slug}` return seeded/generated recipes with live retailer-specific ingredient offers; `/v1/items`, `/v1/items/{slug}/prices` and `/v1/compare` remain (compare falls back to group offers and excludes low-confidence similar offers). See the API table in `README.md`.
- **PWA:** catalogue lists product groups with remote product-image thumbnails (fallback emoji), inline cheapest prices and category/search filters; search also queries `/v1/products` for matching retailer products; group sheets show variant filter facets (flavor, variety, form, attributes) plus variant chips, comparable offers and a separate "Similar products" section; existing list/compare planner uses group slugs. Specials view (`#/specials`) filters fresh promotions by store/category with discount breakdown and load-more; Recipes view (`#/recipes`) shows one live-priced recipe per shop seeded from `config/seed/recipes.yml`. Static data caches use `cheapchop-shell-v3` / `cheapchop-api-v1`.
- **Specials/recipes/img:** offers and products already carry `image_url`; Coles parser resolves relative `imageUris` against `props.assetsUrl` (default `https://cdn.productimages.coles.com.au/productimages`). Specials derive from fresh comparable `promotion`/`regular_price_cents > price_cents` offers; Coles/IGA fallback end dates are Tuesday 23:59 Sydney (`default_promotion_end`) while ALDI Special Buys drop Wednesday/Saturday and adapter dates should be treated per-offer. Initial recipes are agent-generated seeds (`source: agent-seed`) and can later be replaced by LLM-generated rows.
- **Grouping engine/overrides:** deterministic family classifier (`catalogue/grouping.py`): group identity is product type + meaningful style/variety (e.g. Greek/Natural/Flavoured Yoghurt; separate Brie/Cheddar/Feta families; Potato/Corn Chips; Bread; Pasta Sauce), while flavor, claims, form, variety and style are stored as membership `attributes`/variant metadata (migration `a5b6c7d8e9f0`) and returned on offers as `variant`. Unknown product types are left searchable but ungrouped instead of creating unique singletons. Shared GTINs across active products create exact `gtin-<barcode>` groups at confidence `0.99` (GTIN membership joins all matching products incrementally). `groups audit` reports listed/singleton/comparable/similar/GTIN/ungrouped/excluded metrics. Corrections: `groups assign` creates a retained `manual` membership (confidence default 1.0); `groups unassign` sets `attributes.grouping_override=exclude` and removes auto/gtin/manual memberships (curated canonical stays); `groups merge` moves memberships between same-unit groups and deactivates source. Manual/exclusion overrides survive rebuilds.
- **Price history & freshness tiers:** `GET /v1/products/{public_id}/history?days=180` returns recorded observations with pack/unit price. Offers are tagged `freshness_tier`: `tracked` uses the normal short window (`settings.stale_after_minutes`, 36h) for SKUs with active confirmed mappings; `manual` uses manual validity; `catalogue` uses the source window (Coles 21d, IGA 4d) for bulk-browse-only products. Catalogue-tier offers older than `catalogue_compare_minutes` (7 days) are `is_comparable: false` (visible with provenance but excluded from cheapest/plans). `/v1/groups` returns category facets; search ordering favors prefix/name matches. PWA: 60-group server pagination/search/category filters, product detail route `#/product/<public_id>` with 6-month SVG sparkline, local watchlist (`cheapchop.watch.v1`) with target price alerts (toast + Notification when granted), and catalogue-snapshot badge on bulk offers (not-compared badge when >7d).
- **Retailer coverage:** ALDI, Coles, IGA Shop Online (Locali by Romeo's IGA, 388 George St Sydney 2000, `retailerStoreId=82212`, public `/api/storefront` storefront endpoints, pinned Pickup shopping mode), manual YAML. IGA Shop crawls its `Grocery` category (~9,971 items at 100/page = 100 pages), location `locali-george-st` seeded as IGA default; product URLs are public IGA Shop product pages while verification uses the storefront product API endpoint. Woolworths live scraping was not attempted (site disrupted following a reported hack/outage; `/shop/search` robots-disallowed).
- **Tests:** tests run offline (no live retailer calls). Add/adjust tests for behaviour changes; run full suite before pushing. Commit/push to `main` (repo is public).

## Agreed design direction — product-first catalogue with semantic grouping (implemented first pass)

Triggered by a yoghurt search: the live catalogue showed one unpriced canonical “Greek yoghurt” while ALDI sells many yoghurts. Full detail: `docs/specs/2026-12-26-product-first-semantic-catalogue-design.md`.

First pass implemented 2026-12-26:

- Retailer products are primary and searchable via `/v1/products` and PWA product search; no canonical pre-creation required.
- Derived groups (`product_groups`) + memberships (`product_group_memberships`) with category, search terms, attributes and confidence; pack variants compare by unit price.
- High-confidence comparable offers vs low-confidence “similar only” offers; curated canonical mappings preserved at confidence 1.0.
- ALDI category-page link discovery for same-aisle subcategories and pagination (bounded, polite).
- Still future: LLM/semantic grouping assist, GTIN-based cross-retailer linking, price-history tiering/retention, group correction UI, broader Coles discovery, Woolworths/IGA.

The old v1 design is in `docs/specs/2026-12-25-cheapchop-catalogue-design.md`; the adaptive scheduler design is in `docs/specs/2026-12-26-adaptive-ingestion-scheduler-design.md`.

## Working agreements

- Keep this file and `docs/` updated when a durable decision or operational fact changes.
- Preserve public-repo hygiene: never commit `.env`, tokens, OCI keys, raw snapshots (`data/raw/`), local scratch, or personal paths.
- Do not deploy or change production without checking with the user; use the `oracle-oci` MCP/SSH only for approved work and don't print secrets.
- Keep changes minimal and consistent with existing structure; add tests and verify before pushing.

# cheapchop

A product-first grocery price catalogue for Australia, with a responsive installable web app (PWA).

Retailer products are stored and searchable directly, with deterministic semantic grouping layered over them as a confidence-scored overlay. The backend ingests retailer offers and manual entries into PostgreSQL, normalises pack sizes, records provenance and freshness, and serves a read-only API for comparing comparable products and showing lower-confidence matches as “similar”. The PWA in `web/` consumes that same API, works on desktop and mobile, and can be installed and read offline.

> **Personal project, not affiliated with any retailer.** Data is compiled from public pages and manual entries. Check retailer terms and your local obligations before using it publicly or commercially. See [Data and terms](#data-and-terms) below.

## What is in this repository

- `AGENTS.md` — project memory: current state, invariants, deploy commands and agreed design direction.
- `cheapchop/` — Python package: adapters, ingestion pipeline, catalogue queries, FastAPI read API and Typer CLI.
- `web/` — responsive no-build PWA: catalogue, item price sheets, saved shopping list with plan estimates, source health, offline caching, manifest, service worker and icons.
- `migrations/` — Alembic schema migrations (PostgreSQL 16).
- `config/` — adapter config, curated group seed (`config/seed/curated_groups.yml`), recipe seed and manual price template.
- `tests/` — unit, adapter fixture, pipeline, replay, API, PWA asset and migration tests (all run offline).
- `scripts/` — launchd scheduler template and Phase 0 probe.
- `prototype/` — the original no-build design-concept prototype (`prototype/index.html`).
- `docs/specs/2026-12-25-cheapchop-catalogue-design.md` — v1 approved design (currently deployed canonical-first system).
- `docs/specs/2026-12-26-product-first-semantic-catalogue-design.md` — product-first catalogue + semantic grouping direction; first pass implemented 2026-12-26.
- `docs/specs/2026-12-28-coles-anti-bot-session-design.md` — Coles browser-minted session (`curl_cffi` + one-shot SeleniumBase bootstrap) design.
- `docs/specs/2027-01-01-woolworths-storefront-design.md` — Woolworths Storefront GraphQL catalogue integration design.
- `docs/plans/2026-12-26-cheapchop-catalogue-v1.md` — implementation plan.
- `docs/plans/2027-01-01-woolworths-storefront.md` — Woolworths integration implementation plan.
- `docs/plans/2026-12-26-adaptive-ingestion-scheduler.md` — adaptive scheduler implementation plan.
- `docs/roadmap.md` — prioritised roadmap: stabilise operations, then catalogue trust and coverage, then shopper value.
- `docs/hosting-options.md` — 2026 desk research on free/low-cost hosting for API, Postgres, scheduler and PWA.
- `docs/phase0-report.md` — live access probes (including time-separated pass 2) and coverage notes.

## Architecture

```
config/sources.yml ─▸ worker service (`cheapchop.worker`) / scheduled CLI
                         │
                         ├─ adapters: Coles, ALDI, IGA Shop, Woolworths, Manual YAML
                         ├─ raw snapshots → data/raw/ (content-addressed, local)
                         ├─ parse → validate → dedupe (product page wins)
                         └─ PostgreSQL: products, matches, prices, provenance, health
                                             │
                                             ▼
                         read-only FastAPI (`/v1/...`) + PWA at `/` + CLI
```

- **Stack:** Python 3.12, FastAPI, SQLAlchemy 2, Alembic, psycopg 3, Pydantic v2, httpx, curl-cffi, SeleniumBase (Coles browser session bootstrap), selectolax, Typer, pytest, PostgreSQL 16. Frontend is plain HTML/CSS/JS with no build step or external runtime dependencies.
- **One codebase:** API process, static PWA and CLI. No queue, search cluster, object store or frontend bundler in v1.
- **Source isolation:** one adapter per retailer behind `SourceAdapter`. A blocked or broken source fails its own run and is reported in source health.
- **Catalogue levels:** retailer products (`retailer_skus`) are primary and searchable without canonical setup. Derived groups (`product_groups` + `product_group_memberships`) overlay them with confidence; only memberships at/above `0.75` are comparable. Curated groups and their `curated` memberships are seeded from `config/seed/curated_groups.yml` via `cheapchop seed load` and kept at confidence `1.0`; manual operator corrections likewise survive rebuilds.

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
```

`seed load` upserts retailers, default locations and the 12 curated groups (15 memberships) from `config/seed/curated_groups.yml`, bootstrapping missing SKUs from embedded metadata. It is idempotent and creates no price observations.

Optional manual entries live in `config/manual_prices.yml` (see the commented example). Then run what you want:

```bash
# Safe check first (fetch + parse + validate, no database writes)
.venv/bin/cheapchop ingest run --source aldi --dry-run

# Real ingestion (explicit full runs; ALDI, manual and Coles GraphQL)
.venv/bin/cheapchop ingest run --source manual
.venv/bin/cheapchop ingest run --source aldi
.venv/bin/cheapchop ingest catalogue   # full Coles catalogue via GraphQL
.venv/bin/cheapchop ingest prices --min-age-minutes 15 --limit 350
.venv/bin/cheapchop ingest woolworths  # full NSW-range Woolworths catalogue via Storefront GraphQL

# Scheduler tick (safe to run often; only due sources make requests)
.venv/bin/cheapchop ingest tick --source all
```

> **Coles uses GraphQL full-catalogue discovery and a browser-minted session.** The scheduled path runs the public site GraphQL gateway rather than crawling Imperva-protected HTML: `cheapchop ingest catalogue` walks `productCategories` and `searchProducts` (500 products per query, splitting categories over 4,000 results into their children) to discover and ingest the full Coles catalogue; `cheapchop ingest prices` refreshes known active Coles SKUs in batches of up to 350 IDs via `productsInfo`. The checked-in config sets `schedule.mode: manual` so the 5-minute `ingest tick` never crawls the old 709-page `/browse` tree; The production `worker` Compose service runs `ingest catalogue` daily (15:13 UTC) and `ingest prices --min-age-minutes 15 --limit 350` every 15 minutes (minutes 7/22/37/52, one request per run to keep the session warm) in one long-lived low-priority process, so Python imports happen once and jobs are serialized without shell locks. Normal requests use a `curl_cffi` Chrome-impersonated session with cookies persisted to `data/state/coles_cookies.json` (`/data/state` in production; file mode `0600`, directory `0700`, only `coles.com.au` cookies, never logged or committed); the public subscription key/store id from a stored Coles page is cached at `data/state/coles_runtime.json` (`0600`). If Imperva serves its JS challenge page, a minimal SeleniumBase UC browser bootstrap runs **at most once per run** in an isolated child process group with a hard timeout (CDP-only handshake/navigation, homepage cookie harvest, no rendered HTML), retries once, and then fails safe as `blocked` with source health/error reporting. The old rendered-HTML browser-fetch path has been removed. The earlier 30-minute adaptive HTML cadence trial was superseded by this GraphQL schedule and retired; `config/sources.yml` sets Coles `schedule.mode: manual` and omits `min_spacing_minutes`, so the legacy scheduler's effective default spacing is 60 minutes. During the 2026-12-29 19:07 AEDT attempt, an Imperva challenge returned an 888-byte HTML page after a 533s browser-bootstrap timeout, producing a failed Coles price run and a 30-minute failure cooldown until 19:46 AEDT. Session `blocked_hint` outcomes now take precedence over body parse errors, so future challenge responses are recorded as `blocked` with the challenge note and use the blocked cooldown policy rather than appearing as a `JSONDecodeError`. Boundaries are unchanged: public site/robots-allowed paths only, no login/paywall bypass, no CAPTCHA/human-verification solving, no `/search/` requests, personal use. `ingest run --source coles` remains a manual HTML-plan path for ad hoc checks. See `docs/specs/2026-12-29-coles-graphql-catalogue-design.md`, `docs/specs/2026-12-28-coles-anti-bot-session-design.md` and `docs/specs/2026-12-26-adaptive-ingestion-scheduler-design.md`.

> **Woolworths uses its public Shopify Storefront GraphQL API.** `browse.woolworths.com.au` is a Shopify storefront with an embedded public Storefront access token. `cheapchop ingest woolworths` walks 250-product GET cursor pages (`products(first: 250, query: "tag:ww-range-nsw")`, ~55 pages for ~13.5k NSW-range products) through the normal ingestion pipeline, then reconciles absent SKUs on clean, complete runs (missing, then withdrawn after a second clean run; a zero/tiny-result guard skips reconciliation unless `--force-reconcile` is passed after an intentional state change; `--dry-run` fetches and parses all pages without writing DB/blob/schedule/token state). Pack sizes prefer `unitPriceMeasurement` (handles multipacks), falling back to the title; only `compareAtPrice > price` becomes a promotion (`Was $X.XX`); GTIN comes from variant `barcode`, category path from the longest `browse:` tag and the product image from `featuredImage`. HTML pages/`products.json` are aggressively rate-limited (429), so the GraphQL endpoint is the only crawl path; the public token can be refreshed from the homepage into `data/state/woolworths_runtime.json` (`0600`) on auth failure. The worker runs `ingest woolworths` every 6 hours (UTC 00:41/06:41/12:41/18:41) with a 14-hour freshness window; `schedule.mode: manual` keeps `ingest tick` from double-running it. No browser/session/cookies are needed. See `docs/specs/2027-01-01-woolworths-storefront-design.md`.

Inspect what was ingested, curate groups and prune old data:

```bash
.venv/bin/cheapchop products search mango --retailer coles
.venv/bin/cheapchop groups rebuild
.venv/bin/cheapchop groups list --q yogurt
.venv/bin/cheapchop groups show greek-yoghurt
.venv/bin/cheapchop groups audit
.venv/bin/cheapchop groups review
.venv/bin/cheapchop maintenance prune --observation-months 6 --raw-days 30 --dry-run
.venv/bin/cheapchop sources status
.venv/bin/cheapchop runs list
```

`groups rebuild` runs automatically inside every successful ingestion/replay — incrementally for single-page/product runs and fully when a catalogue sweep completes. It derives groups for all active products from title/category/pack size and preserves seeded curated groups/memberships at confidence `1.0`. Low-confidence groups stay searchable but are shown only as similar products, never as equivalent cheapest offers.

`maintenance prune` enforces retention: price observations older than six months are removed unless referenced by `current_prices`; unreferenced raw snapshots older than 30 days are removed with their blobs. New raw snapshots are gzip-compressed on disk (legacy uncompressed snapshots remain readable).

### Curated groups and corrections

Curated groups are portable data in `config/seed/curated_groups.yml` (groups, memberships with base quantity/unit and embedded SKU bootstrap metadata). Load them with `.venv/bin/cheapchop seed load`; the loader is idempotent and never overwrites ingested SKU metadata or creates prices.

Operator corrections are retained across rebuilds:

```bash
.venv/bin/cheapchop groups assign --sku coles_409499 --group mangoes --notes "confirmed"
.venv/bin/cheapchop groups unassign --sku coles_409499
.venv/bin/cheapchop groups merge --source milk-each --target milk
.venv/bin/cheapchop groups review --json   # low-confidence, multi-group and ungrouped candidates
```

`groups assign` creates a retained `manual` membership; `groups unassign` excludes a SKU from automatic grouping; `groups merge` moves memberships between same-unit groups. `groups review` lists correction candidates and the derived hierarchy is exposed at `GET /v1/groups/hierarchy`. GTINs are normalised to digits (8–14 digits) and shared GTINs create exact `gtin-<barcode>` groups at confidence 0.99; these single-product groups are omitted from the default catalogue serving snapshot so they do not swamp family groups (live group scope queries can still resolve them by barcode or `gtin`, and `/v1/products?q=<barcode>` returns the exact products and their group).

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

The PWA is served at `/` by the same FastAPI process. It has no token-entry UI; clients that need to call `/v1/*` directly send `Authorization: Bearer <token>` when `CHEAPCHOP_API_TOKEN` is set. In the production Cloudflare Tunnel deployment, Caddy injects the internal token upstream so visitors do not need to enter one.

## API (v1, read-only)

| Endpoint | Purpose |
| --- | --- |
| `GET /health` | Liveness |
| `GET /v1/sources` | Health per `(source_id, retailer_id)` row; manual rows are separate; includes `latest_run` tier counts (`catalogue_offer_count`, `tracked_offer_count`, `manual_offer_count`), current `inventory` coverage (total/fresh and by tier), top-level overall `inventory`, and `latest_sweep` progress (ALDI, Coles, IGA Shop `igashop`/`iga`) |
| `GET /v1/groups` | Derived product groups (`category`, `q`, `limit`, `offset`), served from the materialized snapshot; auto groups without a comparable current offer are hidden while curated groups stay listed; returns top-level `summary` (`listed_groups`, `comparable_groups`, `comparable_offers`); `collapse_units=true` collapses unit-suffix siblings into one family card with `unit_variants` |
| `GET /v1/groups/hierarchy` | Derived category → family hierarchy built from the serving snapshot (labels, counts, unit variants) |
| `GET /v1/groups/{slug}/prices` | Comparable offers (`confidence >= 0.75`), separate `similar` offers below threshold, `cheapest`, `group.unit_variants`, top-level `stats_30d` (group daily-lowest unit-price low/high/average/typical) and per-offer `stats_30d` (daily-low pack-price stats) |
| `GET /v1/specials` | Fresh comparable promotions with a real discount, label or multibuy signal (`retailer`, `category`, `q`, `sort` = `discount`/`unit`/`ending`, `limit`, `offset`), with discount cents/percent, group link, image and **scoped** retailer/category facets; same-price/discount variant buckets collapse into one card with `variant_count` |
| `GET /v1/recipes` | Active recipes with live retailer-specific ingredient offers, featured seasonal/special items and both estimated pack total (`estimated_total_cents`) and recipe-portion total (`estimated_portion_total_cents`) |
| `GET /v1/recipes/{slug}` | One recipe with enriched ingredients and method |
| `GET /v1/products` | Search active retailer products by name/brand/size/SKU or exact normalised GTIN/barcode with relevance ordering (`q`, `retailer`, `limit`, `offset`), joined current price and group info |
| `GET /v1/products/{public_id}/history` | Recorded price observations (`days`, default 180) with pack and normalised unit prices plus `stats_30d` (daily-low pack price low/high/average/typical) |
| `GET /v1/products/{public_id}` | One ingested retailer product (e.g. `coles_409499`), including withdrawn products with category path, group info, lifecycle fields and `stats_30d` |
| `GET /v1/runs` | Recent ingestion runs (`limit` 1–200, default 20) with source, status, timestamps, request/raw/offer/error counts and offer tier counts |

```bash
curl 'http://127.0.0.1:8000/v1/groups?q=yogurt'
curl 'http://127.0.0.1:8000/v1/groups/greek-yoghurt/prices'
curl 'http://127.0.0.1:8000/v1/products?q=yogurt'
curl 'http://127.0.0.1:8000/v1/runs?limit=5'
curl 'http://127.0.0.1:8000/v1/groups/hierarchy'
```

- Money is integer cents; `unit_price_cents` is normalised per canonical base unit (`kg`, `L`, `each`). `stats_30d` uses one price per local day (the daily lowest observation) so frequent refreshes do not bias averages; unavailable observations are excluded.
- Offers carry `freshness_tier`: `tracked` (normal short window, confirmed mapped SKUs), `manual`, or `catalogue` (source window, bulk-browse snapshot). Catalogue offers older than 7 days have `is_comparable: false` and cannot win cheapest/plans. The PWA labels catalogue snapshots explicitly.
- If `CHEAPCHOP_API_TOKEN` is set, every `/v1/*` request requires `Authorization: Bearer <token>`; `/health` stays open. `cheapchop serve` refuses to bind beyond localhost without a token. The PWA has no token-entry UI; behind the production Caddy/Cloudflare Tunnel setup Caddy supplies the internal token upstream, so public visitors need no token and there is no Authelia layer.
- `compare` ranks by unit price, then pack price, then fixed retailer order; multibuy offers are returned but ignored.
- Every offer carries `freshness` (`fresh` / `stale` / `expired` / `unavailable`) and `is_stale`, plus `observed_at`, `last_checked_at`, `raw_document_id`, `run_id`, `source_type` and product URL.
- Low-confidence group memberships (`confidence < 0.75`) are returned in `similar` and never in `offers`/`cheapest`.
- **Read cache and materialized group serving:** `/v1/groups` is served entirely from a worker-built, versioned group serving snapshot (`/data/cache/groups-serving.v1.json`, rebuilt every 10 minutes and hot-swapped by a lightweight API file watcher) containing precomputed group cards, cheapest offers, counts and per-group member search texts; the group query/scope caches and persisted default-groups response were removed. Other `/v1/*` responses use the in-process pre-serialized JSON cache for `CHEAPCHOP_READ_CACHE_TTL_SECONDS` (default 300 s; production compose sets 600 s, max `CHEAPCHOP_READ_CACHE_MAX_ENTRIES` entries, default 256), with the collapsed specials base cached as an SWR object. Expired entries are returned immediately while a single background thread refreshes them. The default sources, recipes and specials payloads are persisted as versioned JSON under `CHEAPCHOP_READ_CACHE_DIR` (`/data/cache` in production) and reloaded on startup; with `CHEAPCHOP_READ_CACHE_WARMER=true` (set in `docker-compose.prod.yml`; off by default locally/tests), a background thread refreshes stale payloads after startup without blocking readiness. Cold freshness filtering for specials, group summaries and inventory aggregates runs in SQL; Postgres connections set `random_page_cost=1.1` so trigram indexes are chosen for broad searches.
- **Startup:** API modules for SQLAlchemy/models/catalogue queries are imported lazily on first cache miss/background warm; persisted cached responses and `/health` are available before those imports complete.
- Deferred endpoints/features: equivalents history, favourites, server-side price target delivery; the legacy `/v1/items*` and `/v1/compare` endpoints were retired in favour of group endpoints. The PWA list planner now reads `/v1/groups/{slug}/prices` directly.

### Freshness rules

- **Automated offers:** fresh while `last_checked_at` is within the source window (default 30 h; Coles 36 h with daily GraphQL catalogue refresh and 15-minute GraphQL price batches cycling the full catalogue in ~18 h, giving margin over the ~17–24 h normal age and tolerating one 12 h cooldown; ALDI 6 h with 4 h refresh; IGA Shop 15 h with 12 h browse refresh; Woolworths 14 h with a 6 h full NSW catalogue refresh). A failed run is shown in `/v1/sources`; offers age out after the window. Catalogue-tier offers older than 7 days remain visible but have `is_comparable: false` and are excluded from cheapest comparisons/plans.
- **Manual offers:** fresh through `valid_until` if set, otherwise `observed_at + 14 days`. Re-importing unchanged YAML does not extend freshness; update `observed_at` to re-verify.
- Campaign promotions without a source end date expire at the next Tuesday 23:59 Australia/Sydney (catalogue-week default).
- **SKU lifecycle and removal:** `retailer_skus.lifecycle_status` is `active`, `missing` or `withdrawn`. For the scheduled Coles GraphQL path, a clean succeeded `ingest catalogue` run reconciles presence: active Coles SKUs whose `last_seen_at` predates that run are marked `missing`, and after two consecutive complete runs they are marked `withdrawn` (excluded from search/groups, history retained; `removal_reason=catalogue_absent`). The same happens for Woolworths on a clean, complete `ingest woolworths` run, with an additional guard that skips reconciliation when the run returns zero offers or fewer than half the active Woolworths SKUs (so state/tag or schema changes cannot mass-withdraw); the configured state defines the active inventory, so changing state retires old-range SKUs after a forced clean run (`ingest woolworths --force-reconcile`, marking old-range SKUs missing) followed by the next normal clean run (withdrawing them). Partial/blocked/failed/dry-run/truncated catalogue runs never mark absence; `--no-reconcile` disables the check. The legacy `/browse` sweep lifecycle (`catalog_scope: coles:browse:all`, `catalog_sku_presence`, direct `verify` product-page requests with HTTP 404/410 withdrawal) remains for ad-hoc HTML runs and IGA/ALDI sweeps. Mapped product direct 404/410 also withdraws.

## Web app (PWA)

`web/` is served at `/` by `cheapchop serve` and the Docker image:

- **Catalogue** — server-paginated, searchable product groups (60 per page with Load more) with category filters; hero totals come from the `/v1/groups` `summary`; cards collapse unit-suffix siblings into one family card (e.g. Bread / Bread (each)), show formatted pack sizes and a “Watching ≤ $X” marker when watched; group sheets include a pack-unit selector backed by `unit_variants` plus a sticky in-sheet toolbar (search, sort, store/variant chips), a restrained top-picks block (best overall + cheapest by store, hidden when filtered or for small groups), compact ranked offer rows rendered in chunks (12 then “Show 25 more”), and collapsed similar products (auto-opened when filters match only similar); offer rows show lazy-loaded 42px product thumbnails with emoji fallback. Search shows the top 4 matching retailer products above group cards with “Show all”, and opening a group from a special/recipe/list/product result presets the store and highlights that exact offer. Cards show comparable/similar counts, cheapest fresh comparable offer and remote product-image thumbnails (emoji fallback) directly from `/v1/groups`. Search also queries `/v1/products` live for matching retailer products with relevance-ranked results.
- **Specials** — `#/specials` shows fresh comparable promotions by store/category with discount breakdown, images, expiry per offer and load-more, sourced from `/v1/specials`; supports search (`q`), sort (biggest discount / lowest unit price / ending soon), scoped filter counts, and “View at store” links; collapsed variant groups show an “N options at this price” chip.
- **Recipes** — `#/recipes` shows one seasonal/specials-led recipe per shop (Coles, IGA, ALDI), with real group links and live retailer-specific ingredient prices from `/v1/recipes`; cards show both a **Recipe portion ≈ $X** estimate and the full **Pack cost ≈ $Y** basis, plus an “Add ingredients to my list” action (missing count / all-in-list state). Seeded with `cheapchop recipes seed` and structured for later LLM regeneration.
- **Family grouping** — automatic groups are product families (type + meaningful style/variety), not one group per flavor/qualifier: e.g. Greek / Natural / Flavoured Yoghurt, separate cheese varieties, Potato / Corn Chips, Bread, Pasta Sauce. Head-noun guards avoid compound false merges (e.g. Butter Chicken is not Butter, egg pasta is not Eggs, ice cream/protein shakes are not Brownies/Snack Bars); non-food/other unit variants are not split out, and auto groups without comparable offers are hidden from the default catalogue (similar-only groups appear only in explicit search results). Flavor, claims, form and variety are stored as variants and shown as filters/labels in group sheets; unknown product types stay searchable but ungrouped. The catalogue collapses unit-suffix siblings (e.g. Bread / Bread (each)) into one family card with `unit_variants` and an in-sheet pack-unit selector; the underlying slugs remain distinct so recipes and links keep working. Collapsed listing/search visibility aggregates member and comparable-offer counts across variants (while still excluding unmeasured auto siblings), so split produce families like Shallots (kg) + Shallots (each) remain findable.
- **Category sheet / groups** — product groups carry 6-month price history, and corrections can be retained via `groups assign`, `groups unassign` and `groups merge`; `groups audit` reports grouping quality metrics. Shared GTINs create exact cross-retailer groups at confidence 0.99.
- **Group sheets** — comparable offers with pack price, normalised unit price, freshness, promotion/multibuy notes, store context, variant labels/filter facets (flavor, variety, form, attributes), last-checked time and a link to the retailer page. Lower-confidence matches appear in a separate **Similar products** section and are never ranked as equivalent. Stale/expired offers remain visible for reference.
- **Product detail/history** — search results open `#/product/<public_id>` with lifecycle status, current price/tier, group info, 6-month SVG price-history chart, 30-day low/typical stats with “Lowest in 30 days” badges, and a local watch-price target (toast/browser notification when the target is met).
- **My list / watchlist** — saved in `localStorage` (`cheapchop.list.v2` with `{slug, quantity}` entries, migrated from v1) on that device. Per-item quantities feed quantity-aware, multibuy-bundle pricing (only when the requested quantity reaches the bundle threshold, with the condition shown explicitly); plans switch between best two-stop, cheapest split and best one-stop. Supports per-item removal, list copying and a Price watches panel; list lookups use `/v1/groups/{slug}/prices`. Watches also appear in Data with nav count badges and catalogue-card “Watching ≤ $X” markers; targets use an accessible dialog and alert on the device (toast plus browser Notification if granted) when a fresh comparable price meets the target; scheduled server-side email/Telegram digest delivery remains to be connected to a channel.
- **Data** — catalogue coverage headline (fresh/current prices split by tracked, catalogue and manual tiers), per-source current inventory and crawl progress, source health and latest-run details from `/v1/sources`, recent ingestion runs from `/v1/runs` (compact 8-row table with expand and stacked mobile rows), a full-width health summary strip, source cards with collapsed schedule/run details, freshness rules and install controls.
- **PWA** — installable manifest and icons, standalone display, service worker app-shell precache (`cheapchop-shell-v13`), network-first API reads with offline fallback, a clear "saved data" banner and a new-version reload prompt. Offline copies live in browser Cache Storage; list quantity edits persist in localStorage while offline. Catalogue supports server-side sorting (`/v1/groups?sort=browse|name|unit|offers|recent`), a `/` search shortcut, compact heroes/headings, and a light/dark theme toggle (system preference by default, stored as `cheapchop.theme.v1`). Specials have a sticky filter bar, relative urgency badges and scrollable filter chips on narrow screens. Recipes collapse ingredients/method behind a summary. Lists can be printed (checkbox layout) or shared via a URL-encoded `#/list?items=slug:qty,...` link. A shared “How to read a price” dialog explains pack/unit prices, freshness, 30-day stats and provenance. Group/product share buttons use Web Share or clipboard; catalogue and specials filter/search/sort state is URL-encoded in the hash (e.g. `#/specials?q=mango&sort=unit`).

**Runtime config:** `web/config.js` contains only `apiBase` (empty = same origin) and no secrets. For separate static hosting (for example Cloudflare Pages), set `apiBase` to the API origin, set `CHEAPCHOP_CORS_ORIGINS` on the API to the exact PWA origin(s), and redeploy. Never put an API token in `config.js` or any static file.

**Files:** `web/index.html`, `web/styles.css`, `web/app.js`, `web/config.js`, `web/manifest.webmanifest`, `web/sw.js`, `web/favicon.svg`, `web/icons/`. Static responses use `Cache-Control: no-cache` for ETag revalidation. The app is hash-routed (`#/`, `#/item/<slug>`, `#/specials`, `#/recipes`, `#/list`, `#/data`), so no server rewrite/fallback is needed.

## Adapters

- **Coles** (`cheapchop/adapters/coles.py`): parses embedded `__NEXT_DATA__` from `/on-special`, `/browse/<category>` pages (including `?page=N`), `/product/...` pages, and the public site GraphQL `productsInfo`/`searchProducts` responses (`kind="prices"` and `kind="catalogue"`). Maps relative `imageUris` against the CDN base and synthesises canonical `/product/<brand-name-size>-<id>` links for GraphQL-discovered products. Requests go through a `curl_cffi` Chrome-impersonated session with a persisted `coles.com.au` cookie jar (`data/state/coles_cookies.json`; `/data/state` in production, `0600`) and cached public GraphQL runtime config (`data/state/coles_runtime.json`, `0600`). An Imperva JS challenge page triggers the headless SeleniumBase UC browser bootstrap at most once per run via direct CDP mode (bounded handshake/navigation, CDP-only cookie harvest, one retry), after which remaining requests in the run stop; challenge/bot-check pages raise `SourceBlockedError` and are recorded `blocked`. Store context defaults to `network_default` unless configured. **Scheduled mode is manual**: `ingest catalogue` (daily) and `ingest prices` (every 15 minutes, 350 IDs/run) are the production paths, while the legacy HTML parser/session remain available for ad-hoc checks. Seven-day freshness window matches the seven-day catalogue comparison cap. The Docker image installs Chromium, matching chromedriver, Xvfb, xauth/x11-utils, tk and fonts for the bootstrap. No login/paywall bypass, no CAPTCHA solving, and no `/search/`.
- **ALDI** (`cheapchop/adapters/aldi.py`): parses category product tiles (category sitemap URLs) and direct product pages; optional `/results?query=...` search stays disabled. When `follow_links: true` (default in `config/sources.yml`), a run follows same-aisle subcategory links and `?page=N` pagination found on category pages, bounded by `max_category_pages` (6) and `max_requests` (120). Pack sizes handled for `g`, `kg`, `mL`, `L`, `each`, and per-kg items.
- **Coles full-catalogue discovery and bulk price refresh:** `cheapchop ingest catalogue [--page-size N] [--split-threshold N] [--dry-run] [--reconcile/--no-reconcile]` plans and ingests the full Coles catalogue through the public `/api/graphql` gateway: `productCategories` returns the category tree, batched `searchProducts` probes (5 aliases/request, complexity limit 100) detect categories over the ~5,000-result cap, oversized categories split into children, and pages of up to 500 full product records are ingested through the normal parser/persistence/grouping pipeline. `cheapchop ingest prices [--min-age-minutes N] [--limit N]` refreshes known active Coles SKUs via aliased `productsInfo` batches of up to 350 IDs/request (10 aliases x 35 IDs; complexity limit 100). Both reuse the existing parser/persistence and public runtime config plus persisted cookies. The `worker` service runs `ingest catalogue` daily (15:13 UTC) and `ingest prices --min-age-minutes 15 --limit 350` every 15 minutes (minutes 7/22/37/52; one 350-ID request per run, ~18 h full cycle) in-process; jobs are serialized by the single worker (run under `nice -n 19`). Detailed design: `docs/specs/2026-12-29-coles-graphql-catalogue-design.md`.
- **IGA Shop** (`cheapchop/adapters/igashop.py`): store-specific source pinned to Locali by Romeo's IGA, 388 George St Sydney 2000 (`retailerStoreId=82212`, Pickup mode). Uses IGA Shop's public `/api/storefront` endpoints under a 5-minute-tick adaptive sweep (100-item pages, ~100 pages, up to 5 pages per tick, ~1.7-hour full sweep, 12-hour page refresh, 15-hour freshness window); parsed pack/unit prices, promos, availability and store-specific prices, with `locali-george-st` seeded as the IGA default location. Product URLs are public IGA Shop pages; missing-SKU verification uses the product API endpoint.
- **Woolworths** (`cheapchop/adapters/woolworths.py`): NSW-range catalogue from the public Shopify Storefront GraphQL API (`browse.woolworths.com.au`, pinned `api_version: "2026-01"`). A single GET request per 250 products carries the cursor (`after:`) in the query string; the runner's follow-up mechanism pages through the catalogue and persists each page through the normal pipeline, no browser/session. Maps variant SKU/barcode, price and compare-at (`compareAtPrice > price` only), unit price/measurement, title/measurement pack size, image, URL, product type, browse-tag category path, range state tags and `network_default` store context. `cheapchop ingest woolworths [--dry-run] [--reconcile/--no-reconcile] [--force-reconcile]` skips while `source_schedules.cooldown_until` is active, refreshes the embedded public token from the homepage once on an auth failure (saving `data/state/woolworths_runtime.json`, `0600`, state dir `0700`; dry-run does not persist it), records schedule state (including refresh OSErrors and retry exceptions), reconciles absence on clean complete runs (guarded by active-SKU ratio; `--force-reconcile` overrides the ratio guard for an intentional state change), and exits non-zero on failure. Dry-run passes `dry_run=True` to the runner (no DB/blob/schedule writes). The runtime token cache is applied whenever the service registers the adapter, so `ingest run --source woolworths` also picks up rotated tokens. GraphQL `errors` payloads (list, dict or string shapes) are rejected before page parsing and never mark the crawl complete. Configuration lives in `config/sources.yml` (`state: NSW` default, `page_size: 250`, `max_pages: 200`, `stale_after_minutes: 840`, `schedule.mode: manual`).
- **Manual** (`cheapchop/adapters/manual.py`): one YAML run can span retailers; updates only `(manual, retailer_id)` health rows and never overwrites automated health. Entries without `location` use the retailer's default location.

Configuration lives in `config/sources.yml`. Search endpoints are disabled by default; enabling them is an explicit accepted-risk choice under the personal-use posture.

### Data and terms

This is a personal, non-commercial project. It is not affiliated with or endorsed by Coles, ALDI, Woolworths, IGA or any other retailer.

- Coles `robots.txt` disallows `/search/`; ALDI disallows `/results`. Retailer terms restrict copying/automated access. This repository treats terms/robots as accepted risk for personal use and records that decision in the design — that is not legal advice and grants no rights to redistribute data.
- **Coles browser session (2026-12-28):** for personal use on robots-allowed Coles paths only, cheapchop clears Coles' Imperva JS check with a self-hosted SeleniumBase UC browser on the Oracle VM and reuses the resulting `coles.com.au` cookies with `curl_cffi`. There is no login/paywall circumvention, no CAPTCHA/human-verification solving or solver service, no proxy/egress change and no `/search/` request. If a challenge cannot be cleared, the page/run is recorded `blocked` and falls back to configured pages/manual entries with the normal cooldown.
- **Woolworths (2027-01-01):** reads the public Shopify Storefront GraphQL catalogue on `browse.woolworths.com.au` (GET queries with the page's embedded public Storefront token, NSW range tag filter). No login, cart/checkout, browser or proxy is used; HTML pages are not crawled because they rate-limit aggressively. The public token is refreshed from the homepage only on auth failure and stored under `data/state/` (`0600`).
- For public or commercial use, use official APIs, licensed data or written consent. The ACCC's 2025 supermarkets inquiry recommended dynamic price APIs from Coles and Woolworths; no public API was available to this project as of 2026-12-31; the Storefront GraphQL endpoint above is the site's public storefront API, not a dedicated grocery price API.
- Prices are catalogue/listing prices with timestamps, not binding offers or guaranteed local stock.

**Public repository hygiene:** `.env`, raw snapshots (`data/raw/`), persisted Coles cookie state (`data/state/`), virtualenvs and local caches are gitignored. No credentials, cookies or personal addresses belong in this repo.

## Scheduling

macOS: edit `scripts/com.cheapchop.ingest.plist` (replace `/Users/YOU/cheapchops` and log paths), copy to `~/Library/LaunchAgents/`, then:

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.cheapchop.ingest.plist
```

It runs `cheapchop ingest tick --source all` every 15 minutes via `StartInterval`; the tick reads persisted due times and makes no retailer request when nothing is due. On Linux run the same command from cron or a systemd timer every 15–30 minutes. `cheapchop ingest run --source all` remains an explicit full run for ad hoc testing and is not the scheduled command.

**How the scheduler behaves**

- **Interval sources** (ALDI every 240 minutes; manual defaults to 720): run the adapter's full request plan when due, then back off (15m → 30m → 60m → 120m → 360m + jitter) on failure.
- **Manual Coles / GraphQL worker:** Coles `schedule.mode: manual` so the 5-minute `ingest tick --source all` skips it and never crawls HTML; the production `worker` service runs `cheapchop ingest catalogue` daily (15:13 UTC) and `cheapchop ingest prices --min-age-minutes 15 --limit 350` every 15 minutes (minutes 7/22/37/52; one 350-ID request per run keeps the session warm and cycles the full priced catalogue in ~18 h), plus `cheapchop ingest woolworths` every 6 hours (UTC hours 0/6/12/18 at minute 41), inside one long-lived `nice -n 19` process. The old per-job VM cron entries and shell lock are gone; only maintenance/backup stay on cron. `ingest catalogue` discovers the complete priced catalogue in ~138 GraphQL page requests (500/page, split categories over 4,000 results; live store 7674 returned 24,686 priced offers from 49,994 raw items, with unavailable `pricing: null` items skipped) and reconciles absences on clean runs; 15-minute `productsInfo` batches (350 IDs/request) refresh every active Coles SKU within ~18 h, inside the 36 h freshness window. Runtime config (public subscription key/store id) is cached in `data/state/coles_runtime.json` (`0600`) from the latest stored page snapshot so catalogue and price refreshes survive raw-snapshot retention. If a GraphQL request is challenged, the existing at-most-once SeleniumBase cookie bootstrap runs and retries once (live-verified: a challenged 350-ID batch cleared in ~4m25s and succeeded; a warm 350-ID batch took 19s), then failures write cooldown/backoff into `source_schedules` (4h→12h→24h→48h) so subsequent scheduled runs skip while cooling down. No `/search/`, login, CAPTCHA solving or proxies. Woolworths is likewise `schedule.mode: manual`: its worker job runs the Storefront GraphQL catalogue command above every 6 hours, honours `source_schedules.cooldown_until`, refreshes the public token from the homepage on auth failure, and records outcome/backoff in `source_schedules`; no browser/session is involved.
- **Legacy adaptive HTML path:** the old `/browse` adaptive scheduler (priorities `/on-special` → `/browse` index → mapped product pages → missing verification → browse pages, 60-minute spacing, cooldown 4h→12h→24h→48h) is retired for Coles scheduled ticks; `ingest run --source coles` can still exercise mapped product pages and explicit discovery if configured, and the browser session/bootstrap code remains for challenges.
- **Adaptive IGA Shop:** fetches up to 5 due storefront pages per 5-minute tick (`browse_batch_size: 5`, `min_spacing_minutes: 1`), sweeping 100 pages in ~1.7 h with a 12-hour page refresh, 15-hour freshness window and 3-day stalled-sweep restart (~200 requests/day). `ingest tick --source all` still orders Coles last; manual Coles scheduling skips it without a request.
- **Sweeps and removal:** IGA/ALDI and ad-hoc browser sweeps are recorded in `catalog_sweeps` / `catalog_sweep_pages`; only a complete sweep updates `catalog_sku_presence`. Baseline sweep learns presence; later complete sweeps mark previously-seen absence as `missing` (counted), and after 2 missing sweeps a direct verify request decides active vs `withdrawn` (404/410). Partial or challenged sweeps never trigger absence. Coles scheduled GraphQL catalogue runs reconcile absence directly on clean runs via `reconcile_catalogue_absence` (mark `missing` after one clean full run, `withdrawn` after two). A running sweep older than `sweep_max_age_minutes` is failed and restarted; browse 404/410 beyond a shrunk category is treated as an empty page; unvisited pages in a running sweep are due immediately.
- **Retention and backups:** raw snapshots are compressed gzip on disk; `cheapchop maintenance prune` keeps price observations for 6 months (current observations always kept) and prunes unreferenced raw snapshots after 30 days. The VM cron runs this daily under `nice -n 19`; `scripts/backup.sh` writes rotated local Postgres dumps and can rsync to `CHEAPCHOP_BACKUP_RSYNC` once an off-host target is configured. Log rotation template: `deploy/logrotate-cheapchop`.
- **Scaling:** product/group search lists use SQL pagination and joined queries (no per-row N+1); trigram GIN indexes cover names/brands/size/category/group search text; single-run grouping updates only touched SKUs while sweep completion/CLI does a full reconcile.
- **Challenges and browser bootstrap (Coles only):** normal requests reuse the `curl_cffi` Chrome-impersonated session and `coles.com.au` cookie state at `data/state/coles_cookies.json` (`/data/state/coles_cookies.json` in production; mode `0600`, directory `0700`, never logged or committed). When a response is an Imperva challenge page, the SeleniumBase UC bootstrap (isolated child process group with a hard total timeout, headless direct CDP mode, CDP-only page/cookie polling, at most once per run) harvests cookies and the request is retried once. If the retry is still challenged, the bootstrap times out/needs interactive verification, or a second challenge follows, the run records `blocked` and skips remaining requests for that source. The cooldown level increases 4h → 12h → 24h → 48h on repeated blocks (capped at 48h, ±10% jitter) and only steps down one tier after 24h without another challenge (`cooldown_step_down_minutes`); a single quick success does not reset escalation.
- **State** lives in `source_schedules` (due time, cooldown level/until/decay time, last request, consecutive successes/failures and run counters), survives restarts, and is shown by `cheapchop sources status` and the `/v1/sources` API/PWA Data view. An overlapping tick claims a due source with a short in-flight hold, so it cannot double-fetch. Coles cookies are separate state in `data/state/coles_cookies.json` on the `/data` volume in production, and the cached public GraphQL runtime config is in `data/state/coles_runtime.json` (`0600`).
- **Boundaries:** Coles `/search/` and ALDI `/results` stay disabled; only robots-allowed discovery and product pages are used. The Coles browser session does not log in, bypass paywalls, solve CAPTCHAs/human verification, or use proxies/managed unblockers; it runs only on the Oracle VM and is personal-use only.

**Coles access caveat:** Coles sits behind Imperva and its HTML pages were intermittently challenged after bursts; the public site GraphQL gateway answered full-catalogue `searchProducts`/`productCategories` and `productsInfo` queries reliably with the same `curl_cffi` session and cookies, which is why the scheduled path moved to GraphQL (138 catalogue requests for 24,686 priced products and one 350-ID price batch every 15 minutes) and the 709-page HTML crawl was retired. If Coles changes or challenges the GraphQL gateway, the session cookie bootstrap runs at most once, errors/health are recorded, and old data ages out; manual entries remain the fallback. The legacy HTML probe remains available: `.venv/bin/python scripts/phase0_probe.py --delay 1.5`.

## Deploying the production stack (single VM)

`docker-compose.prod.yml` runs PostgreSQL 16, the API + PWA container, a low-priority long-lived `worker` scheduler, an internal Caddy server (HTTP only, security headers, compression) and a `cloudflared` Cloudflare Tunnel connector on one Ubuntu Docker host. Nothing publishes inbound ports; Cloudflare terminates TLS at the edge and forwards `CHEAPCHOP_DOMAIN` through the tunnel to `caddy:80`. Caddy injects `CHEAPCHOP_API_TOKEN` upstream so public visitors need no token; add Authelia or Cloudflare Access separately if you want a login gate. The API image installs Chromium, matching chromedriver, Xvfb, fonts-liberation and ca-certificates for the Coles browser bootstrap; cookie state persists in the `cheapchop_data` volume at `/data/state/coles_cookies.json` (`CHEAPCHOP_STATE_DIR=/data/state`, mode `0600`).

1. Create a remotely-managed Cloudflare Tunnel and configure public hostname `shop.kevinleung.me` → `http://caddy:80` (fallback `http_status:404`), plus a proxied DNS CNAME `shop.kevinleung.me` → `<tunnel-id>.cfargotunnel.com`. No inbound 80/443 needs to be open; keep SSH restricted.
2. Clone the repo and create `.env` from `.env.example`. Set:
   - `POSTGRES_PASSWORD` — URL-safe random value, e.g. `openssl rand -hex 24`
   - `CHEAPCHOP_API_TOKEN` — e.g. `openssl rand -hex 32` (internal only; Caddy injects it upstream)
   - `CHEAPCHOP_DOMAIN` — the public hostname, e.g. `shop.kevinleung.me`
   - `CLOUDFLARE_TUNNEL_TOKEN` — connector token from the Cloudflare Tunnel (secret)
   - optional read-cache knobs (`CHEAPCHOP_READ_CACHE_TTL_SECONDS`, `CHEAPCHOP_READ_CACHE_MAX_ENTRIES`); production compose enables `CHEAPCHOP_READ_CACHE_WARMER=true`
   - keep `POSTGRES_USER` / `POSTGRES_DB` as `cheapchop` unless you also change the URL builder in `docker-compose.prod.yml`
3. Start the stack and initialise the database:
   ```bash
   docker compose -f docker-compose.prod.yml up -d --build
   docker compose -f docker-compose.prod.yml exec api cheapchop db upgrade
   docker compose -f docker-compose.prod.yml exec api cheapchop seed load
   ```
4. The stack includes a `worker` service that runs the tick/prices/catalogue schedule and builds the group serving snapshot every 10 minutes in-process (see `cheapchop/worker.py`); no scheduler cron entry is needed. Only maintenance/backup crons remain on the VM (see `deploy/logrotate-cheapchop` for log rotation). Check `docker compose -f docker-compose.prod.yml logs --tail=30 worker` or the PWA Data page.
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
- **API token:** set `CHEAPCHOP_API_TOKEN` as a secret when binding off-loopback. It is never baked into the public repo or PWA; API clients send it as a bearer token. The production Cloudflare Tunnel stack keeps the token internal and has Caddy inject it upstream for public visitors.
- **Raw snapshots:** if ingestion runs in a job with `/data` mounted, replay works there. Ingestion run from another machine writes `data/raw/` locally; copy that directory or add object storage before replaying elsewhere. Nothing is deployed or billed automatically by this repository.

## Original prototype

Open `prototype/index.html` directly in a browser. It remains a static design artifact: three weekly-basket experiences (The Weekly Edit, The Market Table, Week, Sorted) with draft price data. The production-facing app lives in `web/` and uses real API data; these two directories are intentionally separate.

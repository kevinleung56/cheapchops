# cheapchop catalogue-first platform — technical design

> **Direction update (2026-12-26):** the product-first / semantic-grouping direction in `docs/superpowers/specs/2026-12-26-product-first-semantic-catalogue-design.md` supersedes the demand-driven canonical-item assumptions in sections 2 and 3 where they conflict. This v1 design remains the description of the currently deployed system until the next schema/API iteration is designed.

- **Date:** 2026-12-25
- **Status:** draft for approval
- **Decisions already made together:** own the retailer adapters; start with Coles and ALDI; add Woolworths/IGA when accessible; keep manual overrides for gaps; personal use now but scale-ready for many households later. Curation (recipes, meal plans, seasonal editorial) is deferred until the catalogue and price layer is trusted.

## 1. Intent and why

cheapchop started as a weekly grocery-basket idea for Sydney: know what is on special, build a meal plan around it, and know where each item is cheapest. The visual prototypes showed three ways to present that. The next constraint is the real one: **the data layer**.

This project builds the catalogue core that every future experience depends on: fetch prices from retailer sources, normalise products and pack sizes, attach provenance and freshness, and expose a reliable query API. Nothing in this phase generates recipes, curates a basket, or scrapes on behalf of a reader.

## 2. Goals and success criteria

- Ingest tracked products and prices from Coles and ALDI through a single adapter contract.
- Store raw source evidence, parsed retailer SKUs, confirmed mappings to canonical items, and price observations in PostgreSQL.
- Support manual entries for any retailer or gap without special-case code in the read path.
- Search the ingested retailer product catalogue by name from the CLI; HTTP product list/search endpoints are deferred until a client needs them.
- Answer, locally and in under 200 ms p95: for a canonical item, what are the current offers by retailer and location, with pack price, normalised unit price, promotion, freshness, and source evidence?
- Run ingestion from a scheduled command (twice daily by default), on demand from the CLI, and replay saved raw snapshots offline.
- Adding a retailer adapter must not change the schema or API. Adding a tracked canonical item must be data/config, not code.
- A source outage keeps the last good snapshot, marks it stale, and never blanks the catalogue or invents a price.
- Tests run offline against saved fixtures; one live smoke check per enabled automated source is part of the acceptance gate.
- Scale-ready means ingestion work scales with sources and tracked pages/mapped SKUs, not with readers; the read API is stateless and cached at the edge later if needed.
- **Personal-use risk posture:** for a non-commercial personal tool we accept retailer terms/robots risk as a documented decision rather than a build gate. Adapters may try public search/listing endpoints where they return usable data. Never bypass logins, paywalls or bot challenges; a blocked path is a recorded source failure. Any public/commercial launch needs consent, licensing or official APIs (and the ACCC/Government API recommendation is not yet available).
- **Definition of done for this phase:** Phase 0 (one-day live feasibility spike, below) has passed for at least one automated source with a documented, technically working fetch path under that personal-use posture. Starting from empty Postgres, the CLI can load the seed items, run the enabled sources against saved snapshots, ingest manual entries, map SKUs to canonical items, and serve correct price comparisons with provenance and freshness. Acceptance includes a live fetch smoke check for each enabled automated source; a source that fails the live gate is disabled and recorded, not shipped on snapshots alone. A failed source run leaves the previous snapshot intact and visibly stale.

## 3. Non-goals and anti-goals for this phase

- No meal planning, recipes, seasonal curation, LLM calls, consumer web app, mobile app, email digest, checkout, or delivery integration.
- No full mirror of a retailer's 60,000-SKU catalogue. Phase 1 is demand-driven: a tracked set of canonical items (initially derived from the 24-item prototype basket) and the retailer offers found for those items.
- No per-request scraping. No headless browser in v1; if a source cannot be fetched over plain HTTP, it is disabled rather than automated. Parsing stays deterministic.
- No bypassing logins, anti-bot challenges, paywalls, or rate limits. Search/listing pages may be attempted under the personal-use risk posture; if a source serves a bot check or block, the run records failure and falls back—no defeating it. No loyalty/member prices in v1.
- No microservices, message queue, data lakehouse, vector database, or Kubernetes. No time-series database in v1; Postgres is enough for current volume and keeps relational provenance/joins in one place.
- No price forecasting, historical analytics UI, or cross-currency support in v1. History is retained so those remain possible.
- **Anti-goal:** serving a price without an `observed_at`, source evidence, and freshness status.
- **Anti-goal:** silently treating a stale or expired promotion as a current price.
- **Anti-goal:** coupling the read API to HTML selectors or to any one retailer.
- **Anti-goal:** shipping an automated adapter whose only proof is saved fixtures and which has not passed a live fetch check.
- **Anti-goal:** building challenge bypasses or headless-browser evasion; a blocked source is recorded as failed, not defeated.

## 4. Constraints and source reality

Checked on 25–26 December 2026:

- **Coles (checked 25–26 Dec 2026):** `robots.txt` disallows `/search/` and other paths, while `/on-special` and hyphenated `/product/*-*` pages are allowed. Plain HTTP GET returned 200 with embedded `__NEXT_DATA__` for `/on-special` and a product page; earlier `/search/` requests sometimes returned data and sometimes a JavaScript bot-check page. The consumer website terms are personal-use only and prohibit copying/republishing without consent; Coles supplier-portal terms explicitly prohibit robots, spiders and scraping devices. No official public API was identified. **Personal-use rule:** we treat the terms/robots risk as accepted; `/search/` may be attempted and used if it returns data, while a bot check is recorded as a failed request and the adapter falls back to allowed pages/manual entries. Never defeat the challenge. Public/commercial use needs written consent or a licensed/official API.
- **ALDI (checked 25–26 Dec 2026):** `robots.txt` allows the category sitemap and product pages and disallows `/results`, `/brands`, `/tools`. The `fruits-vegetables` category returned 30 product tiles with prices (strawberries, tomatoes and mangoes present; eggplant/nectarines not on the first page). Under the personal-use risk posture, tracked `/results` search requests may also be attempted if they respond; otherwise category/product pages remain the fallback. Fresh-produce coverage across all 24 tracked items is still unmeasured. No official public API was identified.
- **Woolworths:** `robots.txt` disallows `/shop/search`; the online shop was returning an outage/503 at capture. Out of v1.
- **IGA:** store-specific; the SaleFinder catalogue embed returned a maintenance message. Out of v1 except manual entries.
- **ACCC:** the final Supermarkets Inquiry report (February 2025) recommended that ALDI, Coles and Woolworths be required to publish prices, and that Coles and Woolworths make dynamic price APIs available to third parties such as comparison tools. The Australian Government response agreed with the recommendations in principle; no such API is publicly available to us as of 25 December 2026. This reinforces keeping a narrow adapter boundary ready to swap in an official API.
- **Common pattern:** all current capture paths are public web pages or embedded public widget responses, not contractual APIs. They can break, be blocked, or disappear. Adapters must be swappable for licensed feeds or government-mandated APIs later.
- AUD, GST-inclusive retailer listed/catalogue prices as displayed. They are not promises about a particular store’s shelf price. Store money as integer cents, never floats. Unit prices may be fractional and use a decimal type.
- Timezone: schedule in Australia/Sydney; store timestamps in UTC.
- Runtime: local Mac for development; Postgres via Docker Compose. No production deployment is required in v1, but the same containers should run on a small VM later.
- Open-source precedents are used for schema ideas only; no AGPL code is copied (Open Prices is AGPL-3.0). Robot/terms checks are not legal advice. For this personal, non-commercial tool we accept those terms/robots as risk and record the decision in the repo; a public/commercial launch requires consent or licensing. Precedent: WhichGrocer's API terms say its data is compiled from publicly available retailer information without a separate retailer licence; open-source trackers such as Auscost and Heisse Preise also scrape storefronts.

## 5. Precedents reviewed and what we take

| Precedent | What it does | What we take / reject |
| --- | --- | --- |
| **Open Food Facts / Open Prices** | Crowdsourced product + location + price observations, with proof images; fields include `price`, `price_per`, `currency`, `price_is_discounted`, `price_without_discount`, date, location OSM ID, product code. | Take: separate product, location and price observation records; explicit regular-vs-discount price; proof/provenance; normalised price-per. Reject barcode as the only identity key — loose produce has no barcode. |
| **aus_grocery_price_database / auscost.com.au** | Go service scraping Woolworths and Coles web APIs into InfluxDB, Grafana on Fly.io; tracks price history. README notes product identity is the hard frontend/data problem: Woolworths provides a barcode, Coles does not, and names are dirty. | Take: isolated retailer fetch code, cheap batch architecture, history as first-class. Its experience validates our view that canonical identity, not fetching, is the hard layer. We use Postgres instead of InfluxDB so product, mapping, price, and source health stay transactionally consistent. |
| **Heisse Preise / hotprices-au** | Node/Express service fetches several Austrian supermarket chains daily, merges price history, serves a canonical JSON feed and a small vanilla front end. | Take: daily batch cadence and a canonical read model. We keep raw snapshots and a stored current snapshot rather than rebuilding JSON files per request. |
| **Frugl (Australia)** | Commercial app comparing Coles, Woolworths, ALDI, IGA and others; by 2022 reported 5,200 stores and 60,000+ products; uses publicly available sales information; users split lists by retailer. | Market validation and a warning: store-level breadth is heavy. Start demand-driven with a tracked item set and store dimension built in from day one. |
| **Shopfully / Flipp / SaleFinder** | Catalogue aggregation ecosystem. Woolworths and IGA catalogue embeds use SaleFinder. Catalogue offers are weekly, retailer/location-scoped and sometimes lack clean SKU or size data. | Model offers with validity windows and provenance. Catalogue offers are a separate future source kind from everyday product prices; do not force both into one scraper. |
| **WhichGrocer (whichgrocer.com)** | Commercial Australian comparison site + browser extension + public API + MCP connector. Public API v2 exposes products, equivalents, specials, biggest savings, favourites and price targets. OpenAPI fields include a public product id (`retailer_productid`), price, raw `cup_price`, parsed `unit_price`/`unit_measure`, 30-day stats, `is_special`, `updated_at`, `is_stale` (14 days), and barcode-based product details. API terms say coverage is by retailer (not physical store/postcode), prices are catalogue prices, data is compiled from public retailer information plus own matching/normalisation, and catalogues update at least twice a week. | Strong validation of the catalogue-first direction: retailer product ids, normalised unit prices, freshness flags, 30-day stats, product groups/equivalents and a stable query API are the core product. Also a scope warning: their surface (public API, extension, MCP, alerts, admin tooling) is several products on one catalogue. We adopt the same primitives at a smaller starting scope and keep equivalents as a separate product-group layer from cheapchop's canonical ingredients. |
| **GS1 GPC / GTIN** | Standard grocery classification hierarchy and GTIN product identifiers. | Optional `gtin` and optional GPC code fields; a lightweight internal category taxonomy first. Do not require a GTIN for fresh produce or manual entries. |

**Observed WhichGrocer implementation clues (public pages/assets, 25 Dec 2026 — not internal access):** Next.js front end; AWS Amplify/Cognito auth; Amazon API Gateway endpoints in `ap-southeast-2`; AppSync GraphQL; DynamoDB tables for API customers/keys/usage; OpenSearch domain for search; CloudFront/S3-hosted images; Stripe billing; public API at `api.whichgrocer.com/v2` with an OpenAPI spec and key/credit plans; an MCP endpoint at `mcp.whichgrocer.com/mcp`. Their API terms say the catalogue is compiled from publicly available retailer information plus their own matching, normalisation and statistics, and catalogue records update at least twice a week. Ingestion internals are not visible; treat the compute details as inference and the API contract as documented.

**Conclusion:** the chosen modular monolith + scheduled batch + Postgres + raw snapshots is aligned with proven small-scale trackers, while adding the relational provenance and freshness guarantees a scalable API needs. WhichGrocer demonstrates that this data model can support a broad consumer product; its stack is heavier (AWS serverless services across ingestion, search, auth, billing and MCP), and we should not copy that operational weight before the catalogue earns it. The precedent also confirms that matching products across retailers and keeping offer context are the parts to design carefully, not the HTTP calls.

## 6. Approaches considered

### Data supply (already chosen)
1. **Own adapters + manual entries (chosen).** Best for personal use and a scale-ready base; source isolation and replayable raw data make later replacement cheap. Maintenance/terms burden grows per retailer.
2. **Licensed feed / vendor first.** Fastest route to public breadth, but cost, coverage and control are unclear. The adapter boundary keeps this open later.
3. **Crowdsourced receipts first.** Good long-tail coverage, bad cold start and privacy burden. Not for v1.

### System shape
- **Chosen: modular monolith + scheduled batch.** One Python service, Postgres, blob store behind an interface, CLI/scheduler, read API. Fewest moving parts, easy local operation, and clear seams to split ingestion workers later.
- Rejected for v1: serverless per-retailer workers with queues/lakehouse. More infrastructure than the data volume justifies now. WhichGrocer's public site is built with Next.js + AWS serverless compute/storage/search/auth/billing, which is appropriate for their multi-tenant commercial surface, but it is more infrastructure than a personal catalogue core needs on day one. The API contract and data model below are deliberately compatible with that shape.
- Rejected: file-based JSON catalogue like Heisse Preise. Provenance, freshness, matching and joins are simpler in Postgres, and the read model should not be rebuilt from scratch per request.

### Product identity and matching
- **Chosen for v1:** explicit canonical ingredient items + confirmed SKU mappings, with pack-to-base-unit conversion (e.g. 500 g tomatoes → 0.5 kg; 2-pack cos → 2 each; 12 eggs → 12 each). This is enough to do cheapchop's core job and keeps the first build tight.
- **Deferred to roadmap:** exact cross-store product groups (“same product at other stores”, WhichGrocer's equivalents). Keep the data model open to them later, but do not build them or their tables in v1.
- **Retailer product ids** use the same public convention as WhichGrocer: `{retailer}_{retailer_product_id}` (e.g. `coles_409499`), with the internal UUID kept for joins. This makes product URLs and API responses stable and human-debuggable without needing product groups.
- Confirmed mappings are explicit via CLI/seed. Deferred: ML/fuzzy entity resolution as the source of truth.

### History and derived stats
- **Chosen for v1:** append-only `price_observations` plus a transactional `current_prices` snapshot per `(retailer_sku, location)` in Postgres. This already preserves history for future 30-day stats; no rollup tables or stats fields in v1.
- **Deferred:** WhichGrocer-style `price_daily` rollups, 30-day low/high/average, `discount_pct`, `is_special`, specials/biggest-savings reports. The observation history is the foundation; no time-series database is needed.

### Locations vs retailer-level catalogue
- WhichGrocer's API terms state that coverage is **by retailer, not by physical store or postcode**, and prices are catalogue prices. This matches what Coles and ALDI expose to us and removes a major scaling burden.
- We therefore treat the retailer-level catalogue price as the primary v1 price. The `locations` table keeps one default “Catalogue (AU/Sydney online)” row per retailer so the schema can later hold store-specific IGA prices or manual store entries without a breaking change. API responses and docs must say “catalogue price”, not “your local store shelf price”.

## 7. Architecture

```
scheduler / CLI
      │
      ▼
ingestion runner
      │  per source: fetch requests (rate-limited, retry/backoff)
      ▼
adapter (coles | aldi | manual)
      │  raw responses ──► blob store (content-addressed, replayable)
      │  parse ─────────► SourceOffer[] + parse warnings
      ▼
validation / normalisation (Pydantic; invalid offers quarantined)
      │
      ▼
matching (canonical_items ↔ retailer_skus, confirmed mappings)
      │
      ▼
PostgreSQL
  catalogue + price_observations + current_prices + ingestion_runs + source_health
      │
      ▼
read API (FastAPI, v1 JSON) ──► CLI / future Weekly Edit, Market Table, Week Sorted clients
```

- **Blob store:** `BlobStore` interface; `LocalBlobStore` writes under `data/raw/` in development; S3-compatible implementation can be added without touching adapters. Paths include SHA-256 of the content so duplicates collapse. Raw document metadata is also recorded in Postgres.
- **Scheduler:** plain CLI command invoked **twice daily, 06:00 and 18:00 Australia/Sydney**. On macOS use launchd `StartCalendarInterval` (a missed run fires on wake), not cron; Linux equivalent is a systemd timer or cron. The two runs are idempotent and give a built-in retry: one failed 06:00 run no longer makes a 36-hour-old snapshot go stale at 18:00. Manual `ingest run` is available any time. No in-process scheduler in v1.
- **Fetch policy:** for this personal tool, adapters may call public specials, category, search and product pages where they return usable data, with polite throttling and plain HTTP. No login, paywall, CAPTCHA or bot-challenge bypass; a blocked path is a source failure and falls back to other pages/manual entries. Mapped SKUs are refreshed by direct product-page requests, not only by search results. Public/commercial use would switch to official APIs/licensed feeds.
- **No scraping in the read path.** The API only reads Postgres.
- **Source isolation:** a failing or disabled source cannot roll back another source or wipe existing prices.

## 8. Data model (PostgreSQL)

All primary keys are UUIDs unless noted. Migrations via Alembic. Money is integer cents; unit prices use `NUMERIC(12,4)` in cents per base unit.

### Reference / catalogue

- **`retailers`** — `id` text PK (`coles`, `aldi`, `woolworths`, `iga`), `name`, `country_code`, `active`.
- **`locations`** — `id`, `retailer_id` FK, `external_id` nullable, `name`, `suburb`, `state`, `postcode`, `latitude`/`longitude` nullable, `is_default` boolean, timestamps. v1 seeds one default **catalogue** location per retailer (e.g. “Catalogue — Sydney / online”). Prices attached to it are catalogue prices, not a promise about a particular store’s shelf. Physical IGA store rows can be added later without a schema change.
- **`canonical_items`** — `id`, `slug` unique (`mangoes`, `truss-tomatoes`, …), `name`, `category` (produce / protein / dairy / bakery / pantry), `default_unit` enum (`kg`, `L`, `each`), `gpc_code` nullable, `gtin` nullable (optional; barcoded goods later), `search_terms` text[] (matching/discovery hints only, never site-search URLs), `active`, `notes`, timestamps. Seeded from YAML; ~24 tracked items initially, expandable. This is cheapchop's ingredient/planning layer, not the same thing as a retailer product.
- **`retailer_skus`** — `id`, `retailer_id` FK, `external_sku` (stable retailer ID; manual entries use `manual:<slug>`), `name`, `brand`, `size_text`, `pack_quantity` numeric nullable, `pack_unit` text nullable (`g`, `kg`, `mL`, `L`, `each`), `unit_price_cents` numeric nullable (observed), `unit_price_measure` text nullable (observed, e.g. `100g`, `kg`, `each`), `category_path`, `image_url`, `product_url`, `gtin`/`barcode` nullable, `attributes` JSONB, `first_seen_at`, `last_seen_at`, `active`. Unique `(retailer_id, external_sku)`. SKU metadata upserts; historical prices are never deleted. **Public product id:** `{retailer_id}_{external_sku}` (e.g. `coles_409499`), used in API URLs and equivalent to WhichGrocer's id convention.
- **`product_groups` / `product_group_members`** — deferred, **not in v1**. Exact-product equivalents across banners (barcode-first, then confirmed matching) are a roadmap item; v1's equivalent needs are covered by canonical item mappings with explicit pack conversions.
- **`sku_matches`** — `id`, `canonical_item_id` FK, `retailer_sku_id` FK, `base_quantity` numeric > 0, `base_unit` enum (`kg`, `L`, `each`), `match_source` enum (`manual`, `seed`, `import`), `confidence` nullable, `notes`, `active`, `suspended_reason` text nullable, `suspended_at` timestamptz nullable, timestamps. Unique active pair `(canonical_item_id, retailer_sku_id)`. `base_quantity` = how much of the canonical base unit one pack provides. Example: 500 g truss tomatoes → `0.5 kg`; 2-pack cos lettuce → `2 each`; 12 eggs → `12 each`; 1 L olive oil → `1 L`. **Pack-size guard:** if a refresh parses a different normalised `pack_quantity`/`pack_unit` for a mapped SKU, ingestion updates the SKU metadata and suspends all active matches for it with `suspended_reason='pack_size_changed'`; `/compare` excludes suspended matches until an operator confirms a new `base_quantity` via the CLI.
- **`match_candidates`** — deferred, **not in v1**. Matcher suggestions and a review queue are roadmap; v1 mappings are explicit via CLI/seed only.

### Ingestion / evidence / prices

- **`ingestion_runs`** — `id`, `source_id` (adapter key: `coles`, `aldi`, `manual`), `adapter_version`, `parser_version` int, `source_type`, `started_at`, `finished_at`, `status` (`running`, `succeeded`, `partial`, `failed`), `request_count`, `raw_document_count`, `offer_count`, `error_count`, `error_summary` JSONB, `replay_of_run_id` nullable FK. Retailer is not a run-level key: a manual run can span several retailers.
- **`raw_documents`** — `id`, `run_id`, `retailer_id` nullable, `request_key`, `request_kind` (`specials`, `search`, `category`, `product`, `sitemap`, `manual`), `url`, `fetched_at`, `http_status`, `content_type`, `content_sha256`, `storage_key`, `byte_size`, `parser_version`, `parse_status` (`parsed`, `skipped`, `failed`), `error_text`. This is the provenance anchor for every automated observation and lets replay group offers by request.
- **`price_observations`** — append-only. `id` bigserial, `retailer_sku_id`, `location_id`, `run_id` nullable, `raw_document_id` nullable, `parser_version` int not null, `supersedes_observation_id` bigint nullable FK (self), `source_type` enum (`retailer_page`, `retailer_api`, `vendor`, `manual`), `observed_at` timestamptz, `price_cents` int (single-unit price), `regular_price_cents` int nullable, `currency` char(3) default AUD, `offer_kind` enum (`regular`, `promotion`), `promotion_type` text nullable, `promotion_label` text nullable, `valid_from` date nullable, `valid_until` date nullable, `availability` enum (`in_stock`, `unavailable`, `unknown`), `multibuy_quantity` int nullable, `multibuy_total_cents` int nullable, `retailer_store_id` text nullable, `store_context` enum (`configured_store`, `network_default`, `catalogue`, `unknown`), `attributes` JSONB. `price_cents` is always a real observed single-unit price; absence is never written as a zero/null-price observation. If `offer_kind='promotion'` and the source gives no end date, ingestion sets `valid_until` to the source’s default catalogue-week end (Tuesday 23:59 Australia/Sydney unless the adapter config overrides it). Multibuy fields are stored for future use; `/compare` ignores multibuy promotions. Index `(retailer_sku_id, location_id, observed_at desc, parser_version desc, id desc)`.
- **`current_prices`** — read model, PK `(retailer_sku_id, location_id)`. `last_observation_id` FK plus mirrored offer fields (`current_price_cents`, `regular_price_cents`, `currency`, `offer_kind`, `promotion_type`, `promotion_label`, `valid_from`, `valid_until`, `availability`, `multibuy_quantity`, `multibuy_total_cents`, `retailer_store_id`, `store_context`, `source_type`, `observed_at`, `parser_version`, `last_run_id`), and `last_checked_at`. **Selection:** among observations for the pair that are not superseded (`NOT EXISTS` another observation with `supersedes_observation_id = o.id`), choose the max by `(observed_at DESC, parser_version DESC, id DESC)`. **`last_checked_at`:** derived only from raw `fetched_at` of successful fetches that saw the SKU; it is never set to replay/execution time and never moves backwards (`max(existing, raw.fetched_at)`). Updated transactionally per run; not advanced for unseen SKUs.
- **`source_health`** — PK `(source_id, retailer_id)`: `last_run_id`, `last_status`, `last_attempt_at`, `last_success_at`, `stale_after_minutes` nullable (2160 = 36 h for automated sources; null for manual), `message`. An automated run updates only its `(source_id, retailer_id)` row; a manual run updates the `("manual", retailer_id)` row for each retailer present in the YAML and leaves automated rows untouched. A replay never mutates `source_health`. Offer freshness is computed from `last_checked_at`/validity, not from run success alone (see Freshness policy below).
- **`price_daily` / `product_groups` / `product_group_members`** — deferred, **not in the v1 schema or build**: daily rollups for 30-day stats and exact cross-store equivalent groups are documented as roadmap in section 14. Do not create these tables in the first migration; v1 stays lean.
- **`manual_entries` / manual YAML** — manual entries are not a separate price table in the read model. `cheapchop ingest run --source manual` reads `config/manual_prices.yml`, stores the YAML snapshot as a raw document (source_type `manual`), upserts manual `retailer_skus`, and appends observations. Each manual entry requires `retailer`, `item` (canonical slug), `price_cents` (or display price parsed to cents), `pack_quantity`, `pack_unit`, `observed_at`, optional `valid_until`, `location` (defaults to the retailer’s catalogue location), `note`. Manual freshness runs from `observed_at` / `valid_until`, never from import time: re-importing unchanged YAML does not extend freshness; the operator updates `observed_at` to re-verify.

**Unit-price rule:** for a mapped SKU, `price_per_base_unit_cents = price_cents / base_quantity`. API displays per kg, per L, or per each (rounded for display, unrounded numeric retained). A mapping is valid only when `base_unit` equals the canonical item’s `default_unit`. `/compare` ranks offers by `price_per_base_unit_cents`; lower pack price is only a tie-breaker, then fixed retailer order.

**Current snapshot rule:** on each run, for each seen SKU at its location:
1. Compare parsed price/promotion/validity fields with `current_prices`.
2. If unchanged, set `last_checked_at = max(existing, raw.fetched_at)` and update `last_run_id`; do not append an observation.
3. If changed, append a `price_observations` row and update `current_prices`.
4. Within a run, deduplicate by `(retailer_sku_id, location)`: the direct product-page request wins over discovery pages; at most one observation is appended per SKU/location/run. A failed product-page request marks the run `partial` and is not treated as absence.
5. SKUs not returned by any successful request in the run: write nothing and do not advance `last_checked_at`. Their existing snapshot remains historical; it becomes stale when its freshness window passes and is excluded from `/compare`. A partial run never changes missing SKUs. Absence is not recorded as an observation. After 30 days unseen, a maintenance command may mark the SKU inactive; history is retained. A mapped SKU whose direct product request succeeds is “seen” even if it fell out of every listing.

**Freshness policy (single source of truth):**
- `freshness` is computed per offer (retailer SKU + location). Product/offer objects expose a convenience boolean `is_stale = freshness != "fresh"`; there is no second 14-day rule for automated sources.
- No offer / no confirmed mapped SKU / `availability = unavailable` → `unavailable`.
- `valid_until` earlier than today in Australia/Sydney → `expired`.
- **Manual** (`source_type=manual`): `fresh` through the end of `valid_until` if present, otherwise through `observed_at + 14 days` (configurable `MANUAL_FRESHNESS_DAYS`, default 14); after that `stale`. It does not refresh merely because the YAML was imported again.
- **Automated** (`retailer_page`, `retailer_api`, `vendor`): `fresh` when `last_checked_at` is within the source’s `stale_after_minutes` window (default 36 h); otherwise `stale`. A failed latest run does not by itself flip an offer stale before its window ends; `/v1/sources` reports the failure immediately.
- `/compare` excludes stale and expired offers unless `include_stale=true`; responses always carry `freshness` and timestamps.

## 9. Adapter contract and initial adapters

Python protocol in `cheapchop/ingestion/adapters/base.py`:

- `SourceAdapter` exposes `source_id`, `parser_version` int, `adapter_version`, `source_type`.
- `plan_requests(context) -> list[FetchRequest]`: pure request planning. Context includes the adapter config, discovery requests (specials/search/category/sitemap URLs), and **confirmed mapped SKUs with their `product_url`** so the adapter schedules one direct product request per mapped SKU. A request has a stable key, URL, optional headers, and metadata such as `request_kind` (`specials`, `search`, `category`, `product`, `sitemap`) and optional canonical hint. Under the personal-use risk posture, site-search requests may be planned if the adapter config enables them.
- `parse(raw_response, request) -> ParseResult`: deterministic parsing of HTML/JSON into `SourceOffer` records plus warnings/errors. No network in parse. A bot-check/challenge or unexpected page is a parse failure, never a retry-around obstacle.
- `SourceOffer` fields: `external_sku`, `name`, `brand`, `size_text`, `pack_quantity`, `pack_unit`, `category_path`, `price_cents` (single-unit price), `regular_price_cents`, `offer_kind` (`regular` or `promotion`), `promotion_type`, `promotion_label`, `valid_from`, `valid_until`, `availability`, `multibuy_quantity`, `multibuy_total_cents`, `retailer_store_id`, `store_context` (`configured_store`, `network_default`, `catalogue`, `unknown`), `product_url`, `image_url`, `attributes`, optional `canonical_slug_hint`.
- Validation is Pydantic-based. Invalid offers (missing SKU, negative price, unparseable pack size, missing single-unit price) are recorded as parse warnings/errors and never enter `current_prices`. If `offer_kind='promotion'` has no source `valid_until`, ingestion applies the source’s default catalogue-week end. If a parsed offer’s normalised pack size differs from the stored SKU, the SKU metadata is updated and affected matches are suspended (pack-size guard).

Pipeline order for each run: load confirmed mapped SKUs → plan requests (discovery + direct product refresh for every mapped SKU) → fetch each with rate limit/retry → save raw response to blob store + `raw_documents` → parse → validate → upsert `retailer_skus` (suspend matches on pack-size change) → link confirmed mappings → update price observations/current snapshot → update run and source health. Raw responses are saved before parsing so parse bugs can be fixed and replayed without refetching. Direct product requests for mapped SKUs keep them fresh even if an offer drops out of a specials/category listing.

**Offer persistence policy:** the adapter fetches only explicitly configured requests: Coles `/on-special`, tracked `/search/` queries where enabled/reachable, direct product pages for mapped SKUs, and optional allowed sitemap pages; ALDI category pages from the sitemap, tracked `/results` searches if enabled/reachable, and direct product pages. It does not crawl arbitrary categories or mirror the full retailer catalogue in v1. **Every valid offer returned by a planned request is persisted**, including offers not yet mapped to a canonical item. Each is tagged via `raw_documents.request_key`/`request_kind` and SKU attributes with the request that discovered it. Matching to canonical items does not filter the product catalogue; it is a separate confirmed overlay. A mapped SKU missing from a search/category page is still refreshed through its direct product request.

Initial adapters:
- **Coles:** may use `/on-special`, tracked `/search/` queries and direct `/product/*-*` pages (plus configured sitemap entries if useful) under the personal-use risk posture. Search requests are optional per config; if Coles serves a JS bot-check page, that request fails, is recorded, and the adapter falls back to allowed pages/manual entries — never attempt to defeat it. Parse embedded `__NEXT_DATA__` JSON: prices from `pricing.now`/`pricing.was`, unit/comparable fields, product IDs/pack sizes, optional store identifiers. Record `store_context` from what the page actually exposes; if store pricing is network-default or not pinned, mark it so. Adapter config controls delay (≥1.5 s + jitter), timeout, user agent, retry budget. Mapped Coles SKUs are always refreshed directly.
- **ALDI:** discover via category pages listed in the category sitemap (e.g. `fruits-vegetables`), optionally try tracked `/results` search requests where they respond, refresh confirmed mapped SKUs via direct product pages, and parse server-rendered product tiles (title, price, pack size, unit comparison). Pack-size parsing uses a shared parser for `g`, `kg`, `mL`, `L`, `each`, and pack counts. If a category page returns unrelated/default tiles or a bot check, validation rejects that request rather than emitting wrong offers.
- **Manual:** read YAML; no network; same SourceOffer pipeline; evidence stored as a local raw document; can span retailers.
- **Woolworths / IGA (deferred):** add adapters when data is reachable; never bypass outage/anti-bot checks. SaleFinder catalogue JSON (if available later) is a different source kind with validity windows.

Fetch etiquette: honest identifying user agent, configurable per-host rate limit, exponential backoff on 429/5xx with jitter, no retry storms, optional conditional GET (`If-None-Match` / `If-Modified-Since`). A disabled source is simply absent from runs. Under the personal-use risk posture we record robots/terms as accepted risk; no challenge bypass. For any public/commercial launch, use official APIs or licensed data.

Matching in v1: after the first ingestion, the operator runs `cheapchop skus list --retailer coles --unmapped` and confirms mappings via `cheapchop match add ...` or a seed YAML. Confirmed mappings live in `sku_matches` with `match_source=manual|seed`. Automatic matcher suggestions and a review queue are deferred, not in v1; nothing is auto-published as a canonical mapping.

Exact product groups/equivalents are also deferred, not in v1. When added later they will be separate from canonical ingredient mappings: barcode first, then normalised brand + product name + pack size, then operator confirmation.

## 10. CLI and API surface

### CLI (Typer; same package)

- `cheapchop db upgrade` — apply Alembic migrations.
- `cheapchop seed load config/seed/canonical_items.yml` — idempotent seed of tracked items, retailers and default catalogue locations.
- `cheapchop ingest run --source coles|aldi|manual|all [--dry-run]` — run adapters; `--dry-run` fetches, parses and validates, reporting counts without changing current prices.
- `cheapchop ingest replay <run-id> [--dry-run]` — create a new ingestion run (`replay_of_run_id`), reparse stored raw documents with the current `parser_version`, and make replay’s `supersedes_observation_id` point at the previous observation from the same raw document. New observations use the raw document’s original `fetched_at` as `observed_at`; current selection is the latest non-superseded observation by `(observed_at, parser_version, id)`. `last_checked_at = max(existing, raw.fetched_at)` — never replay execution time, never moved backwards. Replay never mutates `source_health`. `--dry-run` reports only.
- `cheapchop products search <query> [--retailer coles] [--json]` — browse the ingested product catalogue locally; the HTTP product-search endpoint is deferred.
- `cheapchop skus list --retailer coles --unmapped [--request-key <key>]` — inspect ingested SKUs needing canonical mapping, optionally scoped to the request that discovered them.
- `cheapchop match add --item mangoes --retailer coles --sku <external-sku> --base-quantity 1 --base-unit each [--notes ...]`
- `cheapchop match update --item mangoes --retailer coles --sku <external-sku> --base-quantity <n> --base-unit <unit>` — confirm a new pack conversion and reactivate a suspended match.
- `cheapchop match list --item mangoes`
- `cheapchop prices show mangoes [--json]` — same data the API serves, handy for local verification.
- `cheapchop runs list [--limit 20]` — recent runs/errors in the terminal; the HTTP `/v1/runs` endpoint is deferred.
- `cheapchop sources status` — health and freshness for every `(source_id, retailer_id)` row, including manual imports.
- `cheapchop serve` — start FastAPI on `127.0.0.1:8000` by default.

### Read API (FastAPI, `/v1`, JSON, OpenAPI at `/docs`)

- `GET /health` → `{status: "ok"}`.
- `GET /v1/sources` → per `(source_id, retailer_id)` source health: last success, last attempt, status, stale threshold, latest run stats. Manual rows and automated rows are separate.
- `GET /v1/products/{public_id}` → one product (e.g. `coles_409499`) with current offer, unit price, promotion, multibuy fields, store context, freshness and provenance links.
- `GET /v1/items?category=&q=&limit=&offset=` → cheapchop canonical ingredients with default unit, confirmed mapped-offer count, and tracked status.
- `GET /v1/items/{slug}/prices?location_id=` → canonical ingredient metadata + list of confirmed, non-suspended mapped offers by retailer/catalogue location:
  - pack price, regular price, pack size, price per base unit (kg/L/each), `offer_kind`, promotion fields and validity, optional multibuy quantity/total, `retailer_store_id`/`store_context`;
  - `observed_at`, `last_checked_at`, `freshness`: `fresh` | `stale` | `expired` | `unavailable`;
  - `source_type`, foreign keys to provenance (`raw_document_id`, `run_id`) and product URL.
- `GET /v1/compare?items=slug1,slug2&location_id=` → per-ingredient offers and cheapest fresh offer. “Cheapest” is ranked by **normalised price per canonical base unit** (cents per kg / L / each), not pack price. Pack price is shown and used only as a tie-breaker (lower pack spend wins), then fixed retailer order (Coles, ALDI, Woolworths, IGA). A `sku_matches` row is invalid unless its `base_unit` equals the canonical item’s `default_unit`; suspended matches are excluded. Multibuy offers are returned but ignored in ranking. Stale/expired entries are included only with `include_stale=true` and are always flagged. (Store-level basket optimisation is deliberately a consumer of this API, not part of the catalogue service.)
- **Deferred endpoints (not in v1):** `GET /v1/products` search/list, `GET /v1/runs` (CLI covers both for personal use), `GET /v1/products/{public_id}/equivalents`, `GET /v1/specials`, `GET /v1/reports/biggest-savings`, and 30-day `price_stats` on product responses. The main API surface stays small until the core is proven.
- No write endpoints in v1. All writes are CLI/operator actions. If exposed beyond localhost, require a configured bearer token; no default CORS. API keys, plans, credit metering, billing, favourites and price-target alerts are deliberately deferred until there is a public client that needs them.

**Catalogue-level scope:** `location_id` is optional and defaults to each retailer’s catalogue location. v1 positions prices as catalogue prices, not local shelf prices; `retailer_store_id`/`store_context` record what the source actually exposed. Physical IGA store locations can be layered in later; price responses make no promise of local stock.

Response conventions: prices integer cents; display strings are client concerns; timestamps ISO 8601 UTC; dates `YYYY-MM-DD`; missing values are `null`, not zero; errors `{ "error": { "code", "message" } }`.

**Freshness semantics:** one server-side freshness function implements the policy in section 8 (Freshness policy). Automated offers use `source_health.stale_after_minutes` (36 h default) against `last_checked_at`; manual offers use `valid_until` or `observed_at + 14 days`; promotions past `valid_until` are `expired`; missing offers or unavailable stock are `unavailable`. Every offer object includes `freshness`; `is_stale` is simply `freshness != "fresh"` for convenience. A failed source run is reported by `/v1/sources` immediately and does not reset any `last_checked_at`; an offer simply ages out after its window.

## 11. Failure, idempotency, scheduling and operations

- **Idempotent ingestion:** raw docs are content-addressed; re-running against identical content does not append duplicate price observations, only advances `last_checked_at` to that raw fetch’s `fetched_at` (never backwards). Re-importing a manual YAML with identical entries is a no-op and does not extend manual freshness. Each DB transaction per source run keeps the current snapshot consistent; partial request failures produce a `partial` run and leave untouched SKU snapshots intact.
- **Replay semantics:** `ingest replay <run-id>` creates a new run (`replay_of_run_id`), re-parses raw documents with the current `parser_version`, and appends a new observation only when effective fields differ. The new observation sets `supersedes_observation_id` to the previous observation from the same raw document. Its `observed_at` is the raw document’s original `fetched_at`; `current_prices` selects the latest non-superseded observation by `(observed_at, parser_version, id)`. `last_checked_at = max(existing, raw.fetched_at)` — never replay execution time and never moved backwards, so replaying old data cannot make it look fresh. Replay never mutates `source_health`. `--dry-run` performs no writes.
- **Failure behaviour:** if all fetches fail, previous prices remain and `source_health.last_status` shows failure; offers become stale only when their `last_checked_at` ages past the source window. API never returns a 500 because one source is down.
- **Scheduling:** twice daily at 06:00 and 18:00 Australia/Sydney. On macOS use launchd `StartCalendarInterval` (missed runs fire on wake), not cron; use systemd timer/cron on Linux. The 18:00 run is an idempotent built-in retry, so one failed 06:00 fetch does not force stale prices at 18:00 under the 36-hour window. One command runs all enabled sources; per-source error isolation; manual run available any time. No automatic retry beyond per-request backoff.
- **Observability:** structured logs with `run_id`, `source_id`, request key, HTTP status, counts, duration; persisted run summaries and source health queryable via CLI. No secrets in logs.
- **Security:** no retailer credentials; outbound fetch allowlist from config and robots/terms gate per adapter; Postgres not publicly exposed; API binds localhost by default; no payment secrets.
- **Backups:** `pg_dump` + raw blob directory are the backup unit; not automated in v1.
- **Hosting shape:** Docker Compose with Postgres + API; launchd on macOS (systemd timer/cron on Linux); `make` targets or README commands for setup, migrate, seed, ingest, serve, test. No cloud dependency.

## 12. Testing and quality

- **Unit tests:** pack-size/unit conversion, money formatting, freshness transitions, mapping maths, compare query selection (unit-price ranking/tie-breaks/multibuy exclusion), promotion default-week expiry, pack-size-change match suspension, replay `last_checked_at` / `supersedes` selection.
- **Adapter tests:** offline fixtures stored as raw snapshots (Coles on-special, search and product pages; ALDI category, search and product tiles; a bot-check page treated as failure; manual YAML; malformed/empty pages). Tests assert exact parsed offers, error handling, store context and that missing fields quarantine rather than guess. Search-page fixtures are optional per adapter config; a challenge page is always a failure, never parsed as offers.
- **Pipeline integration tests:** against a test Postgres schema/database: fixture run creates raw docs, SKUs, price observations, current snapshot; rerun no-op; price change appends only one observation; direct product refresh keeps a mapped SKU current even when absent from listings; source failure leaves snapshot and ages stale; manual run creates manual SKU/observations without changing automated `source_health`; pack-size change suspends mapping; replay of old raw data doesn’t advance `last_checked_at`; incorrect parse replay appends a superseding observation.
- **API tests:** seed fixture DB; assert cents, unit price, freshness flags (including promotion default expiry), store context, provenance links, filters and error responses. `/v1/products` search and `/v1/runs` are not part of the v1 API test surface.
- **Live smoke tests:** marked `live`, opt-in with env var; never part of default test run.
- **Phase 0 gate:** one-day live feasibility probe on Coles and ALDI under the accepted personal-use risk posture. It tests allowed specials/category/product pages and search/listing endpoints where reachable, politely paced and plain HTTP; records response stability across the day, store context and a 24-item coverage matrix (offers found/mapped per retailer and comparable across both). At least one automated source must yield stable usable data; blocked paths are recorded failures and fall back to other pages/manual entries, never challenge bypasses. If Coles is blocked, Coles is disabled and manual input fills gaps; if ALDI passes, it proceeds.
- **Acceptance script:** Phase 0 result recorded → from empty DB → migrate → seed → ingest saved snapshots for enabled sources → add confirmed mappings → import manual entries → query API for the initial tracked items; verify all prices have provenance and freshness → run one live smoke fetch for each enabled automated source.
- **Performance target:** p95 < 200 ms for a 10-item compare on a database with 10k SKUs / 100k observations on local hardware; no N+1 queries. Ingestion throttled to be polite, not optimized for raw speed.

## 13. Code structure and stack

- **Language/stack (tight by design):** Python 3.12+ only. FastAPI + Uvicorn for the read API; Pydantic v2 for API schemas, adapter validation and settings; SQLAlchemy 2 + Alembic + psycopg 3 for Postgres; httpx + selectolax for fetch/parse; Typer for the CLI; pytest for tests. Postgres 16+ runs in the single Docker Compose service. Raw snapshots are written under `data/raw/` via a small storage module; no object-store dependency in v1.
- **Deliberately excluded from v1:** Redis/Celery/queues, OpenSearch/Elasticsearch (Postgres full-text + trigram covers product search), S3/MinIO, Next.js/custom web UI (the OpenAPI `/docs` page and CLI are the interface until the core is proven), separate worker service, microservices, accounts/auth, API keys/billing. Postgres is the only stateful dependency; one codebase produces both `cheapchop serve` and the `cheapchop` CLI commands the scheduler calls.
- **Why this stack:** one language across adapters, normalisation, queries, CLI and API; no frontend or distributed-systems work competing with catalogue correctness; every piece can be replaced independently later.
- **Layout:**
  ```
  cheapchop/
    api/            # FastAPI routers, response schemas
    catalogue/      # canonical items, mappings, price queries, freshness
    ingestion/      # runner, adapter base/protocol, normalisation, repository
    adapters/       # coles.py, aldi.py, manual.py
    models.py       # SQLAlchemy models
    settings.py
    cli.py
  migrations/
  config/
    sources.yml
    seed/canonical_items.yml
    manual_prices.yml
  tests/
    fixtures/
    adapters/
    api/
    integration/
  data/raw/         # local blob store (gitignored)
  docker-compose.yml
  pyproject.toml
  README.md
  ```
- Parser and normalisation logic live in `ingestion/`/shared helpers, not in API routes. Each adapter is a small module with fixtures beside its tests.

## 14. Delivery slices

1. **Phase 0 — live feasibility gate (before Slice 1):** a one-day probe on Coles and ALDI under the personal-use risk posture, using politely paced plain HTTP against specials/category/product pages and search/listing endpoints where reachable. Record each retailer’s working fetch path, response stability across the day, what store context is exposed, and a 24-item coverage matrix (offers found, mapped offers per retailer, comparable across both). At least one automated source must yield stable usable data; blocked paths are recorded failures and fall back to other pages/manual entries. Never defeat a bot check. If Coles is blocked, Coles is disabled for v1 and filled by manual entries; if ALDI passes, it proceeds. No Slice 1 automated-adapter work starts until this result is written down.
2. **Slice 1 — foundation and manual source:** project scaffold, Postgres Docker Compose, Alembic schema (including store context, offer kind, multibuy fields, composite source health, mapping suspension and replay fields), seed loader for tracked canonical items and catalogue locations, manual YAML adapter, mapping CLI, product search + price query API/CLI (`/v1/items`, `/v1/items/{slug}/prices`, `/v1/compare`, `/v1/sources`), freshness logic, tests.
3. **Slice 2 — Coles adapter (only if Phase 0 passes):** fixture-tested parser for on-special, optional search and direct product pages; raw snapshot persistence; direct product-page refresh for confirmed mapped SKUs; bot-check pages recorded as failed requests; store context recording; default promotion expiry; normalisation, mapping workflow, tests; live smoke check.
4. **Slice 3 — ALDI adapter:** fixture-tested parser for category pages (from the sitemap), optional `/results` search and direct product pages; raw snapshots; mapped-SKU refresh; pack-size parsing; tests; live smoke check.
5. **Slice 4 — operational finish:** per-(source, retailer) source health endpoint, twice-daily launchd schedule on macOS (systemd/cron on Linux), `runs list` CLI, replay command with `supersedes`/`last_checked_at` rules, README, acceptance script.
6. **Deferred roadmap — not in this build:** HTTP `/v1/products` search and `/v1/runs`; exact cross-store product groups/equivalents and `/products/{id}/equivalents`; 30-day stats/`price_daily`/specials/biggest-savings; matcher suggestions/review queue; broader catalogue crawling; minimal explorer; Woolworths/IGA adapters; public API keys/plans/credits/billing; accounts/favourites/price targets/alerts; browser extension; MCP connector; consumer experiences/curation. Any of these is considered only after the core slices are solid.

## 15. What is left to the builder

- Exact discovery URLs and product-page templates for each adapter, derived from Phase 0 and captured as fixtures, including search/listing endpoints where they respond; a bot-check page is a failure fixture, never a bypass target.
- Which canonical items make the initial seed beyond the 24 prototype items, their discovery hints and `search_terms` (matching hints only).
- Concrete default catalogue locations and store-context handling per adapter (configured store, network default, or unknown) based on what Phase 0 observes.
- Details of the first fixtures/parser versions and the Phase 0 two-probe schedule.
- Postgres FTS/trigram search for CLI product search; `price_daily`, product groups and `match_candidates` are explicitly out of the first migration.
- launchd plist details (06:00 and 18:00 StartCalendarInterval) and the acceptance fixture set.

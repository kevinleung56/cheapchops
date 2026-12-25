# cheapchop Catalogue v1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver the catalogue-first v1: ingest Coles and ALDI public offers plus manual entries into PostgreSQL, expose a small read API/CLI for canonical-item price comparison, and verify every price with provenance, freshness and replay-safe history.

**Architecture:** One Python package (`cheapchop`) containing a FastAPI read API, Typer CLI, SQLAlchemy/Postgres catalogue, and an ingestion runner with retailer adapters. Raw snapshots go to `data/raw/` (local content-addressed storage); all state lives in Postgres. Adapters are isolated by request planning, deterministic parsing and a shared validation pipeline. No web frontend, queues, search cluster or cloud dependency in v1.

**Tech Stack:** Python 3.12, FastAPI + Uvicorn, SQLAlchemy 2 + Alembic + psycopg 3, Pydantic v2 + pydantic-settings, httpx, selectolax, Typer, PyYAML, pytest, PostgreSQL 16.

**Spec:** `docs/superpowers/specs/2026-12-25-cheapchop-catalogue-design.md`

## Global Constraints

- AUD prices as integer cents; unit prices use decimal cents per canonical base unit; never floats for money in storage.
- Canonical items default to one tracked basket (24 seed items), base units `kg`, `L`, `each`.
- v1 API: `GET /health`, `/v1/sources`, `/v1/products/{public_id}`, `/v1/items`, `/v1/items/{slug}/prices`, `/v1/compare`. CLI covers search, runs, matching and ops.
- Read API binds `127.0.0.1:8000` by default; no write endpoints in v1.
- Automated freshness window: 36 h default; manual freshness: `valid_until` or `observed_at + 14 days`; re-import never extends it; replay never extends `last_checked_at` beyond `max(existing, raw.fetched_at)`.
- Promotion offers without source `valid_until` expire at the next Tuesday 23:59 Australia/Sydney (configurable per adapter).
- Pack-size changes suspend active mappings (`pack_size_changed`) until re-confirmed with `match update`.
- Manual runs span retailers and update only `(source_id='manual', retailer_id)` health rows.
- No challenge/CAPTCHA bypass. A bot-check page is a failed request/parse.
- Every task ends with a green test run and a commit. No secrets or local-only paths in the public repo.

## Review Focus

- Coles/ALDI challenge or unrelated HTML must fail parsing, never produce phantom offers.
- A mapped SKU that vanishes from a search/category listing must still refresh through its direct product-page request; a failed product request is partial, not absence.
- Replay of old raw data must not make it look fresh or overwrite a newer observation; a corrected parse needs a superseding observation.
- Pack-size drift must suspend the match rather than silently corrupt unit prices.
- Manual imports must not overwrite automated source health; multibuy offers must not win single-unit comparisons.

---

### Task 1: Scaffold, settings, ORM and migration

**Files:** `pyproject.toml`, `cheapchop/{__init__,settings,db,models}.py`, `migrations/` (Alembic), `docker-compose.yml`, `.gitignore`, `.env.example`.

**Interfaces:**
- `Settings` in `cheapchop.settings` exposes `database_url`, `raw_data_dir`, `config_dir`, `stale_after_minutes`, `manual_freshness_days`, `fetch_min_delay_seconds`, `user_agent`.
- `Base`, `create_db_engine(url)`, `create_session_factory(engine)` in `cheapchop.db`.
- ORM models in `cheapchop.models`: `Retailer`, `Location`, `CanonicalItem`, `RetailerSku`, `SkuMatch`, `IngestionRun`, `RawDocument`, `PriceObservation`, `CurrentPrice`, `SourceHealth`.

- [ ] Write `tests/test_models.py`: create an in-memory/temp Postgres schema via `Base.metadata.create_all`, round-trip one retailer, location, SKU, match, observation and current price; assert composite PK `(source_id, retailer_id)` on `source_health` and public id helper.
- [ ] Run pytest; confirm failure (missing modules).
- [ ] Implement settings/models/db helpers; add Alembic env + initial migration; add Docker Compose Postgres 16.
- [ ] Run migration against Postgres and pytest; commit.

### Task 2: Seed loader, freshness and catalogue query services

**Files:** `config/seed/canonical_items.yml`, `cheapchop/catalogue/{seed,freshness,queries}.py`, `tests/test_freshness.py`, `tests/test_queries.py`.

**Interfaces:**
- `load_seed(session, seed_path) -> SeedSummary` upserts retailers, default catalogue locations (`external_id='catalogue'`) and canonical items.
- `compute_freshness(source_type, availability, observed_at, last_checked_at, valid_until, now, source_stale_minutes, manual_freshness_days) -> Literal['fresh','stale','expired','unavailable']`.
- `get_item_prices(session, slug, location_id=None, settings=..., now=None) -> ItemPrices`.
- `compare_items(session, slugs, include_stale=False, now=None) -> list[ItemComparison]`.
- Unit ranking: `unit_price_cents = price_cents / base_quantity`; tie-break pack price then retailer order (`coles`, `aldi`, `woolworths`, `iga`); excludes stale/expired unless requested and never includes inactive/suspended matches.

- [ ] Write tests for fresh/stale/expired/unavailable, manual 14-day window and non-extension on re-import, unit-price ranking across pack sizes, multibuy ignored, base-unit mismatch.
- [ ] Run tests; confirm failures.
- [ ] Implement seed/freshness/queries; seed file lists the 24 prototype items with units and matching hints.
- [ ] Run tests; commit.

### Task 3: Ingestion schemas, pipeline, manual adapter, replay

**Files:** `cheapchop/ingestion/{schemas,adapters/base,blob,runner}.py`, `cheapchop/adapters/manual.py`, `config/manual_prices.yml`, `tests/test_ingestion.py`, `tests/test_replay.py`.

**Interfaces:**
- `SourceOffer`, `FetchRequest`, `PlanContext`, `RawResponse`, `ParseError`, `SourceAdapter` (abstract).
- `LocalBlobStore(root)` with `put(content: bytes) -> tuple[sha256, storage_key]`.
- `IngestionService(session_factory, settings)` methods: `run_source(source_id, dry_run=False) -> RunReport`, `replay_run(run_id, dry_run=False) -> RunReport`, `register(adapter)`.
- Manual YAML: list of entries `{retailer, item|external_sku, name, price_cents, pack_quantity, pack_unit, observed_at, valid_until?, offer_kind?, location?, note?}`; no network; spans retailers.

- [ ] Write unit/integration tests: identical rerun is no-op; price change appends one observation; unknown/missing SKU doesn't advance `last_checked_at`; pack-size change suspends matches; promo default Tuesday expiry; manual health rows separate from automated; missing price validation quarantines; replay supersedes and never boosts freshness; dedupe product-over-search precedence.
- [ ] Run tests; confirm failures.
- [ ] Implement schemas/base/blob/runner/manual adapter; persistence transaction; source health composite; raw document recording.
- [ ] Run tests; commit.

### Task 4: FastAPI read surface

**Files:** `cheapchop/api/{deps,app,schemas}.py`, `tests/test_api.py`.

**Interfaces:**
- `create_app(settings=None, session_factory=None) -> FastAPI`; default app for Uvicorn.
- Endpoints return JSON per spec; offer payload contains `public_id`, retailer, pack price, pack/unit price, offer_kind, promotion, valid_until, multibuy fields, store context, observed_at, last_checked_at, freshness, is_stale, provenance.

- [ ] Write API tests using fixture DB: `/health`, `/v1/items`, `/v1/items/{slug}/prices`, `/v1/compare` (cheapest ranking and stale filtering), `/v1/sources` (manual vs automated rows), `/v1/products/{public_id}`, 404s.
- [ ] Run tests; confirm failures.
- [ ] Implement API routes/dependencies and response schemas.
- [ ] Run tests; commit.

### Task 5: Coles adapter

**Files:** `cheapchop/adapters/coles.py`, `config/sources.yml`, `tests/fixtures/coles/*`, `tests/test_coles_adapter.py`.

**Interfaces:**
- `ColesAdapter.source_id='coles'`, `retailer_id='coles'`, `source_type='retailer_page'`, `parser_version=1`.
- `plan_requests(PlanContext)`: on-special page + optional search URLs from config + direct product requests for mapped SKUs with stored `product_url`.
- Parse `__NEXT_DATA__`: specials/search lists (`props.pageProps.searchResults.results[]`) and product page (`props.pageProps.product`); raise `ParseError` on bot-check/missing payload; map pricing/pack-size/image/store fields.
- Config default promotion expiry: next Tuesday.

- [ ] Capture small sanitized HTML fixtures (on-special payload, product page payload, bot-check page) from live responses.
- [ ] Write adapter tests: specials/product parsing, price/pack/unit, promotion expiry default, bot-check failure, request plan includes mapped product pages and skips none, store context recorded.
- [ ] Run tests; confirm failures, then implement adapter.
- [ ] Run tests; live smoke parse against current Coles allowed page (optional env); commit.
- [ ] If live path is blocked, record failure in Phase 0; adapter remains behind config flag.

### Task 6: ALDI adapter

**Files:** `cheapchop/adapters/aldi.py`, `tests/fixtures/aldi/*`, `tests/test_aldi_adapter.py`.

**Interfaces:**
- `AldiAdapter.source_id='aldi'`, `retailer_id='aldi'`, `source_type='retailer_page'`, `parser_version=1`.
- `plan_requests`: category URLs from `config/sources.yml` + optional search URLs + direct product requests for mapped SKUs.
- Parse category product tiles (`product-tile` data-test, `title`, `product-tile__price`, unit comparison) and product pages (HTML price section / embedded payload); raise `ParseError` on empty/bot-check pages.

- [ ] Capture small sanitized category/product fixtures from live responses.
- [ ] Write tests: tile parsing including per-kg/per-each basis, product page parsing, unrelated/empty category failure, request plan with mapped product URLs and optional search.
- [ ] Run tests; confirm failures, then implement adapter.
- [ ] Run tests; live smoke parse (optional env); commit.

### Task 7: CLI, scheduler templates, docs

**Files:** `cheapchop/cli.py`, `scripts/com.cheapchop.ingest.plist`, `README.md`, `docs/phase0-gate.md`.

**Interfaces:**
- Typer commands: `db upgrade`, `seed load`, `ingest run`, `ingest replay`, `products search`, `skus list`, `match add|update|list`, `prices show`, `runs list`, `sources status`, `serve`.
- CLI uses same services; `--json` on read commands.
- launchd plist runs `cheapchop ingest run --source all` at 06:00 and 18:00 local time.

- [ ] Write CLI tests via `typer.testing.CliRunner` for help/read commands where practical.
- [ ] Implement CLI and plist.
- [ ] Update README with setup (Docker Compose Postgres, migrate, seed, ingest, serve, test), API examples, risk/terms note, public-repo hygiene.
- [ ] Run tests; commit.

### Task 8: Phase 0 probe, live evidence, final verification

**Files:** `scripts/phase0_probe.py`, `docs/phase0-report.md`, `docs/phase0-coverage.json`, `.gitignore` updates.

- [ ] Implement polite probe for a small set of Coles/ALDI pages (robots.txt, on-special, search where attempted, one product page, ALDI produce category) with delays; record HTTP status, bytes, content flags, challenge detection, product-name coverage and timestamp.
- [ ] Run first probe; save results in `docs/phase0-report.md` with honest partial/complete status and 24-item coverage count.
- [ ] Run full test suite, lint/compile checks, Alembic migration round-trip; verify no secrets/personal paths in git diff.
- [ ] Commit all, initialize/push to `git@github.com:kevinleung56/cheapchops.git` `main` (public repo), confirm remote refs.

## Self-review notes

- Every spec requirement has an owning task: schema/freshness/queries (Tasks 1–2), pipeline/replay/manual/health (Task 3), API (Task 4), adapters and direct refresh (Tasks 5–6), CLI/scheduler/docs (Task 7), probe and push (Task 8).
- Deferred items (product search HTTP, `/v1/runs`, equivalents, stats, extras) are intentionally absent.

# Woolworths storefront integration design

**Date:** 2027-01-01
**Status:** implemented locally (branch `woolworths-storefront`); not yet deployed
**Context:** `https://browse.woolworths.com.au/` is back, now as a Shopify
storefront. Woolworths is already a known retailer id in cheapchop
(`config/seed/canonical_items.yml`, retailer ordering and PWA labels), but there
is no adapter, source config, scheduled job or live inventory.

## What the source is

Reconnaissance on 2027-01-01 found:

- **Shopify storefront + public Storefront GraphQL API** at
  `https://browse.woolworths.com.au/api/<api-version>/graphql.json`. The public
  access token is embedded in the storefront HTML (`<script id="shopify-features">`
  JSON `accessToken`). GET queries work with only the public token header
  (`X-Shopify-Storefront-Access-Token`) and `Accept: application/json`; no
  cookies, browser or session are needed. Current API version header observed:
  `2026-01`.
- **Catalogue size:** 17,220 products, of which **13,523** carry the
  `ww-range-nsw` tag (state range tags are `ww-range-{act,nsw,nt,qld,sa,tas,vic,wa}`).
- **Product shape:** each product sampled has one variant with `sku` (numeric,
  e.g. `903638`), `barcode` (GTIN), `price`, `compareAtPrice`, `unitPrice` and
  `unitPriceMeasurement` (pack quantity + unit; unit price reference), plus
  product-level `title`, `handle`, `description`, `vendor`, `productType`,
  `tags`, `onlineStoreUrl`, `availableForSale`, `featuredImage.url`.
- **Tags:** `browse:<slug>--<slug>--<slug>` gives category paths (several per
  product), `diet:*`, `aisle:*`, `specials`, `ww-range-*`, `ww-*`.
- **Specials:** `compareAtPrice` is the was/regular price. Data has anomalies:
  some `compareAtPrice` values equal or are lower than `price`, and the
  `specials` collection/tag includes items with no `compareAtPrice` or a
  nonsense compare-at. Treat only `compareAtPrice > price` as a promotion.
- **State selection is client-side:** the site stores a shopping state
  (`NSW` default) and uses `ww-range-<state>` tags. GraphQL can filter by tag:
  `products(query: "tag:ww-range-nsw")` returns only NSW-range products.
  No per-store pricing or store picker exists in the API; this is a national
  range context (`network_default`).
- **Rate limits:** HTML collection pages and `/products.json` are aggressively
  rate-limited (429 with `Retry-After: 60` after a few requests). The GraphQL
  endpoint served ~100 sequential queries without 429; a 250-product full-field
  query costs 474 of the 1,000 Storefront query-cost limit. GET queries with the
  full product selection are ~1 KB URLs.
- **Volume:** a 250/page catalogue fetch is 69 pages for all states or 55 pages
  for NSW. At the runner's default 1.5 s spacing that is ~90 s per full refresh;
  with 0.35 s spacing a full count pass took ~48 s.

## Approaches considered

1. **Storefront GraphQL bulk catalogue via GET cursor pages (chosen).**
   Structured JSON, 250 products per query, full NSW refresh in ~55 requests,
   no browser/session, and each cursor page has a distinct URL (cursor is in
   the query string) so the existing runner follow-up/dedupe mechanism works
   unchanged. Trade-offs: public storefront token/API version are not a formal
   API contract (may rotate/change); state filtering is by tag; needs a token
   refresh fallback.
2. **HTML collection pages / JSON endpoints** (`/collections/.../products.json`,
   quick-view fragments `?view=quick-nsw&page=N`). Rejected: aggressive 429s,
   heavier parsing, ~56+ HTML pages per sweep, brittle card markup and no
   benefit over GraphQL.
3. **Specials-only GraphQL collection.** Rejected: does not give the full
   searchable catalogue or groupings that cheapchop exists for.

## Goals

- Add Woolworths as a fourth live retailer whose offers appear in product
  search, derived groups, specials, recipes/list comparisons and `/v1/sources`.
- Ingest the full NSW-range catalogue with GTIN, pack size, category path,
  image, product URL, regular/was price and unit price.
- Run scheduled full-catalogue refreshes from the worker with absence
  reconciliation (missing then withdrawn on a second clean run), schedule/source
  health visibility and official freshness window.
- Keep the change small and consistent with Coles/IGA patterns; no browser or
  anti-bot machinery.

## Non-goals

- No login, cart, checkout, UCP/MCP shopping tools, personalised Shop data or
  store-specific pricing/delivery selection.
- No HTML page crawling as the normal path; the homepage may be fetched only to
  refresh a rotated public storefront token.
- No new database migration (retailer `woolworths` already seeded; SKU/offer
  tables already support any retailer id).
- No other states unless configured (`state: NSW` default).

## Constraints

- Polite request pacing (runner default 1.5 s between requests); map 429/5xx to
  failed/partial run + scheduler backoff instead of retrying aggressively.
- Keep raw snapshots gzipped via the normal blob store/runner; do not store
  tokens outside config/state dir; no secrets in git (the storefront token is
  public page data, still written to state with `0600` when refreshed).
- Offline tests only (no live network/browser calls), matching the suite.

## Design

### Adapter — `cheapchop/adapters/woolworths.py`

`WoolworthsAdapter(SourceAdapter)`:

- `source_id="woolworths"`, `retailer_id="woolworths"`,
  `source_type="retailer_api"`, `adapter_version="woolworths-1"`,
  `parser_version=1`.
- Config keys: `base_url` (default `https://browse.woolworths.com.au`),
  `api_version` (default `2026-01`), `storefront_access_token`,
  `state` (default `NSW`; empty/`all` disables tag filter),
  `page_size` (default 250, max 250), `max_pages` (default 200),
  `store_context` (default `network_default`).
- GraphQL query selects product `id handle title description vendor
  productType tags availableForSale onlineStoreUrl featuredImage { url altText }`
  and `variants(first: 5)` with `sku barcode title price { amount }
  compareAtPrice { amount } unitPrice { amount } unitPriceMeasurement
  { quantityUnit quantityValue referenceUnit referenceValue } availableForSale`.
  Query arg `first: page_size`; when `state` is set also
  `query: "tag:ww-range-<state lower>"`; subsequent pages include
  `after: "<endCursor>"`.
- `plan_requests(context)` returns one GET request:
  key `woolworths:catalogue:page=1`, kind `catalogue`, url
  `{base_url}/api/{api_version}/graphql.json?query=<urlencoded GraphQL>` with
  headers `Accept: application/json` and the storefront token header.
  `catalog_scope` stays None: reconciliation is explicit via the CLI command,
  avoiding the `browse` sweep completion semantics (dynamic follow-up pages do
  not fit the pre-planned `expected_pages` model).
- `follow_up_requests(response, request)` parses `pageInfo { hasNextPage
  endCursor }` and, when more pages exist and `page_number < max_pages`,
  returns the next GET request with a unique key/url (cursor embedded). It
  records completion on the adapter (`self.catalogue_complete = True` only
  when the final page has `hasNextPage == false`) so the CLI can decide whether
  reconciliation is safe. The runner's URL dedupe is fine because every page
  URL differs by cursor.
- `parse(response, request)` parses JSON; GraphQL `errors` or missing data
  raise `ParseError`; body/JSON errors raise `ParseError`. Each product's first
  variant becomes one `SourceOffer` (if multiple variants ever appear, emit one
  offer per variant keyed by SKU with same product title):
  - `retailer_id="woolworths"`, `external_sku` = SKU (fallback variant id tail),
    `name` = product title, variant title (when not `Default Title`) is used
    only for title pack-size fallback, `brand` = vendor (if present), product URL =
    `onlineStoreUrl` or `{base}/products/{handle}`, `image_url` =
    `featuredImage.url`.
  - `price_cents` from `variant.price.amount` (Decimal → integer cents, half-up;
    skip non-positive/missing prices).
  - **Promotion only when `compareAtPrice > price`:** `regular_price_cents` =
    compare-at cents, `offer_kind="promotion"`,
    `promotion_type="SPECIAL"`, `promotion_label="Was $X.XX"`. Otherwise regular
    offer with `regular_price_cents=None`. `valid_until` left to
    `adapter.default_valid_until(fetched_at)` (Tuesday 23:59 Sydney, matching
    other retailers).
  - **Pack size:** prefer `unitPriceMeasurement` when `quantityValue` is
    positive: map `G→g`, `KG→kg`, `ML→mL`, `L→L`, `ITEM→each`; normalise g
    ≥1000→kg and mL ≥1000→L. This gives total pack size for multipacks (e.g.
    `250mL x 3 pack` → 750 mL; `36 pack` → 36 each) where the title parser
    would pick the first size or a weight range (e.g. nappy size `6-12kg`).
    Fall back to `parse_pack_size(title)` when the measurement is missing
    (zero/unknown unit), then trailing `each` → 1 each only if no other size.
    `size_text` is a display form of the chosen size (e.g. `300 g`, `1.25 L`,
    `Each`, `36 pack`). Cases with neither size are left unmeasured; existing
    comparable logic handles them like other retailers.
  - `unit_price_cents` from `variant.unitPrice.amount`; `unit_price_measure`
    formatted from `referenceValue`+`referenceUnit` (e.g. `100g`, `1kg`,
    `100ml`, `1each`).
  - `gtin` = barcode (digits, if present); `availability` = `in_stock` when
    variant/product `availableForSale` else `unavailable`.
  - **Category path:** longest `browse:` tag, split on `--`, map each slug
    segment from `kebab-case` to Title Case words (e.g.
    `pantry--cooking-oils-baking--cooking-oils-vinegars` →
    `Pantry > Cooking Oils Baking > Cooking Oils Vinegars`; `eggs-fridge` →
    `Eggs Fridge`). Store raw `product_type`, `browse_tags` and state tags in
    `attributes` for inspection. Category path feeds the existing deterministic
    classifier; no classifier change expected.
  - `store_context="network_default"`; `location_external_id=None`;
    `retailer_store_id=None`; `observed_at` from response fetch time.

### Token and runtime state

- Checked-in `config/sources.yml` carries the current public token (extracted
  from the live page 2027-01-01) plus `api_version: "2026-01"`.
- `cheapchop/ingestion/woolworths.py` helpers:
  `DEFAULT_BASE_URL`, `DEFAULT_API_VERSION`, `WOOLWORTHS_RUNTIME_FILENAME =
  "woolworths_runtime.json"`, `extract_storefront_token(html)`,
  `load_woolworths_runtime(path)`, `save_woolworths_runtime(path, runtime)`
  (mode 0600, dir 0700), `build_catalogue_query(state, page_size, after)`,
  `build_catalogue_request(...)`, `parse_catalogue_payload(...)` (pure helpers
  testable offline). Runtime cache stores the latest token; config token is the
  fallback.
- CLI token refresh: if a run fails with HTTP 401/403 (or GraphQL auth error),
  fetch the homepage once with normal headers, `extract_storefront_token`,
  persist runtime cache, and retry the catalogue once. If the homepage is
  itself rate-limited/challenged or extraction fails, record the failure and
  exit non-zero. No browser/cookie work.

### Config — `config/sources.yml`

```yaml
woolworths:
  adapter: woolworths
  enabled: true
  # Full NSW-range catalogue refresh is ~55 GraphQL GET pages (~90s at 1.5s
  # spacing), run by the worker every 6h. 18h tolerates missed/retried cycles.
  stale_after_minutes: 1080
  config:
    base_url: https://browse.woolworths.com.au
    api_version: "2026-01"
    storefront_access_token: "<public token>"
    state: NSW
    page_size: 250
    max_pages: 200
    store_context: network_default
    enable_search: false
    search_queries: []
  schedule:
    mode: manual
```

Manual schedule means `ingest tick --source all` skips it (the worker owns the
6-hourly job), mirroring Coles' dedicated jobs.

### CLI — `cheapchop ingest woolworths`

- Options: `--dry-run`, `--reconcile/--no-reconcile` (default reconcile),
  `--force-reconcile` (override the half-active-SKU guard for an intentional
  state/range change).
- Builds the service (register `WoolworthsAdapter` in `_build_service`'s
  registry), runs `service.run_source("woolworths", dry_run=dry_run)` (planner
  returns first page; runner follows cursors and parses/persists page by page;
  dry-run parses all pages without writing DB/blob state and reports
  `dry_run=True`), records the schedule outcome in `source_schedules` (shared
  manual-source outcome helper like Coles) so `/v1/sources` shows last
  outcome/error and health.
- Honours the recorded `source_schedules.cooldown_until`: while cooling down it
  prints the cooldown time and skips the run (exit 0), mirroring dedicated
  Coles commands; the worker calls the CLI so it inherits the skip.
- Prints the normal report line and errors; exits non-zero unless
  `status == "succeeded"`.
- When `reconcile` and not dry-run and `report.status == "succeeded"` and
  `adapter.catalogue_complete` is True, the CLI applies a sanity guard before
  calling `service.reconcile_catalogue_absence("woolworths", "woolworths",
  report.run_id)`: if `report.offer_count <= 0`, or active Woolworths SKUs exist
  and the run returned fewer than 50% of them (unless `--force-reconcile` is
  given), it prints a warning and skips reconciliation. This prevents an empty
  page, mistyped state tag or schema change from mass-withdrawing; otherwise it
  echoes missing/withdrawn counts. Never reconcile on partial/failed/truncated
  runs.
- `--dry-run` passes `dry_run=True` to both run attempts, performs no
  persistence (no run/raw/SKU/observation/health/schedule rows), no
  reconciliation, and any token refresh does not write the runtime cache.
- The configured `state` defines the active Woolworths inventory: changing
  state (e.g. NSW → VIC) retires old-range SKUs via a first clean run with
  `--force-reconcile` (marking old-range SKUs missing), then the next normal
  clean run withdraws them; there is no per-state SKU scope in the schema.

### Worker — `cheapchop/worker.py`

- Add `should_run_woolworths(now)`: `now.hour % 6 == 0 and now.minute == 41`
  (UTC 00:41, 06:41, 12:41, 18:41; avoids tick minute multiples of 5, Coles
  price minutes 7/22/37/52, Coles catalogue 15:13 and snapshot +3 minutes).
- Add optional `run_woolworths` callback to `tick_once` (disabled if None, so
  existing callers/tests still work), `last_slots` guard, forked job calling
  `cli.ingest_woolworths(dry_run=False, reconcile=True)`. `main()` passes it.

### Grouping/serving

- No grouping code changes: offers flow through normal persistence and
  `rebuild_groups` (incremental for touched SKUs; full rebuild occurs in
  `reconcile_catalogue_absence` when withdrawals happen). The worker's
  10-minute group serving snapshot picks up new Woolworths offers automatically.
- First run inserts ~13.5k SKUs/offers; runner's batched persistence and
  incremental grouping handle this like Coles' 24k catalogue.

### API/PWA/docs

- `/v1/sources`, `/v1/groups`, `/v1/products`, `/v1/specials` already support
  arbitrary retailer ids and Woolworths ordering/labels/colour. No API schema
  change.
- Update `README.md` retailer coverage, `AGENTS.md` live-state notes after
  verification, and this design doc; no new migration.

## Testing

- `tests/test_woolworths_adapter.py`:
  - request building: URL has `api/2026-01/graphql.json`, URL-encoded query,
    `tag:ww-range-nsw` for NSW, no tag filter for empty/`all`, headers include
    token + Accept JSON; custom page_size clamped to 250.
  - parsing fixture payload: fields mapped (SKU, GTIN, brand, title, URL,
    image, price/regular, promotion label, unit price/measure, pack size from
    title and measurement fallbacks, category path from longest browse tag,
    attributes, store_context, availability); compareAt equal/below price stays
    regular; multiple variants emit multiple offers; invalid/missing prices
    skipped.
  - GraphQL errors payload / non-JSON raises ParseError.
  - follow-up: hasNextPage returns next page key/url with cursor; final page
    sets `catalogue_complete=True`; `max_pages` caps.
  - token extraction from HTML fixture; runtime save mode 0600 and load
    roundtrip; token refresh path (auth failure → homepage fetch → retry once)
    with mocked HTTP.
- `tests/test_woolworths_ingestion.py` (or adapter integration):
  - IngestionService run with MockTransport HTTP returning 3 product pages:
    persists offers/raw docs/source health, run succeeded; `catalogue_complete`;
    second run with missing SKU reconciles missing then withdrawn after second
    clean absent run; partial/failed runs do not reconcile.
  - `parse_pack_size` edge cases around title vs measurement.
- CLI worker/wiring:
  - `tests/test_cli.py` help/registry: `woolworths` adapter registered/built from
    config; `ingest woolworths --dry-run` with fake HTTP/service; exit status on
    failure; schedule recorded.
  - `tests/test_scheduler.py`: `should_run_woolworths` slots and `tick_once`
    runs job only at 00:41/06:41/12:41/18:41; no run when callback omitted.
  - checked-in sources.yml config test (enabled, NSW, page_size 250, stale 1080,
    schedule manual).
- Run focused tests, then full `.venv/bin/python -m pytest -q` (baseline has 11
  pre-existing date-sensitive failures noted in AGENTS.md; compare before/after)
  and `node --check web/app.js web/sw.js` (no web change expected).
- Implemented test files: `tests/test_woolworths_helpers.py`,
  `tests/test_woolworths_adapter.py`, `tests/test_woolworths_cli.py`,
  `tests/test_woolworths_ingestion.py`, plus worker schedule cases in
  `tests/test_scheduler.py`.

## Builder-check rulings (2027-01-01)

- Reconciliation has the zero/half-active-SKU guard described above; a guard
  trip leaves the run succeeded without reconciliation and prints a warning.
  `--force-reconcile` overrides the half-active-SKU guard (never the
  zero-offer guard) for an intentional state/range change; changing state is a
  two-step procedure (forced run to mark old-range SKUs missing, next clean run
  withdraws). Review fix (2027-01-01): `--dry-run` now propagates `dry_run=True`
  to both run attempts and skips writing the refreshed runtime token.
- The CLI honours `source_schedules.cooldown_until` before running.
- Multi-variant offers use the product title for name; `unitPriceMeasurement`
  always wins for pack size, with variant title (unless `Default Title`) before
  product title for title fallback.
- Existing runner 429/5xx handling (two short retries then failed/partial run +
  schedule backoff) is kept; no per-source retry config was added because the
  GraphQL endpoint showed no 429s during reconnaissance.

## Review follow-up (2027-01-01)

After code review, the deferred minors were implemented and tested:

- CLI records schedule failure for exceptions on the post-token-refresh retry
  and for `OSError` from token refresh/cache writes.
- `parse_catalogue_payload` normalises list, dict and string GraphQL `errors`
  shapes into `ParseError` (auth markers still reach `_is_woolworths_auth_failure`).
- `save_woolworths_runtime` chmods the state directory `0700` as well as the
  file `0600`.
- Title pack-size fallback (when `unitPriceMeasurement` is missing) handles
  `<size> x <count>` multipacks (`250mL x 3 pack` → 750 mL) and strips nappy
  weight ranges (`(6-12kg)`, `(18kg+)`) before count parsing (`36 pack` → 36 each).
- `_build_service` applies the runtime token cache when constructing the
  Woolworths adapter, so `ingest run --source woolworths` uses rotated tokens.
- Added ingestion integration tests for GraphQL-error, HTTP 401 and HTTP 429
  page responses (failed run, `catalogue_complete` false, no SKUs) and a
  mid-crawl GraphQL error page (partial run, page-1 offers persisted,
  `catalogue_complete` false).

## Deployment notes (only with user approval)

- Rebuild/redeploy `api` + `worker` images from the new commits; run
  `cheapchop seed load` to ensure the `woolworths` retailer row exists, then
  `docker compose ... exec -T api cheapchop ingest woolworths` for the first
  live catalogue load, then recreate `worker`. No migration.
- Rollback: disable `woolworths` in `sources.yml` / stop the worker job; the
  data remains queryable via API but can be withdrawn if needed.

## Open items / not in scope

- Store-specific pricing and store availability are not in the Storefront API;
  only NSW-range filtering and national pricing are captured. Revisit if the
  site exposes per-store pricing later.
- If the public Storefront token or API version changes, refresh the token from
  the homepage / bump `api_version`; the runtime cache and CLI refresh cover
  token rotation.
- Production deployment happens only after local verification and user go-ahead.

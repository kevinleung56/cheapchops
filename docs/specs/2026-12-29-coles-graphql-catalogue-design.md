# Coles GraphQL full-catalogue discovery design

**Date:** 2026-12-29
**Status:** implemented and live-verified
**Context:** Coles sits behind Imperva and its robots-allowed `/browse` HTML
pages return 48 products per page (~709 pages for ~33.5k products). At the
safe adaptive browsing rate (~1 request/hour) that took ~50–60 days to sweep
once, so full-catalogue coverage was impractical. Separately, the public site
GraphQL gateway (`https://www.coles.com.au/api/graphql`) already answers the
site's own product queries when called with the browser-grade `curl_cffi`
session and Coles' public page subscription key/store id.

## Discovery API

Probing GraphQL validation errors revealed root fields beyond `productsInfo`:

- `productCategories(storeId: BrandedId!, withCampaignLinks: false)` returns the
  full category tree (`catalogGroupView` nested up to three levels) with
  `id`, `name`, `seoToken`, `productCount`, `level`. One small request (~159 KB
  for 22 top-level aisles).
- `searchProducts(brandedStoreId, categoryId, categoryLevel, page, pageSize)`
  searches a category and returns `noOfResults` plus full product records
  (the same fields used by the existing Coles GraphQL parser). It accepts
  `pageSize: 500`; larger page sizes fail validation. A category query is
  capped around 5,000 results, so categories whose probe reports more than
  `CATALOGUE_SPLIT_THRESHOLD` (4,000) are split into their child categories
  instead of paging past the cap. Measured live: `pantry`, `liquorland` and
  `health-beauty` exceed 4,000; every child of those categories is under 4,000.
  Out-of-store/unavailable products are included in the raw results with
  `availability: false` and `pricing: null`; like the HTML listing parser,
  `_item_to_offer` skips records without a current price, so they do not create
  offers. The live store `COL:7674` returned 49,994 raw items, of which 24,686
  were priced/available and 16,362 had `pricing: null`.
- Category probes are batched five aliases per request (`catalogue:probe:*`).
  `searchProducts` costs 20 complexity per alias and the gateway limit is 100.
- Promo/overlay aisles (`bonus-credit-products`, `deliver-more-range`,
  `big-pack-value`) are crawled last so normal aisles populate the catalogue
  first; product deduplication happens in the existing ingestion pipeline.

`cheapchop ingest catalogue`:

1. loads the public subscription key and store id from the latest stored
   parsed Coles HTML snapshot (cached to `CHEAPCHOP_STATE_DIR/coles_runtime.json`,
   mode `0600`, so later commands do not depend on raw snapshots surviving
   retention);
2. fetches the category tree and batched probes through the Coles session
   client;
3. plans one `searchProducts` page request per 500 products for every leaf
   (or unsplit) category, with keys like
   `catalogue:<token>:<category_id>:page=<n>`;
4. runs the pages through the normal ingestion runner so raw documents,
   observations, SKUs, groups, source health and inventory use existing
   semantics.

The planner is implemented as pure/testable functions in
`cheapchop/ingestion/coles_graphql.py`:
`build_categories_request`, `parse_categories_payload`,
`build_catalogue_probe_request`, `parse_catalogue_probe_payload`,
`plan_catalogue_requests`, `build_catalogue_requests`.
`ColesAdapter.parse` handles `kind="catalogue"` via
`parse_search_products_payload` and constructs a canonical product URL from
brand/name/size/id (`/product/<brand-name-size>-<id>`) for PWA links.

## Price refresh

`cheapchop ingest prices` was added earlier and continues to use
`productsInfo`: up to 10 aliases x 35 product IDs = 350 IDs per request
(complexity cap 100). Once the full catalogue is present, the 15-minute cron
with `--min-age-minutes 15 --limit 350` (one request/run) refreshes every
active Coles SKU inside the 48h freshness window (`stale_after_minutes: 2880`;
~18-24h normal max age, 48h tolerates a cooldown cycle while flagging stalled
crons; ~18h price cycle for ~24.7k priced SKUs). Live runs: a challenged batch cleared with one SeleniumBase
cookie bootstrap and succeeded in ~4m25s; a warm batch took 19s including CLI
startup for 350 offers. GraphQL blocked/failed runs persist cooldown in
`source_schedules` (4h→12h→24h→48h) and crons skip while cooling down.

## Scheduling and boundaries

- Coles `schedule.mode` changes from `adaptive` to `manual` so the 5-minute
  `ingest tick --source all` never resumes the obsolete `/browse` HTML crawl.
  The old `browse_paths`, `browse_index_path` and `discovery_paths` entries are
  removed from `config/sources.yml`; `cheapchop ingest run --source coles` can
  still be invoked manually for ad-hoc HTML checks.
- Production `worker` service (`cheapchop.worker`, `nice -n 19`):
  - daily 15:13 UTC: `cheapchop ingest catalogue` (full Rediscovery + refresh)
  - every 15 minutes (minutes 7/22/37/52 UTC): `cheapchop ingest prices --min-age-minutes 15 --limit 350` (one 350-ID request per run keeps the session warm; ~18 h full cycle; single process serializes jobs)
  - every 5-minute UTC boundary: `cheapchop ingest tick --source all` for ALDI/IGA/manual (Coles reports skipped manual)
  - VM cron now only handles maintenance/backup
- Existing `curl_cffi` session, cookie jar (`/data/state/coles_cookies.json`),
  minimal SeleniumBase cookie bootstrap (for challenge recovery), 48h
  freshness window, no `/search/`, no login/paywall/CAPTCHA solving and
  Oracle-VM-only constraints remain unchanged. The browser only mints cookies:
  the rendered-HTML `bootstrap_page` path, `ChallengeBootstrapResult` page
  fields, CDP cookie seeding/`mycdp` plumbing and their tests were removed
  once scheduled discovery moved to GraphQL (commit `355d4ef`).

## Bulk persistence performance

First-pass full catalogue ingestion on the always-free AMD micro highlighted
per-offer costs in the generic runner/grouping path. The persistence path now:

- caches locations and preloads existing SKUs/current prices in 500-key chunks
  per run (`_PersistContext`) instead of selecting per offer;
- uses client-side UUIDs and batches new SKU inserts before observation inserts
  (needed because the ORM inserts `price_observations` before
  `retailer_skus` when flushes are deferred);
- batches new observations/current-price updates with
  `PERSIST_BATCH_SIZE = 500`, keeping unchanged-price offers to a light
  in-memory update;
- avoids per-row `flush()`/`SELECT` in the grouping builder
  (`ProductGroup`/`ProductGroupMembership` use explicit UUIDs and
  `lookup_existing=False` when the caller already loaded memberships).

This keeps daily full-catalogue refreshes and 15-minute single-batch price
refreshes practical on the small VM; correctness is covered by offline tests including a forced small
batch-size test.

## Validation and follow-ups

- Offline tests: `tests/test_coles_graphql.py` covers request builders, probe
  batching, >4,000 splitting and ordering, catalogue payload parsing/product
  URLs, runtime state cache permissions/roundtrip, and price refresh batching;
  `tests/test_ingestion.py` covers batched persistence across new SKUs;
  `tests/test_scheduler.py` covers manual mode skipping.
- Live verification (2026-12-29): full `cheapchop ingest catalogue` planned 138
  requests, returned 138/138 raw pages with 0 errors, and persisted **24,686
  priced Coles offers** (24,677 catalogue + 9 tracked), 24,136 new observations,
  24,686 current prices and 1,389 active product groups. The first run on the
  unoptimized code took 15m06s (05:09:33–05:24:40 UTC) on the AMD micro VM;
  subsequent daily runs use the batched persistence/grouping path above.
- Known boundaries: `searchProducts`/`productCategories` are undocumented site
  GraphQL fields and may change; if the gateway starts challenging, the session
  cookie bootstrap and fail-safe status handling apply as before. Runtime key
  rotation would need a fresh page snapshot to refresh the state cache.


## Cadence trial review (2026-12-29 19:35 AEDT)

The earlier 30-minute adaptive HTML `/browse` cadence trial was superseded by
GraphQL discovery/price refresh. Coles now runs `schedule.mode: manual` with no
`min_spacing_minutes` override (legacy scheduler default remains 60 minutes).
Since 16:44 AEDT, eight price-refresh runs succeeded (350 offers each, 2–11s).
One failure occurred at 19:07–19:15 AEDT: an 888-byte Incapsula HTML challenge
caused a 533s run (browser bootstrap hard-timeout) and a 30-minute failure
cooldown until 19:46 AEDT. No `blocked` outcome was recorded for the period;
legacy Coles browse sweeps are retired (IGA sweep complete 100/100). The old
`/home/ubuntu/cheapchop-tick.log` is stale because the worker now owns the
schedule.

# Backend performance pass — 2026-12-29

## Goal

Make the read API fast on the single Always Free AMD micro VM (small CPU,
frequent host steal, 951 MB RAM) while keeping the full 36k-offer catalogue
fresh.

## Measured problems before this pass

- `build_group_scope_base` re-aggregated memberships/current prices on every
  cold group scope build (~0.7–0.9 s SQL).
- The first specials page/filter rebuilt all special candidates from 6,445
  rows in Python (~1–1.3 s) for every uncached query variant.
- Group sheet responses spent ~1.6 s in `group_unit_variants`, which used the
  old live comparable-count subquery.
- Product search scanned `retailer_skus` with four `ILIKE` predicates instead
  of a stable searchable text index; list queries ran separate count + data
  queries.
- Every 5-minute tick and 15-minute price job spawned a fresh Python CLI:
  `import cheapchop.cli` took ~7–8 s on the micro VM, and the no-op tick took
  ~9.2 s (52s/hour of avoidable CPU plus periodic API latency spikes).
- Container healthchecks spawned a Python interpreter every 30 s.
- `product_groups` had 11 MB of historical row churn for ~0.6 MB of live data.
- Group/profile queries used Python `Decimal.quantize` per membership row and
  repeated tiny freshness-metadata queries.

## Changes

### Query / data layer

- Migration `f1a2b3c4d5e6` adds:
  - `retailer_skus.search_text` generated stored column (name/brand/size/SKU,
    lowercased) with a GIN `gin_trgm_ops` index; `list_products`,
    `search_products`, and `_member_match_counts` now use it.
  - nullable `product_groups.member_count` / `comparable_offer_count` cached
    columns, backfilled in migration and maintained by `rebuild_groups`
    (full + incremental), `groups assign/unassign/merge` and `audit_groups`.
    `build_group_scope_base` reads them directly (with live fallback when
    null, e.g. direct test fixtures), and `group_unit_variants` uses the same
    cached counts.
- `_freshness_metadata` fetches health windows + active tracked SKU IDs in one
  SQL round-trip; freshness SQL uses a subquery for tracked SKUs instead of
  15-UUID `IN` lists repeated per row.
- `build_specials_base` builds the collapsed candidate set once; the app caches
  it as a stale-while-revalidate object shared across every filter/sort/search
  page, with pre-sorted order tuples for `discount`, `unit`, and `ending`.
  Page full views are fetched by SKU IDs instead of 60-row tuple `IN`.
- Group summary winners and specials page offers query by SKU IDs rather than
  tuple `IN`; `list_products` combines count + page with a window count when
  searching (and keeps the fast separate count when browsing unfiltered).
- `_group_prices_map` uses the combined freshness metadata query; product
  history uses lightweight `cheapchop.units.base_measure` instead of importing
  the whole grouping module.

### Runtime / caching

- `cached_group_scope` now uses the shared SWR object cache (`cached_object`)
  for both the scope base and per-needle scopes, so expired entries serve stale
  immediately and refresh in a background thread.
- Default persisted responses + specials base/group scopes are warmed on
  startup; production cache TTL is 600 s via
  `CHEAPCHOP_READ_CACHE_TTL_SECONDS` in `docker-compose.prod.yml` (default
  300 s in Settings).
- `health` is async and the API container healthcheck uses a pure-bash
  `/dev/tcp` probe instead of spawning Python every 30 s.
- New `worker` Compose service runs a long-lived `cheapchop.worker` parent at
  `nice -n 19` that forks one short-lived child per due job (parent preloads
  imports + DB driver once and leaves no open DB connections; child memory is
  released on exit):
  - every 5-minute UTC boundary: `ingest tick --source all`
  - minutes :07/:22/:37/:52 UTC: `ingest prices --min-age-minutes 15 --limit 350`
  - daily 15:13 UTC: `ingest catalogue`
  This removes repeated ~7–9 s Python imports while keeping the Coles session
  warm; the parent warms one DB connection at startup then disposes it so
  forked children do not inherit sockets.
- VM crons now only run maintenance (03:17 UTC) and backup (03:47 UTC);
  `scripts/cron-tick.sh` was superseded and removed.

### Ingestion memory / regrouping

- `IngestionService.run_requests` parses each fetched page and writes its raw
  blob immediately, then replaces the response body with `b""` (keeping URL,
  status, timestamps, content type for raw-document rows; `browse_index` keeps
  its body for `parse_scope_update`). This releases the ~200 MB+ of page bytes
  previously held until a full 120-page ALDI crawl finished.
- Post-run grouping now calls `rebuild_groups(session, sku_ids=touched_sku_ids)`
  unless the run touched at least half of active SKUs (daily Coles catalogue
  discovery still triggers a full reconciliation). A 1.7k-SKU ALDI refresh no
  longer triggers a full 36k-fabric regroup; completed sweeps alone no longer
  force full rebuilds.
- Problem observed before this fix: the first long-lived worker ALDI refresh
  held ~290 MB RSS (swap pressure) and then ran a full regroup for >5 minutes
  at 200%+ worker CPU / ~90% DB CPU, with API health rising to 2.7 s. The
  worker was stopped, the fix deployed in image `a965aeb706cd`, and the next
  live ALDI refresh completed in 258 s total (including ~240 s polite fetch)
  with parent RSS ~26–54 MB and API public latency ~0.08–0.3 s. Both API and
  worker now run image `a965aeb706cd`; health 200; internal warm `/health`
  ~1–2 ms.
- DB autoanalyze/autovacuum briefly works through the rows written by a crawl
  (normal Postgres behaviour; no missed requests).

## Verification (2026-12-29, production micro VM)

- Migration applied; `retailer_skus.search_text` populated 36,418/36,418;
  `product_groups` active counts populated 1,389/1,389; `VACUUM FULL` compacted
  `product_groups` from 11 MB to 1.35 MB.
- `worker` first price run completed in **7.4 s** including 350 offers
  (`ff32c9c9`, 0 errors) with no CLI import spike; worker RSS ~30–60 MB,
  API ~57–90 MB.
- Cold internal timings after deployment: `/v1/specials` filtered ~0.2 s
  (then 5 ms cached), `/v1/products?q=...` ~0.13–0.16 s cold (5 ms cached),
  group sheet `/v1/groups/bread/prices` dropped from ~1.7 s to ~136 ms,
  product history dropped from ~433 ms to ~46 ms.
- Warm public endpoints (through Cloudflare Tunnel): `/v1/sources` ~43–129 ms,
  `/v1/groups` ~56–125 ms, `/v1/specials` ~44–110 ms; internal warm cache hits
  ~2–5 ms. Host steal/load causes occasional variance; a brief API 502
  occurred during the previous rebuild while the background deploy was stuck
  recreating the container; recovered and healthy on image `c8e7d512652c`.
- Tests: 365 collected; same 11 pre-existing date-sensitive failures; new
  tests cover search/count caching, shared specials base, group summary cache
  path, migration columns/index, units import, worker slots/fork isolation,
  streaming ingestion, and incremental-vs-full regroup selection.

## Note on build/deploy

Docker image builds on this throttled VM can take minutes; build at low
priority (`nice -n 19 docker compose build api`) while production keeps serving
the old image, then recreate with `docker compose up -d --no-build api worker`.
Do not use `up --build` as a single step on this host.

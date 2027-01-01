# Legacy retirement, price intelligence, PWA list and grouping review — design

- **Date:** 2027-01-01
- **Status:** implemented locally (not pushed, not deployed); approaches approved by the user on 2027-01-01.
- **Roadmap items:** 6, 7, 8, 10 (decision), 11 (core), 13 (stage 1), 14 (a–e).

## Decisions

- **Item 10, history policy:** keep the last **6 months** of price observations for every SKU/tier
  (no lighter long-tail tier); keep existing freshness windows and 7-day catalogue comparison cap.
  Existing `maintenance prune --observation-months 6 --raw-days 30` defaults already match.
- **Item 8, legacy canonical layer:** retire fully. Move the 12 curated groups / 15 mappings into
  `config/seed/curated_groups.yml` (loaded idempotently by `cheapchop seed load` with SKU bootstrap
  metadata); membership source for seeded curated rows is `curated` at confidence 1.0. Migration
  `20270101a1b2` converts existing `canonical` memberships to `curated`, backfills missing curated
  groups/memberships from `canonical_items`/`sku_matches`, adds partial `retailer_skus.gtin` index,
  then drops `canonical_items` and `sku_matches`. Remove `mapping_io.py`, `matching.py`,
  `config/mappings.yml`, `config/seed/canonical_items.yml`, CLI `match`/`mappings`/`prices show`,
  API `/v1/items*` and `/v1/compare`; PWA list planner now reads `/v1/groups/{slug}/prices`.
  Freshness tier `tracked` is based on active `curated`/`manual` memberships. Direct HTML planning
  (`_mapped_skus`) uses curated/manual memberships. Pack-size changes no longer suspend a mapping.
- **Item 11, price intelligence:** compute on read from retained observations; no new tables.
  `stats_30d` uses one price per local day (daily lowest observation), excludes unavailable
  observations: pack-price low/high/average/typical/sample_days on product detail and history;
  unit-price low/high/average/typical/sample_days/`is_lowest_now` at top level of group-sheet and
  pack-price stats on each offer. PWA renders honest low/typical badges.
- **Item 14:** add read-only `GET /v1/runs?limit=N` (recent ingestion runs with tier counts),
  exact normalised-GTIN search in `/v1/products?q=` (digits-only 8–14 chars; GTINs normalised on
  ingest), OpenAPI response examples for main endpoints, group/product share buttons and URL-encoded
  catalogue/specials filter state, offline-safe local list edits and accessibility labels, PWA
  `cheapchop-shell-v12`.
- **Item 13 stage 1:** PWA list storage `cheapchop.list.v2` `{slug, quantity}` (migrates v1),
  per-item quantity controls, quantity-aware pack/price offers and multibuy bundle pricing only when
  requested quantity reaches `multibuy_quantity` and the bundle is cheaper; condition shown
  explicitly and applied across one-stop/two-stop/split plans. Recipe regeneration/swaps remain later.
- **Items 6/7, grouping quality and review:** `groups audit` adds curated/comparable counts,
  `ungrouped_by_retailer`, `merged_groups`, `largest_groups`; new `review_grouping()` and
  `cheapchop groups review [--json]` list low-confidence, multi-group and ungrouped candidates;
  GTIN values normalise to digits for shared exact groups; a milk-before-cream guard fixes
  “Milk Full Cream”; offline title regression corpus added. Derived category → family hierarchy
  exposed at `GET /v1/groups/hierarchy` from the serving snapshot. Correction writes stay CLI-first
  (no new public write surface).

## Guardrails

Personal, non-commercial posture; no deploy/push or production changes without approval; offline
tests only; integer cents; provenance/freshness rules and confidence threshold 0.75 unchanged.

## Verification

- New tests: `test_curated_seed.py`, `test_price_stats.py`, `test_runs_and_gtin_api.py`,
  `test_grouping_regression_corpus.py`, `test_grouping_review_and_hierarchy.py`,
  `test_web_pwa_batch.py`; existing tests updated for retired legacy endpoints/tables and
  `/v1/groups/{slug}/prices` PWA planner.
- Full suite: 443 collected; same 12 pre-existing date-sensitive failures (Dec 2026 fixtures),
  zero new failures. `node --check web/app.js web/sw.js` passes.

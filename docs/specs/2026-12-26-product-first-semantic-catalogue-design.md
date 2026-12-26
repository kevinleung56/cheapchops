# Product-first catalogue with semantic grouping — direction

- **Date:** 2026-12-26
- **Status:** direction agreed; first implementation pass completed 2026-12-26 (deterministic grouping, ALDI link discovery, groups/products API and PWA)
- **Supersedes in part:** `docs/specs/2026-12-25-cheapchop-catalogue-design.md` — specifically the demand-driven canonical-item assumptions in sections 2 and 3 where they conflict.

## Why this pivot

The live catalogue answered a search for yoghurt with one unpriced canonical item, while the ALDI website shows a large yoghurt range. This exposed two limitations of the current design:

1. The canonical item list must be curated before products can appear; the catalogue currently tracks only 24 ingredients.
2. Discovery is narrow (five ALDI category URLs returning the first 30 tiles each), so most retailer products never enter the system even when they are publicly visible.

The original canonical-first design was chosen for a small, deliberate shopping list and conservative comparisons. For a broader “search groceries and see where they are cheapest” product, canonical-item management is too much of a bottleneck.

## Agreed direction

- **Retailer products are primary records.** Every discoverable product can be stored and searched without first creating a canonical item or mapping. Searching “yoghurt” should surface the yoghurt products ALDI actually sells.
- **Semantic grouping is an overlay on products**, not a prerequisite for ingestion. Groups describe comparable product concepts (for example plain Greek yoghurt), with categories/facets for browsing and search.
- **Group hierarchy and facets** provide exploration: e.g. `Dairy → Yoghurt → Greek yoghurt (plain)`, with attributes for brand, flavour, fat level, protein, organic/lactose-free and pack size.
- **Pack sizes stay separate products inside a group** and are compared using normalised unit price, preserving the existing unit-price model.
- **No canonical-item management gate.** Existing canonical items may become migrated/curated groups or be retired; users search products and groups, not a maintained seed list.

### Grouping and confidence

Mis-grouping can produce a false “cheapest equivalent”, so grouping carries provenance and confidence:

1. **GTIN/barcode** links identical products across retailers where available.
2. **Deterministic attributes** from title/category/brand/size: product type, variant/flavour, pack size.
3. **Semantic/LLM suggestions** propose groups and attributes where rules are insufficient.
4. **High-confidence memberships** are grouped and eligible for “cheapest equivalent” comparisons.
5. **Low-confidence candidates** are shown as “similar products” or pending, not as the cheapest equivalent.
6. **User corrections override** and are retained as explicit confirmed memberships/exclusions.

The grouping engine's exact model, provider/cost, and confidence thresholds are open decisions.

## Data model sketch (to refine in the design)

- **Retailer products** — existing `retailer_skus` can evolve into the main product record: retailer, external SKU, title, brand, size text, pack quantity/unit, category path, GTIN, product URL, image, attributes, active/last seen.
- **Product groups** — comparable-concept entities such as `greek-yoghurt-plain`, optionally hierarchical with parent groups/categories.
- **Group memberships** — product ↔ group with `confidence`, `source` (`gtin`/`rule`/`semantic`/`manual`), `primary`, active status, and audit timestamps.
- **Taxonomy/categories** — may remain a derived path/attribute initially rather than a full separate tree.
- **Existing `canonical_items` / `sku_matches`** — migrate toward curated or confirmed product groups, or replace them; API and PWA read models will need group/product endpoints and search.
- **Price storage tiering** — current prices for all discovered products; full observation history for watched/confirmed groups or change-only/retention-limited history for the rest. Exact policy is an open question.

## Ingestion pipeline direction

Separate three concerns that are currently mixed in one adapter run:

1. **Discovery (broad, low frequency)** — crawl retailer categories/subcategories/pagination to populate product inventory and latest prices, keeping raw snapshots for replay. No long price history required for unmapped/unwatched products.
2. **Refresh (narrow, frequent/adaptive)** — direct product pages for products we want to keep fresh; write observations/history and freshness. Existing scheduler rules stay: ALDI interval runs; Coles adaptive one-request ticks with persisted cooldowns and no challenge bypass.
3. **Grouping (derived)** — normalise and assign products to semantic groups with confidence; corrections are persisted. Grouping must not increase retailer request volume.

### Source realities and coverage

- **ALDI:** expanding beyond the first 30 category tiles requires discovering subcategories/pagination (or another permitted route). `/results` is robots-disallowed under the personal-use posture and is not assumed.
- **Coles:** broad catalogue discovery remains constrained by the JS challenge and robots rules. `/on-special` plus directly seeded product URLs and adaptive product refresh are the realistic current paths; there is no full-catalogue Coles feed.
- **Woolworths / IGA:** separate adapter/access work, not part of this initial pivot.
- “Full catalogue” therefore means **all products publicly discoverable under the project's rules and risk posture**, not every SKU from every retailer.

## Current deployed state (for context)

As of 2026-12-26 the deployed Oracle Always Free stack still runs the v1 canonical-first model: 24 canonical items, confirmed mappings in `config/mappings.yml`, and an adaptive scheduler for ingestion. No schema or API changes for semantic grouping have been made yet.

## First implementation pass (2026-12-26)

Chosen defaults now in code, schema migration `b4e8c2a1d9f0`:

- **Discovery:** `AldiAdapter` follows category links discovered on fetched category pages (`follow_links: true` in `config/sources.yml`) — same-aisle subcategories and `?page=N` pagination, bounded to 6 pages per category and 120 requests per run. No `/results` or search; still polite 1.5 s request spacing and no challenge bypass.
- **Coles full catalogue:** robots-allowed `/browse` category pages are server-rendered with `searchResults` results (48/page) and expose 22 top-level categories (~33,498 products → 709 pages). `config/sources.yml` lists those pages as `browse_paths`; `ColesAdapter` plans them as `browse` requests with `catalog_scope: coles:browse:all`. Page counts should be refreshed when the category tree changes. Coles `/search/` remains disabled and challenges still stop the attempt and trigger persisted cooldowns.
- **Cadence and sweeps:** Coles uses steady `min_spacing_minutes: 60` (~1 request/hour with the 5-minute cron), with no accelerated browse backfill after repeated live challenges. Unvisited pages in a running sweep take priority over due page refreshes; sweep max age is 90 days so a slow ~50–60-day sweep can finish. Browse pages refresh after 14 days; Coles freshness window is 21 days, so full-catalogue coverage is partial.
- **Removal lifecycle (implemented):** browse requests carry `catalog_scope`; a `CatalogSweep` and `catalog_sweep_pages` ledger records only complete successful sweeps. First complete sweep is the baseline; subsequent complete sweeps increment `catalog_sku_presence.missing_sweeps` for previously-seen SKUs absent across the scope. After `withdraw_after_missing_sweeps: 2`, the scheduler issues a direct `verify` product-page request: 404/410 marks the SKU `withdrawn` (deactivates group memberships and mappings), 200 reactivates/clears missing, blocked stays unresolved. Partial/blocked sweeps never mark absence. Mapped product 404/410 responses are also `not_found` outcomes and withdraw the SKU. Product lifecycle fields and `latest_sweep` are exposed in the API.
- **Schema:** `product_groups` (slug, name, category, default_unit, search_terms, attributes, source, active) and `product_group_memberships` (group, retailer SKU, base quantity/unit, confidence, source, primary/active, notes). `retailer_skus` remain primary; existing `canonical_items`/`sku_matches` are kept for backward compatibility.
- **Grouping engine (first pass):** deterministic rules over title, brand, ALDI category path and pack size (`catalogue/grouping.py`). Known product types with a category get confidence `0.80`; uncertain/fallback groups get `0.65`; confirmed canonical mappings create curated groups at `1.00` and preserve their members. Rebuild runs after every live ingestion/replay and via `cheapchop groups rebuild`; grouping makes no retailer requests.
- **Comparable threshold:** `COMPARABLE_CONFIDENCE = 0.75`. Members at/above threshold form `offers` and can be `cheapest`; members below are returned only in `similar` and never ranked as equivalent. Pack variants in a group compare by normalised unit price.
- **API/PWA:** `GET /v1/groups`, `GET /v1/groups/{slug}/prices`, `GET /v1/products` (search), enriched `GET /v1/products/{public_id}`; legacy `/v1/items` and `/v1/compare` remain (compare falls back to group offers). PWA catalogue lists groups with inline cheapest prices, searches retailer products live, and separates “Comparable offers” from “Similar products”.
- **History/freshness:** first pass writes observations/current prices as before for all ingested products; Coles uses a 21-day freshness window for the robots-allowed `/browse` crawl, and catalogue-tier offers older than 7 days are not used for cheapest comparisons. At ~1 request/hour, full-catalogue coverage is partial and mapped Coles SKUs are refreshed daily; fragile cooldown escalation avoids repeated 4h retries after a quick success. Narrower history retention/tiering is still open.

## Open questions remaining after first pass

- GTIN-based cross-retailer linking and semantic/LLM grouping assistance for types not covered by rules.
- Price-history policy/tiering for the broader catalogue (latest-only vs change-only vs retention windows) and whether to tier freshness beyond the 21-day Coles browse window.
- Group correction workflow/UI, hierarchy, and whether to retire legacy canonical item management entirely.
- Maintenance: ALDI scope-limited removal (currently only direct mapped 404/410 and Coles sweeps drive lifecycle), review of approximate-weight mappings.
- Dynamic regeneration of Coles `browse_paths` page counts when category sizes change (currently pinned in `sources.yml` from the 2026-12-26 `/browse` tree).
- Woolworths/IGA adapters.

## Original immediate next step (completed)

The bounded ALDI dairy/yoghurt exploration confirmed 30 tiles per page across subcategory and `?page=N` pages; that led directly to the first implementation pass above.

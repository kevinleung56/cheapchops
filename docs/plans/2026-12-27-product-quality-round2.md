# Product Quality Round 2 Implementation Plan

**Goal:** Address the follow-up audit findings: cold catalogue-query performance, residual grouping/unit fragmentation, specials variant flooding, food ungrouped gaps, recipe portion costs, search noise, and small PWA/ops polish.

## Workstreams

### A. Backend queries/API (`cheapchop/catalogue/queries.py`, `cheapchop/api/app.py`, `cheapchop/catalogue/recipes.py`, tests API/query/specials)
1. **Cold-query performance**: reduce repeated/expensive visibility computation in `_group_filter`/`group_category_counts`/`catalogue_summary`; target cold `list_groups_page(60)` < ~250 ms, category counts < ~100 ms, summary < ~400 ms.
2. **Search**: allow similar-only groups in explicit `q` search (ranked after comparable groups), rank member-match groups by number of matching members; keep default catalogue hiding non-comparable groups. Optionally add a response/metadata marker if useful.
3. **Specials variant collapse**: group same retailer + group_slug + price + regular price + discount bucket into one representative item with `variant_count`; apply before pagination and facets/counts; add field to SpecialView and API JSON. Existing API shape stays additive.
4. **Recipe portion cost**: parse recipe quantity strings (tbsp/tsp/cup/mL/L/g/kg/counts and pack/bag/loaf/wheel/punnet words) against offer pack/base quantities; return `portion_cost_cents` per ingredient and `estimated_portion_total_cents` per recipe; keep existing `estimated_total_cents` as pack cost. Add tests for oil tbsp, pack count fractions, full-pack units and unparseable fallback.

### B. Grouping (`cheapchop/catalogue/grouping.py`, `tests/test_grouping.py`)
1. Add explicit ice-cream/frozen-dessert and protein-shake/smoothie/beverage families with precedence so Brownies (L), Biscuits (L), Snack Bars (L) no longer capture ice cream/shakes.
2. Expand ungrouped food families: nuts/dried fruit, canned fruit/veg/legumes, soft drinks/lifestyle beverages, creams/flavoured milk/dairy blends, prawns/seafood, produce items (rockmelon, butternut pumpkin), tea/coffee/infusions, cereals/quinoa, pesto/condiments/international staples.
3. Reduce remaining unit-suffix duplication where safe (fix remaining token/unit artifacts, canonicalise explicit pack sizes; avoid breaking genuine produce unit comparisons or recipe slugs). Align `audit_groups` visibility counts with the default comparable-only listing rule as practical.

### C. PWA (`web/index.html`, `web/app.js`, `web/styles.css`, `web/sw.js`, `tests/test_web_app.py`)
1. Specials cards display `variant_count` when >1 (e.g., "N options at this price").
2. Recipe cards show both pack estimate and recipe-portion estimate when available, with explanatory copy.
3. Bump service worker shell cache version to `cheapchop-shell-v4` so updated assets replace offline caches; update tests.
4. Add tests for new copy/fields.

## Verification
- 3 isolated test databases; each workstream runs focused + full suite.
- Integrate, run full suite + JS checks, preview production DB copy before live rebuild, deploy, update README/AGENTS.

# Product Quality Improvements Plan

**Goal:** Fix the highest-impact grouping, search, specials, recipe and PWA UX issues found in the 2026-12-27 audit.

**Scope source:** Audit run on live production data and PWA views. No schema migration is required for these changes; grouping changes are rebuilt via `cheapchop groups rebuild` after deploy.

## Interfaces locked for parallel work

- `/v1/groups` response gains a top-level `summary` object:
  `{"listed_groups": int, "comparable_groups": int, "comparable_offers": int}`
  computed over the default listed catalogue. PWA uses it when present.
- Default catalogue (`/v1/groups` without explicit similar-only opt-in) excludes auto groups that have zero high-confidence (`>= 0.75`) comparable memberships. Category facets use the same gate.
- `ProductSummary` search no longer matches `category_path`, and ranks exact/name/brand matches ahead of fallback matches.
- Group search ranks name matches before slug/search-term/member-only matches.
- `/v1/specials` excludes promotion rows with no real discount and no promotion label (fixes 159 empty Coles rows).
- Recipe `estimated_total_cents` remains the API field name; PWA labels it as a full-pack estimate and explains the basis.

## Tasks

1. **Grouping precision & taxonomy** (`cheapchop/catalogue/grouping.py`, `tests/test_grouping.py`)
   - Fix head-noun false merges for Butter / Eggs / Cheese / Bread (e.g. Butter Chicken, Butter Beans, egg pasta, Kinder Surprise, Cheese Twisties, macaroni cheese, croissants, cake mixes).
   - Fix category inheritance for Ready Meals, Baking, Cake Decorating, Cakes And Cheesecakes, Protein Bars.
   - Reduce unit-suffix fragmentation: stop creating useless unit variants for non-food; improve high-impact grocery unit handling where deterministic.
   - Expand families for common ungrouped products (Milo, ready-meal/noodle bowls, ginger beer/kombucha, fries, lasagne sheets, mousses/puddings, etc.).
   - Add regression tests for all named examples.

2. **Backend catalogue/search/API** (`cheapchop/catalogue/queries.py`, `cheapchop/api/app.py`, `tests/test_api.py`, `tests/test_queries.py`, `tests/test_specials_recipes.py`)
   - Hide auto groups without comparable memberships from default catalogue and category facets; keep curated groups.
   - Add `catalogue_summary` and `summary` to `/v1/groups`.
   - Product search relevance + drop category_path matching; group search tiered relevance.
   - Specials: filter invalid Coles promotion rows with no discount and no label.
   - Keep all existing endpoint contracts and tests passing.

3. **PWA UX** (`web/index.html`, `web/app.js`, `web/styles.css`, `tests/test_web_app.py`)
   - Hero stats use API `summary`: accurate listed/comparable groups and comparable-offer total.
   - Category order: Produce, Protein, Dairy, Bakery, Pantry, then other/unknown (Other last); label “Other”.
   - Specials copy reflects available retailers (no claim that ALDI specials are ingested); keep filters/layout.
   - Recipes: relabel estimated total as full-pack estimate (e.g. “Packs est.”) and clarify basis near ingredients.
   - Data view: rename “Latest successful checks” to “Source status”.
   - Watchlist: replace `window.prompt` interaction with an inline/modal dialog and request notification permission when a watch is saved (graceful fallback).
   - Keep mobile/desktop layout, accessibility and offline/auth behaviour intact.

4. **Source investigation** (read-only)
   - Check raw snapshots/adapters for obtainable GTINs, missing IGA images, and ALDI promotion markers. Report follow-up changes rather than guessing.

## Verification

- Each task uses its own `TEST_DATABASE_URL` database to avoid parallel test interference.
- Full suite: `.venv/bin/python -m pytest -q`; web checks: `node --check web/app.js && node --check web/sw.js`.
- Production grouping rebuild previewed/validated before/after on live DB; deploy after tests pass.

# Group Sheet Offer UX Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans or superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the long full-card offer list in a product group sheet with a sticky search/filter toolbar, compact windowed rows, a restrained top-picks block and collapsed similar products.

**Architecture:** All changes are in the PWA (`web/app.js`, `web/styles.css`, `web/sw.js`) plus tests/docs. Filtering, sorting, top picks and windowing are pure helper functions in `app.js` near the existing pack/unit helpers so they can be Node-tested. State lives in the existing `state` object; dialog input/change events update state and re-render while preserving scroll.

**Tech Stack:** Plain ES2020 browser JS, CSS, service worker, pytest static contracts + Node helper tests.

**Spec:** `docs/specs/2026-12-27-group-sheet-ux-design.md`

## Global Constraints

- No build step; no external dependencies/network assets.
- Existing API response stays unchanged; filtering/windowing is client-side.
- Keep event delegation (`data-action`) patterns and escape all dynamic HTML via `esc`.
- Service worker shell cache becomes `cheapchop-shell-v5`.
- Run `node --check web/app.js && node --check web/sw.js`, full pytest suite, and JS helper tests before deploy.

## Review Focus

- Large groups with 500 offers and no filters: only 12 rows rendered initially, best pick shown once, sticky toolbar stays usable.
- Groups with only similar offers (e.g. 122 similar, 0 comparable): toolbar/similar toggle still work; no misleading top pick.
- Search/brand/variant terms with multiple tokens and special characters: all tokens must match; escaping safe.
- Switching variant/group or reopening dialog resets filters, sort, limits and collapsed similar state.
- Small groups (<8 fresh comparable offers) or active filters/sort: top picks hidden and no duplicate best block.

---

### Task 1: Pure offer-sheet helpers

**Files:**
- Modify: `web/app.js` (move shared constants/comparators/variantValues into helper section; add pure helpers)
- Test: `tests/test_web_app.py`

**Interfaces:**
- Produces: `offerMatchesSheetFilters(offer, filters)`, `sheetStoreCounts(offers, filters)`, `sheetVariantFacets(offers, filters)`, `sortSheetOffers(offers, sortMode)`, `sheetTopPicks(offers, filters, sortMode)`, `windowOffers(offers, limit)`, constants `OFFER_INITIAL_LIMIT=12`, `OFFER_PAGE_STEP=25`, `OFFER_TOP_PICKS_MIN=8`, `OFFER_SORT_LABELS`.
- `filters` shape: `{ query: string, store: string ("all" or retailer id), variantFilters: Record<string,string> }`.
- `sheetTopPicks` returns `{ visible, best, byStore, total }`.

- [ ] **Step 1: Write failing Node helper test** in `tests/test_web_app.py` for filtering (query tokens/brand/variant/size), store counts, facet grouping/counts, sorting unit/pack/store with stale last, top-picks visibility thresholds/active controls/best & per-store picks, and windowOffers slice/total/hasMore.
- [ ] **Step 2: Run test and verify it fails** because helpers are missing.
- [ ] **Step 3: Implement pure helpers** in the extracted helper section of `web/app.js`, moving `isFreshOffer`, `isComparableOffer`, `compareOffers`, `comparePackOffers`, `freshnessLabel`, `retailerRank`, `variantValues` and constants there so the section is self-contained with a small test prelude for `titleCase`/`retailerName` if needed.
- [ ] **Step 4: Run helper test and related web tests**; ensure pass.
- [ ] **Step 5: Commit** helper + test.

### Task 2: Sheet toolbar, compact rows, top picks, chunking, similar toggle

**Files:**
- Modify: `web/app.js` (state, `offersMarkup`, `offerCardMarkup`, handlers, reset/scroll preservation)
- Modify: `web/styles.css` (sticky toolbar/chips, top picks + store strip, compact rows, chunk button, similar block, responsive)
- Modify: `web/sw.js` (`cheapchop-shell-v5`)
- Test: `tests/test_web_app.py`

**Interfaces:**
- Consumes Task 1 helpers.
- Actions: `filter-offer-store`, `clear-offer-filters`, `show-more-offers`, `toggle-similar`, `show-more-similar`; existing `filter-variant` updated to reset limits.
- Inputs: `[data-offer-search]`, `[data-offer-sort]`.

- [ ] **Step 1: Write failing static contract test** covering required markup/actions/state/CSS hooks and shell v5; update old `offerCardMarkup`/`selectUnitVariant` assertions as needed.
- [ ] **Step 2: Implement state + reset + scroll preservation** and `offersMarkup`/`offerCardMarkup` markup per spec; wire click + input/change handlers.
- [ ] **Step 3: Add CSS** for sticky toolbar, chips, top picks/store strip, compact rows, show-more, similar block, mobile responsive.
- [ ] **Step 4: Bump SW cache** to `cheapchop-shell-v5` and update existing test assertion/docs references.
- [ ] **Step 5: Run node checks + full pytest suite**; verify all pass.
- [ ] **Step 6: Commit** UI + tests.

### Task 3: Docs, deploy, live verification

**Files:**
- Modify: `README.md`, `AGENTS.md`

- [ ] **Step 1: Update docs** for group sheet UX, shell version v5, test count.
- [ ] **Step 2: Build and deploy** to prod VM after a fresh backup; recreate API.
- [ ] **Step 3: Verify live assets** (`app.js` contains toolbar helpers, `sw.js` v5), API health/logs, and clean up.
- [ ] **Step 4: Commit docs** and push.

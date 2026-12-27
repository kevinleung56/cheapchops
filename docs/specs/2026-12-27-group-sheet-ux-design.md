# Group sheet offer UX design

## Intent

Large product families (Chocolate: 500 offers, Confectionery: 300, Biscuits: 262) currently render every offer as a full card in one modal scroll, requiring dozens of screens and a ~637 KB response. Shoppers need the best relevant offers immediately and a way to narrow the list without scanning hundreds of cards.

## Goals

- Show the best fresh comparable offer immediately for large, unfiltered groups.
- Let shoppers narrow offers by in-sheet search, store, variant and sort.
- Replace full offer cards with compact ranked rows that keep the essential details: store, name, pack size, price, unit price, promo/freshness/confidence badges, provenance and external link.
- Render offers in chunks (12 initially, then "Show 25 more") while keeping scroll position.
- Collapse similar-only products behind a toggle; never mix them into comparable rankings.
- Keep the existing API response and filter client-side for instant filtering without extra backend complexity.

## Non-goals

- Server-side pagination/filtering of `/v1/groups/{slug}/prices`.
- Splitting broad product families (separate taxonomy work).
- Changing catalogue cards, specials or recipes.

## UX decisions

### Sticky toolbar

Inside the item sheet, directly under the header and sticky while scrolling:

- Search input matching name, brand, pack size, promotion label and variant values (all tokens must match).
- Sort select: Unit price (default), Pack price, Store.
- Store chips with counts (All stores + each store present).
- Variant facet chips with counts, grouped by facet with a small facet label; active chip is dark and `aria-pressed="true"`.
- "Clear filters" when a search, store or variant filter is active.

### Top picks

Shown only when **no** search/store/variant filter is active, sort is Unit price, and there are at least 8 fresh comparable offers:

- One highlighted **best overall** row (cheapest fresh comparable offer by unit price).
- A thin **Cheapest by store** strip showing the cheapest fresh comparable unit price for each store, hidden when fewer than two stores have offers.

### Offer rows

- Compact two/three-line row: store + checked time, product name + pack/brand, badges/chips, price + unit price on the right, small provenance/footnote and external "View at store" link.
- Do **not** show a "Fresh" pill on normal rows; show freshness pill only for stale/expired/unavailable. Keep promo, multibuy, catalogue-snapshot, similar-confidence and best badges.
- Drop product thumbnails from dense rows (many IGA items lack images); top pick is also a compact row.

### Chunking

- Render first 12 matching offers, then a "Show 25 more offers" button with "Showing X → Y of Z".
- Similar products render only when toggled open, then in chunks of 12 with "Show 25 more similar products".
- Search/filter/sort changes reset both limits to 12; "Show more" preserves scroll position.

### State and resets

Add sheet state: `offerSearch`, `offerStore`, `offerSort`, `offerLimit`, `similarLimit`, `similarOpen`. Reset all sheet filters/limits when opening a different group, switching a unit variant, or reopening a closed dialog.

## Constraints

- PWA is plain HTML/CSS/JS with no build step.
- Keep existing catalogue/specials/recipes behaviour and keyboard/accessibility semantics.
- Bump service worker shell cache to `cheapchop-shell-v5` so installed clients pick up the new assets.
- No backend API changes for this pass.

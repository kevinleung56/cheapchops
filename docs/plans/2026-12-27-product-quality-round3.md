# Product Quality Round 3 Plan

**Goal:** Continue improving shopper usefulness: grouping accuracy/coverage, catalogue/backend speed and simplicity, and clearer pack-size presentation.

## Workstreams

### A. Grouping (`cheapchop/catalogue/grouping.py`, `tests/test_grouping.py`)
- Fix precedence: Milo/KitKat/chocolate/snack bars vs Malted Drink; cereal products vs malted drink; ensure ice-cream/plant milk/shake fixes remain.
- Fix category/family anomalies (Cookie each category dairy, Tea each bakery, Coffee L pantry/dairy, etc.).
- Expand ungrouped food families: cous cous, stock/broth, spreads/butter blends, fetta alias, custard, shortbread/crispbread/pretzels, snack multipacks, seafood (baby octopus, prawns), produce (apricots, papaya, baby leaf blend), tomato paste, capers, lychees, baked/canned beans, seaweed, snack mixes, health/probiotic/electrolyte drinks, alcohol-free beer.
- Reduce safe unit-suffix artifacts without breaking recipe slugs or genuine produce comparisons.

### B. Backend performance/search (`queries.py`, `api/app.py`, migrations if justified)
- Cache/share `build_group_scope` across requests; evaluate/optimize scope + group summary cold latency and add indexes only if measured helpful.
- Improve group search ranking/noise (e.g. why `chicken` puts Cashew third; token-level search_terms match, member match weighting).
- Keep API contracts additive and tests green.

### C. PWA shopper clarity (`web/`, `tests/test_web_app.py`)
- Display human pack size (`pack_quantity` + `pack_unit`) when `size_text` is missing/generic (`Each`) in product results, offer cards, specials, and recipe rows; fallback cleanly.
- Add tests; keep JS syntax and mobile layout.

### D. Adapter/ops (lead)
- IGA `size_text` fallback from parsed pack quantity/unit when source says generic Each (improves duplicate-looking Pepsi/Voss/etc while preserving tests).
- Production preview + performance validation, deploy and docs update.

# Grouping quality guardrails + materialized group serving snapshot — 2026-12-29

## Goal

Fix the highest-impact grouping quality failures found in the live audit, then
replace the hot-path group-list query/cache stack with a worker-built,
versioned serving snapshot that the API loads and hot-swaps in memory.

## Grouping quality audit (before)

- 36,418 active products, 33,786 grouped (92.8%); 1,389 active groups.
- Pet/liquor/non-food products were entering comparable grocery groups:
  - 453 pet memberships in 43 non-pet grocery groups, all at confidence 0.80
    (e.g. Tuna 40/47 cat food; Chicken 107/301; Beef 49/186; Rice 47/335).
  - 1,557 non-food/pet memberships across 162 food groups excluding Liquorland
    (1,487 comparable-confidence), e.g. Cream 86/127 health/beauty/skin care,
    Cooking Oil 47/124, Apples (L) 22, Desiccated Coconut (L) 31, Honey (each) 21.
  - Cause: category path checks missed `&` vs `and` (`Health & Beauty`), pet
    path roots, and leaf fallback/group slug reuse let low-confidence
    non-grocery families merge into comparable food families.
- Keyword-wide ingredient matching pulled prepared meals into raw-ingredient
  families (e.g. curry/rice meals, canned tuna pasta into Rice/Pasta; pasta
  flour into Pasta).
- 299 active `other` auto groups had no comparable offers; 2,632 products were
  ungrouped (many non-food/liquor, plus 293 food-ish misses).

## Classifier guardrails (commits `457fc70`, `d184646`)

- Normalise category paths (`&` -> `and`, collapsed whitespace) and detect
  hard non-food domains: pet, health & beauty, skin/hair/dental care, household,
  cleaning/laundry, home & garden, liquorland, etc.
- Pet paths/title cues return `None` — pet products stay searchable but never
  enter grocery groups or comparisons.
- Non-food paths force category `other` + low confidence; low-confidence/other
  families are isolated from comparable grocery groups in `_GroupBuilder.resolve`
  (never merge/category-clobber an existing food group via slug collision).
- Non-food title phrases/words (face/hand cream, rose hip oil, shampoo,
  moisturiser, air freshener, tea towels via path, etc.) stop mislabeled
  personal-care items becoming comparable food families.
- Explicit food families occasionally shelved in health aisles remain
  comparable via exact leaf-name exceptions (`Protein Bars`, `Snack Bars`,
  `Tea`/`Tea Bags`, `Sports Nutrition`, `Coffee`, etc.). Exact matching avoids
  false merges such as `Home & Garden > Tea Towels & Aprons` into `Tea`.
- Prepared-dish guards: pasta matching requires the head noun to be a pasta
  shape; ready/frozen/convenience meal paths, soups, canned seafood dishes and
  herbs/spices/seasoning are routed away from raw Rice/Pasta families (e.g.
  Thai curry & rice -> ready-meals, La Zuppa soup -> soup, tuna & pasta ->
  canned-seafood, pasta flour -> flour).

## Live rebuild result

`cheapchop groups rebuild` on production (261s, nice 19):

- Active groups: **1,296** (12 curated + 1,284 auto) vs 1,389 before.
- Listed groups: **764** (587 family cards) vs 871 (657 cards) before.
- Grouped active products: **32,242**; comparable memberships **23,396**
  (auto 0.80 23,381 + canonical 15); low-confidence memberships 8,846.
- Pet/non-food contamination in comparable non-`other` groups: **0** after
  fixing the Tea Towels exception (was 453 pet + ~1,500 non-food).
- Worst affected groups now: Chicken 194 (was 301), Beef 137 (was 186),
  Rice 213 (was 335), Pasta 314 (was 350), Tuna 7 (was 47), Cream 41 (was
  127), Cooking Oil 77 (was 124), Soft Drink 356 (was 422), Apples 24.
- Curated/health-aisle products such as protein bars, tea and sports nutrition
  remain comparable.

## Materialized group serving snapshot (commits `b51d8fe`, `67129b2`)

- New `cheapchop.catalogue.serving` builds a versioned JSON snapshot with:
  - one pre-rendered API card per active group (`offer_count`,
    `fresh_offer_count`, `similar_count`, `comparable`, cheapest offer,
    category/source/search metadata);
  - per-group active-member search texts for query matching without SQL;
  - `version` and `built_at` metadata.
- Snapshot builder is invoked by the worker every 10 minutes (minute offset
  `:03/:13/:23/:33/:43/:53 UTC`) as a forked, nice-19 child job, written
  atomically to `/data/cache/groups-serving.v1.json`.
- API startup loads the persisted snapshot; a lightweight watcher thread checks
  file mtime every 250ms and hot-swaps the in-memory snapshot generation
  without blocking request handling or running DB snapshot builds in-process.
- `/v1/groups` now serves all q/category/collapse/limit/offset requests purely
  from the in-memory snapshot (ranking, categories, summary and pagination in
  Python). Removed group scope/base SWR caches, per-key category/summary
  caches, default group response persistence/warm job, and `cached_group_scope`.
- Shared API JSON serializers moved to `cheapchop/api/serializers.py`.
- Snapshot build measured ~9.6s on the production micro VM (base 1.1s,
  summaries 6.1s, member query 0.9s, payload 0.6s), which is why generation runs
  in the worker child rather than the API process. API request handling only
  does a file mtime stat/hot-swap and in-memory filtering.

## Verification

- Offline tests: 373 collected; same 11 pre-existing date-sensitive failures.
  New tests cover pet/non-food/prepared-dish guardrails, cross-domain isolation,
  snapshot persistence, search/query parity, hot-swap reload, and worker
  snapshot scheduling.
- Live classifier audit (post rebuild / Tea Towel fix): 1,296 active groups,
  764 listed / 587 family cards, 32,242 active memberships, 23,393
  comparable-confidence memberships, **0 pet/non-food contaminated comparable
  memberships**.
- Live materialized serving:
  - Worker scheduled snapshot job built `version=1 rows=1296` in 14.6s
    (`groups snapshot built version=1 rows=1296`), output
    `/data/cache/groups-serving.v1.json` 3.7MB.
  - API startup loaded the persisted snapshot directly (no in-process rebuild).
  - Internal group queries after response memoization: default **3.0ms**,
    search **2.2ms**, category **2.5ms** (first/cold calls 163–209ms on the
    micro VM; pure local function 6.5ms default / 14.6ms search).
  - Public group TTFB through Cloudflare Tunnel ~0.12–0.39s; health 200.
  - Hot-swap watcher covered by test (`test_groups_snapshot_hot_swaps_when_version_changes`)
    and API mtime reload confirmed from worker-published file update.
  - Worker snapshot runs as a nice-19 forked child so the API process only does
    file stat / JSON hot-swap and memory filtering.

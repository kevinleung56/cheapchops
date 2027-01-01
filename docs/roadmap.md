# cheapchop roadmap

- **Status:** Proposed — 2027-01-01; updated after the first implementation batch (items 6–8, 10, 11 core, 13 stage 1, 14 partial/done — see section notes; local only, not pushed or deployed).
- **Baseline:** current state recorded in `AGENTS.md` (latest update 2027-01-01; production provider check 19:03 AEDT; Woolworths merged locally, not pushed or deployed). Verify live numbers before relying on them.
- **Scope:** the personal, non-commercial Australian grocery price catalogue and PWA in this repository.

Horizons are sequence, not dates: finish a horizon (or the items that unblock the next one) before pulling work forward. Anything that touches production or spends money needs the user's approval first. Each item states why it matters, the scope, and what "done" looks like.

## Where cheapchop is today

- **Catalogue core is live and product-first.** About 36,900 current retailer SKUs (36,846 fresh at the 2027-01-01 19:03 AEDT production check) across ALDI, Coles, IGA Shop Online and manual YAML entries; Woolworths integration (NSW storefront GraphQL) is merged locally but not pushed or deployed.
- **Grouping works deterministically.** 1,296 active groups (12 curated, 1,284 auto), 764 listed groups / 587 family cards, 23,393 comparable memberships, and 0 pet/non-food contaminated comparable memberships after the 2026-12-29 guardrail pass. Unknown products stay searchable but ungrouped; low-confidence members are `similar` only.
- **Serving is fast and precomputed.** `/v1/groups` is served from a worker-built snapshot rebuilt every 10 minutes and hot-swapped into the API; warm internal group queries are 2–3 ms and public group TTFB is about 0.12–0.39 s. Other reads use SWR pre-serialized caches.
- **Ingestion is scheduled in a forked worker.** Tick every 5 minutes; Coles GraphQL catalogue daily (15:13 UTC) and price batches of 350 IDs every 15 minutes (minutes 7/22/37/52, about 18 h full cycle against a 48 h freshness window); ALDI every 4 h; IGA sweep up to 5 pages per tick (about 1.7 h for 100 pages); Woolworths full NSW catalogue every 6 h (UTC :41, once deployed); group snapshot every 10 minutes. `main` is far ahead of `origin/main` (98 commits at time of writing); recent Coles `blocked_hint` fix and Woolworths integration are not pushed.
- **PWA covers catalogue, specials, recipes, list/plan, local watches, product history and data/source health.** Lists and watches live only in browser `localStorage`. Server-side price-target delivery, favourites, `/v1/runs`, 30-day stats and equivalents history are deferred (see `README.md`).
- **Operations are single-VM.** Oracle Cloud Always Free AMD micro (`cheapchop-amd`; A1 2 OCPU/12 GB is out of capacity), Cloudflare Tunnel to `shop.kevinleung.me`, local Postgres dumps with an unconfigured optional rsync target, no off-host backup, no alert channel.
- **Test baseline has known noise.** 414 collected offline tests, with 12 pre-existing date-sensitive failures caused by fixtures hard-coding a December 2026 "now".

## Guardrails (apply to every item)

- Personal, non-commercial posture: no public redistribution, paid API plans, credits or billing unless the user deliberately changes posture and gets licensed/official data.
- Access boundaries stay: robots-allowed/public paths only, no login or paywall bypass, no CAPTCHA/human-verification solving or solver services, no proxies or managed unblockers, no Coles `/search/` or ALDI `/results`, polite volume. A blocked run fails safe and cools down.
- Trust over coverage: mis-grouped offers must never appear as comparable "cheapest equivalents". Confidence (`>= 0.75`), provenance, freshness and `is_comparable` rules stay explicit.
- Keep the stack lean: Python 3.12, FastAPI, PostgreSQL 16, plain no-build PWA. No queues, search clusters, microservices or extra stateful services without a measured need.
- Do not deploy or change production without user approval; never commit secrets, raw snapshots, cookies or personal paths.

## Roadmap at a glance

| Horizon | Theme | Outcome | Items |
| --- | --- | --- | --- |
| **Now** | Make the live system dependable | Green builds, recoverable data, failures that announce themselves | 1–5 |
| **Next** | Catalogue trust and coverage | Fewer grouping errors and blind spots, clear data lifecycle | 6–10 |
| **Later** | Shopper value and reach | Answers "is this a good price?", works across devices, handles real shopping trips | 11–15 |

## Now — make the live system dependable

### 1. Restore a green, deterministic test baseline

- **Why:** 12 date-sensitive failures predate every change. They hide regressions and will multiply as wall-clock time moves further from the fixtures' December 2026 dates.
- **Scope:** introduce one injectable/frozen clock for fixtures and freshness-sensitive services; fix affected tests; confirm the full suite against PostgreSQL 16 locally and in CI.
- **Done when:** `.venv/bin/pytest -q` passes completely on a clean database and in CI, with no test depending on the real current date.

### 2. Push, record and verify what is live

- **Why:** `main` is far ahead of `origin/main` (98 commits at time of writing); recent Coles blocked-hint handling, Woolworths integration and docs are local only. The public repo is also the off-site copy of the code and CI history.
- **Scope:** push reviewed commits; get CI green; record the running commit and image digest in `AGENTS.md`; verify whether the blocked-hint precedence fix is deployed and deploy it with user approval if not.
- **Done when:** `origin/main` matches local, CI is green, `AGENTS.md` names the live commit/image, and a post-deploy smoke check covers `/health`, `/v1/groups` and `/v1/sources`.

### 3. Off-host backup and a restore drill

- **Why:** Postgres dumps and raw snapshots exist only on the same VM. `scripts/backup.sh` has an optional `CHEAPCHOP_BACKUP_RSYNC` target that is not configured, and a dump has never been restore-tested.
- **Scope:** pick an off-host destination (object storage or rsync host); back up the Postgres dump, `/data/raw` and `/data/state` (cookie jar + GraphQL runtime config; `/data/cache` is regenerable); define retention; restore into a fresh Postgres and data volume and boot API/worker from it; add a stale-backup check.
- **Done when:** the restore drill is documented and verified end-to-end, backups land off-host, and an alert fires when the newest dump is older than the agreed threshold.

### 4. Alerting for silent failure

- **Why:** source blocks/cooldowns, stale freshness windows, failed worker children, missed snapshot rebuilds and missed backups are only visible if someone opens the Data view. A silent Coles block would quietly age out most of the catalogue.
- **Scope:** one minimal, env-configured alert transport (webhook, Telegram or email; off by default in tests); trigger on source `blocked`/`failed`, no successful run inside a source's freshness window, worker or snapshot staleness, backup staleness and worker child crashes; include current freshness summary and next retry time.
- **Done when:** a test alert and one live event are delivered, and the failure modes above are covered by tests.

### 5. Source resilience runbook and fallback verification

- **Why:** Coles' GraphQL gateway is undocumented and was challenged on 2026-12-29 (533 s bootstrap run, cooldown until 19:46 AEDT). Runtime key rotation needs a fresh page snapshot, and retailer pages change. Recovery knowledge currently lives in `AGENTS.md` prose.
- **Scope:** write per-source recovery steps (challenge, blocked cooldown, runtime-config loss, schema change, freshness breach); test the cookie-bootstrap path; confirm cooldown skip prevents repeated requests; confirm stale offers age out and manual entries remain the fallback; set freshness SLOs per source (Coles 48 h, ALDI 8 h, IGA 18 h).
- **Done when:** the runbook is in `docs/` and a recovery drill (or tabletop check against live health) is recorded; blocked outcomes are classified correctly and covered by tests.

## Next — catalogue trust and coverage

### 6. Grouping quality programme: measure, clean up, optional semantic assist — first pass done locally

- **Why:** the deterministic classifier is clean on pet/non-food contamination, but large families remain fragmented (Rice 213, Pasta 314, Soft Drink 356, Chicken 194) and unknown products stay ungrouped. Semantic/LLM assistance from the 2026-12-26 direction is still unbuilt, and GTIN cross-retailer coverage is partial.
- **Scope:** track `groups audit` metrics as a dashboard/dated baseline; add an offline regression corpus of product titles to expected family/confidence; clean up the largest residual families; optionally add a suggestions-only semantic/LLM layer with provenance and a cost cap — suggestions stay `similar`/review and never auto-become comparable memberships; extract barcodes wherever retailers expose them and grow `gtin-*` exact groups.
- **Done when:** before/after metrics are recorded, the regression corpus passes, pet/non-food comparable contamination stays 0, and any semantic layer ships as review-only with tests.
- **First pass (2027-01-01):** `groups audit` now reports curated/comparable counts, `ungrouped_by_retailer`, `merged_groups` and `largest_groups`; GTINs normalise to digits and share exact groups across formats; a milk-vs-cream guard fixes “Milk Full Cream”; regression corpus added (`tests/test_grouping_regression_corpus.py`). Residual rule clean-up across live Woolworths data and optional semantic/LLM suggestions remain open.

### 7. Group correction workflow and hierarchy — done locally (CLI-first scope)

- **Why:** corrections exist only through `groups assign`, `groups unassign` and `groups merge`; audit findings have no review loop, and the direction's group hierarchy (`Dairy → Yoghurt → Greek yoghurt`) is unrealised.
- **Scope:** make misgroupings discoverable from audit and reviewable in a repeatable flow (CLI-first is fine; add a PWA correction action only if the CLI flow proves insufficient); expose correction provenance; add derived category hierarchy/facets to the snapshot and API; keep manual/exclusion overrides surviving rebuilds.
- **Done when:** an operator can find, review and resolve a misgrouping end-to-end, hierarchy appears in API/snapshot, and override durability has tests.
- **First pass (2027-01-01):** CLI-first review loop `cheapchop groups review [--json]` plus written review hints; existing `groups assign/unassign/merge` retained; derived category → family hierarchy at `GET /v1/groups/hierarchy` from the serving snapshot; audit metrics added. PWA correction UI intentionally not built (requires auth/write surface).

### 8. Retire or explicitly freeze the legacy canonical layer — retired locally (not deployed)

- **Why:** `/v1/items`, `/v1/items/{slug}/prices`, `/v1/compare`, `canonical_items`, `sku_matches`, `config/seed/canonical_items.yml`, `mappings.yml` and the mapping CLI remain from the v1 canonical model. Curated groups and the product-first model cover the same ground, leaving two parallel concepts to maintain and document.
- **Scope:** make an explicit call — migrate remaining canonical items and mappings to curated groups/recipes and deprecate the legacy endpoints/tables with a transition period, or freeze them and label them legacy-only. Update seeds, CLI, README, API table and tests either way.
- **Done when:** the decision is recorded in a spec, and the code, docs and API agree with no ambiguous half-supported path left.
- **Done 2027-01-01 (chosen: retire fully):** canonical mappings migrated into `config/seed/curated_groups.yml` (12 curated groups, 15 memberships) loaded by `seed load`; migration `20270101a1b2` converts canonical memberships to `curated`, backfills and drops `canonical_items`/`sku_matches`; legacy CLI/API/config/code removed; PWA planner moved to `/v1/groups/{slug}/prices`; docs/tests updated. Not yet applied/deployed.

### 9. Broader store and retailer coverage, within access rules

- **Why:** Woolworths integration is merged locally (not yet pushed/deployed); IGA is still pinned to Locali by Romeo's IGA (store 82212), ALDI lacks scope-based removal/reconciliation, and approximate-weight mappings still need review.
- **Scope:** deploy and verify Woolworths after approval; evaluate one or two additional IGA stores/locations or clearly document the single-store limitation; add scope-limited ALDI removal so absent products can leave comparable inventory; review approximate-weight mappings (e.g. Kent pumpkin, yellow nectarines).
- **Done when:** each source added has adapter tests, lifecycle/sweep handling, freshness config and documented posture; anything unreachable under the posture is recorded as explicitly out of scope.

### 10. Freshness and history policy review — decided 2027-01-01

- **Why:** freshness tiers, the 7-day catalogue comparison cap and 6-month/30-day retention are implemented, but the long-tail history policy (full history vs latest/change-only for non-watched catalogue offers) was still open and the database will keep growing.
- **Decision (2027-01-01):** keep price observations for the last **6 months** for every SKU/tier (no lighter long-tail tier for now), and keep the existing freshness windows (Coles 48 h, ALDI 8 h, IGA 18 h, Woolworths 18 h, 7-day catalogue comparison cap). This matches the existing defaults: `maintenance prune --observation-months 6 --raw-days 30` (`cheapchop/cli.py` and `cheapchop/maintenance.py`).
- **Remaining follow-up:** measure live observation/table growth and prune runtime before revisiting; price intelligence (item 11) builds on this 6-month window.
- **Done when:** decision recorded (done); resize/rollup revisited only if measured growth or cost requires it.

## Later — shopper value and reach

### 11. Price intelligence ("is this a good price?") — core done locally

- **Why:** six months of observations are retained but only exposed as a per-product sparkline. Shoppers need 30-day low/high/average, typical price and honest discount signals; deferred 30-day stats and equivalents history are the natural next API additions.
- **Scope:** aggregate stats from observations for groups/products (and equivalents history); surface "lowest in 30 days", "typical price" and verified discount badges in the PWA; add a biggest-real-savings report; no price forecasting in this horizon.
- **Done when:** stats endpoints are tested against fixtures, PWA badges use clear thresholds, and reads stay within the cached materialized path without hurting latency budgets.
- **First pass (2027-01-01):** compute-on-read `stats_30d` on product detail/history and group-sheet (top-level unit stats + per-offer pack stats), daily-low dedupe, unavailable excluded, PWA badges/rows on group sheet and product detail; tested. Biggest-real-savings report and equivalents history remain open.

### 12. Server-side lists, watches and alert delivery

- **Why:** lists and watches are per-browser `localStorage`; server-side price-target delivery and favourites are deferred. Switching devices loses them, and alerts only appear while the app is open.
- **Scope:** choose the smallest identity model that fits the personal app (device pairing or magic link rather than full accounts, unless sharing expands); store lists/watches server-side; have the worker evaluate fresh offers after price refreshes/snapshots and send an email, Telegram or web-push digest; support sync and unsubscribe/manage; keep writes authenticated.
- **Done when:** a watch created in the PWA survives a device change and fires once against a test price match, management/unsubscribe works, and no public write path exists without auth.

### 13. Meal planning and basket optimisation — stage 1 done locally

- **Why:** recipes (one per shop, seeded) and the list planner exist, but `compare` ignores multibuy savings, recipes are static, and "what can I cook from what's on special" is not answered.
- **Scope:** multibuy-aware plan/comparison where a promotion genuinely lowers cost; regenerate recipes from live specials with dietary/seasonal tags; ingredient swaps when an ingredient is missing or stale; a "use what's on special" view; preserve pack-total vs portion-cost honesty.
- **Done when:** at least one plan path accounts for multibuy savings with tests, regenerated recipes are grounded in live grouped offers, and portion vs pack totals remain correct.
- **Stage 1 done 2027-01-01:** list storage v2 with per-item quantities (v1 migration), accessible quantity steppers, quantity-aware multibuy bundle pricing across one/two/split plans with explicit bundle conditions, planner reads `/v1/groups/{slug}/prices` directly; PWA tests added. Stages 2–3 (specials-led recipe regeneration/swaps) remain open.

### 14. PWA and API polish — done locally (a–e)

- **Why:** the PWA is solid but some useful paths are missing or deferred: `/v1/runs`, GTIN/barcode lookup, shareable links, offline writes, accessibility polish.
- **Scope:** barcode lookup from `/v1/products` search; shareable group/special/product deep links; offline-resilient list edits; accessibility and mobile pass; `/v1/runs` and OpenAPI examples; keep the no-build, cached-asset shell constraint.
- **Done when:** each small item ships with its offline asset/JS check and an accessibility check.
- **Done locally 2027-01-01:** `/v1/runs` + PWA Data recent-runs table; exact normalised-GTIN product search; share buttons + URL-encoded catalogue/specials filter state; offline-safe list quantity edits and accessibility labels; OpenAPI response examples for main endpoints. Shell cache bumped to `cheapchop-shell-v11`.

### 15. Hosting resilience and portability

- **Why:** production is one Oracle Always Free AMD micro; OCI A1 capacity has been unavailable; all state is on one VM; fallback hosts were researched in `docs/hosting-options.md`.
- **Scope:** periodically check OCI A1 capacity and migrate if available; keep the Compose stack portable; verify a rebuild-from-backup on an alternate host using the item 3 drill; log the decision if staying on the micro.
- **Done when:** A1 migration is done or the decision is recorded, and an alternate-host restore is documented and tested.

## Non-goals and anti-goals (unless the posture changes)

- Public/commercial redistribution, paid API plans/credits/billing, or multi-tenant SaaS.
- Any access work that bypasses logins/paywalls, solves CAPTCHAs or human verification, uses proxies/managed unblockers, or exceeds personal-use polite volume.
- Real-time stock or checkout integration; price forecasting (history and stats come first).
- Replacing PostgreSQL or the single codebase with queues, search clusters or microservices without a measured need.
- Accounts or notifications as a prerequisite for core catalogue trust.
- Letting low-confidence or unreviewed matches count as comparable products.

## Decision backlog (needs user input before starting)

| Decision | Affects | Suggested default |
| --- | --- | --- |
| Stay strictly personal or share with a wider private group? | 12, 8, legal/licensing posture | Strictly personal until asked otherwise |
| Off-host backup destination | 3 | Any configured rsync target or object storage; verify with restore drill |
| Alert channel | 4 | Env-configured webhook/Telegram; disabled by default |
| History tiering for long-tail catalogue offers | 10, 11 | **Decided 2027-01-01:** keep last 6 months for all; no lighter tier for now |
| Legacy canonical layer: retire or freeze? | 8 | **Decided 2027-01-01: retire fully; done locally** |
| Next retailer/store priority | 9 | Woolworths merged locally (deploy next); IGA location coverage next |
| Identity model for server-side lists/watches | 12 | Device pairing code before full accounts |
| Adopt semantic/LLM grouping suggestions? | 6 | Still open; suggestions only, capped cost, never auto-comparable |

## Metrics to watch

- Freshness coverage per source (`/v1/sources` inventory: fresh/current by tier) and time since last successful run.
- Grouping quality: active/listed groups, family cards, ungrouped products, comparable vs similar memberships, contaminated comparable memberships (target 0).
- Serving health: snapshot build time, snapshot age, warm/cold `/v1/groups` latency, public TTFB.
- Worker health: parent RSS, child failures, request/error counts per run, cooldown incidents.
- Resilience: newest off-host backup age, restore-drill date, test suite pass rate and runtime.

## Related documents

- `AGENTS.md` — live state, invariants, deploy commands.
- `docs/specs/2026-12-25-cheapchop-catalogue-design.md` — v1 design and original deferred list.
- `docs/specs/2026-12-26-product-first-semantic-catalogue-design.md` — product-first direction and open questions.
- `docs/specs/2026-12-29-group-quality-and-serving.md` — grouping guardrails and materialized serving.
- `docs/specs/2026-12-29-backend-performance.md` — worker isolation and read-path performance.
- `docs/specs/2026-12-29-coles-graphql-catalogue-design.md` — Coles GraphQL discovery/refresh and known boundaries.
- `docs/hosting-options.md` — hosting research and fallbacks.

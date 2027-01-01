# Legacy retirement, price intelligence, PWA list and grouping review — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Execute the approved 2027-01-01 batch (roadmap items 6, 7, 8, 10, 11, 13 stage 1, 14 a–e) without a legacy canonical layer.

**Architecture:** Curated groups/memberships replace canonical items/mappings; read endpoints gain
compute-on-read 30-day stats, runs and GTIN lookup; PWA list moves to `/v1/groups/{slug}/prices`
with quantities/multibuy; grouping audit/review and hierarchy are derived from existing tables/snapshot.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL 16, plain JS PWA.

**Spec:** `docs/specs/2027-01-01-legacy-retirement-and-shopper-batch.md`

## Global Constraints

- Personal non-commercial posture; no production deploy/push without user approval.
- Offline tests only; existing 12 date-sensitive failures are baseline noise, no new failures allowed.
- Confidence threshold 0.75 and freshness/provenance rules unchanged; money integer cents.
- Keep PWA no-build, service-worker shell cache bumped to `cheapchop-shell-v11`.

## Tasks

- [x] **Task 1 — Curated seed + migration.** Test seed load upserts 12 groups/15 memberships/idempotent/validation; rewrite `catalogue/seed.py`; add `config/seed/curated_groups.yml`; add migration `20270101a1b2` dropping `canonical_items`/`sku_matches` and adding GTIN index.
- [x] **Task 2 — Retire legacy code/endpoints.** Remove canonical/mapping models, queries, CLI (`match`, `mappings`, `prices show`), API endpoints/serializers, mapping files; switch `tracked` freshness and runner/scheduler queries to curated/manual memberships; update tests/helpers and docs.
- [x] **Task 3 — Price stats.** Failing tests `test_price_stats.py`; add `get_product_price_stats(_map)` and `get_group_price_stats` in `queries.py`; wire detail/history/group-sheet API; PWA stats badges.
- [x] **Task 4 — Runs, GTIN, OpenAPI.** Failing tests `test_runs_and_gtin_api.py`; add `/v1/runs`, GTIN query helper in `search_products`/`list_products`, response examples on main routes.
- [x] **Task 5 — PWA list quantities/multibuy, deep links, offline/a11y.** Migrate `cheapchop.list.v2`; quantity steppers; multibuy cost and bundle labels across plans; replace `/v1/compare` fetch with group price lookups; share buttons; URL-encoded filter state; `/v1/runs` Data table; `shell-v11`.
- [x] **Task 6 — Grouping quality/review/hierarchy.** Audit additions + `review_grouping` + `groups review`; GTIN normalisation; milk/cream guard; regression corpus; `build_hierarchy_from_snapshot` + `/v1/groups/hierarchy`; tests.
- [x] **Task 7 — Docs/verification.** Update README, AGENTS, hosting docs, roadmap, phase0 probe; run full pytest (443 collected; 12 baseline failures) and JS syntax checks; keep work local until approved.

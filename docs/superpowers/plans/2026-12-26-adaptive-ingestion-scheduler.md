# Adaptive Ingestion Scheduler Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a persisted, demand-driven ingestion scheduler with exponential Coles cooldowns and a `cheapchop ingest tick` command.

**Architecture:** A new `source_schedules` table stores due times, cooldown state and outcome counters. `IngestionScheduler` selects at most one request per adaptive tick or a full interval run, delegates execution to `IngestionService.run_requests`/`run_source`, and updates state with injected clock/RNG. CLI, API and PWA expose the state.

**Tech Stack:** Python 3.12, SQLAlchemy 2, Alembic, PostgreSQL 16, Pydantic v2, Typer, pytest, vanilla JS PWA.

**Spec:** `docs/superpowers/specs/2026-12-26-adaptive-ingestion-scheduler-design.md`

## Global Constraints

- No challenge bypass, headless browser, login or proxy rotation.
- One Coles HTTP request per adaptive run; no request when not due.
- Freshness window remains 36 h; no invented prices.
- All timestamps stored timezone-aware UTC in PostgreSQL; no floats for money.
- Public repo: no secrets/local paths; tests offline.

## Review Focus

- Concurrent or overlapping ticks must not double-fetch a due source (claim lease + row lock).
- A challenge must not trigger remaining planned requests (adaptive selects and sends exactly one request).
- Newly added mappings or schedule changes should still be discovered within the cadence; cooldown gate must dominate.
- A failed run must never advance `last_success_at` or reset failure counters.
- Unknown/unregistered/disabled sources in CLI tick should fail cleanly, and skipped ticks must make zero HTTP calls.

---

### Task 1: Schema, model and migration

**Files:** Modify `cheapchop/models.py`; create `migrations/versions/<rev>_add_source_schedules.py`; update `tests/test_migrations.py`, `tests/test_models.py`.

- [ ] Add `SourceSchedule` model with columns from the spec, PK `source_id`, nullable `last_run_id` FK, defaults 0 for counters/level, timestamps, index on `next_attempt_at`.
- [ ] Add Alembic revision `down_revision="63ede1880ce1"` creating/dropping the table and index.
- [ ] Extend migration test expected tables/indexes; add a round-trip model test.

### Task 2: Blocked classification and `run_requests`

**Files:** Modify `cheapchop/ingestion/adapters/base.py`, `cheapchop/adapters/coles.py`, `cheapchop/adapters/aldi.py`, `cheapchop/ingestion/runner.py`; tests `test_coles_adapter.py`, `test_aldi_adapter.py`, `test_ingestion.py`.

- [ ] Add `SourceBlockedError(ParseError)`; raise it from Coles `_extract_next_data` challenge branch and ALDI challenge branches (both category and product).
- [ ] In `_parse_outcome`, classify it as parse status `blocked` with message unchanged; include blocked in failed-request counts and `RunReport.blocked`.
- [ ] Add injectable `clock` to `IngestionService`; replace internal live-run `utcnow()` calls with `self.clock()`.
- [ ] Extract `run_requests(source_id, requests, *, dry_run=False)` from `run_source`; preserve all existing run behaviours and return blocked flag.
- [ ] Tests: Coles/ALDI challenge raises `SourceBlockedError`; single-run report `status="failed"`, `blocked=True`, `SourceHealth` failed, no offers persisted.

### Task 3: Scheduler engine

**Files:** Create `cheapchop/ingestion/scheduler.py`; tests `tests/test_scheduler.py`; extend `tests/fakes.py`.

- [ ] Implement `SchedulePolicy.from_dict`, `TickResult`, `IngestionScheduler(session_factory, service, policies, *, clock=utcnow, rng=None)`.
- [ ] Implement adaptive selection: plan via `service.plan_source_requests`, compute discovery/product due from schedule and `CurrentPrice.last_checked_at`, choose discovery first when due, else least-recently-checked due product; no request when not due or inside cooldown/min spacing.
- [ ] Implement claim lease (row lock, `next_attempt_at = now + lease`) and finalization for success/block/error; cooldown escalation/de-escalation, failure backoff, jitter; recompute next due.
- [ ] Implement interval mode full run due check, interval jitter, failure backoff, counters.
- [ ] Extend `FakeAdapter` with optional blocked request keys.
- [ ] Tests: discovery priority + discovery offer prevents product refresh; product rotation oldest first; min spacing skip; cooldown sequence 4h,12h,24h,48h plus cap and gradual step-down; transient backoff; interval cadence; skipped ticks make no HTTP.

### Task 4: CLI, config, scheduling templates

**Files:** Modify `cheapchop/cli.py`, `config/sources.yml`, `scripts/com.cheapchop.ingest.plist`, `README.md`; update `tests/test_cli.py`, `tests/test_web_app.py` if needed.

- [ ] Add `_scheduler(settings, factory, service)` using sources.yml `schedule` blocks; register default interval for manual.
- [ ] Add `cheapchop ingest tick --source all|ID`; output ran/blocked/skipped with next attempt/cooldown; exit 2 unknown/disabled, exit 1 when a ran source failed, exit 0 skips.
- [ ] Enable Coles with adaptive schedule (discovery 720, product refresh 1440, min spacing 60, cooldown [240,720,1440,2880], failure backoff [15,30,60,120,360], jitter 0.1); ALDI interval 720 with failure backoff/jitter.
- [ ] Update launchd plist to `ingest tick --source all` every 15 minutes; update README scheduling/quick-start/warning text and explain `run` vs `tick`.
- [ ] CLI tests: help includes tick; seeded future schedule causes tick skip with no network; unknown source exit 2.

### Task 5: API + PWA schedule visibility, verification

**Files:** Modify `cheapchop/api/app.py`, `web/app.js`, `web/styles.css`, `tests/test_api.py`, `docs/hosting-options.md`.

- [ ] `/v1/sources` loads `SourceSchedule` rows and attaches `schedule` JSON (`next_attempt_at`, `cooldown_until`, `cooldown_level`, `last_outcome`, `last_error`, `last_request_key`, `last_request_kind`, `last_attempt_at`, `last_success_at`, `last_discovery_success_at`, counters) to matching rows. Extend API test.
- [ ] PWA source card shows next check, cooldown (if any), last outcome/request, and outcome counters; cache version bump to `cheapchop-shell-v2`? (No asset content caching concern because network-first, but bump optional); keep JS escaping safe. CSS for `.source-schedule`.
- [ ] Update hosting doc cron guidance from twice-daily `ingest run` to `ingest tick` every 15–30 min.
- [ ] Run full pytest, node --check, migration upgrade/downgrade on temp DB, git diff --check and secret scan.

### Task 6: Commit, merge/push

- [ ] Commit spec/plan and implementation; fast-forward/merge to `main`; push to `origin/main`; verify remote.

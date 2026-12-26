# Adaptive ingestion scheduler design

**Date:** 2026-12-26
**Status:** approved for implementation
**Context:** Coles ingestion works when Coles serves HTML, but its Imperva edge intermittently returns a 5.8 KB JS challenge. Bursts of requests trigger a challenge that persists after the burst. The user wants a free-cloud-compatible, low-volume Coles source whose cadence is demand-driven and backs off when blocked.

## Goals

- Run Coles from a cloud scheduler without fixed hourly polling.
- Make at most one Coles HTTP request per due event, with no bursts.
- Refresh mapped product pages before their 36-hour freshness window expires; prefer least-recently-checked SKUs.
- Discover `/on-special` periodically; discovery can refresh mapped SKUs without a second product request.
- Stop immediately on a challenge and apply persisted exponential cooldowns with jitter.
- Step cooldowns down gradually after successful requests.
- Keep existing full-run `cheapchop ingest run` behaviour for ad-hoc use.
- Expose scheduler state in the CLI, `/v1/sources` and the PWA data view.
- Cover behaviour with fake-clock tests; no live network in the suite.

## Non-goals

- No challenge/bypass/headless-browser machinery, no proxy rotation, no login sessions.
- No machine-learned model in v1; "learning" means persisted outcomes and adaptive backoff/cadence.
- No new queue/broker. PostgreSQL is the state store; scheduler ticks read it and do nothing when nothing is due.

## Scheduling model

Add `source_schedules` (one row per `source_id`) holding:

- `next_attempt_at`, `cooldown_until`, `cooldown_level`
- `last_attempt_at`, `last_success_at`, `last_discovery_success_at`
- `last_outcome` (`succeeded`, `partial`, `failed`, `blocked`), `last_error`
- `last_request_key`, `last_request_kind`, `last_run_id`
- `consecutive_successes`, `consecutive_failures`
- counters `runs_attempted`, `runs_succeeded`, `runs_blocked`

Two modes are configured under `schedule:` on a source in `config/sources.yml`:

- **`interval`** (default; ALDI/manual): run the adapter's full request plan when due, then schedule the next full run after `interval_minutes` (default 720). Failures use `failure_backoff_minutes` (default 15, 30, 60, 120, 360 capped).
- **`adaptive`** (Coles):
  - `discovery_interval_minutes` (default 720): due time for the next discovery request.
  - `product_refresh_after_minutes` (default 1440): each mapped SKU with a `product_url` is due when its default-location `CurrentPrice.last_checked_at` is older than this (or missing).
  - `min_spacing_minutes` (default 60): minimum gap between the end of a successful attempt and the next HTTP request; bounds bursts while still allowing demand to drive the cadence.
  - `cooldown_minutes` (default 240, 720, 1440, 2880): on a blocked outcome, increment `cooldown_level` (capped at list length) and hold until `now + cooldown[level-1]` with `jitter_ratio` (default 0.1).
  - `cooldown_step_down_minutes` (default 1440): after a challenge, set `cooldown_decay_at = now + step_down_minutes`; the level only decreases one tier once a success occurs at or after `cooldown_decay_at`, then schedules the next decay window. A quick success does not reset escalation.
  - `failure_backoff_minutes`: non-block failures use the consecutive-failure list.
  - On success: failure counters reset, `consecutive_successes` increments, `cooldown_until = null`, and `next_attempt_at` is recomputed as `max(earliest demand due, finished_at + min_spacing_minutes)`. `cooldown_level` steps down one tier only when `finished_at >= cooldown_decay_at`, then `cooldown_decay_at` advances by `cooldown_step_down_minutes`.
  - When both discovery and a product are due, discovery runs first. Product requests are chosen least-recently-checked first; discovery offers refresh mapped SKUs naturally because they are persisted from the discovery raw document.
  - If nothing is due, the tick only updates `next_attempt_at` (when needed) and makes no HTTP request.

A tick claims a due source by moving `next_attempt_at` forward by a short lease inside a row-locked transaction before making the HTTP call, so overlapping ticks do not duplicate requests. The final state is written after the run.

## Execution path

- `IngestionService.run_requests(source_id, requests)` contains the existing fetch/parse/persist/health logic for an explicit request list. `run_source` plans all requests and calls it.
- Add `SourceBlockedError(ParseError)`. Coles/ALDI raise it for challenge pages; the runner records parse status `blocked` and `RunReport.blocked = true`, classifying the run failed.
- New `IngestionScheduler` service reads persisted state, selects zero or one request, calls `run_requests` for adaptive sources or `run_source` for interval sources, then updates state with the actual outcome. It takes injectable `clock` and RNG (fake-clock tests). `IngestionService` also takes an injectable `clock`.
- CLI `cheapchop ingest tick [--source all|ID]` calls the scheduler once. `run` and `replay` remain forced/full. Output includes request key, outcome, next due/cooldown time. Exit non-zero only when a scheduled attempt ran and failed.
- Source health API includes `schedule` for each source row; `/v1/sources` latest run stats remain. PWA Data view shows next check/cooldown/last outcome.
- Scheduler templates run `ingest tick --source all` frequently (launchd every 15 minutes; cloud cron 15–30 minutes) — the tick is cheap and makes no retailer request unless due.
- `config/sources.yml` enables Coles with adaptive schedule and ALDI with interval 720. Manual uses interval 720 by default.

## Testing

- Fake-clock scheduler tests: discovery priority, product least-recently-checked rotation, min spacing, discovery-offer refresh skipping a product, cooldown escalation 4h→12h→24h→48h cap, time-gated cooldown step-down after 24h challenge-free, quick success not resetting escalation, transient failure backoff, interval cadence, and no HTTP when skipped.
- Challenge classification tests for Coles/ALDI parser and RunReport.blocked.
- Migration round-trip includes `source_schedules`; API includes schedule payload; CLI tick skip path and help.
- PWA JS syntax check; existing suite remains green.

# cheapchop

A catalogue-first grocery price data layer for Australia, plus the original UI concept prototype.

The v1 backend ingests retailer offers and manual entries into PostgreSQL, normalises pack sizes, records provenance and freshness, and serves a small read-only API for comparing canonical ingredients across retailers.

> **Personal project, not affiliated with any retailer.** Data is compiled from public pages and manual entries. Check retailer terms and your local obligations before using it publicly or commercially. See [Data and terms](#data-and-terms) below.

## What is in this repository

- `cheapchop/` — Python package: adapters, ingestion pipeline, catalogue queries, FastAPI read API and Typer CLI.
- `migrations/` — Alembic schema migrations (PostgreSQL 16).
- `config/` — adapter config, the 24-item seed catalogue and manual price template.
- `tests/` — unit, adapter fixture, pipeline, replay and API tests (all run offline).
- `scripts/` — launchd scheduler template and Phase 0 probe.
- `prototype/` — the original no-build HTML/CSS/JS prototype with three UI concepts (`prototype/index.html`).
- `docs/superpowers/specs/2026-12-25-cheapchop-catalogue-design.md` — approved design.
- `docs/superpowers/plans/2026-12-26-cheapchop-catalogue-v1.md` — implementation plan.
- `docs/phase0-report.md` — live access probe results and coverage notes.

## Architecture

```
config/sources.yml ─▸ scheduled CLI (`cheapchop ingest run --source all`)
                         │
                         ├─ adapters: Coles, ALDI, Manual YAML
                         ├─ raw snapshots → data/raw/ (content-addressed, local)
                         ├─ parse → validate → dedupe (product page wins)
                         └─ PostgreSQL: products, matches, prices, provenance, health
                                             │
                                             ▼
                              read-only FastAPI (`/v1/...`) + CLI
```

- **Stack:** Python 3.12, FastAPI, SQLAlchemy 2, Alembic, psycopg 3, Pydantic v2, httpx, selectolax, Typer, pytest, PostgreSQL 16.
- **One codebase, two entry points:** API process and CLI. No queue, search cluster, object store or frontend build in v1.
- **Source isolation:** one adapter per retailer behind `SourceAdapter`. A blocked or broken source fails its own run and is reported in source health.
- **Catalogue levels:** canonical items (what cheapchop needs) → confirmed `sku_matches` → retailer SKUs → price observations → `current_prices` snapshot.

## Quick start (local)

Requires Python 3.12+ and PostgreSQL 16 (Docker Compose is provided).

```bash
cp .env.example .env
docker compose up -d db

python3.12 -m venv .venv
.venv/bin/pip install -e ".[dev]"

.venv/bin/cheapchop db upgrade
.venv/bin/cheapchop seed load
```

Optional manual entries live in `config/manual_prices.yml` (see the commented example). Then run what you want:

```bash
# Safe check first (fetch + parse + validate, no database writes)
.venv/bin/cheapchop ingest run --source aldi --dry-run

# Real ingestion (ALDI is enabled by default; manual is the empty template)
.venv/bin/cheapchop ingest run --source manual
.venv/bin/cheapchop ingest run --source aldi
.venv/bin/cheapchop ingest run --source all
```

> **Coles is disabled by default.** Phase 0 observed a JS challenge on Coles pages; the Coles adapter is implemented and fixture-tested, but `config/sources.yml` leaves it `enabled: false` until a later probe passes. Set it to `true` there if you accept the behaviour in your environment, then `ingest run --source coles [--dry-run]`.

Inspect what was ingested and confirm mappings:

```bash
.venv/bin/cheapchop products search mango --retailer coles
.venv/bin/cheapchop skus list --retailer coles --unmapped
.venv/bin/cheapchop match add --item mangoes --retailer coles --sku 409499 --base-quantity 1 --base-unit each
.venv/bin/cheapchop match list --item mangoes
.venv/bin/cheapchop prices show mangoes
.venv/bin/cheapchop sources status
.venv/bin/cheapchop runs list
```

If a mapped SKU's pack size changes, ingestion suspends its mapping (`pack_size_changed`). Confirm the new conversion to reactivate it:

```bash
.venv/bin/cheapchop match update --item mangoes --retailer coles --sku 409499 --base-quantity 2 --base-unit each --notes "confirmed 2-pack"
```

Replay stored raw snapshots with the current parser (old data never gets fresher; corrected observations supersede previous ones):

```bash
.venv/bin/cheapchop ingest replay <run-id> --dry-run
.venv/bin/cheapchop ingest replay <run-id>
```

Run the API locally (binds `127.0.0.1:8000`):

```bash
.venv/bin/cheapchop serve
# OpenAPI docs: http://127.0.0.1:8000/docs
```

## API (v1, read-only)

| Endpoint | Purpose |
| --- | --- |
| `GET /health` | Liveness |
| `GET /v1/sources` | Health per `(source_id, retailer_id)` row; manual rows are separate |
| `GET /v1/items` | Canonical ingredient list (`category`, `q`, `limit`, `offset`) |
| `GET /v1/items/{slug}/prices` | Confirmed offers for an ingredient, with unit price, freshness, store context, multibuy fields and provenance |
| `GET /v1/compare?items=slug1,slug2` | Cheapest fresh offer per ingredient (unit-price ranking; stale excluded by default) |
| `GET /v1/products/{public_id}` | One ingested retailer product (e.g. `coles_409499`) |

```bash
curl 'http://127.0.0.1:8000/v1/items/mangoes/prices'
curl 'http://127.0.0.1:8000/v1/compare?items=mangoes,truss-tomatoes'
curl 'http://127.0.0.1:8000/v1/compare?items=truss-tomatoes&include_stale=true'
```

- Money is integer cents; `unit_price_cents` is normalised per canonical base unit (`kg`, `L`, `each`).
- If `CHEAPCHOP_API_TOKEN` is set, every `/v1/*` request requires `Authorization: Bearer <token>`; `/health` stays open. `cheapchop serve` refuses to bind beyond localhost without a token.
- `compare` ranks by unit price, then pack price, then fixed retailer order; multibuy offers are returned but ignored.
- Every offer carries `freshness` (`fresh` / `stale` / `expired` / `unavailable`) and `is_stale`, plus `observed_at`, `last_checked_at`, `raw_document_id`, `run_id`, `source_type` and product URL.
- Deferred endpoints: product search/list, `/v1/runs`, equivalents, 30-day stats, specials, favourites, price targets. Search and runs are CLI-only for now.

### Freshness rules

- **Automated offers:** fresh while `last_checked_at` is within the source window (default 36 h). A failed run is shown in `/v1/sources`; offers age out after the window.
- **Manual offers:** fresh through `valid_until` if set, otherwise `observed_at + 14 days`. Re-importing unchanged YAML does not extend freshness; update `observed_at` to re-verify.
- Campaign promotions without a source end date expire at the next Tuesday 23:59 Australia/Sydney (catalogue-week default).
- SKUs not returned by a run are not advanced; after 30 days unseen a maintenance step can retire them.

## Adapters

- **Coles** (`cheapchop/adapters/coles.py`): parses embedded `__NEXT_DATA__` from `/on-special`, optional `/search/products?q=...` and `/product/...` pages. Mapped SKUs are refreshed by direct product-page requests even if they drop out of listings. Challenge/bot-check pages are parse failures. Store context defaults to `network_default` unless configured. **Disabled in default config after a Phase 0 challenge response**; fixtures/tests pass and it can be enabled in `config/sources.yml`.
- **ALDI** (`cheapchop/adapters/aldi.py`): parses category product tiles (category sitemap URLs) and direct product pages; optional `/results?query=...` search via config. Pack sizes handled for `g`, `kg`, `mL`, `L`, `each`, and per-kg items.
- **Manual** (`cheapchop/adapters/manual.py`): one YAML run can span retailers; updates only `(manual, retailer_id)` health rows and never overwrites automated health.

Configuration lives in `config/sources.yml`. Search endpoints are disabled by default; enabling them is an explicit accepted-risk choice under the personal-use posture.

### Data and terms

This is a personal, non-commercial project. It is not affiliated with or endorsed by Coles, ALDI, Woolworths, IGA or any other retailer.

- Coles `robots.txt` disallows `/search/`; ALDI disallows `/results`. Retailer terms restrict copying/automated access. This repository treats terms/robots as accepted risk for personal use and records that decision in the design — that is not legal advice and grants no rights to redistribute data.
- No captcha/bot-check bypass, no login/paywall circumvention. A blocked page fails the request and falls back to configured pages/manual entries.
- For public or commercial use, use official APIs, licensed data or written consent. The ACCC's 2025 supermarkets inquiry recommended dynamic price APIs from Coles and Woolworths; no public API was available to this project as of December 2026.
- Prices are catalogue/listing prices with timestamps, not binding offers or guaranteed local stock.

**Public repository hygiene:** `.env`, raw snapshots (`data/raw/`), virtualenvs and local caches are gitignored. No credentials or personal addresses belong in this repo.

## Scheduling

macOS: edit `scripts/com.cheapchop.ingest.plist` (replace `/Users/YOU/cheapchops` and log paths), copy to `~/Library/LaunchAgents/`, then:

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.cheapchop.ingest.plist
```

It schedules 06:00 and 18:00 local time with `StartCalendarInterval`; launchd fires a missed run on wake. On Linux use a systemd timer or cron with the same command `cheapchop ingest run --source all`. The 18:00 run acts as an idempotent retry.

**Gate note before unattended scheduling:** Phase 0 pass 1 plus repeated live ALDI ingestion succeeded (see `docs/phase0-report.md`), so ALDI is enabled for development use. A second probe several hours later is still required before treating the one-day stability gate as complete; run `.venv/bin/python scripts/phase0_probe.py --delay 1.5` before enabling the scheduler. Coles remains disabled after a challenge response.

## Tests

```bash
# Uses TEST_DATABASE_URL (default: cheapchop_test on localhost:5432)
.venv/bin/pytest -q
```

CI (`.github/workflows/ci.yml`) runs the same tests against PostgreSQL 16 on free public-repo runners. Live network behaviour is not part of the default suite; see `docs/phase0-report.md` and `scripts/phase0_probe.py`.

## Free / low-cost hosting

- **CI:** GitHub Actions is free for public repositories.
- **API on Fly.io:** `Dockerfile` and `fly.toml` are included as a template (change the app name; confirm current free/low-cost eligibility on your Fly account). Set secrets before deploying:
  `fly secrets set CHEAPCHOP_DATABASE_URL='postgresql+psycopg://...' CHEAPCHOP_API_TOKEN='<long-random-token>'`
  Then `fly deploy`, `fly ssh console -C "cheapchop db upgrade"`, and `seed load`. The API requires the bearer token when bound off-loopback. `docker-compose.yml` binds Postgres to `127.0.0.1` only; change `POSTGRES_*` and `CHEAPCHOP_DATABASE_URL` together if you alter local credentials.
- **Raw snapshots:** if ingestion runs on the Fly machine with the `/data` volume mounted, replay works there. Ingestion run from a laptop writes raw snapshots to that laptop's `data/raw/`; the database rows still point at those storage keys, so replay on another machine needs the raw directory copied or an object store added later.
- **Scheduling on free tiers:** the launchd plist or a small Fly machine cron is the simple path; free app tiers that sleep may not run schedules reliably. Nothing is deployed or billed automatically by this repository.

## Prototype

Open `prototype/index.html` directly in a browser. It remains a static design artifact: three weekly-basket experiences (The Weekly Edit, The Market Table, Week, Sorted) with draft price data. See the design and plan docs for how the real catalogue layer replaces the static snapshot.

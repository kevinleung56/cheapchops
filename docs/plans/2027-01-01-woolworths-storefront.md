# Woolworths Storefront Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add Woolworths as a live cheapchop retailer by ingesting the full NSW-range catalogue from the storefront's public Shopify Storefront GraphQL API.

**Architecture:** A `WoolworthsAdapter` requests one GraphQL catalogue page over GET; the runner follows cursor pages via `follow_up_requests`, parsing and persisting each page through the normal ingestion pipeline. A dedicated `cheapchop ingest woolworths` CLI command runs the refresh, records schedule state, and reconciles absent SKUs (missing → withdrawn on a second clean run); the worker schedules it every 6 hours.

**Tech Stack:** Python 3.12, Pydantic v2, httpx (via existing runner), SQLAlchemy/Typer existing infrastructure, pytest.

**Spec:** `docs/specs/2027-01-01-woolworths-storefront-design.md`

## Global Constraints

- Source id/retailer id both `woolworths`; no new migration; retailer row already in `config/seed/canonical_items.yml`.
- Endpoint: `https://browse.woolworths.com.au/api/2026-01/graphql.json` via GET with `query` param; headers `Accept: application/json` and `X-Shopify-Storefront-Access-Token`.
- Default state filter `NSW` (`products(query: "tag:ww-range-nsw")`); empty/`all` omits filter.
- `page_size` default 250, max 250; `max_pages` default 200.
- Promotion only when `compareAtPrice > price`; `regular_price_cents` = compare-at, `promotion_type="SPECIAL"`, `promotion_label="Was $X.XX"`; equal/lower compare-at becomes a regular offer.
- Pack size: prefer `unitPriceMeasurement` (`G→g`, `KG→kg`, `ML→mL`, `L→L`, `ITEM→each`, normalise g≥1000→kg and mL≥1000→L); fallback `parse_pack_size(title)`; fallback trailing `each` → 1 each; otherwise unmeasured.
- `store_context="network_default"`, `location_external_id=None`, `retailer_store_id=None`.
- Source config: `stale_after_minutes: 1080`, `schedule.mode: manual`, `max_requests: 200` omitted (adapter `max_pages` bounds follow-ups).
- Worker schedule: UTC hours 0/6/12/18 at minute 41.
- No browser/Selenium/curl_cffi; no live network in tests; no deployment or production changes without user approval.
- Existing baseline test suite has 11 pre-existing date-sensitive failures (recorded in `AGENTS.md`); do not add new failures.

## Review Focus

- **Missing or zero price / missing variant fields:** product records with no usable price or SKU must be skipped without failing the page parse.
- **Multi-variant products:** each variant emits its own offer keyed by variant SKU; identical product title allowed.
- **GraphQL error/429/401 payloads:** must not be mistaken for an empty catalogue page or mark `catalogue_complete`, because that would trigger absence reconciliation and falsely mark SKUs missing.
- **Truncated crawl (`max_pages`) or partial page failure:** `catalogue_complete` must stay false / run status must not be `succeeded`, and CLI must not reconcile.
- **Token rotation:** an auth failure (401/403) fetches the homepage once, extracts `shopify-features.accessToken`, saves state mode 0600 and retries once; failed refresh leaves run failed and records failure.
- **Pack-size traps:** multipacks (`250mL x 3 pack` → 750 mL), nappy weight-range titles (`6-12kg` with `36 pack` measurement → 36 each), unmeasured loose produce.
- **Category path:** longest `browse:` tag converted from `--`/kebab-case into readable `A > B > C` used by the existing classifier; no `browse:` tag leaves path `None`.
- **Schedule bookkeeping:** dry runs do not record schedule state or reconcile; worker job runs only at 00:41/06:41/12:41/18:41 and never duplicates within a minute.

---

### Task 1: Woolworths GraphQL helpers, token extraction and runtime cache

**Files:**
- Create: `cheapchop/ingestion/woolworths.py`
- Test: `tests/test_woolworths_helpers.py`

**Interfaces:**
- Produces:
  - `DEFAULT_BASE_URL: str` (`https://browse.woolworths.com.au`)
  - `DEFAULT_API_VERSION: str` (`2026-01`)
  - `DEFAULT_STATE: str` (`NSW`)
  - `WOOLWORTHS_RUNTIME_FILENAME: str` (`woolworths_runtime.json`)
  - `@dataclass(frozen=True) class WoolworthsRuntimeConfig: storefront_access_token: str | None = None`
  - `extract_storefront_token(html: str) -> str | None`
  - `load_woolworths_runtime(path: Path) -> WoolworthsRuntimeConfig | None`
  - `save_woolworths_runtime(path: Path, runtime: WoolworthsRuntimeConfig) -> None`
  - `build_catalogue_query(*, state: str | None, page_size: int, after: str | None) -> str`
  - `build_catalogue_request(*, base_url: str, api_version: str, token: str, state: str | None, page_size: int, after: str | None = None, page: int = 1) -> FetchRequest`
  - `parse_catalogue_payload(text: str) -> dict[str, Any]` (returns the `products` connection dict with `nodes`/`pageInfo`; raises `ParseError` on invalid JSON, GraphQL `errors`, or missing `data.products`)
  - `refresh_woolworths_runtime(*, base_url: str, runtime_path: Path, user_agent: str, timeout_seconds: float = 30.0, client: httpx.Client | None = None) -> WoolworthsRuntimeConfig` (GET homepage, extract token, save runtime, raise `ParseError` if status ≥400 or no token)
- Consumes: `cheapchop.ingestion.adapters.base.ParseError`, `cheapchop.ingestion.schemas.FetchRequest`.

- [ ] **Step 1: Write the failing tests** in `tests/test_woolworths_helpers.py`:
  - `test_extract_storefront_token_reads_shopify_features_script`: HTML with `<script id="shopify-features" type="application/json">{"accessToken":"abc123","domain":"browse.woolworths.com.au"}</script>` returns `"abc123"`; HTML without script/`accessToken` returns `None`.
  - `test_runtime_cache_roundtrip_and_permissions`: `save_woolworths_runtime(tmp_path/"state"/"woolworths_runtime.json", WoolworthsRuntimeConfig("tok"))`; load returns same; file mode `0o600`; missing/corrupt file returns `None`.
  - `test_build_catalogue_query_includes_limit_tag_filter_and_cursor`: default NSW query contains `products(first: 250, query: "tag:ww-range-nsw"` and product/variant fields (`sku barcode price`, `compareAtPrice`, `unitPrice`, `unitPriceMeasurement`, `pageInfo { hasNextPage endCursor }`, `onlineStoreUrl`, `featuredImage`, `tags`); no `after:` for first page; with `after="cur+1/="` query contains a JSON-escaped `after:` string; `page_size=999` clamps to `first: 250`; state `""`/`"all"`/`None` omits `query:`; state `vic` uses `tag:ww-range-vic`.
  - `test_build_catalogue_request_is_encoded_get`: `key == "woolworths:catalogue:page=1"`, `kind == "catalogue"`, `method == "GET"`, URL starts `https://browse.woolworths.com.au/api/2026-01/graphql.json?query=`, URL-decoded value equals query; headers contain `Accept == "application/json"` and token header value `"tok"`; `after`/page 3 produce `page=3` key and cursor in URL.
  - `test_parse_catalogue_payload_errors`: invalid JSON raises `ParseError("Woolworths response is not valid JSON...")`; `{"errors":[{"message":"boom"}]}` raises `ParseError` containing `Woolworths GraphQL error`; `{"data":{}}` raises `ParseError` mentioning `products`; valid payload returns `products` dict.
  - `test_refresh_woolworths_runtime_saves_token_and_rejects_failures`: with `httpx.Client(transport=httpx.MockTransport(...))` returning token HTML with `content-type: text/html`, token returned and runtime file mode `0o600`; 429 response raises `ParseError`; 200 HTML without token raises `ParseError`.

- [ ] **Step 2: Run tests to verify they fail**:
  `\.venv/bin/python -m pytest tests/test_woolworths_helpers.py -q`
  Expected: import error / undefined `cheapchop.ingestion.woolworths`.

- [ ] **Step 3: Implement `cheapchop/ingestion/woolworths.py`** with the interfaces above.
  - Extract token by regex matching `<script[^>]*id=["']shopify-features["'][^>]*>(.*?)</script>`, JSON-load its contents and read string `accessToken`; fallback regex `"accessToken"\s*:\s*"([^"]+)"`.
  - Save runtime using temp file + `os.chmod(tmp, 0o600)` + `os.replace`, matching `save_coles_runtime_config`.
  - `build_catalogue_query` uses `json.dumps` for GraphQL string literals; selection includes:
    `id handle title description vendor productType tags availableForSale onlineStoreUrl featuredImage { url altText } variants(first: 5) { nodes { id title sku barcode availableForSale price { amount } compareAtPrice { amount } unitPrice { amount } unitPriceMeasurement { quantityUnit quantityValue referenceUnit referenceValue } } }` and `pageInfo { hasNextPage endCursor }`.
  - `build_catalogue_request` URL-encodes `{"query": query}` with `urllib.parse.urlencode`; headers as global constraints.
  - `parse_catalogue_payload` checks JSON object, `payload.get("errors")` (message from first error truncated ~240 chars), then `data.products` as dict.

- [ ] **Step 4: Run tests to verify they pass**:
  `\.venv/bin/python -m pytest tests/test_woolworths_helpers.py -q`
  Expected: all pass.

- [ ] **Step 5: Commit**:
  `git add cheapchop/ingestion/woolworths.py tests/test_woolworths_helpers.py && git commit -m "Add Woolworths Storefront GraphQL helpers and token cache"`

---

### Task 2: `WoolworthsAdapter` request planning, cursor follow-ups and offer parsing

**Files:**
- Create: `cheapchop/adapters/woolworths.py`
- Modify: `cheapchop/adapters/__init__.py` (export `WoolworthsAdapter`)
- Create fixtures: `tests/fixtures/woolworths/catalogue_page1.json`, `tests/fixtures/woolworths/catalogue_page2.json`
- Test: `tests/test_woolworths_adapter.py`

**Interfaces:**
- Consumes helpers from Task 1 (`build_catalogue_request`, `parse_catalogue_payload`, `DEFAULT_*`), `SourceAdapter`, `PlanContext`, `RawResponse`, `ParseError`, `FetchRequest`, `SourceOffer`, `parse_pack_size`.
- Produces:
  - `class WoolworthsAdapter(SourceAdapter)`: `source_id="woolworths"`, `retailer_id="woolworths"`, `source_type="retailer_api"`, `adapter_version="woolworths-1"`, `parser_version=1`, `stale_after_minutes=None`.
  - `__init__(self, config: dict[str, Any] | None = None)` reading `base_url`, `api_version`, `storefront_access_token`, `state` (default NSW), `page_size` (default 250, min 1 max 250), `max_pages` (default 200), `store_context` (default `network_default`); attribute `self.catalogue_complete: bool = False`; page number helper from request key `woolworths:catalogue:page=<n>`.
  - `plan_requests(self, context: PlanContext) -> list[FetchRequest]` resets `catalogue_complete=False`, returns `[build_catalogue_request(... page=1, after=None)]`.
  - `follow_up_requests(self, response: RawResponse, request: FetchRequest) -> list[FetchRequest]`: parse page info safely; when `hasNextPage` and `endCursor` and page < max_pages returns next request with `after=endCursor, page+1`; when `hasNextPage` is false sets `catalogue_complete=True` and returns `[]`; on invalid payload/ParseError returns `[]` without changing completion.
  - `parse(self, response: RawResponse, request: FetchRequest) -> list[SourceOffer]`: raises `ParseError` on bad/error payload; returns offers per product variant (skip product if title missing or no variants; skip variant if price missing/≤0). Offer mapping per Global Constraints:
    - `external_sku`: `variant.sku` or numeric tail of `variant.id`; skip if none.
    - `name`: product `title`; `brand`: `vendor` or None; `product_url`: `onlineStoreUrl` or `f"{base_url}/products/{handle}"`; `image_url`: `featuredImage.url` or None; `gtin`: `barcode` or None; `availability`: `"in_stock"` if variant and product `availableForSale` both true else `"unavailable"`.
    - `unit_price_cents`: Decimal cents from `variant.unitPrice.amount` (None if absent); `unit_price_measure`: `referenceValue` formatted int + unit map (`g`, `kg`, `mL`, `L`, `each`) e.g. `100g`/`1kg`/`1each`.
    - `size_text` + `pack_quantity`/`pack_unit` via measurement-first rule (global constraint); `_format_size` displays `Each` (1 each), `N pack` (integer >1 each), `300 g`/`1.8 kg`/`250 mL`/`1.25 L`.
    - `category_path`: longest `browse:` tag split on `--`, each segment `replace("-", " ").title()`, joined `" > "`; None if no browse tag.
    - `attributes`: `{"woolworths_product_type": productType or None, "woolworths_browse_tags": sorted browse tag values, "woolworths_states": sorted state suffixes from `ww-range-*`}`.
    - `location_external_id=None`, `retailer_store_id=None`, `store_context=self.store_context`.
  - Fixture contents (live-shaped, not huge):
    - `catalogue_page1.json`: GraphQL envelope with `pageInfo {"hasNextPage": true, "endCursor": "cursor-page-2"}` and products: (a) `Blueberries Punnet 300g` SKU `186155` barcode `9342373000265`, vendor `Woolworths`, price `6.9`, compareAt `9.5`, measurement `KG 0.3 ref KG 1`, unitPrice `23.0`, tags `[browse:fruit-veg--fruit--berries-cherries, specials, ww-range-nsw, ww-range-act, ww-range-vic]`, image/url; (b) `MILKLAB Almond Long Life Milk 250mL x 3 pack` SKU `700001` price `6.45` no compareAt, measurement `ML 750 ref L 1`, unitPrice `8.6`, browse `drinks--long-life-milk`, `ww-range-nsw`; (c) `Little One's Ultra Dry Nappy Pants Size 7 (18kg+) 36 pack` SKU `700002` price `10.0`, compareAt `8.0` (anomaly), measurement `ITEM 36 ref ITEM 1`, title has `18kg+`, browse `baby--nappies-baby-care`; (d) `Woolworths Lemonade Zero Sugar Bottle 1.25L` SKU `756025` price `1.0`, no compareAt, no measurement, browse `drinks--soft-drinks-mixers--soft-drink-bottles`, tags include `specials`, `ww-range-nsw`.
    - `catalogue_page2.json`: `pageInfo {"hasNextPage": false, "endCursor": null}` with one product `Woolworths Australian Extra Virgin Olive Oil 1L` SKU `903638` barcode `9339687384945`, price `19.0`, no compareAt, measurement `ML 1000 ref ML 100`, unitPrice `1.9`, browse tags `pantry--cooking-oils-baking--cooking-oils-vinegars` and `pantry--cooking-oils-baking`, `ww-range-nsw`.

- [ ] **Step 1: Write failing tests** in `tests/test_woolworths_adapter.py`:
  - `test_plan_requests_returns_first_catalogue_page`: config `{"base_url": BASE, "api_version": "2026-01", "storefront_access_token": "tok", "state": "NSW", "page_size": 250, "max_pages": 5}`; `adapter.plan_requests(PlanContext())` returns one request with key `woolworths:catalogue:page=1`, `kind="catalogue"`, token/Accept headers, URL contains `api/2026-01/graphql.json` and decoded query has `first: 250, query: "tag:ww-range-nsw"`; `catalogue_complete is False`.
  - `test_follow_up_requests_pages_with_cursor_and_marks_completion`: build `RawResponse` from page1 fixture for the first request; `follow_up_requests` returns `[next_req]` with key `woolworths:catalogue:page=2` and URL containing URL-encoded cursor `cursor-page-2`; after parsing page2 response, `follow_up_requests` returns `[]` and `adapter.catalogue_complete is True`. Also invalid page response returns `[]` and leaves completion unchanged; with `max_pages=1` page1 `hasNextPage` does not produce page2 and does not mark complete.
  - `test_parse_catalogue_page_maps_offers`: parse page1 fixture with page1 request:
    - blueberries: `retailer_id="woolworths"`, `external_sku="186155"`, `gtin="9342373000265"`, `price_cents=690`, `regular_price_cents=950`, `offer_kind="promotion"`, `promotion_type="SPECIAL"`, `promotion_label="Was $9.50"`, `pack_quantity==Decimal("300")`, `pack_unit=="g"`, `size_text=="300 g"`, `unit_price_cents==Decimal("2300")`, `unit_price_measure=="1kg"`, `category_path=="Fruit Veg > Fruit > Berries Cherries"` (or exact per conversion: `fruit-veg` → `Fruit Veg`, `fruit` → `Fruit`, `berries-cherries` → `Berries Cherries`), `store_context=="network_default"`, `availability=="in_stock"`, `product_url`, `image_url`, `attributes["woolworths_states"] == ["act","nsw","vic"]`.
    - MILKLAB: measurement `750` `mL`, `size_text=="750 mL"`, `regular_price_cents is None`, `offer_kind=="regular"`, `category_path=="Drinks > Long Life Milk"`.
    - nappy pants: compareAt 8.0 < price 10.0 → regular, `regular_price_cents is None`, pack `36` `each`, `size_text=="36 pack"` (measurement wins over title `18kg+`).
    - lemonade: measurement missing → title fallback `1.25` `L`, `size_text=="1.25 L"`, `offer_kind=="regular"`, `category_path=="Drinks > Soft Drinks Mixers > Soft Drink Bottles"`.
  - `test_parse_page2_and_title_fallback_cases`: page2 olive oil pack 1000 mL → `1` `L`, `size_text=="1 L"`, category longest tag → `"Pantry > Cooking Oils Baking > Cooking Oils Vinegars"`, regular; plus inline payloads: product with no measurement/title size but title ending `each` → `1 each`; product with no size anywhere → `pack_quantity is None`; compareAt equal price → regular.
  - `test_parse_multiple_variants_and_skips_unusable`: inline payload product with 2 variants (SKUs `A1`,`A2`) emits 2 offers with same name and distinct external_sku; variants with `price None`/`"0"` skipped; product with empty title skipped; variant without sku falls back to id tail (`gid://shopify/ProductVariant/12345` → `12345`); variant without sku or id skipped.
  - `test_parse_errors_raise_parse_error`: `{"errors":[{"message":"Invalid API key"}]}` raises `ParseError`; invalid JSON raises `ParseError`.
  - `test_adapter_is_exported`: `from cheapchop.adapters import WoolworthsAdapter`; attributes source_id/retailer_id/source_type/adapter_version.

- [ ] **Step 2: Run tests to verify they fail**:
  `\.venv/bin/python -m pytest tests/test_woolworths_adapter.py -q`
  Expected: collection/import failure.

- [ ] **Step 3: Implement fixtures and `cheapchop/adapters/woolworths.py`**, export from `cheapchop/adapters/__init__.py`.
  - Use helper `_to_cents(value: Any) -> int | None` with Decimal + `ROUND_HALF_UP`; skip invalid/None.
  - Pack measurement mapping uses `Decimal(str(quantityValue))`; `G` convert to kg when ≥1000; `ML` convert to L when ≥1000; reference measurement format via map `{"G":"g","KG":"kg","ML":"mL","L":"L","ITEM":"each"}`.
  - `parse_pack_size(title)` fallback only when measurement unavailable/invalid; trailing `each` regex `\beach\b` case-insensitive only if still none.
  - `follow_up_requests` catches `ParseError`/JSON issues and returns `[]`.

- [ ] **Step 4: Run tests to verify they pass**:
  `\.venv/bin/python -m pytest tests/test_woolworths_helpers.py tests/test_woolworths_adapter.py -q`
  Expected: all pass.

- [ ] **Step 5: Commit**:
  `git add cheapchop/adapters/woolworths.py cheapchop/adapters/__init__.py tests/fixtures/woolworths tests/test_woolworths_adapter.py && git commit -m "Add Woolworths Storefront GraphQL adapter"`

---

### Task 3: Source config, service registration and `ingest woolworths` CLI

**Files:**
- Modify: `config/sources.yml` (add `woolworths` entry)
- Modify: `cheapchop/cli.py` (import `WoolworthsAdapter`; registry entry; shared schedule recorder; `ingest_woolworths` command + helpers; woolworths runtime token handling)
- Modify: `cheapchop/ingestion/woolworths.py` if needed for token helpers (already has refresh)
- Test: `tests/test_woolworths_cli.py` (new) and/or extend `tests/test_cli.py`; update `tests/test_coles_wiring.py` if needed.

**Interfaces:**
- Consumes Task 1 helpers (`load_woolworths_runtime`, `save_woolworths_runtime`, `refresh_woolworths_runtime`, `WOOLWORTHS_RUNTIME_FILENAME`, `DEFAULT_STATE`, `DEFAULT_API_VERSION`, `DEFAULT_BASE_URL`) and Task 2 adapter.
- Produces:
  - `config/sources.yml` entry:
    ```yaml
    woolworths:
      adapter: woolworths
      enabled: true
      # Full NSW-range catalogue (~13.5k products, ~55 GraphQL GET pages) every 6h.
      stale_after_minutes: 1080
      config:
        base_url: https://browse.woolworths.com.au
        api_version: "2026-01"
        storefront_access_token: "0da43b6bc12242cb1fbf6cfa7cae64d6"
        state: NSW
        page_size: 250
        max_pages: 200
        store_context: network_default
        enable_search: false
        search_queries: []
      schedule:
        mode: manual
    ```
  - `cheapchop/cli.py` registry `{"coles": ColesAdapter, "aldi": AldiAdapter, "igashop": IgaShopAdapter, "woolworths": WoolworthsAdapter}`.
  - Refactor `_record_coles_graphql_outcome(factory, *, report, error_message=None)` to delegate to new `_record_manifest_source_outcome(factory, *, source_id: str, report: RunReport | None, error_message: str | None = None)` (same schedule bookkeeping/cooldown logic; create `SourceSchedule` row with source_id when missing).
  - Helper `_load_woolworths_token(settings: Settings, config: Mapping[str, Any]) -> str | None`: runtime cache (`settings.state_dir / WOOLWORTHS_RUNTIME_FILENAME`) token if present, else config `storefront_access_token`.
  - Helper `_is_woolworths_auth_failure(report: RunReport) -> bool`: true if any `report.errors` entry contains `"HTTP 401"`, `"HTTP 403"`, `"Invalid API key"`, or `"Unauthorized"` (case-insensitive).
  - CLI command `cheapchop ingest woolworths` (`@ingest_app.command("woolworths")`) options `--dry-run` and `--reconcile/--no-reconcile` (default True):
    1. build settings/factory/service; if `"woolworths"` not in `service.adapters` echo error + `typer.Exit(1)`.
    2. apply runtime token to `adapter.storefront_access_token` when cached (adapter exposes attribute).
    3. `report = service.run_source("woolworths")` inside try/except Exception recording schedule failure (`_record_manifest_source_outcome(factory, source_id="woolworths", report=None, error_message=...)`) and re-raising.
    4. If `_is_woolworths_auth_failure(report)`: call `refresh_woolworths_runtime(base_url=adapter.base_url, runtime_path=settings.state_dir / WOOLWORTHS_RUNTIME_FILENAME, user_agent=settings.user_agent, timeout_seconds=settings.fetch_timeout_seconds)`; on `ParseError` record failure message and exit 1; else set token on adapter and rerun `service.run_source("woolworths")` once.
    5. If `not dry_run`: `_record_manifest_source_outcome(factory, source_id="woolworths", report=report)`.
    6. Echo `_report_line(report)`; if reconcile & not dry_run & `report.status == "succeeded"` & `report.run_id is not None` & `getattr(adapter, "catalogue_complete", False)`: call `service.reconcile_catalogue_absence("woolworths", "woolworths", report.run_id)` and echo counts line when nonzero (`"Catalogue absence check: N mark missing, M withdrawn."`).
    7. Echo first 10 errors to stderr; if `report.status != "succeeded"` raise `typer.Exit(1)`.
  - Ensure `_build_service` registers WoolworthsAdapter from sources.yml (automatically via registry; no session client).

- [ ] **Step 1: Write failing tests** in `tests/test_woolworths_cli.py`:
  - `test_checked_in_woolworths_config`: parse `config/sources.yml`; `sources["woolworths"]` enabled, adapter `"woolworths"`, `stale_after_minutes == 1080`, schedule `{"mode": "manual"}`, config base_url/api_version/state `"NSW"`/page_size 250/max_pages ≥ 69/store_context `"network_default"`/nonempty `storefront_access_token`, search disabled.
  - `test_build_service_registers_woolworths_adapter(tmp_path)`: write temp sources.yml with only woolworths entry (`storefront_access_token: tok`); `_build_service(settings, session_factory=None)` has `service.adapters["woolworths"]` instance of `WoolworthsAdapter` with `storefront_access_token == "tok"`, `state == "NSW"`; `service.session_clients` has no woolworths entry.
  - `test_record_manifest_source_outcome_records_woolworths_schedule(session_factory)`: call helper with failure/error message → `SourceSchedule("woolworths")` row has `last_outcome=="failed"`, `consecutive_failures==1`, cooldown set, `runs_attempted==1`; then success `RunReport(source_id="woolworths", status="succeeded", ...)` → `last_outcome=="succeeded"`, `runs_succeeded==1`, `consecutive_failures==0`; existing Coles wrapper test still passes.
  - `test_load_woolworths_token_prefers_runtime_cache(tmp_path)`: config token `cfg`, no runtime → `cfg`; save runtime token `cached` → returns `cached`; corrupt runtime fallback config.
  - `test_woolworths_auth_failure_detection`: reports with errors `["woolworths:catalogue:page=1: HTTP 401"]`, `["... HTTP 403"]`, `["Woolworths GraphQL error: Invalid API key"]` true; success/other error false.
  - `test_ingest_woolworths_cli_success_reconciles_and_records(cli_env, monkeypatch, session_factory)` using CliRunner/env similar to `test_cli.py`: monkeypatch `cheapchop.cli._build_service` to return a fake service object with `adapters={"woolworths": fake_adapter}` (`fake_adapter.catalogue_complete=True`, `base_url`, `storefront_access_token`), `run_source` returning `RunReport(run_id=uuid4(), source_id="woolworths", status="succeeded", request_count=2, raw_document_count=2, offer_count=3, error_count=0)`, and `reconcile_catalogue_absence` recording args and returning `(1, 0)`; monkeypatch `_session_factory` (or env DB URL test DB works) to avoid DB? The schedule recording hits real test DB; use `CHEAPCHOP_DATABASE_URL=TEST_DATABASE_URL` like cli_env (needs session_factory from test fixture? cli uses `_session_factory` module function; monkeypatch it to return test `session_factory` to be safe). Assert exit_code 0, output has `woolworths` report line and absence check line, `run_source` called once with `"woolworths"`, reconcile called with `("woolworths","woolworths",run_id)`, DB schedule row `"woolworths"` succeeded.
  - `test_ingest_woolworths_cli_skips_reconcile_when_incomplete_or_failed`: same fake with `catalogue_complete=False` and succeeded → reconcile not called; and with status `"failed"` errors `["..."]` → exit_code 1, schedule last_outcome failed, reconcile not called.
  - `test_ingest_woolworths_cli_dry_run_no_schedule_no_reconcile`: `--dry-run` run with succeeded/completed → reconcile not called; no `SourceSchedule` row created.
  - `test_ingest_woolworths_cli_refreshes_token_on_auth_failure(monkeypatch, ...)`: fake service `run_source` returns auth-failure report first then success; monkeypatch `cheapchop.cli.refresh_woolworths_runtime` returning `WoolworthsRuntimeConfig("newtok")`; assert adapter token updated, `run_source` called twice, success, runtime refresh called once; and failure of refresh exits 1 and records failure.

- [ ] **Step 2: Run tests to verify they fail**:
  `\.venv/bin/python -m pytest tests/test_woolworths_cli.py -q`
  Expected: config/import/command missing failures.

- [ ] **Step 3: Implement config + CLI changes** per interfaces above.
  - Keep `_record_coles_graphql_outcome` signature and behavior for existing tests; delegate to generic helper.
  - In `ingest_woolworths`, catch `Exception` around `service.run_source` and record schedule failure with `f"{type(exc).__name__}: {exc}"` then re-raise (matching Coles pattern), except planned `typer.Exit`.
  - No production/deploy steps.

- [ ] **Step 4: Run tests to verify they pass**:
  `\.venv/bin/python -m pytest tests/test_woolworths_cli.py tests/test_coles_wiring.py tests/test_cli.py -q`
  Expected: new tests pass; existing tests unchanged (pre-existing date failures note if any).

- [ ] **Step 5: Commit**:
  `git add config/sources.yml cheapchop/cli.py cheapchop/ingestion/woolworths.py tests/test_woolworths_cli.py && git commit -m "Add Woolworths source config and ingest command"`

---

### Task 4: Worker 6-hourly Woolworths job

**Files:**
- Modify: `cheapchop/worker.py`
- Test: `tests/test_scheduler.py`

**Interfaces:**
- Consumes `cli.ingest_woolworths` from Task 3.
- Produces:
  - Constants `WOOLWORTHS_HOUR_MODULO = 6`, `WOOLWORTHS_MINUTE = 41`.
  - `should_run_woolworths(now: datetime) -> bool`: `now.hour % 6 == 0 and now.minute == 41`.
  - `tick_once(..., run_woolworths: Callable[[], object] | None = None)` runs it when `should_run_woolworths(now)` and `last_slots.get("woolworths") != slot`; stores `last_slots["woolworths"] = slot`.
  - `main()` defines `run_woolworths()` calling `cli.ingest_woolworths(dry_run=False, reconcile=True)` and passes it to `tick_once`.

- [ ] **Step 1: Write failing tests** in `tests/test_scheduler.py`:
  - `test_worker_schedules_woolworths_refresh_every_six_hours_at_minute_41`: import `should_run_woolworths`, `tick_once`; assert true at `00:41`, `06:41`, `12:41`, `18:41` UTC, false at `01:41`, `06:40`, `06:45`; `tick_once` at `2026-12-29 06:41 UTC` with callbacks including `run_woolworths` records `["woolworths"]`; repeating same minute records once; at `12:41` records again. Also at `06:43` with callback no woolworths call; when `run_woolworths` omitted, no error/no call.
  - Update any existing tick_once call expectations only if schedule collisions (none: 06:07, 06:10, 15:13, 08:13).

- [ ] **Step 2: Run tests to verify they fail**:
  `\.venv/bin/python -m pytest tests/test_scheduler.py -q -k woolworths`
  Expected: import error/attribute missing.

- [ ] **Step 3: Implement worker changes**.

- [ ] **Step 4: Run tests to verify they pass**:
  `\.venv/bin/python -m pytest tests/test_scheduler.py -q -k "worker or woolworths"`

- [ ] **Step 5: Commit**:
  `git add cheapchop/worker.py tests/test_scheduler.py && git commit -m "Schedule Woolworths catalogue refresh in worker"`

---

### Task 5: End-to-end ingestion/reconciliation test, grouping smoke test, docs and full verification

**Files:**
- Test: `tests/test_woolworths_ingestion.py`
- Modify: `README.md` (retailer coverage/API notes), `AGENTS.md` (current state, after implementation), maybe `docs/specs/2027-01-01-woolworths-storefront-design.md` status.

**Interfaces:**
- Consumes Tasks 1–4 all.
- Test helper uses `httpx.MockTransport` serving `catalogue_page1.json` when URL query has no `after` and `catalogue_page2.json` when it does (inspect `urllib.parse.parse_qs` query for `after`); response headers `content-type: application/json`.
- Settings: `Settings(raw_data_dir=tmp_path/"raw", fetch_min_delay_seconds=0, fetch_max_retries=0, config_dir=tmp_path/"config")`.
- Seed retailer via `tests.helpers.ensure_retailer(session, "woolworths")` (and default location via `ensure_default_location`) before run.

- [ ] **Step 1: Write failing integration tests** in `tests/test_woolworths_ingestion.py`:
  - `test_woolworths_catalogue_run_persists_pages_and_pages_by_cursor(session_factory, tmp_path)`:
    - seed retailer/location; create adapter with config token/state NSW/max_pages 5; service `IngestionService(session_factory, settings=..., http_client=httpx.Client(transport=MockTransport(handler)))`; `service.register(adapter, config=adapter_config)`; `report = service.run_source("woolworths")`.
    - assert report.status == "succeeded", request_count == 2, raw_document_count == 2, offer_count == 5 (4 from page1 + 1 page2), errors empty, `adapter.catalogue_complete is True`.
    - query DB: 5 `RetailerSku` rows for woolworths with sku `186155` etc.; `gtin` on blueberries; pack size 300 g; `category_path` stored; `CurrentPrice` 690 with `regular_price_cents=950`/`offer_kind="promotion"` for blueberries; regular for MILKLAB; `RawDocument` 2 rows; `SourceHealth` for woolworths `last_status=="succeeded"`, `stale_after_minutes==1080` (set adapter stale_after_minutes=1080 in test or read from sources config).
  - `test_reconcile_marks_missing_then_withdrawn_on_clean_absent_runs(session_factory, tmp_path)`:
    - after first full run (above helper reuse function `_run_catalogue(tmp_path, session_factory, payloads)`), run a second catalogue with page1 fixture modified to drop `186155` and page2 empty? Simpler build payloads inline or helper function to filter products by sku; MockTransport handler uses mutable payload list. Run 2 (`hasNextPage false`, only 4 products) → report succeeded, complete; call `service.reconcile_catalogue_absence("woolworths","woolworths",report.run_id)` → returns `(1, 0)`; sku 186155 `lifecycle_status=="missing"`, `missing_sweeps==1`, `active is True`; run 3 same absent → reconcile returns `(0, 1)` (or `(0? missing count 0, withdrawn 1)`), sku `lifecycle_status=="withdrawn"`, `active is False`, `removal_reason=="catalogue_absent"`; active group memberships inactive (if any).
  - `test_partial_failed_page_keeps_run_not_succeeded_and_no_reconcile`:
    - MockTransport returns page1 200, page2 `500`; service run → report.status == "partial" (some offers) and `adapter.catalogue_complete is False`; do not call reconcile; SKUs from page1 exist; page2 offers none.
  - `test_woolworths_products_group_into_existing_classifier(session_factory, tmp_path)`:
    - inline payload with two yoghurt products (`Chobani Vanilla Greek Yogurt Pouch 140g` and `Woolworths Greek Style Yoghurt 1kg`) with browse tags `eggs-fridge--yoghurt-desserts--yoghurt-pouches` / `eggs-fridge--yoghurt-desserts--yoghurt-tubs` and productType/YOGHURT; run ingestion; query `ProductGroupMembership` active for those SKUs joined to `ProductGroup`; assert memberships exist and share a group whose slug contains `yoghurt` (adjust expected slug per existing classifier if it differs e.g. `greek-yoghurt`; verify during implementation and pin exact expected slug).
  - `test_ingest_woolworths_cli_integration_uses_mock_transport` optional if CLI test mocks done; skip if duplicate.
- [ ] **Step 2: Run tests to verify they fail / adjust**:
  `\.venv/bin/python -m pytest tests/test_woolworths_ingestion.py -q`
- [ ] **Step 3: Implement/fix any issues surfaced** (e.g., grouping classifier categories, seed/locations, persistence) without changing global constraints. If grouping requires adding Woolworths category words/slug handling, adjust adapter category path conversion only unless clearly genuine classifier gap; record any change.
- [ ] **Step 4: Update docs**:
  - `README.md`: add Woolworths to retailer coverage (Shopify storefront GraphQL API, NSW range, 6h refresh) and remove "Woolworths not implemented"/outage wording where it describes current coverage; mention `cheapchop ingest woolworths`.
  - `AGENTS.md`: update "Retailers" line to include Woolworths; add current-state bullet with implementation details, test results, "not pushed/deployed" status, and commands (`cheapchop ingest woolworths [--dry-run] [--reconcile/--no-reconcile]`), config values; update repo layout/commands/tests counts accordingly; keep concise.
  - `docs/specs/2027-01-01-woolworths-storefront-design.md`: status "implemented; not yet deployed" after verification (or leave if not verified).
- [ ] **Step 5: Full verification**:
  - `\.venv/bin/python -m pytest -q` → compare failures to baseline (11 pre-existing date-sensitive; ensure no new failures; record exact summary).
  - `node --check web/app.js && node --check web/sw.js`.
  - `git status --short` clean except intended.
- [ ] **Step 6: Commit**:
  `git add tests/test_woolworths_ingestion.py README.md AGENTS.md docs/specs/2027-01-01-woolworths-storefront-design.md docs/plans/2027-01-01-woolworths-storefront.md && git commit -m "Verify Woolworths ingestion and update docs"`

---

## Execution notes

- Run only offline tests; never hit the live storefront from tests.
- If the local Postgres test DB is unavailable, report and fall back to unit tests (adapter/helpers/worker schedule/cli helpers) while flagging DB-backed tests as unrun; do not claim full pass.
- Do not deploy to the VM or alter production config without asking the user.

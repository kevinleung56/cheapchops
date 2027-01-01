from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


def _web(name: str) -> str:
    return (ROOT / "web" / name).read_text(encoding="utf-8")


def _between(text: str, start_marker: str, end_marker: str) -> str:
    start = text.index(start_marker)
    end = text.index(end_marker, start + len(start_marker))
    return text[start:end]


def _list_helper_source(app_js: str) -> str:
    return _between(
        app_js,
        "// ── List quantities and multibuy helpers",
        "// ── Storage and state",
    )


def test_pwa_list_v2_storage_migration_and_quantity_contract():
    app_js = _web("app.js")
    styles = _web("styles.css")

    assert 'const LIST_KEY = "cheapchop.list.v2";' in app_js
    assert 'const LEGACY_LIST_KEY = "cheapchop.list.v1";' in app_js
    assert "const LIST_QUANTITY_MAX = 99;" in app_js
    assert "function clampListQuantity" in app_js
    assert "function normalizeListEntries" in app_js
    assert "function totalListQuantity" in app_js
    assert "function listSlugSet" in app_js
    assert "function quantityStepperMarkup" in app_js

    loader = _between(app_js, "function loadSavedList", "function loadSavedWatch")
    assert "storage.get(LIST_KEY)" in loader
    assert "storage.get(LEGACY_LIST_KEY)" in loader
    assert "storage.set(LIST_KEY, JSON.stringify(migrated))" in loader
    assert "storage.remove(LEGACY_LIST_KEY)" in loader

    # Legacy string-array helpers are gone from live list logic.
    assert "state.list.includes" not in app_js
    assert "state.list.includes(slug)" not in app_js

    badges = _between(app_js, "function updateListBadges", "function getItem")
    assert "totalListQuantity()" in badges

    recipes = _between(app_js, "function missingRecipeSlugs", "// ── List quantities and multibuy helpers")
    assert "listSlugSet(list)" in recipes
    recipe_handler = _between(
        app_js,
        'case "add-recipe-to-list": {',
        'case "install-app": {',
    )
    assert "missing.map((slug) => ({ slug, quantity: 1 }))" in recipe_handler
    assert "listSlugSet(state.list)" in recipe_handler

    stepper = _between(app_js, "function quantityStepperMarkup", "function planMarkup")
    assert 'data-action="decrement-list-quantity"' in stepper
    assert 'data-action="increment-list-quantity"' in stepper
    assert 'aria-label="Decrease ${esc(name)} quantity"' in stepper
    assert 'aria-label="Increase ${esc(name)} quantity"' in stepper
    assert 'aria-label="Quantity ${qty}"' in stepper
    assert '${qty <= 1 ? "disabled" : ""}' in stepper
    assert '${qty >= LIST_QUANTITY_MAX ? "disabled" : ""}' in stepper
    assert "${qty}</span>" in stepper

    plan = _between(app_js, "function planMarkup", "function missingMarkup")
    assert "quantityStepperMarkup(item, qty)" in plan
    assert "qty ${qty}" in plan
    assert "multibuyPlanNote(offer, cost)" in plan
    assert 'aria-live="polite"' in plan
    assert 'data-action="remove-from-list"' in plan
    assert 'aria-label="Remove ${esc(item.name)} from my list"' in plan

    missing = _between(app_js, "function missingMarkup", "function listResultsMarkup")
    assert "quantityStepperMarkup(record.item, qty)" in missing
    assert "record.loadError" in missing
    assert "Couldn’t load prices" in missing

    copy_text = _between(app_js, "function buildCopyText", "function fallbackCopy")
    assert "item.name} × ${qty}" in copy_text
    assert "× ${clampListQuantity(entry.quantity)}" in copy_text
    assert "multibuyLabel(offer)" in copy_text

    list_results = _between(app_js, "function listResultsMarkup", "function listViewMarkup")
    assert "Estimate reflects requested quantities and applies bundle prices where eligible" in list_results
    assert "not guaranteed shelf prices or stock" in list_results

    handlers = _between(app_js, "function handleAction", "function bindEvents")
    assert 'case "increment-list-quantity": {' in handlers
    assert 'case "decrement-list-quantity": {' in handlers
    assert "adjustListItemQuantity(" in handlers
    assert "setListQuantity" not in app_js

    for selector in [
        ".qty-stepper",
        ".qty-step",
        ".qty-value",
        ".store-item__pricing",
        ".store-item__calc",
    ]:
        assert selector in styles, selector


@pytest.mark.skipif(NODE is None, reason="node is needed to run the JS list helpers")
def test_pwa_list_v2_migration_and_helpers_run_in_node():
    app_js = _web("app.js")
    helpers = _list_helper_source(app_js)
    load_saved_list = _between(app_js, "function loadSavedList", "function loadSavedWatch")
    script = f"""
const helpers = {json.dumps(helpers)};
const loader = {json.dumps(load_saved_list)};
const memory = new Map([
  ["cheapchop.list.v1", JSON.stringify(["milk", "milk", "", "bread", 42])]
]);
const storage = {{
  get(key) {{ return memory.has(key) ? memory.get(key) : null; }},
  set(key, value) {{ memory.set(key, String(value)); }},
  remove(key) {{ memory.delete(key); }}
}};
const api = new Function(
  "storage",
  "LIST_KEY",
  "LEGACY_LIST_KEY",
  helpers + "\\n" + loader + "\\nreturn {{ clampListQuantity, normalizeListEntries, listSlugSet, totalListQuantity, loadSavedList }};"
)(storage, "cheapchop.list.v2", "cheapchop.list.v1");

const migrated = api.loadSavedList();
const migratedRaw = memory.get("cheapchop.list.v2");
const legacyRemoved = !memory.has("cheapchop.list.v1");

const memory2 = new Map([
  ["cheapchop.list.v1", JSON.stringify(["ignored"])],
  ["cheapchop.list.v2", JSON.stringify([
    {{ slug: "eggs", quantity: 3 }},
    {{ slug: "eggs", quantity: 9 }},
    {{ slug: "cheese", quantity: 150 }},
    {{ slug: "bad", quantity: 0 }},
    {{ slug: " ", quantity: 2 }},
    "legacy-entry"
  ])]
]);
const storage2 = {{
  get(key) {{ return memory2.has(key) ? memory2.get(key) : null; }},
  set(key, value) {{ memory2.set(key, String(value)); }},
  remove(key) {{ memory2.delete(key); }}
}};
const api2 = new Function(
  "storage",
  "LIST_KEY",
  "LEGACY_LIST_KEY",
  helpers + "\\n" + loader + "\\nreturn {{ clampListQuantity, normalizeListEntries, listSlugSet, totalListQuantity, loadSavedList }};"
)(storage2, "cheapchop.list.v2", "cheapchop.list.v1");
const loadedV2 = api2.loadSavedList();

const out = {{
  migrated,
  migratedRaw,
  legacyRemoved,
  loadedV2,
  v1StillPresent: memory2.has("cheapchop.list.v1"),
  clamp: [0, -5, 1, "7", 150, undefined, null].map((value) => api.clampListQuantity(value)),
  slugsStrings: [...api.listSlugSet(["a", "b", "a"])],
  slugsObjects: [...api.listSlugSet([{{ slug: "a" }}, "b", {{ slug: "c" }}, null])],
  total: api.totalListQuantity([{{ slug: "a", quantity: 2 }}, {{ slug: "b", quantity: 3 }}])
}};
process.stdout.write(JSON.stringify(out));
"""
    completed = subprocess.run(
        ["node", "-e", script],
        check=True,
        capture_output=True,
        text=True,
    )
    result = json.loads(completed.stdout)
    assert result["migrated"] == [
        {"slug": "milk", "quantity": 1},
        {"slug": "bread", "quantity": 1},
    ]
    assert json.loads(result["migratedRaw"]) == result["migrated"]
    assert result["legacyRemoved"] is True
    assert result["loadedV2"] == [
        {"slug": "eggs", "quantity": 3},
        {"slug": "cheese", "quantity": 99},
        {"slug": "bad", "quantity": 1},
        {"slug": "legacy-entry", "quantity": 1},
    ]
    assert result["v1StillPresent"] is False
    assert result["clamp"] == [1, 1, 1, 7, 99, 1, 1]
    assert result["slugsStrings"] == ["a", "b"]
    assert result["slugsObjects"] == ["a", "b", "c"]
    assert result["total"] == 5


@pytest.mark.skipif(NODE is None, reason="node is needed to run the JS multibuy helpers")
def test_pwa_multibuy_quantity_cost_helper_behavior():
    app_js = _web("app.js")
    helpers = _list_helper_source(app_js)
    script = f"""
const source = {json.dumps(helpers)};
const money = (cents) => {{
  const value = Number(cents);
  return Number.isFinite(value) ? `$${{(value / 100).toFixed(2)}}` : "—";
}};
const comparePackOffers = (a, b) =>
  Number(a.price_cents) - Number(b.price_cents) ||
  Number(a.unit_price_cents) - Number(b.unit_price_cents) ||
  String(a.public_id || "").localeCompare(String(b.public_id || ""));
const api = new Function(
  "money",
  "comparePackOffers",
  source + "\\nreturn {{ offerCostForQuantity, multibuyLabel, multibuyPlanNote, compareOffersForQuantity }};"
)(money, comparePackOffers);

const offer = {{ price_cents: 300, unit_price_cents: 1000, multibuy_quantity: 2, multibuy_total_cents: 500 }};
const worse = {{ price_cents: 300, unit_price_cents: 1000, multibuy_quantity: 2, multibuy_total_cents: 700 }};
const equal = {{ price_cents: 250, unit_price_cents: 1000, multibuy_quantity: 2, multibuy_total_cents: 500 }};
const plain = {{ price_cents: 300, unit_price_cents: 1000 }};
const cheapSingle = {{ price_cents: 260, unit_price_cents: 900, public_id: "b" }};
const bundleOffer = {{ ...offer, public_id: "a" }};

const cost = (spec, qty) => api.offerCostForQuantity(spec, qty);
const out = {{
  label: api.multibuyLabel(offer),
  labelNone: api.multibuyLabel(plain),
  q1: cost(offer, 1),
  q2: cost(offer, 2),
  q3: cost(offer, 3),
  q4: cost(offer, 4),
  plain3: cost(plain, 3),
  worse2: cost(worse, 2),
  worse3: cost(worse, 3),
  equal2: cost(equal, 2),
  clampZero: cost(offer, 0),
  clampTwoHundred: cost(offer, 200),
  noteQ1: api.multibuyPlanNote(offer, cost(offer, 1)),
  noteQ2: api.multibuyPlanNote(offer, cost(offer, 2)),
  noteQ4: api.multibuyPlanNote(offer, cost(offer, 4)),
  noteWorse2: api.multibuyPlanNote(worse, cost(worse, 2)),
  notePlain: api.multibuyPlanNote(plain, cost(plain, 2)),
  compareQ1: api.compareOffersForQuantity(bundleOffer, cheapSingle, 1),
  compareQ2: api.compareOffersForQuantity(bundleOffer, cheapSingle, 2)
}};
process.stdout.write(JSON.stringify(out));
"""
    completed = subprocess.run(
        ["node", "-e", script],
        check=True,
        capture_output=True,
        text=True,
    )
    result = json.loads(completed.stdout)
    assert result["label"] == "2 for $5.00"
    assert result["labelNone"] == ""
    assert result["q1"]["totalCents"] == 300
    assert result["q1"]["multibuyApplied"] is False
    assert result["q2"]["totalCents"] == 500
    assert result["q2"]["multibuyApplied"] is True
    assert result["q2"]["bundles"] == 1
    assert result["q2"]["savingsCents"] == 100
    assert result["q3"]["totalCents"] == 800
    assert result["q3"]["multibuyApplied"] is True
    assert result["q4"]["totalCents"] == 1000
    assert result["q4"]["bundles"] == 2
    assert result["q4"]["savingsCents"] == 200
    assert result["plain3"]["totalCents"] == 900
    assert result["plain3"]["multibuyApplied"] is False
    assert result["worse2"]["totalCents"] == 600
    assert result["worse2"]["multibuyApplied"] is False
    assert result["worse3"]["totalCents"] == 900
    assert result["worse3"]["multibuyApplied"] is False
    assert result["equal2"]["totalCents"] == 500
    assert result["equal2"]["multibuyApplied"] is False
    assert result["clampZero"]["quantity"] == 1
    assert result["clampZero"]["totalCents"] == 300
    assert result["clampTwoHundred"]["quantity"] == 99
    assert result["clampTwoHundred"]["totalCents"] == 49 * 500 + 300
    assert result["clampTwoHundred"]["multibuyApplied"] is True
    assert result["noteQ1"] == "2 for $5.00 · needs 2"
    assert result["noteQ2"] == "2 for $5.00 applied"
    assert result["noteQ4"] == "2 × 2 for $5.00 applied"
    assert result["noteWorse2"] == "2 for $7.00 · not cheaper than singles"
    assert result["notePlain"] == ""
    assert result["compareQ1"] > 0
    assert result["compareQ2"] < 0


def test_pwa_group_price_fetch_removes_legacy_compare_contract():
    app_js = _web("app.js")
    styles = _web("styles.css")

    assert "/v1/compare" not in app_js
    assert "fetchCompare" in app_js

    fetch = _between(app_js, "function fetchListGroupPrices", "function planSavingsMarkup")
    assert "listPriceCache" in fetch
    assert "listPricePromises" in fetch
    assert "/v1/groups/${encodeURIComponent(slug)}/prices" in fetch
    assert "Promise.allSettled" in fetch
    assert "const comparisons = requestedEntries.map" in fetch
    assert "offers: Array.isArray(data.offers) ? data.offers : []" in fetch
    assert "cheapest: data.cheapest || null" in fetch
    assert "load_error" in fetch
    assert 'state.compare = { key, status: "ready", data: { comparisons }, error: null }' in fetch
    assert "mergeUnitVariantsFromPriceData(slug, data)" in fetch

    build = _between(app_js, "function buildListModel", "function activeListModel")
    assert "const quantity = listQuantity(slug)" in build
    assert "compareOffersForQuantity(offer, existing, quantity)" in build
    assert "compareOffersForQuantity(a, b, quantity)" in build
    assert "loadError: result.load_error || null" in build
    assert "offerCostForQuantity(p.offer, p.record.quantity).totalCents" in build
    assert "compareOffersForQuantity(offerA, offerB, record.quantity)" in build
    assert "for (const entry of state.list)" in build

    make_plan = _between(app_js, "function makePlan", "function buildListModel")
    assert "const quantity = clampListQuantity(record.quantity)" in make_plan
    assert "const cost = offerCostForQuantity(offer, quantity)" in make_plan
    assert "total += cost.totalCents" in make_plan
    assert "entry.cost.totalCents" in make_plan

    assert "Remove ${esc(item.name)} from my list" in app_js
    assert ".store-item__side" in styles


def test_pwa_price_intelligence_stats_30d_rendering_hooks():
    app_js = _web("app.js")
    styles = _web("styles.css")

    for marker in [
        "function normalizePriceStats",
        "function stats30dSummaryText",
        "function offerStats30dBadge",
        "function stats30dRowMarkup",
        "stats_30d",
    ]:
        assert marker in app_js, marker

    offers = _between(app_js, "function offersMarkup", "function resetOfferSheetState")
    assert "data?.stats_30d" in offers
    assert 'basis: "unit_price"' in offers
    assert "${statsRow}" in offers

    row = _between(app_js, "function offerCardMarkup", "function offersMarkup")
    assert "offerStats30dBadge(offer)" in row
    assert "chips.push(statsBadge)" in row

    product = _between(
        app_js,
        "async function renderProductDialogBody",
        "function openProductDialog",
    )
    assert "stats30dRowMarkup(history?.stats_30d" in product
    assert 'basis: "pack_price"' in product
    assert "currentCents: current?.price_cents" in product

    stats_helpers = _between(
        app_js,
        "// ── 30-day price intelligence helpers",
        "function safeExternalUrl",
    )
    assert "30-day low" in stats_helpers
    assert "30-day typical" in stats_helpers
    assert "Lowest in" in stats_helpers
    assert "days" in stats_helpers
    assert "sample_days" in stats_helpers
    assert "is_lowest_now" in stats_helpers

    for selector in [".stats-30d", ".stats-30d__text", ".badge--stat-low", ".badge--stat-typical"]:
        assert selector in styles, selector


@pytest.mark.skipif(NODE is None, reason="node is needed to run the JS stats helpers")
def test_pwa_stats_30d_helpers_render_honest_badges_in_node():
    app_js = _web("app.js")
    helpers = _between(
        app_js,
        "// ── 30-day price intelligence helpers",
        "function safeExternalUrl",
    )
    script = f"""
const source = {json.dumps(helpers)};
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (ch) => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}}[ch]));
const money = (cents) => {{
  const value = Number(cents);
  return Number.isFinite(value) ? `$${{(value / 100).toFixed(2)}}` : "—";
}};
const nullableCents = (value) => {{
  if (value == null || value === "") return null;
  const amount = Number(value);
  return Number.isFinite(amount) && amount >= 0 ? Math.round(amount) : null;
}};
const api = new Function(
  "esc",
  "money",
  "nullableCents",
  source + "\\nreturn {{ normalizePriceStats, stats30dSummaryText, offerStats30dBadge, stats30dRowMarkup }};"
)(esc, money, nullableCents);

const groupStats = {{ days: 30, basis: "unit_price", base_unit: "kg", low_cents: 150, high_cents: 260, average_cents: 180.4, typical_cents: 180, sample_days: 12, is_lowest_now: true }};
const productStats = {{ days: 30, basis: "pack_price", low_cents: 150, high_cents: 240, average_cents: 190, typical_cents: 180, sample_days: 8 }};
const out = {{
  nullStats: api.normalizePriceStats(null),
  emptyStats: api.normalizePriceStats({{}}),
  zeroSample: api.normalizePriceStats({{ low_cents: 150, typical_cents: 180, sample_days: 0 }}),
  normalized: api.normalizePriceStats(groupStats),
  summary: api.stats30dSummaryText(api.normalizePriceStats(groupStats), "/kg"),
  groupRow: api.stats30dRowMarkup(groupStats, {{ basis: "unit_price", unit: "kg" }}),
  groupRowNoLowest: api.stats30dRowMarkup({{ ...groupStats, is_lowest_now: false }}, {{ basis: "unit_price", unit: "kg" }}),
  productRow: api.stats30dRowMarkup(productStats, {{ basis: "pack_price", currentCents: 150 }}),
  productRowHigher: api.stats30dRowMarkup(productStats, {{ basis: "pack_price", currentCents: 220 }}),
  badgeLow: api.offerStats30dBadge({{ price_cents: 150, stats_30d: {{ low_cents: 150, typical_cents: 180 }} }}),
  badgeTypical: api.offerStats30dBadge({{ price_cents: 170, stats_30d: {{ low_cents: 150, typical_cents: 180 }} }}),
  badgeHigher: api.offerStats30dBadge({{ price_cents: 220, stats_30d: {{ low_cents: 150, typical_cents: 180 }} }}),
  badgeNone: api.offerStats30dBadge({{ price_cents: 150 }})
}};
process.stdout.write(JSON.stringify(out));
"""
    completed = subprocess.run(
        ["node", "-e", script],
        check=True,
        capture_output=True,
        text=True,
    )
    result = json.loads(completed.stdout)
    assert result["nullStats"] is None
    assert result["emptyStats"] is None
    assert result["zeroSample"] is None
    assert result["normalized"]["average_cents"] == 180
    assert result["summary"] == "30-day low $1.50/kg · typical $1.80/kg"
    assert "30-day low $1.50/kg · typical $1.80/kg" in result["groupRow"]
    assert "Lowest in 30 days" in result["groupRow"]
    assert "Lowest in 30 days" not in result["groupRowNoLowest"]
    assert "30-day low $1.50 · typical $1.80" in result["productRow"]
    assert "Lowest in 30 days" in result["productRow"]
    assert "Lowest in 30 days" not in result["productRowHigher"]
    assert "30-day low" in result["badgeLow"]
    assert "30-day typical" in result["badgeTypical"]
    assert result["badgeHigher"] == ""
    assert result["badgeNone"] == ""


def test_pwa_data_view_recent_runs_contract():
    app_js = _web("app.js")
    styles = _web("styles.css")

    for marker in [
        "runs: null",
        "runsLoading: false",
        "runsError: null",
        "runsSeq: 0",
        "function runSourceLabel",
        "function runOfferDetail",
        "function runRowMarkup",
        "function runsMarkup",
        "function fetchRuns",
        "function ensureRunsLoaded",
    ]:
        assert marker in app_js, marker

    refresh = _between(app_js, "async function refreshData", "// ── Toast, install prompt")
    assert 'api("/v1/runs?limit=20")' in refresh
    assert "runsResult" in refresh
    assert "state.runs = Array.isArray(runsResult.value?.runs)" in refresh

    runs = _between(app_js, "function runsMarkup", "async function fetchRuns")
    assert "Couldn’t load recent runs" in runs
    assert "Loading recent ingestion runs" in runs
    assert "No ingestion runs recorded yet" in runs
    assert "<table class=\"runs-table\">" in runs
    for heading in ["Source", "Status", "Started", "Offers", "Errors"]:
        assert heading in runs, heading

    row = _between(app_js, "function runRowMarkup", "function runsMarkup")
    assert "runSourceLabel(run)" in row
    assert "sourceStatusLabel(run?.status)" in row
    assert "timeAgoEl(run?.started_at)" in row
    assert "offers.total" in row
    assert "offers.detail" in row
    assert "error_count" in row

    view = _between(app_js, "function dataViewMarkup", "// ── Error / loading states")
    assert "Recent ingestion runs" in view
    assert 'id="runs-panel"' in view
    assert "${runsMarkup()}" in view
    assert "data-panel--runs" in view

    handlers = _between(app_js, "function handleAction", "function bindEvents")
    assert 'case "retry-runs": {' in handlers
    assert "fetchRuns()" in handlers

    for selector in [".data-main", ".runs-table-wrap", ".runs-table", ".run-source", ".run-meta", ".run-errors"]:
        assert selector in styles, selector


def test_pwa_data_dashboard_layout_contract():
    app_js = _web("app.js")
    styles = _web("styles.css")

    assert "function dataHealthMarkup" in app_js
    assert "data-health" in app_js
    assert "data-reference-grid" in app_js
    assert "data-layout" not in app_js
    assert "data-side" not in app_js
    assert "source-primary__metric" in app_js
    assert "<details class=\"source-details\">" in app_js
    assert "Schedule &amp; run details" in app_js
    assert "runsExpanded: false" in app_js
    assert "case \"toggle-runs\":" in app_js
    assert "runs.slice(0, 8)" in app_js
    assert "Show all ${runs.length} runs" in app_js
    assert "data-label=\"Source\"" in app_js
    assert "data-label=\"Offers\"" in app_js
    assert "state.runsExpanded = !state.runsExpanded" in app_js

    # Freshness copy reflects the current config windows.
    for phrase in ["ALDI 6 hours", "IGA Shop 15 hours", "Woolworths 14 hours", "Coles 36 hours"]:
        assert phrase in app_js, phrase
    for stale in ["ALDI 8 hours", "IGA 18 hours", "Coles 7 days"]:
        assert stale not in app_js, stale

    assert ".data-health" in styles
    assert ".data-reference-grid" in styles
    assert ".source-primary" in styles
    assert ".source-details" in styles
    assert ".runs-actions" in styles
    assert ".runs-table {" in styles
    assert "min-width: 600px" not in styles
    assert "content: attr(data-label)" in styles
    assert "@media (max-width: 760px)" in styles


def test_pwa_share_and_hash_query_state_contract():
    app_js = _web("app.js")
    styles = _web("styles.css")

    assert "function parseRoute" in app_js
    assert "function hashForRoute" in app_js
    assert "function routesEqual" in app_js
    assert "function applyRouteFilters" in app_js
    assert "function syncRouteHash" in app_js
    assert "function syncCatalogueHash" in app_js
    assert "function syncSpecialsHash" in app_js
    assert "history.replaceState" in app_js
    assert "new URLSearchParams(queryPart)" in app_js

    route_helpers = _between(app_js, "function parseRoute", "class ApiError")
    assert 'params.get("q")' in route_helpers
    assert 'params.get("sort")' in route_helpers
    assert 'params.get("retailer")' in route_helpers
    assert 'params.get("category")' in route_helpers
    assert "return query ? `#/?${query}` : \"#/\";" in route_helpers
    assert "return query ? `#/specials?${query}` : \"#/specials\";" in route_helpers
    assert "params.set(\"retailer\"" in route_helpers
    assert "params.set(\"sort\"" in route_helpers

    bind_catalogue = _between(app_js, "function bindCatalogueControls", "// ── Item detail dialog")
    assert "syncCatalogueHash()" in bind_catalogue

    bind_specials = _between(app_js, "function bindSpecialsControls", "function specialsViewMarkup")
    assert "syncSpecialsHash()" in bind_specials

    handlers = _between(app_js, "function handleAction", "function bindEvents")
    assert 'case "share-link": {' in handlers
    assert "shareCurrentUrl(" in handlers

    category_click = _between(app_js, "const categoryEl = target.closest", "const modeEl = target.closest")
    assert "syncCatalogueHash()" in category_click

    clear_specials = _between(app_js, 'case "filter-specials-retailer": {', 'case "clear-specials-search": {')
    assert "syncSpecialsHash()" in clear_specials
    clear_filters = _between(app_js, 'case "clear-specials-filters": {', 'case "load-more-specials": {')
    assert "syncSpecialsHash()" in clear_filters

    assert "function shareCurrentUrl" in app_js
    assert "navigator.share" in app_js
    assert "function copyTextToClipboard" in app_js
    assert 'toast("Link copied to clipboard")' in app_js
    copy_helper = _between(app_js, "async function copyTextToClipboard", "async function copyList")
    assert "fallbackCopy(text)" in copy_helper
    share_helper = _between(app_js, "async function shareUrl", "async function shareCurrentUrl")
    assert "copyTextToClipboard(url)" in share_helper
    assert "navigator.share({ title, text: text || title, url })" in share_helper

    sheet = _between(app_js, "function renderItemDialogBody", "async function openItemDialog")
    assert 'data-action="share-link"' in sheet
    product = _between(
        app_js,
        "async function renderProductDialogBody",
        "function openProductDialog",
    )
    assert 'data-action="share-link"' in product

    initial = _between(app_js, "function handleInitialRoute", "function handleHashChange")
    assert "applyRouteFilters(state.route)" in initial
    hash_change = _between(app_js, "function handleHashChange", "function onItemDialogClose")
    assert "routesEqual(previous, next)" in hash_change
    assert "applyRouteFilters(next)" in hash_change
    assert "fetchSpecials({ append: false })" in hash_change
    assert "fetchGroupsPage({ append: false })" in hash_change
    refresh = _between(app_js, "async function refreshData", "// ── Toast, install prompt")
    assert "applyRouteFilters(state.route)" in refresh


@pytest.mark.skipif(NODE is None, reason="node is needed to run the JS route helpers")
def test_pwa_route_query_helpers_roundtrip_in_node():
    app_js = _web("app.js")
    helpers = _between(app_js, "function parseRoute", "class ApiError")
    script = f"""
const source = {json.dumps(helpers)};
const SPECIALS_SORT_LABELS = {{ discount: "Biggest discount", unit: "Lowest unit price", ending: "Ending soon" }};
const GROUP_SORT_LABELS = {{ browse: "Browse order", name: "Name A–Z", unit: "Cheapest unit price", offers: "Most offers", recent: "Recently checked" }};
const location = {{ hash: "#/" }};
const state = {{ query: "", category: "all", specialsQuery: "", specialsSort: "discount", specialsRetailer: "all", specialsCategory: "all", route: null }};
const history = {{ state: null, replaceState() {{}} }};
const api = new Function(
  "location",
  "SPECIALS_SORT_LABELS",
  "GROUP_SORT_LABELS",
  "state",
  "history",
  source + "\\nreturn {{ parseRoute, hashForRoute, routesEqual }};"
)(location, SPECIALS_SORT_LABELS, GROUP_SORT_LABELS, state, history);

const parseHash = (hash) => {{
  location.hash = hash;
  return api.parseRoute();
}};
const out = {{
  home: parseHash("#/"),
  catalogueQuery: parseHash("#/?q=milk&category=dairy"),
  catalogueSort: parseHash("#/?q=milk&sort=unit"),
  catalogueSortBogus: parseHash("#/?sort=bogus"),
  catalogueDefaults: parseHash("#/?q=&category=all"),
  listShared: parseHash("#/list?items=bread:2,eggs:1"),
  specialsQuery: parseHash("#/specials?q=mango&sort=unit&retailer=coles&category=pantry"),
  specialsDefaults: parseHash("#/specials?sort=bogus&retailer=all&category=all"),
  item: parseHash("#/item/mangoes"),
  product: parseHash("#/product/abc123"),
  hashHome: api.hashForRoute({{ name: "catalogue" }}),
  hashCatalogue: api.hashForRoute({{ name: "catalogue", q: "milk", category: "dairy" }}),
  hashCatalogueSort: api.hashForRoute({{ name: "catalogue", q: "milk", sort: "unit" }}),
  hashCatalogueClean: api.hashForRoute({{ name: "catalogue", q: "  ", category: "all", sort: "browse" }}),
  hashListShared: api.hashForRoute({{ name: "list", items: "bread:2,eggs:1" }}),
  hashSpecials: api.hashForRoute({{ name: "specials", q: "mango", sort: "unit", retailer: "coles", category: "pantry" }}),
  hashSpecialsClean: api.hashForRoute({{ name: "specials", sort: "discount", retailer: "all", category: "all" }}),
  hashItem: api.hashForRoute({{ name: "item", slug: "mangoes" }}),
  equal: api.routesEqual({{ name: "catalogue", q: "milk" }}, {{ name: "catalogue", q: "milk", category: "all" }}),
  notEqual: api.routesEqual({{ name: "catalogue", q: "milk" }}, {{ name: "catalogue", q: "bread" }})
}};
process.stdout.write(JSON.stringify(out));
"""
    completed = subprocess.run(
        ["node", "-e", script],
        check=True,
        capture_output=True,
        text=True,
    )
    result = json.loads(completed.stdout)
    assert result["home"] == {"name": "catalogue"}
    assert result["catalogueQuery"] == {"name": "catalogue", "q": "milk", "category": "dairy"}
    assert result["catalogueSort"] == {"name": "catalogue", "q": "milk", "sort": "unit"}
    assert result["catalogueSortBogus"] == {"name": "catalogue"}
    assert result["catalogueDefaults"] == {"name": "catalogue"}
    assert result["listShared"] == {"name": "list", "items": "bread:2,eggs:1"}
    assert result["specialsQuery"] == {
        "name": "specials",
        "q": "mango",
        "sort": "unit",
        "retailer": "coles",
        "category": "pantry",
    }
    assert result["specialsDefaults"] == {"name": "specials"}
    assert result["item"] == {"name": "item", "slug": "mangoes"}
    assert result["product"] == {"name": "product", "publicId": "abc123"}
    assert result["hashHome"] == "#/"
    assert result["hashCatalogue"] == "#/?q=milk&category=dairy"
    assert result["hashCatalogueSort"] == "#/?q=milk&sort=unit"
    assert result["hashCatalogueClean"] == "#/"
    assert result["hashListShared"] == "#/list?items=bread%3A2%2Ceggs%3A1"
    assert result["hashSpecials"] == "#/specials?q=mango&sort=unit&retailer=coles&category=pantry"
    assert result["hashSpecialsClean"] == "#/specials"
    assert result["hashItem"] == "#/item/mangoes"
    assert result["equal"] is True
    assert result["notEqual"] is False


def test_pwa_shared_list_parser_sanitises_and_dedupes_in_node():
    app_js = _web("app.js")
    parser = _between(app_js, "function parseSharedList", "function buildListShareUrl")
    script = f"""
const source = {json.dumps(parser)};
const clampListQuantity = (value) => Math.min(99, Math.max(1, Math.floor(Number(value)) || 1));
const parse = new Function("clampListQuantity", source + "\\nreturn parseSharedList;")(clampListQuantity);
process.stdout.write(JSON.stringify({{
  parsed: parse("bread:2,eggs:1,bread:9,Bad Slug:2,unknown:999999,..:4,milk:0"),
  empty: parse("")
}}));
"""
    completed = subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True)
    result = json.loads(completed.stdout)
    assert result["parsed"] == [
        {"slug": "bread", "quantity": 2},
        {"slug": "eggs", "quantity": 1},
        {"slug": "unknown", "quantity": 99},
        {"slug": "milk", "quantity": 1},
    ]
    assert result["empty"] == []


def test_pwa_cross_site_ui_polish_contract():
    app_js = _web("app.js")
    styles = _web("styles.css")
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")

    # Legacy copy removed.
    for stale in [
        "There is no canonical item",
        "No canonical items yet",
        "mapped-item cadence",
        "fresh mapped offers",
        "fresh mapped offer",
        "AI-assisted seed",
        "Search ingredients",
    ]:
        assert stale not in app_js, stale
    assert "Search groceries, brands or a barcode" in app_js
    assert "Seeded recipe idea" in app_js

    # Plan tabs + explanation.
    assert 'label: "Best mix"' in app_js
    assert "Best mix uses up to two stores" in app_js
    assert ".plan-help" in styles

    # Specials expiry urgency + sticky filters.
    assert "function specialExpiryMarkup" in app_js
    assert "Ends today" in app_js and "Ends tomorrow" in app_js
    assert ".badge--ending" in styles
    assert 'class="specials-sticky"' in app_js
    assert ".specials-sticky" in styles
    assert "flex-wrap: nowrap" in styles

    # Catalogue sort + compact hero + search shortcut.
    assert "const GROUP_SORT_LABELS" in app_js
    assert 'id="catalogue-sort"' in app_js
    assert 'params.set("sort"' in app_js
    assert "function registerSearchShortcut" in app_js
    assert 'aria-keyshortcuts="/"' in app_js
    assert ".catalogue-tools" in styles
    assert "clamp(34px, 4.2vw, 54px)" in styles
    assert "clamp(32px, 4vw, 46px)" in styles

    # Recipes disclosure.
    assert 'class="recipe-disclosure"' in app_js
    assert "openRecipeSlugs" in app_js
    assert ".recipe-disclosure" in styles

    # Shareable list + print list.
    assert "function encodeSharedList" in app_js
    assert "function parseSharedList" in app_js
    assert "function buildListShareUrl" in app_js
    assert 'data-action="share-list"' in app_js
    assert 'data-action="print-list"' in app_js
    assert "window.print()" in app_js
    assert "@media print" in styles
    assert "☐" in styles

    # Shared price help dialog.
    assert 'id="price-help-dialog"' in index
    assert "How to read a cheapchop price" in index
    assert "function openPriceHelpDialog" in app_js
    assert 'data-action="open-price-help"' in app_js
    assert ".price-help-body" in styles

    # PWA update banner.
    assert 'id="update-banner"' in index
    assert "updatefound" in app_js
    assert "function showUpdateBanner" in app_js
    assert 'id="update-reload"' in index
    assert ".update-banner" in styles

    # Touch targets + tiny font floor.
    assert "@media (pointer: coarse)" in styles
    assert "min-width: 44px" in styles
    import re
    sizes = [float(val) for val in re.findall(r"font-size: ([0-9.]+)px", styles)]
    assert sizes and min(sizes) >= 10.0

    # Optional dark theme with system default and manual toggle.
    assert 'name="color-scheme" content="light dark"' in index
    assert 'id="theme-toggle"' in index
    assert 'cheapchop.theme.v1' in index
    assert 'cheapchop.theme.v1' in app_js
    assert "function applyTheme" in app_js
    assert "function initThemeToggle" in app_js
    assert 'prefers-color-scheme: dark' in index
    assert ':root[data-theme="dark"]' in styles
    assert '--surface: #211e19' in styles


def test_pwa_shell_version_bumped_for_batch():
    sw = _web("sw.js")
    assert "cheapchop-shell-v13" in sw
    assert "cheapchop-shell-v11" not in sw
    assert "cheapchop-shell-v10" not in sw
    assert "cheapchop-shell-v9" not in sw
    assert "cheapchop-shell-v8" not in sw
    assert "cheapchop-api-v1" in sw

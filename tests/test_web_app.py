from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cheapchop.api.app import create_app, resolve_web_dir
from cheapchop.settings import Settings

ROOT = Path(__file__).resolve().parents[1]


def make_client(session_factory, tmp_path, **settings_kwargs):
    settings = Settings(
        raw_data_dir=tmp_path / "raw",
        config_dir=tmp_path / "config",
        **settings_kwargs,
    )
    app = create_app(settings=settings, session_factory=session_factory)
    return TestClient(app), settings


def test_pwa_shell_is_served_at_root_without_shadowing_api(session_factory, tmp_path):
    test_client, _settings = make_client(session_factory, tmp_path)
    with test_client:
        index = test_client.get("/")
        assert index.status_code == 200
        assert index.headers["content-type"].startswith("text/html")
        assert index.headers["cache-control"] == "no-cache"
        assert 'id="app"' in index.text
        assert "manifest.webmanifest" in index.text
        assert 'name="theme-color"' in index.text
        assert "app.js" in index.text
        assert "config.js" in index.text
        assert 'data-nav-link="specials"' in index.text
        assert 'data-nav-link="recipes"' in index.text

        # The static mount is last, so API, docs and health keep precedence.
        assert test_client.get("/health").json() == {"status": "ok"}
        assert test_client.get("/v1/groups").status_code == 200
        assert test_client.get("/docs").status_code == 200


def test_pwa_assets_manifest_icons_and_service_worker(session_factory, tmp_path):
    test_client, _settings = make_client(session_factory, tmp_path)
    with test_client:
        for path, content_type in [
            ("/styles.css", "text/css"),
            ("/app.js", "javascript"),
            ("/config.js", "javascript"),
            ("/sw.js", "javascript"),
            ("/favicon.svg", "image/svg+xml"),
        ]:
            response = test_client.get(path)
            assert response.status_code == 200, path
            assert content_type in response.headers["content-type"], (path, response.headers)
            assert len(response.content) > 100
            assert response.headers["cache-control"] == "no-cache", path

        manifest_response = test_client.get("/manifest.webmanifest")
        assert manifest_response.status_code == 200
        assert manifest_response.headers["content-type"].startswith("application/manifest+json")
        assert manifest_response.headers["cache-control"] == "no-cache"
        manifest = json.loads(manifest_response.text)
        assert manifest["display"] == "standalone"
        assert manifest["start_url"] == "./"
        assert manifest["scope"] == "./"
        assert manifest["theme_color"]
        sizes = {(icon["sizes"], icon.get("purpose", "any")) for icon in manifest["icons"]}
        assert ("192x192", "any") in sizes
        assert ("512x512", "any") in sizes
        assert ("512x512", "maskable") in sizes
        for icon in manifest["icons"]:
            icon_response = test_client.get("/" + icon["src"].lstrip("./"))
            assert icon_response.status_code == 200, icon["src"]
            assert icon_response.headers["content-type"] == "image/png"
            assert icon_response.content.startswith(b"\x89PNG\r\n\x1a\n")

        sw = test_client.get("/sw.js").text
        assert "cheapchop-shell-v13" in sw
        assert "cheapchop-shell-v11" not in sw
        assert "cheapchop-shell-v10" not in sw
        assert "cheapchop-shell-v9" not in sw
        assert "cheapchop-shell-v8" not in sw
        assert "cheapchop-api-v1" in sw
        assert "X-Cheapchop-Cache" in sw
        # The offline shell must pre-cache every file it advertises.
        for asset in ["index.html", "styles.css", "app.js", "manifest.webmanifest"]:
            assert f'"./{asset}"' in sw


def test_pwa_has_no_api_token_ui():
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    for marker in ['id="token-button"', 'id="token-dialog"']:
        assert marker not in index, marker
    for marker in ["cheapchop.apiToken", "open-token", "updateTokenButton", "API token"]:
        assert marker not in app_js, marker


def test_pwa_assets_have_no_local_paths_or_secrets():
    for path in (ROOT / "web").rglob("*"):
        if not path.is_file() or path.suffix in {".png"}:
            continue
        text = path.read_text(encoding="utf-8")
        assert "/Users/" not in text, path
        assert "ghp_" not in text, path
        assert "CHEAPCHOP_API_TOKEN=" not in text or path.name in {"index.html", "app.js"}, path


def test_pwa_ux_copy_summary_and_watch_dialog_contract():
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    styles = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")

    # Hero stats read the top-level /v1/groups summary and fall back to loaded items.
    assert "catalogueSummary" in app_js
    assert "normalizeCatalogueSummary" in app_js
    assert "summary.listed_groups" in app_js
    assert "summary.comparable_groups" in app_js
    assert "summary.comparable_offers" in app_js
    assert "Comparable groups" in app_js
    assert "listed for browsing" in app_js
    assert "listed &amp; comparable" not in app_js

    # Category order follows CATEGORY_ORDER and places other/unknown last.
    assert 'CATEGORY_ORDER = ["produce", "protein", "dairy", "bakery", "pantry"]' in app_js
    assert 'other: "Other"' in app_js
    ordered = re.search(r"function orderedCategories\(\) \{(.*?)\n  \}", app_js, re.S)
    assert ordered and "categoryRank" in ordered.group(1)
    assert "CATEGORY_ORDER.length + 2" in app_js

    # Specials copy stays accurate about retailer offer dates.
    assert "ALDI runs its own drops" not in app_js
    assert "Fresh, comparable promotions grouped by store and category." in app_js
    assert "Dates come from each retailer’s own offer" in app_js

    # Recipes show pack-basis estimates and say so, with portion fallback copy.
    assert "`Est. ${money(recipe.estimated_total_cents)}`" not in app_js
    assert "`Pack cost ≈ ${money(recipe.estimated_total_cents)}`" in app_js
    assert "one full pack of each ingredient" in app_js
    assert "not the cost of the recipe portion" in app_js

    # Data view section heading reflects all source rows, including failed/blocked.
    assert "Source status" in app_js
    assert "Latest successful checks" not in app_js

    # Watch targets use a real dialog with inline validation, not window.prompt.
    for marker in [
        'id="watch-dialog"',
        'id="watch-form"',
        'id="watch-slug"',
        'id="watch-name"',
        'id="watch-target-input"',
        'id="watch-error"',
        'id="watch-remove"',
    ]:
        assert marker in index, marker
    watch_js = app_js.split("function openWatchDialog", 1)[1].split("async function checkWatches", 1)[0]
    assert "window.prompt" not in watch_js
    assert "prompt(" not in watch_js
    assert "Alert when" not in app_js
    assert "openWatchDialog" in app_js
    assert "showWatchError" in app_js
    assert "Notification.requestPermission" in app_js
    assert 'id="watch-list"' in app_js
    assert "remove-watch" in app_js
    for selector in [".watch-row", ".watch-list", ".watch-item", ".recipe-pack-note"]:
        assert selector in styles, selector


def test_pwa_specials_variants_and_recipe_portion_contracts():
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    styles = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")

    # Specials collapse same-price variants: show a compact badge only when variant_count > 1.
    assert "specialVariantCount" in app_js
    assert "item?.variant_count" in app_js
    specials = app_js.split("function specialCardMarkup", 1)[1].split("function updateSpecialsView", 1)[0]
    assert "specialVariantCount(item)" in specials
    assert "variantCount > 1" in specials
    assert "badge--variants" in specials
    assert "esc(variantCount)} options at this price" in specials
    assert ".badge--variants" in styles

    # Recipe meta shows portion estimate alongside pack cost, with independent fallback.
    assert "function nullableCents" in app_js
    recipes = app_js.split("function recipeCardMarkup", 1)[1].split("function updateRecipesView", 1)[0]
    assert "estimated_portion_total_cents" in recipes
    assert "estimated_total_cents" in recipes
    assert "portion_cost_cents" in recipes
    assert "portionCents != null ? `Recipe portion ≈ ${money(portionCents)}` : null" in recipes
    assert "recipe.estimated_total_cents != null ? `Pack cost ≈ ${money(recipe.estimated_total_cents)}` : null" in recipes
    assert "Portion ≈ ${money(ingredientPortion)}" in recipes
    assert "ingredientPortion != null" in recipes
    assert "recipe-ingredient__label" in recipes
    assert ".recipe-ingredient__portion" in styles
    assert ".recipe-ingredient__label" in styles

    # Explanatory copy covers portion estimates vs full-pack purchase cost, with old fallback copy.
    assert "share of each pack used" in recipes
    assert "you pay for full packs in store" in recipes
    assert "not the cost of the recipe portion" in recipes


def _pack_size_helper_source(app_js: str) -> str:
    start = app_js.index("// ── Pack size formatting")
    end = app_js.index("// ── Storage and state", start)
    return app_js[start:end]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is needed to run the JS pack-size helper")
def test_pwa_pack_size_helper_formats_fallback_and_avoids_duplicate_names():
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    helpers = _pack_size_helper_source(app_js)
    cases = [
        ["formatPackSize", {"size_text": "Each", "pack_quantity": 250, "pack_unit": "mL"}, "Pepsi Cola Soft Drink"],
        ["formatPackSize", {"size_text": "Each", "pack_quantity": 2, "pack_unit": "L"}, "Pepsi Cola Soft Drink"],
        ["formatPackSize", {"size_text": "Each", "pack_quantity": 2000, "pack_unit": "mL"}, "Pepsi Cola Soft Drink"],
        ["formatPackSize", {"size_text": "Each", "pack_quantity": 30, "pack_unit": "each"}, "Paper Towel"],
        ["formatPackSize", {"size_text": "Each", "pack_quantity": 1, "pack_unit": "each"}, "Cucumber"],
        ["formatPackSize", {"size_text": "1 Each", "pack_quantity": 375, "pack_unit": "g"}, "Greek Yoghurt"],
        ["formatPackSize", {"size_text": "ea", "pack_quantity": 750, "pack_unit": "g"}, "Muesli"],
        ["formatPackSize", {"size_text": "per each", "pack_quantity": 1, "pack_unit": "kg"}, "Apples"],
        ["formatPackSize", {"size_text": "750g"}, "Muesli"],
        ["formatPackSize", {"size_text": "Family Size", "pack_quantity": 250, "pack_unit": "mL"}, "Mangoes"],
        ["formatPackSize", {"size_text": "Each"}, "Cucumber"],
        ["formatPackSize", {}, "Cucumber"],
        ["formatPackSize", None, "Cucumber"],
        ["formatPackSize", {"size_text": "Each", "pack_quantity": 0, "pack_unit": "g"}, "Cucumber"],
        ["formatPackSize", {"size_text": "Each", "pack_quantity": 250, "pack_unit": "ml"}, "Pepsi Cola Soft Drink"],
        ["formatPackSize", {"size_text": "Each", "pack_quantity": 1500, "pack_unit": "g"}, "Flour"],
        ["formatPackSize", {"size_text": "Each", "pack_quantity": 1, "pack_unit": "bunch"}, "Herbs"],
        ["formatPackSize", {"size_text": "150g"}, "Milo Pouch 150g"],
        ["formatPackSize", {"size_text": "150 g"}, "MILO POUCH 150G"],
        ["formatPackSize", {"size_text": "Each", "pack_quantity": 250, "pack_unit": "mL"}, "Pepsi Cola 250mL"],
        ["formatPackSize", {"size_text": "Each", "pack_quantity": 2, "pack_unit": "each"}, "Eggs 2 Pack"],
        ["formatPackSize", {"size_text": "Each", "pack_quantity": 250, "pack_unit": "mL"}, "Pepsi 250 mL"],
        ["formatPackQuantity", 500, "G"],
        ["formatPackQuantity", 1000, "ml"],
        ["formatPackQuantity", 2, "each"],
        ["formatPackQuantity", 1.5, "each"],
        ["formatPackQuantity", 1, "each"],
        ["formatPackQuantity", None, "g"],
        ["isGenericSizeText", "Each"],
        ["isGenericSizeText", "EA."],
        ["isGenericSizeText", "250 g"],
        ["isGenericSizeText", ""],
    ]
    expected = [
        "250 mL",
        "2 L",
        "2 L",
        "30 pack",
        "",
        "375 g",
        "750 g",
        "1 kg",
        "750g",
        "Family Size",
        "",
        "",
        "",
        "",
        "250 mL",
        "1.5 kg",
        "1 bunch",
        "",
        "",
        "",
        "",
        "",
        "500 g",
        "1 L",
        "2 pack",
        "1.5 each",
        "",
        "",
        True,
        True,
        False,
        True,
    ]
    script = f"""
const source = {json.dumps(helpers)};
const api = new Function(source + "\\nreturn {{ formatPackSize, formatPackQuantity, isGenericSizeText }};")();
const cases = {json.dumps(cases)};
const results = cases.map(([method, ...args]) => api[method](...args));
process.stdout.write(JSON.stringify(results));
"""
    completed = subprocess.run(
        ["node", "-e", script],
        check=True,
        capture_output=True,
        text=True,
    )
    assert json.loads(completed.stdout) == expected


def test_pwa_pack_size_fallback_wiring():
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    styles = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")

    assert "function formatPackSize" in app_js
    assert "function formatPackQuantity" in app_js
    assert "function isGenericSizeText" in app_js
    for generic in ['"each"', '"ea"', '"per each"', '"1 each"']:
        assert generic in app_js, generic

    product_card = app_js.split("function productCardMarkup", 1)[1].split("function renderProductResults", 1)[0]
    assert "formatPackSize(product, product.name)" in product_card
    assert "product.size_text" not in product_card

    offer_card = app_js.split("function offerCardMarkup", 1)[1].split("function offersMarkup", 1)[0]
    assert "formatPackSize(offer, offer.name)" in offer_card
    assert "offer.size_text" not in offer_card

    specials = app_js.split("function specialCardMarkup", 1)[1].split("function updateSpecialsView", 1)[0]
    assert "formatPackSize(item, item.name)" in specials
    assert "item.size_text" not in specials

    recipes = app_js.split("function recipeCardMarkup", 1)[1].split("function updateRecipesView", 1)[0]
    assert "formatPackSize(offer, offer.name)" in recipes
    assert "offer.size_text" not in recipes

    product_detail = app_js.split("async function renderProductDialogBody", 1)[1].split("function openProductDialog", 1)[0]
    assert "formatPackSize(detail, detail.name)" in product_detail
    assert "detail.size_text" not in product_detail

    plan = app_js.split("function planMarkup", 1)[1].split("function missingMarkup", 1)[0]
    assert "formatPackSize(offer, offer.name)" in plan
    assert "offer.size_text" not in plan

    copy_text = app_js.split("function buildCopyText", 1)[1].split("function fallbackCopy", 1)[0]
    assert "formatPackSize(offer, offer.name)" in copy_text
    assert "offer.size_text" not in copy_text

    # Pack-size copy remains readable when brand/size wraps on narrow special cards.
    assert ".special-card__meta {" in styles
    assert "white-space: normal;" in styles


def test_pwa_unit_family_selector_contract():
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    styles = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")

    # Default catalogue requests collapse unit families into one representative card.
    group_query = app_js.split("function groupQueryString", 1)[1].split("async function fetchGroupsPage", 1)[0]
    assert 'collapse_units: "true"' in group_query
    assert "/v1/groups?${groupQueryString" in app_js
    assert "/v1/groups?${groupQueryString(0)}" in app_js

    # Cards show a compact multi-unit cue without nesting buttons.
    card = app_js.split("function itemCardMarkup", 1)[1].split("function heroMarkup", 1)[0]
    assert "unitVariantCount(item)" in card
    assert "variantCount > 1" in card
    assert "${variantCount} units" in card
    assert "<button" not in card.split("return `<button", 1)[1].split("</button>`", 1)[0]
    assert 'class="item-card__unit"' in card

    # Group sheet renders a unit selector near the header and keeps active slug via aria-pressed.
    selector_js = app_js.split("function unitVariantSelectorMarkup", 1)[1].split("// ── Storage and state", 1)[0]
    assert "unitVariants(item)" in selector_js
    assert "variants.length < 2" in selector_js
    assert 'return "";' in selector_js
    assert 'data-action="select-unit-variant"' in selector_js
    assert 'data-slug="${esc(variant.slug)}"' in selector_js
    assert 'aria-pressed="${active}"' in selector_js
    assert "unitVariantLabel(variant)" in selector_js
    assert 'return `per ${unit}`;' in app_js

    sheet = app_js.split("function renderItemDialogBody", 1)[1].split("async function openItemDialog", 1)[0]
    assert "unitVariantSelectorMarkup(item, slug)" in sheet
    assert "${unitSelector}" in sheet
    assert "data-action=\"toggle-list\" data-slug=\"${esc(slug)}\"" in sheet
    assert "data-action=\"watch-item\" data-slug=\"${esc(slug)}\"" in sheet

    # Price responses and direct links merge unit_variants into dialog items.
    assert "function mergeUnitVariantsFromPriceData" in app_js
    ensure_price = app_js.split("function ensurePrice", 1)[1].split("let priceObserver", 1)[0]
    assert "mergeUnitVariantsFromPriceData(slug, data)" in ensure_price
    open_item = app_js.split("async function openItemDialog", 1)[1].split("function selectUnitVariant", 1)[0]
    assert "mergeUnitVariantsFromPriceData(slug, data)" in open_item
    assert "normalizeGroup(group)" in open_item

    # Variant switches clear filters, replace the item hash (preserving return/back), and reuse openItemDialog.
    select = app_js.split("function selectUnitVariant", 1)[1].split("function historySparklineMarkup", 1)[0]
    assert "state.variantFilters = {}" in select
    assert "history.replaceState" in select
    assert "state.route = parseRoute()" in select
    assert "#/item/${encodeURIComponent(slug)}" in select
    assert "openItemDialog(slug)" in select
    assert 'case "select-unit-variant"' in app_js
    assert "selectUnitVariant(slug)" in app_js

    for selector in [".unit-variants", ".unit-variant-list", ".unit-variant-chip", '[aria-pressed="true"]']:
        assert selector in styles, selector


def _unit_variant_helper_source(app_js: str) -> str:
    start = app_js.index("// ── Pack size formatting")
    end = app_js.index("// ── Storage and state", start)
    return app_js[start:end]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is needed to run the JS unit-variant helpers")
def test_pwa_unit_variant_helpers_labels_selector_and_fallback():
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    helpers = _unit_variant_helper_source(app_js)
    script = f"""
const source = {json.dumps(helpers)};
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (ch) => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}}[ch]));
const api = new Function("esc", source + "\\nreturn {{ unitVariants, unitVariantCount, unitVariantLabel, unitVariantSelectorMarkup }};");
const helpers = api(esc);
const family = {{
  slug: "bread",
  name: "Bread",
  default_unit: "kg",
  unit_variants: [
    {{ slug: "bread", name: "Bread", default_unit: "kg", comparable_offer_count: 3, member_count: 4 }},
    {{ slug: "bread-each", name: "Bread (each)", default_unit: "each", comparable_offer_count: 2, member_count: 2 }}
  ]
}};
const result = {{
  labels: [
    helpers.unitVariantLabel({{ default_unit: "kg" }}),
    helpers.unitVariantLabel({{ default_unit: "L" }}),
    helpers.unitVariantLabel({{ default_unit: "l" }}),
    helpers.unitVariantLabel({{ default_unit: "each" }}),
    helpers.unitVariantLabel({{}})
  ],
  counts: [
    helpers.unitVariantCount(family),
    helpers.unitVariantCount({{}}),
    helpers.unitVariantCount({{ unit_variants: [null, {{ slug: "" }}, {{ slug: "a" }}] }})
  ],
  selector: helpers.unitVariantSelectorMarkup(family, "bread-each"),
  noVariants: helpers.unitVariantSelectorMarkup({{ slug: "x" }}, "x"),
  singleVariant: helpers.unitVariantSelectorMarkup({{ unit_variants: [{{ slug: "a", default_unit: "kg" }}] }}, "a")
}};
process.stdout.write(JSON.stringify(result));
"""
    completed = subprocess.run(
        ["node", "-e", script],
        check=True,
        capture_output=True,
        text=True,
    )
    result = json.loads(completed.stdout)
    assert result["labels"] == ["per kg", "per L", "per L", "per each", "per each"]
    assert result["counts"] == [2, 0, 1]
    selector = result["selector"]
    assert 'class="unit-variants"' in selector
    assert 'class="unit-variant-chip " data-action="select-unit-variant" data-slug="bread" aria-pressed="false"' in selector
    assert 'class="unit-variant-chip is-active" data-action="select-unit-variant" data-slug="bread-each" aria-pressed="true"' in selector
    assert ">per kg</button>" in selector
    assert ">per each</button>" in selector
    assert 'title="Bread (each)"' in selector
    assert selector.count('aria-pressed="true"') == 1
    assert result["noVariants"] == ""
    assert result["singleVariant"] == ""


def test_pwa_group_sheet_ux_contract():
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    styles = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")
    sw = (ROOT / "web" / "sw.js").read_text(encoding="utf-8")

    assert "cheapchop-shell-v13" in sw
    assert "cheapchop-shell-v11" not in sw
    assert "cheapchop-shell-v10" not in sw
    assert "cheapchop-shell-v9" not in sw
    assert "cheapchop-shell-v8" not in sw

    for marker in [
        "OFFER_INITIAL_LIMIT = 12",
        "OFFER_PAGE_STEP = 25",
        "OFFER_TOP_PICKS_MIN = 8",
        "offerMatchesSheetFilters",
        "sheetStoreCounts",
        "sheetVariantFacets",
        "sortSheetOffers",
        "sheetTopPicks",
        "windowOffers",
    ]:
        assert marker in app_js, marker

    offers = app_js.split("function offersMarkup", 1)[1].split("function renderItemDialogBody", 1)[0]
    for marker in [
        "offer-toolbar",
        "data-offer-search",
        "data-offer-sort",
        "filter-offer-store",
        "show-more-offers",
        "toggle-similar",
        "show-more-similar",
        "clear-offer-filters",
        "Top picks",
        "Cheapest by store",
        "Best overall",
        "sheetTopPicks",
        "windowOffers",
    ]:
        assert marker in offers, marker

    row = app_js.split("function offerCardMarkup", 1)[1].split("function offersMarkup", 1)[0]
    assert "offer-row" in row
    assert "formatPackSize(offer, offer.name)" in row
    assert "offer.size_text" not in row
    assert "View at ${esc(store)}" in row
    assert "Best overall" not in row  # passed in by caller for the top pick
    # Freshness is only badged when not fresh; normal rows stay quiet.
    assert 'fresh ? "" : `<span class="freshness-pill' in row
    assert "offer-thumb" in row
    assert "imageFrameMarkup(offer.image_url" in row
    assert 'className: "offer-thumb"' in row
    assert 'imgClass: "offer-thumb__image"' in row
    assert 'fallback: "🛒"' in row
    assert ".offer-thumb" in styles
    assert ".offer-thumb.image-frame" in styles

    for action in [
        'case "filter-offer-store"',
        'case "clear-offer-filters"',
        'case "show-more-offers"',
        'case "toggle-similar"',
        'case "show-more-similar"',
    ]:
        assert action in app_js, action

    assert "data-offer-search" in app_js
    assert "data-offer-sort" in app_js
    assert "resetOfferSheetState" in app_js
    assert "renderedSlug" in app_js
    assert "scrollTop" in app_js
    assert "offerSearch: \"\"" in app_js
    assert "offerStore: \"all\"" in app_js
    assert "offerSort: \"unit\"" in app_js
    assert "similarOpen: false" in app_js

    for selector in [
        ".offer-toolbar",
        "position: sticky",
        ".offer-chip",
        ".offer-row",
        ".top-picks",
        ".store-picks",
        ".offers-more",
        ".similar-block",
        ".similar-toggle",
    ]:
        assert selector in styles, selector


@pytest.mark.skipif(shutil.which("node") is None, reason="node is needed to run the group sheet offer helpers")
def test_pwa_group_sheet_offer_helpers_filter_sort_top_picks_and_window():
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    helpers = _unit_variant_helper_source(app_js)
    script = f"""
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (ch) => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}}[ch]));
const titleCase = (value) => String(value ?? "").split(/[\\s_-]+/).filter(Boolean).map((part) => part.charAt(0).toUpperCase() + part.slice(1)).join(" ");
const source = {json.dumps(helpers)};
const api = new Function("esc", "titleCase", source + "\\nreturn {{ offerMatchesSheetFilters, sheetStoreCounts, sheetVariantFacets, sortSheetOffers, sheetTopPicks, windowOffers, OFFER_INITIAL_LIMIT, OFFER_PAGE_STEP }};")(esc, titleCase);
const offer = (id, extra = {{}}) => ({{
  public_id: id,
  retailer_id: "iga",
  retailer_name: "IGA",
  name: `Product ${{id}}`,
  brand: "Brand",
  size_text: "180 g",
  price_cents: 500,
  unit_price_cents: 1000,
  base_unit: "kg",
  freshness: "fresh",
  is_comparable: true,
  confidence: 0.8,
  offer_kind: "regular",
  variant: {{}},
  ...extra
}});

const malt = offer("malt", {{
  retailer_id: "iga",
  name: "Maltesers 200g",
  brand: "Maltesers",
  size_text: "200 g",
  price_cents: 500,
  unit_price_cents: 1250,
  offer_kind: "promotion",
  promotion_label: "Better than 1/2 Price",
  variant: {{ variety: "milk", flavor: ["caramel", "milk"] }}
}});
const block = offer("block", {{
  retailer_id: "aldi",
  name: "Dairy Fine Milk Chocolate Block 180g",
  brand: "Dairy Fine",
  price_cents: 299,
  unit_price_cents: 1661,
  variant: {{ variety: "milk", form: "block" }}
}});
const dark = offer("dark", {{
  retailer_id: "coles",
  name: "Dark Chocolate Bar 100g",
  brand: "Lindt",
  size_text: "100 g",
  price_cents: 400,
  unit_price_cents: 4000,
  variant: {{ variety: "dark", form: "bar" }}
}});

const filtered = [
  api.offerMatchesSheetFilters(malt, {{ query: "maltesers 200g", store: "all", variantFilters: {{}} }}),
  api.offerMatchesSheetFilters(malt, {{ query: "maltesers 200g", store: "iga", variantFilters: {{ variety: "milk" }} }}),
  api.offerMatchesSheetFilters(malt, {{ query: "maltesers dark", store: "all", variantFilters: {{}} }}),
  api.offerMatchesSheetFilters(malt, {{ query: "1/2", store: "all", variantFilters: {{}} }}),
  api.offerMatchesSheetFilters(block, {{ query: "dairy", store: "iga", variantFilters: {{}} }}),
  api.offerMatchesSheetFilters(block, {{ query: "dairy", store: "aldi", variantFilters: {{ form: "block" }} }}),
  api.offerMatchesSheetFilters(dark, {{ query: "caramel", store: "all", variantFilters: {{}} }})
];

const countOffers = [
  offer("c1", {{ retailer_id: "iga", name: "Milk A", variant: {{ variety: "milk" }} }}),
  offer("c2", {{ retailer_id: "iga", name: "Milk B", variant: {{ variety: "milk" }} }}),
  offer("c3", {{ retailer_id: "aldi", name: "Milk C", variant: {{ variety: "milk" }} }}),
  offer("c4", {{ retailer_id: "coles", name: "Dark D", variant: {{ variety: "dark", form: "bar" }} }})
];
const counts = [...api.sheetStoreCounts(countOffers, {{ query: "milk", store: "coles", variantFilters: {{}} }}).entries()];
const facets = api.sheetVariantFacets(
  [
    offer("f1", {{ variant: {{ variety: "milk", form: "block" }} }}),
    offer("f2", {{ variant: {{ variety: "milk", form: "block" }} }}),
    offer("f3", {{ variant: {{ variety: "dark", form: "bar" }} }}),
    offer("f4", {{ variant: {{ form: "bar" }} }})
  ],
  {{ query: "", store: "all" }}
);

const sortable = [
  offer("s-stale", {{ retailer_id: "iga", freshness: "stale", is_comparable: false, price_cents: 100, unit_price_cents: 100 }}),
  offer("s-iga", {{ retailer_id: "iga", price_cents: 300, unit_price_cents: 900 }}),
  offer("s-coles", {{ retailer_id: "coles", price_cents: 200, unit_price_cents: 700 }}),
  offer("s-aldi", {{ retailer_id: "aldi", price_cents: 250, unit_price_cents: 800 }})
];
const sortedUnit = api.sortSheetOffers(sortable, "unit").map((o) => o.public_id);
const sortedPack = api.sortSheetOffers(sortable, "pack").map((o) => o.public_id);
const sortedStore = api.sortSheetOffers(sortable, "store").map((o) => o.public_id);

const picksOffers = [
  offer("p1", {{ retailer_id: "iga", unit_price_cents: 1200 }}),
  offer("p2", {{ retailer_id: "iga", unit_price_cents: 1500 }}),
  offer("p3", {{ retailer_id: "aldi", unit_price_cents: 1100 }}),
  offer("p4", {{ retailer_id: "aldi", unit_price_cents: 1300 }}),
  offer("p5", {{ retailer_id: "coles", unit_price_cents: 1600 }}),
  offer("p6", {{ retailer_id: "coles", unit_price_cents: 1400 }}),
  offer("p7", {{ retailer_id: "iga", unit_price_cents: 900 }}),
  offer("p8", {{ retailer_id: "aldi", unit_price_cents: 1000 }}),
  offer("p-stale", {{ retailer_id: "iga", freshness: "stale", is_comparable: false, unit_price_cents: 1 }}),
  offer("p-uncomp", {{ retailer_id: "iga", is_comparable: false, unit_price_cents: 2 }})
];
const picksVisible = api.sheetTopPicks(picksOffers, {{ query: "", store: "all", variantFilters: {{}} }}, "unit");
const picksQuery = api.sheetTopPicks(picksOffers, {{ query: "milk", store: "all", variantFilters: {{}} }}, "unit");
const picksStore = api.sheetTopPicks(picksOffers, {{ query: "", store: "aldi", variantFilters: {{}} }}, "unit");
const picksVariant = api.sheetTopPicks(picksOffers, {{ query: "", store: "all", variantFilters: {{ variety: "milk" }} }}, "unit");
const picksPack = api.sheetTopPicks(picksOffers, {{ query: "", store: "all", variantFilters: {{}} }}, "pack");
const picksSmall = api.sheetTopPicks(picksOffers.slice(0, 7), {{ query: "", store: "all", variantFilters: {{}} }}, "unit");

const win = api.windowOffers([1,2,3,4,5,6,7,8,9,10,11,12,13,14,15], 12);
const winAll = api.windowOffers([1,2,3], 12);
process.stdout.write(JSON.stringify({{
  filtered, counts, facets, sortedUnit, sortedPack, sortedStore,
  picksVisible: {{
    visible: picksVisible.visible,
    best: picksVisible.best && picksVisible.best.public_id,
    byStore: picksVisible.byStore.map((o) => [o.retailer_id, o.public_id]),
    total: picksVisible.total
  }},
  picksHidden: [picksQuery.visible, picksStore.visible, picksVariant.visible, picksPack.visible, picksSmall.visible],
  win: {{ visible: win.visible.length, total: win.total, showing: win.showing, hasMore: win.hasMore }},
  winAll: {{ visible: winAll.visible.length, total: winAll.total, showing: winAll.showing, hasMore: winAll.hasMore }},
  constants: [api.OFFER_INITIAL_LIMIT, api.OFFER_PAGE_STEP]
}}));
"""
    completed = subprocess.run(
        ["node", "-e", script],
        check=True,
        capture_output=True,
        text=True,
    )
    result = json.loads(completed.stdout)

    assert result["filtered"] == [True, True, False, True, False, True, False]
    assert result["counts"] == [["iga", 2], ["aldi", 1]]
    assert result["facets"] == [
        {"key": "variety", "label": "Variety", "values": [["milk", 2], ["dark", 1]]},
        {"key": "form", "label": "Form", "values": [["bar", 2], ["block", 2]]}
    ]
    assert result["sortedUnit"] == ["s-coles", "s-aldi", "s-iga", "s-stale"]
    assert result["sortedPack"] == ["s-coles", "s-aldi", "s-iga", "s-stale"]
    assert result["sortedStore"] == ["s-coles", "s-aldi", "s-iga", "s-stale"]
    assert result["picksVisible"] == {
        "visible": True,
        "best": "p7",
        "byStore": [["coles", "p6"], ["aldi", "p8"], ["iga", "p7"]],
        "total": 8,
    }
    assert result["picksHidden"] == [False, False, False, False, False]
    assert result["win"] == {"visible": 12, "total": 15, "showing": 12, "hasMore": True}
    assert result["winAll"] == {"visible": 3, "total": 3, "showing": 3, "hasMore": False}
    assert result["constants"] == [12, 25]



def test_pwa_catalogue_product_search_order_toggle_and_watch_badge_contract():
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    styles = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")

    catalogue = app_js.split("function catalogueMarkup", 1)[1].split("function updateCatalogueResults", 1)[0]
    assert 'id="product-results-section"' in catalogue
    assert 'id="item-grid"' in catalogue
    assert catalogue.index('id="product-results-section"') < catalogue.index('id="catalogue-meta"')
    assert catalogue.index('id="product-results-section"') < catalogue.index('id="item-grid"')
    assert ".product-results-section" in styles

    assert "PRODUCT_RESULTS_INITIAL = 4" in app_js
    assert "productResultsExpanded: false" in app_js
    assert "toggle-product-results" in app_js
    assert "Show all ${results.length}" in app_js
    assert "Show fewer" in app_js
    render_products = app_js.split("function renderProductResults", 1)[1].split("function scheduleProductSearch", 1)[0]
    assert "productResultsExpanded" in render_products
    assert "toggle-product-results" in render_products
    assert "PRODUCT_RESULTS_INITIAL" in render_products

    product_card = app_js.split("function productCardMarkup", 1)[1].split("function renderProductResults", 1)[0]
    assert 'data-store="${esc(product.retailer_id)}"' in product_card
    assert 'data-offer-id="${esc(product.public_id)}"' in product_card

    item_card = app_js.split("function itemCardMarkup", 1)[1].split("function heroMarkup", 1)[0]
    assert 'data-watch-badge="${esc(item.slug)}"' in item_card
    assert "Watching ≤" in app_js
    assert "function updateWatchBadges" in app_js
    assert "function updateWatchCardMarkers" in app_js
    assert index.count("js-watch-count") >= 2
    assert ".item-card__watch" in styles


def test_pwa_group_sheet_deep_link_context_and_focus_offer_contract():
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    styles = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")

    for marker in [
        "pendingSheetContext: null",
        "focusOfferId: null",
        "focusOfferScrolled: false",
        "similarAutoDismissed: false",
    ]:
        assert marker in app_js, marker

    open_item = app_js.split('case "open-item": {', 1)[1].split('case "open-product": {', 1)[0]
    assert 'getAttribute("data-store")' in open_item
    assert 'getAttribute("data-offer-id")' in open_item
    assert "state.pendingSheetContext = {" in open_item
    assert "slug" in open_item and "store" in open_item and "offerId" in open_item

    open_dialog = app_js.split("async function openItemDialog", 1)[1].split("function selectUnitVariant", 1)[0]
    assert "state.pendingSheetContext" in open_dialog
    assert 'state.offerStore = pending.store || "all"' in open_dialog
    assert "state.focusOfferId = pending.offerId || null" in open_dialog
    assert "state.focusOfferScrolled = false" in open_dialog
    assert "state.pendingSheetContext = null" in open_dialog

    reset = app_js.split("function resetOfferSheetState", 1)[1].split("function renderItemDialogBody", 1)[0]
    assert "state.focusOfferId = null" in reset
    assert "state.focusOfferScrolled = false" in reset
    assert "state.similarAutoDismissed = false" in reset

    offers = app_js.split("function offersMarkup", 1)[1].split("function resetOfferSheetState", 1)[0]
    assert "state.focusOfferId" in offers
    assert "focusWindowLimit" in offers
    row = app_js.split("function offerCardMarkup", 1)[1].split("function offersMarkup", 1)[0]
    assert 'data-offer-id="${esc(offer.public_id)}"' in row
    assert "is-focused" in row
    assert 'state.focusOfferId === offer.public_id' in row or "state.focusOfferId" in row
    assert "scrollIntoView({ block: \"center\" })" in app_js
    assert "requestAnimationFrame" in app_js
    assert ".offer-row.is-focused" in styles

    specials = app_js.split("function specialCardMarkup", 1)[1].split("function updateSpecialsView", 1)[0]
    assert 'data-store="${esc(item.retailer_id)}"' in specials
    assert 'data-offer-id="${esc(item.public_id)}"' in specials

    recipes = app_js.split("function recipeCardMarkup", 1)[1].split("function updateRecipesView", 1)[0]
    assert 'data-store="${esc(recipe.retailer_id)}"' in recipes
    assert 'data-offer-id="${esc(offer.public_id)}"' in recipes
    assert 'data-offer-id="${esc(item.offer.public_id)}"' in recipes

    plan = app_js.split("function planMarkup", 1)[1].split("function missingMarkup", 1)[0]
    assert 'data-store="${esc(group.retailerId)}"' in plan
    assert 'data-offer-id="${esc(offer.public_id)}"' in plan


def test_pwa_my_list_remove_and_recipe_add_contract():
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    styles = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")

    plan = app_js.split("function planMarkup", 1)[1].split("function missingMarkup", 1)[0]
    assert 'data-action="remove-from-list"' in plan
    assert 'aria-label="Remove ${esc(item.name)} from my list"' in plan
    assert "store-item__side" in plan
    assert ".store-item__side" in styles

    recipes = app_js.split("function recipeCardMarkup", 1)[1].split("function updateRecipesView", 1)[0]
    assert 'data-action="add-recipe-to-list"' in recipes
    assert 'data-slugs="${esc(ingredientSlugs.join(","))}"' in recipes
    assert "All ingredients in my list" in recipes
    assert "Add ingredients to my list" in recipes
    assert "missing ingredient" in recipes
    assert "recipeIngredientSlugs(recipe)" in recipes
    assert "missingRecipeSlugs(recipe, state.list)" in recipes
    assert ".recipe-card__actions" in styles

    handler = app_js.split('case "add-recipe-to-list": {', 1)[1].split('case "install-app": {', 1)[0]
    assert "saveList()" in handler
    assert "updateListBadges()" in handler
    assert "updateRecipesView()" in handler
    assert "toast(" in handler
    assert "data-slugs" in handler


def test_pwa_watchlist_surfacing_contract():
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    styles = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")

    assert index.count('class="count-badge js-watch-count"') >= 2
    assert index.count("js-watch-count") >= 2

    assert "function updateWatchBadges" in app_js
    assert "$$(\".js-watch-count\")" in app_js
    init_js = app_js.split("function init()", 1)[1].split("init();", 1)[0]
    assert "updateWatchBadges()" in init_js
    assert "updateWatchCardMarkers()" in init_js

    refresh = app_js.split("function refreshWatchUi", 1)[1].split("function openWatchDialog", 1)[0]
    assert 'const list = $("#watch-list")' in refresh
    assert '$("#list-watch-list")' in refresh
    assert "updateWatchBadges()" in refresh
    assert "updateWatchCardMarkers()" in refresh

    list_view = app_js.split("function listViewMarkup", 1)[1].split("function removeListItem", 1)[0]
    assert 'id="list-watch-list"' in list_view
    assert "watchesMarkup()" in list_view

    watches = app_js.split("function watchesMarkup", 1)[1].split("function refreshWatchUi", 1)[0]
    assert "watchNowSuffix(entry)" in watches
    assert "now ${money(cheapest.price_cents)}" in app_js
    assert ".list-watches" in styles


def test_pwa_specials_search_sort_and_store_link_contract():
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    styles = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")

    for marker in [
        'specialsQuery: ""',
        'specialsSort: "discount"',
        "specialsSearchSeq: 0",
        "specialsSearchTimer: null",
    ]:
        assert marker in app_js, marker

    view = app_js.split("function specialsViewMarkup", 1)[1].split("function specialCardMarkup", 1)[0]
    assert 'id="specials-search"' in view
    assert 'id="specials-sort"' in view
    assert 'data-action="clear-specials-search"' in view
    assert "SPECIALS_SORT_LABELS" in view

    query = app_js.split("function specialsQueryString", 1)[1].split("async function fetchSpecials", 1)[0]
    assert "buildSpecialsParams" in query
    assert "q: state.specialsQuery" in query
    assert "sort: state.specialsSort" in query
    assert "retailer: state.specialsRetailer" in query
    assert "category: state.specialsCategory" in query

    fetch = app_js.split("async function fetchSpecials", 1)[1].split("function ensureSpecialsLoaded", 1)[0]
    assert "specialsQueryString(offset)" in fetch
    assert "append ? (state.specials || []).length : 0" in fetch
    assert "if (!append) state.specials = null" in fetch

    assert "function bindSpecialsControls" in app_js
    bind = app_js.split("function bindSpecialsControls", 1)[1].split("function specialCardMarkup", 1)[0]
    assert "specialsQuery" in bind
    assert "specialsSearchTimer" in bind
    assert "250" in bind
    assert 'getElementById' not in bind  # uses $(id) helper
    assert "$(\"#specials-search\")" in bind
    assert "$(\"#specials-sort\")" in bind

    specials = app_js.split("function specialCardMarkup", 1)[1].split("function updateSpecialsView", 1)[0]
    assert "safeExternalUrl(item.product_url)" in specials
    assert "View at ${esc(store)}" in specials
    assert 'class="special-card__actions"' in specials
    assert ".special-card__actions" in styles

    handlers = app_js.split("function handleAction", 1)[1].split("function bindEvents", 1)[0]
    assert 'case "clear-specials-search"' in handlers
    assert 'case "clear-specials-filters"' in handlers
    clear_filters = handlers.split('case "clear-specials-filters": {', 1)[1].split('case "load-more-specials": {', 1)[0]
    assert "state.specialsQuery = \"\"" in clear_filters
    assert "state.specialsRetailer = \"all\"" in clear_filters
    assert "state.specialsCategory = \"all\"" in clear_filters
    assert "state.specialsSort = \"discount\"" in clear_filters
    assert "state.specialsQuery" in handlers


def test_pwa_group_sheet_similar_auto_focus_and_aria_contract():
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    styles = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")

    offers = app_js.split("function offersMarkup", 1)[1].split("function resetOfferSheetState", 1)[0]
    assert "shouldAutoOpenSimilar" in offers
    assert "similarAutoDismissed" in offers
    assert 'data-auto-open="${similarAuto ? "true" : "false"}"' in offers or "data-auto-open" in offers
    assert "Similar products matching your filters" in offers
    assert 'aria-live="polite"' in offers
    assert "aria-expanded" in offers

    toggle = app_js.split('case "toggle-similar": {', 1)[1].split('case "show-more-similar": {', 1)[0]
    assert "data-auto-open" in toggle
    assert "state.similarAutoDismissed" in toggle
    assert "state.similarOpen" in toggle

    assert app_js.count("state.similarAutoDismissed = false") >= 4
    assert "function focusSheetControl" in app_js
    for action, next_action, expected in [
        ("filter-variant", "clear-variants", "focusSheetControl"),
        ("filter-offer-store", "clear-offer-filters", "focusSheetControl"),
        ("clear-offer-filters", "show-more-offers", "[data-offer-search]"),
    ]:
        block = app_js.split(f'case "{action}": {{', 1)[1].split(f'case "{next_action}": {{', 1)[0]
        assert expected in block, action
        assert "state.similarAutoDismissed = false" in block, action
    assert "state.similarAutoDismissed = false" in app_js.split('const input = event.target?.closest?.("[data-offer-search]")', 1)[1].split("});", 1)[0]
    assert ".similar-block" in styles and ".similar-toggle" in styles


@pytest.mark.skipif(shutil.which("node") is None, reason="node is needed to run the JS specials and recipe helpers")
def test_pwa_specials_and_recipe_helpers():
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    helpers = _unit_variant_helper_source(app_js)
    script = f"""
const source = {json.dumps(helpers)};
const api = new Function(source + "\\nreturn {{ buildSpecialsParams, recipeIngredientSlugs, missingRecipeSlugs, SPECIALS_SORT_LABELS }};")();
const recipe = {{
  ingredients: [
    {{ group_slug: "pasta" }},
    {{ group_slug: "tomato" }},
    {{ group_slug: "pasta" }},
    {{ group_slug: null }},
    {{}}
  ]
}};
process.stdout.write(JSON.stringify({{
  defaultParams: Object.fromEntries(new URLSearchParams(api.buildSpecialsParams({{}}))),
  searchParams: Object.fromEntries(new URLSearchParams(api.buildSpecialsParams({{
    q: "  mango ",
    sort: "unit",
    retailer: "coles",
    category: "produce",
    offset: 60
  }}))),
  endingParams: Object.fromEntries(new URLSearchParams(api.buildSpecialsParams({{
    q: "milk",
    sort: "ending",
    retailer: "all",
    category: "all",
    offset: 0
  }}))),
  badSortParams: Object.fromEntries(new URLSearchParams(api.buildSpecialsParams({{ sort: "nonsense" }}))),
  labels: api.SPECIALS_SORT_LABELS,
  slugs: api.recipeIngredientSlugs(recipe),
  missingAll: api.missingRecipeSlugs(recipe, []),
  missingSome: api.missingRecipeSlugs(recipe, ["pasta"]),
  missingNone: api.missingRecipeSlugs(recipe, ["pasta", "tomato"]),
  missingEmpty: api.missingRecipeSlugs({{}}, ["pasta"])
}}));
"""
    completed = subprocess.run(
        ["node", "-e", script],
        check=True,
        capture_output=True,
        text=True,
    )
    result = json.loads(completed.stdout)
    assert result["defaultParams"] == {"limit": "60", "offset": "0", "sort": "discount"}
    assert result["searchParams"] == {
        "limit": "60",
        "offset": "60",
        "q": "mango",
        "sort": "unit",
        "retailer": "coles",
        "category": "produce",
    }
    assert result["endingParams"] == {
        "limit": "60",
        "offset": "0",
        "q": "milk",
        "sort": "ending",
    }
    assert result["badSortParams"]["sort"] == "discount"
    assert result["labels"] == {
        "discount": "Biggest discount",
        "unit": "Lowest unit price",
        "ending": "Ending soon",
    }
    assert result["slugs"] == ["pasta", "tomato"]
    assert result["missingAll"] == ["pasta", "tomato"]
    assert result["missingSome"] == ["tomato"]
    assert result["missingNone"] == []
    assert result["missingEmpty"] == []


@pytest.mark.skipif(shutil.which("node") is None, reason="node is needed to run the JS sheet focus-window helpers")
def test_pwa_sheet_focus_window_and_similar_auto_helpers():
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    helpers = _unit_variant_helper_source(app_js)
    script = f"""
const source = {json.dumps(helpers)};
const api = new Function(source + "\\nreturn {{ focusWindowLimit, shouldAutoOpenSimilar }};")();
const offers = [
  {{ public_id: "a" }},
  {{ public_id: "b" }},
  {{ public_id: "c" }},
  {{ public_id: "d" }}
];
process.stdout.write(JSON.stringify({{
  base: api.focusWindowLimit(offers, 2, null),
  within: api.focusWindowLimit(offers, 2, "b"),
  beyond: api.focusWindowLimit(offers, 2, "d"),
  missing: api.focusWindowLimit(offers, 2, "zzz"),
  autoTrue: api.shouldAutoOpenSimilar({{ hasActiveFilters: true, comparableCount: 0, similarCount: 2, dismissed: false }}),
  autoNoFilters: api.shouldAutoOpenSimilar({{ hasActiveFilters: false, comparableCount: 0, similarCount: 2, dismissed: false }}),
  autoComparable: api.shouldAutoOpenSimilar({{ hasActiveFilters: true, comparableCount: 1, similarCount: 2, dismissed: false }}),
  autoNoSimilar: api.shouldAutoOpenSimilar({{ hasActiveFilters: true, comparableCount: 0, similarCount: 0, dismissed: false }}),
  autoDismissed: api.shouldAutoOpenSimilar({{ hasActiveFilters: true, comparableCount: 0, similarCount: 2, dismissed: true }})
}}));
"""
    completed = subprocess.run(
        ["node", "-e", script],
        check=True,
        capture_output=True,
        text=True,
    )
    result = json.loads(completed.stdout)
    assert result == {
        "base": 2,
        "within": 2,
        "beyond": 4,
        "missing": 2,
        "autoTrue": True,
        "autoNoFilters": False,
        "autoComparable": False,
        "autoNoSimilar": False,
        "autoDismissed": False,
    }

def test_resolve_web_dir_works_from_foreign_cwd(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    settings = Settings(raw_data_dir=tmp_path / "raw", config_dir=tmp_path / "config")
    assert resolve_web_dir(settings) == ROOT / "web"


def test_token_auth_and_cors_for_separately_hosted_pwa(session_factory, tmp_path):
    origin = "https://cheapchop-pwa.example.test"
    test_client, _settings = make_client(
        session_factory,
        tmp_path,
        api_token="secret-token",
        cors_origins=origin,
    )
    with test_client:
        # Static shell stays public; /v1 is protected.
        assert test_client.get("/").status_code == 200
        assert test_client.get("/manifest.webmanifest").status_code == 200
        assert test_client.get("/health").status_code == 200

        preflight = test_client.options(
            "/v1/groups",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-origin"] == origin
        assert "GET" in preflight.headers["access-control-allow-methods"]

        denied = test_client.get("/v1/groups", headers={"Origin": origin})
        assert denied.status_code == 401
        assert denied.json()["error"]["code"] == "unauthorized"
        assert denied.headers["access-control-allow-origin"] == origin

        allowed = test_client.get(
            "/v1/groups",
            headers={"Origin": origin, "Authorization": "Bearer secret-token"},
        )
        assert allowed.status_code == 200
        assert allowed.headers["access-control-allow-origin"] == origin
        assert "x-cheapchop-cache" in allowed.headers.get("access-control-expose-headers", "").lower()

        wrong_origin = test_client.get(
            "/v1/groups",
            headers={"Origin": "https://evil.example.test", "Authorization": "Bearer secret-token"},
        )
        assert wrong_origin.status_code == 200
        assert "access-control-allow-origin" not in wrong_origin.headers


@pytest.mark.skipif(shutil.which("node") is None, reason="node is needed to run the run-summary helper")
def test_pwa_source_run_summary_shows_catalogue_tracked_and_manual():
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    start = app_js.index("function sourceRunSummary(")
    end = app_js.index("\n  function ", start + 1)
    source = app_js[start:end]
    script = f"""
const plural = (count, word) => `${{count}} ${{word}}${{count === 1 ? "" : "s"}}`;
const sourceRunSummary = new Function("plural", {json.dumps(source)} + "\\nreturn sourceRunSummary;")(plural);
const out = {{
  catalogue: sourceRunSummary({{offer_count: 57, catalogue_offer_count: 57, tracked_offer_count: 0, manual_offer_count: 0, request_count: 1, error_count: 0}}),
  mixed: sourceRunSummary({{offer_count: 12, catalogue_offer_count: 10, tracked_offer_count: 2, manual_offer_count: 0, request_count: 2, error_count: 0}}),
  manual: sourceRunSummary({{offer_count: 2, catalogue_offer_count: 0, tracked_offer_count: 0, manual_offer_count: 2, request_count: 1, error_count: 0}}),
  legacy: sourceRunSummary({{offer_count: 57, request_count: 1, error_count: 0}})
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
    assert result["catalogue"] == "57 catalogue · 0 tracked · 1 request · 0 errors"
    assert result["mixed"] == "10 catalogue · 2 tracked · 2 requests · 0 errors"
    assert result["manual"] == "0 catalogue · 0 tracked · 2 manual · 1 request · 0 errors"
    assert result["legacy"] == "57 offers · 1 request · 0 errors"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is needed to run the inventory helpers")
def test_pwa_inventory_and_sweep_progress_helpers():
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    parts_start = app_js.index("function inventoryParts(")
    parts_end = app_js.index("\n  function ", parts_start + 1)
    parts_source = app_js[parts_start:parts_end]
    start = app_js.index("function inventorySummary(")
    end = app_js.index("\n  function ", start + 1)
    source = app_js[start:end]
    sweep_start = app_js.index("function sweepProgressText(")
    sweep_end = app_js.index("\n  function ", sweep_start + 1)
    sweep_source = app_js[sweep_start:sweep_end]
    script = f"""
const helpers = {json.dumps(parts_source + ";" + source + ";" + sweep_source)};
const api = new Function(helpers + ";return {{ inventorySummary, sweepProgressText }};")();
const out = {{
  coles: api.inventorySummary({{total: 2, fresh: 2, by_tier: {{tracked: {{total: 1, fresh: 1}}, catalogue: {{total: 1, fresh: 1}}, manual: {{total: 0, fresh: 0}}}}}}),
  empty: api.inventorySummary({{total: 0, fresh: 0, by_tier: {{}}}}),
  running: api.sweepProgressText({{status: "running", succeeded_pages: 8, expected_pages: 709}}),
  complete: api.sweepProgressText({{status: "complete", succeeded_pages: 100, expected_pages: 100}}),
  none: api.sweepProgressText(null)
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
    assert result["coles"] == "2 fresh / 2 current · 1/1 tracked · 1/1 catalogue"
    assert result["empty"] == "No current prices"
    assert result["running"] == "Crawl in progress: 8/709 pages (1%)"
    assert result["complete"] == "Crawl complete: 100/100 pages (100%)"
    assert result["none"] == ""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from cheapchop.adapters import WoolworthsAdapter
from cheapchop.ingestion.adapters.base import ParseError, PlanContext, RawResponse
from cheapchop.ingestion.schemas import FetchRequest

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "woolworths"
BASE = "https://browse.woolworths.com.au"
NOW = datetime(2026, 12, 31, 5, 0, tzinfo=timezone.utc)


def _adapter(**config):
    defaults = {
        "base_url": BASE,
        "api_version": "2026-01",
        "storefront_access_token": "tok",
        "state": "NSW",
        "page_size": 250,
        "max_pages": 5,
    }
    defaults.update(config)
    return WoolworthsAdapter(config=defaults)


def _response(name: str, request: FetchRequest) -> RawResponse:
    return RawResponse(
        request=request,
        url=request.url,
        status_code=200,
        content_type="application/json",
        body=(FIXTURES / name).read_bytes(),
        fetched_at=NOW,
    )


def _json_response(payload: dict) -> RawResponse:
    request = FetchRequest(
        key="woolworths:catalogue:page=1",
        url=f"{BASE}/api/2026-01/graphql.json",
        kind="catalogue",
    )
    return RawResponse(
        request=request,
        url=request.url,
        status_code=200,
        content_type="application/json",
        body=json.dumps(payload).encode(),
        fetched_at=NOW,
    )


def _product(**overrides) -> dict:
    payload = {
        "id": "gid://shopify/Product/900",
        "handle": "sample-product-900",
        "title": "Sample Product 500g",
        "description": "Product: Sample Product 500g",
        "vendor": "Woolworths",
        "productType": "SAMPLE",
        "tags": ["browse:pantry", "ww-range-nsw"],
        "availableForSale": True,
        "onlineStoreUrl": "https://browse.woolworths.com.au/products/sample-product-900",
        "featuredImage": {"url": "https://cdn.shopify.com/s/files/sample.jpg", "altText": None},
        "variants": {
            "nodes": [
                {
                    "id": "gid://shopify/ProductVariant/9001",
                    "title": "Default Title",
                    "sku": "900",
                    "barcode": "9300000000900",
                    "availableForSale": True,
                    "price": {"amount": "4.5"},
                    "compareAtPrice": None,
                    "unitPrice": {"amount": "9.0"},
                    "unitPriceMeasurement": {
                        "quantityUnit": "G",
                        "quantityValue": 500,
                        "referenceUnit": "G",
                        "referenceValue": 100,
                    },
                }
            ]
        },
    }
    payload.update(overrides)
    return payload


def _payload(*products, has_next=False, cursor=None) -> dict:
    return {
        "data": {
            "products": {
                "nodes": list(products),
                "pageInfo": {"hasNextPage": has_next, "endCursor": cursor},
            }
        }
    }


def test_plan_requests_returns_first_catalogue_page():
    adapter = _adapter()

    requests = adapter.plan_requests(PlanContext())

    assert len(requests) == 1
    request = requests[0]
    assert request.key == "woolworths:catalogue:page=1"
    assert request.kind == "catalogue"
    assert request.method == "GET"
    assert request.headers == {
        "Accept": "application/json",
        "X-Shopify-Storefront-Access-Token": "tok",
    }
    assert "/api/2026-01/graphql.json" in request.url
    query = parse_qs(urlparse(request.url).query)["query"][0]
    assert 'first: 250, query: "tag:ww-range-nsw"' in query
    assert adapter.catalogue_complete is False


def test_follow_up_requests_pages_with_cursor_and_marks_completion():
    adapter = _adapter()
    first = adapter.plan_requests(PlanContext())[0]

    next_requests = adapter.follow_up_requests(_response("catalogue_page1.json", first), first)

    assert len(next_requests) == 1
    page2 = next_requests[0]
    assert page2.key == "woolworths:catalogue:page=2"
    assert parse_qs(urlparse(page2.url).query)["query"][0].count(
        'after: "cursor-page-2"'
    ) == 1
    assert adapter.catalogue_complete is False

    assert adapter.follow_up_requests(_response("catalogue_page2.json", page2), page2) == []
    assert adapter.catalogue_complete is True

    # Invalid response never marks the crawl complete.
    adapter2 = _adapter()
    first2 = adapter2.plan_requests(PlanContext())[0]
    bad = RawResponse(
        request=first2,
        url=first2.url,
        status_code=200,
        content_type="application/json",
        body=b"<html>challenge</html>",
        fetched_at=NOW,
    )
    assert adapter2.follow_up_requests(bad, first2) == []
    assert adapter2.catalogue_complete is False

    # max_pages stops pagination without claiming completion.
    capped = _adapter(max_pages=1)
    first_capped = capped.plan_requests(PlanContext())[0]
    assert capped.follow_up_requests(_response("catalogue_page1.json", first_capped), first_capped) == []
    assert capped.catalogue_complete is False


def test_parse_catalogue_page_maps_offers():
    adapter = _adapter()
    request = adapter.plan_requests(PlanContext())[0]

    offers = adapter.parse(_response("catalogue_page1.json", request), request)

    by_sku = {offer.external_sku: offer for offer in offers}
    assert set(by_sku) == {"186155", "700001", "700002", "756025"}

    blueberries = by_sku["186155"]
    assert blueberries.retailer_id == "woolworths"
    assert blueberries.name == "Blueberries Punnet 300g"
    assert blueberries.brand == "Woolworths"
    assert blueberries.gtin == "9342373000265"
    assert blueberries.price_cents == 690
    # Woolworths Storefront compareAtPrice is unreliable (e.g. $12 "was" for
    # a $0.75 pouch), so it must not be shown as a promotion.
    assert blueberries.regular_price_cents is None
    assert blueberries.offer_kind == "regular"
    assert blueberries.promotion_type is None
    assert blueberries.promotion_label is None
    assert blueberries.pack_quantity == Decimal("300")
    assert blueberries.pack_unit == "g"
    assert blueberries.size_text == "300 g"
    assert blueberries.unit_price_cents == Decimal("2300")
    assert blueberries.unit_price_measure == "1kg"
    assert blueberries.category_path == "Fruit Veg > Fruit > Berries Cherries"
    assert blueberries.store_context == "network_default"
    assert blueberries.location_external_id is None
    assert blueberries.retailer_store_id is None
    assert blueberries.availability == "in_stock"
    assert blueberries.product_url == (
        "https://browse.woolworths.com.au/products/blueberries-punnet-300g-186155"
    )
    assert blueberries.image_url == "https://cdn.shopify.com/s/files/blueberries.jpg"
    assert blueberries.attributes["woolworths_product_type"] == "BLUEBERRIES"
    assert blueberries.attributes["woolworths_states"] == ["act", "nsw", "vic"]

    milklab = by_sku["700001"]
    assert milklab.regular_price_cents is None
    assert milklab.offer_kind == "regular"
    assert milklab.promotion_type is None
    assert milklab.promotion_label is None
    assert milklab.pack_quantity == Decimal("750")
    assert milklab.pack_unit == "mL"
    assert milklab.size_text == "750 mL"
    assert milklab.unit_price_cents == Decimal("860")
    assert milklab.unit_price_measure == "1l"
    assert milklab.category_path == "Drinks > Long Life Milk"
    assert milklab.product_url == (
        "https://browse.woolworths.com.au/products/milklab-almond-long-life-milk-250ml-x-3-pack-700001"
    )
    assert milklab.brand == "MILKLAB"

    nappies = by_sku["700002"]
    assert nappies.regular_price_cents is None
    assert nappies.offer_kind == "regular"
    assert nappies.pack_quantity == Decimal("36")
    assert nappies.pack_unit == "each"
    assert nappies.size_text == "36 pack"
    assert nappies.image_url is None
    assert nappies.category_path == "Baby > Nappies Baby Care"

    lemonade = by_sku["756025"]
    assert lemonade.regular_price_cents is None
    assert lemonade.offer_kind == "regular"
    assert lemonade.pack_quantity == Decimal("1.25")
    assert lemonade.pack_unit == "L"
    assert lemonade.size_text == "1.25 L"
    assert lemonade.unit_price_cents is None
    assert lemonade.unit_price_measure is None
    assert lemonade.category_path == "Drinks > Soft Drinks Mixers > Soft Drink Bottles"


def test_unreliable_compare_at_price_is_ignored():
    adapter = _adapter()
    request = adapter.plan_requests(PlanContext())[0]
    pouch = _product(
        title="Woolworths Banana Yoghurt Pouch 70g",
        handle="woolworths-banana-yoghurt-pouch-70g-6010720",
        variants={
            "nodes": [
                {
                    **_product()["variants"]["nodes"][0],
                    "sku": "6010720",
                    "price": {"amount": "0.75"},
                    "compareAtPrice": {"amount": "12.0"},
                    "unitPrice": {"amount": "1.07"},
                    "unitPriceMeasurement": {
                        "quantityUnit": "G",
                        "quantityValue": 70.0,
                        "referenceUnit": "G",
                        "referenceValue": 100,
                    },
                }
            ]
        },
    )
    offers = adapter.parse(_json_response(_payload(pouch)), request)
    assert len(offers) == 1
    offer = offers[0]
    assert offer.price_cents == 75
    assert offer.regular_price_cents is None
    assert offer.offer_kind == "regular"
    assert offer.promotion_type is None
    assert offer.promotion_label is None


def test_parse_page2_and_title_fallback_cases():
    adapter = _adapter()
    first = adapter.plan_requests(PlanContext())[0]
    page2 = adapter.follow_up_requests(_response("catalogue_page1.json", first), first)[0]

    offers = adapter.parse(_response("catalogue_page2.json", page2), page2)

    assert len(offers) == 1
    oil = offers[0]
    assert oil.external_sku == "903638"
    assert oil.pack_quantity == Decimal("1")
    assert oil.pack_unit == "L"
    assert oil.size_text == "1 L"
    assert oil.unit_price_cents == Decimal("190")
    assert oil.unit_price_measure == "100ml"
    assert oil.category_path == "Pantry > Cooking Oils Baking > Cooking Oils Vinegars"
    assert oil.regular_price_cents is None
    assert oil.offer_kind == "regular"

    # No measurement but title ends "each" -> 1 each.
    each_product = _product(
        title="B.Box Sippy Cup Assorted each",
        variants={
            "nodes": [
                {
                    **_product()["variants"]["nodes"][0],
                    "sku": "901",
                    "unitPrice": None,
                    "unitPriceMeasurement": {
                        "quantityUnit": None,
                        "quantityValue": 0.0,
                        "referenceUnit": None,
                        "referenceValue": 0,
                    },
                }
            ]
        },
    )
    # No measurement and no size anywhere -> unmeasured; equal compareAt is regular.
    unmeasured = _product(
        title="Red Watermelon Cut Quarter",
        variants={
            "nodes": [
                {
                    **_product()["variants"]["nodes"][0],
                    "sku": "902",
                    "compareAtPrice": {"amount": "4.5"},
                    "unitPrice": None,
                    "unitPriceMeasurement": {
                        "quantityUnit": None,
                        "quantityValue": 0.0,
                        "referenceUnit": None,
                        "referenceValue": 0,
                    },
                }
            ]
        },
    )
    offers2 = adapter.parse(_json_response(_payload(each_product, unmeasured)), first)
    by_sku = {offer.external_sku: offer for offer in offers2}
    assert by_sku["901"].pack_quantity == Decimal("1")
    assert by_sku["901"].pack_unit == "each"
    assert by_sku["901"].size_text == "Each"
    assert by_sku["902"].pack_quantity is None
    assert by_sku["902"].pack_unit is None
    assert by_sku["902"].regular_price_cents is None
    assert by_sku["902"].offer_kind == "regular"


def test_title_fallback_handles_size_x_count_and_weight_range_traps():
    adapter = _adapter()
    request = adapter.plan_requests(PlanContext())[0]
    base_variant = _product()["variants"]["nodes"][0]
    no_measurement = {
        "quantityUnit": None,
        "quantityValue": 0.0,
        "referenceUnit": None,
        "referenceValue": 0,
    }

    def product(title: str, sku: str) -> dict:
        return _product(
            title=title,
            variants={
                "nodes": [
                    {
                        **base_variant,
                        "sku": sku,
                        "unitPrice": None,
                        "unitPriceMeasurement": no_measurement,
                    }
                ]
            },
        )

    payload = _payload(
        product("MILKLAB Almond Long Life Milk 250mL x 3 pack", "920001"),
        product("Huggies Ultra Dry Nappy Pants Size 3 (6-12kg) 36 pack", "920002"),
        product("Little One's Ultra Dry Nappy Pants Size 7 (18kg+) 36 pack", "920003"),
    )
    offers = adapter.parse(_json_response(payload), request)
    by_sku = {offer.external_sku: offer for offer in offers}

    milklab = by_sku["920001"]
    assert milklab.pack_quantity == Decimal("750")
    assert milklab.pack_unit == "mL"
    assert milklab.size_text == "750 mL"

    huggies = by_sku["920002"]
    assert huggies.pack_quantity == Decimal("36")
    assert huggies.pack_unit == "each"
    assert huggies.size_text == "36 pack"

    little_ones = by_sku["920003"]
    assert little_ones.pack_quantity == Decimal("36")
    assert little_ones.pack_unit == "each"
    assert little_ones.size_text == "36 pack"


def test_title_fallback_rejects_zero_pack_quantity_and_falls_back_to_each():
    adapter = _adapter()
    product = _product(title="Maybelline Instant Age Rewind Concealer Ivory 00 each")
    product["variants"]["nodes"][0]["unitPriceMeasurement"] = {
        "quantityUnit": None,
        "quantityValue": 0.0,
        "referenceUnit": None,
        "referenceValue": 0,
    }
    request = FetchRequest(
        key="woolworths:catalogue:page=49",
        url=f"{BASE}/api/2026-01/graphql.json",
        kind="catalogue",
    )
    offers = adapter.parse(_json_response(_payload(product)), request)
    assert len(offers) == 1
    assert offers[0].pack_quantity == Decimal("1")
    assert offers[0].pack_unit == "each"


def test_parse_multiple_variants_and_skips_unusable():
    adapter = _adapter()
    request = adapter.plan_requests(PlanContext())[0]
    base_variant = _product()["variants"]["nodes"][0]
    multi = _product(
        title="Flavoured Milk 1L",
        variants={
            "nodes": [
                {**base_variant, "sku": "A1", "id": "gid://shopify/ProductVariant/111"},
                {**base_variant, "sku": "A2", "id": "gid://shopify/ProductVariant/222", "price": {"amount": "5.0"}},
                {**base_variant, "sku": "A3", "id": "gid://shopify/ProductVariant/333", "price": None},
                {**base_variant, "sku": "A4", "id": "gid://shopify/ProductVariant/444", "price": {"amount": "0"}},
                {**base_variant, "sku": None, "id": "gid://shopify/ProductVariant/12345"},
            ]
        },
    )
    empty_title = _product(title="")
    no_variants = _product(variants={"nodes": []})
    no_sku_or_id = _product(
        title="Broken Variant",
        variants={"nodes": [{**base_variant, "sku": None, "id": None}]},
    )

    offers = adapter.parse(
        _json_response(_payload(multi, empty_title, no_variants, no_sku_or_id)),
        request,
    )

    assert [offer.external_sku for offer in offers] == ["A1", "A2", "12345"]
    assert all(offer.name == "Flavoured Milk 1L" for offer in offers)
    assert offers[1].price_cents == 500


def test_parse_errors_raise_parse_error():
    adapter = _adapter()
    request = adapter.plan_requests(PlanContext())[0]

    with pytest.raises(ParseError, match="Woolworths GraphQL error"):
        adapter.parse(
            _json_response({"errors": [{"message": "Invalid API key"}]}), request
        )
    bad = RawResponse(
        request=request,
        url=request.url,
        status_code=200,
        content_type="application/json",
        body=b"not json",
        fetched_at=NOW,
    )
    with pytest.raises(ParseError, match="not valid JSON"):
        adapter.parse(bad, request)


def test_adapter_metadata():
    adapter = _adapter()
    assert isinstance(adapter, WoolworthsAdapter)
    assert adapter.source_id == "woolworths"
    assert adapter.retailer_id == "woolworths"
    assert adapter.source_type == "retailer_api"
    assert adapter.adapter_version == "woolworths-1"

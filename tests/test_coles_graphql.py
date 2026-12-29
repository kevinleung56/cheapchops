import json
from datetime import datetime, timezone

import pytest

from cheapchop.adapters.coles import ColesAdapter
from cheapchop.ingestion.adapters.base import RawResponse
from cheapchop.ingestion.coles_graphql import (
    GRAPHQL_URL,
    build_price_refresh_requests,
    build_products_info_query,
    due_coles_product_ids,
    extract_coles_runtime_config,
    parse_products_info_payload,
)
from cheapchop.ingestion.schemas import FetchRequest

RUNTIME_HTML = (
    '<html><script id="__NEXT_DATA__">'
    '{"props":{"pageProps":{}}, "runtimeConfig":'
    '{"BFF_API_SUBSCRIPTION_KEY":"public-key","trolley":{"storeId":"7674"}}}'
    "</script></html>"
)


def _item(product_id="6837509", name="Garlic Steak Seasoning", now=3, was=3.5):
    return {
        "id": int(product_id) if str(product_id).isdigit() else product_id,
        "name": name,
        "brand": "MasterFoods",
        "description": "GARLIC STEAK SEASONING",
        "size": "50g",
        "imageUris": [{"uri": "/6/6837509.jpg"}],
        "availability": True,
        "pricing": {
            "now": now,
            "was": was,
            "promotionType": "SPECIAL" if was else None,
            "unit": {"price": 0.6, "ofMeasureQuantity": 10, "ofMeasureUnits": "g"},
        },
    }


def test_extract_coles_runtime_config_gets_public_key_and_store():
    config = extract_coles_runtime_config(RUNTIME_HTML)

    assert config.subscription_key == "public-key"
    assert config.store_id == "COL:7674"


def test_extract_coles_runtime_config_handles_missing_values():
    config = extract_coles_runtime_config("<html></html>")

    assert config.subscription_key is None
    assert config.store_id is None


def test_build_products_info_query_groups_35_ids_per_alias():
    query = build_products_info_query([str(i) for i in range(70)])

    assert query.count("productsInfo(") == 2
    assert "p0: productsInfo" in query
    assert "p1: productsInfo" in query
    assert "premium" not in query
    assert '"0", "1"' in query
    assert "$store: BrandedId!" in query


def test_build_products_info_query_rejects_more_than_350_ids():
    with pytest.raises(ValueError, match="350"):
        build_products_info_query([str(i) for i in range(351)])


def test_parse_products_info_payload_flattens_aliases():
    payload = {
        "data": {
            "p0": {"count": 1, "invalidProductIds": [], "results": [_item("1")]},
            "p1": {"count": 2, "invalidProductIds": ["bad"], "results": [_item("2"), _item("3")]},
        }
    }

    items = parse_products_info_payload(json.dumps(payload))

    assert [item["id"] for item in items] == [1, 2, 3]


def test_build_price_refresh_requests_uses_post_headers_and_batches():
    requests = build_price_refresh_requests(
        [str(i) for i in range(351)],
        subscription_key="public-key",
        store_id="COL:7674",
    )

    assert len(requests) == 2
    first = requests[0]
    assert first.kind == "prices"
    assert first.method == "POST"
    assert first.url == GRAPHQL_URL
    assert first.headers["Ocp-Apim-Subscription-Key"] == "public-key"
    assert first.headers["referer"].startswith("https://www.coles.com.au/")
    body = json.loads(first.body or "{}")
    assert body["variables"]["store"] == "COL:7674"
    assert body["query"].count("productsInfo(") == 10


def test_due_coles_product_ids_selects_oldest_with_limit(session_factory):
    from datetime import timedelta

    from .helpers import add_offer

    now = datetime.now(timezone.utc)
    with session_factory() as session:
        add_offer(
            session,
            retailer_id="coles",
            external_sku="old-sku",
            name="Old product",
            price_cents=100,
            pack_quantity=1,
            pack_unit="each",
            observed_at=now - timedelta(days=2),
            last_checked_at=now - timedelta(days=2),
        )
        add_offer(
            session,
            retailer_id="coles",
            external_sku="new-sku",
            name="New product",
            price_cents=200,
            pack_quantity=1,
            pack_unit="each",
            observed_at=now,
            last_checked_at=now,
        )
        session.commit()

        assert due_coles_product_ids(
            session, min_age_minutes=1440, now=now
        ) == ["old-sku"]
        assert due_coles_product_ids(
            session, min_age_minutes=0, limit=1, now=now
        ) == ["new-sku"]


def test_coles_adapter_parses_graphql_prices_payload():
    payload = {
        "data": {
            "p0": {
                "count": 1,
                "invalidProductIds": [],
                "results": [_item("6837509", "Garlic Steak Seasoning", now=3, was=3.5)],
            }
        }
    }
    request = FetchRequest(
        key="prices:test",
        url=GRAPHQL_URL,
        kind="prices",
        method="POST",
    )
    response = RawResponse(
        request=request,
        url=GRAPHQL_URL,
        status_code=200,
        content_type="application/json",
        body=json.dumps(payload).encode(),
        fetched_at=datetime.now(timezone.utc),
    )

    offers = ColesAdapter().parse(response, request)

    assert len(offers) == 1
    offer = offers[0]
    assert offer.external_sku == "6837509"
    assert offer.name == "Garlic Steak Seasoning"
    assert offer.price_cents == 300
    assert offer.regular_price_cents == 350
    assert offer.offer_kind == "promotion"
    assert offer.unit_price_cents == 60
    assert offer.pack_quantity == 50
    assert offer.pack_unit == "g"


def _categories_payload(nodes):
    return json.dumps(
        {"data": {"productCategories": {"catalogGroupView": nodes}}}
    )


def test_build_catalogue_probe_request_uses_aliases_and_limits_batches():
    from cheapchop.ingestion.coles_graphql import (
        CATALOGUE_PROBE_ALIAS_LIMIT,
        build_catalogue_probe_request,
    )

    nodes = [
        {"id": str(1300 + index), "level": 1}
        for index in range(CATALOGUE_PROBE_ALIAS_LIMIT)
    ]
    request = build_catalogue_probe_request(
        nodes, "public-key", store_id="COL:7674"
    )

    assert request.kind == "catalogue"
    assert request.method == "POST"
    assert request.headers["Ocp-Apim-Subscription-Key"] == "public-key"
    body = json.loads(request.body or "{}")
    assert body["variables"]["store"] == "COL:7674"
    assert body["query"].count("searchProducts(") == CATALOGUE_PROBE_ALIAS_LIMIT
    assert 'c1300: searchProducts' in body["query"]

    with pytest.raises(ValueError, match=str(CATALOGUE_PROBE_ALIAS_LIMIT)):
        build_catalogue_probe_request(
            nodes + [{"id": "9999", "level": 1}],
            "public-key",
            store_id="COL:7674",
        )


def test_plan_catalogue_requests_splits_large_categories_and_orders_promo_last():
    import re

    from cheapchop.ingestion.coles_graphql import plan_catalogue_requests

    categories = [
        {
            "id": "1",
            "seoToken": "bonus-credit-products",
            "level": 1,
            "productCount": 10,
            "catalogGroupView": [],
        },
        {
            "id": "2",
            "seoToken": "dairy",
            "level": 1,
            "productCount": 1000,
            "catalogGroupView": [],
        },
        {
            "id": "3",
            "seoToken": "pantry",
            "level": 1,
            "productCount": 9000,
            "catalogGroupView": [
                {
                    "id": "31",
                    "seoToken": "sauces",
                    "level": 2,
                    "productCount": 1200,
                    "catalogGroupView": [],
                },
                {
                    "id": "32",
                    "seoToken": "coffee",
                    "level": 2,
                    "productCount": 100,
                    "catalogGroupView": [],
                },
            ],
        },
    ]
    totals = {"1": 10, "2": 1000, "3": 8000, "31": 1200, "32": 100}
    calls = []

    def fetch_text(request):
        calls.append(request)
        body = json.loads(request.body or "{}")
        if "productCategories(" in body["query"]:
            return _categories_payload(categories)
        ids = re.findall(r"c(\d+): searchProducts", body["query"])
        return json.dumps(
            {"data": {f"c{category_id}": {"noOfResults": totals[category_id]} for category_id in ids}}
        )

    requests = plan_catalogue_requests(
        fetch_text,
        subscription_key="public-key",
        store_id="COL:7674",
        page_size=500,
        split_threshold=4000,
    )

    assert [request.key for request in requests] == [
        "catalogue:dairy:2:page=1",
        "catalogue:dairy:2:page=2",
        "catalogue:sauces:31:page=1",
        "catalogue:sauces:31:page=2",
        "catalogue:sauces:31:page=3",
        "catalogue:coffee:32:page=1",
        "catalogue:bonus-credit-products:1:page=1",
    ]
    assert all(request.kind == "catalogue" for request in requests)
    # categories + top-level probe batch + pantry-child probe batch
    assert len(calls) == 3
    assert json.loads(requests[0].body or "{}")["variables"]["pageSize"] == 500
    assert json.loads(requests[0].body or "{}")["variables"]["categoryId"] == "2"


def test_coles_adapter_parses_graphql_catalogue_payload():
    payload = {
        "data": {
            "searchProducts": {
                "noOfResults": 1,
                "page": 1,
                "pageSize": 500,
                "products": [_item("6837509", "Garlic Steak Seasoning", now=3, was=None)],
            }
        }
    }
    request = FetchRequest(
        key="catalogue:test",
        url=GRAPHQL_URL,
        kind="catalogue",
        method="POST",
    )
    response = RawResponse(
        request=request,
        url=GRAPHQL_URL,
        status_code=200,
        content_type="application/json",
        body=json.dumps(payload).encode(),
        fetched_at=datetime.now(timezone.utc),
    )

    offers = ColesAdapter().parse(response, request)

    assert len(offers) == 1
    offer = offers[0]
    assert offer.external_sku == "6837509"
    assert offer.name == "Garlic Steak Seasoning"
    assert offer.price_cents == 300
    assert offer.product_url == (
        "https://www.coles.com.au/product/masterfoods-garlic-steak-seasoning-50g-6837509"
    )
    assert offer.image_url == "https://cdn.productimages.coles.com.au/productimages/6/6837509.jpg"


def test_coles_runtime_state_roundtrip_and_permissions(tmp_path):
    import stat

    from cheapchop.ingestion.coles_graphql import (
        load_coles_runtime_config,
        save_coles_runtime_config,
    )

    path = tmp_path / "state" / "coles_runtime.json"
    runtime = extract_coles_runtime_config(RUNTIME_HTML)

    save_coles_runtime_config(path, runtime)

    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert load_coles_runtime_config(path) == runtime
    path.write_text("not json")
    assert load_coles_runtime_config(path) is None

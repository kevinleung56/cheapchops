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

from __future__ import annotations

import copy
import json
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
from sqlalchemy import select

from cheapchop.adapters.woolworths import WoolworthsAdapter
from cheapchop.ingestion.runner import IngestionService
from cheapchop.models import (
    CurrentPrice,
    ProductGroup,
    ProductGroupMembership,
    RawDocument,
    RetailerSku,
    SourceHealth,
)
from cheapchop.settings import Settings

from .helpers import ensure_default_location, ensure_retailer

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "woolworths"
ADAPTER_CONFIG = {
    "base_url": "https://browse.woolworths.com.au",
    "api_version": "2026-01",
    "storefront_access_token": "tok",
    "state": "NSW",
    "page_size": 250,
    "max_pages": 5,
}


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def _seed(session_factory):
    with session_factory() as session:
        ensure_retailer(session, "woolworths")
        ensure_default_location(session, "woolworths")
        session.commit()


def _service(session_factory, tmp_path, handler) -> IngestionService:
    settings = Settings(
        raw_data_dir=tmp_path / "raw",
        fetch_min_delay_seconds=0,
        fetch_max_retries=0,
    )

    def transport(request: httpx.Request) -> httpx.Response:
        body = handler(request)
        status = 200
        if isinstance(body, tuple):
            status, body = body
        return httpx.Response(
            status,
            text=json.dumps(body),
            headers={"content-type": "application/json"},
        )

    client = httpx.Client(transport=httpx.MockTransport(transport))
    service = IngestionService(session_factory, settings=settings, http_client=client)
    adapter = WoolworthsAdapter(config=ADAPTER_CONFIG)
    adapter.stale_after_minutes = 1080
    service.register(adapter, config=dict(ADAPTER_CONFIG))
    return service


def _query_text(request: httpx.Request) -> str:
    return parse_qs(urlparse(str(request.url)).query)["query"][0]


def _two_page_handler(page1: dict, page2: dict):
    def handler(request: httpx.Request) -> dict:
        return page2 if "after:" in _query_text(request) else page1

    return handler


def test_woolworths_catalogue_run_persists_pages_and_pages_by_cursor(
    session_factory, tmp_path
):
    _seed(session_factory)
    service = _service(
        session_factory,
        tmp_path,
        _two_page_handler(_fixture("catalogue_page1.json"), _fixture("catalogue_page2.json")),
    )
    adapter = service.adapters["woolworths"]

    report = service.run_source("woolworths")

    assert report.status == "succeeded"
    assert report.request_count == 2
    assert report.raw_document_count == 2
    assert report.offer_count == 5
    assert report.errors == []
    assert adapter.catalogue_complete is True

    with session_factory() as session:
        skus = session.scalars(
            select(RetailerSku).where(RetailerSku.retailer_id == "woolworths")
        ).all()
        assert len(skus) == 5
        by_sku = {sku.external_sku: sku for sku in skus}
        blueberries = by_sku["186155"]
        assert blueberries.gtin == "9342373000265"
        assert blueberries.pack_quantity == Decimal("300")
        assert blueberries.pack_unit == "g"
        assert blueberries.size_text == "300 g"
        assert blueberries.category_path == "Fruit Veg > Fruit > Berries Cherries"
        assert blueberries.image_url == "https://cdn.shopify.com/s/files/blueberries.jpg"
        assert blueberries.product_url == (
            "https://browse.woolworths.com.au/products/blueberries-punnet-300g-186155"
        )
        assert by_sku["903638"].category_path == (
            "Pantry > Cooking Oils Baking > Cooking Oils Vinegars"
        )
        price = session.scalars(
            select(CurrentPrice).where(CurrentPrice.retailer_sku_id == blueberries.id)
        ).first()
        assert price is not None
        assert price.current_price_cents == 690
        assert price.regular_price_cents == 950
        assert price.offer_kind == "promotion"
        assert price.promotion_label == "Was $9.50"
        assert price.store_context == "network_default"
        milklab_price = session.scalars(
            select(CurrentPrice).where(
                CurrentPrice.retailer_sku_id == by_sku["700001"].id
            )
        ).first()
        assert milklab_price is not None
        assert milklab_price.offer_kind == "regular"
        assert milklab_price.regular_price_cents is None
        assert len(session.scalars(select(RawDocument)).all()) == 2
        health = session.get(SourceHealth, ("woolworths", "woolworths"))
        assert health is not None
        assert health.last_status == "succeeded"
        assert health.stale_after_minutes == 1080


def test_reconcile_marks_missing_then_withdrawn_on_clean_absent_runs(
    session_factory, tmp_path
):
    _seed(session_factory)
    page1_full = _fixture("catalogue_page1.json")
    page2 = _fixture("catalogue_page2.json")
    service = _service(session_factory, tmp_path, _two_page_handler(page1_full, page2))
    first = service.run_source("woolworths")
    assert first.status == "succeeded"
    assert service.reconcile_catalogue_absence(
        "woolworths", "woolworths", first.run_id
    ) == (0, 0)

    page1_without_blueberries = copy.deepcopy(page1_full)
    nodes = page1_without_blueberries["data"]["products"]["nodes"]
    page1_without_blueberries["data"]["products"]["nodes"] = [
        node for node in nodes if node["variants"]["nodes"][0]["sku"] != "186155"
    ]
    time.sleep(0.01)
    service2 = _service(
        session_factory,
        tmp_path,
        _two_page_handler(page1_without_blueberries, page2),
    )
    second = service2.run_source("woolworths")
    assert second.status == "succeeded"
    assert service2.reconcile_catalogue_absence(
        "woolworths", "woolworths", second.run_id
    ) == (1, 0)
    with session_factory() as session:
        sku = session.scalars(
            select(RetailerSku).where(
                RetailerSku.retailer_id == "woolworths",
                RetailerSku.external_sku == "186155",
            )
        ).one()
        assert sku.lifecycle_status == "missing"
        assert sku.missing_sweeps == 1
        assert sku.active is True

    time.sleep(0.01)
    service3 = _service(
        session_factory,
        tmp_path,
        _two_page_handler(page1_without_blueberries, page2),
    )
    third = service3.run_source("woolworths")
    assert third.status == "succeeded"
    assert service3.reconcile_catalogue_absence(
        "woolworths", "woolworths", third.run_id
    ) == (0, 1)
    with session_factory() as session:
        sku = session.scalars(
            select(RetailerSku).where(
                RetailerSku.retailer_id == "woolworths",
                RetailerSku.external_sku == "186155",
            )
        ).one()
        assert sku.lifecycle_status == "withdrawn"
        assert sku.active is False
        assert sku.removal_reason == "catalogue_absent"
        assert sku.withdrawn_at is not None


def test_partial_failed_page_keeps_run_not_succeeded_and_no_reconcile(
    session_factory, tmp_path
):
    _seed(session_factory)
    page1 = _fixture("catalogue_page1.json")

    def handler(request: httpx.Request):
        if "after:" in _query_text(request):
            return 500, {"error": "upstream failed"}
        return page1

    service = _service(session_factory, tmp_path, handler)
    adapter = service.adapters["woolworths"]

    report = service.run_source("woolworths")

    assert report.status == "partial"
    assert report.offer_count == 4
    assert adapter.catalogue_complete is False
    assert any("page=2" in error for error in report.errors)
    with session_factory() as session:
        skus = session.scalars(
            select(RetailerSku).where(RetailerSku.retailer_id == "woolworths")
        ).all()
        assert {sku.external_sku for sku in skus} == {
            "186155",
            "700001",
            "700002",
            "756025",
        }


def test_graphql_error_401_and_429_responses_fail_without_completion(
    session_factory, tmp_path
):
    _seed(session_factory)
    cases = [
        ({"errors": [{"message": "Invalid API key"}]}, "Invalid API key"),
        ((401, {"error": "unauthorized"}), "HTTP 401"),
        ((429, {"error": "rate limited"}), "HTTP 429"),
    ]
    for body, expected in cases:
        def handler(request: httpx.Request, body=body):
            return body

        service = _service(session_factory, tmp_path, handler)
        adapter = service.adapters["woolworths"]
        report = service.run_source("woolworths")
        assert report.status == "failed"
        assert report.offer_count == 0
        assert adapter.catalogue_complete is False
        assert any(expected in error for error in report.errors)
    with session_factory() as session:
        assert (
            session.scalars(
                select(RetailerSku).where(RetailerSku.retailer_id == "woolworths")
            ).all()
            == []
        )


def test_mid_crawl_graphql_error_keeps_completion_false(session_factory, tmp_path):
    _seed(session_factory)
    page1 = _fixture("catalogue_page1.json")

    def handler(request: httpx.Request):
        if "after:" in _query_text(request):
            return {"errors": [{"message": "gateway exploded"}]}
        return page1

    service = _service(session_factory, tmp_path, handler)
    adapter = service.adapters["woolworths"]

    report = service.run_source("woolworths")

    assert report.status == "partial"
    assert report.request_count == 2
    assert report.offer_count == 4
    assert adapter.catalogue_complete is False
    assert any("gateway exploded" in error for error in report.errors)
    with session_factory() as session:
        skus = session.scalars(
            select(RetailerSku).where(RetailerSku.retailer_id == "woolworths")
        ).all()
        assert len(skus) == 4


def _product(
    *,
    title: str,
    sku: str,
    product_type: str,
    tags: list[str],
    grams: float,
    price: str,
) -> dict:
    return {
        "id": f"gid://shopify/Product/{sku}",
        "handle": f"product-{sku}",
        "title": title,
        "description": f"Product: {title}",
        "vendor": "Woolworths",
        "productType": product_type,
        "tags": tags,
        "availableForSale": True,
        "onlineStoreUrl": f"https://browse.woolworths.com.au/products/product-{sku}",
        "featuredImage": None,
        "variants": {
            "nodes": [
                {
                    "id": f"gid://shopify/ProductVariant/{sku}",
                    "title": "Default Title",
                    "sku": sku,
                    "barcode": f"930000000000{sku}",
                    "availableForSale": True,
                    "price": {"amount": price},
                    "compareAtPrice": None,
                    "unitPrice": {"amount": str(Decimal(price) * 1000 / Decimal(str(grams)))},
                    "unitPriceMeasurement": {
                        "quantityUnit": "G",
                        "quantityValue": grams,
                        "referenceUnit": "KG",
                        "referenceValue": 1,
                    },
                }
            ]
        },
    }


def test_woolworths_products_group_into_existing_classifier(session_factory, tmp_path):
    _seed(session_factory)
    payload = {
        "data": {
            "products": {
                "nodes": [
                    _product(
                        title="Chobani Vanilla Greek Yogurt Pouch 140g",
                        sku="800001",
                        product_type="EVERYDAY POUCH",
                        tags=[
                            "browse:eggs-fridge--yoghurt-desserts--yoghurt-pouches",
                            "ww-range-nsw",
                        ],
                        grams=140,
                        price="2.5",
                    ),
                    _product(
                        title="Woolworths Greek Style Yoghurt 1kg",
                        sku="800002",
                        product_type="POT SET YOGHURT",
                        tags=[
                            "browse:eggs-fridge--yoghurt-desserts--yoghurt-tubs",
                            "ww-range-nsw",
                        ],
                        grams=1000,
                        price="5.0",
                    ),
                ],
                "pageInfo": {"hasNextPage": False, "endCursor": None},
            }
        }
    }
    service = _service(session_factory, tmp_path, lambda request: payload)

    report = service.run_source("woolworths")

    assert report.status == "succeeded", report.errors
    with session_factory() as session:
        rows = session.execute(
            select(ProductGroupMembership, ProductGroup)
            .join(ProductGroup, ProductGroup.id == ProductGroupMembership.group_id)
            .join(RetailerSku, RetailerSku.id == ProductGroupMembership.retailer_sku_id)
            .where(
                RetailerSku.retailer_id == "woolworths",
                ProductGroupMembership.active.is_(True),
            )
        ).all()
        memberships = [(membership, group) for membership, group in rows]
        assert len(memberships) == 2
        group_ids = {group.id for _, group in memberships}
        assert len(group_ids) == 1
        group = memberships[0][1]
        assert "yoghurt" in group.slug

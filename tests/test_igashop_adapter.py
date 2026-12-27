from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import httpx
from sqlalchemy import select

from cheapchop.adapters.igashop import IgaShopAdapter
from cheapchop.catalogue.seed import load_seed
from cheapchop.ingestion.adapters.base import MappedSku, PlanContext, RawResponse
from cheapchop.ingestion.runner import IngestionService
from cheapchop.ingestion.schemas import FetchRequest
from cheapchop.models import Location, RetailerSku, SourceHealth
from cheapchop.settings import Settings

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "igashop"
SEED = Path(__file__).resolve().parents[1] / "config" / "seed" / "canonical_items.yml"
BASE = "https://www.igashop.com.au"
SHOPPING_MODE = "11111111-1111-1111-1111-111111111111"
NOW = datetime(2026, 12, 26, 4, 0, tzinfo=timezone.utc)


def _response(name: str, request: FetchRequest, url: str) -> RawResponse:
    return RawResponse(
        request=request,
        url=url,
        status_code=200,
        content_type="application/json",
        body=(FIXTURES / name).read_bytes(),
        fetched_at=NOW,
    )


def test_plan_builds_grocery_pages_and_api_product_requests():
    adapter = IgaShopAdapter(
        config={
            "base_url": BASE,
            "retailer_store_id": "82212",
            "page_size": 100,
            "pages": 2,
        }
    )
    context = PlanContext(
        mapped_skus=[
            MappedSku(
                external_sku="180000000654",
                product_url=f"{BASE}/product/alfalfa-beanshoots-180000000654",
                canonical_slug="sprouts",
            )
        ]
    )
    requests = adapter.plan_requests(context)
    by_key = {request.key: request for request in requests}
    page0 = by_key["browse:igashop:82212:Grocery:skip=0"]
    assert page0.kind == "browse"
    assert page0.catalog_scope == "igashop:store:82212:grocery"
    assert page0.url == (
        f"{BASE}/api/storefront/stores/82212/categories/Grocery/search?take=100&skip=0"
    )
    assert page0.headers["x-shopping-mode"] == SHOPPING_MODE
    assert by_key["browse:igashop:82212:Grocery:skip=100"].url.endswith("skip=100")
    product = by_key["product:180000000654"]
    assert product.kind == "product"
    assert product.url == f"{BASE}/api/storefront/stores/82212/products/180000000654"
    assert product.canonical_hint == "sprouts"
    assert adapter.verification_url(
        type("Sku", (), {"external_sku": "180000000654", "product_url": "public"})()
    ) == product.url


def test_parse_category_items_and_product_detail():
    adapter = IgaShopAdapter()
    request = FetchRequest(
        key="browse:igashop:82212:Grocery:skip=0",
        url=f"{BASE}/api/storefront/stores/82212/categories/Grocery/search?take=100&skip=0",
        kind="browse",
    )
    offers = adapter.parse(_response("category.json", request, request.url), request)
    by_id = {offer.external_sku: offer for offer in offers}
    wine = by_id["190000007413"]
    assert wine.retailer_id == "iga"
    assert wine.location_external_id == "locali-george-st"
    assert wine.name == "19 Crimes Agentina Malbec"
    assert wine.price_cents == 1599
    assert wine.regular_price_cents == 2450
    assert wine.offer_kind == "promotion"
    assert wine.promotion_label == "35% Off"
    assert wine.pack_quantity == Decimal("750")
    assert wine.pack_unit == "mL"
    assert wine.size_text == "750 mL"
    assert wine.unit_price_cents == Decimal("213")
    assert wine.unit_price_measure == "100ml"
    assert wine.category_path == "Grocery > Liquor > Red Wine"
    assert wine.product_url == f"{BASE}/product/19-crimes-agentina-malbec-190000007413"
    assert wine.retailer_store_id == "82212"
    assert wine.store_context == "configured_store"

    beans = by_id["180000000654"]
    assert beans.price_cents == 199
    assert beans.regular_price_cents is None
    assert beans.offer_kind == "regular"
    assert beans.pack_quantity == Decimal("250")
    assert beans.pack_unit == "g"
    assert beans.size_text == "250 g"

    detail_request = FetchRequest(
        key="verify:180000000654",
        url=f"{BASE}/api/storefront/stores/82212/products/180000000654",
        kind="verify",
    )
    detail = adapter.parse(
        _response("product.json", detail_request, detail_request.url), detail_request
    )
    assert len(detail) == 1
    assert detail[0].external_sku == "180000000654"
    assert detail[0].price_cents == 199
    assert detail[0].pack_quantity == Decimal("250")
    assert detail[0].pack_unit == "g"


def test_generic_each_unit_falls_back_to_name_size_for_consumables_only():
    adapter = IgaShopAdapter()
    request = FetchRequest(
        key="browse:igashop:82212:Grocery:skip=0",
        url=f"{BASE}/api/storefront/stores/82212/categories/Grocery/search?take=100&skip=0",
        kind="browse",
    )
    payload = {
        "items": [
            {
                "sku": "80050162",
                "name": "Royal Gala Apples Prepack 1kg",
                "priceNumeric": 5.99,
                "unitOfSize": {"size": 1, "type": "each", "label": "Each"},
                "sellBy": "Each",
                "categories": [
                    {
                        "categoryBreadcrumb": "Grocery/Fruit and Vegetable/Apples"
                    }
                ],
                "image": {},
            },
            {
                "sku": "81000001",
                "name": "Decor Bottle 1L",
                "priceNumeric": 12.0,
                "unitOfSize": {"size": 1, "type": "each", "label": "Each"},
                "sellBy": "Each",
                "categories": [
                    {"categoryBreadcrumb": "Grocery/Home & Living/Storage"}
                ],
                "image": {},
            },
        ]
    }
    response = RawResponse(
        request=request,
        url=request.url,
        status_code=200,
        content_type="application/json",
        body=json.dumps(payload).encode(),
        fetched_at=NOW,
    )
    offers = {o.external_sku: o for o in adapter.parse(response, request)}
    apples = offers["80050162"]
    assert apples.pack_quantity == Decimal("1")
    assert apples.pack_unit == "kg"
    assert apples.size_text == "1 kg"
    bottle = offers["81000001"]
    assert bottle.pack_quantity == Decimal("1")
    assert bottle.pack_unit == "each"
    assert bottle.size_text == "Each"

    multi = {
        "items": [
            {
                "sku": "80050163",
                "name": "Sparkling Water",
                "priceNumeric": 9.99,
                "unitOfSize": {"size": 24, "type": "each", "label": "Each"},
                "sellBy": "Each",
                "categories": [{"categoryBreadcrumb": "Grocery/Drinks"}],
                "image": {},
            }
        ]
    }
    multi_response = RawResponse(
        request=request,
        url=request.url,
        status_code=200,
        content_type="application/json",
        body=json.dumps(multi).encode(),
        fetched_at=NOW,
    )
    multi_offer = adapter.parse(multi_response, request)[0]
    assert multi_offer.size_text == "24 pack"


def test_seed_adds_locali_default_location(session):
    summary = load_seed(session, SEED)
    assert summary.locations == 4
    iga_locations = session.scalars(
        select(Location).where(Location.retailer_id == "iga").order_by(Location.external_id)
    ).all()
    assert {loc.external_id for loc in iga_locations} == {"catalogue", "locali-george-st"}
    locali = next(loc for loc in iga_locations if loc.external_id == "locali-george-st")
    assert locali.is_default is True
    assert locali.postcode == "2000"
    assert "Locali" in locali.name
    catalogue = next(loc for loc in iga_locations if loc.external_id == "catalogue")
    assert catalogue.is_default is False


def test_igashop_run_end_to_end_uses_pinned_store_location(session_factory, tmp_path):
    with session_factory() as session:
        load_seed(session, SEED)
    payload = json.loads((FIXTURES / "category.json").read_text())
    hits: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hits.append(str(request.url))
        assert request.headers["x-shopping-mode"] == SHOPPING_MODE
        return httpx.Response(
            200,
            json=payload,
            headers={"content-type": "application/json"},
        )

    settings = Settings(
        raw_data_dir=tmp_path / "raw",
        fetch_min_delay_seconds=0,
        fetch_max_retries=0,
        config_dir=tmp_path / "config",
    )
    service = IngestionService(
        session_factory,
        settings=settings,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        clock=lambda: NOW,
    )
    adapter = IgaShopAdapter(config={"base_url": BASE, "pages": 1})
    service.register(
        adapter,
        config={"base_url": BASE, "pages": 1, "browse_scope": "igashop:store:82212:grocery"},
    )
    report = service.run_offer_source if False else service.run_source("igashop")
    assert report.status == "succeeded", report.errors
    assert report.offer_count == 2
    assert len(hits) == 1
    with session_factory() as session:
        skus = {
            sku.external_sku: sku
            for sku in session.scalars(
                select(RetailerSku).where(RetailerSku.retailer_id == "iga")
            ).all()
        }
        assert set(skus) == {"190000007413", "180000000654"}
        health = session.get(SourceHealth, ("igashop", "iga"))
        assert health is not None and health.last_status == "succeeded"
        from cheapchop.models import CatalogSkuPresence, CatalogSweep

        sweep = session.scalars(select(CatalogSweep)).one()
        assert sweep.scope_key == "igashop:store:82212:grocery"
        assert sweep.status == "complete"
        assert session.scalar(select(CatalogSkuPresence).limit(1)) is not None

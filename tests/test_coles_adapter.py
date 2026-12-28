from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from cheapchop.adapters.coles import ColesAdapter
from cheapchop.catalogue.seed import load_seed
from cheapchop.ingestion.adapters.base import (
    MappedSku,
    ParseError,
    PlanContext,
    RawResponse,
    SourceBlockedError,
)
from cheapchop.ingestion.runner import IngestionService
from cheapchop.ingestion.schemas import FetchRequest
from cheapchop.models import CurrentPrice, RawDocument, RetailerSku, SourceHealth
from cheapchop.settings import Settings
from cheapchop.timeutil import default_promotion_end

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "coles"
BASE = "https://www.coles.com.au"
FETCHED = datetime(2026, 12, 26, 2, 0, tzinfo=timezone.utc)


def _response(name: str, request: FetchRequest, url: str) -> RawResponse:
    return RawResponse(
        request=request,
        url=url,
        status_code=200,
        content_type="text/html; charset=utf-8",
        body=(FIXTURES / name).read_bytes(),
        fetched_at=FETCHED,
    )


def test_listing_parses_products_prices_pack_sizes_urls_and_multibuy():
    adapter = ColesAdapter(config={"store_context": "network_default"})
    request = FetchRequest(key="discovery:/on-special", url=f"{BASE}/on-special", kind="specials")
    offers = adapter.parse(_response("listing.html", request, request.url), request)
    by_id = {o.external_sku: o for o in offers}
    assert set(by_id) == {"5191256", "5485993"}
    straw = by_id["5191256"]
    assert straw.retailer_id == "coles"
    assert straw.name == "Strawberries"
    assert straw.brand == "Coles"
    assert straw.size_text == "250g"
    assert straw.pack_quantity == Decimal("250")
    assert straw.pack_unit == "g"
    assert straw.price_cents == 220
    assert straw.regular_price_cents is None
    assert straw.offer_kind == "promotion"
    assert straw.promotion_type == "SPECIAL"
    assert straw.product_url == f"{BASE}/product/strawberries-5191256"
    assert (
        straw.image_url
        == "https://cdn.productimages.coles.com.au/productimages/5/5191256.jpg"
    )
    assert straw.store_context == "network_default"
    assert straw.availability == "in_stock"
    assert straw.product_url and "strawberries" in straw.product_url

    slaw = by_id["5485993"]
    assert slaw.pack_quantity == Decimal("500")
    assert slaw.pack_unit == "g"
    assert slaw.multibuy_quantity == 2
    assert slaw.multibuy_total_cents == 900  # 2 x $4.50 reward
    assert slaw.promotion_label == "Pick any 2 for $9"


def test_product_page_parses_price_was_size_and_gtin():
    adapter = ColesAdapter()
    request = FetchRequest(
        key="product:2710131",
        url=f"{BASE}/product/1800-coconut-tequila-liqueur-700ml-1-each-2710131",
        kind="product",
    )
    offers = adapter.parse(_response("product.html", request, request.url), request)
    assert len(offers) == 1
    offer = offers[0]
    assert offer.external_sku == "2710131"
    assert offer.name == "Coconut Tequila Liqueur 700ml"
    assert offer.price_cents == 7500
    assert offer.regular_price_cents == 8600
    assert offer.offer_kind == "promotion"
    assert offer.pack_quantity == Decimal("1")
    assert offer.pack_unit == "each"
    assert offer.gtin == "7501035013742"
    assert offer.product_url == request.url
    assert offer.image_url == "https://cdn.productimages.coles.com.au/productimages/2/2710131.jpg"
    assert offer.unit_price_cents == Decimal("10714")
    assert offer.unit_price_measure == "1L"


def test_challenge_page_raises_source_blocked():
    adapter = ColesAdapter()
    request = FetchRequest(key="discovery:/on-special", url=f"{BASE}/on-special", kind="specials")
    with pytest.raises(SourceBlockedError, match="bot-check|challenge"):
        adapter.parse(_response("challenge.html", request, request.url), request)


def test_coles_parser_raises_blocked_for_imperva_check_page():
    adapter = ColesAdapter()
    request = FetchRequest(key="browse:/browse/fruit-vegetables", url=f"{BASE}/browse/fruit-vegetables", kind="browse")
    body = b'<html><head><script src="/_Incapsula_Resource"></script></head><body></body></html>'
    response = RawResponse(request=request, url=request.url, status_code=200, content_type="text/html", body=body, fetched_at=FETCHED)
    with pytest.raises(SourceBlockedError):
        adapter.parse(response, request)


def test_blocked_coles_run_is_reported_failed(session_factory, tmp_path):
    seed_path = Path(__file__).resolve().parents[1] / "config" / "seed" / "canonical_items.yml"
    with session_factory() as session:
        load_seed(session, seed_path)
    challenge = (FIXTURES / "challenge.html").read_text()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=challenge, headers={"content-type": "text/html"})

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
    )
    service.register(ColesAdapter(config={"base_url": BASE, "discovery_paths": ["/on-special"]}))
    report = service.run_source("coles")
    assert report.status == "failed"
    assert report.blocked is True
    assert report.offer_count == 0
    assert any("bot-check" in error or "challenge" in error for error in report.errors)
    with session_factory() as session:
        health = session.get(SourceHealth, ("coles", "coles"))
        assert health is not None and health.last_status == "failed"
        raw = session.scalars(select(RawDocument)).one()
        assert raw.parse_status == "blocked"


def test_plan_requests_adds_specials_search_and_mapped_product_pages():
    adapter = ColesAdapter(
        config={
            "base_url": BASE,
            "discovery_paths": ["/on-special"],
            "enable_search": True,
            "search_queries": [{"slug": "mangoes", "query": "mangoes"}],
        }
    )
    context = PlanContext(
        mapped_skus=[
            MappedSku(
                external_sku="5191256",
                product_url=f"{BASE}/product/strawberries-5191256",
                canonical_slug="strawberries",
            )
        ]
    )
    requests = adapter.plan_requests(context)
    by_key = {r.key: r for r in requests}
    assert by_key["discovery:/on-special"].kind == "specials"
    assert by_key["search:mangoes"].kind == "search"
    assert by_key["search:mangoes"].url == f"{BASE}/search/products?q=mangoes"
    product = by_key["product:5191256"]
    assert product.kind == "product"
    assert product.url == f"{BASE}/product/strawberries-5191256"
    assert product.canonical_hint == "strawberries"


def test_search_is_optional():
    adapter = ColesAdapter(
        config={
            "base_url": BASE,
            "discovery_paths": ["/on-special"],
            "enable_search": False,
            "search_queries": [{"slug": "mangoes", "query": "mangoes"}],
        }
    )
    keys = [r.key for r in adapter.plan_requests(PlanContext())]
    assert keys == ["discovery:/on-special"]


def test_coles_run_end_to_end_with_mock_transport(session_factory, tmp_path):
    seed_path = Path(__file__).resolve().parents[1] / "config" / "seed" / "canonical_items.yml"
    with session_factory() as session:
        load_seed(session, seed_path)

    listing = (FIXTURES / "listing.html").read_text()

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == f"{BASE}/on-special"
        return httpx.Response(200, text=listing, headers={"content-type": "text/html"})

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
    )
    adapter = ColesAdapter(config={"base_url": BASE, "discovery_paths": ["/on-special"], "enable_search": False})
    service.register(adapter)
    report = service.run_source("coles")
    assert report.status == "succeeded"
    assert report.offer_count == 2
    with session_factory() as session:
        skus = {s.external_sku: s for s in session.scalars(select(RetailerSku)).all()}
        assert skus["5191256"].product_url == f"{BASE}/product/strawberries-5191256"
        current = {
            c.retailer_sku_id: c for c in session.scalars(select(CurrentPrice)).all()
        }
        straw_current = current[skus["5191256"].id]
        assert straw_current.current_price_cents == 220
        assert straw_current.offer_kind == "promotion"
        assert straw_current.valid_until == default_promotion_end(FETCHED)
        assert straw_current.store_context == "network_default"
        slaw_current = current[skus["5485993"].id]
        assert slaw_current.multibuy_quantity == 2
        assert slaw_current.multibuy_total_cents == 900
        raw = session.scalars(select(RawDocument)).one()
        assert raw.request_key == "discovery:/on-special"
        assert raw.retailer_id == "coles"
        health = session.get(SourceHealth, ("coles", "coles"))
        assert health is not None and health.last_status == "succeeded"
        assert session.scalar(select(func.count()).select_from(SourceHealth)) == 1


def test_plan_requests_builds_browse_category_pages():
    adapter = ColesAdapter(
        config={
            "base_url": BASE,
            "discovery_paths": ["/on-special"],
            "browse_paths": [
                {"path": "/browse/fruit-vegetables", "pages": 2},
                "/browse/deli",
            ],
            "enable_search": False,
        }
    )
    requests = adapter.plan_requests(PlanContext())
    by_key = {r.key: r for r in requests}
    assert by_key["discovery:/on-special"].kind == "specials"
    assert by_key["browse:/browse/fruit-vegetables"].kind == "browse"
    assert by_key["browse:/browse/fruit-vegetables"].url == f"{BASE}/browse/fruit-vegetables"
    assert by_key["browse:/browse/fruit-vegetables?page=2"].kind == "browse"
    assert by_key["browse:/browse/fruit-vegetables?page=2"].url == (
        f"{BASE}/browse/fruit-vegetables?page=2"
    )
    assert by_key["browse:/browse/deli"].url == f"{BASE}/browse/deli"
    assert by_key["browse:/browse/deli"].catalog_scope == "coles:browse:all"


def test_browse_listing_parses_same_search_results_shape():
    adapter = ColesAdapter(config={"base_url": BASE})
    request = FetchRequest(
        key="browse:/browse/fruit-vegetables?page=2",
        url=f"{BASE}/browse/fruit-vegetables?page=2",
        kind="browse",
    )
    offers = adapter.parse(_response("listing.html", request, request.url), request)
    assert {o.external_sku for o in offers} == {"5191256", "5485993"}


def test_browse_index_parse_and_plan_request():
    import json

    adapter = ColesAdapter(
        config={
            "base_url": BASE,
            "browse_index_path": "/browse",
            "browse_paths": [{"path": "/browse/old", "pages": 1}],
        }
    )
    requests = adapter.plan_requests(PlanContext())
    keys = [r.key for r in requests]
    assert "browse_index:/browse" in keys
    assert "browse:/browse/old" in keys
    payload = {
        "props": {
            "pageProps": {
                "allProductCategories": {
                    "catalogGroupView": [
                        {"seoToken": "fruit-vegetables", "productCount": 49},
                        {"seoToken": "empty", "productCount": 0},
                        {"seoToken": "pantry", "productCount": 48},
                    ]
                }
            }
        }
    }
    html = (
        '<html><body><script id="__NEXT_DATA__" type="application/json">'
        + json.dumps(payload)
        + "</script></body></html>"
    )
    request = FetchRequest(
        key="browse_index:/browse",
        url=f"{BASE}/browse",
        kind="browse_index",
        catalog_scope="coles:browse:all",
    )
    response = RawResponse(
        request=request,
        url=request.url,
        status_code=200,
        content_type="text/html",
        body=html.encode(),
        fetched_at=FETCHED,
    )
    update = adapter.parse_scope_update(response, request)
    assert update["scope_key"] == "coles:browse:all"
    assert update["total_results"] == 97
    assert update["pages"] == [
        {"path": "/browse/fruit-vegetables", "pages": 2},
        {"path": "/browse/pantry", "pages": 1},
    ]
    assert adapter.parse(response, request) == []


def test_catalog_scope_pages_override_adapter_config(session_factory, tmp_path):
    from cheapchop.ingestion.adapters.base import PlanContext
    from cheapchop.models import CatalogScope

    with session_factory() as session:
        session.add(
            CatalogScope(
                scope_key="coles:browse:all",
                source_id="coles",
                pages=[{"path": "/browse/dynamic", "pages": 2}],
                total_results=96,
            )
        )
        session.commit()
    adapter = ColesAdapter(
        config={
            "base_url": BASE,
            "browse_index_path": "/browse",
            "browse_paths": [{"path": "/browse/static", "pages": 1}],
        }
    )
    settings = Settings(
        raw_data_dir=tmp_path / "raw",
        fetch_min_delay_seconds=0,
        fetch_max_retries=0,
        config_dir=tmp_path / "config",
    )
    service = IngestionService(session_factory, settings=settings)
    service.register(
        adapter,
        config={
            "base_url": BASE,
            "browse_index_path": "/browse",
            "browse_paths": [{"path": "/browse/static", "pages": 1}],
        },
    )
    with session_factory() as session:
        requests = service.plan_source_requests("coles", session)
    browse_keys = [r.key for r in requests if r.kind == "browse"]
    assert browse_keys == [
        "browse:/browse/dynamic",
        "browse:/browse/dynamic?page=2",
    ]

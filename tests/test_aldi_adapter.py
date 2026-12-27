from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from cheapchop.adapters.aldi import AldiAdapter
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

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "aldi"
BASE = "https://www.aldi.com.au"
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


def test_category_page_reads_active_on_sale_badge_but_skips_future_sale_dates():
    adapter = AldiAdapter()
    request = FetchRequest(
        key="category:/products/fruits-vegetables/k/950000000",
        url=f"{BASE}/products/fruits-vegetables/k/950000000",
        kind="category",
    )
    raw = (FIXTURES / "category.html").read_text()
    marker = '<div class="product-tile__badges"><!----><!----></div>'
    assert marker in raw

    def parse_html(html: str, fetched_at: datetime = FETCHED):
        response = RawResponse(
            request=request,
            url=request.url,
            status_code=200,
            content_type="text/html; charset=utf-8",
            body=html.encode(),
            fetched_at=fetched_at,
        )
        return {o.external_sku: o for o in adapter.parse(response, request)}

    def parse_with_badge(label: str, fetched_at: datetime = FETCHED):
        html = raw.replace(
            marker,
            f'<div class="product-tile__badges"><div class="base-label" data-test="product-tile__on-sale-label"> {label}</div></div>',
            1,
        )
        return parse_html(html, fetched_at)

    by_id = parse_with_badge("While Stocks Last")
    lemon = by_id["000000000000364043"]
    assert lemon.offer_kind == "promotion"
    assert lemon.promotion_type == "ON_SALE"
    assert lemon.promotion_label == "While Stocks Last"
    assert lemon.regular_price_cents is None
    assert lemon.valid_from is None

    future = parse_with_badge("On Sale Wed 06 Jan")
    lemon_future = future["000000000000364043"]
    assert lemon_future.offer_kind == "regular"
    assert lemon_future.promotion_label is None
    assert lemon_future.promotion_type is None

    malformed = parse_with_badge("On Sale Soon 99 Xyz")
    lemon_malformed = malformed["000000000000364043"]
    assert lemon_malformed.offer_kind == "regular"
    assert lemon_malformed.promotion_label is None

    # A future badge does not suppress a real was-price discount.
    raw_with_was = raw.replace(
        '<span class="base-price__regular"><span>$1.59</span>',
        '<span class="base-price__was"><span>$2.00</span></span>'
        '<span class="base-price__regular"><span>$1.59</span>',
        1,
    ).replace(
        marker,
        '<div class="product-tile__badges"><div class="base-label" data-test="product-tile__on-sale-label"> On Sale Wed 06 Jan</div></div>',
        1,
    )
    lemon_with_was = parse_html(raw_with_was)["000000000000364043"]
    assert lemon_with_was.offer_kind == "promotion"
    assert lemon_with_was.regular_price_cents == 200
    assert lemon_with_was.promotion_label is None
    assert lemon_with_was.promotion_type == "SPECIAL"

    active = parse_with_badge(
        "On Sale Wed 06 Jan", datetime(2027, 1, 6, 2, 0, tzinfo=timezone.utc)
    )
    lemon_active = active["000000000000364043"]
    assert lemon_active.offer_kind == "promotion"
    assert lemon_active.promotion_label == "On Sale Wed 06 Jan"
    assert lemon_active.valid_from == date(2027, 1, 6)


def test_category_page_parses_tiles_prices_and_pack_sizes():
    adapter = AldiAdapter()
    request = FetchRequest(
        key="category:/products/fruits-vegetables/k/950000000",
        url=f"{BASE}/products/fruits-vegetables/k/950000000",
        kind="category",
    )
    offers = adapter.parse(_response("category.html", request, request.url), request)
    assert len(offers) == 3
    by_id = {o.external_sku: o for o in offers}
    lemon = by_id["000000000000364043"]
    assert lemon.retailer_id == "aldi"
    assert lemon.name == "Lemon Each"
    assert lemon.brand is None
    assert lemon.pack_quantity == Decimal("1")
    assert lemon.pack_unit == "each"
    assert lemon.price_cents == 159
    assert lemon.regular_price_cents is None
    assert lemon.offer_kind == "regular"
    assert lemon.product_url == f"{BASE}/product/no-brand-lemon-each-000000000000364043"
    assert lemon.store_context == "catalogue"
    assert lemon.availability == "in_stock"
    assert lemon.unit_price_cents == Decimal("159")
    assert lemon.unit_price_measure == "1 each"
    assert lemon.image_url and lemon.image_url.startswith("https://")

    grapes = by_id["000000000000364044"]
    assert grapes.name == "Red Seedless Grapes per kg"
    assert grapes.pack_quantity == Decimal("1")
    assert grapes.pack_unit == "kg"
    assert grapes.price_cents == 899

    berries = by_id["000000000000364045"]
    assert berries.name == "Strawberries 250g"
    assert berries.pack_quantity == Decimal("250")
    assert berries.pack_unit == "g"
    assert berries.price_cents == 249


def test_product_page_parses_price_and_pack_size():
    adapter = AldiAdapter()
    request = FetchRequest(
        key="product:000000000000380071",
        url=f"{BASE}/product/no-brand-garlic-3-pack-000000000000380071",
        kind="product",
    )
    offers = adapter.parse(_response("product.html", request, request.url), request)
    assert len(offers) == 1
    offer = offers[0]
    assert offer.external_sku == "000000000000380071"
    assert offer.name == "Garlic 3 Pack"
    assert offer.pack_quantity == Decimal("3")
    assert offer.pack_unit == "each"
    assert offer.price_cents == 299
    assert offer.unit_price_cents == Decimal("100")
    assert offer.unit_price_measure == "1 each"
    assert offer.product_url == request.url
    assert offer.image_url == "https://example.test/garlic.jpg"


def test_aldi_category_page_with_wrong_category_heading_is_rejected():
    adapter = AldiAdapter()
    request = FetchRequest(
        key="category:/products/pantry/k/970000000",
        url=f"{BASE}/products/pantry/k/970000000",
        kind="category",
    )
    with pytest.raises(ParseError, match="does not match requested category"):
        adapter.parse(_response("category.html", request, request.url), request)


def test_aldi_challenge_marker_alongside_tiles_is_rejected():
    adapter = AldiAdapter()
    request = FetchRequest(
        key="category:/products/fruits-vegetables/k/950000000",
        url=f"{BASE}/products/fruits-vegetables/k/950000000",
        kind="category",
    )
    text = (FIXTURES / "category.html").read_text().replace(
        "</body>", "<p>Verify you are a human.</p></body>"
    )
    response = RawResponse(
        request=request,
        url=request.url,
        status_code=200,
        content_type="text/html; charset=utf-8",
        body=text.encode(),
        fetched_at=FETCHED,
    )
    with pytest.raises(SourceBlockedError, match="bot-check|challenge"):
        adapter.parse(response, request)


def test_aldi_product_redirected_to_other_sku_is_rejected():
    adapter = AldiAdapter()
    request = FetchRequest(
        key="product:000000000000380071",
        url=f"{BASE}/product/no-brand-garlic-3-pack-000000000000380071",
        kind="product",
    )
    other_url = f"{BASE}/product/no-brand-other-product-000000000000999999"
    with pytest.raises(ParseError, match="SKU mismatch"):
        adapter.parse(_response("product.html", request, other_url), request)


def test_challenge_or_unrelated_page_is_parse_error():
    adapter = AldiAdapter()
    request = FetchRequest(
        key="category:/products/fruits-vegetables/k/950000000",
        url=f"{BASE}/products/fruits-vegetables/k/950000000",
        kind="category",
    )
    with pytest.raises(SourceBlockedError):
        adapter.parse(_response("challenge.html", request, request.url), request)
    product_request = FetchRequest(
        key="product:000000000000380071",
        url=f"{BASE}/product/no-brand-garlic-3-pack-000000000000380071",
        kind="product",
    )
    with pytest.raises(SourceBlockedError):
        adapter.parse(_response("challenge.html", product_request, product_request.url), product_request)


def test_plan_requests_categories_search_and_mapped_products():
    adapter = AldiAdapter(
        config={
            "base_url": BASE,
            "category_paths": ["/products/fruits-vegetables/k/950000000"],
            "enable_search": True,
            "search_queries": [{"slug": "mangoes", "query": "mangoes"}],
        }
    )
    context = PlanContext(
        mapped_skus=[
            MappedSku(
                external_sku="000000000000380071",
                product_url=f"{BASE}/product/no-brand-garlic-3-pack-000000000000380071",
                canonical_slug="garlic",
            )
        ]
    )
    requests = adapter.plan_requests(context)
    by_key = {r.key: r for r in requests}
    assert by_key["category:/products/fruits-vegetables/k/950000000"].kind == "category"
    assert by_key["category:/products/fruits-vegetables/k/950000000"].url == (
        f"{BASE}/products/fruits-vegetables/k/950000000"
    )
    assert by_key["search:mangoes"].url == f"{BASE}/results?query=mangoes"
    assert by_key["product:000000000000380071"].kind == "product"
    assert by_key["product:000000000000380071"].canonical_hint == "garlic"


def test_search_is_optional_and_categories_default_empty():
    adapter = AldiAdapter(config={"base_url": BASE, "enable_search": False})
    assert adapter.plan_requests(PlanContext()) == []


def test_aldi_run_end_to_end_with_mock_transport(session_factory, tmp_path):
    seed_path = Path(__file__).resolve().parents[1] / "config" / "seed" / "canonical_items.yml"
    with session_factory() as session:
        load_seed(session, seed_path)
    category = (FIXTURES / "category.html").read_text()

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == f"{BASE}/products/fruits-vegetables/k/950000000"
        return httpx.Response(200, text=category, headers={"content-type": "text/html"})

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
    adapter = AldiAdapter(
        config={
            "base_url": BASE,
            "category_paths": ["/products/fruits-vegetables/k/950000000"],
            "enable_search": False,
        }
    )
    service.register(adapter)
    report = service.run_source("aldi")
    assert report.status == "succeeded"
    assert report.offer_count == 3
    with session_factory() as session:
        skus = {s.external_sku: s for s in session.scalars(select(RetailerSku)).all()}
        assert set(skus) == {"000000000000364043", "000000000000364044", "000000000000364045"}
        current = session.scalars(select(CurrentPrice)).all()
        assert {c.current_price_cents for c in current} == {159, 899, 249}
        raw = session.scalars(select(RawDocument)).one()
        assert raw.retailer_id == "aldi"
        assert raw.request_key == "category:/products/fruits-vegetables/k/950000000"
        health = session.get(SourceHealth, ("aldi", "aldi"))
        assert health is not None and health.last_status == "succeeded"
        assert session.scalar(select(func.count()).select_from(SourceHealth)) == 1


def test_aldi_follow_up_discovers_same_aisle_subcategories_and_pages_only():
    adapter = AldiAdapter(
        config={
            "base_url": BASE,
            "follow_links": True,
            "max_category_pages": 3,
        }
    )
    request = FetchRequest(
        key="category:/products/fruits-vegetables/k/950000000",
        url=f"{BASE}/products/fruits-vegetables/k/950000000",
        kind="category",
    )
    html = """<html><head><title>Fruits & Vegetables</title></head><body>
      <h1>Fruits & Vegetables</h1>
      <a href="/products/fruits-vegetables/fresh-fruits/k/1111111152">Fresh Fruits</a>
      <a href="/products/fruits-vegetables/k/950000000?page=2">2</a>
      <a href="/products/fruits-vegetables/k/950000000?page=99">99</a>
      <a href="/products/dairy-eggs-fridge/yogurt/k/1111111164">Yogurt</a>
      <a href="/products/fruits-vegetables/fresh-fruits/k/1111111152?page=2">Fresh Fruits page 2</a>
      <a href="/results?query=mango">Search</a>
      <a href="https://evil.example/products/fruits-vegetables/k/950000000?page=2">External</a>
    </body></html>"""
    response = RawResponse(
        request=request,
        url=request.url,
        status_code=200,
        content_type="text/html",
        body=html.encode(),
        fetched_at=FETCHED,
    )
    follow_ups = adapter.follow_up_requests(response, request)
    assert {r.key for r in follow_ups} == {
        "category:/products/fruits-vegetables/fresh-fruits/k/1111111152",
        "category:/products/fruits-vegetables/fresh-fruits/k/1111111152?page=2",
        "category:/products/fruits-vegetables/k/950000000?page=2",
    }
    assert all(r.kind == "category" for r in follow_ups)
    assert all(r.url.startswith(BASE + "/products/fruits-vegetables/") for r in follow_ups)


def test_aldi_follow_links_disabled_by_default():
    adapter = AldiAdapter(config={"base_url": BASE})
    request = FetchRequest(
        key="category:/products/fruits-vegetables/k/950000000",
        url=f"{BASE}/products/fruits-vegetables/k/950000000",
        kind="category",
    )
    html = '<a href="/products/fruits-vegetables/k/950000000?page=2">2</a>'
    response = RawResponse(
        request=request,
        url=request.url,
        status_code=200,
        content_type="text/html",
        body=html.encode(),
        fetched_at=FETCHED,
    )
    assert adapter.follow_up_requests(response, request) == []


def test_aldi_run_fetches_discovered_page_and_subcategory(session_factory, tmp_path):
    seed_path = Path(__file__).resolve().parents[1] / "config" / "seed" / "canonical_items.yml"
    with session_factory() as session:
        load_seed(session, seed_path)
    root_page = (FIXTURES / "category.html").read_text().replace(
        "</div></body>",
        '</div><a href="/products/fruits-vegetables/k/950000000?page=2">2</a>'
        '<a href="/products/fruits-vegetables/fresh-fruits/k/1111111152">Fresh Fruits</a></body>',
    )
    page_two = """<html><head><title>Fruits & Vegetables</title></head><body>
      <h1>Fruits &amp; Vegetables</h1>
      <div class="product-tile" title="Bananas 1kg">
        <a class="product-tile__link" href="/product/no-brand-bananas-1kg-000000000000888888"></a>
        <span data-test="product-tile__name">Bananas 1kg</span>
        <span data-test="product-tile__price">$2.90</span>
        <span data-test="product-tile__unit-of-measurement">1kg</span>
      </div></body></html>"""
    fresh_fruits_page = """<html><head><title>Fresh Fruits</title></head><body>
      <h1>Fresh Fruits</h1>
      <div class="product-tile" title="Apple 1kg">
        <a class="product-tile__link" href="/product/no-brand-apple-1kg-000000000000999999"></a>
        <span data-test="product-tile__name">Apple 1kg</span>
        <span data-test="product-tile__price">$3.50</span>
        <span data-test="product-tile__unit-of-measurement">1kg</span>
      </div></body></html>"""
    hits: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        hits.append(url)
        if "fresh-fruits" in url:
            return httpx.Response(200, text=fresh_fruits_page, headers={"content-type": "text/html"})
        if "page=2" in url:
            return httpx.Response(200, text=page_two, headers={"content-type": "text/html"})
        return httpx.Response(200, text=root_page, headers={"content-type": "text/html"})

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
    adapter = AldiAdapter(
        config={
            "base_url": BASE,
            "category_paths": ["/products/fruits-vegetables/k/950000000"],
            "follow_links": True,
            "max_category_pages": 2,
            "max_requests": 10,
        }
    )
    service.register(adapter)
    report = service.run_source("aldi")
    assert report.status == "succeeded", report.errors
    assert report.request_count == 3
    assert sorted(hits) == sorted(
        [
            f"{BASE}/products/fruits-vegetables/k/950000000",
            f"{BASE}/products/fruits-vegetables/k/950000000?page=2",
            f"{BASE}/products/fruits-vegetables/fresh-fruits/k/1111111152",
        ]
    )
    assert report.offer_count == 5  # 3 tiles on root, 1 on page 2, 1 on fresh fruits
    with session_factory() as session:
        sku = session.scalars(
            select(RetailerSku).where(RetailerSku.external_sku == "000000000000999999")
        ).first()
        assert sku is not None
        assert sku.category_path == "Fruits Vegetables > Fresh Fruits"

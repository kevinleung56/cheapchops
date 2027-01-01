from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import select

from cheapchop.models import (
    CurrentPrice,
    IngestionRun,
    Location,
    PriceObservation,
    ProductGroup,
    ProductGroupMembership,
    RawDocument,
    Retailer,
    RetailerSku,
    SourceHealth,
)


def _seed_minimal(session):
    session.add(Retailer(id="coles", name="Coles"))
    session.flush()
    loc = Location(
        retailer_id="coles",
        external_id="catalogue",
        name="Catalogue — Sydney / online",
        state="NSW",
        is_default=True,
    )
    item = ProductGroup(
        slug="mangoes",
        name="Mangoes",
        category="produce",
        default_unit="each",
        search_terms=["mango", "kensington pride"],
        source="curated",
    )
    session.add_all([loc, item])
    session.flush()

    sku = RetailerSku(
        retailer_id="coles",
        external_sku="409499",
        name="Kensington Pride Mangoes Medium",
        size_text="1 Each",
        pack_quantity=Decimal("1"),
        pack_unit="each",
        product_url="https://www.coles.com.au/product/example-409499",
    )
    session.add(sku)
    session.flush()

    match = ProductGroupMembership(
        group_id=item.id,
        retailer_sku_id=sku.id,
        base_quantity=Decimal("1"),
        base_unit="each",
        confidence=Decimal("1.0"),
        source="curated",
    )
    run = IngestionRun(
        source_id="manual",
        adapter_version="manual-1",
        parser_version=1,
        source_type="manual",
        status="succeeded",
    )
    session.add_all([match, run])
    session.flush()

    raw = RawDocument(
        run_id=run.id,
        retailer_id="coles",
        request_key="manual:coles",
        request_kind="manual",
        url="file://manual_prices.yml",
        fetched_at=datetime(2026, 12, 26, tzinfo=timezone.utc),
        http_status=None,
        content_type="application/yaml",
        content_sha256="0" * 64,
        storage_key="manual/test.yml",
        byte_size=10,
        parser_version=1,
        parse_status="parsed",
    )
    session.add(raw)
    session.flush()

    obs = PriceObservation(
        retailer_sku_id=sku.id,
        location_id=loc.id,
        run_id=run.id,
        raw_document_id=raw.id,
        parser_version=1,
        source_type="manual",
        observed_at=datetime(2026, 12, 26, tzinfo=timezone.utc),
        price_cents=750,
        regular_price_cents=None,
        offer_kind="regular",
        valid_until=date(2027, 1, 9),
        availability="in_stock",
        retailer_store_id=None,
        store_context="catalogue",
    )
    session.add(obs)
    session.flush()

    current = CurrentPrice(
        retailer_sku_id=sku.id,
        location_id=loc.id,
        last_observation_id=obs.id,
        last_run_id=run.id,
        current_price_cents=750,
        currency="AUD",
        offer_kind="regular",
        availability="in_stock",
        retailer_store_id=None,
        store_context="catalogue",
        source_type="manual",
        observed_at=obs.observed_at,
        last_checked_at=obs.observed_at,
        parser_version=1,
    )
    health = SourceHealth(
        source_id="manual",
        retailer_id="coles",
        last_run_id=run.id,
        last_status="succeeded",
        last_attempt_at=obs.observed_at,
        last_success_at=obs.observed_at,
        stale_after_minutes=None,
    )
    session.add_all([current, health])
    session.commit()
    return {"sku": sku, "item": item, "loc": loc}


def test_public_id_combines_retailer_and_external_sku(session):
    ids = _seed_minimal(session)
    sku = session.get(RetailerSku, ids["sku"].id)
    assert sku.public_id == "coles_409499"


def test_catalogue_roundtrip_and_composite_source_health(session):
    ids = _seed_minimal(session)
    sku = session.get(RetailerSku, ids["sku"].id)
    assert sku.pack_quantity == Decimal("1.0000")

    current = session.get(CurrentPrice, (sku.id, ids["loc"].id))
    assert current is not None
    assert current.current_price_cents == 750
    assert current.last_checked_at == datetime(2026, 12, 26, tzinfo=timezone.utc)

    health_rows = session.scalars(select(SourceHealth)).all()
    assert [(h.source_id, h.retailer_id) for h in health_rows] == [("manual", "coles")]


def test_membership_can_be_deactivated(session):
    ids = _seed_minimal(session)
    match = session.scalars(select(ProductGroupMembership)).one()
    match.active = False
    session.commit()
    refreshed = session.scalars(select(ProductGroupMembership)).one()
    assert refreshed.active is False
    assert refreshed.source == "curated"

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from cheapchop.api.app import create_app
from cheapchop.catalogue.queries import (
    get_group_price_stats,
    get_product_price_stats,
    get_product_price_stats_map,
)
from cheapchop.models import (
    CurrentPrice,
    Location,
    PriceObservation,
    ProductGroup,
    ProductGroupMembership,
    Retailer,
    RetailerSku,
)
from cheapchop.settings import Settings

from .helpers import add_offer, ensure_group, link_group


def _add_observation(session, sku, *, observed_at, price_cents, availability="in_stock"):
    location = session.scalars(
        select(Location).where(
            Location.retailer_id == sku.retailer_id, Location.is_default.is_(True)
        )
    ).one()
    session.add(
        PriceObservation(
            retailer_sku_id=sku.id,
            location_id=location.id,
            parser_version=1,
            source_type="retailer_page",
            observed_at=observed_at,
            price_cents=price_cents,
            currency="AUD",
            offer_kind="regular",
            availability=availability,
            store_context="catalogue",
            attributes={},
        )
    )
    session.flush()


@pytest.fixture
def client(session_factory, tmp_path):
    settings = Settings(raw_data_dir=tmp_path / "raw", config_dir=tmp_path / "config")
    app = create_app(settings=settings, session_factory=session_factory)
    with TestClient(app) as test_client:
        yield test_client


def test_product_price_stats_uses_daily_low_and_excludes_unavailable(session):
    now = datetime(2027, 1, 20, tzinfo=timezone.utc)
    sku, _ = add_offer(
        session,
        retailer_id="coles",
        external_sku="stats-1",
        name="Mangoes 1 Each",
        price_cents=300,
        observed_at=now - timedelta(days=1),
        last_checked_at=now - timedelta(days=1),
    )
    _add_observation(session, sku, observed_at=now - timedelta(days=1, hours=4), price_cents=250)
    _add_observation(session, sku, observed_at=now - timedelta(days=2), price_cents=350)
    _add_observation(session, sku, observed_at=now - timedelta(days=3), price_cents=200)
    _add_observation(session, sku, observed_at=now - timedelta(days=4), price_cents=900, availability="unavailable")
    _add_observation(session, sku, observed_at=now - timedelta(days=40), price_cents=100)
    session.commit()

    stats = get_product_price_stats(session, sku.id, now=now)
    assert stats == {
        "days": 30,
        "basis": "pack_price",
        "low_cents": 200,
        "high_cents": 350,
        "average_cents": 266.67,
        "typical_cents": 250,
        "sample_days": 3,
    }
    batch = get_product_price_stats_map(session, [sku.id], now=now)
    assert batch[sku.id] == stats


def test_product_price_stats_empty_returns_null_shape(session):
    now = datetime(2027, 1, 20, tzinfo=timezone.utc)
    sku, _ = add_offer(
        session,
        retailer_id="coles",
        external_sku="stats-empty",
        name="Empty Stats Item",
        price_cents=300,
        observed_at=now - timedelta(days=40),
        last_checked_at=now - timedelta(days=40),
    )
    stats = get_product_price_stats(session, sku.id, now=now)
    assert stats["sample_days"] == 0
    assert stats["low_cents"] is None
    assert stats["typical_cents"] is None


def test_group_price_stats_uses_daily_lowest_member_unit_price(session):
    now = datetime(2027, 1, 20, tzinfo=timezone.utc)
    group = ensure_group(session, "rice-stats", default_unit="kg")
    sku_a, _ = add_offer(
        session,
        retailer_id="coles",
        external_sku="rice-a",
        name="Rice 500g",
        price_cents=300,
        pack_quantity=0.5,
        pack_unit="kg",
        observed_at=now - timedelta(days=1),
        last_checked_at=now - timedelta(days=1),
    )
    sku_b, _ = add_offer(
        session,
        retailer_id="aldi",
        external_sku="rice-b",
        name="Rice 1kg",
        price_cents=500,
        pack_quantity=1,
        pack_unit="kg",
        observed_at=now - timedelta(days=1),
        last_checked_at=now - timedelta(days=1),
    )
    link_group(session, group, sku_a, base_quantity=Decimal("0.5"), base_unit="kg", confidence=Decimal("1.0"))
    link_group(session, group, sku_b, base_quantity=Decimal("1"), base_unit="kg", confidence=Decimal("1.0"))
    # day -1: sku_a 300/0.5=600/kg, sku_b 500/kg -> daily min 500
    # day -2: sku_a 320/0.5=640, sku_b 450/1=450 -> daily min 450
    _add_observation(session, sku_a, observed_at=now - timedelta(days=2), price_cents=320)
    _add_observation(session, sku_b, observed_at=now - timedelta(days=2), price_cents=450)
    session.commit()

    stats = get_group_price_stats(
        session,
        group_id=group.id,
        default_unit="kg",
        now=now,
        current_cheapest=SimpleNamespace(unit_price_cents=450.0),
    )
    assert stats == {
        "days": 30,
        "basis": "unit_price",
        "base_unit": "kg",
        "low_cents": 450,
        "high_cents": 500,
        "average_cents": 475.0,
        "typical_cents": 475,
        "sample_days": 2,
        "is_lowest_now": True,
    }
    not_lowest = get_group_price_stats(
        session,
        group_id=group.id,
        default_unit="kg",
        now=now,
        current_cheapest=SimpleNamespace(unit_price_cents=600.0),
    )
    assert not_lowest is not None and not_lowest["is_lowest_now"] is False


def test_group_price_stats_none_without_observations(session):
    group = ensure_group(session, "empty-stats", default_unit="each")
    assert (
        get_group_price_stats(
            session,
            group_id=group.id,
            default_unit="each",
            now=datetime(2027, 1, 20, tzinfo=timezone.utc),
        )
        is None
    )


def test_api_product_history_detail_and_group_sheet_expose_stats(client, session_factory):
    now = datetime.now(timezone.utc)
    with session_factory() as session:
        sku, _ = add_offer(
            session,
            retailer_id="coles",
            external_sku="api-stats",
            name="Stats Pasta 500g",
            item_slug="stats-pasta",
            canonical_unit="kg",
            base_quantity=0.5,
            base_unit="kg",
            price_cents=300,
            pack_quantity=500,
            pack_unit="g",
            category_path="Pantry > Pasta",
            observed_at=now,
            last_checked_at=now,
        )
        sku2, _ = add_offer(
            session,
            retailer_id="aldi",
            external_sku="api-stats-2",
            name="Stats Pasta 1kg",
            item_slug="stats-pasta",
            canonical_unit="kg",
            base_quantity=1,
            base_unit="kg",
            price_cents=500,
            pack_quantity=1,
            pack_unit="kg",
            category_path="Pantry > Pasta",
            observed_at=now,
            last_checked_at=now,
        )
        _add_observation(session, sku, observed_at=now - timedelta(days=1), price_cents=350)
        _add_observation(session, sku, observed_at=now - timedelta(days=2), price_cents=250)
        _add_observation(session, sku2, observed_at=now - timedelta(days=1), price_cents=550)
        session.commit()
        public_id = sku.public_id

    history = client.get(f"/v1/products/{public_id}/history").json()
    assert history["stats_30d"]["basis"] == "pack_price"
    assert history["stats_30d"]["low_cents"] == 250
    assert history["stats_30d"]["typical_cents"] == 300
    assert history["stats_30d"]["sample_days"] == 3

    detail = client.get(f"/v1/products/{public_id}").json()
    assert detail["stats_30d"] == history["stats_30d"]

    sheet = client.get("/v1/groups/stats-pasta/prices").json()
    assert sheet["stats_30d"]["basis"] == "unit_price"
    assert sheet["stats_30d"]["base_unit"] == "kg"
    assert sheet["stats_30d"]["low_cents"] is not None
    offers = {o["retailer_id"]: o for o in sheet["offers"]}
    assert offers["coles"]["stats_30d"]["basis"] == "pack_price"
    assert offers["coles"]["stats_30d"]["low_cents"] == 250

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from cheapchop.catalogue.queries import compare_items, get_item_prices
from cheapchop.catalogue.seed import load_seed
from cheapchop.settings import Settings

from .helpers import NOW, add_offer

SEED = Path(__file__).resolve().parents[1] / "config" / "seed" / "canonical_items.yml"


def test_seed_load_is_idempotent_and_creates_24_items(session):
    first = load_seed(session, SEED)
    second = load_seed(session, SEED)
    assert first.items == 24
    assert first.retailers == 4
    assert first.locations == 4
    assert second.items == 24
    assert second.retailers == 4
    assert second.locations == 4


def test_compare_ranks_by_unit_price_not_pack_price(session):
    # 500 g Coles pack at $3.90 = $7.80/kg; 1 kg ALDI at $4.50 = $4.50/kg.
    add_offer(
        session,
        retailer_id="coles",
        external_sku="tom-500",
        name="Truss Tomatoes 500g",
        item_slug="truss-tomatoes",
        canonical_unit="kg",
        pack_quantity=0.5,
        pack_unit="kg",
        base_quantity=0.5,
        base_unit="kg",
        price_cents=390,
    )
    add_offer(
        session,
        retailer_id="aldi",
        external_sku="tom-1kg",
        name="Truss Tomatoes 1kg",
        item_slug="truss-tomatoes",
        canonical_unit="kg",
        pack_quantity=1,
        pack_unit="kg",
        base_quantity=1,
        base_unit="kg",
        price_cents=450,
    )
    add_offer(
        session,
        retailer_id="woolworths",
        external_sku="tom-250",
        name="Truss Tomatoes 250g",
        item_slug="truss-tomatoes",
        canonical_unit="kg",
        pack_quantity=0.25,
        pack_unit="kg",
        base_quantity=0.25,
        base_unit="kg",
        price_cents=160,
    )
    results = compare_items(session, ["truss-tomatoes"], now=NOW, settings=Settings())
    assert len(results) == 1
    result = results[0]
    assert [o.retailer_id for o in result.offers] == ["aldi", "woolworths", "coles"]
    assert result.cheapest is not None
    assert result.cheapest.retailer_id == "aldi"
    assert result.cheapest.unit_price_cents == 450.0


def test_compare_ignores_multibuy_and_uses_single_unit_price(session):
    add_offer(
        session,
        retailer_id="coles",
        external_sku="tort-8",
        name="Mini Tortillas 8 Pack",
        item_slug="mini-tortillas",
        canonical_unit="each",
        pack_quantity=8,
        pack_unit="each",
        base_quantity=8,
        base_unit="each",
        price_cents=250,
        multibuy_quantity=4,
        multibuy_total_cents=450,
    )
    add_offer(
        session,
        retailer_id="aldi",
        external_sku="tort-8",
        name="Mini Tortillas 8 Pack",
        item_slug="mini-tortillas",
        canonical_unit="each",
        pack_quantity=8,
        pack_unit="each",
        base_quantity=8,
        base_unit="each",
        price_cents=260,
    )
    offer = compare_items(session, ["mini-tortillas"], now=NOW, settings=Settings())[0].cheapest
    assert offer is not None
    assert offer.retailer_id == "coles"
    assert offer.price_cents == 250
    assert offer.multibuy_quantity == 4
    assert offer.multibuy_total_cents == 450


def test_stale_and_expired_offers_are_excluded_from_cheapest(session):
    add_offer(
        session,
        retailer_id="coles",
        external_sku="mango-stale",
        name="Mangoes",
        item_slug="mangoes",
        canonical_unit="each",
        base_quantity=1,
        base_unit="each",
        price_cents=150,
        observed_at=NOW - timedelta(hours=40),
        last_checked_at=NOW - timedelta(hours=40),
    )
    add_offer(
        session,
        retailer_id="aldi",
        external_sku="mango-fresh",
        name="Mangoes",
        item_slug="mangoes",
        canonical_unit="each",
        base_quantity=1,
        base_unit="each",
        price_cents=250,
    )
    result = compare_items(session, ["mangoes"], now=NOW, settings=Settings())[0]
    assert result.cheapest is not None
    assert result.cheapest.retailer_id == "aldi"
    assert [o.retailer_id for o in result.offers] == ["aldi"]

    with_stale = compare_items(
        session, ["mangoes"], include_stale=True, now=NOW, settings=Settings()
    )[0]
    assert len(with_stale.offers) == 2
    assert {o.freshness for o in with_stale.offers} == {"stale", "fresh"}
    assert with_stale.cheapest is not None
    assert with_stale.cheapest.retailer_id == "aldi"


def test_suspended_or_mismatched_matches_are_not_offered(session):
    add_offer(
        session,
        retailer_id="coles",
        external_sku="mango-active",
        name="Mangoes",
        item_slug="mangoes",
        canonical_unit="each",
        base_quantity=1,
        base_unit="each",
        price_cents=250,
    )
    add_offer(
        session,
        retailer_id="aldi",
        external_sku="mango-suspended",
        name="Mangoes",
        item_slug="mangoes",
        canonical_unit="each",
        base_quantity=1,
        base_unit="each",
        price_cents=100,
        match_active=False,
    )
    add_offer(
        session,
        retailer_id="woolworths",
        external_sku="mango-bad-unit",
        name="Mangoes",
        item_slug="mangoes",
        canonical_unit="each",
        base_quantity=1,
        base_unit="kg",
        price_cents=50,
    )
    offer_ids = {
        o.retailer_id for o in get_item_prices(session, "mangoes", now=NOW, settings=Settings()).offers
    }
    assert offer_ids == {"coles"}


def test_manual_valid_until_and_observed_at_drive_freshness(session):
    add_offer(
        session,
        retailer_id="coles",
        external_sku="mango-coles",
        name="Mangoes",
        item_slug="mangoes",
        canonical_unit="each",
        base_quantity=1,
        base_unit="each",
        price_cents=250,
    )
    add_offer(
        session,
        retailer_id="iga",
        external_sku="manual:manual-mangoes",
        name="Mangoes (manual)",
        item_slug="mangoes",
        canonical_unit="each",
        base_quantity=1,
        base_unit="each",
        price_cents=100,
        source_type="manual",
        observed_at=NOW - timedelta(days=15),
        last_checked_at=NOW,  # even a newer import must not extend manual freshness
    )
    result = compare_items(session, ["mangoes"], include_stale=True, now=NOW, settings=Settings())[0]
    assert result.cheapest is not None
    assert result.cheapest.retailer_id == "coles"
    assert {o.retailer_id: o.freshness for o in result.offers}["iga"] == "stale"

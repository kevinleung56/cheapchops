from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select

from cheapchop.catalogue.queries import (
    build_group_scope,
    catalogue_summary,
    compare_items,
    get_group_prices,
    get_item_prices,
    group_category_counts,
    list_groups_page,
    list_products,
)
from cheapchop.catalogue.seed import load_seed
from cheapchop.models import CurrentPrice, Location, Retailer
from cheapchop.settings import Settings

from .helpers import NOW, add_offer, ensure_group, link_group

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


def _link_similar_group(session, slug, category, sku_names, confidence):
    sku_objects = []
    for index, name in enumerate(sku_names, start=1):
        sku, _ = add_offer(
            session,
            retailer_id="coles" if index % 2 else "aldi",
            external_sku=f"{slug}-{index}",
            name=name,
            price_cents=300 + index,
        )
        sku_objects.append(sku)
    group = ensure_group(session, slug, name=slug.replace("-", " ").title(), category=category)
    for sku in sku_objects:
        link_group(session, group, sku, confidence=confidence)
    return group


def test_default_catalogue_hides_similar_only_auto_groups(session):
    _link_similar_group(
        session,
        "mystery-spread",
        "other",
        ["Mystery Spread Smooth 200g", "Mystery Spread Crunchy 200g"],
        Decimal("0.65"),
    )
    page, total = list_groups_page(session, now=NOW)
    assert total == 0
    assert page == []
    assert group_category_counts(session) == []
    assert catalogue_summary(session) == {
        "listed_groups": 0,
        "comparable_groups": 0,
        "comparable_offers": 0,
    }
    # Explicit search still finds similar-only auto groups (ranked after
    # comparable groups), while the default catalogue and summary hide them.
    q_page, q_total = list_groups_page(session, q="mystery", now=NOW)
    assert q_total == 1
    assert [group.slug for group in q_page] == ["mystery-spread"]
    assert q_page[0].comparable is False
    assert group_category_counts(session, q="mystery") == [
        {"category": "other", "count": 1}
    ]
    assert catalogue_summary(session) == {
        "listed_groups": 0,
        "comparable_groups": 0,
        "comparable_offers": 0,
    }


def test_group_with_comparable_and_similar_membership_is_listed(session):
    high_sku, _ = add_offer(
        session,
        retailer_id="coles",
        external_sku="blend-high",
        name="House Blend Coffee 500g",
        price_cents=1200,
    )
    low_sku, _ = add_offer(
        session,
        retailer_id="aldi",
        external_sku="blend-low",
        name="House Blend Coffee 500g",
        price_cents=1100,
    )
    group = ensure_group(
        session, "house-blend-coffee", name="House Blend Coffee", category="pantry"
    )
    link_group(session, group, high_sku, confidence=Decimal("0.80"))
    link_group(session, group, low_sku, confidence=Decimal("0.65"))
    page, total = list_groups_page(session, now=NOW)
    assert total == 1
    assert [item.slug for item in page] == ["house-blend-coffee"]
    assert group_category_counts(session) == [{"category": "pantry", "count": 1}]


def _prepare_competing_membership_group(session, slug, high_external, low_external):
    high_sku, _ = add_offer(
        session,
        retailer_id="coles",
        external_sku=high_external,
        name="Edge Product 500g",
        price_cents=500,
    )
    low_sku, _ = add_offer(
        session,
        retailer_id="aldi",
        external_sku=low_external,
        name="Edge Product 500g",
        price_cents=550,
    )
    group = ensure_group(session, slug, name="Edge Product", category="pantry")
    link_group(session, group, high_sku, confidence=Decimal("0.80"))
    link_group(session, group, low_sku, confidence=Decimal("0.65"))
    return group, high_sku


def _assert_group_hidden(session, q):
    page, total = list_groups_page(session, now=NOW)
    assert total == 0
    assert page == []
    assert group_category_counts(session) == []
    assert catalogue_summary(session) == {
        "listed_groups": 0,
        "comparable_groups": 0,
        "comparable_offers": 0,
    }
    q_page, q_total = list_groups_page(session, q=q, now=NOW)
    assert q_total == 1
    assert len(q_page) == 1
    assert q_page[0].comparable is False
    assert group_category_counts(session, q=q) == [
        {"category": "pantry", "count": 1}
    ]


def test_group_hidden_when_only_comparable_membership_has_inactive_sku(session):
    group, high_sku = _prepare_competing_membership_group(
        session, "inactive-sku", "inactive-sku-high", "inactive-sku-low"
    )
    high_sku.active = False
    session.commit()
    _assert_group_hidden(session, "inactive")


def test_group_hidden_when_only_comparable_membership_has_mismatched_base_unit(session):
    high_sku, _ = add_offer(
        session,
        retailer_id="coles",
        external_sku="unit-high",
        name="Edge Unit 500g",
        price_cents=500,
    )
    low_sku, _ = add_offer(
        session,
        retailer_id="aldi",
        external_sku="unit-low",
        name="Edge Unit 500g",
        price_cents=550,
    )
    group = ensure_group(session, "edge-unit", name="Edge Unit", category="pantry")
    link_group(
        session, group, high_sku, confidence=Decimal("0.80"), base_unit="kg"
    )
    link_group(session, group, low_sku, confidence=Decimal("0.65"))
    _assert_group_hidden(session, "edge-unit")


def test_group_hidden_when_only_comparable_membership_has_inactive_retailer(session):
    group, _ = _prepare_competing_membership_group(
        session, "inactive-retailer", "inactive-retailer-high", "inactive-retailer-low"
    )
    session.get(Retailer, "coles").active = False
    session.commit()
    _assert_group_hidden(session, "inactive")


def test_group_hidden_when_only_comparable_membership_lacks_default_location_price(
    session,
):
    group, _ = _prepare_competing_membership_group(
        session, "no-default-location", "no-default-high", "no-default-low"
    )
    coles_location = session.scalars(
        select(Location).where(
            Location.retailer_id == "coles", Location.is_default.is_(True)
        )
    ).one()
    coles_location.is_default = False
    session.commit()
    _assert_group_hidden(session, "default")


def test_group_hidden_when_only_comparable_membership_has_no_current_price(session):
    group, high_sku = _prepare_competing_membership_group(
        session, "no-current-price", "no-current-high", "no-current-low"
    )
    current_price = session.scalars(
        select(CurrentPrice).where(CurrentPrice.retailer_sku_id == high_sku.id)
    ).one()
    session.delete(current_price)
    session.commit()
    _assert_group_hidden(session, "current")


def test_curated_similar_only_group_remains_listed(session):
    sku, _ = add_offer(
        session,
        retailer_id="coles",
        external_sku="curated-similar",
        name="Special Recipe Sauce 500g",
        price_cents=450,
    )
    group = ensure_group(
        session, "special-recipe-sauce", name="Special Recipe Sauce", category="pantry"
    )
    group.source = "curated"
    session.commit()
    link_group(session, group, sku, confidence=Decimal("0.65"))
    page, total = list_groups_page(session, now=NOW)
    assert total == 1
    assert [item.slug for item in page] == ["special-recipe-sauce"]
    assert group_category_counts(session) == [{"category": "pantry", "count": 1}]


def test_group_category_facets_exclude_hidden_auto_groups(session):
    _link_similar_group(
        session,
        "hidden-auto",
        "other",
        ["Hidden Auto One 100g", "Hidden Auto Two 100g"],
        Decimal("0.65"),
    )
    visible_sku, _ = add_offer(
        session,
        retailer_id="coles",
        external_sku="visible-produce",
        name="Visible Produce 1kg",
        price_cents=600,
    )
    visible = ensure_group(session, "visible-produce", category="produce")
    visible.source = "curated"
    session.commit()
    link_group(session, visible, visible_sku, confidence=Decimal("0.65"))

    assert group_category_counts(session) == [{"category": "produce", "count": 1}]
    page, total = list_groups_page(session, now=NOW)
    assert total == 1
    assert [item.slug for item in page] == ["visible-produce"]


def test_catalogue_summary_counts_visible_comparable_offers(session):
    high1, _ = add_offer(
        session,
        retailer_id="coles",
        external_sku="sum-1",
        name="Summary Pasta 500g",
        price_cents=200,
    )
    high2, _ = add_offer(
        session,
        retailer_id="aldi",
        external_sku="sum-2",
        name="Summary Pasta 500g",
        price_cents=180,
    )
    low, _ = add_offer(
        session,
        retailer_id="iga",
        external_sku="sum-3",
        name="Summary Pasta 500g",
        price_cents=250,
    )
    mismatched_unit, _ = add_offer(
        session,
        retailer_id="woolworths",
        external_sku="sum-4",
        name="Summary Pasta 500g",
        price_cents=220,
    )
    group = ensure_group(session, "summary-pasta", name="Summary Pasta", category="pantry")
    link_group(session, group, high1, confidence=Decimal("0.80"))
    link_group(session, group, high2, confidence=Decimal("0.80"))
    link_group(session, group, low, confidence=Decimal("0.65"))
    link_group(
        session,
        group,
        mismatched_unit,
        confidence=Decimal("0.80"),
        base_unit="kg",
    )
    _link_similar_group(
        session,
        "hidden-summary",
        "other",
        ["Hidden Summary One 100g", "Hidden Summary Two 100g"],
        Decimal("0.65"),
    )
    assert catalogue_summary(session) == {
        "listed_groups": 1,
        "comparable_groups": 1,
        "comparable_offers": 2,
    }


def test_product_search_ignores_category_path_and_orders_by_relevance(session):
    add_offer(
        session,
        retailer_id="coles",
        external_sku="a2-milk",
        name="A2 Milk Full Cream 1L",
        price_cents=350,
        category_path="Dairy Eggs Fridge",
    )
    add_offer(
        session,
        retailer_id="coles",
        external_sku="exact-name",
        name="Eggs",
        price_cents=500,
    )
    add_offer(
        session,
        retailer_id="woolworths",
        external_sku="eggs",
        name="Buttermilk Pancake Shaker 500g",
        price_cents=400,
    )
    add_offer(
        session,
        retailer_id="aldi",
        external_sku="prefix-eggs",
        name="Eggs Free Range 12 Pack",
        price_cents=600,
    )
    add_offer(
        session,
        retailer_id="woolworths",
        external_sku="contains-eggs",
        name="Free Range Eggs 12 Pack",
        price_cents=650,
    )
    brand_sku, _ = add_offer(
        session,
        retailer_id="coles",
        external_sku="brand-eggs",
        name="Farmhouse Omelette Mix",
        price_cents=400,
    )
    brand_sku.brand = "Eggs Co"
    session.commit()
    add_offer(
        session,
        retailer_id="aldi",
        external_sku="size-eggs",
        name="Farmhouse Pancake Mix",
        size_text="Eggs 500g",
        price_cents=450,
    )

    products, total = list_products(session, q="eggs", now=NOW, settings=Settings())
    assert total == 6
    assert [product.name for product in products] == [
        "Eggs",
        "Buttermilk Pancake Shaker 500g",
        "Eggs Free Range 12 Pack",
        "Free Range Eggs 12 Pack",
        "Farmhouse Omelette Mix",
        "Farmhouse Pancake Mix",
    ]
    assert "A2 Milk Full Cream 1L" not in {product.name for product in products}

    page, page_total = list_products(
        session, q="eggs", limit=2, now=NOW, settings=Settings()
    )
    assert page_total == total
    assert [product.name for product in page] == [
        "Eggs",
        "Buttermilk Pancake Shaker 500g",
    ]


def test_group_search_orders_name_before_slug_terms_and_members(session):
    entries = [
        ("coffee-pods", "Coffee Pods", "Breakfast Blend Pods", None),
        ("instant-coffee", "Instant Coffee", "Classic Roast 200g", None),
        ("arabica-coffee", "Arabica Blend", "Whole Bean 1kg", None),
        ("morning-brew", "Morning Brew", "Dark Roast 500g", ["coffee"]),
        (
            "breakfast-spread",
            "Breakfast Spread",
            "Coffee Flavoured Spread 200g",
            ["breakfast-spread"],
        ),
    ]
    for slug, name, member_name, search_terms in entries:
        sku, _ = add_offer(
            session,
            retailer_id="coles",
            external_sku=f"sku-{slug}",
            name=member_name,
            price_cents=500,
        )
        group = ensure_group(session, slug, name=name, category="pantry")
        group.source = "curated"
        if search_terms is not None:
            group.search_terms = search_terms
        session.commit()
        link_group(session, group, sku)

    groups, total = list_groups_page(session, q="coffee", now=NOW)
    assert total == 5
    assert [group.slug for group in groups] == [
        "coffee-pods",
        "instant-coffee",
        "arabica-coffee",
        "morning-brew",
        "breakfast-spread",
    ]


def test_group_search_ranks_comparable_before_similar_only(session):
    _link_similar_group(
        session,
        "toilet-paper",
        "household",
        ["Toilet Paper Soft 4pk", "Toilet Paper Strong 4pk"],
        Decimal("0.65"),
    )
    comparable_group = ensure_group(
        session, "household-rolls", name="Household Rolls", category="household"
    )
    for index, sku_name in enumerate(
        ["Toilet Paper Premium 6pk", "Toilet Paper Premium 12pk"], start=1
    ):
        sku, _ = add_offer(
            session,
            retailer_id="coles",
            external_sku=f"rolls-{index}",
            name=sku_name,
            price_cents=600 + index * 50,
        )
        link_group(session, comparable_group, sku, confidence=Decimal("0.80"))
    session.commit()

    groups, total = list_groups_page(session, q="toilet paper", now=NOW)
    assert total == 2
    assert [group.slug for group in groups] == [
        "household-rolls",
        "toilet-paper",
    ]
    assert groups[0].comparable is True
    assert groups[1].comparable is False
    assert group_category_counts(session, q="toilet paper") == [
        {"category": "household", "count": 2}
    ]
    # Default facets/summary still only include the comparable group.
    assert group_category_counts(session) == [
        {"category": "household", "count": 1}
    ]
    assert catalogue_summary(session) == {
        "listed_groups": 1,
        "comparable_groups": 1,
        "comparable_offers": 2,
    }


def test_group_search_member_fallback_orders_by_matching_member_count(session):
    two_match = ensure_group(
        session, "bathroom-staples", name="Bathroom Staples", category="household"
    )
    for index, sku_name in enumerate(
        ["Paper Towels 2pk", "Paper Towels 4pk"], start=1
    ):
        sku, _ = add_offer(
            session,
            retailer_id="coles" if index == 1 else "aldi",
            external_sku=f"bath-{index}",
            name=sku_name,
            price_cents=300 + index * 50,
        )
        link_group(session, two_match, sku, confidence=Decimal("0.80"))

    one_match = ensure_group(
        session, "cleaning-staples", name="Cleaning Staples", category="household"
    )
    for index, sku_name in enumerate(
        ["Paper Napkins 100pk", "Kitchen Cloths 2pk"], start=1
    ):
        sku, _ = add_offer(
            session,
            retailer_id="coles" if index == 1 else "aldi",
            external_sku=f"clean-{index}",
            name=sku_name,
            price_cents=200 + index * 50,
        )
        link_group(session, one_match, sku, confidence=Decimal("0.80"))
    session.commit()

    groups, total = list_groups_page(session, q="paper", now=NOW)
    assert total == 2
    assert [group.slug for group in groups] == [
        "bathroom-staples",
        "cleaning-staples",
    ]


def test_group_search_demotes_substring_terms_and_weak_single_member_matches(session):
    def add_group(slug, name, category, member_names, search_terms=None):
        group = ensure_group(session, slug, name=name, category=category)
        if search_terms is not None:
            group.search_terms = search_terms
        for index, member_name in enumerate(member_names, start=1):
            sku, _ = add_offer(
                session,
                retailer_id="coles" if index % 2 else "aldi",
                external_sku=f"{slug}-{index}",
                name=member_name,
                price_cents=400 + index * 10,
            )
            link_group(session, group, sku, confidence=Decimal("0.80"))
        return group

    add_group("milo-drink", "Milo Drink", "drinks", ["Milo Original 500g", "Milo Light 500g"])
    add_group(
        "malt-drink",
        "Malt Drink",
        "drinks",
        ["Malt Classic 500g", "Malt Dark 500g"],
        search_terms=["milo"],
    )
    add_group(
        "dessert-mix",
        "Dessert Mix",
        "pantry",
        [
            "Milo Gelato 1L",
            "Milo Sorbet 1L",
            "Vanilla Gelato 1L",
            "Berry Sorbet 1L",
        ],
    )
    add_group(
        "snack-mix",
        "Snack Mix",
        "pantry",
        [
            "Milo Granola Bar 200g",
            "Milo Snack Bites 150g",
            "Oat Bar 200g",
            "Corn Chips 150g",
            "Rice Cakes 100g",
            "Tortilla Chips 150g",
        ],
    )
    add_group(
        "dance-snack",
        "Dance Snack",
        "other",
        ["Dance Bar A", "Dance Bar B"],
        search_terms=["milonga"],
    )
    add_group(
        "ice-cream",
        "Ice Cream",
        "frozen",
        [
            "Milo Ice Cream 1L",
            "Vanilla Ice Cream 1L",
            "Chocolate Ice Cream 1L",
            "Strawberry Ice Cream 1L",
            "Mango Sorbet 1L",
            "Berry Frozen Yoghurt 1L",
        ],
    )
    session.commit()

    groups, total = list_groups_page(session, q="milo", now=NOW)
    assert total == 5
    assert [group.slug for group in groups] == [
        "milo-drink",
        "malt-drink",
        "dessert-mix",
        "snack-mix",
        "dance-snack",
    ]
    # Ice Cream had one Milo member among six, so it is not returned for "milo".
    assert "ice-cream" not in {group.slug for group in groups}
    assert group_category_counts(session, q="milo") == [
        {"category": "drinks", "count": 2},
        {"category": "other", "count": 1},
        {"category": "pantry", "count": 2},
    ]


def _add_group_offers(session, slug, name, category, offer_count, *, source="auto"):
    group = ensure_group(session, slug, name=name, category=category)
    group.source = source
    session.commit()
    for index in range(offer_count):
        sku, _ = add_offer(
            session,
            retailer_id="coles" if index % 2 == 0 else "aldi",
            external_sku=f"{slug}-offer-{index}",
            name=f"{name} Offer {index}",
            price_cents=300 + index * 10,
        )
        link_group(session, group, sku, confidence=Decimal("0.80"))
    return group


def test_collapse_units_lists_one_family_card_with_variants_and_collapsed_summary(session):
    from cheapchop.catalogue.queries import build_group_scope, get_group_prices

    _add_group_offers(session, "bread", "Bread", "bakery", 1, source="curated")
    _add_group_offers(session, "bread-kg", "Bread (kg)", "bakery", 2)
    _add_group_offers(session, "bread-each", "Bread (each)", "bakery", 2)
    _add_group_offers(session, "milk", "Milk", "dairy", 1, source="curated")
    # Active but unmeasured sibling should not appear in detail variants.
    ensure_group(session, "bread-l", name="Bread (L)", category="bakery")
    session.commit()

    default_groups, default_total = list_groups_page(session, now=NOW)
    assert default_total == 4
    assert {group.slug for group in default_groups} == {
        "bread",
        "bread-kg",
        "bread-each",
        "milk",
    }

    collapsed_scope = build_group_scope(session, collapse_units=True)
    collapsed_groups, collapsed_total = list_groups_page(
        session,
        now=NOW,
        scope=collapsed_scope,
        collapse_units=True,
    )
    assert collapsed_total == 2
    assert [group.slug for group in collapsed_groups] == ["bread", "milk"]
    bread = collapsed_groups[0]
    assert bread.name == "Bread"
    assert [variant["slug"] for variant in bread.unit_variants] == [
        "bread",
        "bread-kg",
        "bread-each",
    ]
    assert bread.unit_variants[0] == {
        "slug": "bread",
        "name": "Bread",
        "default_unit": "each",
        "comparable_offer_count": 1,
        "member_count": 1,
    }
    assert collapsed_groups[1].unit_variants == [
        {
            "slug": "milk",
            "name": "Milk",
            "default_unit": "each",
            "comparable_offer_count": 1,
            "member_count": 1,
        }
    ]

    assert group_category_counts(session, scope=collapsed_scope) == [
        {"category": "bakery", "count": 1},
        {"category": "dairy", "count": 1},
    ]
    assert catalogue_summary(session, scope=collapsed_scope) == {
        "listed_groups": 2,
        "comparable_groups": 2,
        "comparable_offers": 6,
    }
    # Default uncollapsed summary remains unchanged.
    assert catalogue_summary(session) == {
        "listed_groups": 4,
        "comparable_groups": 4,
        "comparable_offers": 6,
    }

    # Search collapses matched variants; a suffix-only match can represent itself.
    searched, searched_total = list_groups_page(
        session, q="bread", now=NOW, collapse_units=True
    )
    assert searched_total == 1
    assert searched[0].slug == "bread"
    assert [v["slug"] for v in searched[0].unit_variants] == [
        "bread",
        "bread-kg",
        "bread-each",
    ]
    suffix_only, suffix_total = list_groups_page(
        session, q="each", now=NOW, collapse_units=True
    )
    assert suffix_total == 1
    assert suffix_only[0].slug == "bread-each"
    assert suffix_only[0].name == "Bread (each)"
    assert [v["slug"] for v in suffix_only[0].unit_variants] == ["bread-each"]

    # Group detail returns family variants for both the base and suffix slugs.
    base_prices = get_group_prices(session, "bread", now=NOW)
    assert base_prices is not None
    assert [v["slug"] for v in base_prices.group.unit_variants] == [
        "bread",
        "bread-kg",
        "bread-each",
    ]
    suffix_prices = get_group_prices(session, "bread-each", now=NOW)
    assert suffix_prices is not None
    assert suffix_prices.group.slug == "bread-each"
    assert [v["slug"] for v in suffix_prices.group.unit_variants] == [
        "bread",
        "bread-kg",
        "bread-each",
    ]


def test_collapse_units_family_visibility_combines_single_variant_members(session):
    kg_group = ensure_group(
        session,
        "shallots",
        name="Shallots",
        category="produce",
        default_unit="kg",
    )
    kg_sku, _ = add_offer(
        session,
        retailer_id="coles",
        external_sku="shallots-kg",
        name="French Shallots",
        price_cents=600,
    )
    link_group(session, kg_group, kg_sku, base_quantity=0.25, base_unit="kg")

    each_group = ensure_group(
        session,
        "shallots-each",
        name="Shallots (each)",
        category="produce",
        default_unit="each",
    )
    each_sku, _ = add_offer(
        session,
        retailer_id="aldi",
        external_sku="shallots-each",
        name="Eshallot Bunch",
        price_cents=499,
    )
    link_group(session, each_group, each_sku, base_quantity=1, base_unit="each")
    session.commit()

    # Individually each auto group has only one member, so uncollapsed views stay hidden.
    assert build_group_scope(session).rows == ()
    uncollapsed, uncollapsed_total = list_groups_page(
        session, q="shallots", now=NOW, collapse_units=False
    )
    assert uncollapsed_total == 0 and uncollapsed == []

    collapsed_scope = build_group_scope(session, collapse_units=True)
    assert len(collapsed_scope.rows) == 1
    collapsed, total = list_groups_page(
        session,
        now=NOW,
        scope=collapsed_scope,
        collapse_units=True,
    )
    assert total == 1
    assert collapsed[0].slug == "shallots"
    assert [v["slug"] for v in collapsed[0].unit_variants] == [
        "shallots",
        "shallots-each",
    ]
    assert group_category_counts(session, scope=collapsed_scope) == [
        {"category": "produce", "count": 1}
    ]
    assert catalogue_summary(session, scope=collapsed_scope) == {
        "listed_groups": 1,
        "comparable_groups": 1,
        "comparable_offers": 2,
    }

    searched, searched_total = list_groups_page(
        session, q="shallots", now=NOW, collapse_units=True
    )
    assert searched_total == 1
    assert searched[0].slug == "shallots"
    assert [v["slug"] for v in searched[0].unit_variants] == [
        "shallots",
        "shallots-each",
    ]


def test_collapse_units_all_suffix_family_picks_highest_count_representative(session):
    _add_group_offers(session, "lime-kg", "Limes (kg)", "produce", 2)
    _add_group_offers(session, "lime-each", "Limes (each)", "produce", 3)

    groups, total = list_groups_page(session, now=NOW, collapse_units=True)
    assert total == 1
    assert groups[0].slug == "lime-each"
    assert [v["slug"] for v in groups[0].unit_variants] == [
        "lime-each",
        "lime-kg",
    ]


def test_group_search_similar_only_unit_family_remains_findable_when_collapsed(session):
    _link_similar_group(
        session,
        "toilet-paper",
        "household",
        ["Toilet Paper Soft 4pk", "Toilet Paper Strong 4pk"],
        Decimal("0.65"),
    )
    groups, total = list_groups_page(
        session, q="toilet paper", now=NOW, collapse_units=True
    )
    assert total == 1
    assert groups[0].slug == "toilet-paper"
    assert groups[0].comparable is False
    assert groups[0].unit_variants[0]["slug"] == "toilet-paper"


def test_source_health_window_uses_retailer_even_when_source_id_differs(session):
    from datetime import datetime, timezone

    from cheapchop.models import SourceHealth

    from .helpers import ensure_retailer

    now = datetime(2026, 12, 26, 2, 0, tzinfo=timezone.utc)
    ensure_retailer(session, "iga")
    session.add(
        SourceHealth(
            source_id="igashop",
            retailer_id="iga",
            last_status="succeeded",
            last_attempt_at=now,
            last_success_at=now,
            stale_after_minutes=1080,
        )
    )
    checked = now - timedelta(hours=20)
    sku, _ = add_offer(
        session,
        retailer_id="iga",
        external_sku="iga-window",
        name="Milk 2L",
        price_cents=320,
        observed_at=checked,
        last_checked_at=checked,
    )
    group = ensure_group(session, "milk", name="Milk", category="dairy")
    group.source = "curated"
    session.commit()
    link_group(session, group, sku, confidence=Decimal("1.0"))

    result = get_group_prices(
        session, "milk", settings=Settings(), now=now
    )
    assert result is not None
    offer = next(o for o in result.offers if o.public_id == "iga_iga-window")
    # 20h old: stale under IGA's configured 18h window, even though the
    # global fallback window is 30h and the source id is "igashop".
    assert offer.freshness == "stale"
    assert offer.is_comparable is False


def test_current_inventory_counts_freshness_tiers_and_windows(session):
    from datetime import datetime, timezone

    from cheapchop.catalogue.queries import current_inventory
    from cheapchop.models import SourceHealth
    from cheapchop.settings import Settings

    from .helpers import ensure_retailer

    now = datetime(2026, 12, 26, 2, 0, tzinfo=timezone.utc)
    ensure_retailer(session, "aldi")
    session.add(
        SourceHealth(
            source_id="aldi",
            retailer_id="aldi",
            last_status="succeeded",
            last_attempt_at=now,
            last_success_at=now,
            stale_after_minutes=30,
        )
    )
    # ALDI has a 30-minute window: 45 minutes old is stale.
    add_offer(
        session,
        retailer_id="aldi",
        external_sku="aldi-stale",
        name="Stale Aldi Item",
        price_cents=100,
        last_checked_at=now - timedelta(minutes=45),
    )
    # Coles falls back to 30h: fresh.
    add_offer(
        session,
        retailer_id="coles",
        external_sku="coles-fresh",
        name="Fresh Coles Item",
        price_cents=120,
        last_checked_at=now - timedelta(minutes=30),
    )
    # Tracked mapped SKU uses the global tracked window.
    add_offer(
        session,
        retailer_id="coles",
        external_sku="coles-tracked",
        name="Tracked Coles Item",
        item_slug="tracked-item",
        canonical_unit="each",
        base_quantity=1,
        base_unit="each",
        price_cents=130,
        last_checked_at=now - timedelta(hours=5),
    )
    # Unavailable stock is excluded from fresh coverage.
    add_offer(
        session,
        retailer_id="coles",
        external_sku="coles-unavailable",
        name="Unavailable Coles Item",
        price_cents=140,
        availability="unavailable",
        last_checked_at=now - timedelta(minutes=5),
    )
    # Manual offer fresh for 14 days.
    add_offer(
        session,
        retailer_id="iga",
        external_sku="manual-fresh",
        name="Manual Fresh Item",
        source_type="manual",
        price_cents=150,
        observed_at=now - timedelta(days=2),
    )
    # Manual offer with explicit expiry in the past is not fresh.
    add_offer(
        session,
        retailer_id="iga",
        external_sku="manual-expired",
        name="Manual Expired Item",
        source_type="manual",
        price_cents=160,
        observed_at=now - timedelta(days=2),
        valid_until=(now - timedelta(days=1)).date(),
    )
    session.commit()

    inventory = current_inventory(session, settings=Settings(), now=now)
    overall = inventory["overall"]
    assert overall["total"] == 6
    assert overall["fresh"] == 3
    assert overall["by_tier"] == {
        "catalogue": {"total": 3, "fresh": 1},
        "tracked": {"total": 1, "fresh": 1},
        "manual": {"total": 2, "fresh": 1},
    }
    assert inventory["sources"][("aldi", "automated")]["fresh"] == 0
    assert inventory["sources"][("iga", "manual")]["fresh"] == 1


def test_rebuild_groups_populates_cached_scope_counts_and_search_text(session):
    from cheapchop.catalogue.grouping import rebuild_groups
    from cheapchop.catalogue.queries import build_group_scope_base
    from cheapchop.models import ProductGroup, RetailerSku

    sku1, _ = add_offer(
        session,
        retailer_id="coles",
        external_sku="milk-cached-1",
        name="Cached Search Milk 2L",
        size_text="2L",
        price_cents=300,
        item_slug="milk",
        category_path="Dairy",
    )
    sku2, _ = add_offer(
        session,
        retailer_id="aldi",
        external_sku="milk-cached-2",
        name="Cached Search Milk 1L",
        size_text="1L",
        price_cents=200,
        item_slug="milk",
        category_path="Dairy",
    )
    sku1.brand = "TestBrand"
    rebuild_groups(session)
    session.commit()

    session.refresh(sku1)
    assert "cached search milk" in (sku1.search_text or "")
    assert "testbrand" in (sku1.search_text or "")
    assert "milk-cached-1" in (sku1.search_text or "")

    group = session.scalars(
        select(ProductGroup).where(ProductGroup.slug == "milk")
    ).one()
    assert group.member_count == 2
    assert group.comparable_offer_count == 2
    base = build_group_scope_base(session)
    row = next(r for r in base.rows if r[0].slug == "milk")
    assert (row[1], row[2]) == (2, 2)
    products, total = list_products(session, q="milk-cached-1")
    assert total == 1
    assert products[0].external_sku == "milk-cached-1"

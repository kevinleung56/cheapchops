from __future__ import annotations

from decimal import Decimal

import pytest

from cheapchop.catalogue.grouping import semantic_spec
from sqlalchemy import select

from cheapchop.catalogue.grouping import rebuild_groups
from cheapchop.models import ProductGroup, ProductGroupMembership
from cheapchop.units import normalize_gtin

from .helpers import add_offer


@pytest.mark.parametrize(
    ("name", "category_path", "pack_quantity", "pack_unit", "brand", "expected_slug", "expected_category"),
    [
        ("Greek Style Natural Yogurt 1kg", "Dairy, Eggs & Fridge > Yogurt", 1000, "g", None, "greek-yoghurt", "dairy"),
        ("Greek Style Natural Yogurt 1kg", "browse: Dairy, Eggs & Fridge > Yoghurt", 1000, "g", "Woolworths", "greek-yoghurt", "dairy"),
        ("Milk Full Cream 2L", "Dairy, Eggs & Fridge > Milk", 2, "L", None, "milk", "dairy"),
        ("Coles Full Cream Milk 2L", "Dairy, Eggs & Fridge > Milk", 2, "L", "Coles", "milk", "dairy"),
        ("Sourdough Bread 650g", "Bakery > Bread", 650, "g", None, "sourdough", "bakery"),
        ("Egg Pasta 500g", "Pantry > Pasta", 500, "g", None, "pasta", "pantry"),
        ("Butter Chicken 400g", "Pantry > Ready Meals", 400, "g", None, "ready-meals", "pantry"),
        ("Brownie Mix 500g", "Pantry > Baking", 500, "g", None, "baking-mix", "pantry"),
        ("Protein Bar Chocolate 60g", "Health & Beauty > Sports Nutrition > Protein Bars", 60, "g", None, "protein-bars", "pantry"),
        ("Laundry Detergent 2L", "Home > Laundry", 2, "L", None, "household-cleaner", "other"),
        ("Toilet Paper 12 Pack", "Health & Beauty > Paper Goods", 12, "each", None, "paper-good", "other"),
    ],
)
def test_grouping_regression_corpus(
    name, category_path, pack_quantity, pack_unit, brand, expected_slug, expected_category
):
    spec = semantic_spec(
        name=name,
        brand=brand,
        category_path=category_path,
        pack_quantity=Decimal(str(pack_quantity)),
        pack_unit=pack_unit,
        size_text=None,
    )
    assert spec is not None
    assert spec.slug == expected_slug
    assert spec.category == expected_category
    if spec.category == "other":
        assert spec.confidence < Decimal("0.75")


@pytest.mark.parametrize(
    ("name", "category_path"),
    [
        ("Dog Food Chicken 1kg", "Pet > Dog Food"),
        ("Cat Litter 10L", "Pet > Cat Litter"),
    ],
)
def test_pet_products_stay_ungrouped(name, category_path):
    assert (
        semantic_spec(
            name=name,
            brand=None,
            category_path=category_path,
            pack_quantity=Decimal("1"),
            pack_unit="kg",
            size_text=None,
        )
        is None
    )


def test_tea_towel_stays_low_confidence_non_food():
    spec = semantic_spec(
        name="Tea Towel 2 Pack",
        brand=None,
        category_path="Household > Cleaning",
        pack_quantity=Decimal("2"),
        pack_unit="each",
        size_text=None,
    )
    assert spec is not None
    assert spec.category == "other"
    assert spec.confidence < Decimal("0.75")


def test_normalize_gtin_strips_formatting_and_validates_length():
    assert normalize_gtin(" 9300-675 024391 ") == "9300675024391"
    assert normalize_gtin("1234") is None
    assert normalize_gtin("") is None
    assert normalize_gtin(None) is None


def test_formatted_and_plain_gtins_share_exact_group(session):
    sku_a, _ = add_offer(
        session,
        retailer_id="coles",
        external_sku="gtin-a",
        name="Oat Milk 1L",
        price_cents=350,
        pack_quantity=1,
        pack_unit="L",
        category_path="Dairy, Eggs & Fridge > Milk",
        gtin="9300-6750-24391",
    )
    sku_b, _ = add_offer(
        session,
        retailer_id="woolworths",
        external_sku="gtin-b",
        name="Oat Milk 1L",
        price_cents=340,
        pack_quantity=1,
        pack_unit="L",
        category_path="browse: Dairy, Eggs & Fridge > Milk",
        gtin="9300675024391",
    )
    rebuild_groups(session)
    session.commit()
    group = session.scalars(
        select(ProductGroup).where(ProductGroup.slug == "gtin-9300675024391")
    ).one()
    assert group.attributes.get("gtin") == "9300675024391"
    member_sku_ids = set(
        session.scalars(
            select(ProductGroupMembership.retailer_sku_id).where(
                ProductGroupMembership.group_id == group.id,
                ProductGroupMembership.active.is_(True),
            )
        ).all()
    )
    assert member_sku_ids == {sku_a.id, sku_b.id}

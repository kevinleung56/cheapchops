from __future__ import annotations

from decimal import Decimal

from cheapchop.catalogue.grouping import rebuild_groups, semantic_spec
from cheapchop.catalogue.queries import get_group_prices, list_groups, list_products
from cheapchop.models import ProductGroup

from .helpers import add_offer


def test_singular_plural_type_fallbacks_collapse_to_one_family():
    muffin_bar = semantic_spec(
        name="Banana Muffin Bars 10 Pack 420g",
        category_path="Bakery",
        pack_quantity=420,
        pack_unit="g",
    )
    muffins = semantic_spec(
        name="Blueberry Muffins 4 Pack 420g",
        category_path="Bakery",
        pack_quantity=420,
        pack_unit="g",
    )
    assert muffin_bar and muffins
    assert muffin_bar.slug == muffins.slug == "muffin"
    assert muffin_bar.name == muffins.name == "Muffin"


def test_singular_plural_leaf_fallbacks_collapse_to_one_family():
    coles_softener = semantic_spec(
        name="Fabric Softener Concentrate Sandalwood",
        category_path="Cleaning & Laundry > Laundry > Fabric Softener",
        pack_quantity=1,
        pack_unit="L",
    )
    iga_softener = semantic_spec(
        name="Comfort Fabric Conditioner Paris",
        category_path="Grocery > Household > Laundry > Fabric Softeners",
        pack_quantity=1,
        pack_unit="L",
    )
    aldi_melon = semantic_spec(
        name="Golden Melon each",
        category_path="Fruits Vegetables > Fresh Fruits",
        pack_quantity=1,
        pack_unit="each",
    )
    coles_melon = semantic_spec(
        name="Rockmelon Whole",
        category_path="Fruit & Vegetables > Fruit > Melons",
        pack_quantity=1,
        pack_unit="each",
    )
    iga_toothbrush = semantic_spec(
        name="Colgate Toothbrush 360 Degrees Soft",
        category_path="Grocery > Health and Beauty > Dental Care > Tooth Brushes",
        pack_quantity=1,
        pack_unit="each",
    )
    coles_toothbrush = semantic_spec(
        name="Zig Zag Value Pack Soft Toothbrush",
        category_path="Health & Beauty > Dental Care > Toothbrushes",
        pack_quantity=1,
        pack_unit="each",
    )
    assert coles_softener and iga_softener
    assert coles_softener.slug == iga_softener.slug == "fabric-softener"
    assert coles_softener.name == iga_softener.name == "Fabric Softener"
    assert aldi_melon and coles_melon
    assert aldi_melon.slug == coles_melon.slug == "melon"
    assert iga_toothbrush and coles_toothbrush
    assert iga_toothbrush.slug == coles_toothbrush.slug == "toothbrush"
    assert iga_toothbrush.name == coles_toothbrush.name == "Toothbrush"


def test_fish_cakes_and_rolls_stay_out_of_bakery_families():
    cake = semantic_spec(
        name="Chocolate Mud Cake 600g",
        category_path="Bakery",
        pack_quantity=600,
        pack_unit="g",
    )
    fish_cakes = semantic_spec(
        name="Fish Cakes 290g/ 2pk",
        category_path="Meat Seafood",
        pack_quantity=290,
        pack_unit="g",
    )
    coles_fish_cakes = semantic_spec(
        name="Frozen Crunchy Crumb Fish Cakes 6 Pack",
        category_path="Frozen > Frozen Fish & Seafood > Fish Fingers & Cakes",
        pack_quantity=300,
        pack_unit="g",
    )
    spring_roll = semantic_spec(
        name="Pandaroo Ingredients Rice Paper Spring Roll",
        category_path="Grocery > Pantry > International Foods > Asian and Thai",
        pack_quantity=150,
        pack_unit="g",
    )
    fruit_rolls = semantic_spec(
        name="Fruit Rolls 6 Pack 94g",
        category_path="Pantry",
        pack_quantity=94,
        pack_unit="g",
    )
    bread_rolls = semantic_spec(
        name="Community Co Pane Di Casa Mini Plain",
        category_path="Grocery > Bakery > Fresh, and In-Store Bakery > Rolls",
        pack_quantity=310,
        pack_unit="g",
    )
    assert cake and cake.slug == "cake"
    assert fish_cakes and coles_fish_cakes
    assert fish_cakes.slug == coles_fish_cakes.slug == "fish-cakes"
    assert spring_roll and spring_roll.slug == "spring-rolls"
    assert fruit_rolls and fruit_rolls.slug == "fruit-rolls"
    assert bread_rolls and bread_rolls.slug == "bread-rolls"


def test_fallback_families_reuse_established_plural_slugs():
    cases = [
        (
            ("Wheat Biscuits Value Pack 1.12kg", "Pantry > Cereals Muesli", 1120, "g"),
            ("Monte Carlo Cream Biscuits 250g", "Pantry > Biscuit Cookies", 250, "g"),
            "biscuits",
        ),
        (
            ("White Cocktail Onions 150g", "Pantry > Canned Food", 150, "g"),
            ("Brown Onions 1kg", "Fruits Vegetables", 1000, "g"),
            "onions",
        ),
        (
            ("Baby Cucumbers 680g", "Pantry > Canned Food", 680, "g"),
            ("Lebanese Cucumbers 600g", "Fruits Vegetables > Fresh Vegetables", 600, "g"),
            "cucumbers",
        ),
        (
            ("Mixed Nuts Roasted & Salted 1kg", "Pantry", 1000, "g"),
            ("Natural Walnuts 500g", "Pantry > Dried Fruits Nuts Jerky", 500, "g"),
            "nuts",
        ),
        (
            ("Sausage Selection Pack", "Meat & Seafood > Bbq, Sausages & Burgers > Sausages", 1, "kg"),
            ("Pork Sausages 500g", "Meat Seafood", 500, "g"),
            "sausages",
        ),
    ]
    for left, right, expected in cases:
        left_spec = semantic_spec(
            name=left[0], category_path=left[1], pack_quantity=left[2], pack_unit=left[3]
        )
        right_spec = semantic_spec(
            name=right[0], category_path=right[1], pack_quantity=right[2], pack_unit=right[3]
        )
        assert left_spec and right_spec
        assert left_spec.slug == right_spec.slug == expected


def test_semantic_spec_groups_yoghurt_variants_without_false_equivalence():
    greek_1kg = semantic_spec(
        name="Greek Style Natural Yogurt 1kg",
        category_path="Dairy, Eggs & Fridge > Yogurt",
        pack_quantity=1000,
        pack_unit="g",
    )
    greek_500g = semantic_spec(
        name="Greek Style Thick & Creamy Natural Yogurt 500g",
        category_path="Dairy, Eggs & Fridge > Yogurt",
        pack_quantity=500,
        pack_unit="g",
    )
    vanilla = semantic_spec(
        name="Greek Style Vanilla Yogurt 1kg",
        category_path="Dairy, Eggs & Fridge > Yogurt",
        pack_quantity=1,
        pack_unit="kg",
    )
    mango = semantic_spec(
        name="Mango Yogurt 170g",
        category_path="Dairy, Eggs & Fridge > Yogurt",
        pack_quantity=170,
        pack_unit="g",
    )
    assert greek_1kg and greek_500g and vanilla and mango
    assert greek_1kg.slug == greek_500g.slug == vanilla.slug == "greek-yoghurt"
    assert greek_1kg.variant.get("style") == "greek"
    assert vanilla.variant.get("flavor") == "vanilla"
    assert mango.slug == "flavoured-yoghurt"
    assert mango.variant.get("flavor") == "mango"
    assert mango.slug != vanilla.slug
    assert greek_1kg.default_unit == "kg"
    assert greek_1kg.base_quantity == Decimal("1.0000")
    assert greek_500g.base_quantity == Decimal("0.5000")
    assert greek_1kg.confidence >= Decimal("0.75")
    assert "yogurt" in mango.search_terms
    assert "vanilla" in vanilla.search_terms


def test_plain_yoghurt_separates_flavoured_and_keeps_product_searchable():
    plain = semantic_spec(
        name="Organic Natural Yogurt 1kg",
        category_path="Dairy, Eggs & Fridge > Yogurt",
        pack_quantity=1,
        pack_unit="kg",
    )
    honey = semantic_spec(
        name="Thick & Creamy Yoghurt Yellow Box Honey 500g",
        category_path="Dairy, Eggs & Fridge > Yoghurt",
        pack_quantity=500,
        pack_unit="g",
    )
    assert plain and plain.name == "Natural Yoghurt"
    assert plain.slug == "natural-yoghurt"
    assert plain.variant.get("style") == "natural"
    assert honey and honey.slug == "flavoured-yoghurt"
    assert honey.variant.get("flavor") == "honey"
    assert honey.slug != plain.slug


def test_flavoured_and_cheese_variants_stay_in_their_families():
    greek_vanilla = semantic_spec(
        name="Chobani Fit Greek Yoghurt Vanilla 160g",
        brand="Chobani",
        category_path="Dairy, Eggs & Fridge > Yoghurt > Greek Yoghurt",
        pack_quantity=160,
        pack_unit="g",
    )
    greek_plain = semantic_spec(
        name="Farmers Union Yoghurt Greek Yoghurt 240g",
        brand="Farmers Union",
        category_path="Dairy, Eggs & Fridge > Yoghurt > Natural Yoghurt",
        pack_quantity=240,
        pack_unit="g",
    )
    brie = semantic_spec(
        name="Jindi Brie Cheese 115g",
        brand="Jindi",
        category_path="Dairy, Eggs & Fridge > Cheese > Brie and Soft Cheese",
        pack_quantity=115,
        pack_unit="g",
    )
    camembert = semantic_spec(
        name="Double Cream Camembert 200g",
        category_path="Dairy, Eggs & Fridge > Cheese",
        pack_quantity=200,
        pack_unit="g",
    )
    cheddar_slices = semantic_spec(
        name="Bega Tasty Cheese Slices 250g",
        brand="Bega",
        category_path="Dairy, Eggs & Fridge > Cheese > Sliced Cheese",
        pack_quantity=250,
        pack_unit="g",
    )
    cheddar_block = semantic_spec(
        name="Mainland Tasty Cheese Block 500g",
        brand="Mainland",
        category_path="Dairy, Eggs & Fridge > Cheese > Cheese Blocks",
        pack_quantity=500,
        pack_unit="g",
    )
    assert greek_vanilla and greek_plain and greek_vanilla.slug == greek_plain.slug == "greek-yoghurt"
    assert greek_vanilla.variant.get("flavor") == "vanilla"
    assert brie and camembert and brie.slug == "brie-cheese"
    assert camembert.slug == "camembert-cheese"
    assert cheddar_slices and cheddar_block
    assert cheddar_slices.slug == cheddar_block.slug == "cheddar-cheese"
    assert cheddar_slices.variant.get("form") == "slices"
    assert cheddar_block.variant.get("form") == "block"


def test_potato_chips_flavors_collapse_and_corn_chips_stay_separate():
    chicken = semantic_spec(
        name="Smith's Potato Chips Chicken 150g",
        brand="Smith's",
        category_path="Pantry > Snacks > Potato Chips",
        pack_quantity=150,
        pack_unit="g",
    )
    salt_vinegar = semantic_spec(
        name="Smith's Potato Chips Salt & Vinegar 150g",
        brand="Smith's",
        category_path="Pantry > Snacks > Potato Chips",
        pack_quantity=150,
        pack_unit="g",
    )
    corn = semantic_spec(
        name="CC's Corn Chips Original 200g",
        brand="CC's",
        category_path="Pantry > Snacks > Corn Chips and Salsa",
        pack_quantity=200,
        pack_unit="g",
    )
    shapes = semantic_spec(
        name="Arnott's Shapes Chicken Crimpy 175g",
        brand="Arnott's",
        category_path="Pantry > Snacks > Crisps and Crackers",
        pack_quantity=175,
        pack_unit="g",
    )
    assert chicken and salt_vinegar and chicken.slug == salt_vinegar.slug == "potato-chips"
    assert chicken.variant.get("flavor") == "chicken"
    assert "salt & vinegar" in (salt_vinegar.variant.get("flavor") or "")
    assert corn and corn.slug == "corn-chips"
    assert shapes and shapes.slug == "crackers"
    assert shapes.variant.get("flavor") == "chicken"


def test_unknown_product_type_stays_ungrouped_without_singleton_group(session):
    from cheapchop.catalogue.queries import list_products

    add_offer(
        session,
        retailer_id="aldi",
        external_sku="mystery-200g",
        name="Mystery Item 200g",
        price_cents=250,
        pack_quantity=200,
        pack_unit="g",
        size_text="200g",
        category_path="Miscellaneous",
    )
    rebuild_groups(session)
    session.commit()
    assert semantic_spec(
        name="Mystery Item 200g",
        category_path="Miscellaneous",
        pack_quantity=200,
        pack_unit="g",
    ) is None
    assert get_group_prices(session, "mystery-item") is None
    products, _total = list_products(session, q="Mystery Item")
    assert len(products) == 1
    assert products[0].group_slug is None


def test_rebuild_groups_combines_pack_sizes_using_unit_prices(session):
    add_offer(
        session,
        retailer_id="aldi",
        external_sku="yog-1kg",
        name="Greek Style Natural Yogurt 1kg",
        price_cents=500,
        pack_quantity=1,
        pack_unit="kg",
        size_text="1kg",
        category_path="Dairy, Eggs & Fridge > Yogurt",
    )
    add_offer(
        session,
        retailer_id="coles",
        external_sku="yog-500g",
        name="Greek Style Thick & Creamy Natural Yogurt 500g",
        price_cents=300,
        pack_quantity=500,
        pack_unit="g",
        size_text="500g",
        category_path="Dairy, Eggs & Fridge > Yogurt",
    )
    summary = rebuild_groups(session)
    session.commit()
    assert summary.groups_created >= 1

    result = get_group_prices(session, "greek-yoghurt")
    assert result is not None
    assert result.group.comparable is True
    assert len(result.offers) == 2
    assert [o.retailer_id for o in result.offers] == ["aldi", "coles"]
    assert result.offers[0].unit_price_cents == 500.0
    assert result.offers[1].unit_price_cents == 600.0
    assert result.cheapest is not None
    assert result.cheapest.retailer_id == "aldi"
    assert result.offers[0].confidence == Decimal("0.8000")

    # Running again updates rather than duplicating.
    again = rebuild_groups(session)
    session.commit()
    assert again.groups_created == 0
    assert again.memberships_created == 0
    assert session.query(ProductGroup).filter_by(slug="greek-yoghurt").count() == 1


def test_family_unit_variants_do_not_create_per_product_suffixes(session):
    from sqlalchemy import select

    for retailer, sku, name, qty, unit in [
        ("coles", "mango-each-1", "R2e2 Mango Each", 1, "each"),
        ("aldi", "mango-each-2", "Kensington Pride Mango Each", 1, "each"),
        ("coles", "mango-kg-1", "Mangoes Prepacked 1kg", 1, "kg"),
        ("aldi", "mango-kg-2", "Mangoes Prepacked 2kg", 2, "kg"),
    ]:
        add_offer(
            session,
            retailer_id=retailer,
            external_sku=sku,
            name=name,
            price_cents=500,
            pack_quantity=qty,
            pack_unit=unit,
            category_path="Fruits Vegetables > Fresh Fruits",
        )
    rebuild_groups(session)
    session.commit()
    groups = session.scalars(
        select(ProductGroup).where(
            ProductGroup.active.is_(True),
            ProductGroup.slug.like("mangoes%"),
        )
    ).all()
    assert len(groups) == 2
    assert {group.default_unit for group in groups} == {"each", "kg"}
    assert all(not group.slug.rsplit("-", 1)[-1].isdigit() for group in groups)


def test_low_confidence_products_are_similar_only(session):
    add_offer(
        session,
        retailer_id="aldi",
        external_sku="mystery-toothpaste",
        name="Mystery Toothpaste 200g",
        price_cents=250,
        pack_quantity=200,
        pack_unit="g",
        size_text="200g",
        category_path="Miscellaneous",
    )
    rebuild_groups(session)
    session.commit()

    result = get_group_prices(session, "toothpaste")
    assert result is not None
    assert result.group.comparable is False
    assert result.offers == []
    assert len(result.similar) == 1
    assert result.similar[0].confidence < Decimal("0.75")
    assert result.cheapest is None


def test_curated_mapping_is_preserved_as_high_confidence_membership(session):
    add_offer(
        session,
        retailer_id="coles",
        external_sku="mango-1",
        name="Kensington Pride Mangoes Medium",
        item_slug="mangoes",
        canonical_unit="each",
        base_quantity=1,
        base_unit="each",
        pack_quantity=1,
        pack_unit="each",
        price_cents=250,
    )
    add_offer(
        session,
        retailer_id="aldi",
        external_sku="mango-auto",
        name="Mangoes Each",
        price_cents=199,
        pack_quantity=1,
        pack_unit="each",
        category_path="Fruits & Vegetables > Fresh Fruits",
    )
    rebuild_groups(session)
    session.commit()

    result = get_group_prices(session, "mangoes")
    assert result is not None
    assert result.group.source == "curated"
    assert result.group.comparable is True
    by_retailer = {o.retailer_id: o for o in result.offers}
    assert by_retailer["coles"].confidence == Decimal("1.0000")
    assert by_retailer["coles"].unit_price_cents == 250.0


def test_unmeasured_product_stays_in_product_inventory_but_not_grouped(session):
    add_offer(
        session,
        retailer_id="aldi",
        external_sku="loose-item",
        name="Loose Mystery Item",
        price_cents=199,
        category_path="Pantry > Miscellaneous",
    )
    rebuild_groups(session)
    session.commit()

    products, total = list_products(session, q="Loose Mystery")
    assert total == 1
    assert products[0].group_slug is None
    assert products[0].current is not None
    assert products[0].current.price_cents == 199
    assert list_groups(session, q="Loose Mystery") == []


def test_incremental_grouping_and_singleton_list_filter(session):
    from sqlalchemy import select

    from cheapchop.catalogue.queries import list_groups_page
    from cheapchop.models import RetailerSku

    add_offer(
        session,
        retailer_id="aldi",
        external_sku="greek-1kg",
        name="Greek Style Natural Yogurt 1kg",
        price_cents=500,
        pack_quantity=1,
        pack_unit="kg",
        category_path="Dairy, Eggs & Fridge > Yogurt",
    )
    rebuild_groups(session)
    session.commit()
    # Auto groups with only one product are hidden from the default group list
    # but the product remains searchable in product inventory.
    groups, total = list_groups_page(session, q="greek")
    assert total == 0 and groups == []

    add_offer(
        session,
        retailer_id="coles",
        external_sku="greek-500g",
        name="Greek Style Thick & Creamy Natural Yogurt 500g",
        price_cents=300,
        pack_quantity=500,
        pack_unit="g",
        category_path="Dairy, Eggs & Fridge > Yogurt",
    )
    new_sku = session.scalars(
        select(RetailerSku).where(RetailerSku.external_sku == "greek-500g")
    ).one()
    summary = rebuild_groups(session, sku_ids=[new_sku.id])
    session.commit()
    assert summary.memberships_created == 1
    groups, total = list_groups_page(session, q="greek")
    assert total == 1
    assert groups[0].slug == "greek-yoghurt"
    assert groups[0].offer_count == 2
    assert groups[0].cheapest.retailer_id == "aldi"


def test_gtin_links_equivalent_products_across_retailers_and_audits(session):
    from sqlalchemy import select

    from cheapchop.catalogue.grouping import (
        assign_sku_to_group,
        audit_groups,
        merge_groups,
        unassign_sku_grouping,
    )
    from cheapchop.catalogue.queries import list_groups_page
    from cheapchop.models import ProductGroup, RetailerSku

    add_offer(
        session,
        retailer_id="aldi",
        external_sku="cola-aldi",
        name="Coca-Cola Classic Cans 375ml",
        price_cents=699,
        pack_quantity=375,
        pack_unit="mL",
        category_path="Drinks",
        gtin="9300675012345",
    )
    add_offer(
        session,
        retailer_id="coles",
        external_sku="cola-coles",
        name="Coca Cola Soft Drink Cans",
        price_cents=749,
        pack_quantity=375,
        pack_unit="mL",
        category_path="Drinks",
        gtin="9300675012345",
    )
    rebuild_groups(session)
    session.commit()
    groups, total = list_groups_page(session, q="gtin")
    assert total == 1
    assert groups[0].slug == "gtin-9300675012345"
    assert groups[0].offer_count == 2
    assert groups[0].source == "auto"
    report = audit_groups(session)
    assert report["gtin_groups"] == 1
    assert report["listed_groups"] >= 1
    assert report["grouped_products"] == 2

    # Manual assign + exclusion override survive incremental rebuilds.
    assigned = assign_sku_to_group(
        session,
        public_id="coles_cola-coles",
        group_slug="gtin-9300675012345",
        notes="manual check",
    )
    session.commit()
    assert assigned[1].slug == "gtin-9300675012345"
    unassign_sku_grouping(session, public_id="coles_cola-coles")
    session.commit()
    coles = session.scalars(
        select(RetailerSku).where(RetailerSku.external_sku == "cola-coles")
    ).one()
    rebuild_groups(session, sku_ids=[coles.id])
    session.commit()
    report = audit_groups(session)
    assert report["excluded_products"] == 1

    # Merge moves memberships and hides the source group.
    target = ProductGroup(
        slug="merge-target",
        name="Merge Target",
        category="drinks",
        default_unit="L",
        search_terms=[],
        attributes={},
        source="auto",
        active=True,
    )
    session.add(target)
    session.flush()
    result = merge_groups(
        session, source_slug="gtin-9300675012345", target_slug="merge-target"
    )
    session.commit()
    assert result["moved"] == 1
    source = session.scalars(
        select(ProductGroup).where(ProductGroup.slug == "gtin-9300675012345")
    ).one()
    assert source.active is False
    assert source.attributes.get("merged_into") == "merge-target"


def test_catalogue_snapshot_older_than_7_days_is_not_cheapest(session):
    from datetime import timedelta

    from cheapchop.catalogue.queries import get_group_prices
    from cheapchop.models import SourceHealth
    from cheapchop.settings import Settings
    from .helpers import NOW, ensure_retailer

    ensure_retailer(session, "coles")
    session.add(
        SourceHealth(
            source_id="coles",
            retailer_id="coles",
            last_status="succeeded",
            last_attempt_at=NOW,
            last_success_at=NOW,
            stale_after_minutes=30240,
        )
    )
    old = NOW - timedelta(days=10)
    add_offer(
        session,
        retailer_id="coles",
        external_sku="yog-old",
        name="Greek Style Natural Yogurt 1kg",
        price_cents=100,
        pack_quantity=1,
        pack_unit="kg",
        observed_at=old,
        last_checked_at=old,
        category_path="Dairy, Eggs & Fridge > Yogurt",
    )
    add_offer(
        session,
        retailer_id="coles",
        external_sku="yog-new",
        name="Greek Style Natural Yogurt 500g",
        price_cents=300,
        pack_quantity=500,
        pack_unit="g",
        observed_at=NOW,
        last_checked_at=NOW,
        category_path="Dairy, Eggs & Fridge > Yogurt",
    )
    rebuild_groups(session)
    session.commit()
    result = get_group_prices(
        session, "greek-yoghurt", settings=Settings(), now=NOW
    )
    assert result is not None
    by_sku = {offer.public_id: offer for offer in result.offers}
    old_offer = by_sku["coles_yog-old"]
    new_offer = by_sku["coles_yog-new"]
    assert old_offer.freshness == "fresh"  # within 21-day source window
    assert old_offer.freshness_tier == "catalogue"
    assert old_offer.is_comparable is False  # older than 7-day comparison cap
    assert new_offer.is_comparable is True
    assert result.cheapest is not None
    assert result.cheapest.public_id == "coles_yog-new"

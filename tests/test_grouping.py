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


def test_head_noun_guards_keep_butter_family_clean():
    butter = semantic_spec(
        name="Mainland Salted Butter 250g",
        category_path="Dairy, Eggs & Fridge > Butter",
        pack_quantity=250,
        pack_unit="g",
    )
    butter_chicken = semantic_spec(
        name="Butter Chicken 350g",
        category_path="Dairy, Eggs & Fridge > Ready Meals",
        pack_quantity=350,
        pack_unit="g",
    )
    butter_beans = semantic_spec(
        name="Butter Beans 400g",
        category_path="Pantry > Canned Beans & Legumes",
        pack_quantity=400,
        pack_unit="g",
    )
    butter_leaf = semantic_spec(
        name="Butter Leaf Mix 120g",
        category_path="Fruit & Vegetables > Packaged Salad",
        pack_quantity=120,
        pack_unit="g",
    )
    pickles = semantic_spec(
        name="Bread & Butter Pickles 500g",
        category_path="Pantry > Pickled Vegetables",
        pack_quantity=500,
        pack_unit="g",
    )
    fudge = semantic_spec(
        name="Butter Luxury Fudge 150g",
        category_path="Pantry > Sweets & Lollies",
        pack_quantity=150,
        pack_unit="g",
    )
    croissants = semantic_spec(
        name="All Butter Croissants 4 Pack 200g",
        category_path="Bakery",
        pack_quantity=200,
        pack_unit="g",
    )
    steak = semantic_spec(
        name="Steak with Garlic Butter 300g",
        category_path="Meat & Seafood > Beef",
        pack_quantity=300,
        pack_unit="g",
    )
    assert butter and butter.slug == "butter" and butter.category == "dairy"
    assert butter_chicken and butter_chicken.slug == "ready-meals"
    assert butter_chicken.category == "pantry"
    assert butter_beans and butter_beans.slug == "canned-beans"
    assert butter_leaf and butter_leaf.slug != "butter"
    assert butter_leaf.category == "produce"
    assert pickles and pickles.slug == "pickles"
    assert fudge and fudge.slug == "confectionery"
    assert croissants and croissants.slug == "croissants"
    assert croissants.category == "bakery"
    assert steak and steak.slug != "butter"


def test_head_noun_guards_keep_eggs_family_clean():
    eggs = semantic_spec(
        name="Free Range Eggs 12 Pack 700g",
        category_path="Dairy, Eggs & Fridge > Eggs",
        pack_quantity=700,
        pack_unit="g",
    )
    fettuccine = semantic_spec(
        name="Free Range Egg Fettuccine 375g",
        category_path="Dairy, Eggs & Fridge > Fresh Pasta",
        pack_quantity=375,
        pack_unit="g",
    )
    linguine = semantic_spec(
        name="Free Range Egg Linguine 375g",
        category_path="Dairy, Eggs & Fridge > Eggs",
        pack_quantity=375,
        pack_unit="g",
    )
    pappardelle = semantic_spec(
        name="Free Range Egg Pappardelle 375g",
        category_path="Pantry > Pasta & Rice",
        pack_quantity=375,
        pack_unit="g",
    )
    kinder = semantic_spec(
        name="Kinder Surprise Egg 20g",
        category_path="Pantry > Confectionery > Chocolate",
        pack_quantity=20,
        pack_unit="g",
    )
    assert eggs and eggs.slug == "eggs" and eggs.category == "dairy"
    assert fettuccine and fettuccine.slug == "pasta"
    assert fettuccine.category == "pantry"
    assert linguine and linguine.slug == "pasta"
    assert pappardelle and pappardelle.slug == "pasta"
    assert kinder and kinder.slug in ("chocolate", "confectionery")
    assert kinder.category == "pantry"


def test_head_noun_guards_keep_cheese_family_clean():
    cheese = semantic_spec(
        name="Mainland Tasty Cheese Block 500g",
        category_path="Dairy, Eggs & Fridge > Cheese > Cheese Blocks",
        pack_quantity=500,
        pack_unit="g",
    )
    twisties = semantic_spec(
        name="Cheese Twisties 90g",
        category_path="Pantry > Snacks > Chips, Crisps & Popcorn",
        pack_quantity=90,
        pack_unit="g",
    )
    rice_crackers = semantic_spec(
        name="Rice Crackers Cheese 130g",
        category_path="Pantry > Snacks > Crackers",
        pack_quantity=130,
        pack_unit="g",
    )
    risotto = semantic_spec(
        name="4 Cheese Risotto 350g",
        category_path="Pantry > Ready Meals",
        pack_quantity=350,
        pack_unit="g",
    )
    mac_cheese = semantic_spec(
        name="Macaroni & Cheese 400g",
        category_path="Dairy, Eggs & Fridge > Ready Meals",
        pack_quantity=400,
        pack_unit="g",
    )
    chicken_mac = semantic_spec(
        name="Chicken & Bacon Macaroni Cheese 400g",
        category_path="Pantry > Ready Meals",
        pack_quantity=400,
        pack_unit="g",
    )
    assert cheese and cheese.slug == "cheddar-cheese"
    assert cheese.category == "dairy"
    assert twisties and twisties.slug == "corn-chips"
    assert twisties.category == "pantry"
    assert rice_crackers and rice_crackers.slug == "crackers"
    assert risotto and risotto.slug == "ready-meals"
    assert risotto.category == "pantry"
    assert mac_cheese and mac_cheese.slug == "ready-meals"
    assert mac_cheese.category == "pantry"
    assert chicken_mac and chicken_mac.slug == "ready-meals"
    assert chicken_mac.category == "pantry"


def test_head_noun_guards_keep_bread_family_clean():
    bread = semantic_spec(
        name="Wholemeal Sliced Bread 650g",
        category_path="Bakery",
        pack_quantity=650,
        pack_unit="g",
    )
    sourdough = semantic_spec(
        name="Sourdough Loaf 800g",
        category_path="Bakery",
        pack_quantity=800,
        pack_unit="g",
    )
    banana_mix = semantic_spec(
        name="Banana Bread Mix 400g",
        category_path="Pantry > Baking",
        pack_quantity=400,
        pack_unit="g",
    )
    banana_slices = semantic_spec(
        name="Banana Bread Slices 200g",
        category_path="Bakery",
        pack_quantity=200,
        pack_unit="g",
    )
    banana_slices_breads = semantic_spec(
        name="Banana Bread Slices 200g",
        category_path="Bakery > Breads",
        pack_quantity=200,
        pack_unit="g",
    )
    buns = semantic_spec(
        name="Burger Buns 4 Pack 200g",
        category_path="Bakery",
        pack_quantity=200,
        pack_unit="g",
    )
    sliders = semantic_spec(
        name="Brioche Sliders 4 Pack 200g",
        category_path="Bakery",
        pack_quantity=200,
        pack_unit="g",
    )
    brownie = semantic_spec(
        name="Papa Joe's Bread Choc Brownie 180g",
        brand="Papa Joe's",
        category_path="Bakery",
        pack_quantity=180,
        pack_unit="g",
    )
    assert bread and bread.slug == "bread" and bread.category == "bakery"
    assert sourdough and sourdough.slug == "sourdough"
    assert banana_mix and banana_mix.slug == "baking-mix"
    assert banana_mix.category == "pantry"
    assert banana_slices is None
    assert banana_slices_breads is None
    assert buns and buns.slug == "bread-rolls"
    assert sliders and sliders.slug == "bread-rolls"
    assert brownie and brownie.slug == "brownies"
    assert brownie.category == "bakery"


def test_semantic_family_categories_override_source_path():
    ready = semantic_spec(
        name="Beef & Vegetable Stew 350g",
        category_path="Dairy, Eggs & Fridge > Ready Meals",
        pack_quantity=350,
        pack_unit="g",
    )
    baking = semantic_spec(
        name="Baking Powder 100g",
        category_path="Dairy, Eggs & Fridge > Baking",
        pack_quantity=100,
        pack_unit="g",
    )
    decorating = semantic_spec(
        name="Cake Decorating Sprinkles 100g",
        category_path="Other > Cake Decorating",
        pack_quantity=100,
        pack_unit="g",
    )
    cheesecakes = semantic_spec(
        name="Chocolate Cake 400g",
        category_path="Dairy, Eggs & Fridge > Cakes And Cheesecakes",
        pack_quantity=400,
        pack_unit="g",
    )
    protein_bars = semantic_spec(
        name="Protein Bars Chocolate 5 Pack 200g",
        category_path="Health & Beauty > Protein Bars",
        pack_quantity=200,
        pack_unit="g",
    )
    assert ready and ready.slug == "ready-meals" and ready.category == "pantry"
    assert ready.confidence >= Decimal("0.75")
    assert baking and baking.slug == "baking" and baking.category == "pantry"
    assert decorating and decorating.slug == "cake-decorating"
    assert decorating.category == "pantry"
    assert cheesecakes and cheesecakes.slug == "cakes-and-cheesecakes"
    assert cheesecakes.category == "bakery"
    assert protein_bars and protein_bars.slug == "protein-bars"
    assert protein_bars.category == "pantry"
    assert protein_bars.confidence >= Decimal("0.75")


def test_non_food_family_does_not_create_unit_suffix_variants(session):
    from sqlalchemy import select

    from cheapchop.models import ProductGroup

    add_offer(
        session,
        retailer_id="aldi",
        external_sku="af-each",
        name="Air Freshener Each",
        price_cents=300,
        pack_quantity=1,
        pack_unit="each",
        category_path="Household > Air Fresheners",
    )
    add_offer(
        session,
        retailer_id="aldi",
        external_sku="af-litre",
        name="Air Freshener Refill 1L",
        price_cents=500,
        pack_quantity=1,
        pack_unit="L",
        category_path="Household > Air Fresheners",
    )
    rebuild_groups(session)
    session.commit()
    groups = session.scalars(
        select(ProductGroup).where(
            ProductGroup.active.is_(True),
            ProductGroup.slug.like("air-freshener%"),
        )
    ).all()
    assert len(groups) == 1
    assert groups[0].slug == "air-freshener"
    assert groups[0].category == "other"
    products, total = list_products(session, q="Air Freshener")
    assert total == 2
    assert sum(1 for product in products if product.group_slug is None) == 1


def test_explicit_measure_canonicalises_each_packs_and_reverse():
    butter = semantic_spec(
        name="Mainland Butter 250g",
        category_path="Dairy, Eggs & Fridge > Butter",
        pack_quantity=1,
        pack_unit="each",
    )
    milk = semantic_spec(
        name="Devondale Full Cream Milk 1L",
        category_path="Dairy, Eggs & Fridge > Milk",
        pack_quantity=1,
        pack_unit="each",
    )
    combo = semantic_spec(
        name="Greek Yoghurt 4 x 125g",
        category_path="Dairy, Eggs & Fridge > Yogurt",
        pack_quantity=1,
        pack_unit="each",
    )
    avocado = semantic_spec(
        name="Avocado Each",
        category_path="Fruit & Vegetables > Avocados",
        pack_quantity=1,
        pack_unit="kg",
    )
    assert butter and butter.base_unit == "kg"
    assert butter.base_quantity == Decimal("0.2500")
    assert milk and milk.base_unit == "L"
    assert milk.base_quantity == Decimal("1.0000")
    assert combo and combo.base_unit == "kg"
    assert combo.base_quantity == Decimal("0.5000")
    assert avocado and avocado.base_unit == "each"
    assert avocado.base_quantity == Decimal("1")


def test_butter_each_pack_joins_base_butter_group(session):
    from sqlalchemy import select

    from cheapchop.models import ProductGroup

    add_offer(
        session,
        retailer_id="aldi",
        external_sku="butter-250",
        name="Mainland Butter 250g",
        price_cents=500,
        pack_quantity=1,
        pack_unit="each",
        category_path="Dairy, Eggs & Fridge > Butter",
    )
    add_offer(
        session,
        retailer_id="coles",
        external_sku="butter-500",
        name="Mainland Butter 500g",
        price_cents=900,
        pack_quantity=500,
        pack_unit="g",
        category_path="Dairy, Eggs & Fridge > Butter",
    )
    rebuild_groups(session)
    session.commit()
    groups = session.scalars(
        select(ProductGroup).where(
            ProductGroup.active.is_(True),
            ProductGroup.slug.like("butter%"),
        )
    ).all()
    assert [group.slug for group in groups] == ["butter"]
    result = get_group_prices(session, "butter")
    assert result is not None
    assert len(result.offers) == 2
    by_sku = {offer.public_id: offer for offer in result.offers}
    assert by_sku["aldi_butter-250"].unit_price_cents == 2000.0
    assert by_sku["coles_butter-500"].unit_price_cents == 1800.0


def test_expanded_families_cover_common_ungrouped_products():
    cases = [
        ("Milo Pouch 200g", None, "Grocery > Beverages > Lifestyle Beverages", 200, "g", "malted-drink", "pantry"),
        ("Milo Bars 4 Pack 160g", None, "Pantry > Snacks", 160, "g", "snack-bars", "pantry"),
        ("Wagyu Meatballs 400g", None, "Meat & Seafood", 400, "g", "meatballs", "protein"),
        ("McCain Pub Style Fries 750g", "McCain", "Frozen > Frozen Potato", 750, "g", "fries", "pantry"),
        ("Bundaberg Ginger Beer 375ml", "Bundaberg", "Drinks > Lifestyle Beverages", 375, "ml", "ginger-beer", "pantry"),
        ("Remedy Kombucha Ginger 330ml", "Remedy", "Drinks > Lifestyle Beverages", 330, "ml", "kombucha", "pantry"),
        ("Nong Shim Noodles 120g", "Nong Shim", "Pantry > International Foods > Asian and Thai", 120, "g", "noodles", "pantry"),
        ("S&B Golden Curry 92g", "S&B", "Pantry > International Foods > Asian and Thai", 92, "g", "curry", "pantry"),
        ("Fresh Lasagne Sheets 375g", None, "Dairy, Eggs & Fridge > Fresh Pasta", 375, "g", "pasta", "pantry"),
        ("Chocolate Mousse 250g", None, "Dairy, Eggs & Fridge > Desserts", 250, "g", "mousse", "dairy"),
        ("Chocolate Pudding 250g", None, "Dairy, Eggs & Fridge > Desserts", 250, "g", "pudding", "dairy"),
        ("White Asparagus 330g", None, "Pantry > Canned Food", 330, "g", "asparagus", "produce"),
        ("Fig & Date Relish 250g", None, "Pantry > Condiments", 250, "g", "relish", "pantry"),
        ("Teriyaki Noodle Bowl 400g", None, "Dairy, Eggs & Fridge > Ready Meals", 400, "g", "instant-noodles", "pantry"),
        ("French Shallots 500g", None, "Fruit & Vegetables > Fresh Vegetables", 500, "g", "shallots", "produce"),
        ("Basil Punnet 20g", None, "Fruit & Vegetables > Fresh Herbs", 20, "g", "basil", "produce"),
    ]
    for name, brand, category_path, qty, unit, expected_slug, expected_category in cases:
        spec = semantic_spec(
            name=name,
            brand=brand,
            category_path=category_path,
            pack_quantity=qty,
            pack_unit=unit,
        )
        assert spec is not None, name
        assert spec.slug == expected_slug, (name, spec.slug)
        assert spec.category == expected_category, (name, spec.category)
        assert spec.confidence >= Decimal("0.75"), (name, spec.confidence)


def test_pasta_noodle_and_fries_precedence_regressions():
    chicken_noodle_soup = semantic_spec(
        name="Chicken Noodle Soup 400g",
        category_path="Pantry > Soups Noodles",
        pack_quantity=400,
        pack_unit="g",
    )
    tomato_soup = semantic_spec(
        name="Tomato Soup With Pasta 420g",
        category_path="Pantry > Canned Soup",
        pack_quantity=420,
        pack_unit="g",
    )
    heinz_spaghetti = semantic_spec(
        name="Heinz Spaghetti 420g",
        brand="Heinz",
        category_path="Pantry > Canned Food",
        pack_quantity=420,
        pack_unit="g",
    )
    spaghetti_sauce = semantic_spec(
        name="Spaghetti In Tomato Sauce 420g",
        category_path="Pantry > Canned Food",
        pack_quantity=420,
        pack_unit="g",
    )
    stir_veg = semantic_spec(
        name="Stir Fry Vegetables 500g",
        category_path="Fruit & Vegetables > Fresh Vegetables",
        pack_quantity=500,
        pack_unit="g",
    )
    stir_mix = semantic_spec(
        name="Stir-Fry Mix 400g",
        category_path="Fruit & Vegetables > Fresh Vegetables",
        pack_quantity=400,
        pack_unit="g",
    )
    tortellini = semantic_spec(
        name="Cheese Tortellini 300g",
        category_path="Dairy, Eggs & Fridge > Fresh Pasta",
        pack_quantity=300,
        pack_unit="g",
    )
    ravioli = semantic_spec(
        name="Cheese Ravioli 300g",
        category_path="Dairy, Eggs & Fridge > Fresh Pasta",
        pack_quantity=300,
        pack_unit="g",
    )
    chicken_fries = semantic_spec(
        name="Chicken Fries 400g",
        category_path="Meat & Seafood > Chicken",
        pack_quantity=400,
        pack_unit="g",
    )
    prawn_fries = semantic_spec(
        name="Prawn Fries 300g",
        category_path="Meat & Seafood > Seafood",
        pack_quantity=300,
        pack_unit="g",
    )
    assert chicken_noodle_soup and chicken_noodle_soup.slug == "soup"
    assert chicken_noodle_soup.category == "pantry"
    assert tomato_soup and tomato_soup.slug == "soup"
    assert tomato_soup.category == "pantry"
    assert heinz_spaghetti is None
    assert spaghetti_sauce and spaghetti_sauce.slug == "tomato-sauce"
    assert spaghetti_sauce.slug != "pasta"
    assert stir_veg and stir_veg.slug == "stir-fry-vegetables"
    assert stir_veg.category == "produce"
    assert stir_mix and stir_mix.slug == "stir-fry-vegetables"
    assert stir_mix.category == "produce"
    assert tortellini and tortellini.slug == "pasta"
    assert tortellini.category == "pantry"
    assert ravioli and ravioli.slug == "pasta"
    assert ravioli.category == "pantry"
    assert chicken_fries and chicken_fries.slug != "fries"
    assert chicken_fries.category == "protein"
    assert prawn_fries and prawn_fries.slug != "fries"
    assert prawn_fries.category == "protein"


def test_cracker_leaf_fallback_and_corn_chips_are_narrowed():
    for name in (
        "Cruskits 125g",
        "Ryvita 200g",
        "Vita-Weat 250g",
        "Corn Thins 125g",
        "Waterthins 125g",
        "Le Snak 33g",
    ):
        spec = semantic_spec(
            name=name,
            category_path="Pantry > Crackers",
            pack_quantity=125,
            pack_unit="g",
        )
        assert spec is not None, name
        assert spec.slug == "cracker", (name, spec.slug)
        assert spec.category == "pantry"
    pringles = semantic_spec(
        name="Pringles Sour Cream & Onion 134g",
        brand="Pringles",
        category_path="Pantry > Chips, Crisps & Popcorn",
        pack_quantity=134,
        pack_unit="g",
    )
    assert pringles is None
    twisties = semantic_spec(
        name="Cheese Twisties 90g",
        category_path="Pantry > Snacks > Chips, Crisps & Popcorn",
        pack_quantity=90,
        pack_unit="g",
    )
    assert twisties and twisties.slug == "corn-chips"
    corn_chips = semantic_spec(
        name="CC's Corn Chips Original 200g",
        brand="CC's",
        category_path="Pantry > Snacks > Chips, Crisps & Popcorn",
        pack_quantity=200,
        pack_unit="g",
    )
    assert corn_chips and corn_chips.slug == "corn-chips"


def test_bakery_generic_leaf_fallback_breadcrumbs_and_fruit_bread():
    for name, brand in (
        ("Coles Bakery Baguette 300g", "Coles Bakery"),
        ("Focaccia 350g", None),
        ("Ciabatta 350g", None),
        ("Brioche 4 Pack 200g", None),
        ("Pain Au Chocolat 4 Pack 240g", None),
        ("Cinnamon Donuts 6 Pack 300g", None),
        ("Vanilla Slice 200g", None),
        ("Apple Pie 600g", None),
        ("Meat Pie 200g", None),
    ):
        spec = semantic_spec(
            name=name,
            brand=brand,
            category_path="Bakery",
            pack_quantity=100,
            pack_unit="g",
        )
        assert spec is not None, name
        assert spec.slug == "bakery", (name, spec.slug)
        assert spec.category == "bakery"
    breadcrumbs = semantic_spec(
        name="Bread Crumbs 500g",
        category_path="Pantry > Baking",
        pack_quantity=500,
        pack_unit="g",
    )
    assert breadcrumbs and breadcrumbs.slug == "breadcrumbs"
    assert breadcrumbs.category == "pantry"
    fruit_bread = semantic_spec(
        name="Fruit Bread 650g",
        category_path="Bakery",
        pack_quantity=650,
        pack_unit="g",
    )
    assert fruit_bread and fruit_bread.slug == "bread"
    assert fruit_bread.category == "bakery"
    banana_slices = semantic_spec(
        name="Banana Bread Slices 200g",
        category_path="Bakery",
        pack_quantity=200,
        pack_unit="g",
    )
    assert banana_slices is None


def test_token_overrides_use_head_type_and_leaf_context():
    pudding_rice = semantic_spec(
        name="Pudding Rice 500g",
        category_path="Pantry > Pasta & Rice",
        pack_quantity=500,
        pack_unit="g",
    )
    brownie_mix = semantic_spec(
        name="Chocolate Brownie Mix 400g",
        category_path="Pantry > Baking",
        pack_quantity=400,
        pack_unit="g",
    )
    pastry_flour = semantic_spec(
        name="Pastry Flour 1kg",
        category_path="Pantry > Flour",
        pack_quantity=1,
        pack_unit="kg",
    )
    frozen_bars = semantic_spec(
        name="Frozen Fruit Bars 4 Pack 400g",
        category_path="Frozen > Frozen Fruit",
        pack_quantity=400,
        pack_unit="g",
    )
    quiche = semantic_spec(
        name="Asparagus & Bacon Quiche 400g",
        category_path="Bakery > Savoury",
        pack_quantity=400,
        pack_unit="g",
    )
    crispy_shallots = semantic_spec(
        name="Crispy Shallots 100g",
        category_path="Pantry > Condiments",
        pack_quantity=100,
        pack_unit="g",
    )
    shallot_paste = semantic_spec(
        name="Shallot Paste 100g",
        category_path="Pantry > Asian",
        pack_quantity=100,
        pack_unit="g",
    )
    curry_leaves = semantic_spec(
        name="Curry Leaves 20g",
        category_path="Fruit & Vegetables > Fresh Herbs",
        pack_quantity=20,
        pack_unit="g",
    )
    ginger_cordial = semantic_spec(
        name="Ginger Beer Cordial 1L",
        category_path="Drinks > Cordials",
        pack_quantity=1,
        pack_unit="L",
    )
    assert pudding_rice and pudding_rice.slug == "rice"
    assert pudding_rice.category == "pantry"
    assert brownie_mix and brownie_mix.slug == "baking-mix"
    assert brownie_mix.category == "pantry"
    assert pastry_flour and pastry_flour.slug == "flour"
    assert pastry_flour.category == "pantry"
    assert frozen_bars is not None
    assert frozen_bars.slug != "snack-bars"
    assert frozen_bars.slug == "frozen-fruit"
    assert frozen_bars.category == "pantry"
    assert quiche and quiche.slug != "asparagus"
    assert quiche.category != "produce"
    assert quiche.slug == "savoury"
    assert quiche.category == "bakery"
    assert crispy_shallots and crispy_shallots.slug != "shallots"
    assert crispy_shallots.category != "produce"
    assert shallot_paste and shallot_paste.slug != "shallots"
    assert shallot_paste.category != "produce"
    assert curry_leaves and curry_leaves.slug != "curry"
    assert curry_leaves.slug == "fresh-herbs"
    assert curry_leaves.category == "produce"
    assert ginger_cordial and ginger_cordial.slug != "ginger-beer"
    assert ginger_cordial.slug == "cordial"
    assert ginger_cordial.category == "pantry"


def test_name_measure_canonicalisation_skips_household_paths():
    bottle = semantic_spec(
        name="Decor Bottle 1L",
        category_path="Grocery > Household > Storage",
        pack_quantity=1,
        pack_unit="each",
    )
    apples = semantic_spec(
        name="Royal Gala Apples Prepack 1kg",
        category_path="Fruit & Vegetables > Fresh Fruits",
        pack_quantity=1,
        pack_unit="each",
    )
    assert bottle is not None
    assert bottle.base_unit == "each"
    assert bottle.base_quantity == Decimal("1")
    assert bottle.default_unit == "each"
    assert apples is not None
    assert apples.base_unit == "kg"
    assert apples.base_quantity == Decimal("1.0000")
    assert apples.default_unit == "kg"


def test_compound_food_examples_route_to_sensible_families():
    def spec(name, path, qty=270, unit="g", brand=None):
        return semantic_spec(
            name=name,
            brand=brand,
            category_path=path,
            pack_quantity=qty,
            pack_unit=unit,
        )

    twisties = spec("Cheese Twisties 270g", "Pantry", brand="TWISTIES")
    butter_chicken = spec("Butter Chicken 350g", "Dairy Eggs Fridge")
    butter_beans = spec("Butter Beans 420g", "Pantry > Canned Food")
    pickles = spec("Bread & Butter Pickles 500g", "Pantry > Canned Food")
    leaf_mix = spec("Butter Leaf Mix 120g", "Fruits Vegetables")
    assert twisties and twisties.slug == "corn-chips"
    assert butter_chicken and butter_chicken.slug == "ready-meals"
    assert butter_chicken.category == "pantry"
    assert butter_beans and butter_beans.slug == "canned-beans"
    assert pickles and pickles.slug == "pickles"
    assert leaf_mix and leaf_mix.slug == "lettuce"


def test_stale_other_unit_group_does_not_block_comparable_rebuild(session):
    session.add(
        ProductGroup(
            slug="croissants",
            name="Croissants",
            category="other",
            default_unit="each",
            search_terms=[],
            attributes={},
            source="auto",
            active=True,
        )
    )
    session.flush()
    add_offer(
        session,
        retailer_id="aldi",
        external_sku="croissant-butter-189",
        name="All Butter Croissants 3 Pack 189g",
        price_cents=499,
        pack_quantity=189,
        pack_unit="g",
        category_path="Bakery",
    )
    add_offer(
        session,
        retailer_id="aldi",
        external_sku="almond-natural-750",
        name="Natural Almonds 750g",
        price_cents=1299,
        pack_quantity=750,
        pack_unit="g",
        category_path="Pantry",
    )
    rebuild_groups(session)
    session.commit()

    croissants = get_group_prices(session, "croissants-kg")
    assert croissants is not None
    assert croissants.group.comparable is True
    assert croissants.cheapest is not None
    almonds = get_group_prices(session, "almond")
    assert almonds is not None
    assert almonds.group.comparable is True
    assert almonds.cheapest is not None


def test_frozen_desserts_and_beverages_beat_bakery_and_bar_tokens():
    cases = [
        (
            "Ben & Jerry's Ice Cream Chocolate Fudge Brownie 458mL",
            "Frozen > Ice Cream & Frozen Desserts",
            458,
            "mL",
            "ice-cream",
            "dairy",
        ),
        (
            "Connoisseur Ice Cream Vanilla Caramel Brownie 1L",
            "Frozen > Ice Cream",
            1,
            "L",
            "ice-cream",
            "dairy",
        ),
        (
            "Bulla Murray St Ice Creamery Salted Caramel & Speculoos Biscuits 1L",
            "Frozen > Ice Cream",
            1,
            "L",
            "ice-cream",
            "dairy",
        ),
        (
            "Golden Gaytime Frozen Dessert Cinnabon 4 Pack 400mL",
            "Frozen > Ice Cream",
            400,
            "mL",
            "ice-cream",
            "dairy",
        ),
        (
            "Cornetto Frozen Dessert Classico 120mL",
            "Frozen > Frozen Desserts",
            120,
            "mL",
            "ice-cream",
            "dairy",
        ),
        (
            "Connoisseur Vanilla Ice Creams 4 Pack 400mL",
            "Frozen > Ice Cream",
            400,
            "mL",
            "ice-cream",
            "dairy",
        ),
        (
            "Peters Drumstick Boysenberry 4 Pack 500mL",
            "Frozen > Ice Cream",
            500,
            "mL",
            "ice-cream",
            "dairy",
        ),
        (
            "Mini Melts Slow Melts Cookies And Cream 100mL",
            "Frozen > Ice Cream",
            100,
            "mL",
            "ice-cream",
            "dairy",
        ),
        (
            "Musashi Protein Shake Chocolate 375mL",
            "Drinks > Lifestyle Beverages",
            375,
            "mL",
            "protein-shake",
            "pantry",
        ),
        (
            "Rokeby Protein Smoothie Banana 500mL",
            "Drinks > Lifestyle Beverages",
            500,
            "mL",
            "protein-shake",
            "pantry",
        ),
        (
            "Tonik Protein Shake Vanilla 450mL",
            "Drinks > Lifestyle Beverages",
            450,
            "mL",
            "protein-shake",
            "pantry",
        ),
        (
            "Up & Go Liquid Breakfast Vanilla 500mL",
            "Drinks > Lifestyle Beverages",
            500,
            "mL",
            "liquid-breakfast",
            "pantry",
        ),
    ]
    for name, path, qty, unit, expected_slug, expected_category in cases:
        spec = semantic_spec(
            name=name,
            brand="Up & Go" if name.startswith("Up & Go") else None,
            category_path=path,
            pack_quantity=qty,
            pack_unit=unit,
        )
        assert spec is not None, name
        assert spec.slug == expected_slug, (name, spec.slug)
        assert spec.category == expected_category, (name, spec.category)
        assert spec.slug not in {"brownies", "biscuits", "snack-bars", "protein-bars"}
        assert spec.confidence >= Decimal("0.75")

    # Vitasoy's "Chocolate Brownie" product is an oat milk, not a brownie.
    for path in (
        "Dairy, Eggs & Fridge > Flavoured Milk",
        "Drinks > Lifestyle Beverages",
        "Frozen > Ice Cream",
    ):
        vitasoy = semantic_spec(
            name="Vitasoy Oat Chocolate Brownie",
            brand="Vitasoy",
            category_path=path,
            pack_quantity=1,
            pack_unit="L",
        )
        assert vitasoy is not None
        assert vitasoy.slug in {"oat-milk", "ice-cream"}, (path, vitasoy.slug)
        assert vitasoy.slug != "brownies"


def test_expanded_food_families_cover_live_ungrouped_examples():
    cases = [
        ("Natural Walnuts 200g", "Pantry", 200, "g", "walnut", "pantry"),
        ("Roasted & Salted Cashews 750g", "Pantry", 750, "g", "cashew", "pantry"),
        ("Pecans 400g", "Pantry", 400, "g", "pecan", "pantry"),
        ("Dried Cranberries 170g", "Pantry", 170, "g", "dried-fruit", "pantry"),
        ("Manuka Honey MGO 100+ 250g", "Pantry > Health Foods", 250, "g", "honey", "pantry"),
        ("100% Australian Honey Twist & Squeeze 375g", "Pantry", 375, "g", "honey", "pantry"),
        ("Pineapple Slices 432g", "Pantry > Canned Food", 432, "g", "canned-fruit", "pantry"),
        ("Sliced Beetroot 425g", "Pantry > Canned Food", 425, "g", "canned-vegetables", "pantry"),
        ("Refried Beans Traditional 454g", "Pantry > Canned Food", 454, "g", "refried-beans", "pantry"),
        ("Sandwich Stackers 500g", "Pantry > Canned Food", 500, "g", "canned-meat", "pantry"),
        ("Pitted Black Cherries in Syrup 425g", "Pantry > Canned Food", 425, "g", "canned-fruit", "pantry"),
        ("Jarritos Mexican Cola 370ml", "Drinks > Lifestyle Beverages", 370, "ml", "soft-drink", "pantry"),
        ("Fever-Tree Sicilian Lemon Soda 200ml", "Drinks > Lifestyle Beverages", 200, "ml", "soft-drink", "pantry"),
        ("Schweppes Dry Ginger Ale Zero Sugar 375ml", "Drinks > Lifestyle Beverages", 375, "ml", "soft-drink", "pantry"),
        ("Perkii Probiotic Strawberry Watermelon 330ml", "Drinks > Lifestyle Beverages", 330, "ml", "probiotic-drink", "pantry"),
        ("Famous House Banana Milk 300ml", "Drinks > Lifestyle Beverages", 300, "ml", "flavoured-milk", "dairy"),
        ("Famous House Papaya Milk 300ml", "Drinks > Lifestyle Beverages", 300, "ml", "flavoured-milk", "dairy"),
        ("Chocolate Flavoured Milk 2L", "Dairy, Eggs & Fridge > Flavoured Milk", 2, "L", "flavoured-milk", "dairy"),
        ("Spreadable Dairy Blend 500g", "Dairy, Eggs & Fridge > Butter & Margarine", 500, "g", "dairy-blend", "dairy"),
        ("Light/Thickened Cream 300ml", "Dairy, Eggs & Fridge > Creams & Custards", 300, "ml", "cream", "dairy"),
        ("Jumbo Raw Prawn Cutlets 240g", "Frozen > Seafood", 240, "g", "prawns", "protein"),
        ("Garlic Prawns 280g", "Meat & Seafood > Seafood", 280, "g", "prawns", "protein"),
        ("Peeled Prawn Platter 800g", "Deli > Seafood", 800, "g", "prawns", "protein"),
        ("Rockmelon Each", "Fruits Vegetables > Fresh Fruits", 1, "each", "melon", "produce"),
        ("Cut Butternut Pumpkins per kg", "Fruits Vegetables > Fresh Vegetables", 1, "kg", "pumpkin", "produce"),
        ("Organic White Quinoa 500g", "Pantry > Health Foods", 500, "g", "quinoa", "pantry"),
        ("Basil Pesto 190g", "Pantry > Condiments", 190, "g", "pesto", "pantry"),
        ("Caramel Latte Sachets 30 Pack 510g", "Drinks > Lifestyle Beverages", 510, "g", "coffee-mix", "pantry"),
        ("Lemongrass and Ginger Herbal Infusions 40 Pack 60g", "Drinks > Lifestyle Beverages", 60, "g", "herbal-tea", "pantry"),
        ("Trident Coconut Cream 400ml", "Pantry > Asian and Thai", 400, "ml", "coconut-cream", "pantry"),
        ("Royal Family Japanese Taro Mochi 210g", "Pantry > Asian and Thai", 210, "g", "mochi", "pantry"),
        ("Gaga's Raw Vegan Kimchi 500g", "Refrigerated > Fermented Veg", 500, "g", "kimchi", "pantry"),
        ("Cowboy Mix 500g", "Pantry", 500, "g", "snack-mix", "pantry"),
        ("Coconut Oil 500ml", "Pantry > Oils & Vinegars", 500, "ml", "cooking-oil", "pantry"),
        ("Rice Bran Oil 1L", "Pantry > Oils & Vinegars", 1, "L", "cooking-oil", "pantry"),
        ("Rice Vinegar 500ml", "Pantry > Oils & Vinegars", 500, "ml", "vinegar", "pantry"),
        ("Sour Cream 300ml", "Dairy, Eggs & Fridge > Creams & Custards", 300, "ml", "sour-cream", "dairy"),
    ]
    for name, path, qty, unit, expected_slug, expected_category in cases:
        spec = semantic_spec(
            name=name,
            category_path=path,
            pack_quantity=qty,
            pack_unit=unit,
        )
        assert spec is not None, name
        assert spec.slug == expected_slug, (name, spec.slug)
        assert spec.category == expected_category, (name, spec.category)
        assert spec.confidence >= Decimal("0.75"), (name, spec.confidence)


def test_explicit_measures_canonicalise_generic_each_and_unit_hints():
    latte_30 = semantic_spec(
        name="Caramel Latte Sachets 30 Pack 510g",
        category_path="Drinks > Lifestyle Beverages",
        pack_quantity=30,
        pack_unit="each",
    )
    yoghurt_4 = semantic_spec(
        name="Greek Yoghurt 4 x 125g",
        category_path="Dairy, Eggs & Fridge > Yogurt",
        pack_quantity=4,
        pack_unit="each",
    )
    almond_milk_kg_hint = semantic_spec(
        name="Almond Milk 1L",
        category_path="Dairy, Eggs & Fridge > Milk",
        pack_quantity=1,
        pack_unit="kg",
    )
    rice_litre_hint = semantic_spec(
        name="Rice 1kg",
        category_path="Pantry",
        pack_quantity=1,
        pack_unit="L",
    )
    assert latte_30 and latte_30.base_unit == "kg"
    assert latte_30.base_quantity == Decimal("0.5100")
    assert yoghurt_4 and yoghurt_4.base_unit == "kg"
    assert yoghurt_4.base_quantity == Decimal("0.5000")
    assert almond_milk_kg_hint and almond_milk_kg_hint.base_unit == "L"
    assert almond_milk_kg_hint.base_quantity == Decimal("1.0000")
    assert rice_litre_hint and rice_litre_hint.base_unit == "kg"
    assert rice_litre_hint.base_quantity == Decimal("1.0000")


def test_misparsed_each_packs_do_not_create_unit_suffix_groups(session):
    for retailer, sku, name, qty, unit in [
        ("coles", "choc-milk-2l", "Chocolate Flavoured Milk 2L", 2, "each"),
        ("aldi", "choc-milk-1l", "Chocolate Flavoured Milk 1L", 1000, "mL"),
        ("iga", "choc-milk-500", "Chocolate Flavoured Milk 500mL", 500, "mL"),
    ]:
        add_offer(
            session,
            retailer_id=retailer,
            external_sku=sku,
            name=name,
            price_cents=350,
            pack_quantity=qty,
            pack_unit=unit,
            category_path="Dairy, Eggs & Fridge > Flavoured Milk",
        )
    rebuild_groups(session)
    session.commit()
    from sqlalchemy import select

    groups = session.scalars(
        select(ProductGroup).where(
            ProductGroup.active.is_(True),
            ProductGroup.slug.like("flavoured-milk%"),
        )
    ).all()
    assert [group.slug for group in groups] == ["flavoured-milk"]
    assert groups[0].default_unit == "L"
    result = get_group_prices(session, "flavoured-milk")
    assert result is not None
    assert len(result.offers) == 3
    assert result.group.comparable is True


def test_audit_groups_matches_default_listing_visibility(session):
    from sqlalchemy import select

    from cheapchop.catalogue.grouping import audit_groups
    from cheapchop.catalogue.queries import catalogue_summary
    from cheapchop.models import RetailerSku

    for retailer, sku, price in [
        ("aldi", "yog-1", 500),
        ("coles", "yog-2", 600),
    ]:
        add_offer(
            session,
            retailer_id=retailer,
            external_sku=sku,
            name="Greek Style Natural Yogurt 500g",
            price_cents=price,
            pack_quantity=500,
            pack_unit="g",
            category_path="Dairy, Eggs & Fridge > Yogurt",
        )
    for retailer, sku, price in [
        ("aldi", "mochi-1", 400),
        ("coles", "mochi-2", 450),
    ]:
        add_offer(
            session,
            retailer_id=retailer,
            external_sku=sku,
            name="Japanese Taro Mochi 210g",
            price_cents=price,
            pack_quantity=210,
            pack_unit="g",
            category_path="Pantry > Asian and Thai",
        )
    add_offer(
        session,
        retailer_id="aldi",
        external_sku="mystery-toothpaste",
        name="Mystery Toothpaste 200g",
        price_cents=250,
        pack_quantity=200,
        pack_unit="g",
        category_path="Miscellaneous",
    )
    rebuild_groups(session)
    session.commit()

    # Hide the mochi offers from comparable current-offer visibility while
    # keeping both measured memberships active.
    mochi_skus = session.scalars(
        select(RetailerSku).where(
            RetailerSku.external_sku.in_(["mochi-1", "mochi-2"])
        )
    ).all()
    for sku in mochi_skus:
        sku.active = False
    session.flush()

    report = audit_groups(session)
    summary = catalogue_summary(session)
    assert report["listed_groups"] == summary["listed_groups"] == 1
    assert report["comparable_groups"] == summary["comparable_groups"] == 1
    assert report["similar_only_groups"] == 2
    assert report["singleton_auto_groups"] == 1


def test_name_and_size_text_fallback_canonicalise_missing_or_generic_packs():
    missing_pack = semantic_spec(
        name="Natural Walnuts 200g",
        category_path="Pantry",
        pack_quantity=None,
        pack_unit=None,
    )
    size_hint = semantic_spec(
        name="Natural Walnuts",
        category_path="Pantry",
        pack_quantity=1,
        pack_unit="each",
        size_text="200g",
    )
    household = semantic_spec(
        name="Decor Bottle 1L",
        category_path="Grocery > Household > Storage",
        pack_quantity=1,
        pack_unit="each",
    )
    assert missing_pack and missing_pack.slug == "walnut"
    assert missing_pack.base_unit == "kg"
    assert missing_pack.base_quantity == Decimal("0.2000")
    assert size_hint and size_hint.slug == "walnut"
    assert size_hint.base_unit == "kg"
    assert size_hint.base_quantity == Decimal("0.2000")
    assert household and household.base_unit == "each"
    assert household.base_quantity == Decimal("1")


def test_malted_drink_yields_to_chocolate_bars_cereal_and_remains_for_powders():
    cases = [
        (
            "Nestlé KitKat Packed With Milo Block 160g",
            "Pantry > Chocolate Bars",
            160,
            "g",
            "chocolate",
            "pantry",
        ),
        (
            "KitKat Chunky Packed With Milo 40g",
            "Pantry > Chocolate Bars",
            40,
            "g",
            "chocolate",
            "pantry",
        ),
        (
            "Milo Bars 4 Pack 160g",
            "Pantry > Snacks",
            160,
            "g",
            "snack-bars",
            "pantry",
        ),
        (
            "Milo Chocolate Bars 4 Pack 160g",
            "Pantry > Snacks",
            160,
            "g",
            "snack-bars",
            "pantry",
        ),
        (
            "Milo Cereal 400g",
            "Pantry > Breakfast Foods > Cereals Muesli",
            400,
            "g",
            "cereal",
            "pantry",
        ),
        (
            "Milo Pouch 200g",
            "Grocery > Beverages > Lifestyle Beverages",
            200,
            "g",
            "malted-drink",
            "pantry",
        ),
        (
            "Milo Canister 400g",
            "Grocery > Beverages > Lifestyle Beverages",
            400,
            "g",
            "malted-drink",
            "pantry",
        ),
        (
            "Milo Tin 500g",
            "Grocery > Beverages > Lifestyle Beverages",
            500,
            "g",
            "malted-drink",
            "pantry",
        ),
        (
            "Ovaltine Malted Drink Powder 400g",
            "Grocery > Beverages > Lifestyle Beverages",
            400,
            "g",
            "malted-drink",
            "pantry",
        ),
    ]
    for name, path, qty, unit, expected_slug, expected_category in cases:
        spec = semantic_spec(
            name=name,
            category_path=path,
            pack_quantity=qty,
            pack_unit=unit,
        )
        assert spec is not None, name
        if expected_slug == "cereal":
            assert spec.slug in {"cereal", "breakfast-cereal"}, (name, spec.slug)
        else:
            assert spec.slug == expected_slug, (name, spec.slug)
        assert spec.category == expected_category, (name, spec.category)


def test_semantic_family_categories_stay_consistent_for_anomalous_variants():
    cases = [
        ("Cookie 200g", "Dairy, Eggs & Fridge > Desserts > Cookies", 200, "g", "biscuits", "pantry"),
        ("Choc Chip Cookies 200g", "Bakery", 200, "g", "biscuits", "pantry"),
        ("Choc Chip Cookie 200g", "Pantry > Biscuits & Cookies", 200, "g", "biscuits", "pantry"),
        ("Tea 100g", "Bakery", 100, "g", "tea", "pantry"),
        ("Black Tea 100g", "Drinks", 100, "g", "tea", "pantry"),
        ("Coffee 1kg", "Dairy, Eggs & Fridge > Milk", 1, "kg", "coffee", "pantry"),
        ("Ground Coffee 500g", "Drinks > Coffee", 500, "g", "coffee", "pantry"),
        ("Energy Drink 1L", "Drinks > Lifestyle Beverages", 1, "L", "energy-drink", "pantry"),
        ("Energy Drink 1kg", "Other", 1, "kg", "energy-drink", "pantry"),
    ]
    for name, path, qty, unit, expected_slug, expected_category in cases:
        spec = semantic_spec(
            name=name,
            category_path=path,
            pack_quantity=qty,
            pack_unit=unit,
        )
        assert spec is not None, name
        assert spec.slug == expected_slug, (name, spec.slug)
        assert spec.category == expected_category, (name, spec.category)


def test_round3_expanded_families_cover_remaining_food_gaps():
    cases = [
        ("Salt Reduced Chicken Flavour Liquid Stock 1L", "Pantry", 1, "L", "stock", "pantry"),
        ("Caterers Buttery Spread 1kg", "Other", 1, "kg", "margarine", "dairy"),
        ("Original Spread 500g", "Other", 500, "g", "margarine", "dairy"),
        ("Persian Fetta 180g", "Dairy, Eggs & Fridge > Cheese", 180, "g", "feta-cheese", "dairy"),
        ("Vanilla Custard Pouch 70g", "Dairy, Eggs & Fridge > Desserts", 70, "g", "custard", "dairy"),
        ("Shortbread Fingers 200g", "Bakery", 200, "g", "shortbread", "pantry"),
        ("Crispetts Crispbread 125g", "Bakery", 125, "g", "crackers", "pantry"),
        ("Pretzel Twists 200g", "Pantry > Snacks", 200, "g", "pretzels", "pantry"),
        (
            "Pretzels Kids' Lunchbox Snacks Multipack Salted 8 Pack",
            "Pantry > Snacks",
            152,
            "g",
            "pretzels",
            "pantry",
        ),
        ("Cous Cous 500g", "Pantry", 500, "g", "couscous", "pantry"),
        ("Roasted Vegetable Flavoured Cous Cous 100g", "Pantry", 100, "g", "couscous", "pantry"),
        ("Quinoa/Cous Cous 250g", "Pantry", 250, "g", "couscous", "pantry"),
        ("Tomato Paste 500g", "Pantry", 500, "g", "tomato-paste", "pantry"),
        ("Tomato Paste 2 Pack 140g", "Pantry", 140, "g", "tomato-paste", "pantry"),
        ("Baby Capers 110g", "Pantry", 110, "g", "capers", "pantry"),
        ("Double Phoenix Lychees", "Pantry", 425, "g", "canned-fruit", "pantry"),
        ("4 Bean Mix 420g", "Pantry", 420, "g", "canned-beans", "pantry"),
        ("Baked Beans In Tomato Sauce 420g", "Pantry", 420, "g", "baked-beans", "pantry"),
        ("Sesame Snaps 3 Pack 120g", "Pantry > Snacks", 120, "g", "sesame-snaps", "pantry"),
        ("Obap Seaweed Roasted 5g", "Pantry", 5, "g", "seaweed", "pantry"),
        ("Apricots 500g", "Other", 500, "g", "apricots", "produce"),
        ("Red Papaya Each", "Other", 1, "each", "papaya", "produce"),
        ("Baby Broccoli", "Other", 250, "g", "broccolini", "produce"),
        ("Baby Leaf Blend 300g", "Other", 300, "g", "lettuce", "produce"),
        ("Baby Octopus 280g", "Other", 280, "g", "seafood", "protein"),
        ("Creamy Garlic Mini Kyivs 400g", "Other", 400, "g", "chicken-kyivs", "protein"),
        ("Chicken and Bacon Carbonara 350g", "Other", 350, "g", "ready-meals", "pantry"),
        (
            "Samyang Buldak Carbonara Spicy Tteokbokki 145g",
            "Pantry",
            145,
            "g",
            "tteokbokki",
            "pantry",
        ),
        (
            "Perform Mixed Berry 175g",
            "Health & Beauty > Sports Nutrition",
            175,
            "g",
            "sports-nutrition",
            "pantry",
        ),
        (
            "Elite Protein Roasted Banana 175g",
            "Health & Beauty > Sports Nutrition",
            175,
            "g",
            "protein-powder",
            "pantry",
        ),
        (
            "Perkii Priobiotic Strawberry And Watermelon 330ml",
            "Drinks > Lifestyle Beverages",
            330,
            "ml",
            "probiotic-drink",
            "pantry",
        ),
        (
            "Remedy Shots Immune+ 60ml",
            "Drinks > Lifestyle Beverages",
            60,
            "ml",
            "health-shot",
            "pantry",
        ),
        (
            "Heineken 0.0% Alcohol-Free Lager Bottle 330ml",
            "Drinks > Lifestyle Beverages",
            330,
            "ml",
            "alcohol-free-beer",
            "pantry",
        ),
        ("Ginger Cold Blended Paste 200g", "Pantry", 200, "g", "paste", "pantry"),
        ("Sundried Tomato Halves 280g", "Pantry", 280, "g", "sundried-tomatoes", "pantry"),
        ("Original Sandwich Slices 432g", "Pantry", 432, "g", "pickles", "pantry"),
        ("Crinkle Cut Multipack 20 Pack 380g", "Pantry > Snacks", 380, "g", "potato-chips", "pantry"),
        ("Snack Faves 20 Pack", "Pantry > Snacks", 400, "g", "snack-multipack", "pantry"),
        ("Sour Cream & Chives Dip 200g", "Pantry > Snacks", 200, "g", "dip", "pantry"),
    ]
    for name, path, qty, unit, expected_slug, expected_category in cases:
        spec = semantic_spec(
            name=name,
            category_path=path,
            pack_quantity=qty,
            pack_unit=unit,
        )
        assert spec is not None, name
        assert spec.slug == expected_slug, (name, spec.slug)
        assert spec.category == expected_category, (name, spec.category)
        assert spec.confidence >= Decimal("0.75"), (name, spec.confidence)


def test_round3_canonicalises_explicit_measures_for_blocked_paths_and_units():
    protein_each = semantic_spec(
        name="Protein Bars Chocolate 5 Pack",
        category_path="Health & Beauty > Protein Bars",
        pack_quantity=5,
        pack_unit="each",
        size_text="5 Pack 200g",
    )
    protein_litre = semantic_spec(
        name="Protein Bars Chocolate 5 Pack 200g",
        category_path="Health & Beauty > Protein Bars",
        pack_quantity=1,
        pack_unit="L",
    )
    snack_bars = semantic_spec(
        name="Snack Bars 6 Pack",
        category_path="Health & Beauty > Snack Bars",
        pack_quantity=6,
        pack_unit="each",
        size_text="6 Pack 180g",
    )
    cookie_other = semantic_spec(
        name="Cookie 12 Pack",
        category_path="Other",
        pack_quantity=12,
        pack_unit="each",
        size_text="12 Pack 300g",
    )
    tea_other = semantic_spec(
        name="Tea Bags 50 Pack",
        category_path="Health & Beauty > Tea",
        pack_quantity=1,
        pack_unit="each",
        size_text="50 Bags 100g",
    )
    coffee_litre = semantic_spec(
        name="Coffee 500g",
        category_path="Dairy, Eggs & Fridge > Milk",
        pack_quantity=2,
        pack_unit="L",
    )
    for spec, unit, qty in (
        (protein_each, "kg", Decimal("0.2000")),
        (protein_litre, "kg", Decimal("0.2000")),
        (snack_bars, "kg", Decimal("0.1800")),
        (cookie_other, "kg", Decimal("0.3000")),
        (tea_other, "kg", Decimal("0.1000")),
        (coffee_litre, "kg", Decimal("0.5000")),
    ):
        assert spec is not None, (unit, qty)
        assert spec.default_unit == unit, (spec.slug, spec.default_unit)
        assert spec.base_unit == unit
        assert spec.base_quantity == qty, (spec.slug, spec.base_quantity)
    assert protein_each.slug == protein_litre.slug == "protein-bars"
    assert protein_litre.category == "pantry"
    assert snack_bars.category == "pantry"
    assert cookie_other.category == "pantry"
    assert tea_other.category == "pantry"
    assert coffee_litre.category == "pantry"


def test_round3_unit_variants_collapse_and_audit_stays_aligned(session):
    from sqlalchemy import select

    from cheapchop.catalogue.grouping import audit_groups
    from cheapchop.catalogue.queries import (
        catalogue_summary,
        get_group_prices,
        list_groups_page,
    )
    from cheapchop.models import ProductGroup

    offers = [
        (
            "aldi",
            "cookie-pack",
            "Cookie 12 Pack",
            399,
            12,
            "each",
            "12 Pack 300g",
            "Other",
        ),
        (
            "coles",
            "cookie-g",
            "Choc Chip Cookies 200g",
            350,
            200,
            "g",
            "200g",
            "Pantry > Biscuits & Cookies",
        ),
        (
            "aldi",
            "protein-each",
            "Protein Bars Chocolate 5 Pack",
            799,
            5,
            "each",
            "5 Pack 200g",
            "Health & Beauty > Protein Bars",
        ),
        (
            "coles",
            "protein-g",
            "Protein Bars Chocolate 200g",
            800,
            200,
            "g",
            "200g",
            "Health & Beauty > Protein Bars",
        ),
        (
            "aldi",
            "tea-each",
            "Tea Bags 50 Pack",
            450,
            1,
            "each",
            "50 Bags 100g",
            "Bakery",
        ),
        (
            "coles",
            "tea-g",
            "Tea Bags 100g",
            460,
            100,
            "g",
            "100g",
            "Bakery",
        ),
        (
            "aldi",
            "coffee-each",
            "Coffee 250g",
            650,
            1,
            "each",
            "250g",
            "Other",
        ),
        (
            "coles",
            "coffee-g",
            "Coffee 500g",
            1200,
            2,
            "L",
            "500g",
            "Dairy, Eggs & Fridge > Milk",
        ),
    ]
    for retailer, sku, name, price, qty, unit, size_text, path in offers:
        add_offer(
            session,
            retailer_id=retailer,
            external_sku=sku,
            name=name,
            price_cents=price,
            pack_quantity=qty,
            pack_unit=unit,
            size_text=size_text,
            category_path=path,
        )
    rebuild_groups(session)
    session.commit()

    groups = session.scalars(
        select(ProductGroup)
        .where(ProductGroup.active.is_(True))
        .order_by(ProductGroup.slug)
    ).all()
    slugs = [group.slug for group in groups]
    assert "biscuits" in slugs and "biscuits-each" not in slugs
    assert "protein-bars" in slugs and not any(slug.startswith("protein-bars-") for slug in slugs)
    assert "tea-bags" in slugs and not any(slug.startswith("tea-bags-") for slug in slugs)
    assert "coffee" in slugs and "coffee-l" not in slugs and "coffee-each" not in slugs
    by_slug = {group.slug: group for group in groups}
    assert by_slug["biscuits"].category == "pantry"
    assert by_slug["protein-bars"].category == "pantry"
    assert by_slug["tea-bags"].category == "pantry"
    assert by_slug["coffee"].category == "pantry"
    assert by_slug["coffee"].default_unit == "kg"
    biscuits = get_group_prices(session, "biscuits")
    assert biscuits is not None and len(biscuits.offers) == 2

    report = audit_groups(session)
    summary = catalogue_summary(session)
    listed, total = list_groups_page(session)
    assert report["listed_groups"] == summary["listed_groups"] == total == len(groups)
    assert len(listed) == len(groups)
    assert report["comparable_groups"] == summary["comparable_groups"]
    assert report["comparable_groups"] == len(groups)


def test_round3_genuine_produce_unit_splits_and_recipe_slugs_are_preserved(session):
    from sqlalchemy import select

    from cheapchop.catalogue.queries import get_group_prices
    from cheapchop.models import ProductGroup

    add_offer(
        session,
        retailer_id="coles",
        external_sku="avocado-each",
        name="Hass Avocado Each",
        price_cents=249,
        pack_quantity=1,
        pack_unit="each",
        category_path="Fruit & Vegetables > Avocados",
    )
    add_offer(
        session,
        retailer_id="aldi",
        external_sku="avocado-kg",
        name="Hass Avocados Prepacked 1kg",
        price_cents=899,
        pack_quantity=1,
        pack_unit="kg",
        category_path="Fruit & Vegetables > Avocados",
    )
    add_offer(
        session,
        retailer_id="coles",
        external_sku="cucumber-kg",
        name="Lebanese Cucumbers 1kg",
        price_cents=499,
        pack_quantity=1,
        pack_unit="kg",
        category_path="Fruit & Vegetables > Cucumbers",
    )
    add_offer(
        session,
        retailer_id="aldi",
        external_sku="cucumber-each",
        name="Lebanese Cucumber Each",
        price_cents=179,
        pack_quantity=1,
        pack_unit="each",
        category_path="Fruit & Vegetables > Cucumbers",
    )
    rebuild_groups(session)
    session.commit()
    slugs = {
        group.slug
        for group in session.scalars(
            select(ProductGroup).where(ProductGroup.active.is_(True))
        ).all()
    }
    assert "avocados" in slugs
    assert "avocados-kg" in slugs or "avocados-each" in slugs
    assert "cucumbers" in slugs
    assert "cucumbers-kg" in slugs or "cucumbers-each" in slugs
    avocados = get_group_prices(session, "avocados")
    cucumbers = get_group_prices(session, "cucumbers")
    assert avocados is not None and cucumbers is not None


def test_round3_token_anywhere_words_do_not_override_head_type():
    cases = [
        ("Coffee Cake 400g", "Bakery", 400, "g", "cake", "bakery"),
        ("Tea Cake 400g", "Bakery", 400, "g", "cake", "bakery"),
        ("Cookie Mix 400g", "Pantry > Baking", 400, "g", "baking-mix", "pantry"),
        ("Pretzel Buns 4 Pack 300g", "Bakery", 300, "g", "bread-rolls", "bakery"),
    ]
    for name, path, qty, unit, expected_slug, expected_category in cases:
        spec = semantic_spec(
            name=name,
            category_path=path,
            pack_quantity=qty,
            pack_unit=unit,
        )
        assert spec is not None, name
        assert spec.slug == expected_slug, (name, spec.slug)
        assert spec.category == expected_category, (name, spec.category)
    sesame_peas = semantic_spec(
        name="Sesame Snap Peas 200g",
        category_path="Other",
        pack_quantity=200,
        pack_unit="g",
    )
    assert sesame_peas is None or sesame_peas.slug != "sesame-snaps"


def test_round4_expanded_families_cover_remaining_food_gaps():
    cases = [
        ("Eschallot Bunch", "Fruits Vegetables > Fresh Vegetables", 1, "each", "shallots", "produce"),
        ("Spring Onions", "Fruit & Vegetables > Vegetables > Onion & Leeks", 1, "each", "spring-onions", "produce"),
        ("Baby Broccoli", "Fruit & Vegetables > Vegetables > Broccoli & Cauliflower", 1, "each", "broccolini", "produce"),
        ("Snacking Radish", "Fruits Vegetables > Fresh Vegetables", 1, "each", "radishes", "produce"),
        ("Pak Choy Each", "Fruits Vegetables > Fresh Vegetables", 1, "each", "pak-choy", "produce"),
        ("Dragon Fruit Each", "Fruits Vegetables > Fresh Fruits", 1, "each", "dragon-fruit", "produce"),
        ("Broccolini Bunch", "Fruits Vegetables > Fresh Vegetables", 1, "each", "broccolini", "produce"),
        ("Snow Peas 200g", "Fruits Vegetables > Fresh Vegetables", 200, "g", "snow-peas", "produce"),
        ("Sugar Snap Peas 200g", "Other", 200, "g", "sugar-snap-peas", "produce"),
        ("Turkey Mince 500g", "Meat Seafood", 500, "g", "mince", "protein"),
        ("Cocktail Frankfurts 400g", "Meat Seafood", 400, "g", "frankfurts", "protein"),
        ("Sardines in Springwater 125g", "Pantry > Canned Food", 125, "g", "canned-seafood", "pantry"),
        ("Sardines in Springwater 125g", "Other", 125, "g", "canned-seafood", "pantry"),
        ("Canned Tuna 425g", "Pantry > Canned Food > Canned Tuna", 425, "g", "canned-seafood", "pantry"),
        ("Shredded Chicken Breast Smoke Flavoured 85g", "Pantry > Canned Food", 85, "g", "canned-meat", "pantry"),
        ("Obento Mirin Seasoning", "Pantry > Asian and Thai", 1, "each", "mirin", "pantry"),
        ("Dragon & Phoenix Fried Shallots", "Pantry > Asian and Thai", 100, "g", "fried-shallots", "pantry"),
        ("Pandaroo Palm Sugar", "Pantry > Asian and Thai", 500, "g", "sugar", "pantry"),
        ("Jarritos Lime", "Drinks > Lifestyle Beverages", 370, "ml", "soft-drink", "pantry"),
        ("Spiral Foods White Instant Miso", "Pantry > Asian and Thai", 250, "g", "miso", "pantry"),
        ("Pandaroo Yaki Nori for Sushi", "Pantry > Asian and Thai", 28, "g", "seaweed", "pantry"),
        ("Samyang Buldak Original Spicy Ramen", "Pantry > Asian and Thai", 140, "g", "instant-noodles", "pantry"),
        ("Glico Pocky Strawberry Value Pack", "Pantry > Asian and Thai", 1, "each", "biscuit-sticks", "pantry"),
        ("Knorr Chicken Powder", "Pantry > Asian and Thai", 100, "g", "seasoning-powder", "pantry"),
        ("Shredded Coconut 375g", "Pantry", 375, "g", "desiccated-coconut", "pantry"),
        ("Waffle Cones 12 Pack 170g", "Pantry", 170, "g", "waffle-cones", "pantry"),
        ("Tomato Herb Risotto 170g", "Pantry", 170, "g", "ready-meals", "pantry"),
        ("Vegemite 370g", "Pantry", 370, "g", "yeast-spread", "pantry"),
        ("Power Grain 560g", "Pantry", 560, "g", "breakfast-cereal", "pantry"),
        ("Luxe Reserve Guatemala 500g", "Pantry", 500, "g", "coffee", "pantry"),
        ("Sweet Crepes 8 Pack 480g", "Pantry", 480, "g", "crepes", "bakery"),
        ("Birds Eye Golden Crunch Lattice 750g", "Frozen > Frozen Potato", 750, "g", "fries", "pantry"),
        ("Birds Eye Golden Crunch Lattice 750g", "Frozen", 750, "g", "fries", "pantry"),
        ("Pizza Shredded Cheese 500g", "Dairy, Eggs & Fridge > Cheese > Shredded Cheese", 500, "g", "cheese", "dairy"),
        ("Perform Mixed Berry 175g", "Dairy, Eggs & Fridge", 175, "g", "flavoured-yoghurt", "dairy"),
        ("Elite Protein Roasted Banana 175g", "Drinks > Lifestyle Beverages", 175, "g", "protein-powder", "pantry"),
        ("Elite Protein Roasted Banana 175g", "Other", 175, "g", "protein-powder", "pantry"),
        ("Perkii Priobiotic Strawberry And Watermelon", "Drinks > Lifestyle Beverages", 330, "ml", "probiotic-drink", "pantry"),
        ("Remedy Shots Immune+", "Drinks > Lifestyle Beverages", 60, "ml", "health-shot", "pantry"),
        ("Ryde Shot Relax", "Drinks > Lifestyle Beverages", 60, "ml", "health-shot", "pantry"),
    ]
    for name, path, qty, unit, expected_slug, expected_category in cases:
        spec = semantic_spec(
            name=name,
            category_path=path,
            pack_quantity=qty,
            pack_unit=unit,
        )
        assert spec is not None, name
        assert spec.slug == expected_slug, (name, spec.slug)
        assert spec.category == expected_category, (name, spec.category)
        assert spec.confidence >= Decimal("0.75"), (name, spec.confidence)


def test_round4_produce_aliases_and_count_units():
    bunch = semantic_spec(
        name="Eschallot Bunch",
        category_path="Fruits Vegetables > Fresh Vegetables",
        pack_quantity=1,
        pack_unit="bunch",
    )
    dragon = semantic_spec(
        name="Dragon Fruit Each",
        category_path="Other",
        pack_quantity=1,
        pack_unit="each",
    )
    pak_choy = semantic_spec(
        name="Pak Choy Each",
        category_path="Other",
        pack_quantity=1,
        pack_unit="each",
    )
    eps = semantic_spec(
        name="Eshallot Bunch",
        category_path="Fruits Vegetables > Fresh Vegetables",
        pack_quantity=1,
        pack_unit="each",
    )
    assert bunch and bunch.slug == "shallots" and bunch.category == "produce"
    assert bunch.default_unit == "each"
    assert eps and eps.slug == "shallots"
    assert dragon and dragon.slug == "dragon-fruit" and dragon.category == "produce"
    assert pak_choy and pak_choy.slug == "pak-choy" and pak_choy.category == "produce"

    # Coles leaves pack_quantity/pack_unit empty and only sets size_text.
    coles_onions = semantic_spec(
        name="Spring Onions",
        category_path="Fruit & Vegetables > Vegetables > Onion & Leeks",
        size_text="1 Bunch",
    )
    coles_baby_broccoli = semantic_spec(
        name="Baby Broccoli",
        category_path="Fruit & Vegetables > Vegetables > Broccoli & Cauliflower",
        size_text="1 Bunch",
    )
    assert (
        coles_onions
        and coles_onions.slug == "spring-onions"
        and coles_onions.default_unit == "each"
    )
    assert (
        coles_baby_broccoli
        and coles_baby_broccoli.slug == "broccolini"
        and coles_baby_broccoli.default_unit == "each"
    )


def test_round4_mislabeled_non_food_products_are_not_comparable_food():
    frother = semantic_spec(
        name="Milk Frother",
        category_path="Pantry",
        pack_quantity=1,
        pack_unit="each",
    )
    cleaner = semantic_spec(
        name="Power Active Toilet Cleaner",
        category_path="Pantry",
        pack_quantity=1,
        pack_unit="each",
    )
    assert frother and frother.slug == "kitchen-appliance"
    assert frother.category == "other"
    assert frother.confidence < Decimal("0.75")
    assert cleaner and cleaner.slug == "toilet-cleaner"
    assert cleaner.category == "other"
    assert cleaner.confidence < Decimal("0.75")


def test_round4_guardrails_avoid_false_merges_from_new_aliases():
    cases = [
        ("Coconut Rough 200g", "Pantry > Confectionery > Chocolate", 200, "g", "chocolate", "pantry"),
        ("Coconut Oil 500ml", "Pantry > Oils & Vinegars", 500, "ml", "cooking-oil", "pantry"),
        ("Coconut Milk 1L", "Dairy, Eggs & Fridge > Milk", 1, "L", "coconut-milk", "dairy"),
        ("Coconut Sugar 250g", "Pantry > Baking", 250, "g", "sugar", "pantry"),
        ("Vegemite Shapes 175g", "Pantry > Snacks > Crackers", 175, "g", "crackers", "pantry"),
        ("Miso Glazed Salmon 350g", "Meat & Seafood > Seafood", 350, "g", "salmon", "protein"),
        ("Mirin Chicken 350g", "Pantry > Ready Meals", 350, "g", "ready-meals", "pantry"),
        ("Power Grain Bread 650g", "Bakery", 650, "g", "bread", "bakery"),
        ("Crepe Cake 500g", "Bakery", 500, "g", "cake", "bakery"),
        ("Luxe Reserve Tea 100g", "Pantry > Tea", 100, "g", "tea", "pantry"),
        ("Canned Chicken Soup 420g", "Pantry > Canned Food", 420, "g", "soup", "pantry"),
    ]
    for name, path, qty, unit, expected_slug, expected_category in cases:
        spec = semantic_spec(
            name=name,
            category_path=path,
            pack_quantity=qty,
            pack_unit=unit,
        )
        assert spec is not None, name
        assert spec.slug == expected_slug, (name, spec.slug)
        assert spec.category == expected_category, (name, spec.category)

    perform_brand = semantic_spec(
        name="Perform Mixed Berry 175g",
        brand="YoPRO",
        category_path="Other",
        pack_quantity=175,
        pack_unit="g",
    )
    lattice_brand = semantic_spec(
        name="Golden Crunch Lattice 750g",
        brand="Birds Eye",
        category_path="Other",
        pack_quantity=750,
        pack_unit="g",
    )
    assert perform_brand and perform_brand.slug == "flavoured-yoghurt"
    assert perform_brand.category == "dairy"
    assert lattice_brand and lattice_brand.slug == "fries"
    assert lattice_brand.category == "pantry"


def test_round4_packaged_each_packs_do_not_create_unit_suffix_variants(session):
    from sqlalchemy import select

    from cheapchop.models import ProductGroup

    add_offer(
        session,
        retailer_id="coles",
        external_sku="pocky-each",
        name="Glico Pocky Strawberry Value Pack",
        price_cents=350,
        pack_quantity=1,
        pack_unit="each",
        category_path="Pantry > Asian and Thai",
    )
    add_offer(
        session,
        retailer_id="aldi",
        external_sku="pocky-g",
        name="Glico Pocky Strawberry 47g",
        price_cents=300,
        pack_quantity=47,
        pack_unit="g",
        category_path="Pantry > Asian and Thai",
    )
    add_offer(
        session,
        retailer_id="coles",
        external_sku="coconut-g",
        name="Shredded Coconut 375g",
        price_cents=450,
        pack_quantity=375,
        pack_unit="g",
        category_path="Pantry",
    )
    add_offer(
        session,
        retailer_id="aldi",
        external_sku="coconut-each",
        name="Shredded Coconut",
        price_cents=400,
        pack_quantity=1,
        pack_unit="each",
        category_path="Pantry",
    )
    rebuild_groups(session)
    session.commit()
    expected = {
        "biscuit-sticks": {"biscuit-sticks", "biscuit-sticks-each"},
        "desiccated-coconut": {"desiccated-coconut", "desiccated-coconut-kg"},
    }
    for family, expected_slugs in expected.items():
        groups = session.scalars(
            select(ProductGroup)
            .where(
                ProductGroup.active.is_(True),
                ProductGroup.slug.like(f"{family}%"),
            )
            .order_by(ProductGroup.slug)
        ).all()
        assert {group.slug for group in groups} == expected_slugs, family
        assert {group.default_unit for group in groups} == {"kg", "each"}, family


def test_full_rebuild_prunes_orphaned_inactive_auto_groups(session):
    from decimal import Decimal as _Decimal

    from sqlalchemy import select

    from cheapchop.models import ProductGroup, ProductGroupMembership
    from .helpers import add_offer, ensure_group

    sku, _ = add_offer(
        session,
        retailer_id="coles",
        external_sku="prune-sku",
        name="Prune Probe 500g",
        price_cents=300,
    )
    orphan = ensure_group(session, "orphan-auto", name="Orphan Auto")
    orphan.source = "auto"
    orphan.active = False
    merged = ensure_group(session, "merged-auto", name="Merged Auto")
    merged.source = "auto"
    merged.active = False
    merged.attributes = {"merged_into": "somewhere"}
    manual = ensure_group(session, "manual-auto", name="Manual Auto")
    manual.source = "auto"
    manual.active = False
    curated = ensure_group(session, "curated-empty", name="Curated Empty")
    curated.source = "curated"
    curated.active = False
    session.flush()
    for group, source in ((orphan, "auto"), (merged, "auto"), (manual, "manual")):
        session.add(
            ProductGroupMembership(
                group_id=group.id,
                retailer_sku_id=sku.id,
                base_quantity=_Decimal("1"),
                base_unit="each",
                confidence=_Decimal("0.8"),
                source=source,
                active=False,
            )
        )
    session.commit()

    rebuild_groups(session)
    session.commit()

    remaining = set(session.scalars(select(ProductGroup.slug)).all())
    assert "orphan-auto" not in remaining
    assert {"merged-auto", "manual-auto", "curated-empty"} <= remaining
    orphan_memberships = session.scalars(
        select(ProductGroupMembership).where(
            ProductGroupMembership.group_id == orphan.id
        )
    ).all()
    assert orphan_memberships == []


def test_pet_products_never_join_grocery_groups():
    cases = [
        (
            "Adult 1+ Years Dry Cat Food Chicken & Rabbit Flavour",
            "Pet > Cat & Kitten > Dry Cat Food",
            400,
            "g",
        ),
        (
            "Beef Basted Rawhide Chews Beef Dog Treats",
            "Pet > Dog & Puppy > Dog Treats & Milk",
            200,
            "g",
        ),
        (
            "Chicken & Rice Dog Food 2kg",
            "Pantry > Dog Food",
            2,
            "kg",
        ),
    ]
    for name, path, qty, unit in cases:
        assert semantic_spec(
            name=name,
            category_path=path,
            pack_quantity=qty,
            pack_unit=unit,
        ) is None, name


def test_non_food_aisles_never_produce_comparable_grocery_families():
    cases = [
        (
            "Age Perfect Cell Renewal Day Revitalising Cream",
            "Health & Beauty > Skin Care > Face Moisturiser",
            50,
            "mL",
            "cream",
        ),
        (
            "Electric Scented Oil Refill Sheer Vanilla Embrace",
            "Cleaning & Laundry > Air Fresheners & Home Fragrance > Plug Ins & Refills",
            24,
            "mL",
            "cooking-oil",
        ),
        (
            "Aerosol-free Automatic Spray Refill Apple Blossom & Fresh Cotton",
            "Cleaning & Laundry > Air Fresheners & Home Fragrance > Automatic Dispensers & Refills",
            175,
            "g",
            "apples",
        ),
        (
            "4.8% Bourbon & Cola Can 375ml (6 Pack)",
            "Liquorland > Premixed Drinks > Bourbon Premix",
            6,
            "each",
            "soft-drink",
        ),
        (
            "Mixed Tea Towels",
            "Home & Garden > Homewares > Tea Towels & Aprons",
            1,
            "each",
            "tea",
        ),
    ]
    for name, path, qty, unit, forbidden_slug in cases:
        spec = semantic_spec(
            name=name,
            category_path=path,
            pack_quantity=qty,
            pack_unit=unit,
        )
        assertive = spec is None or (
            spec.category == "other"
            and spec.confidence < Decimal("0.75")
            and spec.slug != forbidden_slug
        )
        assert assertive, (name, spec)


def test_non_food_titles_in_grocery_aisles_do_not_become_comparable_food_groups():
    cases = [
        (
            "Certified Organic Rose Hip Oil",
            "Grocery > Health Foods > Healthy Cooking",
            50,
            "mL",
            "cooking-oil",
        ),
        (
            "Revitalising Night Cream",
            "Other",
            50,
            "mL",
            "cream",
        ),
    ]
    for name, path, qty, unit, forbidden_slug in cases:
        spec = semantic_spec(
            name=name,
            category_path=path,
            pack_quantity=qty,
            pack_unit=unit,
        )
        assertive = spec is None or (
            spec.category == "other"
            and spec.confidence < Decimal("0.75")
            and spec.slug != forbidden_slug
        )
        assert assertive, (name, spec)


def test_explicit_food_families_in_health_aisles_remain_comparable():
    cases = [
        (
            "Protein Bars & Balls Chocolate",
            "Grocery > Health and Beauty > Sports and Diet Nutrition > Protein Bars",
            200,
            "g",
            "protein-bars",
        ),
        (
            "Tea Bags 50 Pack",
            "Health & Beauty > Tea",
            1,
            "each",
            "tea-bags",
        ),
        (
            "Perform Mixed Berry 175g",
            "Health & Beauty > Sports Nutrition",
            175,
            "g",
            "sports-nutrition",
        ),
    ]
    for name, path, qty, unit, expected_slug in cases:
        spec = semantic_spec(
            name=name,
            category_path=path,
            pack_quantity=qty,
            pack_unit=unit,
        )
        assert spec is not None, name
        assert spec.slug == expected_slug, (name, spec)
        assert spec.category == "pantry", (name, spec)
        assert spec.confidence >= Decimal("0.75"), (name, spec)


def test_low_confidence_other_family_cannot_merge_into_food_group(session):
    from sqlalchemy import select

    from cheapchop.models import ProductGroup, ProductGroupMembership, RetailerSku

    add_offer(
        session,
        retailer_id="coles",
        external_sku="cream-food",
        name="Thickened Cream 300mL",
        price_cents=329,
        pack_quantity=300,
        pack_unit="mL",
        category_path="Dairy, Eggs & Fridge > Cream & Custard > Cream",
    )
    add_offer(
        session,
        retailer_id="coles",
        external_sku="cream-nonfood",
        name="Shaving Cream 300mL",
        price_cents=800,
        pack_quantity=300,
        pack_unit="mL",
        category_path="Health & Beauty > Skin Care > Cream",
    )
    rebuild_groups(session)
    session.commit()

    group = session.scalars(select(ProductGroup).where(ProductGroup.slug == "cream")).one()
    assert group.category == "dairy"
    members = session.scalars(
        select(ProductGroupMembership).where(
            ProductGroupMembership.group_id == group.id,
            ProductGroupMembership.active.is_(True),
        )
    ).all()
    assert len(members) == 1
    nonfood = session.scalars(
        select(RetailerSku).where(RetailerSku.external_sku == "cream-nonfood")
    ).one()
    assert all(m.retailer_sku_id != nonfood.id for m in members)


def test_prepared_rice_and_pasta_dishes_do_not_join_ingredient_families():
    cases = [
        (
            "Thai Red Chicken Curry & Rice",
            "Dairy, Eggs & Fridge > Ready To Eat Meals > Asian Meals",
            350,
            "g",
            "ready-meals",
        ),
        (
            "Frozen Super Protein Satay Chicken With Quinoa, Chickpea & Wild Rice Mix Wellness Bowl",
            "Frozen > Frozen Meals > Convenience Meals",
            350,
            "g",
            "ready-meals",
        ),
        (
            "La Zuppa Chicken & Veg with Rice",
            "Grocery > Pantry > Soups > Packet and Instant Soup",
            500,
            "g",
            "soup",
        ),
        (
            "Tuna & Pasta Sicilian Style",
            "Pantry > Canned Food, Soups & Noodles > Fish & Seafood",
            425,
            "g",
            "canned-seafood",
        ),
        (
            "Pasta Fresca & Gnocchi 00 Multipurpose Flour",
            "Pantry > Baking > Flour",
            1,
            "kg",
            "flour",
        ),
    ]
    for name, path, qty, unit, expected_slug in cases:
        spec = semantic_spec(
            name=name,
            category_path=path,
            pack_quantity=qty,
            pack_unit=unit,
        )
        assert spec is not None, name
        assert spec.slug == expected_slug, (name, spec)
        assert spec.confidence >= Decimal("0.75"), (name, spec)

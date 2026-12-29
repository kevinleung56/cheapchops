from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from cheapchop.api.app import create_app
from cheapchop.catalogue.queries import list_specials_page
from cheapchop.catalogue.recipes import load_recipes_seed
from cheapchop.catalogue.seed import load_seed
from cheapchop.models import Recipe
from cheapchop.settings import Settings

from .helpers import NOW, add_offer, ensure_group, link_group


def _client(session_factory, tmp_path):
    settings = Settings(raw_data_dir=tmp_path / "raw", config_dir=tmp_path / "config")
    app = create_app(settings=settings, session_factory=session_factory)
    return TestClient(app), settings


def test_specials_endpoint_returns_fresh_discounts_and_facets(session_factory, tmp_path):
    with session_factory() as session:
        coles_sku, _ = add_offer(
            session,
            retailer_id="coles",
            external_sku="mango-1",
            name="Mangoes 1kg",
            price_cents=250,
            regular_price_cents=400,
            offer_kind="promotion",
            promotion_label="Half Price",
            valid_until=(NOW + timedelta(days=3)).date(),
            item_slug="mangoes",
            image_url="https://img.test/mango.jpg",
            availability="in_stock",
        )
        mango_group = ensure_group(session, "mangoes", category="produce")
        link_group(session, mango_group, coles_sku)

        iga_sku, _ = add_offer(
            session,
            retailer_id="iga",
            external_sku="brie-1",
            name="Brie Cheese 200g",
            price_cents=600,
            regular_price_cents=1000,
            offer_kind="promotion",
            promotion_label="40% Off",
            valid_until=(NOW + timedelta(days=3)).date(),
            item_slug="brie-cheese",
            image_url="https://img.test/brie.jpg",
            availability="in_stock",
        )
        brie_group = ensure_group(session, "brie-cheese", category="dairy")
        link_group(session, brie_group, iga_sku)

        # Not a special: regular offer.
        regular_sku, _ = add_offer(
            session,
            retailer_id="coles",
            external_sku="milk-1",
            name="Full Cream Milk 2L",
            price_cents=329,
            item_slug="milk",
        )
        link_group(session, ensure_group(session, "milk", category="dairy"), regular_sku)

        # Expired promotion should not appear.
        expired_sku, _ = add_offer(
            session,
            retailer_id="coles",
            external_sku="old-special",
            name="Old Special",
            price_cents=100,
            regular_price_cents=200,
            offer_kind="promotion",
            valid_until=(NOW - timedelta(days=1)).date(),
            item_slug="old-special",
        )
        link_group(
            session,
            ensure_group(session, "old-special", category="pantry"),
            expired_sku,
        )
        session.commit()

    client, _ = _client(session_factory, tmp_path)
    with client:
        response = client.get("/v1/specials")
        assert response.status_code == 200
        body = response.json()
        specials = body["specials"]
        assert [item["group_slug"] for item in specials] == ["brie-cheese", "mangoes"]
        brie = specials[0]
        assert brie["retailer_id"] == "iga"
        assert brie["retailer_name"] == "Iga"
        assert brie["group_name"] == "Brie Cheese"
        assert brie["group_category"] == "dairy"
        assert brie["price_cents"] == 600
        assert brie["regular_price_cents"] == 1000
        assert brie["discount_cents"] == 400
        assert brie["discount_percent"] == 40.0
        assert brie["promotion_label"] == "40% Off"
        assert brie["image_url"] == "https://img.test/brie.jpg"
        assert brie["valid_until"] == (NOW + timedelta(days=3)).date().isoformat()
        mango = specials[1]
        assert mango["discount_cents"] == 150
        assert mango["discount_percent"] == 37.5
        assert body["retailers"] == [
            {"retailer_id": "coles", "retailer_name": "Coles", "count": 1},
            {"retailer_id": "iga", "retailer_name": "Iga", "count": 1},
        ]
        assert body["categories"] == [
            {"category": "dairy", "count": 1},
            {"category": "produce", "count": 1},
        ]

        filtered = client.get(
            "/v1/specials", params={"retailer": "coles", "category": "produce"}
        )
        assert filtered.status_code == 200
        assert [i["group_slug"] for i in filtered.json()["specials"]] == ["mangoes"]
        assert filtered.json()["total"] == 1
        assert filtered.json()["retailers"] == [
            {"retailer_id": "coles", "retailer_name": "Coles", "count": 1}
        ]
        assert filtered.json()["categories"] == [
            {"category": "produce", "count": 1}
        ]


def test_specials_collapse_variants_and_paginate_collapsed_counts(
    session_factory, tmp_path
):
    with session_factory() as session:
        toilet_group = ensure_group(
            session, "toilet-paper", name="Toilet Paper", category="household"
        )
        for index, external_sku in enumerate(["tp-4", "tp-8"], start=1):
            sku, _ = add_offer(
                session,
                retailer_id="coles",
                external_sku=external_sku,
                name=f"Toilet Paper {index * 4} Pack",
                price_cents=500,
                regular_price_cents=800,
                offer_kind="promotion",
                promotion_label="Save 38%",
                valid_until=(NOW + timedelta(days=3)).date(),
                item_slug="toilet-paper",
            )
            link_group(session, toilet_group, sku)
        # Same group/retailer but a different price bucket stays separate.
        price_sku, _ = add_offer(
            session,
            retailer_id="coles",
            external_sku="tp-12",
            name="Toilet Paper 12 Pack",
            price_cents=600,
            regular_price_cents=800,
            offer_kind="promotion",
            promotion_label="Save 25%",
            valid_until=(NOW + timedelta(days=3)).date(),
            item_slug="toilet-paper",
        )
        link_group(session, toilet_group, price_sku)

        mango_sku, _ = add_offer(
            session,
            retailer_id="coles",
            external_sku="mango-special",
            name="Mangoes 1kg",
            price_cents=250,
            regular_price_cents=400,
            offer_kind="promotion",
            promotion_label="Half Price",
            valid_until=(NOW + timedelta(days=3)).date(),
            item_slug="mangoes",
        )
        link_group(
            session,
            ensure_group(session, "mangoes", name="Mangoes", category="produce"),
            mango_sku,
        )
        session.commit()

    client, _ = _client(session_factory, tmp_path)
    with client:
        body = client.get("/v1/specials").json()
        assert body["total"] == 3
        assert body["count"] == 3
        assert [item["group_slug"] for item in body["specials"]] == [
            "toilet-paper",
            "mangoes",
            "toilet-paper",
        ]
        assert [item["variant_count"] for item in body["specials"]] == [2, 1, 1]
        assert body["specials"][0]["price_cents"] == 500
        assert body["retailers"] == [
            {"retailer_id": "coles", "retailer_name": "Coles", "count": 3}
        ]
        assert body["categories"] == [
            {"category": "household", "count": 2},
            {"category": "produce", "count": 1},
        ]

        first_page = client.get("/v1/specials", params={"limit": 2}).json()
        assert first_page["total"] == 3
        assert first_page["count"] == 2
        assert [item["variant_count"] for item in first_page["specials"]] == [2, 1]
        second_page = client.get(
            "/v1/specials", params={"limit": 2, "offset": 2}
        ).json()
        assert second_page["total"] == 3
        assert second_page["count"] == 1
        assert second_page["specials"][0]["price_cents"] == 600
        assert second_page["specials"][0]["variant_count"] == 1


def test_specials_search_matches_tokens_fields_and_collapsed_variants(session_factory):
    with session_factory() as session:
        mango_sku, _ = add_offer(
            session,
            retailer_id="coles",
            external_sku="mango-1",
            name="Mangoes 1kg",
            price_cents=250,
            regular_price_cents=400,
            offer_kind="promotion",
            promotion_label="Half Price",
            size_text="1kg",
            valid_until=(NOW + timedelta(days=3)).date(),
        )
        mango_sku.brand = "Sunny Farm"
        link_group(
            session,
            ensure_group(session, "mangoes", name="Mangoes", category="produce"),
            mango_sku,
        )

        brie_sku, _ = add_offer(
            session,
            retailer_id="iga",
            external_sku="brie-1",
            name="Brie Cheese 200g",
            price_cents=600,
            regular_price_cents=1000,
            offer_kind="promotion",
            promotion_label="40% Off",
            size_text="200g",
            valid_until=(NOW + timedelta(days=3)).date(),
        )
        brie_sku.brand = "Meadow"
        link_group(
            session,
            ensure_group(session, "brie-cheese", name="Brie Cheese", category="dairy"),
            brie_sku,
        )

        toilet_group = ensure_group(
            session, "toilet-paper", name="Toilet Paper", category="household"
        )
        for sku_name, external_sku in [
            ("Toilet Paper 4 Pack", "tp-4"),
            ("Toilet Paper Quilted 8 Pack", "tp-8"),
        ]:
            toilet_sku, _ = add_offer(
                session,
                retailer_id="coles",
                external_sku=external_sku,
                name=sku_name,
                price_cents=500,
                regular_price_cents=800,
                offer_kind="promotion",
                promotion_label="Save 38%",
                valid_until=(NOW + timedelta(days=3)).date(),
            )
            link_group(session, toilet_group, toilet_sku)
        session.commit()

        def results(q=None, **kwargs):
            page = list_specials_page(session, q=q, now=NOW, **kwargs)
            return [(item.group_slug, item.variant_count) for item in page.specials]

        assert results("  MANGOES   half ") == [("mangoes", 1)]
        assert results("sunny 1kg") == [("mangoes", 1)]
        assert results("meadow") == [("brie-cheese", 1)]
        assert results("200g") == [("brie-cheese", 1)]
        assert results("40% off") == [("brie-cheese", 1)]
        assert results("household") == [("toilet-paper", 2)]
        assert results("iga") == [("brie-cheese", 1)]
        assert results("brie-cheese") == [("brie-cheese", 1)]
        assert results("quilted") == [("toilet-paper", 2)]
        assert results("quilted 4 pack") == []
        assert results("zzz") == []
        assert results("   ") == [
            ("brie-cheese", 1),
            ("toilet-paper", 2),
            ("mangoes", 1),
        ]
        assert results("half price", retailer_id="coles", category="produce") == [
            ("mangoes", 1)
        ]
        assert results("half price", retailer_id="iga") == []
        assert results("pack", retailer_id="coles", category="household") == [
            ("toilet-paper", 2)
        ]


def test_specials_sort_unit_discount_ending_and_unknown_fallback(session_factory):
    with session_factory() as session:
        coffee = ensure_group(
            session, "coffee", name="Coffee", category="pantry", default_unit="kg"
        )
        specs = [
            ("coles", "coffee-a", "Coles Coffee 1kg", 1200, 2400, Decimal("1"), None),
            ("iga", "coffee-b", "IGA Coffee 2kg", 1800, 2000, Decimal("2"), 2),
            ("aldi", "coffee-c", "ALDI Coffee 500g", 700, 1000, Decimal("0.5"), 1),
            ("coles", "coffee-d", "Coles Coffee Value 1kg", 800, 1000, Decimal("1"), 1),
        ]
        for retailer_id, external_sku, name, price, regular, base_quantity, end_days in specs:
            sku, _ = add_offer(
                session,
                retailer_id=retailer_id,
                external_sku=external_sku,
                name=name,
                price_cents=price,
                regular_price_cents=regular,
                offer_kind="promotion",
                promotion_label="Special",
                valid_until=(
                    (NOW + timedelta(days=end_days)).date()
                    if end_days is not None
                    else None
                ),
            )
            link_group(
                session,
                coffee,
                sku,
                base_quantity=base_quantity,
                base_unit="kg",
            )
        session.commit()

        def public_ids(sort, **kwargs):
            page = list_specials_page(session, sort=sort, now=NOW, **kwargs)
            return [item.offer.public_id for item in page.specials], page

        ids, _ = public_ids("discount")
        assert ids == [
            "coles_coffee-a",
            "aldi_coffee-c",
            "coles_coffee-d",
            "iga_coffee-b",
        ]
        ids, _ = public_ids("unit")
        assert ids == [
            "coles_coffee-d",
            "iga_coffee-b",
            "coles_coffee-a",
            "aldi_coffee-c",
        ]
        ids, _ = public_ids("ending")
        assert ids == [
            "aldi_coffee-c",
            "coles_coffee-d",
            "iga_coffee-b",
            "coles_coffee-a",
        ]
        ids, _ = public_ids("recent")
        assert ids == [
            "coles_coffee-a",
            "aldi_coffee-c",
            "coles_coffee-d",
            "iga_coffee-b",
        ]

        ids, page = public_ids("unit", limit=2, offset=2)
        assert ids == ["coles_coffee-a", "aldi_coffee-c"]
        assert page.total == 4

        ids, page = public_ids("unit", q="1kg", limit=1, offset=1)
        assert ids == ["coles_coffee-a"]
        assert page.total == 2


def test_specials_scoped_facets_for_query_retailer_and_category(session_factory):
    with session_factory() as session:
        specs = [
            (
                "mangoes",
                "Mangoes",
                "produce",
                "coles",
                "mango-1",
                "Mangoes 1kg",
                250,
                400,
                "Half Price",
            ),
            (
                "toilet-paper",
                "Toilet Paper",
                "household",
                "coles",
                "tp-1",
                "Toilet Paper 4 Pack",
                500,
                800,
                "Save 38%",
            ),
            (
                "brie-cheese",
                "Brie Cheese",
                "dairy",
                "iga",
                "brie-1",
                "Brie Cheese 200g",
                600,
                1000,
                "40% Off",
            ),
            (
                "bananas",
                "Bananas",
                "produce",
                "aldi",
                "banana-1",
                "Bananas 1kg",
                300,
                500,
                "Weekend Special",
            ),
        ]
        for slug, name, category, retailer, external_sku, sku_name, price, regular, label in specs:
            sku, _ = add_offer(
                session,
                retailer_id=retailer,
                external_sku=external_sku,
                name=sku_name,
                price_cents=price,
                regular_price_cents=regular,
                offer_kind="promotion",
                promotion_label=label,
                valid_until=(NOW + timedelta(days=3)).date(),
            )
            link_group(
                session,
                ensure_group(session, slug, name=name, category=category),
                sku,
            )
        session.commit()

        all_page = list_specials_page(session, now=NOW)
        assert all_page.total == 4
        assert all_page.retailer_counts == {
            "coles": ("Coles", 2),
            "iga": ("Iga", 1),
            "aldi": ("Aldi", 1),
        }
        assert all_page.category_counts == {
            "produce": 2,
            "household": 1,
            "dairy": 1,
        }

        coles_page = list_specials_page(session, retailer_id="coles", now=NOW)
        assert coles_page.total == 2
        assert coles_page.retailer_counts == all_page.retailer_counts
        assert coles_page.category_counts == {"produce": 1, "household": 1}

        produce_page = list_specials_page(session, category="produce", now=NOW)
        assert produce_page.total == 2
        assert produce_page.retailer_counts == {
            "coles": ("Coles", 1),
            "aldi": ("Aldi", 1),
        }
        assert produce_page.category_counts == all_page.category_counts

        combined_page = list_specials_page(
            session, retailer_id="coles", category="produce", now=NOW
        )
        assert combined_page.total == 1
        assert [item.group_slug for item in combined_page.specials] == ["mangoes"]
        assert combined_page.retailer_counts == {
            "coles": ("Coles", 1),
            "aldi": ("Aldi", 1),
        }
        assert combined_page.category_counts == {"produce": 1, "household": 1}

        q_page = list_specials_page(session, q="half", now=NOW)
        assert q_page.total == 1
        assert [item.group_slug for item in q_page.specials] == ["mangoes"]
        assert q_page.retailer_counts == {"coles": ("Coles", 1)}
        assert q_page.category_counts == {"produce": 1}

        q_combined = list_specials_page(
            session,
            q="half",
            retailer_id="coles",
            category="produce",
            now=NOW,
        )
        assert q_combined.total == 1
        assert q_combined.retailer_counts == {"coles": ("Coles", 1)}
        assert q_combined.category_counts == {"produce": 1}

        q_other_retailer = list_specials_page(
            session, q="half", retailer_id="iga", now=NOW
        )
        assert q_other_retailer.total == 0
        assert q_other_retailer.specials == []
        assert q_other_retailer.retailer_counts == {"coles": ("Coles", 1)}
        assert q_other_retailer.category_counts == {}


def test_specials_api_q_sort_params_and_cache_separation(session_factory, tmp_path):
    with session_factory() as session:
        coffee = ensure_group(
            session, "coffee", name="Coffee", category="pantry", default_unit="kg"
        )
        coles_sku, _ = add_offer(
            session,
            retailer_id="coles",
            external_sku="coffee-1kg",
            name="Coles Coffee 1kg",
            price_cents=1200,
            regular_price_cents=2400,
            offer_kind="promotion",
            promotion_label="Half Price",
            valid_until=(NOW + timedelta(days=3)).date(),
            product_url="https://example.test/coles-coffee",
        )
        link_group(session, coffee, coles_sku, base_quantity=Decimal("1"), base_unit="kg")
        iga_sku, _ = add_offer(
            session,
            retailer_id="iga",
            external_sku="coffee-2kg",
            name="IGA Coffee 2kg",
            price_cents=1800,
            regular_price_cents=2000,
            offer_kind="promotion",
            promotion_label="10% Off",
            valid_until=(NOW + timedelta(days=3)).date(),
        )
        link_group(session, coffee, iga_sku, base_quantity=Decimal("2"), base_unit="kg")
        session.commit()

    client, _ = _client(session_factory, tmp_path)
    with client:
        unit = client.get("/v1/specials", params={"sort": "unit"}).json()
        assert [item["public_id"] for item in unit["specials"]] == [
            "iga_coffee-2kg",
            "coles_coffee-1kg",
        ]

        discount = client.get("/v1/specials").json()
        assert [item["public_id"] for item in discount["specials"]] == [
            "coles_coffee-1kg",
            "iga_coffee-2kg",
        ]

        bogus = client.get("/v1/specials", params={"sort": "bogus"}).json()
        assert [item["public_id"] for item in bogus["specials"]] == [
            "coles_coffee-1kg",
            "iga_coffee-2kg",
        ]

        q_iga = client.get("/v1/specials", params={"q": "iga"}).json()
        assert [item["public_id"] for item in q_iga["specials"]] == ["iga_coffee-2kg"]
        assert q_iga["total"] == 1
        assert q_iga["retailers"] == [
            {"retailer_id": "iga", "retailer_name": "Iga", "count": 1}
        ]
        assert q_iga["categories"] == [{"category": "pantry", "count": 1}]

        q_coles_unit = client.get(
            "/v1/specials", params={"q": " coles ", "sort": "unit"}
        ).json()
        assert [item["public_id"] for item in q_coles_unit["specials"]] == [
            "coles_coffee-1kg"
        ]
        assert (
            q_coles_unit["specials"][0]["product_url"]
            == "https://example.test/coles-coffee"
        )

        page = client.get(
            "/v1/specials",
            params={"q": "coffee", "sort": "unit", "limit": 1, "offset": 1},
        ).json()
        assert [item["public_id"] for item in page["specials"]] == ["coles_coffee-1kg"]
        assert page["count"] == 1
        assert page["total"] == 2

        missing = client.get("/v1/specials", params={"q": "nope"}).json()
        assert missing["specials"] == []
        assert missing["total"] == 0
        assert missing["retailers"] == []
        assert missing["categories"] == []


def test_recipe_portion_costs_convert_volume_pack_and_unparseable(
    session_factory, tmp_path
):
    with session_factory() as session:
        oil_sku, _ = add_offer(
            session,
            retailer_id="iga",
            external_sku="oil-500ml",
            name="Extra Virgin Olive Oil 500mL",
            price_cents=1000,
            pack_quantity=500,
            pack_unit="mL",
            item_slug="olive-oil",
        )
        oil_group = ensure_group(
            session,
            "extra-virgin-olive-oil",
            name="Extra Virgin Olive Oil",
            category="pantry",
            default_unit="L",
        )
        link_group(
            session,
            oil_group,
            oil_sku,
            base_quantity=Decimal("0.5"),
            base_unit="L",
        )
        avocado_sku, _ = add_offer(
            session,
            retailer_id="iga",
            external_sku="avo-1",
            name="Avocado",
            price_cents=249,
            item_slug="avocados",
        )
        link_group(
            session,
            ensure_group(
                session, "avocados", name="Avocados", category="produce", default_unit="each"
            ),
            avocado_sku,
        )
        spinach_sku, _ = add_offer(
            session,
            retailer_id="iga",
            external_sku="spinach-1",
            name="Spinach 200g",
            price_cents=350,
            item_slug="spinach",
        )
        link_group(
            session,
            ensure_group(
                session, "spinach", name="Spinach", category="produce", default_unit="each"
            ),
            spinach_sku,
        )
        session.commit()

    recipe_path = tmp_path / "recipes.yml"
    recipe_path.write_text(
        """
recipes:
  - slug: iga-portion-test
    retailer_id: iga
    title: IGA portion test
    description: Tests portion costs.
    servings: 2
    ingredients:
      - group_slug: extra-virgin-olive-oil
        quantity: "2 tbsp"
        note: "dressing"
      - group_slug: avocados
        quantity: "1 pack"
        note: "sliced"
      - group_slug: spinach
        quantity: "to taste"
        note: "wilted"
    steps:
      - Combine.
    source: agent-seed
"""
    )
    with session_factory() as session:
        load_recipes_seed(session, recipe_path)
        session.commit()

    client, _ = _client(session_factory, tmp_path)
    with client:
        response = client.get("/v1/recipes/iga-portion-test")
        assert response.status_code == 200
        body = response.json()
        ingredients = {item["group_slug"]: item for item in body["ingredients"]}
        assert ingredients["extra-virgin-olive-oil"]["portion_cost_cents"] == 60
        assert ingredients["avocados"]["portion_cost_cents"] == 249
        assert ingredients["spinach"]["portion_cost_cents"] == 350
        assert body["estimated_total_cents"] == 1599
        assert body["estimated_portion_total_cents"] == 659


def test_recipe_portion_cost_handles_count_from_multipack(
    session_factory, tmp_path
):
    with session_factory() as session:
        mango_sku, _ = add_offer(
            session,
            retailer_id="aldi",
            external_sku="mango-4pk",
            name="Mangoes 4 Pack",
            price_cents=600,
            pack_quantity=4,
            pack_unit="each",
            item_slug="mangoes",
        )
        link_group(
            session,
            ensure_group(
                session, "mangoes", name="Mangoes", category="produce", default_unit="each"
            ),
            mango_sku,
            base_quantity=4,
            base_unit="each",
        )
        session.commit()

    recipe_path = tmp_path / "recipes.yml"
    recipe_path.write_text(
        """
recipes:
  - slug: aldi-portion-test
    retailer_id: aldi
    title: ALDI portion test
    description: Tests count costs from a multi-pack.
    servings: 2
    ingredients:
      - group_slug: mangoes
        quantity: "2"
        note: "sliced"
    steps:
      - Slice.
    source: agent-seed
"""
    )
    with session_factory() as session:
        load_recipes_seed(session, recipe_path)
        session.commit()

    client, _ = _client(session_factory, tmp_path)
    with client:
        body = client.get("/v1/recipes/aldi-portion-test").json()
        ingredient = body["ingredients"][0]
        assert ingredient["offer"]["price_cents"] == 600
        assert ingredient["portion_cost_cents"] == 300
        assert body["estimated_total_cents"] == 600
        assert body["estimated_portion_total_cents"] == 300


def test_recipes_seed_covers_one_recipe_per_retailer(session_factory):
    from sqlalchemy import select

    from cheapchop.models import Recipe

    seed_path = Path(__file__).resolve().parents[1] / "config" / "seed" / "canonical_items.yml"
    recipes_path = (
        Path(__file__).resolve().parents[1] / "config" / "seed" / "recipes.yml"
    )
    with session_factory() as session:
        load_seed(session, seed_path)
        summary = load_recipes_seed(session, recipes_path)
        recipes = session.scalars(select(Recipe).order_by(Recipe.created_at, Recipe.slug)).all()
        assert summary.recipes == 3
        assert {recipe.retailer_id for recipe in recipes} == {"coles", "iga", "aldi"}
        assert all(recipe.ingredients and recipe.steps for recipe in recipes)
        for recipe in recipes:
            assert all("group_slug" in item for item in recipe.ingredients)


def test_recipes_api_enriches_with_retailer_offers(session_factory, tmp_path):
    with session_factory() as session:
        seed_path = (
            Path(__file__).resolve().parents[1] / "config" / "seed" / "canonical_items.yml"
        )
        load_seed(session, seed_path)
        coles_sku, _ = add_offer(
            session,
            retailer_id="coles",
            external_sku="mango-1",
            name="Mangoes 1kg",
            price_cents=250,
            regular_price_cents=400,
            offer_kind="promotion",
            promotion_label="Half Price",
            valid_until=(NOW + timedelta(days=3)).date(),
            item_slug="mangoes",
            image_url="https://img.test/mango.jpg",
            availability="in_stock",
        )
        link_group(
            session,
            ensure_group(session, "mangoes", name="Mangoes", category="produce"),
            coles_sku,
        )
        iga_sku, _ = add_offer(
            session,
            retailer_id="iga",
            external_sku="mango-iga",
            name="IGA Mangoes",
            price_cents=350,
            item_slug="mangoes",
            availability="in_stock",
        )
        link_group(
            session,
            ensure_group(session, "mangoes", name="Mangoes", category="produce"),
            iga_sku,
        )
        session.commit()

    recipe_path = tmp_path / "recipes.yml"
    recipe_path.write_text(
        """
recipes:
  - slug: coles-mango-salad
    retailer_id: coles
    title: Mango salad
    description: A simple summer salad.
    servings: 2
    prep_minutes: 10
    cook_minutes: 0
    ingredients:
      - group_slug: mangoes
        quantity: "2"
        note: "ripe, sliced"
    steps:
      - Slice the mangoes.
      - Toss and serve.
    featured_items:
      - group_slug: mangoes
        reason: "In season and on special"
    source: agent-seed
    prompt_version: seed-v1
"""
    )
    with session_factory() as session:
        summary = load_recipes_seed(session, recipe_path)
        assert summary.recipes == 1
        session.commit()

    client, _ = _client(session_factory, tmp_path)
    with client:
        response = client.get("/v1/recipes")
        assert response.status_code == 200
        body = response.json()
        assert body["count"] == 1
        recipe = body["recipes"][0]
        assert recipe["slug"] == "coles-mango-salad"
        assert recipe["retailer_id"] == "coles"
        assert recipe["retailer_name"] == "Coles"
        assert recipe["estimated_total_cents"] == 250
        assert recipe["estimated_portion_total_cents"] == 500
        ingredient = recipe["ingredients"][0]
        assert ingredient["group_slug"] == "mangoes"
        assert ingredient["group_name"] == "Mangoes"
        assert ingredient["group_category"] == "produce"
        assert ingredient["quantity"] == "2"
        assert ingredient["portion_cost_cents"] == 500
        assert ingredient["offer"]["retailer_id"] == "coles"
        assert ingredient["offer"]["price_cents"] == 250
        assert ingredient["offer"]["image_url"] == "https://img.test/mango.jpg"
        featured = recipe["featured_items"][0]
        assert featured["group_slug"] == "mangoes"
        assert featured["reason"] == "In season and on special"
        assert featured["offer"]["price_cents"] == 250

        single = client.get("/v1/recipes/coles-mango-salad")
        assert single.status_code == 200
        assert single.json()["slug"] == "coles-mango-salad"
        missing = client.get("/v1/recipes/nope")
        assert missing.status_code == 404


def test_specials_excludes_promotions_without_discount_label_or_multibuy(
    session_factory, tmp_path
):
    with session_factory() as session:
        empty_sku, _ = add_offer(
            session,
            retailer_id="coles",
            external_sku="empty-promo",
            name="Empty Promotion 200g",
            price_cents=300,
            offer_kind="promotion",
            item_slug="empty-promo",
        )
        link_group(
            session,
            ensure_group(session, "empty-promo", category="pantry"),
            empty_sku,
        )

        flat_sku, _ = add_offer(
            session,
            retailer_id="coles",
            external_sku="flat-promo",
            name="Flat Promotion 200g",
            price_cents=300,
            regular_price_cents=300,
            offer_kind="promotion",
            item_slug="flat-promo",
        )
        link_group(
            session,
            ensure_group(session, "flat-promo", category="pantry"),
            flat_sku,
        )

        label_sku, _ = add_offer(
            session,
            retailer_id="iga",
            external_sku="label-promo",
            name="Label Special 200g",
            price_cents=350,
            offer_kind="promotion",
            promotion_label="Members Save",
            item_slug="label-special",
        )
        link_group(
            session,
            ensure_group(session, "label-special", category="dairy"),
            label_sku,
        )

        multibuy_sku, _ = add_offer(
            session,
            retailer_id="aldi",
            external_sku="multibuy-promo",
            name="Multibuy Special 200g",
            price_cents=400,
            offer_kind="promotion",
            multibuy_quantity=2,
            multibuy_total_cents=700,
            item_slug="multibuy-special",
        )
        link_group(
            session,
            ensure_group(session, "multibuy-special", category="pantry"),
            multibuy_sku,
        )
        session.commit()

    client, _ = _client(session_factory, tmp_path)
    with client:
        response = client.get("/v1/specials")
        assert response.status_code == 200
        body = response.json()
        assert {item["group_slug"] for item in body["specials"]} == {
            "label-special",
            "multibuy-special",
        }
        assert body["count"] == 2
        assert body["total"] == 2
        assert body["categories"] == [
            {"category": "dairy", "count": 1},
            {"category": "pantry", "count": 1},
        ]
        assert sum(retailer["count"] for retailer in body["retailers"]) == 2


def test_specials_sql_freshness_filter_handles_windows_tracked_and_manual(session):
    from datetime import datetime, timezone
    from decimal import Decimal

    from cheapchop.catalogue.queries import list_specials_page
    from cheapchop.models import SourceHealth
    from cheapchop.settings import Settings

    from .helpers import ensure_group, ensure_retailer, link_group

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

    def add_special(retailer, sku, checked, **kwargs):
        sku_row, _ = add_offer(
            session,
            retailer_id=retailer,
            external_sku=sku,
            name=f"Special {sku}",
            price_cents=100,
            regular_price_cents=200,
            offer_kind="promotion",
            last_checked_at=checked,
            observed_at=checked,
            **kwargs,
        )
        group = ensure_group(session, f"special-{sku}")
        link_group(session, group, sku_row, confidence=Decimal("0.8000"))
        return sku_row

    add_special("coles", "fresh-coles", now - timedelta(minutes=30))
    add_special("aldi", "stale-aldi", now - timedelta(minutes=45))
    add_special(
        "iga",
        "fresh-manual",
        now - timedelta(days=2),
        source_type="manual",
    )
    add_special(
        "iga",
        "old-manual",
        now - timedelta(days=15),
        source_type="manual",
    )
    add_special(
        "coles",
        "expired-promo",
        now - timedelta(minutes=10),
        valid_until=(now - timedelta(days=1)).date(),
    )
    add_special(
        "coles",
        "tracked-coles",
        now - timedelta(hours=5),
        item_slug="tracked-special-item",
        canonical_unit="each",
        base_quantity=1,
        base_unit="each",
    )
    session.commit()

    page = list_specials_page(session, limit=50, settings=Settings(), now=now)
    assert {item.offer.public_id for item in page.specials} == {
        "coles_fresh-coles",
        "iga_fresh-manual",
        "coles_tracked-coles",
    }


def test_list_specials_reuses_prebuilt_base_across_filters(session_factory):
    from datetime import datetime, timezone

    from cheapchop.catalogue.queries import build_specials_base

    now = datetime.now(timezone.utc)
    with session_factory() as session:
        coles_sku, _ = add_offer(
            session,
            retailer_id="coles",
            external_sku="base-special-coles",
            name="Base Special Coles",
            price_cents=250,
            regular_price_cents=400,
            offer_kind="promotion",
            promotion_label="Half Price",
            valid_until=(now + timedelta(days=2)).date(),
            item_slug="base-special",
            observed_at=now,
            last_checked_at=now,
        )
        link_group(
            session,
            ensure_group(session, "base-special", category="produce"),
            coles_sku,
        )
        aldi_sku, _ = add_offer(
            session,
            retailer_id="aldi",
            external_sku="base-special-aldi",
            name="Base Special ALDI",
            price_cents=300,
            regular_price_cents=500,
            offer_kind="promotion",
            promotion_label="40% Off",
            valid_until=(now + timedelta(days=2)).date(),
            item_slug="base-special-aldi",
            observed_at=now,
            last_checked_at=now,
        )
        link_group(
            session,
            ensure_group(session, "base-special-aldi", category="pantry"),
            aldi_sku,
        )
        session.commit()

    with session_factory() as session:
        base = build_specials_base(session, now=now)
        all_page = list_specials_page(session, now=now, base=base)
        coles_page = list_specials_page(
            session, now=now, base=base, retailer_id="coles"
        )
        assert all_page.total == 2
        assert coles_page.total == 1
        assert coles_page.specials[0].group_slug == "base-special"


def test_specials_endpoint_caches_shared_base_across_filter_requests(
    session_factory, tmp_path, monkeypatch
):
    from datetime import datetime, timezone

    from cheapchop.api.app import create_app
    from cheapchop.catalogue import queries as queries_module

    now = datetime.now(timezone.utc)
    with session_factory() as session:
        sku, _ = add_offer(
            session,
            retailer_id="coles",
            external_sku="shared-base-special",
            name="Shared Base Special",
            price_cents=250,
            regular_price_cents=400,
            offer_kind="promotion",
            promotion_label="Half Price",
            valid_until=(now + timedelta(days=2)).date(),
            item_slug="shared-base-special",
            observed_at=now,
            last_checked_at=now,
        )
        link_group(
            session,
            ensure_group(session, "shared-base-special", category="produce"),
            sku,
        )
        session.commit()

    calls = []
    original = queries_module.build_specials_base

    def counting_base(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(queries_module, "build_specials_base", counting_base)
    settings = Settings(raw_data_dir=tmp_path / "raw", config_dir=tmp_path / "config")
    app = create_app(settings=settings, session_factory=session_factory)
    with TestClient(app) as test_client:
        first = test_client.get("/v1/specials")
        second = test_client.get("/v1/specials", params={"retailer": "coles"})
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["total"] == 1
    assert second.json()["total"] == 1
    assert len(calls) == 1

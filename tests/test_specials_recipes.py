from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from cheapchop.api.app import create_app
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
        assert filtered.json()["retailers"] == body["retailers"]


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
        ingredient = recipe["ingredients"][0]
        assert ingredient["group_slug"] == "mangoes"
        assert ingredient["group_name"] == "Mangoes"
        assert ingredient["group_category"] == "produce"
        assert ingredient["quantity"] == "2"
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

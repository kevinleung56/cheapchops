from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from cheapchop.api.app import create_app
from cheapchop.models import IngestionRun, SourceHealth, SourceSchedule
from cheapchop.settings import Settings

from .helpers import add_offer


@pytest.fixture
def client(session_factory, tmp_path):
    settings = Settings(raw_data_dir=tmp_path / "raw", config_dir=tmp_path / "config")
    app = create_app(settings=settings, session_factory=session_factory)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def seeded_client(client, session_factory, tmp_path):
    now = datetime.now(timezone.utc)
    # Reuse the test session fixture via add_offer with an explicit session.
    with session_factory() as session:
        # 500 g at $3.90 = $7.80/kg; 1 kg at $4.50 = $4.50/kg.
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
            observed_at=now,
            last_checked_at=now,
            product_url="https://example.test/coles/tom-500",
            unit_price_cents=Decimal("780"),
            unit_price_measure="1kg",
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
            observed_at=now,
            last_checked_at=now,
        )
        # Stale cheaper offer: should be listed but not used for cheapest by default.
        add_offer(
            session,
            retailer_id="woolworths",
            external_sku="tom-stale",
            name="Truss Tomatoes 250g",
            item_slug="truss-tomatoes",
            canonical_unit="kg",
            pack_quantity=0.25,
            pack_unit="kg",
            base_quantity=0.25,
            base_unit="kg",
            price_cents=150,
            observed_at=now - timedelta(hours=40),
            last_checked_at=now - timedelta(hours=40),
        )
        # Manual valid_until offer on mangoes, only in this channel.
        add_offer(
            session,
            retailer_id="iga",
            external_sku="manual:manual-mangoes",
            name="Mangoes (manual)",
            item_slug="mangoes",
            canonical_unit="each",
            pack_quantity=1,
            pack_unit="each",
            base_quantity=1,
            base_unit="each",
            price_cents=200,
            source_type="manual",
            observed_at=now,
            last_checked_at=now,
            valid_until=(now + timedelta(days=7)).astimezone(timezone.utc).date(),
        )
        run = IngestionRun(
            source_id="coles",
            adapter_version="coles-1",
            parser_version=1,
            source_type="retailer_page",
            started_at=now - timedelta(minutes=1),
            finished_at=now,
            status="succeeded",
            request_count=1,
            raw_document_count=1,
            offer_count=1,
            tracked_offer_count=1,
            catalogue_offer_count=0,
            manual_offer_count=0,
            error_count=0,
        )
        session.add(run)
        session.flush()
        session.add_all(
            [
                SourceHealth(
                    source_id="coles",
                    retailer_id="coles",
                    last_run_id=run.id,
                    last_status="succeeded",
                    last_attempt_at=now,
                    last_success_at=now,
                    stale_after_minutes=2160,
                ),
                SourceHealth(
                    source_id="manual",
                    retailer_id="iga",
                    last_status="succeeded",
                    last_attempt_at=now,
                    last_success_at=now,
                    stale_after_minutes=None,
                ),
                SourceSchedule(
                    source_id="coles",
                    next_attempt_at=now + timedelta(hours=3),
                    last_attempt_at=now,
                    last_success_at=now,
                    last_discovery_success_at=now,
                    last_outcome="succeeded",
                    last_request_key="discovery:/on-special",
                    last_request_kind="specials",
                    last_run_id=run.id,
                    consecutive_successes=2,
                    consecutive_failures=0,
                    cooldown_level=0,
                    runs_attempted=3,
                    runs_succeeded=2,
                    runs_blocked=1,
                ),
            ]
        )
        session.commit()
    return client


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_items_lists_seeded_items(seeded_client):
    response = seeded_client.get("/v1/items")
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 2
    items = {item["slug"]: item for item in body["items"]}
    assert set(items) == {"truss-tomatoes", "mangoes"}
    assert items["truss-tomatoes"]["mapped_offer_count"] == 3
    assert items["mangoes"]["mapped_offer_count"] == 1


def test_item_prices_returns_units_freshness_and_provenance(seeded_client):
    response = seeded_client.get("/v1/items/truss-tomatoes/prices")
    assert response.status_code == 200
    body = response.json()
    assert body["item"]["slug"] == "truss-tomatoes"
    offers = {o["retailer_id"]: o for o in body["offers"]}
    assert offers["coles"]["price_cents"] == 390
    assert offers["coles"]["unit_price_cents"] == 780.0
    assert offers["coles"]["base_quantity"] == 0.5
    assert offers["coles"]["base_unit"] == "kg"
    assert offers["coles"]["freshness"] == "fresh"
    assert offers["coles"]["is_stale"] is False
    assert offers["coles"]["product_url"] == "https://example.test/coles/tom-500"
    assert offers["woolworths"]["freshness"] == "stale"
    assert offers["woolworths"]["is_stale"] is True
    assert "raw_document_id" in offers["coles"]
    assert offers["coles"]["currency"] == "AUD"


def test_compare_uses_unit_price_and_excludes_stale_by_default(seeded_client):
    response = seeded_client.get("/v1/compare", params={"items": "truss-tomatoes"})
    assert response.status_code == 200
    result = response.json()["comparisons"][0]
    assert [o["retailer_id"] for o in result["offers"]] == ["aldi", "coles"]
    assert result["cheapest"]["retailer_id"] == "aldi"
    assert result["cheapest"]["unit_price_cents"] == 450.0

    with_stale = seeded_client.get(
        "/v1/compare", params={"items": "truss-tomatoes", "include_stale": "true"}
    )
    assert with_stale.status_code == 200
    result2 = with_stale.json()["comparisons"][0]
    assert len(result2["offers"]) == 3
    assert {o["retailer_id"]: o["freshness"] for o in result2["offers"]}["woolworths"] == "stale"
    assert result2["cheapest"]["retailer_id"] == "aldi"


def test_compare_works_for_manual_offer(seeded_client):
    response = seeded_client.get("/v1/compare", params={"items": "mangoes"})
    assert response.status_code == 200
    result = response.json()["comparisons"][0]
    assert result["cheapest"]["retailer_id"] == "iga"
    assert result["cheapest"]["offer_kind"] == "regular"
    assert result["cheapest"]["source_type"] == "manual"


def test_product_by_public_id(seeded_client):
    response = seeded_client.get("/v1/products/coles_tom-500")
    assert response.status_code == 200
    body = response.json()
    assert body["public_id"] == "coles_tom-500"
    assert body["name"] == "Truss Tomatoes 500g"
    assert body["unit_price_cents"] == 780.0
    assert body["unit_price_measure"] == "1kg"
    assert body["current"]["price_cents"] == 390
    assert body["current"]["freshness"] == "fresh"
    assert body["current"]["raw_document_id"] is not None or body["current"]["run_id"] is None


def test_sources_includes_manual_and_automated_rows(seeded_client):
    response = seeded_client.get("/v1/sources")
    assert response.status_code == 200
    rows = {(r["source_id"], r["retailer_id"]): r for r in response.json()["sources"]}
    assert ("coles", "coles") in rows
    assert ("manual", "iga") in rows
    assert rows[("manual", "iga")]["stale_after_minutes"] is None
    assert rows[("manual", "iga")]["latest_run"] is None
    assert rows[("manual", "iga")]["schedule"] is None
    coles = rows[("coles", "coles")]
    assert coles["stale_after_minutes"] == 2160
    assert coles["latest_run"]["status"] == "succeeded"
    assert coles["latest_run"]["offer_count"] == 1
    assert coles["latest_run"]["tracked_offer_count"] == 1
    assert coles["latest_run"]["catalogue_offer_count"] == 0
    assert coles["latest_run"]["manual_offer_count"] == 0
    assert coles["latest_run"]["request_count"] == 1
    schedule = coles["schedule"]
    assert schedule["last_outcome"] == "succeeded"
    assert schedule["last_request_key"] == "discovery:/on-special"
    assert schedule["last_request_kind"] == "specials"
    assert schedule["cooldown_until"] is None
    assert schedule["cooldown_level"] == 0
    assert schedule["cooldown_decay_at"] is None
    assert schedule["consecutive_successes"] == 2
    assert schedule["runs_attempted"] == 3
    assert schedule["runs_succeeded"] == 2
    assert schedule["runs_blocked"] == 1
    assert schedule["next_attempt_at"] is not None
    assert schedule["last_discovery_success_at"] is not None


def test_api_requires_bearer_token_when_configured(session_factory, tmp_path):
    settings = Settings(
        raw_data_dir=tmp_path / "raw",
        config_dir=tmp_path / "config",
        api_token="top-secret-token",
    )
    app = create_app(settings=settings, session_factory=session_factory)
    with TestClient(app) as protected:
        assert protected.get("/health").status_code == 200
        missing = protected.get("/v1/items")
        assert missing.status_code == 401
        assert missing.json()["error"]["code"] == "unauthorized"
        wrong = protected.get("/v1/items", headers={"Authorization": "Bearer nope"})
        assert wrong.status_code == 401
        ok = protected.get(
            "/v1/items", headers={"Authorization": "Bearer top-secret-token"}
        )
        assert ok.status_code == 200


def test_unknown_item_and_product_return_error_envelope(seeded_client):
    r1 = seeded_client.get("/v1/items/not-a-thing/prices")
    assert r1.status_code == 404
    assert r1.json()["error"]["code"] == "not_found"
    r2 = seeded_client.get("/v1/products/coles_missing")
    assert r2.status_code == 404
    assert r2.json()["error"]["code"] == "not_found"


def test_groups_and_product_search_endpoints(seeded_client, session_factory):
    from cheapchop.catalogue.grouping import rebuild_groups

    with session_factory() as session:
        rebuild_groups(session)
        session.commit()

    groups = seeded_client.get("/v1/groups").json()
    by_slug = {g["slug"]: g for g in groups["groups"]}
    assert "truss-tomatoes" in by_slug
    assert by_slug["truss-tomatoes"]["source"] == "curated"
    assert by_slug["truss-tomatoes"]["comparable"] is True
    assert by_slug["truss-tomatoes"]["offer_count"] == 3
    assert by_slug["truss-tomatoes"]["fresh_offer_count"] == 2
    assert by_slug["truss-tomatoes"]["cheapest"]["retailer_id"] == "aldi"
    # Static snapshot ignores time-based freshness: 3 tomatoes + 1 mango offer.
    assert groups["summary"] == {
        "listed_groups": 2,
        "comparable_groups": 2,
        "comparable_offers": 4,
    }

    searched = seeded_client.get("/v1/groups", params={"q": "truss"}).json()
    assert [g["slug"] for g in searched["groups"]] == ["truss-tomatoes"]
    assert searched["summary"] == groups["summary"]


def test_groups_endpoint_serves_from_materialized_snapshot_across_requests(
    seeded_client, session_factory, monkeypatch
):
    from cheapchop.catalogue import serving as serving_module
    from cheapchop.catalogue.grouping import rebuild_groups

    with session_factory() as session:
        rebuild_groups(session)
        session.commit()

    calls = []
    original = serving_module.build_groups_snapshot

    def counting_build_groups_snapshot(session, *, settings=None, now=None):
        calls.append(1)
        return original(session, settings=settings, now=now)

    monkeypatch.setattr(
        serving_module, "build_groups_snapshot", counting_build_groups_snapshot
    )

    default = seeded_client.get("/v1/groups").json()
    assert len(calls) == 1

    category = default["categories"][0]["category"]
    filtered = seeded_client.get(
        "/v1/groups", params={"category": category, "limit": 1}
    ).json()
    assert len(calls) == 1
    assert filtered["summary"] == default["summary"]
    assert filtered["categories"] == default["categories"]
    assert filtered["total"] == default["categories"][0]["count"]

    searched = seeded_client.get("/v1/groups", params={"q": "truss"}).json()
    assert len(calls) == 1
    searched_page = seeded_client.get(
        "/v1/groups", params={"q": " truss ", "limit": 1}
    ).json()
    assert len(calls) == 1
    assert searched_page["categories"] == searched["categories"]
    assert searched_page["summary"] == default["summary"]

    prices = seeded_client.get("/v1/groups/truss-tomatoes/prices").json()
    assert prices["group"]["slug"] == "truss-tomatoes"
    assert len(prices["offers"]) == 3
    assert prices["similar"] == []
    assert prices["cheapest"]["retailer_id"] == "aldi"

    products = seeded_client.get("/v1/products", params={"q": "tom"}).json()
    assert products["total"] == 3
    assert all(p["group_slug"] == "truss-tomatoes" for p in products["products"])
    assert {p["retailer_id"] for p in products["products"]} == {"aldi", "coles", "woolworths"}

    detail = seeded_client.get("/v1/products/coles_tom-500").json()
    assert detail["group_slug"] == "truss-tomatoes"
    assert detail["category_path"] is None


def test_group_endpoint_separates_low_confidence_similar_products(seeded_client, session_factory):
    from cheapchop.catalogue.grouping import rebuild_groups

    with session_factory() as session:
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

    prices = seeded_client.get("/v1/groups/toothpaste/prices").json()
    assert prices["group"]["comparable"] is False
    assert prices["group"]["similar_count"] == 1
    assert prices["offers"] == []
    assert prices["cheapest"] is None
    assert len(prices["similar"]) == 1
    assert prices["similar"][0]["confidence"] < 0.75

    compared = seeded_client.get("/v1/compare", params={"items": "toothpaste"}).json()
    assert compared["comparisons"][0]["offers"] == []
    assert compared["comparisons"][0]["cheapest"] is None

    products = seeded_client.get("/v1/products", params={"q": "mystery"}).json()
    assert products["total"] == 1
    assert products["products"][0]["group_slug"] == "toothpaste"
    assert products["products"][0]["group_confidence"] < 0.75


def test_group_offers_expose_variant_metadata_and_keep_families_together(
    seeded_client, session_factory
):
    from cheapchop.catalogue.grouping import rebuild_groups

    with session_factory() as session:
        add_offer(
            session,
            retailer_id="aldi",
            external_sku="greek-vanilla",
            name="Greek Style Vanilla Yogurt 500g",
            price_cents=300,
            pack_quantity=500,
            pack_unit="g",
            category_path="Dairy, Eggs & Fridge > Yoghurt > Greek Yoghurt",
        )
        add_offer(
            session,
            retailer_id="coles",
            external_sku="greek-honey",
            name="Greek Style Honey Yoghurt 1kg",
            price_cents=600,
            pack_quantity=1,
            pack_unit="kg",
            category_path="Dairy, Eggs & Fridge > Yoghurt > Greek Yoghurt",
        )
        rebuild_groups(session)
        session.commit()

    body = seeded_client.get("/v1/groups/greek-yoghurt/prices").json()
    offers = {offer["public_id"]: offer for offer in body["offers"]}
    assert set(offers) >= {"aldi_greek-vanilla", "coles_greek-honey"}
    assert offers["aldi_greek-vanilla"]["variant"]["flavor"] == "vanilla"
    assert offers["coles_greek-honey"]["variant"]["flavor"] == "honey"
    assert body["group"]["slug"] == "greek-yoghurt"
    assert seeded_client.get("/v1/groups/vanilla-greek-yoghurt/prices").status_code == 404


def test_product_exposes_lifecycle_fields_and_sources_sweep(seeded_client, session_factory):
    from sqlalchemy import select

    from cheapchop.models import CatalogSweep, RetailerSku

    with session_factory() as session:
        sku = session.scalars(
            select(RetailerSku).where(RetailerSku.external_sku == "tom-500")
        ).one()
        sku.active = False
        sku.lifecycle_status = "withdrawn"
        sku.missing_sweeps = 2
        sku.removal_reason = "product_page_not_found"
        session.add(
            CatalogSweep(
                source_id="coles",
                scope_key="coles:browse:all",
                status="running",
                expected_pages=709,
                succeeded_pages=3,
                total_results=144,
            )
        )
        session.commit()

    response = seeded_client.get("/v1/products/coles_tom-500")
    assert response.status_code == 200
    body = response.json()
    assert body["active"] is False
    assert body["lifecycle_status"] == "withdrawn"
    assert body["missing_sweeps"] == 2
    assert body["removal_reason"] == "product_page_not_found"

    sources = seeded_client.get("/v1/sources").json()["sources"]
    coles = next(s for s in sources if s["source_id"] == "coles")
    assert coles["latest_sweep"] is not None
    assert coles["latest_sweep"]["status"] == "running"
    assert coles["latest_sweep"]["expected_pages"] == 709
    assert coles["latest_sweep"]["succeeded_pages"] == 3


def test_product_history_and_freshness_tiering(seeded_client, session_factory):
    from datetime import timedelta

    from sqlalchemy import select

    from cheapchop.catalogue.grouping import rebuild_groups
    from cheapchop.models import SourceHealth

    with session_factory() as session:
        health = session.get(SourceHealth, ("coles", "coles"))
        health.stale_after_minutes = 43200  # 30d catalogue window
        old = datetime.now(timezone.utc) - timedelta(hours=40)
        add_offer(
            session,
            retailer_id="coles",
            external_sku="mapped-old",
            name="Truss Tomatoes 500g Old",
            item_slug="truss-tomatoes",
            canonical_unit="kg",
            pack_quantity=0.5,
            pack_unit="kg",
            base_quantity=0.5,
            base_unit="kg",
            price_cents=380,
            observed_at=old,
            last_checked_at=old,
        )
        add_offer(
            session,
            retailer_id="coles",
            external_sku="catalogue-old",
            name="Catalogue Only Product 500g",
            price_cents=500,
            pack_quantity=500,
            pack_unit="g",
            observed_at=old,
            last_checked_at=old,
            category_path="Pantry > Cereal",
        )
        rebuild_groups(session)
        session.commit()

    mapped = seeded_client.get("/v1/products/coles_mapped-old").json()
    assert mapped["current"]["freshness_tier"] == "tracked"
    assert mapped["current"]["freshness"] == "stale"
    catalogue = seeded_client.get("/v1/products/coles_catalogue-old").json()
    assert catalogue["current"]["freshness_tier"] == "catalogue"
    assert catalogue["current"]["freshness"] == "fresh"

    history = seeded_client.get(
        "/v1/products/coles_tom-500/history", params={"days": 180}
    )
    assert history.status_code == 200
    body = history.json()
    assert body["product"]["public_id"] == "coles_tom-500"
    assert len(body["points"]) == 1
    assert body["points"][0]["price_cents"] == 390
    assert body["points"][0]["unit_price_cents"] == 780.0
    assert body["points"][0]["base_unit"] == "kg"

    missing = seeded_client.get("/v1/products/coles_missing/history")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"
    groups = seeded_client.get("/v1/groups").json()
    assert groups["categories"] and groups["categories"][0]["count"] >= 1


def test_groups_collapse_units_api_and_detail_variants(client, session_factory):
    from .helpers import ensure_group, link_group

    now = datetime.now(timezone.utc)
    with session_factory() as session:
        for slug, name, category, count, source in (
            ("bread", "Bread", "bakery", 1, "curated"),
            ("bread-kg", "Bread (kg)", "bakery", 2, "auto"),
            ("bread-each", "Bread (each)", "bakery", 2, "auto"),
            ("milk", "Milk", "dairy", 1, "curated"),
        ):
            group = ensure_group(session, slug, name=name, category=category)
            group.source = source
            session.commit()
            for index in range(count):
                sku, _ = add_offer(
                    session,
                    retailer_id="coles" if index % 2 == 0 else "aldi",
                    external_sku=f"{slug}-{index}",
                    name=f"{name} Offer {index}",
                    price_cents=300 + index * 10,
                    observed_at=now,
                    last_checked_at=now,
                )
                link_group(session, group, sku, confidence=Decimal("0.80"))
        session.commit()

    default = client.get("/v1/groups").json()
    assert default["total"] == 4
    assert {g["slug"] for g in default["groups"]} == {
        "bread",
        "bread-kg",
        "bread-each",
        "milk",
    }
    assert default["summary"]["listed_groups"] == 4
    assert default["groups"][0]["unit_variants"] == []

    collapsed = client.get("/v1/groups", params={"collapse_units": "true"}).json()
    assert collapsed["total"] == 2
    assert [g["slug"] for g in collapsed["groups"]] == ["bread", "milk"]
    assert collapsed["count"] == 2
    assert collapsed["summary"] == {
        "listed_groups": 2,
        "comparable_groups": 2,
        "comparable_offers": 6,
    }
    assert collapsed["categories"] == [
        {"category": "bakery", "count": 1},
        {"category": "dairy", "count": 1},
    ]
    bread = collapsed["groups"][0]
    assert [v["slug"] for v in bread["unit_variants"]] == [
        "bread",
        "bread-kg",
        "bread-each",
    ]
    assert set(bread["unit_variants"][0]) == {
        "slug",
        "name",
        "default_unit",
        "comparable_offer_count",
        "member_count",
    }

    filtered = client.get(
        "/v1/groups",
        params={"collapse_units": "true", "category": "bakery"},
    ).json()
    assert filtered["total"] == 1
    assert [g["slug"] for g in filtered["groups"]] == ["bread"]

    searched = client.get(
        "/v1/groups", params={"collapse_units": "true", "q": "bread"}
    ).json()
    assert searched["total"] == 1
    assert [g["slug"] for g in searched["groups"]] == ["bread"]
    assert len(searched["groups"][0]["unit_variants"]) == 3
    assert searched["summary"] == collapsed["summary"]

    # Cache entries are separate from the uncollapsed default view.
    again_default = client.get("/v1/groups").json()
    assert again_default["total"] == 4

    base_prices = client.get("/v1/groups/bread/prices").json()
    assert [v["slug"] for v in base_prices["group"]["unit_variants"]] == [
        "bread",
        "bread-kg",
        "bread-each",
    ]
    suffix_prices = client.get("/v1/groups/bread-each/prices").json()
    assert suffix_prices["group"]["slug"] == "bread-each"
    assert [v["slug"] for v in suffix_prices["group"]["unit_variants"]] == [
        "bread",
        "bread-kg",
        "bread-each",
    ]


def test_sources_reports_inventory_coverage_and_tiers(seeded_client, session_factory):
    now = datetime.now(timezone.utc)
    with session_factory() as session:
        add_offer(
            session,
            retailer_id="coles",
            external_sku="unmapped-catalogue-row",
            name="Unmapped Catalogue Item 1 Each",
            price_cents=100,
            observed_at=now,
            last_checked_at=now,
        )
        session.commit()

    response = seeded_client.get("/v1/sources")
    assert response.status_code == 200
    body = response.json()
    inventory = body["inventory"]
    assert inventory["total"] == 5
    assert inventory["fresh"] == 4
    tiers = inventory["by_tier"]
    assert tiers["tracked"] == {"total": 4, "fresh": 3}
    assert tiers["catalogue"] == {"total": 1, "fresh": 1}
    assert tiers["manual"] == {"total": 0, "fresh": 0}

    rows = {(r["source_id"], r["retailer_id"]): r for r in body["sources"]}
    coles = rows[("coles", "coles")]["inventory"]
    assert coles["total"] == 2
    assert coles["fresh"] == 2
    assert coles["by_tier"]["tracked"] == {"total": 1, "fresh": 1}
    assert coles["by_tier"]["catalogue"] == {"total": 1, "fresh": 1}
    assert rows[("manual", "iga")]["inventory"]["total"] == 1
    assert rows[("manual", "iga")]["inventory"]["fresh"] == 1


def test_groups_snapshot_hot_swaps_when_version_changes(
    session_factory, tmp_path
):
    import time

    from cheapchop.catalogue.grouping import rebuild_groups
    from cheapchop.catalogue.serving import write_groups_snapshot

    settings = Settings(
        raw_data_dir=tmp_path / "raw",
        config_dir=tmp_path / "config",
        read_cache_dir=tmp_path / "cache",
        read_cache_ttl_seconds=0.15,
    )
    app = create_app(settings=settings, session_factory=session_factory)
    now = datetime.now(timezone.utc)
    with TestClient(app) as client:
        with session_factory() as session:
            add_offer(
                session,
                retailer_id="coles",
                external_sku="alpha-1",
                name="Alpha Apples 1kg",
                item_slug="alpha-apples",
                canonical_unit="kg",
                base_quantity=1,
                base_unit="kg",
                pack_quantity=1,
                pack_unit="kg",
                price_cents=200,
                observed_at=now,
                last_checked_at=now,
            )
            rebuild_groups(session)
            session.commit()
        first = client.get("/v1/groups", params={"limit": 10})
        assert first.status_code == 200
        assert [g["slug"] for g in first.json()["groups"]] == ["alpha-apples"]

        with session_factory() as session:
            add_offer(
                session,
                retailer_id="coles",
                external_sku="beta-1",
                name="Beta Beans 1kg",
                item_slug="beta-beans",
                canonical_unit="kg",
                base_quantity=1,
                base_unit="kg",
                pack_quantity=1,
                pack_unit="kg",
                price_cents=300,
                observed_at=now,
                last_checked_at=now,
            )
            rebuild_groups(session)
            session.commit()

        # The worker publishes a new snapshot generation; the API hot-swaps it.
        write_groups_snapshot(
            tmp_path / "cache",
            settings=settings,
            session_factory=session_factory,
        )
        deadline = time.time() + 3
        slugs = []
        while time.time() < deadline:
            slugs = [
                g["slug"]
                for g in client.get("/v1/groups", params={"limit": 10}).json()["groups"]
            ]
            if "beta-beans" in slugs:
                break
            time.sleep(0.05)
        assert slugs == ["alpha-apples", "beta-beans"]


def test_thumbnail_image_url_resizes_iga_cdn_uploads():
    from cheapchop.api.app import _thumbnail_image_url

    original = (
        "https://cdn.metcash.media/image/upload/"
        "w_1500,h_1500,c_pad,b_auto/igashop/images/457252.jpg"
    )
    assert _thumbnail_image_url(original) == (
        "https://cdn.metcash.media/image/upload/"
        "w_300,h_300,c_pad,b_auto/igashop/images/457252.jpg"
    )
    assert "w_300,h_300" in _thumbnail_image_url(
        original.replace("cdn.metcash.media", "res.cloudinary.com/projectmerlin")
    )
    assert _thumbnail_image_url("https://img.test/mango.jpg") == "https://img.test/mango.jpg"
    assert _thumbnail_image_url(None) is None


def test_persisted_read_cache_survives_app_restart(session_factory, tmp_path):
    from cheapchop.catalogue.grouping import rebuild_groups

    now = datetime.now(timezone.utc)
    cache_dir = tmp_path / "cache"
    settings = Settings(
        raw_data_dir=tmp_path / "raw",
        config_dir=tmp_path / "config",
        read_cache_dir=cache_dir,
        read_cache_ttl_seconds=300,
    )
    with session_factory() as session:
        add_offer(
            session,
            retailer_id="coles",
            external_sku="alpha-1",
            name="Alpha Apples 1kg",
            item_slug="alpha-apples",
            canonical_unit="kg",
            base_quantity=1,
            base_unit="kg",
            pack_quantity=1,
            pack_unit="kg",
            price_cents=200,
            observed_at=now,
            last_checked_at=now,
            image_url=(
                "https://cdn.metcash.media/image/upload/"
                "w_1500,h_1500,c_pad,b_auto/igashop/images/1.jpg"
            ),
        )
        rebuild_groups(session)
        session.commit()
    params = {"limit": 60, "collapse_units": "true"}
    first_app = create_app(settings=settings, session_factory=session_factory)
    with TestClient(first_app) as client:
        first = client.get("/v1/groups", params=params)
        assert first.status_code == 200
        assert [g["slug"] for g in first.json()["groups"]] == ["alpha-apples"]
        assert "w_300,h_300" in first.json()["groups"][0]["cheapest"]["image_url"]
    assert (cache_dir / "groups-serving.v1.json").is_file()

    with session_factory() as session:
        add_offer(
            session,
            retailer_id="coles",
            external_sku="beta-1",
            name="Beta Beans 1kg",
            item_slug="beta-beans",
            canonical_unit="kg",
            base_quantity=1,
            base_unit="kg",
            pack_quantity=1,
            pack_unit="kg",
            price_cents=300,
            observed_at=now,
            last_checked_at=now,
        )
        rebuild_groups(session)
        session.commit()

    second_app = create_app(settings=settings, session_factory=session_factory)
    with TestClient(second_app) as client:
        # Persisted cache is still within TTL, so the first response after
        # restart is served from disk rather than waiting on the database.
        second = client.get("/v1/groups", params=params)
        assert second.status_code == 200
        assert [g["slug"] for g in second.json()["groups"]] == ["alpha-apples"]


def test_groups_snapshot_materialization_persists_versioned_cards_and_member_search(
    session_factory, tmp_path
):
    import json

    from cheapchop.catalogue.grouping import rebuild_groups

    now = datetime.now(timezone.utc)
    cache_dir = tmp_path / "cache"
    settings = Settings(
        raw_data_dir=tmp_path / "raw",
        config_dir=tmp_path / "config",
        read_cache_dir=cache_dir,
        read_cache_ttl_seconds=300,
    )
    with session_factory() as session:
        add_offer(
            session,
            retailer_id="coles",
            external_sku="alpha-1",
            name="Alpha Apples 1kg",
            item_slug="alpha-apples",
            canonical_unit="kg",
            base_quantity=1,
            base_unit="kg",
            pack_quantity=1,
            pack_unit="kg",
            price_cents=200,
            observed_at=now,
            last_checked_at=now,
        )
        add_offer(
            session,
            retailer_id="aldi",
            external_sku="alpha-2",
            name="Alpha Apples 2kg",
            item_slug="alpha-apples",
            canonical_unit="kg",
            base_quantity=2,
            base_unit="kg",
            pack_quantity=2,
            pack_unit="kg",
            price_cents=350,
            observed_at=now,
            last_checked_at=now,
        )
        rebuild_groups(session)
        session.commit()
    app = create_app(settings=settings, session_factory=session_factory)
    with TestClient(app) as client:
        response = client.get("/v1/groups", params={"q": "apples", "limit": 10})
        assert response.status_code == 200
        body = response.json()
        assert [g["slug"] for g in body["groups"]] == ["alpha-apples"]
        assert body["groups"][0]["offer_count"] == 2
        assert body["groups"][0]["cheapest"]["public_id"] == "aldi_alpha-2"
    snapshot_file = cache_dir / "groups-serving.v1.json"
    assert snapshot_file.is_file()
    snapshot = json.loads(snapshot_file.read_text())
    assert snapshot["version"]
    row = next(r for r in snapshot["rows"] if r["slug"] == "alpha-apples")
    assert "alpha apples" in row["member_texts"][0]
    assert row["card"]["offer_count"] == 2
    assert row["card"]["cheapest"]["public_id"] == "aldi_alpha-2"


def test_stale_persisted_cache_refreshes_after_restart(session_factory, tmp_path):
    import os
    import time

    from cheapchop.catalogue.grouping import rebuild_groups

    now = datetime.now(timezone.utc)
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    groups_file = cache_dir / "groups-serving.v1.json"
    groups_file.write_bytes(b'{"old":true}')
    old = time.time() - 3600
    os.utime(groups_file, (old, old))
    with session_factory() as session:
        add_offer(
            session,
            retailer_id="coles",
            external_sku="warm-1",
            name="Warm Apples 1kg",
            item_slug="warm-apples",
            canonical_unit="kg",
            base_quantity=1,
            base_unit="kg",
            pack_quantity=1,
            pack_unit="kg",
            price_cents=200,
            observed_at=now,
            last_checked_at=now,
        )
        rebuild_groups(session)
        session.commit()
    settings = Settings(
        raw_data_dir=tmp_path / "raw",
        config_dir=tmp_path / "config",
        read_cache_dir=cache_dir,
        read_cache_warmer=True,
    )
    app = create_app(settings=settings, session_factory=session_factory)
    with TestClient(app) as client:
        deadline = time.time() + 5
        content = b""
        while time.time() < deadline:
            content = groups_file.read_bytes()
            if b"warm-apples" in content:
                break
            time.sleep(0.05)
        assert b"warm-apples" in content
        response = client.get("/v1/groups", params={"limit": 60, "collapse_units": "true"})
        assert response.status_code == 200
        assert [g["slug"] for g in response.json()["groups"]] == ["warm-apples"]

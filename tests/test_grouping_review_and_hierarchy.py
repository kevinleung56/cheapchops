from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from cheapchop.api.app import create_app
from cheapchop.catalogue.grouping import audit_groups, rebuild_groups, review_grouping
from cheapchop.catalogue.serving import build_groups_snapshot, build_hierarchy_from_snapshot
from cheapchop.models import ProductGroup, ProductGroupMembership
from cheapchop.settings import Settings

from .helpers import add_offer, ensure_group, link_group


def test_audit_groups_includes_curated_counts_largest_groups_and_ungrouped(session):
    group = ensure_group(session, "greek-yoghurt", name="Greek Yoghurt", category="dairy", default_unit="each")
    group.source = "curated"
    curated_sku, _ = add_offer(
        session,
        retailer_id="coles",
        external_sku="yog-curated",
        name="Greek Style Natural Yogurt 1kg",
        price_cents=500,
        pack_quantity=1,
        pack_unit="kg",
        category_path="Dairy, Eggs & Fridge > Yogurt",
    )
    link_group(session, group, curated_sku, confidence=Decimal("1.0"))
    membership = session.query(ProductGroupMembership).filter_by(
        group_id=group.id, retailer_sku_id=curated_sku.id
    ).one()
    membership.source = "curated"
    low_sku, _ = add_offer(
        session,
        retailer_id="aldi",
        external_sku="yog-low",
        name="Yogurt Drink 1L",
        price_cents=300,
        pack_quantity=1,
        pack_unit="L",
        category_path="Dairy > Yogurt",
    )
    link_group(session, group, low_sku, confidence=Decimal("0.5"))
    add_offer(
        session,
        retailer_id="iga",
        external_sku="loose-item",
        name="Mystery Item 1 Each",
        price_cents=100,
        pack_quantity=1,
        pack_unit="each",
    )
    session.commit()

    report = audit_groups(session)
    assert report["curated_groups"] == 1
    assert report["curated_memberships"] == 1
    assert report["comparable_memberships"] >= 1
    assert report["largest_groups"][0]["slug"] == "greek-yoghurt"
    assert report["ungrouped_by_retailer"].get("iga", 0) >= 1
    assert report["low_confidence_memberships"] >= 1


def test_review_grouping_lists_correction_candidates(session):
    group_a = ensure_group(session, "candidate-a", default_unit="each")
    group_b = ensure_group(session, "candidate-b", default_unit="each")
    low, _ = add_offer(
        session,
        retailer_id="coles",
        external_sku="low-1",
        name="Low Confidence Thing 100g",
        price_cents=250,
        pack_quantity=100,
        pack_unit="g",
    )
    link_group(session, group_a, low, confidence=Decimal("0.5"))
    multi, _ = add_offer(
        session,
        retailer_id="aldi",
        external_sku="multi-1",
        name="Multi Group Thing 1 Each",
        price_cents=150,
        pack_quantity=1,
        pack_unit="each",
    )
    link_group(session, group_a, multi, confidence=Decimal("0.9"))
    link_group(session, group_b, multi, confidence=Decimal("0.9"))
    add_offer(
        session,
        retailer_id="iga",
        external_sku="ungrouped-1",
        name="Ungrouped Thing 1 Each",
        price_cents=99,
        pack_quantity=1,
        pack_unit="each",
    )
    session.commit()

    review = review_grouping(session, limit=10)
    assert any(item["public_id"] == "coles_low-1" for item in review["low_confidence"])
    assert review["low_confidence"][0]["group_slug"] == "candidate-a"
    multi_entry = next(item for item in review["multiple_groups"] if item["public_id"] == "aldi_multi-1")
    assert multi_entry["groups"] == ["candidate-a", "candidate-b"]
    assert review["ungrouped_count"] >= 1
    assert any(item["public_id"] == "iga_ungrouped-1" for item in review["ungrouped_sample"])


def test_groups_review_cli_json(session, monkeypatch, tmp_path):
    from typer.testing import CliRunner

    from cheapchop.cli import app
    from .conftest import TEST_DATABASE_URL

    monkeypatch.setenv("CHEAPCHOP_DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("CHEAPCHOP_RAW_DATA_DIR", str(tmp_path / "raw"))
    group = ensure_group(session, "cli-review", default_unit="each")
    sku, _ = add_offer(
        session,
        retailer_id="coles",
        external_sku="cli-low",
        name="Low Candidate 1 Each",
        price_cents=100,
        pack_quantity=1,
        pack_unit="each",
    )
    link_group(session, group, sku, confidence=Decimal("0.5"))
    session.commit()
    result = CliRunner().invoke(app, ["groups", "review", "--json"])
    assert result.exit_code == 0, result.output
    import json

    payload = json.loads(result.output)
    assert payload["low_confidence"][0]["public_id"] == "coles_cli-low"


def test_hierarchy_from_snapshot_and_api(session_factory, tmp_path):
    with session_factory() as session:
        for sku, retailer, name, slug, cat in [
            ("h-prod-1", "coles", "Mangoes 1kg", "mangoes", "produce"),
            ("h-prod-2", "aldi", "Mangoes 1kg", "mangoes", "produce"),
            ("h-dairy-1", "coles", "Milk 2L", "full-cream-milk", "dairy"),
            ("h-dairy-2", "aldi", "Milk 2L", "full-cream-milk", "dairy"),
        ]:
            group = ensure_group(session, slug, category=cat, default_unit="kg" if cat == "produce" else "L")
            sku_obj, _ = add_offer(
                session,
                retailer_id=retailer,
                external_sku=sku,
                name=name,
                price_cents=300,
                pack_quantity=1,
                pack_unit="kg" if cat == "produce" else "L",
            )
            link_group(session, group, sku_obj, confidence=Decimal("1.0"))
        session.commit()
        snapshot = build_groups_snapshot(session, settings=Settings(config_dir=tmp_path / "config"))
        hierarchy = build_hierarchy_from_snapshot(snapshot)
        labels = {section["category"]: section["label"] for section in hierarchy["categories"]}
        assert labels.get("produce") == "Produce"
        assert labels.get("dairy") == "Dairy"
        slugs = {g["slug"] for sec in hierarchy["categories"] for g in sec["groups"]}
        assert {"mangoes", "full-cream-milk"} <= slugs

    settings = Settings(raw_data_dir=tmp_path / "raw", config_dir=tmp_path / "config")
    app = create_app(settings=settings, session_factory=session_factory)
    with TestClient(app) as client:
        assert client.get("/v1/groups").status_code == 200
        response = client.get("/v1/groups/hierarchy")
        assert response.status_code == 200
        payload = response.json()
        assert payload["total_groups"] >= 2
        assert any(sec["category"] == "produce" for sec in payload["categories"])

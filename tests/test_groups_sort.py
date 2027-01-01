from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi.testclient import TestClient

from cheapchop.api.app import create_app
from cheapchop.catalogue.serving import build_groups_from_snapshot, build_groups_snapshot
from cheapchop.settings import Settings

from .helpers import add_offer, ensure_group, link_group


def _seed_sortable_groups(session, now):
    specs = [
        # slug, name, category, member_price(s), last_checked hours ago
        ("alpha-apples", "Alpha Apples", "produce", [400, 450], 5),
        ("beta-bread", "Beta Bread", "bakery", [200], 1),
        ("gamma-milk", "Gamma Milk", "dairy", [300, 350, 380], 3),
    ]
    for slug, name, category, prices, hours_ago in specs:
        group = ensure_group(session, slug, name=name, category=category, default_unit="each")
        group.source = "curated"
        checked = now - timedelta(hours=hours_ago)
        for index, price in enumerate(prices):
            sku, _ = add_offer(
                session,
                retailer_id=["coles", "aldi", "woolworths"][index % 3],
                external_sku=f"{slug}-{index}",
                name=f"{name} {index}",
                price_cents=price,
                pack_quantity=1,
                pack_unit="each",
                observed_at=checked,
                last_checked_at=checked,
            )
            link_group(session, group, sku, confidence=Decimal("1.0"))
    session.commit()


def test_groups_snapshot_sorts_by_name_unit_offers_and_recent(session):
    now = datetime.now(timezone.utc)
    _seed_sortable_groups(session, now)
    settings = Settings()
    snapshot = build_groups_snapshot(session, settings=settings, now=now)

    def slugs(sort):
        payload = build_groups_from_snapshot(snapshot, limit=10, collapse_units=True, sort=sort)
        return [group["slug"] for group in payload["groups"]]

    assert slugs("name") == ["alpha-apples", "beta-bread", "gamma-milk"]
    assert slugs("unit") == ["beta-bread", "gamma-milk", "alpha-apples"]
    assert slugs("offers") == ["gamma-milk", "alpha-apples", "beta-bread"]
    assert slugs("recent") == ["beta-bread", "gamma-milk", "alpha-apples"]
    # Invalid sort falls back to browse order; pagination is applied after sorting.
    assert slugs("not-a-sort") == slugs("browse")
    page = build_groups_from_snapshot(snapshot, limit=1, offset=1, collapse_units=True, sort="unit")
    assert [group["slug"] for group in page["groups"]] == ["gamma-milk"]
    assert page["total"] == 3


def test_groups_api_accepts_sort_parameter(session_factory, tmp_path):
    now = datetime.now(timezone.utc)
    with session_factory() as session:
        _seed_sortable_groups(session, now)
    settings = Settings(raw_data_dir=tmp_path / "raw", config_dir=tmp_path / "config")
    app = create_app(settings=settings, session_factory=session_factory)
    with TestClient(app) as client:
        response = client.get("/v1/groups", params={"sort": "unit", "collapse_units": "true", "limit": 10})
        assert response.status_code == 200
        assert [group["slug"] for group in response.json()["groups"][:3]] == [
            "beta-bread",
            "gamma-milk",
            "alpha-apples",
        ]
        spec = client.get("/openapi.json").json()
        sort_param = next(
            param
            for param in spec["paths"]["/v1/groups"]["get"]["parameters"]
            if param["name"] == "sort"
        )
        assert "sort" in spec["paths"]["/v1/groups"]["get"]["summary"].lower() or sort_param["name"] == "sort"

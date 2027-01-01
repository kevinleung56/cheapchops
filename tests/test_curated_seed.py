from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select

from cheapchop.catalogue.seed import load_seed
from cheapchop.models import (
    ProductGroup,
    ProductGroupMembership,
    RetailerSku,
)

SEED = Path(__file__).resolve().parents[1] / "config" / "seed" / "curated_groups.yml"


def test_load_seed_creates_curated_groups_and_bootstraps_skus(session):
    summary = load_seed(session, SEED)
    assert summary.retailers == 4
    assert summary.locations == 4
    assert summary.groups == 12
    assert summary.memberships == 15

    groups = session.scalars(
        select(ProductGroup).where(ProductGroup.source == "curated")
    ).all()
    assert len(groups) == 12

    group = session.scalars(
        select(ProductGroup).where(ProductGroup.slug == "baby-cos-lettuce")
    ).one()
    assert group.name == "Baby cos lettuce hearts"
    assert group.category == "produce"
    assert group.default_unit == "each"

    memberships = session.scalars(
        select(ProductGroupMembership).where(
            ProductGroupMembership.group_id == group.id
        )
    ).all()
    assert len(memberships) == 1
    membership = memberships[0]
    assert membership.source == "curated"
    assert membership.confidence == 1
    assert float(membership.base_quantity) == 2.0
    assert membership.base_unit == "each"

    sku = session.get(RetailerSku, membership.retailer_sku_id)
    assert sku is not None
    assert sku.retailer_id == "coles"
    assert sku.external_sku == "4646485"
    assert sku.name == "Lettuce Cos Baby Hearts"
    assert sku.brand == "Coles"
    assert sku.attributes.get("curated_seed") is True


def test_load_seed_is_idempotent(session):
    first = load_seed(session, SEED)
    second = load_seed(session, SEED)
    assert first == second
    assert len(session.scalars(select(ProductGroup)).all()) == 12
    assert len(session.scalars(select(ProductGroupMembership)).all()) == 15
    assert len(session.scalars(select(RetailerSku)).all()) == 15


def test_load_seed_rejects_unit_mismatch(session, tmp_path):
    bad = tmp_path / "bad.yml"
    bad.write_text(
        """
retailers:
  - id: coles
    name: Coles
groups:
  - slug: test-group
    name: Test group
    category: produce
    default_unit: kg
    memberships:
      - retailer: coles
        sku: '1'
        base_quantity: 1
        base_unit: each
        name: Test Product
"""
    )
    with pytest.raises(ValueError, match="base_unit must be 'kg'"):
        load_seed(session, bad)
    assert session.scalars(select(ProductGroup)).all() == []

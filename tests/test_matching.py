from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from cheapchop.catalogue.matching import list_matches, upsert_match
from cheapchop.catalogue.seed import load_seed
from cheapchop.models import SkuMatch
from cheapchop.timeutil import utcnow

from .helpers import add_offer


def test_upsert_match_creates_updates_and_clears_suspension(session, tmp_path):
    seed_path = tmp_path / "seed.yml"
    seed_path.write_text(
        """
retailers:
  - id: coles
    name: Coles
items:
  - slug: mangoes
    name: Mangoes
    category: produce
    default_unit: each
    search_terms: [mango]
"""
    )
    load_seed(session, seed_path)
    sku, _ = add_offer(
        session,
        retailer_id="coles",
        external_sku="409499",
        name="Mangoes",
        item_slug=None,
        price_cents=250,
        pack_quantity=1,
        pack_unit="each",
    )
    # add_offer committed; link manually
    match = upsert_match(
        session,
        item_slug="mangoes",
        retailer_id="coles",
        external_sku="409499",
        base_quantity=Decimal("1"),
        base_unit="each",
        notes="first mapping",
    )
    assert match.active is True
    assert match.match_source == "manual"
    assert len(list_matches(session, "mangoes")) == 1

    # Simulate a pack-size suspension, then confirm a new conversion.
    stored = session.scalars(select(SkuMatch).where(SkuMatch.id == match.id)).one()
    stored.active = False
    stored.suspended_reason = "pack_size_changed"
    stored.suspended_at = utcnow()
    session.commit()
    updated = upsert_match(
        session,
        item_slug="mangoes",
        retailer_id="coles",
        external_sku="409499",
        base_quantity=Decimal("2"),
        base_unit="each",
        notes="confirmed 2-pack",
    )
    assert updated.id == match.id
    assert updated.active is True
    assert updated.suspended_reason is None
    assert updated.base_quantity == Decimal("2")
    assert updated.notes == "confirmed 2-pack"


def test_upsert_match_rejects_wrong_base_unit_or_unknown_targets(session, tmp_path):
    seed_path = tmp_path / "seed.yml"
    seed_path.write_text(
        """
retailers:
  - id: coles
    name: Coles
items:
  - slug: mangoes
    name: Mangoes
    category: produce
    default_unit: each
    search_terms: [mango]
"""
    )
    load_seed(session, seed_path)
    add_offer(
        session,
        retailer_id="coles",
        external_sku="409499",
        name="Mangoes",
        item_slug=None,
        price_cents=250,
        pack_quantity=1,
        pack_unit="each",
    )
    with pytest.raises(ValueError, match="base unit"):
        upsert_match(
            session,
            item_slug="mangoes",
            retailer_id="coles",
            external_sku="409499",
            base_quantity=Decimal("1"),
            base_unit="kg",
            notes=None,
        )
    with pytest.raises(ValueError, match="item not found"):
        upsert_match(
            session,
            item_slug="nope",
            retailer_id="coles",
            external_sku="409499",
            base_quantity=Decimal("1"),
            base_unit="each",
            notes=None,
        )
    with pytest.raises(ValueError, match="sku not found"):
        upsert_match(
            session,
            item_slug="mangoes",
            retailer_id="coles",
            external_sku="missing",
            base_quantity=Decimal("1"),
            base_unit="each",
            notes=None,
        )

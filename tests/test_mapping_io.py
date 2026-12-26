from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from sqlalchemy import func, select

from cheapchop.catalogue.mapping_io import (
    export_mappings,
    import_mappings,
    write_mappings,
)
from cheapchop.catalogue.matching import upsert_match
from cheapchop.catalogue.seed import load_seed
from cheapchop.models import CurrentPrice, RetailerSku, SkuMatch

from .helpers import add_offer

SEED = Path(__file__).resolve().parents[1] / "config" / "seed" / "canonical_items.yml"


def seed_db(session):
    load_seed(session, SEED)


def test_export_writes_active_mappings_with_bootstrap_metadata(session, tmp_path):
    seed_db(session)
    add_offer(
        session,
        retailer_id="coles",
        external_sku="409499",
        name="Kensington Pride Mangoes Medium",
        item_slug=None,
        price_cents=250,
        pack_quantity=1,
        pack_unit="each",
        size_text="1 Each",
        product_url="https://www.coles.com.au/product/mangoes-409499",
        observed_at=datetime(2026, 12, 26, 2, tzinfo=timezone.utc),
    )
    upsert_match(
        session,
        item_slug="mangoes",
        retailer_id="coles",
        external_sku="409499",
        base_quantity=Decimal("1"),
        base_unit="each",
        notes="confirmed single mango",
        match_source="import",
    )
    # Suspended mappings are not exported as confirmed.
    sku, _ = add_offer(
        session,
        retailer_id="aldi",
        external_sku="000000000000380117",
        name="Kensington Pride Mango Each",
        item_slug=None,
        price_cents=199,
        pack_quantity=1,
        pack_unit="each",
        product_url="https://www.aldi.com.au/product/mango-000000000000380117",
    )
    suspended = upsert_match(
        session,
        item_slug="mangoes",
        retailer_id="aldi",
        external_sku="000000000000380117",
        base_quantity=Decimal("1"),
        base_unit="each",
        notes="old mapping",
    )
    suspended.active = False
    suspended.suspended_reason = "pack_size_changed"
    session.commit()
    assert sku.id is not None

    entries = export_mappings(session)
    assert len(entries) == 1
    entry = entries[0]
    assert entry == {
        "item": "mangoes",
        "retailer": "coles",
        "sku": "409499",
        "base_quantity": 1,
        "base_unit": "each",
        "match_source": "import",
        "notes": "confirmed single mango",
        "name": "Kensington Pride Mangoes Medium",
        "size_text": "1 Each",
        "pack_quantity": 1,
        "pack_unit": "each",
        "product_url": "https://www.coles.com.au/product/mangoes-409499",
    }

    path = tmp_path / "mappings.yml"
    written = write_mappings(session, path)
    assert written == entries
    text = path.read_text()
    assert text.startswith("# Confirmed SKU mappings.")
    payload = yaml.safe_load(text)
    assert payload["mappings"] == entries


def test_import_bootstraps_skus_and_matches_on_fresh_database(session, tmp_path):
    seed_db(session)
    path = tmp_path / "mappings.yml"
    path.write_text(
        """
mappings:
  - item: mangoes
    retailer: aldi
    sku: "000000000000380117"
    base_quantity: 1
    base_unit: each
    notes: one mango
    name: Kensington Pride Mango Each
    size_text: 1 Each
    pack_quantity: 1
    pack_unit: each
    product_url: https://www.aldi.com.au/product/kensington-pride-mango-each-000000000000380117
  - item: truss-tomatoes
    retailer: aldi
    sku: "000000000000380083"
    base_quantity: 0.5
    base_unit: kg
    name: Gourmet Tomatoes 500g
    pack_quantity: 0.5
    pack_unit: kg
    product_url: https://www.aldi.com.au/product/gourmet-tomatoes-500g-000000000000380083
"""
    )

    summary = import_mappings(session, path)
    assert (summary.total, summary.created, summary.updated) == (2, 2, 0)

    skus = {sku.external_sku: sku for sku in session.scalars(select(RetailerSku)).all()}
    assert set(skus) == {"000000000000380117", "000000000000380083"}
    assert skus["000000000000380117"].name == "Kensington Pride Mango Each"
    assert skus["000000000000380117"].pack_quantity == Decimal("1.0000")
    assert skus["000000000000380083"].pack_quantity == Decimal("0.5000")
    assert skus["000000000000380083"].product_url.endswith("000000000000380083")
    assert (skus["000000000000380117"].attributes or {}).get("mapping_import") is True

    matches = session.scalars(select(SkuMatch).order_by(SkuMatch.base_unit)).all()
    assert len(matches) == 2
    assert {m.base_unit for m in matches} == {"each", "kg"}
    assert all(m.active for m in matches)
    assert next(m for m in matches if m.base_unit == "kg").base_quantity == Decimal("0.5")
    # Importing mappings never fabricates price observations.
    assert session.scalar(select(func.count()).select_from(CurrentPrice)) == 0

    # Re-import is idempotent and reports updates rather than duplicates.
    again = import_mappings(session, path)
    assert (again.total, again.created, again.updated) == (2, 0, 2)
    assert session.scalar(select(func.count()).select_from(SkuMatch)) == 2
    assert session.scalar(select(func.count()).select_from(RetailerSku)) == 2

    exported = export_mappings(session)
    assert [entry["sku"] for entry in exported] == [
        "000000000000380117",
        "000000000000380083",
    ]
    tomato = next(entry for entry in exported if entry["item"] == "truss-tomatoes")
    assert tomato["base_quantity"] == 0.5
    assert tomato["base_unit"] == "kg"


def test_import_does_not_overwrite_existing_ingested_sku_metadata(session, tmp_path):
    seed_db(session)
    add_offer(
        session,
        retailer_id="aldi",
        external_sku="000000000000380117",
        name="Ingested Mango Name",
        item_slug=None,
        price_cents=199,
        pack_quantity=1,
        pack_unit="each",
        size_text="1 Each",
        product_url="https://www.aldi.com.au/product/ingested-000000000000380117",
    )
    path = tmp_path / "mappings.yml"
    path.write_text(
        """
mappings:
  - item: mangoes
    retailer: aldi
    sku: "000000000000380117"
    base_quantity: 1
    base_unit: each
    name: Import File Name
    size_text: 999 Each
    pack_quantity: 9
    pack_unit: each
    product_url: https://example.invalid/other
"""
    )
    summary = import_mappings(session, path)
    assert (summary.created, summary.updated) == (1, 0)
    sku = session.scalars(select(RetailerSku)).one()
    assert sku.name == "Ingested Mango Name"
    assert sku.size_text == "1 Each"
    assert sku.pack_quantity == Decimal("1.0000")
    assert sku.product_url == "https://www.aldi.com.au/product/ingested-000000000000380117"

    # A second import updates the existing mapping, activating it.
    summary2 = import_mappings(session, path)
    assert (summary2.created, summary2.updated) == (0, 1)


def test_import_is_atomic_when_any_row_is_invalid(session, tmp_path):
    seed_db(session)
    path = tmp_path / "mappings.yml"
    path.write_text(
        """
mappings:
  - item: mangoes
    retailer: aldi
    sku: "000000000000380117"
    base_quantity: 1
    base_unit: each
    name: Kensington Pride Mango Each
  - item: mangoes
    retailer: aldi
    sku: "000000000000380117"
    base_quantity: 3
    base_unit: kg
    name: Wrong unit
"""
    )
    with pytest.raises(ValueError, match="base unit"):
        import_mappings(session, path)
    assert session.scalar(select(func.count()).select_from(SkuMatch)) == 0
    assert session.scalar(select(func.count()).select_from(RetailerSku)) == 0


def test_import_validation_errors(session, tmp_path):
    seed_db(session)
    bad_top = tmp_path / "bad_top.yml"
    bad_top.write_text("- just\n- a list\n")
    with pytest.raises(ValueError, match="must be a mapping"):
        import_mappings(session, bad_top)

    missing_name = tmp_path / "missing_name.yml"
    missing_name.write_text(
        """
mappings:
  - item: mangoes
    retailer: aldi
    sku: "missing-sku"
    base_quantity: 1
    base_unit: each
"""
    )
    with pytest.raises(ValueError, match="include `name`"):
        import_mappings(session, missing_name)
    assert session.scalar(select(func.count()).select_from(RetailerSku)) == 0

    missing_field = tmp_path / "missing_field.yml"
    missing_field.write_text(
        """
mappings:
  - item: mangoes
    retailer: aldi
    base_quantity: 1
    base_unit: each
"""
    )
    with pytest.raises(ValueError, match="missing required field 'sku'"):
        import_mappings(session, missing_field)

    unknown_targets = tmp_path / "unknown_targets.yml"
    unknown_targets.write_text(
        """
mappings:
  - item: not-an-item
    retailer: aldi
    sku: "000000000000380117"
    base_quantity: 1
    base_unit: each
    name: Something
  - item: mangoes
    retailer: not-a-retailer
    sku: "000000000000380117"
    base_quantity: 1
    base_unit: each
    name: Something
"""
    )
    with pytest.raises(ValueError, match="item not found"):
        import_mappings(session, unknown_targets)
    assert session.scalar(select(func.count()).select_from(RetailerSku)) == 0

    unknown_retailer = tmp_path / "unknown_retailer.yml"
    unknown_retailer.write_text(
        """
mappings:
  - item: mangoes
    retailer: not-a-retailer
    sku: "000000000000380117"
    base_quantity: 1
    base_unit: each
    name: Something
"""
    )
    with pytest.raises(ValueError, match="retailer not found"):
        import_mappings(session, unknown_retailer)
    assert session.scalar(select(func.count()).select_from(RetailerSku)) == 0

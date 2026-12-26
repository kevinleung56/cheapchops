from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from sqlalchemy import func, select

from cheapchop.ingestion.blob import LocalBlobStore
from cheapchop.maintenance import prune_observations, prune_raw_documents, run_maintenance
from cheapchop.models import (
    CurrentPrice,
    IngestionRun,
    Location,
    PriceObservation,
    RawDocument,
    Retailer,
    RetailerSku,
)

from .helpers import NOW, add_offer, ensure_default_location, ensure_retailer

OLD = NOW - timedelta(days=200)


def _raw_document(session, *, storage_key: str, fetched_at: datetime) -> RawDocument:
    run = IngestionRun(
        source_id="manual",
        adapter_version="manual-1",
        parser_version=1,
        source_type="manual",
        started_at=fetched_at,
        finished_at=fetched_at,
        status="succeeded",
        request_count=1,
        raw_document_count=1,
        offer_count=0,
        error_count=0,
    )
    session.add(run)
    session.flush()
    doc = RawDocument(
        run_id=run.id,
        retailer_id=None,
        request_key=f"manual:{uuid4()}",
        request_kind="manual",
        url="file://test",
        fetched_at=fetched_at,
        http_status=200,
        content_type="text/yaml",
        content_sha256="0" * 64,
        storage_key=storage_key,
        byte_size=10,
        parser_version=1,
        parse_status="parsed",
    )
    session.add(doc)
    session.flush()
    return doc


def test_blob_store_compresses_new_blobs_and_reads_legacy_uncompressed(tmp_path):
    store = LocalBlobStore(tmp_path / "raw")
    body = b"<html>" + (b"product tile price " * 500) + b"</html>"
    stored = store.put(body, extension=".html")
    on_disk = (tmp_path / "raw" / stored.storage_key).stat().st_size
    assert on_disk < len(body) // 4
    assert stored.byte_size == len(body)
    assert store.read(stored.storage_key) == body

    legacy_key = "legacy/uncompressed.html"
    legacy_path = tmp_path / "raw" / legacy_key
    legacy_path.parent.mkdir(parents=True)
    legacy_path.write_bytes(b"<html>old raw</html>")
    assert store.read(legacy_key) == b"<html>old raw</html>"


def test_prune_observations_keeps_current_and_recent_and_breaks_supersede_links(session):
    # Old current observation must be kept even though older than 6 months.
    add_offer(
        session,
        retailer_id="coles",
        external_sku="old-current",
        name="Old Current",
        price_cents=100,
        observed_at=OLD,
        last_checked_at=OLD,
    )
    # Old non-current observation should be removed.
    add_offer(
        session,
        retailer_id="coles",
        external_sku="product-a",
        name="Product A",
        price_cents=200,
        observed_at=OLD,
        last_checked_at=NOW,
    )
    sku = session.scalars(
        select(RetailerSku).where(RetailerSku.external_sku == "product-a")
    ).one()
    loc = ensure_default_location(session, "coles")
    old_obs = session.scalars(
        select(PriceObservation).where(PriceObservation.retailer_sku_id == sku.id)
    ).one()
    old_obs_id = old_obs.id
    # A newer observation supersedes the old one.
    newer = PriceObservation(
        retailer_sku_id=sku.id,
        location_id=loc.id,
        parser_version=1,
        source_type="retailer_page",
        observed_at=NOW,
        price_cents=250,
        currency="AUD",
        offer_kind="regular",
        availability="in_stock",
        supersedes_observation_id=old_obs_id,
        attributes={},
    )
    session.add(newer)
    session.flush()
    current = session.get(CurrentPrice, (sku.id, loc.id))
    current.last_observation_id = newer.id
    current.current_price_cents = 250
    session.commit()

    dry = prune_observations(session, retain_months=6, now=NOW, dry_run=True)
    assert dry["observations_would_remove"] == 1
    summary = prune_observations(session, retain_months=6, now=NOW)
    assert summary["observations_removed"] == 1
    session.commit()
    remaining_ids = set(session.scalars(select(PriceObservation.id)).all())
    assert old_obs_id not in remaining_ids
    assert newer.id in remaining_ids
    old_current = session.scalars(
        select(PriceObservation)
        .join(RetailerSku, RetailerSku.id == PriceObservation.retailer_sku_id)
        .where(RetailerSku.external_sku == "old-current")
    ).one()
    assert old_current.id in remaining_ids
    session.refresh(newer)
    assert newer.supersedes_observation_id is None


def test_prune_raw_documents_removes_only_old_unreferenced_and_blobs(
    session, tmp_path
):
    store = LocalBlobStore(tmp_path / "raw")
    old_unreferenced_body = b"<html>old unreferenced</html>"
    old_referenced_body = b"<html>old referenced</html>"
    recent_body = b"<html>recent</html>"
    old_unreferenced_blob = store.put(old_unreferenced_body, extension=".html")
    old_referenced_blob = store.put(old_referenced_body, extension=".html")
    recent_blob = store.put(recent_body, extension=".html")

    old_unreferenced = _raw_document(
        session, storage_key=old_unreferenced_blob.storage_key, fetched_at=OLD
    )
    old_referenced = _raw_document(
        session, storage_key=old_referenced_blob.storage_key, fetched_at=OLD
    )
    recent = _raw_document(
        session, storage_key=recent_blob.storage_key, fetched_at=NOW - timedelta(days=2)
    )
    add_offer(
        session,
        retailer_id="coles",
        external_sku="referenced",
        name="Referenced",
        price_cents=100,
        observed_at=OLD,
        last_checked_at=OLD,
    )
    sku = session.scalars(
        select(RetailerSku).where(RetailerSku.external_sku == "referenced")
    ).one()
    obs = session.scalars(
        select(PriceObservation).where(PriceObservation.retailer_sku_id == sku.id)
    ).one()
    obs.raw_document_id = old_referenced.id
    session.commit()

    summary = prune_raw_documents(session, store, retain_days=30, now=NOW)
    session.commit()
    assert summary["raw_documents_removed"] == 1
    assert summary["blobs_removed"] == 1
    remaining_ids = set(session.scalars(select(RawDocument.id)).all())
    assert old_unreferenced.id not in remaining_ids
    assert old_referenced.id in remaining_ids
    assert recent.id in remaining_ids
    assert not (tmp_path / "raw" / old_unreferenced_blob.storage_key).exists()
    assert (tmp_path / "raw" / old_referenced_blob.storage_key).exists()
    assert (tmp_path / "raw" / recent_blob.storage_key).exists()


def test_run_maintenance_combines_pruning(session, tmp_path):
    add_offer(
        session,
        retailer_id="coles",
        external_sku="old-product",
        name="Old Product",
        price_cents=100,
        observed_at=OLD,
        last_checked_at=OLD,
    )
    store = LocalBlobStore(tmp_path / "raw")
    blob = store.put(b"<html>snapshot</html>", extension=".html")
    doc = _raw_document(session, storage_key=blob.storage_key, fetched_at=OLD)
    sku = session.scalars(
        select(RetailerSku).where(RetailerSku.external_sku == "old-product")
    ).one()
    obs = session.scalars(
        select(PriceObservation).where(PriceObservation.retailer_sku_id == sku.id)
    ).one()
    # Current observation stays, so its raw snapshot is referenced and kept.
    obs.raw_document_id = doc.id
    session.commit()
    result = run_maintenance(
        session, store, observation_months=6, raw_retain_days=30, now=NOW
    )
    assert result["observations"]["observations_removed"] == 0
    assert result["raw"]["raw_documents_removed"] == 0
    assert session.scalar(select(func.count()).select_from(PriceObservation)) == 1
    assert doc.id in set(session.scalars(select(RawDocument.id)).all())

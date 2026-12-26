"""Retention maintenance for price observations and raw snapshots."""
from __future__ import annotations

import calendar
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from cheapchop.ingestion.blob import LocalBlobStore
from cheapchop.models import CurrentPrice, PriceObservation, RawDocument
from cheapchop.timeutil import ensure_aware


def subtract_months(value: datetime, months: int) -> datetime:
    year = value.year
    month = value.month - months
    while month <= 0:
        month += 12
        year -= 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def prune_observations(
    session: Session,
    *,
    retain_months: int = 6,
    now: datetime | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    now = ensure_aware(now or datetime.now(timezone.utc))
    cutoff = subtract_months(now, retain_months)
    current_ids = select(CurrentPrice.last_observation_id).where(
        CurrentPrice.last_observation_id.is_not(None)
    )
    old_filter = (
        PriceObservation.observed_at < cutoff,
        PriceObservation.id.not_in(current_ids),
    )
    to_delete = session.scalar(
        select(func.count()).select_from(PriceObservation).where(*old_filter)
    ) or 0
    if dry_run or to_delete == 0:
        return {
            "cutoff": cutoff.isoformat(),
            "observations_removed": 0 if dry_run else to_delete,
            "observations_would_remove": to_delete,
            "dry_run": dry_run,
        }
    session.execute(
        update(PriceObservation)
        .where(PriceObservation.supersedes_observation_id.in_(select(PriceObservation.id).where(*old_filter)))
        .values(supersedes_observation_id=None)
    )
    result = session.execute(delete(PriceObservation).where(*old_filter))
    return {
        "cutoff": cutoff.isoformat(),
        "observations_removed": int(result.rowcount or 0),
        "observations_would_remove": to_delete,
        "dry_run": False,
    }


def prune_raw_documents(
    session: Session,
    blob_store: LocalBlobStore,
    *,
    retain_days: int = 30,
    now: datetime | None = None,
    dry_run: bool = False,
    keep_raw_document_ids: set | None = None,
) -> dict[str, Any]:
    now = ensure_aware(now or datetime.now(timezone.utc))
    cutoff = now - timedelta(days=retain_days)
    keep_ids = set(keep_raw_document_ids or set())
    referenced = select(PriceObservation.raw_document_id).where(
        PriceObservation.raw_document_id.is_not(None)
    )
    filters = [RawDocument.fetched_at < cutoff, RawDocument.id.not_in(referenced)]
    if keep_ids:
        filters.append(RawDocument.id.not_in(keep_ids))
    docs = session.scalars(select(RawDocument).where(*filters)).all()
    if dry_run or not docs:
        return {
            "cutoff": cutoff.isoformat(),
            "raw_documents_removed": 0 if dry_run else len(docs),
            "raw_documents_would_remove": len(docs),
            "blobs_removed": 0,
            "dry_run": dry_run,
        }
    delete_ids = {doc.id for doc in docs}
    keys = {doc.storage_key for doc in docs}
    session.execute(delete(RawDocument).where(RawDocument.id.in_(delete_ids)))
    session.flush()
    still_used = set(
        session.scalars(
            select(RawDocument.storage_key).where(RawDocument.storage_key.in_(keys)).distinct()
        ).all()
    )
    removed_blobs = 0
    for key in keys - still_used:
        if blob_store.delete(key):
            removed_blobs += 1
    return {
        "cutoff": cutoff.isoformat(),
        "raw_documents_removed": len(docs),
        "raw_documents_would_remove": len(docs),
        "blobs_removed": removed_blobs,
        "dry_run": False,
    }


def run_maintenance(
    session: Session,
    blob_store: LocalBlobStore,
    *,
    observation_months: int = 6,
    raw_retain_days: int = 30,
    now: datetime | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    observations = prune_observations(
        session,
        retain_months=observation_months,
        now=now,
        dry_run=dry_run,
    )
    raw = prune_raw_documents(
        session,
        blob_store,
        retain_days=raw_retain_days,
        now=now,
        dry_run=dry_run,
    )
    if not dry_run:
        session.commit()
    return {"observations": observations, "raw": raw}

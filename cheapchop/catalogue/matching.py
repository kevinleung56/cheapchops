from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from cheapchop.models import CanonicalItem, RetailerSku, SkuMatch


def upsert_match(
    session: Session,
    *,
    item_slug: str,
    retailer_id: str,
    external_sku: str,
    base_quantity: Decimal | float | int | str,
    base_unit: str,
    notes: str | None = None,
    match_source: str = "manual",
    commit: bool = True,
) -> SkuMatch:
    item = session.scalars(
        select(CanonicalItem).where(
            CanonicalItem.slug == item_slug, CanonicalItem.active.is_(True)
        )
    ).first()
    if item is None:
        raise ValueError(f"item not found: {item_slug}")
    sku = session.scalars(
        select(RetailerSku).where(
            RetailerSku.retailer_id == retailer_id,
            RetailerSku.external_sku == external_sku,
        )
    ).first()
    if sku is None:
        raise ValueError(f"sku not found: {retailer_id}/{external_sku}")
    if base_unit != item.default_unit:
        raise ValueError(
            f"base unit must be {item.default_unit!r} for {item_slug}, got {base_unit!r}"
        )
    quantity = Decimal(str(base_quantity))
    if quantity <= 0:
        raise ValueError("base_quantity must be greater than zero")

    match = session.scalars(
        select(SkuMatch).where(
            SkuMatch.canonical_item_id == item.id,
            SkuMatch.retailer_sku_id == sku.id,
        )
    ).first()
    if match is None:
        match = SkuMatch(
            canonical_item_id=item.id,
            retailer_sku_id=sku.id,
            base_quantity=quantity,
            base_unit=base_unit,
            match_source=match_source,
            notes=notes,
            active=True,
        )
        session.add(match)
    else:
        match.base_quantity = quantity
        match.base_unit = base_unit
        match.match_source = match_source
        match.notes = notes
        match.active = True
        match.suspended_reason = None
        match.suspended_at = None
    session.flush()
    if commit:
        session.commit()
        session.refresh(match)
    return match


def list_matches(session: Session, item_slug: str) -> list[dict[str, Any]]:
    item = session.scalars(
        select(CanonicalItem).where(CanonicalItem.slug == item_slug)
    ).first()
    if item is None:
        return []
    rows = session.execute(
        select(SkuMatch, RetailerSku)
        .join(RetailerSku, SkuMatch.retailer_sku_id == RetailerSku.id)
        .where(SkuMatch.canonical_item_id == item.id)
        .order_by(RetailerSku.retailer_id, RetailerSku.external_sku)
    ).all()
    return [
        {
            "match": match,
            "sku": sku,
            "public_id": sku.public_id,
        }
        for match, sku in rows
    ]

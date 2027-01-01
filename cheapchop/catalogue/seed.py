from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from cheapchop.catalogue.grouping import CURATED_CONFIDENCE
from cheapchop.models import (
    Location,
    ProductGroup,
    ProductGroupMembership,
    Retailer,
    RetailerSku,
)
from cheapchop.timeutil import utcnow

DEFAULT_LOCATION_EXTERNAL_ID = "catalogue"
DEFAULT_LOCATION_NAME = "Catalogue — Sydney / online"
_SKU_TEXT_FIELDS = ("brand", "size_text", "product_url", "gtin", "category_path")


@dataclass(frozen=True)
class SeedSummary:
    retailers: int
    locations: int
    groups: int
    memberships: int


def _required_text(entry: dict[str, Any], field: str, label: str) -> str:
    value = entry.get(field)
    if value is None or not str(value).strip():
        raise ValueError(f"{label}: missing required field {field!r}")
    return str(value).strip()


def _optional_decimal(value: Any, *, label: str) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{label} must be a number") from exc
    if parsed <= 0:
        raise ValueError(f"{label} must be greater than zero")
    return parsed


def _search_terms(row: dict[str, Any], slug: str, name: str, category: str) -> list[str]:
    terms: list[str] = []
    for term in [name, slug, *(row.get("search_terms") or []), category]:
        if not term:
            continue
        lowered = str(term).lower().strip()
        if lowered and lowered not in terms:
            terms.append(lowered)
    return terms[:30]


def _ensure_sku(session: Session, entry: dict[str, Any], *, label: str) -> RetailerSku:
    retailer_id = _required_text(entry, "retailer", label)
    external_sku = _required_text(entry, "sku", label)
    if session.get(Retailer, retailer_id) is None:
        raise ValueError(f"{label}: retailer not found: {retailer_id}")
    sku = session.scalars(
        select(RetailerSku).where(
            RetailerSku.retailer_id == retailer_id,
            RetailerSku.external_sku == external_sku,
        )
    ).first()

    name = entry.get("name")
    name_text = str(name).strip() if name is not None else ""
    pack_quantity = _optional_decimal(
        entry.get("pack_quantity"), label=f"{label}.pack_quantity"
    )
    pack_unit = entry.get("pack_unit")
    pack_unit_text = str(pack_unit).strip() if pack_unit else None
    if (pack_quantity is None) != (pack_unit_text is None):
        raise ValueError(
            f"{label}: pack_quantity and pack_unit must both be present or both be absent"
        )

    if sku is None:
        if not name_text:
            raise ValueError(
                f"{label}: sku {retailer_id}/{external_sku} is not in this database; "
                "include `name` metadata to create it"
            )
        now = utcnow()
        sku = RetailerSku(
            retailer_id=retailer_id,
            external_sku=external_sku,
            name=name_text,
            brand=str(entry["brand"]) if entry.get("brand") else None,
            size_text=str(entry["size_text"]) if entry.get("size_text") else None,
            pack_quantity=pack_quantity,
            pack_unit=pack_unit_text,
            product_url=str(entry["product_url"]) if entry.get("product_url") else None,
            gtin=str(entry["gtin"]) if entry.get("gtin") else None,
            category_path=str(entry["category_path"]) if entry.get("category_path") else None,
            first_seen_at=now,
            last_seen_at=now,
            attributes={"curated_seed": True},
        )
        session.add(sku)
        session.flush()
        return sku

    # Existing SKU: fill only missing bootstrap metadata, never overwrite ingested values.
    changed = False
    if not sku.name and name_text:
        sku.name = name_text
        changed = True
    for field in _SKU_TEXT_FIELDS:
        if not getattr(sku, field) and entry.get(field):
            setattr(sku, field, str(entry[field]))
            changed = True
    if sku.pack_quantity is None and entry.get("pack_quantity") is not None:
        sku.pack_quantity = pack_quantity
        changed = True
    if sku.pack_unit is None and pack_unit_text is not None:
        sku.pack_unit = pack_unit_text
        changed = True
    if changed:
        session.flush()
    return sku


def load_seed(session: Session, seed_path: Path) -> SeedSummary:
    """Upsert retailers, default locations and curated product groups.

    Curated groups are the surviving curated layer after canonical items and
    canonical mappings were retired. Memberships are stored on the group model
    with source ``curated`` and confidence 1.0; they survive grouping rebuilds.
    """
    try:
        data = yaml.safe_load(seed_path.read_text()) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid curated groups YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("seed file must be a YAML mapping")
    retailers = data.get("retailers") or []
    group_rows = data.get("groups") or []

    try:
        for row in retailers:
            retailer = session.get(Retailer, row["id"])
            if retailer is None:
                retailer = Retailer(id=row["id"], name=row["name"], country_code="AU")
                session.add(retailer)
            else:
                retailer.name = row["name"]
                retailer.country_code = "AU"
                retailer.active = True
            session.flush()

            location = session.scalars(
                select(Location).where(
                    Location.retailer_id == row["id"],
                    Location.external_id == DEFAULT_LOCATION_EXTERNAL_ID,
                )
            ).first()
            if location is None:
                location = Location(
                    retailer_id=row["id"],
                    external_id=DEFAULT_LOCATION_EXTERNAL_ID,
                    name=DEFAULT_LOCATION_NAME,
                    state="NSW",
                    is_default=True,
                )
                session.add(location)
            else:
                location.name = DEFAULT_LOCATION_NAME
                location.state = "NSW"
                location.is_default = True
            session.flush()

        for row in data.get("locations") or []:
            if not isinstance(row, dict) or not row.get("retailer") or not row.get("external_id"):
                continue
            retailer_id = str(row["retailer"])
            external_id = str(row["external_id"])
            if session.get(Retailer, retailer_id) is None:
                continue
            location = session.scalars(
                select(Location).where(
                    Location.retailer_id == retailer_id,
                    Location.external_id == external_id,
                )
            ).first()
            if location is None:
                location = Location(retailer_id=retailer_id, external_id=external_id)
                session.add(location)
            location.name = str(row.get("name") or external_id)
            location.suburb = row.get("suburb")
            location.state = row.get("state")
            location.postcode = str(row["postcode"]) if row.get("postcode") is not None else None
            location.is_default = bool(row.get("is_default"))
            session.flush()
            if location.is_default:
                session.query(Location).filter(
                    Location.retailer_id == retailer_id,
                    Location.id != location.id,
                ).update({"is_default": False})
                session.flush()

        membership_count = 0
        seeded_group_ids = []
        for index, row in enumerate(group_rows):
            label = f"groups[{index}]"
            if not isinstance(row, dict):
                raise ValueError(f"{label}: entry must be a mapping")
            slug = _required_text(row, "slug", label)
            name = _required_text(row, "name", label)
            category = _required_text(row, "category", label)
            default_unit = _required_text(row, "default_unit", label)
            if default_unit not in ("kg", "L", "each"):
                raise ValueError(f"{label}: default_unit must be kg, L or each")
            group = session.scalars(
                select(ProductGroup).where(ProductGroup.slug == slug)
            ).first()
            attrs = dict(group.attributes or {}) if group else {}
            attrs.pop("canonical_item_id", None)
            attrs.pop("canonical_slug", None)
            attrs.setdefault("curated", True)
            if group is None:
                group = ProductGroup(
                    slug=slug,
                    name=name,
                    category=category,
                    default_unit=default_unit,
                    search_terms=_search_terms(row, slug, name, category),
                    attributes=attrs,
                    source="curated",
                    active=True,
                )
                session.add(group)
            else:
                group.name = name
                group.category = category
                group.default_unit = default_unit
                group.search_terms = _search_terms(row, slug, name, category)
                group.attributes = attrs
                group.source = "curated"
                group.active = True
            session.flush()
            seeded_group_ids.append(group.id)

            members = row.get("memberships") or []
            if not isinstance(members, list):
                raise ValueError(f"{label}: memberships must be a list")
            seen_sku_ids: set[Any] = set()
            for m_index, entry in enumerate(members):
                m_label = f"{label}.memberships[{m_index}]"
                if not isinstance(entry, dict):
                    raise ValueError(f"{m_label}: entry must be a mapping")
                base_quantity = _optional_decimal(
                    entry.get("base_quantity"), label=f"{m_label}.base_quantity"
                )
                if base_quantity is None:
                    raise ValueError(f"{m_label}: missing required field 'base_quantity'")
                base_unit = _required_text(entry, "base_unit", m_label)
                if base_unit != default_unit:
                    raise ValueError(
                        f"{m_label}: base_unit must be {default_unit!r} for {slug}"
                    )
                sku = _ensure_sku(session, entry, label=m_label)
                seen_sku_ids.add(sku.id)
                membership = session.scalars(
                    select(ProductGroupMembership).where(
                        ProductGroupMembership.group_id == group.id,
                        ProductGroupMembership.retailer_sku_id == sku.id,
                    )
                ).first()
                notes = entry.get("notes")
                notes_text = str(notes) if notes is not None else None
                if membership is None:
                    membership = ProductGroupMembership(
                        group_id=group.id,
                        retailer_sku_id=sku.id,
                        base_quantity=base_quantity,
                        base_unit=base_unit,
                        confidence=CURATED_CONFIDENCE,
                        source="curated",
                        is_primary=True,
                        active=True,
                        notes=notes_text,
                        attributes={},
                    )
                    session.add(membership)
                else:
                    membership.base_quantity = base_quantity
                    membership.base_unit = base_unit
                    membership.confidence = CURATED_CONFIDENCE
                    membership.source = "curated"
                    membership.is_primary = True
                    membership.active = True
                    membership.notes = notes_text
                session.flush()
                membership_count += 1

            # Seed file is the source of truth for seeded curated memberships.
            for existing in session.scalars(
                select(ProductGroupMembership).where(
                    ProductGroupMembership.group_id == group.id,
                    ProductGroupMembership.source == "curated",
                )
            ).all():
                if existing.retailer_sku_id not in seen_sku_ids and existing.active:
                    existing.active = False

        if seeded_group_ids:
            from cheapchop.catalogue.grouping import (
                _refresh_group_active,
                _refresh_group_scope_counts,
            )

            for group in session.scalars(
                select(ProductGroup).where(ProductGroup.id.in_(seeded_group_ids))
            ).all():
                _refresh_group_active(session, group)
            _refresh_group_scope_counts(session, seeded_group_ids)
        session.commit()
    except Exception:
        session.rollback()
        raise

    locations = session.scalars(
        select(Location).where(Location.is_default.is_(True))
    ).all()
    return SeedSummary(
        retailers=len(session.scalars(select(Retailer)).all()),
        locations=len(locations),
        groups=len(group_rows),
        memberships=membership_count,
    )

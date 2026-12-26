from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from cheapchop.models import CanonicalItem, Location, Retailer

DEFAULT_LOCATION_EXTERNAL_ID = "catalogue"
DEFAULT_LOCATION_NAME = "Catalogue — Sydney / online"


@dataclass(frozen=True)
class SeedSummary:
    retailers: int
    locations: int
    items: int


def load_seed(session: Session, seed_path: Path) -> SeedSummary:
    data = yaml.safe_load(seed_path.read_text()) or {}
    retailers = data.get("retailers") or []
    items = data.get("items") or []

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

    for row in items:
        item = session.scalars(
            select(CanonicalItem).where(CanonicalItem.slug == row["slug"])
        ).first()
        if item is None:
            item = CanonicalItem(slug=row["slug"], name=row["name"])
            session.add(item)
        item.name = row["name"]
        item.category = row["category"]
        item.default_unit = row["default_unit"]
        item.search_terms = list(row.get("search_terms") or [])
        item.notes = row.get("notes")
        item.active = True
        session.flush()

    session.commit()
    locations = session.scalars(
        select(Location).where(Location.is_default.is_(True))
    ).all()
    return SeedSummary(
        retailers=len(session.scalars(select(Retailer)).all()),
        locations=len(locations),
        items=len(session.scalars(select(CanonicalItem)).all()),
    )

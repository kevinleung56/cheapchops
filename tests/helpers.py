from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select

from cheapchop.models import (
    CurrentPrice,
    Location,
    PriceObservation,
    ProductGroup,
    ProductGroupMembership,
    Retailer,
    RetailerSku,
)

NOW = datetime(2026, 12, 26, 2, 0, tzinfo=timezone.utc)  # 13:00 Sydney


def ensure_retailer(session, retailer_id: str, name: str | None = None) -> Retailer:
    retailer = session.get(Retailer, retailer_id)
    if retailer is None:
        retailer = Retailer(id=retailer_id, name=name or retailer_id.title())
        session.add(retailer)
        session.flush()
    return retailer


def ensure_default_location(session, retailer_id: str) -> Location:
    ensure_retailer(session, retailer_id)
    loc = session.scalars(
        select(Location).where(
            Location.retailer_id == retailer_id, Location.is_default.is_(True)
        )
    ).first()
    if loc is None:
        loc = Location(
            retailer_id=retailer_id,
            external_id="catalogue",
            name="Catalogue — Sydney / online",
            state="NSW",
            is_default=True,
        )
        session.add(loc)
        session.flush()
    return loc


def ensure_item(
    session,
    slug: str,
    default_unit: str = "each",
    category: str = "pantry",
    name: str | None = None,
) -> ProductGroup:
    group = session.scalars(select(ProductGroup).where(ProductGroup.slug == slug)).first()
    if group is None:
        group = ProductGroup(
            slug=slug,
            name=name or slug.replace("-", " ").title(),
            category=category,
            default_unit=default_unit,
            search_terms=[slug],
            source="curated",
        )
        session.add(group)
        session.flush()
    return group


def add_offer(
    session,
    *,
    retailer_id: str,
    external_sku: str,
    name: str,
    price_cents: int,
    item_slug: str | None = None,
    canonical_unit: str | None = None,
    base_quantity: float | Decimal | None = None,
    base_unit: str | None = None,
    pack_quantity: float | Decimal | None = None,
    pack_unit: str | None = None,
    unit_price_cents: Decimal | None = None,
    unit_price_measure: str | None = None,
    size_text: str | None = None,
    category_path: str | None = None,
    image_url: str | None = None,
    gtin: str | None = None,
    product_url: str | None = None,
    observed_at: datetime = NOW,
    last_checked_at: datetime | None = None,
    valid_until: date | None = None,
    offer_kind: str = "regular",
    regular_price_cents: int | None = None,
    promotion_type: str | None = None,
    promotion_label: str | None = None,
    source_type: str = "retailer_page",
    availability: str = "in_stock",
    match_active: bool = True,
    match_source: str = "curated",
    multibuy_quantity: int | None = None,
    multibuy_total_cents: int | None = None,
    retailer_store_id: str | None = None,
    store_context: str = "catalogue",
) -> tuple[RetailerSku, ProductGroupMembership | None]:
    ensure_retailer(session, retailer_id)
    loc = ensure_default_location(session, retailer_id)
    sku = RetailerSku(
        retailer_id=retailer_id,
        external_sku=external_sku,
        name=name,
        size_text=size_text,
        pack_quantity=Decimal(str(pack_quantity)) if pack_quantity is not None else None,
        pack_unit=pack_unit,
        category_path=category_path,
        image_url=image_url,
        gtin=gtin,
        unit_price_cents=unit_price_cents,
        unit_price_measure=unit_price_measure,
        product_url=product_url,
        first_seen_at=observed_at,
        last_seen_at=observed_at,
        attributes={},
    )
    session.add(sku)
    session.flush()

    match = None
    if item_slug is not None:
        unit = base_unit or canonical_unit or "each"
        item = ensure_item(session, item_slug, default_unit=canonical_unit or unit)
        source = match_source if match_source in ("curated", "manual") else "curated"
        match = ProductGroupMembership(
            group_id=item.id,
            retailer_sku_id=sku.id,
            base_quantity=Decimal(str(base_quantity if base_quantity is not None else 1)),
            base_unit=unit,
            confidence=Decimal("1.0") if match_active else Decimal("0.5"),
            source=source,
            is_primary=True,
            active=match_active,
            attributes={},
        )
        session.add(match)
        item.member_count = None
        item.comparable_offer_count = None
        session.flush()

    obs = PriceObservation(
        retailer_sku_id=sku.id,
        location_id=loc.id,
        parser_version=1,
        source_type=source_type,
        observed_at=observed_at,
        price_cents=price_cents,
        regular_price_cents=regular_price_cents,
        currency="AUD",
        offer_kind=offer_kind,
        promotion_type=promotion_type
        if promotion_type is not None
        else ("SPECIAL" if offer_kind == "promotion" else None),
        promotion_label=promotion_label,
        valid_until=valid_until,
        availability=availability,
        multibuy_quantity=multibuy_quantity,
        multibuy_total_cents=multibuy_total_cents,
        retailer_store_id=retailer_store_id,
        store_context=store_context,
        attributes={},
    )
    session.add(obs)
    session.flush()

    checked = last_checked_at if last_checked_at is not None else observed_at
    session.add(
        CurrentPrice(
            retailer_sku_id=sku.id,
            location_id=loc.id,
            last_observation_id=obs.id,
            current_price_cents=price_cents,
            regular_price_cents=regular_price_cents,
            currency="AUD",
            offer_kind=offer_kind,
            promotion_type=obs.promotion_type,
            promotion_label=promotion_label,
            valid_until=valid_until,
            availability=availability,
            multibuy_quantity=multibuy_quantity,
            multibuy_total_cents=multibuy_total_cents,
            retailer_store_id=retailer_store_id,
            store_context=store_context,
            source_type=source_type,
            observed_at=observed_at,
            last_checked_at=checked,
            parser_version=1,
        )
    )
    session.commit()
    return sku, match


def ensure_group(
    session,
    slug: str,
    *,
    name: str | None = None,
    category: str = "pantry",
    default_unit: str = "each",
) -> ProductGroup:
    group = session.scalars(
        select(ProductGroup).where(ProductGroup.slug == slug)
    ).first()
    if group is None:
        group = ProductGroup(
            slug=slug,
            name=name or slug.replace("-", " ").title(),
            category=category,
            default_unit=default_unit,
            search_terms=[slug],
        )
        session.add(group)
        session.flush()
    return group


def link_group(
    session,
    group: ProductGroup,
    sku: RetailerSku,
    *,
    base_quantity: float | Decimal = 1,
    base_unit: str | None = None,
    confidence: Decimal = Decimal("0.8000"),
) -> ProductGroupMembership:
    membership = session.scalars(
        select(ProductGroupMembership).where(
            ProductGroupMembership.group_id == group.id,
            ProductGroupMembership.retailer_sku_id == sku.id,
        )
    ).first()
    if membership is None:
        membership = ProductGroupMembership(
            group_id=group.id,
            retailer_sku_id=sku.id,
            base_quantity=Decimal(str(base_quantity)),
            base_unit=base_unit or group.default_unit,
            confidence=confidence,
            active=True,
        )
        session.add(membership)
    else:
        membership.base_quantity = Decimal(str(base_quantity))
        membership.base_unit = base_unit or group.default_unit
        membership.confidence = confidence
        membership.active = True
    # Direct fixture writes bypass grouping; clear any cached counts so the
    # catalogue scope uses its live fallback for the fixture.
    group.member_count = None
    group.comparable_offer_count = None
    session.flush()
    session.commit()
    return membership

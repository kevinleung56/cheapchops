from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time as datetime_time, timedelta, timezone
from decimal import Decimal
from typing import Any, Sequence
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import String, and_, case, false, func, or_, select, text, tuple_
from sqlalchemy.orm import Session

from .constants import COMPARABLE_CONFIDENCE
from cheapchop.models import (
    CanonicalItem,
    CurrentPrice,
    Location,
    PriceObservation,
    ProductGroup,
    ProductGroupMembership,
    Retailer,
    RetailerSku,
    SkuMatch,
    SourceHealth,
)
from cheapchop.settings import Settings

from .freshness import compute_freshness, local_today

RETAILER_ORDER = {"coles": 0, "aldi": 1, "woolworths": 2, "iga": 3}


def _retailer_rank(retailer_id: str) -> int:
    return RETAILER_ORDER.get(retailer_id, 99)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _as_uuid(value: UUID | str | None) -> UUID | None:
    if value is None:
        return None
    return value if isinstance(value, UUID) else UUID(str(value))


@dataclass(frozen=True)
class ItemView:
    id: UUID
    slug: str
    name: str
    category: str
    default_unit: str
    search_terms: list[str]
    active: bool
    mapped_offer_count: int = 0


@dataclass(frozen=True)
class OfferView:
    public_id: str
    retailer_id: str
    retailer_name: str
    sku_id: UUID
    name: str
    brand: str | None
    size_text: str | None
    product_url: str | None
    image_url: str | None
    pack_quantity: Decimal | None
    pack_unit: str | None
    base_quantity: Decimal
    base_unit: str
    location_id: UUID
    location_name: str
    price_cents: int
    regular_price_cents: int | None
    unit_price_cents: float
    currency: str
    offer_kind: str
    promotion_type: str | None
    promotion_label: str | None
    valid_from: date | None
    valid_until: date | None
    availability: str
    multibuy_quantity: int | None
    multibuy_total_cents: int | None
    retailer_store_id: str | None
    store_context: str
    source_type: str
    observed_at: datetime
    last_checked_at: datetime
    freshness: str
    is_stale: bool
    raw_document_id: UUID | None
    run_id: UUID | None
    confidence: Decimal | None = None
    freshness_tier: str = "catalogue"
    is_comparable: bool = True
    variant: dict = field(default_factory=dict)


@dataclass(frozen=True)
class ItemPrices:
    item: ItemView
    offers: list[OfferView]


@dataclass(frozen=True)
class GroupView:
    id: UUID
    slug: str
    name: str
    category: str
    default_unit: str
    search_terms: list[str]
    source: str
    active: bool
    attributes: dict = field(default_factory=dict)
    offer_count: int = 0
    fresh_offer_count: int = 0
    similar_count: int = 0
    comparable: bool = False
    cheapest: OfferView | None = None
    unit_variants: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class GroupPrices:
    group: GroupView
    offers: list[OfferView]
    similar: list[OfferView]
    cheapest: OfferView | None


@dataclass(frozen=True)
class SpecialView:
    offer: OfferView
    group_slug: str
    group_name: str
    group_category: str
    discount_cents: int | None
    discount_percent: float | None
    variant_count: int = 1


@dataclass(frozen=True)
class SpecialsPage:
    specials: list[SpecialView]
    total: int
    retailer_counts: dict[str, tuple[str, int]]
    category_counts: dict[str, int]


@dataclass(frozen=True)
class ItemComparison:
    item: ItemView
    offers: list[OfferView]
    cheapest: OfferView | None


@dataclass(frozen=True)
class ProductPriceView:
    location_id: UUID
    location_name: str
    price_cents: int
    regular_price_cents: int | None
    currency: str
    offer_kind: str
    promotion_type: str | None
    promotion_label: str | None
    valid_from: date | None
    valid_until: date | None
    availability: str
    multibuy_quantity: int | None
    multibuy_total_cents: int | None
    retailer_store_id: str | None
    store_context: str
    source_type: str
    observed_at: datetime
    last_checked_at: datetime
    freshness: str
    is_stale: bool
    raw_document_id: UUID | None
    run_id: UUID | None
    freshness_tier: str = "catalogue"
    is_comparable: bool = True


@dataclass(frozen=True)
class ProductHistoryPoint:
    observed_at: datetime
    price_cents: int
    regular_price_cents: int | None
    currency: str
    offer_kind: str
    promotion_type: str | None
    promotion_label: str | None
    availability: str
    unit_price_cents: float | None
    base_unit: str | None
    source_type: str
    raw_document_id: UUID | None
    run_id: UUID | None


@dataclass(frozen=True)
class ProductDetail:
    public_id: str
    retailer_id: str
    retailer_name: str
    external_sku: str
    name: str
    brand: str | None
    size_text: str | None
    pack_quantity: Decimal | None
    pack_unit: str | None
    product_url: str | None
    image_url: str | None
    gtin: str | None
    active: bool
    unit_price_cents: Decimal | None
    unit_price_measure: str | None
    current: ProductPriceView | None
    category_path: str | None = None
    group_slug: str | None = None
    group_name: str | None = None
    group_confidence: Decimal | None = None
    lifecycle_status: str = "active"
    last_seen_at: datetime | None = None
    last_verified_at: datetime | None = None
    missing_since: datetime | None = None
    missing_sweeps: int = 0
    withdrawn_at: datetime | None = None
    removal_reason: str | None = None


@dataclass(frozen=True)
class ProductSummary:
    public_id: str
    retailer_id: str
    retailer_name: str
    external_sku: str
    name: str
    brand: str | None
    size_text: str | None
    pack_quantity: Decimal | None
    pack_unit: str | None
    product_url: str | None
    image_url: str | None
    category_path: str | None
    group_slug: str | None
    group_name: str | None
    group_confidence: Decimal | None
    current: ProductPriceView | None
    lifecycle_status: str = "active"
    last_seen_at: datetime | None = None
    last_verified_at: datetime | None = None
    missing_since: datetime | None = None
    missing_sweeps: int = 0
    withdrawn_at: datetime | None = None
    removal_reason: str | None = None


def _item_view(item: CanonicalItem, mapped_offer_count: int = 0) -> ItemView:
    return ItemView(
        id=item.id,
        slug=item.slug,
        name=item.name,
        category=item.category,
        default_unit=item.default_unit,
        search_terms=list(item.search_terms or []),
        active=item.active,
        mapped_offer_count=mapped_offer_count,
    )


def _health_windows(session: Session) -> dict[str, int]:
    """Latest configured source freshness window keyed by retailer.

    Offers carry a retailer, not a source id, and source ids can differ from
    retailer ids (e.g. ``igashop`` -> ``iga``). Ignore null windows (manual)
    and keep the widest automated window when a retailer has multiple rows.
    """
    rows = session.execute(
        select(SourceHealth.retailer_id, SourceHealth.stale_after_minutes)
    ).all()
    windows: dict[str, int] = {}
    for retailer_id, stale_after_minutes in rows:
        if stale_after_minutes is None:
            continue
        value = int(stale_after_minutes)
        current = windows.get(retailer_id)
        if current is None or value > current:
            windows[retailer_id] = value
    return windows


def _active_mapped_sku_ids(session: Session) -> set[UUID]:
    return set(
        session.scalars(
            select(SkuMatch.retailer_sku_id).where(SkuMatch.active.is_(True))
        ).all()
    )


def _freshness_metadata(session: Session) -> tuple[dict[str, int], set[UUID]]:
    """Fetch health windows and tracked SKU ids in one round-trip."""
    rows = session.execute(
        text(
            """
            SELECT 'h' AS kind, retailer_id AS key, max(stale_after_minutes)::text AS value
            FROM source_health
            WHERE stale_after_minutes IS NOT NULL
            GROUP BY retailer_id
            UNION ALL
            SELECT 'm' AS kind, retailer_sku_id::text AS key, NULL AS value
            FROM sku_matches
            WHERE active IS TRUE
            """
        )
    ).all()
    health: dict[str, int] = {}
    mapped: set[UUID] = set()
    for kind, key, value in rows:
        if kind == "h":
            if value is not None:
                health[key] = int(value)
        elif kind == "m":
            try:
                mapped.add(UUID(key))
            except (TypeError, ValueError):
                continue
    return health, mapped


def _offer_freshness_sql(
    *,
    now: datetime,
    settings: Settings,
    health: dict[str, int],
    tracked_sku_ids: set[UUID],
    today: date | None = None,
    require_comparable: bool = False,
):
    """SQL predicate matching fresh (and optionally comparable) current offers.

    Mirrors ``compute_freshness`` and ``_is_comparable`` so hot catalogue scans
    can filter in Postgres instead of decoding thousands of rows in Python.
    References RetailerSku, CurrentPrice and Retailer columns.
    """
    today = today or local_today(now, settings.schedule_timezone)
    tz = ZoneInfo(settings.schedule_timezone)
    manual_cutoff = datetime.combine(
        today - timedelta(days=settings.manual_freshness_days),
        datetime_time.min,
        tzinfo=tz,
    )
    manual_condition = and_(
        CurrentPrice.source_type == "manual",
        or_(
            CurrentPrice.valid_until.is_not(None),
            CurrentPrice.observed_at >= manual_cutoff,
        ),
    )
    tracked_cutoff = now - timedelta(minutes=settings.stale_after_minutes)
    tracked_condition = (
        RetailerSku.id.in_(
            select(SkuMatch.retailer_sku_id).where(SkuMatch.active.is_(True))
        )
        if tracked_sku_ids
        else false()
    )
    cutoff_groups: dict[datetime, list[str]] = {}
    if require_comparable:
        for retailer_id, window in health.items():
            cutoff = now - timedelta(
                minutes=min(window, settings.catalogue_compare_minutes)
            )
            cutoff_groups.setdefault(cutoff, []).append(retailer_id)
        default_window = min(
            settings.stale_after_minutes, settings.catalogue_compare_minutes
        )
    else:
        for retailer_id, window in health.items():
            cutoff = now - timedelta(minutes=window)
            cutoff_groups.setdefault(cutoff, []).append(retailer_id)
        default_window = settings.stale_after_minutes
    default_cutoff = now - timedelta(minutes=default_window)
    cutoff_cases = []
    if tracked_sku_ids:
        cutoff_cases.append((tracked_condition, tracked_cutoff))
    for cutoff, retailer_ids in cutoff_groups.items():
        condition = (
            RetailerSku.retailer_id == retailer_ids[0]
            if len(retailer_ids) == 1
            else RetailerSku.retailer_id.in_(retailer_ids)
        )
        cutoff_cases.append((condition, cutoff))
    auto_cutoff = case(*cutoff_cases, else_=default_cutoff) if cutoff_cases else default_cutoff
    automated_condition = and_(
        CurrentPrice.source_type != "manual",
        CurrentPrice.last_checked_at.is_not(None),
        CurrentPrice.last_checked_at >= auto_cutoff,
    )
    return and_(
        CurrentPrice.availability != "unavailable",
        or_(CurrentPrice.valid_until.is_(None), CurrentPrice.valid_until >= today),
        or_(manual_condition, automated_condition),
    )


def current_inventory(
    session: Session,
    *,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Current-price coverage split by freshness tier and source kind.

    Counts are aggregated in SQL and returned overall and per-(retailer,
    "automated"|"manual") bucket. Tier classification mirrors offer tiers.
    """
    settings = settings or Settings()
    now = _aware(now or datetime.now(timezone.utc))
    health, tracked_ids = _freshness_metadata(session)
    today = local_today(now, settings.schedule_timezone)
    fresh_expr = _offer_freshness_sql(
        now=now,
        settings=settings,
        health=health,
        tracked_sku_ids=tracked_ids,
        today=today,
    )
    kind_expr = case(
        (CurrentPrice.source_type == "manual", "manual"), else_="automated"
    )
    tier_expr = case(
        (
            RetailerSku.id.in_(
                select(SkuMatch.retailer_sku_id).where(SkuMatch.active.is_(True))
            )
            if tracked_ids
            else false(),
            "tracked",
        ),
        (CurrentPrice.source_type == "manual", "manual"),
        else_="catalogue",
    )
    inner = (
        select(
            RetailerSku.retailer_id.label("retailer_id"),
            kind_expr.label("kind"),
            tier_expr.label("tier"),
            fresh_expr.label("fresh"),
        )
        .select_from(CurrentPrice)
        .join(RetailerSku, CurrentPrice.retailer_sku_id == RetailerSku.id)
        .join(Location, Location.id == CurrentPrice.location_id)
        .join(Retailer, Retailer.id == RetailerSku.retailer_id)
        .where(
            RetailerSku.active.is_(True),
            Retailer.active.is_(True),
            Location.is_default.is_(True),
        )
        .subquery()
    )
    rows = session.execute(
        select(
            inner.c.retailer_id,
            inner.c.kind,
            inner.c.tier,
            inner.c.fresh,
            func.count(),
        ).group_by(inner.c.retailer_id, inner.c.kind, inner.c.tier, inner.c.fresh)
    ).all()

    def empty_bucket() -> dict[str, Any]:
        return {
            "total": 0,
            "fresh": 0,
            "by_tier": {
                "catalogue": {"total": 0, "fresh": 0},
                "tracked": {"total": 0, "fresh": 0},
                "manual": {"total": 0, "fresh": 0},
            },
        }

    overall = empty_bucket()
    sources: dict[tuple[str, str], dict[str, Any]] = {}
    for retailer_id, kind, tier, is_fresh, count in rows:
        bucket = sources.setdefault((retailer_id, kind), empty_bucket())
        for target in (overall, bucket):
            target["total"] += count
            if is_fresh:
                target["fresh"] += count
            tier_bucket = target["by_tier"][tier]
            tier_bucket["total"] += count
            if is_fresh:
                tier_bucket["fresh"] += count
    return {"overall": overall, "sources": sources}


def _freshness_for(
    *,
    source_type: str,
    availability: str,
    observed_at: datetime,
    last_checked_at: datetime,
    valid_until: date | None,
    now: datetime,
    retailer_id: str,
    health: dict[str, int],
    settings: Settings,
    tracked: bool = False,
    today: date | None = None,
) -> str:
    if source_type == "manual":
        window = None
    elif tracked:
        window = settings.stale_after_minutes
    else:
        window = health.get(retailer_id)
        if window is None:
            window = settings.stale_after_minutes
    return compute_freshness(
        source_type=source_type,
        availability=availability,
        observed_at=observed_at,
        last_checked_at=last_checked_at,
        valid_until=valid_until,
        now=now,
        source_stale_minutes=window,
        manual_freshness_days=settings.manual_freshness_days,
        timezone_name=settings.schedule_timezone,
        today=today,
    )


def _is_comparable(
    *,
    source_type: str,
    freshness: str,
    tracked: bool,
    last_checked_at: datetime,
    observed_at: datetime,
    now: datetime,
    settings: Settings,
) -> bool:
    if freshness != "fresh":
        return False
    if tracked or source_type == "manual":
        return True
    window = timedelta(minutes=settings.catalogue_compare_minutes)
    reference = _aware(last_checked_at) if source_type != "manual" else _aware(observed_at)
    return now - reference <= window


def _offer_sort_key(offer: OfferView) -> tuple:
    return (
        offer.unit_price_cents,
        offer.price_cents,
        _retailer_rank(offer.retailer_id),
        offer.public_id,
    )


def _active_match_counts(session: Session, item_ids: list[UUID]) -> dict[UUID, int]:
    if not item_ids:
        return {}
    rows = session.execute(
        select(SkuMatch.canonical_item_id, func.count(SkuMatch.id))
        .join(RetailerSku, SkuMatch.retailer_sku_id == RetailerSku.id)
        .where(
            SkuMatch.canonical_item_id.in_(item_ids),
            SkuMatch.active.is_(True),
            RetailerSku.active.is_(True),
        )
        .group_by(SkuMatch.canonical_item_id)
    ).all()
    return {row[0]: int(row[1]) for row in rows}


def list_items(session: Session, *, category: str | None = None, q: str | None = None) -> list[ItemView]:
    stmt = select(CanonicalItem).where(CanonicalItem.active.is_(True))
    if category:
        stmt = stmt.where(CanonicalItem.category == category)
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(
            or_(CanonicalItem.name.ilike(pattern), CanonicalItem.slug.ilike(pattern))
        )
    stmt = stmt.order_by(CanonicalItem.category, CanonicalItem.name)
    items = list(session.scalars(stmt).all())
    counts = _active_match_counts(session, [item.id for item in items])
    return [_item_view(item, counts.get(item.id, 0)) for item in items]


def get_item_prices(
    session: Session,
    slug: str,
    *,
    location_id: UUID | str | None = None,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> ItemPrices | None:
    settings = settings or Settings()
    now = _aware(now or datetime.now(timezone.utc))
    location_uuid = _as_uuid(location_id)
    item = session.scalars(
        select(CanonicalItem).where(
            CanonicalItem.slug == slug, CanonicalItem.active.is_(True)
        )
    ).first()
    if item is None:
        return None

    stmt = (
        select(SkuMatch, RetailerSku, Retailer, CurrentPrice, Location, PriceObservation.raw_document_id)
        .join(RetailerSku, SkuMatch.retailer_sku_id == RetailerSku.id)
        .join(Retailer, RetailerSku.retailer_id == Retailer.id)
        .join(CurrentPrice, CurrentPrice.retailer_sku_id == RetailerSku.id)
        .join(Location, Location.id == CurrentPrice.location_id)
        .join(PriceObservation, PriceObservation.id == CurrentPrice.last_observation_id)
        .where(
            SkuMatch.canonical_item_id == item.id,
            SkuMatch.active.is_(True),
            SkuMatch.base_unit == item.default_unit,
            RetailerSku.active.is_(True),
            Retailer.active.is_(True),
        )
    )
    if location_uuid is not None:
        stmt = stmt.where(CurrentPrice.location_id == location_uuid)
    else:
        stmt = stmt.where(Location.is_default.is_(True))

    health = _health_windows(session)
    offers: list[OfferView] = []
    for match, sku, retailer, cp, location, raw_document_id in session.execute(stmt).all():
        freshness = _freshness_for(
            source_type=cp.source_type,
            availability=cp.availability,
            observed_at=cp.observed_at,
            last_checked_at=cp.last_checked_at,
            valid_until=cp.valid_until,
            now=now,
            retailer_id=retailer.id,
            health=health,
            settings=settings,
            tracked=True,
        )
        unit_price = float(
            (Decimal(cp.current_price_cents) / match.base_quantity).quantize(Decimal("0.0001"))
        )
        offers.append(
            OfferView(
                public_id=sku.public_id,
                retailer_id=retailer.id,
                retailer_name=retailer.name,
                sku_id=sku.id,
                name=sku.name,
                brand=sku.brand,
                size_text=sku.size_text,
                product_url=sku.product_url,
                image_url=sku.image_url,
                pack_quantity=sku.pack_quantity,
                pack_unit=sku.pack_unit,
                base_quantity=match.base_quantity,
                base_unit=match.base_unit,
                location_id=location.id,
                location_name=location.name,
                price_cents=cp.current_price_cents,
                regular_price_cents=cp.regular_price_cents,
                unit_price_cents=unit_price,
                currency=cp.currency,
                offer_kind=cp.offer_kind,
                promotion_type=cp.promotion_type,
                promotion_label=cp.promotion_label,
                valid_from=cp.valid_from,
                valid_until=cp.valid_until,
                availability=cp.availability,
                multibuy_quantity=cp.multibuy_quantity,
                multibuy_total_cents=cp.multibuy_total_cents,
                retailer_store_id=cp.retailer_store_id,
                store_context=cp.store_context,
                source_type=cp.source_type,
                observed_at=cp.observed_at,
                last_checked_at=cp.last_checked_at,
                freshness=freshness,
                is_stale=freshness != "fresh",
                raw_document_id=raw_document_id,
                run_id=cp.last_run_id,
                freshness_tier="tracked",
                is_comparable=freshness == "fresh",
            )
        )

    offers.sort(key=_offer_sort_key)
    return ItemPrices(item=_item_view(item), offers=offers)


def compare_items(
    session: Session,
    slugs: Sequence[str],
    *,
    include_stale: bool = False,
    location_id: UUID | str | None = None,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> list[ItemComparison]:
    settings = settings or Settings()
    now = _aware(now or datetime.now(timezone.utc))
    results: list[ItemComparison] = []
    for slug in slugs:
        prices = get_item_prices(
            session,
            slug,
            location_id=location_id,
            settings=settings,
            now=now,
        )
        if prices is None:
            group_prices = get_group_prices(
                session,
                slug,
                location_id=location_id,
                settings=settings,
                now=now,
            )
            if group_prices is None:
                continue
            group = group_prices.group
            item = ItemView(
                id=group.id,
                slug=group.slug,
                name=group.name,
                category=group.category,
                default_unit=group.default_unit,
                search_terms=group.search_terms,
                active=group.active,
                mapped_offer_count=group.offer_count,
            )
            offers = group_prices.offers
        else:
            item = prices.item
            offers = prices.offers
        if include_stale:
            visible = list(offers)
        else:
            visible = [o for o in offers if o.freshness in ("fresh", "unavailable")]
        fresh = [
            o for o in offers if o.freshness == "fresh" and o.is_comparable
        ]
        cheapest = min(fresh, key=_offer_sort_key) if fresh else None
        results.append(ItemComparison(item=item, offers=visible, cheapest=cheapest))
    return results


def parse_public_id(session: Session, public_id: str) -> tuple[str, str] | None:
    retailer_ids = sorted(
        session.scalars(select(Retailer.id)).all(), key=len, reverse=True
    )
    for retailer_id in retailer_ids:
        prefix = f"{retailer_id}_"
        if public_id.startswith(prefix):
            return retailer_id, public_id[len(prefix) :]
    return None


def get_product(
    session: Session,
    public_id: str,
    *,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> ProductDetail | None:
    settings = settings or Settings()
    now = _aware(now or datetime.now(timezone.utc))
    parsed = parse_public_id(session, public_id)
    if parsed is None:
        return None
    retailer_id, external_sku = parsed
    row = session.execute(
        select(RetailerSku, Retailer)
        .join(Retailer, RetailerSku.retailer_id == Retailer.id)
        .where(
            RetailerSku.retailer_id == retailer_id,
            RetailerSku.external_sku == external_sku,
        )
    ).first()
    if row is None:
        return None
    sku, retailer = row

    current = _product_current_price(
        session,
        sku.id,
        retailer_id,
        now=now,
        settings=settings,
        health=_health_windows(session),
        tracked=session.scalar(
            select(SkuMatch.id)
            .where(SkuMatch.retailer_sku_id == sku.id, SkuMatch.active.is_(True))
            .limit(1)
        )
        is not None,
    )
    group_slug, group_name, group_confidence = _group_for_sku(session, sku.id)

    return ProductDetail(
        public_id=sku.public_id,
        retailer_id=retailer.id,
        retailer_name=retailer.name,
        external_sku=sku.external_sku,
        name=sku.name,
        brand=sku.brand,
        size_text=sku.size_text,
        pack_quantity=sku.pack_quantity,
        pack_unit=sku.pack_unit,
        product_url=sku.product_url,
        image_url=sku.image_url,
        gtin=sku.gtin,
        active=sku.active,
        unit_price_cents=sku.unit_price_cents,
        unit_price_measure=sku.unit_price_measure,
        current=current,
        category_path=sku.category_path,
        group_slug=group_slug,
        group_name=group_name,
        group_confidence=group_confidence,
        lifecycle_status=sku.lifecycle_status,
        last_seen_at=sku.last_seen_at,
        last_verified_at=sku.last_verified_at,
        missing_since=sku.missing_since,
        missing_sweeps=sku.missing_sweeps,
        withdrawn_at=sku.withdrawn_at,
        removal_reason=sku.removal_reason,
    )


def _product_current_price(
    session: Session,
    sku_id: UUID,
    retailer_id: str,
    *,
    now: datetime,
    settings: Settings,
    health: dict[str, int],
    tracked: bool = False,
) -> ProductPriceView | None:
    location = session.scalars(
        select(Location).where(Location.retailer_id == retailer_id, Location.is_default.is_(True))
    ).first()
    if location is None:
        return None
    cp = session.get(CurrentPrice, (sku_id, location.id))
    if cp is None:
        return None
    freshness = _freshness_for(
        source_type=cp.source_type,
        availability=cp.availability,
        observed_at=cp.observed_at,
        last_checked_at=cp.last_checked_at,
        valid_until=cp.valid_until,
        now=now,
        retailer_id=retailer_id,
        health=health,
        settings=settings,
        tracked=tracked,
    )
    raw_document_id = None
    if cp.last_observation_id is not None:
        raw_document_id = session.scalar(
            select(PriceObservation.raw_document_id).where(
                PriceObservation.id == cp.last_observation_id
            )
        )
    return ProductPriceView(
        location_id=location.id,
        location_name=location.name,
        price_cents=cp.current_price_cents,
        regular_price_cents=cp.regular_price_cents,
        currency=cp.currency,
        offer_kind=cp.offer_kind,
        promotion_type=cp.promotion_type,
        promotion_label=cp.promotion_label,
        valid_from=cp.valid_from,
        valid_until=cp.valid_until,
        availability=cp.availability,
        multibuy_quantity=cp.multibuy_quantity,
        multibuy_total_cents=cp.multibuy_total_cents,
        retailer_store_id=cp.retailer_store_id,
        store_context=cp.store_context,
        source_type=cp.source_type,
        observed_at=cp.observed_at,
        last_checked_at=cp.last_checked_at,
        freshness=freshness,
        is_stale=freshness != "fresh",
        raw_document_id=raw_document_id,
        run_id=cp.last_run_id,
        freshness_tier=(
            "tracked"
            if tracked
            else ("manual" if cp.source_type == "manual" else "catalogue")
        ),
        is_comparable=_is_comparable(
            source_type=cp.source_type,
            freshness=freshness,
            tracked=tracked,
            last_checked_at=cp.last_checked_at,
            observed_at=cp.observed_at,
            now=now,
            settings=settings,
        ),
    )


def _group_for_sku(session: Session, sku_id: UUID) -> tuple[str | None, str | None, Decimal | None]:
    row = session.execute(
        select(ProductGroup.slug, ProductGroup.name, ProductGroupMembership.confidence)
        .join(ProductGroupMembership, ProductGroupMembership.group_id == ProductGroup.id)
        .where(
            ProductGroupMembership.retailer_sku_id == sku_id,
            ProductGroupMembership.active.is_(True),
            ProductGroup.active.is_(True),
        )
        .order_by(
            ProductGroupMembership.confidence.desc(),
            ProductGroupMembership.source.desc(),
        )
    ).first()
    if row is None:
        return None, None, None
    return row[0], row[1], row[2]


def get_product_history(
    session: Session,
    public_id: str,
    *,
    days: int = 180,
    now: datetime | None = None,
) -> list[ProductHistoryPoint] | None:
    now = _aware(now or datetime.now(timezone.utc))
    parsed = parse_public_id(session, public_id)
    if parsed is None:
        return None
    retailer_id, external_sku = parsed
    sku = session.scalars(
        select(RetailerSku).where(
            RetailerSku.retailer_id == retailer_id,
            RetailerSku.external_sku == external_sku,
        )
    ).first()
    if sku is None:
        return None
    cutoff = now - timedelta(days=days)
    from .grouping import base_measure

    base_quantity, base_unit = base_measure(sku.pack_quantity, sku.pack_unit)
    rows = session.execute(
        select(
            PriceObservation.observed_at,
            PriceObservation.price_cents,
            PriceObservation.regular_price_cents,
            PriceObservation.currency,
            PriceObservation.offer_kind,
            PriceObservation.promotion_type,
            PriceObservation.promotion_label,
            PriceObservation.availability,
            PriceObservation.source_type,
            PriceObservation.raw_document_id,
            PriceObservation.run_id,
        )
        .where(
            PriceObservation.retailer_sku_id == sku.id,
            PriceObservation.observed_at >= cutoff,
        )
        .order_by(PriceObservation.observed_at.asc(), PriceObservation.id.asc())
    ).all()
    points: list[ProductHistoryPoint] = []
    for row in rows:
        unit_price = None
        if base_quantity is not None and base_quantity > 0:
            unit_price = float(
                (Decimal(row[1]) / base_quantity).quantize(Decimal("0.0001"))
            )
        points.append(
            ProductHistoryPoint(
                observed_at=row[0],
                price_cents=row[1],
                regular_price_cents=row[2],
                currency=row[3],
                offer_kind=row[4],
                promotion_type=row[5],
                promotion_label=row[6],
                availability=row[7],
                unit_price_cents=unit_price,
                base_unit=base_unit,
                source_type=row[8],
                raw_document_id=row[9],
                run_id=row[10],
            )
        )
    return points


def search_products(
    session: Session,
    query: str,
    *,
    retailer_id: str | None = None,
    limit: int = 50,
) -> list[tuple[RetailerSku, Retailer]]:
    pattern = f"%{query}%"
    stmt = (
        select(RetailerSku, Retailer)
        .join(Retailer, RetailerSku.retailer_id == Retailer.id)
        .where(
            RetailerSku.active.is_(True),
            RetailerSku.search_text.ilike(pattern),
            or_(
                RetailerSku.name.ilike(pattern),
                RetailerSku.brand.ilike(pattern),
                RetailerSku.size_text.ilike(pattern),
            ),
        )
    )
    if retailer_id:
        stmt = stmt.where(RetailerSku.retailer_id == retailer_id)
    stmt = stmt.order_by(RetailerSku.retailer_id, RetailerSku.name).limit(limit)
    return [(sku, retailer) for sku, retailer in session.execute(stmt).all()]


def _mapped_sku_ids(session: Session, sku_ids: list[UUID]) -> set[UUID]:
    if not sku_ids:
        return set()
    wanted = set(sku_ids)
    # Curated mappings are a small set; fetching them once avoids a huge IN list.
    mapped = session.scalars(
        select(SkuMatch.retailer_sku_id).where(SkuMatch.active.is_(True))
    ).all()
    return {sku_id for sku_id in mapped if sku_id in wanted}


_OFFER_COLUMNS = (
    ProductGroupMembership.group_id,
    ProductGroupMembership.base_quantity,
    ProductGroupMembership.base_unit,
    ProductGroupMembership.confidence,
    ProductGroupMembership.attributes,
    RetailerSku.id,
    RetailerSku.external_sku,
    RetailerSku.name,
    RetailerSku.brand,
    RetailerSku.size_text,
    RetailerSku.product_url,
    RetailerSku.image_url,
    RetailerSku.pack_quantity,
    RetailerSku.pack_unit,
    Retailer.id,
    Retailer.name,
    CurrentPrice.current_price_cents,
    CurrentPrice.regular_price_cents,
    CurrentPrice.currency,
    CurrentPrice.offer_kind,
    CurrentPrice.promotion_type,
    CurrentPrice.promotion_label,
    CurrentPrice.valid_from,
    CurrentPrice.valid_until,
    CurrentPrice.availability,
    CurrentPrice.multibuy_quantity,
    CurrentPrice.multibuy_total_cents,
    CurrentPrice.retailer_store_id,
    CurrentPrice.store_context,
    CurrentPrice.source_type,
    CurrentPrice.observed_at,
    CurrentPrice.last_checked_at,
    CurrentPrice.last_run_id,
    Location.id,
    Location.name,
    PriceObservation.raw_document_id,
)


@dataclass(slots=True)
class _OfferMembership:
    group_id: UUID
    base_quantity: Decimal
    base_unit: str
    confidence: Decimal
    attributes: dict


@dataclass(slots=True)
class _OfferSku:
    id: UUID
    public_id: str
    name: str
    brand: str | None
    size_text: str | None
    product_url: str | None
    image_url: str | None
    pack_quantity: Decimal | None
    pack_unit: str | None


@dataclass(slots=True)
class _OfferRetailer:
    id: str
    name: str


@dataclass(slots=True)
class _OfferPrice:
    current_price_cents: int
    regular_price_cents: int | None
    currency: str
    offer_kind: str
    promotion_type: str | None
    promotion_label: str | None
    valid_from: date | None
    valid_until: date | None
    availability: str
    multibuy_quantity: int | None
    multibuy_total_cents: int | None
    retailer_store_id: str | None
    store_context: str
    source_type: str
    observed_at: datetime
    last_checked_at: datetime
    last_run_id: UUID | None


@dataclass(slots=True)
class _OfferLocation:
    id: UUID
    name: str


@dataclass(slots=True)
class _GroupRow:
    id: UUID
    slug: str
    name: str
    category: str
    default_unit: str
    search_terms: list | None
    source: str
    active: bool
    attributes: dict | None


@dataclass(slots=True)
class _SpecialCandidate:
    sort_key: tuple
    identity: tuple[UUID, UUID, UUID]
    retailer_id: str
    retailer_name: str
    group_slug: str
    group_name: str
    group_category: str
    sku_name: str
    base_quantity: Decimal
    public_id: str
    price_cents: int
    regular_price_cents: int | None
    discount_percent: float | None
    valid_until: date | None
    search_blobs: list[str] = field(default_factory=list)
    variant_count: int = 1

    @property
    def bucket_key(self) -> tuple:
        return (
            self.retailer_id,
            self.group_slug,
            self.price_cents,
            self.regular_price_cents,
            self.discount_percent,
        )


@dataclass(frozen=True)
class GroupScopeRow:
    group: _GroupRow
    member_count: int
    comparable_offer_count: int
    member_match_count: int = 0
    match_tier: int = 0
    unit_variants: tuple["GroupScopeRow", ...] = ()

    @property
    def is_default_listed(self) -> bool:
        return self.group.source == "curated" or (
            self.member_count >= 2 and self.comparable_offer_count >= 1
        )


@dataclass(frozen=True)
class GroupCatalogueScope:
    """Visible/searchable groups loaded once and shared across a request."""

    needle: str
    rows: tuple[GroupScopeRow, ...]
    collapse_units: bool = False


_UNIT_SUFFIX_RE = re.compile(r"^(.+) \((kg|L|each)\)$")
_UNIT_ORDER = {"kg": 0, "L": 1, "each": 2}


def _unit_suffix(name: str) -> str | None:
    match = _UNIT_SUFFIX_RE.match(name or "")
    return match.group(2) if match else None


def unit_family_base_name(name: str) -> str:
    """Return the unit-agnostic family name for a group name."""
    match = _UNIT_SUFFIX_RE.match(name or "")
    if match:
        return match.group(1).strip()
    return name or ""


def unit_family_key(category: str, name: str) -> tuple[str, str]:
    """Family identity: same category and unit-agnostic base name."""
    return (category, unit_family_base_name(name).lower())


def _unit_variant_dict(row: GroupScopeRow) -> dict[str, Any]:
    return {
        "slug": row.group.slug,
        "name": row.group.name,
        "default_unit": row.group.default_unit,
        "comparable_offer_count": row.comparable_offer_count,
        "member_count": row.member_count,
    }


def _unit_representative_sort_key(row: GroupScopeRow) -> tuple:
    return (
        0 if _unit_suffix(row.group.name) is None else 1,
        -row.comparable_offer_count,
        -row.member_count,
        row.group.slug,
    )


def _unit_variant_sort_key(row: GroupScopeRow, representative_id: UUID) -> tuple:
    suffix = _unit_suffix(row.group.name)
    unit_rank = _UNIT_ORDER.get(suffix or row.group.default_unit, 99)
    return (
        0 if row.group.id == representative_id else 1,
        -row.comparable_offer_count,
        unit_rank,
        row.group.slug,
    )


def _collapse_unit_families(rows: list[GroupScopeRow]) -> list[GroupScopeRow]:
    families: dict[tuple[str, str], list[GroupScopeRow]] = {}
    family_order: list[tuple[str, str]] = []
    for row in rows:
        key = unit_family_key(row.group.category, row.group.name)
        if key not in families:
            families[key] = []
            family_order.append(key)
        families[key].append(row)
    collapsed: list[GroupScopeRow] = []
    for key in family_order:
        members = families[key]
        representative = min(members, key=_unit_representative_sort_key)
        variants = tuple(
            sorted(
                members,
                key=lambda row: _unit_variant_sort_key(row, representative.group.id),
            )
        )
        collapsed.append(
            GroupScopeRow(
                group=representative.group,
                member_count=representative.member_count,
                comparable_offer_count=representative.comparable_offer_count,
                member_match_count=representative.member_match_count,
                match_tier=representative.match_tier,
                unit_variants=variants,
            )
        )
    return collapsed


_GROUP_COLUMNS = (
    ProductGroup.id,
    ProductGroup.slug,
    ProductGroup.name,
    ProductGroup.category,
    ProductGroup.default_unit,
    ProductGroup.search_terms,
    ProductGroup.source,
    ProductGroup.active,
    ProductGroup.attributes,
)


def _group_row(row) -> _GroupRow:
    return _GroupRow(*row)


def _member_counts_subquery():
    return (
        select(
            ProductGroupMembership.group_id.label("group_id"),
            func.count().label("member_count"),
        )
        .where(
            ProductGroupMembership.active.is_(True),
            ProductGroupMembership.base_quantity.is_not(None),
        )
        .group_by(ProductGroupMembership.group_id)
        .subquery()
    )


def _comparable_counts_subquery():
    return (
        select(
            ProductGroupMembership.group_id.label("group_id"),
            func.count().label("comparable_offer_count"),
        )
        .join(ProductGroup, ProductGroupMembership.group_id == ProductGroup.id)
        .join(RetailerSku, ProductGroupMembership.retailer_sku_id == RetailerSku.id)
        .join(Retailer, RetailerSku.retailer_id == Retailer.id)
        .join(CurrentPrice, CurrentPrice.retailer_sku_id == RetailerSku.id)
        .join(Location, Location.id == CurrentPrice.location_id)
        .where(
            ProductGroupMembership.active.is_(True),
            ProductGroupMembership.base_quantity.is_not(None),
            ProductGroupMembership.confidence >= COMPARABLE_CONFIDENCE,
            ProductGroupMembership.base_unit == ProductGroup.default_unit,
            ProductGroup.active.is_(True),
            RetailerSku.active.is_(True),
            Retailer.active.is_(True),
            Location.is_default.is_(True),
        )
        .group_by(ProductGroupMembership.group_id)
        .subquery()
    )


def _resolve_group_row(session: Session, group: Any) -> _GroupRow | None:
    if isinstance(group, _GroupRow):
        return group
    if isinstance(group, str):
        row = session.execute(
            select(*_GROUP_COLUMNS).where(
                ProductGroup.slug == group, ProductGroup.active.is_(True)
            )
        ).first()
        return _group_row(row) if row is not None else None
    if isinstance(group, GroupView):
        return _GroupRow(
            id=group.id,
            slug=group.slug,
            name=group.name,
            category=group.category,
            default_unit=group.default_unit,
            search_terms=list(group.search_terms or []),
            source=group.source,
            active=group.active,
            attributes=dict(group.attributes or {}),
        )
    if isinstance(group, ProductGroup):
        return _GroupRow(
            id=group.id,
            slug=group.slug,
            name=group.name,
            category=group.category,
            default_unit=group.default_unit,
            search_terms=group.search_terms,
            source=group.source,
            active=group.active,
            attributes=group.attributes,
        )
    return None


def group_unit_variants(session: Session, group: Any) -> list[dict[str, Any]]:
    """Return active measured unit siblings for a group, representative first."""
    base_group = _resolve_group_row(session, group)
    if base_group is None:
        return []
    family_key = unit_family_key(base_group.category, base_group.name)
    member_counts = _member_counts_subquery()
    comparable_counts = _comparable_counts_subquery()
    rows = session.execute(
        select(
            *_GROUP_COLUMNS,
            func.coalesce(member_counts.c.member_count, 0).label("member_count"),
            func.coalesce(
                comparable_counts.c.comparable_offer_count, 0
            ).label("comparable_offer_count"),
        )
        .outerjoin(member_counts, member_counts.c.group_id == ProductGroup.id)
        .outerjoin(comparable_counts, comparable_counts.c.group_id == ProductGroup.id)
        .where(
            ProductGroup.active.is_(True),
            ProductGroup.category == base_group.category,
        )
    ).all()
    candidates: list[GroupScopeRow] = []
    included_base = False
    for row in rows:
        candidate = _group_row(row[: len(_GROUP_COLUMNS)])
        if unit_family_key(candidate.category, candidate.name) != family_key:
            continue
        member_count = int(row[len(_GROUP_COLUMNS)] or 0)
        comparable_count = int(row[len(_GROUP_COLUMNS) + 1] or 0)
        if candidate.id != base_group.id and member_count < 1:
            continue
        if candidate.id == base_group.id:
            included_base = True
        candidates.append(
            GroupScopeRow(
                group=candidate,
                member_count=member_count,
                comparable_offer_count=comparable_count,
            )
        )
    if not included_base:
        candidates.append(
            GroupScopeRow(
                group=base_group,
                member_count=0,
                comparable_offer_count=0,
            )
        )
    if not candidates:
        return []
    representative = min(candidates, key=_unit_representative_sort_key)
    ordered = sorted(
        candidates,
        key=lambda row: _unit_variant_sort_key(row, representative.group.id),
    )
    return [_unit_variant_dict(row) for row in ordered]


def _unpack_offer_row(row) -> tuple[
    _OfferMembership,
    _OfferSku,
    _OfferRetailer,
    _OfferPrice,
    _OfferLocation,
    UUID | None,
    list:
]:
    (
        group_id,
        base_quantity,
        base_unit,
        confidence,
        attributes,
        sku_id,
        external_sku,
        sku_name,
        brand,
        size_text,
        product_url,
        image_url,
        pack_quantity,
        pack_unit,
        retailer_id,
        retailer_name,
        current_price_cents,
        regular_price_cents,
        currency,
        offer_kind,
        promotion_type,
        promotion_label,
        valid_from,
        valid_until,
        availability,
        multibuy_quantity,
        multibuy_total_cents,
        retailer_store_id,
        store_context,
        source_type,
        observed_at,
        last_checked_at,
        last_run_id,
        location_id,
        location_name,
        raw_document_id,
        *rest,
    ) = row
    return (
        _OfferMembership(
            group_id, base_quantity, base_unit, confidence, attributes
        ),
        _OfferSku(
            sku_id,
            f"{retailer_id}_{external_sku}",
            sku_name,
            brand,
            size_text,
            product_url,
            image_url,
            pack_quantity,
            pack_unit,
        ),
        _OfferRetailer(retailer_id, retailer_name),
        _OfferPrice(
            current_price_cents,
            regular_price_cents,
            currency,
            offer_kind,
            promotion_type,
            promotion_label,
            valid_from,
            valid_until,
            availability,
            multibuy_quantity,
            multibuy_total_cents,
            retailer_store_id,
            store_context,
            source_type,
            observed_at,
            last_checked_at,
            last_run_id,
        ),
        _OfferLocation(location_id, location_name),
        raw_document_id,
        rest,
    )


def _offer_from_group_row(
    membership: ProductGroupMembership,
    sku: RetailerSku,
    retailer: Retailer,
    cp: CurrentPrice,
    location: Location,
    raw_document_id: UUID | None,
    *,
    settings: Settings,
    now: datetime,
    health: dict[str, int],
    tracked: bool = False,
    today: date | None = None,
) -> OfferView:
    freshness = _freshness_for(
        source_type=cp.source_type,
        availability=cp.availability,
        observed_at=cp.observed_at,
        last_checked_at=cp.last_checked_at,
        valid_until=cp.valid_until,
        now=now,
        retailer_id=retailer.id,
        health=health,
        settings=settings,
        tracked=tracked,
        today=today,
    )
    unit_price = float(
        (Decimal(cp.current_price_cents) / membership.base_quantity).quantize(
            Decimal("0.0001")
        )
    )
    freshness_tier = (
        "tracked"
        if tracked
        else ("manual" if cp.source_type == "manual" else "catalogue")
    )
    is_comparable = _is_comparable(
        source_type=cp.source_type,
        freshness=freshness,
        tracked=tracked,
        last_checked_at=cp.last_checked_at,
        observed_at=cp.observed_at,
        now=now,
        settings=settings,
    )
    return OfferView(
        public_id=sku.public_id,
        retailer_id=retailer.id,
        retailer_name=retailer.name,
        sku_id=sku.id,
        name=sku.name,
        brand=sku.brand,
        size_text=sku.size_text,
        product_url=sku.product_url,
        image_url=sku.image_url,
        pack_quantity=sku.pack_quantity,
        pack_unit=sku.pack_unit,
        base_quantity=membership.base_quantity,
        base_unit=membership.base_unit,
        location_id=location.id,
        location_name=location.name,
        price_cents=cp.current_price_cents,
        regular_price_cents=cp.regular_price_cents,
        unit_price_cents=unit_price,
        currency=cp.currency,
        offer_kind=cp.offer_kind,
        promotion_type=cp.promotion_type,
        promotion_label=cp.promotion_label,
        valid_from=cp.valid_from,
        valid_until=cp.valid_until,
        availability=cp.availability,
        multibuy_quantity=cp.multibuy_quantity,
        multibuy_total_cents=cp.multibuy_total_cents,
        retailer_store_id=cp.retailer_store_id,
        store_context=cp.store_context,
        source_type=cp.source_type,
        observed_at=cp.observed_at,
        last_checked_at=cp.last_checked_at,
        freshness=freshness,
        is_stale=freshness != "fresh",
        raw_document_id=raw_document_id,
        run_id=cp.last_run_id,
        confidence=membership.confidence,
        freshness_tier=freshness_tier,
        is_comparable=is_comparable,
        variant=dict(membership.attributes or {}),
    )


def _group_prices_map(
    session: Session,
    groups: Sequence[_GroupRow],
    *,
    location_id: UUID | None = None,
    settings: Settings,
    now: datetime,
) -> dict[UUID, GroupPrices]:
    if not groups:
        return {}
    by_id = {group.id: group for group in groups}
    stmt = (
        select(*_OFFER_COLUMNS)
        .join(RetailerSku, ProductGroupMembership.retailer_sku_id == RetailerSku.id)
        .join(Retailer, RetailerSku.retailer_id == Retailer.id)
        .join(CurrentPrice, CurrentPrice.retailer_sku_id == RetailerSku.id)
        .join(Location, Location.id == CurrentPrice.location_id)
        .join(PriceObservation, PriceObservation.id == CurrentPrice.last_observation_id)
        .where(
            ProductGroupMembership.group_id.in_(list(by_id)),
            ProductGroupMembership.active.is_(True),
            ProductGroupMembership.base_quantity.is_not(None),
            RetailerSku.active.is_(True),
            Retailer.active.is_(True),
        )
    )
    if location_id is not None:
        stmt = stmt.where(CurrentPrice.location_id == location_id)
    else:
        stmt = stmt.where(Location.is_default.is_(True))

    health = _health_windows(session)
    rows = session.execute(stmt).all()
    mapped_ids = _mapped_sku_ids(session, [row[5] for row in rows])
    today = local_today(now, settings.schedule_timezone)
    offers_by_group: dict[UUID, list[OfferView]] = {gid: [] for gid in by_id}
    similar_by_group: dict[UUID, list[OfferView]] = {gid: [] for gid in by_id}
    for row in rows:
        group = by_id.get(row[0])
        if group is None or row[2] != group.default_unit:
            continue
        membership, sku, retailer, cp, location, raw_document_id, _rest = (
            _unpack_offer_row(row)
        )
        offer = _offer_from_group_row(
            membership,
            sku,
            retailer,
            cp,
            location,
            raw_document_id,
            settings=settings,
            now=now,
            health=health,
            tracked=sku.id in mapped_ids,
            today=today,
        )
        if membership.confidence >= COMPARABLE_CONFIDENCE:
            offers_by_group[group.id].append(offer)
        else:
            similar_by_group[group.id].append(offer)

    result: dict[UUID, GroupPrices] = {}
    for group in groups:
        offers = sorted(offers_by_group[group.id], key=_offer_sort_key)
        similar = sorted(similar_by_group[group.id], key=_offer_sort_key)
        fresh_all = [o for o in offers if o.freshness == "fresh"]
        fresh = [o for o in fresh_all if o.is_comparable]
        cheapest = min(fresh, key=_offer_sort_key) if fresh else None
        view = GroupView(
            id=group.id,
            slug=group.slug,
            name=group.name,
            category=group.category,
            default_unit=group.default_unit,
            search_terms=list(group.search_terms or []),
            source=group.source,
            active=group.active,
            attributes=dict(group.attributes or {}),
            offer_count=len(offers),
            fresh_offer_count=len(fresh_all),
            similar_count=len(similar),
            comparable=bool(offers),
            cheapest=cheapest,
        )
        result[group.id] = GroupPrices(
            group=view, offers=offers, similar=similar, cheapest=cheapest
        )
    return result


def _group_prices_for(
    session: Session,
    group: _GroupRow,
    *,
    location_id: UUID | None = None,
    settings: Settings,
    now: datetime,
) -> GroupPrices:
    return _group_prices_map(
        session,
        [group],
        location_id=location_id,
        settings=settings,
        now=now,
    )[group.id]


def _member_match_is_meaningful(match_count: int, member_count: int) -> bool:
    """Member-only fallback needs a broad match, not one stray variant.

    Two matching members are always meaningful; a single match counts when it
    covers at least half of the group's measured members (so small groups still
    work while large groups are not polluted by one unrelated variant).
    """
    if match_count <= 0:
        return False
    return match_count >= 2 or match_count * 2 >= member_count


def _member_match_counts(
    session: Session, needle: str
) -> dict[UUID, int]:
    pattern = f"%{needle}%"
    rows = session.execute(
        select(
            ProductGroupMembership.group_id,
            func.count(),
        )
        .join(
            RetailerSku,
            ProductGroupMembership.retailer_sku_id == RetailerSku.id,
        )
        .join(ProductGroup, ProductGroupMembership.group_id == ProductGroup.id)
        .where(
            ProductGroupMembership.active.is_(True),
            ProductGroup.active.is_(True),
            RetailerSku.active.is_(True),
            RetailerSku.search_text.ilike(pattern),
            or_(
                RetailerSku.name.ilike(pattern),
                RetailerSku.brand.ilike(pattern),
                RetailerSku.size_text.ilike(pattern),
            ),
        )
        .group_by(ProductGroupMembership.group_id)
    ).all()
    return {group_id: int(count or 0) for group_id, count in rows}


@dataclass(frozen=True)
class GroupBaseScope:
    """Active groups and static membership/comparable counts (query-independent)."""

    rows: tuple[tuple[_GroupRow, int, int], ...]


def _build_group_scope_base_live(session: Session) -> GroupBaseScope:
    member_counts = _member_counts_subquery()
    comparable_counts = _comparable_counts_subquery()
    stmt = (
        select(
            *_GROUP_COLUMNS,
            func.coalesce(member_counts.c.member_count, 0).label("member_count"),
            func.coalesce(
                comparable_counts.c.comparable_offer_count, 0
            ).label("comparable_offer_count"),
        )
        .outerjoin(member_counts, member_counts.c.group_id == ProductGroup.id)
        .outerjoin(comparable_counts, comparable_counts.c.group_id == ProductGroup.id)
        .where(ProductGroup.active.is_(True))
    )
    rows = session.execute(stmt).all()
    width = len(_GROUP_COLUMNS)
    return GroupBaseScope(
        rows=tuple(
            (
                _group_row(row[:width]),
                int(row[width] or 0),
                int(row[width + 1] or 0),
            )
            for row in rows
        )
    )


def build_group_scope_base(session: Session) -> GroupBaseScope:
    """Load active groups and counts using maintained columns when available."""
    width = len(_GROUP_COLUMNS)
    rows = session.execute(
        select(
            *_GROUP_COLUMNS,
            ProductGroup.member_count,
            ProductGroup.comparable_offer_count,
        ).where(ProductGroup.active.is_(True))
    ).all()
    if any(row[width] is None or row[width + 1] is None for row in rows):
        # Directly-created fixtures/memberships without a grouping refresh use
        # the live aggregate so callers still see consistent counts.
        return _build_group_scope_base_live(session)
    return GroupBaseScope(
        rows=tuple(
            (
                _group_row(row[:width]),
                int(row[width]),
                int(row[width + 1]),
            )
            for row in rows
        )
    )


def build_group_scope_from_base(
    session: Session,
    base: GroupBaseScope,
    *,
    q: str | None = None,
    collapse_units: bool = False,
) -> GroupCatalogueScope:
    needle = q.strip() if q else ""
    member_match_counts = _member_match_counts(session, needle) if needle else {}
    family_member_totals: dict[tuple[str, str], int] = {}
    family_comparable_totals: dict[tuple[str, str], int] = {}
    if collapse_units:
        for group, member_count, comparable_count in base.rows:
            family_key = unit_family_key(group.category, group.name)
            family_member_totals[family_key] = (
                family_member_totals.get(family_key, 0) + member_count
            )
            family_comparable_totals[family_key] = (
                family_comparable_totals.get(family_key, 0) + comparable_count
            )
    needle_lower = needle.lower()
    token_pattern = (
        re.compile(rf"(?<![a-z0-9]){re.escape(needle_lower)}(?![a-z0-9])")
        if needle_lower
        else None
    )
    scope_rows: list[GroupScopeRow] = []
    for group, member_count, comparable_count in base.rows:
        member_match_count = member_match_counts.get(group.id, 0)
        if group.source != "curated" and member_count < 1:
            continue
        visible_member_count = member_count
        visible_comparable_count = comparable_count
        if collapse_units:
            family_key = unit_family_key(group.category, group.name)
            visible_member_count = family_member_totals.get(
                family_key, member_count
            )
            visible_comparable_count = family_comparable_totals.get(
                family_key, comparable_count
            )
        if needle:
            if not (group.source == "curated" or visible_member_count >= 2):
                continue
            name_lower = (group.name or "").lower()
            slug_lower = (group.slug or "").lower()
            search_terms_lower = [
                str(term).lower() for term in (group.search_terms or [])
            ]
            if name_lower.startswith(needle_lower) or slug_lower.startswith(
                needle_lower
            ):
                match_tier = 0
            elif needle_lower in name_lower:
                match_tier = 1
            elif needle_lower in slug_lower:
                match_tier = 2
            elif token_pattern is not None and any(
                token_pattern.search(term) for term in search_terms_lower
            ):
                match_tier = 3
            elif _member_match_is_meaningful(
                member_match_count, visible_member_count
            ):
                match_tier = 4
            elif any(needle_lower in term for term in search_terms_lower):
                match_tier = 5
            else:
                continue
        else:
            if not (
                group.source == "curated"
                or (
                    visible_member_count >= 2
                    and visible_comparable_count >= 1
                )
            ):
                continue
            match_tier = 0
        scope_rows.append(
            GroupScopeRow(
                group=group,
                member_count=member_count,
                comparable_offer_count=comparable_count,
                member_match_count=member_match_count,
                match_tier=match_tier,
            )
        )
    if needle:
        scope_rows.sort(
            key=lambda row: (
                0 if row.comparable_offer_count >= 1 else 1,
                row.match_tier,
                -(row.member_match_count if row.match_tier == 4 else 0),
                -(
                    row.member_match_count / row.member_count
                    if row.match_tier == 4 and row.member_count > 0
                    else 0.0
                ),
                row.group.category,
                row.group.name,
                row.group.slug,
            )
        )
    else:
        scope_rows.sort(key=lambda row: (row.group.category, row.group.name))
    if collapse_units:
        scope_rows = _collapse_unit_families(scope_rows)
    return GroupCatalogueScope(
        needle=needle,
        rows=tuple(scope_rows),
        collapse_units=collapse_units,
    )


def build_group_scope(
    session: Session,
    *,
    q: str | None = None,
    collapse_units: bool = False,
) -> GroupCatalogueScope:
    """Load visible/searchable active groups once for a catalogue request.

    Default listing visibility is preserved: curated groups stay listed, while
    auto groups need >= 2 active measured memberships and >= 1 comparable
    current offer. With an explicit search query, similar-only auto groups
    (>= 2 active measured memberships but no comparable offer) are also
    included, ranked after comparable groups.

    Search ranking (within comparable-first):
      0. group name or slug starts with the query
      1. query appears in the group name
      2. query appears in the group slug
      3. a search term contains the query on a word boundary
      4. meaningful member-name matches (>= 2 matches, or >= 50% of measured
         members), ordered by match count then share of the group
      5. search-term substring matches (not on a word boundary)
    Single-member matches in large groups and stray substring terms are
    intentionally weaker than direct/search-term/meaningful member matches.
    """
    base = build_group_scope_base(session)
    return build_group_scope_from_base(
        session, base, q=q, collapse_units=collapse_units
    )


def group_category_counts(
    session: Session,
    *,
    q: str | None = None,
    scope: GroupCatalogueScope | None = None,
) -> list[dict[str, Any]]:
    needle = q.strip() if q else ""
    if scope is None or scope.needle != needle:
        scope = build_group_scope(session, q=q)
    counts: dict[str, int] = {}
    for row in scope.rows:
        category = row.group.category
        counts[category] = counts.get(category, 0) + 1
    return [
        {"category": category, "count": counts[category]}
        for category in sorted(counts)
    ]


def catalogue_summary(
    session: Session,
    *,
    scope: GroupCatalogueScope | None = None,
) -> dict[str, int]:
    """Static counts for the default listed catalogue.

    ``listed_groups`` uses the same visibility rule as group listings.
    ``comparable_groups`` and ``comparable_offers`` count active high-confidence
    memberships with a current price at the default location whose base unit
    matches the group's default unit, restricted to visible groups. Time-based
    freshness/``now`` is intentionally not evaluated for this static summary.
    """
    if scope is None or scope.needle:
        scope = build_group_scope(
            session,
            q=None,
            collapse_units=scope.collapse_units if scope is not None else False,
        )
    listed_groups = 0
    comparable_groups = 0
    comparable_offers = 0
    for row in scope.rows:
        if scope.collapse_units:
            variants = row.unit_variants or (row,)
            listed_groups += 1
            comparable_variants = [
                variant
                for variant in variants
                if variant.comparable_offer_count >= 1
            ]
            if comparable_variants:
                comparable_groups += 1
                comparable_offers += sum(
                    variant.comparable_offer_count
                    for variant in comparable_variants
                )
            continue
        if not row.is_default_listed:
            continue
        listed_groups += 1
        if row.comparable_offer_count >= 1:
            comparable_groups += 1
            comparable_offers += row.comparable_offer_count
    return {
        "listed_groups": listed_groups,
        "comparable_groups": comparable_groups,
        "comparable_offers": comparable_offers,
    }


def _group_summaries_map(
    session: Session,
    groups: Sequence[_GroupRow],
    *,
    settings: Settings,
    now: datetime,
) -> dict[UUID, GroupView]:
    """Build list-page group summaries in one SQL aggregate/rank pass."""
    if not groups:
        return {}
    by_id = {group.id: group for group in groups}
    health, mapped_ids = _freshness_metadata(session)
    today = local_today(now, settings.schedule_timezone)
    fresh_expr = _offer_freshness_sql(
        now=now,
        settings=settings,
        health=health,
        tracked_sku_ids=mapped_ids,
        today=today,
    )
    comparable_expr = _offer_freshness_sql(
        now=now,
        settings=settings,
        health=health,
        tracked_sku_ids=mapped_ids,
        today=today,
        require_comparable=True,
    )
    comparable_confidence = ProductGroupMembership.confidence >= COMPARABLE_CONFIDENCE
    valid_special = and_(comparable_confidence, fresh_expr, comparable_expr)
    retailer_rank = case(
        (RetailerSku.retailer_id == "coles", 0),
        (RetailerSku.retailer_id == "aldi", 1),
        (RetailerSku.retailer_id == "woolworths", 2),
        (RetailerSku.retailer_id == "iga", 3),
        else_=99,
    )
    base = (
        select(
            ProductGroupMembership.group_id.label("group_id"),
            ProductGroupMembership.confidence.label("confidence"),
            RetailerSku.id.label("sku_id"),
            CurrentPrice.location_id.label("location_id"),
            valid_special.label("valid_special"),
            func.round(
                CurrentPrice.current_price_cents / ProductGroupMembership.base_quantity,
                4,
            ).label("unit_price"),
            CurrentPrice.current_price_cents.label("price_cents"),
            retailer_rank.label("retailer_rank"),
            func.concat(
                RetailerSku.retailer_id, "_", RetailerSku.external_sku
            ).label("public_id"),
        )
        .join(ProductGroup, ProductGroupMembership.group_id == ProductGroup.id)
        .join(RetailerSku, ProductGroupMembership.retailer_sku_id == RetailerSku.id)
        .join(Retailer, RetailerSku.retailer_id == Retailer.id)
        .join(CurrentPrice, CurrentPrice.retailer_sku_id == RetailerSku.id)
        .join(Location, Location.id == CurrentPrice.location_id)
        .where(
            ProductGroupMembership.group_id.in_(list(by_id)),
            ProductGroupMembership.active.is_(True),
            ProductGroupMembership.base_quantity.is_not(None),
            ProductGroupMembership.base_unit == ProductGroup.default_unit,
            RetailerSku.active.is_(True),
            Retailer.active.is_(True),
            Location.is_default.is_(True),
        )
        .subquery()
    )
    ranked = select(
        base.c.group_id,
        base.c.confidence,
        base.c.valid_special,
        base.c.sku_id,
        base.c.location_id,
        func.row_number()
        .over(
            partition_by=base.c.group_id,
            order_by=(
                case((base.c.valid_special, 0), else_=1),
                base.c.unit_price,
                base.c.price_cents,
                base.c.retailer_rank,
                base.c.public_id,
            ),
        )
        .label("rn"),
    ).subquery()
    summary_rows = session.execute(
        select(
            ranked.c.group_id,
            func.count().filter(ranked.c.confidence >= COMPARABLE_CONFIDENCE).label("offer_count"),
            func.count()
            .filter(
                and_(
                    ranked.c.confidence >= COMPARABLE_CONFIDENCE,
                    ranked.c.valid_special.is_(True),
                )
            )
            .label("fresh_offer_count"),
            func.count()
            .filter(ranked.c.confidence < COMPARABLE_CONFIDENCE)
            .label("similar_count"),
            func.max(
                case(
                    (
                        and_(
                            ranked.c.rn == 1,
                            ranked.c.valid_special.is_(True),
                            ranked.c.confidence >= COMPARABLE_CONFIDENCE,
                        ),
                        ranked.c.sku_id.cast(String),
                    )
                )
            ).label("cheapest_sku_id"),
            func.max(
                case(
                    (
                        and_(
                            ranked.c.rn == 1,
                            ranked.c.valid_special.is_(True),
                            ranked.c.confidence >= COMPARABLE_CONFIDENCE,
                        ),
                        ranked.c.location_id.cast(String),
                    )
                )
            ).label("cheapest_location_id"),
        ).group_by(ranked.c.group_id)
    ).all()

    winner_ids: dict[UUID, tuple[UUID, UUID]] = {}
    counts: dict[UUID, tuple[int, int, int]] = {}
    for (
        group_id,
        offer_count,
        fresh_offer_count,
        similar_count,
        cheapest_sku_id,
        cheapest_location_id,
    ) in summary_rows:
        counts[group_id] = (
            int(offer_count or 0),
            int(fresh_offer_count or 0),
            int(similar_count or 0),
        )
        if cheapest_sku_id and cheapest_location_id:
            winner_ids[group_id] = (
                UUID(str(cheapest_sku_id)),
                UUID(str(cheapest_location_id)),
            )

    cheapest_by_id: dict[tuple[UUID, UUID, UUID], OfferView] = {}
    if winner_ids:
        wanted = {
            (group_id, sku_id, location_id)
            for group_id, (sku_id, location_id) in winner_ids.items()
        }
        wanted_skus = list({sku_id for _, sku_id, _ in wanted})
        wanted_groups = list({group_id for group_id, _, _ in wanted})
        wanted_locations = list({location_id for _, _, location_id in wanted})
        full_stmt = (
            select(*_OFFER_COLUMNS)
            .join(RetailerSku, ProductGroupMembership.retailer_sku_id == RetailerSku.id)
            .join(Retailer, RetailerSku.retailer_id == Retailer.id)
            .join(CurrentPrice, CurrentPrice.retailer_sku_id == RetailerSku.id)
            .join(Location, Location.id == CurrentPrice.location_id)
            .join(
                PriceObservation,
                PriceObservation.id == CurrentPrice.last_observation_id,
            )
            .where(
                ProductGroupMembership.active.is_(True),
                ProductGroupMembership.base_quantity.is_not(None),
                ProductGroupMembership.group_id.in_(wanted_groups),
                RetailerSku.id.in_(wanted_skus),
                RetailerSku.active.is_(True),
                Retailer.active.is_(True),
                Location.is_default.is_(True),
                CurrentPrice.location_id.in_(wanted_locations),
            )
        )
        for row in session.execute(full_stmt).all():
            membership, sku, retailer, cp, location, raw_document_id, _rest = (
                _unpack_offer_row(row)
            )
            identity = (membership.group_id, sku.id, location.id)
            if identity not in wanted:
                continue
            offer = _offer_from_group_row(
                membership,
                sku,
                retailer,
                cp,
                location,
                raw_document_id,
                settings=settings,
                now=now,
                health=health,
                tracked=sku.id in mapped_ids,
                today=today,
            )
            cheapest_by_id[identity] = offer

    result: dict[UUID, GroupView] = {}
    for group in groups:
        offer_count, fresh_offer_count, similar_count = counts.get(
            group.id, (0, 0, 0)
        )
        winner = winner_ids.get(group.id)
        identity = (group.id, winner[0], winner[1]) if winner else None
        result[group.id] = GroupView(
            id=group.id,
            slug=group.slug,
            name=group.name,
            category=group.category,
            default_unit=group.default_unit,
            search_terms=list(group.search_terms or []),
            source=group.source,
            active=group.active,
            attributes=dict(group.attributes or {}),
            offer_count=offer_count,
            fresh_offer_count=fresh_offer_count,
            similar_count=similar_count,
            comparable=offer_count > 0,
            cheapest=cheapest_by_id.get(identity) if identity else None,
        )
    return result

def list_groups_page(
    session: Session,
    *,
    q: str | None = None,
    category: str | None = None,
    limit: int | None = None,
    offset: int = 0,
    settings: Settings | None = None,
    now: datetime | None = None,
    scope: GroupCatalogueScope | None = None,
    collapse_units: bool = False,
) -> tuple[list[GroupView], int]:
    settings = settings or Settings()
    now = _aware(now or datetime.now(timezone.utc))
    needle = q.strip() if q else ""
    if (
        scope is None
        or scope.needle != needle
        or scope.collapse_units != collapse_units
    ):
        scope = build_group_scope(
            session, q=q, collapse_units=collapse_units
        )
    rows = [
        row
        for row in scope.rows
        if not category or row.group.category == category
    ]
    total = len(rows)
    if limit is not None:
        rows = rows[offset : offset + limit]
    elif offset:
        rows = rows[offset:]
    groups = [row.group for row in rows]
    summaries = _group_summaries_map(session, groups, settings=settings, now=now)
    views: list[GroupView] = []
    for row in rows:
        view = summaries[row.group.id]
        if collapse_units:
            variants = row.unit_variants or (row,)
            view = replace(
                view,
                unit_variants=[_unit_variant_dict(variant) for variant in variants],
            )
        views.append(view)
    return views, int(total)


def normalize_specials_sort(sort: str | None) -> str:
    return sort if sort in ("discount", "unit", "ending") else "discount"


def _specials_unit_price_cents(item: _SpecialCandidate) -> float:
    return float(
        (Decimal(item.price_cents) / item.base_quantity).quantize(Decimal("0.0001"))
    )


def _specials_card_sort_key(item: _SpecialCandidate, sort_name: str) -> tuple:
    if sort_name == "unit":
        return (
            _specials_unit_price_cents(item),
            item.price_cents,
            _retailer_rank(item.retailer_id),
            item.sku_name,
            item.public_id,
        )
    if sort_name == "ending":
        return (
            item.valid_until is None,
            item.valid_until or date.max,
            item.sort_key,
        )
    return item.sort_key


@dataclass(frozen=True)
class SpecialsBase:
    """Collapsed specials candidates shared across filter/sort/page requests."""

    now: datetime
    candidates: tuple[_SpecialCandidate, ...]
    health: dict[str, int] = field(default_factory=dict)
    tracked_ids: frozenset[UUID] = field(default_factory=frozenset)
    today: date | None = None
    orders: dict[str, tuple[_SpecialCandidate, ...]] = field(default_factory=dict)


def _special_filter_and_signal():
    special_signal = or_(
        and_(
            CurrentPrice.regular_price_cents.is_not(None),
            CurrentPrice.regular_price_cents > CurrentPrice.current_price_cents,
        ),
        and_(
            CurrentPrice.promotion_label.is_not(None),
            CurrentPrice.promotion_label != "",
        ),
        and_(
            CurrentPrice.multibuy_quantity.is_not(None),
            CurrentPrice.multibuy_total_cents.is_not(None),
        ),
    )
    special_filter = and_(
        or_(
            CurrentPrice.offer_kind == "promotion",
            and_(
                CurrentPrice.regular_price_cents.is_not(None),
                CurrentPrice.regular_price_cents > CurrentPrice.current_price_cents,
            ),
        ),
        special_signal,
    )
    return special_filter


def build_specials_base(
    session: Session,
    *,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> SpecialsBase:
    settings = settings or Settings()
    now = _aware(now or datetime.now(timezone.utc))
    special_filter = _special_filter_and_signal()
    health, mapped_ids = _freshness_metadata(session)
    today = local_today(now, settings.schedule_timezone)
    fresh_expr = _offer_freshness_sql(
        now=now,
        settings=settings,
        health=health,
        tracked_sku_ids=mapped_ids,
        today=today,
        require_comparable=True,
    )
    # First pass: compact rows for every fresh special candidate. Filtering
    # freshness/comparability in SQL avoids decoding stale rows in Python.
    candidate_stmt = (
        select(
            ProductGroupMembership.group_id,
            ProductGroupMembership.base_quantity,
            ProductGroupMembership.base_unit,
            ProductGroupMembership.retailer_sku_id,
            RetailerSku.external_sku,
            RetailerSku.retailer_id,
            RetailerSku.name,
            RetailerSku.brand,
            RetailerSku.size_text,
            Retailer.name,
            CurrentPrice.current_price_cents,
            CurrentPrice.regular_price_cents,
            CurrentPrice.promotion_label,
            CurrentPrice.valid_until,
            CurrentPrice.location_id,
            ProductGroup.slug,
            ProductGroup.name,
            ProductGroup.category,
            ProductGroup.default_unit,
        )
        .join(ProductGroup, ProductGroupMembership.group_id == ProductGroup.id)
        .join(RetailerSku, ProductGroupMembership.retailer_sku_id == RetailerSku.id)
        .join(Retailer, RetailerSku.retailer_id == Retailer.id)
        .join(CurrentPrice, CurrentPrice.retailer_sku_id == RetailerSku.id)
        .join(Location, Location.id == CurrentPrice.location_id)
        .where(
            ProductGroupMembership.active.is_(True),
            ProductGroupMembership.base_quantity.is_not(None),
            ProductGroupMembership.confidence >= COMPARABLE_CONFIDENCE,
            ProductGroupMembership.base_unit == ProductGroup.default_unit,
            ProductGroup.active.is_(True),
            RetailerSku.active.is_(True),
            Retailer.active.is_(True),
            Location.is_default.is_(True),
            special_filter,
            fresh_expr,
        )
        .order_by(
            RetailerSku.id,
            CurrentPrice.location_id,
            ProductGroupMembership.confidence.desc(),
            ProductGroupMembership.source.desc(),
        )
    )
    rows = session.execute(candidate_stmt).all()
    seen: set[tuple[UUID, UUID]] = set()
    candidates: list[_SpecialCandidate] = []
    for row in rows:
        (
            group_id,
            base_quantity,
            base_unit,
            sku_id,
            external_sku,
            sku_retailer_id,
            sku_name,
            brand,
            size_text,
            retailer_name,
            price_cents,
            regular_price_cents,
            promotion_label,
            valid_until,
            location_id,
            group_slug,
            group_name,
            group_category,
            group_default_unit,
        ) = row
        if base_unit != group_default_unit:
            continue
        key = (sku_id, location_id)
        if key in seen:
            continue
        seen.add(key)
        discount_cents: int | None = None
        discount_percent: float | None = None
        if regular_price_cents is not None and regular_price_cents > price_cents:
            discount_cents = regular_price_cents - price_cents
            discount_percent = round(discount_cents / regular_price_cents * 100, 1)
        public_id = f"{sku_retailer_id}_{external_sku}"
        blob = "\n".join(
            str(value).lower()
            for value in (
                sku_name,
                brand,
                size_text,
                promotion_label,
                group_name,
                group_slug,
                group_category,
                retailer_name,
            )
            if value
        )
        candidates.append(
            _SpecialCandidate(
                sort_key=(
                    -(discount_percent or 0),
                    -(discount_cents or 0),
                    _retailer_rank(sku_retailer_id),
                    sku_name,
                    public_id,
                ),
                identity=(group_id, sku_id, location_id),
                retailer_id=sku_retailer_id,
                retailer_name=retailer_name,
                group_slug=group_slug,
                group_name=group_name,
                group_category=group_category,
                sku_name=sku_name,
                base_quantity=base_quantity,
                public_id=public_id,
                price_cents=price_cents,
                regular_price_cents=regular_price_cents,
                discount_percent=discount_percent,
                valid_until=valid_until,
                search_blobs=[blob],
            )
        )

    candidates.sort(key=lambda item: item.sort_key)
    collapsed: list[_SpecialCandidate] = []
    by_bucket: dict[tuple, _SpecialCandidate] = {}
    for candidate in candidates:
        bucket = candidate.bucket_key
        existing = by_bucket.get(bucket)
        if existing is not None:
            existing.variant_count += 1
            existing.search_blobs.extend(candidate.search_blobs)
            continue
        by_bucket[bucket] = candidate
        collapsed.append(candidate)
    return SpecialsBase(
        now=now,
        candidates=tuple(collapsed),
        health=health,
        tracked_ids=frozenset(mapped_ids),
        today=today,
        orders={
            "discount": tuple(collapsed),
            "unit": tuple(
                sorted(
                    collapsed,
                    key=lambda item: _specials_card_sort_key(item, "unit"),
                )
            ),
            "ending": tuple(
                sorted(
                    collapsed,
                    key=lambda item: _specials_card_sort_key(item, "ending"),
                )
            ),
        },
    )


def list_specials_page(
    session: Session,
    *,
    retailer_id: str | None = None,
    category: str | None = None,
    q: str | None = None,
    sort: str = "discount",
    limit: int | None = 200,
    offset: int = 0,
    settings: Settings | None = None,
    now: datetime | None = None,
    base: SpecialsBase | None = None,
) -> SpecialsPage:
    settings = settings or Settings()
    if base is None:
        base = build_specials_base(session, settings=settings, now=now)
    now = base.now
    health = base.health
    mapped_ids = base.tracked_ids
    today = base.today or local_today(now, settings.schedule_timezone)
    special_filter = _special_filter_and_signal()
    needle = q.strip() if q else ""
    tokens = needle.lower().split()
    sort_name = normalize_specials_sort(sort)

    def matches_query(item: _SpecialCandidate) -> bool:
        if not tokens:
            return True
        return any(
            all(token in blob for token in tokens) for blob in item.search_blobs
        )

    ordered_candidates = base.orders.get(sort_name, base.candidates)
    matching = [item for item in ordered_candidates if matches_query(item)]
    retailer_counts: dict[str, tuple[str, int]] = {}
    category_counts: dict[str, int] = {}
    for item in matching:
        if not category or item.group_category == category:
            name, count = retailer_counts.get(
                item.retailer_id, (item.retailer_name, 0)
            )
            retailer_counts[item.retailer_id] = (name, count + 1)
        if not retailer_id or item.retailer_id == retailer_id:
            category_counts[item.group_category] = (
                category_counts.get(item.group_category, 0) + 1
            )
    filtered = [
        item
        for item in matching
        if (not retailer_id or item.retailer_id == retailer_id)
        and (not category or item.group_category == category)
    ]
    if not base.orders:
        filtered.sort(key=lambda item: _specials_card_sort_key(item, sort_name))
    total = len(filtered)
    if limit is None:
        page = filtered[offset:]
    else:
        page = filtered[offset : offset + limit]
    specials: list[SpecialView] = []
    if page:
        identities = {item.identity for item in page}
        variant_counts = {item.identity: item.variant_count for item in page}
        page_sku_ids = list({item.identity[1] for item in page})
        page_location_ids = list({item.identity[2] for item in page})
        full_stmt = (
            select(
                *_OFFER_COLUMNS,
                ProductGroup.slug,
                ProductGroup.name,
                ProductGroup.category,
                ProductGroup.default_unit,
            )
            .join(ProductGroup, ProductGroupMembership.group_id == ProductGroup.id)
            .join(RetailerSku, ProductGroupMembership.retailer_sku_id == RetailerSku.id)
            .join(Retailer, RetailerSku.retailer_id == Retailer.id)
            .join(CurrentPrice, CurrentPrice.retailer_sku_id == RetailerSku.id)
            .join(Location, Location.id == CurrentPrice.location_id)
            .join(
                PriceObservation,
                PriceObservation.id == CurrentPrice.last_observation_id,
            )
            .where(
                RetailerSku.id.in_(page_sku_ids),
                CurrentPrice.location_id.in_(page_location_ids),
                special_filter,
            )
        )
        by_identity: dict[tuple[UUID, UUID, UUID], SpecialView] = {}
        for row in session.execute(full_stmt).all():
            (
                membership,
                sku,
                retailer,
                cp,
                location,
                raw_document_id,
                group_fields,
            ) = _unpack_offer_row(row)
            identity = (membership.group_id, sku.id, location.id)
            if identity not in identities:
                continue
            group_slug, group_name, group_category, _group_default_unit = group_fields
            offer = _offer_from_group_row(
                membership,
                sku,
                retailer,
                cp,
                location,
                raw_document_id,
                settings=settings,
                now=now,
                health=health,
                tracked=sku.id in mapped_ids,
                today=today,
            )
            regular = offer.regular_price_cents
            discount_cents = None
            discount_percent = None
            if regular is not None and regular > offer.price_cents:
                discount_cents = regular - offer.price_cents
                discount_percent = round(discount_cents / regular * 100, 1)
            by_identity[identity] = SpecialView(
                offer=offer,
                group_slug=group_slug,
                group_name=group_name,
                group_category=group_category,
                discount_cents=discount_cents,
                discount_percent=discount_percent,
                variant_count=variant_counts.get(identity, 1),
            )
        for item in page:
            view = by_identity.get(item.identity)
            if view is not None:
                specials.append(view)
    return SpecialsPage(
        specials=specials,
        total=total,
        retailer_counts=retailer_counts,
        category_counts=category_counts,
    )


def list_specials(
    session: Session,
    *,
    retailer_id: str | None = None,
    category: str | None = None,
    q: str | None = None,
    sort: str = "discount",
    settings: Settings | None = None,
    now: datetime | None = None,
) -> list[SpecialView]:
    return list_specials_page(
        session,
        retailer_id=retailer_id,
        category=category,
        q=q,
        sort=sort,
        limit=None,
        offset=0,
        settings=settings,
        now=now,
    ).specials


def list_groups(
    session: Session,
    *,
    q: str | None = None,
    category: str | None = None,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> list[GroupView]:
    groups, _total = list_groups_page(
        session,
        q=q,
        category=category,
        limit=None,
        offset=0,
        settings=settings,
        now=now,
    )
    return groups


def get_group_prices(
    session: Session,
    slug: str,
    *,
    location_id: UUID | str | None = None,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> GroupPrices | None:
    settings = settings or Settings()
    now = _aware(now or datetime.now(timezone.utc))
    row = session.execute(
        select(*_GROUP_COLUMNS).where(
            ProductGroup.slug == slug, ProductGroup.active.is_(True)
        )
    ).first()
    if row is None:
        return None
    group = _group_row(row)
    result = _group_prices_for(
        session,
        group,
        location_id=_as_uuid(location_id),
        settings=settings,
        now=now,
    )
    variants = group_unit_variants(session, group)
    return replace(
        result,
        group=replace(result.group, unit_variants=variants),
    )


def get_groups_prices(
    session: Session,
    slugs: Sequence[str],
    *,
    location_id: UUID | str | None = None,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> dict[str, GroupPrices]:
    """Fetch prices for several groups in one set of bounded queries."""
    unique_slugs = list(dict.fromkeys(slugs))
    if not unique_slugs:
        return {}
    settings = settings or Settings()
    now = _aware(now or datetime.now(timezone.utc))
    groups = [
        _group_row(row)
        for row in session.execute(
            select(*_GROUP_COLUMNS).where(
                ProductGroup.slug.in_(unique_slugs),
                ProductGroup.active.is_(True),
            )
        ).all()
    ]
    prices = _group_prices_map(
        session,
        groups,
        location_id=_as_uuid(location_id),
        settings=settings,
        now=now,
    )
    return {group.slug: prices[group.id] for group in groups}


def list_products(
    session: Session,
    *,
    q: str | None = None,
    retailer_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> tuple[list[ProductSummary], int]:
    settings = settings or Settings()
    now = _aware(now or datetime.now(timezone.utc))
    conditions = [RetailerSku.active.is_(True), Retailer.active.is_(True)]
    if retailer_id:
        conditions.append(RetailerSku.retailer_id == retailer_id)
    needle = q.strip() if q else ""
    pattern = f"%{needle}%" if needle else None
    if pattern is not None:
        conditions.append(RetailerSku.search_text.ilike(pattern))
    stmt = (
        select(
            RetailerSku.id,
            RetailerSku.retailer_id,
            RetailerSku.external_sku,
            RetailerSku.name,
            RetailerSku.brand,
            RetailerSku.size_text,
            RetailerSku.pack_quantity,
            RetailerSku.pack_unit,
            RetailerSku.product_url,
            RetailerSku.image_url,
            RetailerSku.category_path,
            RetailerSku.lifecycle_status,
            RetailerSku.last_seen_at,
            RetailerSku.last_verified_at,
            RetailerSku.missing_since,
            RetailerSku.missing_sweeps,
            RetailerSku.withdrawn_at,
            RetailerSku.removal_reason,
            Retailer.id,
            Retailer.name,
            Location.id,
            Location.name,
            CurrentPrice.current_price_cents,
            CurrentPrice.regular_price_cents,
            CurrentPrice.currency,
            CurrentPrice.offer_kind,
            CurrentPrice.promotion_type,
            CurrentPrice.promotion_label,
            CurrentPrice.valid_from,
            CurrentPrice.valid_until,
            CurrentPrice.availability,
            CurrentPrice.multibuy_quantity,
            CurrentPrice.multibuy_total_cents,
            CurrentPrice.retailer_store_id,
            CurrentPrice.store_context,
            CurrentPrice.source_type,
            CurrentPrice.observed_at,
            CurrentPrice.last_checked_at,
            CurrentPrice.last_run_id,
            PriceObservation.raw_document_id,
        )
        .join(Retailer, RetailerSku.retailer_id == Retailer.id)
        .outerjoin(
            Location,
            and_(
                Location.retailer_id == RetailerSku.retailer_id,
                Location.is_default.is_(True),
            ),
        )
        .outerjoin(
            CurrentPrice,
            and_(
                CurrentPrice.retailer_sku_id == RetailerSku.id,
                CurrentPrice.location_id == Location.id,
            ),
        )
        .outerjoin(
            PriceObservation,
            PriceObservation.id == CurrentPrice.last_observation_id,
        )
        .where(*conditions)
    )
    count_stmt = (
        select(func.count())
        .select_from(RetailerSku)
        .join(Retailer, RetailerSku.retailer_id == Retailer.id)
        .where(*conditions)
    )
    total = session.scalar(count_stmt) or 0
    if pattern is not None:
        relevance = case(
            (
                or_(
                    RetailerSku.name.ilike(needle),
                    RetailerSku.external_sku.ilike(needle),
                ),
                0,
            ),
            (RetailerSku.name.ilike(f"{needle}%"), 1),
            (RetailerSku.name.ilike(pattern), 2),
            (
                or_(
                    RetailerSku.brand.ilike(pattern),
                    RetailerSku.external_sku.ilike(f"{needle}%"),
                ),
                3,
            ),
            (
                or_(
                    RetailerSku.size_text.ilike(pattern),
                    RetailerSku.external_sku.ilike(pattern),
                ),
                4,
            ),
            else_=5,
        )
        ordered = stmt.order_by(
            relevance,
            RetailerSku.retailer_id,
            RetailerSku.name,
            RetailerSku.external_sku,
            RetailerSku.id,
        )
    else:
        ordered = stmt.order_by(RetailerSku.retailer_id, RetailerSku.name)
    if pattern is not None:
        page_stmt = ordered.add_columns(
            func.count().over().label("_total_count")
        ).offset(offset).limit(limit)
        page_rows = session.execute(page_stmt).all()
        if page_rows:
            total = int(page_rows[0][-1])
            rows = [tuple(row[:-1]) for row in page_rows]
        else:
            total = (session.scalar(count_stmt) or 0) if offset else 0
            rows = []
    else:
        total = session.scalar(count_stmt) or 0
        rows = session.execute(ordered.offset(offset).limit(limit)).all()
    sku_ids = [row[0] for row in rows]
    group_map: dict[UUID, tuple[str, str, Decimal]] = {}
    if sku_ids:
        membership_rows = session.execute(
            select(
                ProductGroupMembership.retailer_sku_id,
                ProductGroup.slug,
                ProductGroup.name,
                ProductGroupMembership.confidence,
            )
            .join(ProductGroup, ProductGroupMembership.group_id == ProductGroup.id)
            .where(
                ProductGroupMembership.retailer_sku_id.in_(sku_ids),
                ProductGroupMembership.active.is_(True),
                ProductGroup.active.is_(True),
            )
            .order_by(
                ProductGroupMembership.confidence.desc(),
                ProductGroupMembership.source.desc(),
            )
        ).all()
        for member_sku_id, slug, name, confidence in membership_rows:
            group_map.setdefault(member_sku_id, (slug, name, confidence))
    health, tracked_ids = _freshness_metadata(session)
    results: list[ProductSummary] = []
    for (
        sku_id,
        sku_retailer_id,
        external_sku,
        sku_name,
        brand,
        size_text,
        sku_pack_quantity,
        sku_pack_unit,
        product_url,
        image_url,
        category_path,
        lifecycle_status,
        last_seen_at,
        last_verified_at,
        missing_since,
        missing_sweeps,
        withdrawn_at,
        removal_reason,
        retailer_id_,
        retailer_name,
        location_id,
        location_name,
        current_price_cents,
        regular_price_cents,
        currency,
        offer_kind,
        promotion_type,
        promotion_label,
        valid_from,
        valid_until,
        availability,
        multibuy_quantity,
        multibuy_total_cents,
        retailer_store_id,
        store_context,
        source_type,
        observed_at,
        last_checked_at,
        last_run_id,
        raw_document_id,
    ) in rows:
        g_slug, g_name, g_conf = group_map.get(sku_id, (None, None, None))
        current = None
        if observed_at is not None and location_id is not None:
            tracked = sku_id in tracked_ids
            freshness = _freshness_for(
                source_type=source_type,
                availability=availability,
                observed_at=observed_at,
                last_checked_at=last_checked_at,
                valid_until=valid_until,
                now=now,
                retailer_id=retailer_id_,
                health=health,
                settings=settings,
                tracked=tracked,
            )
            current = ProductPriceView(
                location_id=location_id,
                location_name=location_name,
                price_cents=current_price_cents,
                regular_price_cents=regular_price_cents,
                currency=currency,
                offer_kind=offer_kind,
                promotion_type=promotion_type,
                promotion_label=promotion_label,
                valid_from=valid_from,
                valid_until=valid_until,
                availability=availability,
                multibuy_quantity=multibuy_quantity,
                multibuy_total_cents=multibuy_total_cents,
                retailer_store_id=retailer_store_id,
                store_context=store_context,
                source_type=source_type,
                observed_at=observed_at,
                last_checked_at=last_checked_at,
                freshness=freshness,
                is_stale=freshness != "fresh",
                raw_document_id=raw_document_id,
                run_id=last_run_id,
                freshness_tier=(
                    "tracked"
                    if tracked
                    else ("manual" if source_type == "manual" else "catalogue")
                ),
                is_comparable=_is_comparable(
                    source_type=source_type,
                    freshness=freshness,
                    tracked=tracked,
                    last_checked_at=last_checked_at,
                    observed_at=observed_at,
                    now=now,
                    settings=settings,
                ),
            )
        results.append(
            ProductSummary(
                public_id=f"{sku_retailer_id}_{external_sku}",
                retailer_id=retailer_id_,
                retailer_name=retailer_name,
                external_sku=external_sku,
                name=sku_name,
                brand=brand,
                size_text=size_text,
                pack_quantity=sku_pack_quantity,
                pack_unit=sku_pack_unit,
                product_url=product_url,
                image_url=image_url,
                category_path=category_path,
                group_slug=g_slug,
                group_name=g_name,
                group_confidence=g_conf,
                current=current,
                lifecycle_status=lifecycle_status,
                last_seen_at=last_seen_at,
                last_verified_at=last_verified_at,
                missing_since=missing_since,
                missing_sweeps=missing_sweeps,
                withdrawn_at=withdrawn_at,
                removal_reason=removal_reason,
            )
        )
    return results, int(total)

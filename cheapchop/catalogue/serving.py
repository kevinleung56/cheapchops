"""Materialized, versioned serving snapshot for the catalogue group list."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

SNAPSHOT_VERSION = 1


def _dt(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


@dataclass(frozen=True)
class _GroupRow:
    id: str
    slug: str
    name: str
    category: str
    default_unit: str
    search_terms: list | None
    source: str
    active: bool
    attributes: dict | None


@dataclass(frozen=True)
class _ScopeRow:
    group: _GroupRow
    member_count: int
    comparable_offer_count: int
    member_match_count: int = 0
    match_tier: int = 0
    unit_variants: tuple["_ScopeRow", ...] = ()

    @property
    def is_default_listed(self) -> bool:
        return self.group.source == "curated" or (
            self.member_count >= 2 and self.comparable_offer_count >= 1
        )


_UNIT_SUFFIX_RE = re.compile(r"^(.+) \((kg|L|each)\)$")
_UNIT_ORDER = {"kg": 0, "L": 1, "each": 2}


def _unit_suffix(name: str) -> str | None:
    match = _UNIT_SUFFIX_RE.match(name or "")
    return match.group(2) if match else None


def _unit_family_base_name(name: str) -> str:
    match = _UNIT_SUFFIX_RE.match(name or "")
    if match:
        return match.group(1).strip()
    return name or ""


def _unit_family_key(category: str, name: str) -> tuple[str, str]:
    return (category, _unit_family_base_name(name).lower())


def _unit_variant_dict(row: _ScopeRow) -> dict[str, Any]:
    return {
        "slug": row.group.slug,
        "name": row.group.name,
        "default_unit": row.group.default_unit,
        "comparable_offer_count": row.comparable_offer_count,
        "member_count": row.member_count,
    }


def _unit_representative_sort_key(row: _ScopeRow) -> tuple:
    return (
        0 if _unit_suffix(row.group.name) is None else 1,
        -row.comparable_offer_count,
        -row.member_count,
        row.group.slug,
    )


def _unit_variant_sort_key(row: _ScopeRow, representative_id: str) -> tuple:
    suffix = _unit_suffix(row.group.name)
    unit_rank = _UNIT_ORDER.get(suffix or row.group.default_unit, 99)
    return (
        0 if row.group.id == representative_id else 1,
        -row.comparable_offer_count,
        unit_rank,
        row.group.slug,
    )


def _collapse_unit_families(rows: list[_ScopeRow]) -> list[_ScopeRow]:
    families: dict[tuple[str, str], list[_ScopeRow]] = {}
    family_order: list[tuple[str, str]] = []
    for row in rows:
        key = _unit_family_key(row.group.category, row.group.name)
        if key not in families:
            families[key] = []
            family_order.append(key)
        families[key].append(row)
    collapsed: list[_ScopeRow] = []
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
            _ScopeRow(
                group=representative.group,
                member_count=representative.member_count,
                comparable_offer_count=representative.comparable_offer_count,
                member_match_count=representative.member_match_count,
                match_tier=representative.match_tier,
                unit_variants=variants,
            )
        )
    return collapsed


def _is_barcode_query(value: str) -> bool:
    cleaned = re.sub(r"[\s-]", "", value or "")
    return bool(cleaned) and cleaned.isdigit() and 8 <= len(cleaned) <= 14


def _gtin_group_in_scope(group: _GroupRow, needle: str) -> bool:
    is_gtin = (group.source != "curated") and (
        (group.slug or "").startswith("gtin-")
        or bool((group.attributes or {}).get("gtin"))
    )
    return (
        not is_gtin
        or _is_barcode_query(needle)
        or (needle or "").strip().lower().startswith("gtin")
    )


def _member_match_is_meaningful(match_count: int, member_count: int) -> bool:
    if match_count <= 0:
        return False
    return match_count >= 2 or match_count * 2 >= member_count


def build_groups_snapshot(
    session,
    *,
    settings=None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build the versioned group-card serving snapshot from Postgres."""
    from sqlalchemy import select

    from cheapchop.api.serializers import _group_json
    from cheapchop.catalogue.queries import (
        _group_summaries_map,
        build_group_scope_base,
    )
    from cheapchop.models import ProductGroupMembership, RetailerSku
    from cheapchop.settings import Settings

    settings = settings or Settings()
    built_at = now or datetime.now(timezone.utc)
    base = build_group_scope_base(session)
    groups = [row[0] for row in base.rows if _gtin_group_in_scope(row[0], "")]
    included_ids = {group.id for group in groups}
    views = _group_summaries_map(session, groups, settings=settings, now=built_at)

    member_texts: dict[str, list[str]] = {}
    group_ids = [group.id for group in groups]
    if group_ids:
        rows = session.execute(
            select(
                ProductGroupMembership.group_id,
                RetailerSku.name,
                RetailerSku.brand,
                RetailerSku.size_text,
            )
            .join(RetailerSku, ProductGroupMembership.retailer_sku_id == RetailerSku.id)
            .where(
                ProductGroupMembership.active.is_(True),
                ProductGroupMembership.group_id.in_(group_ids),
                RetailerSku.active.is_(True),
            )
        ).all()
        for group_id, name, brand, size_text in rows:
            text = f"{name or ''}\x1f{brand or ''}\x1f{size_text or ''}".lower()
            member_texts.setdefault(str(group_id), []).append(text)

    rows_payload = []
    for group, member_count, comparable_count in base.rows:
        if group.id not in included_ids:
            continue
        view = views.get(group.id)
        if view is None:
            continue
        card = _group_json(view)
        card["unit_variants"] = []
        rows_payload.append(
            {
                "id": str(group.id),
                "slug": group.slug,
                "member_count": int(member_count),
                "comparable_offer_count": int(comparable_count),
                "member_texts": member_texts.get(str(group.id), []),
                "card": card,
            }
        )
    return {
        "version": SNAPSHOT_VERSION,
        "built_at": built_at.isoformat(),
        "rows": rows_payload,
    }


def _snapshot_scope(
    snapshot_rows: list[dict[str, Any]],
    *,
    needle: str,
    collapse_units: bool,
) -> list[_ScopeRow]:
    needle_lower = needle.lower()
    token_pattern = (
        re.compile(rf"(?<![a-z0-9]){re.escape(needle_lower)}(?![a-z0-9])")
        if needle_lower
        else None
    )
    parsed = []
    for row in snapshot_rows:
        card = row["card"]
        group = _GroupRow(
            id=row["id"],
            slug=card["slug"],
            name=card["name"],
            category=card["category"],
            default_unit=card["default_unit"],
            search_terms=card["search_terms"],
            source=card["source"],
            active=card["active"],
            attributes=card["attributes"],
        )
        parsed.append(
            (
                group,
                int(row["member_count"]),
                int(row["comparable_offer_count"]),
                row["member_texts"],
            )
        )

    family_member_totals: dict[tuple[str, str], int] = {}
    family_comparable_totals: dict[tuple[str, str], int] = {}
    if collapse_units:
        for group, member_count, comparable_count, _texts in parsed:
            family_key = _unit_family_key(group.category, group.name)
            family_member_totals[family_key] = (
                family_member_totals.get(family_key, 0) + member_count
            )
            family_comparable_totals[family_key] = (
                family_comparable_totals.get(family_key, 0) + comparable_count
            )

    scope_rows: list[_ScopeRow] = []
    for group, member_count, comparable_count, texts in parsed:
        if not _gtin_group_in_scope(group, needle):
            continue
        member_match_count = (
            sum(1 for text in texts if needle_lower in text) if needle else 0
        )
        if group.source != "curated" and member_count < 1:
            continue
        visible_member_count = member_count
        visible_comparable_count = comparable_count
        if collapse_units:
            family_key = _unit_family_key(group.category, group.name)
            visible_member_count = family_member_totals.get(family_key, member_count)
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
            elif _member_match_is_meaningful(member_match_count, visible_member_count):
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
            _ScopeRow(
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
    return scope_rows


def _summary_from_scope(
    scope_rows: list[_ScopeRow], *, collapse_units: bool
) -> dict[str, int]:
    listed_groups = 0
    comparable_groups = 0
    comparable_offers = 0
    for row in scope_rows:
        if collapse_units:
            variants = row.unit_variants or (row,)
            listed_groups += 1
            comparable_variants = [
                variant for variant in variants if variant.comparable_offer_count >= 1
            ]
            if comparable_variants:
                comparable_groups += 1
                comparable_offers += sum(
                    variant.comparable_offer_count for variant in comparable_variants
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


GROUP_SORTS = ("browse", "name", "unit", "offers", "recent")


def _parse_iso_timestamp(value: Any) -> float:
    if not isinstance(value, str) or not value:
        return 0.0
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _sort_group_rows(
    scope_rows: list[_ScopeRow],
    cards_by_slug: dict[str, dict[str, Any]],
    sort: str,
) -> list[_ScopeRow]:
    if sort not in GROUP_SORTS or sort == "browse":
        return scope_rows

    def variant_cards(row: _ScopeRow) -> list[dict[str, Any]]:
        variants = row.unit_variants or (row,)
        return [
            cards_by_slug[variant.group.slug]
            for variant in variants
            if variant.group.slug in cards_by_slug
        ]

    def cheapest_offer(row: _ScopeRow) -> dict[str, Any] | None:
        offers = [
            card.get("cheapest")
            for card in variant_cards(row)
            if isinstance(card.get("cheapest"), dict)
        ]
        if not offers:
            return None
        return min(
            offers,
            key=lambda offer: (
                offer.get("unit_price_cents") is None,
                float(offer.get("unit_price_cents") or float("inf")),
                int(offer.get("price_cents") or 0),
            ),
        )

    if sort == "name":
        return sorted(scope_rows, key=lambda row: (row.group.name.lower(), row.group.slug))
    if sort == "unit":
        def unit_key(row: _ScopeRow) -> tuple:
            offer = cheapest_offer(row)
            unit = offer.get("unit_price_cents") if offer else None
            return (
                unit is None,
                float(unit) if unit is not None else float("inf"),
                row.group.name.lower(),
                row.group.slug,
            )
        return sorted(scope_rows, key=unit_key)
    if sort == "offers":
        def offers_key(row: _ScopeRow) -> tuple:
            variants = row.unit_variants or (row,)
            count = sum(int(variant.comparable_offer_count) for variant in variants)
            return (-count, row.group.name.lower(), row.group.slug)
        return sorted(scope_rows, key=offers_key)
    if sort == "recent":
        def recent_key(row: _ScopeRow) -> tuple:
            versions = [
                _parse_iso_timestamp(
                    offer.get("last_checked_at") or offer.get("observed_at")
                )
                for card in variant_cards(row)
                for offer in [card.get("cheapest")]
                if isinstance(offer, dict)
            ]
            latest = max(versions) if versions else 0.0
            return (-latest, row.group.name.lower(), row.group.slug)
        return sorted(scope_rows, key=recent_key)
    return scope_rows


def build_groups_from_snapshot(
    snapshot: dict[str, Any],
    *,
    q: str | None = None,
    category: str | None = None,
    limit: int | None = None,
    offset: int = 0,
    collapse_units: bool = False,
    sort: str = "browse",
) -> dict[str, Any]:
    """Serve a /v1/groups response entirely from a materialized snapshot."""
    rows = snapshot.get("rows") or []
    needle = (q or "").strip()
    scope_rows = _snapshot_scope(rows, needle=needle, collapse_units=collapse_units)

    counts: dict[str, int] = {}
    for row in scope_rows:
        cat = row.group.category
        counts[cat] = counts.get(cat, 0) + 1
    categories = [{"category": name, "count": counts[name]} for name in sorted(counts)]

    cards_by_slug = {row["card"]["slug"]: row["card"] for row in rows}
    filtered = [
        row for row in scope_rows if not category or row.group.category == category
    ]
    filtered = _sort_group_rows(filtered, cards_by_slug, sort)
    total = len(filtered)
    if limit is not None:
        page_rows = filtered[offset : offset + limit]
    elif offset:
        page_rows = filtered[offset:]
    else:
        page_rows = filtered

    page_cards = []
    for row in page_rows:
        card = cards_by_slug.get(row.group.slug)
        if card is None:
            continue
        if collapse_units:
            card = dict(card)
            variants = row.unit_variants or (row,)
            card["unit_variants"] = [
                _unit_variant_dict(variant) for variant in variants
            ]
        page_cards.append(dict(card))

    default_scope = (
        scope_rows
        if not needle
        else _snapshot_scope(rows, needle="", collapse_units=collapse_units)
    )
    return {
        "groups": page_cards,
        "count": len(page_cards),
        "total": total,
        "categories": categories,
        "summary": _summary_from_scope(default_scope, collapse_units=collapse_units),
    }


def write_groups_snapshot(
    cache_dir=None,
    *,
    settings=None,
    session_factory=None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build and atomically publish the group serving snapshot file."""
    import json
    import os
    from pathlib import Path

    if settings is None:
        from cheapchop.settings import Settings

        settings = Settings()
    target_dir = Path(cache_dir) if cache_dir is not None else settings.read_cache_dir
    if target_dir is None:
        raise ValueError("read_cache_dir is not configured")
    if session_factory is None:
        from cheapchop.db import create_db_engine, create_session_factory

        session_factory = create_session_factory(create_db_engine(settings.database_url))
    with session_factory() as session:
        snapshot = build_groups_snapshot(session, settings=settings, now=now)
    encoded = json.dumps(
        snapshot, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode("utf-8")
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / "groups-serving.v1.json"
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    tmp.write_bytes(encoded)
    os.replace(tmp, target)
    return snapshot


_HIERARCHY_CATEGORY_LABELS = {
    "produce": "Produce",
    "protein": "Protein",
    "dairy": "Dairy",
    "bakery": "Bakery",
    "pantry": "Pantry",
    "other": "Other",
}
_HIERARCHY_CATEGORY_ORDER = ["produce", "protein", "dairy", "bakery", "pantry", "other"]


def build_hierarchy_from_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Derive a category -> family hierarchy from the serving snapshot."""
    rows = _snapshot_scope(snapshot.get("rows") or [], needle="", collapse_units=True)
    cards_by_slug = {row["card"]["slug"]: row["card"] for row in (snapshot.get("rows") or [])}
    by_category: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        category = row.group.category or "other"
        card = cards_by_slug.get(row.group.slug) or {}
        variants = row.unit_variants or (row,)
        entry = {
            "slug": row.group.slug,
            "name": row.group.name,
            "default_unit": row.group.default_unit,
            "source": row.group.source,
            "comparable": any(v.comparable_offer_count >= 1 for v in variants),
            "offer_count": int(card.get("offer_count", sum(v.comparable_offer_count for v in variants))),
            "fresh_offer_count": int(card.get("fresh_offer_count", 0)),
            "unit_variants": [
                {
                    "slug": v.group.slug,
                    "name": v.group.name,
                    "default_unit": v.group.default_unit,
                    "comparable_offer_count": v.comparable_offer_count,
                }
                for v in variants
            ]
            if len(variants) > 1
            else [],
        }
        by_category.setdefault(category, []).append(entry)

    def category_sort_key(category: str) -> tuple[int, str]:
        if category in _HIERARCHY_CATEGORY_ORDER:
            return (_HIERARCHY_CATEGORY_ORDER.index(category), category)
        return (len(_HIERARCHY_CATEGORY_ORDER), category)

    categories = []
    for category in sorted(by_category, key=category_sort_key):
        groups = sorted(by_category[category], key=lambda item: (item["name"], item["slug"]))
        categories.append(
            {
                "category": category,
                "label": _HIERARCHY_CATEGORY_LABELS.get(category, category.title()),
                "group_count": len(groups),
                "groups": groups,
            }
        )
    return {
        "categories": categories,
        "total_groups": sum(item["group_count"] for item in categories),
    }

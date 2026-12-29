"""Shared JSON serializers for API read models."""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from cheapchop.catalogue.queries import GroupView, ItemView, OfferView


def _dt(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _date(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _float(value: Decimal | None) -> float | None:
    return float(value) if value is not None else None


_UPLOAD_1500_RE = re.compile(r"/upload/w_1500,h_1500,")


def _thumbnail_image_url(url: str | None) -> str | None:
    """Request display-sized CDN images instead of 1500x1500 originals."""
    if not url:
        return url
    if "cdn.metcash.media/" in url or "res.cloudinary.com/projectmerlin/" in url:
        return _UPLOAD_1500_RE.sub("/upload/w_300,h_300,", url, count=1)
    return url


def _item_json(item: ItemView) -> dict[str, Any]:
    return {
        "slug": item.slug,
        "name": item.name,
        "category": item.category,
        "default_unit": item.default_unit,
        "search_terms": item.search_terms,
        "active": item.active,
        "mapped_offer_count": item.mapped_offer_count,
    }


def _offer_json(offer: OfferView) -> dict[str, Any]:
    return {
        "public_id": offer.public_id,
        "retailer_id": offer.retailer_id,
        "retailer_name": offer.retailer_name,
        "name": offer.name,
        "brand": offer.brand,
        "size_text": offer.size_text,
        "product_url": offer.product_url,
        "image_url": _thumbnail_image_url(offer.image_url),
        "pack_quantity": _float(offer.pack_quantity),
        "pack_unit": offer.pack_unit,
        "base_quantity": _float(offer.base_quantity),
        "base_unit": offer.base_unit,
        "location_id": str(offer.location_id),
        "location_name": offer.location_name,
        "price_cents": offer.price_cents,
        "regular_price_cents": offer.regular_price_cents,
        "unit_price_cents": offer.unit_price_cents,
        "currency": offer.currency,
        "offer_kind": offer.offer_kind,
        "promotion_type": offer.promotion_type,
        "promotion_label": offer.promotion_label,
        "valid_from": _date(offer.valid_from),
        "valid_until": _date(offer.valid_until),
        "availability": offer.availability,
        "multibuy_quantity": offer.multibuy_quantity,
        "multibuy_total_cents": offer.multibuy_total_cents,
        "retailer_store_id": offer.retailer_store_id,
        "store_context": offer.store_context,
        "source_type": offer.source_type,
        "observed_at": _dt(offer.observed_at),
        "last_checked_at": _dt(offer.last_checked_at),
        "freshness": offer.freshness,
        "is_stale": offer.is_stale,
        "raw_document_id": str(offer.raw_document_id) if offer.raw_document_id else None,
        "run_id": str(offer.run_id) if offer.run_id else None,
        "confidence": _float(offer.confidence),
        "freshness_tier": offer.freshness_tier,
        "is_comparable": offer.is_comparable,
        "variant": offer.variant,
    }


def _group_json(group: GroupView) -> dict[str, Any]:
    return {
        "slug": group.slug,
        "name": group.name,
        "category": group.category,
        "default_unit": group.default_unit,
        "search_terms": group.search_terms,
        "source": group.source,
        "active": group.active,
        "attributes": group.attributes,
        "offer_count": group.offer_count,
        "fresh_offer_count": group.fresh_offer_count,
        "similar_count": group.similar_count,
        "comparable": group.comparable,
        "cheapest": _offer_json(group.cheapest) if group.cheapest else None,
        "unit_variants": group.unit_variants,
    }

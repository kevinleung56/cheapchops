"""Woolworths adapter backed by the public Shopify Storefront GraphQL API."""
from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from cheapchop.ingestion.adapters.base import (
    ParseError,
    PlanContext,
    RawResponse,
    SourceAdapter,
)
from cheapchop.ingestion.packsize import parse_pack_size
from cheapchop.ingestion.schemas import FetchRequest, SourceOffer
from cheapchop.ingestion.woolworths import (
    DEFAULT_API_VERSION,
    DEFAULT_BASE_URL,
    DEFAULT_STATE,
    build_catalogue_request,
    parse_catalogue_payload,
)

_PACK_UNIT_MAP = {
    "G": "g",
    "KG": "kg",
    "ML": "mL",
    "L": "L",
    "ITEM": "each",
}
_REFERENCE_UNIT_MAP = {
    "G": "g",
    "KG": "kg",
    "ML": "ml",
    "L": "l",
    "ITEM": "each",
}
_PAGE_RE = re.compile(r"page=(\d+)$")
_EACH_RE = re.compile(r"\beach\b", re.IGNORECASE)
_WEIGHT_RANGE_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:kg|g)?\s*[-\u2013]\s*\d+(?:\.\d+)?\s*(?:kg|g)"
    r"|\d+(?:\.\d+)?\s*(?:kg|g)\s*\+",
    re.IGNORECASE,
)
_SIZE_X_COUNT_RE = re.compile(
    r"(?<![\d.])(\d+(?:\.\d+)?)\s*(kg|kgs?|g|gms?|grams?|mls?|millilitres?|litres?|l|lt)\s*[x\u00d7]\s*(\d+)\b",
    re.IGNORECASE,
)
_TITLE_UNIT_MAP = {
    "g": "g",
    "gm": "g",
    "gms": "g",
    "gram": "g",
    "grams": "g",
    "kg": "kg",
    "kgs": "kg",
    "ml": "mL",
    "mls": "mL",
    "millilitre": "mL",
    "millilitres": "mL",
    "l": "L",
    "lt": "L",
    "litre": "L",
    "litres": "L",
}


def _to_cents(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        amount = Decimal(str(value)) * 100
    except (InvalidOperation, TypeError, ValueError):
        return None
    return int(amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _decimal_text(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _canonical_pack(quantity: Decimal, unit: str) -> tuple[Decimal, str]:
    if unit in ("g", "kg"):
        grams = quantity * 1000 if unit == "kg" else quantity
        if grams >= Decimal("1000"):
            return grams / Decimal("1000"), "kg"
        return grams, "g"
    if unit in ("mL", "L"):
        millilitres = quantity * 1000 if unit == "L" else quantity
        if millilitres >= Decimal("1000"):
            return millilitres / Decimal("1000"), "L"
        return millilitres, "mL"
    if unit == "each":
        return quantity, "each"
    return quantity, unit


def _measurement_pack(variant: dict[str, Any]) -> tuple[Decimal | None, str | None]:
    measurement = variant.get("unitPriceMeasurement")
    if not isinstance(measurement, dict):
        return None, None
    raw_quantity = measurement.get("quantityValue")
    if raw_quantity is None:
        return None, None
    unit = _PACK_UNIT_MAP.get(str(measurement.get("quantityUnit") or "").upper())
    if unit is None:
        return None, None
    try:
        quantity = Decimal(str(raw_quantity))
    except (InvalidOperation, TypeError, ValueError):
        return None, None
    if quantity <= 0:
        return None, None
    return _canonical_pack(quantity, unit)


def _title_pack(title: str) -> tuple[Decimal | None, str | None]:
    text = title or ""
    cleaned = _WEIGHT_RANGE_RE.sub(" ", text)
    size_x_count = _SIZE_X_COUNT_RE.search(cleaned)
    if size_x_count:
        unit = _TITLE_UNIT_MAP.get(size_x_count.group(2).lower())
        if unit is not None:
            quantity = Decimal(size_x_count.group(1)) * Decimal(size_x_count.group(3))
            if quantity > 0:
                return _canonical_pack(quantity, unit)
    title_quantity, title_unit = parse_pack_size(cleaned)
    if title_quantity is not None and title_unit is not None and title_quantity > 0:
        return _canonical_pack(title_quantity, title_unit)
    if _EACH_RE.search(text):
        return Decimal("1"), "each"
    return None, None


def _pack_for_offer(
    title: str, variant: dict[str, Any]
) -> tuple[Decimal | None, str | None]:
    quantity, unit = _measurement_pack(variant)
    if quantity is not None and unit is not None:
        return quantity, unit
    return _title_pack(title)


def _format_size(quantity: Decimal | None, unit: str | None) -> str | None:
    if quantity is None or unit is None:
        return None
    if unit == "each":
        if quantity == Decimal("1"):
            return "Each"
        if quantity == quantity.to_integral_value():
            return f"{int(quantity)} pack"
        return f"{_decimal_text(quantity)} each"
    if unit == "g":
        return f"{_decimal_text(quantity)} g"
    if unit == "kg":
        return f"{_decimal_text(quantity)} kg"
    if unit == "mL":
        return f"{_decimal_text(quantity)} mL"
    if unit == "L":
        return f"{_decimal_text(quantity)} L"
    return f"{_decimal_text(quantity)} {unit}"


def _unit_price(variant: dict[str, Any]) -> tuple[Decimal | None, str | None]:
    raw_price = variant.get("unitPrice")
    amount = raw_price.get("amount") if isinstance(raw_price, dict) else None
    cents = _to_cents(amount)
    if cents is None:
        return None, None
    measurement = variant.get("unitPriceMeasurement")
    measure = None
    if isinstance(measurement, dict):
        ref_unit = _REFERENCE_UNIT_MAP.get(
            str(measurement.get("referenceUnit") or "").upper()
        )
        ref_value = measurement.get("referenceValue")
        if ref_unit is not None and ref_value is not None:
            try:
                ref_decimal = Decimal(str(ref_value))
            except (InvalidOperation, TypeError, ValueError):
                ref_decimal = None
            if ref_decimal is not None:
                measure = f"{_decimal_text(ref_decimal)}{ref_unit}"
    return Decimal(cents), measure


def _category_path(tags: list[str]) -> str | None:
    browse = [
        tag.split(":", 1)[1]
        for tag in tags
        if isinstance(tag, str) and tag.startswith("browse:")
    ]
    if not browse:
        return None
    longest = max(browse, key=len)
    parts = [
        part.replace("-", " ").title()
        for part in longest.split("--")
        if part.strip()
    ]
    return " > ".join(parts) if parts else None


def _vendor(value: Any) -> str | None:
    text = str(value or "").strip()
    return text or None


class WoolworthsAdapter(SourceAdapter):
    source_id = "woolworths"
    retailer_id = "woolworths"
    source_type = "retailer_api"
    adapter_version = "woolworths-1"
    parser_version = 1
    stale_after_minutes = None

    def __init__(self, config: dict[str, Any] | None = None):
        self.config = config or {}
        self.base_url = str(
            self.config.get("base_url") or DEFAULT_BASE_URL
        ).rstrip("/")
        self.api_version = str(
            self.config.get("api_version") or DEFAULT_API_VERSION
        )
        self.storefront_access_token = str(
            self.config.get("storefront_access_token") or ""
        )
        state = self.config.get("state")
        self.state = DEFAULT_STATE if state is None else str(state)
        page_size = int(self.config.get("page_size") or 250)
        self.page_size = max(1, min(page_size, 250))
        self.max_pages = max(1, int(self.config.get("max_pages") or 200))
        self.store_context = str(
            self.config.get("store_context") or "network_default"
        )
        self.catalogue_complete = False

    def _page_number(self, request: FetchRequest) -> int:
        match = _PAGE_RE.search(request.key or "")
        return int(match.group(1)) if match else 1

    def plan_requests(self, context: PlanContext) -> list[FetchRequest]:
        self.catalogue_complete = False
        return [
            build_catalogue_request(
                base_url=self.base_url,
                api_version=self.api_version,
                token=self.storefront_access_token,
                state=self.state,
                page_size=self.page_size,
                after=None,
                page=1,
            )
        ]

    def follow_up_requests(
        self, response: RawResponse, request: FetchRequest
    ) -> list[FetchRequest]:
        try:
            products = parse_catalogue_payload(response.text)
        except ParseError:
            return []
        page_info = products.get("pageInfo")
        if not isinstance(page_info, dict):
            return []
        has_next = bool(page_info.get("hasNextPage"))
        end_cursor = page_info.get("endCursor")
        if not has_next:
            self.catalogue_complete = True
            return []
        if not end_cursor or self._page_number(request) >= self.max_pages:
            return []
        return [
            build_catalogue_request(
                base_url=self.base_url,
                api_version=self.api_version,
                token=self.storefront_access_token,
                state=self.state,
                page_size=self.page_size,
                after=str(end_cursor),
                page=self._page_number(request) + 1,
            )
        ]

    def parse(self, response: RawResponse, request: FetchRequest) -> list[SourceOffer]:
        products = parse_catalogue_payload(response.text)
        nodes = products.get("nodes")
        if not isinstance(nodes, list):
            raise ParseError("Woolworths GraphQL response missing product nodes")
        offers: list[SourceOffer] = []
        for product in nodes:
            if not isinstance(product, dict):
                continue
            title = str(product.get("title") or "").strip()
            if not title:
                continue
            variants = product.get("variants")
            variant_nodes = (
                variants.get("nodes") if isinstance(variants, dict) else None
            )
            if not isinstance(variant_nodes, list) or not variant_nodes:
                continue
            tags = [str(tag) for tag in (product.get("tags") or []) if tag]
            for variant in variant_nodes:
                if not isinstance(variant, dict):
                    continue
                offer = self._variant_to_offer(
                    product, variant, title, tags, request=request
                )
                if offer is not None:
                    offers.append(offer)
        return offers

    def _variant_to_offer(
        self,
        product: dict[str, Any],
        variant: dict[str, Any],
        title: str,
        tags: list[str],
        *,
        request: FetchRequest,
    ) -> SourceOffer | None:
        raw_sku = str(variant.get("sku") or "").strip()
        if not raw_sku:
            variant_id = str(variant.get("id") or "")
            raw_sku = variant_id.rsplit("/", 1)[-1].strip()
        if not raw_sku:
            return None
        price_block = variant.get("price")
        price_cents = (
            _to_cents(price_block.get("amount"))
            if isinstance(price_block, dict)
            else None
        )
        if price_cents is None or price_cents <= 0:
            return None

        compare_block = variant.get("compareAtPrice")
        compare_cents = (
            _to_cents(compare_block.get("amount"))
            if isinstance(compare_block, dict)
            else None
        )
        regular_price_cents = None
        offer_kind = "regular"
        promotion_type = None
        promotion_label = None
        if compare_cents is not None and compare_cents > price_cents:
            regular_price_cents = compare_cents
            offer_kind = "promotion"
            promotion_type = "SPECIAL"
            promotion_label = f"Was ${compare_cents / 100:.2f}"

        variant_title = str(variant.get("title") or "").strip()
        size_source_title = title
        if variant_title and variant_title.lower() != "default title":
            size_source_title = variant_title
        pack_quantity, pack_unit = _pack_for_offer(size_source_title, variant)
        size_text = _format_size(pack_quantity, pack_unit)

        unit_price_cents, unit_price_measure = _unit_price(variant)
        handle = str(product.get("handle") or "").strip()
        product_url = product.get("onlineStoreUrl") or (
            f"{self.base_url}/products/{handle}" if handle else None
        )
        featured = product.get("featuredImage")
        image_url = (
            featured.get("url") if isinstance(featured, dict) else None
        )
        barcode = str(variant.get("barcode") or "").strip() or None
        availability = (
            "in_stock"
            if variant.get("availableForSale") is True
            and product.get("availableForSale") is True
            else "unavailable"
        )
        states = sorted(
            tag.split("ww-range-", 1)[1]
            for tag in tags
            if tag.startswith("ww-range-")
        )
        attributes = {
            "woolworths_product_type": product.get("productType") or None,
            "woolworths_browse_tags": sorted(
                tag for tag in tags if tag.startswith("browse:")
            ),
            "woolworths_states": states,
        }
        return SourceOffer(
            retailer_id="woolworths",
            location_external_id=None,
            external_sku=raw_sku,
            name=title,
            brand=_vendor(product.get("vendor")),
            size_text=size_text,
            pack_quantity=pack_quantity,
            pack_unit=pack_unit,  # type: ignore[arg-type]
            category_path=_category_path(tags),
            price_cents=price_cents,
            regular_price_cents=regular_price_cents,
            offer_kind=offer_kind,  # type: ignore[arg-type]
            promotion_type=promotion_type,
            promotion_label=promotion_label,
            availability=availability,  # type: ignore[arg-type]
            retailer_store_id=None,
            store_context=self.store_context,  # type: ignore[arg-type]
            product_url=product_url,
            image_url=image_url,
            unit_price_cents=unit_price_cents,
            unit_price_measure=unit_price_measure,
            gtin=barcode,
            attributes=attributes,
            canonical_hint=request.canonical_hint,
        )

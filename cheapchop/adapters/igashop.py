"""IGA Shop Online adapter pinned to a single store (Locali by Romeo's IGA, George St)."""
from __future__ import annotations

import json
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote

from cheapchop.ingestion.adapters.base import (
    ParseError,
    PlanContext,
    RawResponse,
    SourceAdapter,
    SourceBlockedError,
)
from cheapchop.ingestion.packsize import parse_pack_size
from cheapchop.ingestion.schemas import FetchRequest, SourceOffer

DEFAULT_BASE_URL = "https://www.igashop.com.au"
DEFAULT_API_PREFIX = "/api/storefront"
DEFAULT_STORE_ID = "82212"
DEFAULT_LOCATION = "locali-george-st"
DEFAULT_SHOPPING_MODE = "11111111-1111-1111-1111-111111111111"  # Pickup
DEFAULT_SCOPE = "igashop:store:82212:grocery"

_MONEY_RE = re.compile(r"\$\s*(\d+(?:\.\d{1,2})?)")
_UNIT_PRICE_RE = re.compile(r"\$\s*(\d+(?:\.\d+)?)\s*/\s*(.+)")
_UNIT_MAP = {
    "gram": "g",
    "g": "g",
    "kilogram": "kg",
    "kg": "kg",
    "millilitre": "mL",
    "milliliter": "mL",
    "ml": "mL",
    "litre": "L",
    "liter": "L",
    "l": "L",
    "each": "each",
    "ea": "each",
    "eachunit": "each",
}


def _to_cents(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        amount = Decimal(str(value)) * 100
    except (InvalidOperation, ValueError):
        return None
    return int(amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _money_cents(text: Any) -> int | None:
    if not text:
        return None
    match = _MONEY_RE.search(str(text))
    if not match:
        return None
    return _to_cents(match.group(1))


def _unit_price(text: Any) -> tuple[Decimal | None, str | None]:
    if not text:
        return None, None
    match = _UNIT_PRICE_RE.search(str(text))
    if not match:
        return None, None
    cents = _to_cents(match.group(1))
    return (Decimal(cents) if cents is not None else None), match.group(2).strip()


def _pack_from_unit(unit: Any) -> tuple[Decimal | None, str | None]:
    if not isinstance(unit, dict):
        return None, None
    try:
        quantity = Decimal(str(unit.get("size")))
    except (InvalidOperation, TypeError, ValueError):
        return None, None
    if quantity <= 0:
        return None, None
    raw_type = str(unit.get("type") or unit.get("abbreviation") or "").strip().lower()
    mapped = _UNIT_MAP.get(raw_type) or _UNIT_MAP.get(
        str(unit.get("abbreviation") or "").strip().lower()
    )
    if mapped is None:
        return None, None
    return quantity, mapped


def _display_size(
    raw: Any, pack_quantity: Decimal | None, pack_unit: str | None
) -> str | None:
    """Prefer real pack sizes over IGA's generic ``sellBy: Each`` label."""
    text = str(raw or "").strip()
    generic = not text or text.lower() in {"each", "ea", "1 each", "per each"}
    if not generic:
        return text
    if pack_quantity is None or pack_quantity <= 0 or not pack_unit:
        return text or None
    qty = pack_quantity.normalize()
    if pack_unit == "each":
        if qty == 1:
            return "Each" if text else None
        if qty == qty.to_integral_value():
            return f"{int(qty)} pack"
        return f"{format(qty, 'f')} each"
    if pack_unit == "g" and qty >= Decimal("1000"):
        return f"{format((qty / Decimal('1000')).normalize(), 'f')} kg"
    if pack_unit == "mL" and qty >= Decimal("1000"):
        return f"{format((qty / Decimal('1000')).normalize(), 'f')} L"
    return f"{format(qty, 'f')} {pack_unit}"


def _slugify(value: str) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", value.lower())).strip("-")


class IgaShopAdapter(SourceAdapter):
    source_id = "igashop"
    retailer_id = "iga"
    source_type = "retailer_api"
    adapter_version = "igashop-1"
    parser_version = 1
    stale_after_minutes = None

    def __init__(self, config: dict[str, Any] | None = None):
        self.config = config or {}
        self.base_url = str(self.config.get("base_url") or DEFAULT_BASE_URL).rstrip("/")
        self.api_prefix = "/" + str(
            self.config.get("api_prefix") or DEFAULT_API_PREFIX
        ).strip("/")
        self.store_id = str(self.config.get("retailer_store_id") or DEFAULT_STORE_ID)
        self.location_external_id = str(
            self.config.get("location_external_id") or DEFAULT_LOCATION
        )
        self.shopping_mode_id = str(
            self.config.get("shopping_mode_id") or DEFAULT_SHOPPING_MODE
        )
        self.category_identifier = str(
            self.config.get("category_identifier") or "Grocery"
        )
        self.page_size = max(1, int(self.config.get("page_size") or 100))
        self.pages = max(1, int(self.config.get("pages") or 100))
        self.scope_key = str(
            self.config.get("browse_scope") or DEFAULT_SCOPE
        )
        self.store_context = str(self.config.get("store_context") or "configured_store")

    # ── URLs / planning ────────────────────────────────────────────────────

    def _api_url(self, suffix: str) -> str:
        return f"{self.base_url}{self.api_prefix}{suffix}"

    def _category_url(self, skip: int) -> str:
        return self._api_url(
            f"/stores/{quote(self.store_id)}/categories/"
            f"{quote(self.category_identifier)}/search?take={self.page_size}&skip={skip}"
        )

    def _product_api_url(self, sku: str) -> str:
        return self._api_url(
            f"/stores/{quote(self.store_id)}/products/{quote(str(sku))}"
        )

    def _public_product_url(self, sku: str, name: str) -> str:
        slug = _slugify(name) or "product"
        return f"{self.base_url}/product/{slug}-{quote(str(sku))}"

    def _json_headers(self) -> dict[str, str]:
        return {
            "Accept": "application/json",
            "x-shopping-mode": self.shopping_mode_id,
        }

    def verification_url(self, sku: Any) -> str | None:
        external_sku = getattr(sku, "external_sku", None)
        if not external_sku:
            return None
        return self._product_api_url(str(external_sku))

    def plan_requests(self, context: PlanContext) -> list[FetchRequest]:
        requests: list[FetchRequest] = []
        for page in range(self.pages):
            skip = page * self.page_size
            requests.append(
                FetchRequest(
                    key=f"browse:igashop:{self.store_id}:{self.category_identifier}:skip={skip}",
                    url=self._category_url(skip),
                    kind="browse",
                    headers=self._json_headers(),
                    catalog_scope=self.scope_key,
                )
            )
        for mapped in context.mapped_skus:
            requests.append(
                FetchRequest(
                    key=f"product:{mapped.external_sku}",
                    url=self._product_api_url(mapped.external_sku),
                    kind="product",
                    headers=self._json_headers(),
                    canonical_hint=mapped.canonical_slug,
                )
            )
        return requests

    # ── parsing ────────────────────────────────────────────────────────────

    def parse(self, response: RawResponse, request: FetchRequest) -> list[SourceOffer]:
        try:
            payload = json.loads(response.text)
        except (TypeError, ValueError) as exc:
            lowered = response.text[:2000].lower()
            if "just a moment" in lowered or "access denied" in lowered:
                raise SourceBlockedError("IGA Shop challenge page") from exc
            raise ParseError(
                f"IGA Shop response is not valid JSON: {type(exc).__name__}"
            ) from exc
        if not isinstance(payload, dict):
            raise ParseError("IGA Shop response must be a JSON object")
        if "items" in payload or request.kind == "browse":
            items = payload.get("items")
            if not isinstance(items, list):
                raise ParseError("IGA Shop category response missing items")
            offers: list[SourceOffer] = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                offer = self._item_to_offer(item, request=request, detail=False)
                if offer is not None:
                    offers.append(offer)
            return offers
        if request.kind in ("product", "verify"):
            offer = self._item_to_offer(payload, request=request, detail=True)
            if offer is None:
                raise ParseError("IGA Shop product response has no usable price")
            return [offer]
        raise ParseError(f"IGA Shop adapter does not support kind {request.kind!r}")

    def _item_to_offer(
        self, item: dict[str, Any], *, request: FetchRequest, detail: bool
    ) -> SourceOffer | None:
        sku = item.get("sku") or item.get("productId")
        name = item.get("name")
        if not sku or not name:
            return None
        price_cents = _to_cents(item.get("priceNumeric")) if not detail else None
        if price_cents is None:
            price_cents = _money_cents(item.get("price"))
        if price_cents is None:
            return None

        was_numeric = _to_cents(item.get("wasPriceNumeric"))
        was_text = _money_cents(item.get("wasPrice"))
        regular_price_cents = was_numeric if was_numeric is not None else was_text
        if regular_price_cents is not None and regular_price_cents <= price_cents:
            regular_price_cents = None
        price_label = str(item.get("priceLabel") or "").strip()
        price_source = str(item.get("priceSource") or "").strip()
        is_promotion = bool(
            regular_price_cents is not None
            or price_label
            or price_source.lower() in ("tpr", "promotion", "special")
            or item.get("promotions")
        )

        categories = item.get("categories") or []
        category_path = None
        if categories and isinstance(categories, list):
            breadcrumbs = [
                str(c.get("categoryBreadcrumb") or "").strip("/")
                for c in categories
                if isinstance(c, dict) and c.get("categoryBreadcrumb")
            ]
            if breadcrumbs:
                longest = max(breadcrumbs, key=len)
                category_path = " > ".join(
                    part.strip() for part in longest.split("/") if part.strip()
                )

        pack_quantity, pack_unit = _pack_from_unit(item.get("unitsOfSize"))
        if pack_quantity is None:
            pack_quantity, pack_unit = _pack_from_unit(item.get("unitOfSize"))
        generic_each = pack_quantity == Decimal("1") and pack_unit == "each"
        name_pack = parse_pack_size(str(name))
        description_text = str(item.get("description") or "")
        if generic_each:
            # IGA returns {"size": 1, "type": "each"} for some weighted packs
            # (e.g. "Royal Gala Apples Prepack 1kg"). Prefer explicit name/
            # description weights or volumes for consumables, but leave
            # household container capacities (e.g. "Decor Bottle 1L") as each.
            if category_path and not any(
                marker in category_path.lower()
                for marker in (
                    "household",
                    "home & living",
                    "home and living",
                    "health & beauty",
                    "health and beauty",
                    "personal care",
                    "cleaning",
                    "laundry",
                    "pet",
                    "stationery",
                    "clothing",
                    "kitchen",
                    "storage",
                )
            ):
                for candidate in (name_pack, parse_pack_size(description_text)):
                    if candidate[0] is not None and candidate[1] in ("g", "kg", "mL", "L"):
                        pack_quantity, pack_unit = candidate
                        break
        elif pack_quantity is None:
            if name_pack[0] is not None:
                pack_quantity, pack_unit = name_pack
            else:
                pack_quantity, pack_unit = parse_pack_size(description_text)

        unit_price_cents, unit_price_measure = _unit_price(
            item.get("unitPrice") or item.get("pricePerUnit")
        )

        image_url = None
        image = item.get("image") or item.get("primaryImage")
        if isinstance(image, dict):
            image_url = image.get("default") or image.get("cell") or image.get("details")
        elif isinstance(image, str):
            image_url = image
        if not image_url and isinstance(item.get("additionalImages"), dict):
            values = item["additionalImages"].get("default")
            if isinstance(values, list) and values:
                image_url = values[0]

        availability = "in_stock" if item.get("available") is not False else "unavailable"
        attributes: dict[str, Any] = {
            "iga_store_id": self.store_id,
            "iga_shopping_mode": "Pickup",
        }
        if price_label:
            attributes["promotion_label"] = price_label
        if item.get("sellBy"):
            attributes["sell_by"] = item.get("sellBy")

        return SourceOffer(
            retailer_id="iga",
            location_external_id=self.location_external_id,
            external_sku=str(sku),
            name=str(name),
            brand=str(item["brand"]) if item.get("brand") else None,
            size_text=_display_size(item.get("sellBy"), pack_quantity, pack_unit),
            pack_quantity=pack_quantity,
            pack_unit=pack_unit,  # type: ignore[arg-type]
            category_path=category_path,
            price_cents=price_cents,
            regular_price_cents=regular_price_cents,
            offer_kind="promotion" if is_promotion else "regular",
            promotion_type=(price_source or "SPECIAL") if is_promotion else None,
            promotion_label=price_label or None,
            availability=availability,  # type: ignore[arg-type]
            retailer_store_id=self.store_id,
            store_context=self.store_context,  # type: ignore[arg-type]
            product_url=self._public_product_url(str(sku), str(name)),
            image_url=image_url,
            unit_price_cents=unit_price_cents,
            unit_price_measure=unit_price_measure,
            gtin=str(item["gtin"]) if item.get("gtin") else None,
            attributes=attributes,
            canonical_hint=request.canonical_hint,
        )

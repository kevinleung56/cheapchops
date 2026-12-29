from __future__ import annotations

import json
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote_plus, urljoin

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from cheapchop.ingestion.adapters.base import (
    ParseError,
    PlanContext,
    RawResponse,
    SourceAdapter,
    SourceBlockedError,
)
from cheapchop.ingestion.challenges import looks_like_imperva_challenge
from cheapchop.ingestion.coles_graphql import (
    parse_products_info_payload,
    parse_search_products_payload,
)
from cheapchop.ingestion.packsize import parse_pack_size
from cheapchop.ingestion.schemas import FetchRequest, SourceOffer

DEFAULT_BASE_URL = "https://www.coles.com.au"
DEFAULT_ASSETS_URL = "https://cdn.productimages.coles.com.au/productimages"
_PRODUCT_ANCHOR_RE = re.compile(r"/product/[^?#]+-(\d+)(?:[?#]|$)")
_COMPARABLE_RE = re.compile(r"\$(\d+(?:\.\d+)?)\s*/\s*(.+)")


def _to_cents(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        amount = Decimal(str(value)) * 100
    except (InvalidOperation, ValueError):
        return None
    return int(amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _extract_next_data(text: str) -> dict[str, Any]:
    tree = HTMLParser(text)
    node = tree.css_first("script#__NEXT_DATA__")
    if node is None:
        lowered = text.lower()
        challenge_markers = (
            "pardon our interruption",
            "verify you are",
            "access denied",
            "captcha",
            "bot-check",
            "unusual traffic",
        )
        if any(marker in lowered for marker in challenge_markers) or looks_like_imperva_challenge(text):
            raise SourceBlockedError("Coles bot-check/challenge page (no product data)")
        raise ParseError("Coles page missing __NEXT_DATA__ (unexpected page shape)")
    try:
        payload = json.loads(node.text())
    except (TypeError, ValueError) as exc:
        raise ParseError(f"Coles __NEXT_DATA__ is not valid JSON: {type(exc).__name__}") from exc
    if not isinstance(payload, dict):
        raise ParseError("Coles __NEXT_DATA__ payload is not an object")
    return payload


def _page_props(payload: dict[str, Any]) -> dict[str, Any]:
    props = (payload.get("props") or {}).get("pageProps")
    if not isinstance(props, dict):
        raise ParseError("Coles payload missing props.pageProps")
    return props


class ColesAdapter(SourceAdapter):
    source_id = "coles"
    retailer_id = "coles"
    source_type = "retailer_page"
    adapter_version = "coles-2"
    parser_version = 1
    stale_after_minutes = None

    def __init__(self, config: dict[str, Any] | None = None):
        self.config = config or {}
        self.base_url = str(self.config.get("base_url") or DEFAULT_BASE_URL).rstrip("/")
        self.store_context = str(self.config.get("store_context") or "network_default")
        self.store_id = self.config.get("store_id")

    # ── planning ───────────────────────────────────────────────────────────

    def plan_requests(self, context: PlanContext) -> list[FetchRequest]:
        requests: list[FetchRequest] = []
        config = context.config if context.config else self.config
        index_path = config.get("browse_index_path") or self.config.get(
            "browse_index_path"
        )
        scope = str(
            config.get("browse_scope")
            or self.config.get("browse_scope")
            or "coles:browse:all"
        )
        if index_path:
            index_url = urljoin(self.base_url + "/", str(index_path).lstrip("/"))
            requests.append(
                FetchRequest(
                    key=f"browse_index:{index_path}",
                    url=index_url,
                    kind="browse_index",
                    catalog_scope=scope,
                )
            )
        paths = config.get("discovery_paths") or ["/on-special"]
        for entry in paths:
            if isinstance(entry, dict):
                path = str(entry["path"])
                kind = str(entry.get("kind") or "specials")
                hint = entry.get("canonical_hint")
            else:
                path = str(entry)
                kind = "specials"
                hint = None
            url = urljoin(self.base_url + "/", path.lstrip("/"))
            requests.append(
                FetchRequest(
                    key=f"discovery:{path}",
                    url=url,
                    kind=kind,  # type: ignore[arg-type]
                    canonical_hint=hint,
                )
            )
        for entry in config.get("browse_paths") or []:
            if isinstance(entry, dict):
                path = str(entry["path"])
                pages = max(1, int(entry.get("pages") or 1))
            else:
                path = str(entry)
                pages = 1
            base_path = path if path.startswith("/") else f"/{path}"
            for page in range(1, pages + 1):
                suffix = f"?page={page}" if page > 1 else ""
                requests.append(
                    FetchRequest(
                        key=f"browse:{base_path}{suffix}",
                        url=f"{self.base_url}{base_path}{suffix}",
                        kind="browse",
                        catalog_scope=scope,
                    )
                )
        if self.config.get("enable_search"):
            for entry in self.config.get("search_queries") or []:
                if isinstance(entry, dict):
                    slug = str(entry.get("slug") or entry.get("query") or "").strip()
                    query = str(entry.get("query") or slug)
                else:
                    query = str(entry)
                    slug = re.sub(r"\W+", "-", query.strip().lower()).strip("-")
                if not slug or not query:
                    continue
                requests.append(
                    FetchRequest(
                        key=f"search:{slug}",
                        url=f"{self.base_url}/search/products?q={quote_plus(query)}",
                        kind="search",
                        canonical_hint=slug,
                    )
                )
        for mapped in context.mapped_skus:
            if mapped.product_url:
                requests.append(
                    FetchRequest(
                        key=f"product:{mapped.external_sku}",
                        url=mapped.product_url,
                        kind="product",
                        canonical_hint=mapped.canonical_slug,
                    )
                )
        return requests

    # ── parsing ────────────────────────────────────────────────────────────

    def parse_scope_update(
        self, response: RawResponse, request: FetchRequest
    ) -> dict | None:
        if request.kind != "browse_index":
            return None
        return self._parse_browse_index(response, request)

    def _parse_browse_index(
        self, response: RawResponse, request: FetchRequest
    ) -> dict:
        data = _extract_next_data(response.text)
        props = _page_props(data)
        all_categories = props.get("allProductCategories")
        if not isinstance(all_categories, dict):
            raise ParseError("Coles browse index missing allProductCategories")
        groups = all_categories.get("catalogGroupView")
        if not isinstance(groups, list):
            raise ParseError("Coles browse index missing catalogGroupView")
        pages: list[dict[str, Any]] = []
        total = 0
        for entry in groups:
            if not isinstance(entry, dict):
                continue
            seo_token = entry.get("seoToken")
            if not seo_token:
                continue
            try:
                count = int(entry.get("productCount") or 0)
            except (TypeError, ValueError):
                count = 0
            if count <= 0:
                continue
            page_count = (count + 47) // 48
            pages.append({"path": f"/browse/{seo_token}", "pages": page_count})
            total += count
        if not pages:
            raise ParseError("Coles browse index produced no category pages")
        scope_key = request.catalog_scope or "coles:browse:all"
        return {"scope_key": scope_key, "pages": pages, "total_results": total}

    def parse(self, response: RawResponse, request: FetchRequest) -> list[SourceOffer]:
        if request.kind == "browse_index":
            self._parse_browse_index(response, request)
            return []
        if request.kind in ("product", "verify"):
            return self._parse_product_page(response, request)
        if request.kind == "prices":
            return [
                offer
                for item in parse_products_info_payload(response.text)
                if (
                    offer := self._item_to_offer(
                        item,
                        response=response,
                        request=request,
                        product_url=None,
                    )
                )
                is not None
            ]
        if request.kind == "catalogue":
            items, _total = parse_search_products_payload(response.text)
            return [
                offer
                for item in items
                if (
                    offer := self._item_to_offer(
                        item,
                        response=response,
                        request=request,
                        product_url=self._product_url(item),
                    )
                )
                is not None
            ]
        if request.kind in ("specials", "search", "category", "browse"):
            return self._parse_listing(response, request)
        raise ParseError(f"Coles adapter does not support request kind {request.kind!r}")

    def _parse_listing(self, response: RawResponse, request: FetchRequest) -> list[SourceOffer]:
        data = _extract_next_data(response.text)
        props = _page_props(data)
        search = props.get("searchResults")
        if not isinstance(search, dict) or not isinstance(search.get("results"), list):
            raise ParseError("Coles listing missing searchResults.results")
        links = self._product_links(response.text, response.url or request.url)
        assets_url = props.get("assetsUrl")
        offers: list[SourceOffer] = []
        for item in search["results"]:
            if not isinstance(item, dict) or item.get("_type") != "PRODUCT":
                continue
            offer = self._item_to_offer(
                item,
                response=response,
                request=request,
                product_url=links.get(str(item.get("id"))),
                assets_url=str(assets_url) if assets_url else None,
            )
            if offer is not None:
                offers.append(offer)
        return offers

    def _parse_product_page(self, response: RawResponse, request: FetchRequest) -> list[SourceOffer]:
        data = _extract_next_data(response.text)
        props = _page_props(data)
        item = props.get("product")
        if not isinstance(item, dict):
            raise ParseError("Coles product page missing props.pageProps.product")
        assets_url = props.get("assetsUrl")
        offer = self._item_to_offer(
            item,
            response=response,
            request=request,
            product_url=response.url or request.url,
            require_pricing=True,
            assets_url=str(assets_url) if assets_url else None,
        )
        if offer is None:
            raise ParseError("Coles product page has no usable pricing")
        return [offer]

    def _product_url(self, item: dict[str, Any]) -> str | None:
        product_id = item.get("id")
        if product_id is None:
            return None
        parts = [
            str(part)
            for part in (item.get("brand"), item.get("name"), item.get("size"))
            if part
        ]
        raw = " ".join(parts).strip().lower().replace("&", "and")
        slug = re.sub(r"[^a-z0-9+']+", "-", raw).strip("-")
        suffix = f"{slug}-" if slug else ""
        return f"{self.base_url}/product/{suffix}{product_id}"

    @staticmethod
    def _product_links(text: str, page_url: str) -> dict[str, str]:
        from urllib.parse import urlparse

        parsed = urlparse(page_url)
        origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else DEFAULT_BASE_URL
        tree = HTMLParser(text)
        links: dict[str, str] = {}
        for anchor in tree.css("a[href]"):
            href = anchor.attributes.get("href") or ""
            match = _PRODUCT_ANCHOR_RE.search(href)
            if match:
                product_id = match.group(1)
                links[product_id] = urljoin(origin + "/", href.split("?")[0].lstrip("/"))
        return links

    def _item_to_offer(
        self,
        item: dict[str, Any],
        *,
        response: RawResponse,
        request: FetchRequest,
        product_url: str | None,
        require_pricing: bool = False,
        assets_url: str | None = None,
    ) -> SourceOffer | None:
        product_id = item.get("id")
        name = item.get("name")
        pricing = item.get("pricing")
        if product_id is None or not name or not isinstance(pricing, dict):
            if require_pricing:
                raise ParseError("Coles product missing id/name/pricing")
            return None
        price_cents = _to_cents(pricing.get("now"))
        if price_cents is None:
            if require_pricing:
                raise ParseError("Coles product has no current price")
            return None

        was_cents = _to_cents(pricing.get("was")) if pricing.get("was") else None
        regular_price_cents: int | None = None
        if was_cents is not None and was_cents > price_cents:
            regular_price_cents = was_cents
        promotion_type = pricing.get("promotionType") or None
        is_promotion = bool(promotion_type) or regular_price_cents is not None
        offer_kind = "promotion" if is_promotion else "regular"

        size_text = item.get("size")
        pack_quantity, pack_unit = parse_pack_size(size_text)
        if pack_quantity is None:
            pack_quantity, pack_unit = parse_pack_size(item.get("description"))

        unit_price_cents: Decimal | None = None
        unit_price_measure: str | None = None
        pricing_unit = pricing.get("unit") if isinstance(pricing.get("unit"), dict) else {}
        if pricing_unit.get("price") is not None:
            cents = _to_cents(pricing_unit.get("price"))
            if cents is not None:
                unit_price_cents = Decimal(cents)
        comparable = pricing.get("comparable")
        if isinstance(comparable, str):
            match = _COMPARABLE_RE.search(comparable)
            if match:
                if unit_price_cents is None:
                    cents = _to_cents(match.group(1))
                    if cents is not None:
                        unit_price_cents = Decimal(cents)
                unit_price_measure = match.group(2).strip()
        if unit_price_measure is None and pricing_unit:
            qty = pricing_unit.get("ofMeasureQuantity")
            units = pricing_unit.get("ofMeasureUnits")
            if qty and units:
                unit_price_measure = f"{qty}{units}"

        multi = pricing.get("multiBuyPromotion")
        multibuy_quantity: int | None = None
        multibuy_total_cents: int | None = None
        if isinstance(multi, dict):
            qty_value = multi.get("minQuantity") or multi.get("quantity")
            try:
                qty_int = int(qty_value) if qty_value is not None else None
            except (TypeError, ValueError):
                qty_int = None
            if qty_int and qty_int > 0:
                total_price_cents: int | None = None
                if multi.get("reward") is not None:
                    reward_cents = _to_cents(multi.get("reward"))
                    if reward_cents is not None:
                        total_price_cents = reward_cents * qty_int
                elif multi.get("price") is not None:
                    total_price_cents = _to_cents(multi.get("price"))
                if total_price_cents is not None:
                    multibuy_quantity = qty_int
                    multibuy_total_cents = total_price_cents

        availability_raw = item.get("availability")
        if availability_raw is True:
            availability = "in_stock"
        elif availability_raw is False:
            availability = "unavailable"
        else:
            status_text = str(item.get("availabilityStatus") or "").lower()
            if any(word in status_text for word in ("unavail", "out of stock", "sold out")):
                availability = "unavailable"
            elif status_text:
                availability = "in_stock"
            else:
                availability = "unknown"

        category_path = None
        heirs = item.get("onlineHeirs") or []
        if heirs and isinstance(heirs[0], dict):
            parts = [
                heirs[0].get("subCategory"),
                heirs[0].get("category"),
                heirs[0].get("aisle"),
            ]
            category_path = " > ".join(str(p) for p in parts if p) or None

        image_url = None
        image_uris = item.get("imageUris") or []
        if image_uris and isinstance(image_uris[0], dict):
            uri = image_uris[0].get("uri")
            if isinstance(uri, str) and uri:
                if uri.startswith(("http://", "https://")):
                    image_url = uri
                else:
                    base = (assets_url or DEFAULT_ASSETS_URL).rstrip("/") + "/"
                    image_url = urljoin(base, uri.lstrip("/"))

        attributes: dict[str, Any] = {}
        if item.get("description"):
            attributes["description"] = item["description"]
        if pricing.get("saveStatement"):
            attributes["save_statement"] = pricing["saveStatement"]
        if pricing.get("comparable"):
            attributes["comparable"] = pricing["comparable"]

        return SourceOffer(
            retailer_id="coles",
            external_sku=str(product_id),
            name=str(name),
            brand=str(item["brand"]) if item.get("brand") else None,
            size_text=str(size_text) if size_text else None,
            pack_quantity=pack_quantity,
            pack_unit=pack_unit,  # type: ignore[arg-type]
            category_path=category_path,
            price_cents=price_cents,
            regular_price_cents=regular_price_cents,
            offer_kind=offer_kind,  # type: ignore[arg-type]
            promotion_type=str(promotion_type) if promotion_type else None,
            promotion_label=(
                str(pricing.get("priceDescription"))
                if pricing.get("priceDescription")
                else (
                    str(pricing.get("saveStatement"))
                    if pricing.get("saveStatement")
                    else (
                        str(pricing.get("offerDescription"))
                        if pricing.get("offerDescription")
                        else None
                    )
                )
            ),
            availability=availability,  # type: ignore[arg-type]
            multibuy_quantity=multibuy_quantity,
            multibuy_total_cents=multibuy_total_cents,
            retailer_store_id=str(self.store_id) if self.store_id else None,
            store_context=self.store_context,  # type: ignore[arg-type]
            product_url=product_url,
            image_url=image_url,
            unit_price_cents=unit_price_cents,
            unit_price_measure=unit_price_measure,
            gtin=str(item["gtin"]) if item.get("gtin") else None,
            attributes=attributes,
            canonical_hint=request.canonical_hint,
        )

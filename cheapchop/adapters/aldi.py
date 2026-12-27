from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from urllib.parse import parse_qsl, quote_plus, urlencode, urljoin, urlparse, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from selectolax.lexbor import LexborHTMLParser

from cheapchop.ingestion.adapters.base import (
    ParseError,
    PlanContext,
    RawResponse,
    SourceAdapter,
    SourceBlockedError,
)
from cheapchop.ingestion.packsize import parse_pack_size
from cheapchop.ingestion.schemas import FetchRequest, SourceOffer

DEFAULT_BASE_URL = "https://www.aldi.com.au"
_MONEY_RE = re.compile(r"\$\s*(\d+(?:\.\d{1,2})?)")
_COMPARISON_RE = re.compile(
    r"\(\s*\$\s*(\d+(?:\.\d+)?)\s+(?:per|/)\s*([^)]+?)\s*\)", re.IGNORECASE
)
_CHALLENGE_MARKERS = (
    "access denied",
    "verify you are",
    "pardon our interruption",
    "unusual traffic",
    "are you a human",
    "bot-check",
    "just a moment",
)
_SALE_DATE_RE = re.compile(r"\bon sale\s+(?:[a-z]+\s+)?(\d{1,2})\s+([a-z]{3,9})\b", re.IGNORECASE)
_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10,
    "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}


def _active_sale_badge(
    text: str | None, fetched_at: datetime | None
) -> tuple[str | None, date | None]:
    """Return a current promotion label and start date for an ALDI tile badge.

    ALDI labels upcoming date-based offers ("On Sale Wed 06 Jan") ahead of
    time. Those should not appear as active specials until the sale date.
    """
    label = re.sub(r"\s+", " ", str(text or "")).strip()
    if not label:
        return None, None
    match = _SALE_DATE_RE.search(label)
    if not match:
        if label.lower().startswith("on sale"):
            return None, None
        return label, None
    month = _MONTHS.get(match.group(2).lower())
    if month is None:
        return None, None
    reference = fetched_at or datetime.now(timezone.utc)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    today = reference.astimezone(ZoneInfo("Australia/Sydney")).date()
    try:
        start = date(today.year, month, int(match.group(1)))
    except ValueError:
        return None, None
    if start < today - timedelta(days=60):
        try:
            start = date(today.year + 1, month, int(match.group(1)))
        except ValueError:
            return None, None
    if start > today:
        return None, None
    return label, start


def _to_cents(text: str) -> int | None:
    match = _MONEY_RE.search(text or "")
    if not match:
        return None
    try:
        amount = Decimal(match.group(1)) * 100
    except InvalidOperation:
        return None
    return int(amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _comparison(text: str | None) -> tuple[Decimal | None, str | None]:
    if not text:
        return None, None
    match = _COMPARISON_RE.search(text)
    if not match:
        return None, None
    try:
        cents = Decimal(match.group(1)) * 100
    except InvalidOperation:
        return None, None
    return cents.quantize(Decimal("1")), match.group(2).strip()


def _origin(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else DEFAULT_BASE_URL


def _sku_from_url(url: str) -> str:
    path = urlparse(url).path.rstrip("/")
    segment = path.rsplit("/", 1)[-1]
    match = re.search(r"-(\d{6,})$", segment)
    return match.group(1) if match else segment


def _is_challenge(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in _CHALLENGE_MARKERS)


def _has_visible_challenge(tree: LexborHTMLParser) -> bool:
    if tree.body is None:
        return False
    return _is_challenge(tree.body.text(separator=" "))


def _page_identity_text(tree: LexborHTMLParser) -> str:
    parts: list[str] = []
    title = tree.css_first("title")
    if title is not None:
        parts.append(title.text(separator=" "))
    for node in tree.css("h1, .breadcrumbs, nav[aria-label*='readcrumb']"):
        parts.append(node.text(separator=" "))
    return " ".join(parts)


def _normalise_words(text: str) -> set[str]:
    words = set()
    for raw in re.findall(r"[a-z0-9]+", text.lower()):
        words.add(raw)
        if len(raw) > 3 and raw.endswith("s"):
            words.add(raw[:-1])
    return words


def _category_slug(url: str) -> str | None:
    # Top-level: /products/fruits-vegetables/k/950000000
    # Subcategory: /products/dairy-eggs-fridge/yogurt/k/1111111164
    match = re.search(r"/products/(?:[^/]+/)*?([^/]+)/k/", urlparse(url).path)
    return match.group(1) if match else None


def _add_page(url: str, page: int) -> str:
    if page <= 1:
        return url
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "page"]
    query.append(("page", str(page)))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def _category_path(url: str) -> str | None:
    parsed = urlparse(url)
    marker = "/products/"
    if marker not in parsed.path:
        return None
    segments = [segment for segment in parsed.path.split(marker, 1)[1].split("/") if segment]
    if "k" in segments:
        segments = segments[: segments.index("k")]
    if not segments:
        return None
    return " > ".join(segment.replace("-", " ").title() for segment in segments)


def _validate_category_page(tree: LexborHTMLParser, response: RawResponse, request: FetchRequest) -> None:
    expected_slug = _category_slug(response.url or request.url) or _category_slug(request.url)
    if expected_slug is None:
        raise ParseError("ALDI category request URL has no /products/<category>/ segment")
    expected_words = _normalise_words(expected_slug.replace("-", " "))
    page_words = _normalise_words(_page_identity_text(tree))
    if not expected_words or not expected_words <= page_words:
        raise ParseError(
            f"ALDI category page does not match requested category {expected_slug!r}"
        )


def _pack_from(name: str, unit_text: str | None) -> tuple[Decimal | None, str | None]:
    quantity, unit = parse_pack_size(unit_text)
    if quantity is not None:
        return quantity, unit
    quantity, unit = parse_pack_size(name)
    if quantity is not None:
        return quantity, unit
    if "per kg" in name.lower():
        return Decimal("1"), "kg"
    return None, None


class AldiAdapter(SourceAdapter):
    source_id = "aldi"
    retailer_id = "aldi"
    source_type = "retailer_page"
    adapter_version = "aldi-1"
    parser_version = 1
    stale_after_minutes = None

    def __init__(self, config: dict[str, Any] | None = None):
        self.config = config or {}
        self.base_url = str(self.config.get("base_url") or DEFAULT_BASE_URL).rstrip("/")
        self.store_context = str(self.config.get("store_context") or "catalogue")
        self.store_id = self.config.get("store_id")
        self.follow_links = bool(self.config.get("follow_links"))
        self.max_category_pages = max(1, int(self.config.get("max_category_pages") or 1))

    def _category_follow_ups(
        self, response: RawResponse, request: FetchRequest
    ) -> list[FetchRequest]:
        if not self.follow_links or request.kind != "category":
            return []
        page_url = response.url or request.url
        page = urlparse(page_url)
        origin = _origin(page_url)
        root = page.path.split("/")
        # /products/<aisle>/k/<id> or /products/<aisle>/<subcategory>/k/<id>
        if "products" not in root:
            return []
        start = root.index("products") + 1
        if start >= len(root):
            return []
        aisle = root[start]
        tree = LexborHTMLParser(response.text)
        found: list[FetchRequest] = []
        seen: set[str] = set()
        for anchor in tree.css("a[href]"):
            href = anchor.attributes.get("href")
            if not href:
                continue
            absolute = urljoin(page_url, href)
            parsed = urlparse(absolute)
            if _origin(absolute) != origin:
                continue
            segments = [part for part in parsed.path.split("/") if part]
            if "products" not in segments:
                continue
            idx = segments.index("products")
            tail = segments[idx + 1 :]
            # Only categories within this aisle, at most one subcategory deep.
            if not tail or tail[0] != aisle or "k" not in tail:
                continue
            category_tail = tail[: tail.index("k")]
            if len(category_tail) > 2:
                continue
            pages = parse_qsl(parsed.query, keep_blank_values=True)
            page_number = 1
            for key, value in pages:
                if key == "page":
                    try:
                        page_number = int(value)
                    except ValueError:
                        page_number = 1
            if page_number < 1 or page_number > self.max_category_pages:
                continue
            # Keep only the page parameter in canonical follow-up URLs.
            query = f"page={page_number}" if page_number > 1 else ""
            canonical = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query, ""))
            if canonical in seen:
                continue
            seen.add(canonical)
            key = f"category:{parsed.path}{'?' + query if query else ''}"
            found.append(FetchRequest(key=key, url=canonical, kind="category"))
        return found

    def follow_up_requests(
        self, response: RawResponse, request: FetchRequest
    ) -> list[FetchRequest]:
        if request.kind != "category" or not self.follow_links:
            return []
        try:
            return self._category_follow_ups(response, request)
        except Exception:
            return []

    def plan_requests(self, context: PlanContext) -> list[FetchRequest]:
        requests: list[FetchRequest] = []
        for entry in self.config.get("category_paths") or []:
            if isinstance(entry, dict):
                path = str(entry["path"])
                hint = entry.get("canonical_hint")
                pages = max(1, int(entry.get("pages") or 1))
            else:
                path = str(entry)
                hint = None
                pages = 1
            base_url = urljoin(self.base_url + "/", path.lstrip("/"))
            for page in range(1, pages + 1):
                key_path = path if page == 1 else f"{path}{'&' if '?' in path else '?'}page={page}"
                requests.append(
                    FetchRequest(
                        key=f"category:{key_path}",
                        url=_add_page(base_url, page),
                        kind="category",
                        canonical_hint=hint,
                    )
                )
        if self.config.get("enable_search"):
            template = str(
                self.config.get("search_url_template") or "{base_url}/results?query={query}"
            )
            for entry in self.config.get("search_queries") or []:
                if isinstance(entry, dict):
                    slug = str(entry.get("slug") or entry.get("query") or "").strip()
                    query = str(entry.get("query") or slug)
                else:
                    query = str(entry)
                    slug = re.sub(r"\W+", "-", query.strip().lower()).strip("-")
                if not slug or not query:
                    continue
                url = template.format(base_url=self.base_url, query=quote_plus(query))
                requests.append(
                    FetchRequest(
                        key=f"search:{slug}",
                        url=url,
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

    def parse(self, response: RawResponse, request: FetchRequest) -> list[SourceOffer]:
        if request.kind in ("product", "verify"):
            return [self._parse_product(response, request)]
        if request.kind in ("category", "search"):
            return self._parse_tiles(response, request)
        raise ParseError(f"ALDI adapter does not support request kind {request.kind!r}")

    def _parse_tiles(self, response: RawResponse, request: FetchRequest) -> list[SourceOffer]:
        tree = LexborHTMLParser(response.text)
        if _has_visible_challenge(tree):
            raise SourceBlockedError("ALDI bot-check/challenge page")
        if request.kind == "category":
            _validate_category_page(tree, response, request)
        tiles = tree.css("div.product-tile")
        if not tiles:
            raise ParseError("ALDI category page has no product tiles")
        origin = _origin(response.url or request.url)
        category_path = _category_path(response.url or request.url)
        offers: list[SourceOffer] = []
        for tile in tiles:
            link = tile.css_first("a.product-tile__link")
            href = link.attributes.get("href") if link is not None else None
            name_node = tile.css_first('[data-test="product-tile__name"]')
            name = (
                name_node.text(strip=True)
                if name_node is not None and name_node.text(strip=True)
                else tile.attributes.get("title")
            )
            if not href or not name:
                continue
            price_node = tile.css_first(".base-price__regular") or tile.css_first(
                '[data-test="product-tile__price"]'
            )
            price_cents = _to_cents(price_node.text(strip=True) if price_node else "")
            if price_cents is None:
                continue
            unit_node = tile.css_first('[data-test="product-tile__unit-of-measurement"]')
            unit_text = unit_node.text(strip=True) if unit_node is not None else None
            comp_node = tile.css_first('[data-test="product-tile__comparison-price"]')
            comp_text = comp_node.text(strip=True) if comp_node is not None else None
            brand_node = tile.css_first('[data-test="product-tile__brandname"]')
            brand_text = brand_node.text(strip=True) if brand_node is not None else ""
            was_node = tile.css_first(".base-price__was")
            was_cents = _to_cents(was_node.text(strip=True) if was_node is not None else "")
            regular_price_cents = (
                was_cents if was_cents is not None and was_cents > price_cents else None
            )
            badge_node = tile.css_first('[data-test="product-tile__on-sale-label"]')
            promotion_label, promotion_valid_from = _active_sale_badge(
                badge_node.text(strip=True) if badge_node is not None else None,
                response.fetched_at,
            )
            is_promotion = regular_price_cents is not None or promotion_label is not None
            promotion_type = (
                "SPECIAL"
                if regular_price_cents is not None
                else ("ON_SALE" if promotion_label else None)
            )
            pack_quantity, pack_unit = _pack_from(str(name), unit_text)
            unit_price_cents, unit_price_measure = _comparison(comp_text)
            product_url = urljoin(origin + "/", href.lstrip("/"))
            image_node = tile.css_first("img.base-image")
            image_url = image_node.attributes.get("src") if image_node is not None else None
            tile_text = tile.text().lower()
            if tile.attributes.get("is-disabled") == "true" or "out of stock" in tile_text:
                availability = "unavailable"
            else:
                availability = "in_stock"
            offers.append(
                SourceOffer(
                    retailer_id="aldi",
                    external_sku=_sku_from_url(product_url),
                    name=str(name),
                    brand=brand_text or None,
                    size_text=unit_text or None,
                    pack_quantity=pack_quantity,
                    pack_unit=pack_unit,  # type: ignore[arg-type]
                    price_cents=price_cents,
                    regular_price_cents=regular_price_cents,
                    offer_kind="promotion" if is_promotion else "regular",
                    promotion_type=promotion_type,
                    promotion_label=promotion_label,
                    valid_from=promotion_valid_from,
                    availability=availability,  # type: ignore[arg-type]
                    retailer_store_id=str(self.store_id) if self.store_id else None,
                    store_context=self.store_context,  # type: ignore[arg-type]
                    category_path=category_path,
                    product_url=product_url,
                    image_url=image_url,
                    unit_price_cents=unit_price_cents,
                    unit_price_measure=unit_price_measure,
                    attributes={"tile_title": tile.attributes.get("title")}
                    if tile.attributes.get("title")
                    else {},
                    canonical_hint=request.canonical_hint,
                )
            )
        if not offers:
            raise ParseError("ALDI category page produced no valid offers")
        return offers

    def _parse_product(self, response: RawResponse, request: FetchRequest) -> SourceOffer:
        tree = LexborHTMLParser(response.text)
        if _has_visible_challenge(tree):
            raise SourceBlockedError("ALDI bot-check/challenge page")
        h1 = tree.css_first("h1")
        name = h1.text(strip=True) if h1 is not None else ""
        price_node = tree.css_first(".base-price__regular")
        price_text = price_node.text(strip=True) if price_node is not None else ""
        price_cents = _to_cents(price_text)
        if not name or price_cents is None:
            raise ParseError("ALDI product page missing name or price")
        product_url = response.url or request.url
        actual_sku = _sku_from_url(product_url)
        expected_sku = request.key[len("product:") :] if request.key.startswith("product:") else _sku_from_url(request.url)
        if expected_sku and actual_sku != expected_sku:
            raise ParseError(
                f"ALDI product page SKU mismatch: expected {expected_sku}, got {actual_sku}"
            )
        unit_node = tree.css_first(".product-details__unit-of-measurement")
        unit_text = unit_node.text(strip=True) if unit_node is not None else None
        comp_node = tree.css_first(".product-details__comparison-price")
        comp_text = comp_node.text(strip=True) if comp_node is not None else None
        was_node = tree.css_first(".base-price__was")
        was_cents = _to_cents(was_node.text(strip=True) if was_node is not None else "")
        regular_price_cents = (
            was_cents if was_cents is not None and was_cents > price_cents else None
        )
        pack_quantity, pack_unit = _pack_from(name, unit_text)
        unit_price_cents, unit_price_measure = _comparison(comp_text)
        product_url = response.url or request.url
        image_node = tree.css_first("img.base-image")
        image_url = image_node.attributes.get("src") if image_node is not None else None
        size_text = unit_text.split("(")[0].strip() if unit_text else None
        return SourceOffer(
            retailer_id="aldi",
            external_sku=_sku_from_url(product_url),
            name=name,
            brand=None,
            size_text=size_text or None,
            pack_quantity=pack_quantity,
            pack_unit=pack_unit,  # type: ignore[arg-type]
            price_cents=price_cents,
            regular_price_cents=regular_price_cents,
            offer_kind="promotion" if regular_price_cents is not None else "regular",
            promotion_type="SPECIAL" if regular_price_cents is not None else None,
            availability="in_stock",
            retailer_store_id=str(self.store_id) if self.store_id else None,
            store_context=self.store_context,  # type: ignore[arg-type]
            category_path=_category_path(request.url),
            product_url=product_url,
            image_url=image_url,
            unit_price_cents=unit_price_cents,
            unit_price_measure=unit_price_measure,
            attributes={},
            canonical_hint=request.canonical_hint,
        )

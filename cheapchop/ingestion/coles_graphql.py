"""Bulk Coles price refresh via the public site GraphQL gateway."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cheapchop.ingestion.adapters.base import ParseError
from cheapchop.ingestion.schemas import FetchRequest
from cheapchop.models import CurrentPrice, RetailerSku

GRAPHQL_URL = "https://www.coles.com.au/api/graphql"
PRODUCTS_INFO_CHUNK_SIZE = 35
PRODUCTS_INFO_MAX_ALIASES = 10
PRICE_BATCH_SIZE = PRODUCTS_INFO_CHUNK_SIZE * PRODUCTS_INFO_MAX_ALIASES
CATALOGUE_PAGE_SIZE = 500
CATALOGUE_SPLIT_THRESHOLD = 4000
# searchProducts costs 20 complexity per alias; the gateway limit is 100.
CATALOGUE_PROBE_ALIAS_LIMIT = 5
COLES_RUNTIME_STATE_FILENAME = "coles_runtime.json"
PROMO_CATEGORY_TOKENS = {
    "bonus-credit-products",
    "deliver-more-range",
    "big-pack-value",
}

_SUBSCRIPTION_KEY_RE = re.compile(r'"BFF_API_SUBSCRIPTION_KEY":"([^"]+)"')
_STORE_ID_RE = re.compile(r'"trolley":\{[^{}]*"storeId":"(\d+)"')

_PRODUCTS_INFO_FIELDS = """
  id
  name
  brand
  description
  size
  imageUris { uri }
  availability
  availabilityStatus
  onlineHeirs { aisle category subCategory categoryId aisleId subCategoryId }
  pricing {
    now
    was
    promotionType
    specialType
    offerDescription
    priceDescription
    saveStatement
    comparable
    unit { quantity ofMeasureQuantity ofMeasureUnits price ofMeasureType isWeighted }
    multiBuyPromotion { type id minQuantity reward unitPriceDisplay instruction }
  }
  gtin
"""

_CATEGORY_FIELDS = "id name seoToken productCount level"


def _graphql_headers(subscription_key: str) -> dict[str, str]:
    return {
        "accept": "application/json",
        "content-type": "application/json",
        "origin": "https://www.coles.com.au",
        "referer": "https://www.coles.com.au/browse",
        "Accept-Language": "en-AU,en;q=0.9",
        "Ocp-Apim-Subscription-Key": subscription_key,
    }


def _graphql_request(
    key: str,
    query: str,
    variables: dict[str, Any],
    subscription_key: str,
    *,
    kind: str = "catalogue",
) -> FetchRequest:
    return FetchRequest(
        key=key,
        url=GRAPHQL_URL,
        kind=kind,
        method="POST",
        headers=_graphql_headers(subscription_key),
        body=json.dumps({"query": query, "variables": variables}),
    )


def build_categories_request(
    subscription_key: str,
    *,
    store_id: str,
    kind: str = "catalogue",
) -> FetchRequest:
    query = (
        "query Categories($store: BrandedId!) { "
        "productCategories(storeId: $store, withCampaignLinks: false) { "
        "catalogGroupView { "
        + _CATEGORY_FIELDS
        + " catalogGroupView { "
        + _CATEGORY_FIELDS
        + " catalogGroupView { "
        + _CATEGORY_FIELDS
        + " } } } } }"
    )
    return _graphql_request(
        "categories:coles",
        query,
        {"store": store_id},
        subscription_key,
        kind=kind,
    )


def parse_categories_payload(text: str) -> list[dict[str, Any]]:
    try:
        payload = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise ParseError(
            f"Coles category response is not valid JSON: {type(exc).__name__}"
        ) from exc
    if not isinstance(payload, dict):
        raise ParseError("Coles category response must be a JSON object")
    if payload.get("errors"):
        raise ParseError(f"Coles GraphQL error: {str(payload['errors'][0])[:240]}")
    data = payload.get("data") or {}
    categories = (data.get("productCategories") or {}).get("catalogGroupView")
    if not isinstance(categories, list):
        raise ParseError("Coles category response missing catalogGroupView")
    return [item for item in categories if isinstance(item, dict)]


def _search_products_query() -> str:
    return (
        "query SearchProducts($store: BrandedId!, $categoryId: String, "
        "$categoryLevel: Int, $page: Int, $pageSize: Int) {\n"
        "  searchProducts(brandedStoreId: $store, categoryId: $categoryId, "
        "categoryLevel: $categoryLevel, page: $page, pageSize: $pageSize) {\n"
        "    noOfResults page pageSize\n"
        "    products { " + _PRODUCTS_INFO_FIELDS + " }\n"
        "  }\n"
        "}"
    )


def parse_search_products_payload(
    text: str,
) -> tuple[list[dict[str, Any]], int]:
    try:
        payload = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise ParseError(
            f"Coles search response is not valid JSON: {type(exc).__name__}"
        ) from exc
    if not isinstance(payload, dict):
        raise ParseError("Coles search response must be a JSON object")
    if payload.get("errors"):
        raise ParseError(f"Coles GraphQL error: {str(payload['errors'][0])[:240]}")
    data = (payload.get("data") or {}).get("searchProducts")
    if not isinstance(data, dict):
        raise ParseError("Coles search response missing searchProducts")
    items = data.get("products")
    if not isinstance(items, list):
        raise ParseError("Coles search response missing products")
    try:
        total = int(data.get("noOfResults") or 0)
    except (TypeError, ValueError):
        total = 0
    return [item for item in items if isinstance(item, dict)], total


def build_catalogue_probe_request(
    nodes: list[dict[str, Any]],
    subscription_key: str,
    *,
    store_id: str,
    kind: str = "catalogue",
) -> FetchRequest:
    if not nodes:
        raise ValueError("at least one category is required")
    if len(nodes) > CATALOGUE_PROBE_ALIAS_LIMIT:
        raise ValueError(
            f"at most {CATALOGUE_PROBE_ALIAS_LIMIT} category probes fit in one query"
        )
    parts: list[str] = []
    for node in nodes:
        category_id = str(node.get("id"))
        level = int(node.get("level") or 1)
        parts.append(
            f"c{category_id}: searchProducts(brandedStoreId: $store, "
            f'categoryId: "{category_id}", categoryLevel: {level}, '
            "page: 1, pageSize: 1) { noOfResults }"
        )
    query = "query CatalogueProbe($store: BrandedId!) { " + " ".join(parts) + " }"
    ids = "_".join(str(node.get("id")) for node in nodes)
    return _graphql_request(
        f"catalogue:probe:{ids}",
        query,
        {"store": store_id},
        subscription_key,
        kind=kind,
    )


def parse_catalogue_probe_payload(
    text: str, nodes: list[dict[str, Any]]
) -> dict[str, int]:
    try:
        payload = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise ParseError(
            f"Coles category probe response is not valid JSON: {type(exc).__name__}"
        ) from exc
    if not isinstance(payload, dict):
        raise ParseError("Coles category probe response must be a JSON object")
    if payload.get("errors"):
        raise ParseError(f"Coles GraphQL error: {str(payload['errors'][0])[:240]}")
    data = payload.get("data") or {}
    totals: dict[str, int] = {}
    for node in nodes:
        category_id = str(node.get("id"))
        entry = data.get(f"c{category_id}")
        if not isinstance(entry, dict):
            raise ParseError(f"Coles category probe missing category {category_id}")
        try:
            totals[category_id] = int(entry.get("noOfResults") or 0)
        except (TypeError, ValueError):
            totals[category_id] = 0
    return totals


def build_catalogue_requests(
    jobs: list[tuple[dict[str, Any], int]],
    *,
    subscription_key: str,
    store_id: str,
    page_size: int = CATALOGUE_PAGE_SIZE,
) -> list[FetchRequest]:
    requests: list[FetchRequest] = []
    seen: set[tuple[str, int]] = set()
    for node, total in jobs:
        category_id = str(node.get("id"))
        level = int(node.get("level") or 1)
        if (category_id, level) in seen:
            continue
        seen.add((category_id, level))
        token = str(node.get("seoToken") or category_id)
        pages = max(1, -(-int(total) // page_size))
        for page in range(1, pages + 1):
            requests.append(
                _graphql_request(
                    f"catalogue:{token}:{category_id}:page={page}",
                    _search_products_query(),
                    {
                        "store": store_id,
                        "categoryId": category_id,
                        "categoryLevel": level,
                        "page": page,
                        "pageSize": int(page_size),
                    },
                    subscription_key,
                    kind="catalogue",
                )
            )
    return requests


def plan_catalogue_requests(
    fetch_text: Callable[[FetchRequest], str],
    *,
    subscription_key: str,
    store_id: str,
    page_size: int = CATALOGUE_PAGE_SIZE,
    split_threshold: int = CATALOGUE_SPLIT_THRESHOLD,
) -> list[FetchRequest]:
    """Walk Coles' GraphQL category tree and plan bounded searchProducts pages.

    Categories whose result count exceeds the gateway's ~5,000-result cap are
    split into their children. Promo/overlay aisles are crawled last so the
    main aisles populate the catalogue first.
    """
    categories_text = fetch_text(
        build_categories_request(subscription_key, store_id=store_id)
    )
    categories = parse_categories_payload(categories_text)
    ordered = sorted(
        [item for item in categories if isinstance(item, dict)],
        key=lambda item: (
            str(item.get("seoToken") or "") in PROMO_CATEGORY_TOKENS,
            categories.index(item),
        ),
    )
    jobs: list[tuple[dict[str, Any], int]] = []

    def probe(nodes: list[dict[str, Any]]) -> dict[str, int]:
        totals: dict[str, int] = {}
        for start in range(0, len(nodes), CATALOGUE_PROBE_ALIAS_LIMIT):
            chunk = nodes[start : start + CATALOGUE_PROBE_ALIAS_LIMIT]
            request = build_catalogue_probe_request(
                chunk, subscription_key, store_id=store_id
            )
            totals.update(parse_catalogue_probe_payload(fetch_text(request), chunk))
        return totals

    def visit(nodes: list[dict[str, Any]]) -> None:
        if not nodes:
            return
        totals = probe(nodes)
        for node in nodes:
            total = int(totals.get(str(node.get("id"))) or 0)
            if total <= 0:
                continue
            children = [
                child
                for child in (node.get("catalogGroupView") or [])
                if isinstance(child, dict)
            ]
            if total > split_threshold and children:
                visit(children)
                continue
            jobs.append((node, total))

    visit(ordered)
    return build_catalogue_requests(
        jobs,
        subscription_key=subscription_key,
        store_id=store_id,
        page_size=page_size,
    )


@dataclass(frozen=True)
class ColesRuntimeConfig:
    subscription_key: str | None
    store_id: str | None


def extract_coles_runtime_config(html: str) -> ColesRuntimeConfig:
    key_match = _SUBSCRIPTION_KEY_RE.search(html or "")
    store_match = _STORE_ID_RE.search(html or "")
    return ColesRuntimeConfig(
        subscription_key=key_match.group(1) if key_match else None,
        store_id=f"COL:{store_match.group(1)}" if store_match else None,
    )


def save_coles_runtime_config(path: Path, runtime: ColesRuntimeConfig) -> None:
    if not runtime.subscription_key or not runtime.store_id:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(
        json.dumps(
            {
                "subscription_key": runtime.subscription_key,
                "store_id": runtime.store_id,
            }
        )
    )
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def load_coles_runtime_config(path: Path) -> ColesRuntimeConfig | None:
    try:
        payload = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    key = payload.get("subscription_key")
    store = payload.get("store_id")
    if not isinstance(key, str) or not key or not isinstance(store, str) or not store:
        return None
    return ColesRuntimeConfig(subscription_key=key, store_id=store)


def build_products_info_query(product_ids: list[str]) -> str:
    ids = [str(product_id) for product_id in product_ids]
    if not ids:
        raise ValueError("at least one product id is required")
    if len(ids) > PRICE_BATCH_SIZE:
        raise ValueError(
            f"at most {PRICE_BATCH_SIZE} product ids fit in one productsInfo query"
        )
    parts: list[str] = []
    for index in range(0, len(ids), PRODUCTS_INFO_CHUNK_SIZE):
        chunk = ids[index : index + PRODUCTS_INFO_CHUNK_SIZE]
        alias = f"p{index // PRODUCTS_INFO_CHUNK_SIZE}"
        parts.append(
            f"{alias}: productsInfo(productIds: {json.dumps(chunk)}, "
            "brandedStoreId: $store) { count invalidProducts results {"
            f"{_PRODUCTS_INFO_FIELDS} }} }}"
        )
    return "query GetBulkProducts($store: BrandedId!) { " + " ".join(parts) + " }"


def parse_products_info_payload(text: str) -> list[dict[str, Any]]:
    try:
        payload = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise ParseError(
            f"Coles GraphQL response is not valid JSON: {type(exc).__name__}"
        ) from exc
    if not isinstance(payload, dict):
        raise ParseError("Coles GraphQL response must be a JSON object")
    errors = payload.get("errors")
    if errors:
        raise ParseError(f"Coles GraphQL error: {str(errors[0])[:240]}")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise ParseError("Coles GraphQL response missing data")
    items: list[dict[str, Any]] = []
    for value in data.values():
        if not isinstance(value, dict):
            continue
        results = value.get("results")
        if not isinstance(results, list):
            continue
        items.extend(item for item in results if isinstance(item, dict))
    return items


def due_coles_product_ids(
    session: Session,
    *,
    min_age_minutes: int = 0,
    limit: int | None = None,
    now: datetime | None = None,
) -> list[str]:
    stmt = select(RetailerSku.external_sku).where(
        RetailerSku.retailer_id == "coles",
        RetailerSku.active.is_(True),
    )
    if min_age_minutes > 0:
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        cutoff = current - timedelta(minutes=min_age_minutes)
        latest = (
            select(
                CurrentPrice.retailer_sku_id.label("sku_id"),
                func.max(CurrentPrice.last_checked_at).label("last_checked"),
            )
            .group_by(CurrentPrice.retailer_sku_id)
            .subquery()
        )
        stmt = (
            stmt.join(latest, latest.c.sku_id == RetailerSku.id)
            .where(latest.c.last_checked <= cutoff)
            .order_by(latest.c.last_checked.asc(), RetailerSku.external_sku)
        )
    else:
        stmt = stmt.order_by(RetailerSku.external_sku)
    if limit is not None and limit > 0:
        stmt = stmt.limit(limit)
    return list(session.scalars(stmt).all())


def build_price_refresh_requests(
    product_ids: list[str],
    *,
    subscription_key: str,
    store_id: str,
) -> list[FetchRequest]:
    ids = [str(product_id) for product_id in product_ids]
    headers = {
        "accept": "application/json",
        "content-type": "application/json",
        "origin": "https://www.coles.com.au",
        "referer": "https://www.coles.com.au/browse",
        "Accept-Language": "en-AU,en;q=0.9",
        "Ocp-Apim-Subscription-Key": subscription_key,
    }
    requests: list[FetchRequest] = []
    for batch_index, offset in enumerate(range(0, len(ids), PRICE_BATCH_SIZE)):
        batch = ids[offset : offset + PRICE_BATCH_SIZE]
        query = build_products_info_query(batch)
        requests.append(
            FetchRequest(
                key=f"prices:coles:{batch_index}",
                url=GRAPHQL_URL,
                kind="prices",
                method="POST",
                headers=headers,
                body=json.dumps(
                    {"query": query, "variables": {"store": store_id}}
                ),
            )
        )
    return requests

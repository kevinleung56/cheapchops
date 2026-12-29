"""Bulk Coles price refresh via the public site GraphQL gateway."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from cheapchop.ingestion.adapters.base import ParseError
from cheapchop.ingestion.schemas import FetchRequest

GRAPHQL_URL = "https://www.coles.com.au/api/graphql"
PRODUCTS_INFO_CHUNK_SIZE = 35
PRODUCTS_INFO_MAX_ALIASES = 10
PRICE_BATCH_SIZE = PRODUCTS_INFO_CHUNK_SIZE * PRODUCTS_INFO_MAX_ALIASES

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

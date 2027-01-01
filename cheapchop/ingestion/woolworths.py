"""Woolworths Storefront GraphQL helpers and runtime token cache."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

from cheapchop.ingestion.adapters.base import ParseError
from cheapchop.ingestion.schemas import FetchRequest

DEFAULT_BASE_URL = "https://browse.woolworths.com.au"
DEFAULT_API_VERSION = "2026-01"
DEFAULT_STATE = "NSW"
WOOLWORTHS_RUNTIME_FILENAME = "woolworths_runtime.json"

_SHOPIFY_FEATURES_RE = re.compile(
    r"<script[^>]*id=[\"']shopify-features[\"'][^>]*>(.*?)</script>",
    re.IGNORECASE | re.DOTALL,
)
_ACCESS_TOKEN_RE = re.compile(r'"accessToken"\s*:\s*"([^"]+)"')

_CATALOGUE_FIELDS = """
  id
  handle
  title
  description
  vendor
  productType
  tags
  availableForSale
  onlineStoreUrl
  featuredImage { url altText }
  variants(first: 5) {
    nodes {
      id
      title
      sku
      barcode
      availableForSale
      price { amount }
      compareAtPrice { amount }
      unitPrice { amount }
      unitPriceMeasurement {
        quantityUnit
        quantityValue
        referenceUnit
        referenceValue
      }
    }
  }
"""


@dataclass(frozen=True)
class WoolworthsRuntimeConfig:
    storefront_access_token: str | None = None


def extract_storefront_token(html: str) -> str | None:
    if not html:
        return None
    match = _SHOPIFY_FEATURES_RE.search(html)
    if match:
        try:
            payload = json.loads(match.group(1))
        except (TypeError, ValueError):
            payload = None
        if isinstance(payload, dict):
            token = payload.get("accessToken")
            if isinstance(token, str) and token.strip():
                return token.strip()
    fallback = _ACCESS_TOKEN_RE.search(html)
    return fallback.group(1).strip() if fallback else None


def load_woolworths_runtime(path: Path) -> WoolworthsRuntimeConfig | None:
    try:
        payload = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    token = payload.get("storefront_access_token")
    if not isinstance(token, str) or not token.strip():
        return None
    return WoolworthsRuntimeConfig(storefront_access_token=token.strip())


def save_woolworths_runtime(path: Path, runtime: WoolworthsRuntimeConfig) -> None:
    if not runtime.storefront_access_token:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(
        json.dumps({"storefront_access_token": runtime.storefront_access_token})
    )
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def build_catalogue_query(
    *, state: str | None, page_size: int, after: str | None
) -> str:
    limit = max(1, min(int(page_size), 250))
    args = [f"first: {limit}"]
    normalised_state = (state or "").strip().lower()
    if normalised_state and normalised_state != "all":
        args.append(f'query: {json.dumps(f"tag:ww-range-{normalised_state}")}')
    if after:
        args.append(f"after: {json.dumps(after)}")
    return (
        "{ products("
        + ", ".join(args)
        + ") { nodes {"
        + _CATALOGUE_FIELDS
        + "} pageInfo { hasNextPage endCursor } } }"
    )


def build_catalogue_request(
    *,
    base_url: str,
    api_version: str,
    token: str,
    state: str | None,
    page_size: int,
    after: str | None = None,
    page: int = 1,
) -> FetchRequest:
    query = build_catalogue_query(state=state, page_size=page_size, after=after)
    url = (
        f"{base_url.rstrip('/')}/api/{api_version}/graphql.json?"
        + urlencode({"query": query})
    )
    return FetchRequest(
        key=f"woolworths:catalogue:page={page}",
        url=url,
        kind="catalogue",
        headers={
            "Accept": "application/json",
            "X-Shopify-Storefront-Access-Token": token,
        },
    )


def parse_catalogue_payload(text: str) -> dict[str, Any]:
    try:
        payload = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise ParseError(
            f"Woolworths response is not valid JSON: {type(exc).__name__}"
        ) from exc
    if not isinstance(payload, dict):
        raise ParseError("Woolworths GraphQL response must be a JSON object")
    errors = payload.get("errors")
    if errors:
        message: Any = errors
        if isinstance(errors, list) and errors:
            first = errors[0]
            message = first.get("message") if isinstance(first, dict) else first
        elif isinstance(errors, dict):
            message = errors.get("message") or errors
        raise ParseError(f"Woolworths GraphQL error: {str(message)[:240]}")
    data = payload.get("data")
    products = data.get("products") if isinstance(data, dict) else None
    if not isinstance(products, dict):
        raise ParseError("Woolworths GraphQL response missing products")
    return products


def refresh_woolworths_runtime(
    *,
    base_url: str,
    runtime_path: Path,
    user_agent: str,
    timeout_seconds: float = 30.0,
    client: httpx.Client | None = None,
    persist: bool = True,
) -> WoolworthsRuntimeConfig:
    """Fetch the storefront homepage once and cache its public access token."""
    own_client = client is None
    if client is None:
        client = httpx.Client(
            timeout=timeout_seconds,
            follow_redirects=True,
            headers={"User-Agent": user_agent},
        )
    try:
        response = client.get(
            base_url.rstrip("/") + "/", headers={"User-Agent": user_agent}
        )
    except httpx.HTTPError as exc:
        raise ParseError(
            f"Woolworths homepage refresh failed: {type(exc).__name__}"
        ) from exc
    finally:
        if own_client:
            client.close()
    if response.status_code >= 400:
        raise ParseError(
            f"Woolworths homepage refresh returned HTTP {response.status_code}"
        )
    token = extract_storefront_token(response.text)
    if not token:
        raise ParseError(
            "Woolworths homepage did not expose a storefront access token"
        )
    runtime = WoolworthsRuntimeConfig(storefront_access_token=token)
    if persist:
        save_woolworths_runtime(runtime_path, runtime)
    return runtime

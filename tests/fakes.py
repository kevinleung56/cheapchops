from __future__ import annotations

from typing import Any

import httpx

from cheapchop.ingestion.adapters.base import (
    ParseError,
    PlanContext,
    RawResponse,
    SourceAdapter,
    SourceBlockedError,
)
from cheapchop.ingestion.schemas import FetchRequest, SourceOffer


class FakeAdapter(SourceAdapter):
    source_id = "fake"
    retailer_id = "coles"
    source_type = "retailer_page"
    adapter_version = "fake-1"
    parser_version = 1
    stale_after_minutes = None

    def __init__(
        self,
        *,
        requests: list[FetchRequest] | None = None,
        payloads: dict[str, list[Any]] | None = None,
        errors: dict[str, str] | None = None,
        blocked: set[str] | None = None,
        include_product_refresh: bool = True,
    ):
        self.requests = requests or [
            FetchRequest(key="specials", url="https://example.test/specials", kind="specials")
        ]
        self.payloads = payloads or {}
        self.errors = errors or {}
        self.blocked = blocked or set()
        self.include_product_refresh = include_product_refresh
        self.planned_contexts: list[PlanContext] = []

    def plan_requests(self, context: PlanContext) -> list[FetchRequest]:
        self.planned_contexts.append(context)
        planned = list(self.requests)
        if self.include_product_refresh:
            for mapped in context.mapped_skus:
                if mapped.product_url:
                    planned.append(
                        FetchRequest(
                            key=f"product:{mapped.external_sku}",
                            url=mapped.product_url,
                            kind="product",
                            canonical_hint=mapped.canonical_slug,
                        )
                    )
        return planned

    def parse(self, response: RawResponse, request: FetchRequest) -> list[SourceOffer]:
        if request.key in self.blocked:
            raise SourceBlockedError(f"challenge page for {request.key}")
        if request.key in self.errors:
            raise ParseError(self.errors[request.key])
        return [
            item if isinstance(item, SourceOffer) else SourceOffer.model_validate(item)
            for item in self.payloads.get(request.key, [])
        ]


def make_http_client(responses: dict[str, tuple[int, str]] | None = None):
    mapping = responses or {}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        status, text = mapping.get(url, (200, "<html>ok</html>"))
        return httpx.Response(status, text=text, headers={"content-type": "text/html"})

    return httpx.Client(transport=httpx.MockTransport(handler))


def coles_offer(price_cents: int = 750, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "retailer_id": "coles",
        "external_sku": "409499",
        "name": "Kensington Pride Mangoes Medium",
        "brand": "Coles",
        "size_text": "1 Each",
        "pack_quantity": 1,
        "pack_unit": "each",
        "price_cents": price_cents,
        "offer_kind": "regular",
        "availability": "in_stock",
        "store_context": "catalogue",
        "product_url": "https://www.coles.com.au/product/example-409499",
        "category_path": "Fruit > Mangoes",
    }
    payload.update(overrides)
    return payload

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from cheapchop.ingestion.adapters.base import (
    ParseError,
    PlanContext,
    RawResponse,
    SourceAdapter,
)
from cheapchop.ingestion.schemas import FetchRequest, SourceOffer


class ManualAdapter(SourceAdapter):
    """Manual price entries from a YAML file. No network; one run can span retailers."""

    source_id = "manual"
    retailer_id = None
    source_type = "manual"
    adapter_version = "manual-1"
    parser_version = 1
    stale_after_minutes = None

    def __init__(self, path: Path | str = "config/manual_prices.yml"):
        self.path = Path(path)

    def plan_requests(self, context: PlanContext) -> list[FetchRequest]:
        return [FetchRequest(key="manual", url=str(self.path), kind="manual")]

    def parse(self, response: RawResponse, request: FetchRequest) -> list[SourceOffer]:
        try:
            data = yaml.safe_load(response.text)
        except yaml.YAMLError as exc:
            raise ParseError(f"invalid manual YAML: {exc}") from exc

        if data is None:
            entries: list[Any] = []
        elif isinstance(data, dict):
            entries = data.get("entries") or []
        elif isinstance(data, list):
            entries = data
        else:
            raise ParseError("manual YAML must be a list or a mapping with an `entries` list")

        offers: list[SourceOffer] = []
        for index, entry in enumerate(entries):
            if not isinstance(entry, dict):
                raise ParseError(f"manual entry {index} must be a mapping")
            try:
                offers.append(self._entry_to_offer(entry))
            except (ValidationError, KeyError, ValueError) as exc:
                raise ParseError(f"manual entry {index} invalid: {exc}") from exc
        return offers

    @staticmethod
    def _entry_to_offer(entry: dict[str, Any]) -> SourceOffer:
        retailer_id = str(entry["retailer"])
        item = entry.get("item")
        external_sku = entry.get("external_sku") or (
            f"manual:{item}" if item else None
        )
        if not external_sku:
            raise ValueError("manual entry needs `item` or `external_sku`")
        if "price_cents" in entry:
            price_cents = int(entry["price_cents"])
        elif "price" in entry:
            price_cents = int(round(float(entry["price"]) * 100))
        else:
            raise KeyError("price_cents or price")

        observed_at = entry.get("observed_at")
        if isinstance(observed_at, str):
            observed_at = datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
        elif isinstance(observed_at, datetime) is False:
            raise ValueError("manual entry needs an ISO `observed_at`")
        if observed_at.tzinfo is None:
            observed_at = observed_at.replace(tzinfo=timezone.utc)

        name = entry.get("name") or (
            f"{item.replace('-', ' ').title()} (manual)" if item else external_sku
        )
        attributes = {
            k: v
            for k, v in {
                "note": entry.get("note"),
                "canonical_hint": item,
                "manual": True,
            }.items()
            if v is not None
        }
        payload: dict[str, Any] = {
            "retailer_id": retailer_id,
            "location_external_id": entry.get("location") or "catalogue",
            "external_sku": external_sku,
            "name": name,
            "brand": entry.get("brand"),
            "size_text": entry.get("size_text"),
            "pack_quantity": entry.get("pack_quantity"),
            "pack_unit": entry.get("pack_unit"),
            "price_cents": price_cents,
            "regular_price_cents": entry.get("regular_price_cents"),
            "offer_kind": entry.get("offer_kind") or "regular",
            "promotion_type": entry.get("promotion_type"),
            "promotion_label": entry.get("promotion_label"),
            "valid_from": entry.get("valid_from"),
            "valid_until": entry.get("valid_until"),
            "availability": entry.get("availability") or "in_stock",
            "multibuy_quantity": entry.get("multibuy_quantity"),
            "multibuy_total_cents": entry.get("multibuy_total_cents"),
            "retailer_store_id": entry.get("retailer_store_id"),
            "store_context": entry.get("store_context") or "catalogue",
            "product_url": entry.get("product_url"),
            "image_url": entry.get("image_url"),
            "gtin": entry.get("gtin"),
            "observed_at": observed_at,
            "attributes": attributes,
            "canonical_hint": item,
        }
        return SourceOffer.model_validate(payload)

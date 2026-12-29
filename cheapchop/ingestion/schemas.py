from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

FetchKind = Literal[
    "specials",
    "search",
    "category",
    "browse",
    "browse_index",
    "product",
    "verify",
    "prices",
    "catalogue",
    "sitemap",
    "manual",
]
PackUnit = Literal["g", "kg", "mL", "L", "each"]


class FetchRequest(BaseModel):
    key: str
    url: str
    kind: FetchKind
    method: Literal["GET", "POST"] = "GET"
    body: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    canonical_hint: str | None = None
    catalog_scope: str | None = None


class SourceOffer(BaseModel):
    retailer_id: str
    location_external_id: str | None = None
    external_sku: str
    name: str
    brand: str | None = None
    size_text: str | None = None
    pack_quantity: Decimal | None = Field(default=None, gt=0)
    pack_unit: PackUnit | None = None
    category_path: str | None = None
    price_cents: int = Field(gt=0)
    regular_price_cents: int | None = Field(default=None, ge=0)
    offer_kind: Literal["regular", "promotion"] = "regular"
    promotion_type: str | None = None
    promotion_label: str | None = None
    valid_from: date | None = None
    valid_until: date | None = None
    availability: Literal["in_stock", "unavailable", "unknown"] = "unknown"
    multibuy_quantity: int | None = Field(default=None, gt=0)
    multibuy_total_cents: int | None = Field(default=None, ge=0)
    retailer_store_id: str | None = None
    store_context: Literal["configured_store", "network_default", "catalogue", "unknown"] = (
        "unknown"
    )
    product_url: str | None = None
    image_url: str | None = None
    unit_price_cents: Decimal | None = Field(default=None, ge=0)
    unit_price_measure: str | None = None
    gtin: str | None = None
    observed_at: datetime | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)
    canonical_hint: str | None = None

    @field_validator("pack_unit", mode="before")
    @classmethod
    def _normalise_pack_unit(cls, value: object) -> object:
        if value is None:
            return None
        text = str(value).strip().lower()
        mapping = {
            "g": "g",
            "gram": "g",
            "grams": "g",
            "kg": "kg",
            "kilogram": "kg",
            "kilograms": "kg",
            "ml": "mL",
            "millilitre": "mL",
            "millilitres": "mL",
            "l": "L",
            "litre": "L",
            "litres": "L",
            "ea": "each",
            "each": "each",
            "pk": "each",
            "pack": "each",
        }
        return mapping.get(text, text)

    @field_validator("observed_at")
    @classmethod
    def _aware_observed_at(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value

    @model_validator(mode="after")
    def _pack_quantity_and_unit_together(self) -> "SourceOffer":
        if (self.pack_quantity is None) != (self.pack_unit is None):
            raise ValueError("pack_quantity and pack_unit must both be present or both be absent")
        return self

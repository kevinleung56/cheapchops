from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from cheapchop.ingestion.schemas import FetchRequest, SourceOffer
from cheapchop.timeutil import default_promotion_end


class ParseError(Exception):
    """The response was not the page/data shape the adapter expected."""


class SourceBlockedError(ParseError):
    """The source served a bot-check/challenge page; stop and back off."""


class PartialParseError(ParseError):
    """Some entries parsed, some were invalid; valid offers should still be kept."""

    def __init__(
        self,
        message: str,
        *,
        offers: list["SourceOffer"] | None = None,
        errors: list[str] | None = None,
        retailers: set[str] | None = None,
    ):
        super().__init__(message)
        self.offers = list(offers or [])
        self.errors = list(errors or [])
        self.retailers = set(retailers or set())


@dataclass(frozen=True)
class MappedSku:
    external_sku: str
    product_url: str | None
    canonical_slug: str | None = None


@dataclass
class PlanContext:
    mapped_skus: list[MappedSku] = field(default_factory=list)
    config: dict[str, Any] = field(default_factory=dict)


@dataclass
class RawResponse:
    request: FetchRequest
    url: str
    status_code: int | None
    content_type: str | None
    body: bytes
    fetched_at: datetime

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")


class SourceAdapter(ABC):
    source_id: str
    retailer_id: str | None
    source_type: str
    adapter_version: str = "1.0"
    parser_version: int = 1
    stale_after_minutes: int | None = None

    @abstractmethod
    def plan_requests(self, context: PlanContext) -> list[FetchRequest]:
        """Return the requests this source run should make."""

    @abstractmethod
    def parse(self, response: RawResponse, request: FetchRequest) -> list[SourceOffer]:
        """Deterministically parse one raw response. Raise ParseError on unexpected pages."""

    def follow_up_requests(
        self, response: RawResponse, request: FetchRequest
    ) -> list[FetchRequest]:
        """Optional same-run links discovered in a response (e.g. pagination/subcategories)."""
        return []

    def parse_scope_update(
        self, response: RawResponse, request: FetchRequest
    ) -> dict | None:
        """Optional catalogue-scope metadata parsed from an index request."""
        return None

    def verification_url(self, sku: Any) -> str | None:
        """URL used to verify a missing SKU; defaults to the public product URL."""
        return getattr(sku, "product_url", None)

    def default_valid_until(self, fetched_at: datetime) -> date:
        return default_promotion_end(fetched_at)

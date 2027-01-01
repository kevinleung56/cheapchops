from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable
from uuid import UUID

import httpx
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm import aliased

from cheapchop.catalogue.grouping import rebuild_groups
from cheapchop.ingestion.adapters.base import (
    MappedSku,
    ParseError,
    PartialParseError,
    PlanContext,
    RawResponse,
    SourceAdapter,
    SourceBlockedError,
)
from cheapchop.ingestion.blob import LocalBlobStore, StoredBlob
from cheapchop.ingestion.schemas import FetchRequest, SourceOffer
from cheapchop.models import (
    CatalogScope,
    CatalogSkuPresence,
    CatalogSweep,
    CatalogSweepPage,
    CurrentPrice,
    IngestionRun,
    Location,
    PriceObservation,
    ProductGroup,
    ProductGroupMembership,
    RawDocument,
    Retailer,
    RetailerSku,
    SourceHealth,
    new_uuid,
)
from cheapchop.settings import Settings
from cheapchop.timeutil import ensure_aware, utcnow
from cheapchop.units import normalize_gtin


class OfferValidationError(Exception):
    pass


PERSIST_BATCH_SIZE = 500
# Incremental regrouping round-trips per SKU; beyond this size a single full
# reconciliation is faster on the micro VM (observed: 13k-SKU incremental
# ~15 min vs full 49k-SKU rebuild ~6 min).
FULL_REBUILD_SKU_THRESHOLD = 5000


@dataclass
class RunReport:
    run_id: UUID | None
    source_id: str
    status: str
    request_count: int
    raw_document_count: int
    offer_count: int
    error_count: int
    errors: list[str] = field(default_factory=list)
    catalogue_offer_count: int = 0
    tracked_offer_count: int = 0
    manual_offer_count: int = 0
    observations_added: int = 0
    observations_superseded: int = 0
    verified_missing: int = 0
    dry_run: bool = False
    blocked: bool = False


@dataclass
class Fetched:
    request: FetchRequest
    response: RawResponse | None
    error: str | None
    note: str | None = None
    blocked_hint: bool = False


@dataclass
class PreparedOffer:
    offer: SourceOffer
    raw_fetched_at: datetime
    request_key: str
    request_kind: str
    raw_document_id: UUID | None = None
    rank: int = 1


@dataclass
class _PersistContext:
    """Per-run caches to avoid repeating lookups and flushes per offer."""

    locations: dict[tuple[str, str | None], tuple[Retailer, Location]] = field(
        default_factory=dict
    )
    skus: dict[tuple[str, str], RetailerSku] = field(default_factory=dict)
    current_prices: dict[tuple[Any, Any], CurrentPrice] = field(default_factory=dict)
    new_skus: list[RetailerSku] = field(default_factory=list)
    pending_observations: list[
        tuple[PriceObservation, CurrentPrice | None, tuple[Any, Any], datetime]
    ] = field(default_factory=list)


@dataclass
class Outcome:
    fetched: Fetched
    stored: StoredBlob | None = None
    parse_status: str = "failed"
    error_text: str | None = None
    offers: list[SourceOffer] = field(default_factory=list)
    raw_document_id: UUID | None = None
    raw_document: RawDocument | None = None
    attempted_retailers: set[str] = field(default_factory=set)


def _truncate(text: str, limit: int = 500) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _is_failed_outcome(outcome: "Outcome") -> bool:
    if outcome.parse_status == "not_found":
        return False
    return outcome.fetched.error is not None or outcome.parse_status in ("failed", "blocked")


def _extension_for(content_type: str | None, url: str = "") -> str:
    ct = (content_type or "").lower()
    if "json" in ct:
        return ".json"
    if "yaml" in ct or "yml" in ct or url.endswith((".yml", ".yaml")):
        return ".yaml"
    if "html" in ct:
        return ".html"
    if "text/plain" in ct:
        return ".txt"
    return ".bin"


def _offer_fields(offer: SourceOffer) -> dict[str, Any]:
    return {
        "price_cents": offer.price_cents,
        "regular_price_cents": offer.regular_price_cents,
        "currency": "AUD",
        "offer_kind": offer.offer_kind,
        "promotion_type": offer.promotion_type,
        "promotion_label": offer.promotion_label,
        "valid_from": offer.valid_from,
        "valid_until": offer.valid_until,
        "availability": offer.availability,
        "multibuy_quantity": offer.multibuy_quantity,
        "multibuy_total_cents": offer.multibuy_total_cents,
        "retailer_store_id": offer.retailer_store_id,
        "store_context": offer.store_context,
    }


def _offer_tier(*, source_type: str, tracked: bool) -> str:
    if tracked:
        return "tracked"
    if source_type == "manual":
        return "manual"
    return "catalogue"


def _tier_counts(counts: dict[str, int]) -> dict[str, int]:
    return {
        "catalogue_offer_count": counts["catalogue"],
        "tracked_offer_count": counts["tracked"],
        "manual_offer_count": counts["manual"],
    }


class IngestionService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        settings: Settings | None = None,
        blob_store: LocalBlobStore | None = None,
        http_client: httpx.Client | None = None,
        session_clients: Mapping[str, Any] | None = None,
        sleep=time.sleep,
        clock: Callable[[], datetime] = utcnow,
    ):
        self.session_factory = session_factory
        self.settings = settings or Settings()
        self.blob_store = blob_store or LocalBlobStore(self.settings.raw_data_dir)
        self.http_client = http_client
        self.session_clients = dict(session_clients or {})
        self.sleep = sleep
        self.clock = clock
        self.adapters: dict[str, SourceAdapter] = {}
        self.source_configs: dict[str, dict[str, Any]] = {}

    def register(self, adapter: SourceAdapter, config: dict[str, Any] | None = None) -> None:
        self.adapters[adapter.source_id] = adapter
        self.source_configs[adapter.source_id] = config or {}

    def fetch_request(self, source_id: str, request: FetchRequest) -> Fetched:
        """Fetch one planning request without storing raw docs or offers."""
        adapter = self.adapters.get(source_id)
        if adapter is None:
            raise KeyError(f"adapter not registered: {source_id}")
        return self._fetch_one(adapter, request)

    # ── fetching ───────────────────────────────────────────────────────────

    def _fetch_one(self, adapter: SourceAdapter, request: FetchRequest) -> Fetched:
        if adapter.source_type == "manual" or request.kind == "manual":
            raw_path = request.url[7:] if request.url.startswith("file://") else request.url
            path = Path(raw_path)
            if not path.exists():
                return Fetched(request=request, response=None, error=f"manual file not found: {path}")
            body = path.read_bytes()
            return Fetched(
                request=request,
                response=RawResponse(
                    request=request,
                    url=f"file://{path}",
                    status_code=200,
                    content_type="application/yaml",
                    body=body,
                    fetched_at=self.clock(),
                ),
                error=None,
            )

        if self.http_client is None and adapter.source_id in self.session_clients:
            client = self.session_clients[adapter.source_id]
            result = client.fetch(request)
            return Fetched(
                request=request,
                response=result.response,
                error=result.error,
                note=result.note,
                blocked_hint=result.blocked_hint,
            )

        headers = {
            "User-Agent": self.settings.user_agent,
            "Accept-Language": "en-AU,en;q=0.9",
            **request.headers,
        }
        max_retries = max(0, self.settings.fetch_max_retries)
        last_error: str | None = None
        last_response: RawResponse | None = None
        for attempt in range(max_retries + 1):
            try:
                if self.http_client is not None:
                    response = self.http_client.get(request.url, headers=headers)
                else:
                    with httpx.Client(
                        timeout=self.settings.fetch_timeout_seconds,
                        follow_redirects=True,
                        headers=headers,
                    ) as client:
                        response = client.get(request.url)
                fetched_at = self.clock()
                last_response = RawResponse(
                    request=request,
                    url=str(response.url),
                    status_code=response.status_code,
                    content_type=response.headers.get("content-type"),
                    body=response.content,
                    fetched_at=fetched_at,
                )
                if response.status_code >= 500 or response.status_code == 429:
                    last_error = f"HTTP {response.status_code}"
                    if attempt < max_retries:
                        self.sleep(min(5.0, 0.5 * (2**attempt)))
                        continue
                if response.status_code >= 400:
                    last_error = f"HTTP {response.status_code}"
                    return Fetched(request=request, response=last_response, error=last_error)
                return Fetched(request=request, response=last_response, error=None)
            except httpx.HTTPError as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                if attempt < max_retries:
                    self.sleep(min(5.0, 0.5 * (2**attempt)))
                    continue
                return Fetched(request=request, response=None, error=last_error)
        if last_response is not None:
            return Fetched(request=request, response=last_response, error=last_error or "request failed")
        return Fetched(request=request, response=None, error=last_error or "request failed")

    # ── planning / parsing ─────────────────────────────────────────────────

    def _mapped_skus(self, session: Session, adapter: SourceAdapter) -> list[MappedSku]:
        if not adapter.retailer_id:
            return []
        rows = session.execute(
            select(RetailerSku.external_sku, RetailerSku.product_url, ProductGroup.slug)
            .join(
                ProductGroupMembership,
                ProductGroupMembership.retailer_sku_id == RetailerSku.id,
            )
            .join(ProductGroup, ProductGroup.id == ProductGroupMembership.group_id)
            .where(
                RetailerSku.retailer_id == adapter.retailer_id,
                RetailerSku.active.is_(True),
                ProductGroupMembership.active.is_(True),
                ProductGroupMembership.source.in_(("curated", "manual")),
                ProductGroup.active.is_(True),
            )
            .distinct()
        ).all()
        return [MappedSku(external_sku=row[0], product_url=row[1], canonical_slug=row[2]) for row in rows]

    def _parse_outcome(self, adapter: SourceAdapter, fetched: Fetched) -> Outcome:
        outcome = Outcome(fetched=fetched)
        if fetched.blocked_hint:
            # The session client already established this is a challenge/bot
            # page; do not let a JSON/HTML body parser turn it into a generic
            # parse error (which would use failure backoff instead of the
            # blocked cooldown policy).
            outcome.parse_status = "blocked"
            outcome.error_text = _truncate(
                fetched.note or fetched.error or "source blocked"
            )
            return outcome
        if fetched.response is None:
            outcome.error_text = _truncate(fetched.error or "request failed")
            return outcome
        if (
            fetched.request.kind in ("product", "verify")
            and fetched.response.status_code in (404, 410)
        ):
            outcome.parse_status = "not_found"
            outcome.error_text = None
            return outcome
        if (
            fetched.request.kind == "browse"
            and fetched.response.status_code in (404, 410)
        ):
            # A page beyond the end of a shrunk category is an empty result,
            # not a failed sweep page.
            outcome.parse_status = "parsed"
            outcome.error_text = None
            return outcome
        if fetched.error is not None:
            outcome.error_text = _truncate(fetched.error)
            return outcome
        try:
            raw_offers = adapter.parse(fetched.response, fetched.request)
            outcome.parse_status = "parsed"
        except PartialParseError as exc:
            raw_offers = exc.offers
            outcome.attempted_retailers = set(exc.retailers)
            outcome.error_text = _truncate("; ".join(exc.errors) or str(exc))
            outcome.parse_status = "partial" if raw_offers else "failed"
        except SourceBlockedError as exc:
            message = str(exc)
            if fetched.note:
                message = f"{message} ({fetched.note})"
            outcome.error_text = _truncate(message)
            outcome.parse_status = "blocked"
            return outcome
        except ParseError as exc:
            outcome.error_text = _truncate(str(exc))
            return outcome
        except ValidationError as exc:
            outcome.error_text = _truncate(f"offer validation failed: {exc}")
            return outcome
        except Exception as exc:  # source isolation: a broken parser must not abort the run
            outcome.error_text = _truncate(f"parse failed: {type(exc).__name__}: {exc}")
            return outcome

        try:
            validated: list[SourceOffer] = []
            for item in raw_offers:
                offer = item if isinstance(item, SourceOffer) else SourceOffer.model_validate(item)
                if adapter.retailer_id is not None and offer.retailer_id != adapter.retailer_id:
                    raise ValueError(
                        f"offer retailer {offer.retailer_id!r} does not match adapter {adapter.retailer_id!r}"
                    )
                if offer.offer_kind == "promotion" and offer.valid_until is None:
                    offer = offer.model_copy(
                        update={"valid_until": adapter.default_valid_until(fetched.response.fetched_at)}
                    )
                validated.append(offer)
            outcome.offers = validated
            if outcome.parse_status == "partial" and not validated:
                outcome.parse_status = "failed"
        except (ParseError, ValueError, ValidationError) as exc:
            outcome.offers = []
            outcome.parse_status = "failed"
            outcome.error_text = _truncate(f"offer validation failed: {exc}")
        return outcome

    def _prepared_offers(self, outcomes: list[Outcome]) -> tuple[list[PreparedOffer], list[str]]:
        prepared: list[PreparedOffer] = []
        errors: list[str] = []
        for outcome in outcomes:
            if outcome.error_text:
                errors.append(f"{outcome.fetched.request.key}: {outcome.error_text}")
            for offer in outcome.offers:
                prepared.append(
                    PreparedOffer(
                        offer=offer,
                        raw_fetched_at=outcome.fetched.response.fetched_at if outcome.fetched.response else self.clock(),
                        request_key=outcome.fetched.request.key,
                        request_kind=outcome.fetched.request.kind,
                        raw_document_id=outcome.raw_document_id,
                        rank=2 if outcome.fetched.request.kind == "product" else 1,
                    )
                )
        deduped: dict[tuple[str, str, str], PreparedOffer] = {}
        for item in prepared:
            offer = item.offer
            key = (offer.retailer_id, offer.external_sku, offer.location_external_id or "catalogue")
            existing = deduped.get(key)
            if existing is None or item.rank >= existing.rank:
                deduped[key] = item
        return list(deduped.values()), errors

    # ── persistence helpers ────────────────────────────────────────────────

    def _resolve_location_key(
        self,
        session: Session,
        retailer_id: str,
        location_external_id: str | None,
        ctx: _PersistContext | None = None,
    ) -> tuple[Retailer, Location]:
        key = (retailer_id, location_external_id)
        if ctx is not None and key in ctx.locations:
            return ctx.locations[key]
        retailer = session.get(Retailer, retailer_id)
        if retailer is None:
            raise OfferValidationError(f"unknown retailer {retailer_id!r}")
        if location_external_id:
            location = session.scalars(
                select(Location).where(
                    Location.retailer_id == retailer_id,
                    Location.external_id == location_external_id,
                )
            ).first()
        else:
            location = session.scalars(
                select(Location).where(
                    Location.retailer_id == retailer_id,
                    Location.is_default.is_(True),
                )
            ).first()
        if location is None:
            raise OfferValidationError(
                f"unknown location {location_external_id or 'default'!r} for {retailer_id}"
            )
        if ctx is not None:
            ctx.locations[key] = (retailer, location)
        return retailer, location

    def _resolve_location(
        self,
        session: Session,
        offer: SourceOffer,
        ctx: _PersistContext | None = None,
    ) -> tuple[Retailer, Location]:
        return self._resolve_location_key(
            session, offer.retailer_id, offer.location_external_id, ctx
        )

    def _upsert_sku(
        self,
        session: Session,
        adapter: SourceAdapter,
        prepared: PreparedOffer,
        now: datetime,
        ctx: _PersistContext | None = None,
    ) -> tuple[RetailerSku, int, str | None]:
        offer = prepared.offer
        sku_key = (offer.retailer_id, offer.external_sku)
        if ctx is not None:
            existing = ctx.skus.get(sku_key)
        else:
            existing = session.scalars(
                select(RetailerSku).where(
                    RetailerSku.retailer_id == offer.retailer_id,
                    RetailerSku.external_sku == offer.external_sku,
                )
            ).first()
        incoming_ts = ensure_aware(prepared.raw_fetched_at)
        if existing is not None and incoming_ts < ensure_aware(existing.last_seen_at):
            # Older raw data (typically a replay) must never rewrite newer SKU metadata
            # or suspend a mapping that an operator has since confirmed.
            return existing, 0, None

        incoming_pack_q = Decimal(offer.pack_quantity) if offer.pack_quantity is not None else None
        incoming_known_pack = incoming_pack_q is not None and offer.pack_unit is not None
        existing_known_pack = (
            existing is not None
            and existing.pack_quantity is not None
            and existing.pack_unit is not None
        )
        pack_changed = False
        pack_warning: str | None = None
        if existing_known_pack and not incoming_known_pack:
            pack_changed = True
            pack_warning = (
                f"{offer.retailer_id}/{offer.external_sku}: pack size missing/unparseable; "
                "existing pack kept for review"
            )
        elif (
            existing_known_pack
            and incoming_known_pack
            and (
                Decimal(existing.pack_quantity) != incoming_pack_q
                or existing.pack_unit != offer.pack_unit
            )
        ):
            pack_changed = True
            pack_warning = (
                f"{offer.retailer_id}/{offer.external_sku}: pack size changed "
                f"{existing.pack_quantity}{existing.pack_unit} -> "
                f"{incoming_pack_q}{offer.pack_unit}"
            )

        if existing is not None:
            attrs = dict(existing.attributes or {})
            sku = existing
        else:
            sku = RetailerSku(
                id=new_uuid(),
                retailer_id=offer.retailer_id,
                external_sku=offer.external_sku,
                name=offer.name,
                first_seen_at=prepared.raw_fetched_at,
                last_seen_at=prepared.raw_fetched_at,
                attributes={},
            )
            if ctx is not None:
                ctx.skus[sku_key] = sku
                ctx.new_skus.append(sku)
            else:
                session.add(sku)
            attrs = {}

        sku.name = offer.name
        if offer.brand is not None:
            sku.brand = offer.brand
        if offer.size_text is not None:
            sku.size_text = offer.size_text
        if incoming_known_pack:
            sku.pack_quantity = incoming_pack_q
            sku.pack_unit = offer.pack_unit
        if offer.unit_price_cents is not None:
            sku.unit_price_cents = Decimal(offer.unit_price_cents)
        if offer.unit_price_measure is not None:
            sku.unit_price_measure = offer.unit_price_measure
        if offer.category_path is not None:
            sku.category_path = offer.category_path
        if offer.image_url is not None:
            sku.image_url = offer.image_url
        if offer.product_url is not None:
            sku.product_url = offer.product_url
        if offer.gtin is not None:
            sku.gtin = normalize_gtin(offer.gtin) or offer.gtin
        attrs.update(offer.attributes or {})
        attrs["last_request_key"] = prepared.request_key
        attrs["last_request_kind"] = prepared.request_kind
        attrs["last_source_type"] = adapter.source_type
        if offer.canonical_hint:
            attrs["canonical_hint"] = offer.canonical_hint
        sku.attributes = attrs
        sku.active = True
        sku.lifecycle_status = "active"
        sku.missing_since = None
        sku.missing_sweeps = 0
        sku.withdrawn_at = None
        sku.removal_reason = None
        if existing is not None:
            sku.last_seen_at = max(ensure_aware(existing.last_seen_at), incoming_ts)
        if ctx is None:
            session.flush()

        return sku, 0, pack_warning

    @staticmethod
    def _current_matches(
        current: CurrentPrice,
        fields: dict[str, Any],
        source_type: str,
        observed_at: datetime,
    ) -> bool:
        for key, value in fields.items():
            if key == "price_cents":
                if current.current_price_cents != value:
                    return False
            elif getattr(current, key) != value:
                return False
        if source_type == "manual" and current.observed_at != observed_at:
            return False
        return True

    @staticmethod
    def _mirror_current(current: CurrentPrice, obs: PriceObservation) -> None:
        current.last_observation_id = obs.id
        current.current_price_cents = obs.price_cents
        current.regular_price_cents = obs.regular_price_cents
        current.currency = obs.currency
        current.offer_kind = obs.offer_kind
        current.promotion_type = obs.promotion_type
        current.promotion_label = obs.promotion_label
        current.valid_from = obs.valid_from
        current.valid_until = obs.valid_until
        current.availability = obs.availability
        current.multibuy_quantity = obs.multibuy_quantity
        current.multibuy_total_cents = obs.multibuy_total_cents
        current.retailer_store_id = obs.retailer_store_id
        current.store_context = obs.store_context
        current.source_type = obs.source_type
        current.observed_at = obs.observed_at
        current.parser_version = obs.parser_version

    @staticmethod
    def _observation_wins(
        session: Session,
        obs: PriceObservation,
        current: CurrentPrice | None,
    ) -> bool:
        if current is None:
            return True
        existing_obs = session.get(PriceObservation, current.last_observation_id)
        if existing_obs is None:
            return True
        new_key = (
            ensure_aware(obs.observed_at),
            obs.parser_version,
            obs.id,
        )
        old_key = (
            ensure_aware(existing_obs.observed_at),
            existing_obs.parser_version,
            existing_obs.id,
        )
        return new_key > old_key

    def _build_persist_context(
        self, session: Session, prepared: list[PreparedOffer]
    ) -> _PersistContext:
        ctx = _PersistContext()
        keys_by_retailer: dict[str, set[str]] = {}
        for item in prepared:
            keys_by_retailer.setdefault(item.offer.retailer_id, set()).add(
                item.offer.external_sku
            )
        for retailer_id, external_skus in keys_by_retailer.items():
            ordered = sorted(external_skus)
            for start in range(0, len(ordered), PERSIST_BATCH_SIZE):
                chunk = ordered[start : start + PERSIST_BATCH_SIZE]
                for sku in session.scalars(
                    select(RetailerSku).where(
                        RetailerSku.retailer_id == retailer_id,
                        RetailerSku.external_sku.in_(chunk),
                    )
                ).all():
                    ctx.skus[(sku.retailer_id, sku.external_sku)] = sku

        location_keys = {
            (item.offer.retailer_id, item.offer.location_external_id)
            for item in prepared
        }
        for retailer_id, location_external_id in location_keys:
            try:
                self._resolve_location_key(
                    session, retailer_id, location_external_id, ctx
                )
            except OfferValidationError:
                continue

        sku_ids = [sku.id for sku in ctx.skus.values()]
        location_ids = [location.id for _retailer, location in ctx.locations.values()]
        for location_id in location_ids:
            for start in range(0, len(sku_ids), PERSIST_BATCH_SIZE):
                chunk = sku_ids[start : start + PERSIST_BATCH_SIZE]
                for current in session.scalars(
                    select(CurrentPrice).where(
                        CurrentPrice.location_id == location_id,
                        CurrentPrice.retailer_sku_id.in_(chunk),
                    )
                ).all():
                    ctx.current_prices[
                        (current.retailer_sku_id, current.location_id)
                    ] = current
        return ctx

    def _apply_pending_observations(
        self, session: Session, ctx: _PersistContext, run: IngestionRun
    ) -> None:
        if not ctx.new_skus and not ctx.pending_observations:
            return
        new_skus = ctx.new_skus
        ctx.new_skus = []
        pending = ctx.pending_observations
        ctx.pending_observations = []
        if new_skus:
            session.add_all(new_skus)
            session.flush()
        if not pending:
            return
        session.add_all([obs for obs, _current, _key, _checked in pending])
        session.flush()
        for obs, current, key, checked_at in pending:
            if current is None:
                current = CurrentPrice(
                    retailer_sku_id=obs.retailer_sku_id,
                    location_id=obs.location_id,
                    last_observation_id=obs.id,
                    last_run_id=run.id,
                    current_price_cents=obs.price_cents,
                    regular_price_cents=obs.regular_price_cents,
                    currency=obs.currency,
                    offer_kind=obs.offer_kind,
                    promotion_type=obs.promotion_type,
                    promotion_label=obs.promotion_label,
                    valid_from=obs.valid_from,
                    valid_until=obs.valid_until,
                    availability=obs.availability,
                    multibuy_quantity=obs.multibuy_quantity,
                    multibuy_total_cents=obs.multibuy_total_cents,
                    retailer_store_id=obs.retailer_store_id,
                    store_context=obs.store_context,
                    source_type=obs.source_type,
                    observed_at=obs.observed_at,
                    last_checked_at=checked_at,
                    parser_version=obs.parser_version,
                )
                session.add(current)
                ctx.current_prices[key] = current
            elif self._observation_wins(session, obs, current):
                self._mirror_current(current, obs)
                current.last_checked_at = max(ensure_aware(current.last_checked_at), checked_at)
                current.last_run_id = run.id
            else:
                # Keep older observations in history without regressing the current snapshot.
                current.last_checked_at = max(ensure_aware(current.last_checked_at), checked_at)
                current.last_run_id = run.id

    def _persist_live_offer(
        self,
        session: Session,
        adapter: SourceAdapter,
        run: IngestionRun,
        prepared: PreparedOffer,
        now: datetime,
        ctx: _PersistContext | None = None,
    ) -> tuple[RetailerSku, bool, str | None]:
        offer = prepared.offer
        _retailer, location = self._resolve_location(session, offer, ctx)
        sku, _suspended, warning = self._upsert_sku(session, adapter, prepared, now, ctx)
        fields = _offer_fields(offer)
        observed_at = offer.observed_at if offer.observed_at is not None else prepared.raw_fetched_at
        checked_at = observed_at if adapter.source_type == "manual" else prepared.raw_fetched_at
        current_key = (sku.id, location.id)
        if ctx is not None:
            current = ctx.current_prices.get(current_key)
        else:
            current = session.get(CurrentPrice, current_key)
        if current is not None and self._current_matches(current, fields, adapter.source_type, observed_at):
            current.last_checked_at = max(ensure_aware(current.last_checked_at), checked_at)
            current.last_run_id = run.id
            return sku, False, warning

        obs = PriceObservation(
            retailer_sku_id=sku.id,
            location_id=location.id,
            run_id=run.id,
            raw_document_id=prepared.raw_document_id,
            parser_version=adapter.parser_version,
            source_type=adapter.source_type,
            observed_at=observed_at,
            attributes=offer.attributes or {},
            **fields,
        )
        if ctx is not None:
            ctx.pending_observations.append((obs, current, current_key, checked_at))
            if (
                len(ctx.pending_observations) >= PERSIST_BATCH_SIZE
                or len(ctx.new_skus) >= PERSIST_BATCH_SIZE
            ):
                self._apply_pending_observations(session, ctx, run)
            return sku, True, warning
        session.add(obs)
        session.flush()
        if current is None:
            current = CurrentPrice(
                retailer_sku_id=sku.id,
                location_id=location.id,
                last_observation_id=obs.id,
                last_run_id=run.id,
                current_price_cents=obs.price_cents,
                regular_price_cents=obs.regular_price_cents,
                currency=obs.currency,
                offer_kind=obs.offer_kind,
                promotion_type=obs.promotion_type,
                promotion_label=obs.promotion_label,
                valid_from=obs.valid_from,
                valid_until=obs.valid_until,
                availability=obs.availability,
                multibuy_quantity=obs.multibuy_quantity,
                multibuy_total_cents=obs.multibuy_total_cents,
                retailer_store_id=obs.retailer_store_id,
                store_context=obs.store_context,
                source_type=obs.source_type,
                observed_at=observed_at,
                last_checked_at=checked_at,
                parser_version=adapter.parser_version,
            )
            session.add(current)
        elif self._observation_wins(session, obs, current):
            self._mirror_current(current, obs)
            current.last_checked_at = max(ensure_aware(current.last_checked_at), checked_at)
            current.last_run_id = run.id
        else:
            # Keep older observations in history without regressing the current snapshot.
            current.last_checked_at = max(ensure_aware(current.last_checked_at), checked_at)
        session.flush()
        return sku, True, warning

    def _source_health(
        self,
        session: Session,
        *,
        source_id: str,
        retailer_id: str,
        run: IngestionRun,
        started_at: datetime,
        finished_at: datetime,
        status: str,
        stale_after_minutes: int | None,
        message: str | None,
    ) -> None:
        health = session.get(SourceHealth, (source_id, retailer_id))
        if health is None:
            health = SourceHealth(
                source_id=source_id,
                retailer_id=retailer_id,
                last_status=status,
                last_attempt_at=started_at,
                stale_after_minutes=stale_after_minutes,
            )
            session.add(health)
        health.last_run_id = run.id
        health.last_status = status
        health.last_attempt_at = started_at
        if status == "succeeded":
            health.last_success_at = finished_at
        if stale_after_minutes is not None:
            health.stale_after_minutes = stale_after_minutes
        health.message = _truncate(message, 500) if message else None
        session.flush()

    @staticmethod
    def _run_status(
        *,
        request_count: int,
        failed_requests: int,
        errors: list[str],
    ) -> str:
        if request_count == 0:
            return "failed"
        if failed_requests >= request_count:
            return "failed"
        if failed_requests > 0 or errors:
            return "partial"
        return "succeeded"

    # ── live ingestion ─────────────────────────────────────────────────────

    def reconcile_catalogue_absence(
        self,
        source_id: str,
        retailer_id: str,
        run_id: UUID | str,
        *,
        withdraw_after_runs: int = 2,
    ) -> tuple[int, int]:
        """Mark active SKUs absent from a complete catalogue run missing/withdrawn.

        A catalogue discovery run fetches the retailer's whole searchable
        catalogue in one run. Only a clean succeeded run is authoritative; any
        SKU last seen before that run's start is considered absent. Absent SKUs
        are marked missing first and withdrawn after repeated complete runs.
        """
        run_uuid = run_id if isinstance(run_id, UUID) else UUID(str(run_id))
        with self.session_factory() as session:
            run = session.get(IngestionRun, run_uuid)
            if (
                run is None
                or run.source_id != source_id
                or run.status != "succeeded"
            ):
                return 0, 0
            cutoff = ensure_aware(run.started_at)
            absent = session.scalars(
                select(RetailerSku).where(
                    RetailerSku.retailer_id == retailer_id,
                    RetailerSku.lifecycle_status.in_(("active", "missing")),
                    RetailerSku.last_seen_at < cutoff,
                )
            ).all()
            if not absent:
                return 0, 0
            now = self.clock()
            missing = 0
            withdrawn = 0
            for sku in absent:
                sku.missing_sweeps = int(sku.missing_sweeps or 0) + 1
                if sku.missing_since is None:
                    sku.missing_since = now
                if sku.missing_sweeps >= withdraw_after_runs:
                    self._mark_sku_withdrawn(
                        session,
                        retailer_id,
                        sku.external_sku,
                        reason="catalogue_absent",
                        now=now,
                    )
                    withdrawn += 1
                else:
                    sku.lifecycle_status = "missing"
                    missing += 1
            session.flush()
            if withdrawn:
                rebuild_groups(session)
            session.commit()
            return missing, withdrawn

    def plan_source_requests(self, source_id: str, session: Session) -> list[FetchRequest]:
        adapter = self.adapters.get(source_id)
        if adapter is None:
            raise KeyError(f"adapter not registered: {source_id}")
        mapped = self._mapped_skus(session, adapter)
        config = dict(self.source_configs.get(source_id) or {})
        scope_key = str(
            config.get("browse_scope")
            or getattr(adapter, "config", {}).get("browse_scope")
            or f"{source_id}:browse:all"
        )
        scope = session.get(CatalogScope, scope_key)
        if scope is not None and scope.pages:
            config["browse_paths"] = list(scope.pages)
        context = PlanContext(mapped_skus=mapped, config=config)
        return adapter.plan_requests(context)

    def _mark_sku_withdrawn(
        self,
        session: Session,
        retailer_id: str | None,
        external_sku: str,
        *,
        reason: str,
        now: datetime,
    ) -> Any:
        if not retailer_id:
            return None
        sku = session.scalars(
            select(RetailerSku).where(
                RetailerSku.retailer_id == retailer_id,
                RetailerSku.external_sku == external_sku,
            )
        ).first()
        if sku is None or sku.lifecycle_status == "withdrawn":
            return sku.id if sku is not None else None
        sku.active = False
        sku.lifecycle_status = "withdrawn"
        sku.withdrawn_at = sku.withdrawn_at or now
        sku.removal_reason = reason[:80]
        if sku.missing_since is None:
            sku.missing_since = now
        for membership in session.scalars(
            select(ProductGroupMembership).where(
                ProductGroupMembership.retailer_sku_id == sku.id,
                ProductGroupMembership.active.is_(True),
            )
        ).all():
            membership.active = False
        return sku.id

    def _record_catalog_success(
        self,
        session: Session,
        source_id: str,
        adapter: SourceAdapter,
        request: FetchRequest,
        offers: list[SourceOffer],
        *,
        now: datetime,
    ) -> bool:
        scope = request.catalog_scope
        if not scope or not adapter.retailer_id or request.kind != "browse":
            return False
        sweep = session.scalars(
            select(CatalogSweep)
            .where(
                CatalogSweep.source_id == source_id,
                CatalogSweep.scope_key == scope,
                CatalogSweep.status == "running",
            )
            .order_by(CatalogSweep.started_at.desc())
        ).first()
        if sweep is None:
            planned = self.plan_source_requests(source_id, session)
            keys = [item.key for item in planned if item.catalog_scope == scope]
            if request.key not in keys:
                keys.append(request.key)
            sweep = CatalogSweep(
                source_id=source_id,
                scope_key=scope,
                status="running",
                expected_pages=len(keys),
                succeeded_pages=0,
                total_results=0,
                started_at=now,
            )
            session.add(sweep)
            session.flush()
            for key in keys:
                session.add(
                    CatalogSweepPage(
                        sweep_id=sweep.id,
                        request_key=key,
                        status="pending",
                    )
                )
            session.flush()
        page = session.scalars(
            select(CatalogSweepPage).where(
                CatalogSweepPage.sweep_id == sweep.id,
                CatalogSweepPage.request_key == request.key,
            )
        ).first()
        if page is None:
            page = CatalogSweepPage(
                sweep_id=sweep.id,
                request_key=request.key,
                status="pending",
            )
            session.add(page)
            sweep.expected_pages += 1
            session.flush()
        if page.status != "succeeded":
            page.status = "succeeded"
            page.result_count = len(offers)
            page.completed_at = now
            sweep.succeeded_pages += 1
            sweep.total_results += len(offers)
        else:
            page.result_count = len(offers)
            page.completed_at = now

        external_skus = {offer.external_sku for offer in offers}
        if external_skus:
            skus = session.scalars(
                select(RetailerSku).where(
                    RetailerSku.retailer_id == adapter.retailer_id,
                    RetailerSku.external_sku.in_(external_skus),
                )
            ).all()
            for sku in skus:
                presence = session.scalars(
                    select(CatalogSkuPresence).where(
                        CatalogSkuPresence.scope_key == scope,
                        CatalogSkuPresence.retailer_sku_id == sku.id,
                    )
                ).first()
                if presence is None:
                    presence = CatalogSkuPresence(
                        scope_key=scope,
                        retailer_sku_id=sku.id,
                        missing_sweeps=0,
                    )
                    session.add(presence)
                presence.last_seen_sweep_id = sweep.id
                presence.last_seen_at = now
                presence.missing_since = None
                presence.missing_sweeps = 0

        completed = False
        if sweep.expected_pages > 0 and sweep.succeeded_pages >= sweep.expected_pages:
            completed = True
            sweep.status = "complete"
            sweep.completed_at = now
            session.flush()
            for presence in session.scalars(
                select(CatalogSkuPresence).where(CatalogSkuPresence.scope_key == scope)
            ).all():
                if presence.last_seen_sweep_id == sweep.id:
                    continue
                presence.missing_sweeps += 1
                if presence.missing_since is None:
                    presence.missing_since = now
                sku = session.get(RetailerSku, presence.retailer_sku_id)
                if sku is not None and sku.active and sku.lifecycle_status != "withdrawn":
                    sku.lifecycle_status = "missing"
                    sku.missing_since = presence.missing_since
                    sku.missing_sweeps = presence.missing_sweeps
        session.flush()
        return completed

    def run_source(self, source_id: str, *, dry_run: bool = False) -> RunReport:
        if source_id not in self.adapters:
            raise KeyError(f"adapter not registered: {source_id}")
        with self.session_factory() as session:
            requests = self.plan_source_requests(source_id, session)
        return self.run_requests(source_id, requests, dry_run=dry_run)

    def run_requests(
        self,
        source_id: str,
        requests: list[FetchRequest],
        *,
        dry_run: bool = False,
    ) -> RunReport:
        adapter = self.adapters.get(source_id)
        if adapter is None:
            raise KeyError(f"adapter not registered: {source_id}")
        started_at = self.clock()

        requests = list(requests)
        max_requests = int(
            (self.source_configs.get(source_id) or {}).get("max_requests") or 1000
        )
        session_client = (
            self.session_clients.get(source_id) if self.http_client is None else None
        )
        if session_client is not None:
            session_client.begin_run()
        seen_keys = {request.key for request in requests}
        seen_urls = {request.url for request in requests}
        outcomes: list[Outcome] = []
        index = 0
        while index < len(requests) and len(outcomes) < max_requests:
            request = requests[index]
            index += 1
            if outcomes and self.settings.fetch_min_delay_seconds > 0:
                self.sleep(self.settings.fetch_min_delay_seconds)
            item = self._fetch_one(adapter, request)
            blocked_hint = item.blocked_hint
            if blocked_hint:
                del requests[index:]
            elif item.response is not None and item.error is None:
                request_limit = int(
                    (self.source_configs.get(source_id) or {}).get("max_requests") or 1000
                )
                for follow_up in adapter.follow_up_requests(item.response, request):
                    if len(requests) >= request_limit:
                        break
                    if follow_up.key in seen_keys or follow_up.url in seen_urls:
                        continue
                    seen_keys.add(follow_up.key)
                    seen_urls.add(follow_up.url)
                    requests.append(follow_up)

            outcome = self._parse_outcome(adapter, item)
            if item.response is not None:
                if not dry_run:
                    outcome.stored = self.blob_store.put(
                        item.response.body,
                        extension=_extension_for(
                            item.response.content_type, item.request.url
                        ),
                    )
                # Keep only the small metadata needed after fetch; releasing
                # response bodies avoids holding every page of a large crawl
                # in memory at once. browse_index still needs its body for
                # parse_scope_update below.
                if request.kind != "browse_index":
                    item.response = replace(item.response, body=b"")
            outcomes.append(outcome)
            if blocked_hint:
                break

        prepared, errors = self._prepared_offers(outcomes)
        failed_requests = sum(1 for o in outcomes if _is_failed_outcome(o))
        blocked = any(o.parse_status == "blocked" for o in outcomes)
        status_if_no_persist_errors = self._run_status(
            request_count=len(requests), failed_requests=failed_requests, errors=errors
        )

        if dry_run:
            return RunReport(
                run_id=None,
                source_id=source_id,
                status=status_if_no_persist_errors,
                request_count=len(requests),
                raw_document_count=sum(1 for o in outcomes if o.fetched.response is not None),
                offer_count=len(prepared),
                error_count=len(errors),
                errors=errors,
                dry_run=True,
                blocked=blocked,
            )

        finished_at: datetime | None = None
        needs_full_rebuild = False
        with self.session_factory() as session:
            run = IngestionRun(
                source_id=adapter.source_id,
                adapter_version=adapter.adapter_version,
                parser_version=adapter.parser_version,
                source_type=adapter.source_type,
                started_at=started_at,
                status="running",
            )
            session.add(run)
            session.flush()

            for outcome in outcomes:
                response = outcome.fetched.response
                if response is None or outcome.stored is None:
                    continue
                raw_doc = RawDocument(
                    run_id=run.id,
                    retailer_id=adapter.retailer_id,
                    request_key=outcome.fetched.request.key,
                    request_kind=outcome.fetched.request.kind,
                    url=response.url,
                    fetched_at=response.fetched_at,
                    http_status=response.status_code,
                    content_type=response.content_type,
                    content_sha256=outcome.stored.sha256,
                    storage_key=outcome.stored.storage_key,
                    byte_size=outcome.stored.byte_size,
                    parser_version=adapter.parser_version,
                    parse_status=outcome.parse_status,
                    error_text=outcome.error_text,
                )
                session.add(raw_doc)
                session.flush()
                outcome.raw_document_id = raw_doc.id
                outcome.raw_document = raw_doc

            # Attach raw document ids after rows exist.
            for item in prepared:
                if item.raw_document_id is None:
                    # find the outcome whose request key matches and batch has offers
                    for outcome in outcomes:
                        if outcome.fetched.request.key == item.request_key and outcome.raw_document_id:
                            item.raw_document_id = outcome.raw_document_id
                            break

            persisted = 0
            obs_added = 0
            tier_counts = {"catalogue": 0, "tracked": 0, "manual": 0}
            tracked_sku_ids = set(
                session.scalars(
                    select(ProductGroupMembership.retailer_sku_id).where(
                        ProductGroupMembership.active.is_(True),
                        ProductGroupMembership.source.in_(("curated", "manual")),
                    )
                ).all()
            )
            warnings: list[str] = []
            touched_sku_ids: set[UUID] = set()
            touched_retailers: set[str] = set()
            for outcome in outcomes:
                touched_retailers.update(outcome.attempted_retailers)
            for item in prepared:
                touched_retailers.add(item.offer.retailer_id)
            now = self.clock()
            persist_ctx = self._build_persist_context(session, prepared)
            for item in prepared:
                try:
                    _sku, added, warning = self._persist_live_offer(
                        session, adapter, run, item, now, persist_ctx
                    )
                except (OfferValidationError, ValueError) as exc:
                    errors.append(f"{item.request_key}/{item.offer.external_sku}: {exc}")
                    continue
                if warning:
                    warnings.append(warning)
                persisted += 1
                tier = _offer_tier(
                    source_type=adapter.source_type,
                    tracked=_sku.id in tracked_sku_ids,
                )
                tier_counts[tier] += 1
                touched_retailers.add(item.offer.retailer_id)
                touched_sku_ids.add(_sku.id)
                if added:
                    obs_added += 1

            self._apply_pending_observations(session, persist_ctx, run)
            session.flush()

            verified_missing = 0
            sweep_completed = False
            for outcome in outcomes:
                request = outcome.fetched.request
                if outcome.parse_status == "not_found":
                    verified_missing += 1
                    external_sku = (
                        request.key.split(":", 1)[1] if ":" in request.key else None
                    )
                    if external_sku:
                        withdrawn_id = self._mark_sku_withdrawn(
                            session,
                            adapter.retailer_id,
                            external_sku,
                            reason="product_page_not_found",
                            now=now,
                        )
                        if withdrawn_id is not None:
                            touched_sku_ids.add(withdrawn_id)
                    continue
                if request.kind in ("product", "verify") and outcome.parse_status == "parsed":
                    external_sku = (
                        request.key.split(":", 1)[1] if ":" in request.key else None
                    )
                    if external_sku and adapter.retailer_id:
                        sku = session.scalars(
                            select(RetailerSku).where(
                                RetailerSku.retailer_id == adapter.retailer_id,
                                RetailerSku.external_sku == external_sku,
                            )
                        ).first()
                        if sku is not None:
                            sku.last_verified_at = now
                            touched_sku_ids.add(sku.id)
                if request.kind == "browse_index" and outcome.parse_status == "parsed":
                    if outcome.fetched.response is not None:
                        update = adapter.parse_scope_update(
                            outcome.fetched.response, request
                        )
                        if update:
                            scope_key = str(update["scope_key"])
                            scope = session.get(CatalogScope, scope_key)
                            if scope is None:
                                scope = CatalogScope(
                                    scope_key=scope_key,
                                    source_id=source_id,
                                    pages=[],
                                    total_results=0,
                                )
                                session.add(scope)
                            scope.source_id = source_id
                            scope.pages = update["pages"]
                            scope.total_results = int(update.get("total_results") or 0)
                            scope.updated_at = now
                    continue
                if request.catalog_scope and outcome.parse_status == "parsed":
                    if self._record_catalog_success(
                        session,
                        source_id,
                        adapter,
                        request,
                        outcome.offers,
                        now=now,
                    ):
                        sweep_completed = True

            failed_requests = sum(1 for o in outcomes if _is_failed_outcome(o))
            status = self._run_status(
                request_count=len(requests), failed_requests=failed_requests, errors=errors
            )
            finished_at = self.clock()
            run.finished_at = finished_at
            run.status = status
            run.request_count = len(requests)
            run.raw_document_count = sum(1 for o in outcomes if o.raw_document_id is not None)
            run.offer_count = persisted
            run.catalogue_offer_count = tier_counts["catalogue"]
            run.tracked_offer_count = tier_counts["tracked"]
            run.manual_offer_count = tier_counts["manual"]
            run.error_count = len(errors)
            if errors or warnings:
                run.error_summary = {
                    "errors": errors[:50],
                    "total_errors": len(errors),
                    "warnings": warnings[:50],
                }
            else:
                run.error_summary = None

            message = errors[0] if errors else None
            if adapter.retailer_id is not None:
                self._source_health(
                    session,
                    source_id=adapter.source_id,
                    retailer_id=adapter.retailer_id,
                    run=run,
                    started_at=started_at,
                    finished_at=finished_at,
                    status=status,
                    stale_after_minutes=adapter.stale_after_minutes or self.settings.stale_after_minutes,
                    message=message,
                )
            else:
                for retailer_id in sorted(touched_retailers):
                    self._source_health(
                        session,
                        source_id=adapter.source_id,
                        retailer_id=retailer_id,
                        run=run,
                        started_at=started_at,
                        finished_at=finished_at,
                        status=status,
                        stale_after_minutes=None,
                        message=message,
                    )
            active_sku_count = int(
                session.scalar(
                    select(func.count())
                    .select_from(RetailerSku)
                    .where(RetailerSku.active.is_(True))
                )
                or 0
            )
            # Regroup only what changed unless this run touched at least half
            # the active catalogue (e.g. Coles full-catalogue discovery).
            # Full reconciliation over 36k products costs minutes on the micro
            # VM; a 1.7k-SKU ALDI refresh only needs incremental regrouping.
            needs_full_rebuild = bool(
                active_sku_count
                and (
                    len(touched_sku_ids) * 2 >= active_sku_count
                    or len(touched_sku_ids) >= FULL_REBUILD_SKU_THRESHOLD
                )
            )
            if needs_full_rebuild:
                # Commit the ingest first so the full reconciliation runs in a
                # fresh transaction/session with bounded memory; doing it inside
                # the large ingest transaction caused severe swap on the micro VM.
                session.commit()
                run_id = run.id
            else:
                rebuild_groups(session, sku_ids=touched_sku_ids)
                session.commit()
                run_id = run.id

        if needs_full_rebuild:
            with self.session_factory() as group_session:
                rebuild_groups(group_session)
                group_session.commit()

        return RunReport(
            run_id=run_id,
            source_id=source_id,
            status=status,
            request_count=len(requests),
            raw_document_count=sum(1 for o in outcomes if o.raw_document_id is not None),
            offer_count=persisted,
            error_count=len(errors),
            errors=errors,
            observations_added=obs_added,
            verified_missing=verified_missing,
            blocked=blocked,
            **_tier_counts(tier_counts),
        )

    # ── replay ─────────────────────────────────────────────────────────────

    def _latest_observation(
        self, session: Session, sku_id: UUID, location_id: UUID
    ) -> PriceObservation | None:
        sup = aliased(PriceObservation)
        return session.scalars(
            select(PriceObservation)
            .where(
                PriceObservation.retailer_sku_id == sku_id,
                PriceObservation.location_id == location_id,
                ~select(sup.id)
                .where(sup.supersedes_observation_id == PriceObservation.id)
                .exists(),
            )
            .order_by(
                PriceObservation.observed_at.desc(),
                PriceObservation.parser_version.desc(),
                PriceObservation.id.desc(),
            )
            .limit(1)
        ).first()

    def _recompute_current(
        self,
        session: Session,
        sku_id: UUID,
        location_id: UUID,
        *,
        raw_fetched_at: datetime,
        replay_run_id: UUID,
    ) -> None:
        latest = self._latest_observation(session, sku_id, location_id)
        if latest is None:
            return
        current = session.get(CurrentPrice, (sku_id, location_id))
        if current is None:
            current = CurrentPrice(
                retailer_sku_id=sku_id,
                location_id=location_id,
                last_observation_id=latest.id,
                last_run_id=latest.run_id,
                last_checked_at=max(latest.observed_at, raw_fetched_at),
                currency=latest.currency,
                current_price_cents=latest.price_cents,
                regular_price_cents=latest.regular_price_cents,
                offer_kind=latest.offer_kind,
                promotion_type=latest.promotion_type,
                promotion_label=latest.promotion_label,
                valid_from=latest.valid_from,
                valid_until=latest.valid_until,
                availability=latest.availability,
                multibuy_quantity=latest.multibuy_quantity,
                multibuy_total_cents=latest.multibuy_total_cents,
                retailer_store_id=latest.retailer_store_id,
                store_context=latest.store_context,
                source_type=latest.source_type,
                observed_at=latest.observed_at,
                parser_version=latest.parser_version,
            )
            session.add(current)
        else:
            self._mirror_current(current, latest)
            current.last_checked_at = max(ensure_aware(current.last_checked_at), raw_fetched_at)
            current.last_run_id = latest.run_id or replay_run_id
        session.flush()

    def replay_run(self, run_id: UUID | str, *, dry_run: bool = False) -> RunReport:
        run_uuid = run_id if isinstance(run_id, UUID) else UUID(str(run_id))
        started_at = self.clock()
        with self.session_factory() as session:
            original = session.get(IngestionRun, run_uuid)
            if original is None:
                raise ValueError(f"run not found: {run_id}")
            adapter = self.adapters.get(original.source_id)
            if adapter is None:
                raise ValueError(f"no current adapter registered for source {original.source_id!r}")
            raw_docs = session.scalars(
                select(RawDocument)
                .where(RawDocument.run_id == original.id)
                .order_by(RawDocument.fetched_at, RawDocument.id)
            ).all()
            raw_specs = [
                (
                    doc.id,
                    FetchRequest(
                        key=doc.request_key, url=doc.url, kind=doc.request_kind
                    ),
                    doc.http_status,
                    doc.content_type,
                    doc.fetched_at,
                    doc.storage_key,
                )
                for doc in raw_docs
            ]

        outcomes: list[Outcome] = []
        for raw_doc_id, request, http_status, content_type, fetched_at, storage_key in raw_specs:
            body = self.blob_store.read(storage_key)
            response = RawResponse(
                request=request,
                url=request.url,
                status_code=http_status,
                content_type=content_type,
                body=body,
                fetched_at=ensure_aware(fetched_at),
            )
            fetched = Fetched(request=request, response=response, error=None)
            if http_status is not None and http_status >= 400:
                fetched.error = f"HTTP {http_status}"
            outcome = self._parse_outcome(adapter, fetched)
            outcome.raw_document_id = raw_doc_id
            outcomes.append(outcome)

        prepared, errors = self._prepared_offers(outcomes)
        failed_requests = sum(
            1 for o in outcomes if o.fetched.error is not None or o.parse_status == "failed"
        )
        if dry_run:
            return RunReport(
                run_id=None,
                source_id=adapter.source_id,
                status=self._run_status(
                    request_count=len(outcomes), failed_requests=failed_requests, errors=errors
                ),
                request_count=len(outcomes),
                raw_document_count=0,
                offer_count=len(prepared),
                error_count=len(errors),
                errors=errors,
                dry_run=True,
            )

        with self.session_factory() as session:
            replay = IngestionRun(
                source_id=adapter.source_id,
                adapter_version=adapter.adapter_version,
                parser_version=adapter.parser_version,
                source_type=adapter.source_type,
                started_at=started_at,
                replay_of_run_id=run_uuid,
                status="running",
            )
            session.add(replay)
            session.flush()
            added = 0
            superseded = 0
            persisted = 0
            tier_counts = {"catalogue": 0, "tracked": 0, "manual": 0}
            tracked_sku_ids = set(
                session.scalars(
                    select(ProductGroupMembership.retailer_sku_id).where(
                        ProductGroupMembership.active.is_(True),
                        ProductGroupMembership.source.in_(("curated", "manual")),
                    )
                ).all()
            )
            warnings: list[str] = []
            now = self.clock()
            for item in prepared:
                offer = item.offer
                try:
                    _retailer, location = self._resolve_location(session, offer)
                    sku, _suspended, warning = self._upsert_sku(session, adapter, item, now)
                except (OfferValidationError, ValueError) as exc:
                    errors.append(f"{item.request_key}/{item.offer.external_sku}: {exc}")
                    continue
                if warning:
                    warnings.append(warning)
                fields = _offer_fields(offer)
                observed_at = offer.observed_at if offer.observed_at is not None else item.raw_fetched_at
                previous_raw = session.scalars(
                    select(PriceObservation)
                    .where(
                        PriceObservation.raw_document_id == item.raw_document_id,
                        PriceObservation.retailer_sku_id == sku.id,
                        PriceObservation.location_id == location.id,
                    )
                    .order_by(PriceObservation.id.desc())
                    .limit(1)
                ).first()
                latest = self._latest_observation(session, sku.id, location.id)
                baseline = previous_raw or latest
                same = False
                if baseline is not None:
                    same = all(
                        getattr(baseline, "price_cents" if k == "price_cents" else k) == v
                        for k, v in fields.items()
                    ) and (
                        adapter.source_type != "manual"
                        or ensure_aware(baseline.observed_at) == ensure_aware(observed_at)
                    )
                if not same:
                    obs = PriceObservation(
                        retailer_sku_id=sku.id,
                        location_id=location.id,
                        run_id=replay.id,
                        raw_document_id=item.raw_document_id,
                        parser_version=adapter.parser_version,
                        supersedes_observation_id=previous_raw.id if previous_raw is not None else None,
                        source_type=adapter.source_type,
                        observed_at=observed_at,
                        attributes=offer.attributes or {},
                        **fields,
                    )
                    session.add(obs)
                    session.flush()
                    added += 1
                    if previous_raw is not None:
                        superseded += 1
                    self._recompute_current(
                        session,
                        sku.id,
                        location.id,
                        raw_fetched_at=item.raw_fetched_at,
                        replay_run_id=replay.id,
                    )
                else:
                    current = session.get(CurrentPrice, (sku.id, location.id))
                    if current is not None:
                        current.last_checked_at = max(
                            ensure_aware(current.last_checked_at), item.raw_fetched_at
                        )
                    elif latest is not None:
                        self._recompute_current(
                            session,
                            sku.id,
                            location.id,
                            raw_fetched_at=item.raw_fetched_at,
                            replay_run_id=replay.id,
                        )
                persisted += 1
                tier = _offer_tier(
                    source_type=adapter.source_type,
                    tracked=sku.id in tracked_sku_ids,
                )
                tier_counts[tier] += 1

            status = self._run_status(
                request_count=len(outcomes), failed_requests=failed_requests, errors=errors
            )
            finished_at = self.clock()
            replay.finished_at = finished_at
            replay.status = status
            replay.request_count = len(outcomes)
            replay.raw_document_count = 0
            replay.offer_count = persisted
            replay.catalogue_offer_count = tier_counts["catalogue"]
            replay.tracked_offer_count = tier_counts["tracked"]
            replay.manual_offer_count = tier_counts["manual"]
            replay.error_count = len(errors)
            replay.error_summary = {
                "errors": errors[:50],
                "total_errors": len(errors),
                "warnings": warnings[:50],
                "observations_added": added,
                "observations_superseded": superseded,
            }
            rebuild_groups(session)
            session.commit()
            replay_id = replay.id

        return RunReport(
            run_id=replay_id,
            source_id=adapter.source_id,
            status=status,
            request_count=len(outcomes),
            raw_document_count=0,
            offer_count=persisted,
            error_count=len(errors),
            errors=errors,
            observations_added=added,
            observations_superseded=superseded,
            **_tier_counts(tier_counts),
        )

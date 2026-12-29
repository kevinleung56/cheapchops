from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> uuid.UUID:
    return uuid.uuid4()


class Retailer(Base):
    __tablename__ = "retailers"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    country_code: Mapped[str] = mapped_column(String(2), nullable=False, default="AU")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class Location(Base):
    __tablename__ = "locations"
    __table_args__ = (
        UniqueConstraint("retailer_id", "name", name="uq_location_retailer_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    retailer_id: Mapped[str] = mapped_column(
        ForeignKey("retailers.id"), nullable=False, index=True
    )
    external_id: Mapped[str | None] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    suburb: Mapped[str | None] = mapped_column(String(100))
    state: Mapped[str | None] = mapped_column(String(32))
    postcode: Mapped[str | None] = mapped_column(String(16))
    latitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    longitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class CanonicalItem(Base):
    __tablename__ = "canonical_items"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    slug: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    default_unit: Mapped[str] = mapped_column(String(16), nullable=False)
    gpc_code: Mapped[str | None] = mapped_column(String(16))
    gtin: Mapped[str | None] = mapped_column(String(32))
    search_terms: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    __table_args__ = (
        CheckConstraint(
            "default_unit IN ('kg', 'L', 'each')", name="ck_canonical_default_unit"
        ),
    )


class RetailerSku(Base):
    __tablename__ = "retailer_skus"
    __table_args__ = (
        UniqueConstraint("retailer_id", "external_sku", name="uq_sku_retailer_external"),
        CheckConstraint(
            "pack_quantity IS NULL OR pack_quantity > 0", name="ck_sku_pack_positive"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    retailer_id: Mapped[str] = mapped_column(
        ForeignKey("retailers.id"), nullable=False, index=True
    )
    external_sku: Mapped[str] = mapped_column(String(160), nullable=False)
    name: Mapped[str] = mapped_column(String(400), nullable=False)
    brand: Mapped[str | None] = mapped_column(String(160))
    size_text: Mapped[str | None] = mapped_column(String(160))
    search_text: Mapped[str | None] = mapped_column(
        Text,
        Computed(
            "lower(coalesce(name, '') || ' ' || coalesce(brand, '') || ' ' || "
            "coalesce(size_text, '') || ' ' || coalesce(external_sku, ''))",
            persisted=True,
        ),
    )
    pack_quantity: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    pack_unit: Mapped[str | None] = mapped_column(String(16))
    unit_price_cents: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    unit_price_measure: Mapped[str | None] = mapped_column(String(32))
    category_path: Mapped[str | None] = mapped_column(String(300))
    image_url: Mapped[str | None] = mapped_column(Text)
    product_url: Mapped[str | None] = mapped_column(Text)
    gtin: Mapped[str | None] = mapped_column(String(32))
    attributes: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    lifecycle_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default="active"
    )
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    missing_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    missing_sweeps: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    removal_reason: Mapped[str | None] = mapped_column(String(80))

    __table_args__ = (
        UniqueConstraint("retailer_id", "external_sku", name="uq_sku_retailer_external"),
        CheckConstraint(
            "pack_quantity IS NULL OR pack_quantity > 0", name="ck_sku_pack_positive"
        ),
        CheckConstraint(
            "lifecycle_status IN ('active', 'missing', 'withdrawn')",
            name="ck_sku_lifecycle_status",
        ),
    )

    def __init__(self, **kwargs):
        kwargs.setdefault("lifecycle_status", "active")
        kwargs.setdefault("missing_sweeps", 0)
        super().__init__(**kwargs)

    @property
    def public_id(self) -> str:
        return f"{self.retailer_id}_{self.external_sku}"


class SkuMatch(Base):
    __tablename__ = "sku_matches"
    __table_args__ = (
        UniqueConstraint(
            "canonical_item_id", "retailer_sku_id", name="uq_match_item_sku"
        ),
        CheckConstraint("base_quantity > 0", name="ck_match_base_quantity_positive"),
        CheckConstraint("base_unit IN ('kg', 'L', 'each')", name="ck_match_base_unit"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    canonical_item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("canonical_items.id"), nullable=False, index=True
    )
    retailer_sku_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("retailer_skus.id"), nullable=False, index=True
    )
    base_quantity: Mapped[Decimal] = mapped_column(Numeric(12, 4), nullable=False)
    base_unit: Mapped[str] = mapped_column(String(16), nullable=False)
    match_source: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    notes: Mapped[str | None] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    suspended_reason: Mapped[str | None] = mapped_column(String(80))
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class CatalogScope(Base):
    __tablename__ = "catalog_scopes"

    scope_key: Mapped[str] = mapped_column(String(200), primary_key=True)
    source_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    pages: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    total_results: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class CatalogSweep(Base):
    __tablename__ = "catalog_sweeps"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'complete', 'failed')", name="ck_catalog_sweep_status"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    source_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    scope_key: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")
    expected_pages: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    succeeded_pages: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_results: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class CatalogSweepPage(Base):
    __tablename__ = "catalog_sweep_pages"
    __table_args__ = (
        UniqueConstraint("sweep_id", "request_key", name="uq_catalog_sweep_page"),
        CheckConstraint(
            "status IN ('pending', 'succeeded', 'failed')", name="ck_catalog_sweep_page_status"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    sweep_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("catalog_sweeps.id"), nullable=False, index=True
    )
    request_key: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    result_count: Mapped[int | None] = mapped_column(Integer)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class CatalogSkuPresence(Base):
    __tablename__ = "catalog_sku_presence"
    __table_args__ = (
        UniqueConstraint("scope_key", "retailer_sku_id", name="uq_catalog_scope_sku"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    scope_key: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    retailer_sku_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("retailer_skus.id"), nullable=False, index=True
    )
    last_seen_sweep_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("catalog_sweeps.id"), nullable=True
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    missing_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    missing_sweeps: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class ProductGroup(Base):
    __tablename__ = "product_groups"
    __table_args__ = (
        CheckConstraint(
            "default_unit IN ('kg', 'L', 'each')", name="ck_product_group_default_unit"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    slug: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(240), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="other")
    default_unit: Mapped[str] = mapped_column(String(16), nullable=False, default="each")
    search_terms: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    attributes: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="auto")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    member_count: Mapped[int | None] = mapped_column(Integer)
    comparable_offer_count: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class ProductGroupMembership(Base):
    __tablename__ = "product_group_memberships"
    __table_args__ = (
        UniqueConstraint("group_id", "retailer_sku_id", name="uq_group_sku"),
        CheckConstraint(
            "base_quantity IS NULL OR base_quantity > 0", name="ck_membership_base_positive"
        ),
        CheckConstraint(
            "base_unit IS NULL OR base_unit IN ('kg', 'L', 'each')",
            name="ck_membership_base_unit",
        ),
        CheckConstraint(
            "confidence >= 0 AND confidence <= 1", name="ck_membership_confidence"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("product_groups.id"), nullable=False, index=True
    )
    retailer_sku_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("retailer_skus.id"), nullable=False, index=True
    )
    base_quantity: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    base_unit: Mapped[str | None] = mapped_column(String(16))
    confidence: Mapped[Decimal] = mapped_column(Numeric(5, 4), nullable=False, default=Decimal("0.8000"))
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="auto")
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    notes: Mapped[str | None] = mapped_column(Text)
    attributes: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class IngestionRun(Base):
    __tablename__ = "ingestion_runs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    source_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    adapter_version: Mapped[str] = mapped_column(String(32), nullable=False)
    parser_version: Mapped[int] = mapped_column(Integer, nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")
    request_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    raw_document_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    offer_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    catalogue_offer_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tracked_offer_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    manual_offer_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_summary: Mapped[dict | None] = mapped_column(JSONB)
    replay_of_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ingestion_runs.id")
    )


class RawDocument(Base):
    __tablename__ = "raw_documents"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ingestion_runs.id"), nullable=False, index=True
    )
    retailer_id: Mapped[str | None] = mapped_column(
        ForeignKey("retailers.id"), nullable=True, index=True
    )
    request_key: Mapped[str] = mapped_column(String(200), nullable=False)
    request_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    http_status: Mapped[int | None] = mapped_column(Integer)
    content_type: Mapped[str | None] = mapped_column(String(160))
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    parser_version: Mapped[int] = mapped_column(Integer, nullable=False)
    parse_status: Mapped[str] = mapped_column(String(16), nullable=False)
    error_text: Mapped[str | None] = mapped_column(Text)


class PriceObservation(Base):
    __tablename__ = "price_observations"
    __table_args__ = (
        CheckConstraint("price_cents >= 0", name="ck_observation_price_nonnegative"),
        CheckConstraint(
            "offer_kind IN ('regular', 'promotion')", name="ck_observation_offer_kind"
        ),
        CheckConstraint(
            "store_context IN ('configured_store', 'network_default', 'catalogue', 'unknown')",
            name="ck_observation_store_context",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    retailer_sku_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("retailer_skus.id"), nullable=False, index=True
    )
    location_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("locations.id"), nullable=False, index=True
    )
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ingestion_runs.id"), nullable=True
    )
    raw_document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("raw_documents.id"), nullable=True
    )
    parser_version: Mapped[int] = mapped_column(Integer, nullable=False)
    supersedes_observation_id: Mapped[int | None] = mapped_column(
        ForeignKey("price_observations.id"), nullable=True
    )
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    price_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    regular_price_cents: Mapped[int | None] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="AUD")
    offer_kind: Mapped[str] = mapped_column(String(16), nullable=False, default="regular")
    promotion_type: Mapped[str | None] = mapped_column(String(64))
    promotion_label: Mapped[str | None] = mapped_column(String(200))
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_until: Mapped[date | None] = mapped_column(Date)
    availability: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    multibuy_quantity: Mapped[int | None] = mapped_column(Integer)
    multibuy_total_cents: Mapped[int | None] = mapped_column(Integer)
    retailer_store_id: Mapped[str | None] = mapped_column(String(80))
    store_context: Mapped[str] = mapped_column(String(24), nullable=False, default="unknown")
    attributes: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)


class CurrentPrice(Base):
    __tablename__ = "current_prices"

    retailer_sku_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("retailer_skus.id"), primary_key=True
    )
    location_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("locations.id"), primary_key=True
    )
    last_observation_id: Mapped[int] = mapped_column(
        ForeignKey("price_observations.id"), nullable=False
    )
    last_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ingestion_runs.id"), nullable=True
    )
    current_price_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    regular_price_cents: Mapped[int | None] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="AUD")
    offer_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    promotion_type: Mapped[str | None] = mapped_column(String(64))
    promotion_label: Mapped[str | None] = mapped_column(String(200))
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_until: Mapped[date | None] = mapped_column(Date)
    availability: Mapped[str] = mapped_column(String(16), nullable=False)
    multibuy_quantity: Mapped[int | None] = mapped_column(Integer)
    multibuy_total_cents: Mapped[int | None] = mapped_column(Integer)
    retailer_store_id: Mapped[str | None] = mapped_column(String(80))
    store_context: Mapped[str] = mapped_column(String(24), nullable=False, default="unknown")
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    parser_version: Mapped[int] = mapped_column(Integer, nullable=False)


class SourceSchedule(Base):
    __tablename__ = "source_schedules"
    __table_args__ = (
        CheckConstraint("consecutive_successes >= 0", name="ck_schedule_successes_nonnegative"),
        CheckConstraint("consecutive_failures >= 0", name="ck_schedule_failures_nonnegative"),
        CheckConstraint("cooldown_level >= 0", name="ck_schedule_level_nonnegative"),
        CheckConstraint("runs_attempted >= 0", name="ck_schedule_attempts_nonnegative"),
        CheckConstraint("runs_succeeded >= 0", name="ck_schedule_succeeded_nonnegative"),
        CheckConstraint("runs_blocked >= 0", name="ck_schedule_blocked_nonnegative"),
    )

    source_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True
    )
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_discovery_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_outcome: Mapped[str | None] = mapped_column(String(24))
    last_error: Mapped[str | None] = mapped_column(Text)
    last_request_key: Mapped[str | None] = mapped_column(String(200))
    last_request_kind: Mapped[str | None] = mapped_column(String(32))
    last_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ingestion_runs.id"), nullable=True
    )
    consecutive_successes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cooldown_level: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cooldown_decay_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    runs_attempted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    runs_succeeded: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    runs_blocked: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class SourceHealth(Base):
    __tablename__ = "source_health"

    source_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    retailer_id: Mapped[str] = mapped_column(
        ForeignKey("retailers.id"), primary_key=True
    )
    last_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ingestion_runs.id"), nullable=True
    )
    last_status: Mapped[str] = mapped_column(String(16), nullable=False)
    last_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stale_after_minutes: Mapped[int | None] = mapped_column(Integer)
    message: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class Recipe(Base):
    __tablename__ = "recipes"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    slug: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
    retailer_id: Mapped[str] = mapped_column(
        ForeignKey("retailers.id"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    servings: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    prep_minutes: Mapped[int | None] = mapped_column(Integer)
    cook_minutes: Mapped[int | None] = mapped_column(Integer)
    ingredients: Mapped[list[dict]] = mapped_column(JSONB, nullable=False, default=list)
    steps: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    featured_items: Mapped[list[dict]] = mapped_column(JSONB, nullable=False, default=list)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="agent-seed")
    model: Mapped[str | None] = mapped_column(String(120))
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

from __future__ import annotations

import json
import logging
import os
import re
from contextlib import asynccontextmanager
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from threading import Event, Lock, Thread
from time import monotonic, monotonic_ns, sleep, time as wall_time
from typing import TYPE_CHECKING, Any
from uuid import UUID

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from cheapchop.catalogue.serving import (
    build_groups_from_snapshot,
    build_hierarchy_from_snapshot,
)
from cheapchop.settings import Settings, get_settings

logger = logging.getLogger("cheapchop.api")

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

    from cheapchop.catalogue.queries import (
        GroupPrices,
        GroupView,
        OfferView,
        ProductDetail,
        ProductPriceView,
        ProductSummary,
        SpecialView,
    )
    from cheapchop.catalogue.recipes import (
        RecipeFeaturedView,
        RecipeIngredientView,
        RecipeView,
    )
    from cheapchop.models import (
        CatalogSweep,
        IngestionRun,
        SourceHealth,
        SourceSchedule,
    )


from cheapchop.api.serializers import (
    _date,
    _dt,
    _float,
    _group_json,
    _offer_json,
    _thumbnail_image_url,
)


def _example_response(value: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {
        200: {
            "description": "OK",
            "content": {"application/json": {"example": value}},
        }
    }


def _group_prices_json(
    result: GroupPrices,
    *,
    offer_stats: dict[Any, dict[str, Any]] | None = None,
    group_stats: dict[str, Any] | None = None,
) -> dict[str, Any]:
    def offer_json(offer: Any) -> dict[str, Any]:
        payload = _offer_json(offer)
        stats = (offer_stats or {}).get(offer.sku_id)
        if stats is not None and stats.get("sample_days", 0) > 0:
            payload["stats_30d"] = stats
        return payload

    return {
        "group": _group_json(result.group),
        "offers": [offer_json(o) for o in result.offers],
        "similar": [offer_json(o) for o in result.similar],
        "cheapest": _offer_json(result.cheapest) if result.cheapest else None,
        "stats_30d": group_stats,
    }


def _product_price_json(price: ProductPriceView) -> dict[str, Any]:
    return {
        "location_id": str(price.location_id),
        "location_name": price.location_name,
        "price_cents": price.price_cents,
        "regular_price_cents": price.regular_price_cents,
        "currency": price.currency,
        "offer_kind": price.offer_kind,
        "promotion_type": price.promotion_type,
        "promotion_label": price.promotion_label,
        "valid_from": _date(price.valid_from),
        "valid_until": _date(price.valid_until),
        "availability": price.availability,
        "multibuy_quantity": price.multibuy_quantity,
        "multibuy_total_cents": price.multibuy_total_cents,
        "retailer_store_id": price.retailer_store_id,
        "store_context": price.store_context,
        "source_type": price.source_type,
        "observed_at": _dt(price.observed_at),
        "last_checked_at": _dt(price.last_checked_at),
        "freshness": price.freshness,
        "is_stale": price.is_stale,
        "raw_document_id": str(price.raw_document_id) if price.raw_document_id else None,
        "run_id": str(price.run_id) if price.run_id else None,
        "freshness_tier": price.freshness_tier,
        "is_comparable": price.is_comparable,
    }


def _product_json(product: ProductDetail) -> dict[str, Any]:
    return {
        "public_id": product.public_id,
        "retailer_id": product.retailer_id,
        "retailer_name": product.retailer_name,
        "name": product.name,
        "brand": product.brand,
        "size_text": product.size_text,
        "pack_quantity": _float(product.pack_quantity),
        "pack_unit": product.pack_unit,
        "product_url": product.product_url,
        "image_url": _thumbnail_image_url(product.image_url),
        "gtin": product.gtin,
        "active": product.active,
        "unit_price_cents": _float(product.unit_price_cents),
        "unit_price_measure": product.unit_price_measure,
        "category_path": product.category_path,
        "group_slug": product.group_slug,
        "group_name": product.group_name,
        "group_confidence": _float(product.group_confidence),
        "lifecycle_status": product.lifecycle_status,
        "last_seen_at": _dt(product.last_seen_at),
        "last_verified_at": _dt(product.last_verified_at),
        "missing_since": _dt(product.missing_since),
        "missing_sweeps": product.missing_sweeps,
        "withdrawn_at": _dt(product.withdrawn_at),
        "removal_reason": product.removal_reason,
        "current": _product_price_json(product.current) if product.current else None,
    }


def _retailer_order(retailer_id: str) -> int:
    return {"coles": 0, "aldi": 1, "woolworths": 2, "iga": 3}.get(retailer_id, 99)


def _special_json(item: SpecialView) -> dict[str, Any]:
    data = _offer_json(item.offer)
    data.update(
        {
            "group_slug": item.group_slug,
            "group_name": item.group_name,
            "group_category": item.group_category,
            "discount_cents": item.discount_cents,
            "discount_percent": item.discount_percent,
            "variant_count": item.variant_count,
        }
    )
    return data


def _recipe_ingredient_json(item: RecipeIngredientView) -> dict[str, Any]:
    return {
        "group_slug": item.group_slug,
        "group_name": item.group_name,
        "group_category": item.group_category,
        "quantity": item.quantity,
        "note": item.note,
        "portion_cost_cents": item.portion_cost_cents,
        "offer": _offer_json(item.offer) if item.offer else None,
    }


def _recipe_featured_json(item: RecipeFeaturedView) -> dict[str, Any]:
    return {
        "group_slug": item.group_slug,
        "group_name": item.group_name,
        "reason": item.reason,
        "offer": _offer_json(item.offer) if item.offer else None,
    }


def _recipe_json(recipe: RecipeView) -> dict[str, Any]:
    return {
        "slug": recipe.slug,
        "retailer_id": recipe.retailer_id,
        "retailer_name": recipe.retailer_name,
        "title": recipe.title,
        "description": recipe.description,
        "servings": recipe.servings,
        "prep_minutes": recipe.prep_minutes,
        "cook_minutes": recipe.cook_minutes,
        "source": recipe.source,
        "model": recipe.model,
        "prompt_version": recipe.prompt_version,
        "generated_at": _dt(recipe.generated_at),
        "estimated_total_cents": recipe.estimated_total_cents,
        "estimated_portion_total_cents": recipe.estimated_portion_total_cents,
        "ingredients": [
            _recipe_ingredient_json(item) for item in recipe.ingredients
        ],
        "steps": recipe.steps,
        "featured_items": [
            _recipe_featured_json(item) for item in recipe.featured_items
        ],
    }


def _product_summary_json(product: ProductSummary) -> dict[str, Any]:
    return {
        "public_id": product.public_id,
        "retailer_id": product.retailer_id,
        "retailer_name": product.retailer_name,
        "external_sku": product.external_sku,
        "name": product.name,
        "brand": product.brand,
        "size_text": product.size_text,
        "pack_quantity": _float(product.pack_quantity),
        "pack_unit": product.pack_unit,
        "product_url": product.product_url,
        "image_url": _thumbnail_image_url(product.image_url),
        "category_path": product.category_path,
        "group_slug": product.group_slug,
        "group_name": product.group_name,
        "group_confidence": _float(product.group_confidence),
        "lifecycle_status": product.lifecycle_status,
        "last_seen_at": _dt(product.last_seen_at),
        "last_verified_at": _dt(product.last_verified_at),
        "missing_since": _dt(product.missing_since),
        "missing_sweeps": product.missing_sweeps,
        "withdrawn_at": _dt(product.withdrawn_at),
        "removal_reason": product.removal_reason,
        "current": _product_price_json(product.current) if product.current else None,
    }


def _run_stats_json(run: IngestionRun | None) -> dict[str, Any] | None:
    if run is None:
        return None
    return {
        "id": str(run.id),
        "status": run.status,
        "started_at": _dt(run.started_at),
        "finished_at": _dt(run.finished_at),
        "parser_version": run.parser_version,
        "request_count": run.request_count,
        "raw_document_count": run.raw_document_count,
        "offer_count": run.offer_count,
        "catalogue_offer_count": run.catalogue_offer_count,
        "tracked_offer_count": run.tracked_offer_count,
        "manual_offer_count": run.manual_offer_count,
        "error_count": run.error_count,
        "replay_of_run_id": str(run.replay_of_run_id) if run.replay_of_run_id else None,
    }


def _schedule_json(schedule: SourceSchedule | None) -> dict[str, Any] | None:
    if schedule is None:
        return None
    return {
        "next_attempt_at": _dt(schedule.next_attempt_at),
        "cooldown_until": _dt(schedule.cooldown_until),
        "cooldown_level": schedule.cooldown_level,
        "cooldown_decay_at": _dt(schedule.cooldown_decay_at),
        "last_outcome": schedule.last_outcome,
        "last_error": schedule.last_error,
        "last_request_key": schedule.last_request_key,
        "last_request_kind": schedule.last_request_kind,
        "last_attempt_at": _dt(schedule.last_attempt_at),
        "last_success_at": _dt(schedule.last_success_at),
        "last_discovery_success_at": _dt(schedule.last_discovery_success_at),
        "consecutive_successes": schedule.consecutive_successes,
        "consecutive_failures": schedule.consecutive_failures,
        "runs_attempted": schedule.runs_attempted,
        "runs_succeeded": schedule.runs_succeeded,
        "runs_blocked": schedule.runs_blocked,
    }


def _sweep_json(sweep: CatalogSweep | None) -> dict[str, Any] | None:
    if sweep is None:
        return None
    return {
        "id": str(sweep.id),
        "scope_key": sweep.scope_key,
        "status": sweep.status,
        "expected_pages": sweep.expected_pages,
        "succeeded_pages": sweep.succeeded_pages,
        "total_results": sweep.total_results,
        "started_at": _dt(sweep.started_at),
        "completed_at": _dt(sweep.completed_at),
    }


def _source_json(
    row: SourceHealth,
    latest_run: IngestionRun | None = None,
    schedule: SourceSchedule | None = None,
    sweep: CatalogSweep | None = None,
) -> dict[str, Any]:
    return {
        "source_id": row.source_id,
        "retailer_id": row.retailer_id,
        "last_run_id": str(row.last_run_id) if row.last_run_id else None,
        "last_status": row.last_status,
        "last_attempt_at": _dt(row.last_attempt_at),
        "last_success_at": _dt(row.last_success_at),
        "stale_after_minutes": row.stale_after_minutes,
        "message": row.message,
        "updated_at": _dt(row.updated_at),
        "latest_run": _run_stats_json(latest_run),
        "schedule": _schedule_json(schedule),
        "latest_sweep": _sweep_json(sweep),
    }


class RevalidatingStaticFiles(StaticFiles):
    """StaticFiles with ETag revalidation so service-worker/update deploys aren't stale."""

    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def resolve_web_dir(settings: Settings) -> Path | None:
    """Find the static PWA directory in dev, editable installs and the Docker image."""
    candidates = (
        [settings.web_dir]
        if settings.web_dir.is_absolute()
        else [Path.cwd() / settings.web_dir, Path(__file__).resolve().parents[2] / settings.web_dir]
    )
    for candidate in candidates:
        if (candidate / "index.html").is_file():
            return candidate
    return None


def create_app(
    settings: Settings | None = None,
    session_factory: sessionmaker[Session] | None = None,
) -> FastAPI:
    settings = settings or get_settings()

    warm_runner = None

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        nonlocal groups_snapshot_stop
        _load_persisted_cache()
        stop = Event()
        groups_snapshot_stop = stop
        if groups_snapshot_file is not None:
            Thread(
                target=_watch_groups_snapshot,
                args=(stop,),
                daemon=True,
                name="cheapchop-groups-snapshot-watch",
            ).start()
        if warm_runner is not None:
            Thread(
                target=warm_runner, daemon=True, name="cheapchop-cache-warmer"
            ).start()
        yield
        stop.set()

    app = FastAPI(
        title="cheapchop API",
        version="0.1.0",
        lifespan=lifespan,
        description=(
            "Read-only catalogue API for tracked Australian grocery prices. "
            "Prices are catalogue prices with provenance and freshness, not binding offers."
        ),
    )
    app.state.settings = settings
    app.state.session_factory = session_factory
    session_factory_lock = Lock()

    def get_session_factory():
        factory = app.state.session_factory
        if factory is not None:
            return factory
        with session_factory_lock:
            if app.state.session_factory is None:
                from cheapchop.db import create_db_engine, create_session_factory

                app.state.session_factory = create_session_factory(
                    create_db_engine(settings.database_url)
                )
            return app.state.session_factory
    read_cache_ttl_seconds = max(0.0, float(settings.read_cache_ttl_seconds))
    read_cache_max_entries = max(16, int(settings.read_cache_max_entries))
    cache_dir = settings.read_cache_dir
    read_cache: dict[Any, tuple[float, Any]] = {}
    read_cache_lock = Lock()
    build_locks: dict[Any, Lock] = {}
    stale_refreshing: set[Any] = set()
    groups_snapshot_file = (
        cache_dir / "groups-serving.v1.json" if cache_dir is not None else None
    )
    groups_snapshot: dict[str, Any] | None = None
    groups_snapshot_expires_at = 0.0
    groups_snapshot_initial_building = False
    groups_snapshot_lock = Lock()
    groups_snapshot_stop = None
    groups_response_cache: dict[tuple[Any, ...], bytes] = {}
    groups_response_cache_lock = Lock()
    persisted_cache_names = {
        "sources": "sources.v1.json",
        ("recipes", None): "recipes.v1.json",
        ("specials:page", None, None, "", "discount", 60, 0): "specials-default.v1.json",
    }

    def cache_get(key: Any) -> Any:
        now_mono = monotonic()
        with read_cache_lock:
            entry = read_cache.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if expires_at > now_mono:
                read_cache.pop(key)
                read_cache[key] = entry
                return value
            return None

    def cache_set(key: Any, value: Any) -> Any:
        now_mono = monotonic()
        with read_cache_lock:
            read_cache.pop(key, None)
            if len(read_cache) >= read_cache_max_entries:
                for stale_key in [
                    k for k, (expires_at, _) in read_cache.items() if expires_at <= now_mono
                ]:
                    read_cache.pop(stale_key, None)
                    build_locks.pop(stale_key, None)
            while len(read_cache) >= read_cache_max_entries:
                evicted_key = next(iter(read_cache))
                read_cache.pop(evicted_key)
                build_locks.pop(evicted_key, None)
            read_cache[key] = (now_mono + read_cache_ttl_seconds, value)
        return value

    def _json_bytes(payload: Any) -> bytes:
        return json.dumps(
            payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode("utf-8")

    def _json_response(encoded: bytes) -> Response:
        return Response(content=encoded, media_type="application/json")

    def _key_lock(key: Any) -> Lock:
        with read_cache_lock:
            lock = build_locks.get(key)
            if lock is None:
                lock = Lock()
                build_locks[key] = lock
            return lock

    def _persist_encoded(key: Any, encoded: bytes) -> None:
        filename = persisted_cache_names.get(key)
        if cache_dir is None or filename is None:
            return
        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
            target = cache_dir / filename
            tmp = cache_dir / f".{filename}.{monotonic_ns()}.tmp"
            tmp.write_bytes(encoded)
            os.replace(tmp, target)
        except OSError:
            return

    def _store_encoded(key: Any, encoded: bytes) -> None:
        cache_set(key, encoded)
        _persist_encoded(key, encoded)

    def _load_persisted_cache() -> None:
        nonlocal groups_snapshot, groups_snapshot_expires_at
        if cache_dir is None or not cache_dir.is_dir():
            return
        now_wall = wall_time()
        for key, filename in persisted_cache_names.items():
            path = cache_dir / filename
            try:
                stat = path.stat()
                age = max(0.0, now_wall - stat.st_mtime)
                if age > 7 * 86400:
                    continue
                data = path.read_bytes()
            except OSError:
                continue
            if not data:
                continue
            expires_at = monotonic() + max(0.0, read_cache_ttl_seconds - age)
            with read_cache_lock:
                read_cache[key] = (expires_at, data)
        if groups_snapshot_file is None:
            return
        try:
            stat = groups_snapshot_file.stat()
            age = max(0.0, now_wall - stat.st_mtime)
            if age > 7 * 86400:
                return
            data = json.loads(groups_snapshot_file.read_text())
        except (OSError, ValueError):
            return
        if not (
            isinstance(data, dict)
            and isinstance(data.get("rows"), list)
            and data.get("built_at")
        ):
            return
        with groups_snapshot_lock:
            groups_snapshot = data
            groups_snapshot_expires_at = monotonic() + max(
                0.0, read_cache_ttl_seconds - age
            )
        with groups_response_cache_lock:
            groups_response_cache.clear()

    def _build_and_store(key: Any, builder) -> None:
        with _key_lock(key):
            with read_cache_lock:
                entry = read_cache.get(key)
                if entry is not None and entry[0] > monotonic():
                    return
            with get_session_factory()() as refresh_session:
                payload = builder(refresh_session)
            _store_encoded(key, _json_bytes(payload))

    def _persist_groups_snapshot(encoded: bytes) -> None:
        if groups_snapshot_file is None:
            return
        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
            tmp = groups_snapshot_file.with_name(
                f".{groups_snapshot_file.name}.{monotonic_ns()}.tmp"
            )
            tmp.write_bytes(encoded)
            os.replace(tmp, groups_snapshot_file)
        except OSError:
            return

    def _store_groups_snapshot(snapshot: dict[str, Any]) -> None:
        nonlocal groups_snapshot, groups_snapshot_expires_at
        encoded = _json_bytes(snapshot)
        _persist_groups_snapshot(encoded)
        with groups_snapshot_lock:
            groups_snapshot = snapshot
            groups_snapshot_expires_at = monotonic() + read_cache_ttl_seconds
        with groups_response_cache_lock:
            groups_response_cache.clear()

    def _build_groups_snapshot_from_db() -> dict[str, Any]:
        from cheapchop.catalogue.serving import build_groups_snapshot

        with get_session_factory()() as session:
            return build_groups_snapshot(session, settings=settings)

    def _initial_groups_snapshot_build() -> None:
        nonlocal groups_snapshot_initial_building
        try:
            snapshot = _build_groups_snapshot_from_db()
            _store_groups_snapshot(snapshot)
        except Exception:
            logger.warning("groups snapshot initial build failed", exc_info=True)
        finally:
            with groups_snapshot_lock:
                groups_snapshot_initial_building = False

    def _watch_groups_snapshot(stop: Event) -> None:
        nonlocal groups_snapshot, groups_snapshot_expires_at
        if groups_snapshot_file is None:
            return
        try:
            last_mtime = groups_snapshot_file.stat().st_mtime_ns
        except OSError:
            last_mtime = -1
        while not stop.wait(0.25):
            try:
                stat = groups_snapshot_file.stat()
            except OSError:
                continue
            if stat.st_mtime_ns == last_mtime:
                continue
            last_mtime = stat.st_mtime_ns
            try:
                raw = groups_snapshot_file.read_text()
                snapshot = json.loads(raw)
            except (OSError, ValueError):
                continue
            if not (
                isinstance(snapshot, dict)
                and isinstance(snapshot.get("rows"), list)
                and snapshot.get("built_at")
            ):
                continue
            with groups_snapshot_lock:
                groups_snapshot = snapshot
                groups_snapshot_expires_at = monotonic() + read_cache_ttl_seconds
            with groups_response_cache_lock:
                groups_response_cache.clear()
            logger.info(
                "groups serving snapshot reloaded: version=%s rows=%s",
                snapshot.get("version"),
                len(snapshot["rows"]),
            )

    def get_groups_snapshot() -> dict[str, Any]:
        nonlocal groups_snapshot_initial_building
        while True:
            with groups_snapshot_lock:
                if groups_snapshot is not None:
                    return groups_snapshot
                if not groups_snapshot_initial_building:
                    groups_snapshot_initial_building = True
                    break
            sleep(0.05)
        try:
            snapshot = _build_groups_snapshot_from_db()
            _store_groups_snapshot(snapshot)
            return snapshot
        finally:
            with groups_snapshot_lock:
                groups_snapshot_initial_building = False

    def _refresh_worker(key: Any, builder) -> None:
        try:
            _build_and_store(key, builder)
        except Exception:
            logger.warning("read-cache refresh failed for %r", key, exc_info=True)
        finally:
            with read_cache_lock:
                stale_refreshing.discard(key)

    def cached_json(key: Any, builder) -> Response:
        """Return cached JSON bytes; serve stale immediately and refresh behind it."""
        now_mono = monotonic()
        serve: bytes | None = None
        spawn = False
        with read_cache_lock:
            entry = read_cache.get(key)
            if entry is not None:
                read_cache.pop(key)
                read_cache[key] = entry
                expires_at, encoded = entry
                serve = encoded
                if expires_at <= now_mono and key not in stale_refreshing:
                    stale_refreshing.add(key)
                    spawn = True
        if spawn:
            Thread(
                target=_refresh_worker,
                args=(key, builder),
                daemon=True,
                name="cheapchop-cache-refresh",
            ).start()
        if serve is not None:
            return _json_response(serve)
        lock = _key_lock(key)
        with lock:
            with read_cache_lock:
                entry = read_cache.get(key)
                if entry is not None and entry[0] > monotonic():
                    return _json_response(entry[1])
            with get_session_factory()() as session:
                payload = builder(session)
            encoded = _json_bytes(payload)
            _store_encoded(key, encoded)
            return _json_response(encoded)

    def _refresh_object_worker(key: Any, builder) -> None:
        try:
            with _key_lock(key):
                with read_cache_lock:
                    entry = read_cache.get(key)
                    if entry is not None and entry[0] > monotonic():
                        return
                with get_session_factory()() as refresh_session:
                    value = builder(refresh_session)
                cache_set(key, value)
        except Exception:
            logger.warning("read-cache object refresh failed for %r", key, exc_info=True)
        finally:
            with read_cache_lock:
                stale_refreshing.discard(key)

    def cached_object(key: Any, builder) -> Any:
        """Return a cached Python object, serving stale values while refreshing."""
        now_mono = monotonic()
        serve = None
        spawn = False
        with read_cache_lock:
            entry = read_cache.get(key)
            if entry is not None:
                read_cache.pop(key)
                read_cache[key] = entry
                expires_at, value = entry
                serve = value
                if expires_at <= now_mono and key not in stale_refreshing:
                    stale_refreshing.add(key)
                    spawn = True
        if spawn:
            Thread(
                target=_refresh_object_worker,
                args=(key, builder),
                daemon=True,
                name="cheapchop-object-refresh",
            ).start()
        if serve is not None:
            return serve
        lock = _key_lock(key)
        with lock:
            with read_cache_lock:
                entry = read_cache.get(key)
                if entry is not None and entry[0] > monotonic():
                    return entry[1]
            with get_session_factory()() as session:
                value = builder(session)
            cache_set(key, value)
            return value

    if settings.api_token:
        @app.middleware("http")
        async def require_bearer_token(request: Request, call_next):
            if request.method != "OPTIONS" and request.url.path.startswith("/v1/"):
                expected = f"Bearer {settings.api_token}"
                if request.headers.get("authorization") != expected:
                    return JSONResponse(
                        status_code=401,
                        content={
                            "error": {
                                "code": "unauthorized",
                                "message": "A valid bearer token is required for /v1 endpoints",
                            }
                        },
                    )
            return await call_next(request)

    origins = settings.cors_origin_list
    if origins:
        # Added after the bearer middleware so CORS wraps auth errors and preflights.
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_methods=["GET", "OPTIONS"],
            allow_headers=["Authorization"],
            expose_headers=["X-Cheapchop-Cache"],
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(_request: Request, exc: StarletteHTTPException):
        code = {400: "bad_request", 404: "not_found", 422: "validation_error"}.get(
            exc.status_code, "http_error"
        )
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": code, "message": str(exc.detail)}},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_request: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={"error": {"code": "validation_error", "message": str(exc.errors())}},
        )

    def build_sources(session: Session) -> dict[str, Any]:
        from sqlalchemy import select

        from cheapchop.catalogue.queries import current_inventory
        from cheapchop.models import (
            CatalogSweep,
            IngestionRun,
            SourceHealth,
            SourceSchedule,
        )

        rows = session.scalars(
            select(SourceHealth).order_by(SourceHealth.source_id, SourceHealth.retailer_id)
        ).all()
        runs = {
            run.id: run
            for run in session.scalars(
                select(IngestionRun).where(
                    IngestionRun.id.in_([row.last_run_id for row in rows if row.last_run_id])
                )
            ).all()
        }
        schedules = {
            schedule.source_id: schedule
            for schedule in session.scalars(select(SourceSchedule)).all()
        }
        sweeps: dict[str, CatalogSweep] = {}
        for sweep in session.scalars(
            select(CatalogSweep).order_by(CatalogSweep.started_at.asc())
        ).all():
            sweeps[sweep.source_id] = sweep
        inventory = current_inventory(session, settings=settings)
        empty = {
            "total": 0,
            "fresh": 0,
            "by_tier": {
                "catalogue": {"total": 0, "fresh": 0},
                "tracked": {"total": 0, "fresh": 0},
                "manual": {"total": 0, "fresh": 0},
            },
        }
        sources_payload = []
        for row in rows:
            item = _source_json(
                row,
                runs.get(row.last_run_id) if row.last_run_id else None,
                schedules.get(row.source_id),
                sweeps.get(row.source_id),
            )
            kind = "manual" if row.source_id == "manual" else "automated"
            item["inventory"] = inventory["sources"].get(
                (row.retailer_id, kind), empty
            )
            sources_payload.append(item)
        return {
            "sources": sources_payload,
            "inventory": inventory["overall"],
        }

    def build_recipes(session: Session, retailer: str | None) -> dict[str, Any]:
        from cheapchop.catalogue.recipes import list_recipes

        rows = list_recipes(session, retailer_id=retailer, settings=settings)
        return {"recipes": [_recipe_json(row) for row in rows], "count": len(rows)}

    def build_recipe(session: Session, slug: str) -> dict[str, Any]:
        from cheapchop.catalogue.recipes import get_recipe

        result = get_recipe(session, slug, settings=settings)
        if result is None:
            raise HTTPException(status_code=404, detail=f"recipe not found: {slug}")
        return _recipe_json(result)

    def build_specials(
        session: Session,
        *,
        retailer: str | None,
        category: str | None,
        needle: str,
        sort_name: str,
        limit: int,
        offset: int,
    ) -> dict[str, Any]:
        from cheapchop.catalogue.queries import build_specials_base, list_specials_page

        base = cached_object(
            ("specials:base",),
            lambda base_session: build_specials_base(
                base_session, settings=settings
            ),
        )
        result = list_specials_page(
            session,
            retailer_id=retailer,
            category=category,
            q=needle or None,
            sort=sort_name,
            limit=limit,
            offset=offset,
            settings=settings,
            base=base,
        )
        retailers = [
            {
                "retailer_id": rid,
                "retailer_name": result.retailer_counts[rid][0],
                "count": result.retailer_counts[rid][1],
            }
            for rid in sorted(
                result.retailer_counts,
                key=lambda value: (
                    _retailer_order(value),
                    result.retailer_counts[value][0],
                ),
            )
        ]
        categories = [
            {"category": name, "count": count}
            for name, count in sorted(result.category_counts.items())
        ]
        return {
            "specials": [_special_json(item) for item in result.specials],
            "count": len(result.specials),
            "total": result.total,
            "retailers": retailers,
            "categories": categories,
        }

    def build_group_prices(
        session: Session, slug: str, location_id: UUID | None
    ) -> dict[str, Any]:
        from cheapchop.catalogue.queries import get_group_prices

        result = get_group_prices(
            session,
            slug,
            location_id=location_id,
            settings=settings,
        )
        if result is None:
            raise HTTPException(status_code=404, detail=f"group not found: {slug}")
        from cheapchop.catalogue.queries import (
            get_group_price_stats,
            get_product_price_stats_map,
        )

        offer_stats = get_product_price_stats_map(
            session,
            [offer.sku_id for offer in [*result.offers, *result.similar]],
            settings=settings,
        )
        group_stats = get_group_price_stats(
            session,
            group_id=result.group.id,
            default_unit=result.group.default_unit,
            settings=settings,
            current_cheapest=result.cheapest,
        )
        return _group_prices_json(
            result, offer_stats=offer_stats, group_stats=group_stats
        )

    def build_products(
        session: Session,
        *,
        q: str | None,
        retailer: str | None,
        limit: int,
        offset: int,
    ) -> dict[str, Any]:
        from cheapchop.catalogue.queries import list_products

        rows, total = list_products(
            session,
            q=q,
            retailer_id=retailer,
            limit=limit,
            offset=offset,
            settings=settings,
        )
        return {
            "products": [_product_summary_json(p) for p in rows],
            "count": len(rows),
            "total": total,
        }

    def build_product_history(
        session: Session, public_id: str, days: int
    ) -> dict[str, Any]:
        from sqlalchemy import select

        from cheapchop.catalogue.queries import get_product, get_product_history
        from cheapchop.models import RetailerSku

        detail = get_product(session, public_id, settings=settings)
        if detail is None:
            raise HTTPException(status_code=404, detail=f"product not found: {public_id}")
        points = get_product_history(session, public_id, days=days)
        if points is None:
            raise HTTPException(status_code=404, detail=f"product not found: {public_id}")
        from cheapchop.catalogue.queries import get_product_price_stats

        sku_id = session.scalar(
            select(RetailerSku.id).where(
                RetailerSku.retailer_id == detail.retailer_id,
                RetailerSku.external_sku == detail.external_sku,
            )
        )
        stats = (
            get_product_price_stats(session, sku_id, settings=settings)
            if sku_id is not None
            else None
        )
        return {
            "product": _product_json(detail),
            "days": days,
            "stats_30d": stats,
            "points": [
                {
                    "observed_at": _dt(point.observed_at),
                    "price_cents": point.price_cents,
                    "regular_price_cents": point.regular_price_cents,
                    "currency": point.currency,
                    "offer_kind": point.offer_kind,
                    "promotion_type": point.promotion_type,
                    "promotion_label": point.promotion_label,
                    "availability": point.availability,
                    "unit_price_cents": point.unit_price_cents,
                    "base_unit": point.base_unit,
                    "source_type": point.source_type,
                    "raw_document_id": str(point.raw_document_id)
                    if point.raw_document_id
                    else None,
                    "run_id": str(point.run_id) if point.run_id else None,
                }
                for point in points
            ],
        }

    def build_product(session: Session, public_id: str) -> dict[str, Any]:
        from cheapchop.catalogue.queries import get_product

        detail = get_product(session, public_id, settings=settings)
        if detail is None:
            raise HTTPException(status_code=404, detail=f"product not found: {public_id}")
        from sqlalchemy import select

        from cheapchop.catalogue.queries import get_product_price_stats
        from cheapchop.models import RetailerSku

        sku_id = session.scalar(
            select(RetailerSku.id).where(
                RetailerSku.retailer_id == detail.retailer_id,
                RetailerSku.external_sku == detail.external_sku,
            )
        )
        payload = _product_json(detail)
        payload["stats_30d"] = (
            get_product_price_stats(session, sku_id, settings=settings)
            if sku_id is not None
            else None
        )
        return payload

    def build_runs(session: Session, limit: int) -> dict[str, Any]:
        from sqlalchemy import select

        from cheapchop.models import IngestionRun

        runs = session.scalars(
            select(IngestionRun).order_by(IngestionRun.started_at.desc()).limit(limit)
        ).all()
        return {
            "runs": [
                {
                    "id": str(run.id),
                    "source_id": run.source_id,
                    "status": run.status,
                    "started_at": _dt(run.started_at),
                    "finished_at": _dt(run.finished_at),
                    "parser_version": run.parser_version,
                    "replay_of_run_id": str(run.replay_of_run_id)
                    if run.replay_of_run_id
                    else None,
                    "request_count": run.request_count,
                    "raw_document_count": run.raw_document_count,
                    "offer_count": run.offer_count,
                    "tracked_offer_count": run.tracked_offer_count,
                    "catalogue_offer_count": run.catalogue_offer_count,
                    "manual_offer_count": run.manual_offer_count,
                    "error_count": run.error_count,
                }
                for run in runs
            ]
        }

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get(
        "/v1/sources",
        summary="Source health and inventory coverage",
        responses=_example_response(
            {
                "sources": [
                    {
                        "source_id": "coles",
                        "retailer_id": "coles",
                        "status": "succeeded",
                        "stale_after_minutes": 2160,
                    }
                ],
                "inventory": {"total": 1, "fresh": 1},
            }
        ),
    )
    def sources(
        request: Request
    ) -> Response:
        return cached_json("sources", build_sources)

    @app.get(
        "/v1/recipes",
        summary="Featured recipes with live ingredient offers",
        responses=_example_response(
            {"recipes": [{"slug": "coles-mango-salad", "title": "Mango salad"}], "count": 1}
        ),
    )
    def recipes(
        request: Request,
        retailer: str | None = None,
    ) -> Response:
        return cached_json(
            ("recipes", retailer),
            lambda s: build_recipes(s, retailer),
        )

    @app.get(
        "/v1/recipes/{slug}",
        summary="One featured recipe with live ingredient prices",
        responses=_example_response(
            {"slug": "coles-mango-salad", "title": "Mango salad", "ingredients": []}
        ),
    )
    def recipe(
        slug: str,
        request: Request,
    ) -> Response:
        return cached_json(
            ("recipe", slug),
            lambda s: build_recipe(s, slug),
        )

    @app.get(
        "/v1/specials",
        summary="Fresh comparable weekly specials",
        responses=_example_response(
            {
                "specials": [
                    {
                        "offer": {"public_id": "coles_409499", "price_cents": 250},
                        "group_slug": "mangoes",
                        "discount_percent": 20.0,
                    }
                ],
                "count": 1,
                "total": 1,
            }
        ),
    )
    def specials(
        request: Request,
        retailer: str | None = None,
        category: str | None = None,
        q: str | None = None,
        sort: str = "discount",
        limit: int = Query(default=200, ge=1, le=1000),
        offset: int = Query(default=0, ge=0),
    ) -> Response:
        needle = q.strip() if q else ""
        sort_name = sort if sort in ("discount", "unit", "ending") else "discount"
        page_cache_key = (
            "specials:page",
            retailer,
            category,
            needle,
            sort_name,
            limit,
            offset,
        )
        return cached_json(
            page_cache_key,
            lambda s: build_specials(
                s,
                retailer=retailer,
                category=category,
                needle=needle,
                sort_name=sort_name,
                limit=limit,
                offset=offset,
            ),
        )

    @app.get(
        "/v1/groups/hierarchy",
        summary="Derived category-to-family hierarchy from the group serving snapshot",
        responses=_example_response(
            {
                "categories": [
                    {
                        "category": "produce",
                        "label": "Produce",
                        "group_count": 1,
                        "groups": [{"slug": "mangoes", "name": "Mangoes", "default_unit": "each"}],
                    }
                ],
                "total_groups": 1,
            }
        ),
    )
    def groups_hierarchy(request: Request) -> Response:
        cache_key = ("hierarchy",)
        with groups_response_cache_lock:
            encoded = groups_response_cache.get(cache_key)
        if encoded is None:
            payload = build_hierarchy_from_snapshot(get_groups_snapshot())
            encoded = _json_bytes(payload)
            with groups_response_cache_lock:
                if len(groups_response_cache) >= read_cache_max_entries:
                    groups_response_cache.clear()
                groups_response_cache[cache_key] = encoded
        return Response(content=encoded, media_type="application/json")

    @app.get(
        "/v1/groups",
        summary="Browse derived product groups (search, category, sort and pagination)",
        responses=_example_response(
            {
                "groups": [
                    {
                        "slug": "mangoes",
                        "name": "Mangoes",
                        "category": "produce",
                        "offer_count": 4,
                        "cheapest": {"retailer_id": "coles", "price_cents": 250},
                    }
                ],
                "total": 1,
                "summary": {
                    "listed_groups": 1,
                    "comparable_groups": 1,
                    "comparable_offers": 4,
                },
            }
        ),
    )
    def groups(
        request: Request,
        category: str | None = None,
        q: str | None = None,
        sort: str = Query(
            default="browse",
            description="browse, name, unit, offers or recent",
        ),
        collapse_units: bool = False,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> Response:
        from cheapchop.catalogue.serving import GROUP_SORTS

        needle = q.strip() if q else ""
        sort_name = sort if sort in GROUP_SORTS else "browse"
        snapshot = get_groups_snapshot()
        cache_key = (
            snapshot.get("version"),
            needle,
            category,
            sort_name,
            collapse_units,
            limit,
            offset,
        )
        with groups_response_cache_lock:
            encoded = groups_response_cache.get(cache_key)
        if encoded is None:
            payload = build_groups_from_snapshot(
                snapshot,
                q=needle,
                category=category,
                limit=limit,
                offset=offset,
                collapse_units=collapse_units,
                sort=sort_name,
            )
            encoded = _json_bytes(payload)
            with groups_response_cache_lock:
                if len(groups_response_cache) >= read_cache_max_entries:
                    groups_response_cache.clear()
                groups_response_cache[cache_key] = encoded
        return Response(content=encoded, media_type="application/json")

    @app.get(
        "/v1/groups/{slug}/prices",
        summary="Comparable offers, similar products and 30-day stats for a group",
        responses=_example_response(
            {
                "group": {"slug": "mangoes", "name": "Mangoes", "default_unit": "each"},
                "offers": [
                    {
                        "retailer_id": "coles",
                        "price_cents": 250,
                        "unit_price_cents": 250.0,
                        "freshness": "fresh",
                        "stats_30d": {
                            "days": 30,
                            "low_cents": 250,
                            "high_cents": 350,
                            "typical_cents": 300,
                            "average_cents": 300.0,
                            "sample_days": 5,
                        },
                    }
                ],
                "similar": [],
                "cheapest": {"retailer_id": "coles", "price_cents": 250},
                "stats_30d": {
                    "days": 30,
                    "basis": "unit_price",
                    "base_unit": "each",
                    "low_cents": 250,
                    "high_cents": 350,
                    "typical_cents": 300,
                    "average_cents": 300.0,
                    "sample_days": 5,
                    "is_lowest_now": True,
                },
            }
        ),
    )
    def group_prices(
        slug: str,
        request: Request,
        location_id: UUID | None = None,
    ) -> Response:
        cache_key = ("group_prices", slug, location_id)
        return cached_json(
            cache_key,
            lambda s: build_group_prices(s, slug, location_id),
        )

    @app.get(
        "/v1/products",
        summary="Search retailer products (including exact GTIN/barcode lookup)",
        responses=_example_response(
            {
                "products": [
                    {
                        "public_id": "coles_409499",
                        "name": "Kensington Pride Mangoes Medium",
                        "retailer_id": "coles",
                    }
                ],
                "count": 1,
                "total": 1,
            }
        ),
    )
    def products(
        request: Request,
        q: str | None = None,
        retailer: str | None = None,
        limit: int = Query(default=50, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> Response:
        cache_key = ("products", q, retailer, limit, offset)
        return cached_json(
            cache_key,
            lambda s: build_products(
                s, q=q, retailer=retailer, limit=limit, offset=offset
            ),
        )

    @app.get(
        "/v1/products/{public_id}/history",
        summary="Price history and 30-day pack-price stats for one product",
        responses=_example_response(
            {
                "product": {"public_id": "coles_409499", "name": "Mangoes"},
                "days": 180,
                "points": [],
                "stats_30d": {
                    "days": 30,
                    "basis": "pack_price",
                    "low_cents": 250,
                    "high_cents": 350,
                    "typical_cents": 300,
                    "average_cents": 300.0,
                    "sample_days": 5,
                },
            }
        ),
    )
    def product_history(
        public_id: str,
        request: Request,
        days: int = Query(default=180, ge=1, le=730),
    ) -> Response:
        cache_key = ("product_history", public_id, days)
        return cached_json(
            cache_key,
            lambda s: build_product_history(s, public_id, days),
        )

    @app.get(
        "/v1/products/{public_id}",
        summary="One retailer product with lifecycle, group and current price",
        responses=_example_response(
            {"public_id": "coles_409499", "name": "Mangoes", "lifecycle_status": "active"}
        ),
    )
    def product(
        public_id: str,
        request: Request,
    ) -> Response:
        cache_key = ("product", public_id)
        return cached_json(
            cache_key,
            lambda s: build_product(s, public_id),
        )

    @app.get(
        "/v1/runs",
        summary="Recent ingestion runs",
        responses=_example_response(
            {
                "runs": [
                    {
                        "id": "00000000-0000-0000-0000-000000000000",
                        "source_id": "coles",
                        "status": "succeeded",
                        "offer_count": 350,
                        "error_count": 0,
                    }
                ]
            }
        ),
    )
    def runs(
        request: Request,
        limit: int = Query(default=20, ge=1, le=200),
    ) -> Response:
        cache_key = ("runs", limit)
        return cached_json(cache_key, lambda s: build_runs(s, limit))

    if settings.read_cache_warmer:
        warm_jobs = (
            ("sources", build_sources),
            (("recipes", None), lambda s: build_recipes(s, retailer=None)),
            (
                ("specials:page", None, None, "", "discount", 60, 0),
                lambda s: build_specials(
                    s,
                    retailer=None,
                    category=None,
                    needle="",
                    sort_name="discount",
                    limit=60,
                    offset=0,
                ),
            ),
        )

        def warm_cache() -> None:
            nonlocal groups_snapshot_initial_building
            with groups_snapshot_lock:
                need_snapshot = (
                    groups_snapshot is None
                    and not groups_snapshot_initial_building
                )
                if need_snapshot:
                    groups_snapshot_initial_building = True
            if need_snapshot:
                Thread(
                    target=_initial_groups_snapshot_build,
                    daemon=True,
                    name="cheapchop-groups-snapshot-init",
                ).start()
            for key, builder in warm_jobs:
                with read_cache_lock:
                    entry = read_cache.get(key)
                    if entry is not None and entry[0] > monotonic():
                        continue
                    if key in stale_refreshing:
                        continue
                    stale_refreshing.add(key)
                _refresh_worker(key, builder)
            try:
                from cheapchop.catalogue.queries import build_specials_base

                cached_object(
                    ("specials:base",),
                    lambda specials_session: build_specials_base(
                        specials_session, settings=settings
                    ),
                )
            except Exception:
                pass

        warm_runner = warm_cache

    web_dir = resolve_web_dir(settings)
    if web_dir is not None:
        # Mounted last so /health, /docs, /openapi.json and /v1/* keep priority.
        app.mount("/", RevalidatingStaticFiles(directory=web_dir, html=True), name="web")

    return app


app = create_app()

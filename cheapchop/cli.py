from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import asdict
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

import typer
import yaml
from sqlalchemy import func, select

from cheapchop.adapters import (
    AldiAdapter,
    ColesAdapter,
    IgaShopAdapter,
    ManualAdapter,
    WoolworthsAdapter,
)
from cheapchop.catalogue.grouping import (
    assign_sku_to_group,
    audit_groups,
    merge_groups,
    rebuild_groups,
    unassign_sku_grouping,
)
from cheapchop.catalogue.mapping_io import (
    MappingImportSummary,
    import_mappings,
    write_mappings,
)
from cheapchop.catalogue.matching import list_matches, upsert_match
from cheapchop.catalogue.queries import (
    get_group_prices,
    get_item_prices,
    list_groups,
    search_products,
)
from cheapchop.catalogue.seed import load_seed
from cheapchop.catalogue.recipes import load_recipes_seed
from cheapchop.db import create_db_engine, create_session_factory
from cheapchop.ingestion.blob import LocalBlobStore
from cheapchop.ingestion.coles_bootstrap import SeleniumBaseBootstrapper
from cheapchop.ingestion.adapters.base import ParseError
from cheapchop.ingestion.coles_graphql import (
    CATALOGUE_PAGE_SIZE,
    CATALOGUE_SPLIT_THRESHOLD,
    COLES_RUNTIME_STATE_FILENAME,
    ColesRuntimeConfig,
    build_price_refresh_requests,
    due_coles_product_ids,
    extract_coles_runtime_config,
    load_coles_runtime_config,
    plan_catalogue_requests,
    save_coles_runtime_config,
)
from cheapchop.ingestion.coles_session import COLES_COOKIE_FILENAME, ColesSessionClient
from cheapchop.ingestion.woolworths import (
    WOOLWORTHS_RUNTIME_FILENAME,
    load_woolworths_runtime,
    refresh_woolworths_runtime,
)
from cheapchop.ingestion.runner import IngestionService, RunReport
from cheapchop.ingestion.schemas import FetchRequest
from cheapchop.maintenance import run_maintenance
from cheapchop.ingestion.scheduler import IngestionScheduler, SchedulePolicy, TickResult
from cheapchop.models import (
    IngestionRun,
    RawDocument,
    RetailerSku,
    SkuMatch,
    SourceHealth,
    SourceSchedule,
)
from cheapchop.settings import Settings
from cheapchop.timeutil import ensure_aware, utcnow

app = typer.Typer(no_args_is_help=True, help="cheapchop catalogue and price data layer")
db_app = typer.Typer(help="Database migrations")
seed_app = typer.Typer(help="Seed reference data")
recipes_app = typer.Typer(help="Seed or inspect featured recipes")
ingest_app = typer.Typer(help="Run or replay ingestion")
products_app = typer.Typer(help="Browse ingested retailer products")
groups_app = typer.Typer(help="Inspect derived product groups")
skus_app = typer.Typer(help="Inspect retailer SKUs")
match_app = typer.Typer(help="Confirm canonical item mappings")
mappings_app = typer.Typer(help="Import or export versioned confirmed mappings")
prices_app = typer.Typer(help="Show price comparisons")
runs_app = typer.Typer(help="Inspect ingestion runs")
sources_app = typer.Typer(help="Inspect source health")
maintenance_app = typer.Typer(help="Retention and storage maintenance")
for name, sub in [
    ("db", db_app),
    ("seed", seed_app),
    ("recipes", recipes_app),
    ("ingest", ingest_app),
    ("products", products_app),
    ("groups", groups_app),
    ("skus", skus_app),
    ("match", match_app),
    ("mappings", mappings_app),
    ("prices", prices_app),
    ("runs", runs_app),
    ("sources", sources_app),
    ("maintenance", maintenance_app),
]:
    app.add_typer(sub, name=name)


def _settings() -> Settings:
    return Settings()


_SESSION_FACTORY_OVERRIDE = None


def _session_factory(settings: Settings):
    if _SESSION_FACTORY_OVERRIDE is not None:
        return _SESSION_FACTORY_OVERRIDE
    engine = create_db_engine(settings.database_url)
    return create_session_factory(engine)


def _load_sources(settings: Settings) -> dict[str, Any]:
    path = settings.sources_path
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text()) or {}
    return data.get("sources") or {}


def _bootstrap_timeout_seconds(value: Any) -> int:
    if value is None:
        return 240
    if isinstance(value, bool):
        raise ValueError("bootstrap_timeout_seconds must be a positive integer")
    try:
        timeout = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("bootstrap_timeout_seconds must be a positive integer") from exc
    if timeout <= 0 or (isinstance(value, float) and not value.is_integer()):
        raise ValueError("bootstrap_timeout_seconds must be a positive integer")
    return timeout


def _build_coles_session(
    settings: Settings, entry: Mapping[str, Any]
) -> ColesSessionClient | None:
    config = entry.get("config") or {}
    session = config.get("session") or {}
    if not session.get("enabled"):
        return None
    bootstrap = None
    bootstrap_enabled = session.get("bootstrap")
    if bootstrap_enabled is None:
        bootstrap_enabled = True
    if bootstrap_enabled:
        bootstrap = SeleniumBaseBootstrapper(
            timeout_seconds=_bootstrap_timeout_seconds(
                session.get("bootstrap_timeout_seconds")
            ),
            headless=bool(session.get("headless", True)),
            binary_location=session.get("binary_location"),
            isolate=True,
        )
    return ColesSessionClient(
        settings=settings,
        state_path=settings.state_dir / COLES_COOKIE_FILENAME,
        impersonate=str(session.get("impersonate") or "chrome"),
        bootstrap=bootstrap,
    )


def _build_service(settings: Settings, session_factory) -> IngestionService:
    service = IngestionService(session_factory, settings=settings)
    service.register(ManualAdapter(settings.manual_prices_path))
    registry = {
        "coles": ColesAdapter,
        "aldi": AldiAdapter,
        "igashop": IgaShopAdapter,
        "woolworths": WoolworthsAdapter,
    }
    for source_id, entry in _load_sources(settings).items():
        if not entry or entry.get("enabled", True) is False:
            continue
        adapter_name = entry.get("adapter") or source_id
        cls = registry.get(adapter_name)
        if cls is None:
            continue
        adapter = cls(config=entry.get("config") or {})
        if adapter_name == "woolworths":
            token = _load_woolworths_token(settings, entry.get("config") or {})
            if token and hasattr(adapter, "storefront_access_token"):
                adapter.storefront_access_token = token
        if entry.get("stale_after_minutes") is not None:
            adapter.stale_after_minutes = int(entry["stale_after_minutes"])
        service.register(adapter, config=entry.get("config") or {})
        if source_id == "coles":
            client = _build_coles_session(settings, entry)
            if client is not None:
                service.session_clients["coles"] = client
    return service


def _build_scheduler(settings: Settings, factory, service: IngestionService) -> IngestionScheduler:
    entries = _load_sources(settings)
    policies: dict[str, SchedulePolicy] = {}
    for source_id in service.adapters:
        entry = entries.get(source_id)
        schedule = entry.get("schedule") if isinstance(entry, dict) else None
        policies[source_id] = SchedulePolicy.from_dict(schedule)
    return IngestionScheduler(factory, service, policies)


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


def _ordered_tick_sources(adapters: Mapping[str, Any], source: str) -> list[str]:
    sources = sorted(adapters) if source == "all" else [source]
    # Coles can spend several minutes in a browser bootstrap before failing
    # as blocked; run it last so other sources tick promptly.
    return sorted(sources, key=lambda source_id: (source_id == "coles", source_id))


def _tick_line(result: TickResult) -> str:
    next_text = _iso(result.next_attempt_at) or "not scheduled"
    if result.action == "skipped":
        return (
            f"{result.source_id}: skipped ({result.message or 'not due'}) · "
            f"next_attempt={next_text}"
        )
    report = result.report
    request = f"request {result.request_key}" if result.request_key else "full plan"
    if report is None:
        line = f"{result.source_id}: failed · {request} · {result.message or 'no report'}"
    else:
        blocked = " (blocked)" if report.blocked else ""
        run_text = str(report.run_id) if report.run_id else "no-run"
        line = (
            f"{result.source_id}: {report.status}{blocked} · run {run_text} · {request} · "
            f"{report.request_count} requests, {report.raw_document_count} raw, "
            f"{report.offer_count} offers, {report.error_count} errors"
        )
    line += f" · next_attempt={next_text}"
    if result.cooldown_until is not None:
        line += f" · cooldown_until={_iso(result.cooldown_until)}"
    return line


def _json_default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (UUID, datetime)):
        return str(value) if isinstance(value, UUID) else value.isoformat()
    return str(value)


def _echo_json(data: Any) -> None:
    typer.echo(json.dumps(data, indent=2, default=_json_default))


def _report_line(report: RunReport) -> str:
    run_text = str(report.run_id) if report.run_id else "dry-run"
    suffix = " (dry run)" if report.dry_run else ""
    return (
        f"{report.source_id}: {report.status}{suffix} · run {run_text} · "
        f"{report.request_count} requests, {report.raw_document_count} raw, "
        f"{report.offer_count} offers, {report.error_count} errors, "
        f"{report.observations_added} new observations, "
        f"{report.observations_superseded} superseded"
    )


def _migration_root(settings: Settings) -> Path:
    """Find the directory holding alembic.ini + migrations in dev, installed and Docker layouts."""
    candidates = [
        Path.cwd(),
        Path(__file__).resolve().parents[1],
        Path(settings.config_dir).resolve().parent,
    ]
    for candidate in candidates:
        if (candidate / "alembic.ini").is_file() and (
            candidate / "migrations" / "versions"
        ).is_dir():
            return candidate
    return candidates[1]


@app.callback()
def _root() -> None:
    """cheapchop catalogue commands."""


@db_app.command("upgrade")
def db_upgrade() -> None:
    """Apply Alembic migrations to the configured database."""
    from alembic import command
    from alembic.config import Config

    settings = _settings()
    root = _migration_root(settings)
    ini = root / "alembic.ini"
    if not ini.exists():
        typer.echo(f"alembic.ini not found under {root}", err=True)
        raise typer.Exit(1)
    cfg = Config(str(ini))
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.set_main_option("sqlalchemy.url", settings.database_url)
    command.upgrade(cfg, "head")
    typer.echo("Database upgraded to head.")


@seed_app.command("load")
def seed_load(path: Path | None = typer.Option(None, "--path", help="Seed YAML path")) -> None:
    """Upsert tracked canonical items, retailers and default catalogue locations."""
    settings = _settings()
    seed_path = path or settings.seed_path
    if not seed_path.exists():
        typer.echo(f"Seed file not found: {seed_path}", err=True)
        raise typer.Exit(1)
    factory = _session_factory(settings)
    with factory() as session:
        summary = load_seed(session, seed_path)
    typer.echo(
        f"Seeded {summary.items} items, {summary.retailers} retailers, "
        f"{summary.locations} catalogue locations."
    )


@recipes_app.command("seed")
def recipes_seed(path: Path | None = typer.Option(None, "--path", help="Recipe seed YAML path")) -> None:
    """Upsert featured recipes from the versioned seed file."""
    settings = _settings()
    seed_path = path or settings.recipes_seed_path
    if not seed_path.exists():
        typer.echo(f"Recipe seed file not found: {seed_path}", err=True)
        raise typer.Exit(1)
    factory = _session_factory(settings)
    with factory() as session:
        summary = load_recipes_seed(session, seed_path)
    typer.echo(f"Seeded {summary.recipes} recipes.")


@ingest_app.command("run")
def ingest_run(
    source: str = typer.Option("all", "--source", "-s", help="coles, aldi, manual or all"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Fetch/parse/validate without writing"),
) -> None:
    """Fetch and persist offers from the configured sources."""
    settings = _settings()
    factory = _session_factory(settings)
    service = _build_service(settings, factory)
    sources = sorted(service.adapters) if source == "all" else [source]
    unknown = [s for s in sources if s not in service.adapters]
    if unknown:
        typer.echo(f"Unknown or disabled source(s): {', '.join(unknown)}", err=True)
        raise typer.Exit(2)
    failed = False
    for source_id in sources:
        try:
            report = service.run_source(source_id, dry_run=dry_run)
        except Exception as exc:
            typer.echo(f"{source_id}: failed to run: {type(exc).__name__}: {exc}", err=True)
            failed = True
            continue
        typer.echo(_report_line(report))
        for error in report.errors[:10]:
            typer.echo(f"  - {error}", err=True)
        if report.status == "failed":
            failed = True
    if failed:
        raise typer.Exit(1)


@ingest_app.command("tick")
def ingest_tick(
    source: str = typer.Option("all", "--source", "-s", help="coles, aldi, manual or all"),
    json_output: bool = typer.Option(False, "--json", help="Print tick results as JSON"),
) -> None:
    """Run due scheduled sources. Cheap to call often; makes no request when not due."""
    settings = _settings()
    factory = _session_factory(settings)
    service = _build_service(settings, factory)
    sources = _ordered_tick_sources(service.adapters, source)
    unknown = [s for s in sources if s not in service.adapters]
    if unknown:
        typer.echo(f"Unknown or disabled source(s): {', '.join(unknown)}", err=True)
        raise typer.Exit(2)
    try:
        scheduler = _build_scheduler(settings, factory, service)
    except ValueError as exc:
        typer.echo(f"Invalid schedule config for {', '.join(sources)}: {exc}", err=True)
        raise typer.Exit(2) from exc

    results: list[TickResult] = []
    failed = False
    for source_id in sources:
        try:
            result = scheduler.tick_source(source_id)
        except Exception as exc:
            typer.echo(
                f"{source_id}: tick failed: {type(exc).__name__}: {exc}", err=True
            )
            failed = True
            continue
        results.append(result)
        if not json_output:
            typer.echo(_tick_line(result))
            if result.report is not None and result.action == "ran":
                for error in result.report.errors[:5]:
                    typer.echo(f"  - {error}", err=True)
        if result.action == "ran" and result.status != "succeeded":
            failed = True
    if json_output:
        _echo_json([asdict(result) for result in results])
    if failed:
        raise typer.Exit(1)


def _load_coles_runtime(
    settings: Settings, factory
) -> ColesRuntimeConfig | None:
    runtime: ColesRuntimeConfig | None = None
    with factory() as session:
        raw_doc = session.execute(
            select(RawDocument.storage_key)
            .where(
                RawDocument.retailer_id == "coles",
                RawDocument.parse_status.in_(("parsed", "partial")),
                RawDocument.content_type.like("text/html%"),
            )
            .order_by(RawDocument.fetched_at.desc())
            .limit(1)
        ).first()
    runtime_path = settings.state_dir / COLES_RUNTIME_STATE_FILENAME
    if raw_doc is not None:
        html = LocalBlobStore(settings.raw_data_dir).read(raw_doc[0]).decode(
            "utf-8", errors="replace"
        )
        candidate = extract_coles_runtime_config(html)
        if candidate.subscription_key and candidate.store_id:
            runtime = candidate
            try:
                save_coles_runtime_config(runtime_path, candidate)
            except OSError as exc:
                typer.echo(
                    f"Could not persist Coles runtime config: {type(exc).__name__}",
                    err=True,
                )
    if runtime is None:
        runtime = load_coles_runtime_config(runtime_path)
    return runtime


def _manifest_source_cooldown_until(factory, source_id: str) -> datetime | None:
    with factory() as session:
        schedule = session.get(SourceSchedule, source_id)
        if schedule is None or schedule.cooldown_until is None:
            return None
        until = ensure_aware(schedule.cooldown_until)
        if until > utcnow():
            return until
    return None


def _coles_graphql_cooldown_until(factory) -> datetime | None:
    return _manifest_source_cooldown_until(factory, "coles")


def _record_manifest_source_outcome(
    factory,
    *,
    source_id: str,
    report: RunReport | None,
    error_message: str | None = None,
) -> None:
    policy = SchedulePolicy.from_dict({"mode": "manual"})
    now = utcnow()
    with factory() as session:
        schedule = session.get(SourceSchedule, source_id)
        if schedule is None:
            schedule = SourceSchedule(
                source_id=source_id,
                consecutive_successes=0,
                consecutive_failures=0,
                cooldown_level=0,
                runs_attempted=0,
                runs_succeeded=0,
                runs_blocked=0,
            )
            session.add(schedule)
        schedule.runs_attempted = (schedule.runs_attempted or 0) + 1
        schedule.last_attempt_at = now
        if report is not None and report.run_id is not None:
            schedule.last_run_id = report.run_id
        success = report is not None and report.status == "succeeded"
        blocked = bool(report and report.blocked) or error_message is not None
        if success:
            schedule.runs_succeeded = (schedule.runs_succeeded or 0) + 1
            schedule.consecutive_successes = (schedule.consecutive_successes or 0) + 1
            schedule.consecutive_failures = 0
            schedule.last_success_at = now
            schedule.last_outcome = "succeeded"
            schedule.last_error = None
            schedule.cooldown_until = None
            schedule.next_attempt_at = None
            if schedule.cooldown_level > 0:
                decay_at = schedule.cooldown_decay_at
                if decay_at is None:
                    schedule.cooldown_decay_at = now + timedelta(
                        minutes=policy.cooldown_step_down_minutes
                    )
                elif now >= ensure_aware(decay_at):
                    schedule.cooldown_level -= 1
                    schedule.cooldown_decay_at = (
                        None
                        if schedule.cooldown_level <= 0
                        else now
                        + timedelta(minutes=policy.cooldown_step_down_minutes)
                    )
        else:
            schedule.consecutive_successes = 0
            schedule.consecutive_failures = (schedule.consecutive_failures or 0) + 1
            if blocked:
                schedule.runs_blocked = (schedule.runs_blocked or 0) + 1
                level = min(
                    (schedule.cooldown_level or 0) + 1,
                    len(policy.cooldown_minutes),
                )
                schedule.cooldown_level = level
                schedule.cooldown_decay_at = now + timedelta(
                    minutes=policy.cooldown_step_down_minutes
                )
                delay = timedelta(minutes=policy.cooldown_minutes[level - 1])
            else:
                index = min(
                    max(0, schedule.consecutive_failures - 1),
                    len(policy.failure_backoff_minutes) - 1,
                )
                delay = timedelta(minutes=policy.failure_backoff_minutes[index])
            schedule.cooldown_until = now + delay
            schedule.next_attempt_at = schedule.cooldown_until
            schedule.last_outcome = "blocked" if blocked else "failed"
            if error_message is None and report is not None:
                if report.errors:
                    error_message = report.errors[0]
                elif report.status == "blocked":
                    error_message = "source blocked"
                else:
                    error_message = f"run finished with status {report.status}"
            schedule.last_error = (error_message or "run failed")[:500]
        session.commit()


def _record_coles_graphql_outcome(
    factory,
    *,
    report: RunReport | None,
    error_message: str | None = None,
) -> None:
    _record_manifest_source_outcome(
        factory, source_id="coles", report=report, error_message=error_message
    )


def _load_woolworths_token(
    settings: Settings, config: Mapping[str, Any] | None
) -> str | None:
    runtime = load_woolworths_runtime(
        settings.state_dir / WOOLWORTHS_RUNTIME_FILENAME
    )
    if runtime is not None and runtime.storefront_access_token:
        return runtime.storefront_access_token
    token = (config or {}).get("storefront_access_token")
    return str(token) if token else None


def _is_woolworths_auth_failure(report: RunReport) -> bool:
    markers = ("http 401", "http 403", "invalid api key", "unauthorized")
    return any(
        marker in (error or "").lower()
        for error in (report.errors or [])
        for marker in markers
    )


@ingest_app.command("prices")
def ingest_prices(
    min_age_minutes: int = typer.Option(
        0,
        "--min-age-minutes",
        min=0,
        help="Only refresh Coles SKUs whose price is at least this old (0 = all).",
    ),
    limit: int | None = typer.Option(
        None,
        "--limit",
        min=1,
        help="Maximum number of Coles SKUs to refresh this run.",
    ),
) -> None:
    """Refresh known Coles product prices via the bulk GraphQL endpoint."""
    settings = _settings()
    factory = _session_factory(settings)
    cooldown = _coles_graphql_cooldown_until(factory)
    if cooldown is not None:
        typer.echo(f"Coles GraphQL cooling down until {cooldown.isoformat()}.")
        return
    service = _build_service(settings, factory)
    with factory() as session:
        product_ids = due_coles_product_ids(
            session,
            min_age_minutes=min_age_minutes,
            limit=limit,
        )
    if not product_ids:
        typer.echo("No Coles prices due for refresh.")
        return
    runtime = _load_coles_runtime(settings, factory)
    if runtime is None:
        typer.echo("No parsed Coles page snapshot for runtime config.", err=True)
        raise typer.Exit(1)
    if not runtime.subscription_key or not runtime.store_id:
        typer.echo("Coles runtime config missing GraphQL key/store.", err=True)
        raise typer.Exit(1)
    requests = build_price_refresh_requests(
        product_ids,
        subscription_key=runtime.subscription_key,
        store_id=runtime.store_id,
    )
    try:
        report = service.run_requests("coles", requests)
    except Exception as exc:
        _record_coles_graphql_outcome(
            factory,
            report=None,
            error_message=f"{type(exc).__name__}: {exc}",
        )
        raise
    _record_coles_graphql_outcome(factory, report=report)
    typer.echo(_report_line(report))
    for error in report.errors[:10]:
        typer.echo(f"  - {error}", err=True)
    if report.status != "succeeded":
        raise typer.Exit(1)


@ingest_app.command("catalogue")
def ingest_catalogue(
    page_size: int = typer.Option(
        CATALOGUE_PAGE_SIZE,
        "--page-size",
        min=1,
        max=CATALOGUE_PAGE_SIZE,
        help="Products requested per GraphQL search page (gateway max 500).",
    ),
    split_threshold: int = typer.Option(
        CATALOGUE_SPLIT_THRESHOLD,
        "--split-threshold",
        min=1,
        help="Split categories whose result count exceeds this threshold.",
    ),
    dry_run: bool = typer.Option(False, "--dry-run"),
    reconcile: bool = typer.Option(
        True,
        "--reconcile/--no-reconcile",
        help="Mark SKUs absent from a clean full run missing/withdrawn.",
    ),
) -> None:
    """Discover the full Coles catalogue via GraphQL searchProducts and ingest it."""
    settings = _settings()
    factory = _session_factory(settings)
    cooldown = _coles_graphql_cooldown_until(factory)
    if cooldown is not None:
        typer.echo(f"Coles GraphQL cooling down until {cooldown.isoformat()}.")
        return
    service = _build_service(settings, factory)
    if "coles" not in service.adapters:
        typer.echo("Coles adapter is not enabled.", err=True)
        raise typer.Exit(1)
    runtime = _load_coles_runtime(settings, factory)
    if runtime is None:
        typer.echo("No parsed Coles page snapshot for runtime config.", err=True)
        raise typer.Exit(1)
    if not runtime.subscription_key or not runtime.store_id:
        typer.echo("Coles runtime config missing GraphQL key/store.", err=True)
        raise typer.Exit(1)

    def fetch_text(request: FetchRequest) -> str:
        fetched = service.fetch_request("coles", request)
        if fetched.blocked_hint:
            raise ParseError(fetched.note or "Coles blocked the catalogue request")
        if fetched.error or fetched.response is None:
            raise ParseError(fetched.error or "no response from Coles GraphQL")
        if fetched.response.status_code >= 400:
            raise ParseError(f"HTTP {fetched.response.status_code} from Coles GraphQL")
        return fetched.response.text

    try:
        requests = plan_catalogue_requests(
            fetch_text,
            subscription_key=runtime.subscription_key,
            store_id=runtime.store_id,
            page_size=page_size,
            split_threshold=split_threshold,
        )
    except ParseError as exc:
        _record_coles_graphql_outcome(
            factory, report=None, error_message=str(exc)
        )
        typer.echo(f"Could not plan Coles catalogue: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"Planned {len(requests)} Coles catalogue requests.")
    try:
        report = service.run_requests("coles", requests, dry_run=dry_run)
    except Exception as exc:
        _record_coles_graphql_outcome(
            factory,
            report=None,
            error_message=f"{type(exc).__name__}: {exc}",
        )
        raise
    if not dry_run:
        _record_coles_graphql_outcome(factory, report=report)
    typer.echo(_report_line(report))
    if (
        reconcile
        and not dry_run
        and report.status == "succeeded"
        and report.run_id is not None
    ):
        missing, withdrawn = service.reconcile_catalogue_absence(
            "coles", "coles", report.run_id
        )
        if missing or withdrawn:
            typer.echo(
                f"Catalogue absence check: {missing} mark missing, "
                f"{withdrawn} withdrawn."
            )
    for error in report.errors[:10]:
        typer.echo(f"  - {error}", err=True)
    if report.status != "succeeded":
        raise typer.Exit(1)


def _woolworths_active_sku_count(factory) -> int:
    with factory() as session:
        return int(
            session.scalar(
                select(func.count())
                .select_from(RetailerSku)
                .where(
                    RetailerSku.retailer_id == "woolworths",
                    RetailerSku.active.is_(True),
                    RetailerSku.lifecycle_status == "active",
                )
            )
            or 0
        )


@ingest_app.command("woolworths")
def ingest_woolworths(
    dry_run: bool = typer.Option(False, "--dry-run"),
    reconcile: bool = typer.Option(
        True,
        "--reconcile/--no-reconcile",
        help="Mark SKUs absent from a clean full run missing/withdrawn.",
    ),
    force_reconcile: bool = typer.Option(
        False,
        "--force-reconcile",
        help=(
            "Reconcile even when the result is below half the active SKUs "
            "(use after an intentional state/range change)."
        ),
    ),
) -> None:
    """Discover and refresh the Woolworths NSW catalogue via Storefront GraphQL."""
    settings = _settings()
    factory = _session_factory(settings)
    cooldown = _manifest_source_cooldown_until(factory, "woolworths")
    if cooldown is not None:
        typer.echo(f"Woolworths cooling down until {cooldown.isoformat()}.")
        return
    service = _build_service(settings, factory)
    adapter = service.adapters.get("woolworths")
    if adapter is None:
        typer.echo("Woolworths adapter is not enabled.", err=True)
        raise typer.Exit(1)
    entry = _load_sources(settings).get("woolworths") or {}
    token = _load_woolworths_token(settings, entry.get("config") or {})
    if token:
        adapter.storefront_access_token = token  # type: ignore[attr-defined]
    def run_attempt() -> RunReport:
        try:
            return service.run_source("woolworths", dry_run=dry_run)
        except Exception as exc:
            if not dry_run:
                _record_manifest_source_outcome(
                    factory,
                    source_id="woolworths",
                    report=None,
                    error_message=f"{type(exc).__name__}: {exc}",
                )
            raise

    report = run_attempt()
    if _is_woolworths_auth_failure(report):
        try:
            runtime = refresh_woolworths_runtime(
                base_url=adapter.base_url,  # type: ignore[attr-defined]
                runtime_path=settings.state_dir / WOOLWORTHS_RUNTIME_FILENAME,
                user_agent=settings.user_agent,
                timeout_seconds=settings.fetch_timeout_seconds,
                persist=not dry_run,
            )
        except (ParseError, OSError) as exc:
            if not dry_run:
                _record_manifest_source_outcome(
                    factory,
                    source_id="woolworths",
                    report=None,
                    error_message=f"token refresh failed: {exc}",
                )
            typer.echo(f"Woolworths token refresh failed: {exc}", err=True)
            raise typer.Exit(1) from exc
        if runtime.storefront_access_token:
            adapter.storefront_access_token = runtime.storefront_access_token  # type: ignore[attr-defined]
        report = run_attempt()
    if not dry_run:
        _record_manifest_source_outcome(
            factory, source_id="woolworths", report=report
        )
    typer.echo(_report_line(report))
    if (
        reconcile
        and not dry_run
        and report.status == "succeeded"
        and report.run_id is not None
        and getattr(adapter, "catalogue_complete", False)
    ):
        active_count = _woolworths_active_sku_count(factory)
        if report.offer_count <= 0 or (
            not force_reconcile
            and active_count > 0
            and report.offer_count * 2 < active_count
        ):
            hint = (
                " Use --force-reconcile for an intentional state/range change."
                if not force_reconcile and report.offer_count > 0
                else ""
            )
            typer.echo(
                "Skipping Woolworths absence reconciliation: unusually small catalogue result."
                + hint,
                err=True,
            )
        else:
            missing, withdrawn = service.reconcile_catalogue_absence(
                "woolworths", "woolworths", report.run_id
            )
            if missing or withdrawn:
                typer.echo(
                    f"Catalogue absence check: {missing} mark missing, "
                    f"{withdrawn} withdrawn."
                )
    for error in report.errors[:10]:
        typer.echo(f"  - {error}", err=True)
    if report.status != "succeeded":
        raise typer.Exit(1)


@ingest_app.command("replay")
def ingest_replay(
    run_id: str = typer.Argument(..., help="Original ingestion run UUID"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Reparse/report without writing"),
) -> None:
    """Reparse stored raw documents with the current parser; never extends freshness."""
    settings = _settings()
    factory = _session_factory(settings)
    service = _build_service(settings, factory)
    try:
        report = service.replay_run(run_id, dry_run=dry_run)
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(_report_line(report))
    for error in report.errors[:10]:
        typer.echo(f"  - {error}", err=True)
    if report.status == "failed":
        raise typer.Exit(1)


@products_app.command("search")
def products_search(
    query: str = typer.Argument(..., help="Name/brand/pack text"),
    retailer: str | None = typer.Option(None, "--retailer"),
    limit: int = typer.Option(50, "--limit", min=1, max=500),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Search ingested retailer products locally."""
    settings = _settings()
    factory = _session_factory(settings)
    with factory() as session:
        rows = search_products(session, query, retailer_id=retailer, limit=limit)
    if json_output:
        _echo_json(
            [
                {
                    "public_id": sku.public_id,
                    "retailer_id": sku.retailer_id,
                    "name": sku.name,
                    "brand": sku.brand,
                    "size_text": sku.size_text,
                    "product_url": sku.product_url,
                    "last_request_key": (sku.attributes or {}).get("last_request_key"),
                }
                for sku, _retailer in rows
            ]
        )
        return
    for sku, _retailer in rows:
        source = (sku.attributes or {}).get("last_request_key") or "unknown source"
        typer.echo(
            f"{sku.public_id}  {sku.name}  [{sku.size_text or 'size?'}]  ({source})"
        )


@groups_app.command("rebuild")
def groups_rebuild() -> None:
    """Rebuild automatic product groups and curated group memberships."""
    settings = _settings()
    factory = _session_factory(settings)
    with factory() as session:
        summary = rebuild_groups(session)
        session.commit()
    typer.echo(
        f"Groups rebuilt: {summary.groups_created} created, {summary.groups_updated} updated, "
        f"{summary.memberships_created} memberships created, "
        f"{summary.memberships_updated} updated."
    )


@groups_app.command("audit")
def groups_audit(json_output: bool = typer.Option(False, "--json")) -> None:
    """Report grouping quality metrics and override counts."""
    settings = _settings()
    factory = _session_factory(settings)
    with factory() as session:
        report = audit_groups(session)
    if json_output:
        _echo_json(report)
        return
    for key, value in report.items():
        typer.echo(f"{key}: {value}")


@groups_app.command("assign")
def groups_assign(
    sku: str = typer.Option(..., "--sku", help="Product public id, e.g. aldi_000000000000380117"),
    group: str = typer.Option(..., "--group", help="Target group slug"),
    confidence: Decimal = typer.Option(Decimal("1.0"), "--confidence"),
    notes: str | None = typer.Option(None, "--notes"),
) -> None:
    """Manually assign a product to a group (retained override)."""
    settings = _settings()
    factory = _session_factory(settings)
    with factory() as session:
        try:
            _sku, target = assign_sku_to_group(
                session,
                public_id=sku,
                group_slug=group,
                confidence=confidence,
                notes=notes,
            )
            session.commit()
        except ValueError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
    typer.echo(f"Assigned {sku} to {target.slug}.")


@groups_app.command("unassign")
def groups_unassign(
    sku: str = typer.Option(..., "--sku", help="Product public id"),
) -> None:
    """Exclude a product from automatic/manual groups (curated canonical groups remain)."""
    settings = _settings()
    factory = _session_factory(settings)
    with factory() as session:
        try:
            unassign_sku_grouping(session, public_id=sku)
            session.commit()
        except ValueError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
    typer.echo(f"Excluded {sku} from grouping.")


@groups_app.command("merge")
def groups_merge(
    source: str = typer.Option(..., "--source", help="Group slug to merge from"),
    target: str = typer.Option(..., "--target", help="Group slug to merge into"),
) -> None:
    """Move memberships from one group into another (same base unit)."""
    settings = _settings()
    factory = _session_factory(settings)
    with factory() as session:
        try:
            summary = merge_groups(session, source_slug=source, target_slug=target)
            session.commit()
        except ValueError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
    typer.echo(
        f"Merged {source} into {target}: moved {summary['moved']}, "
        f"collapsed {summary['collapsed']}."
    )


@groups_app.command("list")
def groups_list(
    q: str | None = typer.Option(None, "--q", help="Search name/slug/terms"),
    category: str | None = typer.Option(None, "--category"),
    limit: int = typer.Option(100, "--limit", min=1, max=500),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """List derived product groups with comparable counts."""
    settings = _settings()
    factory = _session_factory(settings)
    with factory() as session:
        groups = list_groups(session, q=q, category=category, settings=settings)
    rows = groups[:limit]
    payload = [
        {
            "slug": group.slug,
            "name": group.name,
            "category": group.category,
            "default_unit": group.default_unit,
            "source": group.source,
            "comparable": group.comparable,
            "offer_count": group.offer_count,
            "fresh_offer_count": group.fresh_offer_count,
            "similar_count": group.similar_count,
            "cheapest": (
                {
                    "retailer_id": group.cheapest.retailer_id,
                    "price_cents": group.cheapest.price_cents,
                    "unit_price_cents": group.cheapest.unit_price_cents,
                    "base_unit": group.cheapest.base_unit,
                    "name": group.cheapest.name,
                }
                if group.cheapest
                else None
            ),
        }
        for group in rows
    ]
    if json_output:
        _echo_json(payload)
        return
    if not payload:
        typer.echo("No groups found. Run `cheapchop groups rebuild` after ingestion.")
    for row in payload:
        cheapest = row["cheapest"]
        price = (
            f"${cheapest['price_cents'] / 100:.2f} (${cheapest['unit_price_cents'] / 100:.2f}/"
            f"{cheapest['base_unit']} {cheapest['retailer_id']})"
            if cheapest
            else ("similar only" if row["similar_count"] else "no offers")
        )
        typer.echo(
            f"{row['slug']:<42} {row['category']:<8} {row['source']:<8} "
            f"{row['fresh_offer_count']}/{row['offer_count']} fresh  {price}"
        )


@groups_app.command("show")
def groups_show(
    slug: str = typer.Argument(...),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Show comparable and lower-confidence offers for a group."""
    settings = _settings()
    factory = _session_factory(settings)
    with factory() as session:
        result = get_group_prices(session, slug, settings=settings)
    if result is None:
        typer.echo(f"Group not found: {slug}", err=True)
        raise typer.Exit(1)
    if json_output:
        _echo_json(
            {
                "group": {
                    "slug": result.group.slug,
                    "name": result.group.name,
                    "category": result.group.category,
                    "default_unit": result.group.default_unit,
                    "offer_count": result.group.offer_count,
                    "fresh_offer_count": result.group.fresh_offer_count,
                    "similar_count": result.group.similar_count,
                    "comparable": result.group.comparable,
                },
                "offers": [
                    {
                        "retailer_id": offer.retailer_id,
                        "name": offer.name,
                        "price_cents": offer.price_cents,
                        "unit_price_cents": offer.unit_price_cents,
                        "base_unit": offer.base_unit,
                        "freshness": offer.freshness,
                        "confidence": offer.confidence,
                    }
                    for offer in result.offers
                ],
                "similar": [
                    {
                        "retailer_id": offer.retailer_id,
                        "name": offer.name,
                        "price_cents": offer.price_cents,
                        "unit_price_cents": offer.unit_price_cents,
                        "base_unit": offer.base_unit,
                        "freshness": offer.freshness,
                        "confidence": offer.confidence,
                    }
                    for offer in result.similar
                ],
            }
        )
        return
    typer.echo(
        f"{result.group.name} ({result.group.slug}) — per {result.group.default_unit} · "
        f"{result.group.fresh_offer_count} fresh of {result.group.offer_count} comparable"
    )
    for offer in [*result.offers, *result.similar]:
        tag = "" if offer.confidence is None or offer.confidence >= 0.75 else " [similar]"
        typer.echo(
            f"  {offer.retailer_id:<10} ${offer.price_cents / 100:>7.2f}  "
            f"${offer.unit_price_cents / 100:>7.2f}/{offer.base_unit}  "
            f"{offer.freshness:<10} {offer.name}{tag}"
        )


@skus_app.command("list")
def skus_list(
    retailer: str | None = typer.Option(None, "--retailer"),
    unmapped: bool = typer.Option(False, "--unmapped"),
    request_key: str | None = typer.Option(None, "--request-key"),
    limit: int = typer.Option(200, "--limit", min=1, max=2000),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """List retailer SKUs, optionally unmapped and/or by discovery request."""
    settings = _settings()
    factory = _session_factory(settings)
    with factory() as session:
        stmt = select(RetailerSku)
        if retailer:
            stmt = stmt.where(RetailerSku.retailer_id == retailer)
        if unmapped:
            stmt = stmt.where(
                ~select(SkuMatch.id)
                .where(
                    SkuMatch.retailer_sku_id == RetailerSku.id,
                    SkuMatch.active.is_(True),
                )
                .exists()
            )
        if request_key:
            stmt = stmt.where(
                RetailerSku.attributes["last_request_key"].astext == request_key
            )
        stmt = stmt.order_by(RetailerSku.retailer_id, RetailerSku.name).limit(limit)
        skus = session.scalars(stmt).all()
        rows = [
            {
                "public_id": sku.public_id,
                "retailer_id": sku.retailer_id,
                "external_sku": sku.external_sku,
                "name": sku.name,
                "size_text": sku.size_text,
                "product_url": sku.product_url,
                "last_request_key": (sku.attributes or {}).get("last_request_key"),
            }
            for sku in skus
        ]
    if json_output:
        _echo_json(rows)
        return
    for row in rows:
        typer.echo(
            f"{row['public_id']}  {row['name']}  [{row['size_text'] or 'size?'}]  "
            f"({row['last_request_key'] or 'unknown source'})"
        )


def _match_save(
    item: str,
    retailer: str,
    sku: str,
    base_quantity: Decimal,
    base_unit: str,
    notes: str | None,
) -> None:
    settings = _settings()
    factory = _session_factory(settings)
    with factory() as session:
        try:
            upsert_match(
                session,
                item_slug=item,
                retailer_id=retailer,
                external_sku=sku,
                base_quantity=base_quantity,
                base_unit=base_unit,
                notes=notes,
            )
        except ValueError as exc:
            typer.echo(f"Could not save match: {exc}", err=True)
            raise typer.Exit(1) from exc
    typer.echo(f"Match saved: {item} ← {retailer}/{sku} ({base_quantity} {base_unit})")


@match_app.command("add")
def match_add(
    item: str = typer.Option(..., "--item", help="Canonical item slug"),
    retailer: str = typer.Option(..., "--retailer"),
    sku: str = typer.Option(..., "--sku", help="Retailer external SKU"),
    base_quantity: Decimal = typer.Option(..., "--base-quantity"),
    base_unit: str = typer.Option(..., "--base-unit", help="kg, L or each"),
    notes: str | None = typer.Option(None, "--notes"),
) -> None:
    """Confirm a retailer SKU → canonical item mapping."""
    _match_save(item, retailer, sku, base_quantity, base_unit, notes)


@match_app.command("update")
def match_update(
    item: str = typer.Option(..., "--item"),
    retailer: str = typer.Option(..., "--retailer"),
    sku: str = typer.Option(..., "--sku"),
    base_quantity: Decimal = typer.Option(..., "--base-quantity"),
    base_unit: str = typer.Option(..., "--base-unit"),
    notes: str | None = typer.Option(None, "--notes"),
) -> None:
    """Re-confirm a mapping (also reactivates a suspended match)."""
    _match_save(item, retailer, sku, base_quantity, base_unit, notes)


@mappings_app.command("export")
def mappings_export(
    output: Path | None = typer.Option(
        None, "--output", "-o", help="Output YAML path (default: configured mappings.yml)"
    ),
    json_output: bool = typer.Option(False, "--json", help="Print exported entries as JSON"),
) -> None:
    """Export active confirmed mappings to a versioned YAML file."""
    settings = _settings()
    destination = output or settings.mappings_path
    factory = _session_factory(settings)
    with factory() as session:
        try:
            entries = write_mappings(session, destination)
        except OSError as exc:
            typer.echo(f"Could not write mappings: {exc}", err=True)
            raise typer.Exit(1) from exc
    if json_output:
        _echo_json(entries)
        return
    typer.echo(f"Exported {len(entries)} active mappings to {destination}.")


@mappings_app.command("import")
def mappings_import(
    path: Path | None = typer.Argument(
        None, help="Mappings YAML path (default: configured mappings.yml)"
    ),
    json_output: bool = typer.Option(False, "--json", help="Print an import summary as JSON"),
) -> None:
    """Import confirmed mappings; create missing SKUs from embedded bootstrap metadata."""
    settings = _settings()
    source = path or settings.mappings_path
    if not source.exists():
        typer.echo(f"Mappings file not found: {source}", err=True)
        raise typer.Exit(1)
    factory = _session_factory(settings)
    summary: MappingImportSummary | None = None
    with factory() as session:
        try:
            summary = import_mappings(session, source)
        except (ValueError, yaml.YAMLError) as exc:
            typer.echo(f"Could not import mappings: {exc}", err=True)
            raise typer.Exit(1) from exc
    payload = {
        "path": str(source),
        "total": summary.total,
        "created": summary.created,
        "updated": summary.updated,
    }
    if json_output:
        _echo_json(payload)
        return
    typer.echo(
        f"Imported {summary.total} mappings from {source} "
        f"({summary.created} created, {summary.updated} updated)."
    )


@match_app.command("list")
def match_list(
    item: str = typer.Option(..., "--item"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """List mappings for a canonical item."""
    settings = _settings()
    factory = _session_factory(settings)
    with factory() as session:
        rows = list_matches(session, item)
    payload = [
        {
            "item": item,
            "public_id": row["public_id"],
            "retailer_id": row["sku"].retailer_id,
            "external_sku": row["sku"].external_sku,
            "sku_name": row["sku"].name,
            "base_quantity": row["match"].base_quantity,
            "base_unit": row["match"].base_unit,
            "active": row["match"].active,
            "suspended_reason": row["match"].suspended_reason,
            "match_source": row["match"].match_source,
            "notes": row["match"].notes,
        }
        for row in rows
    ]
    if json_output:
        _echo_json(payload)
        return
    if not payload:
        typer.echo(f"No matches for {item}.")
    for row in payload:
        status = "active" if row["active"] else f"suspended ({row['suspended_reason']})"
        typer.echo(
            f"{row['retailer_id']}/{row['external_sku']}  {row['sku_name']}  "
            f"← {row['base_quantity']} {row['base_unit']}  [{status}]"
        )


@prices_app.command("show")
def prices_show(
    slug: str = typer.Argument(...),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Show offers and cheapest fresh option for a canonical item."""
    settings = _settings()
    factory = _session_factory(settings)
    with factory() as session:
        result = get_item_prices(session, slug, settings=settings)
    if result is None:
        typer.echo(f"Item not found: {slug}", err=True)
        raise typer.Exit(1)
    if json_output:
        _echo_json(
            {
                "item": asdict(result.item) | {"id": str(result.item.id)},
                "offers": [
                    asdict(o)
                    | {
                        "sku_id": str(o.sku_id),
                        "location_id": str(o.location_id),
                        "raw_document_id": str(o.raw_document_id) if o.raw_document_id else None,
                        "run_id": str(o.run_id) if o.run_id else None,
                    }
                    for o in result.offers
                ],
            }
        )
        return
    typer.echo(f"{result.item.name} ({result.item.slug}) — base unit: {result.item.default_unit}")
    if not result.offers:
        typer.echo("  No confirmed offers.")
    for offer in result.offers:
        money = f"${offer.price_cents / 100:.2f}"
        unit = f"${offer.unit_price_cents / 100:.2f}/{offer.base_unit}"
        typer.echo(
            f"  {offer.retailer_name:<10} {money:>8}  {unit:>14}  "
            f"{offer.freshness:<10} {offer.name} "
            f"[{offer.public_id}; {offer.source_type}]"
        )


@runs_app.command("list")
def runs_list(
    limit: int = typer.Option(20, "--limit", min=1, max=200),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """List recent ingestion runs."""
    settings = _settings()
    factory = _session_factory(settings)
    with factory() as session:
        runs = session.scalars(
            select(IngestionRun).order_by(IngestionRun.started_at.desc()).limit(limit)
        ).all()
    payload = [
        {
            "id": run.id,
            "source_id": run.source_id,
            "status": run.status,
            "started_at": run.started_at,
            "finished_at": run.finished_at,
            "parser_version": run.parser_version,
            "replay_of_run_id": run.replay_of_run_id,
            "request_count": run.request_count,
            "raw_document_count": run.raw_document_count,
            "offer_count": run.offer_count,
            "error_count": run.error_count,
        }
        for run in runs
    ]
    if json_output:
        _echo_json(payload)
        return
    for row in payload:
        replay = f" replay_of={row['replay_of_run_id']}" if row["replay_of_run_id"] else ""
        typer.echo(
            f"{row['id']}  {row['source_id']}  {row['status']}  "
            f"offers={row['offer_count']} errors={row['error_count']}  "
            f"parser=v{row['parser_version']}{replay}"
        )


@sources_app.command("status")
def sources_status(json_output: bool = typer.Option(False, "--json")) -> None:
    """Show source health rows, including manual imports separately."""
    settings = _settings()
    factory = _session_factory(settings)
    with factory() as session:
        rows = session.scalars(
            select(SourceHealth).order_by(SourceHealth.source_id, SourceHealth.retailer_id)
        ).all()
        schedules = {
            schedule.source_id: schedule
            for schedule in session.scalars(select(SourceSchedule)).all()
        }
    payload = []
    for row in rows:
        schedule = schedules.get(row.source_id)
        payload.append(
            {
                "source_id": row.source_id,
                "retailer_id": row.retailer_id,
                "last_run_id": row.last_run_id,
                "last_status": row.last_status,
                "last_attempt_at": row.last_attempt_at,
                "last_success_at": row.last_success_at,
                "stale_after_minutes": row.stale_after_minutes,
                "message": row.message,
                "schedule": (
                    {
                        "next_attempt_at": _iso(schedule.next_attempt_at),
                        "cooldown_until": _iso(schedule.cooldown_until),
                        "cooldown_level": schedule.cooldown_level,
                        "cooldown_decay_at": _iso(schedule.cooldown_decay_at),
                        "last_outcome": schedule.last_outcome,
                        "last_error": schedule.last_error,
                        "last_request_key": schedule.last_request_key,
                        "last_request_kind": schedule.last_request_kind,
                        "last_attempt_at": _iso(schedule.last_attempt_at),
                        "last_success_at": _iso(schedule.last_success_at),
                        "last_discovery_success_at": _iso(schedule.last_discovery_success_at),
                        "consecutive_successes": schedule.consecutive_successes,
                        "consecutive_failures": schedule.consecutive_failures,
                        "runs_attempted": schedule.runs_attempted,
                        "runs_succeeded": schedule.runs_succeeded,
                        "runs_blocked": schedule.runs_blocked,
                    }
                    if schedule is not None
                    else None
                ),
            }
        )
    if json_output:
        _echo_json(payload)
        return
    if not payload:
        typer.echo("No source health yet. Run ingestion first.")
    for row in payload:
        typer.echo(
            f"{row['source_id']:<8} {row['retailer_id']:<10} {row['last_status']:<9} "
            f"last_attempt={row['last_attempt_at']} last_success={row['last_success_at']}"
        )
        schedule = row["schedule"]
        if schedule:
            typer.echo(
                f"  schedule next_attempt={schedule['next_attempt_at']} "
                f"cooldown_until={schedule['cooldown_until']} "
                f"cooldown_level={schedule['cooldown_level']} "
                f"last_outcome={schedule['last_outcome']}"
            )


@maintenance_app.command("prune")
def maintenance_prune(
    observation_months: int = typer.Option(
        6, "--observation-months", min=1, help="Keep observations newer than this many months"
    ),
    raw_days: int = typer.Option(
        30, "--raw-days", min=1, help="Keep unreferenced raw snapshots newer than this many days"
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Report without deleting"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Prune old price observations and unreferenced raw snapshots."""
    settings = _settings()
    factory = _session_factory(settings)
    blob_store = LocalBlobStore(settings.raw_data_dir)
    with factory() as session:
        summary = run_maintenance(
            session,
            blob_store,
            observation_months=observation_months,
            raw_retain_days=raw_days,
            dry_run=dry_run,
        )
    if json_output:
        _echo_json(summary)
        return
    obs = summary["observations"]
    raw = summary["raw"]
    mode = "would remove" if dry_run else "removed"
    typer.echo(
        f"Observations {mode}: {obs['observations_would_remove']} older than {obs['cutoff']}."
    )
    typer.echo(
        f"Raw snapshots {mode}: {raw['raw_documents_would_remove']} older than {raw['cutoff']}; "
        f"blobs removed: {raw.get('blobs_removed', 0)}."
    )


@app.command("serve")
def serve(
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8000, "--port"),
) -> None:
    """Run the read-only FastAPI app (default localhost only; bearer token required off-loopback)."""
    import uvicorn

    from cheapchop.api.app import create_app

    settings = _settings()
    if host not in ("127.0.0.1", "localhost", "::1") and not settings.api_token:
        typer.echo(
            "Refusing to bind beyond localhost without CHEAPCHOP_API_TOKEN configured. "
            "Set a bearer token or bind 127.0.0.1.",
            err=True,
        )
        raise typer.Exit(1)
    fastapi_app = create_app(settings=settings, session_factory=_session_factory(settings))
    uvicorn.run(fastapi_app, host=host, port=port)


if __name__ == "__main__":
    app()

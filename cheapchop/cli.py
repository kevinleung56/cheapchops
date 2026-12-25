from __future__ import annotations

import json
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

import typer
import yaml
from sqlalchemy import select

from cheapchop.adapters import AldiAdapter, ColesAdapter, ManualAdapter
from cheapchop.catalogue.matching import list_matches, upsert_match
from cheapchop.catalogue.queries import (
    get_item_prices,
    search_products,
)
from cheapchop.catalogue.seed import load_seed
from cheapchop.db import create_db_engine, create_session_factory
from cheapchop.ingestion.runner import IngestionService, RunReport
from cheapchop.models import IngestionRun, RetailerSku, SkuMatch, SourceHealth
from cheapchop.settings import Settings

app = typer.Typer(no_args_is_help=True, help="cheapchop catalogue and price data layer")
db_app = typer.Typer(help="Database migrations")
seed_app = typer.Typer(help="Seed reference data")
ingest_app = typer.Typer(help="Run or replay ingestion")
products_app = typer.Typer(help="Browse ingested retailer products")
skus_app = typer.Typer(help="Inspect retailer SKUs")
match_app = typer.Typer(help="Confirm canonical item mappings")
prices_app = typer.Typer(help="Show price comparisons")
runs_app = typer.Typer(help="Inspect ingestion runs")
sources_app = typer.Typer(help="Inspect source health")
for name, sub in [
    ("db", db_app),
    ("seed", seed_app),
    ("ingest", ingest_app),
    ("products", products_app),
    ("skus", skus_app),
    ("match", match_app),
    ("prices", prices_app),
    ("runs", runs_app),
    ("sources", sources_app),
]:
    app.add_typer(sub, name=name)


def _settings() -> Settings:
    return Settings()


def _session_factory(settings: Settings):
    engine = create_db_engine(settings.database_url)
    return create_session_factory(engine)


def _load_sources(settings: Settings) -> dict[str, Any]:
    path = settings.sources_path
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text()) or {}
    return data.get("sources") or {}


def _build_service(settings: Settings, session_factory) -> IngestionService:
    service = IngestionService(session_factory, settings=settings)
    service.register(ManualAdapter(settings.manual_prices_path))
    registry = {"coles": ColesAdapter, "aldi": AldiAdapter}
    for source_id, entry in _load_sources(settings).items():
        if not entry or entry.get("enabled", True) is False:
            continue
        adapter_name = entry.get("adapter") or source_id
        cls = registry.get(adapter_name)
        if cls is None:
            continue
        adapter = cls(config=entry.get("config") or {})
        if entry.get("stale_after_minutes") is not None:
            adapter.stale_after_minutes = int(entry["stale_after_minutes"])
        service.register(adapter, config=entry.get("config") or {})
    return service


def _json_default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (UUID,)):
        return str(value)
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
    payload = [
        {
            "source_id": row.source_id,
            "retailer_id": row.retailer_id,
            "last_run_id": row.last_run_id,
            "last_status": row.last_status,
            "last_attempt_at": row.last_attempt_at,
            "last_success_at": row.last_success_at,
            "stale_after_minutes": row.stale_after_minutes,
            "message": row.message,
        }
        for row in rows
    ]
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

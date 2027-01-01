from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import psycopg
from alembic import command
from alembic.config import Config
from typer.testing import CliRunner

from cheapchop.cli import app

ROOT = Path(__file__).resolve().parents[1]
ADMIN_DSN = "postgresql://cheapchop:cheapchop@localhost:5432/postgres"


def test_cli_db_upgrade_from_other_cwd_and_migration_indexes(monkeypatch, tmp_path):
    db_name = f"cheapchop_mig_{uuid4().hex[:10]}"
    with psycopg.connect(ADMIN_DSN, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{db_name}"')
    dsn = f"postgresql://cheapchop:cheapchop@localhost:5432/{db_name}"
    sqlalchemy_url = f"postgresql+psycopg://cheapchop:cheapchop@localhost:5432/{db_name}"
    monkeypatch.setenv("CHEAPCHOP_DATABASE_URL", sqlalchemy_url)
    try:
        runner = CliRunner()
        # Run from an empty directory: db upgrade must find migrations in the installed project root.
        monkeypatch.chdir(tmp_path)
        result = runner.invoke(app, ["db", "upgrade"])
        assert result.exit_code == 0, result.output
        assert "Database upgraded" in result.output

        with psycopg.connect(dsn) as conn:
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema='public'"
                )
            }
            assert "canonical_items" not in tables
            assert "sku_matches" not in tables
            assert {
                "retailer_skus",
                "price_observations",
                "current_prices",
                "source_health",
                "source_schedules",
                "product_groups",
                "product_group_memberships",
                "catalog_scopes",
                "catalog_sweeps",
                "catalog_sweep_pages",
                "catalog_sku_presence",
                "recipes",
                "raw_documents",
            } <= tables
            indexes = {
                row[0]
                for row in conn.execute(
                    "SELECT indexname FROM pg_indexes WHERE schemaname='public'"
                )
            }
            assert {
                "ix_price_observations_current_lookup",
                "ix_price_observations_supersedes",
                "ix_price_observations_raw_document",
                "ix_retailer_skus_name_trgm",
                "ix_retailer_skus_retailer_id_name",
                "ix_source_schedules_next_attempt_at",
                "ix_product_groups_active",
                "ix_product_group_memberships_active_measured",
                "ix_product_group_memberships_active_sku",
                "ix_retailer_skus_active_id",
                "ix_locations_default",
                "ix_retailer_skus_search_text_trgm",
            } <= indexes
            schedule_columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name='source_schedules'"
                )
            }
            assert "cooldown_decay_at" in schedule_columns
            membership_columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name='product_group_memberships'"
                )
            }
            assert "attributes" in membership_columns
            group_columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name='product_groups'"
                )
            }
            assert {"member_count", "comparable_offer_count"} <= group_columns
            sku_columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name='retailer_skus'"
                )
            }
            assert "search_text" in sku_columns
            run_columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name='ingestion_runs'"
                )
            }
            assert {
                "catalogue_offer_count",
                "tracked_offer_count",
                "manual_offer_count",
            } <= run_columns

        cfg = Config(str(ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(ROOT / "migrations"))
        cfg.set_main_option("sqlalchemy.url", sqlalchemy_url)
        command.downgrade(cfg, "base")
        with psycopg.connect(dsn) as conn:
            tables_after = {
                row[0]
                for row in conn.execute(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema='public'"
                )
            }
        assert tables_after == {"alembic_version"}
    finally:
        with psycopg.connect(ADMIN_DSN, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')

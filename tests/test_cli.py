from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from typer.testing import CliRunner

from cheapchop.cli import app
from cheapchop.models import SourceSchedule

from .conftest import TEST_DATABASE_URL
from .helpers import add_offer

runner = CliRunner()


@pytest.fixture
def cli_env(monkeypatch, tmp_path):
    monkeypatch.setenv("CHEAPCHOP_DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("CHEAPCHOP_RAW_DATA_DIR", str(tmp_path / "raw"))
    return runner


def test_help_lists_core_commands(cli_env):
    result = cli_env.invoke(app, ["--help"])
    assert result.exit_code == 0
    for word in ("db", "seed", "ingest", "match", "mappings", "prices", "sources", "serve"):
        assert word in result.output
    ingest_help = cli_env.invoke(app, ["ingest", "--help"])
    assert ingest_help.exit_code == 0
    assert "tick" in ingest_help.output and "run" in ingest_help.output
    assert "prices" in ingest_help.output
    assert "catalogue" in ingest_help.output


def test_tick_orders_coles_last_so_browser_stalls_do_not_block_other_sources():
    from cheapchop.cli import _ordered_tick_sources

    assert _ordered_tick_sources(
        ["manual", "igashop", "coles", "aldi"], "all"
    ) == ["aldi", "igashop", "manual", "coles"]
    assert _ordered_tick_sources(
        ["manual", "igashop", "coles", "aldi"], "igashop"
    ) == ["igashop"]


def test_ingest_tick_skips_when_schedule_not_due(cli_env, session):
    future = datetime.now(timezone.utc) + timedelta(hours=6)
    session.add_all(
        [
            SourceSchedule(
                source_id="aldi",
                next_attempt_at=future,
                consecutive_successes=0,
                consecutive_failures=0,
                cooldown_level=0,
                runs_attempted=0,
                runs_succeeded=0,
                runs_blocked=0,
            ),
            SourceSchedule(
                source_id="coles",
                cooldown_until=future,
                next_attempt_at=future,
                consecutive_successes=0,
                consecutive_failures=1,
                cooldown_level=1,
                runs_attempted=1,
                runs_succeeded=0,
                runs_blocked=1,
            ),
        ]
    )
    session.commit()

    # Interval source: future next_attempt_at skips without any HTTP/client setup.
    aldi = cli_env.invoke(app, ["ingest", "tick", "--source", "aldi", "--json"])
    assert aldi.exit_code == 0, aldi.output
    payload = json.loads(aldi.output)
    assert payload[0]["action"] == "skipped"
    assert payload[0]["message"] == "next attempt not due"

    # Coles uses manual scheduling (GraphQL catalogue/price crons), so tick
    # skips it without consuming the legacy adaptive schedule state.
    coles = cli_env.invoke(app, ["ingest", "tick", "--source", "coles", "--json"])
    assert coles.exit_code == 0, coles.output
    payload = json.loads(coles.output)
    assert payload[0]["action"] == "skipped"
    assert payload[0]["message"] == "manual schedule"

    bad = cli_env.invoke(app, ["ingest", "tick", "--source", "unknown"])
    assert bad.exit_code == 2


def test_mappings_export_and_import_cli(cli_env, session, session_factory, tmp_path):
    assert cli_env.invoke(app, ["seed", "load"]).exit_code == 0
    add_offer(
        session,
        retailer_id="aldi",
        external_sku="000000000000380117",
        name="Kensington Pride Mango Each",
        item_slug=None,
        price_cents=199,
        pack_quantity=1,
        pack_unit="each",
        size_text="1 Each",
        product_url="https://www.aldi.com.au/product/kensington-pride-mango-each-000000000000380117",
    )
    added = cli_env.invoke(
        app,
        [
            "match",
            "add",
            "--item",
            "mangoes",
            "--retailer",
            "aldi",
            "--sku",
            "000000000000380117",
            "--base-quantity",
            "1",
            "--base-unit",
            "each",
            "--notes",
            "one mango",
        ],
    )
    assert added.exit_code == 0, added.output

    output = tmp_path / "mappings.yml"
    exported = cli_env.invoke(app, ["mappings", "export", "--output", str(output)])
    assert exported.exit_code == 0, exported.output
    assert "Exported 1 active mappings" in exported.output
    assert "000000000000380117" in output.read_text()

    imported = cli_env.invoke(
        app, ["mappings", "import", str(output), "--json"]
    )
    assert imported.exit_code == 0, imported.output
    payload = json.loads(imported.output)
    assert payload["total"] == 1
    assert payload["created"] == 0
    assert payload["updated"] == 1

    missing = cli_env.invoke(app, ["mappings", "import", str(tmp_path / "nope.yml")])
    assert missing.exit_code == 1
    assert "not found" in missing.output


def test_seed_load_and_sources_status(cli_env, session):
    result = cli_env.invoke(app, ["seed", "load"])
    assert result.exit_code == 0, result.output
    assert "Seeded 24 items" in result.output

    result = cli_env.invoke(app, ["sources", "status", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == []


def test_match_add_list_and_prices_show(cli_env, session_factory):
    assert cli_env.invoke(app, ["seed", "load"]).exit_code == 0
    with session_factory() as session:
        add_offer(
            session,
            retailer_id="coles",
            external_sku="409499",
            name="Kensington Pride Mangoes Medium",
            item_slug=None,
            price_cents=250,
            pack_quantity=1,
            pack_unit="each",
            product_url="https://www.coles.com.au/product/mangoes-409499",
        )

    added = cli_env.invoke(
        app,
        [
            "match",
            "add",
            "--item",
            "mangoes",
            "--retailer",
            "coles",
            "--sku",
            "409499",
            "--base-quantity",
            "1",
            "--base-unit",
            "each",
        ],
    )
    assert added.exit_code == 0, added.output
    assert "Match saved" in added.output

    listed = cli_env.invoke(app, ["match", "list", "--item", "mangoes"])
    assert listed.exit_code == 0, listed.output
    assert "coles/409499" in listed.output

    shown = cli_env.invoke(app, ["prices", "show", "mangoes"])
    assert shown.exit_code == 0, shown.output
    assert "$2.50" in shown.output
    assert "Coles" in shown.output

    bad_unit = cli_env.invoke(
        app,
        [
            "match",
            "add",
            "--item",
            "mangoes",
            "--retailer",
            "coles",
            "--sku",
            "409499",
            "--base-quantity",
            "1",
            "--base-unit",
            "kg",
        ],
    )
    assert bad_unit.exit_code != 0
    assert "base unit" in bad_unit.output

    missing = cli_env.invoke(app, ["prices", "show", "not-a-thing"])
    assert missing.exit_code != 0


def test_groups_rebuild_list_and_show_cli(cli_env, session):
    add_offer(
        session,
        retailer_id="aldi",
        external_sku="yog-1kg",
        name="Greek Style Natural Yogurt 1kg",
        price_cents=500,
        pack_quantity=1,
        pack_unit="kg",
        category_path="Dairy, Eggs & Fridge > Yogurt",
    )
    add_offer(
        session,
        retailer_id="coles",
        external_sku="yog-500g",
        name="Greek Style Thick & Creamy Natural Yogurt 500g",
        price_cents=300,
        pack_quantity=500,
        pack_unit="g",
        category_path="Dairy, Eggs & Fridge > Yogurt",
    )
    rebuilt = cli_env.invoke(app, ["groups", "rebuild"])
    assert rebuilt.exit_code == 0, rebuilt.output
    assert "Groups rebuilt" in rebuilt.output

    listed = cli_env.invoke(app, ["groups", "list", "--q", "greek", "--json"])
    assert listed.exit_code == 0, listed.output
    rows = json.loads(listed.output)
    assert rows[0]["slug"] == "greek-yoghurt"
    assert rows[0]["comparable"] is True
    assert rows[0]["cheapest"]["price_cents"] == 500

    shown = cli_env.invoke(app, ["groups", "show", "greek-yoghurt", "--json"])
    assert shown.exit_code == 0, shown.output
    payload = json.loads(shown.output)
    assert payload["group"]["slug"] == "greek-yoghurt"
    assert len(payload["offers"]) == 2
    assert payload["similar"] == []

    missing = cli_env.invoke(app, ["groups", "show", "not-a-group"])
    assert missing.exit_code != 0


def test_groups_audit_assign_and_unassign_cli(cli_env, session):
    add_offer(
        session,
        retailer_id="aldi",
        external_sku="audit-a",
        name="Greek Style Natural Yogurt 1kg",
        price_cents=500,
        pack_quantity=1,
        pack_unit="kg",
        category_path="Dairy, Eggs & Fridge > Yogurt",
    )
    add_offer(
        session,
        retailer_id="coles",
        external_sku="audit-b",
        name="Greek Style Natural Yogurt 500g",
        price_cents=300,
        pack_quantity=500,
        pack_unit="g",
        category_path="Dairy, Eggs & Fridge > Yogurt",
    )
    assert cli_env.invoke(app, ["groups", "rebuild"]).exit_code == 0
    audit = cli_env.invoke(app, ["groups", "audit", "--json"])
    assert audit.exit_code == 0, audit.output
    report = json.loads(audit.output)
    assert report["listed_groups"] >= 1
    assert report["grouped_products"] == 2

    assigned = cli_env.invoke(
        app,
        [
            "groups",
            "assign",
            "--sku",
            "coles_audit-b",
            "--group",
            "greek-yoghurt",
            "--notes",
            "manual confirm",
        ],
    )
    assert assigned.exit_code == 0, assigned.output
    unassigned = cli_env.invoke(
        app, ["groups", "unassign", "--sku", "coles_audit-b"]
    )
    assert unassigned.exit_code == 0, unassigned.output
    audit2 = cli_env.invoke(app, ["groups", "audit", "--json"])
    assert json.loads(audit2.output)["excluded_products"] == 1


def test_coles_graphql_outcome_records_cooldown_and_success(session_factory):
    from cheapchop.cli import (
        _coles_graphql_cooldown_until,
        _record_coles_graphql_outcome,
    )
    from cheapchop.ingestion.runner import RunReport

    _record_coles_graphql_outcome(
        session_factory, report=None, error_message="challenge page"
    )
    assert _coles_graphql_cooldown_until(session_factory) is not None
    with session_factory() as session:
        schedule = session.get(SourceSchedule, "coles")
        assert schedule.cooldown_level == 1
        assert schedule.last_outcome == "blocked"
        assert schedule.runs_blocked == 1
        assert schedule.last_error == "challenge page"

    success = RunReport(
        run_id=None,
        source_id="coles",
        status="succeeded",
        request_count=1,
        raw_document_count=1,
        offer_count=1,
        error_count=0,
    )
    _record_coles_graphql_outcome(session_factory, report=success)
    assert _coles_graphql_cooldown_until(session_factory) is None
    with session_factory() as session:
        schedule = session.get(SourceSchedule, "coles")
        assert schedule.last_outcome == "succeeded"
        assert schedule.cooldown_until is None
        assert schedule.runs_succeeded == 1
        assert schedule.runs_attempted == 2

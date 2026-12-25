from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from cheapchop.cli import app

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
    for word in ("db", "seed", "ingest", "match", "prices", "sources", "serve"):
        assert word in result.output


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

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
import yaml
from typer.testing import CliRunner

from cheapchop import cli as cli_module
from cheapchop.adapters.woolworths import WoolworthsAdapter
from cheapchop.cli import (
    _build_service,
    _is_woolworths_auth_failure,
    _load_woolworths_token,
    _record_manifest_source_outcome,
    app,
)
from cheapchop.ingestion.runner import RunReport
from cheapchop.ingestion.woolworths import (
    WOOLWORTHS_RUNTIME_FILENAME,
    WoolworthsRuntimeConfig,
    save_woolworths_runtime,
)
from cheapchop.models import SourceSchedule
from cheapchop.settings import Settings

from .conftest import TEST_DATABASE_URL
from .helpers import add_offer

runner = CliRunner()


def _report(**overrides) -> RunReport:
    payload = {
        "run_id": uuid4(),
        "source_id": "woolworths",
        "status": "succeeded",
        "request_count": 2,
        "raw_document_count": 2,
        "offer_count": 3,
        "error_count": 0,
    }
    payload.update(overrides)
    return RunReport(**payload)


class FakeWoolworthsAdapter:
    base_url = "https://browse.woolworths.com.au"
    storefront_access_token = "tok"
    catalogue_complete = True


class FakeService:
    def __init__(self, reports, reconcile_result=(1, 0), session_factory=None):
        self.adapters = {"woolworths": FakeWoolworthsAdapter()}
        self.reports = list(reports)
        self.reconcile_result = reconcile_result
        self.run_calls = []
        self.run_dry_flags = []
        self.reconcile_calls = []
        if session_factory is not None:
            from cheapchop.models import IngestionRun

            with session_factory() as session:
                for report in self.reports:
                    if report.run_id is not None:
                        session.add(
                            IngestionRun(
                                id=report.run_id,
                                source_id=report.source_id,
                                adapter_version="test",
                                parser_version=1,
                                source_type="retailer_api",
                                status=report.status,
                            )
                        )
                        session.flush()
                session.commit()

    def run_source(self, source_id, *, dry_run=False):
        self.run_calls.append(source_id)
        self.run_dry_flags.append(dry_run)
        return self.reports.pop(0)

    def reconcile_catalogue_absence(self, source_id, retailer_id, run_id):
        self.reconcile_calls.append((source_id, retailer_id, run_id))
        return self.reconcile_result


@pytest.fixture
def woolworths_env(monkeypatch, tmp_path, session_factory):
    monkeypatch.setenv("CHEAPCHOP_DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("CHEAPCHOP_RAW_DATA_DIR", str(tmp_path / "raw"))
    monkeypatch.setenv("CHEAPCHOP_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("CHEAPCHOP_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(cli_module, "_session_factory", lambda settings: session_factory)
    return runner


def _patch_service(monkeypatch, service):
    monkeypatch.setattr(cli_module, "_build_service", lambda settings, factory: service)


def _expected_config_dir(tmp_path):
    config_dir = tmp_path / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "sources.yml").write_text(
        yaml.safe_dump(
            {
                "sources": {
                    "woolworths": {
                        "adapter": "woolworths",
                        "enabled": True,
                        "stale_after_minutes": 1080,
                        "config": {
                            "base_url": "https://browse.woolworths.com.au",
                            "api_version": "2026-01",
                            "storefront_access_token": "cfg-token",
                            "state": "NSW",
                            "page_size": 250,
                            "max_pages": 200,
                        },
                    }
                }
            }
        )
    )
    return config_dir


def test_checked_in_woolworths_config():
    data = yaml.safe_load(Path("config/sources.yml").read_text())
    entry = data["sources"]["woolworths"]

    assert entry["enabled"] is True
    assert entry["adapter"] == "woolworths"
    assert entry["stale_after_minutes"] == 1080
    assert entry["schedule"] == {"mode": "manual"}
    config = entry["config"]
    assert config["base_url"] == "https://browse.woolworths.com.au"
    assert config["api_version"] == "2026-01"
    assert config["state"] == "NSW"
    assert config["page_size"] == 250
    assert config["max_pages"] >= 69
    assert config["store_context"] == "network_default"
    assert config["enable_search"] is False
    assert config["storefront_access_token"]


def test_build_service_registers_woolworths_adapter(tmp_path):
    settings = Settings(
        config_dir=tmp_path / "config",
        state_dir=tmp_path / "state",
        raw_data_dir=tmp_path / "raw",
    )
    _expected_config_dir(tmp_path)

    service = _build_service(settings, session_factory=None)

    adapter = service.adapters["woolworths"]
    assert isinstance(adapter, WoolworthsAdapter)
    assert adapter.storefront_access_token == "cfg-token"
    assert adapter.state == "NSW"
    assert adapter.stale_after_minutes == 1080
    assert "woolworths" not in service.session_clients

    save_woolworths_runtime(
        settings.state_dir / WOOLWORTHS_RUNTIME_FILENAME,
        WoolworthsRuntimeConfig("runtime-token"),
    )
    rebuilt = _build_service(settings, session_factory=None)
    assert rebuilt.adapters["woolworths"].storefront_access_token == "runtime-token"


def test_record_manifest_source_outcome_records_woolworths_schedule(session_factory):
    failed = _report(run_id=None, status="failed", offer_count=0, errors=["page failed"])
    _record_manifest_source_outcome(
        session_factory, source_id="woolworths", report=failed
    )
    with session_factory() as session:
        schedule = session.get(SourceSchedule, "woolworths")
        assert schedule.last_outcome == "failed"
        assert schedule.consecutive_failures == 1
        assert schedule.runs_attempted == 1
        assert schedule.cooldown_until is not None
        assert schedule.last_error == "page failed"

    success = _report(run_id=None)
    _record_manifest_source_outcome(
        session_factory, source_id="woolworths", report=success
    )
    with session_factory() as session:
        schedule = session.get(SourceSchedule, "woolworths")
        assert schedule.last_outcome == "succeeded"
        assert schedule.consecutive_failures == 0
        assert schedule.runs_succeeded == 1
        assert schedule.cooldown_until is None


def test_load_woolworths_token_prefers_runtime_cache(tmp_path):
    settings = Settings(
        config_dir=tmp_path / "config",
        state_dir=tmp_path / "state",
        raw_data_dir=tmp_path / "raw",
    )
    config = {"storefront_access_token": "cfg"}

    assert _load_woolworths_token(settings, config) == "cfg"

    runtime_path = settings.state_dir / WOOLWORTHS_RUNTIME_FILENAME
    save_woolworths_runtime(runtime_path, WoolworthsRuntimeConfig("cached"))
    assert _load_woolworths_token(settings, config) == "cached"

    runtime_path.write_text("{broken")
    assert _load_woolworths_token(settings, config) == "cfg"


def test_woolworths_auth_failure_detection():
    assert _is_woolworths_auth_failure(
        _report(status="failed", errors=["woolworths:catalogue:page=1: HTTP 401"])
    )
    assert _is_woolworths_auth_failure(
        _report(status="failed", errors=["HTTP 403"])
    )
    assert _is_woolworths_auth_failure(
        _report(status="failed", errors=["Woolworths GraphQL error: Invalid API key"])
    )
    assert _is_woolworths_auth_failure(
        _report(status="failed", errors=["Unauthorized"])
    )
    assert not _is_woolworths_auth_failure(
        _report(status="failed", errors=["HTTP 500"])
    )
    assert not _is_woolworths_auth_failure(_report())


def test_ingest_woolworths_cli_success_reconciles_and_records(
    woolworths_env, monkeypatch, session_factory, tmp_path
):
    _expected_config_dir(tmp_path)
    service = FakeService([_report()], reconcile_result=(1, 0), session_factory=session_factory)
    _patch_service(monkeypatch, service)

    result = woolworths_env.invoke(app, ["ingest", "woolworths"])

    assert result.exit_code == 0, result.output
    assert "woolworths: succeeded" in result.output
    assert "Catalogue absence check: 1 mark missing, 0 withdrawn." in result.output
    assert service.run_calls == ["woolworths"]
    assert service.reconcile_calls == [
        ("woolworths", "woolworths", service.reconcile_calls[0][2])
    ]
    with session_factory() as session:
        schedule = session.get(SourceSchedule, "woolworths")
        assert schedule.last_outcome == "succeeded"
        assert schedule.runs_succeeded == 1


def test_ingest_woolworths_cli_skips_reconcile_when_incomplete_or_failed(
    woolworths_env, monkeypatch, session_factory, tmp_path
):
    _expected_config_dir(tmp_path)
    adapter = FakeWoolworthsAdapter()
    adapter.catalogue_complete = False
    service = FakeService([_report()], session_factory=session_factory)
    service.adapters["woolworths"] = adapter
    _patch_service(monkeypatch, service)

    result = woolworths_env.invoke(app, ["ingest", "woolworths"])

    assert result.exit_code == 0, result.output
    assert service.reconcile_calls == []

    failed_service = FakeService(
        [_report(status="failed", offer_count=0, errors=["woolworths:catalogue:page=1: HTTP 500"])],
        session_factory=session_factory,
    )
    _patch_service(monkeypatch, failed_service)
    result = woolworths_env.invoke(app, ["ingest", "woolworths"])

    assert result.exit_code == 1
    assert failed_service.reconcile_calls == []
    with session_factory() as session:
        schedule = session.get(SourceSchedule, "woolworths")
        assert schedule.last_outcome == "failed"


def test_ingest_woolworths_cli_skips_reconcile_on_empty_or_tiny_catalogue(
    woolworths_env, monkeypatch, session_factory, tmp_path
):
    _expected_config_dir(tmp_path)
    with session_factory() as session:
        for index in range(4):
            add_offer(
                session,
                retailer_id="woolworths",
                external_sku=f"sku-{index}",
                name=f"Product {index}",
                price_cents=100 + index,
                pack_quantity=1,
                pack_unit="each",
            )
        session.commit()
    service = FakeService([_report(offer_count=1)], session_factory=session_factory)
    _patch_service(monkeypatch, service)

    result = woolworths_env.invoke(app, ["ingest", "woolworths"])

    assert result.exit_code == 0, result.output
    assert "Skipping Woolworths absence reconciliation" in result.output
    assert service.reconcile_calls == []

    empty_service = FakeService([_report(offer_count=0)], session_factory=session_factory)
    _patch_service(monkeypatch, empty_service)
    result = woolworths_env.invoke(app, ["ingest", "woolworths"])
    assert result.exit_code == 0, result.output
    assert empty_service.reconcile_calls == []


def test_ingest_woolworths_cli_dry_run_no_schedule_no_reconcile(
    woolworths_env, monkeypatch, session_factory, tmp_path
):
    _expected_config_dir(tmp_path)
    service = FakeService([_report()], session_factory=session_factory)
    _patch_service(monkeypatch, service)

    result = woolworths_env.invoke(app, ["ingest", "woolworths", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert service.run_calls == ["woolworths"]
    assert service.run_dry_flags == [True]
    assert service.reconcile_calls == []
    with session_factory() as session:
        assert session.get(SourceSchedule, "woolworths") is None


def test_ingest_woolworths_cli_dry_run_real_service_persists_nothing(
    woolworths_env, monkeypatch, session_factory, tmp_path
):
    from cheapchop.ingestion.runner import IngestionService
    from cheapchop.models import (
        IngestionRun,
        RawDocument,
        RetailerSku,
        SourceHealth,
        SourceSchedule,
    )

    _expected_config_dir(tmp_path)
    fixtures = Path(__file__).resolve().parent / "fixtures" / "woolworths"
    page1 = json.loads((fixtures / "catalogue_page1.json").read_text())
    page2 = json.loads((fixtures / "catalogue_page2.json").read_text())
    calls = []

    def handler(request):
        calls.append(str(request.url))
        from urllib.parse import parse_qs, urlparse

        query = parse_qs(urlparse(str(request.url)).query)["query"][0]
        body = page2 if "after:" in query else page1
        return httpx.Response(
            200,
            text=json.dumps(body),
            headers={"content-type": "application/json"},
        )

    settings = Settings(
        raw_data_dir=tmp_path / "raw",
        fetch_min_delay_seconds=0,
        fetch_max_retries=0,
    )
    service = IngestionService(
        session_factory,
        settings=settings,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    adapter = WoolworthsAdapter(
        config={
            "base_url": "https://browse.woolworths.com.au",
            "api_version": "2026-01",
            "storefront_access_token": "cfg-token",
            "state": "NSW",
            "page_size": 250,
            "max_pages": 5,
        }
    )
    service.register(adapter, config={"store_context": "network_default"})
    _patch_service(monkeypatch, service)

    result = woolworths_env.invoke(app, ["ingest", "woolworths", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert "woolworths: succeeded (dry run)" in result.output
    assert len(calls) == 2
    assert adapter.catalogue_complete is True
    with session_factory() as session:
        for model in (IngestionRun, RawDocument, RetailerSku, SourceHealth, SourceSchedule):
            assert session.query(model).count() == 0, model.__name__


def test_ingest_woolworths_cli_force_reconcile_overrides_small_result_guard(
    woolworths_env, monkeypatch, session_factory, tmp_path
):
    _expected_config_dir(tmp_path)
    with session_factory() as session:
        for index in range(4):
            add_offer(
                session,
                retailer_id="woolworths",
                external_sku=f"sku-{index}",
                name=f"Product {index}",
                price_cents=100 + index,
                pack_quantity=1,
                pack_unit="each",
            )
        session.commit()
    service = FakeService([_report(offer_count=1)], session_factory=session_factory)
    _patch_service(monkeypatch, service)

    result = woolworths_env.invoke(app, ["ingest", "woolworths", "--force-reconcile"])

    assert result.exit_code == 0, result.output
    assert "Skipping Woolworths absence reconciliation" not in result.output
    assert len(service.reconcile_calls) == 1

    empty_service = FakeService([_report(offer_count=0)], session_factory=session_factory)
    _patch_service(monkeypatch, empty_service)
    result = woolworths_env.invoke(app, ["ingest", "woolworths", "--force-reconcile"])
    assert result.exit_code == 0, result.output
    assert "Skipping Woolworths absence reconciliation" in result.output
    assert empty_service.reconcile_calls == []


def test_ingest_woolworths_cli_refreshes_token_on_auth_failure(
    woolworths_env, monkeypatch, session_factory, tmp_path
):
    _expected_config_dir(tmp_path)
    service = FakeService(
        [
            _report(status="failed", errors=["woolworths:catalogue:page=1: HTTP 401"]),
            _report(),
        ],
        reconcile_result=(0, 0),
        session_factory=session_factory,
    )
    _patch_service(monkeypatch, service)
    refresh_calls = []

    def fake_refresh(**kwargs):
        refresh_calls.append(kwargs)
        return WoolworthsRuntimeConfig("newtok")

    monkeypatch.setattr(cli_module, "refresh_woolworths_runtime", fake_refresh)

    result = woolworths_env.invoke(app, ["ingest", "woolworths"])

    assert result.exit_code == 0, result.output
    assert len(refresh_calls) == 1
    assert refresh_calls[0]["runtime_path"] == tmp_path / "state" / WOOLWORTHS_RUNTIME_FILENAME
    assert refresh_calls[0].get("persist") is True
    assert service.run_calls == ["woolworths", "woolworths"]
    assert service.run_dry_flags == [False, False]
    assert service.adapters["woolworths"].storefront_access_token == "newtok"

    failed_refresh_service = FakeService(
        [_report(status="failed", errors=["HTTP 403"])],
        session_factory=session_factory,
    )
    _patch_service(monkeypatch, failed_refresh_service)

    def failing_refresh(**kwargs):
        from cheapchop.ingestion.adapters.base import ParseError

        raise ParseError("Woolworths homepage refresh returned HTTP 429")

    monkeypatch.setattr(cli_module, "refresh_woolworths_runtime", failing_refresh)
    result = woolworths_env.invoke(app, ["ingest", "woolworths"])
    assert result.exit_code == 1
    assert "token refresh failed" in result.output


def test_ingest_woolworths_cli_dry_run_refresh_does_not_persist_token(
    woolworths_env, monkeypatch, session_factory, tmp_path
):
    _expected_config_dir(tmp_path)
    service = FakeService(
        [
            _report(status="failed", errors=["woolworths:catalogue:page=1: HTTP 401"]),
            _report(),
        ],
        reconcile_result=(0, 0),
        session_factory=session_factory,
    )
    _patch_service(monkeypatch, service)
    refresh_calls = []

    def fake_refresh(**kwargs):
        refresh_calls.append(kwargs)
        return WoolworthsRuntimeConfig("newtok")

    monkeypatch.setattr(cli_module, "refresh_woolworths_runtime", fake_refresh)

    result = woolworths_env.invoke(app, ["ingest", "woolworths", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert len(refresh_calls) == 1
    assert refresh_calls[0].get("persist") is False
    assert service.run_dry_flags == [True, True]
    with session_factory() as session:
        assert session.get(SourceSchedule, "woolworths") is None


def test_ingest_woolworths_cli_records_retry_exception(
    woolworths_env, monkeypatch, session_factory, tmp_path
):
    _expected_config_dir(tmp_path)

    class RetryRaisesService(FakeService):
        def run_source(self, source_id, *, dry_run=False):
            self.run_calls.append(source_id)
            self.run_dry_flags.append(dry_run)
            if len(self.run_calls) == 1:
                return self.reports.pop(0)
            raise RuntimeError("retry boom")

    service = RetryRaisesService(
        [_report(status="failed", errors=["woolworths:catalogue:page=1: HTTP 401"])],
        session_factory=session_factory,
    )
    _patch_service(monkeypatch, service)
    monkeypatch.setattr(
        cli_module,
        "refresh_woolworths_runtime",
        lambda **kwargs: WoolworthsRuntimeConfig("newtok"),
    )

    result = woolworths_env.invoke(app, ["ingest", "woolworths"])

    assert result.exit_code == 1
    assert service.run_calls == ["woolworths", "woolworths"]
    with session_factory() as session:
        schedule = session.get(SourceSchedule, "woolworths")
        assert schedule is not None
        assert schedule.last_outcome in ("failed", "blocked")
        assert "RuntimeError: retry boom" in (schedule.last_error or "")


def test_ingest_woolworths_cli_records_token_refresh_oserror(
    woolworths_env, monkeypatch, session_factory, tmp_path
):
    _expected_config_dir(tmp_path)
    service = FakeService(
        [_report(status="failed", errors=["woolworths:catalogue:page=1: HTTP 401"])],
        session_factory=session_factory,
    )
    _patch_service(monkeypatch, service)

    def failing_refresh(**kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(cli_module, "refresh_woolworths_runtime", failing_refresh)

    result = woolworths_env.invoke(app, ["ingest", "woolworths"])

    assert result.exit_code == 1
    assert "token refresh failed" in result.output
    with session_factory() as session:
        schedule = session.get(SourceSchedule, "woolworths")
        assert schedule is not None
        assert schedule.last_outcome == "failed" or schedule.last_outcome == "blocked"
        assert "disk full" in (schedule.last_error or "")


def test_ingest_woolworths_cli_respects_cooldown(
    woolworths_env, monkeypatch, session_factory, tmp_path
):
    _expected_config_dir(tmp_path)
    future = datetime.now(timezone.utc) + timedelta(hours=4)
    with session_factory() as session:
        session.add(
            SourceSchedule(
                source_id="woolworths",
                cooldown_until=future,
                next_attempt_at=future,
                consecutive_successes=0,
                consecutive_failures=1,
                cooldown_level=1,
                runs_attempted=1,
                runs_succeeded=0,
                runs_blocked=1,
            )
        )
        session.commit()
    built = []

    def fake_build(settings, factory):
        built.append(True)
        raise AssertionError("should not build service while cooling down")

    monkeypatch.setattr(cli_module, "_build_service", fake_build)

    result = woolworths_env.invoke(app, ["ingest", "woolworths"])

    assert result.exit_code == 0, result.output
    assert "cooling down until" in result.output
    assert built == []

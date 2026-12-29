from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from cheapchop.ingestion.adapters.base import RawResponse
from cheapchop.ingestion.coles_session import SessionFetchResult
from cheapchop.ingestion.runner import IngestionService
from cheapchop.ingestion.scheduler import IngestionScheduler
from cheapchop.ingestion.schemas import FetchRequest
from cheapchop.models import RawDocument, SourceHealth, SourceSchedule
from cheapchop.settings import Settings

from .fakes import FakeAdapter, coles_offer, make_http_client
from .helpers import ensure_default_location

START = datetime(2026, 12, 26, 0, 0, tzinfo=timezone.utc)


def make_settings(tmp_path):
    return Settings(
        raw_data_dir=tmp_path / "raw",
        fetch_min_delay_seconds=0,
        fetch_max_retries=0,
        config_dir=tmp_path / "config",
    )


def make_raw_response(
    request: FetchRequest,
    *,
    status_code: int = 200,
    body: bytes = b"<html>ok</html>",
) -> RawResponse:
    return RawResponse(
        request=request,
        url=request.url,
        status_code=status_code,
        content_type="text/html",
        body=body,
        fetched_at=START,
    )


class FakeSessionClient:
    def __init__(self, results: dict[str, SessionFetchResult] | None = None):
        self.results = results or {}
        self.begin_run_calls = 0
        self.fetch_calls = 0
        self.fetched_requests: list[FetchRequest] = []

    def begin_run(self) -> None:
        self.begin_run_calls += 1

    def fetch(self, request: FetchRequest) -> SessionFetchResult:
        self.fetch_calls += 1
        self.fetched_requests.append(request)
        if request.key in self.results:
            return self.results[request.key]
        return SessionFetchResult(response=make_raw_response(request))


class FakeClock:
    def __init__(self, now: datetime = START):
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs) -> datetime:
        self.now = self.now + timedelta(**kwargs)
        return self.now


def adaptive_policy() -> dict:
    return {
        "mode": "adaptive",
        "discovery_interval_minutes": 720,
        "product_refresh_after_minutes": 1440,
        "min_spacing_minutes": 60,
        "cooldown_minutes": [240, 720, 1440, 2880],
        "failure_backoff_minutes": [15, 30, 60, 120, 360],
        "jitter_ratio": 0,
    }


def seed_default_location(session_factory):
    with session_factory() as session:
        ensure_default_location(session, "coles")
        session.commit()


def test_session_client_fetch_seam_used_for_source(session_factory, tmp_path):
    seed_default_location(session_factory)
    adapter = FakeAdapter(payloads={"specials": [coles_offer(750)]})
    fake = FakeSessionClient()
    service = IngestionService(
        session_factory,
        settings=make_settings(tmp_path),
        session_clients={"fake": fake},
    )
    service.register(adapter)

    report = service.run_source("fake")

    assert report.status == "succeeded"
    assert report.offer_count == 1
    assert fake.begin_run_calls == 1
    assert fake.fetch_calls == 1
    assert fake.fetched_requests[0].key == "specials"


def test_injected_http_client_bypasses_session_client(session_factory, tmp_path):
    seed_default_location(session_factory)
    adapter = FakeAdapter(payloads={"specials": [coles_offer(750)]})
    fake = FakeSessionClient()
    service = IngestionService(
        session_factory,
        settings=make_settings(tmp_path),
        http_client=make_http_client(),
        session_clients={"fake": fake},
    )
    service.register(adapter)

    report = service.run_source("fake")

    assert report.status == "succeeded"
    assert report.offer_count == 1
    assert fake.begin_run_calls == 0
    assert fake.fetch_calls == 0


def test_challenge_result_records_blocked_with_note(session_factory, tmp_path):
    seed_default_location(session_factory)
    adapter = FakeAdapter(blocked={"specials"})
    request = FetchRequest(
        key="specials", url="https://example.test/specials", kind="specials"
    )
    challenge_response = make_raw_response(
        request, status_code=403, body=b"<html>_Incapsula_Resource</html>"
    )
    fake = FakeSessionClient(
        results={
            "specials": SessionFetchResult(
                response=challenge_response,
                blocked_hint=True,
                note="challenge not cleared: BootstrapError: chrome missing",
            )
        }
    )
    service = IngestionService(
        session_factory,
        settings=make_settings(tmp_path),
        session_clients={"fake": fake},
    )
    service.register(adapter)

    report = service.run_source("fake")

    assert report.status == "failed"
    assert report.blocked is True
    assert any("chrome missing" in error for error in report.errors)
    with session_factory() as session:
        raw = session.scalars(select(RawDocument)).one()
        assert raw.parse_status == "blocked"
        health = session.get(SourceHealth, ("fake", "coles"))
        assert health is not None
        assert health.last_status == "failed"


def test_blocked_hint_stops_remaining_requests(session_factory, tmp_path):
    seed_default_location(session_factory)
    req1 = FetchRequest(
        key="specials", url="https://example.test/specials", kind="specials"
    )
    req2 = FetchRequest(
        key="more", url="https://example.test/more", kind="specials"
    )
    adapter = FakeAdapter(
        requests=[req1, req2],
        blocked={"specials"},
        include_product_refresh=False,
    )
    challenge_response = make_raw_response(req1, status_code=403)
    fake = FakeSessionClient(
        results={
            "specials": SessionFetchResult(
                response=challenge_response, blocked_hint=True
            )
        }
    )
    service = IngestionService(
        session_factory,
        settings=make_settings(tmp_path),
        session_clients={"fake": fake},
    )
    service.register(adapter)

    report = service.run_source("fake")

    assert report.request_count == 1
    assert fake.fetch_calls == 1
    assert [request.key for request in fake.fetched_requests] == ["specials"]
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(RawDocument)) == 1


def test_mid_run_block_stops_before_follow_up_requests(session_factory, tmp_path):
    seed_default_location(session_factory)
    req1 = FetchRequest(
        key="specials", url="https://example.test/specials", kind="specials"
    )
    req2 = FetchRequest(
        key="second", url="https://example.test/second", kind="specials"
    )
    follow_up = FetchRequest(
        key="followup", url="https://example.test/followup", kind="specials"
    )
    adapter = FakeAdapter(
        requests=[req1, req2],
        blocked={"second"},
        include_product_refresh=False,
    )
    adapter.follow_up_requests = (
        lambda response, request: [follow_up] if request.key == "specials" else []
    )
    fake = FakeSessionClient(
        results={
            "second": SessionFetchResult(
                response=make_raw_response(
                    req2, status_code=403, body=b"<html>_Incapsula_Resource</html>"
                ),
                blocked_hint=True,
                note="challenge not cleared: BootstrapError: chrome missing",
            )
        }
    )
    service = IngestionService(
        session_factory,
        settings=make_settings(tmp_path),
        session_clients={"fake": fake},
    )
    service.register(adapter)

    report = service.run_source("fake")

    assert report.request_count == 2
    assert report.blocked is True
    assert fake.fetch_calls == 2
    assert [request.key for request in fake.fetched_requests] == ["specials", "second"]
    assert "followup" not in [request.key for request in fake.fetched_requests]


def test_session_blocked_reaches_scheduler_cooldown(session_factory, tmp_path):
    clock = FakeClock()
    seed_default_location(session_factory)
    adapter = FakeAdapter(
        requests=[
            FetchRequest(
                key="specials", url="https://example.test/specials", kind="specials"
            )
        ],
        blocked={"specials"},
    )
    request = adapter.requests[0]
    fake = FakeSessionClient(
        results={
            "specials": SessionFetchResult(
                response=make_raw_response(request, status_code=403),
                blocked_hint=True,
                note="challenge not cleared: BootstrapError: chrome missing",
            )
        }
    )
    service = IngestionService(
        session_factory,
        settings=make_settings(tmp_path),
        session_clients={"fake": fake},
        clock=clock,
    )
    service.register(adapter, config={})
    scheduler = IngestionScheduler(
        session_factory,
        service,
        {"fake": adaptive_policy()},
        clock=clock,
        rng=random.Random(1),
    )

    first = scheduler.tick_source("fake")
    assert first.action == "ran"
    assert first.report is not None
    assert first.report.status == "failed"
    assert first.report.blocked is True
    assert first.cooldown_level == 1
    assert first.cooldown_until == START + timedelta(hours=4)
    assert first.next_attempt_at == START + timedelta(hours=4)
    with session_factory() as session:
        schedule = session.get(SourceSchedule, "fake")
        assert schedule.runs_attempted == 1
        assert schedule.runs_blocked == 1
        assert schedule.last_outcome == "blocked"
        assert schedule.cooldown_level == 1
        assert schedule.cooldown_until == START + timedelta(hours=4)

    clock.advance(hours=1)
    second = scheduler.tick_source("fake")
    assert second.action == "skipped"
    assert second.message == "cooldown active"
    assert fake.begin_run_calls == 1
    assert fake.fetch_calls == 1


def test_blocked_hint_wins_over_body_parse_error(session_factory, tmp_path):
    seed_default_location(session_factory)
    adapter = FakeAdapter(
        errors={"prices": "Coles GraphQL response is not valid JSON: JSONDecodeError"},
        include_product_refresh=False,
    )
    request = FetchRequest(
        key="prices",
        url="https://www.coles.com.au/api/graphql",
        kind="prices",
    )
    adapter.requests = [request]
    challenge = make_raw_response(
        request,
        status_code=200,
        body=b'<html><body>Request unsuccessful. Incapsula incident ID</body></html>',
    )
    fake = FakeSessionClient(
        results={
            "prices": SessionFetchResult(
                response=challenge,
                blocked_hint=True,
                note="challenge persisted after browser bootstrap",
            )
        }
    )
    service = IngestionService(
        session_factory,
        settings=make_settings(tmp_path),
        session_clients={"fake": fake},
    )
    service.register(adapter)

    report = service.run_source("fake")

    assert report.status == "failed"
    assert report.blocked is True
    assert any("challenge persisted" in error for error in report.errors)
    assert not any("not valid JSON" in error for error in report.errors)
    with session_factory() as session:
        raw = session.scalars(select(RawDocument)).one()
        assert raw.parse_status == "blocked"
        health = session.get(SourceHealth, ("fake", "coles"))
        assert health is not None and health.last_status == "failed"

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select

from cheapchop.ingestion.runner import IngestionService
from cheapchop.ingestion.scheduler import IngestionScheduler, SchedulePolicy
from cheapchop.ingestion.schemas import FetchRequest
from cheapchop.models import CurrentPrice, RetailerSku, SourceSchedule, SourceHealth
from cheapchop.settings import Settings

from .fakes import FakeAdapter, coles_offer
from .helpers import add_offer, ensure_default_location

START = datetime(2026, 12, 26, 0, 0, tzinfo=timezone.utc)
BASE = "https://www.coles.com.au"


class FakeClock:
    def __init__(self, now: datetime = START):
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs) -> datetime:
        self.now = self.now + timedelta(**kwargs)
        return self.now


class RecordingTransport:
    def __init__(self):
        self.urls: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.urls.append(str(request.url))
        return httpx.Response(200, text="<html>ok</html>", headers={"content-type": "text/html"})


def make_settings(tmp_path):
    return Settings(
        raw_data_dir=tmp_path / "raw",
        fetch_min_delay_seconds=0,
        fetch_max_retries=0,
        config_dir=tmp_path / "config",
    )


def make_service(session_factory, tmp_path, adapter, clock):
    transport = RecordingTransport()
    service = IngestionService(
        session_factory,
        settings=make_settings(tmp_path),
        http_client=httpx.Client(transport=httpx.MockTransport(transport)),
        clock=clock,
    )
    service.register(adapter, config={})
    return service, transport


def make_scheduler(session_factory, service, policies, clock, seed=1):
    return IngestionScheduler(
        session_factory,
        service,
        policies,
        clock=clock,
        rng=random.Random(seed),
    )


def seed_retailer(session_factory):
    with session_factory() as session:
        ensure_default_location(session, "coles")
        session.commit()


def seed_mapped_offers(session_factory, now, *, a_age_hours=26, b_age_hours=25):
    with session_factory() as session:
        add_offer(
            session,
            retailer_id="coles",
            external_sku="A",
            name="Mango A",
            item_slug="mangoes",
            canonical_unit="each",
            pack_quantity=1,
            pack_unit="each",
            base_quantity=1,
            base_unit="each",
            price_cents=100,
            product_url=f"{BASE}/product/a-A",
            observed_at=now - timedelta(hours=a_age_hours),
            last_checked_at=now - timedelta(hours=a_age_hours),
        )
        add_offer(
            session,
            retailer_id="coles",
            external_sku="B",
            name="Mango B",
            item_slug="mangoes",
            canonical_unit="each",
            pack_quantity=1,
            pack_unit="each",
            base_quantity=1,
            base_unit="each",
            price_cents=200,
            product_url=f"{BASE}/product/b-B",
            observed_at=now - timedelta(hours=b_age_hours),
            last_checked_at=now - timedelta(hours=b_age_hours),
        )


def product_payload(sku: str, price: int) -> dict:
    return coles_offer(
        price,
        external_sku=sku,
        name=f"Mango {sku}",
        product_url=f"{BASE}/product/{sku.lower()}-{sku}",
        store_context="network_default",
    )


def adaptive_policy(**overrides):
    payload = {
        "mode": "adaptive",
        "discovery_interval_minutes": 720,
        "product_refresh_after_minutes": 1440,
        "min_spacing_minutes": 60,
        "cooldown_minutes": [240, 720, 1440, 2880],
        "failure_backoff_minutes": [15, 30, 60, 120, 360],
        "jitter_ratio": 0,
    }
    payload.update(overrides)
    return SchedulePolicy.from_dict(payload)


def test_adaptive_discovery_refreshes_mapped_sku_and_then_rotates_legacy_products(
    session_factory, tmp_path
):
    clock = FakeClock()
    seed_mapped_offers(session_factory, clock.now, a_age_hours=26, b_age_hours=25)
    adapter = FakeAdapter(
        requests=[FetchRequest(key="specials", url=f"{BASE}/on-special", kind="specials")],
        payloads={
            "specials": [product_payload("A", 120)],
            "product:A": [product_payload("A", 121)],
            "product:B": [product_payload("B", 220)],
        },
    )
    service, transport = make_service(session_factory, tmp_path, adapter, clock)
    scheduler = make_scheduler(session_factory, service, {"fake": adaptive_policy()}, clock)

    # Due at T0: discovery wins; its offer refreshes mapped SKU A.
    first = scheduler.tick_source("fake")
    assert first.action == "ran" and first.report is not None
    assert first.request_key == "specials"
    assert first.report.status == "succeeded"
    assert first.report.offer_count == 1
    assert first.next_attempt_at == START + timedelta(minutes=60)
    assert len(transport.urls) == 1
    with session_factory() as session:
        schedule = session.get(SourceSchedule, "fake")
        assert schedule.last_discovery_success_at == START
        assert schedule.last_outcome == "succeeded"
        assert schedule.consecutive_successes == 1
        assert schedule.runs_attempted == 1 and schedule.runs_succeeded == 1
        by_sku = {s.external_sku: s for s in session.scalars(select(RetailerSku)).all()}
        current = {c.retailer_sku_id: c for c in session.scalars(select(CurrentPrice)).all()}
        assert current[by_sku["A"].id].current_price_cents == 120
        assert current[by_sku["A"].id].last_checked_at == START
        assert current[by_sku["B"].id].current_price_cents == 200

    # 30 minutes later: B is due, but minimum spacing blocks a second request.
    clock.advance(minutes=30)
    early = scheduler.tick_source("fake")
    assert early.action == "skipped"
    assert early.message == "minimum spacing active"
    assert early.next_attempt_at == START + timedelta(minutes=60)
    assert len(transport.urls) == 1

    # At +60m B is the least-recently-checked product and is refreshed.
    clock.advance(minutes=30)
    second = scheduler.tick_source("fake")
    assert second.action == "ran"
    assert second.request_key == "product:B"
    assert second.report is not None and second.report.offer_count == 1
    assert second.next_attempt_at == START + timedelta(hours=12)
    assert len(transport.urls) == 2

    # At +2h nothing is due; tick is cheap and makes zero requests.
    clock.advance(hours=1)
    idle = scheduler.tick_source("fake")
    assert idle.action == "skipped"
    assert idle.message == "no request due"
    assert idle.next_attempt_at == START + timedelta(hours=12)
    assert len(transport.urls) == 2

    # Discovery is due again at +12h.
    clock.now = START + timedelta(hours=12)
    third = scheduler.tick_source("fake")
    assert third.action == "ran"
    assert third.request_key == "specials"
    assert len(transport.urls) == 3

    with session_factory() as session:
        schedule = session.get(SourceSchedule, "fake")
        assert schedule.runs_attempted == 3 and schedule.runs_succeeded == 3
        assert schedule.last_discovery_success_at == START + timedelta(hours=12)


def test_adaptive_product_rotation_prefers_oldest_last_checked(session_factory, tmp_path):
    clock = FakeClock()
    seed_mapped_offers(session_factory, clock.now, a_age_hours=30, b_age_hours=25)
    # Prevent discovery from winning by marking it recently successful.
    with session_factory() as session:
        session.add(
            SourceSchedule(
                source_id="fake",
                last_discovery_success_at=clock.now - timedelta(minutes=5),
                consecutive_successes=0,
                consecutive_failures=0,
                cooldown_level=0,
                runs_attempted=0,
                runs_succeeded=0,
                runs_blocked=0,
            )
        )
        session.commit()
    adapter = FakeAdapter(
        requests=[FetchRequest(key="specials", url=f"{BASE}/on-special", kind="specials")],
        payloads={
            "product:A": [product_payload("A", 121)],
            "product:B": [product_payload("B", 220)],
        },
    )
    service, _transport = make_service(session_factory, tmp_path, adapter, clock)
    scheduler = make_scheduler(session_factory, service, {"fake": adaptive_policy()}, clock)

    result = scheduler.tick_source("fake")
    assert result.action == "ran"
    assert result.request_key == "product:A"  # 30h old vs B's 25h


def test_adaptive_cooldown_escalates_caps_and_steps_down_on_success(session_factory, tmp_path):
    clock = FakeClock()
    seed_retailer(session_factory)
    adapter = FakeAdapter(
        requests=[FetchRequest(key="specials", url=f"{BASE}/on-special", kind="specials")],
        blocked={"specials"},
    )
    service, transport = make_service(session_factory, tmp_path, adapter, clock)
    scheduler = make_scheduler(session_factory, service, {"fake": adaptive_policy()}, clock)

    first = scheduler.tick_source("fake")
    assert first.action == "ran" and first.report is not None
    assert first.report.status == "failed" and first.report.blocked is True
    assert first.cooldown_level == 1
    assert first.cooldown_until == START + timedelta(hours=4)
    assert first.next_attempt_at == START + timedelta(hours=4)
    assert len(transport.urls) == 1
    with session_factory() as session:
        schedule = session.get(SourceSchedule, "fake")
        assert schedule.runs_attempted == 1
        assert schedule.runs_blocked == 1
        assert schedule.runs_succeeded == 0
        assert schedule.consecutive_failures == 1
        assert schedule.last_outcome == "blocked"
        assert schedule.cooldown_decay_at == START + timedelta(hours=24)
        assert "challenge" in (schedule.last_error or "")
        health = session.get(SourceHealth, ("fake", "coles"))
        assert health is not None and health.last_status == "failed"

    clock.advance(hours=1)
    blocked_tick = scheduler.tick_source("fake")
    assert blocked_tick.action == "skipped"
    assert blocked_tick.message == "cooldown active"
    assert len(transport.urls) == 1

    expected_offsets = [
        (timedelta(hours=4), 2, timedelta(hours=12)),
        (timedelta(hours=16), 3, timedelta(hours=24)),
        (timedelta(hours=40), 4, timedelta(hours=48)),
        (timedelta(hours=88), 4, timedelta(hours=48)),
    ]
    for when, level, delay in expected_offsets:
        clock.now = START + when
        result = scheduler.tick_source("fake")
        assert result.action == "ran"
        assert result.cooldown_level == level
        assert result.cooldown_until == clock.now + delay
        assert result.next_attempt_at == clock.now + delay
    assert len(transport.urls) == 5

    # Recovery after a long clean gap steps the level down only one tier.
    clock.now = START + timedelta(hours=136)
    adapter.blocked.clear()
    recovered = scheduler.tick_source("fake")
    assert recovered.action == "ran"
    assert recovered.status == "succeeded"
    assert recovered.cooldown_level == 3
    assert recovered.cooldown_until is None
    assert recovered.consecutive_failures == 0
    assert recovered.consecutive_successes == 1
    assert recovered.next_attempt_at == clock.now + timedelta(hours=12)
    with session_factory() as session:
        schedule = session.get(SourceSchedule, "fake")
        assert schedule.runs_blocked == 5
        assert schedule.runs_succeeded == 1
        assert schedule.cooldown_until is None
        assert schedule.cooldown_decay_at == clock.now + timedelta(hours=24)
        assert schedule.last_success_at == clock.now

    # A success before the clean period has elapsed does not decay further.
    clock.now = recovered.next_attempt_at
    recovered_again = scheduler.tick_source("fake")
    assert recovered_again.status == "succeeded"
    assert recovered_again.cooldown_level == 3
    assert recovered_again.next_attempt_at == clock.now + timedelta(hours=12)

    # Once the 24h clean period passes, the next success steps down one tier.
    clock.now = recovered_again.next_attempt_at
    decayed = scheduler.tick_source("fake")
    assert decayed.status == "succeeded"
    assert decayed.cooldown_level == 2


def test_quick_success_does_not_reset_cooldown_escalation(session_factory, tmp_path):
    clock = FakeClock()
    seed_retailer(session_factory)
    adapter = FakeAdapter(
        requests=[FetchRequest(key="specials", url=f"{BASE}/on-special", kind="specials")],
        payloads={"specials": []},
        blocked={"specials"},
    )
    service, _transport = make_service(session_factory, tmp_path, adapter, clock)
    scheduler = make_scheduler(session_factory, service, {"fake": adaptive_policy()}, clock)

    first = scheduler.tick_source("fake")
    assert first.status == "failed"
    assert first.cooldown_level == 1
    assert first.cooldown_until == START + timedelta(hours=4)

    adapter.blocked.clear()
    clock.now = first.cooldown_until
    recovered = scheduler.tick_source("fake")
    assert recovered.action == "ran"
    assert recovered.status == "succeeded"
    assert recovered.cooldown_level == 1
    assert recovered.cooldown_until is None
    assert recovered.next_attempt_at == clock.now + timedelta(hours=12)
    with session_factory() as session:
        schedule = session.get(SourceSchedule, "fake")
        assert schedule.cooldown_decay_at == START + timedelta(hours=24)

    # Blocked again before the 24h clean period: escalate to the next tier.
    adapter.blocked.add("specials")
    clock.now = recovered.next_attempt_at
    reblocked = scheduler.tick_source("fake")
    assert reblocked.status == "failed"
    assert reblocked.cooldown_level == 2
    assert reblocked.cooldown_until == clock.now + timedelta(hours=12)
    with session_factory() as session:
        schedule = session.get(SourceSchedule, "fake")
        assert schedule.cooldown_decay_at == clock.now + timedelta(hours=24)


def test_adaptive_transient_failures_backoff_and_recover(session_factory, tmp_path):
    clock = FakeClock()
    seed_retailer(session_factory)
    adapter = FakeAdapter(
        requests=[FetchRequest(key="specials", url=f"{BASE}/on-special", kind="specials")],
        errors={"specials": "unexpected page shape"},
    )
    service, transport = make_service(session_factory, tmp_path, adapter, clock)
    scheduler = make_scheduler(session_factory, service, {"fake": adaptive_policy()}, clock)

    first = scheduler.tick_source("fake")
    assert first.action == "ran" and first.report is not None
    assert first.report.status == "failed" and first.report.blocked is False
    assert first.cooldown_level == 0
    assert first.next_attempt_at == START + timedelta(minutes=15)
    assert "unexpected page shape" in (first.message or "")

    clock.advance(minutes=15)
    second = scheduler.tick_source("fake")
    assert second.next_attempt_at == clock.now + timedelta(minutes=30)
    assert second.consecutive_failures == 2

    clock.advance(minutes=30)
    adapter.errors.clear()
    recovered = scheduler.tick_source("fake")
    assert recovered.status == "succeeded"
    assert recovered.consecutive_failures == 0
    assert recovered.consecutive_successes == 1
    assert recovered.cooldown_until is None
    assert recovered.next_attempt_at == clock.now + timedelta(hours=12)
    assert len(transport.urls) == 3


def test_interval_mode_runs_full_plan_when_due_and_backs_off_on_failure(session_factory, tmp_path):
    clock = FakeClock()
    seed_retailer(session_factory)
    adapter = FakeAdapter(payloads={"specials": [product_payload("A", 120)]})
    service, transport = make_service(session_factory, tmp_path, adapter, clock)
    policy = SchedulePolicy.from_dict(
        {
            "mode": "interval",
            "interval_minutes": 720,
            "failure_backoff_minutes": [15, 30],
            "jitter_ratio": 0,
        }
    )
    scheduler = make_scheduler(session_factory, service, {"fake": policy}, clock)

    first = scheduler.tick_source("fake")
    assert first.action == "ran"
    assert first.report is not None and first.report.offer_count == 1
    assert first.next_attempt_at == START + timedelta(hours=12)
    assert first.cooldown_until is None
    assert len(transport.urls) == 1

    clock.advance(hours=1)
    skipped = scheduler.tick_source("fake")
    assert skipped.action == "skipped" and skipped.message == "next attempt not due"
    assert len(transport.urls) == 1

    clock.now = START + timedelta(hours=12)
    second = scheduler.tick_source("fake")
    assert second.action == "ran" and second.report is not None
    assert second.next_attempt_at == clock.now + timedelta(hours=12)
    assert len(transport.urls) == 2

    adapter.errors["specials"] = "boom"
    clock.now = START + timedelta(hours=24)
    failed = scheduler.tick_source("fake")
    assert failed.action == "ran" and failed.report is not None
    assert failed.report.status == "failed" and failed.report.blocked is False
    assert failed.next_attempt_at == clock.now + timedelta(minutes=15)
    assert failed.cooldown_until == clock.now + timedelta(minutes=15)

    clock.now = failed.next_attempt_at
    failed_again = scheduler.tick_source("fake")
    assert failed_again.next_attempt_at == clock.now + timedelta(minutes=30)
    with session_factory() as session:
        schedule = session.get(SourceSchedule, "fake")
        assert schedule.runs_attempted == 4
        assert schedule.runs_succeeded == 2
        assert schedule.runs_blocked == 0
        assert schedule.consecutive_failures == 2
        assert schedule.last_error == "specials: boom"


def test_policy_validation_and_jitter_bounds():
    with pytest.raises(ValueError):
        SchedulePolicy.from_dict({"mode": "weird"})
    with pytest.raises(ValueError):
        SchedulePolicy.from_dict({"mode": "adaptive", "min_spacing_minutes": 0})
    with pytest.raises(ValueError):
        SchedulePolicy.from_dict({"cooldown_minutes": []})
    with pytest.raises(ValueError):
        SchedulePolicy.from_dict({"jitter_ratio": 1.5})

    policy = SchedulePolicy.from_dict({"mode": "adaptive", "cooldown_minutes": [60], "jitter_ratio": 0.2})
    assert policy.cooldown_minutes == (60,)
    assert policy.mode == "adaptive"


def test_jitter_is_applied_to_cooldowns(session_factory, tmp_path):
    clock = FakeClock()
    seed_retailer(session_factory)
    adapter = FakeAdapter(
        requests=[FetchRequest(key="specials", url=f"{BASE}/on-special", kind="specials")],
        blocked={"specials"},
    )
    service, _transport = make_service(session_factory, tmp_path, adapter, clock)
    scheduler = make_scheduler(
        session_factory,
        service,
        {"fake": adaptive_policy(jitter_ratio=0.1)},
        clock,
        seed=2,
    )
    result = scheduler.tick_source("fake")
    assert result.cooldown_until is not None
    base = timedelta(hours=4)
    assert clock.now + base * 0.9 <= result.cooldown_until <= clock.now + base * 1.1


def test_adaptive_browse_pages_crawl_one_per_spacing_then_refresh(
    session_factory, tmp_path
):
    clock = FakeClock()
    seed_retailer(session_factory)
    requests = [
        FetchRequest(key="specials", url=f"{BASE}/on-special", kind="specials"),
        FetchRequest(key="browse:/browse/a", url=f"{BASE}/browse/a", kind="browse"),
        FetchRequest(
            key="browse:/browse/a?page=2",
            url=f"{BASE}/browse/a?page=2",
            kind="browse",
        ),
        FetchRequest(key="browse:/browse/b", url=f"{BASE}/browse/b", kind="browse"),
    ]
    adapter = FakeAdapter(
        requests=requests,
        include_product_refresh=False,
        payloads={key: [product_payload("A", 100)] for key in [
            "specials",
            "browse:/browse/a",
            "browse:/browse/a?page=2",
            "browse:/browse/b",
        ]},
    )
    service, transport = make_service(session_factory, tmp_path, adapter, clock)
    policy = adaptive_policy(min_spacing_minutes=10, browse_refresh_minutes=60)
    scheduler = make_scheduler(session_factory, service, {"fake": policy}, clock)

    first = scheduler.tick_source("fake")
    assert first.action == "ran"
    assert first.request_key == "specials"
    assert first.next_attempt_at == START + timedelta(minutes=10)

    clock.advance(minutes=10)
    second = scheduler.tick_source("fake")
    assert second.action == "ran"
    assert second.request_key == "browse:/browse/a"
    assert second.request_kind == "browse"
    assert second.next_attempt_at == clock.now + timedelta(minutes=10)
    with session_factory() as session:
        schedule = session.get(SourceSchedule, "fake")
        # Browse crawl must not reset the /on-special discovery timer.
        assert schedule.last_discovery_success_at == START

    clock.advance(minutes=10)
    third = scheduler.tick_source("fake")
    assert third.action == "ran"
    assert third.request_key == "browse:/browse/a?page=2"

    clock.advance(minutes=10)
    fourth = scheduler.tick_source("fake")
    assert fourth.action == "ran"
    assert fourth.request_key == "browse:/browse/b"
    # Next due is page 1 refresh at +60m from its first fetch, not immediately.
    assert fourth.next_attempt_at == START + timedelta(minutes=70)

    clock.advance(minutes=20)
    idle = scheduler.tick_source("fake")
    assert idle.action == "skipped"
    assert idle.message == "no request due"
    assert len(transport.urls) == 4

    clock.advance(minutes=20)
    fifth = scheduler.tick_source("fake")
    assert fifth.action == "ran"
    assert fifth.request_key == "browse:/browse/a"
    assert len(transport.urls) == 5


def test_adaptive_mapped_product_refreshes_before_browse_backlog(
    session_factory, tmp_path
):
    clock = FakeClock()
    seed_mapped_offers(session_factory, clock.now, a_age_hours=2, b_age_hours=26)
    adapter = FakeAdapter(
        requests=[
            FetchRequest(key="specials", url=f"{BASE}/on-special", kind="specials"),
            FetchRequest(key="browse:/browse/a", url=f"{BASE}/browse/a", kind="browse"),
        ],
        payloads={
            "specials": [],
            "browse:/browse/a": [product_payload("A", 100)],
            "product:B": [product_payload("B", 220)],
        },
    )
    service, _transport = make_service(session_factory, tmp_path, adapter, clock)
    policy = adaptive_policy(min_spacing_minutes=10)
    scheduler = make_scheduler(session_factory, service, {"fake": policy}, clock)

    first = scheduler.tick_source("fake")
    assert first.request_key == "specials"
    clock.advance(minutes=10)
    second = scheduler.tick_source("fake")
    assert second.request_key == "product:B"


def test_adaptive_browse_block_retries_after_global_cooldown(
    session_factory, tmp_path
):
    clock = FakeClock()
    seed_retailer(session_factory)
    adapter = FakeAdapter(
        requests=[
            FetchRequest(key="specials", url=f"{BASE}/on-special", kind="specials"),
            FetchRequest(key="browse:/browse/a", url=f"{BASE}/browse/a", kind="browse"),
        ],
        blocked={"browse:/browse/a"},
        payloads={"specials": []},
    )
    service, _transport = make_service(session_factory, tmp_path, adapter, clock)
    scheduler = make_scheduler(
        session_factory,
        service,
        {"fake": adaptive_policy(min_spacing_minutes=10)},
        clock,
    )
    first = scheduler.tick_source("fake")
    assert first.request_key == "specials"
    clock.advance(minutes=10)
    blocked = scheduler.tick_source("fake")
    assert blocked.request_key == "browse:/browse/a"
    assert blocked.status == "failed"
    assert blocked.cooldown_level == 1

    # Recover from the global cooldown and retry the blocked browse page.
    adapter.blocked.clear()
    clock.now = blocked.cooldown_until
    recovered = scheduler.tick_source("fake")
    assert recovered.request_key == "browse:/browse/a"
    assert recovered.status == "succeeded"


def test_running_sweep_unseen_pages_take_priority_over_due_refresh(
    session_factory, tmp_path
):
    from cheapchop.models import CatalogSweep

    clock = FakeClock()
    seed_retailer(session_factory)
    requests = [
        FetchRequest(
            key="browse:/browse/a",
            url=f"{BASE}/browse/a",
            kind="browse",
            catalog_scope="fake:scope",
        ),
        FetchRequest(
            key="browse:/browse/b",
            url=f"{BASE}/browse/b",
            kind="browse",
            catalog_scope="fake:scope",
        ),
    ]
    adapter = FakeAdapter(
        requests=requests,
        include_product_refresh=False,
        payloads={
            "browse:/browse/a": [product_payload("A", 100)],
            "browse:/browse/b": [product_payload("B", 200)],
        },
    )
    service, _transport = make_service(session_factory, tmp_path, adapter, clock)
    policy = adaptive_policy(min_spacing_minutes=1, browse_refresh_minutes=2)
    scheduler = make_scheduler(session_factory, service, {"fake": policy}, clock)

    first = scheduler.tick_source("fake")
    assert first.request_key == "browse:/browse/a"
    with session_factory() as session:
        sweep = session.scalars(select(CatalogSweep)).one()
        assert sweep.status == "running"
        assert sweep.succeeded_pages == 1

    # Page A is due for its 2m refresh, but the running sweep has not visited B.
    clock.advance(minutes=5)
    second = scheduler.tick_source("fake")
    assert second.request_key == "browse:/browse/b"


def test_adaptive_browse_backfill_uses_faster_spacing_until_all_pages_seen(
    session_factory, tmp_path
):
    clock = FakeClock()
    seed_retailer(session_factory)
    requests = [
        FetchRequest(key="specials", url=f"{BASE}/on-special", kind="specials"),
        FetchRequest(key="browse:/browse/a", url=f"{BASE}/browse/a", kind="browse"),
        FetchRequest(
            key="browse:/browse/b",
            url=f"{BASE}/browse/b",
            kind="browse",
        ),
    ]
    adapter = FakeAdapter(
        requests=requests,
        include_product_refresh=False,
        payloads={key: [product_payload("A", 100)] for key in [
            "specials",
            "browse:/browse/a",
            "browse:/browse/b",
        ]},
    )
    service, _transport = make_service(session_factory, tmp_path, adapter, clock)
    policy = adaptive_policy(
        min_spacing_minutes=10,
        browse_backfill_spacing_minutes=1,
        browse_refresh_minutes=2,
    )
    scheduler = make_scheduler(session_factory, service, {"fake": policy}, clock)

    first = scheduler.tick_source("fake")
    assert first.request_key == "specials"
    # Backfill spacing is 1m while browse pages are still unseen.
    assert first.next_attempt_at == START + timedelta(minutes=1)

    clock.advance(minutes=1)
    second = scheduler.tick_source("fake")
    assert second.request_key == "browse:/browse/a"
    assert second.next_attempt_at == START + timedelta(minutes=2)

    clock.advance(minutes=1)
    third = scheduler.tick_source("fake")
    assert third.request_key == "browse:/browse/b"
    # All browse pages have now been seen once: steady 10m spacing applies,
    # overriding the 2m browse refresh demand (next tick at +12m).
    assert third.next_attempt_at == START + timedelta(minutes=12)

    with session_factory() as session:
        assert session.get(SourceSchedule, "fake").last_discovery_success_at == START


def test_policy_accepts_browse_backfill_spacing_and_rejects_invalid():
    policy = SchedulePolicy.from_dict(
        {
            "mode": "adaptive",
            "min_spacing_minutes": 10,
            "browse_backfill_spacing_minutes": 1,
            "browse_batch_size": 5,
        }
    )
    assert policy.spacing_minutes_for(browse_backlog=True) == 1
    assert policy.spacing_minutes_for(browse_backlog=False) == 10
    assert policy.spacing_minutes_for(browse_backlog=True, allow_backfill=False) == 10
    assert policy.browse_batch_size == 5
    assert SchedulePolicy.from_dict({"mode": "adaptive"}).browse_batch_size == 1
    assert policy.cooldown_step_down_minutes == 1440
    with pytest.raises(ValueError, match="browse_backfill_spacing_minutes"):
        SchedulePolicy.from_dict(
            {"mode": "adaptive", "browse_backfill_spacing_minutes": 0}
        )
    with pytest.raises(ValueError, match="browse_batch_size"):
        SchedulePolicy.from_dict({"mode": "adaptive", "browse_batch_size": 0})
    with pytest.raises(ValueError, match="cooldown_step_down_minutes"):
        SchedulePolicy.from_dict(
            {"mode": "adaptive", "cooldown_step_down_minutes": 0}
        )


def test_adaptive_browse_batch_fetches_multiple_pages_per_tick(session_factory, tmp_path):
    from cheapchop.models import CatalogSweep

    clock = FakeClock()
    seed_retailer(session_factory)
    requests = [
        FetchRequest(
            key=f"browse:/browse/{index}",
            url=f"{BASE}/browse/{index}",
            kind="browse",
            catalog_scope="fake:scope",
        )
        for index in range(7)
    ]
    adapter = FakeAdapter(
        requests=requests,
        include_product_refresh=False,
        payloads={
            request.key: [product_payload(f"P{index}", 100 + index)]
            for index, request in enumerate(requests)
        },
    )
    service, transport = make_service(session_factory, tmp_path, adapter, clock)
    policy = adaptive_policy(
        min_spacing_minutes=1,
        browse_refresh_minutes=60,
        browse_batch_size=3,
    )
    scheduler = make_scheduler(session_factory, service, {"fake": policy}, clock)

    first = scheduler.tick_source("fake")
    assert first.action == "ran"
    assert first.request_key == "browse:/browse/0"
    assert first.report is not None and first.report.request_count == 3
    assert [url.rsplit("/", 1)[1] for url in transport.urls] == ["0", "1", "2"]
    with session_factory() as session:
        sweep = session.scalars(select(CatalogSweep)).one()
        assert sweep.status == "running"
        assert sweep.succeeded_pages == 3

    clock.advance(minutes=5)
    second = scheduler.tick_source("fake")
    assert second.action == "ran"
    assert second.report is not None and second.report.request_count == 3
    assert [url.rsplit("/", 1)[1] for url in transport.urls[3:]] == ["3", "4", "5"]

    clock.advance(minutes=5)
    third = scheduler.tick_source("fake")
    assert third.action == "ran"
    assert third.report is not None and third.report.request_count == 1
    assert transport.urls[-1].endswith("/6")
    with session_factory() as session:
        sweep = session.scalars(select(CatalogSweep)).one()
        assert sweep.status == "complete"
        assert sweep.succeeded_pages == 7


def test_checked_in_igashop_schedule_uses_batched_fast_refresh():
    import yaml
    from pathlib import Path

    data = yaml.safe_load(Path("config/sources.yml").read_text())
    schedule = data["sources"]["igashop"]["schedule"]
    assert schedule["browse_batch_size"] == 5
    assert schedule["min_spacing_minutes"] == 1
    assert schedule["browse_refresh_minutes"] == 720
    assert data["sources"]["igashop"]["stale_after_minutes"] == 1080


def test_adaptive_browse_index_runs_before_browse_and_stale_sweep_aborts(
    session_factory, tmp_path
):
    from cheapchop.models import CatalogSweep

    clock = FakeClock()
    seed_retailer(session_factory)
    with session_factory() as session:
        session.add(
            CatalogSweep(
                source_id="fake",
                scope_key="fake:scope",
                status="running",
                expected_pages=2,
                succeeded_pages=0,
                total_results=0,
                started_at=START - timedelta(hours=2),
            )
        )
        session.commit()
    adapter = FakeAdapter(
        requests=[
            FetchRequest(key="specials", url=f"{BASE}/on-special", kind="specials"),
            FetchRequest(
                key="browse_index:/browse",
                url=f"{BASE}/browse",
                kind="browse_index",
                catalog_scope="fake:scope",
            ),
            FetchRequest(
                key="browse:/browse/a",
                url=f"{BASE}/browse/a",
                kind="browse",
                catalog_scope="fake:scope",
            ),
        ],
        include_product_refresh=False,
        payloads={"browse:/browse/a": [product_payload("A", 100)]},
    )
    service, _transport = make_service(session_factory, tmp_path, adapter, clock)
    policy = adaptive_policy(
        min_spacing_minutes=10,
        browse_backfill_spacing_minutes=1,
        sweep_max_age_minutes=60,
        browse_index_interval_minutes=1440,
    )
    scheduler = make_scheduler(session_factory, service, {"fake": policy}, clock)

    first = scheduler.tick_source("fake")
    assert first.request_key == "specials"
    with session_factory() as session:
        old = session.scalars(select(CatalogSweep)).one()
        assert old.status == "failed"
        assert old.completed_at is not None

    clock.advance(minutes=1)
    second = scheduler.tick_source("fake")
    assert second.request_key == "browse_index:/browse"

    clock.advance(minutes=1)
    third = scheduler.tick_source("fake")
    assert third.request_key == "browse:/browse/a"
    with session_factory() as session:
        sweeps = session.scalars(
            select(CatalogSweep).order_by(CatalogSweep.started_at)
        ).all()
        assert [s.status for s in sweeps] == ["failed", "running"]


def test_adaptive_verification_uses_adapter_verification_url(session_factory, tmp_path):
    from sqlalchemy import select

    from cheapchop.models import RetailerSku, SourceSchedule

    clock = FakeClock()
    seed_retailer(session_factory)
    with session_factory() as session:
        add_offer(
            session,
            retailer_id="coles",
            external_sku="verify-me",
            name="Verify Me 1kg",
            price_cents=100,
            pack_quantity=1,
            pack_unit="kg",
        )
    with session_factory() as session:
        sku = session.scalars(
            select(RetailerSku).where(RetailerSku.external_sku == "verify-me")
        ).one()
        sku.lifecycle_status = "missing"
        sku.missing_sweeps = 2
        sku.product_url = "https://example.test/public/verify-me"
        session.add(
            SourceSchedule(
                source_id="fake",
                last_discovery_success_at=START,
                consecutive_successes=0,
                consecutive_failures=0,
                cooldown_level=0,
                runs_attempted=0,
                runs_succeeded=0,
                runs_blocked=0,
            )
        )
        session.commit()

    class VerificationUrlAdapter(FakeAdapter):
        def verification_url(self, sku):
            return f"https://example.test/api/verify/{sku.external_sku}"

    adapter = VerificationUrlAdapter(
        requests=[FetchRequest(key="specials", url=f"{BASE}/on-special", kind="specials")],
        include_product_refresh=False,
        payloads={"verify:verify-me": [product_payload("verify-me", 100)]},
    )
    service, transport = make_service(session_factory, tmp_path, adapter, clock)
    scheduler = make_scheduler(
        session_factory, service, {"fake": adaptive_policy(min_spacing_minutes=10)}, clock
    )
    result = scheduler.tick_source("fake")
    assert result.action == "ran"
    assert result.request_kind == "verify"
    assert result.request_key == "verify:verify-me"
    assert transport.urls == ["https://example.test/api/verify/verify-me"]


def test_manual_schedule_mode_skips_without_fetching(session_factory, tmp_path):
    clock = FakeClock()
    seed_retailer(session_factory)
    adapter = FakeAdapter(
        requests=[FetchRequest(key="specials", url=f"{BASE}/on-special", kind="specials")],
    )
    service, transport = make_service(session_factory, tmp_path, adapter, clock)
    scheduler = make_scheduler(
        session_factory,
        service,
        {"fake": {"mode": "manual"}},
        clock,
    )

    result = scheduler.tick_source("fake")

    assert result.action == "skipped"
    assert result.mode == "manual"
    assert result.message == "manual schedule"
    assert transport.urls == []
    assert SchedulePolicy.from_dict({"mode": "manual"}).mode == "manual"


def test_worker_runs_jobs_only_in_their_scheduled_minute_slots():
    from datetime import datetime, timezone

    from cheapchop.worker import tick_once

    calls = []
    slots = {}

    def run(label):
        calls.append(label)

    # 06:07 UTC -> only the 15-minute price slot fires.
    tick_once(
        datetime(2026, 12, 29, 6, 7, tzinfo=timezone.utc),
        last_slots=slots,
        run_tick=lambda: run("tick"),
        run_prices=lambda: run("prices"),
        run_catalogue=lambda: run("catalogue"),
    )
    assert calls == ["prices"]

    # Repeating within the same minute does not duplicate the job.
    tick_once(
        datetime(2026, 12, 29, 6, 7, tzinfo=timezone.utc),
        last_slots=slots,
        run_tick=lambda: run("tick"),
        run_prices=lambda: run("prices"),
        run_catalogue=lambda: run("catalogue"),
    )
    assert calls == ["prices"]

    # 06:10 is a 5-minute tick slot.
    tick_once(
        datetime(2026, 12, 29, 6, 10, tzinfo=timezone.utc),
        last_slots=slots,
        run_tick=lambda: run("tick"),
        run_prices=lambda: run("prices"),
        run_catalogue=lambda: run("catalogue"),
    )
    assert calls == ["prices", "tick"]

    # 15:13 UTC runs the daily catalogue job.
    tick_once(
        datetime(2026, 12, 29, 15, 13, tzinfo=timezone.utc),
        last_slots=slots,
        run_tick=lambda: run("tick"),
        run_prices=lambda: run("prices"),
        run_catalogue=lambda: run("catalogue"),
    )
    assert calls == ["prices", "tick", "catalogue"]


def test_worker_job_failure_is_logged_and_loop_continues(caplog):
    from datetime import datetime, timezone

    from cheapchop.worker import _run_job

    calls = []

    def boom():
        raise RuntimeError("boom")

    _run_job("broken", boom)
    _run_job("ok", lambda: calls.append(1))
    assert calls == [1]
    assert "broken failed" in caplog.text


def test_worker_fork_job_runs_in_child_and_releases_parent(caplog):
    import logging
    from pathlib import Path

    from cheapchop.worker import _fork_job

    caplog.set_level(logging.INFO)

    marker = Path(__file__).with_name("_fork_job_marker.tmp")
    marker.unlink(missing_ok=True)
    try:
        _fork_job("ok", lambda: marker.write_text("ran"))
        assert marker.read_text() == "ran"
    finally:
        marker.unlink(missing_ok=True)
    assert "ok completed" in caplog.text


def test_worker_fork_job_failure_does_not_kill_parent(caplog, tmp_path):
    import logging

    from cheapchop.worker import _fork_job

    caplog.set_level(logging.INFO)

    marker = tmp_path / "child"
    marker.write_text("started")

    def boom():
        raise RuntimeError("child boom")

    _fork_job("broken", boom)
    assert marker.read_text() == "started"
    assert "broken exited with status 1" in caplog.text
    marker.write_text("still alive")
    _fork_job("ok", lambda: None)
    assert marker.read_text() == "still alive"
    assert "ok completed" in caplog.text


def test_worker_schedules_materialized_groups_snapshot_refresh():
    from datetime import datetime, timezone

    from cheapchop.worker import tick_once

    calls = []
    slots = {}

    def run_snapshot():
        calls.append("snapshot")

    # :03/:13/:23/... UTC refresh the group snapshot.
    tick_once(
        datetime(2026, 12, 29, 8, 13, tzinfo=timezone.utc),
        last_slots=slots,
        run_tick=lambda: calls.append("tick"),
        run_prices=lambda: calls.append("prices"),
        run_catalogue=lambda: calls.append("catalogue"),
        run_snapshot=run_snapshot,
    )
    assert calls == ["snapshot"]
    # Re-running within the same minute does not duplicate the job.
    tick_once(
        datetime(2026, 12, 29, 8, 13, tzinfo=timezone.utc),
        last_slots=slots,
        run_tick=lambda: calls.append("tick"),
        run_prices=lambda: calls.append("prices"),
        run_catalogue=lambda: calls.append("catalogue"),
        run_snapshot=run_snapshot,
    )
    assert calls == ["snapshot"]


def test_worker_schedules_woolworths_refresh_every_six_hours_at_minute_41():
    from datetime import datetime, timezone

    from cheapchop.worker import should_run_woolworths, tick_once

    for hour in (0, 6, 12, 18):
        assert should_run_woolworths(
            datetime(2026, 12, 29, hour, 41, tzinfo=timezone.utc)
        ) is True
    for hour, minute in ((1, 41), (6, 40), (6, 45), (23, 41)):
        assert should_run_woolworths(
            datetime(2026, 12, 29, hour, minute, tzinfo=timezone.utc)
        ) is False

    calls = []
    slots = {}

    def run_woolworths():
        calls.append("woolworths")

    tick_once(
        datetime(2026, 12, 29, 6, 41, tzinfo=timezone.utc),
        last_slots=slots,
        run_tick=lambda: calls.append("tick"),
        run_prices=lambda: calls.append("prices"),
        run_catalogue=lambda: calls.append("catalogue"),
        run_woolworths=run_woolworths,
    )
    assert calls == ["woolworths"]
    # Re-running within the same minute does not duplicate the job.
    tick_once(
        datetime(2026, 12, 29, 6, 41, tzinfo=timezone.utc),
        last_slots=slots,
        run_tick=lambda: calls.append("tick"),
        run_prices=lambda: calls.append("prices"),
        run_catalogue=lambda: calls.append("catalogue"),
        run_woolworths=run_woolworths,
    )
    assert calls == ["woolworths"]
    # Later 6-hourly slot runs again.
    tick_once(
        datetime(2026, 12, 29, 12, 41, tzinfo=timezone.utc),
        last_slots=slots,
        run_tick=lambda: calls.append("tick"),
        run_prices=lambda: calls.append("prices"),
        run_catalogue=lambda: calls.append("catalogue"),
        run_woolworths=run_woolworths,
    )
    assert calls == ["woolworths", "woolworths"]
    # Off-slot minute does not run it; omitted callback is harmless.
    tick_once(
        datetime(2026, 12, 29, 6, 43, tzinfo=timezone.utc),
        last_slots=slots,
        run_tick=lambda: calls.append("tick"),
        run_prices=lambda: calls.append("prices"),
        run_catalogue=lambda: calls.append("catalogue"),
        run_woolworths=run_woolworths,
    )
    assert calls == ["woolworths", "woolworths"]
    tick_once(
        datetime(2026, 12, 29, 18, 41, tzinfo=timezone.utc),
        last_slots=slots,
        run_tick=lambda: calls.append("tick"),
        run_prices=lambda: calls.append("prices"),
        run_catalogue=lambda: calls.append("catalogue"),
    )
    assert calls == ["woolworths", "woolworths"]

from __future__ import annotations

import time
from datetime import timedelta
from pathlib import Path

from sqlalchemy import func, select

from cheapchop.catalogue.matching import upsert_match
from cheapchop.catalogue.seed import load_seed
from cheapchop.ingestion.runner import IngestionService
from cheapchop.models import (
    CanonicalItem,
    CurrentPrice,
    IngestionRun,
    Location,
    PriceObservation,
    RawDocument,
    RetailerSku,
    SkuMatch,
    SourceHealth,
)
from cheapchop.settings import Settings
from cheapchop.timeutil import ensure_aware

from .fakes import FakeAdapter, coles_offer, make_http_client

SEED = Path(__file__).resolve().parents[1] / "config" / "seed" / "canonical_items.yml"


def make_service(session_factory, tmp_path, adapter):
    settings = Settings(
        raw_data_dir=tmp_path / "raw",
        fetch_min_delay_seconds=0,
        fetch_max_retries=0,
        config_dir=tmp_path / "config",
    )
    service = IngestionService(
        session_factory, settings=settings, http_client=make_http_client()
    )
    service.register(adapter)
    with session_factory() as session:
        load_seed(session, SEED)
    return service


def test_replay_supersedes_and_never_makes_old_data_fresher(session_factory, tmp_path):
    adapter = FakeAdapter(payloads={"specials": [coles_offer(750)]})
    service = make_service(session_factory, tmp_path, adapter)
    first = service.run_source("fake")
    assert first.run_id is not None

    with session_factory() as session:
        raw = session.scalars(select(RawDocument)).one()
        obs1 = session.scalars(select(PriceObservation)).one()
        current = session.scalars(select(CurrentPrice)).one()
        health = session.get(SourceHealth, ("fake", "coles"))
        assert health is not None
        health_before = (
            health.last_run_id,
            health.last_status,
            health.last_success_at,
            health.last_attempt_at,
        )
        checked_before = current.last_checked_at
        raw_fetched_at = raw.fetched_at
        obs1_id = obs1.id
        raw_id = raw.id

    adapter.parser_version = 2
    adapter.payloads = {"specials": [coles_offer(780)]}
    replay = service.replay_run(first.run_id)
    assert replay.status == "succeeded"
    assert replay.observations_added == 1
    assert replay.observations_superseded == 1

    with session_factory() as session:
        observations = session.scalars(select(PriceObservation).order_by(PriceObservation.id)).all()
        assert len(observations) == 2
        obs1, obs2 = observations
        assert obs2.supersedes_observation_id == obs1_id
        assert obs2.parser_version == 2
        assert obs2.observed_at == obs1.observed_at == raw_fetched_at
        assert obs2.raw_document_id == raw_id
        assert obs2.run_id == replay.run_id
        current = session.scalars(select(CurrentPrice)).one()
        assert current.current_price_cents == 780
        assert current.parser_version == 2
        assert current.last_observation_id == obs2.id
        # Replay execution time is not used; existing last_checked_at is preserved.
        assert current.last_checked_at == checked_before
        replay_run = session.get(IngestionRun, replay.run_id)
        assert replay_run is not None
        assert replay_run.replay_of_run_id == first.run_id
        health = session.get(SourceHealth, ("fake", "coles"))
        assert (
            health.last_run_id,
            health.last_status,
            health.last_success_at,
            health.last_attempt_at,
        ) == health_before


def test_old_replay_cannot_override_newer_observation_or_move_last_checked_back(
    session_factory, tmp_path
):
    adapter = FakeAdapter(payloads={"specials": [coles_offer(750)]})
    service = make_service(session_factory, tmp_path, adapter)
    first = service.run_source("fake")
    assert first.run_id is not None

    adapter.payloads = {"specials": [coles_offer(800)]}
    second = service.run_source("fake")
    assert second.run_id is not None

    with session_factory() as session:
        raw1 = session.scalars(
            select(RawDocument).where(RawDocument.run_id == first.run_id)
        ).one()
        loc = session.scalars(select(Location).where(Location.retailer_id == "coles")).one()
        sku = session.scalars(select(RetailerSku)).one()
        current = session.get(CurrentPrice, (sku.id, loc.id))
        obs2 = session.scalars(
            select(PriceObservation).order_by(PriceObservation.id.desc()).limit(1)
        ).one()
        later = ensure_aware(raw1.fetched_at) + timedelta(hours=2)
        obs2.observed_at = later
        current.observed_at = later
        current.last_checked_at = later
        session.commit()
        raw1_id = raw1.id
        raw1_fetched_at = raw1.fetched_at

    # Replay the old run with a corrected parser that would make it cheaper.
    adapter.parser_version = 3
    adapter.payloads = {"specials": [coles_offer(999)]}
    replay = service.replay_run(first.run_id)
    assert replay.status == "succeeded"
    assert replay.observations_added == 1

    with session_factory() as session:
        sku = session.scalars(select(RetailerSku)).one()
        loc = session.scalars(select(Location).where(Location.retailer_id == "coles")).one()
        current = session.get(CurrentPrice, (sku.id, loc.id))
        assert current is not None
        assert current.current_price_cents == 800  # newer observation still wins
        assert current.last_checked_at == ensure_aware(raw1_fetched_at) + timedelta(hours=2)
        corrected = session.scalars(
            select(PriceObservation)
            .where(PriceObservation.parser_version == 3)
            .order_by(PriceObservation.id.desc())
        ).one()
        assert current.last_observation_id != corrected.id
        assert corrected.raw_document_id == raw1_id
        assert corrected.observed_at == raw1_fetched_at
        assert corrected.supersedes_observation_id is not None


def test_replay_of_noop_run_adds_no_observations(session_factory, tmp_path):
    adapter = FakeAdapter(payloads={"specials": [coles_offer(750)]})
    service = make_service(session_factory, tmp_path, adapter)
    first = service.run_source("fake")
    second = service.run_source("fake")  # unchanged price: raw doc only, no observation
    assert first.observations_added == 1
    assert second.observations_added == 0
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(PriceObservation)) == 1
        raw_count = session.scalar(select(func.count()).select_from(RawDocument))
        assert raw_count == 2

    replay = service.replay_run(second.run_id)
    assert replay.status == "succeeded"
    assert replay.observations_added == 0
    assert replay.observations_superseded == 0
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(PriceObservation)) == 1
        current = session.scalars(select(CurrentPrice)).one()
        assert current.current_price_cents == 750


def test_replay_of_older_raw_cannot_clobber_newer_metadata_or_suspend_confirmed_match(
    session_factory, tmp_path
):
    adapter = FakeAdapter(payloads={"specials": [coles_offer(750)]})
    service = make_service(session_factory, tmp_path, adapter)
    first = service.run_source("fake")
    assert first.run_id is not None
    with session_factory() as session:
        upsert_match(
            session,
            item_slug="mangoes",
            retailer_id="coles",
            external_sku="409499",
            base_quantity=1,
            base_unit="each",
        )

    time.sleep(0.02)
    adapter.payloads = {
        "specials": [
            coles_offer(
                1400,
                name="Kensington Pride Mangoes 2 Pack",
                size_text="2 Each",
                pack_quantity=2,
            )
        ]
    }
    second = service.run_source("fake")
    assert second.status == "succeeded"
    # Pack change suspended the old mapping; operator confirms the 2-pack conversion.
    with session_factory() as session:
        suspended = session.scalars(select(SkuMatch)).one()
        assert suspended.active is False
        upsert_match(
            session,
            item_slug="mangoes",
            retailer_id="coles",
            external_sku="409499",
            base_quantity=2,
            base_unit="each",
            notes="confirmed 2-pack",
        )

    # Replay the older run with its old 1-pack payload and a newer parser version.
    adapter.parser_version = 2
    adapter.payloads = {"specials": [coles_offer(750)]}
    replay = service.replay_run(first.run_id)
    assert replay.status == "succeeded"
    with session_factory() as session:
        sku = session.scalars(select(RetailerSku)).one()
        assert sku.name == "Kensington Pride Mangoes 2 Pack"
        assert sku.size_text == "2 Each"
        assert sku.pack_quantity == 2
        match = session.scalars(select(SkuMatch)).one()
        assert match.active is True
        assert match.base_quantity == 2
        assert match.suspended_reason is None
        current = session.scalars(select(CurrentPrice)).one()
        assert current.current_price_cents == 1400


def test_replay_dry_run_writes_nothing(session_factory, tmp_path):
    adapter = FakeAdapter(payloads={"specials": [coles_offer(750)]})
    service = make_service(session_factory, tmp_path, adapter)
    first = service.run_source("fake")
    adapter.parser_version = 2
    adapter.payloads = {"specials": [coles_offer(780)]}
    report = service.replay_run(first.run_id, dry_run=True)
    assert report.dry_run is True
    assert report.offer_count == 1
    assert report.observations_added == 0
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(PriceObservation)) == 1
        assert session.scalar(select(func.count()).select_from(IngestionRun)) == 1
        assert session.scalars(select(CurrentPrice)).one().current_price_cents == 750

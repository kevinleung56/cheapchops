from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import func, select
from pydantic import ValidationError

from cheapchop.adapters.manual import ManualAdapter
from cheapchop.catalogue.seed import load_seed
from cheapchop.ingestion.runner import IngestionService
from cheapchop.ingestion.schemas import SourceOffer
from cheapchop.models import (
    CurrentPrice,
    IngestionRun,
    Location,
    PriceObservation,
    ProductGroup,
    ProductGroupMembership,
    RawDocument,
    RetailerSku,
    SourceHealth,
)
from cheapchop.settings import Settings
from cheapchop.timeutil import default_promotion_end, utcnow

from .fakes import FakeAdapter, coles_offer, make_http_client

SEED = Path(__file__).resolve().parent / "fixtures" / "seed_base.yml"


def make_settings(tmp_path):
    return Settings(
        raw_data_dir=tmp_path / "raw",
        fetch_min_delay_seconds=0,
        fetch_max_retries=0,
        config_dir=tmp_path / "config",
    )



def add_membership(session, sku, slug="mangoes", unit="each", base_quantity=Decimal("1")):
    group = session.scalars(select(ProductGroup).where(ProductGroup.slug == slug)).first()
    if group is None:
        group = ProductGroup(
            slug=slug,
            name=slug.replace("-", " ").title(),
            category="pantry",
            default_unit=unit,
            search_terms=[slug],
            source="curated",
        )
        session.add(group)
        session.flush()
    membership = session.scalars(
        select(ProductGroupMembership).where(
            ProductGroupMembership.group_id == group.id,
            ProductGroupMembership.retailer_sku_id == sku.id,
        )
    ).first()
    if membership is None:
        membership = ProductGroupMembership(
            group_id=group.id,
            retailer_sku_id=sku.id,
            base_quantity=base_quantity,
            base_unit=unit,
            confidence=Decimal("1.0"),
            source="curated",
            active=True,
        )
        session.add(membership)
    else:
        membership.active = True
        membership.source = "curated"
        membership.confidence = Decimal("1.0")
        membership.base_quantity = base_quantity
        membership.base_unit = unit
    group.source = "curated"
    session.flush()
    return membership


def seed_db(session_factory):
    with session_factory() as session:
        load_seed(session, SEED)


def test_manual_import_spans_retailers_and_does_not_touch_automated_health(session_factory, tmp_path):
    seed_db(session_factory)
    with session_factory() as session:
        session.add(
            SourceHealth(
                source_id="coles",
                retailer_id="coles",
                last_status="succeeded",
                last_attempt_at=datetime(2026, 12, 26, 1, 0, tzinfo=timezone.utc),
                last_success_at=datetime(2026, 12, 26, 1, 0, tzinfo=timezone.utc),
                stale_after_minutes=2160,
            )
        )
        session.commit()

    manual_file = tmp_path / "manual.yml"
    manual_file.write_text(
        """
entries:
  - retailer: iga
    item: sourdough
    name: Sourdough loaf (manual)
    price_cents: 329
    pack_quantity: 1
    pack_unit: each
    observed_at: '2026-12-26T00:00:00+00:00'
    valid_until: '2027-01-09'
    note: local bakery special
  - retailer: woolworths
    external_sku: manual:ww-mango
    name: Mangoes (manual)
    price_cents: 250
    pack_quantity: 1
    pack_unit: each
    observed_at: '2026-12-26T00:00:00+00:00'
"""
    )
    service = IngestionService(session_factory, settings=make_settings(tmp_path))
    service.register(ManualAdapter(manual_file))
    report = service.run_source("manual")

    assert report.status == "succeeded"
    assert report.offer_count == 2
    assert report.tracked_offer_count == 0
    assert report.catalogue_offer_count == 0
    assert report.manual_offer_count == 2
    assert report.run_id is not None
    with session_factory() as session:
        run = session.scalars(select(IngestionRun)).one()
        assert run.offer_count == 2
        assert run.manual_offer_count == 2
        skus = session.scalars(select(RetailerSku).order_by(RetailerSku.retailer_id)).all()
        assert [(s.retailer_id, s.external_sku) for s in skus] == [
            ("iga", "manual:sourdough"),
            ("woolworths", "manual:ww-mango"),
        ]
        assert session.scalar(select(func.count()).select_from(PriceObservation)) == 2
        current = session.scalars(select(CurrentPrice)).all()
        assert {c.current_price_cents for c in current} == {329, 250}
        health = {
            (h.source_id, h.retailer_id): h for h in session.scalars(select(SourceHealth)).all()
        }
        assert set(health) == {("manual", "iga"), ("manual", "woolworths"), ("coles", "coles")}
        assert health[("manual", "iga")].last_status == "succeeded"
        assert health[("manual", "iga")].stale_after_minutes is None
        # Automated health was not overwritten.
        assert health[("coles", "coles")].last_run_id is None
        assert health[("coles", "coles")].last_status == "succeeded"
        assert health[("coles", "coles")].last_success_at == datetime(
            2026, 12, 26, 1, 0, tzinfo=timezone.utc
        )


def test_identical_rerun_is_noop_and_price_change_appends_one_observation(session_factory, tmp_path):
    seed_db(session_factory)
    adapter = FakeAdapter(payloads={"specials": [coles_offer(750, multibuy_quantity=2, multibuy_total_cents=1300)]})
    service = IngestionService(
        session_factory,
        settings=make_settings(tmp_path),
        http_client=make_http_client(),
    )
    service.register(adapter)

    first = service.run_source("fake")
    assert (first.status, first.offer_count, first.observations_added) == ("succeeded", 1, 1)

    second = service.run_source("fake")
    assert (second.status, second.offer_count, second.observations_added) == ("succeeded", 1, 0)

    with session_factory() as session:
        sku = session.scalars(select(RetailerSku)).one()
        loc = session.scalars(select(Location).where(Location.retailer_id == "coles")).one()
        assert session.scalar(select(func.count()).select_from(PriceObservation)) == 1
        current = session.get(CurrentPrice, (sku.id, loc.id))
        assert current is not None
        assert current.current_price_cents == 750
        assert current.multibuy_quantity == 2
        assert current.multibuy_total_cents == 1300
        assert session.scalar(select(func.count()).select_from(RawDocument)) == 2
        assert session.scalar(select(func.count()).select_from(IngestionRun)) == 2

    adapter.payloads = {"specials": [coles_offer(780)]}
    third = service.run_source("fake")
    assert (third.status, third.observations_added) == ("succeeded", 1)
    with session_factory() as session:
        sku = session.scalars(select(RetailerSku)).one()
        loc = session.scalars(select(Location).where(Location.retailer_id == "coles")).one()
        assert session.scalar(select(func.count()).select_from(PriceObservation)) == 2
        current = session.get(CurrentPrice, (sku.id, loc.id))
        assert current.current_price_cents == 780
        assert current.last_observation_id == session.scalars(
            select(PriceObservation.id).order_by(PriceObservation.id.desc()).limit(1)
        ).one()


def test_parse_challenge_page_is_failure_and_keeps_last_snapshot(session_factory, tmp_path):
    seed_db(session_factory)
    adapter = FakeAdapter(payloads={"specials": [coles_offer(750)]})
    service = IngestionService(
        session_factory, settings=make_settings(tmp_path), http_client=make_http_client()
    )
    service.register(adapter)
    first = service.run_source("fake")
    assert first.status == "succeeded"

    adapter.errors = {"specials": "bot-check page detected"}
    second = service.run_source("fake")
    assert second.status == "failed"
    assert second.error_count == 1
    assert "bot-check" in second.errors[0]
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(PriceObservation)) == 1
        current = session.scalars(select(CurrentPrice)).one()
        assert current.current_price_cents == 750
        raw = session.scalars(select(RawDocument).order_by(RawDocument.fetched_at.desc()).limit(1)).one()
        assert raw.parse_status == "failed"
        health = session.get(SourceHealth, ("fake", "coles"))
        assert health is not None
        assert health.last_status == "failed"
        assert health.last_success_at is not None


def test_promotion_without_end_date_gets_tuesday_default(session_factory, tmp_path):
    seed_db(session_factory)
    adapter = FakeAdapter(
        payloads={"specials": [coles_offer(250, offer_kind="promotion", promotion_type="SPECIAL")]}
    )
    service = IngestionService(
        session_factory, settings=make_settings(tmp_path), http_client=make_http_client()
    )
    service.register(adapter)
    report = service.run_source("fake")
    assert report.status == "succeeded"
    with session_factory() as session:
        raw = session.scalars(select(RawDocument)).one()
        current = session.scalars(select(CurrentPrice)).one()
        assert current.valid_until == default_promotion_end(raw.fetched_at)
    # Tuesday is the expiry day; Saturday/Sunday map to the coming Tuesday.
    assert default_promotion_end(datetime(2026, 12, 26, 2, 0, tzinfo=timezone.utc)) == date(2026, 12, 29)
    assert default_promotion_end(datetime(2026, 12, 23, 2, 0, tzinfo=timezone.utc)) == date(2026, 12, 29)
    assert default_promotion_end(datetime(2026, 12, 22, 2, 0, tzinfo=timezone.utc)) == date(2026, 12, 22)


def test_pack_size_change_updates_sku_metadata(session_factory, tmp_path):
    seed_db(session_factory)
    adapter = FakeAdapter(payloads={"specials": [coles_offer(750)]})
    service = IngestionService(
        session_factory, settings=make_settings(tmp_path), http_client=make_http_client()
    )
    service.register(adapter)
    assert service.run_source("fake").status == "succeeded"

    with session_factory() as session:
        sku = session.scalars(select(RetailerSku)).one()
        add_membership(session, sku)
        session.commit()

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
    with session_factory() as session:
        sku = session.scalars(select(RetailerSku)).one()
        assert sku.pack_quantity == Decimal("2")
        membership = session.scalars(select(ProductGroupMembership)).one()
        assert membership.active is True
        current = session.scalars(select(CurrentPrice)).one()
        assert current.current_price_cents == 1400


def test_mapped_sku_refreshes_via_product_page_even_when_missing_from_discovery(session_factory, tmp_path):
    seed_db(session_factory)
    adapter = FakeAdapter(payloads={"specials": [coles_offer(750)]})
    service = IngestionService(
        session_factory,
        settings=make_settings(tmp_path),
        http_client=make_http_client(
            {"https://example.test/product/409499": (200, "<html>product page</html>")}
        ),
    )
    service.register(adapter)
    assert service.run_source("fake").status == "succeeded"

    with session_factory() as session:
        sku = session.scalars(select(RetailerSku)).one()
        sku.product_url = "https://example.test/product/409499"
        current = session.scalars(select(CurrentPrice)).one()
        old_checked = utcnow() - timedelta(hours=40)
        current.last_checked_at = old_checked
        add_membership(session, sku)
        session.commit()

    adapter.requests = []  # no discovery/listing requests on this run
    adapter.payloads = {"product:409499": [coles_offer(760)]}
    report = service.run_source("fake")
    assert report.status == "succeeded"
    assert report.request_count == 1
    assert adapter.planned_contexts[-1].mapped_skus[0].product_url == "https://example.test/product/409499"
    with session_factory() as session:
        current = session.scalars(select(CurrentPrice)).one()
        assert current.current_price_cents == 760
        assert current.last_checked_at > old_checked
        assert session.scalar(select(func.count()).select_from(PriceObservation)) == 2


def test_unknown_location_is_quarantined_as_validation_error(session_factory, tmp_path):
    seed_db(session_factory)
    adapter = FakeAdapter(
        payloads={"specials": [coles_offer(750, location_external_id="missing-store")]}
    )
    service = IngestionService(
        session_factory, settings=make_settings(tmp_path), http_client=make_http_client()
    )
    service.register(adapter)
    report = service.run_source("fake")
    assert report.status == "partial"
    assert report.offer_count == 0
    assert any("unknown location" in e for e in report.errors)
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(RetailerSku)) == 0
        assert session.scalar(select(func.count()).select_from(PriceObservation)) == 0


def test_older_manual_observed_at_does_not_replace_newer_current(session_factory, tmp_path):
    seed_db(session_factory)
    manual_file = tmp_path / "manual.yml"
    newer = """
entries:
  - retailer: iga
    item: sourdough
    name: Sourdough loaf (manual)
    price_cents: 329
    pack_quantity: 1
    pack_unit: each
    observed_at: '2026-12-26T00:00:00+00:00'
"""
    older = newer.replace("price_cents: 329", "price_cents: 199").replace(
        "2026-12-26T00:00:00+00:00", "2026-12-24T00:00:00+00:00"
    )
    manual_file.write_text(newer)
    service = IngestionService(session_factory, settings=make_settings(tmp_path))
    service.register(ManualAdapter(manual_file))
    assert service.run_source("manual").observations_added == 1

    manual_file.write_text(older)
    second = service.run_source("manual")
    assert second.status == "succeeded"
    assert second.observations_added == 1  # historical observation recorded
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(PriceObservation)) == 2
        current = session.scalars(select(CurrentPrice)).one()
        assert current.current_price_cents == 329
        assert current.observed_at == datetime(2026, 12, 26, tzinfo=timezone.utc)


def test_pack_size_loss_keeps_existing_pack_and_membership(session_factory, tmp_path):
    seed_db(session_factory)
    adapter = FakeAdapter(payloads={"specials": [coles_offer(750)]})
    service = IngestionService(
        session_factory, settings=make_settings(tmp_path), http_client=make_http_client()
    )
    service.register(adapter)
    assert service.run_source("fake").status == "succeeded"
    with session_factory() as session:
        sku = session.scalars(select(RetailerSku)).one()
        add_membership(session, sku)
        session.commit()

    adapter.payloads = {
        "specials": [
            coles_offer(750, name="Mangoes Family Size", size_text="Family Size", pack_quantity=None, pack_unit=None)
        ]
    }
    report = service.run_source("fake")
    assert report.status == "succeeded"
    with session_factory() as session:
        sku = session.scalars(select(RetailerSku)).one()
        # Old pack metadata is retained when the incoming offer has no usable pack.
        assert sku.pack_quantity == Decimal("1")
        assert sku.pack_unit == "each"
        membership = session.scalars(select(ProductGroupMembership)).one()
        assert membership.active is True


def test_source_offer_requires_pack_quantity_and_unit_together():
    with pytest.raises(ValidationError):
        SourceOffer.model_validate(
            {
                "retailer_id": "coles",
                "external_sku": "1",
                "name": "Mangoes",
                "price_cents": 250,
                "pack_quantity": 500,
                "pack_unit": None,
            }
        )
    offer = SourceOffer.model_validate(
        {
            "retailer_id": "coles",
            "external_sku": "2",
            "name": "Mangoes",
            "price_cents": 250,
            "pack_quantity": None,
            "pack_unit": None,
        }
    )
    assert offer.pack_quantity is None and offer.pack_unit is None


def test_manual_bad_entry_is_quarantined_without_dropping_valid_entries_or_health(
    session_factory, tmp_path
):
    seed_db(session_factory)
    manual_file = tmp_path / "manual.yml"
    manual_file.write_text(
        """
entries:
  - retailer: iga
    item: sourdough
    name: Sourdough loaf (manual)
    price_cents: 329
    pack_quantity: 1
    pack_unit: each
    observed_at: '2026-12-26T00:00:00+00:00'
  - retailer: woolworths
    item: mangoes
    name: Broken manual entry
    observed_at: '2026-12-26T00:00:00+00:00'
  - retailer: woolworths
    item: mangoes
    name: Mangoes (manual)
    price_cents: 250
    pack_quantity: 1
    pack_unit: each
    observed_at: '2026-12-26T00:00:00+00:00'
"""
    )
    service = IngestionService(session_factory, settings=make_settings(tmp_path))
    service.register(ManualAdapter(manual_file))
    report = service.run_source("manual")
    assert report.status == "partial"
    assert report.offer_count == 2
    assert report.error_count >= 1
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(RetailerSku)) == 2
        assert session.scalar(select(func.count()).select_from(PriceObservation)) == 2
        health = {
            (h.source_id, h.retailer_id): h for h in session.scalars(select(SourceHealth)).all()
        }
        assert health[("manual", "iga")].last_status == "partial"
        assert health[("manual", "woolworths")].last_status == "partial"


def test_manual_all_invalid_records_failed_health_for_attempted_retailer(session_factory, tmp_path):
    seed_db(session_factory)
    manual_file = tmp_path / "manual.yml"
    manual_file.write_text(
        """
entries:
  - retailer: woolworths
    item: mangoes
    name: Broken manual entry
    observed_at: '2026-12-26T00:00:00+00:00'
"""
    )
    service = IngestionService(session_factory, settings=make_settings(tmp_path))
    service.register(ManualAdapter(manual_file))
    report = service.run_source("manual")
    assert report.status == "failed"
    assert report.offer_count == 0
    with session_factory() as session:
        health = {
            (h.source_id, h.retailer_id): h for h in session.scalars(select(SourceHealth)).all()
        }
        assert health[("manual", "woolworths")].last_status == "failed"
        assert session.scalar(select(func.count()).select_from(RetailerSku)) == 0


def test_manual_reimport_only_extends_freshness_when_observed_at_changes(session_factory, tmp_path):
    seed_db(session_factory)
    manual_file = tmp_path / "manual.yml"
    text = """
entries:
  - retailer: iga
    item: sourdough
    name: Sourdough loaf (manual)
    price_cents: 329
    pack_quantity: 1
    pack_unit: each
    observed_at: '2026-12-20T00:00:00+00:00'
"""
    manual_file.write_text(text)
    service = IngestionService(session_factory, settings=make_settings(tmp_path))
    service.register(ManualAdapter(manual_file))
    assert service.run_source("manual").observations_added == 1
    assert service.run_source("manual").observations_added == 0
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(PriceObservation)) == 1
        current = session.scalars(select(CurrentPrice)).one()
        assert current.observed_at == datetime(2026, 12, 20, tzinfo=timezone.utc)

    manual_file.write_text(text.replace("2026-12-20", "2026-12-26"))
    report = service.run_source("manual")
    assert report.observations_added == 1
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(PriceObservation)) == 2
        current = session.scalars(select(CurrentPrice)).one()
        assert current.observed_at == datetime(2026, 12, 26, tzinfo=timezone.utc)
        assert current.current_price_cents == 329


def test_run_counts_catalogue_tracked_and_manual_offers(session_factory, tmp_path):
    seed_db(session_factory)
    with session_factory() as session:
        sku = RetailerSku(
            retailer_id="coles",
            external_sku="409499",
            name="Kensington Pride Mangoes Medium",
            pack_quantity=Decimal("1"),
            pack_unit="each",
            active=True,
        )
        session.add(sku)
        session.flush()
        add_membership(session, sku)
        session.commit()

    adapter = FakeAdapter(
        payloads={
            "specials": [
                coles_offer(750),
                coles_offer(
                    700,
                    external_sku="999999",
                    name="Unmapped Coles Item 1 Each",
                ),
            ]
        }
    )
    service = IngestionService(
        session_factory,
        settings=make_settings(tmp_path),
        http_client=make_http_client(),
    )
    service.register(adapter)
    report = service.run_source("fake")
    assert report.offer_count == 2
    assert report.tracked_offer_count == 1
    assert report.catalogue_offer_count == 1
    assert report.manual_offer_count == 0
    with session_factory() as session:
        run = session.scalars(select(IngestionRun)).one()
        assert run.offer_count == 2
        assert run.tracked_offer_count == 1
        assert run.catalogue_offer_count == 1
        assert run.manual_offer_count == 0


def test_batched_persistence_flushes_new_skus_before_observations(
    session_factory, tmp_path, monkeypatch
):
    from cheapchop.ingestion import runner as runner_module

    seed_db(session_factory)
    monkeypatch.setattr(runner_module, "PERSIST_BATCH_SIZE", 2)
    payloads = [
        coles_offer(
            100 + index,
            external_sku=f"batch-{index}",
            name=f"Mango Batch {index}",
            product_url=f"https://www.coles.com.au/product/mango-batch-{index}",
        )
        for index in range(3)
    ]
    adapter = FakeAdapter(payloads={"specials": payloads})
    service = IngestionService(
        session_factory,
        settings=make_settings(tmp_path),
        http_client=make_http_client(),
    )
    service.register(adapter)

    first = service.run_source("fake")
    assert (first.status, first.offer_count, first.observations_added) == (
        "succeeded",
        3,
        3,
    )
    second = service.run_source("fake")
    assert (second.status, second.observations_added) == ("succeeded", 0)

    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(RetailerSku)) == 3
        assert session.scalar(select(func.count()).select_from(PriceObservation)) == 3
        assert session.scalar(select(func.count()).select_from(CurrentPrice)) == 3
        assert {c.current_price_cents for c in session.scalars(select(CurrentPrice)).all()} == {
            100,
            101,
            102,
        }


def test_reconcile_catalogue_absence_marks_missing_then_withdrawn(
    session_factory, tmp_path
):
    seed_db(session_factory)
    adapter = FakeAdapter(
        payloads={
            "specials": [
                coles_offer(100, external_sku="keep-me", name="Mango Keep"),
                coles_offer(200, external_sku="gone-me", name="Mango Gone"),
            ]
        }
    )
    service = IngestionService(
        session_factory,
        settings=make_settings(tmp_path),
        http_client=make_http_client(),
    )
    service.register(adapter)
    first = service.run_source("fake")
    assert first.status == "succeeded"

    adapter.payloads = {
        "specials": [coles_offer(100, external_sku="keep-me", name="Mango Keep")]
    }
    second = service.run_source("fake")
    assert second.status == "succeeded"
    assert service.reconcile_catalogue_absence(
        "fake", "coles", second.run_id
    ) == (1, 0)
    with session_factory() as session:
        gone = session.scalars(
            select(RetailerSku).where(RetailerSku.external_sku == "gone-me")
        ).one()
        assert gone.lifecycle_status == "missing"
        assert gone.active is True
        assert gone.missing_sweeps == 1
        kept = session.scalars(
            select(RetailerSku).where(RetailerSku.external_sku == "keep-me")
        ).one()
        assert kept.lifecycle_status == "active"

    third = service.run_source("fake")
    assert third.status == "succeeded"
    assert service.reconcile_catalogue_absence(
        "fake", "coles", third.run_id
    ) == (0, 1)
    with session_factory() as session:
        gone = session.scalars(
            select(RetailerSku).where(RetailerSku.external_sku == "gone-me")
        ).one()
        assert gone.lifecycle_status == "withdrawn"
        assert gone.active is False
        assert gone.removal_reason == "catalogue_absent"


def test_broad_runs_use_incremental_rebuild_unless_half_catalogue_touched(
    session_factory, tmp_path, monkeypatch
):
    import cheapchop.ingestion.runner as runner

    seed_db(session_factory)
    adapter = FakeAdapter(
        payloads={
            "specials": [
                coles_offer(750, external_sku=str(i), name=f"Test Loaf {i}", size_text="1 Each")
                for i in (1, 2, 3)
            ]
        }
    )
    service = IngestionService(
        session_factory, settings=make_settings(tmp_path), http_client=make_http_client()
    )
    service.register(adapter)
    assert service.run_source("fake").status == "succeeded"

    calls = []
    monkeypatch.setattr(
        runner,
        "rebuild_groups",
        lambda session, *, sku_ids=None: calls.append(sku_ids),
    )

    adapter.payloads = {
        "specials": [
            coles_offer(700, external_sku="1", name="Test Loaf 1", size_text="1 Each")
        ]
    }
    assert service.run_source("fake").status == "succeeded"
    assert len(calls) == 1
    assert calls[0] is not None and len(calls[0]) == 1

    adapter.payloads = {
        "specials": [
            coles_offer(700, external_sku="1", name="Test Loaf 1", size_text="1 Each"),
            coles_offer(700, external_sku="2", name="Test Loaf 2", size_text="1 Each"),
        ]
    }
    assert service.run_source("fake").status == "succeeded"
    assert calls[1] is None


def test_large_touch_sets_use_full_rebuild_before_half_catalogue(
    session_factory, tmp_path, monkeypatch
):
    import cheapchop.ingestion.runner as runner

    seed_db(session_factory)
    adapter = FakeAdapter(
        payloads={
            "specials": [
                coles_offer(750, external_sku=str(i), name=f"Test Loaf {i}", size_text="1 Each")
                for i in range(1, 11)
            ]
        }
    )
    service = IngestionService(
        session_factory, settings=make_settings(tmp_path), http_client=make_http_client()
    )
    service.register(adapter)
    assert service.run_source("fake").status == "succeeded"

    calls = []
    monkeypatch.setattr(
        runner,
        "rebuild_groups",
        lambda session, *, sku_ids=None: calls.append(sku_ids),
    )
    monkeypatch.setattr(runner, "FULL_REBUILD_SKU_THRESHOLD", 2)
    adapter.payloads = {
        "specials": [
            coles_offer(700, external_sku="1", name="Test Loaf 1", size_text="1 Each"),
            coles_offer(700, external_sku="2", name="Test Loaf 2", size_text="1 Each"),
        ]
    }
    assert service.run_source("fake").status == "succeeded"
    assert calls == [None]


def test_run_requests_stores_and_parses_each_page_before_moving_on(
    session_factory, tmp_path
):
    seed_db(session_factory)
    seen = []
    original_parse = FakeAdapter.parse

    def parse(self, response, request):
        seen.append((request.key, len(response.body)))
        return original_parse(self, response, request)

    FakeAdapter.parse = parse
    try:
        adapter = FakeAdapter(
            requests=[],
            payloads={"specials": [coles_offer(750)]},
            include_product_refresh=False,
        )
        from cheapchop.ingestion.schemas import FetchRequest

        adapter.requests = [
            FetchRequest(key="a", url="https://example.test/a", kind="specials"),
            FetchRequest(key="b", url="https://example.test/b", kind="specials"),
        ]
        service = IngestionService(
            session_factory, settings=make_settings(tmp_path), http_client=make_http_client()
        )
        service.register(adapter)
        report = service.run_source("fake")
    finally:
        FakeAdapter.parse = original_parse

    assert report.status == "succeeded"
    assert seen == [("a", len("<html>ok</html>")), ("b", len("<html>ok</html>"))]
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(RawDocument)) == 2

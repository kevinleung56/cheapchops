from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from sqlalchemy import select

from cheapchop.adapters.coles import ColesAdapter
from cheapchop.catalogue.seed import load_seed
from cheapchop.ingestion.runner import IngestionService
from cheapchop.ingestion.adapters.base import PlanContext
from cheapchop.ingestion.scheduler import IngestionScheduler, SchedulePolicy
from cheapchop.ingestion.schemas import FetchRequest
from cheapchop.models import (
    CatalogSkuPresence,
    CatalogSweep,
    ProductGroupMembership,
    RetailerSku,
    SourceSchedule,
)
from cheapchop.settings import Settings

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "coles"
SEED = Path(__file__).resolve().parents[1] / "config" / "seed" / "canonical_items.yml"
BASE = "https://www.coles.com.au"
NOW = datetime(2026, 12, 26, 4, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self, now: datetime = NOW):
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def _listing(ids: set[str]) -> str:
    text = (FIXTURES / "listing.html").read_text()
    match = re.search(
        r'(<script id="__NEXT_DATA__"[^>]*>)(.*?)(</script>)', text, re.DOTALL
    )
    assert match is not None
    data = json.loads(match.group(2))
    results = data["props"]["pageProps"]["searchResults"]["results"]
    by_id = {
        str(item["id"]): item for item in results if item.get("id") is not None
    }
    data["props"]["pageProps"]["searchResults"]["results"] = [
        by_id[item_id] for item_id in ids if item_id in by_id
    ]
    return text[: match.start(2)] + json.dumps(data) + text[match.end(2) :]


def test_sweep_baseline_missing_then_verified_withdrawal(session_factory, tmp_path):
    with session_factory() as session:
        load_seed(session, SEED)
    clock = Clock()
    state = {
        "page1": {"5191256", "5485993"},
        "page2": {"5191256", "5485993"},
        "product_status": 404,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.startswith(f"{BASE}/browse/fruit-vegetables"):
            ids = state["page2"] if "page=2" in url else state["page1"]
            return httpx.Response(
                200, text=_listing(ids), headers={"content-type": "text/html"}
            )
        if url.startswith(f"{BASE}/product/"):
            return httpx.Response(
                state["product_status"],
                text="<html>missing</html>",
                headers={"content-type": "text/html"},
            )
        return httpx.Response(404, text="not found")

    settings = Settings(
        raw_data_dir=tmp_path / "raw",
        fetch_min_delay_seconds=0,
        fetch_max_retries=0,
        config_dir=tmp_path / "config",
    )
    service = IngestionService(
        session_factory,
        settings=settings,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        clock=clock,
    )
    adapter = ColesAdapter(
        config={
            "base_url": BASE,
            "browse_paths": [{"path": "/browse/fruit-vegetables", "pages": 2}],
            "enable_search": False,
        }
    )
    service.register(adapter)
    requests = adapter.plan_requests(PlanContext())
    browse = [request for request in requests if request.kind == "browse"]
    assert len(browse) == 2
    assert {request.catalog_scope for request in browse} == {"coles:browse:all"}

    # First complete sweep is the baseline: both pages succeeded, two SKUs seen.
    first = service.run_requests("coles", browse)
    assert first.status == "succeeded"
    assert first.offer_count == 2
    with session_factory() as session:
        sweeps = session.scalars(select(CatalogSweep)).all()
        assert len(sweeps) == 1
        assert sweeps[0].status == "complete"
        assert sweeps[0].expected_pages == 2
        assert sweeps[0].succeeded_pages == 2
        assert sweeps[0].total_results == 4
        presence = session.scalars(select(CatalogSkuPresence)).all()
        assert len(presence) == 2
        assert all(row.missing_sweeps == 0 for row in presence)
        skus = session.scalars(select(RetailerSku)).all()
        assert {sku.lifecycle_status for sku in skus} == {"active"}

    # Second complete sweep drops one product: missing only, not withdrawn.
    state["page1"] = {"5191256"}
    state["page2"] = set()
    second = service.run_requests("coles", browse)
    assert second.status == "succeeded"
    assert second.offer_count == 1
    with session_factory() as session:
        removed = session.scalars(
            select(RetailerSku).where(RetailerSku.external_sku == "5485993")
        ).one()
        assert removed.active is True
        assert removed.lifecycle_status == "missing"
        assert removed.missing_sweeps == 1
        assert removed.missing_since is not None
        kept = session.scalars(
            select(RetailerSku).where(RetailerSku.external_sku == "5191256")
        ).one()
        assert kept.lifecycle_status == "active"
        assert kept.missing_sweeps == 0

    # Third complete sweep missing again: second missing sweep triggers verification.
    third = service.run_requests("coles", browse)
    assert third.status == "succeeded"
    with session_factory() as session:
        removed = session.scalars(
            select(RetailerSku).where(RetailerSku.external_sku == "5485993")
        ).one()
        assert removed.lifecycle_status == "missing"
        assert removed.missing_sweeps == 2
        assert removed.product_url is not None
        run = SourceSchedule(
            source_id="coles",
            last_discovery_success_at=NOW - timedelta(minutes=5),
            consecutive_successes=0,
            consecutive_failures=0,
            cooldown_level=0,
            runs_attempted=0,
            runs_succeeded=0,
            runs_blocked=0,
        )
        session.add(run)
        session.commit()

    policy = SchedulePolicy.from_dict(
        {
            "mode": "adaptive",
            "discovery_interval_minutes": 720,
            "product_refresh_after_minutes": 1440,
            "browse_refresh_minutes": 20160,
            "min_spacing_minutes": 1,
            "withdraw_after_missing_sweeps": 2,
            "jitter_ratio": 0,
        }
    )
    scheduler = IngestionScheduler(
        session_factory, service, {"coles": policy}, clock=clock
    )
    verified = scheduler.tick_source("coles")
    assert verified.action == "ran"
    assert verified.request_kind == "verify"
    assert verified.request_key == "verify:5485993"
    assert verified.report is not None
    assert verified.report.status == "succeeded"
    assert verified.report.verified_missing == 1

    with session_factory() as session:
        removed = session.scalars(
            select(RetailerSku).where(RetailerSku.external_sku == "5485993")
        ).one()
        assert removed.active is False
        assert removed.lifecycle_status == "withdrawn"
        assert removed.withdrawn_at is not None
        assert removed.removal_reason == "product_page_not_found"
        active_memberships = session.scalars(
            select(ProductGroupMembership).where(
                ProductGroupMembership.retailer_sku_id == removed.id,
                ProductGroupMembership.active.is_(True),
            )
        ).all()
        assert active_memberships == []

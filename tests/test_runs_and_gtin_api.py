from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from cheapchop.api.app import create_app
from cheapchop.models import IngestionRun
from cheapchop.settings import Settings

from .helpers import add_offer


@pytest.fixture
def client(session_factory, tmp_path):
    settings = Settings(raw_data_dir=tmp_path / "raw", config_dir=tmp_path / "config")
    app = create_app(settings=settings, session_factory=session_factory)
    with TestClient(app) as test_client:
        yield test_client


def test_runs_endpoint_lists_recent_runs_with_tier_counts(client, session_factory):
    now = datetime.now(timezone.utc)
    with session_factory() as session:
        for index in range(3):
            session.add(
                IngestionRun(
                    source_id=f"source-{index}",
                    adapter_version="v1",
                    parser_version=1,
                    source_type="retailer_page",
                    status="succeeded",
                    started_at=now - timedelta(minutes=index),
                    finished_at=now - timedelta(minutes=index) + timedelta(seconds=10),
                    request_count=index + 1,
                    raw_document_count=index + 1,
                    offer_count=10 * index,
                    tracked_offer_count=1,
                    catalogue_offer_count=9 * index,
                    manual_offer_count=0,
                    error_count=0,
                )
            )
        session.commit()

    response = client.get("/v1/runs", params={"limit": 2})
    assert response.status_code == 200
    payload = response.json()
    assert [run["source_id"] for run in payload["runs"]] == ["source-0", "source-1"]
    newest = payload["runs"][0]
    assert newest["status"] == "succeeded"
    assert newest["request_count"] == 1
    assert newest["offer_count"] == 0
    assert newest["tracked_offer_count"] == 1
    assert newest["catalogue_offer_count"] == 0
    assert newest["manual_offer_count"] == 0
    assert newest["started_at"]
    assert newest["finished_at"]

    assert client.get("/v1/runs", params={"limit": 0}).status_code == 422
    assert client.get("/v1/runs", params={"limit": 500}).status_code == 422


def test_products_search_matches_normalised_gtin(client, session_factory):
    now = datetime.now(timezone.utc)
    with session_factory() as session:
        sku, _ = add_offer(
            session,
            retailer_id="woolworths",
            external_sku="ww-barcode-1",
            name="Oat Milk Barista 1L",
            price_cents=350,
            pack_quantity=1,
            pack_unit="L",
            gtin="9300675024391",
            observed_at=now,
            last_checked_at=now,
        )
        session.commit()

    for query in ("9300675024391", "9300 675 024391", "9300-675-024391"):
        response = client.get("/v1/products", params={"q": query})
        assert response.status_code == 200
        products = response.json()["products"]
        assert [p["public_id"] for p in products] == [sku.public_id], query

    assert client.get("/v1/products", params={"q": "9999999999999"}).json()["products"] == []


def test_openapi_documents_main_examples(client):
    spec = client.get("/openapi.json").json()
    for path in ("/v1/runs", "/v1/groups", "/v1/groups/{slug}/prices", "/v1/products", "/v1/products/{public_id}/history"):
        assert path in spec["paths"]
        responses = spec["paths"][path]["get"]["responses"]
        assert "200" in responses
        content = responses["200"].get("content", {})
        assert "application/json" in content
        # Examples/examples are required on main endpoints for API polish.
        schema_or_example = content["application/json"]
        assert (
            "example" in schema_or_example
            or "examples" in schema_or_example
            or "examples" in schema_or_example.get("schema", {})
        ), path

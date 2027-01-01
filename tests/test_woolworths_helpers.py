from __future__ import annotations

import os
import stat
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from cheapchop.ingestion.adapters.base import ParseError
from cheapchop.ingestion.woolworths import (
    DEFAULT_API_VERSION,
    DEFAULT_BASE_URL,
    DEFAULT_STATE,
    WOOLWORTHS_RUNTIME_FILENAME,
    WoolworthsRuntimeConfig,
    build_catalogue_query,
    build_catalogue_request,
    extract_storefront_token,
    load_woolworths_runtime,
    parse_catalogue_payload,
    refresh_woolworths_runtime,
    save_woolworths_runtime,
)

TOKEN_HTML = (
    "<html><head><script id=\"shopify-features\" type=\"application/json\">"
    '{"accessToken":"abc123","domain":"browse.woolworths.com.au","shopId":72306360371}'
    "</script></head><body>ok</body></html>"
)


def _client(status: int, body: str) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status,
            text=body,
            headers={"content-type": "text/html; charset=utf-8"},
        )

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_extract_storefront_token_reads_shopify_features_script():
    assert extract_storefront_token(TOKEN_HTML) == "abc123"
    assert extract_storefront_token("<html><body>nothing</body></html>") is None
    assert extract_storefront_token("") is None


def test_runtime_cache_roundtrip_and_permissions(tmp_path):
    path = tmp_path / "state" / WOOLWORTHS_RUNTIME_FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o755)
    runtime = WoolworthsRuntimeConfig(storefront_access_token="tok-1")

    save_woolworths_runtime(path, runtime)

    assert load_woolworths_runtime(path) == runtime
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(path.parent).st_mode) == 0o700
    assert load_woolworths_runtime(tmp_path / "missing.json") is None
    path.write_text("{not json")
    assert load_woolworths_runtime(path) is None


def test_build_catalogue_query_includes_limit_tag_filter_and_cursor():
    query = build_catalogue_query(state=DEFAULT_STATE, page_size=250, after=None)

    assert 'products(first: 250, query: "tag:ww-range-nsw")' in query
    for token in (
        "sku",
        "barcode",
        "price { amount }",
        "compareAtPrice { amount }",
        "unitPrice { amount }",
        "unitPriceMeasurement",
        "pageInfo { hasNextPage endCursor }",
        "onlineStoreUrl",
        "featuredImage",
        "tags",
    ):
        assert token in query
    assert "after:" not in query
    assert build_catalogue_query(state="NSW", page_size=999, after=None).startswith(
        '{ products(first: 250, query: "tag:ww-range-nsw")'
    )
    for state in ("", "all", None):
        assert "query:" not in build_catalogue_query(
            state=state, page_size=25, after=None
        )
    assert 'query: "tag:ww-range-vic"' in build_catalogue_query(
        state="vic", page_size=25, after=None
    )
    with_cursor = build_catalogue_query(state="NSW", page_size=25, after="cur+1/=")
    assert 'after: "cur+1/="' in with_cursor


def test_build_catalogue_request_is_encoded_get():
    request = build_catalogue_request(
        base_url=DEFAULT_BASE_URL.rstrip("/"),
        api_version=DEFAULT_API_VERSION,
        token="tok",
        state="NSW",
        page_size=250,
        after=None,
        page=1,
    )

    assert request.key == "woolworths:catalogue:page=1"
    assert request.kind == "catalogue"
    assert request.method == "GET"
    assert request.url.startswith(
        f"{DEFAULT_BASE_URL}/api/{DEFAULT_API_VERSION}/graphql.json?query="
    )
    parsed = urlparse(request.url)
    decoded = parse_qs(parsed.query)["query"][0]
    assert decoded == build_catalogue_query(state="NSW", page_size=250, after=None)
    assert request.headers == {
        "Accept": "application/json",
        "X-Shopify-Storefront-Access-Token": "tok",
    }

    later = build_catalogue_request(
        base_url=DEFAULT_BASE_URL,
        api_version=DEFAULT_API_VERSION,
        token="tok",
        state="NSW",
        page_size=250,
        after="next-cursor",
        page=3,
    )
    assert later.key == "woolworths:catalogue:page=3"
    assert parse_qs(urlparse(later.url).query)["query"][0].count('after: "next-cursor"') == 1


def test_parse_catalogue_payload_errors():
    valid = {"nodes": [], "pageInfo": {"hasNextPage": False}}
    assert (
        parse_catalogue_payload(
            '{"data":{"products":{"nodes":[],"pageInfo":{"hasNextPage":false}}}}'
        )
        == valid
    )

    with pytest.raises(ParseError, match="not valid JSON"):
        parse_catalogue_payload("<html>not json</html>")
    with pytest.raises(ParseError, match="Woolworths GraphQL error"):
        parse_catalogue_payload('{"errors":[{"message":"boom"}]}')
    with pytest.raises(ParseError, match="products"):
        parse_catalogue_payload('{"data":{}}')


@pytest.mark.parametrize(
    ("errors", "expected"),
    [
        ("Invalid API key", "Invalid API key"),
        ({"message": "Unauthorized"}, "Unauthorized"),
    ],
)
def test_parse_catalogue_payload_handles_non_list_errors(errors, expected):
    import json

    with pytest.raises(ParseError, match=expected):
        parse_catalogue_payload(json.dumps({"errors": errors}))


def test_refresh_woolworths_runtime_saves_token_and_rejects_failures(tmp_path):
    path = tmp_path / "state" / WOOLWORTHS_RUNTIME_FILENAME
    with _client(200, TOKEN_HTML) as client:
        runtime = refresh_woolworths_runtime(
            base_url=DEFAULT_BASE_URL,
            runtime_path=path,
            user_agent="cheapchop-test",
            client=client,
        )
    assert runtime == WoolworthsRuntimeConfig(storefront_access_token="abc123")
    assert load_woolworths_runtime(path) == runtime
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600

    with _client(429, "Too many requests") as client:
        with pytest.raises(ParseError, match="HTTP 429"):
            refresh_woolworths_runtime(
                base_url=DEFAULT_BASE_URL,
                runtime_path=path,
                user_agent="cheapchop-test",
                client=client,
            )
    with _client(200, "<html>no token here</html>") as client:
        with pytest.raises(ParseError, match="token"):
            refresh_woolworths_runtime(
                base_url=DEFAULT_BASE_URL,
                runtime_path=path,
                user_agent="cheapchop-test",
                client=client,
            )


def test_refresh_woolworths_runtime_without_persist_does_not_write(tmp_path):
    path = tmp_path / "state" / WOOLWORTHS_RUNTIME_FILENAME
    with _client(200, TOKEN_HTML) as client:
        runtime = refresh_woolworths_runtime(
            base_url=DEFAULT_BASE_URL,
            runtime_path=path,
            user_agent="cheapchop-test",
            client=client,
            persist=False,
        )
    assert runtime == WoolworthsRuntimeConfig(storefront_access_token="abc123")
    assert not path.exists()

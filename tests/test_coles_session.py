import http.cookiejar
import json
import os
import stat
import tempfile
import urllib.request
from datetime import datetime, timezone

import pytest

from cheapchop.ingestion import coles_session as coles_session_module
from cheapchop.ingestion.coles_session import (
    BootstrapError,
    ChallengeBootstrapResult,
    ColesSessionClient,
    CookieStore,
    cookie_records_from_jar,
    is_coles_cookie_domain,
    load_cookie_records_into_jar,
)
from cheapchop.ingestion.schemas import FetchRequest
from cheapchop.settings import Settings

CHALLENGE_BODY = (
    b"<html><head><title>Pardon Our Interruption</title></head>"
    b"<body>_Incapsula_Resource</body></html>"
)
REAL_BODY = b'<html><script id="__NEXT_DATA__">{"props": {}}</script></html>'
FIXED_NOW = datetime(2026, 12, 28, 1, 2, 3, tzinfo=timezone.utc)


class FakeResponse:
    def __init__(
        self,
        status_code=200,
        body=REAL_BODY,
        url="https://www.coles.com.au/browse/all?page=1",
        content_type="text/html; charset=utf-8",
    ):
        self.status_code = status_code
        self.url = url
        self.content = body
        self.headers = {"content-type": content_type}


class FakeCookies:
    def __init__(self):
        self.jar = http.cookiejar.CookieJar()


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.cookies = FakeCookies()

    def get(self, url, headers=None, timeout=None):
        self.calls.append({"url": url, "headers": dict(headers or {}), "timeout": timeout})
        if not self.responses:
            raise AssertionError("unexpected request")
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


class FakeRequestError(Exception):
    pass


class FakeBootstrapper:
    def __init__(self, cookies=None, error=None):
        self.cookies = (
            cookies
            if cookies is not None
            else [
                {
                    "name": "reese84",
                    "value": "token",
                    "domain": ".coles.com.au",
                    "path": "/",
                    "expires": 1893456000.0,
                    "secure": True,
                    "httpOnly": True,
                }
            ]
        )
        self.error = error
        self.calls = 0

    def bootstrap(self):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return [dict(cookie) for cookie in self.cookies]


class FakePageBootstrapper(FakeBootstrapper):
    def __init__(self, *, body=REAL_BODY, **kwargs):
        super().__init__(**kwargs)
        self.body = body
        self.page_urls = []
        self.seeded_cookies = []

    def bootstrap_page(self, url, cookies=None):
        self.page_urls.append(url)
        self.seeded_cookies.append(list(cookies or []))
        self.calls += 1
        if self.error is not None:
            raise self.error
        return ChallengeBootstrapResult(
            cookies=[dict(cookie) for cookie in self.cookies],
            body=self.body,
            url=url,
            content_type="text/html; charset=utf-8",
        )


def _request(kind="browse"):
    return FetchRequest(
        key="browse:all:1",
        url="https://www.coles.com.au/browse/all?page=1",
        kind=kind,
    )


def _client(tmp_path, session, *, bootstrap=None, settings=None, sleep=None):
    kwargs = {}
    if sleep is not None:
        kwargs["sleep"] = sleep
    return ColesSessionClient(
        settings=settings or Settings(fetch_max_retries=0),
        state_path=tmp_path / "state" / "coles_cookies.json",
        bootstrap=bootstrap,
        session_factory=lambda: session,
        clock=lambda: FIXED_NOW,
        **kwargs,
    )


def _cookie_names(jar):
    return [cookie.name for cookie in jar]


def _record(name="incap_ses_1", **overrides):
    record = {
        "name": name,
        "value": "v",
        "domain": ".coles.com.au",
        "path": "/",
        "expires": None,
        "secure": True,
        "httpOnly": True,
    }
    record.update(overrides)
    return record


def test_cookie_records_roundtrip_jar_helpers():
    jar = http.cookiejar.CookieJar()
    load_cookie_records_into_jar(
        jar,
        [
            {
                "name": "reese84",
                "value": "abc",
                "domain": ".coles.com.au",
                "path": "/",
                "expires": 1893456000.0,
                "secure": True,
                "httpOnly": True,
            },
            {
                "name": "foreign",
                "value": "x",
                "domain": "evilcoles.com.au",
                "path": "/",
                "expires": None,
                "secure": False,
                "httpOnly": False,
            },
        ],
    )
    records = cookie_records_from_jar(jar)
    assert len(records) == 1
    assert records[0]["name"] == "reese84"
    assert records[0]["value"] == "abc"
    assert records[0]["domain"] == ".coles.com.au"
    assert records[0]["httpOnly"] is True
    assert set(records[0]) == {"name", "value", "domain", "path", "expires", "secure", "httpOnly"}


def test_fetch_returns_real_page_and_persists_session_cookies(tmp_path):
    session = FakeSession([FakeResponse(body=REAL_BODY)])
    load_cookie_records_into_jar(
        session.cookies.jar,
        [
            {
                "name": "incap_ses_1",
                "value": "session-value",
                "domain": ".coles.com.au",
                "path": "/",
                "expires": None,
                "secure": True,
                "httpOnly": True,
            }
        ],
    )
    bootstrap = FakeBootstrapper()
    settings = Settings(fetch_max_retries=0)
    client = _client(tmp_path, session, bootstrap=bootstrap, settings=settings)
    assert client.bootstrap is bootstrap

    result = client.fetch(_request())

    assert result.response is not None
    assert result.response.status_code == 200
    assert result.response.body == REAL_BODY
    assert result.response.url == "https://www.coles.com.au/browse/all?page=1"
    assert result.response.content_type == "text/html; charset=utf-8"
    assert result.response.fetched_at == FIXED_NOW
    assert result.error is None
    assert result.note is None
    assert result.blocked_hint is False
    assert len(session.calls) == 1
    assert session.calls[0]["headers"]["Accept-Language"] == "en-AU,en;q=0.9"
    assert session.calls[0]["timeout"] == settings.fetch_timeout_seconds
    assert bootstrap.calls == 0
    saved = CookieStore(tmp_path / "state" / "coles_cookies.json").load()
    assert any(c["name"] == "incap_ses_1" and c["value"] == "session-value" for c in saved)


def test_challenge_bootstraps_once_imports_cookies_and_retries(tmp_path):
    session = FakeSession([FakeResponse(body=CHALLENGE_BODY), FakeResponse(body=REAL_BODY)])
    bootstrap = FakeBootstrapper()
    client = _client(tmp_path, session, bootstrap=bootstrap)

    result = client.fetch(_request())

    assert len(session.calls) == 2
    assert bootstrap.calls == 1
    assert "reese84" in _cookie_names(session.cookies.jar)
    assert result.response is not None
    assert result.response.body == REAL_BODY
    assert result.error is None
    assert result.blocked_hint is False
    saved = CookieStore(tmp_path / "state" / "coles_cookies.json").load()
    assert any(c["name"] == "reese84" and c["value"] == "token" for c in saved)


def test_challenge_browser_fetches_target_page_and_skips_curl_retry(tmp_path):
    session = FakeSession([FakeResponse(body=CHALLENGE_BODY)])
    load_cookie_records_into_jar(
        session.cookies.jar,
        [_record("incap_ses_1", value="existing")],
    )
    bootstrap = FakePageBootstrapper()
    client = _client(tmp_path, session, bootstrap=bootstrap)
    request = _request()

    result = client.fetch(request)

    assert bootstrap.calls == 1
    assert bootstrap.page_urls == [request.url]
    assert [cookie["name"] for cookie in bootstrap.seeded_cookies[0]] == [
        "incap_ses_1"
    ]
    assert len(session.calls) == 1
    assert "reese84" in _cookie_names(session.cookies.jar)
    assert result.response is not None
    assert result.response.body == REAL_BODY
    assert result.response.url == request.url
    assert result.response.status_code == 200
    assert result.response.content_type == "text/html; charset=utf-8"
    assert result.error is None
    assert result.blocked_hint is False
    saved = CookieStore(tmp_path / "state" / "coles_cookies.json").load()
    assert any(c["name"] == "reese84" and c["value"] == "token" for c in saved)


def test_challenge_browser_challenge_body_is_blocked_hint(tmp_path):
    session = FakeSession([FakeResponse(body=CHALLENGE_BODY)])
    bootstrap = FakePageBootstrapper(body=CHALLENGE_BODY)
    client = _client(tmp_path, session, bootstrap=bootstrap)

    result = client.fetch(_request())

    assert len(session.calls) == 1
    assert result.blocked_hint is True
    assert result.note == "challenge persisted after browser fetch"


def test_product_challenge_uses_browser_cookies_then_curl_for_status_semantics(tmp_path):
    session = FakeSession(
        [
            FakeResponse(body=CHALLENGE_BODY),
            FakeResponse(status_code=404, body=b"not found"),
        ]
    )
    bootstrap = FakePageBootstrapper()
    client = _client(tmp_path, session, bootstrap=bootstrap)
    request = _request(kind="product")

    result = client.fetch(request)

    assert bootstrap.page_urls == [request.url]
    assert len(session.calls) == 2
    assert "reese84" in _cookie_names(session.cookies.jar)
    assert result.response is not None
    assert result.response.status_code == 404
    assert result.error == "HTTP 404"
    assert result.blocked_hint is False


def test_challenge_persisting_after_bootstrap_is_blocked_hint(tmp_path):
    session = FakeSession([FakeResponse(body=CHALLENGE_BODY), FakeResponse(body=CHALLENGE_BODY)])
    bootstrap = FakeBootstrapper()
    client = _client(tmp_path, session, bootstrap=bootstrap)

    result = client.fetch(_request())

    assert bootstrap.calls == 1
    assert len(session.calls) == 2
    assert result.response is not None
    assert result.response.body == CHALLENGE_BODY
    assert result.error is None
    assert result.blocked_hint is True
    assert result.note == "challenge persisted after browser bootstrap"


def test_bootstrap_error_returns_original_challenge_with_note(tmp_path):
    session = FakeSession([FakeResponse(body=CHALLENGE_BODY)])
    bootstrap = FakeBootstrapper(error=BootstrapError("chrome missing"))
    client = _client(tmp_path, session, bootstrap=bootstrap)

    result = client.fetch(_request())

    assert len(session.calls) == 1
    assert bootstrap.calls == 1
    assert result.response is not None
    assert result.response.body == CHALLENGE_BODY
    assert result.error is None
    assert result.blocked_hint is True
    assert "chrome missing" in result.note


def test_imperva_403_incident_body_is_blocked_hint_not_fetch_error(tmp_path):
    session = FakeSession([FakeResponse(status_code=403, body=CHALLENGE_BODY)])
    client = _client(
        tmp_path,
        session,
        bootstrap=None,
        settings=Settings(fetch_max_retries=2),
    )

    result = client.fetch(_request())

    assert len(session.calls) == 1
    assert result.response is not None
    assert result.error is None
    assert result.blocked_hint is True


def test_only_one_bootstrap_per_run_and_begin_run_resets(tmp_path):
    session = FakeSession(
        [
            FakeResponse(body=CHALLENGE_BODY),
            FakeResponse(body=REAL_BODY),
            FakeResponse(body=CHALLENGE_BODY),
            FakeResponse(body=CHALLENGE_BODY),
            FakeResponse(body=REAL_BODY),
        ]
    )
    bootstrap = FakeBootstrapper()
    client = _client(tmp_path, session, bootstrap=bootstrap)

    first = client.fetch(_request())
    assert first.blocked_hint is False
    assert bootstrap.calls == 1

    second = client.fetch(_request())
    assert second.response is not None
    assert second.error is None
    assert second.blocked_hint is True
    assert second.note == "browser bootstrap already attempted this run"
    assert bootstrap.calls == 1
    assert len(session.calls) == 3

    client.begin_run()
    third = client.fetch(_request())
    assert third.blocked_hint is False
    assert third.response is not None
    assert third.response.body == REAL_BODY
    assert bootstrap.calls == 2
    assert len(session.calls) == 5


def test_transient_503_retries_then_succeeds(tmp_path):
    session = FakeSession([FakeResponse(status_code=503, body=b"<html>busy</html>"), FakeResponse(body=REAL_BODY)])
    sleeps = []
    client = _client(
        tmp_path,
        session,
        settings=Settings(fetch_max_retries=1),
        sleep=sleeps.append,
    )

    result = client.fetch(_request())

    assert len(session.calls) == 2
    assert sleeps == [0.5]
    assert result.response is not None
    assert result.response.body == REAL_BODY
    assert result.error is None
    assert result.blocked_hint is False


def test_request_exception_returns_fetch_error(tmp_path):
    session = FakeSession([FakeRequestError("boom")])
    client = _client(tmp_path, session, settings=Settings(fetch_max_retries=0))

    result = client.fetch(_request())

    assert result.response is None
    assert result.error is not None
    assert "FakeRequestError" in result.error
    assert "boom" in result.error
    assert result.blocked_hint is False


def test_non_challenge_http_error_returns_response_and_error(tmp_path):
    session = FakeSession([FakeResponse(status_code=404, body=b"<html>missing</html>")])
    client = _client(tmp_path, session)

    result = client.fetch(_request())

    assert result.response is not None
    assert result.response.status_code == 404
    assert result.error == "HTTP 404"
    assert result.blocked_hint is False


def test_construction_does_not_import_curl_cffi(tmp_path, monkeypatch):
    import builtins

    real_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        if name == "curl_cffi" or name.startswith("curl_cffi."):
            raise AssertionError("curl_cffi imported before first fetch")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    client = ColesSessionClient(
        settings=Settings(fetch_max_retries=0),
        state_path=tmp_path / "state" / "coles_cookies.json",
    )
    assert client.bootstrap is None


def test_cookie_store_roundtrip_filters_domains_and_sets_permissions(tmp_path):
    path = tmp_path / "state" / "coles_cookies.json"
    store = CookieStore(path)
    store.save([
        {"name": "reese84", "value": "abc", "domain": ".coles.com.au", "path": "/", "expires": 1893456000.0, "secure": True, "httpOnly": True},
        {"name": "other", "value": "x", "domain": "evilcoles.com.au", "path": "/", "expires": None, "secure": True, "httpOnly": False},
    ])
    loaded = store.load()
    assert [c["name"] for c in loaded] == ["reese84"]
    assert set(loaded[0]) == {"name", "value", "domain", "path", "expires", "secure", "httpOnly"}
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_cookie_store_missing_and_corrupt_files_load_empty(tmp_path):
    store = CookieStore(tmp_path / "missing.json")
    assert store.load() == []
    bad = tmp_path / "bad.json"
    bad.write_text("not json")
    assert CookieStore(bad).load() == []
    bad.write_text('{"not": "a list"}')
    assert CookieStore(bad).load() == []


def test_coles_cookie_domain_matching():
    assert is_coles_cookie_domain("coles.com.au")
    assert is_coles_cookie_domain(".coles.com.au")
    assert is_coles_cookie_domain(".www.coles.com.au")
    assert not is_coles_cookie_domain("evilcoles.com.au")
    assert not is_coles_cookie_domain("coles.com.au.evil.com")
    assert not is_coles_cookie_domain(None)


@pytest.mark.parametrize("expires", [-1, 0, -123.5])
def test_load_cookie_records_treats_non_positive_expiry_as_session(expires):
    jar = http.cookiejar.CookieJar()
    load_cookie_records_into_jar(jar, [_record(expires=expires)])

    cookies = list(jar)
    assert len(cookies) == 1
    assert cookies[0].expires is None
    assert cookies[0].discard is True


@pytest.mark.parametrize("expires", [-1, 0, None])
def test_session_cookie_survives_curl_cffi_jar_and_is_sent(expires):
    from curl_cffi import requests as curl_requests

    session = curl_requests.Session(impersonate="chrome")
    load_cookie_records_into_jar(
        session.cookies.jar,
        [
            _record(name="incap_ses_1", value="v", expires=expires),
            _record(name="reese84", value="tok", expires=1893456000.0),
        ],
    )

    assert "incap_ses_1" in [cookie.name for cookie in session.cookies.jar]
    req = urllib.request.Request("https://www.coles.com.au/")
    session.cookies.jar.add_cookie_header(req)
    header = req.get_header("Cookie") or ""
    assert "incap_ses_1=v" in header
    assert "reese84=tok" in header

    morsels = session.cookies.get_cookies_for_curl(
        urllib.request.Request("https://www.coles.com.au/")
    )
    assert "incap_ses_1" in [morsel.name for morsel in morsels]
    assert "incap_ses_1" in [cookie.name for cookie in session.cookies.jar]


@pytest.mark.parametrize(
    "bad_record",
    [
        _record(name="bad-path-list", path=["/"]),
        _record(name="bad-path-dict", path={"/": True}),
        _record(name="bad-expiry-str", expires="tomorrow"),
        _record(name="bad-expiry-list", expires=[1893456000]),
        _record(name="bad-expiry-bool", expires=True),
        _record(name="bad-expiry-nan", expires=float("nan")),
        _record(name="bad-expiry-inf", expires=float("inf")),
    ],
    ids=[
        "path-list",
        "path-dict",
        "expiry-str",
        "expiry-list",
        "expiry-bool",
        "expiry-nan",
        "expiry-inf",
    ],
)
def test_corrupt_cookie_records_are_skipped_and_valid_sibling_loads(tmp_path, bad_record):
    valid = _record(name="reese84", value="tok", expires=1893456000.0)
    path = tmp_path / "state" / "coles_cookies.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps([bad_record, valid]))

    loaded = CookieStore(path).load()

    assert [record["name"] for record in loaded] == ["reese84"]
    jar = http.cookiejar.CookieJar()
    load_cookie_records_into_jar(jar, [bad_record, valid])
    load_cookie_records_into_jar(jar, loaded)
    assert {cookie.name for cookie in jar} == {"reese84"}


@pytest.mark.parametrize(
    ("flags", "expected_secure", "expected_http_only"),
    [
        ({"secure": "true", "httpOnly": "false"}, True, False),
        ({"secure": "False", "httpOnly": "True"}, False, True),
        ({"secure": 1, "httpOnly": "yes"}, True, True),
        ({"secure": [], "httpOnly": [1]}, False, True),
    ],
    ids=["strings", "strings-mixed-case", "truthy-values", "containers"],
)
def test_corrupt_cookie_boolean_flags_are_coerced(
    tmp_path, flags, expected_secure, expected_http_only
):
    record = _record(name="reese84", **flags)
    path = tmp_path / "coles_cookies.json"
    path.write_text(json.dumps([record]))

    loaded = CookieStore(path).load()

    assert len(loaded) == 1
    assert loaded[0]["secure"] is expected_secure
    assert loaded[0]["httpOnly"] is expected_http_only
    jar = http.cookiejar.CookieJar()
    load_cookie_records_into_jar(jar, [record])
    assert [cookie.name for cookie in jar] == ["reese84"]


@pytest.mark.parametrize("http_only", [True, False])
def test_cookie_records_from_jar_reads_curl_cffi_http_only_rest(http_only):
    from curl_cffi.requests.cookies import CurlMorsel

    jar = http.cookiejar.CookieJar()
    cookie = CurlMorsel(
        name="incap_ses_1",
        value="v",
        hostname=".coles.com.au",
        subdomains=True,
        path="/",
        secure=True,
        expires=1893456000,
        http_only=http_only,
    ).to_cookiejar_cookie()
    jar.set_cookie(cookie)

    records = cookie_records_from_jar(jar)

    assert records[0]["httpOnly"] is http_only


def test_cookie_store_save_failure_does_not_abort_fetch(tmp_path):
    class FailingStore:
        def __init__(self):
            self.save_calls = 0

        def load(self):
            return []

        def save(self, cookies):
            self.save_calls += 1
            raise OSError("disk full")

    session = FakeSession([FakeResponse(body=REAL_BODY)])
    client = _client(tmp_path, session)
    store = FailingStore()
    client._cookie_store = store

    result = client.fetch(_request())

    assert store.save_calls == 1
    assert result.response is not None
    assert result.response.body == REAL_BODY
    assert result.error is None


def test_cookie_store_save_failure_does_not_abort_bootstrap_retry(tmp_path):
    class FailingStore:
        def load(self):
            return []

        def save(self, cookies):
            raise OSError("disk full")

    session = FakeSession([FakeResponse(body=CHALLENGE_BODY), FakeResponse(body=REAL_BODY)])
    bootstrap = FakeBootstrapper()
    client = _client(tmp_path, session, bootstrap=bootstrap)
    client._cookie_store = FailingStore()

    result = client.fetch(_request())

    assert bootstrap.calls == 1
    assert len(session.calls) == 2
    assert result.response is not None
    assert result.response.body == REAL_BODY
    assert result.error is None


def test_cookie_store_save_closes_fd_when_fdopen_fails(tmp_path, monkeypatch):
    store = CookieStore(tmp_path / "state" / "coles_cookies.json")
    real_mkstemp = tempfile.mkstemp
    fds = []

    def tracking_mkstemp(*args, **kwargs):
        fd, name = real_mkstemp(*args, **kwargs)
        fds.append(fd)
        return fd, name

    def broken_fdopen(fd, *args, **kwargs):
        raise RuntimeError("fdopen failed")

    monkeypatch.setattr(coles_session_module.tempfile, "mkstemp", tracking_mkstemp)
    monkeypatch.setattr(coles_session_module.os, "fdopen", broken_fdopen)

    with pytest.raises(RuntimeError, match="fdopen failed"):
        store.save([_record()])

    assert len(fds) == 1
    with pytest.raises(OSError):
        os.fstat(fds[0])
    assert list((tmp_path / "state").iterdir()) == []


def test_imperva_429_incident_body_is_blocked_without_retry(tmp_path):
    session = FakeSession([FakeResponse(status_code=429, body=CHALLENGE_BODY)])
    sleeps = []
    client = _client(
        tmp_path,
        session,
        bootstrap=None,
        settings=Settings(fetch_max_retries=2),
        sleep=sleeps.append,
    )

    result = client.fetch(_request())

    assert len(session.calls) == 1
    assert sleeps == []
    assert result.response is not None
    assert result.response.status_code == 429
    assert result.error is None
    assert result.blocked_hint is True


def test_request_exception_retries_with_sleep_then_succeeds(tmp_path):
    session = FakeSession([FakeRequestError("boom"), FakeResponse(body=REAL_BODY)])
    sleeps = []
    client = _client(
        tmp_path,
        session,
        settings=Settings(fetch_max_retries=1),
        sleep=sleeps.append,
    )

    result = client.fetch(_request())

    assert len(session.calls) == 2
    assert sleeps == [0.5]
    assert result.response is not None
    assert result.response.body == REAL_BODY
    assert result.error is None


def test_request_exception_retries_exhausted_returns_error(tmp_path):
    session = FakeSession([FakeRequestError("first"), FakeRequestError("second")])
    sleeps = []
    client = _client(
        tmp_path,
        session,
        settings=Settings(fetch_max_retries=1),
        sleep=sleeps.append,
    )

    result = client.fetch(_request())

    assert len(session.calls) == 2
    assert sleeps == [0.5]
    assert result.response is None
    assert result.error is not None
    assert "second" in result.error

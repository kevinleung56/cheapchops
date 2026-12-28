import builtins
import sys
import types
from dataclasses import dataclass

import pytest

from cheapchop.ingestion import coles_bootstrap as bootstrap_module
from cheapchop.ingestion.coles_bootstrap import SeleniumBaseBootstrapper, normalise_browser_cookies
from cheapchop.ingestion.coles_session import COOKIE_RECORD_FIELDS, BootstrapError

REAL_PAGE = '<html><script id="__NEXT_DATA__">{"props": {}}</script></html>'
CHALLENGE_PAGE = "<html><body>Pardon Our Interruption _Incapsula_Resource</body></html>"
COLES_COOKIE = {
    "name": "reese84",
    "value": "token",
    "domain": ".coles.com.au",
    "path": "/",
    "expires": 1893456000.0,
    "secure": True,
    "httpOnly": True,
}
EVIL_COOKIE = {
    "name": "evil",
    "value": "x",
    "domain": "evilcoles.com.au",
    "path": "/",
    "expires": 1,
    "secure": False,
    "httpOnly": False,
}


@dataclass
class FakeCDPCookie:
    """Shape of mycdp.network.Cookie returned by SeleniumBase CDP get_all_cookies."""

    name: str
    value: str
    domain: str
    path: str
    size: int = 0
    http_only: bool = False
    secure: bool = False
    session: bool = False
    priority: str = "Medium"
    source_scheme: str = "Unset"
    source_port: int = 443
    expires: float | None = None
    same_site: str | None = None


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class FakeCDP:
    def __init__(self, cookies=None, error=None):
        self._cookies = cookies
        self._error = error
        self.calls = 0

    def get_all_cookies(self):
        self.calls += 1
        if self._error is not None:
            raise self._error
        return self._cookies


def install_fake_clock(monkeypatch):
    clock = FakeClock()
    monkeypatch.setattr(bootstrap_module, "time", clock)
    return clock


def install_fake_sb(
    monkeypatch,
    *,
    pages,
    cdp=None,
    get_cookies_value=(),
    get_cookies_error=None,
    init_error=None,
):
    created = []

    class FakeSB:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.pages = list(pages)
            self.page_calls = 0
            self.activated_url = None
            self.closed = False
            self.entered = False
            self.cdp = cdp
            self.get_cookies_calls = 0
            self.get_cookies_value = get_cookies_value
            self.get_cookies_error = get_cookies_error
            if init_error is not None:
                raise init_error
            created.append(self)

        def __enter__(self):
            self.entered = True
            return self

        def __exit__(self, exc_type, exc, tb):
            self.closed = True
            return False

        def activate_cdp_mode(self, url):
            self.activated_url = url

        def get_page_source(self):
            index = min(self.page_calls, len(self.pages) - 1)
            self.page_calls += 1
            page = self.pages[index]
            if isinstance(page, BaseException):
                raise page
            return page

        def get_cookies(self):
            self.get_cookies_calls += 1
            if self.get_cookies_error is not None:
                raise self.get_cookies_error
            return get_cookies_value

    module = types.ModuleType("seleniumbase")
    module.SB = FakeSB
    monkeypatch.setitem(sys.modules, "seleniumbase", module)
    return created


def test_normalise_browser_cookies_filters_domains_and_maps_fields():
    cookies = [
        {
            "name": "reese84",
            "value": "token-value",
            "domain": ".coles.com.au",
            "expiry": 1893456000.0,
            "secure": True,
            "httpOnly": True,
        },
        {
            "name": "session",
            "value": "abc",
            "domain": "www.coles.com.au",
        },
        {
            "name": "evil",
            "value": "x",
            "domain": "evilcoles.com.au",
            "path": "/",
            "expiry": 1,
        },
        {
            "name": "other",
            "value": "x",
            "domain": "example.com",
        },
        {
            "name": "missing-value",
            "domain": ".coles.com.au",
        },
        {
            "value": "missing-name",
            "domain": ".coles.com.au",
        },
        {
            "name": "missing-domain",
            "value": "x",
        },
    ]

    result = normalise_browser_cookies(cookies)

    assert [record["name"] for record in result] == ["reese84", "session"]
    for record in result:
        assert tuple(record.keys()) == COOKIE_RECORD_FIELDS
        assert set(record) == set(COOKIE_RECORD_FIELDS)

    assert result[0] == {
        "name": "reese84",
        "value": "token-value",
        "domain": ".coles.com.au",
        "path": "/",
        "expires": 1893456000.0,
        "secure": True,
        "httpOnly": True,
    }
    assert result[1] == {
        "name": "session",
        "value": "abc",
        "domain": "www.coles.com.au",
        "path": "/",
        "expires": None,
        "secure": False,
        "httpOnly": False,
    }


def test_normalise_browser_cookies_accepts_attribute_based_cdp_cookies():
    cookie = FakeCDPCookie(
        name="reese84",
        value="token-value",
        domain=".coles.com.au",
        path="/",
        size=30,
        http_only=True,
        secure=True,
        session=False,
        expires=1893456000.0,
    )

    result = normalise_browser_cookies([cookie, object()])

    assert result == [
        {
            "name": "reese84",
            "value": "token-value",
            "domain": ".coles.com.au",
            "path": "/",
            "expires": 1893456000.0,
            "secure": True,
            "httpOnly": True,
        }
    ]


@pytest.mark.parametrize(
    "cookie",
    [
        {
            "name": "incap_ses_1",
            "value": "v",
            "domain": ".coles.com.au",
            "expires": -1,
        },
        {
            "name": "incap_ses_1",
            "value": "v",
            "domain": ".coles.com.au",
            "expires": 0,
        },
        FakeCDPCookie(
            name="incap_ses_1",
            value="v",
            domain=".coles.com.au",
            path="/",
            expires=1893456000.0,
            session=True,
        ),
        FakeCDPCookie(
            name="incap_ses_1",
            value="v",
            domain=".coles.com.au",
            path="/",
            expires=-1.0,
            session=False,
        ),
    ],
    ids=["expires-minus-one", "expires-zero", "session-flag", "cdp-minus-one"],
)
def test_normalise_browser_cookies_converts_non_positive_or_session_expiry_to_none(cookie):
    result = normalise_browser_cookies([cookie])

    assert len(result) == 1
    assert result[0]["expires"] is None


def test_bootstrapper_harvests_attribute_based_cdp_cookies(monkeypatch):
    install_fake_clock(monkeypatch)
    cdp_cookie = FakeCDPCookie(
        name="reese84",
        value="token",
        domain=".coles.com.au",
        path="/",
        http_only=True,
        secure=True,
        expires=1893456000.0,
    )
    cdp = FakeCDP(cookies=[cdp_cookie])
    created = install_fake_sb(
        monkeypatch,
        pages=[REAL_PAGE],
        cdp=cdp,
        get_cookies_value=[],
    )

    cookies = SeleniumBaseBootstrapper(timeout_seconds=5).bootstrap()

    assert cookies == [COLES_COOKIE]
    assert cdp.calls == 1
    assert created[0].get_cookies_calls == 0


@pytest.mark.parametrize(
    "cdp_cookies",
    [
        [object()],
        [{"unexpected": "shape"}],
        [EVIL_COOKIE],
    ],
    ids=["unknown-object", "unrecognised-dict", "foreign-domain-only"],
)
def test_bootstrapper_falls_back_to_get_cookies_when_cdp_normalises_to_nothing(
    monkeypatch, cdp_cookies
):
    install_fake_clock(monkeypatch)
    cdp = FakeCDP(cookies=cdp_cookies)
    created = install_fake_sb(
        monkeypatch,
        pages=[REAL_PAGE],
        cdp=cdp,
        get_cookies_value=[COLES_COOKIE],
    )

    assert SeleniumBaseBootstrapper(timeout_seconds=5).bootstrap() == [COLES_COOKIE]
    assert cdp.calls == 1
    assert created[0].get_cookies_calls == 1
    assert created[0].closed is True


def test_bootstrapper_missing_seleniumbase_raises_bootstrap_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "seleniumbase", None)

    with pytest.raises(BootstrapError, match="(?i)seleniumbase|import"):
        SeleniumBaseBootstrapper().bootstrap()


def test_bootstrapper_construction_does_not_import_seleniumbase(monkeypatch):
    real_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        if name == "seleniumbase" or name.startswith("seleniumbase."):
            raise ModuleNotFoundError("No module named 'seleniumbase'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded_import)

    bootstrapper = SeleniumBaseBootstrapper(timeout_seconds=5)

    assert isinstance(bootstrapper, SeleniumBaseBootstrapper)


def test_bootstrapper_success_returns_coles_cookies_and_closes_browser(monkeypatch):
    clock = install_fake_clock(monkeypatch)
    cdp = FakeCDP(cookies=[COLES_COOKIE, EVIL_COOKIE])
    created = install_fake_sb(monkeypatch, pages=[CHALLENGE_PAGE, REAL_PAGE], cdp=cdp)

    bootstrapper = SeleniumBaseBootstrapper(
        homepage_url="https://www.coles.com.au/test",
        timeout_seconds=5,
        headless=False,
        binary_location="/usr/bin/chromium",
    )
    cookies = bootstrapper.bootstrap()

    assert cookies == [COLES_COOKIE]
    assert len(created) == 1
    browser = created[0]
    assert browser.kwargs == {
        "uc": True,
        "xvfb": True,
        "headless": False,
        "binary_location": "/usr/bin/chromium",
    }
    assert browser.activated_url == "https://www.coles.com.au/test"
    assert browser.page_calls == 2
    assert browser.closed is True
    assert clock.sleeps == [0.5]


def test_bootstrapper_times_out_waiting_for_homepage(monkeypatch):
    clock = install_fake_clock(monkeypatch)
    created = install_fake_sb(monkeypatch, pages=[CHALLENGE_PAGE], cdp=FakeCDP(cookies=[]))

    bootstrapper = SeleniumBaseBootstrapper(timeout_seconds=2)

    with pytest.raises(BootstrapError, match="timed out waiting for Coles homepage"):
        bootstrapper.bootstrap()

    assert created[0].closed is True
    assert "binary_location" not in created[0].kwargs
    assert created[0].kwargs == {"uc": True, "xvfb": True, "headless": False}
    assert clock.now == 2.0
    assert clock.sleeps and set(clock.sleeps) == {0.5}


@pytest.mark.parametrize(
    "marker",
    ["Verify you are human", "Security Check", "reCAPTCHA", "hCaptcha"],
)
def test_bootstrapper_aborts_on_interactive_verification(monkeypatch, marker):
    install_fake_clock(monkeypatch)
    page = f"<html><body>{marker}</body></html>"
    created = install_fake_sb(monkeypatch, pages=[page], cdp=FakeCDP(cookies=[COLES_COOKIE]))

    with pytest.raises(BootstrapError, match="interactive verification required"):
        SeleniumBaseBootstrapper(timeout_seconds=90).bootstrap()

    assert created[0].closed is True
    assert created[0].page_calls == 1
    assert created[0].activated_url == "https://www.coles.com.au/"


def test_bootstrapper_accepts_real_page_with_captcha_reference(monkeypatch):
    install_fake_clock(monkeypatch)
    page = (
        '<html><script id="__NEXT_DATA__">{}</script>'
        '<script src="https://www.google.com/recaptcha/api.js"></script></html>'
    )
    created = install_fake_sb(monkeypatch, pages=[page], cdp=FakeCDP(cookies=[COLES_COOKIE]))

    assert SeleniumBaseBootstrapper(timeout_seconds=5).bootstrap() == [COLES_COOKIE]
    assert created[0].closed is True


@pytest.mark.parametrize(
    "cdp",
    [
        FakeCDP(error=RuntimeError("cdp unavailable")),
        FakeCDP(cookies=[]),
    ],
    ids=["exception", "empty"],
)
def test_bootstrapper_falls_back_to_get_cookies(monkeypatch, cdp):
    install_fake_clock(monkeypatch)
    created = install_fake_sb(
        monkeypatch,
        pages=[REAL_PAGE],
        cdp=cdp,
        get_cookies_value=[COLES_COOKIE],
    )

    assert SeleniumBaseBootstrapper(timeout_seconds=5).bootstrap() == [COLES_COOKIE]
    assert cdp.calls == 1
    assert created[0].get_cookies_calls == 1
    assert created[0].closed is True


def test_bootstrapper_requires_at_least_one_coles_cookie(monkeypatch):
    install_fake_clock(monkeypatch)
    created = install_fake_sb(
        monkeypatch,
        pages=[REAL_PAGE],
        cdp=FakeCDP(cookies=[EVIL_COOKIE]),
        get_cookies_value=[EVIL_COOKIE],
    )

    with pytest.raises(BootstrapError, match="no Coles cookies"):
        SeleniumBaseBootstrapper(timeout_seconds=5).bootstrap()

    assert created[0].closed is True


@pytest.mark.parametrize(
    ("init_error", "page", "expected"),
    [
        (None, ValueError("page crashed"), "ValueError: page crashed"),
        (RuntimeError("browser launch failed"), REAL_PAGE, "RuntimeError: browser launch failed"),
    ],
    ids=["page-error", "launch-error"],
)
def test_bootstrapper_wraps_unexpected_exceptions(monkeypatch, init_error, page, expected):
    install_fake_clock(monkeypatch)
    created = install_fake_sb(
        monkeypatch,
        pages=[page],
        cdp=FakeCDP(cookies=[COLES_COOKIE]),
        init_error=init_error,
    )

    with pytest.raises(BootstrapError) as excinfo:
        SeleniumBaseBootstrapper(timeout_seconds=5).bootstrap()

    assert str(excinfo.value) == expected
    if init_error is None:
        assert created[0].closed is True
    else:
        assert created == []


def test_bootstrapper_wraps_unexpected_import_exception(monkeypatch):
    class BrokenModule(types.ModuleType):
        def __getattr__(self, name):
            if name == "SB":
                raise RuntimeError("native dependency failed")
            raise AttributeError(name)

    monkeypatch.setitem(sys.modules, "seleniumbase", BrokenModule("seleniumbase"))

    with pytest.raises(BootstrapError, match="seleniumbase import failed.*native dependency failed"):
        SeleniumBaseBootstrapper().bootstrap()


@pytest.mark.skipif(
    "fork" not in __import__("multiprocessing").get_all_start_methods(),
    reason="isolated bootstrap needs fork",
)
def test_isolated_bootstrapper_returns_cookies_from_child(monkeypatch):
    cdp = FakeCDP(cookies=[COLES_COOKIE, EVIL_COOKIE])
    install_fake_sb(monkeypatch, pages=[REAL_PAGE], cdp=cdp)
    bootstrapper = SeleniumBaseBootstrapper(timeout_seconds=5, isolate=True)

    assert bootstrapper.bootstrap() == [COLES_COOKIE]


@pytest.mark.skipif(
    "fork" not in __import__("multiprocessing").get_all_start_methods(),
    reason="isolated bootstrap needs fork",
)
def test_isolated_bootstrapper_kills_hung_browser_and_times_out(monkeypatch):
    import time as real_time

    install_fake_sb(monkeypatch, pages=[REAL_PAGE], cdp=FakeCDP(cookies=[COLES_COOKIE]))
    monkeypatch.setattr(bootstrap_module, "LAUNCH_GRACE_SECONDS", 0)
    monkeypatch.setattr(
        SeleniumBaseBootstrapper,
        "_run_browser",
        lambda self, sb_class: real_time.sleep(30),
    )
    bootstrapper = SeleniumBaseBootstrapper(timeout_seconds=1, isolate=True)
    started = real_time.monotonic()

    with pytest.raises(BootstrapError, match="timed out"):
        bootstrapper.bootstrap()

    assert real_time.monotonic() - started < 5

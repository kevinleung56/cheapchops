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


class FakeCDP:
    def __init__(self, *, pages=None, cookies=None, cookie_error=None, get_error=None):
        self.pages = list(pages or [])
        self.cookies = cookies if cookies is not None else []
        self.cookie_error = cookie_error
        self.get_error = get_error
        self.opened_url = None
        self.seeded_cookies = []
        self.events = []
        self.page_calls = 0
        self.cookie_calls = 0

    def set_all_cookies(self, cookies):
        self.seeded_cookies.extend(cookies)
        self.events.append("seed")

    def get(self, url):
        self.opened_url = url
        self.events.append("get")
        if self.get_error is not None:
            raise self.get_error

    def get_page_source(self):
        if not self.pages:
            return ""
        index = min(self.page_calls, len(self.pages) - 1)
        self.page_calls += 1
        page = self.pages[index]
        if isinstance(page, BaseException):
            raise page
        return page

    def get_all_cookies(self):
        self.cookie_calls += 1
        if self.cookie_error is not None:
            raise self.cookie_error
        return self.cookies


class FakeDriver:
    def __init__(self, browser, cdp, open_error=None):
        self.browser = browser
        self.cdp = cdp
        self.open_error = open_error
        self.activated_url = None

    def uc_open_with_cdp_mode(self, url):
        self.activated_url = url
        self.browser.activated_url = url
        if self.open_error is not None:
            raise self.open_error


class FakeSB:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.activated_url = None
        self.closed = False
        self.entered = False
        self.page_calls = 0
        self.cookie_calls = 0
        self.cdp = self._cdp
        self.driver = FakeDriver(self, self._cdp, self._open_error)
        if self._init_error is not None:
            raise self._init_error

    def __enter__(self):
        self.entered = True
        return self

    def __exit__(self, exc_type, exc, tb):
        self.closed = True
        return False

    # These WebDriver methods must not be called once CDP mode is active.
    def get_page_source(self):
        self.page_calls += 1
        raise AssertionError("WebDriver get_page_source must not be used in CDP mode")

    def get_cookies(self):
        self.cookie_calls += 1
        raise AssertionError("WebDriver get_cookies must not be used in CDP mode")


def install_fake_sb(
    monkeypatch,
    *,
    pages=None,
    cdp=None,
    init_error=None,
    open_error=None,
    get_error=None,
):
    created = []
    if cdp is None:
        cdp = FakeCDP()
    if get_error is not None:
        cdp.get_error = get_error
    if pages is not None:
        cdp.pages = list(pages)

    class FakeSBFactory(FakeSB):
        _cdp = cdp
        _init_error = init_error
        _open_error = open_error

    module = types.ModuleType("seleniumbase")
    module.SB = FakeSBFactory
    monkeypatch.setitem(sys.modules, "seleniumbase", module)
    monkeypatch.setattr(FakeSBFactory, "__init__", _make_init(created))
    return created


def _make_init(created):
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.activated_url = None
        self.closed = False
        self.entered = False
        self.page_calls = 0
        self.cookie_calls = 0
        self.cdp = self._cdp
        self.driver = FakeDriver(self, self._cdp, self._open_error)
        if self._init_error is not None:
            raise self._init_error
        created.append(self)
    return __init__


def install_fake_clock(monkeypatch):
    class Clock:
        def __init__(self):
            self.now = 0.0
            self.sleeps = []

        def monotonic(self):
            return self.now

        def sleep(self, seconds):
            self.sleeps.append(seconds)
            self.now += seconds

    clock = Clock()
    monkeypatch.setattr(bootstrap_module, "time", clock)
    return clock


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


def test_bootstrapper_opens_with_direct_cdp_and_harvests_cdp_cookies(monkeypatch):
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
    cdp = FakeCDP(pages=[REAL_PAGE], cookies=[cdp_cookie, EVIL_COOKIE])
    created = install_fake_sb(
        monkeypatch,
        cdp=cdp,
        pages=[REAL_PAGE],
    )

    cookies = SeleniumBaseBootstrapper(
        homepage_url="https://www.coles.com.au/test",
        timeout_seconds=5,
        binary_location="/usr/bin/chromium",
    ).bootstrap()

    assert cookies == [COLES_COOKIE]
    assert len(created) == 1
    browser = created[0]
    assert browser.kwargs["uc"] is True
    assert browser.kwargs["headless"] is True
    assert browser.kwargs["binary_location"] == "/usr/bin/chromium"
    assert "xvfb" not in browser.kwargs
    assert "Mozilla/5.0" in browser.kwargs["agent"]
    assert browser.driver.activated_url == "about:blank"
    assert cdp.opened_url == "https://www.coles.com.au/test"
    assert browser.closed is True
    assert cdp.page_calls >= 1
    assert cdp.cookie_calls >= 1
    assert browser.page_calls == 0
    assert browser.cookie_calls == 0


def test_bound_connection_wait_caps_only_unbounded_page_waits():
    import asyncio

    class Connection:
        def __init__(self):
            self.seen = []

        async def wait(self, t=None):
            self.seen.append(t)

    original = Connection.wait
    restore = bootstrap_module._bound_connection_wait(Connection, 2.0)
    connection = Connection()
    asyncio.run(Connection.wait(connection))
    asyncio.run(Connection.wait(connection, 9))
    assert connection.seen == [2.0, 9]
    restore()
    assert Connection.wait is original


def test_bootstrapper_page_fetches_target_url_and_returns_html(monkeypatch):
    install_fake_clock(monkeypatch)
    target = "https://www.coles.com.au/browse/all?page=3"
    cdp = FakeCDP(pages=[REAL_PAGE], cookies=[COLES_COOKIE])
    created = install_fake_sb(monkeypatch, cdp=cdp)

    result = SeleniumBaseBootstrapper(
        homepage_url="https://www.coles.com.au/",
        timeout_seconds=5,
    ).bootstrap_page(target)

    assert result.cookies == [COLES_COOKIE]
    assert result.body == REAL_PAGE.encode("utf-8")
    assert result.url == target
    assert result.content_type == "text/html; charset=utf-8"
    assert created[0].closed is True
    assert created[0].driver.activated_url == "about:blank"
    assert cdp.opened_url == target


def test_bootstrapper_seeds_persisted_cookies_before_navigation(monkeypatch):
    install_fake_clock(monkeypatch)
    target = "https://www.coles.com.au/browse/all?page=3"
    cdp = FakeCDP(pages=[REAL_PAGE], cookies=[COLES_COOKIE])
    created = install_fake_sb(monkeypatch, cdp=cdp)

    result = SeleniumBaseBootstrapper(timeout_seconds=5).bootstrap_page(
        target, cookies=[COLES_COOKIE, EVIL_COOKIE]
    )

    assert result.cookies == [COLES_COOKIE]
    assert cdp.events == ["seed", "get"]
    assert [cookie.name for cookie in cdp.seeded_cookies] == ["reese84"]
    seeded = cdp.seeded_cookies[0]
    assert seeded.value == "token"
    assert seeded.domain == ".coles.com.au"
    assert seeded.path == "/"
    assert seeded.secure is True
    assert seeded.http_only is True
    assert seeded.expires == 1893456000.0
    payload = seeded.to_json()
    assert payload["name"] == "reese84"
    assert payload["domain"] == ".coles.com.au"
    assert payload["expires"] == 1893456000.0


def test_bootstrapper_waits_through_challenge_to_real_page(monkeypatch):
    clock = install_fake_clock(monkeypatch)
    cdp = FakeCDP(
        pages=[CHALLENGE_PAGE, CHALLENGE_PAGE, REAL_PAGE],
        cookies=[COLES_COOKIE],
    )
    created = install_fake_sb(monkeypatch, cdp=cdp)

    assert SeleniumBaseBootstrapper(timeout_seconds=5).bootstrap() == [COLES_COOKIE]
    assert cdp.page_calls == 3
    assert created[0].closed is True
    assert clock.sleeps == [0.5, 0.5]


def test_bootstrapper_retries_page_source_errors_until_real_page(monkeypatch):
    install_fake_clock(monkeypatch)
    cdp = FakeCDP(
        pages=[RuntimeError("not found"), REAL_PAGE],
        cookies=[COLES_COOKIE],
    )
    install_fake_sb(monkeypatch, cdp=cdp)

    assert SeleniumBaseBootstrapper(timeout_seconds=5).bootstrap() == [COLES_COOKIE]
    assert cdp.page_calls == 2


def test_bootstrapper_times_out_waiting_for_homepage(monkeypatch):
    clock = install_fake_clock(monkeypatch)
    cdp = FakeCDP(pages=[CHALLENGE_PAGE], cookies=[])
    created = install_fake_sb(monkeypatch, cdp=cdp)

    with pytest.raises(BootstrapError, match="timed out waiting for Coles homepage"):
        SeleniumBaseBootstrapper(timeout_seconds=2).bootstrap()

    assert created[0].closed is True
    assert clock.now >= 2.0
    assert clock.sleeps and set(clock.sleeps) == {0.5}


@pytest.mark.parametrize(
    "marker",
    ["Verify you are human", "Security Check", "reCAPTCHA", "hCaptcha"],
)
def test_bootstrapper_aborts_on_interactive_verification(monkeypatch, marker):
    install_fake_clock(monkeypatch)
    cdp = FakeCDP(pages=[f"<html><body>{marker}</body></html>"], cookies=[COLES_COOKIE])
    created = install_fake_sb(monkeypatch, cdp=cdp)

    with pytest.raises(BootstrapError, match="interactive verification required"):
        SeleniumBaseBootstrapper(timeout_seconds=90).bootstrap()

    assert created[0].closed is True
    assert cdp.page_calls == 1
    assert cdp.opened_url == "https://www.coles.com.au/"


def test_bootstrapper_accepts_real_page_with_captcha_reference(monkeypatch):
    install_fake_clock(monkeypatch)
    page = (
        '<html><script id="__NEXT_DATA__">{}</script>'
        '<script src="https://www.google.com/recaptcha/api.js"></script></html>'
    )
    install_fake_sb(monkeypatch, cdp=FakeCDP(pages=[page], cookies=[COLES_COOKIE]))

    assert SeleniumBaseBootstrapper(timeout_seconds=5).bootstrap() == [COLES_COOKIE]


@pytest.mark.parametrize(
    ("cdp", "message"),
    [
        (FakeCDP(pages=[REAL_PAGE], cookies=[]), "no Coles cookies"),
        (FakeCDP(pages=[REAL_PAGE], cookies=[EVIL_COOKIE]), "no Coles cookies"),
        (
            FakeCDP(pages=[REAL_PAGE], cookie_error=RuntimeError("cdp unavailable")),
            "CDP cookie access failed",
        ),
    ],
    ids=["empty", "foreign-domain-only", "cdp-error"],
)
def test_bootstrapper_requires_coles_cookies_from_cdp(monkeypatch, cdp, message):
    install_fake_clock(monkeypatch)
    created = install_fake_sb(monkeypatch, cdp=cdp)

    with pytest.raises(BootstrapError, match=message):
        SeleniumBaseBootstrapper(timeout_seconds=5).bootstrap()

    assert created[0].closed is True
    assert cdp.opened_url == "https://www.coles.com.au/"


def test_bootstrapper_caps_wait_by_overall_deadline(monkeypatch):
    clock = install_fake_clock(monkeypatch)
    cdp = FakeCDP(pages=[CHALLENGE_PAGE], cookies=[])
    created = install_fake_sb(monkeypatch, cdp=cdp)

    with pytest.raises(BootstrapError, match="timed out waiting for Coles homepage"):
        SeleniumBaseBootstrapper(timeout_seconds=30)._bootstrap_in_process(deadline=2.0)

    assert created[0].closed is True
    assert 2.0 <= clock.now < 3.0


@pytest.mark.parametrize(
    ("init_error", "open_error", "get_error", "expected", "closed"),
    [
        (RuntimeError("browser launch failed"), None, None, "RuntimeError: browser launch failed", False),
        (None, RuntimeError("cdp open failed"), None, "RuntimeError: cdp open failed", True),
        (None, None, RuntimeError("cdp nav failed"), "RuntimeError: cdp nav failed", True),
    ],
    ids=["launch-error", "open-error", "navigation-error"],
)
def test_bootstrapper_wraps_launch_open_and_navigation_errors(
    monkeypatch, init_error, open_error, get_error, expected, closed
):
    install_fake_clock(monkeypatch)
    created = install_fake_sb(
        monkeypatch,
        cdp=FakeCDP(pages=[REAL_PAGE], cookies=[COLES_COOKIE]),
        init_error=init_error,
        open_error=open_error,
        get_error=get_error,
    )

    with pytest.raises(BootstrapError) as excinfo:
        SeleniumBaseBootstrapper(timeout_seconds=5).bootstrap()

    assert str(excinfo.value) == expected
    if init_error is None:
        assert created[0].closed is closed
    else:
        assert created == []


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

    assert isinstance(SeleniumBaseBootstrapper(timeout_seconds=5), SeleniumBaseBootstrapper)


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
    cdp = FakeCDP(pages=[REAL_PAGE], cookies=[COLES_COOKIE, EVIL_COOKIE])
    install_fake_sb(monkeypatch, cdp=cdp)
    bootstrapper = SeleniumBaseBootstrapper(timeout_seconds=5, isolate=True)

    assert bootstrapper.bootstrap() == [COLES_COOKIE]


@pytest.mark.skipif(
    "fork" not in __import__("multiprocessing").get_all_start_methods(),
    reason="isolated bootstrap needs fork",
)
def test_isolated_bootstrapper_returns_page_result(monkeypatch):
    target = "https://www.coles.com.au/browse/all?page=3"
    cdp = FakeCDP(pages=[REAL_PAGE], cookies=[COLES_COOKIE])
    install_fake_sb(monkeypatch, cdp=cdp)
    bootstrapper = SeleniumBaseBootstrapper(timeout_seconds=5, isolate=True)

    result = bootstrapper.bootstrap_page(target)

    assert result.cookies == [COLES_COOKIE]
    assert result.body == REAL_PAGE.encode("utf-8")
    assert result.url == target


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
        lambda self, sb_class, skip_cleanup=False, deadline=None, target_url=None, cookies=None: real_time.sleep(30),
    )
    bootstrapper = SeleniumBaseBootstrapper(timeout_seconds=1, isolate=True)
    started = real_time.monotonic()

    with pytest.raises(BootstrapError, match="timed out"):
        bootstrapper.bootstrap()

    assert real_time.monotonic() - started < 5


def test_browser_user_agent_uses_major_chrome_version(monkeypatch):
    class Result:
        stdout = "Chromium 156.0.8078.159 built on Debian GNU/Linux 13 (trixie)"

    monkeypatch.setattr(bootstrap_module.subprocess, "run", lambda *args, **kwargs: Result())

    assert SeleniumBaseBootstrapper()._browser_user_agent() == (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/156.0.0.0 Safari/537.36"
    )

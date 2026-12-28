import builtins
import sys

import pytest

from cheapchop.ingestion.coles_bootstrap import SeleniumBaseBootstrapper, normalise_browser_cookies
from cheapchop.ingestion.coles_session import COOKIE_RECORD_FIELDS, BootstrapError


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

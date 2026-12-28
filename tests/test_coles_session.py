import stat

from cheapchop.ingestion.coles_session import CookieStore, is_coles_cookie_domain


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

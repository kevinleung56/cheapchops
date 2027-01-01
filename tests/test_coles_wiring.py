from __future__ import annotations

import builtins
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from cheapchop.cli import _build_coles_session, _build_service
from cheapchop.ingestion.coles_bootstrap import SeleniumBaseBootstrapper
from cheapchop.ingestion.coles_session import ColesSessionClient
from cheapchop.settings import Settings


def test_checked_in_coles_config_enables_session():
    data = yaml.safe_load(Path("config/sources.yml").read_text())
    session = data["sources"]["coles"]["config"]["session"]

    assert session["enabled"] is True
    assert session["bootstrap"] is True
    assert session["headless"] is True
    assert session["impersonate"] == "chrome"
    assert session["bootstrap_timeout_seconds"] == 360


def test_build_coles_session_enabled_and_bootstrap_switch(tmp_path, monkeypatch):
    real_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        if name == "seleniumbase" or name.startswith("seleniumbase."):
            raise AssertionError("seleniumbase imported while building session")
        if name == "curl_cffi" or name.startswith("curl_cffi."):
            raise AssertionError("curl_cffi imported while building session")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    settings = Settings(config_dir=tmp_path, state_dir=tmp_path / "state")
    entry = {
        "adapter": "coles",
        "enabled": True,
        "config": {"session": {"enabled": True, "bootstrap": True}},
    }

    client = _build_coles_session(settings, entry)

    assert isinstance(client, ColesSessionClient)
    assert client.state_path == tmp_path / "state" / "coles_cookies.json"
    assert client.impersonate == "chrome"
    assert isinstance(client.bootstrap, SeleniumBaseBootstrapper)
    assert client.bootstrap.timeout_seconds == 240
    assert client.bootstrap.headless is True
    assert client.bootstrap.isolate is True

    no_bootstrap_entry = {
        "config": {"session": {"enabled": True, "bootstrap": False}},
    }
    no_bootstrap_client = _build_coles_session(settings, no_bootstrap_entry)
    assert isinstance(no_bootstrap_client, ColesSessionClient)
    assert no_bootstrap_client.bootstrap is None

    disabled_entry = {"config": {"session": {"enabled": False}}}
    assert _build_coles_session(settings, disabled_entry) is None
    assert _build_coles_session(settings, {"config": {}}) is None

    options_entry = {
        "config": {
            "session": {
                "enabled": True,
                "impersonate": "chrome110",
                "bootstrap": True,
                "bootstrap_timeout_seconds": 12,
                "headless": True,
                "binary_location": "/usr/bin/chromium",
            }
        }
    }
    options_client = _build_coles_session(settings, options_entry)
    assert options_client is not None
    assert options_client.impersonate == "chrome110"
    assert isinstance(options_client.bootstrap, SeleniumBaseBootstrapper)
    assert options_client.bootstrap.timeout_seconds == 12
    assert options_client.bootstrap.headless is True
    assert options_client.bootstrap.binary_location == "/usr/bin/chromium"


def test_build_coles_session_treats_explicit_null_bootstrap_as_default_true(tmp_path):
    settings = Settings(config_dir=tmp_path, state_dir=tmp_path / "state")
    entry = {
        "config": {
            "session": {
                "enabled": True,
                "bootstrap": None,
                "bootstrap_timeout_seconds": 12,
            }
        }
    }

    client = _build_coles_session(settings, entry)

    assert client is not None
    assert isinstance(client.bootstrap, SeleniumBaseBootstrapper)
    assert client.bootstrap.timeout_seconds == 12


def test_build_coles_session_treats_explicit_null_timeout_as_default_240(tmp_path):
    settings = Settings(config_dir=tmp_path, state_dir=tmp_path / "state")
    entry = {
        "config": {
            "session": {
                "enabled": True,
                "bootstrap": True,
                "bootstrap_timeout_seconds": None,
            }
        }
    }

    client = _build_coles_session(settings, entry)

    assert client is not None
    assert isinstance(client.bootstrap, SeleniumBaseBootstrapper)
    assert client.bootstrap.timeout_seconds == 240


@pytest.mark.parametrize("timeout", [0, -5, "ninety", True, 12.5])
def test_build_coles_session_rejects_invalid_bootstrap_timeout(tmp_path, timeout):
    settings = Settings(config_dir=tmp_path, state_dir=tmp_path / "state")
    entry = {
        "config": {
            "session": {
                "enabled": True,
                "bootstrap": True,
                "bootstrap_timeout_seconds": timeout,
            }
        }
    }

    with pytest.raises(ValueError, match="bootstrap_timeout_seconds"):
        _build_coles_session(settings, entry)


def _write_sources(settings: Settings, session_enabled: bool) -> None:
    settings.config_dir.mkdir(parents=True, exist_ok=True)
    config = {
        "sources": {
            "coles": {
                "adapter": "coles",
                "enabled": True,
                "config": {
                    "base_url": "https://www.coles.com.au",
                    "session": {"enabled": session_enabled, "bootstrap": True},
                },
            }
        }
    }
    settings.sources_path.write_text(yaml.safe_dump(config))


def test_build_service_registers_coles_session(tmp_path):
    settings = Settings(
        config_dir=tmp_path / "config",
        state_dir=tmp_path / "state",
        raw_data_dir=tmp_path / "raw",
    )
    _write_sources(settings, session_enabled=True)

    service = _build_service(settings, session_factory=None)

    assert "coles" in service.adapters
    assert "coles" in service.session_clients
    assert isinstance(service.session_clients["coles"], ColesSessionClient)

    _write_sources(settings, session_enabled=False)
    disabled_service = _build_service(settings, session_factory=None)
    assert "coles" in disabled_service.adapters
    assert "coles" not in disabled_service.session_clients


def test_state_dir_default_and_env_override(monkeypatch):
    monkeypatch.delenv("CHEAPCHOP_STATE_DIR", raising=False)
    assert Settings().state_dir == Path("data/state")
    assert Settings(state_dir=Path("/data/state")).state_dir == Path("/data/state")
    monkeypatch.setenv("CHEAPCHOP_STATE_DIR", "/data/state")
    assert Settings().state_dir == Path("/data/state")


def test_gitignore_excludes_cookie_state():
    assert "data/state/" in Path(".gitignore").read_text()


def test_cli_import_does_not_load_optional_session_dependencies():
    script = (
        "import sys; import cheapchop.cli; "
        "assert 'seleniumbase' not in sys.modules; "
        "assert 'curl_cffi' not in sys.modules"
    )
    subprocess.run([sys.executable, "-c", script], check=True)


def test_checked_in_coles_config_uses_manual_schedule_and_no_browse_crawl():
    data = yaml.safe_load(Path("config/sources.yml").read_text())
    coles = data["sources"]["coles"]

    assert coles["enabled"] is True
    assert coles["stale_after_minutes"] == 2160
    assert coles["schedule"] == {"mode": "manual"}
    config = coles["config"]
    assert "browse_paths" not in config
    assert "browse_index_path" not in config
    assert "discovery_paths" not in config
    assert config["max_requests"] >= 138

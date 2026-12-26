from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from cheapchop.api.app import create_app, resolve_web_dir
from cheapchop.settings import Settings

ROOT = Path(__file__).resolve().parents[1]


def make_client(session_factory, tmp_path, **settings_kwargs):
    settings = Settings(
        raw_data_dir=tmp_path / "raw",
        config_dir=tmp_path / "config",
        **settings_kwargs,
    )
    app = create_app(settings=settings, session_factory=session_factory)
    return TestClient(app), settings


def test_pwa_shell_is_served_at_root_without_shadowing_api(session_factory, tmp_path):
    test_client, _settings = make_client(session_factory, tmp_path)
    with test_client:
        index = test_client.get("/")
        assert index.status_code == 200
        assert index.headers["content-type"].startswith("text/html")
        assert index.headers["cache-control"] == "no-cache"
        assert 'id="app"' in index.text
        assert "manifest.webmanifest" in index.text
        assert 'name="theme-color"' in index.text
        assert "app.js" in index.text
        assert "config.js" in index.text
        assert 'data-nav-link="specials"' in index.text
        assert 'data-nav-link="recipes"' in index.text

        # The static mount is last, so API, docs and health keep precedence.
        assert test_client.get("/health").json() == {"status": "ok"}
        assert test_client.get("/v1/items").status_code == 200
        assert test_client.get("/docs").status_code == 200


def test_pwa_assets_manifest_icons_and_service_worker(session_factory, tmp_path):
    test_client, _settings = make_client(session_factory, tmp_path)
    with test_client:
        for path, content_type in [
            ("/styles.css", "text/css"),
            ("/app.js", "javascript"),
            ("/config.js", "javascript"),
            ("/sw.js", "javascript"),
            ("/favicon.svg", "image/svg+xml"),
        ]:
            response = test_client.get(path)
            assert response.status_code == 200, path
            assert content_type in response.headers["content-type"], (path, response.headers)
            assert len(response.content) > 100
            assert response.headers["cache-control"] == "no-cache", path

        manifest_response = test_client.get("/manifest.webmanifest")
        assert manifest_response.status_code == 200
        assert manifest_response.headers["content-type"].startswith("application/manifest+json")
        assert manifest_response.headers["cache-control"] == "no-cache"
        manifest = json.loads(manifest_response.text)
        assert manifest["display"] == "standalone"
        assert manifest["start_url"] == "./"
        assert manifest["scope"] == "./"
        assert manifest["theme_color"]
        sizes = {(icon["sizes"], icon.get("purpose", "any")) for icon in manifest["icons"]}
        assert ("192x192", "any") in sizes
        assert ("512x512", "any") in sizes
        assert ("512x512", "maskable") in sizes
        for icon in manifest["icons"]:
            icon_response = test_client.get("/" + icon["src"].lstrip("./"))
            assert icon_response.status_code == 200, icon["src"]
            assert icon_response.headers["content-type"] == "image/png"
            assert icon_response.content.startswith(b"\x89PNG\r\n\x1a\n")

        sw = test_client.get("/sw.js").text
        assert "cheapchop-shell-v3" in sw
        assert "cheapchop-api-v1" in sw
        assert "X-Cheapchop-Cache" in sw
        # The offline shell must pre-cache every file it advertises.
        for asset in ["index.html", "styles.css", "app.js", "manifest.webmanifest"]:
            assert f'"./{asset}"' in sw


def test_pwa_assets_have_no_local_paths_or_secrets():
    for path in (ROOT / "web").rglob("*"):
        if not path.is_file() or path.suffix in {".png"}:
            continue
        text = path.read_text(encoding="utf-8")
        assert "/Users/" not in text, path
        assert "ghp_" not in text, path
        assert "CHEAPCHOP_API_TOKEN=" not in text or path.name in {"index.html", "app.js"}, path


def test_resolve_web_dir_works_from_foreign_cwd(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    settings = Settings(raw_data_dir=tmp_path / "raw", config_dir=tmp_path / "config")
    assert resolve_web_dir(settings) == ROOT / "web"


def test_token_auth_and_cors_for_separately_hosted_pwa(session_factory, tmp_path):
    origin = "https://cheapchop-pwa.example.test"
    test_client, _settings = make_client(
        session_factory,
        tmp_path,
        api_token="secret-token",
        cors_origins=origin,
    )
    with test_client:
        # Static shell stays public; /v1 is protected.
        assert test_client.get("/").status_code == 200
        assert test_client.get("/manifest.webmanifest").status_code == 200
        assert test_client.get("/health").status_code == 200

        preflight = test_client.options(
            "/v1/items",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-origin"] == origin
        assert "GET" in preflight.headers["access-control-allow-methods"]

        denied = test_client.get("/v1/items", headers={"Origin": origin})
        assert denied.status_code == 401
        assert denied.json()["error"]["code"] == "unauthorized"
        assert denied.headers["access-control-allow-origin"] == origin

        allowed = test_client.get(
            "/v1/items",
            headers={"Origin": origin, "Authorization": "Bearer secret-token"},
        )
        assert allowed.status_code == 200
        assert allowed.headers["access-control-allow-origin"] == origin
        assert "x-cheapchop-cache" in allowed.headers.get("access-control-expose-headers", "").lower()

        wrong_origin = test_client.get(
            "/v1/items",
            headers={"Origin": "https://evil.example.test", "Authorization": "Bearer secret-token"},
        )
        assert wrong_origin.status_code == 200
        assert "access-control-allow-origin" not in wrong_origin.headers

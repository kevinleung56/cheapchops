# Coles Anti-Bot Session Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Coles ingestion clear Imperva's JS check on the Oracle VM by using a browser-grade `curl_cffi` session with persisted cookies and a SeleniumBase UC bootstrap that runs only when a request is challenged.

**Architecture:** A Coles-only session client owns a `curl_cffi` Chrome-impersonated HTTP session and a cookie file on the `/data` volume. When a response body is an Imperva challenge, the client invokes an injectable bootstrapper (real: SeleniumBase UC opens the Coles homepage, clears the JS check and returns `coles.com.au` cookies) once per run, retries the request once, and otherwise hands the challenge response to the existing Coles parser so the run records `blocked` and the existing scheduler cooldown applies. The runner gains a per-source session-client seam, stops a multi-request run at the first blocked-hint response, and appends bootstrap error context to the blocked outcome. `config/sources.yml` enables the session for Coles; the production image installs Chromium, chromedriver and Xvfb.

**Tech Stack:** Python 3.12, `curl_cffi` (Chrome impersonation), `seleniumbase` UC mode, pytest, FastAPI/SQLAlchemy (existing).

**Spec:** `docs/specs/2026-12-28-coles-anti-bot-session-design.md`

## Global Constraints

- Stay strictly on the Oracle VM (`cheapchop-amd`): no residential proxy, no homelab/dev-Mac egress, no managed unblocking API.
- Keep Coles pacing and cooldowns unchanged: `min_spacing_minutes: 60`, one request per adaptive tick, `cooldown_minutes: [240, 720, 1440, 2880]`, cooldown step-down unchanged.
- No login/paywall bypass, no CAPTCHA solving, no `/search/` requests.
- Cookie state file is `data/state/coles_cookies.json` (`/data/state` in prod), mode `0600`, directory `0700`, only `coles.com.au` cookies; never log cookie values or commit the file.
- Tests must be offline: no live network, no browser launch in pytest.
- Do not deploy or rebuild production without explicit user approval.
- Verified VM facts at plan time: 48 GB root filesystem with 35 GB free, 951 MB RAM, 2 GB swap present (369 MB used), existing `cheapchop-api` image 334 MB.
- Commit each task on `main` (public repo; no secrets/cookies/raw snapshots).

## Review Focus

- Imperva challenge/incident served as HTTP 403/429 must end `blocked` (long cooldown), not generic `failed` with the short retry backoff.
- A real Coles page that contains `_Incapsula_Resource` alongside `__NEXT_DATA__` must not be treated as a challenge.
- Bootstrap crash/timeout/missing dependency after a challenge response must return the original challenge response, record `blocked` with the error message, and attempt the browser exactly once.
- A second challenge in the same run after an earlier successful bootstrap must not launch a second browser; remaining requests in that run are skipped.
- Missing, corrupt, or foreign-domain cookie state must behave as no session (or only the Coles cookies), never crash a tick, and never expose cookie values.

---

### Task 1: Imperva challenge detection and Coles parser classification

**Files:**
- Create: `cheapchop/ingestion/challenges.py`
- Create: `tests/test_challenges.py`
- Modify: `cheapchop/adapters/coles.py`
- Modify: `tests/test_coles_adapter.py`

**Interfaces:**
- Produces: `looks_like_imperva_challenge(body: bytes | str) -> bool`.
- `ColesAdapter._extract_next_data` raises `SourceBlockedError` for Imperva check pages missing `__NEXT_DATA__`.

- [ ] **Step 1: Write the failing tests**

In `tests/test_challenges.py`:

```python
from pathlib import Path
from cheapchop.ingestion.challenges import looks_like_imperva_challenge

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "coles"

def test_detects_pardon_and_incident_pages():
    assert looks_like_imperva_challenge((FIXTURES / "challenge.html").read_bytes())
    assert looks_like_imperva_challenge("<html>Request unsuccessful. Incapsula incident ID: 123-456</html>")

def test_incapsula_resource_only_counts_without_next_data():
    check = b'<script src="/_Incapsula_Resource?SWJIYLWA=719d34d31c8e3a6e"></script>'
    assert looks_like_imperva_challenge(check)
    real = b'<script src="/_Incapsula_Resource"></script><script id="__NEXT_DATA__">{}</script>'
    assert not looks_like_imperva_challenge(real)

def test_real_coles_fixtures_are_not_challenges():
    for name in ("listing.html", "product.html"):
        assert not looks_like_imperva_challenge((FIXTURES / name).read_bytes())
```

In `tests/test_coles_adapter.py` add:

```python
def test_coles_parser_raises_blocked_for_imperva_check_page():
    adapter = ColesAdapter()
    request = FetchRequest(key="browse:/browse/fruit-vegetables", url=f"{BASE}/browse/fruit-vegetables", kind="browse")
    body = b'<html><head><script src="/_Incapsula_Resource"></script></head><body></body></html>'
    response = RawResponse(request=request, url=request.url, status_code=200, content_type="text/html", body=body, fetched_at=FETCHED)
    with pytest.raises(SourceBlockedError):
        adapter.parse(response, request)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_challenges.py tests/test_coles_adapter.py -q`
Expected: `ModuleNotFoundError: cheapchop.ingestion.challenges`; the new adapter test fails with `ParseError` instead of `SourceBlockedError`.

- [ ] **Step 3: Implement**

Create `cheapchop/ingestion/challenges.py`:

```python
IMPERVA_TEXT_MARKERS = ("pardon our interruption", "incapsula incident id", "request unsuccessful")

def looks_like_imperva_challenge(body: bytes | str) -> bool:
    text = body.decode("utf-8", errors="ignore") if isinstance(body, bytes) else body
    lowered = text.lower()
    if any(marker in lowered for marker in IMPERVA_TEXT_MARKERS):
        return True
    return "_incapsula_resource" in lowered and "__next_data__" not in lowered
```

In `cheapchop/adapters/coles.py::_extract_next_data`, in the `node is None` branch, call `looks_like_imperva_challenge(text)` and raise `SourceBlockedError("Coles bot-check/challenge page (no product data)")` when true (keep the existing challenge marker tuple too).

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_challenges.py tests/test_coles_adapter.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cheapchop/ingestion/challenges.py cheapchop/adapters/coles.py tests/test_challenges.py tests/test_coles_adapter.py
git commit -m "Recognise Imperva challenge pages in the Coles adapter"
```

---

### Task 2: Cookie store

**Files:**
- Create: `cheapchop/ingestion/coles_session.py`
- Create: `tests/test_coles_session.py`

**Interfaces:**
- Produces: `COLES_COOKIE_FILENAME = "coles_cookies.json"`, `COOKIE_RECORD_FIELDS = ("name", "value", "domain", "path", "expires", "secure", "httpOnly")`.
- Produces: `is_coles_cookie_domain(domain: str | None) -> bool`.
- Produces: `class CookieStore: def __init__(self, path: Path); def load(self) -> list[dict[str, Any]]; def save(self, cookies: Iterable[Mapping[str, Any]]) -> None`.

- [ ] **Step 1: Write the failing tests**

In `tests/test_coles_session.py`:

```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_coles_session.py -q`
Expected: FAIL with import error for `CookieStore` / `is_coles_cookie_domain`.

- [ ] **Step 3: Implement in `cheapchop/ingestion/coles_session.py`**

- `is_coles_cookie_domain`: strip leading dot, lower; true for `coles.com.au` or anything ending `.coles.com.au`.
- `CookieStore.save`: filter to Coles domains and valid records; create parent dir `0o700`; write JSON to a temp file in the same directory, `chmod 0o600`, `os.replace` into place; leave no temp file on failure.
- `CookieStore.load`: return `[]` on missing file, invalid JSON, non-list, or invalid records; keep only dict records whose `name`, `value`, `domain` are strings and domain is a Coles domain, with exactly `COOKIE_RECORD_FIELDS` keys. Never include cookie values in exception messages.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_coles_session.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cheapchop/ingestion/coles_session.py tests/test_coles_session.py
git commit -m "Add Coles cookie state store"
```

---

### Task 3: Coles session client with bootstrap-on-challenge

**Files:**
- Modify: `cheapchop/ingestion/coles_session.py`
- Modify: `tests/test_coles_session.py`

**Interfaces:**
- Produces: `class BootstrapError(Exception)`, `class SessionBootstrapper(Protocol)` with `bootstrap(self) -> list[dict[str, Any]]`.
- Produces: `@dataclass class SessionFetchResult: response: RawResponse | None; error: str | None = None; note: str | None = None; blocked_hint: bool = False`.
- Produces: `cookie_records_from_jar(jar: http.cookiejar.CookieJar) -> list[dict[str, Any]]`, `load_cookie_records_into_jar(jar: http.cookiejar.CookieJar, records: Iterable[Mapping[str, Any]]) -> None`.
- Produces: `class ColesSessionClient` with `__init__(self, *, settings: Settings, state_path: Path, impersonate: str = "chrome", bootstrap: SessionBootstrapper | None = None, session_factory: Callable[[], Any] | None = None, sleep: Callable[[float], None] = time.sleep, clock: Callable[[], datetime] = utcnow)`, public attribute `bootstrap`, `begin_run(self) -> None`, `fetch(self, request: FetchRequest) -> SessionFetchResult`.

- [ ] **Step 1: Write the failing tests**

Use a fake session whose `.get(url, headers=..., timeout=...)` records calls/headers and returns objects with `.status_code`, `.url`, `.headers`, `.content`, and whose `.cookies.jar` is a stdlib `CookieJar`; a fake bootstrapper records calls and returns cookie records. Cover:
- `test_fetch_returns_real_page_and_persists_session_cookies`: 200 HTML response; result has response, no error/note/blocked_hint; saved cookie file contains a cookie present in the fake jar; seen headers include `Accept-Language: en-AU,en;q=0.9`; bootstrapper not called.
- `test_challenge_bootstraps_once_imports_cookies_and_retries`: responses `[imperva_check, listing]`; bootstrap returns a `.coles.com.au` `reese84` cookie; assert 2 session calls, the retry jar contains `reese84`, result response is the listing, `blocked_hint is False`, saved file has `reese84`.
- `test_challenge_persisting_after_bootstrap_is_blocked_hint`: responses `[imperva_check, imperva_check]`; bootstrap called once; result has original/retry challenge response, `error is None`, `blocked_hint is True`, `note == "challenge persisted after browser bootstrap"`.
- `test_bootstrap_error_returns_original_challenge_with_note`: bootstrapper raises `BootstrapError("chrome missing")`; only 1 session call; result response is the challenge, `error is None`, `blocked_hint is True`, `"chrome missing" in result.note`.
- `test_imperva_403_incident_body_is_blocked_hint_not_fetch_error`: 403 incident body with `bootstrap=None`; `error is None`, `blocked_hint is True`.
- `test_only_one_bootstrap_per_run_and_begin_run_resets`: first challenge bootstraps and retries to a real page; a second challenge in the same run does not call bootstrap again (`note == "browser bootstrap already attempted this run"`, `blocked_hint is True`); after `begin_run()` the next challenge bootstraps once.
- `test_transient_503_retries_then_succeeds`: settings `fetch_max_retries=1`, responses `[503, real]`, sleep recorded; 2 calls, success.
- `test_request_exception_returns_fetch_error`: session raises a request error on every attempt; result has `response is None`, `error` containing the exception type, `blocked_hint is False`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_coles_session.py -q`
Expected: FAIL (missing `ColesSessionClient` et al.).

- [ ] **Step 3: Implement in `cheapchop/ingestion/coles_session.py`**

- Default `session_factory` lazily imports `curl_cffi` and returns `curl_cffi.requests.Session(impersonate=impersonate)`. Construction of `ColesSessionClient` must not import `curl_cffi` or create the session; create it on first `fetch` so CLI/test construction has no side effects. Resolve the cookie jar via `getattr(session.cookies, "jar", session.cookies)`.
- `fetch`: load stored cookies into the jar once; call the session with `{"Accept-Language": "en-AU,en;q=0.9"}` and `settings.fetch_timeout_seconds`. Retry HTTP 5xx/429 and request exceptions up to `settings.fetch_max_retries` with `sleep(min(5.0, 0.5 * 2**attempt))`. Persist jar cookies to `CookieStore` after responses.
- **Classify challenge bodies before the transient 429/5xx retry branch.** A response whose body is an Imperva challenge is handled as a challenge (never retried by the transient backoff loop, whatever its status), so an Imperva 403/429 incident page returns `blocked_hint=True` with `error=None`.
- After a response: if `looks_like_imperva_challenge(response.content)`:
  - if `bootstrap` exists and `_bootstraps_this_run < 1`: increment the counter, call `bootstrap.bootstrap()`; on exception return the original challenge as `SessionFetchResult` with `error=None`, `blocked_hint=True`, `note=f"challenge not cleared: {type(exc).__name__}: {exc}"` (truncate 300). On success load returned cookies into the jar, save them, retry the request once; if the retry is still a challenge return it with `blocked_hint=True`, `note="challenge persisted after browser bootstrap"`.
  - if bootstrap is `None`: return the challenge with `blocked_hint=True`, `note=None`.
  - if the budget was used: return the challenge with `blocked_hint=True`, `note="browser bootstrap already attempted this run"`.
- Non-challenge responses build `RawResponse(request=request, url=str(response.url), status_code=response.status_code, content_type=response.headers.get("content-type"), body=response.content, fetched_at=clock())` and return `error="HTTP {status}"` for final 4xx/5xx errors.
- `begin_run` resets `_bootstraps_this_run = 0`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_coles_session.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cheapchop/ingestion/coles_session.py tests/test_coles_session.py
git commit -m "Add Coles session client with challenge bootstrap retry"
```

---

### Task 4: SeleniumBase browser bootstrapper

**Files:**
- Create: `cheapchop/ingestion/coles_bootstrap.py`
- Create: `tests/test_coles_bootstrap.py`

**Interfaces:**
- Produces: `normalise_browser_cookies(cookies: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]`.
- Produces: `class SeleniumBaseBootstrapper: def __init__(self, *, homepage_url: str = "https://www.coles.com.au/", timeout_seconds: int = 90, headless: bool = False, binary_location: str | None = None); def bootstrap(self) -> list[dict[str, Any]]`.

- [ ] **Step 1: Write the failing tests**

In `tests/test_coles_bootstrap.py`:
- `test_normalise_browser_cookies_filters_domains_and_maps_fields`: Selenium-style dicts (`expiry` → `expires`, defaults `path="/"`, `secure=False`, `httpOnly=False`); drops `evilcoles.com.au` and domains outside `coles.com.au`; output keys are exactly `COOKIE_RECORD_FIELDS`.
- `test_bootstrapper_missing_seleniumbase_raises_bootstrap_error(monkeypatch)`: `monkeypatch.setitem(sys.modules, "seleniumbase", None)` then `SeleniumBaseBootstrapper().bootstrap()` raises `BootstrapError` mentioning seleniumbase/import.
- `test_bootstrapper_construction_does_not_import_seleniumbase`: patch import of `seleniumbase` to raise during construction; constructing `SeleniumBaseBootstrapper(timeout_seconds=5)` succeeds.

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_coles_bootstrap.py -q`
Expected: FAIL with import error.

- [ ] **Step 3: Implement in `cheapchop/ingestion/coles_bootstrap.py`**

- `normalise_browser_cookies`: filter with `is_coles_cookie_domain`, fill missing optional fields, accept `expiry` or `expires`, keep `COOKIE_RECORD_FIELDS`, drop records missing name/value/domain.
- `SeleniumBaseBootstrapper.bootstrap`: import `SB` lazily from `seleniumbase` inside the method (ImportError → `BootstrapError`). Open `homepage_url` in UC mode: `with SB(uc=True, xvfb=not self.headless, headless=self.headless, binary_location=self.binary_location) as sb: sb.activate_cdp_mode(self.homepage_url)` (pass `binary_location` only when set). Poll `sb.get_page_source()` until the deadline: real page when `__NEXT_DATA__` is present and `not looks_like_imperva_challenge(source)`; if interactive verification markers (`verify you are human`, `security check`, `recaptcha`, `hcaptcha`) appear → raise `BootstrapError("interactive verification required")` (do not solve); on timeout → `BootstrapError("timed out waiting for Coles homepage")`. Harvest cookies with `sb.cdp.get_all_cookies()` (fallback `sb.get_cookies()`), normalise, require at least one cookie, close the browser in the context manager/`finally`, and wrap unexpected browser exceptions as `BootstrapError(f"{type(exc).__name__}: {exc}")` without cookie values. Exact SeleniumBase call availability is confirmed in the Task 8 live smoke; unit tests here do not launch a browser.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_coles_bootstrap.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cheapchop/ingestion/coles_bootstrap.py tests/test_coles_bootstrap.py
git commit -m "Add SeleniumBase bootstrap for Coles sessions"
```

---

### Task 5: Runner seam, stop-on-block, and blocked note

**Files:**
- Modify: `cheapchop/ingestion/runner.py`
- Create: `tests/test_coles_session_runner.py`

**Interfaces:**
- `Fetched` gains `note: str | None = None` and `blocked_hint: bool = False`.
- `IngestionService.__init__(..., session_clients: Mapping[str, Any] | None = None)` stores `self.session_clients = dict(session_clients or {})`.
- `run_requests` calls `begin_run()` on a source's session client (when `http_client is None`) and stops at the first `blocked_hint`.
- `_parse_outcome` appends `f" ({fetched.note})"` to blocked error text when present.

- [ ] **Step 1: Write the failing tests**

In `tests/test_coles_session_runner.py`, using `FakeAdapter`, `make_http_client`, `make_settings` patterns from `tests/test_ingestion.py` and a fake session client implementing `begin_run`/`fetch`:
- `test_session_client_fetch_seam_used_for_source`: FakeAdapter payloads for `specials`; `IngestionService(..., session_clients={"fake": fake})`; `run_source("fake")` succeeds with 1 offer; `fake.begin_run_calls == 1`, `fake.fetch_calls == 1`.
- `test_injected_http_client_bypasses_session_client`: pass both `http_client=make_http_client()` and `session_clients={"fake": fake}`; run succeeds; `fake.fetch_calls == 0`.
- `test_challenge_result_records_blocked_with_note`: fake returns `SessionFetchResult(response=challenge_response, blocked_hint=True, note="challenge not cleared: BootstrapError: chrome missing")`; `FakeAdapter(blocked={"specials"})`; report `status == "failed"`, `blocked is True`, a report error contains `chrome missing`; stored `RawDocument.parse_status == "blocked"`; `SourceHealth.last_status == "failed"`.
- `test_blocked_hint_stops_remaining_requests`: FakeAdapter requests `[req1, req2]` and blocks req1; fake returns blocked result for req1; report `request_count == 1`, `fake.fetch_calls == 1`, only one RawDocument stored.
- `test_session_blocked_reaches_scheduler_cooldown`: adaptive scheduler with fake clock/policy on `fake` source, blocked via session client; first tick records `cooldown_level == 1` and cooldown until about 4 hours later; second tick skipped with `cooldown active`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_coles_session_runner.py -q`
Expected: FAIL (`unexpected keyword argument 'session_clients'` / no `blocked_hint`).

- [ ] **Step 3: Implement in `cheapchop/ingestion/runner.py`**

- Add the two `Fetched` fields and the `session_clients` constructor parameter/attribute.
- In `_fetch_one`, after the manual branch: `if self.http_client is None and adapter.source_id in self.session_clients:` call `client.fetch(request)` and return `Fetched(request=request, response=result.response, error=result.error, note=result.note, blocked_hint=result.blocked_hint)`.
- In `run_requests`: before the fetch loop, get `session_client = self.session_clients.get(source_id) if self.http_client is None else None`; call `begin_run()` if present. After appending each fetched item, if `item.blocked_hint`: `del requests[index:]` and break before follow-up planning.
- In `_parse_outcome`'s `SourceBlockedError` branch, build the message from `str(exc)` plus `f" ({fetched.note})"` when `fetched.note` is set, truncate as today.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_coles_session_runner.py tests/test_ingestion.py tests/test_scheduler.py tests/test_coles_adapter.py tests/test_catalog_lifecycle.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cheapchop/ingestion/runner.py tests/test_coles_session_runner.py
git commit -m "Route Coles fetches through session clients and stop on blocks"
```

---

### Task 6: Settings, CLI wiring, config and gitignore

**Files:**
- Modify: `cheapchop/settings.py`
- Modify: `cheapchop/cli.py`
- Modify: `config/sources.yml`
- Modify: `.gitignore`
- Create: `tests/test_coles_wiring.py`

**Interfaces:**
- `Settings.state_dir: Path = Path("data/state")` (env `CHEAPCHOP_STATE_DIR`).
- `cheapchop.cli._build_coles_session(settings: Settings, entry: Mapping[str, Any]) -> ColesSessionClient | None` builds the client when `entry["config"]["session"]["enabled"]` is truthy; `bootstrap` defaults true; `impersonate` defaults `"chrome"`; `bootstrap_timeout_seconds` defaults `90`; `headless` defaults false; optional `binary_location`.
- `_build_service` assigns `service.session_clients["coles"]` when the helper returns a client.
- `config/sources.yml` gains under `coles.config`:
  ```yaml
  session:
    enabled: true
    impersonate: chrome
    bootstrap: true
    bootstrap_timeout_seconds: 90
  ```

- [ ] **Step 1: Write the failing tests**

In `tests/test_coles_wiring.py`:
- `test_checked_in_coles_config_enables_session`: load `config/sources.yml`; `coles.config.session` has `enabled is True`, `bootstrap is True`, `impersonate == "chrome"`.
- `test_build_coles_session_enabled_and_bootstrap_switch`: with a `Settings(config_dir=tmp_path, state_dir=tmp_path / "state")`, `_build_coles_session(settings, entry)` returns a `ColesSessionClient` with `state_path == tmp_path / "state" / "coles_cookies.json"` and a `SeleniumBaseBootstrapper`; `bootstrap: false` gives `client.bootstrap is None`; `enabled: false` gives `None`; constructing either does not import `seleniumbase`.
- `test_build_service_registers_coles_session`: write a temp `sources.yml` with coles session enabled and call `_build_service(settings, session_factory=None)`; `"coles" in service.session_clients`; with `enabled: false` it is absent.
- `test_state_dir_default_and_env_override`: `Settings().state_dir == Path("data/state")`; `Settings(state_dir=Path("/data/state")).state_dir == Path("/data/state")`; `monkeypatch.setenv("CHEAPCHOP_STATE_DIR", "/data/state")` → `Settings().state_dir == Path("/data/state")`.
- `.gitignore` check: `"data/state/" in Path(".gitignore").read_text()`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_coles_wiring.py -q`
Expected: FAIL (no `state_dir`, no `_build_coles_session`, config block missing).

- [ ] **Step 3: Implement**

- Add `state_dir` to `Settings`.
- Add the `session` block to `config/sources.yml` as above.
- Add `data/state/` to `.gitignore`.
- Implement `_build_coles_session` and call it from `_build_service` for `source_id == "coles"`; build `SeleniumBaseBootstrapper(timeout_seconds=..., headless=..., binary_location=...)` only when `bootstrap` is truthy. Imports of session/bootstrap modules must not import `seleniumbase`/`curl_cffi` at module import time.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_coles_wiring.py tests/test_cli.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cheapchop/settings.py cheapchop/cli.py config/sources.yml .gitignore tests/test_coles_wiring.py
git commit -m "Wire the Coles session client into the CLI and config"
```

---

### Task 7: Dependencies, container image, and docs

**Files:**
- Modify: `pyproject.toml`
- Modify: `Dockerfile`
- Modify: `docker-compose.prod.yml`
- Modify: `README.md`
- Modify: `AGENTS.md`
- Modify: `docs/specs/2026-12-28-coles-anti-bot-session-design.md` (record measured VM disk/swap facts)

**Interfaces:**
- No runtime API changes.

- [ ] **Step 1: Add dependencies and install**

In `pyproject.toml` dependencies add `"curl-cffi>=0.16,<1"` and `"seleniumbase>=4.56,<5"`. Run `.venv/bin/pip install -e ".[dev]"` and `.venv/bin/python -c "import curl_cffi, seleniumbase; print(curl_cffi.__version__)"`; expected: a version prints with no import error.

- [ ] **Step 2: Update the container image**

In `Dockerfile`:
- add `CHEAPCHOP_STATE_DIR=/data/state` to the existing `ENV`.
- install Chromium, matching chromedriver, Xvfb and needed libs in the same layer, e.g.:
  ```dockerfile
  RUN apt-get update && apt-get install -y --no-install-recommends \
      chromium chromium-driver xvfb fonts-liberation ca-certificates \
      && rm -rf /var/lib/apt/lists/*
  ```
- In `docker-compose.prod.yml` under `api.environment` add `CHEAPCHOP_STATE_DIR: /data/state`.
- Verify SeleniumBase can launch the installed browser in the image. If SeleniumBase UC requires a Chrome-branded binary, install pinned Google Chrome stable + matching chromedriver instead and record `binary_location` in the `sources.yml` session block.

- [ ] **Step 3: Update docs**

- `README.md`: update the Coles adapter section, scheduling/challenges section and access caveat to describe the approved browser-minted session + `curl_cffi` path, the one-bootstrap-per-run / stop-on-block behaviour, cookie state on `/data/state`, image browser dependency, and the unchanged boundaries (no login/paywall/CAPTCHA solving, no `/search/`, personal-use).
- `AGENTS.md`: add a dated current-state bullet for this change and replace the "no challenge bypass" invariant with the new Coles-only policy wording (personal use; robots-allowed pages; no login/paywall/CAPTCHA solving).
- Design doc: note the measured VM facts (48 GB disk/35 GB free, 2 GB swap present) under Risks.

- [ ] **Step 4: Verify**

Run: `.venv/bin/python -m pytest -q`
Expected: full suite PASS.
Run: `node --check web/app.js && node --check web/sw.js && node --check web/config.js`
Expected: exit 0.
If Docker is available locally: `docker build -t cheapchop-api:verify .`
Expected: image builds (optional locally; required in Task 8 on the VM with approval).

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml Dockerfile docker-compose.prod.yml README.md AGENTS.md docs/specs/2026-12-28-coles-anti-bot-session-design.md
git commit -m "Add Coles browser session dependencies and document the bypass"
```

---

### Task 8: Live VM verification (requires explicit user go-ahead before any production change)

- [ ] **Step 1: Pre-checks (read-only)**
  - Read `/v1/sources` to confirm Coles cooldown has cleared (not before `cooldown_until`).
  - SSH read-only: `df -h /; free -m; swapon --show` — expect ≥30 GB free disk and swap active.
- [ ] **Step 2: After user approval, rebuild and deploy on the VM**
  - Update `/opt/cheapchops` to the new commit, `docker compose -f docker-compose.prod.yml build api`, `docker compose -f docker-compose.prod.yml up -d api`.
  - Verify tools in the container: browser/chromedriver versions and `python -c "import curl_cffi, seleniumbase"`.
- [ ] **Step 3: One live Coles tick**
  - Run `docker compose -f docker-compose.prod.yml exec -T api cheapchop ingest tick --source coles` while sampling `docker stats --no-stream` every ~2 s; record peak memory.
  - Expected: tick succeeds (possibly via one challenge → bootstrap → retry); `/v1/sources` shows Coles `succeeded`; `/data/state/coles_cookies.json` exists with mode 600; no container restart/OOM.
  - If browser OOMs, stop and report; consider lowering Chrome memory (block images/fonts) or confirming swap; if Imperva still hard-blocks the VM IP via the browser, stop and report rather than changing egress.
- [ ] **Step 4: Record the outcome** in `AGENTS.md` current deployed state (commit docs if changed).

# Coles anti-bot session bypass design

**Date:** 2026-12-28
**Status:** approved for implementation (2026-12-28)
**Context:** Coles sits behind Imperva (Incapsula) Advanced Bot Protection. cheapchop's current Coles fetches (`cheapchop/ingestion/runner.py`, `_fetch_one`) create a fresh `httpx.Client` per request with HTTP/1.1, a non-browser TLS fingerprint, the honest `cheapchop/0.1` user agent, and no cookies. Imperva returns an HTTP 200 JS check page (e.g. the 212-byte `_Incapsula_Resource` document) that expects a browser to compute the `reese84` cookie. The Coles parser raises `SourceBlockedError`, the adaptive scheduler records `blocked`, and enters a persisted cooldown. Today Coles is at 7/709 browse pages with two blocks in 13 attempts. The user has decided to bypass the challenge and keep the scraper from getting blocked, **strictly on the Oracle Always Free VM** (no homelab/residential egress, no managed unblocking API).

This explicitly replaces the earlier "no challenge bypass / no headless-browser" decision for Coles. Boundaries that remain: no login/paywall bypass, no CAPTCHA solving or solver services, no Coles `/search/` (robots-disallowed), personal-use volume only.

## Goals

- Normal Coles ticks present one consistent, browser-grade returning session instead of a brand-new bot every hour.
- Clear the Imperva JS check automatically when it is served (real browser executes the JS, mints cookies), then continue with the existing low-volume fetch pattern.
- Keep the existing adaptive scheduler cadence (`min_spacing_minutes: 60`, ~1 request/hour) and existing cooldown escalation unchanged; no request bursts.
- Fail safe and honestly: if the challenge cannot be cleared (e.g. interactive CAPTCHA / blocked IP), record `blocked` and cool down exactly as today.
- Stay strictly on the Oracle VM; no third-party unblocking service, no residential proxy, no egress through the homelab or dev Mac.
- Offline tests for all new behaviour; no live retailer calls in the test suite.

## Non-goals / anti-goals

- No solving interactive CAPTCHA challenges (human-verification widgets): treat as blocked.
- No login/account, paywall, or robots-disallowed `/search/` requests.
- No proxy rotation, no residential/mobile proxies, no external unblocker API.
- No increase in request rate, no concurrent requests, no retry storms.
- No change to Coles parsing semantics, grouping, freshness or lifecycle rules beyond the challenge detection markers.
- No new database tables or scheduler modes; scheduler state stays in `source_schedules`.
- Not trying to make the bypass permanent/unmaintainable: anti-bot is an arms race; re-bootstrap on challenge is expected maintenance.

## Constraints

- Production runs `cheapchop ingest tick --source all` from a 5-minute cron inside the `api` container on the Oracle Always Free AMD micro fallback (small RAM/CPU; exact instance headroom to be measured). `cheapchop_data` volume is mounted at `/data` (`CHEAPCHOP_RAW_DATA_DIR=/data/raw`).
- The Docker image (`python:3.12-slim`) currently contains no browser. Adding a browser grows the image and memory footprint; the browser must therefore run only when a challenge needs clearing, not on every request.
- Tests inject `IngestionService(http_client=httpx.Client(transport=MockTransport(...)))` and must remain offline and browser-free.
- Public repo: no cookies/session state/personal data committed; no session cookies in logs, API responses, raw snapshots or error messages.

## Approaches considered

1. **curl_cffi only (browser-grade HTTP client, persistent cookies).** Swap `httpx` for `curl_cffi` with `impersonate="chrome"`, real browser headers, a persisted cookie jar and warm-up. Cheapest and smallest, but independent testing shows Coles still serves `curl_cffi` the JS check page (it cannot compute `reese84`), so insufficient alone. Folded in as the normal request transport.
2. **Browser-minted session + curl_cffi for the bulk, self-hosted on the Oracle VM (chosen, 2a).** SeleniumBase UC mode runs a real Chrome only when there is no acceptable session / a request is challenged; it clears the JS check, cookies are persisted, and `curl_cffi` reuses the cookies from the same egress IP for normal ticks. No extra infrastructure, stays on the VM. Evidence: an independent test got real Coles pages by taking cookies from a SeleniumBase UC headless session and replaying them in `curl_cffi` (other tools tested — Nodriver headless, Camoufox — did not clear Coles).
   - **Rejected: 2b residential egress via homelab over Tailscale.** Stronger IP trust but violates the user's "strictly on the Oracle VM" constraint and couples cheapchop to home uptime.
3. **Managed unblocking API (Scrapfly/ZenRows/etc.).** Reliable but recurring cost, sends every Coles URL to a third party, and was not chosen.
4. **Full stealth browser + proxy rotation per request (dropped).** Heavy on the micro VM, incompatible with the 1 request/hour cadence and the no-proxy constraint.

## Design (chosen approach)

### 1. Coles session transport (`curl_cffi`)

- Add `curl-cffi` dependency and a Coles-specific fetch path used for `source_id == "coles"` whenever no test `http_client` is injected.
- A long-lived `ColesSessionClient` owns a `curl_cffi.requests.Session` (impersonating a current Chrome profile, e.g. `impersonate="chrome"`) with:
  - real browser TLS/HTTP2 fingerprint and matching default headers produced by the impersonation target, plus `Accept-Language: en-AU,en;q=0.9`;
  - cookie jar loaded from / saved to the persisted state file around requests so Imperva's `visid_incap_*`, `incap_ses_*`, `nlbi_*`, `reese84` cookies are sent consistently;
  - the same timeout, 429/5xx/network retry/backoff behaviour the runner has today (no retries on a 200 challenge page).
- The fetch path must remain injectable so existing tests can still pass an `httpx` mock client and new tests can pass a fake session.

### 2. Challenge detection

- Central detection helper for Imperva responses: markers include `_Incapsula_Resource`, `Incapsula incident ID`, `Pardon Our Interruption`, `Request unsuccessful`, plus the Coles adapter's existing bot-check markers. `X-Iinfo` alone is **not** a block signal (it appears on real pages too); body/content decides.
- Update `cheapchop/adapters/coles.py::_extract_next_data` so the 212-byte Imperva check page (missing `__NEXT_DATA__` but containing `_Incapsula_Resource`) raises `SourceBlockedError` rather than a generic `ParseError`. This keeps the failure classified `blocked` for health/scheduler purposes even if bootstrap fails.

### 3. Browser bootstrap (challenge clearing)

- `SeleniumBaseBootstrapper` runs SeleniumBase in UC mode with real Chrome + matching chromedriver installed in the Docker image. Use Xvfb-backed mode (`xvfb=True`) as the default since SeleniumBase warns headless UC can be detectable; `headless=True` remains a config fallback. Verify in a live smoke which gets a real Coles page from the VM.
- Flow: open `https://www.coles.com.au/` (homepage warm-up), wait up to a bounded timeout for Imperva's JS to finish and the real page to render (poll for real content / `__NEXT_DATA__` and absence of challenge markers); collect all cookies whose domain matches `coles.com.au`; close the browser/driver reliably in a `finally`.
- If a human CAPTCHA/verification appears, do **not** solve it: return `blocked` and let the existing cooldown escalate.
- Browser launch happens **at most once per challenged fetch**, only after a response was detected as a challenge:
  1. normal fetch with session (existing cookies if any);
  2. if challenge → bootstrap once → import cookies → retry the request once;
  3. if still challenge/failure → return that response; parser records `blocked`; scheduler does its existing cooldown (no inner loop, no repeated bootstrap).
- Low-memory hygiene on the VM: run the browser only during the bootstrap call, close it promptly, and use sensible Chrome flags (e.g. `--no-sandbox` in container, `--disable-dev-shm-usage`, disable GPU/extensions, optionally block images/media/fonts during warm-up to cut memory and bandwidth).
- Bootstrapper is behind a small interface (returns cookies), injected into the session client, so unit tests use a fake bootstrapper and never launch a browser.

### 4. Session persistence

- New setting `state_dir` (env `CHEAPCHOP_STATE_DIR`), default `data/state` locally and `/data/state` in `docker-compose.prod.yml` (same `cheapchop_data` volume, survives rebuilds).
- Cookie file e.g. `coles_cookies.json`: list of cookie records (name, value, domain, path, expires, secure, httpOnly) restricted to `coles.com.au` domains; written atomically (temp + replace), directory `0700`, file `0600`; `data/state/` added to `.gitignore`.
- Missing or corrupt state file is treated as "no session" (then bootstrap only if challenged); never crash the tick. Never log cookie values.

### 5. Wiring and configuration

- Extend `IngestionService` with optional per-source session fetchers (or equivalent minimal seam); `_fetch_one` delegates for a registered source. `cli._build_service` wires the Coles session client when the Coles config enables it, passing `settings.state_dir`.
- Config under `coles.config.session` in `config/sources.yml`:
  ```yaml
  session:
    enabled: true            # curl_cffi transport + persisted cookie jar
    impersonate: chrome      # curl_cffi impersonation target
    bootstrap: true          # allow browser re-mint when challenged
    bootstrap_timeout_seconds: 90
  ```
  - `enabled: false` (code default for any source without the block) keeps today's plain `httpx` path.
  - `bootstrap: false` keeps `curl_cffi` + cookies but never launches a browser (challenges fail as `blocked` as today).
  - The checked-in `config/sources.yml` ships with `enabled: true` and `bootstrap: true` for Coles, so a rebuilt production image uses it with no extra env/flag.
  - Tests that inject `http_client` bypass the session client entirely (existing offline tests unchanged).
- Challenge retry stays inside the single `run_requests` request execution, so the scheduler's one-request-per-tick contract, claim lease and cooldown counters are unchanged.

### 5a. Run-level failure handling and status classification

- **Challenge responses are body-classified regardless of HTTP status.** Any response whose body matches Imperva check/block markers (200 check page, or 403/429 incident/"Pardon Our Interruption"/"Request unsuccessful" page) is returned to the parser with no generic fetch error, so the Coles adapter raises `SourceBlockedError` and the run is recorded `blocked` (triggering the existing 4h→12h→24h→48h blocked cooldown), not a generic 15m `failed`. `404`/`410` keep their existing product-verify and browse-empty semantics; non-Imperva 4xx/5xx keep today's retry/backoff and `failed` treatment.
- **First block ends a multi-request run.** If a request in any Coles run (`ingest run --source coles`, etc.) ends `blocked`, the runner stops issuing further requests for that source in that run. At most one browser bootstrap is attempted per run (and per adaptive tick, which already fetches one request). This keeps the no-burst/no-retry-storm goal on ad-hoc full runs too.
- **Bootstrap failure after a challenge response → `blocked`.** If the browser cannot clear the challenge (missing Chrome, timeout, exception, interactive CAPTCHA, or retry still challenged), keep the original challenge response as the raw document so parsing records `blocked`; include the bootstrap error text in the reported error/health message. Fetch/network errors with no response remain `failed` with the normal short failure backoff.

### 6. Docker image

- `Dockerfile`: install Chrome/Chromium + matching chromedriver and required system libs (and Xvfb if using the Xvfb path), plus Python deps `curl-cffi` and `seleniumbase`. Prefer pinning versions so the image build is reproducible.
- Confirm the browser works inside the container as non-root/root with `--no-sandbox` and that the image still builds on the VM within its disk/memory limits.

### 7. Docs and policy

- Update `README.md`, `AGENTS.md` and the relevant Coles caveat text: this repo now clears Imperva's JS check with a real browser session on robots-allowed paths (personal use), while still excluding login/paywall/CAPTCHA-solving and `/search/`.
- Note the dependency on `seleniumbase` + browser in the image and the state file location/permissions.

## Testing

Offline only:
- Imperva challenge detection: 212-byte `_Incapsula_Resource` page → `SourceBlockedError`; 403/429 Imperva incident/pardon bodies → `blocked` (not generic `failed`); real listing/product fixtures still parse; `X-Iinfo` on a real page alone does not block; 404/410 lifecycle semantics unchanged.
- Fake session client + fake bootstrapper: normal response → no bootstrap; challenge → bootstrap called once, cookies imported, request retried once, success parsed; challenge persists after retry → `blocked` with no second bootstrap.
- Bootstrap failure/exception after a challenge response → `blocked` reported with error context, raw document marked `blocked`, scheduler cooldown escalation unchanged (4h→12h→24h→48h cap); network failure with no response → `failed` with failure backoff.
- Multi-request run: first `blocked` outcome stops further requests for that source; at most one bootstrap per run.
- Config: `session.enabled: false` → existing `httpx` path; `bootstrap: false` → `curl_cffi` + cookies with no browser; injected `http_client` overrides the session client in tests.
- Cookie store: round-trip, atomic write, `0600` file mode, domain filtering, corrupt file ignored.
- Existing Coles/runner/scheduler/API tests remain green; no live network or browser in the suite.
- Syntax check `node --check` not affected; `pytest -q` full suite.

## Calls settled during builder review

- Full-plan runs stop at the first `blocked` outcome and allow at most one bootstrap per run, so `ingest run --source coles` cannot turn into a browser-launch storm.
- Config is nested `coles.config.session` with separate `enabled` and `bootstrap` switches; the checked-in Coles config turns both on, and test-injected `http_client` takes precedence.
- Imperva challenge/block bodies are classified `blocked` for any HTTP status (including 403/429) and passed to the parser as the raw response rather than a generic fetch error.
- A failed or crashed bootstrap after receiving a challenge response records `blocked` (with the browser/bootstrap error in the message), not generic `failed`.

## Risks / open items

- **Measured VM facts (plan time, 2026-12-28):** the Oracle VM's root filesystem is 48 GB with 35 GB free; RAM is 951 MB; 2 GB of swap is present with 369 MB used; the existing `cheapchop-api` image is 334 MB. The larger image (Chromium/chromedriver/Xvfb + curl-cffi/SeleniumBase) and peak Chrome memory during a bootstrap still need a live `docker stats`/image-size check on the VM during the gated deployment step; no rebuild or deployment has been performed yet.
- **VM memory headroom:** Chrome during bootstrap could OOM the small AMD micro alongside Postgres/API. Measure in a live spike (`docker stats`); if needed, tune flags/disable images during warm-up (swap is already present: 2 GB, 369 MB used at plan time). This is an implementation gate.
- **Datacenter IP trust:** staying on the Oracle VM means no residential IP fallback. A browser-minted session may still be re-challenged or hard-blocked by Imperva; we will test during implementation, and if it fails, record `blocked` and revisit with the user rather than changing egress.
- **Live smoke:** verification requires a single live Coles request from the VM after deployment (user approval needed before deploy; repo rule: do not deploy/touch production without checking).
- **Cooldown state:** Coles is currently cooling down until 2026-12-28 21:24 AEDT; deployment/verification should happen after that or account for it.
- 7-day catalogue comparability vs 14-day browse refresh is a separate data-quality topic, not part of this bypass design.

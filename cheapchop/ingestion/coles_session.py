from __future__ import annotations

import http.cookiejar
import json
import logging
import math
import os
import tempfile
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from cheapchop.ingestion.adapters.base import RawResponse
from cheapchop.ingestion.challenges import looks_like_imperva_challenge
from cheapchop.ingestion.schemas import FetchRequest
from cheapchop.settings import Settings
from cheapchop.timeutil import utcnow

logger = logging.getLogger(__name__)

COLES_COOKIE_FILENAME = "coles_cookies.json"
COOKIE_RECORD_FIELDS = ("name", "value", "domain", "path", "expires", "secure", "httpOnly")
COLES_DOMAIN = "coles.com.au"


def coerce_cookie_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        stripped = value.strip().lower()
        if stripped in ("true", "1", "yes"):
            return True
        if stripped in ("false", "0", "no", ""):
            return False
        return bool(stripped)
    return bool(value)


def normalise_cookie_expiry(value: Any) -> tuple[bool, float | None]:
    """Validate a cookie expiry and convert session/non-positive values to None.

    Returns (is_valid, expires). Non-numeric/non-finite values are invalid;
    numeric values <= 0 (including CDP's -1 for session cookies) become None
    so the cookie survives cookie-jar expiry sweeps.
    """
    if value is None:
        return True, None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False, None
    try:
        number = float(value)
    except (OverflowError, ValueError):
        return False, None
    if not math.isfinite(number):
        return False, None
    if number <= 0:
        return True, None
    return True, number


def is_coles_cookie_domain(domain: str | None) -> bool:
    if not domain:
        return False
    normalized = domain.lstrip(".").lower()
    return normalized == COLES_DOMAIN or normalized.endswith(f".{COLES_DOMAIN}")


def _project_record(cookie: Mapping[str, Any]) -> dict[str, Any] | None:
    if not isinstance(cookie, Mapping):
        return None
    if not all(isinstance(cookie.get(key), str) for key in ("name", "value", "domain")):
        return None
    if not is_coles_cookie_domain(cookie["domain"]):
        return None
    path = cookie.get("path")
    if path is None or path == "":
        path = "/"
    elif not isinstance(path, str):
        return None
    valid_expiry, expires = normalise_cookie_expiry(cookie.get("expires"))
    if not valid_expiry:
        return None
    return {
        "name": cookie["name"],
        "value": cookie["value"],
        "domain": cookie["domain"],
        "path": path,
        "expires": expires,
        "secure": coerce_cookie_bool(cookie.get("secure", False)),
        "httpOnly": coerce_cookie_bool(cookie.get("httpOnly", False)),
    }


class CookieStore:
    def __init__(self, path: Path):
        self.path = path

    def load(self) -> list[dict[str, Any]]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(raw, list):
            return []
        cookies: list[dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict) or set(item) != set(COOKIE_RECORD_FIELDS):
                continue
            record = _project_record(item)
            if record is not None:
                cookies.append(record)
        return cookies

    def save(self, cookies: Iterable[Mapping[str, Any]]) -> None:
        records = [record for record in (_project_record(c) for c in cookies) if record is not None]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(self.path.parent, 0o700)
        fd, tmp_name = tempfile.mkstemp(dir=self.path.parent, prefix=f".{self.path.name}.")
        try:
            try:
                os.fchmod(fd, 0o600)
                handle = os.fdopen(fd, "w", encoding="utf-8")
            except BaseException:
                os.close(fd)
                raise
            with handle:
                json.dump(records, handle)
            os.replace(tmp_name, self.path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except FileNotFoundError:
                pass
            raise


def _cookie_http_only(cookie: Any) -> bool:
    rest = getattr(cookie, "_rest", None)
    if isinstance(rest, dict):
        for key in ("HttpOnly", "httponly", "http_only"):
            if key in rest and coerce_cookie_bool(rest[key]):
                return True
    checker = getattr(cookie, "has_nonstandard_attr", None)
    if callable(checker):
        try:
            return bool(checker("HttpOnly"))
        except Exception:
            return False
    return False


def cookie_records_from_jar(jar: http.cookiejar.CookieJar) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for cookie in jar:
        records.append(
            {
                "name": cookie.name,
                "value": cookie.value,
                "domain": cookie.domain,
                "path": cookie.path or "/",
                "expires": cookie.expires,
                "secure": bool(cookie.secure),
                "httpOnly": _cookie_http_only(cookie),
            }
        )
    return records


def load_cookie_records_into_jar(
    jar: http.cookiejar.CookieJar,
    records: Iterable[Mapping[str, Any]],
) -> None:
    for raw in records:
        if not isinstance(raw, Mapping):
            continue
        record = _project_record(raw)
        if record is None:
            continue
        domain = record["domain"]
        expires = record["expires"]
        if expires is not None:
            try:
                expires = float(expires)
            except (TypeError, ValueError):
                expires = None
            else:
                if not math.isfinite(expires) or expires <= 0:
                    expires = None
        rest = {"HttpOnly": True} if record["httpOnly"] else {}
        try:
            cookie = http.cookiejar.Cookie(
                version=0,
                name=record["name"],
                value=record["value"],
                port=None,
                port_specified=False,
                domain=domain,
                domain_specified=domain.startswith("."),
                domain_initial_dot=domain.startswith("."),
                path=record["path"],
                path_specified=bool(record["path"]),
                secure=record["secure"],
                expires=expires,
                discard=expires is None,
                comment=None,
                comment_url=None,
                rest=rest,
                rfc2109=False,
            )
            jar.set_cookie(cookie)
        except (TypeError, ValueError, AttributeError):
            continue


class BootstrapError(Exception):
    """The browser bootstrap failed to clear an Imperva challenge."""


class SessionBootstrapper(Protocol):
    def bootstrap(self) -> list[dict[str, Any]]: ...


@dataclass
class SessionFetchResult:
    response: RawResponse | None
    error: str | None = None
    note: str | None = None
    blocked_hint: bool = False


@dataclass
class ChallengeBootstrapResult:
    """Cookies harvested from a browser challenge, optionally with page HTML."""

    cookies: list[dict[str, Any]]
    body: bytes | None = None
    url: str | None = None
    content_type: str | None = None


class ColesSessionClient:
    def __init__(
        self,
        *,
        settings: Settings,
        state_path: Path,
        impersonate: str = "chrome",
        bootstrap: SessionBootstrapper | None = None,
        session_factory: Callable[[], Any] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], datetime] = utcnow,
    ):
        self.settings = settings
        self.state_path = state_path
        self.impersonate = impersonate
        self.bootstrap = bootstrap
        self.session_factory = session_factory
        self.sleep = sleep
        self.clock = clock
        self._cookie_store = CookieStore(state_path)
        self._session: Any = None
        self._cookies_loaded = False
        self._bootstraps_this_run = 0

    def begin_run(self) -> None:
        self._bootstraps_this_run = 0

    def _default_session_factory(self) -> Any:
        from curl_cffi import requests as curl_requests

        return curl_requests.Session(impersonate=self.impersonate)

    def _get_session_and_jar(self) -> tuple[Any, Any]:
        if self._session is None:
            factory = self.session_factory or self._default_session_factory
            self._session = factory()
        session = self._session
        jar = getattr(session.cookies, "jar", session.cookies)
        if not self._cookies_loaded:
            load_cookie_records_into_jar(jar, self._cookie_store.load())
            self._cookies_loaded = True
        return session, jar

    def _save_jar(self, jar: Any) -> None:
        try:
            self._cookie_store.save(cookie_records_from_jar(jar))
        except OSError as exc:
            logger.warning(
                "Could not persist Coles cookie state: %s", type(exc).__name__
            )

    def _headers(self, request: FetchRequest) -> dict[str, str]:
        return {"Accept-Language": "en-AU,en;q=0.9", **request.headers}

    def _send(self, session: Any, request: FetchRequest, headers: dict[str, str]) -> Any:
        if request.method == "POST" or request.body is not None:
            return session.post(
                request.url,
                headers=headers,
                data=request.body,
                timeout=self.settings.fetch_timeout_seconds,
            )
        return session.get(
            request.url,
            headers=headers,
            timeout=self.settings.fetch_timeout_seconds,
        )

    def _raw_response(self, request: FetchRequest, response: Any) -> RawResponse:
        return RawResponse(
            request=request,
            url=str(response.url),
            status_code=response.status_code,
            content_type=response.headers.get("content-type"),
            body=response.content,
            fetched_at=self.clock(),
        )

    def fetch(self, request: FetchRequest) -> SessionFetchResult:
        session, jar = self._get_session_and_jar()
        headers = self._headers(request)
        max_retries = max(0, self.settings.fetch_max_retries)
        last_error: str | None = None
        last_raw: RawResponse | None = None

        for attempt in range(max_retries + 1):
            try:
                response = self._send(session, request, headers)
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                last_raw = None
                if attempt < max_retries:
                    self.sleep(min(5.0, 0.5 * (2**attempt)))
                    continue
                return SessionFetchResult(response=None, error=last_error)
            self._save_jar(jar)
            raw = self._raw_response(request, response)
            if looks_like_imperva_challenge(response.content):
                return self._handle_challenge(session, jar, request, raw)
            if response.status_code >= 500 or response.status_code == 429:
                last_error = f"HTTP {response.status_code}"
                last_raw = raw
                if attempt < max_retries:
                    self.sleep(min(5.0, 0.5 * (2**attempt)))
                    continue
                return SessionFetchResult(response=last_raw, error=last_error)
            if response.status_code >= 400:
                return SessionFetchResult(response=raw, error=f"HTTP {response.status_code}")
            return SessionFetchResult(response=raw)

    def _handle_challenge(
        self,
        session: Any,
        jar: Any,
        request: FetchRequest,
        challenge: RawResponse,
    ) -> SessionFetchResult:
        if self.bootstrap is None:
            return SessionFetchResult(response=challenge, error=None, blocked_hint=True, note=None)
        if self._bootstraps_this_run >= 1:
            return SessionFetchResult(
                response=challenge,
                error=None,
                blocked_hint=True,
                note="browser bootstrap already attempted this run",
            )
        self._bootstraps_this_run += 1
        page_body: bytes | None = None
        page_url = request.url
        page_content_type = "text/html; charset=utf-8"
        try:
            bootstrap_page = getattr(self.bootstrap, "bootstrap_page", None)
            if callable(bootstrap_page) and request.kind not in ("prices", "catalogue"):
                boot_result = bootstrap_page(
                    request.url, cookies=cookie_records_from_jar(jar)
                )
                cookies = boot_result.cookies
                page_body = boot_result.body
                page_url = boot_result.url or request.url
                page_content_type = boot_result.content_type or page_content_type
            else:
                cookies = self.bootstrap.bootstrap()
        except Exception as exc:
            note = f"challenge not cleared: {type(exc).__name__}: {exc}"
            return SessionFetchResult(
                response=challenge,
                error=None,
                blocked_hint=True,
                note=note[:300],
            )
        load_cookie_records_into_jar(jar, cookies or [])
        self._save_jar(jar)
        # Browse/discovery pages can use the browser-rendered HTML directly;
        # product/verify pages still use curl so 404/410 lifecycle semantics
        # come from the real HTTP status.
        if page_body is not None and request.kind not in ("product", "verify"):
            browser_raw = RawResponse(
                request=request,
                url=page_url,
                status_code=200,
                content_type=page_content_type,
                body=page_body,
                fetched_at=self.clock(),
            )
            if looks_like_imperva_challenge(page_body):
                return SessionFetchResult(
                    response=browser_raw,
                    error=None,
                    blocked_hint=True,
                    note="challenge persisted after browser fetch",
                )
            return SessionFetchResult(response=browser_raw)
        try:
            response = self._send(session, request, self._headers(request))
        except Exception as exc:
            return SessionFetchResult(response=None, error=f"{type(exc).__name__}: {exc}")
        self._save_jar(jar)
        retry_raw = self._raw_response(request, response)
        if looks_like_imperva_challenge(response.content):
            return SessionFetchResult(
                response=retry_raw,
                error=None,
                blocked_hint=True,
                note="challenge persisted after browser bootstrap",
            )
        error = f"HTTP {response.status_code}" if response.status_code >= 400 else None
        return SessionFetchResult(response=retry_raw, error=error)

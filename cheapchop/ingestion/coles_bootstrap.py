from __future__ import annotations

import time
from collections.abc import Iterable, Mapping
from typing import Any

from cheapchop.ingestion.challenges import looks_like_imperva_challenge
from cheapchop.ingestion.coles_session import (
    BootstrapError,
    COOKIE_RECORD_FIELDS,
    coerce_cookie_bool,
    is_coles_cookie_domain,
    normalise_cookie_expiry,
)

REAL_PAGE_MARKER = "__next_data__"
INTERACTIVE_VERIFICATION_MARKERS = (
    "verify you are human",
    "security check",
    "recaptcha",
    "hcaptcha",
)
POLL_INTERVAL_SECONDS = 0.5


def _cookie_field(cookie: Any, *names: str, default: Any = None) -> Any:
    if isinstance(cookie, Mapping):
        for name in names:
            if name in cookie and cookie[name] is not None:
                return cookie[name]
        return default
    for name in names:
        if hasattr(cookie, name):
            value = getattr(cookie, name)
            if value is not None:
                return value
    return default


def normalise_browser_cookies(cookies: Iterable[Any]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for cookie in cookies:
        if isinstance(cookie, Mapping):
            source = cookie
        elif hasattr(cookie, "name") and hasattr(cookie, "value") and hasattr(cookie, "domain"):
            source = cookie
        else:
            continue
        name = _cookie_field(source, "name")
        value = _cookie_field(source, "value")
        domain = _cookie_field(source, "domain")
        if not all(isinstance(field, str) for field in (name, value, domain)):
            continue
        if not is_coles_cookie_domain(domain):
            continue
        path = _cookie_field(source, "path", default="/")
        if not isinstance(path, str) or not path:
            path = "/"
        expiry_raw = _cookie_field(source, "expires", "expiry")
        valid_expiry, expires = normalise_cookie_expiry(expiry_raw)
        if not valid_expiry:
            expires = None
        if coerce_cookie_bool(_cookie_field(source, "session", default=False)):
            expires = None
        record = {
            "name": name,
            "value": value,
            "domain": domain,
            "path": path,
            "expires": expires,
            "secure": coerce_cookie_bool(_cookie_field(source, "secure", default=False)),
            "httpOnly": coerce_cookie_bool(
                _cookie_field(source, "httpOnly", "http_only", "httponly", default=False)
            ),
        }
        records.append({field: record[field] for field in COOKIE_RECORD_FIELDS})
    return records


class SeleniumBaseBootstrapper:
    def __init__(
        self,
        *,
        homepage_url: str = "https://www.coles.com.au/",
        timeout_seconds: int = 90,
        headless: bool = False,
        binary_location: str | None = None,
    ):
        self.homepage_url = homepage_url
        self.timeout_seconds = timeout_seconds
        self.headless = headless
        self.binary_location = binary_location

    def bootstrap(self) -> list[dict[str, Any]]:
        try:
            from seleniumbase import SB
        except Exception as exc:
            raise BootstrapError(f"seleniumbase import failed: {exc}") from exc

        try:
            return self._run_browser(SB)
        except BootstrapError:
            raise
        except Exception as exc:
            raise BootstrapError(f"{type(exc).__name__}: {exc}") from exc

    def _run_browser(self, sb_class: Any) -> list[dict[str, Any]]:
        sb_kwargs: dict[str, Any] = {
            "uc": True,
            "xvfb": not self.headless,
            "headless": self.headless,
        }
        if self.binary_location:
            sb_kwargs["binary_location"] = self.binary_location

        with sb_class(**sb_kwargs) as sb:
            sb.activate_cdp_mode(self.homepage_url)
            self._wait_for_homepage(sb)
            cookies = self._harvest_cookies(sb)

        if not cookies:
            raise BootstrapError("no Coles cookies obtained from browser")
        return cookies

    def _wait_for_homepage(self, sb: Any) -> None:
        deadline = time.monotonic() + max(0, self.timeout_seconds)
        while True:
            source = sb.get_page_source() or ""
            lowered = source.lower()
            if REAL_PAGE_MARKER in lowered and not looks_like_imperva_challenge(source):
                return
            if any(marker in lowered for marker in INTERACTIVE_VERIFICATION_MARKERS):
                raise BootstrapError("interactive verification required")
            if time.monotonic() >= deadline:
                raise BootstrapError("timed out waiting for Coles homepage")
            time.sleep(POLL_INTERVAL_SECONDS)

    def _harvest_cookies(self, sb: Any) -> list[dict[str, Any]]:
        cdp = getattr(sb, "cdp", None)
        if cdp is not None and hasattr(cdp, "get_all_cookies"):
            try:
                cdp_cookies = cdp.get_all_cookies()
            except Exception:
                cdp_cookies = None
            records = normalise_browser_cookies(cdp_cookies or [])
            if records:
                return records
        return normalise_browser_cookies(sb.get_cookies() or [])

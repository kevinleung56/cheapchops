from __future__ import annotations

import time
from collections.abc import Iterable, Mapping
from typing import Any

from cheapchop.ingestion.challenges import looks_like_imperva_challenge
from cheapchop.ingestion.coles_session import BootstrapError, COOKIE_RECORD_FIELDS, is_coles_cookie_domain

REAL_PAGE_MARKER = "__next_data__"
INTERACTIVE_VERIFICATION_MARKERS = (
    "verify you are human",
    "security check",
    "recaptcha",
    "hcaptcha",
)
POLL_INTERVAL_SECONDS = 0.5


def normalise_browser_cookies(cookies: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for cookie in cookies:
        if not isinstance(cookie, Mapping):
            continue
        if not all(isinstance(cookie.get(key), str) for key in ("name", "value", "domain")):
            continue
        if not is_coles_cookie_domain(cookie["domain"]):
            continue
        expires = cookie.get("expires")
        if expires is None:
            expires = cookie.get("expiry")
        record = {
            "name": cookie["name"],
            "value": cookie["value"],
            "domain": cookie["domain"],
            "path": cookie.get("path") or "/",
            "expires": expires,
            "secure": bool(cookie.get("secure", False)),
            "httpOnly": bool(cookie.get("httpOnly", False)),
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
        except ImportError as exc:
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
            raw_cookies = self._harvest_cookies(sb)

        cookies = normalise_browser_cookies(raw_cookies)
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

    def _harvest_cookies(self, sb: Any) -> Any:
        cdp = getattr(sb, "cdp", None)
        if cdp is not None and hasattr(cdp, "get_all_cookies"):
            try:
                cookies = cdp.get_all_cookies()
            except Exception:
                cookies = None
            if cookies:
                return cookies
        return sb.get_cookies()

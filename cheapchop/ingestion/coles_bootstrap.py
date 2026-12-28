from __future__ import annotations

import multiprocessing
import os
import signal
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


LAUNCH_GRACE_SECONDS = 60
ISOLATION_POLL_SECONDS = 0.2


def _bootstrap_child(
    connection: Any, options: dict[str, Any]
) -> None:
    """Run the browser in a separate process group so it can be killed."""
    try:
        os.setsid()
    except OSError:
        pass
    try:
        bootstrapper = SeleniumBaseBootstrapper(**options, isolate=False)
        cookies = bootstrapper._bootstrap_in_process()
        connection.send(("ok", cookies))
    except BaseException as exc:  # noqa: BLE001 - forwarded to the parent
        try:
            connection.send(("error", f"{type(exc).__name__}: {exc}"))
        except Exception:
            pass
    finally:
        try:
            connection.close()
        except Exception:
            pass


class SeleniumBaseBootstrapper:
    def __init__(
        self,
        *,
        homepage_url: str = "https://www.coles.com.au/",
        timeout_seconds: int = 90,
        headless: bool = False,
        binary_location: str | None = None,
        isolate: bool = False,
    ):
        self.homepage_url = homepage_url
        self.timeout_seconds = timeout_seconds
        self.headless = headless
        self.binary_location = binary_location
        self.isolate = isolate

    def _options(self) -> dict[str, Any]:
        return {
            "homepage_url": self.homepage_url,
            "timeout_seconds": self.timeout_seconds,
            "headless": self.headless,
            "binary_location": self.binary_location,
        }

    def bootstrap(self) -> list[dict[str, Any]]:
        if self.isolate:
            return self._bootstrap_isolated()
        return self._bootstrap_in_process()

    def _bootstrap_in_process(self) -> list[dict[str, Any]]:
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

    def _bootstrap_isolated(self) -> list[dict[str, Any]]:
        if "fork" not in multiprocessing.get_all_start_methods():
            return self._bootstrap_in_process()
        context = multiprocessing.get_context("fork")
        parent_connection, child_connection = context.Pipe(duplex=False)
        process = context.Process(
            target=_bootstrap_child,
            args=(child_connection, self._options()),
            daemon=True,
        )
        process.start()
        child_connection.close()
        budget = max(1, self.timeout_seconds) + LAUNCH_GRACE_SECONDS
        deadline = time.monotonic() + budget
        result: tuple[str, Any] | None = None
        timed_out = False
        try:
            while time.monotonic() < deadline:
                if parent_connection.poll(ISOLATION_POLL_SECONDS):
                    result = parent_connection.recv()
                    break
                if not process.is_alive():
                    if parent_connection.poll(0):
                        result = parent_connection.recv()
                    break
            else:
                timed_out = True
        finally:
            try:
                parent_connection.close()
            except Exception:
                pass
            if process.is_alive():
                self._terminate_process_group(process)
            process.join(timeout=5)
            if process.is_alive():
                process.kill()
                process.join(timeout=5)
        if result is None:
            if timed_out:
                raise BootstrapError(
                    f"browser bootstrap timed out after {budget}s"
                )
            raise BootstrapError(
                f"browser bootstrap exited without a result (code {process.exitcode})"
            )
        status, payload = result
        if status == "ok":
            return payload
        raise BootstrapError(str(payload))

    @staticmethod
    def _terminate_process_group(process: Any) -> None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                process.kill()
            except Exception:
                pass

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

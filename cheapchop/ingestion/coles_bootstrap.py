from __future__ import annotations

import multiprocessing
import os
import re
import shutil
import signal
import subprocess
import time
from collections.abc import Iterable, Mapping
from contextlib import contextmanager
from typing import Any

from cheapchop.ingestion.challenges import looks_like_imperva_challenge
from cheapchop.ingestion.coles_session import (
    BootstrapError,
    ChallengeBootstrapResult,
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


LAUNCH_GRACE_SECONDS = 150
ISOLATION_POLL_SECONDS = 0.2
CDP_HANDSHAKE_WAIT_SECONDS = 2.0


def _bound_connection_wait(connection_cls: Any, seconds: float) -> Any:
    original = connection_cls.wait

    async def bounded_wait(self: Any, t: int | float | None = None) -> Any:
        return await original(self, seconds if t is None else t)

    # SeleniumBase's Connection metaclass blocks normal class attribute
    # assignment, so bypass it explicitly for this scoped patch.
    type.__setattr__(connection_cls, "wait", bounded_wait)

    def restore() -> None:
        type.__setattr__(connection_cls, "wait", original)

    return restore


@contextmanager
def _bounded_page_wait(seconds: float = CDP_HANDSHAKE_WAIT_SECONDS):
    """Cap SeleniumBase's unbounded page.wait() during CDP mode handshake."""
    try:
        from seleniumbase.undetected.cdp_driver.connection import Connection
    except Exception:
        yield
        return
    restore = _bound_connection_wait(Connection, seconds)
    try:
        yield
    finally:
        restore()
DEFAULT_BROWSER_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/156.0.0.0 Safari/537.36"
)


def _bootstrap_child(
    connection: Any,
    options: dict[str, Any],
    deadline: float,
    target_url: str | None,
    cookies: list[dict[str, Any]] | None,
) -> None:
    """Run the browser in a separate process group so it can be killed."""
    try:
        os.setsid()
    except OSError:
        pass
    try:
        bootstrapper = SeleniumBaseBootstrapper(**options, isolate=False)
        result = bootstrapper._bootstrap_in_process(
            skip_cleanup=True,
            deadline=deadline,
            target_url=target_url,
            cookies=cookies,
        )
        connection.send(("ok", result))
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
        # Do not wait for SeleniumBase/WebDriver shutdown on the small VM;
        # the parent kills the whole process group (browser included).
        os._exit(0)


class SeleniumBaseBootstrapper:
    def __init__(
        self,
        *,
        homepage_url: str = "https://www.coles.com.au/",
        timeout_seconds: int = 240,
        headless: bool = True,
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
        return self._bootstrap(target_url=None, cookies=None).cookies

    def bootstrap_page(
        self, url: str, cookies: list[dict[str, Any]] | None = None
    ) -> ChallengeBootstrapResult:
        return self._bootstrap(target_url=url, cookies=cookies)

    def _bootstrap(
        self,
        *,
        target_url: str | None,
        cookies: list[dict[str, Any]] | None,
    ) -> ChallengeBootstrapResult:
        if self.isolate:
            return self._bootstrap_isolated(target_url=target_url, cookies=cookies)
        return self._bootstrap_in_process(target_url=target_url, cookies=cookies)

    def _bootstrap_in_process(
        self,
        *,
        skip_cleanup: bool = False,
        deadline: float | None = None,
        target_url: str | None = None,
        cookies: list[dict[str, Any]] | None = None,
    ) -> ChallengeBootstrapResult:
        try:
            from seleniumbase import SB
        except Exception as exc:
            raise BootstrapError(f"seleniumbase import failed: {exc}") from exc

        try:
            return self._run_browser(
                SB,
                skip_cleanup=skip_cleanup,
                deadline=deadline,
                target_url=target_url,
                cookies=cookies,
            )
        except BootstrapError:
            raise
        except Exception as exc:
            raise BootstrapError(f"{type(exc).__name__}: {exc}") from exc

    def _bootstrap_isolated(
        self,
        *,
        target_url: str | None = None,
        cookies: list[dict[str, Any]] | None = None,
    ) -> ChallengeBootstrapResult:
        if "fork" not in multiprocessing.get_all_start_methods():
            return self._bootstrap_in_process(target_url=target_url, cookies=cookies)
        context = multiprocessing.get_context("fork")
        parent_connection, child_connection = context.Pipe(duplex=False)
        budget = max(1, self.timeout_seconds) + LAUNCH_GRACE_SECONDS
        margin = min(10.0, budget * 0.1)
        child_deadline = time.monotonic() + max(0.5, budget - margin)
        process = context.Process(
            target=_bootstrap_child,
            args=(
                child_connection,
                self._options(),
                child_deadline,
                target_url,
                cookies,
            ),
            daemon=True,
        )
        process.start()
        child_connection.close()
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
            # The child exits hard after sending cookies, leaving Chrome/Xvfb
            # children in its process group; clean those up too.
            self._terminate_process_group(process)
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

    def _browser_user_agent(self) -> str:
        binary = (
            self.binary_location
            or shutil.which("chromium")
            or shutil.which("chromium-browser")
            or shutil.which("google-chrome")
            or "/usr/bin/chromium"
        )
        try:
            output = subprocess.run(
                [binary, "--version"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            ).stdout
        except Exception:
            output = ""
        match = re.search(r"(\d+)\.\d+\.\d+\.\d+", output or "")
        major = match.group(1) if match else "156"
        return (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            f"(KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"
        )

    def _cdp_cookie_params(
        self, cookies: list[dict[str, Any]] | None
    ) -> list[Any]:
        if not cookies:
            return []
        try:
            from mycdp.network import CookieParam, TimeSinceEpoch
        except Exception:
            return []
        params: list[Any] = []
        for record in cookies:
            if not isinstance(record, Mapping):
                continue
            name = record.get("name")
            value = record.get("value")
            domain = record.get("domain")
            if not all(isinstance(field, str) for field in (name, value, domain)):
                continue
            if not is_coles_cookie_domain(domain):
                continue
            path = record.get("path")
            if not isinstance(path, str) or not path:
                path = "/"
            valid_expiry, expires = normalise_cookie_expiry(record.get("expires"))
            if not valid_expiry:
                continue
            http_only = record.get("httpOnly", record.get("http_only", False))
            params.append(
                CookieParam(
                    name=name,
                    value=value,
                    domain=domain,
                    path=path,
                    secure=bool(record.get("secure", False)),
                    http_only=bool(http_only),
                    expires=(
                        TimeSinceEpoch(expires) if expires is not None else None
                    ),
                )
            )
        return params

    def _run_browser(
        self,
        sb_class: Any,
        *,
        skip_cleanup: bool = False,
        deadline: float | None = None,
        target_url: str | None = None,
        cookies: list[dict[str, Any]] | None = None,
    ) -> ChallengeBootstrapResult:
        sb_kwargs: dict[str, Any] = {
            "uc": True,
            "headless": self.headless,
            # Passing a real user agent avoids SeleniumBase's temporary
            # headless Chrome user-agent probe, which stalls on the VM.
            "agent": self._browser_user_agent(),
        }
        if self.binary_location:
            sb_kwargs["binary_location"] = self.binary_location

        manager = sb_class(**sb_kwargs)
        sb = manager.__enter__()
        try:
            # Activate CDP mode on a blank page first. Calling
            # uc_open_with_cdp_mode(Coles URL) waits indefinitely for page
            # idle; CDPMethods.get (driver.cdp.get) uses bounded waits.
            # The handshake itself also calls page.wait() without a timeout,
            # so cap it while activating on about:blank.
            with _bounded_page_wait():
                sb.driver.uc_open_with_cdp_mode("about:blank")
            cdp = getattr(sb.driver, "cdp", None)
            if cdp is None:
                raise BootstrapError("CDP mode unavailable after opening about:blank")
            if deadline is not None and time.monotonic() >= deadline:
                raise BootstrapError("browser bootstrap timed out before opening Coles")
            params = self._cdp_cookie_params(cookies)
            set_cookies = getattr(cdp, "set_all_cookies", None)
            if params and callable(set_cookies):
                try:
                    set_cookies(params)
                except Exception:
                    pass
            target = target_url or self.homepage_url
            cdp.get(target)
            source = self._wait_for_homepage(cdp, deadline=deadline)
            cookies = self._harvest_cookies(cdp)
            return ChallengeBootstrapResult(
                cookies=cookies,
                body=source.encode("utf-8", errors="replace") if target_url else None,
                url=target if target_url else None,
                content_type="text/html; charset=utf-8" if target_url else None,
            )
        finally:
            if not skip_cleanup:
                try:
                    manager.__exit__(None, None, None)
                except Exception:
                    pass

    def _wait_for_homepage(self, cdp: Any, *, deadline: float | None = None) -> str:
        wait_deadline = time.monotonic() + max(0, self.timeout_seconds)
        if deadline is not None:
            wait_deadline = min(wait_deadline, deadline)
        while True:
            try:
                source = cdp.get_page_source() or ""
            except Exception:
                source = ""
            lowered = source.lower()
            if REAL_PAGE_MARKER in lowered and not looks_like_imperva_challenge(source):
                return source
            if any(marker in lowered for marker in INTERACTIVE_VERIFICATION_MARKERS):
                raise BootstrapError("interactive verification required")
            if time.monotonic() >= wait_deadline:
                raise BootstrapError("timed out waiting for Coles homepage")
            time.sleep(POLL_INTERVAL_SECONDS)

    def _harvest_cookies(self, cdp: Any) -> list[dict[str, Any]]:
        if not hasattr(cdp, "get_all_cookies"):
            raise BootstrapError("CDP cookie access failed: get_all_cookies unavailable")
        try:
            cdp_cookies = cdp.get_all_cookies()
        except Exception as exc:
            raise BootstrapError(
                f"CDP cookie access failed: {type(exc).__name__}: {exc}"
            ) from exc
        records = normalise_browser_cookies(cdp_cookies or [])
        if not records:
            raise BootstrapError("no Coles cookies obtained from browser")
        return records

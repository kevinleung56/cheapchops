from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

COLES_COOKIE_FILENAME = "coles_cookies.json"
COOKIE_RECORD_FIELDS = ("name", "value", "domain", "path", "expires", "secure", "httpOnly")
COLES_DOMAIN = "coles.com.au"


def is_coles_cookie_domain(domain: str | None) -> bool:
    if not domain:
        return False
    normalized = domain.lstrip(".").lower()
    return normalized == COLES_DOMAIN or normalized.endswith(f".{COLES_DOMAIN}")


def _project_record(cookie: Mapping[str, Any]) -> dict[str, Any] | None:
    if not all(isinstance(cookie.get(key), str) for key in ("name", "value", "domain")):
        return None
    if not is_coles_cookie_domain(cookie["domain"]):
        return None
    return {
        "name": cookie["name"],
        "value": cookie["value"],
        "domain": cookie["domain"],
        "path": cookie.get("path") or "/",
        "expires": cookie.get("expires"),
        "secure": bool(cookie.get("secure", False)),
        "httpOnly": bool(cookie.get("httpOnly", False)),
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
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(records, handle)
            os.replace(tmp_name, self.path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except FileNotFoundError:
                pass
            raise

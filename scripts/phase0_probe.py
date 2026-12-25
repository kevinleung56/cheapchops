#!/usr/bin/env python3
"""Phase 0 live feasibility probe for Coles and ALDI.

Makes a small, politely spaced set of plain-HTTP requests to public pages, records
what responds, and matches product titles against the 24-item seed catalogue.

Uses the personal-use risk posture: search/list pages may be attempted, but a
challenge page is recorded as a failure. Never attempts to bypass a bot check.

Run: .venv/bin/python scripts/phase0_probe.py --delay 1.5
"""
from __future__ import annotations

import argparse
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from selectolax.lexbor import LexborHTMLParser

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "config" / "seed" / "canonical_items.yml"
UA = "cheapchop/0.1 phase0-probe (personal catalogue feasibility; +https://github.com/kevinleung56/cheapchops)"
COLES = "https://www.coles.com.au"
ALDI = "https://www.aldi.com.au"
CHALLENGE_MARKERS = (
    "pardon our interruption",
    "verify you are",
    "access denied",
    "captcha",
    "unusual traffic",
    "just a moment",
)


def fetch(url: str, timeout: float = 25.0) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept-Language": "en-AU,en;q=0.9",
            "Accept": "text/html,application/xhtml+xml,application/json,*/*;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            return {
                "status": resp.status,
                "content_type": resp.headers.get("content-type"),
                "body": body,
                "fetched_at": datetime.now(timezone.utc).isoformat(),
            }
    except urllib.error.HTTPError as exc:
        body = exc.read() if hasattr(exc, "read") else b""
        return {
            "status": exc.code,
            "content_type": exc.headers.get("content-type") if exc.headers else None,
            "body": body,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "error": f"HTTP {exc.code}",
        }
    except Exception as exc:  # noqa: BLE001 - probe records any failure
        return {
            "status": None,
            "content_type": None,
            "body": b"",
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "error": f"{type(exc).__name__}: {exc}",
        }


def _is_challenge(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in CHALLENGE_MARKERS)


def _next_data(text: str) -> dict[str, Any] | None:
    tree = LexborHTMLParser(text)
    node = tree.css_first("script#__NEXT_DATA__")
    if node is None:
        return None
    try:
        data = json.loads(node.text())
    except Exception:  # noqa: BLE001
        return None
    return data if isinstance(data, dict) else None


def parse_coles(text: str) -> dict[str, Any]:
    out: dict[str, Any] = {
        "has_next_data": False,
        "challenge": False,
        "titles": [],
        "product_links": [],
        "notes": [],
    }
    data = _next_data(text)
    if data:
        out["has_next_data"] = True
        props = (data.get("props") or {}).get("pageProps") or {}
        results = (props.get("searchResults") or {}).get("results") or []
        for item in results:
            if isinstance(item, dict) and item.get("_type") == "PRODUCT" and item.get("name"):
                out["titles"].append(str(item["name"]))
        product = props.get("product")
        if isinstance(product, dict) and product.get("name"):
            out["titles"].append(str(product["name"]))
    tree = LexborHTMLParser(text)
    links: list[str] = []
    for anchor in tree.css("a[href]"):
        href = anchor.attributes.get("href") or ""
        if re.search(r"/product/[^?#]+-\d+", href) and href not in links:
            links.append(href if href.startswith("http") else COLES + href)
    out["product_links"] = links[:10]
    if not data and _is_challenge(text):
        out["challenge"] = True
        out["notes"].append("challenge page detected (no __NEXT_DATA__)")
    elif not data:
        out["notes"].append("no __NEXT_DATA__; unexpected page shape")
    return out


def parse_aldi(text: str) -> dict[str, Any]:
    out: dict[str, Any] = {
        "tiles": 0,
        "challenge": False,
        "product_page": False,
        "titles": [],
        "product_links": [],
        "notes": [],
    }
    tree = LexborHTMLParser(text)
    tiles = tree.css("div.product-tile")
    out["tiles"] = len(tiles)
    for tile in tiles:
        name_node = tile.css_first('[data-test="product-tile__name"]')
        name = name_node.text(strip=True) if name_node is not None else tile.attributes.get("title")
        if name:
            out["titles"].append(name)
        link = tile.css_first("a.product-tile__link")
        href = link.attributes.get("href") if link is not None else None
        if href:
            url = href if href.startswith("http") else ALDI + href
            if url not in out["product_links"]:
                out["product_links"].append(url)
    if not tiles:
        h1 = tree.css_first("h1")
        price = tree.css_first(".base-price__regular")
        if h1 is not None and price is not None:
            out["product_page"] = True
            out["titles"].append(h1.text(strip=True))
            out["notes"].append("product page with price")
        elif _is_challenge(text):
            out["challenge"] = True
            out["notes"].append("challenge page detected (no product tiles)")
        else:
            out["notes"].append("no product tiles; unexpected page shape")
    out["product_links"] = out["product_links"][:10]
    return out


def _match_items(items: list[dict[str, Any]], titles: list[str]) -> dict[str, list[str]]:
    lowered = [t.lower() for t in titles]
    matches: dict[str, list[str]] = {}
    for item in items:
        terms = [str(t).lower() for t in (item.get("search_terms") or [item["name"]])]
        found: list[str] = []
        for term in terms:
            if len(term) < 4:
                continue
            pattern = re.compile(rf"\b{re.escape(term)}s?\b")
            for title, lower_title in zip(titles, lowered):
                if pattern.search(lower_title) and title not in found:
                    found.append(title)
        if found:
            matches[item["slug"]] = found[:5]
    return matches


def _response_summary(name: str, url: str, response: dict[str, Any], parsed: dict[str, Any]) -> dict[str, Any]:
    body = response["body"]
    text = body.decode("utf-8", errors="replace")
    summary: dict[str, Any] = {
        "name": name,
        "url": url,
        "status": response["status"],
        "bytes": len(body),
        "content_type": response.get("content_type"),
        "fetched_at": response["fetched_at"],
        "challenge": bool(parsed.get("challenge")),
        "error": response.get("error"),
    }
    for key in ("has_next_data", "tiles", "product_page", "notes", "product_links"):
        if key in parsed:
            summary[key] = parsed[key]
    if name.endswith("robots"):
        summary["robots_text"] = text[:1500]
    return summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--delay", type=float, default=1.5, help="Seconds between requests")
    parser.add_argument(
        "--json-output", type=Path, default=ROOT / "docs" / "phase0-coverage.json"
    )
    parser.add_argument("--report", type=Path, default=ROOT / "docs" / "phase0-report.md")
    args = parser.parse_args()

    seed = yaml.safe_load(SEED.read_text())
    items = seed.get("items") or []
    checks: list[dict[str, Any]] = []
    coles_titles: list[str] = []
    aldi_titles: list[str] = []
    first = True

    def run(name: str, url: str, parser_fn) -> tuple[dict[str, Any], dict[str, Any]]:
        nonlocal first
        if not first and args.delay > 0:
            time.sleep(args.delay)
        first = False
        response = fetch(url)
        text = response["body"].decode("utf-8", errors="replace")
        parsed = parser_fn(text)
        checks.append(_response_summary(name, url, response, parsed))
        return response, parsed

    def robots_parser(text: str) -> dict[str, Any]:
        return {"notes": [text[:500]]}

    run("coles_robots", f"{COLES}/robots.txt", robots_parser)
    _, parsed = run("coles_on_special", f"{COLES}/on-special", parse_coles)
    coles_titles.extend(parsed.get("titles") or [])
    coles_links = parsed.get("product_links") or []
    if coles_links:
        _, parsed = run("coles_product_page", coles_links[0], parse_coles)
        coles_titles.extend(parsed.get("titles") or [])
    search_url = f"{COLES}/search/products?q={urllib.parse.quote_plus('mangoes')}"
    _, parsed = run("coles_search_mangoes", search_url, parse_coles)
    coles_titles.extend(parsed.get("titles") or [])

    run("aldi_robots", f"{ALDI}/robots.txt", robots_parser)
    _, parsed = run(
        "aldi_category_fruits_vegetables",
        f"{ALDI}/products/fruits-vegetables/k/950000000",
        parse_aldi,
    )
    aldi_titles.extend(parsed.get("titles") or [])
    aldi_links = parsed.get("product_links") or []
    if aldi_links:
        _, parsed = run("aldi_product_page", aldi_links[0], parse_aldi)
        aldi_titles.extend(parsed.get("titles") or [])
    search_url = f"{ALDI}/results?query={urllib.parse.quote_plus('mangoes')}"
    _, parsed = run("aldi_search_mangoes", search_url, parse_aldi)
    aldi_titles.extend(parsed.get("titles") or [])

    coles_matches = _match_items(items, coles_titles)
    aldi_matches = _match_items(items, aldi_titles)
    matrix = []
    for item in items:
        coles_hit = coles_matches.get(item["slug"], [])
        aldi_hit = aldi_matches.get(item["slug"], [])
        matrix.append(
            {
                "slug": item["slug"],
                "name": item["name"],
                "coles_titles": coles_hit,
                "aldi_titles": aldi_hit,
                "coles_found": bool(coles_hit),
                "aldi_found": bool(aldi_hit),
                "both": bool(coles_hit and aldi_hit),
            }
        )
    counts = {
        "canonical_items": len(items),
        "coles_items_found": sum(1 for row in matrix if row["coles_found"]),
        "aldi_items_found": sum(1 for row in matrix if row["aldi_found"]),
        "both": sum(1 for row in matrix if row["both"]),
    }
    result = {
        "probe": "phase0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "delay_seconds": args.delay,
        "method": "plain HTTP GET, polite delay, personal-use risk posture, no challenge bypass",
        "checks": checks,
        "coverage": {
            "note": "Keyword title match from probe pages only; not a full mapping/coverage guarantee.",
            "counts": counts,
            "items": matrix,
        },
        "discovered_product_urls": {
            "coles": coles_links[:3],
            "aldi": aldi_links[:3],
        },
    }
    args.json_output.parent.mkdir(parents=True, exist_ok=True)
    args.json_output.write_text(json.dumps(result, indent=2) + "\n")

    lines = [
        "# Phase 0 live feasibility probe",
        "",
        f"- Generated: {result['generated_at']}",
        f"- Method: {result['method']}",
        f"- Delay between requests: {args.delay}s",
        "- This is pass 1. A full one-day gate needs a second pass several hours later to check stability.",
        "",
        "## Request results",
        "",
        "| Check | Status | Bytes | Result |",
        "| --- | ---: | ---: | --- |",
    ]
    for check in checks:
        detail = "challenge" if check.get("challenge") else "ok"
        if check.get("error"):
            detail = check["error"]
        elif check.get("has_next_data"):
            detail += " · __NEXT_DATA__"
        elif check.get("product_page"):
            detail += " · product page"
        elif check.get("tiles"):
            detail += f" · {check['tiles']} tiles"
        elif check["name"].endswith("robots"):
            detail = "robots.txt"
        lines.append(
            f"| {check['name']} | {check['status']} | {check['bytes']} | {detail} |"
        )
    lines += [
        "",
        "## 24-item coverage (keyword match from probe pages)",
        "",
        f"- Coles items seen: {counts['coles_items_found']}/{counts['canonical_items']}",
        f"- ALDI items seen: {counts['aldi_items_found']}/{counts['canonical_items']}",
        f"- Seen at both: {counts['both']}/{counts['canonical_items']}",
        "",
        "| Canonical item | Coles | ALDI | Both |",
        "| --- | --- | --- | --- |",
    ]
    for row in matrix:
        lines.append(
            f"| {row['slug']} | {'yes' if row['coles_found'] else 'no'} | "
            f"{'yes' if row['aldi_found'] else 'no'} | {'yes' if row['both'] else 'no'} |"
        )
    lines += [
        "",
        "## Notes",
        "",
        "- Keyword matching is deliberately conservative/simple; it shows whether titles from this limited probe mention each ingredient, not whether every retailer offer is mapped.",
        "- Search/listing paths are attempted only under the personal-use risk posture; a challenge response is a failure, never something to defeat.",
        "- Before enabling a scheduled source, run this probe again later in the day and confirm the working paths still respond.",
        "- No terms/robots guarantee is made. See the design document's data/terms section.",
    ]
    args.report.write_text("\n".join(lines) + "\n")
    print(json.dumps({"counts": counts, "json": str(args.json_output), "report": str(args.report)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

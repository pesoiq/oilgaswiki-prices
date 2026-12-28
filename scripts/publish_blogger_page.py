#!/usr/bin/env python3
"""Create or update the OilGasWiki 'Oil & Gas Prices' static page via Google Blogger API v3.

Also keeps blogger/ticker-gadget.html synchronized with the live Blogger page URL and optional WORKER_URL.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
API_DIR = ROOT_DIR.parent / "api"
if API_DIR.is_dir():
    sys.path.insert(0, str(API_DIR))
else:
    sys.path.insert(0, "/home/abbas/oilgaswiki_tools")
import blogger_client as bc  # noqa: E402

PAGE_HTML_PATH = ROOT_DIR / "blogger" / "oil-prices-page.html"
TICKER_HTML_PATH = ROOT_DIR / "blogger" / "ticker-gadget.html"
META_PATH = ROOT_DIR / "blogger" / "page_meta.json"

PAGE_TITLE = "أسعار النفط والغاز والخامات العربية اليوم"
PAGE_SLUG_EN = "oil-prices"


def apply_worker_url(html: str, worker_url: str | None) -> str:
    if worker_url is None:
        return html
    cleaned = worker_url.strip()
    return re.sub(
        r'var WORKER_URL\s*=\s*"[^"]*";',
        f'var WORKER_URL = "{cleaned}";',
        html,
        count=1,
    )


def apply_page_url_in_ticker(page_url: str, worker_url: str | None) -> None:
    html = TICKER_HTML_PATH.read_text(encoding="utf-8")
    html = re.sub(
        r'var PRICES_PAGE_URL\s*=\s*"[^"]*";',
        f'var PRICES_PAGE_URL = "{page_url}";',
        html,
        count=1,
    )
    html = re.sub(
        r'(id="ogw-tk-home-link"\s+href=")[^"]*(")',
        rf'\g<1>{page_url}\g<2>',
        html,
    )
    html = re.sub(
        r'(id="ogw-tk-more-link"\s+href=")[^"]*(")',
        rf'\g<1>{page_url}\g<2>',
        html,
    )
    if worker_url is not None:
        html = apply_worker_url(html, worker_url)
    TICKER_HTML_PATH.write_text(html, encoding="utf-8")


def find_existing_page(headers: dict[str, str]) -> dict | None:
    if META_PATH.exists():
        meta = json.loads(META_PATH.read_text(encoding="utf-8"))
        pid = meta.get("page_id")
        if pid:
            r = requests.get(f"{bc.API_BASE}/blogs/{bc.BLOG_ID}/pages/{pid}", headers=headers, timeout=20)
            if r.status_code == 200:
                return r.json()
    r = requests.get(
        f"{bc.API_BASE}/blogs/{bc.BLOG_ID}/pages",
        headers=headers,
        params={"status": ["live", "draft"]},
        timeout=20,
    )
    r.raise_for_status()
    for p in r.json().get("items", []):
        if p.get("title") == PAGE_TITLE:
            return p
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Publish or update OilGasWiki oil prices page on Blogger.")
    parser.add_argument("--worker-url", default=None, help="Optional Cloudflare Worker URL (e.g. https://.../prices.json)")
    parser.add_argument("--draft", action="store_true", help="Create as draft (only applies on initial creation)")
    args = parser.parse_args()

    html = PAGE_HTML_PATH.read_text(encoding="utf-8")
    if args.worker_url is not None:
        html = apply_worker_url(html, args.worker_url)
        PAGE_HTML_PATH.write_text(html, encoding="utf-8")

    headers = bc.api_headers()
    existing = find_existing_page(headers)

    payload = {
        "kind": "blogger#page",
        "title": PAGE_TITLE,
        "content": html,
    }

    if existing:
        pid = existing["id"]
        r = requests.patch(
            f"{bc.API_BASE}/blogs/{bc.BLOG_ID}/pages/{pid}",
            headers=headers,
            json=payload,
            timeout=30,
        )
        action = "UPDATED"
    else:
        params = {"isDraft": "true"} if args.draft else {}
        r1 = requests.post(
            f"{bc.API_BASE}/blogs/{bc.BLOG_ID}/pages",
            headers=headers,
            params=params,
            json={"kind": "blogger#page", "title": PAGE_SLUG_EN, "content": html},
            timeout=30,
        )
        if r1.status_code not in (200, 201):
            print(f"BLOGGER_API_CREATE_ERROR HTTP {r1.status_code}: {r1.text[:400]}", file=sys.stderr)
            return 1
        pid = r1.json()["id"]
        r = requests.patch(
            f"{bc.API_BASE}/blogs/{bc.BLOG_ID}/pages/{pid}",
            headers=headers,
            json=payload,
            timeout=30,
        )
        action = "CREATED"

    if r.status_code not in (200, 201):
        print(f"BLOGGER_API_ERROR HTTP {r.status_code}: {r.text[:400]}", file=sys.stderr)
        return 1

    page = r.json()
    page_id = page.get("id")
    page_url = page.get("url", "")
    status = page.get("status", "LIVE")

    prev_worker = ""
    if META_PATH.exists():
        try:
            prev_worker = json.loads(META_PATH.read_text(encoding="utf-8")).get("worker_url", "")
        except Exception:
            pass

    META_PATH.write_text(
        json.dumps(
            {
                "blog_id": bc.BLOG_ID,
                "page_id": page_id,
                "title": page.get("title"),
                "url": page_url,
                "status": status,
                "worker_url": args.worker_url if args.worker_url is not None else prev_worker,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    if page_url:
        apply_page_url_in_ticker(page_url, args.worker_url)

    print(f"PAGE_{action}: id={page_id} | status={status} | url={page_url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Product Hunt channels: Official Atom Feed -> Exa keyless MCP -> SearXNG."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import urlencode

from .. import http_client
from ..sanitize import clean_inline, clean_text, safe_url
from . import web_search

PH_FEED_URL = "https://www.producthunt.com/feed"
ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}
_CAT_RE = re.compile(r"^[a-z0-9-]{2,64}$")


def _parse_atom_feed(xml_text: str, count: int) -> list[dict[str, Any]]:
    root = ET.fromstring(xml_text)
    items: list[dict[str, Any]] = []
    for entry in root.findall("atom:entry", ATOM_NS)[:count]:
        title = clean_inline(entry.findtext("atom:title", default="", namespaces=ATOM_NS), max_len=240)
        entry_id = clean_inline(entry.findtext("atom:id", default="", namespaces=ATOM_NS), max_len=120)
        published = clean_inline(
            entry.findtext("atom:published", default="", namespaces=ATOM_NS)
            or entry.findtext("atom:updated", default="", namespaces=ATOM_NS),
            max_len=40,
        )
        author = clean_inline(entry.findtext("atom:author/atom:name", default="", namespaces=ATOM_NS), max_len=80)
        link = ""
        for link_el in entry.findall("atom:link", ATOM_NS):
            href = safe_url(link_el.attrib.get("href"))
            if href:
                link = href
                if link_el.attrib.get("rel", "alternate") == "alternate":
                    break
        content = entry.findtext("atom:content", default="", namespaces=ATOM_NS)
        summary = clean_text(content, max_len=400)
        summary = re.sub(r"\s*Discussion\s*\|\s*Link\s*$", "", summary).strip()
        short_id = entry_id.rsplit("/", 1)[-1] if "/" in entry_id else entry_id
        items.append(
            {
                "source": "ph",
                "id": short_id,
                "title": title or "(untitled)",
                "url": link,
                "discussion_url": link,
                "author": author,
                "score": 0,
                "comments_count": 0,
                "created_at": published,
                "summary": summary,
            }
        )
    return items


def fetch_top(category: str | None = None, count: int = 15) -> tuple[list[dict[str, Any]], str]:
    """Fetch latest Product Hunt launches from official Atom feed."""
    count = max(1, min(count, 50))
    url = PH_FEED_URL
    if category:
        slug = category.strip().lower()
        if not _CAT_RE.match(slug):
            raise ValueError(f"Invalid Product Hunt category slug: {category!r}")
        url = f"{PH_FEED_URL}?{urlencode({'category': slug})}"

    resp = http_client.request(url, headers={"Accept": "application/atom+xml, application/xml"}, timeout=12.0)
    items = _parse_atom_feed(resp.text(), count)
    chan = f"ph:atom({category})" if category else "ph:atom"
    return items, chan


def search(query: str, count: int = 10) -> tuple[list[dict[str, Any]], str]:
    """Search Product Hunt via feed local match + Exa keyless MCP + optional SearXNG."""
    count = max(1, min(count, 30))
    needle = query.strip().lower()
    merged: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    used_channels: list[str] = []
    errors: list[str] = []

    try:
        feed_items, _ = fetch_top(count=40)
        matched = [
            it
            for it in feed_items
            if needle in it["title"].lower() or needle in it["summary"].lower()
        ]
        if matched:
            used_channels.append("ph:atom")
            for it in matched:
                if it["url"] not in seen_urls:
                    seen_urls.add(it["url"])
                    merged.append(it)
    except Exception as exc:
        errors.append(f"atom({exc})")

    if len(merged) < count:
        try:
            rows = web_search.search_exa(f"producthunt {query}", count=count, domain_filter="producthunt.com")
            if rows:
                used_channels.append("ph:exa")
                for r in rows:
                    if r["url"] in seen_urls:
                        continue
                    seen_urls.add(r["url"])
                    merged.append(
                        {
                            "source": "ph",
                            "id": r["url"].rstrip("/").rsplit("/", 1)[-1],
                            "title": r["title"],
                            "url": r["url"],
                            "discussion_url": r["url"],
                            "author": r["author"],
                            "score": 0,
                            "comments_count": 0,
                            "created_at": r["created_at"],
                            "summary": r["summary"],
                        }
                    )
        except Exception as exc:
            errors.append(f"exa({exc})")

    if len(merged) < count:
        try:
            rows = web_search.search_searxng(
                f"site:producthunt.com/posts {query}", count=count, domain_filter="producthunt.com"
            )
            if rows:
                used_channels.append("ph:searxng")
                for r in rows:
                    if r["url"] in seen_urls:
                        continue
                    seen_urls.add(r["url"])
                    merged.append(
                        {
                            "source": "ph",
                            "id": r["url"].rstrip("/").rsplit("/", 1)[-1],
                            "title": r["title"],
                            "url": r["url"],
                            "discussion_url": r["url"],
                            "author": "",
                            "score": 0,
                            "comments_count": 0,
                            "created_at": r["created_at"],
                            "summary": r["summary"],
                        }
                    )
        except Exception as exc:
            errors.append(f"searxng({exc})")

    if merged:
        return merged[:count], "+".join(used_channels)
    if errors:
        raise RuntimeError("Product Hunt search failed: " + "; ".join(errors))
    return [], "ph:atom"


def read_post(url: str) -> tuple[dict[str, Any], str]:
    """Read a Product Hunt page metadata via direct HTML/JSON-LD or Exa fallback."""
    clean_u = safe_url(url)
    if not clean_u or "producthunt.com" not in clean_u.lower():
        raise ValueError(f"Not a valid Product Hunt URL: {url!r}")
    errors: list[str] = []

    try:
        resp = http_client.request(clean_u, headers={"User-Agent": http_client.BROWSER_UA}, timeout=12.0)
        html_text = resp.text()
        title_m = re.search(r"<meta[^>]+property=['\"]og:title['\"][^>]+content=['\"]([^'\"]+)['\"]", html_text, re.I)
        desc_m = re.search(
            r"<meta[^>]+property=['\"]og:description['\"][^>]+content=['\"]([^'\"]+)['\"]", html_text, re.I
        )
        ld_m = re.search(r"<script[^>]+type=['\"]application/ld\+json['\"][^>]*>(.*?)</script>", html_text, re.S | re.I)
        ld_data: dict[str, Any] = {}
        if ld_m:
            try:
                parsed = json.loads(ld_m.group(1))
                if isinstance(parsed, dict):
                    ld_data = parsed
            except json.JSONDecodeError:
                pass
        title = clean_inline(ld_data.get("name") or (title_m.group(1) if title_m else clean_u))
        body = clean_text(ld_data.get("description") or (desc_m.group(1) if desc_m else ""), max_len=2000)
        if title or body:
            return {
                "source": "ph",
                "id": clean_u.rstrip("/").rsplit("/", 1)[-1],
                "title": title,
                "url": clean_u,
                "discussion_url": clean_u,
                "author": "",
                "score": 0,
                "comments_count": 0,
                "created_at": "",
                "body": body,
            }, "ph:html"
    except Exception as exc:
        errors.append(f"html({exc})")

    try:
        rows = web_search.search_exa(clean_u, count=1, domain_filter="producthunt.com")
        if rows:
            r = rows[0]
            return {
                "source": "ph",
                "id": clean_u.rstrip("/").rsplit("/", 1)[-1],
                "title": r["title"],
                "url": r["url"],
                "discussion_url": r["url"],
                "author": r["author"],
                "score": 0,
                "comments_count": 0,
                "created_at": r["created_at"],
                "body": r["summary"],
            }, "ph:exa"
    except Exception as exc:
        errors.append(f"exa({exc})")

    raise RuntimeError("Failed to read Product Hunt URL: " + "; ".join(errors))


def probe_feed() -> tuple[bool, str]:
    try:
        items, _ = fetch_top(count=2)
        return True, f"OK ({len(items)} items)"
    except Exception as exc:
        return False, str(exc)

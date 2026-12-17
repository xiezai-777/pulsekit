"""Hacker News channels: Algolia HN API -> Firebase Official API -> hnrss.org."""

from __future__ import annotations

import datetime as dt
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlencode

from .. import http_client
from ..sanitize import clean_inline, clean_text, safe_url

ALGOLIA_BASE = "https://hn.algolia.com/api/v1"
FIREBASE_BASE = "https://hacker-news.firebaseio.com/v0"
HNRSS_BASE = "https://hnrss.org"

_HN_ID_RE = re.compile(r"(?:item\?id=|^)(\d+)$")
_HN_USER_URL_RE = re.compile(r"news\.ycombinator\.com/user\?id=([A-Za-z0-9_-]{1,32})")
_HN_USER_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")


def normalize_hn_username(raw: str) -> str:
    name = raw.strip()
    m = _HN_USER_URL_RE.search(name)
    if m:
        name = m.group(1)
    elif name.lower().startswith("hn:"):
        name = name[3:].strip()
    if not _HN_USER_RE.match(name):
        raise ValueError(f"Invalid Hacker News username: {raw!r}")
    return name


def extract_hn_username(target: str) -> str | None:
    t = target.strip()
    m = _HN_USER_URL_RE.search(t)
    if m:
        return m.group(1)
    if t.lower().startswith("hn:"):
        return normalize_hn_username(t)
    return None


def extract_hn_id(target: str) -> str | None:
    target = target.strip()
    if target.isdigit():
        return target
    m = re.search(r"news\.ycombinator\.com/item\?id=(\d+)", target)
    if m:
        return m.group(1)
    m2 = _HN_ID_RE.search(target)
    return m2.group(1) if m2 else None


def _iso_from_ts(ts: Any) -> str:
    try:
        return dt.datetime.fromtimestamp(int(ts), tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OSError):
        return ""


def _normalize_algolia_hit(hit: dict[str, Any]) -> dict[str, Any]:
    item_id = str(hit.get("objectID") or hit.get("story_id") or "")
    disc_url = f"https://news.ycombinator.com/item?id={item_id}" if item_id else ""
    ext_url = safe_url(hit.get("url")) or disc_url
    return {
        "source": "hn",
        "id": item_id,
        "title": clean_inline(hit.get("title") or hit.get("story_title") or "(untitled)", max_len=240),
        "url": ext_url,
        "discussion_url": disc_url,
        "author": clean_inline(hit.get("author") or "", max_len=80),
        "score": int(hit.get("points") or 0),
        "comments_count": int(hit.get("num_comments") or 0),
        "created_at": clean_inline(hit.get("created_at") or _iso_from_ts(hit.get("created_at_i")), max_len=40),
        "summary": clean_text(hit.get("story_text") or hit.get("comment_text") or "", max_len=500),
    }


def _normalize_firebase_item(item: dict[str, Any]) -> dict[str, Any]:
    item_id = str(item.get("id") or "")
    disc_url = f"https://news.ycombinator.com/item?id={item_id}" if item_id else ""
    ext_url = safe_url(item.get("url")) or disc_url
    return {
        "source": "hn",
        "id": item_id,
        "title": clean_inline(item.get("title") or "(untitled)", max_len=240),
        "url": ext_url,
        "discussion_url": disc_url,
        "author": clean_inline(item.get("by") or "", max_len=80),
        "score": int(item.get("score") or 0),
        "comments_count": int(item.get("descendants") or 0),
        "created_at": _iso_from_ts(item.get("time")),
        "summary": clean_text(item.get("text") or "", max_len=500),
    }


def fetch_top(kind: str = "front", count: int = 15) -> tuple[list[dict[str, Any]], str]:
    """Fetch Hacker News stories with Algolia -> Firebase -> hnrss fallback."""
    count = max(1, min(count, 50))
    kind = kind.lower().strip()
    errors: list[str] = []

    tag_map = {
        "front": "front_page",
        "top": "front_page",
        "ask": "ask_hn",
        "show": "show_hn",
        "new": "story",
        "best": "story",
    }
    tag = tag_map.get(kind, "front_page")
    endpoint = "search_by_date" if kind == "new" else "search"
    try:
        params = urlencode({"tags": tag, "hitsPerPage": count})
        resp = http_client.request(f"{ALGOLIA_BASE}/{endpoint}?{params}", timeout=10.0)
        hits = resp.json().get("hits", [])
        if hits:
            return [_normalize_algolia_hit(h) for h in hits[:count]], "hn:algolia"
    except Exception as exc:
        errors.append(f"algolia({exc})")

    fb_map = {
        "front": "topstories",
        "top": "topstories",
        "new": "newstories",
        "best": "beststories",
        "ask": "askstories",
        "show": "showstories",
    }
    fb_feed = fb_map.get(kind, "topstories")
    try:
        ids = http_client.request(f"{FIREBASE_BASE}/{fb_feed}.json", timeout=10.0).json()[:count]

        def _get_item(item_id: int) -> dict[str, Any] | None:
            try:
                data = http_client.request(f"{FIREBASE_BASE}/item/{item_id}.json", timeout=8.0).json()
                return _normalize_firebase_item(data) if isinstance(data, dict) else None
            except Exception:
                return None

        with ThreadPoolExecutor(max_workers=6) as pool:
            items = [x for x in pool.map(_get_item, ids) if x]
        if items:
            return items[:count], "hn:firebase"
    except Exception as exc:
        errors.append(f"firebase({exc})")

    rss_map = {"front": "frontpage", "top": "frontpage", "new": "newest", "best": "best", "ask": "ask", "show": "show"}
    rss_slug = rss_map.get(kind, "frontpage")
    try:
        xml_text = http_client.request(f"{HNRSS_BASE}/{rss_slug}?count={count}", timeout=10.0).text()
        root = ET.fromstring(xml_text)
        items = []
        for elem in root.findall("./channel/item")[:count]:
            link = safe_url(elem.findtext("link"))
            comments_url = safe_url(elem.findtext("comments"))
            item_id = extract_hn_id(comments_url) or ""
            items.append(
                {
                    "source": "hn",
                    "id": item_id,
                    "title": clean_inline(elem.findtext("title") or "(untitled)"),
                    "url": link or comments_url,
                    "discussion_url": comments_url or link,
                    "author": clean_inline(elem.findtext("{http://purl.org/dc/elements/1.1/}creator") or ""),
                    "score": 0,
                    "comments_count": 0,
                    "created_at": clean_inline(elem.findtext("pubDate") or "", max_len=40),
                    "summary": clean_text(elem.findtext("description") or "", max_len=400),
                }
            )
        if items:
            return items, "hn:hnrss"
    except Exception as exc:
        errors.append(f"hnrss({exc})")

    raise RuntimeError("All HN channels failed: " + "; ".join(errors))


def search(query: str, count: int = 10, sort: str = "relevance") -> tuple[list[dict[str, Any]], str]:
    """Search Hacker News stories via Algolia."""
    count = max(1, min(count, 50))
    endpoint = "search_by_date" if sort == "date" else "search"
    params = urlencode({"query": query, "tags": "story", "hitsPerPage": count})
    resp = http_client.request(f"{ALGOLIA_BASE}/{endpoint}?{params}", timeout=10.0)
    hits = resp.json().get("hits", [])
    return [_normalize_algolia_hit(h) for h in hits[:count]], f"hn:algolia({endpoint})"


def _flatten_algolia_comments(
    children: list[dict[str, Any]],
    *,
    depth: int,
    max_depth: int,
    max_count: int,
    out: list[dict[str, Any]],
) -> None:
    if depth > max_depth or len(out) >= max_count:
        return
    for node in children:
        if len(out) >= max_count:
            break
        text = clean_text(node.get("text") or "", max_len=1200)
        if not text:
            continue
        out.append(
            {
                "id": str(node.get("id") or ""),
                "author": clean_inline(node.get("author") or "[deleted]", max_len=80),
                "text": text,
                "score": int(node.get("points") or 0),
                "created_at": clean_inline(node.get("created_at") or "", max_len=40),
                "depth": depth,
            }
        )
        sub = node.get("children") or []
        if sub and depth < max_depth:
            _flatten_algolia_comments(sub, depth=depth + 1, max_depth=max_depth, max_count=max_count, out=out)


def read_item(item_id: str, *, include_comments: bool = False, comment_count: int = 20, max_depth: int = 3) -> tuple[dict[str, Any], str]:
    """Read a single Hacker News item (and optionally its comment tree)."""
    errors: list[str] = []
    try:
        data = http_client.request(f"{ALGOLIA_BASE}/items/{item_id}", timeout=12.0).json()
        disc_url = f"https://news.ycombinator.com/item?id={item_id}"
        post = {
            "source": "hn",
            "id": str(data.get("id") or item_id),
            "title": clean_inline(data.get("title") or "(comment/item)", max_len=240),
            "url": safe_url(data.get("url")) or disc_url,
            "discussion_url": disc_url,
            "author": clean_inline(data.get("author") or "", max_len=80),
            "score": int(data.get("points") or 0),
            "comments_count": len(data.get("children") or []),
            "created_at": clean_inline(data.get("created_at") or "", max_len=40),
            "body": clean_text(data.get("text") or "", max_len=4000),
        }
        if include_comments:
            comments: list[dict[str, Any]] = []
            _flatten_algolia_comments(
                data.get("children") or [],
                depth=0,
                max_depth=max_depth,
                max_count=comment_count,
                out=comments,
            )
            post["comments"] = comments
        return post, "hn:algolia"
    except Exception as exc:
        errors.append(f"algolia({exc})")

    try:
        data = http_client.request(f"{FIREBASE_BASE}/item/{item_id}.json", timeout=10.0).json()
        if not isinstance(data, dict):
            raise RuntimeError("Item not found")
        post = _normalize_firebase_item(data)
        post["body"] = clean_text(data.get("text") or "", max_len=4000)
        if include_comments:
            kids = (data.get("kids") or [])[:comment_count]

            def _get_kid(kid_id: int) -> dict[str, Any] | None:
                try:
                    c = http_client.request(f"{FIREBASE_BASE}/item/{kid_id}.json", timeout=8.0).json()
                    if not isinstance(c, dict) or c.get("deleted") or c.get("dead"):
                        return None
                    return {
                        "id": str(c.get("id") or kid_id),
                        "author": clean_inline(c.get("by") or "[deleted]", max_len=80),
                        "text": clean_text(c.get("text") or "", max_len=1200),
                        "score": 0,
                        "created_at": _iso_from_ts(c.get("time")),
                        "depth": 0,
                    }
                except Exception:
                    return None

            with ThreadPoolExecutor(max_workers=6) as pool:
                post["comments"] = [c for c in pool.map(_get_kid, kids) if c and c["text"]]
        return post, "hn:firebase"
    except Exception as exc:
        errors.append(f"firebase({exc})")

    raise RuntimeError(f"Failed to read HN item {item_id}: " + "; ".join(errors))


def fetch_user(username: str, count: int = 10) -> tuple[dict[str, Any], str]:
    """Fetch Hacker News user profile (Firebase) and recent stories (Algolia -> Firebase)."""
    user = normalize_hn_username(username)
    count = max(1, min(count, 50))
    profile: dict[str, Any] = {
        "source": "hn",
        "username": user,
        "url": f"https://news.ycombinator.com/user?id={user}",
        "karma": 0,
        "created_at": "",
        "about": "",
        "posts": [],
    }
    used: list[str] = []
    submitted_ids: list[int] = []
    errors: list[str] = []

    try:
        fb = http_client.request(f"{FIREBASE_BASE}/user/{user}.json", timeout=10.0).json()
        if isinstance(fb, dict):
            profile["karma"] = int(fb.get("karma") or 0)
            profile["created_at"] = _iso_from_ts(fb.get("created"))
            profile["about"] = clean_text(fb.get("about") or "", max_len=1000)
            submitted_ids = list(fb.get("submitted") or [])
            used.append("hn:firebase")
    except Exception as exc:
        errors.append(f"firebase-user({exc})")

    try:
        params = urlencode({"tags": f"story,author_{user}", "hitsPerPage": count})
        hits = http_client.request(f"{ALGOLIA_BASE}/search_by_date?{params}", timeout=10.0).json().get("hits", [])
        profile["posts"] = [_normalize_algolia_hit(h) for h in hits[:count]]
        used.append("hn:algolia")
    except Exception as exc:
        errors.append(f"algolia-stories({exc})")
        if submitted_ids:
            def _get_sub(sid: int) -> dict[str, Any] | None:
                try:
                    d = http_client.request(f"{FIREBASE_BASE}/item/{sid}.json", timeout=8.0).json()
                    if isinstance(d, dict) and d.get("type") == "story" and not d.get("deleted"):
                        return _normalize_firebase_item(d)
                except Exception:
                    return None
                return None

            with ThreadPoolExecutor(max_workers=6) as pool:
                posts = [x for x in pool.map(_get_sub, submitted_ids[: count * 3]) if x]
            profile["posts"] = posts[:count]

    if not used:
        raise RuntimeError(f"Failed to fetch HN user {user}: " + "; ".join(errors))
    return profile, "+".join(used)


def probe_algolia() -> tuple[bool, str]:
    try:
        resp = http_client.request(f"{ALGOLIA_BASE}/search?tags=front_page&hitsPerPage=1", timeout=8.0)
        hits = resp.json().get("hits", [])
        return True, f"OK ({len(hits)} hit)"
    except Exception as exc:
        return False, str(exc)


def probe_firebase() -> tuple[bool, str]:
    try:
        resp = http_client.request(f"{FIREBASE_BASE}/topstories.json", timeout=8.0)
        ids = resp.json()
        return True, f"OK ({len(ids)} ids)"
    except Exception as exc:
        return False, str(exc)

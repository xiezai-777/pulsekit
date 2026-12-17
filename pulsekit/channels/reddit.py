"""Reddit channels: reddit.json -> old.reddit.json -> Arctic Shift API -> Exa/SearXNG."""

from __future__ import annotations

import datetime as dt
import os
import re
import threading
import time
from typing import Any
from urllib.parse import urlencode

from .. import http_client
from ..sanitize import clean_inline, clean_text, safe_url
from . import web_search

ARCTIC_BASE = "https://arctic-shift.photon-reddit.com/api"
REDDIT_HOSTS = ("https://www.reddit.com", "https://old.reddit.com")
DEFAULT_SUBREDDIT = "LocalLLaMA"
DEFAULT_SEARCH_SUBS = ("LocalLLaMA", "MachineLearning", "programming")

_ARCTIC_LOCK = threading.Lock()
_last_arctic_ts = 0.0
_ARCTIC_MIN_INTERVAL = 1.0

_SUB_RE = re.compile(r"^[A-Za-z0-9_]{2,32}$")
_USER_RE = re.compile(r"^[A-Za-z0-9_-]{2,32}$")
_USER_URL_RE = re.compile(r"reddit\.com/(?:u|user)/([A-Za-z0-9_-]{2,32})", re.IGNORECASE)
_POST_URL_RE = re.compile(r"reddit\.com/r/([A-Za-z0-9_]+)/comments/([a-z0-9]+)", re.IGNORECASE)
_SHORT_URL_RE = re.compile(r"redd\.it/([a-z0-9]+)", re.IGNORECASE)


def normalize_reddit_username(raw: str) -> str:
    name = raw.strip()
    m = _USER_URL_RE.search(name)
    if m:
        name = m.group(1)
    else:
        for prefix in ("/u/", "u/", "/user/", "user/", "reddit:"):
            if name.lower().startswith(prefix):
                name = name[len(prefix) :].strip("/")
                break
    if not _USER_RE.match(name):
        raise ValueError(f"Invalid Reddit username: {raw!r}")
    return name


def extract_reddit_username(target: str) -> str | None:
    t = target.strip()
    m = _USER_URL_RE.search(t)
    if m:
        return m.group(1)
    for prefix in ("/u/", "u/", "/user/", "user/", "reddit:"):
        if t.lower().startswith(prefix):
            return normalize_reddit_username(t)
    return None


def _is_removed_post(raw: dict[str, Any]) -> bool:
    """Detect moderator-removed or user-deleted Reddit submissions."""
    if raw.get("removed_by_category"):
        return True
    selftext = str(raw.get("selftext") or "").strip().lower()
    if selftext in ("[removed]", "[deleted]"):
        return True
    title = str(raw.get("title") or "").strip().lower()
    if title in ("[deleted by user]", "[removed]"):
        return True
    author = str(raw.get("author") or "").strip().lower()
    if author == "[deleted]" and not selftext:
        return True
    return False


def normalize_subreddit(name: str) -> str:
    clean = name.strip()
    if clean.lower().startswith("r/"):
        clean = clean[2:]
    clean = clean.strip("/")
    if not _SUB_RE.match(clean):
        raise ValueError(f"Invalid subreddit name: {name!r}")
    return clean


def extract_reddit_post_id(target: str) -> tuple[str | None, str | None]:
    """Return (subreddit_or_none, post_id_or_none) from a Reddit URL or t3_ id."""
    t = target.strip()
    m = _POST_URL_RE.search(t)
    if m:
        return m.group(1), m.group(2)
    m2 = _SHORT_URL_RE.search(t)
    if m2:
        return None, m2.group(1)
    if t.startswith("t3_") and len(t) > 3:
        return None, t[3:]
    return None, None


def _iso_from_ts(ts: Any) -> str:
    try:
        return dt.datetime.fromtimestamp(float(ts), tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OSError):
        return ""


def _normalize_reddit_post(d: dict[str, Any]) -> dict[str, Any]:
    post_id = str(d.get("id") or "")
    sub = clean_inline(d.get("subreddit") or "", max_len=40)
    permalink = str(d.get("permalink") or "")
    if permalink.startswith("/"):
        disc_url = f"https://www.reddit.com{permalink}"
    elif sub and post_id:
        disc_url = f"https://www.reddit.com/r/{sub}/comments/{post_id}/"
    else:
        disc_url = safe_url(d.get("url"))
    ext_url = safe_url(d.get("url")) or disc_url
    return {
        "source": "reddit",
        "id": post_id,
        "subreddit": sub,
        "title": clean_inline(d.get("title") or "(untitled)", max_len=240),
        "url": ext_url,
        "discussion_url": disc_url,
        "author": clean_inline(d.get("author") or "[deleted]", max_len=80),
        "score": int(d.get("score") or 0),
        "comments_count": int(d.get("num_comments") or 0),
        "created_at": _iso_from_ts(d.get("created_utc")),
        "summary": clean_text(d.get("selftext") or "", max_len=500),
    }


def _arctic_get(path: str, *, retries: int = 2, timeout: float = 12.0) -> Any:
    """Rate-paced GET against Arctic Shift with bounded 429/5xx backoff."""
    global _last_arctic_ts
    url = f"{ARCTIC_BASE}{path}"
    for attempt in range(retries + 1):
        with _ARCTIC_LOCK:
            now = time.monotonic()
            wait = _ARCTIC_MIN_INTERVAL - (now - _last_arctic_ts)
            if wait > 0:
                time.sleep(wait)
            _last_arctic_ts = time.monotonic()
        try:
            return http_client.request(url, timeout=timeout).json()
        except http_client.HttpError as exc:
            # Arctic Shift also emits HTTP 422 ("Timeout. Maybe slow down a bit") under load
            if exc.status in (422, 429, 502, 503, 504) and attempt < retries:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise


def _reddit_json_get(path: str) -> tuple[Any, str]:
    last_err = ""
    headers = {"User-Agent": http_client.BROWSER_UA, "Accept": "application/json"}
    for host in REDDIT_HOSTS:
        label = "reddit:json" if "www." in host else "reddit:old-json"
        try:
            resp = http_client.request(f"{host}{path}", headers=headers, timeout=10.0)
            return resp.json(), label
        except Exception as exc:
            last_err = f"{label}({exc})"
    raise http_client.HttpError(last_err or "Reddit JSON failed")


def fetch_subreddit(
    subreddit: str = DEFAULT_SUBREDDIT,
    sort: str = "hot",
    count: int = 15,
    *,
    include_removed: bool = False,
) -> tuple[list[dict[str, Any]], str]:
    """Fetch posts from a subreddit with reddit.json -> old.reddit.json -> Arctic Shift -> Exa fallback."""
    sub = normalize_subreddit(subreddit)
    count = max(1, min(count, 50))
    sort = sort.lower().strip()
    if sort not in ("hot", "new", "top", "rising"):
        sort = "hot"
    errors: list[str] = []

    try:
        fetch_n = min(count * 2, 50) if not include_removed else count
        qs = urlencode({"limit": fetch_n, "raw_json": 1})
        data, chan = _reddit_json_get(f"/r/{sub}/{sort}.json?{qs}")
        children = data.get("data", {}).get("children", [])
        posts = [
            _normalize_reddit_post(c.get("data", {}))
            for c in children
            if isinstance(c, dict) and (include_removed or not _is_removed_post(c.get("data", {})))
        ]
        if posts:
            return posts[:count], chan
    except Exception as exc:
        errors.append(str(exc))

    try:
        # Bounded window (after=14d) avoids Arctic Shift 422 timeouts; over-fetch to compensate for removed posts
        fetch_n = min(max(count * 3, 25), 100)
        params = urlencode({"subreddit": sub, "sort": "desc", "limit": fetch_n, "after": "14d"})
        data = _arctic_get(f"/posts/search?{params}")
        rows = data.get("data") or []
        posts = [
            _normalize_reddit_post(r)
            for r in rows
            if isinstance(r, dict) and (include_removed or not _is_removed_post(r))
        ]
        if sort in ("hot", "top"):
            posts.sort(key=lambda p: (p["score"], p["comments_count"]), reverse=True)
        if posts:
            return posts[:count], "reddit:arctic-shift"
    except Exception as exc:
        errors.append(f"arctic-shift({exc})")

    try:
        rows = web_search.search_exa(f"site:reddit.com/r/{sub}", count=count, domain_filter="reddit.com")
        posts = [
            {
                "source": "reddit",
                "id": extract_reddit_post_id(r["url"])[1] or "",
                "subreddit": sub,
                "title": r["title"],
                "url": r["url"],
                "discussion_url": r["url"],
                "author": r["author"],
                "score": 0,
                "comments_count": 0,
                "created_at": r["created_at"],
                "summary": r["summary"],
            }
            for r in rows
        ]
        if posts:
            return posts[:count], "reddit:exa"
    except Exception as exc:
        errors.append(f"exa({exc})")

    raise RuntimeError(f"All Reddit channels failed for r/{sub}: " + "; ".join(errors))


def _search_result_from_web(row: dict[str, Any], sub: str | None) -> dict[str, Any]:
    s_found, pid = extract_reddit_post_id(row["url"])
    return {
        "source": "reddit",
        "id": pid or "",
        "subreddit": s_found or sub or "",
        "title": row["title"],
        "url": row["url"],
        "discussion_url": row["url"],
        "author": row.get("author", ""),
        "score": 0,
        "comments_count": 0,
        "created_at": row.get("created_at", ""),
        "summary": row.get("summary", ""),
    }


def _default_search_subs() -> tuple[str, ...]:
    raw = os.environ.get("PULSEKIT_REDDIT_DEFAULT_SUBS", "").strip()
    if not raw:
        return DEFAULT_SEARCH_SUBS
    subs: list[str] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            subs.append(normalize_subreddit(part))
        except ValueError:
            continue
    return tuple(subs) or DEFAULT_SEARCH_SUBS


def _matches_query(post: dict[str, Any], query: str) -> bool:
    """Case-insensitive phrase or all-token match against post title + summary."""
    q = query.strip().lower()
    if not q:
        return True
    haystack = f"{post.get('title', '')} {post.get('summary', '')}".lower()
    if q in haystack:
        return True
    tokens = [tok for tok in re.split(r"\s+", q) if len(tok) >= 2]
    if not tokens:
        return q in haystack
    return all(tok in haystack for tok in tokens)


def _arctic_sub_search(
    sub: str,
    query: str,
    *,
    count: int,
    use_title_filter: bool = True,
    include_removed: bool = False,
) -> list[dict[str, Any]]:
    """Search a subreddit via Arctic Shift, falling back to a fast index scan + local filter."""
    if use_title_filter:
        try:
            params = urlencode(
                {"subreddit": sub, "title": query, "sort": "desc", "limit": min(count * 3, 50), "after": "14d"}
            )
            data = _arctic_get(f"/posts/search?{params}", retries=1)
            posts = [
                _normalize_reddit_post(r)
                for r in (data.get("data") or [])
                if isinstance(r, dict) and (include_removed or not _is_removed_post(r))
            ]
            if posts:
                return posts[:count]
        except Exception:
            pass

    params = urlencode({"subreddit": sub, "sort": "desc", "limit": 50, "after": "7d"})
    data = _arctic_get(f"/posts/search?{params}", retries=0)
    posts = [
        _normalize_reddit_post(r)
        for r in (data.get("data") or [])
        if isinstance(r, dict) and (include_removed or not _is_removed_post(r))
    ]
    matched = [p for p in posts if _matches_query(p, query)]
    return matched[:count]


def search(
    query: str,
    *,
    subreddit: str | None = None,
    count: int = 10,
    sort: str = "relevance",
    include_removed: bool = False,
) -> tuple[list[dict[str, Any]], str]:
    """Search Reddit posts with direct JSON -> Arctic Shift -> You/Exa/SearXNG -> Arctic Shift default-subs fallback."""
    count = max(1, min(count, 50))
    sub = normalize_subreddit(subreddit) if subreddit else None
    errors: list[str] = []

    try:
        qs_dict: dict[str, Any] = {
            "q": query,
            "limit": min(count * 2, 50) if not include_removed else count,
            "sort": "new" if sort == "date" else "relevance",
            "raw_json": 1,
        }
        if sub:
            qs_dict["restrict_sr"] = 1
            path = f"/r/{sub}/search.json?{urlencode(qs_dict)}"
        else:
            path = f"/search.json?{urlencode(qs_dict)}"
        data, chan = _reddit_json_get(path)
        children = data.get("data", {}).get("children", [])
        posts = [
            _normalize_reddit_post(c.get("data", {}))
            for c in children
            if isinstance(c, dict) and (include_removed or not _is_removed_post(c.get("data", {})))
        ]
        if posts:
            return posts[:count], chan
    except Exception as exc:
        errors.append(str(exc))

    if sub:
        try:
            posts = _arctic_sub_search(
                sub, query, count=count, use_title_filter=True, include_removed=include_removed
            )
            if posts:
                return posts[:count], "reddit:arctic-shift"
        except Exception as exc:
            errors.append(f"arctic-shift({exc})")

    web_q = f"site:reddit.com/r/{sub} {query}" if sub else f"site:reddit.com {query}"
    try:
        rows = web_search.search_you(web_q, count=count, domain_filter="reddit.com")
        posts = [_search_result_from_web(r, sub) for r in rows]
        if posts:
            return posts[:count], "reddit:you"
    except Exception as exc:
        errors.append(f"you({exc})")

    try:
        exa_q = f"reddit r/{sub} {query}" if sub else f"reddit {query}"
        rows = web_search.search_exa(exa_q, count=count, domain_filter="reddit.com")
        posts = [_search_result_from_web(r, sub) for r in rows]
        if posts:
            return posts[:count], "reddit:exa"
    except Exception as exc:
        errors.append(f"exa({exc})")

    try:
        rows = web_search.search_searxng(web_q, count=count, domain_filter="reddit.com")
        posts = [_search_result_from_web(r, sub) for r in rows]
        if posts:
            return posts[:count], "reddit:searxng"
    except Exception as exc:
        errors.append(f"searxng({exc})")

    if not sub:
        seen_ids: set[str] = set()
        merged: list[dict[str, Any]] = []
        for candidate_sub in _default_search_subs():
            if len(merged) >= count:
                break
            try:
                posts = _arctic_sub_search(
                    candidate_sub, query, count=count, use_title_filter=False, include_removed=include_removed
                )
                for post in posts:
                    pid = post["id"] or post["discussion_url"]
                    if pid in seen_ids:
                        continue
                    seen_ids.add(pid)
                    merged.append(post)
                    if len(merged) >= count:
                        break
            except Exception as exc:
                errors.append(f"arctic-{candidate_sub}({exc})")
        if merged:
            if sort != "date":
                merged.sort(key=lambda p: (p["score"], p["comments_count"]), reverse=True)
            return merged[:count], "reddit:arctic-shift(default-subs)"

    raise RuntimeError("All Reddit search channels failed: " + "; ".join(errors))


def _flatten_reddit_comments(
    children: list[dict[str, Any]],
    *,
    depth: int,
    max_depth: int,
    max_count: int,
    out: list[dict[str, Any]],
) -> None:
    if depth > max_depth or len(out) >= max_count:
        return
    for item in children:
        if len(out) >= max_count:
            break
        if not isinstance(item, dict) or item.get("kind") != "t1":
            continue
        d = item.get("data", {})
        body = clean_text(d.get("body") or "", max_len=1200)
        if not body:
            continue
        out.append(
            {
                "id": str(d.get("id") or ""),
                "author": clean_inline(d.get("author") or "[deleted]", max_len=80),
                "text": body,
                "score": int(d.get("score") or 0),
                "created_at": _iso_from_ts(d.get("created_utc")),
                "depth": depth,
            }
        )
        replies = d.get("replies")
        if isinstance(replies, dict) and depth < max_depth:
            sub_children = replies.get("data", {}).get("children", [])
            _flatten_reddit_comments(
                sub_children,
                depth=depth + 1,
                max_depth=max_depth,
                max_count=max_count,
                out=out,
            )


def _flatten_arctic_tree(
    nodes: list[dict[str, Any]],
    *,
    depth: int,
    max_depth: int,
    max_count: int,
    out: list[dict[str, Any]],
) -> None:
    if depth > max_depth or len(out) >= max_count:
        return
    for node in nodes:
        if len(out) >= max_count:
            break
        d = node.get("data", node) if isinstance(node, dict) else {}
        body = clean_text(d.get("body") or "", max_len=1200)
        if not body:
            continue
        out.append(
            {
                "id": str(d.get("id") or ""),
                "author": clean_inline(d.get("author") or "[deleted]", max_len=80),
                "text": body,
                "score": int(d.get("score") or 0),
                "created_at": _iso_from_ts(d.get("created_utc")),
                "depth": depth,
            }
        )
        replies = d.get("replies")
        sub_nodes: list[dict[str, Any]] = []
        if isinstance(replies, dict):
            sub_nodes = replies.get("data", {}).get("children", [])
        elif isinstance(replies, list):
            sub_nodes = replies
        if sub_nodes and depth < max_depth:
            _flatten_arctic_tree(
                sub_nodes,
                depth=depth + 1,
                max_depth=max_depth,
                max_count=max_count,
                out=out,
            )


def read_post(
    post_id: str,
    *,
    subreddit: str | None = None,
    include_comments: bool = False,
    comment_count: int = 20,
    max_depth: int = 3,
) -> tuple[dict[str, Any], str]:
    """Read a Reddit post (and optionally its comments) with Arctic Shift fallback."""
    errors: list[str] = []

    try:
        path = (
            f"/r/{subreddit}/comments/{post_id}.json?limit={comment_count}&raw_json=1"
            if subreddit
            else f"/comments/{post_id}.json?limit={comment_count}&raw_json=1"
        )
        data, chan = _reddit_json_get(path)
        if isinstance(data, list) and data:
            post_raw = data[0]["data"]["children"][0]["data"]
            post = _normalize_reddit_post(post_raw)
            post["body"] = clean_text(post_raw.get("selftext") or "", max_len=4000)
            if include_comments and len(data) > 1:
                comments: list[dict[str, Any]] = []
                _flatten_reddit_comments(
                    data[1].get("data", {}).get("children", []),
                    depth=0,
                    max_depth=max_depth,
                    max_count=comment_count,
                    out=comments,
                )
                post["comments"] = comments
            return post, chan
    except Exception as exc:
        errors.append(str(exc))

    try:
        pdata = _arctic_get(f"/posts/ids?ids={post_id}")
        rows = pdata.get("data") or []
        if not rows:
            raise RuntimeError("Post not found in Arctic Shift")
        post_raw = rows[0]
        post = _normalize_reddit_post(post_raw)
        post["body"] = clean_text(post_raw.get("selftext") or "", max_len=4000)
        if include_comments:
            c_qs = urlencode({"link_id": f"t3_{post_id}", "limit": comment_count})
            try:
                cdata = _arctic_get(f"/comments/tree?{c_qs}")
                comments = []
                _flatten_arctic_tree(
                    cdata.get("data") or [],
                    depth=0,
                    max_depth=max_depth,
                    max_count=comment_count,
                    out=comments,
                )
            except Exception:
                cdata = _arctic_get(
                    f"/comments/search?link_id=t3_{post_id}&sort=desc&limit={comment_count}"
                )
                comments = [
                    {
                        "id": str(c.get("id") or ""),
                        "author": clean_inline(c.get("author") or "[deleted]", max_len=80),
                        "text": clean_text(c.get("body") or "", max_len=1200),
                        "score": int(c.get("score") or 0),
                        "created_at": _iso_from_ts(c.get("created_utc")),
                        "depth": 0,
                    }
                    for c in (cdata.get("data") or [])
                    if clean_text(c.get("body") or "")
                ]
            post["comments"] = comments
        return post, "reddit:arctic-shift"
    except Exception as exc:
        errors.append(f"arctic-shift({exc})")

    raise RuntimeError(f"Failed to read Reddit post {post_id}: " + "; ".join(errors))


def search_subreddits(prefix: str, count: int = 10) -> tuple[list[dict[str, Any]], str]:
    """Search subreddits by prefix using Arctic Shift -> Reddit JSON fallback."""
    clean_q = re.sub(r"[^A-Za-z0-9_]", "", prefix.strip())
    if not clean_q:
        raise ValueError("Subreddit query must contain alphanumeric characters")
    count = max(1, min(count, 30))
    errors: list[str] = []

    try:
        qs = urlencode({"subreddit_prefix": clean_q, "limit": count})
        data = _arctic_get(f"/subreddits/search?{qs}")
        rows = data.get("data") or []
        results = []
        for r in rows[:count]:
            name = clean_inline(r.get("display_name") or r.get("subreddit") or "", max_len=40)
            if not name:
                continue
            results.append(
                {
                    "name": name,
                    "url": f"https://www.reddit.com/r/{name}/",
                    "subscribers": int(r.get("subscribers") or 0),
                    "description": clean_inline(r.get("public_description") or r.get("title") or "", max_len=200),
                }
            )
        if results:
            return results, "reddit:arctic-shift"
    except Exception as exc:
        errors.append(f"arctic-shift({exc})")

    try:
        qs = urlencode({"q": clean_q, "limit": count, "raw_json": 1})
        data, chan = _reddit_json_get(f"/subreddits/search.json?{qs}")
        rows = data.get("data", {}).get("children", [])
        results = []
        for row in rows[:count]:
            r = row.get("data", {})
            name = clean_inline(r.get("display_name") or "", max_len=40)
            if not name:
                continue
            results.append(
                {
                    "name": name,
                    "url": f"https://www.reddit.com/r/{name}/",
                    "subscribers": int(r.get("subscribers") or 0),
                    "description": clean_inline(r.get("public_description") or r.get("title") or "", max_len=200),
                }
            )
        if results:
            return results, chan
    except Exception as exc:
        errors.append(str(exc))

    raise RuntimeError("All subreddit search channels failed: " + "; ".join(errors))


def fetch_user(
    username: str,
    count: int = 10,
    *,
    include_removed: bool = False,
) -> tuple[dict[str, Any], str]:
    """Fetch Reddit user recent posts via reddit.json -> Arctic Shift fallback."""
    user = normalize_reddit_username(username)
    count = max(1, min(count, 50))
    profile: dict[str, Any] = {
        "source": "reddit",
        "username": user,
        "url": f"https://www.reddit.com/user/{user}/",
        "karma": 0,
        "created_at": "",
        "about": "",
        "posts": [],
    }
    errors: list[str] = []

    try:
        about_data, chan = _reddit_json_get(f"/user/{user}/about.json?raw_json=1")
        ad = about_data.get("data", {})
        profile["karma"] = int(ad.get("total_karma") or (int(ad.get("link_karma") or 0) + int(ad.get("comment_karma") or 0)))
        profile["created_at"] = _iso_from_ts(ad.get("created_utc"))
        profile["about"] = clean_inline(ad.get("subreddit", {}).get("public_description") or "", max_len=300)
        sub_data, _ = _reddit_json_get(f"/user/{user}/submitted.json?limit={min(count * 2, 50)}&raw_json=1")
        children = sub_data.get("data", {}).get("children", [])
        posts = [
            _normalize_reddit_post(c.get("data", {}))
            for c in children
            if isinstance(c, dict) and (include_removed or not _is_removed_post(c.get("data", {})))
        ]
        profile["posts"] = posts[:count]
        return profile, chan
    except Exception as exc:
        errors.append(str(exc))

    try:
        fetch_n = min(max(count * 2, 20), 50)
        params = urlencode({"author": user, "sort": "desc", "limit": fetch_n, "after": "90d"})
        data = _arctic_get(f"/posts/search?{params}")
        rows = data.get("data") or []
        posts = [
            _normalize_reddit_post(r)
            for r in rows
            if isinstance(r, dict) and (include_removed or not _is_removed_post(r))
        ]
        profile["posts"] = posts[:count]
        return profile, "reddit:arctic-shift"
    except Exception as exc:
        errors.append(f"arctic-shift({exc})")

    raise RuntimeError(f"Failed to fetch Reddit user u/{user}: " + "; ".join(errors))


def probe_reddit_json() -> tuple[bool, str]:
    try:
        _, chan = _reddit_json_get(f"/r/{DEFAULT_SUBREDDIT}/hot.json?limit=1&raw_json=1")
        return True, f"OK ({chan})"
    except Exception as exc:
        return False, str(exc)


def probe_arctic_shift() -> tuple[bool, str]:
    try:
        qs = urlencode({"subreddit": DEFAULT_SUBREDDIT, "sort": "desc", "limit": 1, "after": "7d"})
        data = _arctic_get(f"/posts/search?{qs}", retries=0, timeout=10.0)
        rows = data.get("data") or []
        return True, f"OK ({len(rows)} post)"
    except Exception as exc:
        return False, str(exc)

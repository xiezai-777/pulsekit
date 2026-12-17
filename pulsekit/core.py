"""Core orchestration for all pulsekit commands."""

from __future__ import annotations

import datetime as dt
import re
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from . import cache as cache_mod
from . import sanitize as sanitize_mod
from . import state as state_mod
from .channels import hn, producthunt, reddit, web_search

VALID_SOURCES = ("hn", "reddit", "ph", "all")
DEFAULT_DIGEST_SUBS = ("LocalLLaMA", "programming")
MAX_BATCH_TARGETS = 50

_DUR_RE = re.compile(r"^\s*(\d+)\s*([mhdw])\s*$", re.IGNORECASE)
_TOKEN_RE = re.compile(r"[a-z0-9]{3,}")
_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "from", "that", "this", "your", "about",
        "into", "over", "after", "show", "ask", "tell", "how", "why", "what",
        "new", "using", "via", "are", "was", "have", "has", "not", "but", "can",
    }
)
_TRACKING_PARAMS = frozenset({"fbclid", "gclid", "ref", "source", "mc_cid", "mc_eid"})
_SELF_DISCUSSION_HOSTS = ("news.ycombinator.com", "reddit.com", "www.reddit.com", "old.reddit.com", "redd.it")


def _run_timed(fn: Callable[[], tuple[bool, str]]) -> dict[str, Any]:
    t0 = time.monotonic()
    ok, detail = fn()
    return {
        "ok": ok,
        "detail": detail,
        "elapsed_ms": round((time.monotonic() - t0) * 1000),
    }


def _cached_call(
    namespace: str,
    params: dict[str, Any],
    fn: Callable[[], dict[str, Any]],
    *,
    use_cache: bool = True,
) -> dict[str, Any]:
    if not use_cache:
        return fn()
    key = cache_mod.make_key(namespace, params)
    hit = cache_mod.get(key)
    if isinstance(hit, dict):
        out = dict(hit)
        ch = str(out.get("channel") or namespace)
        if "(cached)" not in ch:
            out["channel"] = f"{ch} (cached)"
        out["cached"] = True
        return out
    res = fn()
    cache_mod.put(key, res)
    return res


def parse_duration(spec: str) -> dt.timedelta:
    """Parse a relative duration string like '30m', '24h', '3d', '1w'."""
    m = _DUR_RE.match(spec or "")
    if not m:
        raise ValueError(f"Invalid duration {spec!r}; use e.g. 30m, 6h, 24h, 3d, 1w")
    amount = int(m.group(1))
    unit = m.group(2).lower()
    if amount <= 0:
        raise ValueError("Duration must be positive")
    if unit == "m":
        return dt.timedelta(minutes=amount)
    if unit == "h":
        return dt.timedelta(hours=amount)
    if unit == "d":
        return dt.timedelta(days=amount)
    return dt.timedelta(weeks=amount)


def _parse_iso_dt(raw: str | None) -> dt.datetime | None:
    if not raw:
        return None
    s = raw.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(s)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc)
    except ValueError:
        return None


def filter_items(
    items: list[dict[str, Any]],
    *,
    min_score: int = 0,
    since: str | None = None,
    now: dt.datetime | None = None,
) -> list[dict[str, Any]]:
    """Apply optional score floor and relative time window filters."""
    cutoff: dt.datetime | None = None
    if since:
        ref = now or dt.datetime.now(dt.timezone.utc)
        cutoff = ref - parse_duration(since)

    out: list[dict[str, Any]] = []
    for it in items:
        if min_score > 0 and int(it.get("score") or 0) < min_score:
            continue
        if cutoff is not None:
            ts = _parse_iso_dt(it.get("created_at"))
            if ts is not None and ts < cutoff:
                continue
        out.append(it)
    return out


def _canonical_external_url(url: str | None) -> str:
    """Normalize an external URL for cross-platform resonance matching."""
    if not url:
        return ""
    try:
        p = urlparse(url.strip())
    except ValueError:
        return ""
    host = (p.hostname or "").lower()
    if not host or any(host == h or host.endswith("." + h) for h in _SELF_DISCUSSION_HOSTS):
        return ""
    if host.startswith("www."):
        host = host[4:]
    path = (p.path or "").rstrip("/")
    kept_q = [
        (k, v)
        for k, v in parse_qsl(p.query, keep_blank_values=False)
        if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS
    ]
    kept_q.sort()
    return urlunparse(("", host, path, "", urlencode(kept_q), ""))


def _title_tokens(title: str | None) -> set[str]:
    if not title:
        return set()
    return {tok for tok in _TOKEN_RE.findall(title.lower()) if tok not in _STOPWORDS}


def _titles_match(t1: set[str], t2: set[str]) -> bool:
    if len(t1) < 3 or len(t2) < 3:
        return False
    inter = len(t1 & t2)
    if inter < 3:
        return False
    union = len(t1 | t2)
    return (inter / union) >= 0.65


def _merge_cross_platform(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate items and flag stories trending across multiple platforms."""
    groups: list[dict[str, Any]] = []
    url_index: dict[str, int] = {}
    token_cache: list[set[str]] = []

    for it in items:
        item = dict(it)
        canon_url = _canonical_external_url(item.get("url"))
        toks = _title_tokens(item.get("title"))

        match_idx: int | None = None
        if canon_url and canon_url in url_index:
            match_idx = url_index[canon_url]
        else:
            for idx, existing in enumerate(groups):
                # Only merge across distinct platforms on title similarity
                if item.get("source") in existing["sources"]:
                    continue
                if _titles_match(toks, token_cache[idx]):
                    match_idx = idx
                    break

        if match_idx is None:
            item["sources"] = [item.get("source", "")]
            item["cross_platform"] = False
            item["also_on"] = []
            idx = len(groups)
            groups.append(item)
            token_cache.append(toks)
            if canon_url:
                url_index[canon_url] = idx
        else:
            primary = groups[match_idx]
            src = item.get("source", "")
            if src and src not in primary["sources"]:
                primary["sources"].append(src)
                primary["cross_platform"] = len(primary["sources"]) > 1
                primary["also_on"].append(
                    {
                        "source": src,
                        "subreddit": item.get("subreddit", ""),
                        "discussion_url": item.get("discussion_url") or item.get("url", ""),
                        "score": int(item.get("score") or 0),
                        "comments_count": int(item.get("comments_count") or 0),
                    }
                )
            # Keep the higher engagement metrics on the primary card
            primary["score"] = max(int(primary.get("score") or 0), int(item.get("score") or 0))
            primary["comments_count"] = max(
                int(primary.get("comments_count") or 0), int(item.get("comments_count") or 0)
            )
            if not primary.get("summary") and item.get("summary"):
                primary["summary"] = item["summary"]

    return groups


def cmd_status() -> dict[str, Any]:
    """Probe every channel concurrently and report health matrix."""
    probes: list[tuple[str, Callable[[], tuple[bool, str]]]] = [
        ("hn-algolia", hn.probe_algolia),
        ("hn-firebase", hn.probe_firebase),
        ("reddit-json", reddit.probe_reddit_json),
        ("reddit-arctic", reddit.probe_arctic_shift),
        ("ph-atom", producthunt.probe_feed),
        ("exa-mcp", web_search.probe_exa),
        ("searxng", web_search.probe_searxng),
    ]
    results: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=len(probes)) as pool:
        futures = {name: pool.submit(_run_timed, fn) for name, fn in probes}
        for name, fut in futures.items():
            results[name] = fut.result()
    channels_ok = sum(1 for v in results.values() if v["ok"])
    return {
        "channels": results,
        "summary": {"ok": channels_ok, "total": len(results)},
        "channel": "status-probe",
    }


def cmd_top(
    source: str = "all",
    *,
    kind: str = "front",
    subreddit: str = reddit.DEFAULT_SUBREDDIT,
    category: str | None = None,
    count: int = 15,
    min_score: int = 0,
    since: str | None = None,
    include_removed: bool = False,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Fetch top/latest items from HN, Reddit, Product Hunt, or all three."""
    src = source.lower().strip()
    if src not in VALID_SOURCES:
        raise ValueError(f"Unknown source {source!r}; expected one of {', '.join(VALID_SOURCES)}")
    if since:
        parse_duration(since)

    params = {
        "source": src,
        "kind": kind,
        "subreddit": subreddit,
        "category": category,
        "count": count,
        "min_score": min_score,
        "since": since,
        "include_removed": include_removed,
    }

    def _run() -> dict[str, Any]:
        overfetch = min(max(count * 2, count), 50) if (min_score > 0 or since) else count
        if src == "hn":
            items, chan = hn.fetch_top(kind=kind, count=overfetch)
            items = filter_items(items, min_score=min_score, since=since)[:count]
            return {"source": "hn", "channel": chan, "items": items}
        if src == "reddit":
            items, chan = reddit.fetch_subreddit(
                subreddit=subreddit, sort="hot", count=overfetch, include_removed=include_removed
            )
            items = filter_items(items, min_score=min_score, since=since)[:count]
            return {"source": "reddit", "channel": chan, "items": items}
        if src == "ph":
            items, chan = producthunt.fetch_top(category=category, count=overfetch)
            items = filter_items(items, min_score=min_score, since=since)[:count]
            return {"source": "ph", "channel": chan, "items": items}

        per_source = max(3, min(overfetch, 15))
        out_items: list[dict[str, Any]] = []
        used_channels: list[str] = []
        errors: dict[str, str] = {}

        tasks: dict[str, Callable[[], tuple[list[dict[str, Any]], str]]] = {
            "hn": lambda: hn.fetch_top(kind=kind, count=per_source),
            "reddit": lambda: reddit.fetch_subreddit(
                subreddit=subreddit, sort="hot", count=per_source, include_removed=include_removed
            ),
            "ph": lambda: producthunt.fetch_top(category=category, count=per_source),
        }
        with ThreadPoolExecutor(max_workers=3) as pool:
            futs = {name: pool.submit(fn) for name, fn in tasks.items()}
            for name, fut in futs.items():
                try:
                    rows, chan = fut.result()
                    filtered = filter_items(rows, min_score=min_score, since=since)[: max(3, min(count, 10))]
                    out_items.extend(filtered)
                    used_channels.append(chan)
                except Exception as exc:
                    errors[name] = str(exc)

        if not out_items and errors:
            raise RuntimeError("All sources failed: " + "; ".join(f"{k}: {v}" for k, v in errors.items()))

        return {
            "source": "all",
            "channel": "+".join(used_channels),
            "items": out_items,
            "errors": errors,
        }

    return _cached_call("top", params, _run, use_cache=use_cache)


def cmd_search(
    query: str,
    *,
    source: str = "all",
    subreddit: str | None = None,
    sort: str = "relevance",
    count: int = 10,
    min_score: int = 0,
    since: str | None = None,
    include_removed: bool = False,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Search across HN, Reddit, and Product Hunt."""
    q = query.strip()
    if not q:
        raise ValueError("Search query cannot be empty")
    src = source.lower().strip()
    if src not in VALID_SOURCES:
        raise ValueError(f"Unknown source {source!r}; expected one of {', '.join(VALID_SOURCES)}")
    if since:
        parse_duration(since)

    params = {
        "query": q,
        "source": src,
        "subreddit": subreddit,
        "sort": sort,
        "count": count,
        "min_score": min_score,
        "since": since,
        "include_removed": include_removed,
    }

    def _run() -> dict[str, Any]:
        overfetch = min(max(count * 2, count), 50) if (min_score > 0 or since) else count
        if src == "hn":
            items, chan = hn.search(q, count=overfetch, sort=sort)
            items = filter_items(items, min_score=min_score, since=since)[:count]
            return {"query": q, "source": "hn", "channel": chan, "items": items}
        if src == "reddit":
            items, chan = reddit.search(
                q, subreddit=subreddit, count=overfetch, sort=sort, include_removed=include_removed
            )
            items = filter_items(items, min_score=min_score, since=since)[:count]
            return {"query": q, "source": "reddit", "channel": chan, "items": items}
        if src == "ph":
            items, chan = producthunt.search(q, count=overfetch)
            items = filter_items(items, min_score=min_score, since=since)[:count]
            return {"query": q, "source": "ph", "channel": chan, "items": items}

        per_source = max(3, min(overfetch, 12))
        out_items: list[dict[str, Any]] = []
        used_channels: list[str] = []
        errors: dict[str, str] = {}
        tasks: dict[str, Callable[[], tuple[list[dict[str, Any]], str]]] = {
            "hn": lambda: hn.search(q, count=per_source, sort=sort),
            "reddit": lambda: reddit.search(
                q, subreddit=subreddit, count=per_source, sort=sort, include_removed=include_removed
            ),
            "ph": lambda: producthunt.search(q, count=per_source),
        }
        with ThreadPoolExecutor(max_workers=3) as pool:
            futs = {name: pool.submit(fn) for name, fn in tasks.items()}
            for name, fut in futs.items():
                try:
                    rows, chan = fut.result()
                    filtered = filter_items(rows, min_score=min_score, since=since)[: max(3, min(count, 10))]
                    out_items.extend(filtered)
                    used_channels.append(chan)
                except Exception as exc:
                    errors[name] = str(exc)

        if not out_items and errors:
            raise RuntimeError("All search sources failed: " + "; ".join(f"{k}: {v}" for k, v in errors.items()))

        return {
            "query": q,
            "source": "all",
            "channel": "+".join(used_channels),
            "items": out_items,
            "errors": errors,
        }

    return _cached_call("search", params, _run, use_cache=use_cache)


def cmd_digest(
    subreddits: list[str] | None = None,
    *,
    category: str | None = None,
    count: int = 15,
    since: str | None = "24h",
    min_score: int = 0,
    include_removed: bool = False,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Build a cross-platform daily digest highlighting stories trending on multiple platforms."""
    subs = [reddit.normalize_subreddit(s) for s in (subreddits or list(DEFAULT_DIGEST_SUBS)) if s.strip()]
    if not subs:
        subs = list(DEFAULT_DIGEST_SUBS)
    count = max(1, min(count, 50))
    if since:
        parse_duration(since)

    params = {
        "subreddits": subs,
        "category": category,
        "count": count,
        "since": since,
        "min_score": min_score,
        "include_removed": include_removed,
    }

    def _run() -> dict[str, Any]:
        raw_items: list[dict[str, Any]] = []
        used_channels: list[str] = []
        errors: dict[str, str] = {}

        per_feed = max(10, min(count, 25))
        tasks: dict[str, Callable[[], tuple[list[dict[str, Any]], str]]] = {
            "hn": lambda: hn.fetch_top(kind="front", count=per_feed),
            "ph": lambda: producthunt.fetch_top(category=category, count=per_feed),
        }
        for s in subs:
            tasks[f"r/{s}"] = (
                lambda sub_name=s: reddit.fetch_subreddit(
                    subreddit=sub_name, sort="hot", count=per_feed, include_removed=include_removed
                )
            )

        with ThreadPoolExecutor(max_workers=min(len(tasks), 5)) as pool:
            futs = {name: pool.submit(fn) for name, fn in tasks.items()}
            for name, fut in futs.items():
                try:
                    rows, chan = fut.result()
                    raw_items.extend(rows)
                    if chan not in used_channels:
                        used_channels.append(chan)
                except Exception as exc:
                    errors[name] = str(exc)

        if not raw_items and errors:
            raise RuntimeError("Digest failed across all sources: " + "; ".join(f"{k}: {v}" for k, v in errors.items()))

        filtered = filter_items(raw_items, min_score=min_score, since=since)
        # If strict `since` leaves nothing (e.g. PH feed lags >24h), still preserve raw items when since was default
        merged = _merge_cross_platform(filtered)

        # Pin cross-platform resonance items at the top, then round-robin across platforms
        # so high raw HN point totals never drown out Reddit or Product Hunt.
        def _rank_key(it: dict[str, Any]) -> tuple[int, int]:
            return (
                len(it.get("sources") or []),
                int(it.get("score") or 0) + int(it.get("comments_count") or 0) * 2,
            )

        cross_items = sorted([it for it in merged if it.get("cross_platform")], key=_rank_key, reverse=True)
        by_source: dict[str, list[dict[str, Any]]] = {}
        for it in merged:
            if it.get("cross_platform"):
                continue
            by_source.setdefault(str(it.get("source") or "other"), []).append(it)
        for bucket in by_source.values():
            bucket.sort(key=_rank_key, reverse=True)

        selected: list[dict[str, Any]] = list(cross_items[:count])
        platform_order = [s for s in ("hn", "reddit", "ph") if s in by_source] + [
            s for s in by_source if s not in ("hn", "reddit", "ph")
        ]
        while len(selected) < count and platform_order:
            next_order: list[str] = []
            for src in platform_order:
                bucket = by_source[src]
                if bucket and len(selected) < count:
                    selected.append(bucket.pop(0))
                if bucket:
                    next_order.append(src)
            platform_order = next_order

        cross_count = sum(1 for it in selected if it.get("cross_platform"))
        return {
            "subreddits": subs,
            "since": since,
            "min_score": min_score,
            "cross_platform_count": cross_count,
            "channel": "+".join(used_channels),
            "items": selected,
            "errors": errors,
        }

    return _cached_call("digest", params, _run, use_cache=use_cache)


def _detect_target(target: str) -> tuple[str, str | None, str]:
    """Classify target as ('hn', None, id) / ('reddit', sub, id) / ('ph', None, url)."""
    t = target.strip()
    if "producthunt.com" in t.lower():
        return "ph", None, t
    sub, r_id = reddit.extract_reddit_post_id(t)
    if r_id:
        return "reddit", sub, r_id
    hn_id = hn.extract_hn_id(t)
    if hn_id:
        return "hn", None, hn_id
    raise ValueError(f"Unrecognized post URL or ID: {target!r}")


def cmd_read(target: str, *, use_cache: bool = True) -> dict[str, Any]:
    """Read a single post from HN, Reddit, or Product Hunt."""
    kind, sub, ident = _detect_target(target)

    def _run() -> dict[str, Any]:
        if kind == "hn":
            post, chan = hn.read_item(ident, include_comments=False)
        elif kind == "reddit":
            post, chan = reddit.read_post(ident, subreddit=sub, include_comments=False)
        else:
            post, chan = producthunt.read_post(ident)
        links = sanitize_mod.extract_external_links(
            post.get("url"),
            post.get("body"),
            exclude_urls={str(post.get("discussion_url") or "")},
        )
        post["links"] = links
        return {"post": post, "links": links, "channel": chan}

    return _cached_call("read", {"kind": kind, "sub": sub, "ident": ident}, _run, use_cache=use_cache)


def cmd_comments(target: str, *, count: int = 20, depth: int = 3, use_cache: bool = True) -> dict[str, Any]:
    """Read a post along with its comment tree (HN or Reddit)."""
    kind, sub, ident = _detect_target(target)
    if kind not in ("hn", "reddit"):
        raise ValueError("Comment trees are supported for Hacker News and Reddit URLs/IDs")

    def _run() -> dict[str, Any]:
        if kind == "hn":
            post, chan = hn.read_item(ident, include_comments=True, comment_count=count, max_depth=depth)
        else:
            post, chan = reddit.read_post(ident, subreddit=sub, include_comments=True, comment_count=count, max_depth=depth)
        comments = post.get("comments", [])
        links = sanitize_mod.extract_external_links(
            post.get("url"),
            post.get("body"),
            *(c.get("text") for c in comments),
            exclude_urls={str(post.get("discussion_url") or "")},
        )
        post["links"] = links
        return {"post": post, "comments": comments, "links": links, "channel": chan}

    return _cached_call(
        "comments",
        {"kind": kind, "sub": sub, "ident": ident, "count": count, "depth": depth},
        _run,
        use_cache=use_cache,
    )


def cmd_sub(
    subreddit: str,
    *,
    sort: str = "hot",
    count: int = 15,
    min_score: int = 0,
    since: str | None = None,
    include_removed: bool = False,
    use_cache: bool = True,
) -> dict[str, Any]:
    """List posts from a subreddit."""
    norm_sub = reddit.normalize_subreddit(subreddit)
    if since:
        parse_duration(since)

    params = {
        "subreddit": norm_sub,
        "sort": sort,
        "count": count,
        "min_score": min_score,
        "since": since,
        "include_removed": include_removed,
    }

    def _run() -> dict[str, Any]:
        overfetch = min(max(count * 2, count), 50) if (min_score > 0 or since) else count
        items, chan = reddit.fetch_subreddit(
            subreddit=norm_sub, sort=sort, count=overfetch, include_removed=include_removed
        )
        items = filter_items(items, min_score=min_score, since=since)[:count]
        return {"subreddit": norm_sub, "sort": sort, "channel": chan, "items": items}

    return _cached_call("sub", params, _run, use_cache=use_cache)


def cmd_subreddits(prefix: str, *, count: int = 10, use_cache: bool = True) -> dict[str, Any]:
    """Search subreddits by prefix."""
    def _run() -> dict[str, Any]:
        items, chan = reddit.search_subreddits(prefix, count=count)
        return {"query": prefix, "channel": chan, "items": items}

    return _cached_call("subreddits", {"prefix": prefix, "count": count}, _run, use_cache=use_cache)


def cmd_user(
    target: str,
    *,
    source: str = "auto",
    count: int = 10,
    include_removed: bool = False,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Inspect a Hacker News or Reddit user's profile and recent submissions."""
    src = source.lower().strip()
    if src not in ("auto", "hn", "reddit"):
        raise ValueError("source must be 'auto', 'hn', or 'reddit'")

    r_user = reddit.extract_reddit_username(target)
    h_user = hn.extract_hn_username(target)

    if src == "reddit" or (src == "auto" and r_user):
        resolved_src = "reddit"
        username = reddit.normalize_reddit_username(r_user or target)
    else:
        resolved_src = "hn"
        username = hn.normalize_hn_username(h_user or target)

    params = {
        "source": resolved_src,
        "username": username,
        "count": count,
        "include_removed": include_removed,
    }

    def _run() -> dict[str, Any]:
        if resolved_src == "reddit":
            profile, chan = reddit.fetch_user(username, count=count, include_removed=include_removed)
            return {"user": profile, "channel": chan}
        profile, chan = hn.fetch_user(username, count=count)
        return {"user": profile, "channel": chan}

    return _cached_call("user", params, _run, use_cache=use_cache)


def cmd_batch(
    targets: list[str],
    *,
    delay: float = 0.5,
    include_comments: bool = False,
    comment_count: int = 5,
    depth: int = 2,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Read multiple URLs/IDs sequentially with polite rate pacing and error isolation."""
    cleaned = [t.strip() for t in targets if t.strip() and not t.strip().startswith("#")]
    if not cleaned:
        raise ValueError("No valid targets provided for batch read")
    if len(cleaned) > MAX_BATCH_TARGETS:
        raise ValueError(f"Batch limit is {MAX_BATCH_TARGETS} targets (got {len(cleaned)})")
    delay = max(0.0, min(float(delay), 10.0))

    results: list[dict[str, Any]] = []
    used_channels: set[str] = set()
    ok_count = 0
    fail_count = 0

    for idx, tgt in enumerate(cleaned):
        if idx > 0 and delay > 0:
            time.sleep(delay)
        try:
            if include_comments:
                res = cmd_comments(tgt, count=comment_count, depth=depth, use_cache=use_cache)
            else:
                res = cmd_read(tgt, use_cache=use_cache)
            ch = str(res.get("channel") or "")
            if ch:
                used_channels.add(ch)
            entry: dict[str, Any] = {"target": tgt, "ok": True, "channel": ch, "post": res["post"]}
            if include_comments:
                entry["comments"] = res.get("comments", [])
            results.append(entry)
            ok_count += 1
        except Exception as exc:
            results.append({"target": tgt, "ok": False, "error": str(exc)})
            fail_count += 1

    return {
        "channel": "+".join(sorted(used_channels)) or "batch",
        "summary": {"total": len(cleaned), "ok": ok_count, "failed": fail_count},
        "results": results,
    }


def cmd_watch(
    keywords: list[str],
    *,
    source: str = "all",
    count: int = 10,
    state_path: str | None = None,
) -> dict[str, Any]:
    """Track keyword mention count & engagement velocity against local rolling median."""
    cleaned = [k.strip() for k in keywords if k.strip()]
    if not cleaned:
        raise ValueError("Provide at least one keyword to watch")

    resolved_path = state_mod.resolve_state_path(state_path)
    state = state_mod.load_state(resolved_path)
    watch_map = state.setdefault("watch", {})
    now_iso = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    snapshots: list[dict[str, Any]] = []
    used_channels: set[str] = set()

    for kw in cleaned:
        # Watch always runs live without cache
        res = cmd_search(kw, source=source, count=count, use_cache=False)
        if res.get("channel"):
            used_channels.add(res["channel"])
        items = res.get("items", [])
        hits = len(items)
        engagement = sum(int(i.get("score") or 0) + int(i.get("comments_count") or 0) for i in items)
        activity = hits * 10 + engagement

        history: list[dict[str, Any]] = list(watch_map.get(kw, []))
        prev_activities = [int(h.get("activity", 0)) for h in history]
        if not prev_activities:
            status_label = "NEW"
            ratio = None
        else:
            baseline = statistics.median(prev_activities)
            if baseline <= 0:
                ratio = float(activity) if activity > 0 else 1.0
            else:
                ratio = round(activity / baseline, 2)
            if ratio >= 1.5:
                status_label = "RISING"
            elif ratio <= 0.65:
                status_label = "FALLING"
            else:
                status_label = "STEADY"

        history.append({"ts": now_iso, "hits": hits, "engagement": engagement, "activity": activity})
        watch_map[kw] = history[-state_mod.MAX_HISTORY :]

        snapshots.append(
            {
                "keyword": kw,
                "hits": hits,
                "engagement": engagement,
                "activity": activity,
                "ratio": ratio,
                "status": status_label,
                "top_titles": [i["title"] for i in items[:3]],
            }
        )

    state_mod.save_state(resolved_path, state)
    return {
        "state_file": str(resolved_path),
        "channel": "+".join(sorted(used_channels)) or "watch",
        "items": snapshots,
    }

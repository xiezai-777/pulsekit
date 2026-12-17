"""Core orchestration for all pulsekit commands."""

from __future__ import annotations

import datetime as dt
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from . import state as state_mod
from .channels import hn, producthunt, reddit, web_search

VALID_SOURCES = ("hn", "reddit", "ph", "all")


def _run_timed(fn: Callable[[], tuple[bool, str]]) -> dict[str, Any]:
    t0 = time.monotonic()
    ok, detail = fn()
    return {
        "ok": ok,
        "detail": detail,
        "elapsed_ms": round((time.monotonic() - t0) * 1000),
    }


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
) -> dict[str, Any]:
    """Fetch top/latest items from HN, Reddit, Product Hunt, or all three."""
    src = source.lower().strip()
    if src not in VALID_SOURCES:
        raise ValueError(f"Unknown source {source!r}; expected one of {', '.join(VALID_SOURCES)}")

    if src == "hn":
        items, chan = hn.fetch_top(kind=kind, count=count)
        return {"source": "hn", "channel": chan, "items": items}
    if src == "reddit":
        items, chan = reddit.fetch_subreddit(subreddit=subreddit, sort="hot", count=count)
        return {"source": "reddit", "channel": chan, "items": items}
    if src == "ph":
        items, chan = producthunt.fetch_top(category=category, count=count)
        return {"source": "ph", "channel": chan, "items": items}

    # source == "all": run in parallel and tolerate partial failure
    per_source = max(3, min(count, 10))
    items: list[dict[str, Any]] = []
    used_channels: list[str] = []
    errors: dict[str, str] = {}

    tasks: dict[str, Callable[[], tuple[list[dict[str, Any]], str]]] = {
        "hn": lambda: hn.fetch_top(kind=kind, count=per_source),
        "reddit": lambda: reddit.fetch_subreddit(subreddit=subreddit, sort="hot", count=per_source),
        "ph": lambda: producthunt.fetch_top(category=category, count=per_source),
    }
    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = {name: pool.submit(fn) for name, fn in tasks.items()}
        for name, fut in futs.items():
            try:
                rows, chan = fut.result()
                items.extend(rows)
                used_channels.append(chan)
            except Exception as exc:
                errors[name] = str(exc)

    if not items and errors:
        raise RuntimeError("All sources failed: " + "; ".join(f"{k}: {v}" for k, v in errors.items()))

    return {
        "source": "all",
        "channel": "+".join(used_channels),
        "items": items,
        "errors": errors,
    }


def cmd_search(
    query: str,
    *,
    source: str = "all",
    subreddit: str | None = None,
    sort: str = "relevance",
    count: int = 10,
) -> dict[str, Any]:
    """Search across HN, Reddit, and Product Hunt."""
    q = query.strip()
    if not q:
        raise ValueError("Search query cannot be empty")
    src = source.lower().strip()
    if src not in VALID_SOURCES:
        raise ValueError(f"Unknown source {source!r}; expected one of {', '.join(VALID_SOURCES)}")

    if src == "hn":
        items, chan = hn.search(q, count=count, sort=sort)
        return {"query": q, "source": "hn", "channel": chan, "items": items}
    if src == "reddit":
        items, chan = reddit.search(q, subreddit=subreddit, count=count, sort=sort)
        return {"query": q, "source": "reddit", "channel": chan, "items": items}
    if src == "ph":
        items, chan = producthunt.search(q, count=count)
        return {"query": q, "source": "ph", "channel": chan, "items": items}

    per_source = max(3, min(count, 10))
    items: list[dict[str, Any]] = []
    used_channels: list[str] = []
    errors: dict[str, str] = {}
    tasks: dict[str, Callable[[], tuple[list[dict[str, Any]], str]]] = {
        "hn": lambda: hn.search(q, count=per_source, sort=sort),
        "reddit": lambda: reddit.search(q, subreddit=subreddit, count=per_source, sort=sort),
        "ph": lambda: producthunt.search(q, count=per_source),
    }
    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = {name: pool.submit(fn) for name, fn in tasks.items()}
        for name, fut in futs.items():
            try:
                rows, chan = fut.result()
                items.extend(rows)
                used_channels.append(chan)
            except Exception as exc:
                errors[name] = str(exc)

    if not items and errors:
        raise RuntimeError("All search sources failed: " + "; ".join(f"{k}: {v}" for k, v in errors.items()))

    return {
        "query": q,
        "source": "all",
        "channel": "+".join(used_channels),
        "items": items,
        "errors": errors,
    }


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


def cmd_read(target: str) -> dict[str, Any]:
    """Read a single post from HN, Reddit, or Product Hunt."""
    kind, sub, ident = _detect_target(target)
    if kind == "hn":
        post, chan = hn.read_item(ident, include_comments=False)
        return {"post": post, "channel": chan}
    if kind == "reddit":
        post, chan = reddit.read_post(ident, subreddit=sub, include_comments=False)
        return {"post": post, "channel": chan}
    post, chan = producthunt.read_post(ident)
    return {"post": post, "channel": chan}


def cmd_comments(target: str, *, count: int = 20, depth: int = 3) -> dict[str, Any]:
    """Read a post along with its comment tree (HN or Reddit)."""
    kind, sub, ident = _detect_target(target)
    if kind == "hn":
        post, chan = hn.read_item(ident, include_comments=True, comment_count=count, max_depth=depth)
        return {"post": post, "comments": post.get("comments", []), "channel": chan}
    if kind == "reddit":
        post, chan = reddit.read_post(ident, subreddit=sub, include_comments=True, comment_count=count, max_depth=depth)
        return {"post": post, "comments": post.get("comments", []), "channel": chan}
    raise ValueError("Comment trees are supported for Hacker News and Reddit URLs/IDs")


def cmd_sub(subreddit: str, *, sort: str = "hot", count: int = 15) -> dict[str, Any]:
    """List posts from a subreddit."""
    items, chan = reddit.fetch_subreddit(subreddit=subreddit, sort=sort, count=count)
    return {"subreddit": reddit.normalize_subreddit(subreddit), "sort": sort, "channel": chan, "items": items}


def cmd_subreddits(prefix: str, *, count: int = 10) -> dict[str, Any]:
    """Search subreddits by prefix."""
    items, chan = reddit.search_subreddits(prefix, count=count)
    return {"query": prefix, "channel": chan, "items": items}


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
        res = cmd_search(kw, source=source, count=count)
        if res.get("channel"):
            used_channels.add(res["channel"])
        items = res.get("items", [])
        hits = len(items)
        engagement = sum(int(i.get("score") or 0) + int(i.get("comments_count") or 0) for i in items)
        # Composite activity score so zero-score search fallbacks still count mentions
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

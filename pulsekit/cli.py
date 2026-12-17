"""Command-line interface for pulsekit."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from . import core
from .sanitize import wrap_untrusted


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _format_status(res: dict[str, Any]) -> str:
    lines = ["| Channel | Status | Latency | Detail |", "|---|---|---|---|"]
    for name, info in res["channels"].items():
        badge = "OK" if info["ok"] else ("SKIP" if str(info["detail"]).startswith("SKIP") else "DOWN")
        lines.append(f"| {name} | {badge} | {info['elapsed_ms']}ms | {info['detail']} |")
    s = res["summary"]
    lines.append(f"\nReady: {s['ok']}/{s['total']} channels available.")
    return "\n".join(lines)


def _format_items(items: list[dict[str, Any]], *, heading: str) -> str:
    if not items:
        return f"### {heading}\n\n_(no results)_"
    blocks = [f"### {heading} ({len(items)})"]
    for idx, it in enumerate(items, 1):
        src = it.get("source", "").upper()
        sub = f" r/{it['subreddit']}" if it.get("subreddit") else ""
        if it.get("cross_platform"):
            joined = " + ".join(s.upper() for s in (it.get("sources") or [src]))
            badge = f"[CROSS-PLATFORM: {joined}]"
        else:
            badge = f"[{src}{sub}]"
        meta_parts = [badge]
        if it.get("score"):
            meta_parts.append(f"{it['score']} pts")
        if it.get("comments_count"):
            meta_parts.append(f"{it['comments_count']} comments")
        if it.get("author"):
            meta_parts.append(f"by {it['author']}")
        if it.get("created_at"):
            meta_parts.append(it["created_at"][:10])
        lines = [
            f"{idx}. **{it.get('title', '(untitled)')}**",
            f"   {' · '.join(meta_parts)}",
            f"   URL: {it.get('discussion_url') or it.get('url', '')}",
        ]
        if it.get("url") and it.get("discussion_url") and it["url"] != it["discussion_url"]:
            lines.append(f"   Link: {it['url']}")
        for extra in it.get("also_on") or []:
            e_src = str(extra.get("source", "")).upper()
            e_sub = f" r/{extra['subreddit']}" if extra.get("subreddit") else ""
            lines.append(
                f"   Also on [{e_src}{e_sub}]: {extra.get('discussion_url', '')} ({extra.get('score', 0)} pts)"
            )
        if it.get("summary"):
            lines.append(f"   Summary: {it['summary']}")
        blocks.append("\n".join(lines))
    return wrap_untrusted("\n\n".join(blocks))


def _format_post(res: dict[str, Any], *, with_comments: bool = False) -> str:
    p = res["post"]
    parts = [
        f"### {p.get('title', '(untitled)')}",
        f"- Source: {p.get('source', '').upper()}"
        + (f" (r/{p['subreddit']})" if p.get("subreddit") else ""),
        f"- Author: {p.get('author') or 'unknown'} | Score: {p.get('score', 0)} | Comments: {p.get('comments_count', 0)}",
        f"- Discussion: {p.get('discussion_url', '')}",
    ]
    if p.get("url") and p.get("url") != p.get("discussion_url"):
        parts.append(f"- Link: {p['url']}")
    if p.get("body"):
        parts.append("\n" + p["body"])
    if with_comments:
        comments = res.get("comments") or []
        parts.append(f"\n#### Comments ({len(comments)})")
        if not comments:
            parts.append("_(no comments returned)_")
        for c in comments:
            indent = "  " * int(c.get("depth", 0))
            parts.append(f"{indent}- **{c.get('author', '[deleted]')}** ({c.get('score', 0)} pts): {c.get('text', '')}")
    links = res.get("links") or p.get("links") or []
    if links:
        parts.append(f"\n#### Links ({len(links)})")
        for lk in links:
            parts.append(f"- [{lk.get('kind', 'link')}] {lk.get('url', '')}")
    return wrap_untrusted("\n".join(parts))


def _format_user(res: dict[str, Any]) -> str:
    u = res["user"]
    parts = [
        f"### {u.get('source', '').upper()} User: {u.get('username', '')}",
        f"- Profile: {u.get('url', '')}",
        f"- Karma: {u.get('karma', 0)}" + (f" | Joined: {u['created_at'][:10]}" if u.get("created_at") else ""),
    ]
    if u.get("about"):
        parts.append(f"- About: {u['about']}")
    posts = u.get("posts") or []
    parts.append(f"\n#### Recent Posts ({len(posts)})")
    if not posts:
        parts.append("_(no recent posts found)_")
    for idx, p in enumerate(posts, 1):
        sub = f" [r/{p['subreddit']}]" if p.get("subreddit") else ""
        parts.append(
            f"{idx}. **{p.get('title', '(untitled)')}**{sub} ({p.get('score', 0)} pts, {p.get('comments_count', 0)} comments)\n"
            f"   {p.get('discussion_url') or p.get('url', '')}"
        )
    return wrap_untrusted("\n".join(parts))


def _format_batch(res: dict[str, Any]) -> str:
    s = res["summary"]
    blocks = [f"### Batch Read ({s['ok']}/{s['total']} ok, {s['failed']} failed)"]
    for idx, row in enumerate(res.get("results", []), 1):
        if not row.get("ok"):
            blocks.append(f"{idx}. **[FAILED]** `{row.get('target', '')}` — {row.get('error', '')}")
            continue
        p = row["post"]
        lines = [
            f"{idx}. **{p.get('title', '(untitled)')}** [{p.get('source', '').upper()}] ({p.get('score', 0)} pts)",
            f"   URL: {p.get('discussion_url') or p.get('url', '')}",
        ]
        if p.get("body"):
            snippet = p["body"][:260] + ("…" if len(p["body"]) > 260 else "")
            lines.append(f"   Body: {snippet}")
        if row.get("comments"):
            lines.append(f"   Top comments: {len(row['comments'])}")
        blocks.append("\n".join(lines))
    return wrap_untrusted("\n\n".join(blocks))


def _format_subreddits(res: dict[str, Any]) -> str:
    items = res.get("items", [])
    if not items:
        return "_(no matching subreddits)_"
    lines = [f"### Subreddits matching `{res['query']}`", ""]
    for it in items:
        desc = f" — {it['description']}" if it.get("description") else ""
        lines.append(f"- **r/{it['name']}** ({it.get('subscribers', 0):,} members){desc}\n  {it['url']}")
    return wrap_untrusted("\n".join(lines))


def _format_watch(res: dict[str, Any]) -> str:
    lines = [
        "| Keyword | Status | Hits | Engagement | vs Median |",
        "|---|---|---|---|---|",
    ]
    for it in res.get("items", []):
        ratio_str = f"{it['ratio']}x" if it["ratio"] is not None else "baseline"
        lines.append(
            f"| {it['keyword']} | {it['status']} | {it['hits']} | {it['engagement']} | {ratio_str} |"
        )
    lines.append(f"\nState saved: `{res['state_file']}`")
    return "\n".join(lines)


def _add_filter_flags(p: argparse.ArgumentParser, *, include_since_default: str | None = None) -> None:
    p.add_argument("--min-score", type=int, default=0, help="Filter out items below this score")
    p.add_argument("--since", default=include_since_default, help="Time window filter, e.g. 6h, 24h, 3d, 1w")
    p.add_argument("--include-removed", action="store_true", help="Keep [removed]/[deleted] Reddit submissions")
    p.add_argument("--no-cache", action="store_true", help="Bypass local SQLite TTL cache")
    p.add_argument("--json", action="store_true", help="Output strict JSON to stdout")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pulsekit",
        description="Free, login-free Reddit / Hacker News / Product Hunt radar for AI agents.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="Probe all channels concurrently")
    p_status.add_argument("--json", action="store_true", help="Output strict JSON to stdout")

    p_top = sub.add_parser("top", help="Fetch top/latest items from hn, reddit, ph, or all")
    p_top.add_argument("source", nargs="?", default="all", choices=["hn", "reddit", "ph", "all"])
    p_top.add_argument("--kind", default="front", choices=["front", "top", "new", "best", "ask", "show"])
    p_top.add_argument("--subreddit", default="LocalLLaMA", help="Subreddit when source is reddit/all")
    p_top.add_argument("--category", default=None, help="Product Hunt category slug")
    p_top.add_argument("--count", type=int, default=15)
    _add_filter_flags(p_top)

    p_digest = sub.add_parser("digest", help="Cross-platform daily brief highlighting multi-platform hot stories")
    p_digest.add_argument(
        "--subs",
        default="LocalLLaMA,programming",
        help="Comma-separated subreddits to include (default: LocalLLaMA,programming)",
    )
    p_digest.add_argument("--category", default=None, help="Product Hunt category slug")
    p_digest.add_argument("--count", type=int, default=15)
    _add_filter_flags(p_digest, include_since_default="24h")

    p_search = sub.add_parser("search", help="Search discussions across HN, Reddit, and Product Hunt")
    p_search.add_argument("query")
    p_search.add_argument("--source", default="all", choices=["hn", "reddit", "ph", "all"])
    p_search.add_argument("--subreddit", default=None, help="Restrict Reddit search to a subreddit")
    p_search.add_argument("--sort", default="relevance", choices=["relevance", "date"])
    p_search.add_argument("--count", type=int, default=10)
    _add_filter_flags(p_search)

    p_read = sub.add_parser("read", help="Read a post by HN/Reddit/PH URL or ID")
    p_read.add_argument("target")
    p_read.add_argument("--no-cache", action="store_true")
    p_read.add_argument("--json", action="store_true")

    p_comments = sub.add_parser("comments", help="Read a post and its comment tree (HN/Reddit)")
    p_comments.add_argument("target")
    p_comments.add_argument("--count", type=int, default=20)
    p_comments.add_argument("--depth", type=int, default=3)
    p_comments.add_argument("--no-cache", action="store_true")
    p_comments.add_argument("--json", action="store_true")

    p_sub = sub.add_parser("sub", help="List posts in a subreddit")
    p_sub.add_argument("subreddit")
    p_sub.add_argument("--sort", default="hot", choices=["hot", "new", "top", "rising"])
    p_sub.add_argument("--count", type=int, default=15)
    _add_filter_flags(p_sub)

    p_subs = sub.add_parser("subreddits", help="Find subreddits by prefix")
    p_subs.add_argument("prefix")
    p_subs.add_argument("--count", type=int, default=10)
    p_subs.add_argument("--no-cache", action="store_true")
    p_subs.add_argument("--json", action="store_true")

    p_user = sub.add_parser("user", help="Inspect a Hacker News or Reddit user (e.g. hn:pg, u/name)")
    p_user.add_argument("target")
    p_user.add_argument("--source", default="auto", choices=["auto", "hn", "reddit"])
    p_user.add_argument("--count", type=int, default=10)
    p_user.add_argument("--include-removed", action="store_true")
    p_user.add_argument("--no-cache", action="store_true")
    p_user.add_argument("--json", action="store_true")

    p_batch = sub.add_parser("batch", help="Read multiple URLs/IDs from a file or stdin ('-')")
    p_batch.add_argument("input", help="Path to newline-delimited URLs/IDs file, or '-' for stdin")
    p_batch.add_argument("--delay", type=float, default=0.5, help="Delay in seconds between items (default: 0.5)")
    p_batch.add_argument("--comments", action="store_true", help="Also fetch top comments for each post")
    p_batch.add_argument("--count", type=int, default=5, help="Comments per post when --comments is set")
    p_batch.add_argument("--depth", type=int, default=2)
    p_batch.add_argument("--no-cache", action="store_true")
    p_batch.add_argument("--json", action="store_true")

    p_watch = sub.add_parser("watch", help="Track keyword mention velocity over time")
    p_watch.add_argument("keywords", nargs="+")
    p_watch.add_argument("--source", default="all", choices=["hn", "reddit", "ph", "all"])
    p_watch.add_argument("--count", type=int, default=10)
    p_watch.add_argument("--state", default=None, help="Custom state JSON path")
    p_watch.add_argument("--json", action="store_true")

    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    t0 = time.monotonic()
    use_cache = not getattr(args, "no_cache", False)

    try:
        if args.command == "status":
            res = core.cmd_status()
            rendered = _format_status(res)
        elif args.command == "top":
            res = core.cmd_top(
                args.source,
                kind=args.kind,
                subreddit=args.subreddit,
                category=args.category,
                count=args.count,
                min_score=args.min_score,
                since=args.since,
                include_removed=args.include_removed,
                use_cache=use_cache,
            )
            rendered = _format_items(res["items"], heading=f"Top ({res['source']})")
        elif args.command == "digest":
            subs = [s.strip() for s in args.subs.split(",") if s.strip()]
            res = core.cmd_digest(
                subs,
                category=args.category,
                count=args.count,
                since=args.since,
                min_score=args.min_score,
                include_removed=args.include_removed,
                use_cache=use_cache,
            )
            cross = res.get("cross_platform_count", 0)
            hdr = f"Daily Digest ({cross} cross-platform)" if cross else "Daily Digest"
            rendered = _format_items(res["items"], heading=hdr)
        elif args.command == "search":
            res = core.cmd_search(
                args.query,
                source=args.source,
                subreddit=args.subreddit,
                sort=args.sort,
                count=args.count,
                min_score=args.min_score,
                since=args.since,
                include_removed=args.include_removed,
                use_cache=use_cache,
            )
            rendered = _format_items(res["items"], heading=f"Search: {args.query}")
        elif args.command == "read":
            res = core.cmd_read(args.target, use_cache=use_cache)
            rendered = _format_post(res, with_comments=False)
        elif args.command == "comments":
            res = core.cmd_comments(args.target, count=args.count, depth=args.depth, use_cache=use_cache)
            rendered = _format_post(res, with_comments=True)
        elif args.command == "sub":
            res = core.cmd_sub(
                args.subreddit,
                sort=args.sort,
                count=args.count,
                min_score=args.min_score,
                since=args.since,
                include_removed=args.include_removed,
                use_cache=use_cache,
            )
            rendered = _format_items(res["items"], heading=f"r/{res['subreddit']} ({res['sort']})")
        elif args.command == "subreddits":
            res = core.cmd_subreddits(args.prefix, count=args.count, use_cache=use_cache)
            rendered = _format_subreddits(res)
        elif args.command == "user":
            res = core.cmd_user(
                args.target,
                source=args.source,
                count=args.count,
                include_removed=args.include_removed,
                use_cache=use_cache,
            )
            rendered = _format_user(res)
        elif args.command == "batch":
            if args.input == "-":
                lines = sys.stdin.read().splitlines()
            else:
                lines = Path(args.input).read_text(encoding="utf-8").splitlines()
            res = core.cmd_batch(
                lines,
                delay=args.delay,
                include_comments=args.comments,
                comment_count=args.count,
                depth=args.depth,
                use_cache=use_cache,
            )
            rendered = _format_batch(res)
        elif args.command == "watch":
            res = core.cmd_watch(
                args.keywords,
                source=args.source,
                count=args.count,
                state_path=args.state,
            )
            rendered = _format_watch(res)
        else:
            parser.error(f"Unknown command: {args.command}")
            return 2
    except Exception as exc:
        elapsed = round(time.monotonic() - t0, 2)
        if getattr(args, "json", False):
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            print(f"[pulsekit] channel=error elapsed={elapsed}s", file=sys.stderr)
        else:
            print(f"Error: {exc}", file=sys.stderr)
            print(f"[pulsekit] channel=error elapsed={elapsed}s", file=sys.stderr)
        return 1

    elapsed = round(time.monotonic() - t0, 2)
    channel = res.get("channel", "unknown")
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        print(f"[pulsekit] channel={channel} elapsed={elapsed}s", file=sys.stderr)
    else:
        print(rendered)
        if res.get("errors"):
            errs = "; ".join(f"{k}: {v}" for k, v in res["errors"].items())
            print(f"\nPartial source warnings: {errs}", file=sys.stderr)
        print(f"\n[pulsekit] channel={channel} elapsed={elapsed}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

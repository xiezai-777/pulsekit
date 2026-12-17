"""Command-line interface for pulsekit."""

from __future__ import annotations

import argparse
import json
import sys
import time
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
        meta_parts = [f"[{src}{sub}]"]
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
    return wrap_untrusted("\n".join(parts))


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
    p_top.add_argument("--json", action="store_true")

    p_search = sub.add_parser("search", help="Search discussions across HN, Reddit, and Product Hunt")
    p_search.add_argument("query")
    p_search.add_argument("--source", default="all", choices=["hn", "reddit", "ph", "all"])
    p_search.add_argument("--subreddit", default=None, help="Restrict Reddit search to a subreddit")
    p_search.add_argument("--sort", default="relevance", choices=["relevance", "date"])
    p_search.add_argument("--count", type=int, default=10)
    p_search.add_argument("--json", action="store_true")

    p_read = sub.add_parser("read", help="Read a post by HN/Reddit/PH URL or ID")
    p_read.add_argument("target")
    p_read.add_argument("--json", action="store_true")

    p_comments = sub.add_parser("comments", help="Read a post and its comment tree (HN/Reddit)")
    p_comments.add_argument("target")
    p_comments.add_argument("--count", type=int, default=20)
    p_comments.add_argument("--depth", type=int, default=3)
    p_comments.add_argument("--json", action="store_true")

    p_sub = sub.add_parser("sub", help="List posts in a subreddit")
    p_sub.add_argument("subreddit")
    p_sub.add_argument("--sort", default="hot", choices=["hot", "new", "top", "rising"])
    p_sub.add_argument("--count", type=int, default=15)
    p_sub.add_argument("--json", action="store_true")

    p_subs = sub.add_parser("subreddits", help="Find subreddits by prefix")
    p_subs.add_argument("prefix")
    p_subs.add_argument("--count", type=int, default=10)
    p_subs.add_argument("--json", action="store_true")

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
            )
            rendered = _format_items(res["items"], heading=f"Top ({res['source']})")
        elif args.command == "search":
            res = core.cmd_search(
                args.query,
                source=args.source,
                subreddit=args.subreddit,
                sort=args.sort,
                count=args.count,
            )
            rendered = _format_items(res["items"], heading=f"Search: {args.query}")
        elif args.command == "read":
            res = core.cmd_read(args.target)
            rendered = _format_post(res, with_comments=False)
        elif args.command == "comments":
            res = core.cmd_comments(args.target, count=args.count, depth=args.depth)
            rendered = _format_post(res, with_comments=True)
        elif args.command == "sub":
            res = core.cmd_sub(args.subreddit, sort=args.sort, count=args.count)
            rendered = _format_items(res["items"], heading=f"r/{res['subreddit']} ({res['sort']})")
        elif args.command == "subreddits":
            res = core.cmd_subreddits(args.prefix, count=args.count)
            rendered = _format_subreddits(res)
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

#!/usr/bin/env python3
"""Zero-dependency stdio MCP server exposing pulsekit tools."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pulsekit import __version__, core  # noqa: E402

MAX_OUTPUT_CHARS = 100_000
PROTOCOL_VERSION = "2025-03-26"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "pulse_status",
        "description": "Probe all Reddit, Hacker News, Product Hunt, and search fallback channels concurrently.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "pulse_top",
        "description": "Fetch top or latest posts from Hacker News, Reddit, Product Hunt, or all three.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source": {"type": "string", "enum": ["hn", "reddit", "ph", "all"], "default": "all"},
                "kind": {"type": "string", "enum": ["front", "top", "new", "best", "ask", "show"], "default": "front"},
                "subreddit": {"type": "string", "default": "LocalLLaMA"},
                "category": {"type": "string", "description": "Product Hunt category slug"},
                "count": {"type": "integer", "minimum": 1, "maximum": 50, "default": 15},
                "min_score": {"type": "integer", "minimum": 0, "default": 0},
                "since": {"type": "string", "description": "Time window filter, e.g. 6h, 24h, 3d"},
                "include_removed": {"type": "boolean", "default": False},
                "no_cache": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "pulse_digest",
        "description": "Generate a cross-platform daily brief across HN, Reddit, and Product Hunt with multi-platform resonance detection.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "subreddits": {"type": "array", "items": {"type": "string"}, "default": ["LocalLLaMA", "programming"]},
                "category": {"type": "string"},
                "count": {"type": "integer", "minimum": 1, "maximum": 50, "default": 15},
                "since": {"type": "string", "default": "24h"},
                "min_score": {"type": "integer", "minimum": 0, "default": 0},
                "include_removed": {"type": "boolean", "default": False},
                "no_cache": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "pulse_search",
        "description": "Search discussions across Hacker News, Reddit, and Product Hunt without API keys.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "source": {"type": "string", "enum": ["hn", "reddit", "ph", "all"], "default": "all"},
                "subreddit": {"type": "string"},
                "sort": {"type": "string", "enum": ["relevance", "date"], "default": "relevance"},
                "count": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
                "min_score": {"type": "integer", "minimum": 0, "default": 0},
                "since": {"type": "string"},
                "include_removed": {"type": "boolean", "default": False},
                "no_cache": {"type": "boolean", "default": False},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "pulse_read",
        "description": "Read a post from Hacker News (ID or URL), Reddit (URL or t3_id), or Product Hunt (URL).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string"},
                "no_cache": {"type": "boolean", "default": False},
            },
            "required": ["target"],
            "additionalProperties": False,
        },
    },
    {
        "name": "pulse_comments",
        "description": "Read a Hacker News or Reddit post along with its nested comment tree.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string"},
                "count": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
                "depth": {"type": "integer", "minimum": 0, "maximum": 6, "default": 3},
                "no_cache": {"type": "boolean", "default": False},
            },
            "required": ["target"],
            "additionalProperties": False,
        },
    },
    {
        "name": "pulse_sub",
        "description": "List hot, new, top, or rising posts in a specific subreddit.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "subreddit": {"type": "string"},
                "sort": {"type": "string", "enum": ["hot", "new", "top", "rising"], "default": "hot"},
                "count": {"type": "integer", "minimum": 1, "maximum": 50, "default": 15},
                "min_score": {"type": "integer", "minimum": 0, "default": 0},
                "since": {"type": "string"},
                "include_removed": {"type": "boolean", "default": False},
                "no_cache": {"type": "boolean", "default": False},
            },
            "required": ["subreddit"],
            "additionalProperties": False,
        },
    },
    {
        "name": "pulse_subreddits",
        "description": "Search Reddit communities (subreddits) by name prefix.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prefix": {"type": "string"},
                "count": {"type": "integer", "minimum": 1, "maximum": 30, "default": 10},
                "no_cache": {"type": "boolean", "default": False},
            },
            "required": ["prefix"],
            "additionalProperties": False,
        },
    },
    {
        "name": "pulse_user",
        "description": "Inspect a Hacker News or Reddit user's profile and recent submissions (e.g. hn:pg, u/username).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string"},
                "source": {"type": "string", "enum": ["auto", "hn", "reddit"], "default": "auto"},
                "count": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
                "include_removed": {"type": "boolean", "default": False},
                "no_cache": {"type": "boolean", "default": False},
            },
            "required": ["target"],
            "additionalProperties": False,
        },
    },
    {
        "name": "pulse_batch",
        "description": "Read multiple HN, Reddit, or Product Hunt URLs/IDs sequentially with rate pacing and error isolation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "targets": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 50},
                "delay": {"type": "number", "minimum": 0, "maximum": 10, "default": 0.5},
                "include_comments": {"type": "boolean", "default": False},
                "comment_count": {"type": "integer", "minimum": 1, "maximum": 30, "default": 5},
                "depth": {"type": "integer", "minimum": 0, "maximum": 4, "default": 2},
                "no_cache": {"type": "boolean", "default": False},
            },
            "required": ["targets"],
            "additionalProperties": False,
        },
    },
    {
        "name": "pulse_watch",
        "description": "Track keyword mention velocity across HN, Reddit, and Product Hunt against a local median baseline.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "keywords": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                "source": {"type": "string", "enum": ["hn", "reddit", "ph", "all"], "default": "all"},
                "count": {"type": "integer", "minimum": 1, "maximum": 30, "default": 10},
            },
            "required": ["keywords"],
            "additionalProperties": False,
        },
    },
]


def _dispatch_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    use_cache = not bool(args.get("no_cache", False))
    if name == "pulse_status":
        return core.cmd_status()
    if name == "pulse_top":
        return core.cmd_top(
            source=args.get("source", "all"),
            kind=args.get("kind", "front"),
            subreddit=args.get("subreddit", "LocalLLaMA"),
            category=args.get("category"),
            count=int(args.get("count", 15)),
            min_score=int(args.get("min_score", 0)),
            since=args.get("since"),
            include_removed=bool(args.get("include_removed", False)),
            use_cache=use_cache,
        )
    if name == "pulse_digest":
        return core.cmd_digest(
            subreddits=args.get("subreddits"),
            category=args.get("category"),
            count=int(args.get("count", 15)),
            since=args.get("since", "24h"),
            min_score=int(args.get("min_score", 0)),
            include_removed=bool(args.get("include_removed", False)),
            use_cache=use_cache,
        )
    if name == "pulse_search":
        return core.cmd_search(
            query=args["query"],
            source=args.get("source", "all"),
            subreddit=args.get("subreddit"),
            sort=args.get("sort", "relevance"),
            count=int(args.get("count", 10)),
            min_score=int(args.get("min_score", 0)),
            since=args.get("since"),
            include_removed=bool(args.get("include_removed", False)),
            use_cache=use_cache,
        )
    if name == "pulse_read":
        return core.cmd_read(args["target"], use_cache=use_cache)
    if name == "pulse_comments":
        return core.cmd_comments(
            args["target"],
            count=int(args.get("count", 20)),
            depth=int(args.get("depth", 3)),
            use_cache=use_cache,
        )
    if name == "pulse_sub":
        return core.cmd_sub(
            args["subreddit"],
            sort=args.get("sort", "hot"),
            count=int(args.get("count", 15)),
            min_score=int(args.get("min_score", 0)),
            since=args.get("since"),
            include_removed=bool(args.get("include_removed", False)),
            use_cache=use_cache,
        )
    if name == "pulse_subreddits":
        return core.cmd_subreddits(args["prefix"], count=int(args.get("count", 10)), use_cache=use_cache)
    if name == "pulse_user":
        return core.cmd_user(
            args["target"],
            source=args.get("source", "auto"),
            count=int(args.get("count", 10)),
            include_removed=bool(args.get("include_removed", False)),
            use_cache=use_cache,
        )
    if name == "pulse_batch":
        return core.cmd_batch(
            list(args["targets"]),
            delay=float(args.get("delay", 0.5)),
            include_comments=bool(args.get("include_comments", False)),
            comment_count=int(args.get("comment_count", 5)),
            depth=int(args.get("depth", 2)),
            use_cache=use_cache,
        )
    if name == "pulse_watch":
        return core.cmd_watch(
            list(args["keywords"]),
            source=args.get("source", "all"),
            count=int(args.get("count", 10)),
        )
    raise ValueError(f"Unknown tool: {name}")


def handle_message(msg: dict[str, Any]) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 request and return a response dict (or None for notifications)."""
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "notifications/initialized":
        return None
    if msg_id is None:
        return None

    if method == "initialize":
        client_proto = params.get("protocolVersion") or PROTOCOL_VERSION
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": client_proto,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "pulsekit", "version": __version__},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        tool_name = str(params.get("name", ""))
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "isError": True,
                    "content": [{"type": "text", "text": "Invalid arguments object"}],
                },
            }
        try:
            data = _dispatch_tool(tool_name, arguments)
            text = json.dumps(data, ensure_ascii=False, indent=2)
            if len(text) > MAX_OUTPUT_CHARS:
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "isError": True,
                        "content": [
                            {
                                "type": "text",
                                "text": f"Output exceeded {MAX_OUTPUT_CHARS} characters; reduce count and retry.",
                            }
                        ],
                    },
                }
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "isError": False,
                    "content": [{"type": "text", "text": text}],
                    "structuredContent": data,
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "isError": True,
                    "content": [{"type": "text", "text": f"Error: {exc}"}],
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def _read_messages() -> Any:
    """Read newline-delimited JSON or Content-Length framed JSON-RPC messages from stdin."""
    buf = sys.stdin.buffer
    while True:
        line = buf.readline()
        if not line:
            break
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.lower().startswith(b"content-length:"):
            length = int(stripped.split(b":", 1)[1].strip())
            while True:
                hdr = buf.readline()
                if not hdr or hdr in (b"\r\n", b"\n"):
                    break
            body = buf.read(length)
            if body:
                yield json.loads(body.decode("utf-8"))
        else:
            yield json.loads(stripped.decode("utf-8"))


def main() -> int:
    for msg in _read_messages():
        if not isinstance(msg, dict):
            continue
        resp = handle_message(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

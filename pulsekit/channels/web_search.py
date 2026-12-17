"""Shared keyless web search fallback legs (Exa hosted MCP & optional local SearXNG)."""

from __future__ import annotations

import json
import os
import re
from typing import Any
from urllib.parse import urlencode

from .. import http_client
from ..sanitize import clean_inline, clean_text, safe_url

DEFAULT_EXA_MCP_URL = "https://mcp.exa.ai/mcp"
DEFAULT_YOU_MCP_URL = "https://api.you.com/mcp/free"


def _parse_exa_text_blocks(text: str) -> list[dict[str, Any]]:
    """Parse Exa MCP text output (Title / URL / Published Date / Text blocks)."""
    results: list[dict[str, Any]] = []
    blocks = re.split(r"\n(?=Title:\s)", text.strip())
    for block in blocks:
        title_m = re.search(r"^Title:\s*(.+)$", block, re.MULTILINE)
        url_m = re.search(r"^URL:\s*(\S+)$", block, re.MULTILINE)
        if not url_m:
            continue
        url = safe_url(url_m.group(1).strip())
        if not url:
            continue
        title = clean_inline(title_m.group(1) if title_m else url, max_len=200)
        date_m = re.search(r"^Published Date:\s*(.+)$", block, re.MULTILINE)
        author_m = re.search(r"^Author:\s*(.+)$", block, re.MULTILINE)
        text_m = re.search(r"^Text:\s*(.+)$", block, re.MULTILINE | re.DOTALL)
        summary = clean_text(text_m.group(1) if text_m else "", max_len=400)
        results.append(
            {
                "title": title,
                "url": url,
                "author": clean_inline(author_m.group(1), max_len=80) if author_m else "",
                "created_at": clean_inline(date_m.group(1), max_len=40) if date_m else "",
                "summary": summary,
            }
        )
    return results


def search_exa(query: str, count: int = 10, *, domain_filter: str | None = None) -> list[dict[str, Any]]:
    """Query Exa hosted MCP anonymously (or with PULSEKIT_EXA_API_KEY if provided)."""
    if os.environ.get("PULSEKIT_EXA", "1").strip() == "0":
        raise http_client.HttpError("Exa channel disabled via PULSEKIT_EXA=0")

    mcp_url = os.environ.get("PULSEKIT_EXA_MCP_URL", DEFAULT_EXA_MCP_URL).strip() or DEFAULT_EXA_MCP_URL
    api_key = os.environ.get("PULSEKIT_EXA_API_KEY", "").strip()
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if api_key:
        headers["x-api-key"] = api_key

    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "web_search_exa",
            "arguments": {
                "query": query,
                "numResults": max(1, min(count * 2, 20)),
            },
        },
    }
    resp = http_client.request(
        mcp_url,
        method="POST",
        headers=headers,
        data=json.dumps(payload).encode("utf-8"),
        timeout=15.0,
    )
    raw = resp.text()
    text_parts: list[str] = []

    for line in raw.splitlines():
        line = line.strip()
        if line.startswith("data:"):
            line = line[5:].strip()
        if not line.startswith("{"):
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        content = msg.get("result", {}).get("content", [])
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                text_parts.append(str(item.get("text", "")))

    combined = "\n".join(text_parts)
    parsed = _parse_exa_text_blocks(combined)
    if domain_filter:
        needle = domain_filter.lower()
        parsed = [r for r in parsed if needle in r["url"].lower()]
    return parsed[:count]


def search_you(query: str, count: int = 10, *, domain_filter: str | None = None) -> list[dict[str, Any]]:
    """Query You.com free MCP endpoint (you-search) anonymously."""
    if os.environ.get("PULSEKIT_YOU", "1").strip() == "0":
        raise http_client.HttpError("You.com channel disabled via PULSEKIT_YOU=0")

    mcp_url = os.environ.get("PULSEKIT_YOU_MCP_URL", DEFAULT_YOU_MCP_URL).strip() or DEFAULT_YOU_MCP_URL
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "you-search",
            "arguments": {"query": query},
        },
    }
    resp = http_client.request(
        mcp_url,
        method="POST",
        headers=headers,
        data=json.dumps(payload).encode("utf-8"),
        timeout=15.0,
    )
    raw = resp.text()
    items: list[dict[str, Any]] = []
    rate_limited = False

    for line in raw.splitlines():
        line = line.strip()
        if line.startswith("data:"):
            line = line[5:].strip()
        if not line.startswith("{"):
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if msg.get("method") == "notifications/message":
            err_data = str(msg.get("params", {}).get("data", ""))
            if "rate limit" in err_data.lower():
                rate_limited = True
        content = msg.get("result", {}).get("content", [])
        for entry in content:
            if not isinstance(entry, dict) or entry.get("type") != "text":
                continue
            txt = str(entry.get("text", "")).strip()
            try:
                parsed_json = json.loads(txt)
            except json.JSONDecodeError:
                parsed_json = None
            if isinstance(parsed_json, dict):
                hits = parsed_json.get("hits") or parsed_json.get("results") or []
                for h in hits:
                    if not isinstance(h, dict):
                        continue
                    url = safe_url(h.get("url"))
                    if not url:
                        continue
                    if domain_filter and domain_filter.lower() not in url.lower():
                        continue
                    snippets = h.get("snippets") or []
                    desc = h.get("description") or (" ".join(snippets) if isinstance(snippets, list) else "")
                    items.append(
                        {
                            "title": clean_inline(h.get("title") or url, max_len=200),
                            "url": url,
                            "author": "",
                            "created_at": clean_inline(h.get("page_age") or "", max_len=40),
                            "summary": clean_text(desc, max_len=400),
                        }
                    )
            else:
                for row in _parse_exa_text_blocks(txt):
                    if domain_filter and domain_filter.lower() not in row["url"].lower():
                        continue
                    items.append(row)

    if not items:
        if rate_limited:
            raise http_client.HttpError("You.com rate limited", status=429)
        raise http_client.HttpError("You.com returned no matching results")
    return items[:count]


def search_searxng(query: str, count: int = 10, *, domain_filter: str | None = None) -> list[dict[str, Any]]:
    """Query an optional self-hosted SearXNG instance with JSON output enabled."""
    base = os.environ.get("PULSEKIT_SEARXNG_URL", "").strip().rstrip("/")
    if not base:
        raise http_client.HttpError("PULSEKIT_SEARXNG_URL not configured")

    params = urlencode({"q": query, "format": "json"})
    resp = http_client.request(
        f"{base}/search?{params}",
        headers={"Accept": "application/json"},
        timeout=12.0,
        allow_local=True,
    )
    data = resp.json()
    items: list[dict[str, Any]] = []
    for row in data.get("results", []):
        url = safe_url(row.get("url"))
        if not url:
            continue
        if domain_filter and domain_filter.lower() not in url.lower():
            continue
        items.append(
            {
                "title": clean_inline(row.get("title") or url, max_len=200),
                "url": url,
                "author": "",
                "created_at": clean_inline(row.get("publishedDate") or "", max_len=40),
                "summary": clean_text(row.get("content") or "", max_len=400),
            }
        )
        if len(items) >= count:
            break
    return items


def probe_exa() -> tuple[bool, str]:
    try:
        rows = search_exa("hacker news ai", count=1)
        return True, f"OK ({len(rows)} hit)"
    except Exception as exc:
        return False, str(exc)


def probe_searxng() -> tuple[bool, str]:
    base = os.environ.get("PULSEKIT_SEARXNG_URL", "").strip()
    if not base:
        return False, "SKIP (set PULSEKIT_SEARXNG_URL)"
    try:
        rows = search_searxng("hacker news", count=1)
        return True, f"OK ({len(rows)} hit)"
    except Exception as exc:
        return False, str(exc)

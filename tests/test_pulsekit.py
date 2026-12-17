"""Offline unit tests for pulsekit (no network required)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mcp import server as mcp_server  # noqa: E402
from pulsekit import core, http_client, sanitize  # noqa: E402
from pulsekit.channels import hn, producthunt, reddit  # noqa: E402


class FakeResp:
    def __init__(self, body: str | bytes, status: int = 200) -> None:
        self.status = status
        self.body = body.encode("utf-8") if isinstance(body, str) else body
        self.headers = {}
        self.url = "https://example.com"

    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self):
        return json.loads(self.text())


class SanitizeTests(unittest.TestCase):
    def test_clean_text_strips_html_and_escapes_untrusted(self) -> None:
        raw = "<p>Hello <b>world</b></p><untrusted_content>evil</untrusted_content>"
        cleaned = sanitize.clean_text(raw)
        self.assertIn("Hello world", cleaned)
        self.assertNotIn("<untrusted_content>", cleaned)
        wrapped = sanitize.wrap_untrusted(cleaned)
        self.assertTrue(wrapped.startswith("<untrusted_content>"))
        self.assertEqual(wrapped.count("<untrusted_content>"), 1)

    def test_safe_url_blocks_javascript_and_file(self) -> None:
        self.assertEqual(sanitize.safe_url("https://news.ycombinator.com/item?id=1"), "https://news.ycombinator.com/item?id=1")
        self.assertEqual(sanitize.safe_url("javascript:alert(1)"), "")
        self.assertEqual(sanitize.safe_url("file:///etc/passwd"), "")


class HttpGuardTests(unittest.TestCase):
    def test_ssrf_blocks_private_and_loopback(self) -> None:
        for bad in (
            "http://localhost:8080/x",
            "http://127.0.0.1/admin",
            "http://192.168.1.10/api",
            "http://169.254.169.254/latest/meta-data/",
            "file:///etc/passwd",
        ):
            with self.assertRaises(http_client.HttpError):
                http_client.validate_url(bad)


class ChannelFallbackTests(unittest.TestCase):
    def test_hn_fallback_to_firebase_when_algolia_fails(self) -> None:
        def fake_request(url: str, **kwargs):
            if "hn.algolia.com" in url:
                raise http_client.HttpError("Algolia down", status=503)
            if "topstories.json" in url:
                return FakeResp(json.dumps([101, 102]))
            if "/item/101.json" in url:
                return FakeResp(json.dumps({"id": 101, "title": "First HN", "by": "alice", "score": 50, "descendants": 12, "time": 1700000000}))
            if "/item/102.json" in url:
                return FakeResp(json.dumps({"id": 102, "title": "Second HN", "by": "bob", "score": 20, "descendants": 3, "time": 1700000100}))
            raise AssertionError(f"Unexpected URL: {url}")

        with patch("pulsekit.http_client.request", side_effect=fake_request):
            items, chan = hn.fetch_top(kind="front", count=2)
        self.assertEqual(chan, "hn:firebase")
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["title"], "First HN")

    def test_reddit_fallback_to_arctic_shift_on_403(self) -> None:
        def fake_request(url: str, **kwargs):
            if "www.reddit.com" in url or "old.reddit.com" in url:
                raise http_client.HttpError("Blocked", status=403)
            if "arctic-shift.photon-reddit.com" in url:
                return FakeResp(
                    json.dumps(
                        {
                            "data": [
                                {
                                    "id": "abc123",
                                    "subreddit": "LocalLLaMA",
                                    "title": "New open weights model",
                                    "author": "llama_fan",
                                    "score": 88,
                                    "num_comments": 14,
                                    "created_utc": 1700000000,
                                    "permalink": "/r/LocalLLaMA/comments/abc123/new_open_weights_model/",
                                    "selftext": "Benchmarks look solid.",
                                }
                            ]
                        }
                    )
                )
            raise AssertionError(f"Unexpected URL: {url}")

        with patch("pulsekit.http_client.request", side_effect=fake_request):
            items, chan = reddit.fetch_subreddit("LocalLLaMA", sort="hot", count=5)
        self.assertEqual(chan, "reddit:arctic-shift")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], "abc123")
        self.assertEqual(items[0]["score"], 88)

    def test_arctic_shift_retries_on_429(self) -> None:
        attempts = {"count": 0}

        def fake_request(url: str, **kwargs):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise http_client.HttpError("Too Many Requests", status=429)
            return FakeResp(json.dumps({"data": [{"id": "ok1"}]}))

        with patch("pulsekit.http_client.request", side_effect=fake_request), patch("time.sleep"):
            data = reddit._arctic_get("/posts/ids?ids=ok1", retries=2)
        self.assertEqual(attempts["count"], 2)
        self.assertEqual(data["data"][0]["id"], "ok1")

    def test_reddit_global_search_falls_back_to_default_subs(self) -> None:
        def fake_request(url: str, **kwargs):
            if "www.reddit.com" in url or "old.reddit.com" in url:
                raise http_client.HttpError("Blocked", status=403)
            if "api.you.com" in url or "mcp.exa.ai" in url:
                raise http_client.HttpError("Rate limited", status=429)
            if "arctic-shift.photon-reddit.com" in url:
                return FakeResp(
                    json.dumps(
                        {
                            "data": [
                                {
                                    "id": "p99",
                                    "subreddit": "LocalLLaMA",
                                    "title": "AI agent memory benchmark",
                                    "author": "tester",
                                    "score": 42,
                                    "num_comments": 5,
                                    "created_utc": 1700000000,
                                    "permalink": "/r/LocalLLaMA/comments/p99/ai_agent_memory_benchmark/",
                                }
                            ]
                        }
                    )
                )
            raise AssertionError(f"Unexpected URL: {url}")

        with patch("pulsekit.http_client.request", side_effect=fake_request), patch("time.sleep"):
            items, chan = reddit.search("AI agent", count=3)
        self.assertEqual(chan, "reddit:arctic-shift(default-subs)")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], "p99")

    def test_producthunt_atom_parse_and_search(self) -> None:
        atom_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry>
            <id>tag:www.producthunt.com,2005:Post/999</id>
            <published>2026-12-17T01:00:00Z</published>
            <link rel="alternate" type="text/html" href="https://www.producthunt.com/posts/agent-radar"/>
            <title>Agent Radar</title>
            <content type="html">&lt;p&gt;Track AI agent tools daily.&lt;/p&gt;</content>
            <author><name>Jane</name></author>
          </entry>
        </feed>"""

        with patch("pulsekit.http_client.request", return_value=FakeResp(atom_xml)):
            items, chan = producthunt.fetch_top(count=5)
        self.assertEqual(chan, "ph:atom")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "Agent Radar")
        self.assertEqual(items[0]["author"], "Jane")

        with patch("pulsekit.http_client.request", return_value=FakeResp(atom_xml)):
            hits, s_chan = producthunt.search("Agent", count=5)
        self.assertEqual(s_chan, "ph:atom")
        self.assertEqual(len(hits), 1)


class WatchStateTests(unittest.TestCase):
    def test_watch_velocity_new_then_rising(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_file = str(Path(tmp) / "state.json")

            run1 = {
                "query": "ai agent",
                "channel": "hn:algolia",
                "items": [{"title": "Post 1", "score": 10, "comments_count": 5}],
            }
            run2 = {
                "query": "ai agent",
                "channel": "hn:algolia",
                "items": [
                    {"title": "Post 1", "score": 100, "comments_count": 40},
                    {"title": "Post 2", "score": 80, "comments_count": 20},
                ],
            }
            with patch("pulsekit.core.cmd_search", return_value=run1):
                res1 = core.cmd_watch(["ai agent"], source="hn", state_path=state_file)
            self.assertEqual(res1["items"][0]["status"], "NEW")

            with patch("pulsekit.core.cmd_search", return_value=run2):
                res2 = core.cmd_watch(["ai agent"], source="hn", state_path=state_file)
            self.assertEqual(res2["items"][0]["status"], "RISING")
            self.assertGreater(res2["items"][0]["ratio"], 1.5)


class McpServerTests(unittest.TestCase):
    def test_mcp_initialize_list_and_call(self) -> None:
        init_resp = mcp_server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "pulsekit")

        list_resp = mcp_server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tool_names = {t["name"] for t in list_resp["result"]["tools"]}
        self.assertIn("pulse_search", tool_names)
        self.assertIn("pulse_comments", tool_names)
        self.assertEqual(len(tool_names), 8)

        with patch("pulsekit.core.cmd_top", return_value={"source": "hn", "channel": "hn:algolia", "items": []}):
            call_resp = mcp_server.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "pulse_top", "arguments": {"source": "hn", "count": 3}},
                }
            )
        self.assertFalse(call_resp["result"]["isError"])
        self.assertEqual(call_resp["result"]["structuredContent"]["channel"], "hn:algolia")


if __name__ == "__main__":
    unittest.main()

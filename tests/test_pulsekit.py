"""Offline unit tests for pulsekit (no network required)."""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mcp import server as mcp_server  # noqa: E402
from pulsekit import cache, core, http_client, sanitize  # noqa: E402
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
        self.assertIn("pulse_digest", tool_names)
        self.assertIn("pulse_user", tool_names)
        self.assertIn("pulse_batch", tool_names)
        self.assertEqual(len(tool_names), 11)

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


class V02FeatureTests(unittest.TestCase):
    def test_removed_reddit_posts_filtered_by_default(self) -> None:
        payload = {
            "data": [
                {
                    "id": "r1",
                    "subreddit": "LocalLLaMA",
                    "title": "Removed post",
                    "author": "user1",
                    "score": 10,
                    "num_comments": 1,
                    "created_utc": 1700000000,
                    "selftext": "[removed]",
                },
                {
                    "id": "r2",
                    "subreddit": "LocalLLaMA",
                    "title": "Real benchmark",
                    "author": "user2",
                    "score": 55,
                    "num_comments": 8,
                    "created_utc": 1700000100,
                    "selftext": "Detailed numbers here.",
                },
            ]
        }

        def fake_request(url: str, **kwargs):
            if "www.reddit.com" in url or "old.reddit.com" in url:
                raise http_client.HttpError("Blocked", status=403)
            return FakeResp(json.dumps(payload))

        with patch("pulsekit.http_client.request", side_effect=fake_request), patch("time.sleep"):
            clean_items, _ = reddit.fetch_subreddit("LocalLLaMA", count=5, include_removed=False)
            all_items, _ = reddit.fetch_subreddit("LocalLLaMA", count=5, include_removed=True)
        self.assertEqual([i["id"] for i in clean_items], ["r2"])
        self.assertEqual([i["id"] for i in all_items], ["r2", "r1"])

    def test_filter_items_min_score_and_since(self) -> None:
        now = dt.datetime(2026, 12, 17, 12, 0, tzinfo=dt.timezone.utc)
        items = [
            {"title": "Fresh high", "score": 80, "created_at": "2026-12-17T06:00:00Z"},
            {"title": "Fresh low", "score": 5, "created_at": "2026-12-17T08:00:00Z"},
            {"title": "Old high", "score": 200, "created_at": "2026-12-10T08:00:00Z"},
        ]
        filtered = core.filter_items(items, min_score=20, since="24h", now=now)
        self.assertEqual([i["title"] for i in filtered], ["Fresh high"])

    def test_digest_merges_cross_platform_resonance(self) -> None:
        hn_rows = [
            {
                "source": "hn",
                "id": "1",
                "title": "Pulsekit zero dependency agent radar",
                "url": "https://example.org/pulsekit?utm_source=hn",
                "discussion_url": "https://news.ycombinator.com/item?id=1",
                "score": 120,
                "comments_count": 30,
                "created_at": "2026-12-17T05:00:00Z",
                "summary": "",
            },
            {
                "source": "hn",
                "id": "2",
                "title": "Standalone high-score story",
                "url": "https://example.org/other",
                "discussion_url": "https://news.ycombinator.com/item?id=2",
                "score": 500,
                "comments_count": 100,
                "created_at": "2026-12-17T05:00:00Z",
                "summary": "",
            },
        ]
        rd_rows = [
            {
                "source": "reddit",
                "id": "abc",
                "subreddit": "LocalLLaMA",
                "title": "Pulsekit released",
                "url": "https://www.example.org/pulsekit/",
                "discussion_url": "https://www.reddit.com/r/LocalLLaMA/comments/abc/",
                "score": 90,
                "comments_count": 18,
                "created_at": "2026-12-17T06:00:00Z",
                "summary": "Zero deps!",
            }
        ]
        with (
            patch("pulsekit.channels.hn.fetch_top", return_value=(hn_rows, "hn:algolia")),
            patch("pulsekit.channels.reddit.fetch_subreddit", return_value=(rd_rows, "reddit:arctic-shift")),
            patch("pulsekit.channels.producthunt.fetch_top", return_value=([], "ph:atom")),
        ):
            res = core.cmd_digest(["LocalLLaMA"], since=None, count=10, use_cache=False)
        self.assertEqual(res["cross_platform_count"], 1)
        # Cross-platform story promoted ahead of higher-score single-platform story
        self.assertTrue(res["items"][0]["cross_platform"])
        self.assertEqual(res["items"][0]["sources"], ["hn", "reddit"])
        self.assertEqual(len(res["items"][0]["also_on"]), 1)

    def test_digest_balances_platforms_round_robin(self) -> None:
        hn_rows = [
            {"source": "hn", "id": f"h{i}", "title": f"HN {i}", "url": f"https://h{i}.example", "score": 1000 - i, "comments_count": 50, "created_at": ""}
            for i in range(5)
        ]
        rd_rows = [
            {"source": "reddit", "id": "r1", "subreddit": "LocalLLaMA", "title": "Reddit 1", "url": "https://r1.example", "score": 25, "comments_count": 4, "created_at": ""}
        ]
        ph_rows = [
            {"source": "ph", "id": "p1", "title": "PH Launch 1", "url": "https://p1.example", "score": 0, "comments_count": 0, "created_at": ""}
        ]
        with (
            patch("pulsekit.channels.hn.fetch_top", return_value=(hn_rows, "hn:algolia")),
            patch("pulsekit.channels.reddit.fetch_subreddit", return_value=(rd_rows, "reddit:arctic-shift")),
            patch("pulsekit.channels.producthunt.fetch_top", return_value=(ph_rows, "ph:atom")),
        ):
            res = core.cmd_digest(["LocalLLaMA"], since=None, count=3, use_cache=False)
        self.assertEqual([i["source"] for i in res["items"]], ["hn", "reddit", "ph"])

    def test_sqlite_cache_hit_and_bypass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "cache.db"
            calls = {"n": 0}

            def producer():
                calls["n"] += 1
                return {"channel": "hn:algolia", "items": [{"id": str(calls["n"])}]}

            with patch.dict(os.environ, {"PULSEKIT_CACHE": str(db_path), "PULSEKIT_CACHE_TTL": "300"}):
                first = core._cached_call("top", {"source": "hn"}, producer, use_cache=True)
                second = core._cached_call("top", {"source": "hn"}, producer, use_cache=True)
                bypassed = core._cached_call("top", {"source": "hn"}, producer, use_cache=False)

            self.assertEqual(calls["n"], 2)
            self.assertEqual(first["channel"], "hn:algolia")
            self.assertIn("(cached)", second["channel"])
            self.assertTrue(second.get("cached"))
            self.assertEqual(bypassed["items"][0]["id"], "2")
            self.assertGreaterEqual(cache.clear(path=db_path), 1)

    def test_user_and_batch_error_isolation(self) -> None:
        fake_user = {
            "source": "hn",
            "username": "pg",
            "url": "https://news.ycombinator.com/user?id=pg",
            "karma": 157000,
            "created_at": "2006-10-09T00:00:00Z",
            "about": "Founder",
            "posts": [],
        }
        with patch("pulsekit.channels.hn.fetch_user", return_value=(fake_user, "hn:firebase+hn:algolia")):
            u_res = core.cmd_user("hn:pg", use_cache=False)
        self.assertEqual(u_res["user"]["username"], "pg")
        self.assertEqual(u_res["user"]["karma"], 157000)

        fake_post = {"post": {"source": "hn", "id": "1", "title": "Hello", "score": 10}, "channel": "hn:algolia"}
        with patch("pulsekit.core.cmd_read", side_effect=[fake_post, ValueError("Unrecognized")]):
            b_res = core.cmd_batch(["1", "bad_target", "# comment line"], delay=0.0, use_cache=False)
        self.assertEqual(b_res["summary"], {"total": 2, "ok": 1, "failed": 1})
        self.assertTrue(b_res["results"][0]["ok"])
        self.assertFalse(b_res["results"][1]["ok"])

    def test_extract_external_links_and_packaged_mcp(self) -> None:
        links = sanitize.extract_external_links(
            "Check out https://github.com/xiezai-777/pulsekit?utm_source=x and (https://arxiv.org/abs/2501.00001).",
            "Duplicate https://github.com/xiezai-777/pulsekit and self https://news.ycombinator.com/item?id=1 and https://example.com/blog.",
        )
        self.assertEqual(
            links,
            [
                {"kind": "repo", "url": "https://github.com/xiezai-777/pulsekit"},
                {"kind": "paper", "url": "https://arxiv.org/abs/2501.00001"},
                {"kind": "link", "url": "https://example.com/blog"},
            ],
        )
        import pulsekit.mcp_server as pkg_mcp

        self.assertEqual(len(pkg_mcp.TOOLS), 11)
        self.assertIs(pkg_mcp.TOOLS, mcp_server.TOOLS)


if __name__ == "__main__":
    unittest.main()

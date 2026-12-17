# Channels & Configuration

This document covers how each channel works, known upstream caveats, and optional environment variables.

## Channel Architecture

### 1. Hacker News
1. **Algolia HN API (`hn:algolia`)**: Primary path for `top`, `search`, and `comments`. Returns full nested comment trees in a single request (`items/{id}`).
2. **Official Firebase API (`hn:firebase`)**: Automatic fallback when Algolia is unreachable. Fetches top story IDs and resolves items concurrently via `ThreadPoolExecutor`.
3. **hnrss.org (`hn:hnrss`)**: Final RSS fallback for `top` feeds (`front`, `new`, `best`, `ask`, `show`).

### 2. Reddit
Reddit frequently returns `HTTP 403` to datacenter IPs and automated clients on `.json` endpoints.
1. **`www.reddit.com` / `old.reddit.com` `.json`**: Tried first with standard browser headers (`raw_json=1`).
2. **Arctic Shift API (`reddit:arctic-shift`)**: Keyless community archive (`arctic-shift.photon-reddit.com`) that works reliably when direct `.json` is blocked.
   - Requests are rate-paced (~1s spacing) with bounded retry backoff on `429`/`5xx`.
   - `pulsekit` scopes `/api/posts/search` with a recent window (`after=14d`/`30d`, `sort=desc`) to avoid upstream query timeouts.
   - When global `search` has no `--subreddit` and web search legs fail/rate-limit, `pulsekit` falls back to scanning `PULSEKIT_REDDIT_DEFAULT_SUBS` on Arctic Shift (`reddit:arctic-shift(default-subs)`).
3. **You.com Free MCP (`reddit:you`)** & **Exa Hosted MCP (`reddit:exa`)**: Keyless anonymous search endpoints filtered to `reddit.com`.
4. **Local SearXNG (`reddit:searxng`)**: Optional self-hosted search fallback.

### 3. Product Hunt
1. **Official Atom Feed (`ph:atom`)**: Live launches via `https://www.producthunt.com/feed` (supports `--category <slug>`, e.g. `artificial-intelligence`, `developer-tools`).
2. **Exa Hosted MCP (`ph:exa`)** & **SearXNG (`ph:searxng`)**: Used for historical `search` and `read` fallbacks.

---

## Optional Environment Variables

`pulsekit` requires **zero configuration** for default operation. Set these only if you want to customize behavior:

| Variable | Default | Purpose |
|---|---|---|
| `PULSEKIT_STATE` | `~/.pulsekit_state.json` | Custom JSON state path for `watch` velocity baselines |
| `PULSEKIT_CACHE` | `~/.pulsekit_cache.db` | Local SQLite TTL cache database path |
| `PULSEKIT_CACHE_TTL` | `300` | Cache TTL in seconds (`0` disables caching globally) |
| `PULSEKIT_EXA` | `1` | Set to `0` to disable anonymous Exa MCP fallback |
| `PULSEKIT_EXA_API_KEY` | _(unset)_ | Optional Exa API key to raise anonymous IP rate limits |
| `PULSEKIT_EXA_MCP_URL` | `https://mcp.exa.ai/mcp` | Custom Exa MCP endpoint |
| `PULSEKIT_YOU` | `1` | Set to `0` to disable anonymous You.com MCP fallback |
| `PULSEKIT_REDDIT_DEFAULT_SUBS` | `LocalLLaMA,MachineLearning,...` | Comma-separated subreddits scanned when global Reddit search falls back to Arctic Shift |
| `PULSEKIT_SEARXNG_URL` | _(unset)_ | Local/private SearXNG URL (must enable JSON output) |
| `PULSEKIT_HTTP_PROXY` | _(unset)_ | Optional HTTP/HTTPS proxy URL for outbound requests |

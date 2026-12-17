<h1><img src="https://raw.githubusercontent.com/xiezai-777/pulsekit/main/assets/logo.svg" width="36" height="36" align="absmiddle" alt="pulsekit logo" /> pulsekit</h1>

**English** · [简体中文](https://github.com/xiezai-777/pulsekit/blob/main/README_CN.md)

[![PyPI](https://img.shields.io/pypi/v/pulsekit-mcp.svg?style=flat)](https://pypi.org/project/pulsekit-mcp/)
[![CI](https://github.com/xiezai-777/pulsekit/actions/workflows/ci.yml/badge.svg)](https://github.com/xiezai-777/pulsekit/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.9%2B%20stdlib%20only-blue?style=flat)
![Dependencies](https://img.shields.io/badge/Dependencies-0-brightgreen?style=flat)
![License](https://img.shields.io/badge/License-MIT-green?style=flat)

**Free, login-free Reddit, Hacker News, and Product Hunt radar for AI agents.**
Read posts, nested comment trees, hot feeds, cross-community search, and keyword velocity — no API keys, no cookies, no browser bloat, **Python standard library only**.

Ships as one zero-dependency package covering three workflows out of the box:
- **CLI** (`pip install pulsekit-mcp` → `pulsekit`, or `scripts/pulsekit.py` from source)
- **MCP Server** (`uvx pulsekit-mcp` zero-clone 1-liner, or `mcp/server.py`, stdlib JSON-RPC 2.0)
- **Agent Skill** (`SKILL.md` for Muse, Claude Code, Codex, and OpenClaw)

![pulsekit live terminal demo](https://raw.githubusercontent.com/xiezai-777/pulsekit/main/assets/demo.gif)

_Captured from real live requests (`pulsekit status`, `pulsekit digest`, and repeat SQLite TTL cache hit); network waits are shortened._

---

## Why pulsekit?

- **Skip slow browsers & login walls**: Reddit returns `403` to datacenter IPs and automated clients; headless browsers are slow and burn agent steps.
- **Automatic keyless fallbacks**: Every platform sits behind a public fallback chain (e.g., Reddit `.json` → Arctic Shift archive → You.com / Exa MCP → optional SearXNG) and tells you exactly which channel served the request.
- **Zero dependencies, safe by default**: Pure Python 3.9+ stdlib, strictly read-only, SSRF-guarded, and wraps all external text in `<untrusted_content>` boundaries.

---

## Quick Start

Install from PyPI (`pulsekit-mcp` provides both the `pulsekit` CLI and `pulsekit-mcp` server), or run directly with [`uvx`](https://docs.astral.sh/uv/):

```bash
pip install pulsekit-mcp
pulsekit status

# Or run without installing
uvx --from pulsekit-mcp pulsekit status
```

Or run straight from source (zero dependencies):

```bash
git clone https://github.com/xiezai-777/pulsekit.git
cd pulsekit
python3 scripts/pulsekit.py status
```

Example `pulsekit status` output:

```text
| Channel       | Status | Latency | Detail                            |
|---------------|--------|---------|-----------------------------------|
| hn-algolia    | OK     | 1170ms  | OK (1 hit)                        |
| hn-firebase   | OK     | 1405ms  | OK (500 ids)                      |
| reddit-json   | DOWN   | 3420ms  | reddit:old-json(HTTP 403: Blocked)|
| reddit-arctic | OK     | 3310ms  | OK (1 post)                       |
| ph-atom       | OK     | 857ms   | OK (2 items)                      |
| exa-mcp       | OK     | 1383ms  | OK (1 hit)                        |
| searxng       | SKIP   | 0ms     | SKIP (set PULSEKIT_SEARXNG_URL)   |
```

Try a few commands:

```bash
pulsekit digest --since 24h --count 10
pulsekit top all --count 5 --min-score 20
pulsekit sub LocalLLaMA --sort hot --count 10
pulsekit search "AI agent" --source all --count 10
pulsekit user hn:pg --count 5
pulsekit comments https://news.ycombinator.com/item?id=50924202 --count 15
pulsekit watch "AI agent" "MCP" --source hn
```

---

## Commands (11 Core Tools)

| Command | Purpose | Example |
|---|---|---|
| `status` | Probe all channels concurrently with latency | `pulsekit status` |
| `digest` | Cross-platform daily brief with multi-platform resonance highlight | `pulsekit digest --subs LocalLLaMA,programming --since 24h` |
| `top` | Hot/latest feeds (`hn`, `reddit`, `ph`, `all`) | `pulsekit top all --count 5 --min-score 20` |
| `search` | Cross-community keyword search | `pulsekit search "MCP" --source all` |
| `read` | Read a single HN, Reddit, or PH post (with extracted `[links]`) | `pulsekit read <url-or-id>` |
| `comments` | Read a post, nested comment tree, and extracted `[links]` | `pulsekit comments <url-or-id> --depth 3` |
| `sub` | Browse a subreddit (auto-filters `[removed]` posts) | `pulsekit sub LocalLLaMA --count 10` |
| `subreddits` | Search subreddits by name prefix | `pulsekit subreddits LocalLLM` |
| `user` | Inspect a HN or Reddit user profile & recent posts | `pulsekit user hn:pg` / `pulsekit user u/name` |
| `batch` | Read multiple URLs/IDs from a file or stdin (`-`) | `pulsekit batch urls.txt --delay 0.5` |
| `watch` | Track keyword mention velocity vs local rolling median | `pulsekit watch "AI agent" "MCP"` |

Common flags:
- `--json`: strict machine-readable JSON on `stdout` (channel & timing go to `stderr`)
- `--min-score N` / `--since 24h`: score floor & time window filtering (`top`, `digest`, `search`, `sub`)
- `--no-cache`: bypass the built-in 5-minute local SQLite TTL cache (hits show `(cached)`)
- `--include-removed`: keep `[removed]`/`[deleted]` Reddit submissions instead of filtering them out

---

## Fallback Channels

Every run prints `[pulsekit] channel=... elapsed=...s` so you always know which upstream answered:

| Platform | Primary → Fallbacks |
|---|---|
| **Hacker News** | Algolia HN API → Official Firebase API → `hnrss.org` |
| **Reddit** | `www.reddit.com` `.json` → `old.reddit.com` `.json` → Arctic Shift API → You.com / Exa MCP → SearXNG |
| **Product Hunt** | Official Atom Feed (`--category <slug>`) → Exa MCP → SearXNG |

For channel quirks, rate pacing, and optional environment variables (`PULSEKIT_STATE`, `PULSEKIT_CACHE_TTL`, `PULSEKIT_SEARXNG_URL`, `PULSEKIT_REDDIT_DEFAULT_SUBS`, etc.), see [docs/channels.md](https://github.com/xiezai-777/pulsekit/blob/main/docs/channels.md).

---

## AI Agent & MCP Integration

### Agent Skill (Muse / Skill-compatible Agents)

```bash
git clone https://github.com/xiezai-777/pulsekit.git ~/workspace/custom-skills/pulsekit
```

### Claude Code (MCP)

```bash
# Zero-clone 1-liner via uvx (PyPI)
claude mcp add pulsekit -- uvx pulsekit-mcp

# Or from a local clone
claude mcp add pulsekit -- python3 /path/to/pulsekit/mcp/server.py
```

<details>
<summary>Codex & Cursor MCP configuration (11 exposed tools)</summary>

**Codex** (`~/.codex/config.toml`):

```toml
[mcp_servers.pulsekit]
command = "uvx"
args = ["pulsekit-mcp"]
```

**Cursor** (`.cursor/mcp.json`):

```json
{
  "mcpServers": {
    "pulsekit": {
      "command": "uvx",
      "args": ["pulsekit-mcp"]
    }
  }
}
```

_(Prefer a local clone? Set `command` to `"python3"` and `args` to `["/path/to/pulsekit/mcp/server.py"]`.)_

Exposed MCP tools: `pulse_status`, `pulse_digest`, `pulse_top`, `pulse_search`, `pulse_read`, `pulse_comments`, `pulse_sub`, `pulse_subreddits`, `pulse_user`, `pulse_batch`, `pulse_watch`. Each returns both `content` and `structuredContent`, caps output at 100,000 chars, and sets `isError: true` on failures.

</details>

---

## Security & Boundaries

- **Read-only & zero-auth**: Never logs in, stores cookies, or executes write actions.
- **SSRF protection**: Blocks private, loopback, and link-local hosts (including redirect targets); only explicitly configured local SearXNG opts in.
- **Prompt-injection boundary**: Strips HTML/control characters and wraps third-party text in tag-escaped `<untrusted_content>` blocks.
- **Bounded resources**: 5 MB hard response cap, strict request timeouts, and atomic JSON state writes for `watch`.

---

## Development & Tests

Run the offline test suite (no network required):

```bash
python3 -m unittest discover -s tests -v
```

---

## Links

- PyPI package: [pulsekit-mcp](https://pypi.org/project/pulsekit-mcp/)
- Channel architecture & env vars: [docs/channels.md](https://github.com/xiezai-777/pulsekit/blob/main/docs/channels.md)
- Changelog: [CHANGELOG.md](https://github.com/xiezai-777/pulsekit/blob/main/CHANGELOG.md)
- License: [MIT](https://github.com/xiezai-777/pulsekit/blob/main/LICENSE)

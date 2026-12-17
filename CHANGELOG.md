# Changelog

## v0.2.1 (2026-12-17)

- **Packaged MCP entrypoint (`pulsekit-mcp`) & PyPI Trusted Publishing**: Moved the zero-dependency stdio MCP server into `pulsekit.mcp_server` (keeping `mcp/server.py` as a compatibility runner) and added `.github/workflows/publish.yml` so users can run `uvx --from pulsekit pulsekit-mcp` without cloning.
- **Automatic external link extraction (`[links]`)**: `read` and `comments` now extract, sanitize, deduplicate, and classify external URLs (`[repo]`, `[paper]`, `[link]`) from post bodies and comment trees while stripping tracking parameters.

## v0.2.0 (2026-12-17)

- **Cross-platform daily brief (`digest` / `pulse_digest`)**: Aggregates HN, selected Subreddits, and Product Hunt in parallel, deduplicates by canonical external URL and title similarity, and promotes stories trending on multiple platforms (`[CROSS-PLATFORM]`).
- **Removed-post filtering & signal quality controls**: Automatically filters `[removed]`/`[deleted]` Reddit submissions (override with `--include-removed`) and adds `--min-score` and `--since` (`6h`, `24h`, `3d`, `1w`) filters to `top`, `digest`, `search`, and `sub`.
- **Two new commands & MCP tools (`user`, `batch`)**:
  - `user` (`pulse_user`): Inspect Hacker News (`hn:<name>`) or Reddit (`u/<name>`) profiles and recent submissions.
  - `batch` (`pulse_batch`): Sequentially read up to 50 URLs/IDs from a file or stdin (`-`) with polite rate pacing (`--delay`) and per-item failure isolation.
- **Local SQLite TTL cache**: Zero-dependency `sqlite3` cache (`~/.pulsekit_cache.db`, default 5-minute TTL) to cut repeat latency and protect upstream rate limits (`--no-cache` or `PULSEKIT_CACHE_TTL=0` to bypass).

## v0.1.0 (2026-12-17)

Initial release of **pulsekit**:

- **Zero-dependency Python 3.9+ stdlib core**: CLI (`scripts/pulsekit.py` / `pulsekit`), `SKILL.md`, and stdio JSON-RPC MCP server (`mcp/server.py`).
- **8 commands & MCP tools**: `status`, `top`, `search`, `read`, `comments`, `sub`, `subreddits`, `watch`.
- **Multi-channel fallbacks**:
  - Hacker News: Algolia HN API -> Firebase Official API -> hnrss.org
  - Reddit: `www.reddit.com` / `old.reddit.com` `.json` -> Arctic Shift API -> You.com / Exa MCP -> SearXNG
  - Product Hunt: Official Atom feed -> Exa MCP -> SearXNG
- **Security & hygiene**: SSRF guard, 5 MB response cap, atomic JSON state writes for `watch`, and `<untrusted_content>` boundary wrapping.

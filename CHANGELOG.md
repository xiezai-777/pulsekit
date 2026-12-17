# Changelog

## v0.1.0 (2026-12-17)

Initial release of **pulsekit**:

- **Zero-dependency Python 3.9+ stdlib core**: CLI (`scripts/pulsekit.py` / `pulsekit`), `SKILL.md`, and stdio JSON-RPC MCP server (`mcp/server.py`).
- **8 commands & MCP tools**: `status`, `top`, `search`, `read`, `comments`, `sub`, `subreddits`, `watch`.
- **Multi-channel fallbacks**:
  - Hacker News: Algolia HN API -> Firebase Official API -> hnrss.org
  - Reddit: `www.reddit.com` / `old.reddit.com` `.json` -> Arctic Shift API -> Exa MCP -> SearXNG
  - Product Hunt: Official Atom feed -> Exa MCP -> SearXNG
- **Security & hygiene**: SSRF guard, 5 MB response cap, atomic JSON state writes for `watch`, and `<untrusted_content>` boundary wrapping.

<h1><img src="https://raw.githubusercontent.com/xiezai-777/pulsekit/main/assets/logo.svg" width="36" height="36" align="absmiddle" alt="pulsekit logo" /> pulsekit</h1>

[English](https://github.com/xiezai-777/pulsekit/blob/main/README.md) · **简体中文**

[![PyPI](https://img.shields.io/pypi/v/pulsekit-mcp.svg?style=flat)](https://pypi.org/project/pulsekit-mcp/)
[![CI](https://github.com/xiezai-777/pulsekit/actions/workflows/ci.yml/badge.svg)](https://github.com/xiezai-777/pulsekit/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.9%2B%20stdlib%20only-blue?style=flat)
![Dependencies](https://img.shields.io/badge/Dependencies-0-brightgreen?style=flat)
![License](https://img.shields.io/badge/License-MIT-green?style=flat)

**免 API Key、免登录、零依赖的 Reddit / Hacker News / Product Hunt 情报雷达。**
读帖全文、抓嵌套评论树、刷热门榜、跨社区搜索、跟踪关键词热度涨速——不用 Cookie、不开笨重浏览器，**纯 Python 标准库实现**。

一个零依赖包开箱支持三种用法：
- **CLI 命令行**（`pip install pulsekit-mcp` → `pulsekit`，或直接跑源码 `scripts/pulsekit.py`）
- **MCP Server**（`uvx pulsekit-mcp` 免克隆一行启动，或源码 `mcp/server.py`，纯标准库 stdio JSON-RPC 2.0）
- **Agent 技能**（内置 `SKILL.md`，适配 Muse、Claude Code、Codex、OpenClaw）

![pulsekit 真实终端演示](https://raw.githubusercontent.com/xiezai-777/pulsekit/main/assets/demo.gif)

_由真实在线请求采集渲染（`pulsekit status`、`pulsekit digest` 与二次本地 SQLite 缓存命中），等待过程已剪短。_

---

## 为什么做 pulsekit？

- **绕开缓慢浏览器与反爬拦截**：Reddit 对机房/代理 IP 经常直接返回 `403`，开浏览器抓取又慢又消耗 Agent 步数。
- **多通道免费自动回退**：每个平台背后都有免 Key 公开通道链（例如 Reddit `.json` → Arctic Shift 归档 → You.com / Exa MCP → 可选 SearXNG），并在每次输出末尾明确告诉你走了哪条通道。
- **零依赖、默认安全保守**：纯 Python 3.9+ 标准库、严格只读、带 SSRF 内网防护，所有第三方内容均包裹在 `<untrusted_content>` 隔离边界内。

---

## 快速开始

从 PyPI 安装（`pulsekit-mcp` 同时提供 `pulsekit` 命令行与 `pulsekit-mcp` 服务），或用 [`uvx`](https://docs.astral.sh/uv/) 免安装运行：

```bash
pip install pulsekit-mcp
pulsekit status

# 或免安装直接运行
uvx --from pulsekit-mcp pulsekit status
```

也可直接克隆源码运行（零第三方依赖）：

```bash
git clone https://github.com/xiezai-777/pulsekit.git
cd pulsekit
python3 scripts/pulsekit.py status
```

`pulsekit status` 实测输出示例：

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

常用示例：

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

## 十一条核心命令

| 命令 | 作用 | 示例 |
|---|---|---|
| `status` | 并行探测所有免费通道状态与延迟 | `pulsekit status` |
| `digest` | 跨平台每日简报，自动置顶高亮多榜共振热点 | `pulsekit digest --subs LocalLLaMA,programming --since 24h` |
| `top` | 拉取热门/最新榜单（`hn` / `reddit` / `ph` / `all`） | `pulsekit top all --count 5 --min-score 20` |
| `search` | 跨三平台关键词搜索 | `pulsekit search "MCP" --source all` |
| `read` | 读取单条 HN / Reddit / PH 帖详情（自动提取外部 `[links]`） | `pulsekit read <url-or-id>` |
| `comments` | 读取正文、嵌套评论树及外部 `[links]`（HN / Reddit） | `pulsekit comments <url-or-id> --depth 3` |
| `sub` | 浏览指定 Subreddit（默认过滤 `[removed]` 脏帖） | `pulsekit sub LocalLLaMA --count 10` |
| `subreddits` | 按前缀检索 Subreddit 社区 | `pulsekit subreddits LocalLLM` |
| `user` | 查看 HN / Reddit 用户资料与近期发帖 | `pulsekit user hn:pg` / `pulsekit user u/name` |
| `batch` | 从文件或标准输入（`-`）批量读帖（带限速与失败隔离） | `pulsekit batch urls.txt --delay 0.5` |
| `watch` | 跟踪关键词热度相对本地历史中位数的涨速 | `pulsekit watch "AI agent" "MCP"` |

常用全局参数：
- `--json`：`stdout` 输出严格 JSON（通道与耗时写入 `stderr`）
- `--min-score N` / `--since 24h`：分数下限与时间窗口过滤（支持 `top`、`digest`、`search`、`sub`）
- `--no-cache`：跳过内置 5 分钟本地 SQLite 缓存（命中缓存时通道标注 `(cached)`）
- `--include-removed`：保留 `[removed]`/`[deleted]` 的 Reddit 帖子

---

## 多通道免费回退链

每次运行末尾均打印 `[pulsekit] channel=... elapsed=...s`，明确标注本次实际生效的上游通道：

| 平台 | 主通道 → 自动回退链 |
|---|---|
| **Hacker News** | Algolia HN API → 官方 Firebase API → `hnrss.org` |
| **Reddit** | `www.reddit.com` `.json` → `old.reddit.com` `.json` → Arctic Shift API → You.com / Exa MCP → SearXNG |
| **Product Hunt** | 官方 Atom Feed（支持 `--category`）→ Exa MCP → SearXNG |

各通道特性、限流节流机制与可选环境变量（`PULSEKIT_STATE`、`PULSEKIT_CACHE_TTL`、`PULSEKIT_SEARXNG_URL`、`PULSEKIT_REDDIT_DEFAULT_SUBS` 等）见 [docs/channels.md](https://github.com/xiezai-777/pulsekit/blob/main/docs/channels.md)。

---

## 接入 AI Agent 与 MCP

### 作为技能安装（Muse 等兼容 `SKILL.md` 的 Agent）

```bash
git clone https://github.com/xiezai-777/pulsekit.git ~/workspace/custom-skills/pulsekit
```

### Claude Code（MCP）

```bash
# 通过 uvx 一行免克隆接入（PyPI）
claude mcp add pulsekit -- uvx pulsekit-mcp

# 或使用本地克隆路径
claude mcp add pulsekit -- python3 /path/to/pulsekit/mcp/server.py
```

<details>
<summary>Codex 与 Cursor 的 MCP 配置片段（暴露 11 个工具）</summary>

**Codex**（`~/.codex/config.toml`）：

```toml
[mcp_servers.pulsekit]
command = "uvx"
args = ["pulsekit-mcp"]
```

**Cursor**（`.cursor/mcp.json`）：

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

_（使用本地源码时，将 `command` 改为 `"python3"`，`args` 改为 `["/path/to/pulsekit/mcp/server.py"]` 即可。）_

暴露 11 个 MCP 工具：`pulse_status`、`pulse_digest`、`pulse_top`、`pulse_search`、`pulse_read`、`pulse_comments`、`pulse_sub`、`pulse_subreddits`、`pulse_user`、`pulse_batch`、`pulse_watch`。同时返回 `content` 与 `structuredContent`，带 100,000 字符安全上限与规范 `isError` 报错。

</details>

---

## 安全与边界

- **只读且免认证**：不登录任何账号、不保存 Cookie、不执行任何写操作。
- **SSRF 防护**：默认拦截内网、回环及链路本地地址（含重定向目标），仅用户主动配置的本地 SearXNG 放行。
- **防提示词注入**：自动清洗 HTML 与控制字符，所有外部正文与评论均包裹在防逃逸的 `<untrusted_content>` 隔离标签内。
- **资源上限**：单次响应硬上限 5 MB、带请求超时控制，`watch` 状态文件采用原子写入防损坏。

---

## 开发与测试

运行离线单元测试（无需联网）：

```bash
python3 -m unittest discover -s tests -v
```

---

## 相关文档

- PyPI 主页：[pulsekit-mcp](https://pypi.org/project/pulsekit-mcp/)
- 通道架构与环境变量：[docs/channels.md](https://github.com/xiezai-777/pulsekit/blob/main/docs/channels.md)
- 版本更新记录：[CHANGELOG.md](https://github.com/xiezai-777/pulsekit/blob/main/CHANGELOG.md)
- 开源协议：[MIT](https://github.com/xiezai-777/pulsekit/blob/main/LICENSE)

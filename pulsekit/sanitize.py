"""Content sanitization and prompt-injection boundary helpers."""

from __future__ import annotations

import html
import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u2028\u2029]")
_UNTRUSTED_TAG_RE = re.compile(r"</?untrusted_content\b[^>]*>", re.IGNORECASE)
_URL_RE = re.compile(r"https?://[^\s<>\"'\)\]\}`]+")
_SKIP_LINK_HOSTS = (
    "news.ycombinator.com",
    "reddit.com",
    "redd.it",
    "producthunt.com",
)
_REPO_HOSTS = ("github.com", "gitlab.com", "huggingface.co", "codeberg.org")
_PAPER_HOSTS = ("arxiv.org", "openreview.net", "biorxiv.org", "medrxiv.org", "aclanthology.org")
_STRIP_QUERY_KEYS = frozenset({"fbclid", "gclid", "mc_cid", "mc_eid"})


def clean_text(raw: str | None, max_len: int = 0) -> str:
    """Convert HTML/raw strings to clean plain text and strip control chars."""
    if not raw:
        return ""
    text = str(raw)
    # Preserve basic line breaks before stripping tags
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|li|h[1-6]|tr|blockquote)>", "\n", text)
    text = _TAG_RE.sub("", text)
    text = html.unescape(text)
    text = _CTRL_RE.sub(" ", text)
    text = _UNTRUSTED_TAG_RE.sub("[redacted-tag]", text)
    lines = [_WS_RE.sub(" ", line).strip() for line in text.splitlines()]
    text = "\n".join(lines).strip()
    text = _MULTI_NL_RE.sub("\n\n", text)
    if max_len > 0 and len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def clean_inline(raw: str | None, max_len: int = 240) -> str:
    """Single-line cleaned text suitable for titles and metadata."""
    text = clean_text(raw).replace("\n", " ")
    text = _WS_RE.sub(" ", text).strip()
    if max_len > 0 and len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def safe_url(url: str | None) -> str:
    """Allow only http/https URLs; return empty string otherwise."""
    if not url:
        return ""
    candidate = str(url).strip()
    try:
        parsed = urlparse(candidate)
    except ValueError:
        return ""
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return ""
    return candidate


def wrap_untrusted(text: str) -> str:
    """Wrap third-party text in an explicit boundary to mitigate prompt injection."""
    safe = _UNTRUSTED_TAG_RE.sub("[redacted-tag]", text)
    return f"<untrusted_content>\n{safe}\n</untrusted_content>"


def _clean_extracted_url(raw: str) -> str:
    candidate = raw.strip().rstrip(".,;:!?*\"")
    while candidate.endswith(")") and candidate.count(")") > candidate.count("("):
        candidate = candidate[:-1]
    url = safe_url(candidate)
    if not url:
        return ""
    p = urlparse(url)
    kept = [
        (k, v)
        for k, v in parse_qsl(p.query, keep_blank_values=False)
        if not k.lower().startswith("utm_") and k.lower() not in _STRIP_QUERY_KEYS
    ]
    return urlunparse((p.scheme, p.netloc, p.path, p.params, urlencode(kept), p.fragment))


def _classify_link(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    if any(host == h or host.endswith("." + h) for h in _REPO_HOSTS):
        return "repo"
    if any(host == h or host.endswith("." + h) for h in _PAPER_HOSTS):
        return "paper"
    return "link"


def extract_external_links(
    *texts: str | None,
    exclude_urls: set[str] | None = None,
    limit: int = 15,
) -> list[dict[str, str]]:
    """Extract, sanitize, deduplicate, and classify external links from posts/comments."""
    excluded = {u.rstrip("/") for u in (exclude_urls or set()) if u}
    seen: set[str] = set()
    out: list[dict[str, str]] = []
    for text in texts:
        if not text:
            continue
        for match in _URL_RE.findall(str(text)):
            cleaned = _clean_extracted_url(match)
            if not cleaned:
                continue
            host = (urlparse(cleaned).hostname or "").lower()
            if any(host == h or host.endswith("." + h) for h in _SKIP_LINK_HOSTS):
                continue
            key = cleaned.rstrip("/")
            if key in excluded or key in seen:
                continue
            seen.add(key)
            out.append({"kind": _classify_link(cleaned), "url": cleaned})
            if len(out) >= limit:
                return out
    return out

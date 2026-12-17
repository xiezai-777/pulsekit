"""Content sanitization and prompt-injection boundary helpers."""

from __future__ import annotations

import html
import re
from urllib.parse import urlparse

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u2028\u2029]")
_UNTRUSTED_TAG_RE = re.compile(r"</?untrusted_content\b[^>]*>", re.IGNORECASE)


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

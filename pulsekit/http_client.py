"""Zero-dependency HTTP client with SSRF guards, size caps, and timeouts."""

from __future__ import annotations

import ipaddress
import json
import os
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

DEFAULT_UA = "pulsekit/0.1 (+https://github.com/xiezai-777/pulsekit; python-stdlib)"
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MAX_BODY_BYTES = 5 * 1024 * 1024  # 5 MB hard cap


class HttpError(Exception):
    """Raised when an HTTP request fails or is blocked by policy."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class HttpResponse:
    status: int
    body: bytes
    headers: dict[str, str]
    url: str

    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.text())


def is_private_host(hostname: str) -> bool:
    """Check if hostname is an explicit loopback/private/link-local literal."""
    host = hostname.strip().lower().rstrip(".")
    if not host:
        return True
    if host in ("localhost", "ip6-localhost", "ip6-loopback"):
        return True
    # Strip IPv6 zone identifier if present
    bare = host.split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(bare)
    except ValueError:
        return False
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_url(url: str, *, allow_local: bool = False) -> str:
    """Validate URL scheme and guard against SSRF into private addresses."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise HttpError(f"Unsupported URL scheme: {parsed.scheme!r}")
    if not parsed.hostname:
        raise HttpError("URL missing hostname")
    if not allow_local and is_private_host(parsed.hostname):
        raise HttpError(f"Blocked private/loopback host: {parsed.hostname}")
    return url


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, allow_local: bool = False) -> None:
        self.allow_local = allow_local

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_url(newurl, allow_local=self.allow_local)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    data: bytes | None = None,
    timeout: float = 12.0,
    allow_local: bool = False,
    max_bytes: int = MAX_BODY_BYTES,
) -> HttpResponse:
    """Perform a bounded HTTP request using Python standard library only."""
    validate_url(url, allow_local=allow_local)
    req_headers = {"User-Agent": DEFAULT_UA, "Accept": "*/*"}
    if headers:
        req_headers.update(headers)

    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)

    handlers: list[urllib.request.BaseHandler] = [_SafeRedirectHandler(allow_local=allow_local)]
    proxy = os.environ.get("PULSEKIT_HTTP_PROXY", "").strip()
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    opener = urllib.request.build_opener(*handlers)

    try:
        with opener.open(req, timeout=timeout) as resp:
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise HttpError(f"Response exceeded {max_bytes} bytes limit")
                chunks.append(chunk)
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return HttpResponse(
                status=int(getattr(resp, "status", 200)),
                body=b"".join(chunks),
                headers=resp_headers,
                url=resp.geturl(),
            )
    except urllib.error.HTTPError as exc:
        raise HttpError(f"HTTP {exc.code}: {exc.reason}", status=exc.code) from exc
    except urllib.error.URLError as exc:
        raise HttpError(f"Network error: {exc.reason}") from exc
    except (TimeoutError, socket.timeout) as exc:
        raise HttpError("Request timed out") from exc

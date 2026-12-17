"""Zero-dependency local SQLite TTL cache for pulsekit."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any

DEFAULT_CACHE_PATH = Path.home() / ".pulsekit_cache.db"
DEFAULT_TTL_SECONDS = 300  # 5 minutes


def resolve_cache_path() -> Path:
    env = os.environ.get("PULSEKIT_CACHE", "").strip()
    if env:
        return Path(env).expanduser()
    return DEFAULT_CACHE_PATH


def default_ttl() -> int:
    raw = os.environ.get("PULSEKIT_CACHE_TTL", "").strip()
    if not raw:
        return DEFAULT_TTL_SECONDS
    try:
        return max(0, int(raw))
    except ValueError:
        return DEFAULT_TTL_SECONDS


def make_key(namespace: str, params: dict[str, Any]) -> str:
    encoded = json.dumps({"ns": namespace, "p": params}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=3.0)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS kv_cache (
            k TEXT PRIMARY KEY,
            ts REAL NOT NULL,
            v TEXT NOT NULL
        )
        """
    )
    return conn


def get(key: str, *, ttl: int | None = None, path: Path | None = None) -> Any | None:
    """Fetch a cached JSON-serializable payload if still fresh; fail silently on errors."""
    effective_ttl = default_ttl() if ttl is None else ttl
    if effective_ttl <= 0:
        return None
    db_path = path or resolve_cache_path()
    if not db_path.exists():
        return None
    try:
        with closing(_connect(db_path)) as conn:
            with conn:
                row = conn.execute("SELECT ts, v FROM kv_cache WHERE k = ?", (key,)).fetchone()
                if not row:
                    return None
                ts, raw = row
                if (time.time() - float(ts)) > effective_ttl:
                    conn.execute("DELETE FROM kv_cache WHERE k = ?", (key,))
                    return None
                return json.loads(raw)
    except Exception:
        return None


def put(key: str, value: Any, *, ttl: int | None = None, path: Path | None = None) -> None:
    """Store a JSON-serializable payload with current timestamp; fail silently on errors."""
    effective_ttl = default_ttl() if ttl is None else ttl
    if effective_ttl <= 0:
        return
    db_path = path or resolve_cache_path()
    try:
        raw = json.dumps(value, ensure_ascii=False)
        now = time.time()
        with closing(_connect(db_path)) as conn:
            with conn:
                conn.execute(
                    "INSERT OR REPLACE INTO kv_cache (k, ts, v) VALUES (?, ?, ?)",
                    (key, now, raw),
                )
                # Prune stale entries older than 24h to keep DB tiny
                conn.execute("DELETE FROM kv_cache WHERE ts < ?", (now - 86400,))
    except Exception:
        return None


def clear(*, path: Path | None = None) -> int:
    """Delete all cached entries and return removed count."""
    db_path = path or resolve_cache_path()
    if not db_path.exists():
        return 0
    try:
        with closing(_connect(db_path)) as conn:
            with conn:
                cur = conn.execute("DELETE FROM kv_cache")
                return int(cur.rowcount or 0)
    except Exception:
        return 0

"""Atomic JSON state persistence for keyword velocity tracking (watch)."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_STATE_PATH = Path.home() / ".pulsekit_state.json"
MAX_HISTORY = 30


def resolve_state_path(override: str | None = None) -> Path:
    if override:
        return Path(override).expanduser()
    env_path = os.environ.get("PULSEKIT_STATE", "").strip()
    if env_path:
        return Path(env_path).expanduser()
    return DEFAULT_STATE_PATH


def load_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"watch": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("watch"), dict):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"watch": {}}


def save_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".pulsekit_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise

#!/usr/bin/env python3
"""Compatibility runner for pulsekit stdio MCP server (delegates to pulsekit.mcp_server)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pulsekit.mcp_server import TOOLS, handle_message, main  # noqa: E402, F401

if __name__ == "__main__":
    raise SystemExit(main())

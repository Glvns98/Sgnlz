#!/usr/bin/env python3
"""Wispbyte / Linux container production entrypoint for Pirate AMTS v6."""

from __future__ import annotations

import asyncio
import os
import sys

from dotenv import load_dotenv

from backend.main import _main_async


def main() -> None:
    load_dotenv(".env", override=False)
    env_cli = os.getenv("ENABLE_INTERACTIVE_CLI", "false").strip().lower()
    wants_cli = env_cli in ("1", "true", "yes", "on")
    headless = (not sys.stdin.isatty()) or (not wants_cli)
    no_bridge = os.getenv("BRIDGE_ENABLED", "true").strip().lower() in ("0", "false", "no", "off")
    try:
        code = asyncio.run(_main_async(headless=headless, no_bridge=no_bridge))
    except KeyboardInterrupt:
        code = 0
    sys.exit(code)


if __name__ == "__main__":
    main()

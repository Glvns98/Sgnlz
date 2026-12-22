#!/usr/bin/env python3
"""Pirate AMTS v6 — Headless Autonomous Trading Robot Entrypoint."""

from __future__ import annotations

import argparse
import asyncio
import signal
import sys

from backend.application.runtime import PirateRuntime
from backend.config.settings import load_settings
from backend.monitoring.logging_setup import configure_logging


async def _main_async(headless: bool = False, no_bridge: bool = False) -> int:
    settings = load_settings()
    if headless:
        settings.terminal.enable_interactive_cli = False
    if no_bridge:
        settings.bridge.enabled = False

    configure_logging(
        level=settings.logging.level,
        json_log_path=settings.logging.json_log_path,
        text_log_path=settings.logging.text_log_path,
    )
    runtime = PirateRuntime(settings)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, runtime.request_shutdown)
        except NotImplementedError:
            pass
    try:
        await runtime.run_forever(
            print_banner=True,
            enable_periodic_summary=not headless,
        )
    except KeyboardInterrupt:
        await runtime.stop()
    return 0


def cli_main() -> None:
    parser = argparse.ArgumentParser(description="Run Pirate AMTS v6 headless trading robot.")
    parser.add_argument("--headless", action="store_true", help="Disable interactive CLI & periodic ANSI summaries (for Docker/systemd).")
    parser.add_argument("--no-bridge", action="store_true", help="Disable the minimal health/Devvit HTTP bridge.")
    args = parser.parse_args()
    try:
        code = asyncio.run(_main_async(headless=args.headless, no_bridge=args.no_bridge))
    except KeyboardInterrupt:
        code = 0
    sys.exit(code)


if __name__ == "__main__":
    cli_main()

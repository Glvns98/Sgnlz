#!/usr/bin/env python3
"""Discover Deriv Multiplier availability & mid multipliers for all active symbols."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.config.settings import load_settings  # noqa: E402
from backend.market_data.multiplier_specs import (  # noqa: E402
    MultiplierSpecStore,
    format_multiplier_matrix,
    load_confirmed_v3_symbols,
)


async def _run(args: argparse.Namespace) -> int:
    settings = load_settings()
    ws_url = args.ws_url or settings.deriv.ws_public_url
    currency = (args.currency or settings.deriv.currency or "USD").upper()
    out_path = Path(args.output or settings.execution.multiplier_specs_path)
    confirmed = load_confirmed_v3_symbols(Path(settings.symbol_profile_dir) / "validated_v3_gross.json")

    store = MultiplierSpecStore(out_path)
    store.load()
    print(f"Discovering Deriv Multiplier specs from {ws_url} (currency={currency}, pace={args.pace}s)...")
    count = await store.sync_symbols(
        ws_url,
        currency=currency,
        force=True,
        pace_sec=args.pace,
        probe_proposal_stakes=not args.no_proposal_probe,
        confirmed_symbols=confirmed,
    )
    print(f"\nSynced {count} symbols -> {out_path}\n")
    print(format_multiplier_matrix(store.specs, confirmed_symbols=confirmed))
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Discover Deriv Multiplier specs & mid multipliers.")
    parser.add_argument("--ws-url", default="", help="Override Deriv public WebSocket URL.")
    parser.add_argument("--output", default="", help="Output JSON path (default from settings).")
    parser.add_argument("--currency", default="", help="Currency for proposal stake probe (default USD).")
    parser.add_argument("--pace", type=float, default=0.16, help="Delay between WS requests in seconds.")
    parser.add_argument("--no-proposal-probe", action="store_true", help="Skip proposal probe for min/max stake.")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(_run(args)))


if __name__ == "__main__":
    main()

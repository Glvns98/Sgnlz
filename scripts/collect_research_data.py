#!/usr/bin/env python3
"""Collect paginated real Deriv historical 5m & 1m candles for all ~94 open symbols."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.research.data_collector import collect_all_symbols


def main() -> int:
    parser = argparse.ArgumentParser(description="Collect Deriv historical candles for research.")
    parser.add_argument("--db", default="data/research_candles.db")
    parser.add_argument("--pages-5m", type=int, default=4, help="Pages of 2,000 5m candles (4 = ~28 days).")
    parser.add_argument("--pages-1m", type=int, default=2, help="Pages of 2,000 1m candles (2 = ~2.8 days).")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--max-symbols", type=int, default=150)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    t0 = time.perf_counter()
    stats = asyncio.run(
        collect_all_symbols(
            db_path=args.db,
            pages_5m=args.pages_5m,
            pages_1m=args.pages_1m,
            workers=args.workers,
            refresh=args.refresh,
            max_symbols=args.max_symbols,
        )
    )
    dt = time.perf_counter() - t0
    print(f"COLLECTION_DONE in {dt:.1f}s: {stats}")
    return 0 if stats["failed"] <= stats["total_symbols"] * 0.2 else 1


if __name__ == "__main__":
    raise SystemExit(main())

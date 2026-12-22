#!/usr/bin/env python3
"""CLI tool for cost-aware Pirate AMTS v6 backtests and walk-forward validation."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.analytics.backtester import run_backtest, run_walk_forward
from backend.config.presets import PresetRegistry
from backend.core.models import Candle
from backend.storage.repository import SQLiteRepository


def _load_candles_from_file(path: Path) -> list[Candle]:
    if path.suffix.lower() == ".json":
        raw = json.loads(path.read_text(encoding="utf-8"))
        items = raw if isinstance(raw, list) else raw.get("candles", [])
        return [
            Candle(
                epoch=int(x["epoch"]),
                open=float(x["open"]),
                high=float(x["high"]),
                low=float(x["low"]),
                close=float(x["close"]),
                volume=float(x.get("volume", 0.0)),
            )
            for x in items
        ]
    out: list[Candle] = []
    with path.open("r", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            out.append(
                Candle(
                    epoch=int(row["epoch"]),
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=float(row["close"]),
                    volume=float(row.get("volume", 0.0)),
                )
            )
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Pirate AMTS v6 causal cost-aware backtest.")
    parser.add_argument("--symbol", required=True, help="Instrument symbol (e.g. frxXAUUSD, 1HZ75V)")
    parser.add_argument("--preset", default="", help="Override preset ID")
    parser.add_argument("--file", default="", help="Optional CSV/JSON OHLC file")
    parser.add_argument("--db", default="bot/Pirate/amts_v6_multi_trades.db", help="SQLite DB path")
    parser.add_argument("--walk-forward", action="store_true", help="Include 3:1 walk-forward validation")
    args = parser.parse_args()

    presets = PresetRegistry()
    preset = presets.get(args.preset) if args.preset else presets.resolve(args.symbol)

    if args.file:
        candles = _load_candles_from_file(Path(args.file))
    else:
        repo = SQLiteRepository(args.db)
        candles = repo.get_candles(args.symbol, limit=2000)

    if not candles:
        print(f"No candles available for {args.symbol}. Provide --file or collect market candles first.")
        return 1

    report = run_backtest(args.symbol, preset, candles)
    output = {"backtest": report.to_dict()}
    if args.walk_forward:
        output["walk_forward"] = run_walk_forward(args.symbol, preset, candles)
    print(json.dumps(output, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

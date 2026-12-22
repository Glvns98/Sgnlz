#!/usr/bin/env python3
"""Run `validated_v3_gross` (zero-cost MT5 signal-pure) optimization across all 94 cached symbols."""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config.presets import PresetRegistry
from backend.config.symbol_configs import SymbolConfigManager
from backend.core.enums import ValidationStatus
from backend.core.formatting import classify_market_category
from backend.core.models import StrategyPreset
from backend.research.data_collector import ResearchCandleStore
from backend.research.data_integrity import clean_and_audit_candles
from backend.research.gross_optimizer import optimize_symbol_gross
from backend.research.profiler import profile_symbol
from backend.research.v3_reporter import write_v3_csv, write_v3_report


def _worker(args: tuple[str, str, dict[str, Any], dict[str, Any] | None, str]) -> dict[str, Any]:
    sym, cat, base_dict, v2_dict, db_path = args
    store = ResearchCandleStore(db_path)
    bars5, _ = clean_and_audit_candles(sym, store.load_raw_candles(sym, 300), 300, min_bars=600)
    bars1, _ = clean_and_audit_candles(sym, store.load_raw_candles(sym, 60), 60, min_bars=100)
    prof = profile_symbol(sym, cat, bars5)
    base_p = StrategyPreset.from_dict(base_dict)
    v2_p = StrategyPreset.from_dict(v2_dict) if v2_dict else None
    return optimize_symbol_gross(sym, cat, base_p, bars5, bars1, v2_preset=v2_p, profile=prof)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Pirate AMTS v6 v3_gross MT5 signal-pure optimization.")
    parser.add_argument("--db", default="data/research_candles.db")
    parser.add_argument("--out-dir", default="data/research_results")
    parser.add_argument("--profile-dir", default="config/symbol_profiles")
    parser.add_argument("--report", default="docs/V3_GROSS_MT5_REPORT.md")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    t0 = time.perf_counter()
    store = ResearchCandleStore(args.db)
    instruments = store.load_instruments()
    if not instruments:
        print("ERROR: No instruments in research DB.", flush=True)
        return 1
    if args.limit > 0:
        instruments = instruments[: args.limit]

    base_reg = PresetRegistry(profile_dir=None)
    cfg_mgr = SymbolConfigManager(args.profile_dir)
    v2_path = Path(args.profile_dir) / "validated_v2.json"
    v2_overrides: dict[str, dict[str, Any]] = {}
    if v2_path.is_file():
        v2_overrides = json.loads(v2_path.read_text(encoding="utf-8")).get("overrides", {})

    jobs = []
    for inst in instruments:
        sym = inst["symbol"]
        cat_enum = classify_market_category(sym, submarket=str(inst.get("submarket") or ""))
        base_p = base_reg.resolve(sym, cat_enum)
        v2_d = v2_overrides.get(sym.upper())
        jobs.append((sym, cat_enum.value, base_p.to_dict(), v2_d, args.db))

    print(f"Starting v3_gross optimization across {len(jobs)} symbols (workers={args.workers})...", flush=True)
    results: list[dict[str, Any]] = []
    with ProcessPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futs = [pool.submit(_worker, j) for j in jobs]
        done = 0
        for fut in as_completed(futs):
            res = fut.result()
            results.append(res)
            done += 1
            if done % 10 == 0 or done == len(jobs):
                bo = res["baseline_oos"]["total_gross_r"]
                so = res["single_oos"]["total_gross_r"]
                st = res["stacked_oos"]["total_gross_r"]
                print(
                    f"  [{done}/{len(jobs)}] {res['symbol']:<12} status={res['status']:<20} "
                    f"ind={'TWEAK' if res['indicator_tweaked'] else 'base ':<5} "
                    f"oos: base={bo:+.2f}R sgl={so:+.2f}R stk={st:+.2f}R",
                    flush=True,
                )

    results.sort(key=lambda r: r["symbol"])
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "v3_gross_optimization_results.json").write_text(
        json.dumps({"results": results}, indent=2), encoding="utf-8"
    )
    csv_path = write_v3_csv(results, out_dir / "validated_v3_gross.csv")
    rep_path = write_v3_report(results, args.report)

    confirmed_overrides: dict[str, StrategyPreset] = {}
    for r in results:
        if r["status"] == ValidationStatus.CONFIRMED.value:
            confirmed_overrides[r["symbol"]] = StrategyPreset.from_dict(r["active_preset"])

    cfg_mgr.save_snapshot(
        "validated_v3_gross",
        confirmed_overrides,
        description="Zero-cost MT5 signal-pure OOS-confirmed AMTS v6 overrides (2-step BE, stagnation, STEP_TRAIL, risk-free stacking).",
        extra_meta={"total_symbols_evaluated": len(results), "confirmed_count": len(confirmed_overrides)},
    )
    ok, msg = cfg_mgr.activate_version("validated_v3_gross", staged_mode="mt5_signal_gross_validated")
    dt = time.perf_counter() - t0
    print(f"V3_GROSS_COMPLETE in {dt:.1f}s | {ok}: {msg}", flush=True)
    print(f"  CSV   : {csv_path}", flush=True)
    print(f"  Report: {rep_path}", flush=True)
    counts: dict[str, int] = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    print(f"  Status breakdown: {counts}", flush=True)
    print(f"  Indicator tweaks passed OOS: {sum(1 for r in results if r['indicator_tweaked'])}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

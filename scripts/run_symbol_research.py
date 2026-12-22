#!/usr/bin/env python3
"""Run baseline benchmark, microstructure profiling & multi-stage WFO across all ~94 symbols."""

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
from backend.research.optimizer import optimize_symbol
from backend.research.profiler import profile_symbol
from backend.research.reporter import write_comparison_csv, write_markdown_report


def _worker_task(args: tuple[str, str, dict[str, Any], str, bool]) -> tuple[dict[str, Any], dict[str, Any]]:
    sym, category, base_preset_dict, db_path, run_ind = args
    store = ResearchCandleStore(db_path)
    raw5 = store.load_raw_candles(sym, 300)
    raw1 = store.load_raw_candles(sym, 60)
    bars5, q5 = clean_and_audit_candles(sym, raw5, timeframe_sec=300, min_bars=600)
    bars1, _q1 = clean_and_audit_candles(sym, raw1, timeframe_sec=60, min_bars=100)
    prof = profile_symbol(sym, category, bars5)
    preset = StrategyPreset.from_dict(base_preset_dict)
    res = optimize_symbol(sym, preset, bars5, bars1, profile=prof, run_indicator_stage=run_ind)
    return res, q5.to_dict()


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Pirate AMTS v6 quantitative optimization.")
    parser.add_argument("--db", default="data/research_candles.db")
    parser.add_argument("--out-dir", default="data/research_results")
    parser.add_argument("--profile-dir", default="config/symbol_profiles")
    parser.add_argument("--report", default="docs/QUANTITATIVE_RESEARCH_REPORT.md")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--no-indicator-stage", action="store_true")
    parser.add_argument("--limit", type=int, default=0, help="Optional limit on symbols for quick test.")
    args = parser.parse_args()

    t0 = time.perf_counter()
    store = ResearchCandleStore(args.db)
    instruments = store.load_instruments()
    if not instruments:
        print("ERROR: No instruments found in research DB. Run scripts/collect_research_data.py first.")
        return 1
    if args.limit > 0:
        instruments = instruments[: args.limit]

    # Always optimize against untouched baseline category presets!
    presets = PresetRegistry(profile_dir=None)
    cfg_mgr = SymbolConfigManager(args.profile_dir)

    # Save version-controlled baseline_v1 snapshot (untouched 15 presets)
    baseline_map = {p.preset_id: p for p in presets.list_presets()}
    cfg_mgr.save_snapshot(
        "baseline_v1",
        baseline_map,
        description="Untouched authoritative AMTS v6 baseline category presets.",
    )

    jobs: list[tuple[str, str, dict[str, Any], str, bool]] = []
    for inst in instruments:
        sym = inst["symbol"]
        cat = classify_market_category(sym, submarket=str(inst.get("submarket") or "")).value
        base_p = presets.resolve(sym, classify_market_category(sym, submarket=str(inst.get("submarket") or "")))
        jobs.append((sym, cat, base_p.to_dict(), args.db, not args.no_indicator_stage))

    print(f"Starting optimization across {len(jobs)} symbols (workers={args.workers})...", flush=True)
    results: list[dict[str, Any]] = []
    quality_reports: list[dict[str, Any]] = []

    with ProcessPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futs = [pool.submit(_worker_task, j) for j in jobs]
        done = 0
        for fut in as_completed(futs):
            res, qrep = fut.result()
            results.append(res)
            quality_reports.append(qrep)
            done += 1
            if done % 10 == 0 or done == len(jobs):
                print(
                    f"  [{done}/{len(jobs)}] {res['symbol']:<12} status={res['status']:<20} "
                    f"oos_net: {res['baseline_oos']['total_net_r']:+.2f}R -> {res['opt_oos']['total_net_r']:+.2f}R",
                    flush=True,
                )

    results.sort(key=lambda r: r["symbol"])
    quality_reports.sort(key=lambda q: q["symbol"])

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    baseline_only = {r["symbol"]: {"preset": r["baseline_preset"], "full": r["baseline_full"], "oos": r["baseline_oos"]} for r in results}
    (out_dir / "baseline_benchmark.json").write_text(json.dumps(baseline_only, indent=2), encoding="utf-8")
    (out_dir / "symbol_optimization_results.json").write_text(
        json.dumps({"quality_reports": quality_reports, "results": results}, indent=2), encoding="utf-8"
    )
    csv_path = write_comparison_csv(results, out_dir / "symbol_comparison.csv")
    rep_path = write_markdown_report(results, quality_reports, args.report)

    # Save validated_v2 containing ONLY OOS-CONFIRMED overrides!
    confirmed_overrides: dict[str, StrategyPreset] = {}
    for r in results:
        if r["status"] == ValidationStatus.CONFIRMED.value:
            confirmed_overrides[r["symbol"]] = StrategyPreset.from_dict(r["active_preset"])

    cfg_mgr.save_snapshot(
        "validated_v2",
        confirmed_overrides,
        description="OOS-confirmed per-symbol AMTS v6 overrides (strict retention + stability gates).",
        extra_meta={"total_symbols_evaluated": len(results), "confirmed_count": len(confirmed_overrides)},
    )
    ok, msg = cfg_mgr.activate_version("validated_v2", staged_mode="paper_validated")
    dt = time.perf_counter() - t0
    print(f"RESEARCH_COMPLETE in {dt:.1f}s | {ok}: {msg}")
    print(f"  CSV   : {csv_path}")
    print(f"  Report: {rep_path}")
    counts: dict[str, int] = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    print(f"  Status breakdown: {counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

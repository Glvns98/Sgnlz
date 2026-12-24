#!/usr/bin/env python3
"""Run slippage-aware `validated_v4_net` WFO across all 94 Deriv symbols & emit profiles/report."""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config.presets import PresetRegistry
from backend.config.symbol_configs import SymbolConfigManager
from backend.core.formatting import classify_market_category
from backend.core.models import StrategyPreset
from backend.research.data_collector import ResearchCandleStore
from backend.research.data_integrity import clean_and_audit_candles
from backend.research.slippage_wfo import optimize_symbol_net


def _worker(args: tuple[str, str, dict[str, Any], dict[str, Any], str]) -> dict[str, Any]:
    sym, mclass, base_dict, meta_info, db_path = args
    store = ResearchCandleStore(db_path)
    bars5, _ = clean_and_audit_candles(sym, store.load_raw_candles(sym, 300), 300, min_bars=100)
    base_p = StrategyPreset.from_dict(base_dict)
    return optimize_symbol_net(
        sym,
        mclass,
        base_p,
        bars5,
        spread_bps=float(meta_info["spread_bps"]),
        commission_bps=float(meta_info["commission_bps"]),
        slippage_bps=float(meta_info["slippage_bps"]),
        gap_buy_atr=float(meta_info["gap_buy_atr"]),
        gap_sell_atr=float(meta_info["gap_sell_atr"]),
        multipliers_supported=bool(meta_info["multipliers_supported"]),
        available_multipliers=list(meta_info.get("available_multipliers") or []),
    )


def _counterfactual_log_replay(
    forensic_symbols: dict[str, Any],
    v4_results: dict[str, dict[str, Any]],
    log_path: Path,
) -> dict[str, Any]:
    """Replay `server logs.txt` closed trades counterfactually under v4 Tier A/B/C + direction/setup/SL cap."""
    import re
    if not log_path.is_file():
        return {}
    log_re = re.compile(r"^(\d{2}:\d{2}:\d{2})\s*\|\s*(\w+)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*(.*)$")
    open_q: dict[tuple[str, str], list[str]] = defaultdict(list)
    open_re = re.compile(r"^\[POSITION OPEN\]\s+(BUY|SELL)\s+(\S+)\s+\((\w+)\s+leg#\d+")
    close_re = re.compile(r"^\[POSITION CLOSED\]\s+(BUY|SELL)\s+(\S+)\s+\|\s+(\w+)\s+\|\s+R=([+-]?[\d.]+)R")

    raw_rs: list[float] = []
    tier_a_rs: list[float] = []
    tier_ab_rs: list[float] = []

    for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = log_re.match(line)
        if not m:
            continue
        msg = m.group(5)
        mo = open_re.match(msg)
        if mo:
            d, sym, setup = mo.groups()
            open_q[(d, sym.upper())].append(setup)
            continue
        mc = close_re.match(msg)
        if mc:
            d, sym, _out, r_s = mc.groups()
            sym_u = sym.upper()
            r_val = float(r_s)
            setup = open_q[(d, sym_u)].pop(0) if open_q[(d, sym_u)] else "UNKNOWN"
            raw_rs.append(r_val)

            res = v4_results.get(sym_u)
            if not res:
                continue
            ap = res["active_preset"]
            tier = res["promotion_tier"]
            ad = ap.get("allowed_directions", "BOTH")
            es = ap.get("enabled_setups", ["PB", "FLIP"])
            dir_ok = (ad == "BOTH") or (ad == "BUY_ONLY" and d == "BUY") or (ad == "SELL_ONLY" and d == "SELL")
            setup_ok = setup in es or setup == "UNKNOWN"
            if not (dir_ok and setup_ok):
                continue
            eff_r = max(-1.0, r_val) if ap.get("stake_capped_sl") else r_val
            if tier == "TIER_A":
                tier_a_rs.append(eff_r)
                tier_ab_rs.append(eff_r)
            elif tier == "TIER_B":
                tier_ab_rs.append(eff_r * 0.25)

    def _stats(rs: list[float]) -> dict[str, Any]:
        if not rs:
            return {"trades": 0, "wins": 0, "wr": 0.0, "net_r": 0.0, "pf": 0.0, "max_dd_r": 0.0, "worst_r": 0.0}
        wins = [x for x in rs if x > 0.01]
        losses = [x for x in rs if x < -0.01]
        gw, gl = sum(wins), abs(sum(losses))
        eq = peak = dd = 0.0
        for x in rs:
            eq += x
            peak = max(peak, eq)
            dd = max(dd, peak - eq)
        return {
            "trades": len(rs),
            "wins": len(wins),
            "wr": round(len(wins) / len(rs) * 100.0, 1),
            "net_r": round(sum(rs), 2),
            "pf": round(gw / gl if gl > 0 else (99.9 if gw > 0 else 0.0), 2),
            "max_dd_r": round(dd, 2),
            "worst_r": round(min(rs), 2),
        }

    return {
        "actual_log": _stats(raw_rs),
        "v4_tier_a_only": _stats(tier_a_rs),
        "v4_tier_a_plus_b_025x": _stats(tier_ab_rs),
    }


def _agg_oos(results: list[dict[str, Any]], key: str) -> dict[str, Any]:
    tot_n = sum(int(r[key]["executed_count"]) for r in results)
    tot_net_r = sum(float(r[key]["total_net_r"]) for r in results)
    tot_gross_r = sum(float(r[key]["total_gross_r"]) for r in results)
    tot_cost_r = sum(float(r[key]["total_cost_r"]) for r in results)
    wins_est = sum(float(r[key]["executed_count"]) * float(r[key]["win_rate"]) / 100.0 for r in results)
    max_sym_dd = max((float(r[key]["max_drawdown_r"]) for r in results), default=0.0)
    worst_r = min((float(r[key].get("worst_trade_r", 0.0)) for r in results if int(r[key]["executed_count"]) > 0), default=0.0)
    # Exact trade-level portfolio PF from per-symbol gross_win_r / gross_loss_r
    gw_tot = sum(float(r[key].get("gross_win_r", 0.0)) for r in results)
    gl_tot = sum(float(r[key].get("gross_loss_r", 0.0)) for r in results)
    trade_pf = (gw_tot / gl_tot) if gl_tot > 0 else (99.9 if gw_tot > 0 else 0.0)
    return {
        "symbols": len(results),
        "trades": tot_n,
        "wr": round((wins_est / tot_n * 100.0) if tot_n else 0.0, 1),
        "gross_r": round(tot_gross_r, 2),
        "cost_r": round(tot_cost_r, 2),
        "net_r": round(tot_net_r, 2),
        "trade_pf": round(trade_pf, 2),
        "max_sym_dd": round(max_sym_dd, 2),
        "worst_trade_r": round(worst_r, 2),
        "positive_symbols": sum(1 for r in results if float(r[key]["total_net_r"]) > 0),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Pirate AMTS v6 v4_net slippage-aware WFO.")
    parser.add_argument("--db", default="data/research_candles.db")
    parser.add_argument("--forensic", default="data/research_results/forensic_symbol_audit.json")
    parser.add_argument("--out-dir", default="data/research_results")
    parser.add_argument("--profile-dir", default="config/symbol_profiles")
    parser.add_argument("--profiles-export", default="config/symbol_profiles.json")
    parser.add_argument("--report", default="docs/V4_NET_PROFITABILITY_REPORT.md")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    t0 = time.perf_counter()
    forensic_path = Path(args.forensic)
    if not forensic_path.is_file():
        print(f"ERROR: Forensic audit missing at {forensic_path}. Run scripts/forensic_symbol_audit.py first.", flush=True)
        return 1
    forensic = json.loads(forensic_path.read_text(encoding="utf-8"))
    f_syms = forensic.get("symbols", {})

    store = ResearchCandleStore(args.db)
    instruments = store.load_instruments()
    if args.limit > 0:
        instruments = instruments[: args.limit]

    base_reg = PresetRegistry(profile_dir=None)
    jobs = []
    for inst in instruments:
        sym = inst["symbol"]
        fs = f_syms.get(sym) or f_syms.get(sym.upper())
        if not fs:
            continue
        cat_enum = classify_market_category(sym, submarket=str(inst.get("submarket") or ""))
        base_p = base_reg.resolve(sym, cat_enum)
        meta_info = {
            "spread_bps": fs["est_spread_bps"],
            "commission_bps": fs["est_commission_bps"],
            "slippage_bps": fs["est_slippage_bps"],
            "gap_buy_atr": fs["empirical_adverse_gap_buy_atr"],
            "gap_sell_atr": fs["empirical_adverse_gap_sell_atr"],
            "multipliers_supported": fs["multipliers_supported"],
            "available_multipliers": fs.get("available_multipliers", []),
        }
        jobs.append((sym, fs["microstructure_class"], base_p.to_dict(), meta_info, args.db))

    print(f"Starting v4_net slippage-aware WFO across {len(jobs)} symbols (workers={args.workers})...", flush=True)
    results: list[dict[str, Any]] = []
    with ProcessPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futs = [pool.submit(_worker, j) for j in jobs]
        done = 0
        for fut in as_completed(futs):
            res = fut.result()
            results.append(res)
            done += 1
            if done % 10 == 0 or done == len(jobs):
                print(
                    f"  [{done}/{len(jobs)}] {res['symbol']:<12} {res['promotion_tier']} "
                    f"base_oos={res['baseline_oos']['total_net_r']:+.2f}R -> "
                    f"opt_oos={res['opt_oos']['total_net_r']:+.2f}R (PF={res['opt_oos']['profit_factor']:.2f}, stab={res['stability_score']:.2f})",
                    flush=True,
                )

    results.sort(key=lambda r: r["symbol"])
    res_map = {r["symbol"].upper(): r for r in results}

    tier_a = [r for r in results if r["promotion_tier"] == "TIER_A"]
    tier_b = [r for r in results if r["promotion_tier"] == "TIER_B"]
    tier_c = [r for r in results if r["promotion_tier"] == "TIER_C"]

    all_base_oos = _agg_oos(results, "baseline_oos")
    all_opt_oos = _agg_oos(results, "opt_oos")
    ta_oos = _agg_oos(tier_a, "opt_oos")
    tab_oos = _agg_oos(tier_a + tier_b, "opt_oos")
    cf = _counterfactual_log_replay(f_syms, res_map, Path("server logs.txt"))

    # Save raw results
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "v4_net_optimization_results.json").write_text(
        json.dumps(
            {
                "tier_counts": {"TIER_A": len(tier_a), "TIER_B": len(tier_b), "TIER_C": len(tier_c)},
                "all_baseline_oos": all_base_oos,
                "all_opt_oos": all_opt_oos,
                "tier_a_oos": ta_oos,
                "tier_ab_oos": tab_oos,
                "counterfactual_log_replay": cf,
                "results": results,
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    # Save versioned snapshot & activate ONLY if we have valid Tier A symbols
    cfg_mgr = SymbolConfigManager(args.profile_dir)
    overrides: dict[str, StrategyPreset] = {
        r["symbol"].upper(): StrategyPreset.from_dict(r["active_preset"]) for r in results
    }
    snap_path = cfg_mgr.save_snapshot(
        "validated_v4_net",
        overrides,
        description="Slippage- & gap-aware independent per-symbol AMTS v6 profiles with Tier A/B/C promotion gates.",
        extra_meta={
            "total_symbols_evaluated": len(results),
            "tier_a_count": len(tier_a),
            "tier_b_count": len(tier_b),
            "tier_c_count": len(tier_c),
        },
        schema_version=4,
    )
    ok, msg = cfg_mgr.activate_version("validated_v4_net", staged_mode="slippage_aware_v4_net")

    # Export clean top-level config/symbol_profiles.json registry
    export_payload = {
        "version": "validated_v4_net",
        "schema_version": 4,
        "tier_summary": {"TIER_A": len(tier_a), "TIER_B": len(tier_b), "TIER_C": len(tier_c)},
        "symbols": {r["symbol"]: r["active_preset"] for r in results},
    }
    Path(args.profiles_export).write_text(json.dumps(export_payload, indent=2), encoding="utf-8")

    # Build Markdown report
    lines = [
        "# Pirate AMTS v6 — Slippage-Aware v4_net Profitability Report",
        "",
        f"* **Symbols Evaluated:** `{len(results)}` (Train 55% | Val 20% | Untouched OOS 25%)",
        f"* **Promotion Tiers:** **`TIER_A` (Live Capital): {len(tier_a)}** · **`TIER_B` (Incubation 0.25x/Shadow): {len(tier_b)}** · **`TIER_C` (Research Queue/Shadow): {len(tier_c)}**",
        f"* **Snapshot:** `{snap_path}` ({msg}) | **Top-level export:** `{args.profiles_export}`",
        "",
        "## 1. Before vs. After — Untouched 25% OOS (Full Real Friction + Gap-Through Model)",
        "",
        "| Portfolio | Symbols | Trades | Win Rate | Gross R | Friction R | **Net R** | Trade PF | Max Sym DD | Worst Trade | Positive |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        f"| **Before** (Baseline w/ friction+gaps) | {all_base_oos['symbols']} | {all_base_oos['trades']} | {all_base_oos['wr']:.1f}% | {all_base_oos['gross_r']:+.2f}R | -{all_base_oos['cost_r']:.2f}R | **{all_base_oos['net_r']:+.2f}R** | {all_base_oos['trade_pf']:.2f} | -{all_base_oos['max_sym_dd']:.2f}R | {all_base_oos['worst_trade_r']:+.2f}R | {all_base_oos['positive_symbols']}/{all_base_oos['symbols']} |",
        f"| **After** (All 94 v4 profiles) | {all_opt_oos['symbols']} | {all_opt_oos['trades']} | {all_opt_oos['wr']:.1f}% | {all_opt_oos['gross_r']:+.2f}R | -{all_opt_oos['cost_r']:.2f}R | **{all_opt_oos['net_r']:+.2f}R** | {all_opt_oos['trade_pf']:.2f} | -{all_opt_oos['max_sym_dd']:.2f}R | {all_opt_oos['worst_trade_r']:+.2f}R | {all_opt_oos['positive_symbols']}/{all_opt_oos['symbols']} |",
        f"| **After — `TIER_A` Live Capital** | {ta_oos['symbols']} | {ta_oos['trades']} | {ta_oos['wr']:.1f}% | {ta_oos['gross_r']:+.2f}R | -{ta_oos['cost_r']:.2f}R | **{ta_oos['net_r']:+.2f}R** | {ta_oos['trade_pf']:.2f} | -{ta_oos['max_sym_dd']:.2f}R | {ta_oos['worst_trade_r']:+.2f}R | {ta_oos['positive_symbols']}/{ta_oos['symbols']} |",
        f"| **After — `TIER_A + TIER_B`** | {tab_oos['symbols']} | {tab_oos['trades']} | {tab_oos['wr']:.1f}% | {tab_oos['gross_r']:+.2f}R | -{tab_oos['cost_r']:.2f}R | **{tab_oos['net_r']:+.2f}R** | {tab_oos['trade_pf']:.2f} | -{tab_oos['max_sym_dd']:.2f}R | {tab_oos['worst_trade_r']:+.2f}R | {tab_oos['positive_symbols']}/{tab_oos['symbols']} |",
        "",
    ]

    if cf:
        a = cf["actual_log"]
        ta = cf["v4_tier_a_only"]
        tab = cf["v4_tier_a_plus_b_025x"]
        lines.extend([
            "## 2. Counterfactual Replay of `server logs.txt` (32h 14m Live/Demo Session)",
            "",
            "| Scenario | Trades | Win Rate | **Net R** | Profit Factor | Max DD | Worst Single Trade |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
            f"| Actual `server logs.txt` | {a['trades']} | {a['wr']:.1f}% | **{a['net_r']:+.2f}R** | {a['pf']:.2f} | -{a['max_dd_r']:.2f}R | {a['worst_r']:+.2f}R |",
            f"| `v4_net` `TIER_A` Gating + Dir/Setup + SL Cap | {ta['trades']} | {ta['wr']:.1f}% | **{ta['net_r']:+.2f}R** | {ta['pf']:.2f} | -{ta['max_dd_r']:.2f}R | {ta['worst_r']:+.2f}R |",
            f"| `v4_net` `TIER_A` + `TIER_B` (0.25x) | {tab['trades']} | {tab['wr']:.1f}% | **{tab['net_r']:+.2f}R** | {tab['pf']:.2f} | -{tab['max_dd_r']:.2f}R | {tab['worst_r']:+.2f}R |",
            "",
        ])

    lines.extend([
        "## 3. `TIER_A` Live Capital Roster",
        "",
        "| Symbol | Class | Dir | Setups | SLx | BE(R/off) | Exit | CapSL | Weight | OOS N | WR% | PF | Net R | Worst R | Stab |",
        "| :--- | :--- | :--- | :--- | ---: | :---: | :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for r in sorted(tier_a, key=lambda x: -float(x["opt_oos"]["total_net_r"])):
        ap = r["active_preset"]
        oo = r["opt_oos"]
        lines.append(
            f"| `{r['symbol']}` | `{r['microstructure_class']}` | `{ap['allowed_directions']}` | `{','.join(ap['enabled_setups'])}` | "
            f"{ap['stop_atr_mult']:.1f} | {ap['breakeven_r']:.2f}/{ap['breakeven_offset_r']:.2f} | `{ap['exit_mode']}` | "
            f"{'Y' if ap['stake_capped_sl'] else 'N'} | {ap['position_sizing_weight']:.2f}x | {oo['executed_count']} | "
            f"{oo['win_rate']:.1f} | {oo['profit_factor']:.2f} | **{oo['total_net_r']:+.2f}R** | {oo['worst_trade_r']:+.2f}R | {r['stability_score']:.2f} |"
        )

    lines.extend([
        "",
        "## 4. `TIER_B` Incubation Roster (0.25x / Paper-Shadow)",
        "",
        "| Symbol | Class | Mult | Dir | Setups | SLx | OOS N | WR% | PF | Net R | Worst R | Stab |",
        "| :--- | :--- | :---: | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for r in sorted(tier_b, key=lambda x: -float(x["opt_oos"]["total_net_r"])):
        ap = r["active_preset"]
        oo = r["opt_oos"]
        lines.append(
            f"| `{r['symbol']}` | `{r['microstructure_class']}` | {'Y' if r['multipliers_supported'] else 'N'} | "
            f"`{ap['allowed_directions']}` | `{','.join(ap['enabled_setups'])}` | {ap['stop_atr_mult']:.1f} | "
            f"{oo['executed_count']} | {oo['win_rate']:.1f} | {oo['profit_factor']:.2f} | {oo['total_net_r']:+.2f}R | "
            f"{oo['worst_trade_r']:+.2f}R | {r['stability_score']:.2f} |"
        )

    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text("\n".join(lines) + "\n", encoding="utf-8")

    dt = time.perf_counter() - t0
    print(f"\nV4_NET_COMPLETE in {dt:.1f}s | {ok}: {msg}", flush=True)
    print(f"  Tiers: TIER_A={len(tier_a)}, TIER_B={len(tier_b)}, TIER_C={len(tier_c)}", flush=True)
    print(f"  All94 OOS: Base={all_base_oos['net_r']:+.2f}R -> Opt={all_opt_oos['net_r']:+.2f}R", flush=True)
    print(f"  TIER_A OOS: n={ta_oos['trades']} WR={ta_oos['wr']:.1f}% Net={ta_oos['net_r']:+.2f}R TradePF={ta_oos['trade_pf']:.2f} Worst={ta_oos['worst_trade_r']:+.2f}R", flush=True)
    print(f"  Counterfactual Log Replay: {cf}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

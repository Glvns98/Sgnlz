#!/usr/bin/env python3
"""Forex, Metals, FX/Gold Baskets & Crypto Multi-Timeframe (15m/1H) WFO Pipeline.

Stages:
  A) Measure EXACT live Deriv Multiplier commissions via public WS `proposal` (paced + RateLimit retry).
  B) Collect paginated 15m (900s) and 1H (3600s) historical candles into `data/research_candles.db`.
  C) Run strict untouched-OOS `optimize_forex_metals_mtf` across all 36 FX/Metals/Baskets/Crypto symbols
     with `allowed_directions = "BOTH"`, London/NY session filters, and real live Deriv commissions.
  D) Safely merge the 36 updated profiles into `config/symbol_profiles/validated_v4_net.json`
     (leaving all 58 non-FX/Metals/Crypto synthetic & OTC profiles untouched!), recompute canonical
     checksum, sync `config/symbol_profiles.json`, and emit `docs/FOREX_METALS_MTF_REPORT.md`.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import ssl
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import websockets

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config.presets import PresetRegistry  # noqa: E402
from backend.config.symbol_configs import SymbolConfigManager  # noqa: E402
from backend.core.formatting import classify_market_category  # noqa: E402
from backend.core.models import StrategyPreset  # noqa: E402
from backend.research.data_collector import ResearchCandleStore, _fetch_paginated  # noqa: E402
from backend.research.data_integrity import clean_and_audit_candles  # noqa: E402
from backend.research.slippage_wfo import optimize_forex_metals_mtf  # noqa: E402

WS_URL = "wss://api.derivws.com/trading/v1/options/ws/public"


def _is_target_symbol(symbol: str) -> bool:
    s = symbol.upper()
    return s.startswith(("FRX", "WLD", "CRY"))


def _subcat(sym: str) -> str:
    s = sym.upper()
    if s.startswith("CRY"):
        return "CRYPTO"
    if s == "WLDXAU":
        return "GOLD_BASKET"
    if s.startswith("WLD"):
        return "FX_BASKET"
    if s in ("FRXXAUUSD", "FRXXAGUSD", "FRXXPDUSD", "FRXXPTUSD"):
        return "METAL"
    return "FOREX"


async def stage_a_probe_commissions(
    target_syms: list[str],
    specs_map: dict[str, dict[str, Any]],
    out_path: Path,
    *,
    refresh: bool = False,
) -> dict[str, dict[str, Any]]:
    if out_path.is_file() and not refresh:
        cached = json.loads(out_path.read_text(encoding="utf-8"))
        if len(cached) >= len(target_syms):
            print(f"[Stage A] Using cached live commissions from {out_path} ({len(cached)} symbols).", flush=True)
            return cached

    results: dict[str, dict[str, Any]] = json.loads(out_path.read_text(encoding="utf-8")) if out_path.is_file() else {}
    to_probe = []
    for sym in target_syms:
        sp = specs_map.get(sym) or specs_map.get(sym.upper()) or {}
        if not sp.get("multipliers_supported"):
            cat = _subcat(sym)
            results[sym] = {
                "symbol": sym,
                "multipliers_supported": False,
                "source": "benchmark_mt5",
                "spread_bps": 0.5 if cat == "METAL" else 0.4,
                "commission_bps": 0.5,
                "slippage_bps": 0.2,
                "probe_multiplier": None,
                "probe_comm_usd": None,
            }
            continue
        if not refresh and sym in results and results[sym].get("source") == "live_deriv_proposal":
            continue
        to_probe.append((sym, sp))

    if to_probe:
        print(f"[Stage A] Probing live Deriv commissions for {len(to_probe)} multiplier-supported symbols...", flush=True)
        ssl_ctx = ssl.create_default_context()
        req_id = 100
        async with websockets.connect(WS_URL, ssl=ssl_ctx, open_timeout=15, ping_interval=25) as ws:
            for idx, (sym, sp) in enumerate(to_probe, start=1):
                mults = sorted(int(m) for m in (sp.get("available_multipliers") or []) if int(m) > 0)
                if not mults:
                    continue
                probe_mult = mults[0]
                canon_sym = str(sp.get("symbol") or sym)
                comm_usd: float | None = None
                for attempt in range(4):
                    await asyncio.sleep(0.40 + 0.5 * attempt)
                    req_id += 1
                    payload = {
                        "proposal": 1,
                        "amount": 10.0,
                        "basis": "stake",
                        "contract_type": "MULTUP",
                        "currency": "USD",
                        "multiplier": probe_mult,
                        "underlying_symbol": canon_sym,
                        "req_id": req_id,
                    }
                    await ws.send(json.dumps(payload))
                    resp = None
                    deadline = time.monotonic() + 15.0
                    while time.monotonic() < deadline:
                        raw = await asyncio.wait_for(ws.recv(), timeout=15.0)
                        msg = json.loads(raw)
                        if isinstance(msg, dict) and msg.get("req_id") == req_id:
                            resp = msg
                            break
                    if not isinstance(resp, dict):
                        continue
                    if "error" in resp:
                        err_code = str((resp["error"] or {}).get("code") or "")
                        err_msg = str((resp["error"] or {}).get("message") or "")
                        if "ratelimit" in err_code.lower() or "rate" in err_msg.lower():
                            await asyncio.sleep(2.5 * (attempt + 1))
                            continue
                        print(f"  [WARN] {canon_sym} x{probe_mult}: {err_msg}", flush=True)
                        break
                    comm_usd = float((resp.get("proposal") or {}).get("commission") or 0.0)
                    break

                cat = _subcat(canon_sym)
                if comm_usd is not None and comm_usd > 0:
                    comm_bps_side = (comm_usd / (10.0 * probe_mult)) * 10_000.0 * 0.5
                    spread_bps = 1.0 if cat == "CRYPTO" else (0.5 if cat == "METAL" else (0.2 if "BASKET" in cat else 0.4))
                    results[canon_sym] = {
                        "symbol": canon_sym,
                        "multipliers_supported": True,
                        "source": "live_deriv_proposal",
                        "spread_bps": spread_bps,
                        "commission_bps": round(comm_bps_side, 3),
                        "slippage_bps": 0.3 if cat == "CRYPTO" else 0.2,
                        "probe_multiplier": probe_mult,
                        "probe_comm_usd": comm_usd,
                    }
                    print(
                        f"  [{idx}/{len(to_probe)}] {canon_sym:<10} x{probe_mult:<4} comm=${comm_usd:.2f} "
                        f"-> {comm_bps_side:.2f} bps/side (RT={comm_bps_side * 2:.2f} bps)",
                        flush=True,
                    )
                else:
                    # Fallback if market closed/rate-limited
                    results.setdefault(
                        canon_sym,
                        {
                            "symbol": canon_sym,
                            "multipliers_supported": True,
                            "source": "fallback_existing",
                            "spread_bps": 0.5 if cat == "METAL" else (1.0 if cat == "CRYPTO" else 0.4),
                            "commission_bps": 3.43 if cat == "CRYPTO" else (1.2 if cat == "FOREX" else 0.8),
                            "slippage_bps": 0.25,
                            "probe_multiplier": probe_mult,
                            "probe_comm_usd": None,
                        },
                    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return results


async def stage_b_collect_mtf_candles(
    target_syms: list[str],
    db_path: str,
    *,
    refresh: bool = False,
    pages_15m: int = 5,
    pages_1h: int = 4,
    workers: int = 4,
) -> dict[str, dict[str, Any]]:
    store = ResearchCandleStore(db_path)
    queue: asyncio.Queue[str] = asyncio.Queue()
    summary: dict[str, dict[str, Any]] = {}
    skipped = 0

    for sym in target_syms:
        c15, _ = store.get_collection_status(sym, 900)
        c60, _ = store.get_collection_status(sym, 3600)
        if not refresh and c15 >= 2500 and c60 >= 1500:
            skipped += 1
            summary[sym] = {"bars_15m": c15, "bars_1h": c60, "cached": True}
        else:
            queue.put_nowait(sym)

    print(
        f"[Stage B] Collecting 15m/1H candles for {queue.qsize()} symbols "
        f"({skipped} cached, workers={workers})...",
        flush=True,
    )
    if queue.empty():
        return summary

    pace_lock = asyncio.Lock()
    last_ts = [0.0]
    ssl_ctx = ssl.create_default_context()
    done_cnt = [0]
    total_q = queue.qsize()
    lock = asyncio.Lock()

    async def _worker(wid: int) -> None:
        ws = None
        try:
            while True:
                try:
                    sym = queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
                for attempt in range(3):
                    try:
                        if ws is None or ws.state.name != "OPEN":
                            ws = await websockets.connect(
                                WS_URL, ssl=ssl_ctx, open_timeout=15, ping_interval=25, max_size=8 * 1024 * 1024
                            )
                        r15, e15 = await _fetch_paginated(ws, sym, 900, pages_15m, pace_lock, last_ts, pace_sec=0.25)
                        n15 = store.save_candles(sym, 900, r15, error=e15)
                        r60, e60 = await _fetch_paginated(ws, sym, 3600, pages_1h, pace_lock, last_ts, pace_sec=0.25)
                        n60 = store.save_candles(sym, 3600, r60, error=e60)
                        d15 = (int(r15[-1]["epoch"]) - int(r15[0]["epoch"])) / 86400.0 if len(r15) >= 2 else 0.0
                        d60 = (int(r60[-1]["epoch"]) - int(r60[0]["epoch"])) / 86400.0 if len(r60) >= 2 else 0.0
                        async with lock:
                            done_cnt[0] += 1
                            summary[sym] = {"bars_15m": n15, "days_15m": round(d15, 1), "bars_1h": n60, "days_1h": round(d60, 1)}
                            if done_cnt[0] % 6 == 0 or done_cnt[0] == total_q:
                                print(
                                    f"  [{done_cnt[0]}/{total_q}] {sym:<10} 15m={n15} ({d15:.0f}d) | 1H={n60} ({d60:.0f}d)",
                                    flush=True,
                                )
                        break
                    except Exception as exc:
                        if ws is not None:
                            try:
                                await ws.close()
                            except Exception:
                                pass
                            ws = None
                        if attempt == 2:
                            print(f"  [WARN][W{wid}] {sym} failed: {exc}", flush=True)
                        else:
                            await asyncio.sleep(1.8 * (attempt + 1))
        finally:
            if ws is not None:
                try:
                    await ws.close()
                except Exception:
                    pass

    await asyncio.gather(*[_worker(i) for i in range(max(1, min(workers, total_q)))])
    return summary


def _wfo_worker(args: tuple[str, dict[str, Any], dict[str, Any], dict[str, Any], str]) -> dict[str, Any]:
    sym, base_dict, comm_info, meta_info, db_path = args
    store = ResearchCandleStore(db_path)
    candles_by_tf = {}
    for tf_sec, min_b in ((300, 100), (900, 200), (3600, 200)):
        raw = store.load_raw_candles(sym, tf_sec)
        if raw:
            cleaned, _ = clean_and_audit_candles(sym, raw, tf_sec, min_bars=min_b)
            if cleaned:
                candles_by_tf[tf_sec] = cleaned

    base_p = StrategyPreset.from_dict(base_dict)
    return optimize_forex_metals_mtf(
        sym,
        "FOREX_METALS_OTC",
        base_p,
        candles_by_tf,
        spread_bps=float(comm_info["spread_bps"]),
        commission_bps=float(comm_info["commission_bps"]),
        slippage_bps=float(comm_info["slippage_bps"]),
        gap_buy_atr=float(meta_info.get("gap_buy_atr", 0.0)),
        gap_sell_atr=float(meta_info.get("gap_sell_atr", 0.0)),
        multipliers_supported=bool(meta_info.get("multipliers_supported", False)),
        available_multipliers=list(meta_info.get("available_multipliers") or []),
    )


def _agg(rows: list[dict[str, Any]], key: str) -> dict[str, Any]:
    valid = [r for r in rows if r.get(key) and int(r[key].get("executed_count", 0)) >= 0]
    n = sum(int(r[key].get("executed_count", 0)) for r in valid)
    g = sum(float(r[key].get("total_gross_r", 0.0)) for r in valid)
    c = sum(float(r[key].get("total_cost_r", 0.0)) for r in valid)
    net = sum(float(r[key].get("total_net_r", 0.0)) for r in valid)
    gw = sum(float(r[key].get("gross_win_r", 0.0)) for r in valid)
    gl = sum(float(r[key].get("gross_loss_r", 0.0)) for r in valid)
    pf = (gw / gl) if gl > 0 else (99.9 if gw > 0 else 0.0)
    wins = sum(float(r[key].get("executed_count", 0)) * float(r[key].get("win_rate", 0.0)) / 100.0 for r in valid)
    pos = sum(1 for r in valid if float(r[key].get("total_net_r", 0.0)) > 0.0)
    worst = min((float(r[key].get("worst_trade_r", 0.0)) for r in valid if int(r[key].get("executed_count", 0)) > 0), default=0.0)
    return {
        "symbols": len(rows),
        "trades": n,
        "wr": round((wins / n * 100.0) if n else 0.0, 1),
        "gross_r": round(g, 2),
        "cost_r": round(c, 2),
        "net_r": round(net, 2),
        "trade_pf": round(pf, 2),
        "worst_r": round(worst, 2),
        "pos_syms": pos,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Forex & Metals 15m/1H MTF WFO Pipeline.")
    parser.add_argument("--db", default="data/research_candles.db")
    parser.add_argument("--forensic", default="data/research_results/forensic_symbol_audit.json")
    parser.add_argument("--specs", default="config/symbol_profiles/multiplier_specs.json")
    parser.add_argument("--comm-out", default="data/research_results/live_deriv_commissions.json")
    parser.add_argument("--results-out", default="data/research_results/forex_metals_mtf_results.json")
    parser.add_argument("--profile-dir", default="config/symbol_profiles")
    parser.add_argument("--profiles-export", default="config/symbol_profiles.json")
    parser.add_argument("--report", default="docs/FOREX_METALS_MTF_REPORT.md")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--no-merge", action="store_true")
    args = parser.parse_args()

    t0 = time.perf_counter()
    store = ResearchCandleStore(args.db)
    instruments = store.load_instruments()
    forensic = json.loads(Path(args.forensic).read_text(encoding="utf-8"))
    f_syms = forensic.get("symbols", {})
    raw_specs = json.loads(Path(args.specs).read_text(encoding="utf-8")).get("symbols", {})
    specs_map = {**raw_specs, **{k.upper(): v for k, v in raw_specs.items()}}

    targets = [inst for inst in instruments if _is_target_symbol(inst["symbol"])]
    target_syms = [inst["symbol"] for inst in targets]
    print(f"Found {len(target_syms)} target FX/Metals/Baskets/Crypto symbols.", flush=True)

    # Stage A — Exact live Deriv commissions
    live_comms = asyncio.run(
        stage_a_probe_commissions(target_syms, specs_map, Path(args.comm_out), refresh=args.refresh)
    )
    live_comms_ci = {**live_comms, **{k.upper(): v for k, v in live_comms.items()}}

    # Stage B — Collect paginated 15m + 1H historical candles
    asyncio.run(stage_b_collect_mtf_candles(target_syms, args.db, refresh=args.refresh))

    # Stage C — Parallel MTF WFO
    base_reg = PresetRegistry(profile_dir=None)
    jobs = []
    for inst in targets:
        sym = inst["symbol"]
        fs = f_syms.get(sym) or f_syms.get(sym.upper()) or {}
        ci = live_comms_ci.get(sym) or live_comms_ci.get(sym.upper())
        if not ci:
            continue
        cat_enum = classify_market_category(sym, submarket=str(inst.get("submarket") or ""))
        base_p = base_reg.resolve(sym, cat_enum)
        meta_info = {
            "gap_buy_atr": float(fs.get("empirical_adverse_gap_buy_atr", 0.0)),
            "gap_sell_atr": float(fs.get("empirical_adverse_gap_sell_atr", 0.0)),
            "multipliers_supported": bool(ci.get("multipliers_supported", False)),
            "available_multipliers": list((specs_map.get(sym) or specs_map.get(sym.upper()) or {}).get("available_multipliers") or []),
        }
        jobs.append((sym, base_p.to_dict(), ci, meta_info, args.db))

    print(f"[Stage C] Running MTF (15m/1H) WFO on {len(jobs)} symbols (workers={args.workers})...", flush=True)
    results: list[dict[str, Any]] = []
    with ProcessPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futs = [pool.submit(_wfo_worker, j) for j in jobs]
        done = 0
        for fut in as_completed(futs):
            res = fut.result()
            results.append(res)
            done += 1
            if done % 6 == 0 or done == len(jobs):
                oo = res["opt_oos"]
                print(
                    f"  [{done}/{len(jobs)}] {res['symbol']:<10} {res['chosen_tf_sec']//60:>2}m {res['promotion_tier']:<6} "
                    f"OOS={oo.get('total_net_r', 0):+6.2f}R PF={oo.get('profit_factor', 0):4.2f} n={oo.get('executed_count', 0):<2} "
                    f"cost/t={res['avg_oos_cost_r']:.2f}R",
                    flush=True,
                )

    results.sort(key=lambda r: r["symbol"])
    Path(args.results_out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.results_out).write_text(json.dumps({"results": results}, indent=2), encoding="utf-8")

    # Stage D — Safe merge into validated_v4_net.json (preserve all 58 synthetic/OTC symbols untouched!)
    old_v4_path = Path(args.profile_dir) / "validated_v4_net.json"
    old_v4 = json.loads(old_v4_path.read_text(encoding="utf-8"))
    old_overrides = old_v4.get("overrides", {})
    old_res_map = {r["symbol"].upper(): r for r in results}

    merged_overrides: dict[str, StrategyPreset] = {}
    kept_count = 0
    for sym_u, p_dict in old_overrides.items():
        if sym_u in old_res_map:
            merged_overrides[sym_u] = StrategyPreset.from_dict(old_res_map[sym_u]["active_preset"])
        else:
            merged_overrides[sym_u] = StrategyPreset.from_dict(p_dict)
            kept_count += 1

    tier_a_all = sum(1 for p in merged_overrides.values() if p.promotion_tier == "TIER_A")
    tier_b_all = sum(1 for p in merged_overrides.values() if p.promotion_tier == "TIER_B")
    tier_c_all = sum(1 for p in merged_overrides.values() if p.promotion_tier == "TIER_C")

    if not args.no_merge:
        cfg_mgr = SymbolConfigManager(args.profile_dir)
        snap_path = cfg_mgr.save_snapshot(
            "validated_v4_net",
            merged_overrides,
            description="Slippage- & gap-aware independent per-symbol AMTS v6 profiles (synthetics 5m + FX/Metals/Crypto 15m/1H MTF).",
            extra_meta={
                "total_symbols_evaluated": len(merged_overrides),
                "tier_a_count": tier_a_all,
                "tier_b_count": tier_b_all,
                "tier_c_count": tier_c_all,
                "mtf_forex_metals_updated": len(results),
            },
            schema_version=4,
        )
        cfg_mgr.activate_version("validated_v4_net", staged_mode="slippage_aware_v4_net_mtf")
        export_payload = {
            "version": "validated_v4_net",
            "schema_version": 4,
            "tier_summary": {"TIER_A": tier_a_all, "TIER_B": tier_b_all, "TIER_C": tier_c_all},
            "symbols": {k: v.to_dict() for k, v in sorted(merged_overrides.items())},
        }
        Path(args.profiles_export).write_text(json.dumps(export_payload, indent=2), encoding="utf-8")
        print(
            f"[Stage D] Merged {len(results)} MTF profiles (kept {kept_count} synthetic/OTC untouched) -> {snap_path} "
            f"| New Tiers: A={tier_a_all} B={tier_b_all} C={tier_c_all}",
            flush=True,
        )

    # Generate honest comparison report
    agg_5m = _agg(results, "baseline_5m_oos")
    agg_mtf = _agg(results, "opt_oos")
    fx_only = [r for r in results if _subcat(r["symbol"]) in ("FOREX", "METAL", "FX_BASKET", "GOLD_BASKET")]
    fx_5m = _agg(fx_only, "baseline_5m_oos")
    fx_mtf = _agg(fx_only, "opt_oos")
    crypto_only = [r for r in results if _subcat(r["symbol"]) == "CRYPTO"]

    lines = [
        "# Forex, Metals, Baskets & Crypto — Multi-Timeframe (15m/1H) WFO Report",
        "",
        f"* **Symbols Evaluated:** `{len(results)}` (`34` FX/Metals/Baskets + `{len(crypto_only)}` Crypto) · `allowed_directions=\"BOTH\"` enforced on ALL symbols.",
        f"* **Timeframes Tested (IS only):** `15m / 1H HTF` and `1H / 4H HTF` with 5 London/NY/24-5 session filters (`allow_weekends=False`).",
        f"* **Updated Full 94-Symbol Portfolio Tiers:** **`TIER_A={tier_a_all}`** · **`TIER_B={tier_b_all}`** · **`TIER_C={tier_c_all}`**",
        "",
        "## 1. Before (5m Baseline) vs. After (15m/1H MTF + Session + Exact Live Fees) — Untouched 25% OOS",
        "",
        "| Cohort | Trades | Win Rate | Gross R | Cost Drag R | **Net R** | Trade PF | Worst Trade | Positive |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        f"| **FX/Metals/Baskets — 5m Baseline** | {fx_5m['trades']} | {fx_5m['wr']:.1f}% | {fx_5m['gross_r']:+.2f}R | -{fx_5m['cost_r']:.2f}R | **{fx_5m['net_r']:+.2f}R** | {fx_5m['trade_pf']:.2f} | {fx_5m['worst_r']:+.2f}R | {fx_5m['pos_syms']}/{fx_5m['symbols']} |",
        f"| **FX/Metals/Baskets — 15m/1H MTF** | {fx_mtf['trades']} | {fx_mtf['wr']:.1f}% | {fx_mtf['gross_r']:+.2f}R | -{fx_mtf['cost_r']:.2f}R | **{fx_mtf['net_r']:+.2f}R** | {fx_mtf['trade_pf']:.2f} | {fx_mtf['worst_r']:+.2f}R | {fx_mtf['pos_syms']}/{fx_mtf['symbols']} |",
        f"| **All 36 (incl. Crypto) — 5m** | {agg_5m['trades']} | {agg_5m['wr']:.1f}% | {agg_5m['gross_r']:+.2f}R | -{agg_5m['cost_r']:.2f}R | **{agg_5m['net_r']:+.2f}R** | {agg_5m['trade_pf']:.2f} | {agg_5m['worst_r']:+.2f}R | {agg_5m['pos_syms']}/{agg_5m['symbols']} |",
        f"| **All 36 (incl. Crypto) — MTF** | {agg_mtf['trades']} | {agg_mtf['wr']:.1f}% | {agg_mtf['gross_r']:+.2f}R | -{agg_mtf['cost_r']:.2f}R | **{agg_mtf['net_r']:+.2f}R** | {agg_mtf['trade_pf']:.2f} | {agg_mtf['worst_r']:+.2f}R | {agg_mtf['pos_syms']}/{agg_mtf['symbols']} |",
        "",
        "## 2. Exact Measured Live Deriv Multiplier Commissions vs. Old Estimates",
        "",
        "| Symbol | Subtype | Mult OK | Old Est (bps/s) | **Live Deriv (bps/s)** | Round-Trip (bps) | Probe Mult / Fee |",
        "| :--- | :--- | :---: | ---: | ---: | ---: | :--- |",
    ]
    for r in results:
        sym = r["symbol"]
        ci = live_comms_ci.get(sym) or live_comms_ci.get(sym.upper()) or {}
        fs = f_syms.get(sym) or f_syms.get(sym.upper()) or {}
        old_bps = float(fs.get("est_commission_bps", 0.0))
        new_bps = float(ci.get("commission_bps", 0.0))
        pm = ci.get("probe_multiplier")
        pc = ci.get("probe_comm_usd")
        probe_txt = f"x{pm} / ${pc:.2f}" if (pm and pc is not None) else ci.get("source", "-")
        lines.append(
            f"| `{sym}` | `{_subcat(sym)}` | {'Y' if ci.get('multipliers_supported') else 'N'} | "
            f"{old_bps:.2f} | **{new_bps:.2f}** | {new_bps * 2:.2f} | {probe_txt} |"
        )

    lines.extend([
        "",
        "## 3. Per-Symbol MTF Out-of-Sample Results (Sorted by Net R)",
        "",
        "| Symbol | Subtype | Tier | Mult | TF | Session | Setups | OOS N | Gross R | Cost R | **Net R** | PF | Cost/t | Stab |",
        "| :--- | :--- | :---: | :---: | :---: | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for r in sorted(results, key=lambda x: -float(x["opt_oos"].get("total_net_r", -999))):
        ap = r["active_preset"]
        oo = r["opt_oos"]
        sess = f"{ap['session_windows']} {ap['session_tz']}" if ap.get("use_session") else "24/5"
        lines.append(
            f"| `{r['symbol']}` | `{_subcat(r['symbol'])}` | **`{r['promotion_tier']}`** | "
            f"{'Y' if r['multipliers_supported'] else 'N'} | `{ap['execution_tf_sec']//60}m` | `{sess}` | "
            f"`{','.join(ap['enabled_setups'])}` | {oo.get('executed_count', 0)} | "
            f"{oo.get('total_gross_r', 0):+.2f}R | -{oo.get('total_cost_r', 0):.2f}R | "
            f"**{oo.get('total_net_r', 0):+.2f}R** | {oo.get('profit_factor', 0):.2f} | "
            f"{r['avg_oos_cost_r']:.2f}R | {r['stability_score']:.2f} |"
        )

    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Report written: {args.report} (total elapsed {time.perf_counter() - t0:.1f}s)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

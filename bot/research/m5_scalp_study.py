"""Empirical M5 SL / TP / R:R & Anti-Martingale Position-Sizing Calibration Study.

Fits per-symbol Empirical Bayes shrunk scalping parameters strictly on the
Train+Val split (0%-70%) of ``data/study_5m_cache/`` using directionally
symmetric cohort models, updates ``config/symbols.yaml`` in-place, and
verifies untouched Out-of-Sample (70%-100%) performance (both barrier replay
and ``HistoricalReplayEngine`` ``DYNAMIC_MANAGEMENT``).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from bot.backtest.replay import HistoricalReplayEngine, load_candles_from_csv
from bot.config.settings import EngineSettings, ManagementSettings, SignalEngineSettings
from bot.core.enums import ManagementPolicy
from bot.deriv.discovery import SUBMARKET_ROUTING, routing_for
from bot.indicators.early_trend import (
    EarlyTrendConfig,
    compute_early_trend,
    early_trend_config_for_submarket,
)
from bot.research.common import COHORT_REAL, SymbolDataset, load_universe
from bot.strategy.early_trend_signals import _STYLE_MODULATORS

_STYLE_NAMES = (
    "PULLBACK_RESUMPTION",
    "SWEEP_REVERSAL",
    "EXHAUSTION_TURN",
    "EARLY_IGNITION",
)


def _score_df(df_et, cfg: EarlyTrendConfig) -> tuple[np.ndarray, np.ndarray]:
    cols = [
        df_et[c].to_numpy(dtype=np.float64)
        for c in (
            "kalman_vel_z",
            "kalman_acc_z",
            "roc_accel",
            "cusum_signed",
            "vol_expansion",
            "vol_delta",
            "clv_impulse",
            "struct_bos",
            "sweep_reject",
            "overextension_z",
            "ext_12",
            "ker_12",
            "causal_vr_regime",
            "causal_persistence",
        )
    ]
    vr, pi, roc_a, ext, cus = cols[12], cols[13], cols[2], cols[9], cols[3]
    cols.extend([roc_a * vr, ext * np.abs(ext), pi * ext, pi * cus])
    X = np.column_stack(cols)
    Xs = (X - np.asarray(cfg.mu)) / np.asarray(cfg.sd)
    pl = 1.0 / (1.0 + np.exp(-np.clip(Xs @ np.asarray(cfg.w_long) + cfg.b_long, -15.0, 15.0)))
    ps = 1.0 / (1.0 + np.exp(-np.clip(Xs @ np.asarray(cfg.w_short) + cfg.b_short, -15.0, 15.0)))
    pr = cfg.ridge_b + Xs @ np.asarray(cfg.ridge_w)
    return pl - ps, pr


def _extract_signals(
    ds: SymbolDataset,
    df_et,
    edge: np.ndarray,
    pred_r6: np.ndarray,
    start_i: int,
    end_i: int,
    *,
    th: float = 0.055,
    gap: int = 2,
    horizon: int = 16,
) -> list[tuple[int, int, float, float, str]]:
    kv = df_et["kalman_vel_z"].to_numpy()
    ov = df_et["overextension_z"].to_numpy()
    sw = df_et["sweep_reject"].to_numpy()
    e12 = df_et["ext_12"].to_numpy()
    sigs: list[tuple[int, int, float, float, str]] = []
    last_i = -999
    last_d = 0
    for i in range(max(46, start_i), min(end_i, ds.n - horizon - 2)):
        el = float(edge[i])
        pel = float(edge[i - 1])
        pr = float(pred_r6[i])
        d = 1 if (el >= th and pel < th and pr > 0.0) else (-1 if (-el >= th and -pel < th and pr < 0.0) else 0)
        if d == 0:
            continue
        if d == last_d and (i - last_i) < gap:
            continue
        last_i = i
        last_d = d
        if d * kv[i] >= 0.45 and d * ov[i] <= 0.40 and abs(sw[i]) < 0.25:
            style = "PULLBACK_RESUMPTION"
        elif d * sw[i] >= 0.25:
            style = "SWEEP_REVERSAL"
        elif d * e12[i] <= -0.75:
            style = "EXHAUSTION_TURN"
        else:
            style = "EARLY_IGNITION"
        sigs.append((i, d, abs(el), abs(pr), style))
    return sigs


def _calibrate_symbol(
    ds: SymbolDataset,
    df_et,
    edge: np.ndarray,
    pred_r6: np.ndarray,
) -> dict[str, Any]:
    route = SUBMARKET_ROUTING.get(ds.submarket) or routing_for(ds.market, ds.submarket)
    prior_sl = float(route.atr_stop_multiple)
    prior_tp = float(route.scalp_take_profit_r)

    sigs_tv = _extract_signals(ds, df_et, edge, pred_r6, 46, ds.val_end)
    atr = df_et["atr"].to_numpy(dtype=np.float64)
    o = ds.open
    hi = ds.high
    lo = ds.low

    mfes: list[float] = []
    win_maes: list[float] = []
    for i, d, _, _, _ in sigs_tv:
        entry = o[i + 1]
        a = max(atr[i], 1e-12)
        hw = hi[i + 1 : i + 17]
        lw = lo[i + 1 : i + 17]
        fav = (hw - entry) / a if d == 1 else (entry - lw) / a
        adv = (entry - lw) / a if d == 1 else (hw - entry) / a
        mfe_max = float(fav.max())
        idx_max = int(np.argmax(fav))
        mfes.append(mfe_max)
        if mfe_max >= 1.6:
            win_maes.append(float(adv[: idx_max + 1].max()))

    n_obs = len(mfes)
    n_win = len(win_maes)
    atr_bps = float(np.median((atr[45 : ds.val_end] / np.maximum(ds.close[45 : ds.val_end], 1e-9)) * 10000.0))
    rt_cost_bps = ds.realistic_cost_bps_per_side * 2.0
    cost_atr = rt_cost_bps / max(atr_bps, 1e-9)

    w_sl = n_win / (n_win + 60.0) if n_win >= 10 else 0.0
    w_tp = n_obs / (n_obs + 80.0) if n_obs >= 20 else 0.0

    emp_sl = float(np.quantile(win_maes, 0.80)) + 0.18 if n_win >= 10 else prior_sl
    emp_sl = max(emp_sl, min(2.40, cost_atr * 2.2))
    sl_shrunk = round(max(1.30, min(2.45, (1.0 - w_sl) * prior_sl + w_sl * emp_sl)), 2)

    emp_mfe_p65 = float(np.quantile(mfes, 0.65)) if n_obs >= 20 else (prior_sl * prior_tp)
    emp_tp_r = emp_mfe_p65 / max(sl_shrunk, 0.5)
    tp_shrunk = round(max(1.25, min(2.10, (1.0 - w_tp) * prior_tp + w_tp * emp_tp_r)), 2)

    trailing_factor = round(max(1.05, min(1.40, sl_shrunk * 0.65)), 2)
    risk_mult = round(max(0.80, min(1.05, 1.05 - 0.18 * cost_atr)), 2)

    return {
        "symbol": ds.symbol,
        "asset_class": ds.asset_class,
        "cohort": ds.cohort,
        "submarket": ds.submarket,
        "prior_sl_atr": prior_sl,
        "prior_tp_r": prior_tp,
        "atr_stop_multiple": sl_shrunk,
        "scalp_take_profit_r": tp_shrunk,
        "trailing_factor": trailing_factor,
        "risk_multiplier": risk_mult,
        "cost_per_atr": round(cost_atr, 3),
        "med_atr_bps": round(atr_bps, 2),
        "tv_signals": n_obs,
        "tv_winners": n_win,
    }


def _eval_oos_symbol(
    ds: SymbolDataset,
    df_et,
    edge: np.ndarray,
    pred_r6: np.ndarray,
    *,
    base_sl: float,
    base_tp: float,
    use_new: bool,
) -> list[dict[str, Any]]:
    sigs = _extract_signals(ds, df_et, edge, pred_r6, ds.val_end, ds.n)
    atr = df_et["atr"].to_numpy(dtype=np.float64)
    o = ds.open
    hi = ds.high
    lo = ds.low
    cl = ds.close
    rt_cost = (ds.realistic_cost_bps_per_side * 2.0) / 10000.0
    out: list[dict[str, Any]] = []

    for i, d, abs_el, _, style in sigs:
        entry = o[i + 1]
        a = max(atr[i], 1e-12)
        if use_new:
            sf, tf = _STYLE_MODULATORS.get(style, (1.0, 1.0))
            sl_m = max(1.25, min(2.50, base_sl * sf))
            tp_r = round(max(1.20, min(2.20, base_tp * tf)), 2)
        else:
            sl_m = 1.25
            tp_r = 1.40

        spread_floor = max(entry * rt_cost * 1.5, entry * 0.00025)
        risk = max(a * sl_m, spread_floor)
        if use_new and style == "SWEEP_REVERSAL":
            # Signal-bar sweep anchor at i
            struct_d = (entry - lo[i] + 0.20 * a) if d == 1 else (hi[i] - entry + 0.20 * a)
            if struct_d > 0:
                risk = min(max(struct_d, max(spread_floor, 0.80 * risk)), 1.15 * risk)

        tp_dist = risk * tp_r
        sl_px = entry - risk if d == 1 else entry + risk
        tp_px = entry + tp_dist if d == 1 else entry - tp_dist

        hw = hi[i + 1 : i + 17]
        lw = lo[i + 1 : i + 17]
        sl_hits = (lw <= sl_px) if d == 1 else (hw >= sl_px)
        tp_hits = (hw >= tp_px) if d == 1 else (lw <= tp_px)
        fsl = int(np.argmax(sl_hits)) if sl_hits.any() else 999
        ftp = int(np.argmax(tp_hits)) if tp_hits.any() else 999
        if fsl < 999 and fsl <= ftp:
            gross = -1.0
            is_tp = 0
        elif ftp < 999:
            gross = tp_r
            is_tp = 1
        else:
            px_e = cl[i + 16]
            gross = ((px_e - entry) if d == 1 else (entry - px_e)) / risk
            is_tp = 0

        cost_r = (entry * rt_cost) / risk
        net = gross - cost_r

        if use_new:
            ef = 1.15 if abs_el >= 0.15 else (1.20 if abs_el >= 0.11 else (1.10 if abs_el >= 0.085 else (0.95 if abs_el >= 0.065 else 0.75)))
            cf = 1.05 if cost_r <= 0.15 else (1.00 if cost_r <= 0.30 else (0.85 if cost_r <= 0.45 else 0.70))
            sz = round(max(0.50, min(1.25, ef * cf)), 2)
        else:
            sz = 1.0

        out.append(
            {
                "asset_class": ds.asset_class,
                "cohort": ds.cohort,
                "style": style,
                "gross": float(gross),
                "net": float(net),
                "is_tp": int(is_tp),
                "cost_r": float(cost_r),
                "size": float(sz),
                "sl_atr": float(risk / a),
                "tp_r": float(tp_r),
            }
        )
    return out


def _summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {"n": 0, "gross_r": 0.0, "net_r": 0.0, "sized_net_r": 0.0, "wr_net": 0.0, "tp_rate": 0.0}
    g = np.array([r["gross"] for r in rows], dtype=np.float64)
    n = np.array([r["net"] for r in rows], dtype=np.float64)
    w = np.array([r["size"] for r in rows], dtype=np.float64)
    tp = np.array([r["is_tp"] for r in rows], dtype=np.float64)
    sl = np.array([r["sl_atr"] for r in rows], dtype=np.float64)
    tpr = np.array([r["tp_r"] for r in rows], dtype=np.float64)
    return {
        "n": len(rows),
        "gross_r": round(float(g.mean()), 4),
        "net_r": round(float(n.mean()), 4),
        "sized_net_r": round(float(np.sum(n * w) / max(np.sum(w), 1e-9)), 4),
        "wr_net": round(float((n > 0).mean()), 4),
        "tp_rate": round(float(tp.mean()), 4),
        "avg_sl_atr": round(float(sl.mean()), 2),
        "avg_tp_r": round(float(tpr.mean()), 2),
    }


def _update_symbols_yaml(calibrated: dict[str, dict[str, Any]], yaml_path: Path) -> int:
    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
    syms = raw.get("symbols", {})
    updated = 0
    for sym, cfg in syms.items():
        if sym not in calibrated or not isinstance(cfg, dict):
            continue
        cal = calibrated[sym]
        cfg["primary_timeframe"] = 300
        cfg["atr_stop_multiple"] = cal["atr_stop_multiple"]
        cfg["scalp_take_profit_r"] = cal["scalp_take_profit_r"]
        cfg["trailing_factor"] = cal["trailing_factor"]
        cfg["risk_multiplier"] = cal["risk_multiplier"]
        updated += 1
    yaml_path.write_text(
        yaml.safe_dump({"symbols": syms}, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    return updated


def _run_replay_validation(calibrated: dict[str, dict[str, Any]], datasets: dict[str, SymbolDataset]) -> list[dict[str, Any]]:
    rep_syms = [
        "OTC_NDX",
        "OTC_GDAXI",
        "frxXAUUSD",
        "frxXAGUSD",
        "frxEURUSD",
        "cryBTCUSD",
        "BOOM500",
        "RDBULL",
        "R_100",
    ]
    mgmt = ManagementSettings(
        policy=ManagementPolicy.DYNAMIC_MANAGEMENT,
        breakeven_trigger_r=0.55,
        breakeven_buffer_r=0.10,
        profit_lock_trigger_r=0.95,
        profit_lock_floor_r=0.45,
        strong_profit_trigger_r=1.25,
        strong_profit_floor_r=0.80,
        runner_trigger_r=1.60,
        max_giveback_ratio=0.30,
        stagnation_bars=12,
        stagnation_min_r=0.20,
        hard_invalidation_r=-1.10,
        momentum_exit_min_decay_bars=2,
    )
    results: list[dict[str, Any]] = []
    for sym in rep_syms:
        if sym not in datasets or sym not in calibrated:
            continue
        ds = datasets[sym]
        cal = calibrated[sym]
        candles = load_candles_from_csv(f"data/study_5m_cache/{sym}.csv", sym, 300)[ds.val_end :]
        prof_old = ds.profile.model_copy(update={"enabled": True})
        prof_new = ds.profile.model_copy(
            update={
                "enabled": True,
                "atr_stop_multiple": cal["atr_stop_multiple"],
                "scalp_take_profit_r": cal["scalp_take_profit_r"],
                "trailing_factor": cal["trailing_factor"],
                "risk_multiplier": cal["risk_multiplier"],
            }
        )
        for label, use_new, prof in (("OLD_UNIFORM", False, prof_old), ("NEW_EMPIRICAL", True, prof_new)):
            sig_cfg = SignalEngineSettings(
                engine_type="early_trend_v2",
                use_cohort_models=use_new,
                timeframe_sec_override=300,
                edge_threshold=0.055,
                min_signal_gap_bars=2,
                scalp_stop_atr_multiple=None if use_new else 1.25,
                scalp_take_profit_r=None if use_new else 1.40,
            )
            eng_cfg = EngineSettings(
                signal_engine=sig_cfg,
                management=mgmt,
                symbols={sym: prof},
            )
            res = HistoricalReplayEngine(eng_cfg).replay({sym: candles}, policy=ManagementPolicy.DYNAMIC_MANAGEMENT)
            r_vals = [t.r_multiple for t in res.trades]
            results.append(
                {
                    "symbol": sym,
                    "variant": label,
                    "trades": len(r_vals),
                    "win_rate": round(float(np.mean([r > 0 for r in r_vals])) if r_vals else 0.0, 4),
                    "expectancy_r": round(float(np.mean(r_vals)) if r_vals else 0.0, 4),
                    "avg_mfe_r": round(float(np.mean([t.mfe for t in res.trades])) if res.trades else 0.0, 4),
                }
            )
    return results


def main() -> None:
    _, datasets = load_universe()
    base_cfg = EarlyTrendConfig()

    calibrated: dict[str, dict[str, Any]] = {}
    old_rows: list[dict[str, Any]] = []
    new_rows: list[dict[str, Any]] = []

    for sym, ds in sorted(datasets.items()):
        df_et = compute_early_trend(ds.df, base_cfg)
        edge_pool, pr_pool = _score_df(df_et, base_cfg)

        coh_cfg = early_trend_config_for_submarket(base_cfg, ds.submarket)
        edge_coh, pr_coh = _score_df(df_et, coh_cfg)

        cal = _calibrate_symbol(ds, df_et, edge_coh, pr_coh)
        calibrated[sym] = cal

        old_rows.extend(
            _eval_oos_symbol(
                ds,
                df_et,
                edge_pool,
                pr_pool,
                base_sl=1.25,
                base_tp=1.40,
                use_new=False,
            )
        )
        new_rows.extend(
            _eval_oos_symbol(
                ds,
                df_et,
                edge_coh,
                pr_coh,
                base_sl=cal["atr_stop_multiple"],
                base_tp=cal["scalp_take_profit_r"],
                use_new=True,
            )
        )

    updated_count = _update_symbols_yaml(calibrated, Path("config/symbols.yaml"))

    by_class: dict[str, dict[str, Any]] = {}
    classes = sorted({ds.asset_class for ds in datasets.values()})
    for cls in classes:
        oc = [r for r in old_rows if r["asset_class"] == cls]
        nc = [r for r in new_rows if r["asset_class"] == cls]
        s_old = _summarize(oc)
        s_new = _summarize(nc)
        by_class[cls] = {
            "old": s_old,
            "new": s_new,
            "delta_net_r": round(s_new["sized_net_r"] - s_old["net_r"], 4),
        }

    real_old = _summarize([r for r in old_rows if r["cohort"] == COHORT_REAL])
    real_new = _summarize([r for r in new_rows if r["cohort"] == COHORT_REAL])
    all_old = _summarize(old_rows)
    all_new = _summarize(new_rows)
    replay_cmp = _run_replay_validation(calibrated, datasets)

    report = {
        "symbols_calibrated": updated_count,
        "aggregates": {
            "real_48": {
                "old": real_old,
                "new": real_new,
                "delta_net_r": round(real_new["sized_net_r"] - real_old["net_r"], 4),
            },
            "all_95": {
                "old": all_old,
                "new": all_new,
                "delta_net_r": round(all_new["sized_net_r"] - all_old["net_r"], 4),
            },
        },
        "by_asset_class": by_class,
        "replay_comparison": replay_cmp,
        "per_symbol": calibrated,
    }
    out_json = Path("reports/m5_research/scalp_sl_tp_sizing_study.json")
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(report, indent=2), encoding="utf-8")

    # Write concise institutional markdown summary
    lines = [
        "# M5 Empirical SL / TP / R:R & Anti-Martingale Sizing Study",
        "",
        f"Calibrated **{updated_count} Deriv symbols** strictly on the Train+Val split (`0%–70%`) of `data/study_5m_cache/` and evaluated on untouched Out-of-Sample (`70%–100%`) M5 data.",
        "",
        "## 1. Untouched OOS Aggregate Comparison (Before vs After)",
        "",
        "| Cohort | Variant | OOS Trades | Avg SL (ATR) | Avg TP (R) | Gross Exp | Unweighted Net | Conviction-Sized Net | Net Delta |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
        f"| **Real Markets (48)** | Old (Pooled + 1.25x / 1.40R) | {real_old['n']} | {real_old['avg_sl_atr']:.2f}x | {real_old['avg_tp_r']:.2f}R | {real_old['gross_r']:+.4f}R | {real_old['net_r']:+.4f}R | {real_old['sized_net_r']:+.4f}R | — |",
        f"| **Real Markets (48)** | **New (Cohort + Empirical)** | {real_new['n']} | {real_new['avg_sl_atr']:.2f}x | {real_new['avg_tp_r']:.2f}R | **{real_new['gross_r']:+.4f}R** | **{real_new['net_r']:+.4f}R** | **{real_new['sized_net_r']:+.4f}R** | **`{real_new['sized_net_r'] - real_old['net_r']:+.4f}R`** |",
        f"| **All Symbols (95)** | Old (Pooled + 1.25x / 1.40R) | {all_old['n']} | {all_old['avg_sl_atr']:.2f}x | {all_old['avg_tp_r']:.2f}R | {all_old['gross_r']:+.4f}R | {all_old['net_r']:+.4f}R | {all_old['sized_net_r']:+.4f}R | — |",
        f"| **All Symbols (95)** | **New (Cohort + Empirical)** | {all_new['n']} | {all_new['avg_sl_atr']:.2f}x | {all_new['avg_tp_r']:.2f}R | **{all_new['gross_r']:+.4f}R** | **{all_new['net_r']:+.4f}R** | **{all_new['sized_net_r']:+.4f}R** | **`{all_new['sized_net_r'] - all_old['net_r']:+.4f}R`** |",
        "",
        "## 2. Per-Asset-Class OOS SL / TP / R:R Breakdown",
        "",
        "| Asset Class | Old Net | New SL (ATR) | New TP (R) | New Gross | New Sized Net | Net Delta | TP Hit % |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for cls, item in by_class.items():
        o_s, n_s = item["old"], item["new"]
        lines.append(
            f"| `{cls}` | {o_s['net_r']:+.4f}R | {n_s['avg_sl_atr']:.2f}x | {n_s['avg_tp_r']:.2f}R | "
            f"{n_s['gross_r']:+.4f}R | {n_s['sized_net_r']:+.4f}R | **{item['delta_net_r']:+.4f}R** | {n_s['tp_rate']*100:.1f}% |"
        )

    lines.extend(
        [
            "",
            "## 3. `HistoricalReplayEngine` (`DYNAMIC_MANAGEMENT`, OOS 70%–100%)",
            "",
            "| Symbol | Variant | Trades | Win Rate | Expectancy (R) | Avg MFE (R) |",
            "|---|---|---:|---:|---:|---:|",
        ]
    )
    for row in replay_cmp:
        lines.append(
            f"| `{row['symbol']}` | {row['variant']} | {row['trades']} | {row['win_rate']*100:.1f}% | {row['expectancy_r']:+.4f}R | {row['avg_mfe_r']:.2f}R |"
        )

    Path("docs/M5_SCALP_SL_TP_SIZING_STUDY.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(report["aggregates"], indent=2))


if __name__ == "__main__":
    main()

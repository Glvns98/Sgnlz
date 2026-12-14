"""Step 1: Forensic Baseline Audit & 95-Symbol Microstructure Profiling."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from bot.backtest.optimizer import evaluate_squeeze_config_fast
from bot.backtest.replay import load_candles_from_csv
from bot.config.settings import SqueezeSettings
from bot.core.enums import ManagementPolicy
from bot.indicators.squeeze import SqueezeConfig, compute_squeeze_momentum
from bot.notifications.formatter import score_and_grade
from bot.research.common import (
    COHORT_PRNG,
    COHORT_REAL,
    COHORT_STRUCTURED,
    SymbolDataset,
    build_zigzag_eval_ruler,
    ljung_box_q5,
    load_universe,
    simulate_barrier_trades,
    summarize_barrier_outcomes,
    variance_ratio,
)

BASELINE_SQ = SqueezeConfig()


def _extract_legacy_signals_vectorized(
    ds: SymbolDataset,
    sq_cfg: SqueezeConfig,
    risk_mult: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[str], np.ndarray, np.ndarray, np.ndarray]:
    """Fast exact extraction of unmasked legacy SignalEngine BUY/SELL bars & risk distances."""
    sq_df = compute_squeeze_momentum(ds.df, config=sq_cfg, include_bands=True)
    val = sq_df["val"].to_numpy(dtype=np.float64)
    bcol = sq_df["bcolor"].to_numpy()
    sqz_on = sq_df["sqz_on"].to_numpy(dtype=bool)
    sqz_off = sq_df["sqz_off"].to_numpy(dtype=bool)
    sqz_fired = sq_df["sqz_fired"].to_numpy(dtype=bool)
    rma = sq_df["range_ma"].to_numpy(dtype=np.float64)
    ubb_arr = sq_df["upper_bb"].to_numpy(dtype=np.float64)
    lbb_arr = sq_df["lower_bb"].to_numpy(dtype=np.float64)
    ukc_arr = sq_df["upper_kc"].to_numpy(dtype=np.float64)
    lkc_arr = sq_df["lower_kc"].to_numpy(dtype=np.float64)

    n = ds.n
    close = ds.close
    open_p = ds.open
    high = ds.high
    low = ds.low

    sig_indices: list[int] = []
    sig_dirs: list[int] = []
    sig_risk: list[float] = []
    sig_styles: list[str] = []
    sig_confs: list[float] = []
    prior5_atrs: list[float] = []
    trig_rng_atrs: list[float] = []

    recent_fired = 0
    squeeze_bars = 0
    accel_run = 0
    prev_bcol = None
    sqz_highs: list[float] = []
    sqz_lows: list[float] = []
    was_sqz_on = False
    last_comp_high = 0.0
    last_comp_low = 0.0
    norm_hist: list[float] = []
    zc_hist: list[int] = []

    for i in range(n):
        if sqz_on[i]:
            squeeze_bars += 1
            if not was_sqz_on:
                sqz_highs.clear()
                sqz_lows.clear()
            sqz_highs.append(float(high[i]))
            sqz_lows.append(float(low[i]))
            last_comp_high = max(sqz_highs[-24:])
            last_comp_low = min(sqz_lows[-24:])
        elif not sqz_off[i] and not np.isnan(val[i]):
            squeeze_bars = 0
        was_sqz_on = bool(sqz_on[i])

        if sqz_fired[i]:
            recent_fired = 2
        elif recent_fired > 0:
            recent_fired -= 1

        sq_bars_out = squeeze_bars
        if sqz_off[i]:
            squeeze_bars = 0

        v = val[i]
        pv = val[i - 1] if i > 0 else np.nan
        bc = bcol[i]

        if bc in ("lime", "red"):
            accel_run = (accel_run + 1) if (bc == prev_bcol) else 1
        else:
            accel_run = 0

        if np.isnan(v):
            prev_bcol = bc
            continue

        range_ma = float(rma[i]) if (not np.isnan(rma[i]) and rma[i] > 1e-12) else max(float(high[i] - low[i]), float(close[i]) * 0.002)
        nm = float(v / range_ma)
        norm_hist.append(nm)
        if len(norm_hist) > 12:
            norm_hist.pop(0)

        z_up = (not np.isnan(pv)) and (v > 0.0) and (pv <= 0.0)
        z_dn = (not np.isnan(pv)) and (v < 0.0) and (pv >= 0.0)
        zc_hist.append(1 if (z_up or z_dn) else 0)
        if len(zc_hist) > 10:
            zc_hist.pop(0)

        bar_rng = max(0.0, float(high[i] - low[i]))
        vol_ratio = bar_rng / range_ma if range_ma > 1e-12 else 1.0
        upper_bb = float(ubb_arr[i])
        lower_bb = float(lbb_arr[i])
        upper_kc = float(ukc_arr[i])
        lower_kc = float(lkc_arr[i])
        bb_kc_ratio = (upper_bb - lower_bb) / max(upper_kc - lower_kc, 1e-12)
        abnormal_vol = vol_ratio >= 3.2 or bb_kc_ratio >= 2.8

        # Check opportunity (matches SignalEngine._score_opportunity)
        if (not abnormal_vol) and (sqz_off[i] or sqz_fired[i]) and (not sqz_on[i]):
            bull_accel = (bc == "lime" and v > 0.0) or z_up
            bear_accel = (bc == "red" and v < 0.0) or z_dn
            direction = 1 if (bull_accel and not bear_accel) else (-1 if (bear_accel and not bull_accel) else 0)
            if direction != 0:
                candle_ok = (close[i] >= open_p[i]) if direction == 1 else (close[i] <= open_p[i])
                if candle_ok:
                    nm_abs = abs(nm)
                    is_zflip = (direction == 1 and z_up) or (direction == -1 and z_dn)
                    rec_fired = bool(sqz_fired[i] or recent_fired > 0)
                    is_sqz_fire = bool(sqz_fired[i] or (rec_fired and accel_run <= 2))
                    is_bounce = bool(
                        (direction == 1 and prev_bcol == "green" and bc == "lime")
                        or (direction == -1 and prev_bcol == "maroon" and bc == "red")
                        or (accel_run == 1 and prev_bcol is not None)
                    )
                    score = 0.0
                    style = ""
                    if is_sqz_fire and nm_abs <= 1.85:
                        score = 0.78
                        style = "SQUEEZE_FIRE"
                        if sq_bars_out >= 5:
                            score += 0.08
                        if is_zflip:
                            score += 0.08
                    elif is_zflip and nm_abs <= 1.40:
                        score = 0.74
                        style = "ZERO_LINE_FLIP"
                        if rec_fired:
                            score += 0.08
                        if nm_abs <= 0.65:
                            score += 0.06
                    elif is_bounce and nm_abs <= 1.15:
                        score = 0.68
                        style = "ZERO_LINE_BOUNCE"
                        if nm_abs <= 0.55:
                            score += 0.08
                        # Expansion regime check
                        is_exp = abs(nm) >= 0.65 or (direction == 1 and bc == "lime") or (direction == -1 and bc == "red")
                        if is_exp:
                            score += 0.04

                    score = max(0.0, min(1.0, score))
                    if style and score >= ds.profile.min_confidence:
                        risk_dist = max(range_ma * risk_mult, float(close[i]) * 0.001)
                        # Structure stop clamp matching SignalEngine
                        s3_lo = float(np.min(low[max(0, i - 3) : i + 1]))
                        s3_hi = float(np.max(high[max(0, i - 3) : i + 1]))
                        stop_dist = risk_dist
                        if direction == 1:
                            cands = [p for p in (s3_lo, last_comp_low if rec_fired else 0.0) if 0.0 < p < close[i]]
                            if cands:
                                anchor = max(cands) if len(cands) > 1 else cands[0]
                                struct_d = (float(close[i]) - anchor) + 0.25 * range_ma
                                min_d = range_ma if rec_fired else 0.85 * risk_dist
                                stop_dist = min(max(struct_d, min_d), 1.50 * risk_dist)
                        else:
                            cands = [p for p in (s3_hi, last_comp_high if rec_fired else 0.0) if p > close[i]]
                            if cands:
                                anchor = min(cands) if len(cands) > 1 else cands[0]
                                struct_d = (anchor - float(close[i])) + 0.25 * range_ma
                                min_d = range_ma if rec_fired else 0.85 * risk_dist
                                stop_dist = min(max(struct_d, min_d), 1.50 * risk_dist)

                        sig_indices.append(i)
                        sig_dirs.append(direction)
                        sig_risk.append(stop_dist)
                        sig_styles.append(style)
                        sig_confs.append(score)
                        p5 = float(direction * (close[i] - close[max(0, i - 5)]) / range_ma)
                        prior5_atrs.append(p5)
                        trig_rng_atrs.append(bar_rng / range_ma)

        prev_bcol = bc

    return (
        np.array(sig_indices, dtype=np.int32),
        np.array(sig_dirs, dtype=np.int8),
        np.array(sig_risk, dtype=np.float64),
        sig_styles,
        np.array(sig_confs, dtype=np.float64),
        np.array(prior5_atrs, dtype=np.float64),
        np.array(trig_rng_atrs, dtype=np.float64),
    )


def run_audit() -> dict[str, Any]:
    settings, universe = load_universe()
    out_dir = Path("reports/m5_research")
    out_dir.mkdir(parents=True, exist_ok=True)

    micro_rows: list[dict[str, Any]] = []
    oos_outcomes_all: dict[str, list[Any]] = {COHORT_REAL: [], COHORT_STRUCTURED: [], COHORT_PRNG: [], "all": []}
    oos_delays_all: dict[str, list[float]] = {COHORT_REAL: [], COHORT_STRUCTURED: [], COHORT_PRNG: [], "all": []}
    oos_e35_all: dict[str, list[bool]] = {COHORT_REAL: [], COHORT_STRUCTURED: [], COHORT_PRNG: [], "all": []}
    oos_e50_all: dict[str, list[bool]] = {COHORT_REAL: [], COHORT_STRUCTURED: [], COHORT_PRNG: [], "all": []}
    oos_bars_all: dict[str, int] = {COHORT_REAL: 0, COHORT_STRUCTURED: 0, COHORT_PRNG: 0, "all": 0}
    grade_records: list[dict[str, Any]] = []
    prior5_list: list[float] = []
    trigrng_list: list[float] = []

    # Production replay comparison on representative 15 symbols
    rep_syms = [
        "OTC_NDX", "OTC_DJI", "OTC_GDAXI", "OTC_HSI",
        "cryBTCUSD", "cryETHUSD", "frxXAUUSD", "frxXAGUSD",
        "frxEURUSD", "frxGBPUSD", "BOOM500", "CRASH500",
        "RDBULL", "R_100", "1HZ100V",
    ]
    replay_audit: list[dict[str, Any]] = []

    for sym, ds in universe.items():
        log_c = np.log(ds.close)
        r = np.diff(log_c)
        sd = float(np.std(r))
        ac1 = float(np.corrcoef(r[:-1], r[1:])[0, 1]) if len(r) > 5 else 0.0
        ac2 = float(np.corrcoef(r[:-2], r[2:])[0, 1]) if len(r) > 5 else 0.0
        vac1 = float(np.corrcoef(np.abs(r[:-1]), np.abs(r[1:]))[0, 1]) if len(r) > 5 else 0.0
        q5_ret, p_ret = ljung_box_q5(r)
        q5_vol, p_vol = ljung_box_q5(np.abs(r))
        vr2 = variance_ratio(log_c, 2)
        vr5 = variance_ratio(log_c, 5)
        vr12 = variance_ratio(log_c, 12)
        vr24 = variance_ratio(log_c, 24)
        skew = float(np.mean(((r - np.mean(r)) / max(sd, 1e-12)) ** 3))
        kurt = float(np.mean(((r - np.mean(r)) / max(sd, 1e-12)) ** 4) - 3.0)
        med_rng_bps = float(np.median((ds.high - ds.low) / ds.close) * 10000.0)
        gaps = int(np.sum(np.diff(ds.epoch) > 300))

        micro_rows.append(
            {
                "symbol": sym,
                "cohort": ds.cohort,
                "asset_class": ds.asset_class,
                "submarket": ds.submarket,
                "bars": ds.n,
                "span_days": round((ds.epoch[-1] - ds.epoch[0]) / 86400.0, 2),
                "gaps": gaps,
                "med_range_bps": round(med_rng_bps, 2),
                "ret_std_bps": round(sd * 10000.0, 2),
                "ac1": round(ac1, 4),
                "ac2": round(ac2, 4),
                "vac1": round(vac1, 4),
                "q5_ret": round(q5_ret, 2),
                "p_ret": round(p_ret, 6),
                "q5_vol": round(q5_vol, 2),
                "p_vol": round(p_vol, 6),
                "vr2": round(vr2, 4),
                "vr5": round(vr5, 4),
                "vr12": round(vr12, 4),
                "vr24": round(vr24, 4),
                "skew": round(skew, 2),
                "kurt": round(kurt, 2),
                "real_cost_bps_rt": round(2.0 * ds.realistic_cost_bps_per_side, 2),
                "legacy_cost_bps_rt": round(2.0 * ds.legacy_cost_bps_per_side, 2),
            }
        )

        # Evaluate legacy baseline on OOS (70% - 100%)
        idx, dirs, rdist, styles, confs, p5, trng = _extract_legacy_signals_vectorized(
            ds, BASELINE_SQ, ds.profile.atr_stop_multiple
        )
        gt = build_zigzag_eval_ruler(ds)
        oos_mask = idx >= ds.val_end
        oos_idx = idx[oos_mask]
        oos_dirs = dirs[oos_mask]
        oos_rdist = rdist[oos_mask]
        oos_styles = [styles[k] for k in np.where(oos_mask)[0]]
        oos_confs = confs[oos_mask]

        if len(p5[oos_mask]) > 0:
            prior5_list.extend(p5[oos_mask].tolist())
            trigrng_list.extend(trng[oos_mask].tolist())

        outcomes = simulate_barrier_trades(
            ds.open,
            ds.high,
            ds.low,
            ds.close,
            oos_idx,
            oos_dirs,
            oos_rdist,
            oos_styles,
            oos_confs,
            tp_r=1.5,
            sl_r=1.0,
            max_hold=36,
            realistic_cost_bps_side=ds.realistic_cost_bps_per_side,
            legacy_cost_bps_side=ds.legacy_cost_bps_per_side,
            non_overlapping=True,
        )

        # Timing delays on OOS aligned transitions
        delays: list[float] = []
        e35: list[bool] = []
        e50: list[bool] = []
        for o in outcomes:
            b = o.bar_idx
            if int(gt.active_dir[b]) == o.direction and gt.active_start_idx[b] >= 0:
                delays.append(float(b - int(gt.active_start_idx[b])))
                e35.append(bool(gt.prior_elapsed_frac[b] <= 0.35))
                e50.append(bool(gt.prior_elapsed_frac[b] <= 0.50))
            _, gr = score_and_grade(o.confidence)
            grade_records.append(
                {
                    "cohort": ds.cohort,
                    "grade": gr,
                    "style": o.entry_style,
                    "r_gross": o.r_gross,
                    "r_net": o.r_net_realistic,
                    "imm_rev": o.imm_rev,
                    "sle": o.short_lived_exhaustion,
                }
            )

        oos_n = ds.n - ds.val_end
        for key in (ds.cohort, "all"):
            oos_outcomes_all[key].extend(outcomes)
            oos_delays_all[key].extend(delays)
            oos_e35_all[key].extend(e35)
            oos_e50_all[key].extend(e50)
            oos_bars_all[key] += oos_n

        if sym in rep_syms:
            candles = load_candles_from_csv(f"data/study_5m_cache/{sym}.csv", sym, 300)
            res_dyn = evaluate_squeeze_config_fast(
                candles, ds.df, ds.profile, settings, SqueezeSettings(),
                eval_start_idx=ds.val_end, eval_end_idx=ds.n, policy=ManagementPolicy.DYNAMIC_MANAGEMENT,
            )
            res_stat = evaluate_squeeze_config_fast(
                candles, ds.df, ds.profile, settings, SqueezeSettings(),
                eval_start_idx=ds.val_end, eval_end_idx=ds.n, policy=ManagementPolicy.STATIC_EXIT,
            )
            replay_audit.append(
                {
                    "symbol": sym,
                    "cohort": ds.cohort,
                    "oos_dyn_trades": len(res_dyn.trades),
                    "oos_dyn_exp_r": round(float(np.mean([t.r_multiple for t in res_dyn.trades])), 4) if res_dyn.trades else 0.0,
                    "oos_dyn_wr": round(float(np.mean([t.r_multiple > 0 for t in res_dyn.trades])), 4) if res_dyn.trades else 0.0,
                    "oos_stat_exp_r": round(float(np.mean([t.r_multiple for t in res_stat.trades])), 4) if res_stat.trades else 0.0,
                    "oos_stat_wr": round(float(np.mean([t.r_multiple > 0 for t in res_stat.trades])), 4) if res_stat.trades else 0.0,
                }
            )

    micro_df = pd.DataFrame(micro_rows)
    cohort_micro = (
        micro_df.groupby(["cohort", "asset_class"])
        .agg(
            n=("symbol", "count"),
            med_range_bps=("med_range_bps", "median"),
            ac1=("ac1", "mean"),
            vac1=("vac1", "mean"),
            q5_ret_med=("q5_ret", "median"),
            pct_q5_ret_sig=("p_ret", lambda s: round(float((s < 0.05).mean()), 3)),
            q5_vol_med=("q5_vol", "median"),
            pct_q5_vol_sig=("p_vol", lambda s: round(float((s < 0.05).mean()), 3)),
            vr5=("vr5", "mean"),
            vr12=("vr12", "mean"),
            vr24=("vr24", "mean"),
            real_cost_rt=("real_cost_bps_rt", "median"),
            legacy_cost_rt=("legacy_cost_bps_rt", "median"),
        )
        .round(4)
        .reset_index()
        .to_dict(orient="records")
    )

    cohort_oos_perf: dict[str, Any] = {}
    for key in (COHORT_REAL, COHORT_STRUCTURED, COHORT_PRNG, "all"):
        cohort_oos_perf[key] = {
            "gross": summarize_barrier_outcomes(
                oos_outcomes_all[key],
                n_bars=oos_bars_all[key],
                timing_delays=oos_delays_all[key],
                early_35_flags=oos_e35_all[key],
                early_50_flags=oos_e50_all[key],
                cost_mode="r_gross",
            ),
            "net_realistic": summarize_barrier_outcomes(
                oos_outcomes_all[key],
                n_bars=oos_bars_all[key],
                timing_delays=oos_delays_all[key],
                early_35_flags=oos_e35_all[key],
                early_50_flags=oos_e50_all[key],
                cost_mode="r_net_realistic",
            ),
            "net_legacy": summarize_barrier_outcomes(
                oos_outcomes_all[key],
                n_bars=oos_bars_all[key],
                timing_delays=oos_delays_all[key],
                early_35_flags=oos_e35_all[key],
                early_50_flags=oos_e50_all[key],
                cost_mode="r_net_legacy",
            ),
        }

    gdf = pd.DataFrame(grade_records)
    grade_audit = (
        gdf.groupby("grade")
        .agg(
            n=("r_gross", "count"),
            gross_exp_r=("r_gross", "mean"),
            net_exp_r=("r_net", "mean"),
            win_rate_gross=("r_gross", lambda s: float((s > 0).mean())),
            imm_rev_rate=("imm_rev", "mean"),
            short_lived_exh_rate=("sle", "mean"),
        )
        .round(4)
        .reset_index()
        .to_dict(orient="records")
    )
    style_audit = (
        gdf.groupby("style")
        .agg(
            n=("r_gross", "count"),
            gross_exp_r=("r_gross", "mean"),
            net_exp_r=("r_net", "mean"),
            win_rate_gross=("r_gross", lambda s: float((s > 0).mean())),
            imm_rev_rate=("imm_rev", "mean"),
            short_lived_exh_rate=("sle", "mean"),
        )
        .round(4)
        .reset_index()
        .to_dict(orient="records")
    )

    # SQLite live/paper journal audit
    db_trades: list[dict[str, Any]] = []
    db_path = Path("data/squeeze_tme.db")
    if db_path.exists():
        con = sqlite3.connect(db_path)
        tdf = pd.read_sql_query("SELECT * FROM trades", con)
        con.close()
        cols = [c for c in ("symbol", "direction", "entry", "exit_price", "exit_reason", "bars_held", "r_multiple", "mfe", "mae", "entry_quality", "management_quality") if c in tdf.columns]
        db_trades = tdf[cols].to_dict(orient="records")

    payload = {
        "universe_counts": {
            "total": len(universe),
            COHORT_REAL: sum(1 for d in universe.values() if d.cohort == COHORT_REAL),
            COHORT_STRUCTURED: sum(1 for d in universe.values() if d.cohort == COHORT_STRUCTURED),
            COHORT_PRNG: sum(1 for d in universe.values() if d.cohort == COHORT_PRNG),
        },
        "legacy_entry_lag_forensics": {
            "mean_prior_5bar_displacement_atr": round(float(np.mean(prior5_list)), 3) if prior5_list else 0.0,
            "median_prior_5bar_displacement_atr": round(float(np.median(prior5_list)), 3) if prior5_list else 0.0,
            "mean_trigger_candle_range_atr": round(float(np.mean(trigrng_list)), 3) if trigrng_list else 0.0,
        },
        "cohort_microstructure": cohort_micro,
        "symbol_microstructure": micro_rows,
        "legacy_oos_barrier_performance": cohort_oos_perf,
        "legacy_grade_calibration": grade_audit,
        "legacy_style_breakdown": style_audit,
        "production_replay_sample": replay_audit,
        "sqlite_journal_trades": db_trades,
    }

    out_path = out_dir / "baseline_audit.json"
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    print("=== STEP 1: MICROSTRUCTURE BY COHORT & ASSET CLASS (95 SYMBOLS) ===")
    print(pd.DataFrame(cohort_micro).to_string(index=False))
    print("\n=== LEGACY SGNLZ OOS (70-100%) BARRIER PERFORMANCE (1.5R TP : 1.0R SL) ===")
    for k, v in cohort_oos_perf.items():
        g = v["gross"]
        nr = v["net_realistic"]
        nl = v["net_legacy"]
        print(
            f"  {k:22s} n={g['trades']:4d} sig/sess={g['signals_per_session']:5.2f} | "
            f"GROSS Exp={g['expectancy_r']:+.4f}R WR={g['win_rate']:.1%} PF={g['profit_factor']:.2f} | "
            f"REAL_NET Exp={nr['expectancy_r']:+.4f}R PF={nr['profit_factor']:.2f} | "
            f"LEG_NET Exp={nl['expectancy_r']:+.4f}R | "
            f"Delay={g['median_delay_bars']}b E35={g['early_capture_35_pct']:.1%} ImmRev={g['imm_reversal_rate']:.1%} SLExh={g['short_lived_exhaustion_rate']:.1%}"
        )
    print("\n=== LEGACY GRADE CALIBRATION (UNTOUCHED OOS) ===")
    print(pd.DataFrame(grade_audit).to_string(index=False))
    print("\n=== LEGACY ENTRY STYLE BREAKDOWN (UNTOUCHED OOS) ===")
    print(pd.DataFrame(style_audit).to_string(index=False))
    print(f"\nLegacy Entry Displacement: prior5_mean={payload['legacy_entry_lag_forensics']['mean_prior_5bar_displacement_atr']} ATR, trig_range={payload['legacy_entry_lag_forensics']['mean_trigger_candle_range_atr']} ATR")
    print(f"Saved: {out_path}")
    return payload


if __name__ == "__main__":
    run_audit()

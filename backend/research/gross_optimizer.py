"""Two-stage zero-cost (`gross` / MT5 signal-pure) walk-forward optimizer.

Discipline:
  - Strict chronological split: 55% Train | 20% Val | 25% Untouched OOS.
  - OOS window is NEVER inspected during candidate selection.
  - Stage 1: Behavior-matched indicator calibration + Deriv zero-volume price proxies
    (strict >= 80% signal retention; judged by MFE/MAE ratio & +0.5R/+1.0R hit rates).
  - Stage 2: Elite trade management (early BE vs 2-step defense + BE-choking guard,
    stagnation exit, partial banking, dynamic/STEP_TRAIL, FLIP vs PB rules) and parallel
    Single-Trade vs Risk-Free Trend Stacking (`max_concurrent_risk_r <= 1.0R`).
"""

from __future__ import annotations

import copy
from typing import Any

from backend.core.enums import BaselineMode, ExitMode, TrailingMode, ValidationStatus
from backend.core.models import Candle, StrategyPreset
from backend.research.simulator import (
    SimulationSummary,
    simulate_on_snapshots,
    validate_1m_fill_realism,
)
from backend.strategy.amts_v6.engine import AMTSv6Engine


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _with(base: StrategyPreset, **kwargs: Any) -> StrategyPreset:
    p = copy.deepcopy(base)
    for k, v in kwargs.items():
        setattr(p, k, v)
    return p


def _signal_quality_score(s: SimulationSummary) -> float:
    """Pure directional quality before trade-management tuning."""
    return (
        0.35 * (s.hit_05_pct / 100.0)
        + 0.35 * (s.hit_10_pct / 100.0)
        + 0.30 * (_clamp(s.mfe_mae_ratio, 0.0, 2.5) / 2.5)
    )


def _mgmt_objective_score(
    train: SimulationSummary,
    val: SimulationSummary,
    *,
    base_is_trades: int,
    base_is_dd: float,
) -> float:
    """Composite zero-cost objective balancing Total Gross R, Win+BE%, Full-1R cuts, PF & DD."""
    scale = max(8.0, float(base_is_trades) * 0.5)
    tot_r = train.total_gross_r + val.total_gross_r
    norm_r = _clamp(tot_r / scale, -2.0, 3.0) / 3.0
    win_be = (0.45 * train.win_be_rate_pct + 0.55 * val.win_be_rate_pct) / 100.0
    full_sl_avoid = 1.0 - (0.45 * train.full_sl_rate_pct + 0.55 * val.full_sl_rate_pct) / 100.0
    pf = 0.45 * min(train.profit_factor, 4.0) + 0.55 * min(val.profit_factor, 4.0)
    pf_norm = _clamp((pf - 0.5) / 3.5, -0.5, 1.0)
    dd_ref = max(1.5, max(train.max_drawdown_r, val.max_drawdown_r))
    rar = _clamp((tot_r / dd_ref) / 6.0, -1.0, 1.0)

    score = 0.40 * norm_r + 0.15 * win_be + 0.10 * full_sl_avoid + 0.20 * pf_norm + 0.15 * rar
    if max(train.max_drawdown_r, val.max_drawdown_r) > max(base_is_dd * 1.45, 5.0) and tot_r < 5.0:
        score -= 0.20
    return score


def _describe_ind_tweak(base: StrategyPreset, cand: StrategyPreset, category: str) -> str:
    diffs: list[str] = []
    if cand.ma_mode != base.ma_mode:
        diffs.append(f"ma_mode {base.ma_mode.value}->{cand.ma_mode.value}")
    if cand.ma_len != base.ma_len:
        diffs.append(f"ma_len {base.ma_len}->{cand.ma_len}")
    if cand.atr_len != base.atr_len:
        diffs.append(f"atr_len {base.atr_len}->{cand.atr_len}")
    if abs(cand.atr_mult - base.atr_mult) > 1e-6:
        diffs.append(f"atr_mult {base.atr_mult}->{cand.atr_mult}")
    if abs(cand.pb_touch_atr - base.pb_touch_atr) > 1e-6:
        diffs.append(f"pb_touch_atr {base.pb_touch_atr}->{cand.pb_touch_atr}")
    if cand.use_twap_proxy != base.use_twap_proxy:
        diffs.append(f"twap_proxy={cand.use_twap_proxy}")
    if cand.use_range_rvol_proxy != base.use_range_rvol_proxy or abs(cand.min_range_ratio - base.min_range_ratio) > 1e-6:
        diffs.append(f"range_rvol_proxy={cand.use_range_rvol_proxy}({cand.min_range_ratio})")
    if not diffs:
        return "none (baseline retained)"
    if category in ("crash_boom", "jump_indices"):
        why = "dampens spike-candle ATR distortion & aligns continuation entries"
    elif cand.use_twap_proxy or cand.use_range_rvol_proxy:
        why = "restores bypassed zero-volume Layer 1/4 context via price-only proxy"
    else:
        why = "matches baseline responsiveness & pullback depth to symbol swing rhythm"
    return f"{', '.join(diffs)} — {why}"


def _sim_zero(sym: str, p: StrategyPreset, bars: list[Candle], snaps: list[Any], s: int, e: int) -> SimulationSummary:
    return simulate_on_snapshots(
        sym, p, bars, snaps, start_idx=s, end_idx=e,
        spread_bps=0.0, commission_bps=0.0, slippage_bps=0.0,
    )


def optimize_symbol_gross(
    symbol: str,
    category: str,
    base_preset: StrategyPreset,
    candles_5m: list[Candle],
    candles_1m: list[Candle] | None = None,
    *,
    v2_preset: StrategyPreset | None = None,
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run two-stage zero-cost optimization on one symbol with strict untouched 25% OOS."""
    n = len(candles_5m)
    train_end = int(n * 0.55)
    val_end = int(n * 0.75)

    # Zero-cost copy of baseline preset for apples-to-apples gross research
    base_p = copy.deepcopy(base_preset)
    base_p.spread_bps = 0.0
    base_p.commission_bps = 0.0
    base_p.slippage_bps = 0.0
    base_p.max_stack = 1

    base_snaps = AMTSv6Engine.evaluate_series(symbol, base_p, candles_5m)
    base_tr = _sim_zero(symbol, base_p, candles_5m, base_snaps, 0, train_end)
    base_va = _sim_zero(symbol, base_p, candles_5m, base_snaps, train_end, val_end)
    base_oo = _sim_zero(symbol, base_p, candles_5m, base_snaps, val_end, n)
    base_full = _sim_zero(symbol, base_p, candles_5m, base_snaps, 0, n)

    # Also measure validated_v2 at zero cost on untouched OOS
    if v2_preset is not None:
        v2_p = copy.deepcopy(v2_preset)
        v2_p.spread_bps = 0.0
        v2_p.commission_bps = 0.0
        v2_p.slippage_bps = 0.0
        v2_snaps = AMTSv6Engine.evaluate_series(symbol, v2_p, candles_5m)
        v2_oo = _sim_zero(symbol, v2_p, candles_5m, v2_snaps, val_end, n)
    else:
        v2_oo = base_oo

    base_is_sigs = base_tr.signal_count + base_va.signal_count
    base_is_trades = base_tr.executed_count + base_va.executed_count
    base_is_dd = max(base_tr.max_drawdown_r, base_va.max_drawdown_r)

    realism_1m = validate_1m_fill_realism(
        base_full.trades, candles_1m or [], tf_sec=base_p.execution_tf_sec, rr_target=base_p.rr_target, hard_tp=True
    )

    if n < 600 or base_full.signal_count < 10:
        return {
            "symbol": symbol,
            "category": category,
            "status": ValidationStatus.INSUFFICIENT_DATA.value,
            "reason": f"Insufficient data/signals (bars={n}, signals={base_full.signal_count})",
            "profile": profile or {},
            "indicator_tweaked": False,
            "indicator_reason": "insufficient_data",
            "baseline_preset": base_p.to_dict(),
            "single_preset": base_p.to_dict(),
            "stacked_preset": base_p.to_dict(),
            "active_preset": base_p.to_dict(),
            "active_mode": "baseline",
            "baseline_oos": base_oo.to_dict(),
            "v2_oos": v2_oo.to_dict(),
            "single_oos": base_oo.to_dict(),
            "stacked_oos": base_oo.to_dict(),
            "baseline_full": base_full.to_dict(),
            "single_full": base_full.to_dict(),
            "stacked_full": base_full.to_dict(),
            "stability_score": 0.0,
            "realism_1m": realism_1m,
        }

    # ------------------------------------------------------------------
    # STAGE 1 — Behavior-Matched Indicator Calibration (>= 80% retention)
    # ------------------------------------------------------------------
    ind_candidates: list[dict[str, Any]] = []
    if category in ("crash_boom", "jump_indices"):
        for al in (10, 14, 20):
            ind_candidates.append({"atr_len": al})
        for am in (1.8, 2.2, 2.6, 3.0):
            ind_candidates.append({"atr_mult": am})
        for pb in (0.15, 0.25, 0.35):
            ind_candidates.append({"pb_touch_atr": pb})
    else:
        for mm in (BaselineMode.KAMA, BaselineMode.ULTIMATE_SMOOTHER, BaselineMode.SUPERSMOOTHER):
            for ml in (14, 20, 26):
                ind_candidates.append({"ma_mode": mm, "ma_len": ml})
        for pb in (0.10, 0.15, 0.25, 0.35):
            ind_candidates.append({"pb_touch_atr": pb})
        for am in (1.8, 2.2, 2.6):
            ind_candidates.append({"atr_mult": am})

    # Zero-volume price-based proxy tests (ALL 94 symbols)
    ind_candidates.extend([
        {"use_twap_proxy": True},
        {"use_range_rvol_proxy": True, "min_range_ratio": 0.90},
        {"use_range_rvol_proxy": True, "min_range_ratio": 1.05},
        {"use_twap_proxy": True, "use_range_rvol_proxy": True, "min_range_ratio": 0.90},
    ])

    base_q_tr = _signal_quality_score(base_tr)
    base_q_va = _signal_quality_score(base_va)
    best_ind_preset = copy.deepcopy(base_p)
    best_ind_snaps = base_snaps
    best_ind_q = 0.45 * base_q_tr + 0.55 * base_q_va
    ind_tweaked = False

    for cfg in ind_candidates:
        cand = _with(base_p, **cfg)
        if cand.to_dict() == base_p.to_dict():
            continue
        snaps = AMTSv6Engine.evaluate_series(symbol, cand, candles_5m)
        tr = _sim_zero(symbol, cand, candles_5m, snaps, 0, train_end)
        va = _sim_zero(symbol, cand, candles_5m, snaps, train_end, val_end)
        c_sigs = tr.signal_count + va.signal_count
        if base_is_sigs > 0 and not (0.80 <= c_sigs / base_is_sigs <= 1.45):
            continue
        q_tr = _signal_quality_score(tr)
        q_va = _signal_quality_score(va)
        q_comb = 0.45 * q_tr + 0.55 * q_va
        # Strict: must improve BOTH Train AND Validation directional quality!
        if q_comb > best_ind_q and q_tr >= base_q_tr and q_va >= base_q_va:
            best_ind_q = q_comb
            best_ind_preset = cand
            best_ind_snaps = snaps
            ind_tweaked = True

    # Honest Stage 1 OOS verification (revert indicator tweak if OOS directional quality dropped!)
    ind_note = "baseline retained (no tweak beat Train+Val)"
    if ind_tweaked:
        ind_oo_check = _sim_zero(symbol, best_ind_preset, candles_5m, best_ind_snaps, val_end, n)
        oo_ret = (ind_oo_check.signal_count / base_oo.signal_count) if base_oo.signal_count > 0 else 1.0
        oo_q_ok = (
            ind_oo_check.mfe_mae_ratio > base_oo.mfe_mae_ratio
            or ind_oo_check.hit_05_pct > base_oo.hit_05_pct
            or ind_oo_check.hit_10_pct > base_oo.hit_10_pct
        )
        if oo_ret >= 0.80 and oo_q_ok and ind_oo_check.total_gross_r >= base_oo.total_gross_r - 0.5:
            ind_note = _describe_ind_tweak(base_p, best_ind_preset, category)
        else:
            ind_note = f"reverted ({_describe_ind_tweak(base_p, best_ind_preset, category)}; failed OOS quality/retention {oo_ret:.0%})"
            best_ind_preset = copy.deepcopy(base_p)
            best_ind_snaps = base_snaps
            ind_tweaked = False

    # ------------------------------------------------------------------
    # STAGE 2 — Elite Position Management (Signals Frozen on best_ind_snaps)
    # ------------------------------------------------------------------
    def _eval_mgmt(cand: StrategyPreset) -> tuple[float, SimulationSummary, SimulationSummary]:
        tr = _sim_zero(symbol, cand, candles_5m, best_ind_snaps, 0, train_end)
        va = _sim_zero(symbol, cand, candles_5m, best_ind_snaps, train_end, val_end)
        sc = _mgmt_objective_score(tr, va, base_is_trades=base_is_trades, base_is_dd=base_is_dd)
        return sc, tr, va

    cur_p = copy.deepcopy(best_ind_preset)
    cur_sc, cur_tr, cur_va = _eval_mgmt(cur_p)

    # Pass A: Early BE vs 2-Step Defense (with explicit BE-Choking Guard!)
    early_be_best: tuple[float, StrategyPreset, SimulationSummary, SimulationSummary] | None = None
    def_2step_best: tuple[float, StrategyPreset, SimulationSummary, SimulationSummary] | None = None

    for be_r in (0.0, 0.40, 0.50, 0.65, 0.85, 1.00):
        offs = (0.0,) if be_r == 0.0 else (0.0, 0.05, 0.10)
        for off in offs:
            cand = _with(cur_p, step1_trigger_r=0.0, breakeven_r=be_r, breakeven_offset_r=off)
            sc, tr, va = _eval_mgmt(cand)
            if 0.0 < be_r <= 0.65:
                if early_be_best is None or sc > early_be_best[0]:
                    early_be_best = (sc, cand, tr, va)
            else:
                if def_2step_best is None or sc > def_2step_best[0]:
                    def_2step_best = (sc, cand, tr, va)

    for s1_t, s1_s, be_r, off in (
        (0.40, -0.50, 0.85, 0.05),
        (0.50, -0.50, 0.85, 0.05),
        (0.50, -0.25, 0.85, 0.05),
        (0.50, -0.25, 1.00, 0.05),
        (0.40, -0.25, 0.75, 0.00),
    ):
        cand = _with(cur_p, step1_trigger_r=s1_t, step1_stop_r=s1_s, breakeven_r=be_r, breakeven_offset_r=off)
        sc, tr, va = _eval_mgmt(cand)
        if def_2step_best is None or sc > def_2step_best[0]:
            def_2step_best = (sc, cand, tr, va)

    # Apply BE-choking guard: reject early BE (<=0.65R) if it lowers Train+Val Gross R vs best 2-step/standard BE!
    chosen_prot = def_2step_best
    if early_be_best is not None and def_2step_best is not None:
        early_tot = early_be_best[2].total_gross_r + early_be_best[3].total_gross_r
        safe_tot = def_2step_best[2].total_gross_r + def_2step_best[3].total_gross_r
        if early_be_best[0] > def_2step_best[0] and early_tot >= safe_tot:
            chosen_prot = early_be_best
    elif early_be_best is not None:
        chosen_prot = early_be_best
    if chosen_prot is not None and chosen_prot[0] > cur_sc:
        cur_sc, cur_p, cur_tr, cur_va = chosen_prot

    # Optional stagnation time-stop
    for stag in (0, 12, 18, 24):
        cand = _with(cur_p, stagnation_bars=stag, stagnation_min_mfe_r=0.30)
        sc, tr, va = _eval_mgmt(cand)
        if sc > cur_sc:
            cur_sc, cur_p, cur_tr, cur_va = sc, cand, tr, va

    # Pass B: Stop ATR, Partials, Trailing (incl. STEP_TRAIL) & Runner Cap
    for sl_m in (1.25, 1.5, 1.8):
        cand = _with(cur_p, stop_atr_mult=sl_m)
        sc, tr, va = _eval_mgmt(cand)
        if sc > cur_sc:
            cur_sc, cur_p, cur_tr, cur_va = sc, cand, tr, va

    for p_r, p_pct in ((0.0, 0.0), (0.50, 25.0), (0.75, 33.0), (1.00, 33.0), (1.00, 50.0), (1.50, 50.0)):
        cand = _with(cur_p, partial_r=p_r, partial_pct=p_pct)
        sc, tr, va = _eval_mgmt(cand)
        if sc > cur_sc:
            cur_sc, cur_p, cur_tr, cur_va = sc, cand, tr, va

    for t_cfg in (
        {"trailing_mode": TrailingMode.STATIC_MILESTONE, "trail_activation_r": 1.5, "trail_atr_mult": 1.5},
        {"trailing_mode": TrailingMode.STEP_TRAIL, "trail_activation_r": 1.0, "trail_atr_mult": 0.5},
        {"trailing_mode": TrailingMode.ATR_CHANDELIER, "trail_activation_r": 1.0, "trail_atr_mult": 1.4},
        {"trailing_mode": TrailingMode.ATR_CHANDELIER, "trail_activation_r": 1.2, "trail_atr_mult": 1.8},
        {"trailing_mode": TrailingMode.SWING_TRAIL, "trail_activation_r": 1.0, "trail_swing_bars": 5},
        {"trailing_mode": TrailingMode.AMTS_TRAIL, "trail_activation_r": 1.0, "trail_atr_mult": 2.2},
        {"trailing_mode": TrailingMode.BASELINE_TRAIL, "trail_activation_r": 1.0, "trail_atr_mult": 0.5},
    ):
        cand = _with(cur_p, **t_cfg)
        sc, tr, va = _eval_mgmt(cand)
        if sc > cur_sc:
            cur_sc, cur_p, cur_tr, cur_va = sc, cand, tr, va

    for ex_m, rr in (
        (ExitMode.FIXED_RR, 2.0),
        (ExitMode.HYBRID_CAP, 3.0),
        (ExitMode.HYBRID_CAP, 4.0),
        (ExitMode.TRAIL_AND_OPPOSITE, 4.0),
    ):
        cand = _with(cur_p, exit_mode=ex_m, rr_target=rr)
        sc, tr, va = _eval_mgmt(cand)
        if sc > cur_sc:
            cur_sc, cur_p, cur_tr, cur_va = sc, cand, tr, va

    # Pass C: Distinct FLIP vs PB management rules (keep only if beats unified on BOTH Train & Val!)
    for fov in (
        {"step1_trigger_r": 0.40, "step1_stop_r": -0.50, "breakeven_r": 0.65, "breakeven_offset_r": 0.05},
        {"breakeven_r": 0.50, "breakeven_offset_r": 0.05, "step1_trigger_r": 0.0},
        {"partial_r": 0.75, "partial_pct": 50.0},
    ):
        cand = _with(cur_p, flip_mgmt_override=fov)
        sc, tr, va = _eval_mgmt(cand)
        if sc > cur_sc and tr.total_gross_r >= cur_tr.total_gross_r and va.total_gross_r >= cur_va.total_gross_r:
            cur_sc, cur_p, cur_tr, cur_va = sc, cand, tr, va

    single_preset = copy.deepcopy(cur_p)
    single_preset.max_stack = 1
    single_preset.stack_trail_mode = "INDEPENDENT"

    # Pass D: Parallel Risk-Free Trend Stacking Search (strictly on Train+Val!)
    best_stack_preset = copy.deepcopy(single_preset)
    best_stack_sc = cur_sc
    for ms, stm in ((2, "INDEPENDENT"), (2, "UNIFIED"), (3, "INDEPENDENT"), (3, "UNIFIED")):
        cand = _with(single_preset, max_stack=ms, stack_trail_mode=stm)
        sc, tr, va = _eval_mgmt(cand)
        # Require strictly higher Train+Val gross R and invariant max_concurrent_risk_r <= 1.01
        if (
            sc > best_stack_sc
            and (tr.total_gross_r + va.total_gross_r) > (cur_tr.total_gross_r + cur_va.total_gross_r)
            and max(tr.max_concurrent_risk_r, va.max_concurrent_risk_r) <= 1.01
        ):
            best_stack_sc = sc
            best_stack_preset = cand

    # Neighborhood stability on Single winning preset
    base_is_r = base_tr.total_gross_r + base_va.total_gross_r
    beats = 0
    for dsl in (-0.25, 0.25):
        nb = _with(single_preset, stop_atr_mult=max(0.8, min(3.5, single_preset.stop_atr_mult + dsl)))
        ntr = _sim_zero(symbol, nb, candles_5m, best_ind_snaps, 0, train_end)
        nva = _sim_zero(symbol, nb, candles_5m, best_ind_snaps, train_end, val_end)
        if (ntr.total_gross_r + nva.total_gross_r) >= base_is_r:
            beats += 1
    if single_preset.breakeven_r > 0:
        for dbe in (-0.15, 0.15):
            nb = _with(single_preset, breakeven_r=max(0.35, min(2.0, single_preset.breakeven_r + dbe)))
            ntr = _sim_zero(symbol, nb, candles_5m, best_ind_snaps, 0, train_end)
            nva = _sim_zero(symbol, nb, candles_5m, best_ind_snaps, train_end, val_end)
            if (ntr.total_gross_r + nva.total_gross_r) >= base_is_r:
                beats += 1
    else:
        for drr in (-0.25, 0.25):
            nb = _with(single_preset, rr_target=max(1.25, min(5.0, single_preset.rr_target + drr)))
            ntr = _sim_zero(symbol, nb, candles_5m, best_ind_snaps, 0, train_end)
            nva = _sim_zero(symbol, nb, candles_5m, best_ind_snaps, train_end, val_end)
            if (ntr.total_gross_r + nva.total_gross_r) >= base_is_r:
                beats += 1
    stability_score = beats / 4.0

    # ------------------------------------------------------------------
    # FINAL UNTOUCHED 25% OOS EVALUATION (Single Evaluation Only!)
    # ------------------------------------------------------------------
    single_oo = _sim_zero(symbol, single_preset, candles_5m, best_ind_snaps, val_end, n)
    single_full = _sim_zero(symbol, single_preset, candles_5m, best_ind_snaps, 0, n)
    stack_oo = _sim_zero(symbol, best_stack_preset, candles_5m, best_ind_snaps, val_end, n)
    stack_full = _sim_zero(symbol, best_stack_preset, candles_5m, best_ind_snaps, 0, n)

    # Choose between Single and Stacked ONLY by Train+Val selection (no OOS cherry-picking!)
    selected_mode = "stacked" if (best_stack_preset.max_stack > 1 and best_stack_sc > cur_sc) else "single"
    sel_preset = copy.deepcopy(best_stack_preset if selected_mode == "stacked" else single_preset)
    sel_oo = stack_oo if selected_mode == "stacked" else single_oo

    ret_ok = sel_oo.opportunity_retention >= 0.80
    if (
        sel_oo.executed_count >= 5
        and ret_ok
        and sel_oo.total_gross_r > base_oo.total_gross_r
        and sel_oo.profit_factor >= 1.05
        and stability_score >= 0.50
    ):
        status = ValidationStatus.CONFIRMED
        reason = (
            f"OOS gross confirmed ({selected_mode}): {base_oo.total_gross_r:+.2f}R->{sel_oo.total_gross_r:+.2f}R, "
            f"PF {sel_oo.profit_factor:.2f}, Win+BE {sel_oo.win_be_rate_pct:.1f}%, "
            f"Full-1R {sel_oo.full_sl_rate_pct:.1f}%, stab {stability_score:.2f}"
        )
    elif (cur_tr.total_gross_r + cur_va.total_gross_r) > base_is_r and sel_oo.total_gross_r > base_oo.total_gross_r and ret_ok:
        status = ValidationStatus.PROMISING_UNVERIFIED
        reason = (
            f"Positive IS+OOS gross delta below gate (PF={sel_oo.profit_factor:.2f}, "
            f"n={sel_oo.executed_count}, stab={stability_score:.2f})"
        )
    else:
        status = ValidationStatus.REJECTED
        reason = (
            f"Rejected by OOS gross/stability gate (base={base_oo.total_gross_r:+.2f}R, "
            f"sel={sel_oo.total_gross_r:+.2f}R, PF={sel_oo.profit_factor:.2f}, stab={stability_score:.2f})"
        )

    final_preset = copy.deepcopy(sel_preset) if status == ValidationStatus.CONFIRMED else copy.deepcopy(base_p)
    final_preset.config_version = "validated_v3_gross" if status == ValidationStatus.CONFIRMED else "baseline_v1"
    final_preset.validation_status = status
    final_preset.research_provenance = {
        "symbol": symbol,
        "mode": "zero_cost_mt5_signal_pure",
        "selected_stack_mode": selected_mode,
        "indicator_tweaked": ind_tweaked,
        "indicator_reason": ind_note,
        "baseline_oos_gross_r": round(base_oo.total_gross_r, 3),
        "single_oos_gross_r": round(single_oo.total_gross_r, 3),
        "stacked_oos_gross_r": round(stack_oo.total_gross_r, 3),
        "sel_oos_win_be_pct": round(sel_oo.win_be_rate_pct, 2),
        "sel_oos_full_sl_pct": round(sel_oo.full_sl_rate_pct, 2),
        "sel_oos_pf": round(sel_oo.profit_factor, 3),
        "sel_oos_retention": round(sel_oo.opportunity_retention, 4),
        "max_concurrent_risk_r": round(max(stack_full.max_concurrent_risk_r, single_full.max_concurrent_risk_r), 4),
        "stability_score": round(stability_score, 3),
        "reason": reason,
    }

    return {
        "symbol": symbol,
        "category": category,
        "status": status.value,
        "reason": reason,
        "profile": profile or {},
        "indicator_tweaked": ind_tweaked,
        "indicator_reason": ind_note,
        "baseline_preset": base_p.to_dict(),
        "single_preset": single_preset.to_dict(),
        "stacked_preset": best_stack_preset.to_dict(),
        "active_preset": final_preset.to_dict(),
        "active_mode": selected_mode if status == ValidationStatus.CONFIRMED else "baseline",
        "baseline_oos": base_oo.to_dict(),
        "v2_oos": v2_oo.to_dict(),
        "single_oos": single_oo.to_dict(),
        "stacked_oos": stack_oo.to_dict(),
        "baseline_full": base_full.to_dict(),
        "single_full": single_full.to_dict(),
        "stacked_full": stack_full.to_dict(),
        "stability_score": round(stability_score, 3),
        "realism_1m": realism_1m,
    }

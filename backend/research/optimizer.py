"""Multi-stage, walk-forward, frequency-preserving symbol optimizer."""

from __future__ import annotations

import copy
from typing import Any

from backend.core.enums import BaselineMode, EntryMode, ExitMode, TrailingMode, ValidationStatus
from backend.core.models import Candle, StrategyPreset
from backend.research.simulator import (
    SimulationSummary,
    simulate_on_snapshots,
    validate_1m_fill_realism,
)
from backend.strategy.amts_v6.engine import AMTSv6Engine


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def compute_objective_score(
    train: SimulationSummary,
    val: SimulationSummary,
    *,
    baseline_val_dd: float,
    baseline_signal_count: int,
    stability: float = 0.5,
) -> float:
    """Multi-objective score balancing expectancy, PF, risk-adjusted R, efficiency, retention & stability."""
    exp_r = 0.45 * train.expectancy_r + 0.55 * val.expectancy_r
    pf = 0.45 * min(train.profit_factor, 3.0) + 0.55 * min(val.profit_factor, 3.0)
    tot_r = train.total_net_r + val.total_net_r
    max_dd = max(1.5, max(train.max_drawdown_r, val.max_drawdown_r))
    rar = tot_r / max_dd
    eff = 0.5 * (
        0.5 * (train.entry_efficiency_score + val.entry_efficiency_score)
        + 0.5 * (train.exit_capture_ratio + val.exit_capture_ratio)
    )
    ret = 0.45 * train.opportunity_retention + 0.55 * val.opportunity_retention

    score = (
        0.30 * _clamp(exp_r, -1.0, 1.5)
        + 0.15 * ((pf - 1.0) / 2.0)
        + 0.20 * (_clamp(rar, -2.0, 3.0) / 3.0)
        + 0.15 * _clamp(eff, 0.0, 1.0)
        + 0.10 * _clamp(ret, 0.0, 1.0)
        + 0.10 * _clamp(stability, 0.0, 1.0)
    )

    # Hard frequency & drawdown penalties (prevents winning via timidity!)
    if val.opportunity_retention < 0.78 or train.opportunity_retention < 0.78:
        score -= 0.45
    if baseline_signal_count > 0:
        cur_sig = train.signal_count + val.signal_count
        ratio = cur_sig / baseline_signal_count
        if ratio < 0.80 or ratio > 1.50:
            score -= 0.35
    if val.max_drawdown_r > max(baseline_val_dd * 1.30, 4.0) and val.expectancy_r < 0.25:
        score -= 0.25
    return score


def _with_changes(base: StrategyPreset, **kwargs: Any) -> StrategyPreset:
    p = copy.deepcopy(base)
    for k, v in kwargs.items():
        setattr(p, k, v)
    return p


def optimize_symbol(
    symbol: str,
    base_preset: StrategyPreset,
    candles_5m: list[Candle],
    candles_1m: list[Candle] | None = None,
    *,
    profile: dict[str, Any] | None = None,
    run_indicator_stage: bool = True,
) -> dict[str, Any]:
    """
    Execute 4-stage disciplined optimization on one symbol:
      Split: Train 55% | Val 20% | Held-Out OOS 25% (OOS strictly untouched during selection!)
    """
    n = len(candles_5m)
    train_end = int(n * 0.55)
    val_end = int(n * 0.75)

    base_snaps = AMTSv6Engine.evaluate_series(symbol, base_preset, candles_5m)
    base_train = simulate_on_snapshots(symbol, base_preset, candles_5m, base_snaps, start_idx=0, end_idx=train_end)
    base_val = simulate_on_snapshots(symbol, base_preset, candles_5m, base_snaps, start_idx=train_end, end_idx=val_end)
    base_oos = simulate_on_snapshots(symbol, base_preset, candles_5m, base_snaps, start_idx=val_end, end_idx=n)
    base_full = simulate_on_snapshots(symbol, base_preset, candles_5m, base_snaps, start_idx=0, end_idx=n)

    base_is_sigs = base_train.signal_count + base_val.signal_count
    base_is_trades = base_train.executed_count + base_val.executed_count
    val_dd_ref = base_val.max_drawdown_r

    realism_1m = validate_1m_fill_realism(
        base_full.trades,
        candles_1m or [],
        tf_sec=base_preset.execution_tf_sec,
        rr_target=base_preset.rr_target,
        hard_tp=base_preset.exit_mode in (ExitMode.FIXED_RR, ExitMode.HYBRID_CAP),
    )

    if n < 600 or base_full.signal_count < 10:
        return {
            "symbol": symbol,
            "preset_id": base_preset.preset_id,
            "status": ValidationStatus.INSUFFICIENT_DATA.value,
            "reason": f"Insufficient data/signals (bars={n}, signals={base_full.signal_count})",
            "profile": profile or {},
            "baseline_preset": base_preset.to_dict(),
            "best_preset": base_preset.to_dict(),
            "baseline_train": base_train.to_dict(),
            "baseline_val": base_val.to_dict(),
            "baseline_oos": base_oos.to_dict(),
            "baseline_full": base_full.to_dict(),
            "opt_train": base_train.to_dict(),
            "opt_val": base_val.to_dict(),
            "opt_oos": base_oos.to_dict(),
            "opt_full": base_full.to_dict(),
            "stage_deltas": {},
            "stability_score": 0.0,
            "realism_1m": realism_1m,
        }

    # Precompute baseline objective
    best_preset = copy.deepcopy(base_preset)
    best_snaps = base_snaps
    best_train, best_val = base_train, base_val
    best_score = compute_objective_score(
        base_train, base_val, baseline_val_dd=val_dd_ref, baseline_signal_count=base_is_sigs
    )
    baseline_score = best_score
    stage_deltas: dict[str, float] = {}

    def _eval_candidate(cand: StrategyPreset, snaps: list[Any], *, sig_ref: int) -> tuple[float, SimulationSummary, SimulationSummary]:
        tr = simulate_on_snapshots(symbol, cand, candles_5m, snaps, start_idx=0, end_idx=train_end)
        va = simulate_on_snapshots(symbol, cand, candles_5m, snaps, start_idx=train_end, end_idx=val_end)
        sc = compute_objective_score(tr, va, baseline_val_dd=val_dd_ref, baseline_signal_count=sig_ref)
        return sc, tr, va

    # ------------------------------------------------------------------
    # STAGE 1 — Entry Precision (Signals 100% Frozen!)
    # ------------------------------------------------------------------
    entry_candidates: list[dict[str, Any]] = [
        {"entry_mode": EntryMode.IMMEDIATE_CLOSE, "entry_offset_atr": 0.0},
        {"entry_mode": EntryMode.PULLBACK_OR_MARKET, "entry_offset_atr": 0.15, "entry_max_wait_bars": 1, "entry_max_chase_atr": 0.6},
        {"entry_mode": EntryMode.PULLBACK_OR_MARKET, "entry_offset_atr": 0.25, "entry_max_wait_bars": 2, "entry_max_chase_atr": 0.6},
        {"entry_mode": EntryMode.PULLBACK_OR_MARKET, "entry_offset_atr": 0.35, "entry_max_wait_bars": 2, "entry_max_chase_atr": 0.6},
        {"entry_mode": EntryMode.BASELINE_PROXIMITY_LIMIT, "entry_extension_atr": 0.75, "entry_offset_atr": 0.25, "entry_max_wait_bars": 2},
        {"entry_mode": EntryMode.BASELINE_PROXIMITY_LIMIT, "entry_extension_atr": 1.00, "entry_offset_atr": 0.25, "entry_max_wait_bars": 2},
        {"entry_mode": EntryMode.PULLBACK_LIMIT_ONLY, "entry_offset_atr": 0.20, "entry_max_wait_bars": 2},
    ]
    for cfg in entry_candidates:
        cand = _with_changes(best_preset, **cfg)
        sc, tr, va = _eval_candidate(cand, best_snaps, sig_ref=base_is_sigs)
        if sc > best_score:
            best_score, best_preset, best_train, best_val = sc, cand, tr, va
    stage_deltas["after_entry_stage"] = round(best_score - baseline_score, 4)

    # ------------------------------------------------------------------
    # STAGE 2 — Position Management Coordinate Search (Signals Frozen)
    # ------------------------------------------------------------------
    s2_start = best_score
    stop_exit_grid: list[dict[str, Any]] = []
    for sl_m in (1.25, 1.5, 1.8, 2.25):
        for ex_m, rr in (
            (ExitMode.FIXED_RR, 1.8),
            (ExitMode.FIXED_RR, 2.0),
            (ExitMode.FIXED_RR, 2.5),
            (ExitMode.HYBRID_CAP, 3.0),
            (ExitMode.TRAIL_AND_OPPOSITE, 3.0),
        ):
            stop_exit_grid.append({"stop_atr_mult": sl_m, "exit_mode": ex_m, "rr_target": rr})

    for cfg in stop_exit_grid:
        cand = _with_changes(best_preset, **cfg)
        sc, tr, va = _eval_candidate(cand, best_snaps, sig_ref=base_is_sigs)
        if sc > best_score:
            best_score, best_preset, best_train, best_val = sc, cand, tr, va

    # Pass B: BE + Partial + Trailing
    for be_r in (0.0, 0.85, 1.0, 1.25, 1.5):
        cand = _with_changes(best_preset, breakeven_r=be_r, breakeven_offset_r=(0.05 if be_r > 0 else 0.0))
        sc, tr, va = _eval_candidate(cand, best_snaps, sig_ref=base_is_sigs)
        if sc > best_score:
            best_score, best_preset, best_train, best_val = sc, cand, tr, va

    for p_r, p_pct in ((0.0, 0.0), (1.0, 40.0), (1.25, 50.0), (1.5, 50.0), (1.5, 35.0)):
        cand = _with_changes(best_preset, partial_r=p_r, partial_pct=p_pct)
        sc, tr, va = _eval_candidate(cand, best_snaps, sig_ref=base_is_sigs)
        if sc > best_score:
            best_score, best_preset, best_train, best_val = sc, cand, tr, va

    trail_grid = [
        {"trailing_mode": TrailingMode.STATIC_MILESTONE, "trail_activation_r": 1.5, "trail_atr_mult": 1.5},
        {"trailing_mode": TrailingMode.ATR_CHANDELIER, "trail_activation_r": 1.2, "trail_atr_mult": 1.4},
        {"trailing_mode": TrailingMode.ATR_CHANDELIER, "trail_activation_r": 1.5, "trail_atr_mult": 1.8},
        {"trailing_mode": TrailingMode.AMTS_TRAIL, "trail_activation_r": 1.2, "trail_atr_mult": 2.2},
        {"trailing_mode": TrailingMode.BASELINE_TRAIL, "trail_activation_r": 1.2, "trail_atr_mult": 0.5},
        {"trailing_mode": TrailingMode.SWING_TRAIL, "trail_activation_r": 1.2, "trail_swing_bars": 5},
    ]
    for cfg in trail_grid:
        cand = _with_changes(best_preset, **cfg)
        sc, tr, va = _eval_candidate(cand, best_snaps, sig_ref=base_is_sigs)
        if sc > best_score:
            best_score, best_preset, best_train, best_val = sc, cand, tr, va

    # Refinement pass over entry mode with winning exit/mgmt
    for cfg in entry_candidates:
        cand = _with_changes(best_preset, **cfg)
        sc, tr, va = _eval_candidate(cand, best_snaps, sig_ref=base_is_sigs)
        if sc > best_score:
            best_score, best_preset, best_train, best_val = sc, cand, tr, va
    stage_deltas["after_mgmt_stage"] = round(best_score - s2_start, 4)

    # ------------------------------------------------------------------
    # STAGE 3 — Bounded Frequency-Preserving Indicator Calibration
    # ------------------------------------------------------------------
    s3_start = best_score
    if run_indicator_stage:
        ind_candidates: list[dict[str, Any]] = []
        for mm in (BaselineMode.KAMA, BaselineMode.ULTIMATE_SMOOTHER, BaselineMode.SUPERSMOOTHER):
            for ml in (14, 20, 26):
                ind_candidates.append({"ma_mode": mm, "ma_len": ml})
        for am in (1.8, 2.2, 2.6, 3.0):
            ind_candidates.append({"atr_mult": am})
        for mc, me in ((48.0, 0.25), (50.0, 0.25), (54.0, 0.20)):
            ind_candidates.append({"max_chop": mc, "min_er": me})
        for cd in (2, 3):
            ind_candidates.append({"signal_cooldown_bars": cd})

        for cfg in ind_candidates:
            cand = _with_changes(best_preset, **cfg)
            snaps = AMTSv6Engine.evaluate_series(symbol, cand, candles_5m)
            tr = simulate_on_snapshots(symbol, cand, candles_5m, snaps, start_idx=0, end_idx=train_end)
            va = simulate_on_snapshots(symbol, cand, candles_5m, snaps, start_idx=train_end, end_idx=val_end)
            cand_is_sigs = tr.signal_count + va.signal_count
            if base_is_sigs > 0 and not (0.80 <= cand_is_sigs / base_is_sigs <= 1.45):
                continue
            sc = compute_objective_score(tr, va, baseline_val_dd=val_dd_ref, baseline_signal_count=base_is_sigs)
            # Strict rule: indicator change must beat BOTH Train and Validation objective terms!
            if sc > best_score and tr.expectancy_r >= best_train.expectancy_r and va.expectancy_r >= best_val.expectancy_r:
                best_score, best_preset, best_snaps, best_train, best_val = sc, cand, snaps, tr, va
    stage_deltas["after_indicator_stage"] = round(best_score - s3_start, 4)

    # ------------------------------------------------------------------
    # STAGE 4 — Parameter Neighborhood Stability & Held-Out OOS Gate
    # ------------------------------------------------------------------
    neighbors = [
        _with_changes(best_preset, stop_atr_mult=max(0.8, best_preset.stop_atr_mult - 0.25)),
        _with_changes(best_preset, stop_atr_mult=min(3.5, best_preset.stop_atr_mult + 0.25)),
    ]
    base_is_exp = (base_train.expectancy_r + base_val.expectancy_r) * 0.5
    best_is_exp = (best_train.expectancy_r + best_val.expectancy_r) * 0.5
    beats = 0
    for nb in neighbors:
        ntr = simulate_on_snapshots(symbol, nb, candles_5m, best_snaps, start_idx=0, end_idx=train_end)
        nva = simulate_on_snapshots(symbol, nb, candles_5m, best_snaps, start_idx=train_end, end_idx=val_end)
        if ((ntr.expectancy_r + nva.expectancy_r) * 0.5) >= base_is_exp:
            beats += 1
    for dm in (-0.2, 0.2):
        am_nb = _with_changes(best_preset, atr_mult=max(1.2, min(4.5, round(best_preset.atr_mult + dm, 2))))
        asnaps = AMTSv6Engine.evaluate_series(symbol, am_nb, candles_5m)
        ntr = simulate_on_snapshots(symbol, am_nb, candles_5m, asnaps, start_idx=0, end_idx=train_end)
        nva = simulate_on_snapshots(symbol, am_nb, candles_5m, asnaps, start_idx=train_end, end_idx=val_end)
        if ((ntr.expectancy_r + nva.expectancy_r) * 0.5) >= base_is_exp:
            beats += 1
    stability_score = beats / 4.0

    # Evaluate frozen winner ONCE on untouched held-out OOS 25%!
    opt_oos = simulate_on_snapshots(symbol, best_preset, candles_5m, best_snaps, start_idx=val_end, end_idx=n)
    opt_full = simulate_on_snapshots(symbol, best_preset, candles_5m, best_snaps, start_idx=0, end_idx=n)

    # Honest classification gate
    oos_exp_delta = opt_oos.expectancy_r - base_oos.expectancy_r
    oos_net_delta = opt_oos.total_net_r - base_oos.total_net_r
    oos_ret_ok = opt_oos.opportunity_retention >= 0.78
    changed = (best_preset.to_dict() != base_preset.to_dict())

    if not changed:
        status = ValidationStatus.BASELINE
        reason = "Baseline configuration remained optimal on Train+Val."
    elif (
        base_is_trades >= 12
        and opt_oos.executed_count >= 5
        and oos_ret_ok
        and oos_exp_delta > 0.02
        and oos_net_delta > 0.0
        and stability_score >= 0.50
        and opt_oos.profit_factor >= 1.0
    ):
        status = ValidationStatus.CONFIRMED
        reason = (
            f"OOS confirmed: exp {base_oos.expectancy_r:+.3f}R->{opt_oos.expectancy_r:+.3f}R, "
            f"net {base_oos.total_net_r:+.2f}R->{opt_oos.total_net_r:+.2f}R, "
            f"PF {opt_oos.profit_factor:.2f}, stab {stability_score:.2f}, ret {opt_oos.opportunity_retention:.0%}"
        )
    elif best_is_exp > base_is_exp + 0.02 and oos_exp_delta > 0.0 and oos_ret_ok:
        status = ValidationStatus.PROMISING_UNVERIFIED
        reason = (
            f"Positive IS+OOS delta but below strict gate (oos_n={opt_oos.executed_count}, "
            f"PF={opt_oos.profit_factor:.2f}, stab={stability_score:.2f})"
        )
    else:
        status = ValidationStatus.REJECTED
        reason = (
            f"Rejected by OOS/stability gate (oos_exp_delta={oos_exp_delta:+.3f}R, "
            f"oos_net_delta={oos_net_delta:+.2f}R, stab={stability_score:.2f}, ret={opt_oos.opportunity_retention:.0%})"
        )

    final_preset = copy.deepcopy(best_preset) if status == ValidationStatus.CONFIRMED else copy.deepcopy(base_preset)
    final_preset.config_version = "validated_v2" if status == ValidationStatus.CONFIRMED else "baseline_v1"
    final_preset.validation_status = status
    final_preset.research_provenance = {
        "symbol": symbol,
        "status": status.value,
        "bars_5m": n,
        "train_bars": train_end,
        "val_bars": val_end - train_end,
        "oos_bars": n - val_end,
        "baseline_oos_exp_r": round(base_oos.expectancy_r, 4),
        "opt_oos_exp_r": round(opt_oos.expectancy_r, 4),
        "baseline_oos_net_r": round(base_oos.total_net_r, 4),
        "opt_oos_net_r": round(opt_oos.total_net_r, 4),
        "oos_pf": round(opt_oos.profit_factor, 3),
        "oos_retention": round(opt_oos.opportunity_retention, 4),
        "stability_score": round(stability_score, 3),
        "reason": reason,
    }

    return {
        "symbol": symbol,
        "preset_id": base_preset.preset_id,
        "status": status.value,
        "reason": reason,
        "profile": profile or {},
        "baseline_preset": base_preset.to_dict(),
        "best_preset": best_preset.to_dict(),
        "active_preset": final_preset.to_dict(),
        "baseline_train": base_train.to_dict(),
        "baseline_val": base_val.to_dict(),
        "baseline_oos": base_oos.to_dict(),
        "baseline_full": base_full.to_dict(),
        "opt_train": best_train.to_dict(),
        "opt_val": best_val.to_dict(),
        "opt_oos": opt_oos.to_dict(),
        "opt_full": opt_full.to_dict(),
        "stage_deltas": stage_deltas,
        "stability_score": round(stability_score, 3),
        "realism_1m": realism_1m,
    }

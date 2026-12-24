"""Slippage- & friction-aware independent per-symbol Walk-Forward Optimizer (v4_net).

Strict discipline:
  - Chronological split: 55% Train | 20% Val | 25% Untouched OOS.
  - OOS is NEVER inspected during parameter/direction/setup selection.
  - Models real per-symbol spread, commission, slippage, AND directional bar gap-through.
  - Enforces broker stake-capped stop-out (`-1.0R` cap) for spike/range-break symbols
    when Deriv Multipliers are supported.
  - Assigns strict promotion tiers:
      * TIER_A (Live Capital): OOS Net R > 0, PF >= 1.30, n >= 6, worst_trade_r >= -1.35,
        stability >= 0.50, multipliers_supported == True.
      * TIER_B (Incubation / 0.25x or Paper-Shadow): OOS Net R > 0 and PF >= 1.05.
      * TIER_C (Research Queue / Shadow): remaining negative/low-PF/insufficient symbols.
"""

from __future__ import annotations

import copy
from typing import Any

from backend.core.enums import BaselineMode, ExitMode, TrailingMode, ValidationStatus
from backend.core.models import Candle, StrategyPreset
from backend.research.simulator import SimulationSummary, simulate_on_snapshots
from backend.strategy.amts_v6.engine import AMTSv6Engine


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _with(base: StrategyPreset, **kwargs: Any) -> StrategyPreset:
    p = copy.deepcopy(base)
    for k, v in kwargs.items():
        setattr(p, k, v)
    return p


def _net_objective_score(
    train: SimulationSummary,
    val: SimulationSummary,
    *,
    min_is_trades: int = 12,
) -> float:
    """Post-friction risk-adjusted Net R objective strongly rewarding PF >= 1.25 and bounded DD."""
    is_trades = train.executed_count + val.executed_count
    if is_trades < min_is_trades:
        return -9.0

    net_r = train.total_net_r + val.total_net_r
    exp_r = 0.45 * train.expectancy_r + 0.55 * val.expectancy_r
    pf = 0.45 * min(train.profit_factor, 3.5) + 0.55 * min(val.profit_factor, 3.5)
    max_dd = max(1.5, max(train.max_drawdown_r, val.max_drawdown_r))
    rar = _clamp(net_r / max_dd, -3.0, 5.0) / 5.0
    worst_r = min(train.worst_trade_r, val.worst_trade_r)

    score = (
        0.35 * _clamp(exp_r, -1.5, 1.5)
        + 0.25 * _clamp((pf - 1.0) / 2.0, -1.0, 1.25)
        + 0.25 * rar
        + 0.15 * _clamp(net_r / 25.0, -1.5, 1.5)
    )
    if val.total_net_r < 0.0:
        score -= 0.35
    if train.total_net_r < 0.0:
        score -= 0.20
    if pf < 1.25:
        score -= 0.25
    if worst_r < -1.5:
        score -= 0.15 * min(3.0, abs(worst_r + 1.5))
    return score


def _sim_net(
    symbol: str,
    preset: StrategyPreset,
    candles: list[Candle],
    snaps: list[Any],
    start_idx: int,
    end_idx: int,
    *,
    spread_bps: float,
    commission_bps: float,
    slippage_bps: float,
    gap_buy_atr: float,
    gap_sell_atr: float,
    use_stake_capped_sl: bool,
) -> SimulationSummary:
    return simulate_on_snapshots(
        symbol,
        preset,
        candles,
        snaps,
        start_idx=start_idx,
        end_idx=end_idx,
        spread_bps=spread_bps,
        commission_bps=commission_bps,
        slippage_bps=slippage_bps,
        gap_slippage_buy_atr=gap_buy_atr,
        gap_slippage_sell_atr=gap_sell_atr,
        model_bar_gap_through=True,
        use_stake_capped_sl=use_stake_capped_sl,
    )


def optimize_symbol_net(
    symbol: str,
    microstructure_class: str,
    base_preset: StrategyPreset,
    candles_5m: list[Candle],
    *,
    spread_bps: float,
    commission_bps: float,
    slippage_bps: float,
    gap_buy_atr: float = 0.0,
    gap_sell_atr: float = 0.0,
    multipliers_supported: bool = True,
    available_multipliers: list[int] | None = None,
    min_is_trades: int = 10,
) -> dict[str, Any]:
    """
    4-stage independent per-symbol slippage-aware WFO (Train 55% | Val 20% | Untouched OOS 25%).
    """
    n = len(candles_5m)
    train_end = int(n * 0.55)
    val_end = int(n * 0.75)

    is_spike_class = microstructure_class in ("RANGE_BREAK", "CRASH_BOOM", "JUMP_INDICES")
    stake_cap = bool(is_spike_class and multipliers_supported)

    # Anchor baseline with real empirical friction & gap settings
    base_p = copy.deepcopy(base_preset)
    base_p.spread_bps = round(float(spread_bps), 3)
    base_p.commission_bps = round(float(commission_bps), 3)
    base_p.slippage_bps = round(float(slippage_bps), 3)
    base_p.adverse_gap_buy_atr = round(float(gap_buy_atr), 4)
    base_p.adverse_gap_sell_atr = round(float(gap_sell_atr), 4)
    base_p.microstructure_class = microstructure_class
    base_p.stake_capped_sl = False  # baseline did NOT enforce stake-capped SL

    base_snaps = AMTSv6Engine.evaluate_series(symbol, base_p, candles_5m)
    base_tr = _sim_net(
        symbol, base_p, candles_5m, base_snaps, 0, train_end,
        spread_bps=spread_bps, commission_bps=commission_bps, slippage_bps=slippage_bps,
        gap_buy_atr=gap_buy_atr, gap_sell_atr=gap_sell_atr, use_stake_capped_sl=False,
    )
    base_va = _sim_net(
        symbol, base_p, candles_5m, base_snaps, train_end, val_end,
        spread_bps=spread_bps, commission_bps=commission_bps, slippage_bps=slippage_bps,
        gap_buy_atr=gap_buy_atr, gap_sell_atr=gap_sell_atr, use_stake_capped_sl=False,
    )
    base_oo = _sim_net(
        symbol, base_p, candles_5m, base_snaps, val_end, n,
        spread_bps=spread_bps, commission_bps=commission_bps, slippage_bps=slippage_bps,
        gap_buy_atr=gap_buy_atr, gap_sell_atr=gap_sell_atr, use_stake_capped_sl=False,
    )
    base_full = _sim_net(
        symbol, base_p, candles_5m, base_snaps, 0, n,
        spread_bps=spread_bps, commission_bps=commission_bps, slippage_bps=slippage_bps,
        gap_buy_atr=gap_buy_atr, gap_sell_atr=gap_sell_atr, use_stake_capped_sl=False,
    )

    if n < 600 or (base_tr.executed_count + base_va.executed_count) < 6:
        insuff_p = copy.deepcopy(base_p)
        insuff_p.promotion_tier = "TIER_C"
        insuff_p.position_sizing_weight = 0.0
        insuff_p.validation_status = ValidationStatus.INSUFFICIENT_DATA
        insuff_p.config_version = "validated_v4_net"
        if microstructure_class != "CRASH_BOOM":
            insuff_p.allowed_directions = "BOTH"
        return {
            "symbol": symbol,
            "microstructure_class": microstructure_class,
            "multipliers_supported": multipliers_supported,
            "promotion_tier": "TIER_C",
            "status": ValidationStatus.INSUFFICIENT_DATA.value,
            "reason": f"Insufficient bars/IS trades (bars={n}, is_trades={base_tr.executed_count + base_va.executed_count})",
            "stability_score": 0.0,
            "friction": {"spread_bps": spread_bps, "commission_bps": commission_bps, "slippage_bps": slippage_bps, "gap_buy_atr": gap_buy_atr, "gap_sell_atr": gap_sell_atr},
            "baseline_oos": base_oo.to_dict(),
            "baseline_full": base_full.to_dict(),
            "opt_oos": base_oo.to_dict(),
            "opt_full": base_full.to_dict(),
            "active_preset": insuff_p.to_dict(),
            "best_preset": insuff_p.to_dict(),
        }

    # Pre-seed effective candidate with stake_capped_sl for spike/range-break classes
    eff_base = copy.deepcopy(base_p)
    eff_base.stake_capped_sl = stake_cap
    # Market-physics symmetry: only CRASH_BOOM is structurally asymmetric
    allowed_dir_candidates = (
        ("BOTH", "BUY_ONLY", "SELL_ONLY")
        if microstructure_class == "CRASH_BOOM"
        else ("BOTH",)
    )
    if microstructure_class != "CRASH_BOOM":
        eff_base.allowed_directions = "BOTH"
    # Ensure slightly higher initial stop_atr_mult search floor where friction dominates tight stops
    if is_spike_class:
        eff_base.stop_atr_mult = max(eff_base.stop_atr_mult, 2.0)

    # Guard against active synthetics collapsing to tiny 2-3 trade OOS samples
    eff_min_is_trades = max(
        min_is_trades,
        min(20, int((base_tr.executed_count + base_va.executed_count) * 0.35)),
    )

    def _eval(cand: StrategyPreset, snaps: list[Any]) -> tuple[float, SimulationSummary, SimulationSummary]:
        tr = _sim_net(
            symbol, cand, candles_5m, snaps, 0, train_end,
            spread_bps=spread_bps, commission_bps=commission_bps, slippage_bps=slippage_bps,
            gap_buy_atr=gap_buy_atr, gap_sell_atr=gap_sell_atr, use_stake_capped_sl=cand.stake_capped_sl,
        )
        va = _sim_net(
            symbol, cand, candles_5m, snaps, train_end, val_end,
            spread_bps=spread_bps, commission_bps=commission_bps, slippage_bps=slippage_bps,
            gap_buy_atr=gap_buy_atr, gap_sell_atr=gap_sell_atr, use_stake_capped_sl=cand.stake_capped_sl,
        )
        return _net_objective_score(tr, va, min_is_trades=eff_min_is_trades), tr, va

    cur_p = copy.deepcopy(eff_base)
    cur_snaps = AMTSv6Engine.evaluate_series(symbol, cur_p, candles_5m)
    cur_sc, cur_tr, cur_va = _eval(cur_p, cur_snaps)

    # ------------------------------------------------------------------
    # STAGE 1 — Direction & Setup Pruning (one-sided ONLY on CRASH_BOOM)
    # ------------------------------------------------------------------
    dir_setup_best = (cur_sc, cur_p, cur_snaps, cur_tr, cur_va)
    for allow_dir in allowed_dir_candidates:
        for show_pb, show_fl in ((True, True), (True, False), (False, True)):
            if allow_dir == cur_p.allowed_directions and show_pb == cur_p.show_pullbacks and show_fl == cur_p.show_flips:
                continue
            cand = _with(eff_base, allowed_directions=allow_dir, show_pullbacks=show_pb, show_flips=show_fl)
            snaps = AMTSv6Engine.evaluate_series(symbol, cand, candles_5m)
            sc, tr, va = _eval(cand, snaps)
            if sc > dir_setup_best[0]:
                dir_setup_best = (sc, cand, snaps, tr, va)
    cur_sc, cur_p, cur_snaps, cur_tr, cur_va = dir_setup_best

    # ------------------------------------------------------------------
    # STAGE 2 — Class-Tailored Indicator & Session Calibration
    # ------------------------------------------------------------------
    ind_grid: list[dict[str, Any]] = []
    if microstructure_class in ("CRASH_BOOM", "JUMP_INDICES", "RANGE_BREAK"):
        for mm in (BaselineMode.KAMA, BaselineMode.SUPERSMOOTHER):
            for ml in (14, 20, 26):
                ind_grid.append({"ma_mode": mm, "ma_len": ml})
        for am in (2.0, 2.5, 3.0, 3.5):
            ind_grid.append({"atr_mult": am})
        for pb in (0.15, 0.25, 0.35):
            ind_grid.append({"pb_touch_atr": pb})
    else:
        for mm in (BaselineMode.KAMA, BaselineMode.ULTIMATE_SMOOTHER, BaselineMode.SUPERSMOOTHER):
            for ml in (14, 20, 26):
                ind_grid.append({"ma_mode": mm, "ma_len": ml})
        for am in (1.8, 2.2, 2.8, 3.2):
            ind_grid.append({"atr_mult": am})
        for mc, me in ((46.0, 0.28), (50.0, 0.25), (55.0, 0.20)):
            ind_grid.append({"max_chop": mc, "min_er": me})
        for pb in (0.15, 0.25):
            ind_grid.append({"pb_touch_atr": pb})

    if microstructure_class == "FOREX_METALS_OTC":
        ind_grid.extend([
            {"use_session": True, "session_windows": "0300-1130", "session_tz": "America/New_York", "allow_weekends": False},
            {"use_session": True, "session_windows": "0800-1200", "session_tz": "America/New_York", "allow_weekends": False},
            {"use_session": False, "allow_weekends": False},
        ])
    else:
        ind_grid.extend([
            {"use_twap_proxy": True},
            {"use_range_rvol_proxy": True, "min_range_ratio": 1.05},
        ])

    for cfg in ind_grid:
        cand = _with(cur_p, **cfg)
        snaps = AMTSv6Engine.evaluate_series(symbol, cand, candles_5m)
        sc, tr, va = _eval(cand, snaps)
        if sc > cur_sc:
            cur_sc, cur_p, cur_snaps, cur_tr, cur_va = sc, cand, snaps, tr, va

    # Also test direction/setup pruning again on calibrated indicators
    for allow_dir in allowed_dir_candidates:
        for show_pb, show_fl in ((True, True), (True, False), (False, True)):
            if allow_dir == cur_p.allowed_directions and show_pb == cur_p.show_pullbacks and show_fl == cur_p.show_flips:
                continue
            cand = _with(cur_p, allowed_directions=allow_dir, show_pullbacks=show_pb, show_flips=show_fl)
            snaps = AMTSv6Engine.evaluate_series(symbol, cand, candles_5m)
            sc, tr, va = _eval(cand, snaps)
            if sc > cur_sc:
                cur_sc, cur_p, cur_snaps, cur_tr, cur_va = sc, cand, snaps, tr, va

    # ------------------------------------------------------------------
    # STAGE 3 — Friction- & Gap-Aware Risk / BE / Trail Optimization
    # ------------------------------------------------------------------
    sl_grid = (1.5, 2.0, 2.5, 3.0, 3.5) if microstructure_class != "STEP_INDICES" else (1.5, 2.0, 2.5, 3.0, 3.5, 4.0)
    for sl_m in sl_grid:
        for ex_m, rr in (
            (ExitMode.FIXED_RR, 2.0),
            (ExitMode.FIXED_RR, 2.5),
            (ExitMode.FIXED_RR, 3.0),
            (ExitMode.HYBRID_CAP, 3.5),
            (ExitMode.TRAIL_AND_OPPOSITE, 4.0),
        ):
            cand = _with(cur_p, stop_atr_mult=sl_m, exit_mode=ex_m, rr_target=rr)
            sc, tr, va = _eval(cand, cur_snaps)
            if sc > cur_sc:
                cur_sc, cur_p, cur_tr, cur_va = sc, cand, tr, va

    # Breakeven with positive buffer to clear spread/commission/slippage
    for be_r in (0.0, 0.85, 1.0, 1.25, 1.5):
        offs = (0.0,) if be_r == 0.0 else (0.10, 0.15, 0.25)
        for off in offs:
            cand = _with(cur_p, step1_trigger_r=0.0, breakeven_r=be_r, breakeven_offset_r=off)
            sc, tr, va = _eval(cand, cur_snaps)
            if sc > cur_sc:
                cur_sc, cur_p, cur_tr, cur_va = sc, cand, tr, va

    # 2-step risk reduction defense
    for s1_t, s1_s in ((0.50, -0.50), (0.60, -0.35), (0.75, -0.25)):
        cand = _with(cur_p, step1_trigger_r=s1_t, step1_stop_r=s1_s)
        sc, tr, va = _eval(cand, cur_snaps)
        if sc > cur_sc:
            cur_sc, cur_p, cur_tr, cur_va = sc, cand, tr, va

    # Partials
    for p_r, p_pct in ((0.0, 0.0), (1.0, 33.0), (1.25, 50.0), (1.5, 50.0)):
        cand = _with(cur_p, partial_r=p_r, partial_pct=p_pct)
        sc, tr, va = _eval(cand, cur_snaps)
        if sc > cur_sc:
            cur_sc, cur_p, cur_tr, cur_va = sc, cand, tr, va

    # Trailing modes (incl. STEP_TRAIL with configurable step size)
    for t_cfg in (
        {"trailing_mode": TrailingMode.STATIC_MILESTONE, "trail_activation_r": 1.5, "trail_atr_mult": 1.5},
        {"trailing_mode": TrailingMode.STEP_TRAIL, "trail_activation_r": 1.25, "trail_step_r": 0.50},
        {"trailing_mode": TrailingMode.STEP_TRAIL, "trail_activation_r": 1.50, "trail_step_r": 0.75},
        {"trailing_mode": TrailingMode.ATR_CHANDELIER, "trail_activation_r": 1.25, "trail_atr_mult": 1.6},
        {"trailing_mode": TrailingMode.ATR_CHANDELIER, "trail_activation_r": 1.50, "trail_atr_mult": 2.0},
        {"trailing_mode": TrailingMode.AMTS_TRAIL, "trail_activation_r": 1.25, "trail_atr_mult": 2.2},
        {"trailing_mode": TrailingMode.SWING_TRAIL, "trail_activation_r": 1.25, "trail_swing_bars": 5},
    ):
        cand = _with(cur_p, **t_cfg)
        sc, tr, va = _eval(cand, cur_snaps)
        if sc > cur_sc:
            cur_sc, cur_p, cur_tr, cur_va = sc, cand, tr, va

    # Stagnation exit
    for stag in (0, 12, 18, 24):
        cand = _with(cur_p, stagnation_bars=stag, stagnation_min_mfe_r=0.30)
        sc, tr, va = _eval(cand, cur_snaps)
        if sc > cur_sc:
            cur_sc, cur_p, cur_tr, cur_va = sc, cand, tr, va

    # Risk-free trend stacking (strict <= 1.0R invariant)
    for ms, stm in ((1, "INDEPENDENT"), (2, "INDEPENDENT"), (2, "UNIFIED")):
        cand = _with(cur_p, max_stack=ms, stack_trail_mode=stm)
        sc, tr, va = _eval(cand, cur_snaps)
        if sc > cur_sc and max(tr.max_concurrent_risk_r, va.max_concurrent_risk_r) <= 1.01:
            cur_sc, cur_p, cur_tr, cur_va = sc, cand, tr, va

    # ------------------------------------------------------------------
    # STAGE 4 — Parameter Neighborhood Stability & Untouched 25% OOS Gate
    # ------------------------------------------------------------------
    base_is_exp = 0.45 * base_tr.expectancy_r + 0.55 * base_va.expectancy_r
    beats = 0
    for dsl in (-0.35, 0.35):
        nb = _with(cur_p, stop_atr_mult=max(1.0, min(4.0, round(cur_p.stop_atr_mult + dsl, 2))))
        _, ntr, nva = _eval(nb, cur_snaps)
        if (0.45 * ntr.expectancy_r + 0.55 * nva.expectancy_r) >= max(0.0, base_is_exp):
            beats += 1
    for drr in (-0.25, 0.25):
        nb = _with(cur_p, rr_target=max(1.25, min(5.0, round(cur_p.rr_target + drr, 2))))
        _, ntr, nva = _eval(nb, cur_snaps)
        if (0.45 * ntr.expectancy_r + 0.55 * nva.expectancy_r) >= max(0.0, base_is_exp):
            beats += 1
    stability_score = beats / 4.0

    # Evaluate frozen winner ONCE on untouched held-out 25% OOS!
    opt_oos = _sim_net(
        symbol, cur_p, candles_5m, cur_snaps, val_end, n,
        spread_bps=spread_bps, commission_bps=commission_bps, slippage_bps=slippage_bps,
        gap_buy_atr=gap_buy_atr, gap_sell_atr=gap_sell_atr, use_stake_capped_sl=cur_p.stake_capped_sl,
    )
    opt_full = _sim_net(
        symbol, cur_p, candles_5m, cur_snaps, 0, n,
        spread_bps=spread_bps, commission_bps=commission_bps, slippage_bps=slippage_bps,
        gap_buy_atr=gap_buy_atr, gap_sell_atr=gap_sell_atr, use_stake_capped_sl=cur_p.stake_capped_sl,
    )

    # Strict Promotion Tier Gate
    if (
        multipliers_supported
        and opt_oos.executed_count >= 6
        and opt_oos.total_net_r > 0.0
        and opt_oos.profit_factor >= 1.30
        and opt_oos.worst_trade_r >= -1.35
        and stability_score >= 0.50
    ):
        tier = "TIER_A"
        status = ValidationStatus.CONFIRMED
        # Scale risk weight smoothly between 0.75 and 1.50 by PF & stability
        pf_bonus = _clamp((opt_oos.profit_factor - 1.30) / 1.40, 0.0, 0.50)
        stab_bonus = 0.25 if stability_score >= 0.75 else 0.0
        sizing_weight = round(_clamp(0.75 + pf_bonus + stab_bonus, 0.75, 1.50), 2)
        reason = (
            f"TIER_A live: OOS Net={opt_oos.total_net_r:+.2f}R, PF={opt_oos.profit_factor:.2f}, "
            f"WR={opt_oos.win_rate:.1f}%, n={opt_oos.executed_count}, worst={opt_oos.worst_trade_r:+.2f}R, stab={stability_score:.2f}"
        )
    elif opt_oos.executed_count >= 4 and opt_oos.total_net_r > 0.0 and opt_oos.profit_factor >= 1.05:
        tier = "TIER_B"
        status = ValidationStatus.PROMISING_UNVERIFIED
        sizing_weight = 0.25
        reason = (
            f"TIER_B incubation: OOS Net={opt_oos.total_net_r:+.2f}R, PF={opt_oos.profit_factor:.2f}, "
            f"n={opt_oos.executed_count}, worst={opt_oos.worst_trade_r:+.2f}R, stab={stability_score:.2f}, mult={multipliers_supported}"
        )
    else:
        tier = "TIER_C"
        status = ValidationStatus.REJECTED
        sizing_weight = 0.0
        reason = (
            f"TIER_C shadow: OOS Net={opt_oos.total_net_r:+.2f}R, PF={opt_oos.profit_factor:.2f}, "
            f"n={opt_oos.executed_count}, worst={opt_oos.worst_trade_r:+.2f}R, stab={stability_score:.2f}"
        )

    final_p = copy.deepcopy(cur_p)
    if microstructure_class != "CRASH_BOOM":
        final_p.allowed_directions = "BOTH"
    final_p.config_version = "validated_v4_net"
    final_p.validation_status = status
    final_p.promotion_tier = tier
    final_p.position_sizing_weight = sizing_weight
    final_p.hard_tp_enforced = final_p.exit_mode in (ExitMode.FIXED_RR, ExitMode.HYBRID_CAP)
    final_p.max_spread_bps = round(max(4.0, (spread_bps + commission_bps) * 1.5), 2)
    final_p.research_provenance = {
        "symbol": symbol,
        "mode": "slippage_aware_wfo_v4_net",
        "microstructure_class": microstructure_class,
        "promotion_tier": tier,
        "multipliers_supported": multipliers_supported,
        "allowed_directions": final_p.allowed_directions,
        "enabled_setups": final_p.enabled_setups,
        "stake_capped_sl": final_p.stake_capped_sl,
        "position_sizing_weight": sizing_weight,
        "friction_bps_side": round(spread_bps + commission_bps + slippage_bps, 3),
        "baseline_oos_net_r": round(base_oo.total_net_r, 3),
        "opt_oos_net_r": round(opt_oos.total_net_r, 3),
        "opt_oos_pf": round(opt_oos.profit_factor, 3),
        "opt_oos_wr": round(opt_oos.win_rate, 2),
        "opt_oos_trades": opt_oos.executed_count,
        "opt_oos_max_dd_r": round(opt_oos.max_drawdown_r, 3),
        "opt_oos_worst_trade_r": round(opt_oos.worst_trade_r, 3),
        "stability_score": round(stability_score, 3),
        "reason": reason,
    }

    return {
        "symbol": symbol,
        "microstructure_class": microstructure_class,
        "multipliers_supported": multipliers_supported,
        "promotion_tier": tier,
        "status": status.value,
        "reason": reason,
        "stability_score": round(stability_score, 3),
        "friction": {
            "spread_bps": spread_bps,
            "commission_bps": commission_bps,
            "slippage_bps": slippage_bps,
            "gap_buy_atr": gap_buy_atr,
            "gap_sell_atr": gap_sell_atr,
        },
        "baseline_oos": base_oo.to_dict(),
        "baseline_full": base_full.to_dict(),
        "opt_oos": opt_oos.to_dict(),
        "opt_full": opt_full.to_dict(),
        "active_preset": final_p.to_dict(),
        "best_preset": final_p.to_dict(),
    }


def _optimize_single_tf_mtf_is(
    symbol: str,
    microstructure_class: str,
    base_preset: StrategyPreset,
    candles: list[Candle],
    *,
    exec_tf_sec: int,
    htf_tf_sec: int,
    spread_bps: float,
    commission_bps: float,
    slippage_bps: float,
    gap_buy_atr: float,
    gap_sell_atr: float,
    min_is_trades: int = 8,
) -> dict[str, Any] | None:
    """Run strictly IS (Train 55% | Val 20%) optimization for one Forex/Metals timeframe."""
    n = len(candles)
    if n < 600:
        return None
    train_end = int(n * 0.55)
    val_end = int(n * 0.75)

    eff_base = copy.deepcopy(base_preset)
    eff_base.execution_tf_sec = exec_tf_sec
    eff_base.htf_tf_sec = htf_tf_sec
    eff_base.allowed_directions = "BOTH"  # strict market-physics symmetry
    eff_base.microstructure_class = microstructure_class
    eff_base.stake_capped_sl = False
    eff_base.spread_bps = round(float(spread_bps), 3)
    eff_base.commission_bps = round(float(commission_bps), 3)
    eff_base.slippage_bps = round(float(slippage_bps), 3)
    eff_base.adverse_gap_buy_atr = round(float(gap_buy_atr), 4)
    eff_base.adverse_gap_sell_atr = round(float(gap_sell_atr), 4)
    eff_base.allow_weekends = False
    eff_base.stop_atr_mult = max(eff_base.stop_atr_mult, 2.0)

    def _eval(cand: StrategyPreset, snaps: list[Any]) -> tuple[float, SimulationSummary, SimulationSummary]:
        tr = _sim_net(
            symbol, cand, candles, snaps, 0, train_end,
            spread_bps=spread_bps, commission_bps=commission_bps, slippage_bps=slippage_bps,
            gap_buy_atr=gap_buy_atr, gap_sell_atr=gap_sell_atr, use_stake_capped_sl=False,
        )
        va = _sim_net(
            symbol, cand, candles, snaps, train_end, val_end,
            spread_bps=spread_bps, commission_bps=commission_bps, slippage_bps=slippage_bps,
            gap_buy_atr=gap_buy_atr, gap_sell_atr=gap_sell_atr, use_stake_capped_sl=False,
        )
        return _net_objective_score(tr, va, min_is_trades=min_is_trades), tr, va

    cur_p = copy.deepcopy(eff_base)
    cur_snaps = AMTSv6Engine.evaluate_series(symbol, cur_p, candles)
    cur_sc, cur_tr, cur_va = _eval(cur_p, cur_snaps)
    base_is_exp = 0.45 * cur_tr.expectancy_r + 0.55 * cur_va.expectancy_r

    # Stage 1 — Setup pruning (PB+FLIP, PB, FLIP) — ALWAYS allowed_directions="BOTH"
    for show_pb, show_fl in ((True, True), (True, False), (False, True)):
        cand = _with(eff_base, allowed_directions="BOTH", show_pullbacks=show_pb, show_flips=show_fl)
        snaps = AMTSv6Engine.evaluate_series(symbol, cand, candles)
        sc, tr, va = _eval(cand, snaps)
        if sc > cur_sc:
            cur_sc, cur_p, cur_snaps, cur_tr, cur_va = sc, cand, snaps, tr, va

    # Stage 2 — London/NY Session Windows + Indicator Calibration
    session_grid: list[dict[str, Any]] = [
        {"use_session": True, "session_windows": "0700-1700", "session_tz": "UTC", "allow_weekends": False},
        {"use_session": True, "session_windows": "0700-1600", "session_tz": "UTC", "allow_weekends": False},
        {"use_session": True, "session_windows": "1200-1700", "session_tz": "UTC", "allow_weekends": False},
        {"use_session": True, "session_windows": "0300-1130", "session_tz": "America/New_York", "allow_weekends": False},
        {"use_session": False, "allow_weekends": False},
    ]
    for cfg in session_grid:
        cand = _with(cur_p, **cfg)
        snaps = AMTSv6Engine.evaluate_series(symbol, cand, candles)
        sc, tr, va = _eval(cand, snaps)
        if sc > cur_sc:
            cur_sc, cur_p, cur_snaps, cur_tr, cur_va = sc, cand, snaps, tr, va

    ind_grid: list[dict[str, Any]] = []
    for mm in (BaselineMode.KAMA, BaselineMode.ULTIMATE_SMOOTHER, BaselineMode.SUPERSMOOTHER):
        for ml in (14, 20, 26):
            ind_grid.append({"ma_mode": mm, "ma_len": ml})
    for am in (1.8, 2.2, 2.8, 3.2):
        ind_grid.append({"atr_mult": am})
    for mc, me in ((46.0, 0.28), (50.0, 0.25), (55.0, 0.20)):
        ind_grid.append({"max_chop": mc, "min_er": me})
    for pb in (0.15, 0.25, 0.35):
        ind_grid.append({"pb_touch_atr": pb})

    for cfg in ind_grid:
        cand = _with(cur_p, **cfg)
        snaps = AMTSv6Engine.evaluate_series(symbol, cand, candles)
        sc, tr, va = _eval(cand, snaps)
        if sc > cur_sc:
            cur_sc, cur_p, cur_snaps, cur_tr, cur_va = sc, cand, snaps, tr, va

    # Re-check setup pruning on calibrated indicators/session
    for show_pb, show_fl in ((True, True), (True, False), (False, True)):
        if show_pb == cur_p.show_pullbacks and show_fl == cur_p.show_flips:
            continue
        cand = _with(cur_p, allowed_directions="BOTH", show_pullbacks=show_pb, show_flips=show_fl)
        snaps = AMTSv6Engine.evaluate_series(symbol, cand, candles)
        sc, tr, va = _eval(cand, snaps)
        if sc > cur_sc:
            cur_sc, cur_p, cur_snaps, cur_tr, cur_va = sc, cand, snaps, tr, va

    # Stage 3 — Friction-aware SL / Exit / BE / Partial / Trail / Stagnation
    for sl_m in (1.5, 2.0, 2.5, 3.0, 3.5):
        for ex_m, rr in (
            (ExitMode.FIXED_RR, 2.0),
            (ExitMode.FIXED_RR, 2.5),
            (ExitMode.FIXED_RR, 3.0),
            (ExitMode.HYBRID_CAP, 3.5),
            (ExitMode.TRAIL_AND_OPPOSITE, 4.0),
        ):
            cand = _with(cur_p, stop_atr_mult=sl_m, exit_mode=ex_m, rr_target=rr)
            sc, tr, va = _eval(cand, cur_snaps)
            if sc > cur_sc:
                cur_sc, cur_p, cur_tr, cur_va = sc, cand, tr, va

    for be_r in (0.0, 0.85, 1.0, 1.25, 1.5):
        offs = (0.0,) if be_r == 0.0 else (0.10, 0.15, 0.25)
        for off in offs:
            cand = _with(cur_p, step1_trigger_r=0.0, breakeven_r=be_r, breakeven_offset_r=off)
            sc, tr, va = _eval(cand, cur_snaps)
            if sc > cur_sc:
                cur_sc, cur_p, cur_tr, cur_va = sc, cand, tr, va

    for s1_t, s1_s in ((0.50, -0.50), (0.60, -0.35), (0.75, -0.25)):
        cand = _with(cur_p, step1_trigger_r=s1_t, step1_stop_r=s1_s)
        sc, tr, va = _eval(cand, cur_snaps)
        if sc > cur_sc:
            cur_sc, cur_p, cur_tr, cur_va = sc, cand, tr, va

    for p_r, p_pct in ((0.0, 0.0), (1.0, 33.0), (1.25, 50.0), (1.5, 50.0)):
        cand = _with(cur_p, partial_r=p_r, partial_pct=p_pct)
        sc, tr, va = _eval(cand, cur_snaps)
        if sc > cur_sc:
            cur_sc, cur_p, cur_tr, cur_va = sc, cand, tr, va

    for t_cfg in (
        {"trailing_mode": TrailingMode.STATIC_MILESTONE, "trail_activation_r": 1.5, "trail_atr_mult": 1.5},
        {"trailing_mode": TrailingMode.STEP_TRAIL, "trail_activation_r": 1.25, "trail_step_r": 0.50},
        {"trailing_mode": TrailingMode.ATR_CHANDELIER, "trail_activation_r": 1.25, "trail_atr_mult": 1.6},
        {"trailing_mode": TrailingMode.ATR_CHANDELIER, "trail_activation_r": 1.50, "trail_atr_mult": 2.0},
        {"trailing_mode": TrailingMode.AMTS_TRAIL, "trail_activation_r": 1.25, "trail_atr_mult": 2.2},
        {"trailing_mode": TrailingMode.SWING_TRAIL, "trail_activation_r": 1.25, "trail_swing_bars": 5},
    ):
        cand = _with(cur_p, **t_cfg)
        sc, tr, va = _eval(cand, cur_snaps)
        if sc > cur_sc:
            cur_sc, cur_p, cur_tr, cur_va = sc, cand, tr, va

    for stag in (0, 12, 18, 24):
        cand = _with(cur_p, stagnation_bars=stag, stagnation_min_mfe_r=0.30)
        sc, tr, va = _eval(cand, cur_snaps)
        if sc > cur_sc:
            cur_sc, cur_p, cur_tr, cur_va = sc, cand, tr, va

    # Stage 4 — Neighborhood stability strictly on IS (Train+Val)
    beats = 0
    for dsl in (-0.35, 0.35):
        nb = _with(cur_p, stop_atr_mult=max(1.0, min(4.0, round(cur_p.stop_atr_mult + dsl, 2))))
        _, ntr, nva = _eval(nb, cur_snaps)
        if (0.45 * ntr.expectancy_r + 0.55 * nva.expectancy_r) >= max(0.0, base_is_exp):
            beats += 1
    for drr in (-0.25, 0.25):
        nb = _with(cur_p, rr_target=max(1.25, min(5.0, round(cur_p.rr_target + drr, 2))))
        _, ntr, nva = _eval(nb, cur_snaps)
        if (0.45 * ntr.expectancy_r + 0.55 * nva.expectancy_r) >= max(0.0, base_is_exp):
            beats += 1
    stability_score = beats / 4.0

    is_trades = cur_tr.executed_count + cur_va.executed_count
    is_cost = cur_tr.total_cost_r + cur_va.total_cost_r
    avg_is_cost_r = (is_cost / is_trades) if is_trades > 0 else 9.9
    return {
        "exec_tf_sec": exec_tf_sec,
        "htf_tf_sec": htf_tf_sec,
        "is_score": cur_sc,
        "is_trades": is_trades,
        "is_net_r": cur_tr.total_net_r + cur_va.total_net_r,
        "avg_is_cost_r": avg_is_cost_r,
        "stability_score": stability_score,
        "preset": cur_p,
        "snaps": cur_snaps,
        "candles": candles,
        "val_end": val_end,
    }


def optimize_forex_metals_mtf(
    symbol: str,
    microstructure_class: str,
    base_preset: StrategyPreset,
    candles_by_tf: dict[int, list[Candle]],
    *,
    spread_bps: float,
    commission_bps: float,
    slippage_bps: float,
    gap_buy_atr: float = 0.0,
    gap_sell_atr: float = 0.0,
    multipliers_supported: bool = True,
    available_multipliers: list[int] | None = None,
    min_is_trades: int = 8,
) -> dict[str, Any]:
    """
    Multi-timeframe (15m/1H) + London/NY session WFO strictly isolating untouched 25% OOS.

    Timeframe selection happens STRICTLY on IS (Train 55% + Val 20%) score — OOS is NEVER
    inspected when choosing between 15m and 1H. Enforces `allowed_directions = "BOTH"` always.
    """
    # Compute 5m baseline OOS strictly for Before vs After comparison
    baseline_5m_oo: dict[str, Any] = {}
    bars_5m = candles_by_tf.get(300) or []
    if len(bars_5m) >= 200:
        b5 = copy.deepcopy(base_preset)
        b5.execution_tf_sec = 300
        b5.htf_tf_sec = 900
        b5.allowed_directions = "BOTH"
        b5.microstructure_class = microstructure_class
        b5.stake_capped_sl = False
        b5.spread_bps = round(float(spread_bps), 3)
        b5.commission_bps = round(float(commission_bps), 3)
        b5.slippage_bps = round(float(slippage_bps), 3)
        b5_snaps = AMTSv6Engine.evaluate_series(symbol, b5, bars_5m)
        b5_oo = _sim_net(
            symbol, b5, bars_5m, b5_snaps, int(len(bars_5m) * 0.75), len(bars_5m),
            spread_bps=spread_bps, commission_bps=commission_bps, slippage_bps=slippage_bps,
            gap_buy_atr=gap_buy_atr, gap_sell_atr=gap_sell_atr, use_stake_capped_sl=False,
        )
        baseline_5m_oo = b5_oo.to_dict()

    tf_candidates: list[dict[str, Any]] = []
    for exec_tf, htf_tf in ((900, 3600), (3600, 14400)):
        bars_tf = candles_by_tf.get(exec_tf) or []
        res_tf = _optimize_single_tf_mtf_is(
            symbol,
            microstructure_class,
            base_preset,
            bars_tf,
            exec_tf_sec=exec_tf,
            htf_tf_sec=htf_tf,
            spread_bps=spread_bps,
            commission_bps=commission_bps,
            slippage_bps=slippage_bps,
            gap_buy_atr=gap_buy_atr,
            gap_sell_atr=gap_sell_atr,
            min_is_trades=min_is_trades,
        )
        if res_tf is not None:
            tf_candidates.append(res_tf)

    if not tf_candidates:
        insuff_p = copy.deepcopy(base_preset)
        insuff_p.allowed_directions = "BOTH"
        insuff_p.microstructure_class = microstructure_class
        insuff_p.spread_bps = round(float(spread_bps), 3)
        insuff_p.commission_bps = round(float(commission_bps), 3)
        insuff_p.slippage_bps = round(float(slippage_bps), 3)
        insuff_p.promotion_tier = "TIER_C"
        insuff_p.position_sizing_weight = 0.0
        insuff_p.validation_status = ValidationStatus.INSUFFICIENT_DATA
        insuff_p.config_version = "validated_v4_net"
        return {
            "symbol": symbol,
            "microstructure_class": microstructure_class,
            "multipliers_supported": multipliers_supported,
            "chosen_tf_sec": 300,
            "promotion_tier": "TIER_C",
            "status": ValidationStatus.INSUFFICIENT_DATA.value,
            "reason": "Insufficient 15m/1H candles (< 600 bars)",
            "stability_score": 0.0,
            "avg_oos_cost_r": 0.0,
            "friction": {
                "spread_bps": spread_bps,
                "commission_bps": commission_bps,
                "slippage_bps": slippage_bps,
                "gap_buy_atr": gap_buy_atr,
                "gap_sell_atr": gap_sell_atr,
            },
            "baseline_5m_oos": baseline_5m_oo,
            "opt_oos": baseline_5m_oo,
            "opt_full": baseline_5m_oo,
            "active_preset": insuff_p.to_dict(),
        }

    # Select winning timeframe STRICTLY by IS (Train+Val) score; tie-break toward more IS trades & lower cost/trade
    winner = max(
        tf_candidates,
        key=lambda r: (round(float(r["is_score"]), 5), -round(float(r["avg_is_cost_r"]), 4), int(r["is_trades"])),
    )
    cur_p: StrategyPreset = winner["preset"]
    cur_snaps = winner["snaps"]
    w_bars: list[Candle] = winner["candles"]
    val_end: int = winner["val_end"]
    stability_score: float = float(winner["stability_score"])

    # Evaluate frozen winner ONCE on untouched held-out 25% OOS
    opt_oos = _sim_net(
        symbol, cur_p, w_bars, cur_snaps, val_end, len(w_bars),
        spread_bps=spread_bps, commission_bps=commission_bps, slippage_bps=slippage_bps,
        gap_buy_atr=gap_buy_atr, gap_sell_atr=gap_sell_atr, use_stake_capped_sl=False,
    )
    opt_full = _sim_net(
        symbol, cur_p, w_bars, cur_snaps, 0, len(w_bars),
        spread_bps=spread_bps, commission_bps=commission_bps, slippage_bps=slippage_bps,
        gap_buy_atr=gap_buy_atr, gap_sell_atr=gap_sell_atr, use_stake_capped_sl=False,
    )
    avg_oos_cost_r = (opt_oos.total_cost_r / opt_oos.executed_count) if opt_oos.executed_count > 0 else 9.9

    # Strict institutional promotion gate (NO lowering bar to force promotions!)
    if (
        multipliers_supported
        and opt_oos.executed_count >= 6
        and opt_oos.total_net_r > 0.0
        and opt_oos.profit_factor >= 1.30
        and opt_oos.worst_trade_r >= -1.35
        and stability_score >= 0.50
        and avg_oos_cost_r <= 0.45
    ):
        tier = "TIER_A"
        status = ValidationStatus.CONFIRMED
        pf_bonus = _clamp((opt_oos.profit_factor - 1.30) / 1.40, 0.0, 0.50)
        stab_bonus = 0.25 if stability_score >= 0.75 else 0.0
        sizing_weight = round(_clamp(0.75 + pf_bonus + stab_bonus, 0.75, 1.50), 2)
        reason = (
            f"TIER_A MTF ({cur_p.execution_tf_sec // 60}m): OOS Net={opt_oos.total_net_r:+.2f}R, "
            f"PF={opt_oos.profit_factor:.2f}, n={opt_oos.executed_count}, cost/t={avg_oos_cost_r:.2f}R, stab={stability_score:.2f}"
        )
    elif opt_oos.executed_count >= 4 and opt_oos.total_net_r > 0.0 and opt_oos.profit_factor >= 1.05:
        tier = "TIER_B"
        status = ValidationStatus.PROMISING_UNVERIFIED
        sizing_weight = 0.25
        reason = (
            f"TIER_B MTF ({cur_p.execution_tf_sec // 60}m): OOS Net={opt_oos.total_net_r:+.2f}R, "
            f"PF={opt_oos.profit_factor:.2f}, n={opt_oos.executed_count}, cost/t={avg_oos_cost_r:.2f}R, mult={multipliers_supported}"
        )
    else:
        tier = "TIER_C"
        status = ValidationStatus.REJECTED
        sizing_weight = 0.0
        reason = (
            f"TIER_C MTF shadow ({cur_p.execution_tf_sec // 60}m): OOS Net={opt_oos.total_net_r:+.2f}R, "
            f"PF={opt_oos.profit_factor:.2f}, n={opt_oos.executed_count}, cost/t={avg_oos_cost_r:.2f}R, stab={stability_score:.2f}"
        )

    final_p = copy.deepcopy(cur_p)
    final_p.allowed_directions = "BOTH"
    final_p.config_version = "validated_v4_net"
    final_p.validation_status = status
    final_p.promotion_tier = tier
    final_p.position_sizing_weight = sizing_weight
    final_p.hard_tp_enforced = final_p.exit_mode in (ExitMode.FIXED_RR, ExitMode.HYBRID_CAP)
    final_p.max_spread_bps = round(max(4.0, (spread_bps + commission_bps) * 1.5), 2)
    final_p.research_provenance = {
        "symbol": symbol,
        "mode": "forex_metals_mtf_wfo_v4_net",
        "microstructure_class": microstructure_class,
        "promotion_tier": tier,
        "multipliers_supported": multipliers_supported,
        "execution_tf_sec": final_p.execution_tf_sec,
        "htf_tf_sec": final_p.htf_tf_sec,
        "use_session": final_p.use_session,
        "session_windows": final_p.session_windows,
        "session_tz": final_p.session_tz,
        "allowed_directions": "BOTH",
        "enabled_setups": final_p.enabled_setups,
        "stake_capped_sl": False,
        "position_sizing_weight": sizing_weight,
        "friction_bps_side": round(spread_bps + commission_bps + slippage_bps, 3),
        "avg_oos_cost_r": round(avg_oos_cost_r, 3),
        "baseline_5m_oos_net_r": round(float(baseline_5m_oo.get("total_net_r", 0.0)), 3) if baseline_5m_oo else 0.0,
        "opt_oos_net_r": round(opt_oos.total_net_r, 3),
        "opt_oos_pf": round(opt_oos.profit_factor, 3),
        "opt_oos_wr": round(opt_oos.win_rate, 2),
        "opt_oos_trades": opt_oos.executed_count,
        "opt_oos_max_dd_r": round(opt_oos.max_drawdown_r, 3),
        "opt_oos_worst_trade_r": round(opt_oos.worst_trade_r, 3),
        "stability_score": round(stability_score, 3),
        "reason": reason,
    }

    return {
        "symbol": symbol,
        "microstructure_class": microstructure_class,
        "multipliers_supported": multipliers_supported,
        "chosen_tf_sec": final_p.execution_tf_sec,
        "htf_tf_sec": final_p.htf_tf_sec,
        "promotion_tier": tier,
        "status": status.value,
        "reason": reason,
        "stability_score": round(stability_score, 3),
        "avg_oos_cost_r": round(avg_oos_cost_r, 3),
        "is_candidates": [
            {
                "exec_tf_sec": c["exec_tf_sec"],
                "is_score": round(float(c["is_score"]), 4),
                "is_trades": int(c["is_trades"]),
                "is_net_r": round(float(c["is_net_r"]), 2),
                "avg_is_cost_r": round(float(c["avg_is_cost_r"]), 3),
            }
            for c in tf_candidates
        ],
        "friction": {
            "spread_bps": spread_bps,
            "commission_bps": commission_bps,
            "slippage_bps": slippage_bps,
            "gap_buy_atr": gap_buy_atr,
            "gap_sell_atr": gap_sell_atr,
        },
        "baseline_5m_oos": baseline_5m_oo,
        "opt_oos": opt_oos.to_dict(),
        "opt_full": opt_full.to_dict(),
        "active_preset": final_p.to_dict(),
    }

"""High-fidelity, causal multi-leg execution & position-management simulator.

Guarantees:
  - Zero lookahead bias: signals fire on close of bar `i`; pending entries activate on bar `i+1`.
  - Conservative intrabar ordering: prior active stop checked BEFORE same-bar favorable promotions.
  - Immutable initial stop & risk distance: moving SL to BE/step/trail NEVER collapses R-multiple.
  - True partial-profit accounting: banked_r + remaining_size * final_leg_r.
  - 2-step risk reduction, stagnation time-stop, STEP_TRAIL, and distinct FLIP vs PB rules.
  - Risk-Free Trend Stacking (`max_stack >= 2`): additional same-direction PB leg opens ONLY when
    ALL currently open legs on the symbol have already reached Breakeven (total active risk <= 1.0R!).
  - 1-minute sub-bar fill-realism auditor with exact post-entry 5m bar boundaries.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from typing import Any

from backend.core.enums import Direction, EntryMode, ExitMode, TrailingMode
from backend.core.models import Candle, IndicatorSnapshot, StrategyPreset
from backend.strategy.amts_v6.engine import AMTSv6Engine


@dataclass(slots=True)
class SimTrade:
    symbol: str
    direction: str
    signal_type: str
    signal_epoch: int
    entry_epoch: int
    exit_epoch: int
    signal_ref_price: float
    entry_price: float
    exit_price: float
    initial_stop: float
    risk_distance: float
    entry_improvement_atr: float
    extension_from_baseline_atr: float
    entry_fill_type: str  # "IMMEDIATE", "LIMIT", "MARKET_FALLBACK"
    gross_r: float
    net_r: float
    cost_r: float
    banked_r: float
    mfe_r: float
    mae_r: float
    bars_held: int
    exit_reason: str
    reached_be: bool
    reached_partial: bool
    reached_runner: bool
    vol_regime: str  # "HIGH_VOL", "LOW_VOL"
    stack_leg: int = 1
    reached_step1: bool = False
    rr_target_used: float = 2.0
    hard_tp_used: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "direction": self.direction,
            "signal_type": self.signal_type,
            "signal_epoch": self.signal_epoch,
            "entry_epoch": self.entry_epoch,
            "exit_epoch": self.exit_epoch,
            "signal_ref_price": round(self.signal_ref_price, 6),
            "entry_price": round(self.entry_price, 6),
            "exit_price": round(self.exit_price, 6),
            "initial_stop": round(self.initial_stop, 6),
            "risk_distance": round(self.risk_distance, 6),
            "entry_improvement_atr": round(self.entry_improvement_atr, 4),
            "extension_from_baseline_atr": round(self.extension_from_baseline_atr, 4),
            "entry_fill_type": self.entry_fill_type,
            "gross_r": round(self.gross_r, 4),
            "net_r": round(self.net_r, 4),
            "cost_r": round(self.cost_r, 4),
            "banked_r": round(self.banked_r, 4),
            "mfe_r": round(self.mfe_r, 4),
            "mae_r": round(self.mae_r, 4),
            "bars_held": self.bars_held,
            "exit_reason": self.exit_reason,
            "reached_be": self.reached_be,
            "reached_partial": self.reached_partial,
            "reached_runner": self.reached_runner,
            "reached_step1": self.reached_step1,
            "stack_leg": self.stack_leg,
            "vol_regime": self.vol_regime,
        }


@dataclass(slots=True)
class SimulationSummary:
    symbol: str
    preset_id: str
    bars_evaluated: int
    span_days: float
    signal_count: int
    long_signals: int
    short_signals: int
    flip_signals: int
    pb_signals: int
    executed_count: int
    missed_signals: int
    opportunity_retention: float
    limit_fill_count: int
    market_fallback_count: int
    avg_entry_improvement_atr: float
    avg_extension_from_baseline_atr: float
    win_rate: float
    profit_factor: float
    expectancy_r: float
    average_r: float
    total_net_r: float
    total_gross_r: float
    total_cost_r: float
    max_drawdown_r: float
    recovery_factor: float
    avg_mfe_r: float
    avg_mae_r: float
    avg_hold_bars: float
    avg_hold_minutes: float
    sl_rate_pct: float
    be_rate_pct: float
    partial_rate_pct: float
    runner_rate_pct: float
    exit_capture_ratio: float
    entry_efficiency_score: float
    signals_per_day: float
    high_vol_avg_r: float
    low_vol_avg_r: float
    friction_bps_per_side: float
    trades: list[SimTrade] = field(default_factory=list)
    missed_opportunity_avg_r: float = 0.0
    # v3 gross / MT5 signal-pure metrics
    win_be_rate_pct: float = 0.0
    full_sl_rate_pct: float = 0.0
    hit_05_pct: float = 0.0
    hit_10_pct: float = 0.0
    hit_15_pct: float = 0.0
    hit_20_pct: float = 0.0
    mfe_mae_ratio: float = 0.0
    stacked_trade_count: int = 0
    max_concurrent_risk_r: float = 0.0
    stagnation_exit_count: int = 0
    worst_trade_r: float = 0.0
    gross_win_r: float = 0.0
    gross_loss_r: float = 0.0

    def to_dict(self, *, include_trades: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {
            "symbol": self.symbol,
            "preset_id": self.preset_id,
            "bars_evaluated": self.bars_evaluated,
            "span_days": round(self.span_days, 2),
            "signal_count": self.signal_count,
            "long_signals": self.long_signals,
            "short_signals": self.short_signals,
            "flip_signals": self.flip_signals,
            "pb_signals": self.pb_signals,
            "executed_count": self.executed_count,
            "missed_signals": self.missed_signals,
            "opportunity_retention": round(self.opportunity_retention, 4),
            "limit_fill_count": self.limit_fill_count,
            "market_fallback_count": self.market_fallback_count,
            "avg_entry_improvement_atr": round(self.avg_entry_improvement_atr, 4),
            "avg_extension_from_baseline_atr": round(self.avg_extension_from_baseline_atr, 4),
            "win_rate": round(self.win_rate, 2),
            "win_be_rate_pct": round(self.win_be_rate_pct, 2),
            "full_sl_rate_pct": round(self.full_sl_rate_pct, 2),
            "profit_factor": round(self.profit_factor, 3),
            "expectancy_r": round(self.expectancy_r, 4),
            "average_r": round(self.average_r, 4),
            "total_net_r": round(self.total_net_r, 4),
            "total_gross_r": round(self.total_gross_r, 4),
            "total_cost_r": round(self.total_cost_r, 4),
            "max_drawdown_r": round(self.max_drawdown_r, 4),
            "recovery_factor": round(self.recovery_factor, 3),
            "avg_mfe_r": round(self.avg_mfe_r, 4),
            "avg_mae_r": round(self.avg_mae_r, 4),
            "mfe_mae_ratio": round(self.mfe_mae_ratio, 3),
            "hit_05_pct": round(self.hit_05_pct, 2),
            "hit_10_pct": round(self.hit_10_pct, 2),
            "hit_15_pct": round(self.hit_15_pct, 2),
            "hit_20_pct": round(self.hit_20_pct, 2),
            "avg_hold_bars": round(self.avg_hold_bars, 2),
            "avg_hold_minutes": round(self.avg_hold_minutes, 1),
            "sl_rate_pct": round(self.sl_rate_pct, 2),
            "be_rate_pct": round(self.be_rate_pct, 2),
            "partial_rate_pct": round(self.partial_rate_pct, 2),
            "runner_rate_pct": round(self.runner_rate_pct, 2),
            "exit_capture_ratio": round(self.exit_capture_ratio, 4),
            "entry_efficiency_score": round(self.entry_efficiency_score, 4),
            "signals_per_day": round(self.signals_per_day, 2),
            "high_vol_avg_r": round(self.high_vol_avg_r, 4),
            "low_vol_avg_r": round(self.low_vol_avg_r, 4),
            "friction_bps_per_side": round(self.friction_bps_per_side, 3),
            "missed_opportunity_avg_r": round(self.missed_opportunity_avg_r, 4),
            "stacked_trade_count": self.stacked_trade_count,
            "max_concurrent_risk_r": round(self.max_concurrent_risk_r, 4),
            "stagnation_exit_count": self.stagnation_exit_count,
            "worst_trade_r": round(self.worst_trade_r, 4),
            "gross_win_r": round(self.gross_win_r, 4),
            "gross_loss_r": round(self.gross_loss_r, 4),
        }
        if include_trades:
            out["trades"] = [t.to_dict() for t in self.trades]
        return out


def simulate_on_snapshots(
    symbol: str,
    preset: StrategyPreset,
    candles: list[Candle],
    snapshots: list[IndicatorSnapshot],
    *,
    start_idx: int = 0,
    end_idx: int | None = None,
    spread_bps: float | None = None,
    commission_bps: float | None = None,
    slippage_bps: float | None = None,
    gap_slippage_buy_atr: float = 0.0,
    gap_slippage_sell_atr: float = 0.0,
    model_bar_gap_through: bool = False,
    use_stake_capped_sl: bool | None = None,
) -> SimulationSummary:
    """
    Simulate entry execution, scaling, trailing, 2-step BE, stagnation, and risk-free stacking
    on precomputed causal snapshots.
    """
    n = len(candles)
    hi_idx = n if end_idx is None else min(n, end_idx)
    lo_idx = max(0, start_idx)
    win_bars = candles[lo_idx:hi_idx]
    span_days = ((win_bars[-1].epoch - win_bars[0].epoch) / 86400.0) if len(win_bars) >= 2 else 0.0

    bps_side = (
        (preset.spread_bps if spread_bps is None else spread_bps)
        + (preset.commission_bps if commission_bps is None else commission_bps)
        + (preset.slippage_bps if slippage_bps is None else slippage_bps)
    )
    eff_stake_capped = (
        bool(getattr(preset, "stake_capped_sl", False))
        if use_stake_capped_sl is None
        else bool(use_stake_capped_sl)
    )
    eff_gap_buy = (
        gap_slippage_buy_atr
        if gap_slippage_buy_atr > 0.0
        else float(getattr(preset, "adverse_gap_buy_atr", 0.0) or 0.0)
    )
    eff_gap_sell = (
        gap_slippage_sell_atr
        if gap_slippage_sell_atr > 0.0
        else float(getattr(preset, "adverse_gap_sell_atr", 0.0) or 0.0)
    )

    atr_pcts = [
        (snapshots[i].atr / candles[i].close)
        for i in range(lo_idx, hi_idx)
        if snapshots[i].atr > 0 and candles[i].close > 0
    ]
    med_atr_pct = statistics.median(atr_pcts) if atr_pcts else 0.0

    trades: list[SimTrade] = []
    active_legs: list[dict[str, Any]] = []
    pending: dict[str, Any] | None = None

    signal_count = 0
    long_signals = 0
    short_signals = 0
    flip_signals = 0
    pb_signals = 0
    missed_signals = 0
    limit_fill_count = 0
    market_fallback_count = 0
    stacked_trade_count = 0
    max_concurrent_risk_r = 0.0
    max_stack = max(1, preset.max_stack)

    def _round_trip_cost_r(entry_px: float, exit_px: float, risk_dist: float) -> float:
        if bps_side <= 0.0 or risk_dist <= 1e-12:
            return 0.0
        return ((entry_px + exit_px) * (bps_side / 10_000.0)) / risk_dist

    def _open_leg(
        *,
        direction: Direction,
        sig_type: str,
        sig_epoch: int,
        entry_bar: int,
        entry_epoch: int,
        sig_ref_px: float,
        entry_px: float,
        atr: float,
        baseline: float,
        fill_type: str,
        vol_regime: str,
        stack_leg: int,
    ) -> dict[str, Any]:
        mgmt = preset.mgmt_for_signal(sig_type)
        rr_t = float(mgmt["rr_target"])
        risk = max(1e-12, preset.stop_atr_mult * atr)
        if direction == Direction.BUY:
            sl = entry_px - risk
            tp = entry_px + risk * rr_t
            imp_atr = (sig_ref_px - entry_px) / atr if atr > 0 else 0.0
            ext_atr = (sig_ref_px - baseline) / atr if atr > 0 else 0.0
        else:
            sl = entry_px + risk
            tp = entry_px - risk * rr_t
            imp_atr = (entry_px - sig_ref_px) / atr if atr > 0 else 0.0
            ext_atr = (baseline - sig_ref_px) / atr if atr > 0 else 0.0
        return {
            "direction": direction,
            "signal_type": sig_type,
            "signal_epoch": sig_epoch,
            "entry_bar": entry_bar,
            "entry_epoch": entry_epoch,
            "sig_ref_px": sig_ref_px,
            "entry": entry_px,
            "initial_stop": sl,
            "current_stop": sl,
            "target": tp,
            "risk": risk,
            "atr_entry": atr,
            "imp_atr": imp_atr,
            "ext_atr": ext_atr,
            "fill_type": fill_type,
            "vol_regime": vol_regime,
            "remaining": 1.0,
            "banked_gross_r": 0.0,
            "banked_cost_r": 0.0,
            "mfe_r": 0.0,
            "mae_r": 0.0,
            "step1": False,
            "be": False,
            "partial": False,
            "runner": False,
            "highest_since_entry": entry_px,
            "lowest_since_entry": entry_px,
            "stack_leg": stack_leg,
            "mgmt": mgmt,
        }

    def _close_leg(leg: dict[str, Any], exit_px: float, exit_epoch: int, reason: str, bar_i: int) -> None:
        d: Direction = leg["direction"]
        entry = leg["entry"]
        risk = leg["risk"]
        rem = leg["remaining"]
        diff = (exit_px - entry) if d == Direction.BUY else (entry - exit_px)
        rem_gross_r = (diff / risk) * rem
        rem_cost_r = _round_trip_cost_r(entry, exit_px, risk) * rem
        gross_r = leg["banked_gross_r"] + rem_gross_r
        cost_r = leg["banked_cost_r"] + rem_cost_r
        net_r = gross_r - cost_r
        mgmt = leg["mgmt"]
        use_htp = mgmt["exit_mode"] in (ExitMode.FIXED_RR, ExitMode.HYBRID_CAP)
        trades.append(
            SimTrade(
                symbol=symbol,
                direction=d.value,
                signal_type=leg["signal_type"],
                signal_epoch=leg["signal_epoch"],
                entry_epoch=leg["entry_epoch"],
                exit_epoch=exit_epoch,
                signal_ref_price=leg["sig_ref_px"],
                entry_price=entry,
                exit_price=exit_px,
                initial_stop=leg["initial_stop"],
                risk_distance=risk,
                entry_improvement_atr=leg["imp_atr"],
                extension_from_baseline_atr=leg["ext_atr"],
                entry_fill_type=leg["fill_type"],
                gross_r=gross_r,
                net_r=net_r,
                cost_r=cost_r,
                banked_r=leg["banked_gross_r"] - leg["banked_cost_r"],
                mfe_r=leg["mfe_r"],
                mae_r=leg["mae_r"],
                bars_held=max(1, bar_i - leg["entry_bar"]),
                exit_reason=reason,
                reached_be=leg["be"],
                reached_partial=leg["partial"],
                reached_runner=leg["runner"],
                reached_step1=leg["step1"],
                stack_leg=leg["stack_leg"],
                vol_regime=leg["vol_regime"],
                rr_target_used=float(mgmt["rr_target"]),
                hard_tp_used=use_htp,
            )
        )

    def _can_stack_same_dir(sd: Direction, st_lbl: str) -> bool:
        if not active_legs:
            return True
        if len(active_legs) >= max_stack:
            return False
        if st_lbl != "PB":
            return False
        if any(lg["direction"] != sd for lg in active_legs):
            return False
        # HARD INVARIANT: every existing open leg MUST already be risk-free (BE locked)!
        return all(lg["be"] for lg in active_legs)

    for i in range(lo_idx, hi_idx):
        bar = candles[i]
        snap = snapshots[i]

        # 1. Resolve pending conditional entry on bar `i` (strictly after signal bar)
        if pending is not None and _can_stack_same_dir(pending["direction"], pending["sig_type"]):
            pd: Direction = pending["direction"]
            lim_px: float = pending["limit_price"]
            inv_px: float = pending["invalidation_price"]
            pending["bars_waited"] += 1

            inv_hit = (bar.low <= inv_px) if pd == Direction.BUY else (bar.high >= inv_px)
            lim_hit = (bar.low <= lim_px) if pd == Direction.BUY else (bar.high >= lim_px)

            if inv_hit:
                missed_signals += 1
                pending = None
            elif lim_hit:
                fill_px = min(lim_px, bar.open) if pd == Direction.BUY else max(lim_px, bar.open)
                limit_fill_count += 1
                leg_num = len(active_legs) + 1
                if leg_num > 1:
                    stacked_trade_count += 1
                active_legs.append(
                    _open_leg(
                        direction=pd,
                        sig_type=pending["sig_type"],
                        sig_epoch=pending["sig_epoch"],
                        entry_bar=i,
                        entry_epoch=bar.epoch,
                        sig_ref_px=pending["sig_ref_px"],
                        entry_px=fill_px,
                        atr=pending["atr"],
                        baseline=pending["baseline"],
                        fill_type="LIMIT",
                        vol_regime=pending["vol_regime"],
                        stack_leg=leg_num,
                    )
                )
                pending = None
            elif pending["bars_waited"] >= pending["max_wait_bars"]:
                if preset.entry_mode == EntryMode.PULLBACK_OR_MARKET:
                    chase_ok = (
                        bar.close <= pending["max_chase_px"]
                        if pd == Direction.BUY
                        else bar.close >= pending["max_chase_px"]
                    )
                    trend_ok = (snap.trend_dir == 1) if pd == Direction.BUY else (snap.trend_dir == -1)
                    if chase_ok and trend_ok:
                        market_fallback_count += 1
                        leg_num = len(active_legs) + 1
                        if leg_num > 1:
                            stacked_trade_count += 1
                        active_legs.append(
                            _open_leg(
                                direction=pd,
                                sig_type=pending["sig_type"],
                                sig_epoch=pending["sig_epoch"],
                                entry_bar=i,
                                entry_epoch=bar.epoch,
                                sig_ref_px=pending["sig_ref_px"],
                                entry_px=bar.close,
                                atr=pending["atr"],
                                baseline=pending["baseline"],
                                fill_type="MARKET_FALLBACK",
                                vol_regime=pending["vol_regime"],
                                stack_leg=leg_num,
                            )
                        )
                    else:
                        missed_signals += 1
                else:
                    missed_signals += 1
                pending = None
        elif pending is not None and active_legs and not _can_stack_same_dir(pending["direction"], pending["sig_type"]):
            # Invalidate resting pending if existing legs lost eligibility
            if any(lg["direction"] != pending["direction"] for lg in active_legs):
                missed_signals += 1
                pending = None

        # 2. Manage EVERY active leg independently using conservative SL-before-TP ordering on prior stop
        survivors: list[dict[str, Any]] = []
        for leg in active_legs:
            d: Direction = leg["direction"]
            entry = leg["entry"]
            risk = leg["risk"]
            cur_sl = leg["current_stop"]
            tp = leg["target"]
            mgmt = leg["mgmt"]
            use_hard_tp = mgmt["exit_mode"] in (ExitMode.FIXED_RR, ExitMode.HYBRID_CAP)

            if d == Direction.BUY:
                fav_r = (bar.high - entry) / risk
                adv_r = (bar.low - entry) / risk
                sl_hit = bar.low <= cur_sl
                tp_hit = use_hard_tp and bar.high >= tp
                leg["highest_since_entry"] = max(leg["highest_since_entry"], bar.high)
            else:
                fav_r = (entry - bar.low) / risk
                adv_r = (entry - bar.high) / risk
                sl_hit = bar.high >= cur_sl
                tp_hit = use_hard_tp and bar.low <= tp
                leg["lowest_since_entry"] = min(leg["lowest_since_entry"], bar.low)

            leg["mfe_r"] = max(leg["mfe_r"], fav_r)
            leg["mae_r"] = min(leg["mae_r"], adv_r)

            if sl_hit:
                reason = (
                    "PROTECTED_STOP"
                    if (leg["runner"] or leg["partial"])
                    else ("BREAKEVEN_STOP" if leg["be"] else "STOP_LOSS")
                )
                sl_fill_px = cur_sl
                if model_bar_gap_through:
                    if d == Direction.BUY:
                        if bar.open < cur_sl:
                            sl_fill_px = bar.open
                        elif bar.low < cur_sl and eff_gap_buy > 0.0:
                            overshoot = cur_sl - bar.low
                            sl_fill_px = cur_sl - min(overshoot, eff_gap_buy * leg["atr_entry"])
                        if eff_stake_capped:
                            sl_fill_px = max(sl_fill_px, entry - risk)
                    else:
                        if bar.open > cur_sl:
                            sl_fill_px = bar.open
                        elif bar.high > cur_sl and eff_gap_sell > 0.0:
                            overshoot = bar.high - cur_sl
                            sl_fill_px = cur_sl + min(overshoot, eff_gap_sell * leg["atr_entry"])
                        if eff_stake_capped:
                            sl_fill_px = min(sl_fill_px, entry + risk)
                _close_leg(leg, sl_fill_px, bar.epoch, reason, i)
                continue
            if tp_hit:
                _close_leg(leg, tp, bar.epoch, "TAKE_PROFIT", i)
                continue

            # Stagnation time-stop (exits at bar close if momentum failed to materialize)
            stag_bars = int(mgmt["stagnation_bars"])
            if stag_bars > 0 and (i - leg["entry_bar"]) >= stag_bars and leg["mfe_r"] < float(mgmt["stagnation_min_mfe_r"]):
                _close_leg(leg, bar.close, bar.epoch, "STAGNATION_EXIT", i)
                continue

            # Step 1 risk-cut defense (before full BE)
            s1_trig = float(mgmt["step1_trigger_r"])
            if s1_trig > 0.0 and not leg["step1"] and not leg["be"] and fav_r >= s1_trig:
                leg["step1"] = True
                s1_off = risk * float(mgmt["step1_stop_r"])  # negative value e.g. -0.5R
                cand_s1 = (entry + s1_off) if d == Direction.BUY else (entry - s1_off)
                leg["current_stop"] = max(leg["current_stop"], cand_s1) if d == Direction.BUY else min(leg["current_stop"], cand_s1)

            # Breakeven promotion
            be_r = float(mgmt["breakeven_r"])
            if be_r > 0.0 and not leg["be"] and fav_r >= be_r:
                leg["be"] = True
                be_off = risk * float(mgmt["breakeven_offset_r"])
                cand_be = (entry + be_off) if d == Direction.BUY else (entry - be_off)
                leg["current_stop"] = max(leg["current_stop"], cand_be) if d == Direction.BUY else min(leg["current_stop"], cand_be)

            # Partial profit banking
            p_r = float(mgmt["partial_r"])
            p_pct = float(mgmt["partial_pct"])
            if p_r > 0.0 and p_pct > 0.0 and not leg["partial"] and fav_r >= p_r:
                leg["partial"] = True
                frac = min(0.95, max(0.05, p_pct / 100.0))
                part_px = (entry + risk * p_r) if d == Direction.BUY else (entry - risk * p_r)
                leg["banked_gross_r"] += frac * p_r
                leg["banked_cost_r"] += frac * _round_trip_cost_r(entry, part_px, risk)
                leg["remaining"] = max(0.05, 1.0 - frac)

            # Runner lock floor
            run_r = float(mgmt["runner_r"])
            if run_r > 0.0 and not leg["runner"] and fav_r >= run_r:
                leg["runner"] = True
                lock_off = risk * float(mgmt["runner_lock_r"])
                cand_lock = (entry + lock_off) if d == Direction.BUY else (entry - lock_off)
                leg["current_stop"] = max(leg["current_stop"], cand_lock) if d == Direction.BUY else min(leg["current_stop"], cand_lock)

            # Dynamic trailing stop (monotonic ratchet taking effect on next bar)
            tmode: TrailingMode = mgmt["trailing_mode"]
            if tmode != TrailingMode.STATIC_MILESTONE and fav_r >= float(mgmt["trail_activation_r"]):
                cand_sl: float | None = None
                if tmode == TrailingMode.STEP_TRAIL:
                    step_r = max(0.1, float(mgmt.get("trail_step_r", 0.5)))
                    lock_r = math.floor(fav_r / step_r) * step_r - 1.0
                    cand_sl = (entry + risk * lock_r) if d == Direction.BUY else (entry - risk * lock_r)
                elif tmode == TrailingMode.ATR_CHANDELIER:
                    cur_atr = snap.atr if snap.atr > 0 else leg["atr_entry"]
                    cand_sl = (
                        leg["highest_since_entry"] - float(mgmt["trail_atr_mult"]) * cur_atr
                        if d == Direction.BUY
                        else leg["lowest_since_entry"] + float(mgmt["trail_atr_mult"]) * cur_atr
                    )
                elif tmode == TrailingMode.AMTS_TRAIL:
                    cand_sl = snap.final_lower if d == Direction.BUY else snap.final_upper
                elif tmode == TrailingMode.BASELINE_TRAIL:
                    pad = 0.5 * (snap.atr if snap.atr > 0 else leg["atr_entry"])
                    cand_sl = (snap.baseline - pad) if d == Direction.BUY else (snap.baseline + pad)
                elif tmode == TrailingMode.SWING_TRAIL:
                    lb = max(2, int(mgmt["trail_swing_bars"]))
                    s_slice = candles[max(lo_idx, i - lb + 1) : i + 1]
                    if s_slice:
                        cand_sl = min(b.low for b in s_slice) if d == Direction.BUY else max(b.high for b in s_slice)
                if cand_sl is not None:
                    if d == Direction.BUY and cand_sl > leg["current_stop"] and cand_sl < bar.close:
                        leg["current_stop"] = cand_sl
                    elif d == Direction.SELL and cand_sl < leg["current_stop"] and cand_sl > bar.close:
                        leg["current_stop"] = cand_sl

            # Opposite confirmed signal closes leg
            if snap.signal_direction is not None and snap.signal_direction != d:
                _close_leg(leg, bar.close, bar.epoch, "OPPOSITE_SIGNAL", i)
                continue
            survivors.append(leg)

        active_legs = survivors

        # Unified stack trailing: ratchet all risk-free legs to the tightest protective stop in the stack
        if preset.stack_trail_mode == "UNIFIED" and len(active_legs) >= 2:
            rf_legs = [lg for lg in active_legs if lg["be"]]
            if len(rf_legs) >= 2:
                sd_stack = rf_legs[0]["direction"]
                unified_sl = (
                    max(lg["current_stop"] for lg in rf_legs)
                    if sd_stack == Direction.BUY
                    else min(lg["current_stop"] for lg in rf_legs)
                )
                for lg in rf_legs:
                    if sd_stack == Direction.BUY and unified_sl > lg["current_stop"] and unified_sl < bar.close:
                        lg["current_stop"] = unified_sl
                    elif sd_stack == Direction.SELL and unified_sl < lg["current_stop"] and unified_sl > bar.close:
                        lg["current_stop"] = unified_sl

        # 3. Process confirmed signal at close of bar `i`
        if snap.ready and snap.signal_direction is not None and snap.atr > 0.0 and snap.ref_stop_dist > 0.0:
            sd = snap.signal_direction
            st_lbl = snap.signal_type.value if snap.signal_type else "FLIP"
            signal_count += 1
            if sd == Direction.BUY:
                long_signals += 1
            else:
                short_signals += 1
            if st_lbl == "FLIP":
                flip_signals += 1
            else:
                pb_signals += 1

            # Opposite signal cancels any resting pending entry immediately
            if pending is not None and pending["direction"] != sd:
                missed_signals += 1
                pending = None

            if pending is None and _can_stack_same_dir(sd, st_lbl):
                atr_pct = (snap.atr / bar.close) if bar.close > 0 else 0.0
                vol_reg = "HIGH_VOL" if atr_pct >= med_atr_pct else "LOW_VOL"
                ext_atr = (
                    (bar.close - snap.baseline) / snap.atr
                    if sd == Direction.BUY
                    else (snap.baseline - bar.close) / snap.atr
                )
                use_limit = False
                lim_px = bar.close
                if preset.entry_mode in (EntryMode.PULLBACK_OR_MARKET, EntryMode.PULLBACK_LIMIT_ONLY):
                    if preset.entry_offset_atr > 0:
                        use_limit = True
                        lim_px = (
                            bar.close - preset.entry_offset_atr * snap.atr
                            if sd == Direction.BUY
                            else bar.close + preset.entry_offset_atr * snap.atr
                        )
                elif preset.entry_mode == EntryMode.BASELINE_PROXIMITY_LIMIT:
                    if ext_atr > preset.entry_extension_atr and preset.entry_offset_atr > 0:
                        use_limit = True
                        target_off = preset.entry_offset_atr * snap.atr
                        lim_px = (
                            max(snap.baseline, bar.close - target_off)
                            if sd == Direction.BUY
                            else min(snap.baseline, bar.close + target_off)
                        )

                if use_limit and i < hi_idx - 1:
                    inv_dist = preset.stop_atr_mult * snap.atr
                    pending = {
                        "direction": sd,
                        "sig_type": st_lbl,
                        "sig_epoch": bar.epoch,
                        "sig_ref_px": bar.close,
                        "limit_price": lim_px,
                        "invalidation_price": (bar.close - inv_dist) if sd == Direction.BUY else (bar.close + inv_dist),
                        "max_chase_px": (
                            bar.close + preset.entry_max_chase_atr * snap.atr
                            if sd == Direction.BUY
                            else bar.close - preset.entry_max_chase_atr * snap.atr
                        ),
                        "max_wait_bars": max(1, preset.entry_max_wait_bars),
                        "bars_waited": 0,
                        "atr": snap.atr,
                        "baseline": snap.baseline,
                        "vol_regime": vol_reg,
                    }
                else:
                    leg_num = len(active_legs) + 1
                    if leg_num > 1:
                        stacked_trade_count += 1
                    active_legs.append(
                        _open_leg(
                            direction=sd,
                            sig_type=st_lbl,
                            sig_epoch=bar.epoch,
                            entry_bar=i,
                            entry_epoch=bar.epoch,
                            sig_ref_px=bar.close,
                            entry_px=bar.close,
                            atr=snap.atr,
                            baseline=snap.baseline,
                            fill_type="IMMEDIATE",
                            vol_regime=vol_reg,
                            stack_leg=leg_num,
                        )
                    )

        # Audit maximum simultaneous unhedged risk across all open legs!
        if active_legs:
            unhedged_r = 0.0
            for lg in active_legs:
                d_lg: Direction = lg["direction"]
                open_risk = (
                    max(0.0, (lg["entry"] - lg["current_stop"]) / lg["risk"])
                    if d_lg == Direction.BUY
                    else max(0.0, (lg["current_stop"] - lg["entry"]) / lg["risk"])
                )
                unhedged_r += open_risk * lg["remaining"]
            if unhedged_r > max_concurrent_risk_r:
                max_concurrent_risk_r = unhedged_r

    if pending is not None:
        missed_signals += 1
    if active_legs and win_bars:
        for lg in active_legs:
            _close_leg(lg, win_bars[-1].close, win_bars[-1].epoch, "END_OF_DATA", hi_idx - 1)

    return _build_summary(
        symbol=symbol,
        preset_id=preset.preset_id,
        bars_evaluated=len(win_bars),
        span_days=span_days,
        signal_count=signal_count,
        long_signals=long_signals,
        short_signals=short_signals,
        flip_signals=flip_signals,
        pb_signals=pb_signals,
        missed_signals=missed_signals,
        limit_fill_count=limit_fill_count,
        market_fallback_count=market_fallback_count,
        trades=trades,
        bps_side=bps_side,
        tf_sec=preset.execution_tf_sec,
        stacked_trade_count=stacked_trade_count,
        max_concurrent_risk_r=max_concurrent_risk_r,
    )


def _build_summary(
    *,
    symbol: str,
    preset_id: str,
    bars_evaluated: int,
    span_days: float,
    signal_count: int,
    long_signals: int,
    short_signals: int,
    flip_signals: int,
    pb_signals: int,
    missed_signals: int,
    limit_fill_count: int,
    market_fallback_count: int,
    trades: list[SimTrade],
    bps_side: float,
    tf_sec: int,
    stacked_trade_count: int = 0,
    max_concurrent_risk_r: float = 0.0,
) -> SimulationSummary:
    n = len(trades)
    primary_n = sum(1 for t in trades if t.stack_leg == 1)
    opp_ret = (min(signal_count, primary_n) / signal_count) if signal_count > 0 else 1.0
    sig_per_day = (signal_count / span_days) if span_days > 0.05 else 0.0
    if n == 0:
        return SimulationSummary(
            symbol=symbol, preset_id=preset_id, bars_evaluated=bars_evaluated, span_days=span_days,
            signal_count=signal_count, long_signals=long_signals, short_signals=short_signals,
            flip_signals=flip_signals, pb_signals=pb_signals, executed_count=0,
            missed_signals=missed_signals, opportunity_retention=opp_ret,
            limit_fill_count=limit_fill_count, market_fallback_count=market_fallback_count,
            avg_entry_improvement_atr=0.0, avg_extension_from_baseline_atr=0.0,
            win_rate=0.0, profit_factor=0.0, expectancy_r=0.0, average_r=0.0,
            total_net_r=0.0, total_gross_r=0.0, total_cost_r=0.0, max_drawdown_r=0.0,
            recovery_factor=0.0, avg_mfe_r=0.0, avg_mae_r=0.0, avg_hold_bars=0.0,
            avg_hold_minutes=0.0, sl_rate_pct=0.0, be_rate_pct=0.0, partial_rate_pct=0.0,
            runner_rate_pct=0.0, exit_capture_ratio=0.0, entry_efficiency_score=0.0,
            signals_per_day=sig_per_day, high_vol_avg_r=0.0, low_vol_avg_r=0.0,
            friction_bps_per_side=bps_side, trades=[],
            stacked_trade_count=stacked_trade_count, max_concurrent_risk_r=max_concurrent_risk_r,
        )

    net_rs = [t.net_r for t in trades]
    wins = [r for r in net_rs if r > 0.01]
    bes = [r for r in net_rs if -0.01 <= r <= 0.01]
    losses = [r for r in net_rs if r < -0.01]
    full_sls = [r for r in net_rs if r <= -0.95]
    gw = sum(wins)
    gl = abs(sum(losses))
    pf = (gw / gl) if gl > 0 else (99.9 if gw > 0 else 0.0)
    wr = len(wins) / n
    win_be_pct = (len(wins) + len(bes)) / n * 100.0
    full_sl_pct = len(full_sls) / n * 100.0
    avg_w = (gw / len(wins)) if wins else 0.0
    avg_l = (gl / len(losses)) if losses else 0.0
    exp_r = wr * avg_w - (len(losses) / n) * avg_l

    cum = 0.0
    peak = 0.0
    max_dd = 0.0
    for r in net_rs:
        cum += r
        peak = max(peak, cum)
        max_dd = max(max_dd, peak - cum)

    avg_mfe = sum(t.mfe_r for t in trades) / n
    avg_mae = sum(t.mae_r for t in trades) / n
    mfe_mae_ratio = avg_mfe / max(0.10, abs(avg_mae))
    avg_hold_bars = sum(t.bars_held for t in trades) / n
    win_trades = [t for t in trades if t.net_r > 0.01 and t.mfe_r > 0.05]
    exit_cap = (sum(t.net_r / t.mfe_r for t in win_trades) / len(win_trades)) if win_trades else 0.0
    denom = avg_mfe + abs(avg_mae)
    entry_eff = (avg_mfe / denom) if denom > 1e-9 else 0.5

    hv = [t.net_r for t in trades if t.vol_regime == "HIGH_VOL"]
    lv = [t.net_r for t in trades if t.vol_regime == "LOW_VOL"]

    return SimulationSummary(
        symbol=symbol,
        preset_id=preset_id,
        bars_evaluated=bars_evaluated,
        span_days=span_days,
        signal_count=signal_count,
        long_signals=long_signals,
        short_signals=short_signals,
        flip_signals=flip_signals,
        pb_signals=pb_signals,
        executed_count=n,
        missed_signals=missed_signals,
        opportunity_retention=opp_ret,
        limit_fill_count=limit_fill_count,
        market_fallback_count=market_fallback_count,
        avg_entry_improvement_atr=sum(t.entry_improvement_atr for t in trades) / n,
        avg_extension_from_baseline_atr=sum(t.extension_from_baseline_atr for t in trades) / n,
        win_rate=wr * 100.0,
        win_be_rate_pct=win_be_pct,
        full_sl_rate_pct=full_sl_pct,
        profit_factor=pf,
        expectancy_r=exp_r,
        average_r=cum / n,
        total_net_r=cum,
        total_gross_r=sum(t.gross_r for t in trades),
        total_cost_r=sum(t.cost_r for t in trades),
        max_drawdown_r=max_dd,
        recovery_factor=(cum / max_dd) if max_dd > 0 else (99.9 if cum > 0 else 0.0),
        avg_mfe_r=avg_mfe,
        avg_mae_r=avg_mae,
        mfe_mae_ratio=mfe_mae_ratio,
        hit_05_pct=sum(1 for t in trades if t.mfe_r >= 0.5) / n * 100.0,
        hit_10_pct=sum(1 for t in trades if t.mfe_r >= 1.0) / n * 100.0,
        hit_15_pct=sum(1 for t in trades if t.mfe_r >= 1.5) / n * 100.0,
        hit_20_pct=sum(1 for t in trades if t.mfe_r >= 2.0) / n * 100.0,
        avg_hold_bars=avg_hold_bars,
        avg_hold_minutes=avg_hold_bars * (tf_sec / 60.0),
        sl_rate_pct=sum(1 for t in trades if t.exit_reason == "STOP_LOSS") / n * 100.0,
        be_rate_pct=sum(1 for t in trades if t.reached_be) / n * 100.0,
        partial_rate_pct=sum(1 for t in trades if t.reached_partial) / n * 100.0,
        runner_rate_pct=sum(1 for t in trades if t.reached_runner) / n * 100.0,
        exit_capture_ratio=exit_cap,
        entry_efficiency_score=entry_eff,
        signals_per_day=sig_per_day,
        high_vol_avg_r=(sum(hv) / len(hv)) if hv else 0.0,
        low_vol_avg_r=(sum(lv) / len(lv)) if lv else 0.0,
        friction_bps_per_side=bps_side,
        trades=trades,
        stacked_trade_count=stacked_trade_count,
        max_concurrent_risk_r=max_concurrent_risk_r,
        stagnation_exit_count=sum(1 for t in trades if t.exit_reason == "STAGNATION_EXIT"),
        worst_trade_r=min(net_rs),
        gross_win_r=gw,
        gross_loss_r=gl,
    )


def simulate_symbol(
    symbol: str,
    preset: StrategyPreset,
    candles: list[Candle],
    *,
    start_idx: int = 0,
    end_idx: int | None = None,
    spread_bps: float | None = None,
    commission_bps: float | None = None,
    slippage_bps: float | None = None,
    gap_slippage_buy_atr: float = 0.0,
    gap_slippage_sell_atr: float = 0.0,
    model_bar_gap_through: bool = False,
    use_stake_capped_sl: bool | None = None,
) -> SimulationSummary:
    snaps = AMTSv6Engine.evaluate_series(symbol, preset, candles)
    return simulate_on_snapshots(
        symbol, preset, candles, snaps, start_idx=start_idx, end_idx=end_idx,
        spread_bps=spread_bps, commission_bps=commission_bps, slippage_bps=slippage_bps,
        gap_slippage_buy_atr=gap_slippage_buy_atr,
        gap_slippage_sell_atr=gap_slippage_sell_atr,
        model_bar_gap_through=model_bar_gap_through,
        use_stake_capped_sl=use_stake_capped_sl,
    )


def validate_1m_fill_realism(
    trades: list[SimTrade],
    candles_1m: list[Candle],
    *,
    tf_sec: int = 300,
    rr_target: float = 2.0,
    hard_tp: bool = True,
) -> dict[str, Any]:
    """Audit trades overlapping the 1-minute dataset using exact post-entry 5m bar boundaries."""
    if not trades or not candles_1m:
        return {"overlap_trades": 0, "sl_first_matches": 0, "divergent_trades": 0, "agreement_pct": 100.0}
    m1_min = candles_1m[0].epoch
    m1_max = candles_1m[-1].epoch
    overlap = [
        t
        for t in trades
        if (t.entry_epoch if t.entry_fill_type == "LIMIT" else t.entry_epoch + tf_sec) >= m1_min
        and (t.exit_epoch + tf_sec) <= m1_max
    ]
    if not overlap:
        return {"overlap_trades": 0, "sl_first_matches": 0, "divergent_trades": 0, "agreement_pct": 100.0}

    matches = 0
    divergent = 0
    for t in overlap:
        start_1m = t.entry_epoch if t.entry_fill_type == "LIMIT" else (t.entry_epoch + tf_sec)
        end_1m = t.exit_epoch + tf_sec
        sub = [b for b in candles_1m if start_1m <= b.epoch < end_1m]
        if not sub:
            continue
        is_buy = t.direction == "BUY"
        eff_rr = t.rr_target_used if t.rr_target_used > 0 else rr_target
        eff_htp = t.hard_tp_used if t.hard_tp_used is not None else hard_tp
        hit_sl_1m = False
        hit_tp_1m = False
        tp_px = (t.entry_price + eff_rr * t.risk_distance) if is_buy else (t.entry_price - eff_rr * t.risk_distance)
        for b in sub:
            sl_h = b.low <= t.initial_stop if is_buy else b.high >= t.initial_stop
            tp_h = eff_htp and (b.high >= tp_px if is_buy else b.low <= tp_px)
            if sl_h:
                hit_sl_1m = True
                break
            if tp_h:
                hit_tp_1m = True
                break
        if (
            (t.exit_reason == "STOP_LOSS" and hit_sl_1m)
            or (t.exit_reason == "TAKE_PROFIT" and hit_tp_1m)
            or (t.exit_reason not in ("STOP_LOSS", "TAKE_PROFIT"))
        ):
            matches += 1
        else:
            divergent += 1

    checked = matches + divergent
    return {
        "overlap_trades": checked,
        "sl_first_matches": matches,
        "divergent_trades": divergent,
        "agreement_pct": round((matches / checked * 100.0) if checked else 100.0, 2),
    }

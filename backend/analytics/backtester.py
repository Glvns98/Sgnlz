"""Honest, causal, cost-aware AMTS v6 backtester & Walk-Forward Efficiency validator.

Follows the validation protocol from PDF pp. 29–31:
  - Standard OHLC candles only (zero Heikin Ashi fill fabrication).
  - Causal non-repainting evaluation via AMTSv6Engine.evaluate_series.
  - Full friction stack applied per side (spread + commission + slippage in bps).
  - Conservative intrabar ordering: stop-loss checked BEFORE take-profit on ambiguous bars.
  - Rolling 3:1 In-Sample / Out-of-Sample Walk-Forward Efficiency (WFE).
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

from backend.core.enums import Direction
from backend.core.models import Candle, StrategyPreset
from backend.strategy.amts_v6.engine import AMTSv6Engine


@dataclass(slots=True)
class SimulatedTrade:
    symbol: str
    direction: str
    signal_type: str
    entry_epoch: int
    exit_epoch: int
    entry_price: float
    exit_price: float
    initial_stop: float
    risk_distance: float
    gross_r: float
    net_r: float
    cost_r: float
    mfe_r: float
    mae_r: float
    bars_held: int
    exit_reason: str
    reached_be: bool
    reached_partial: bool
    reached_runner: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "direction": self.direction,
            "signal_type": self.signal_type,
            "entry_epoch": self.entry_epoch,
            "exit_epoch": self.exit_epoch,
            "entry_price": round(self.entry_price, 6),
            "exit_price": round(self.exit_price, 6),
            "initial_stop": round(self.initial_stop, 6),
            "risk_distance": round(self.risk_distance, 6),
            "gross_r": round(self.gross_r, 4),
            "net_r": round(self.net_r, 4),
            "cost_r": round(self.cost_r, 4),
            "mfe_r": round(self.mfe_r, 4),
            "mae_r": round(self.mae_r, 4),
            "bars_held": self.bars_held,
            "exit_reason": self.exit_reason,
            "reached_be": self.reached_be,
            "reached_partial": self.reached_partial,
            "reached_runner": self.reached_runner,
        }


@dataclass(slots=True)
class BacktestReport:
    symbol: str
    preset_id: str
    bars_evaluated: int
    trades: list[SimulatedTrade] = field(default_factory=list)
    total_trades: int = 0
    win_rate: float = 0.0
    profit_factor: float = 0.0
    expectancy_r: float = 0.0
    average_r: float = 0.0
    total_net_r: float = 0.0
    total_gross_r: float = 0.0
    max_drawdown_r: float = 0.0
    recovery_factor: float = 0.0
    friction_bps_per_side: float = 0.0
    equity_curve: list[dict[str, Any]] = field(default_factory=list)
    disclaimer: str = (
        "Hypothetical chronological backtest with friction assumptions. "
        "Does NOT represent live verified trading returns."
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "preset_id": self.preset_id,
            "bars_evaluated": self.bars_evaluated,
            "total_trades": self.total_trades,
            "win_rate": round(self.win_rate, 2),
            "profit_factor": round(self.profit_factor, 2),
            "expectancy_r": round(self.expectancy_r, 3),
            "average_r": round(self.average_r, 3),
            "total_net_r": round(self.total_net_r, 3),
            "total_gross_r": round(self.total_gross_r, 3),
            "max_drawdown_r": round(self.max_drawdown_r, 3),
            "recovery_factor": round(self.recovery_factor, 2),
            "friction_bps_per_side": round(self.friction_bps_per_side, 3),
            "equity_curve": self.equity_curve,
            "trades": [t.to_dict() for t in self.trades[-100:]],
            "disclaimer": self.disclaimer,
        }


def _summarize_trades(
    symbol: str,
    preset_id: str,
    bars_count: int,
    trades: list[SimulatedTrade],
    bps_per_side: float,
) -> BacktestReport:
    report = BacktestReport(
        symbol=symbol,
        preset_id=preset_id,
        bars_evaluated=bars_count,
        trades=trades,
        total_trades=len(trades),
        friction_bps_per_side=bps_per_side,
    )
    if not trades:
        return report

    net_rs = [t.net_r for t in trades]
    gross_rs = [t.gross_r for t in trades]
    wins = [r for r in net_rs if r > 0.0]
    losses = [r for r in net_rs if r < 0.0]
    gw = sum(wins)
    gl = abs(sum(losses))
    pf = (gw / gl) if gl > 0 else (99.9 if gw > 0 else 0.0)
    wr = len(wins) / len(trades)
    avg_w = (gw / len(wins)) if wins else 0.0
    avg_l = (gl / len(losses)) if losses else 0.0
    exp_r = wr * avg_w - (len(losses) / len(trades)) * avg_l

    cum = 0.0
    peak = 0.0
    max_dd = 0.0
    curve = []
    for i, t in enumerate(trades, start=1):
        cum += t.net_r
        peak = max(peak, cum)
        max_dd = max(max_dd, peak - cum)
        curve.append({"trade_num": i, "epoch": t.exit_epoch, "net_r": round(t.net_r, 3), "cum_r": round(cum, 3)})

    report.win_rate = wr * 100.0
    report.profit_factor = pf
    report.expectancy_r = exp_r
    report.average_r = cum / len(trades)
    report.total_net_r = cum
    report.total_gross_r = sum(gross_rs)
    report.max_drawdown_r = max_dd
    report.recovery_factor = (cum / max_dd) if max_dd > 0 else (99.9 if cum > 0 else 0.0)
    report.equity_curve = curve
    return report


def run_backtest(
    symbol: str,
    preset: StrategyPreset,
    candles: list[Candle],
    *,
    hard_take_profit: bool = True,
    spread_bps: float | None = None,
    commission_bps: float | None = None,
    slippage_bps: float | None = None,
) -> BacktestReport:
    """Run a strict causal chronological OHLC backtest with per-side friction."""
    ordered = sorted((c for c in candles if c.validate()), key=lambda c: c.epoch)
    bps_side = (
        (preset.spread_bps if spread_bps is None else spread_bps)
        + (preset.commission_bps if commission_bps is None else commission_bps)
        + (preset.slippage_bps if slippage_bps is None else slippage_bps)
    )
    snaps = AMTSv6Engine.evaluate_series(symbol, preset, ordered)
    trades: list[SimulatedTrade] = []

    active: dict[str, Any] | None = None

    def _close_trade(exit_px: float, exit_epoch: int, reason: str, bar_i: int) -> None:
        nonlocal active
        assert active is not None
        direction: Direction = active["direction"]
        entry = active["entry"]
        risk = active["risk"]
        diff = (exit_px - entry) if direction == Direction.BUY else (entry - exit_px)
        gross_r = diff / risk
        # Round-trip friction cost converted to R
        round_trip_cost_px = (entry + exit_px) * (bps_side / 10_000.0)
        cost_r = round_trip_cost_px / risk
        net_r = gross_r - cost_r
        trades.append(
            SimulatedTrade(
                symbol=symbol,
                direction=direction.value,
                signal_type=active["signal_type"],
                entry_epoch=active["entry_epoch"],
                exit_epoch=exit_epoch,
                entry_price=entry,
                exit_price=exit_px,
                initial_stop=active["initial_stop"],
                risk_distance=risk,
                gross_r=gross_r,
                net_r=net_r,
                cost_r=cost_r,
                mfe_r=active["mfe_r"],
                mae_r=active["mae_r"],
                bars_held=max(1, bar_i - active["entry_bar"]),
                exit_reason=reason,
                reached_be=active["be"],
                reached_partial=active["partial"],
                reached_runner=active["runner"],
            )
        )
        active = None

    for i, (bar, snap) in enumerate(zip(ordered, snaps, strict=True)):
        # 1. Manage existing position using conservative SL-before-TP intrabar order
        if active is not None:
            direction = active["direction"]
            entry = active["entry"]
            risk = active["risk"]
            cur_sl = active["current_stop"]
            tp = active["target"]

            if direction == Direction.BUY:
                fav_r = (bar.high - entry) / risk
                adv_r = (bar.low - entry) / risk
                sl_hit = bar.low <= cur_sl
                tp_hit = hard_take_profit and (bar.high >= tp)
            else:
                fav_r = (entry - bar.low) / risk
                adv_r = (entry - bar.high) / risk
                sl_hit = bar.high >= cur_sl
                tp_hit = hard_take_profit and (bar.low <= tp)

            active["mfe_r"] = max(active["mfe_r"], fav_r)
            active["mae_r"] = min(active["mae_r"], adv_r)

            if sl_hit:
                reason = "PROTECTED_STOP" if active["runner"] else ("BREAKEVEN_STOP" if active["be"] else "STOP_LOSS")
                _close_trade(cur_sl, bar.epoch, reason, i)
            elif tp_hit:
                _close_trade(tp, bar.epoch, "TAKE_PROFIT", i)
            else:
                # Apply milestones based on close-of-bar / favorable excursion
                if not active["be"] and fav_r >= preset.breakeven_r:
                    active["be"] = True
                    active["current_stop"] = entry
                if not active["partial"] and fav_r >= preset.partial_r:
                    active["partial"] = True
                if not active["runner"] and fav_r >= preset.runner_r:
                    active["runner"] = True
                    lock_offset = risk * preset.runner_lock_r
                    active["current_stop"] = (
                        max(active["current_stop"], entry + lock_offset)
                        if direction == Direction.BUY
                        else min(active["current_stop"], entry - lock_offset)
                    )
                # Opposite confirmed signal closes position
                if snap.signal_direction is not None and snap.signal_direction != direction:
                    _close_trade(bar.close, bar.epoch, "OPPOSITE_SIGNAL", i)

        # 2. Enter on confirmed signal close (zero lookahead)
        if active is None and snap.ready and snap.signal_direction is not None and snap.ref_stop_dist > 0:
            d = snap.signal_direction
            entry = bar.close
            sl = entry - snap.ref_stop_dist if d == Direction.BUY else entry + snap.ref_stop_dist
            tp = entry + snap.ref_tgt_dist if d == Direction.BUY else entry - snap.ref_tgt_dist
            active = {
                "direction": d,
                "signal_type": snap.signal_type.value if snap.signal_type else "FLIP",
                "entry": entry,
                "entry_epoch": bar.epoch,
                "entry_bar": i,
                "initial_stop": sl,
                "current_stop": sl,
                "target": tp,
                "risk": snap.ref_stop_dist,
                "be": False,
                "partial": False,
                "runner": False,
                "mfe_r": 0.0,
                "mae_r": 0.0,
            }

    if active is not None and ordered:
        _close_trade(ordered[-1].close, ordered[-1].epoch, "END_OF_DATA", len(ordered) - 1)

    return _summarize_trades(symbol, preset.preset_id, len(ordered), trades, bps_side)


def run_walk_forward(
    symbol: str,
    preset: StrategyPreset,
    candles: list[Candle],
    *,
    is_ratio: float = 0.75,
    folds: int = 3,
    hard_take_profit: bool = True,
) -> dict[str, Any]:
    """Chronological 3:1 In-Sample / Out-of-Sample Walk-Forward Efficiency validation."""
    ordered = sorted((c for c in candles if c.validate()), key=lambda c: c.epoch)
    n = len(ordered)
    if n < 80:
        return {
            "symbol": symbol,
            "error": "Insufficient candles for walk-forward validation (need >= 80).",
            "folds": [],
            "wfe_pct": 0.0,
        }

    fold_len = max(40, n // folds)
    fold_results: list[dict[str, Any]] = []
    wfe_values: list[float] = []

    for f in range(folds):
        start = f * fold_len
        end = n if f == folds - 1 else min(n, start + fold_len)
        window = ordered[start:end]
        split = int(len(window) * is_ratio)
        is_bars = window[:split]
        oos_bars = window[split:]
        if len(is_bars) < 25 or len(oos_bars) < 15:
            continue

        is_rep = run_backtest(symbol, preset, is_bars, hard_take_profit=hard_take_profit)
        oos_rep = run_backtest(symbol, preset, oos_bars, hard_take_profit=hard_take_profit)

        if abs(is_rep.average_r) > 1e-6:
            wfe = (oos_rep.average_r / is_rep.average_r) * 100.0
            wfe_values.append(wfe)
        else:
            wfe = 0.0

        fold_results.append(
            {
                "fold": f + 1,
                "is_bars": len(is_bars),
                "oos_bars": len(oos_bars),
                "is_trades": is_rep.total_trades,
                "oos_trades": oos_rep.total_trades,
                "is_avg_r": round(is_rep.average_r, 3),
                "oos_avg_r": round(oos_rep.average_r, 3),
                "is_win_rate": round(is_rep.win_rate, 2),
                "oos_win_rate": round(oos_rep.win_rate, 2),
                "wfe_pct": round(wfe, 1),
            }
        )

    avg_wfe = sum(wfe_values) / len(wfe_values) if wfe_values else 0.0
    # Parameter stability sweep around atr_mult ± 0.2
    stability = []
    for delta in (-0.2, 0.0, 0.2):
        alt = copy.deepcopy(preset)
        alt.atr_mult = max(0.8, min(5.0, round(preset.atr_mult + delta, 2)))
        r = run_backtest(symbol, alt, ordered, hard_take_profit=hard_take_profit)
        stability.append(
            {
                "atr_mult": alt.atr_mult,
                "trades": r.total_trades,
                "total_net_r": round(r.total_net_r, 3),
                "profit_factor": round(r.profit_factor, 2),
            }
        )

    return {
        "symbol": symbol,
        "preset_id": preset.preset_id,
        "folds": fold_results,
        "wfe_pct": round(avg_wfe, 1),
        "pardo_threshold_met": avg_wfe >= 50.0,
        "parameter_stability": stability,
    }

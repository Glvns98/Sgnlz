"""Early-Trend M5 Signal Engine: causal initiation, continuation, exhaustion & provisional alerts."""

from __future__ import annotations

import hashlib
import math

from bot.config.settings import SymbolProfile
from bot.core.enums import (
    MarketRegime,
    SignalType,
    TradeDirection,
)
from bot.core.models import MarketStateSnapshot, Position, TradeSignal
from bot.indicators.early_trend import EarlyTrendConfig, EarlyTrendSnapshot

_STYLE_MODULATORS: dict[str, tuple[float, float]] = {
    "PULLBACK_RESUMPTION": (0.95, 0.92),
    "SWEEP_REVERSAL": (0.88, 1.18),
    "EXHAUSTION_TURN": (1.04, 1.02),
    "EARLY_IGNITION": (1.00, 1.05),
}


class EarlyTrendSignalEngine:
    """Emits Early-Entry, Continuation, Exhaustion/Reversal, and Provisional M5 signals."""

    def __init__(self, config: EarlyTrendConfig | None = None) -> None:
        self.config = config or EarlyTrendConfig()
        self._last_opportunity_bar: dict[str, int] = {}
        self._last_direction: dict[str, TradeDirection] = {}
        self._bar_counter: dict[str, int] = {}

    def reset(self) -> None:
        self._last_opportunity_bar.clear()
        self._last_direction.clear()
        self._bar_counter.clear()

    def _compute_risk_distance(
        self,
        state: MarketStateSnapshot,
        et: EarlyTrendSnapshot,
        symbol_cfg: SymbolProfile,
    ) -> tuple[float, float]:
        atr = (
            et.atr
            if (math.isfinite(et.atr) and et.atr > 0.0)
            else max(state.high - state.low, state.close * 0.0005)
        )
        stop_mult = self.config.scalp_stop_atr_multiple or symbol_cfg.atr_stop_multiple
        rt_cost = max(0.0, (symbol_cfg.spread_bps + symbol_cfg.slippage_bps) * 2.0) / 10000.0
        spread_floor = max(state.close * rt_cost * 1.5, state.close * 0.00025)
        risk_dist = max(atr * stop_mult, spread_floor)
        return atr, risk_dist

    def _compute_trade_geometry(
        self,
        state: MarketStateSnapshot,
        et: EarlyTrendSnapshot,
        symbol_cfg: SymbolProfile,
        direction: TradeDirection,
        entry_style: str,
    ) -> tuple[float, float, float, float, float, float]:
        """Compute empirical ATR/structural stop distance, reachable scalping TP R:R, and cost ratio."""
        atr = (
            et.atr
            if (math.isfinite(et.atr) and et.atr > 0.0)
            else max(state.high - state.low, state.close * 0.0005)
        )
        rt_cost = max(0.0, (symbol_cfg.spread_bps + symbol_cfg.slippage_bps) * 2.0) / 10000.0
        spread_floor = max(state.close * rt_cost * 1.5, state.close * 0.00025)
        sl_factor, tp_r_factor = _STYLE_MODULATORS.get(entry_style, (1.0, 1.0))

        if self.config.scalp_stop_atr_multiple is not None:
            stop_dist = max(atr * self.config.scalp_stop_atr_multiple, spread_floor)
        else:
            base_sl_mult = max(1.25, min(2.50, symbol_cfg.atr_stop_multiple * sl_factor))
            stop_dist = max(atr * base_sl_mult, spread_floor)
            if entry_style == "SWEEP_REVERSAL":
                if direction == TradeDirection.BUY and state.low < state.close:
                    struct_d = (state.close - state.low) + 0.20 * atr
                elif direction == TradeDirection.SELL and state.high > state.close:
                    struct_d = (state.high - state.close) + 0.20 * atr
                else:
                    struct_d = stop_dist
                min_d = max(spread_floor, 0.80 * stop_dist)
                max_d = max(min_d, 1.15 * stop_dist)
                stop_dist = min(max(struct_d, min_d), max_d)

        eff_sl_atr = stop_dist / max(atr, 1e-12)
        if self.config.scalp_take_profit_r is not None:
            tp_r = float(self.config.scalp_take_profit_r)
        else:
            tp_r = round(max(1.20, min(2.20, symbol_cfg.scalp_take_profit_r * tp_r_factor)), 2)

        cost_to_risk = (state.close * rt_cost) / max(stop_dist, 1e-12)
        return atr, stop_dist, eff_sl_atr, tp_r, cost_to_risk, rt_cost

    def evaluate(
        self,
        state: MarketStateSnapshot,
        symbol_cfg: SymbolProfile,
        active_position: Position | None = None,
    ) -> TradeSignal:
        """Evaluate one closed candle MarketStateSnapshot and emit a confirmed TradeSignal."""
        sym = state.symbol
        bar_idx = self._bar_counter.get(sym, 0) + 1
        self._bar_counter[sym] = bar_idx

        et: EarlyTrendSnapshot | None = state.early_trend
        if et is None or not et.is_ready or state.regime == MarketRegime.WARMUP:
            return self._no_action(state, ("indicator_warmup",))

        atr, risk_dist = self._compute_risk_distance(state, et, symbol_cfg)

        if active_position is not None:
            return self._evaluate_active_position_signal(state, et, active_position, risk_dist)

        if state.regime == MarketRegime.ABNORMAL_VOLATILITY:
            return self._no_action(state, ("abnormal_volatility_regime",))

        last_opp = self._last_opportunity_bar.get(sym, -9999)
        if symbol_cfg.cooldown_bars > 0 and (bar_idx - last_opp) <= symbol_cfg.cooldown_bars:
            return self._no_action(state, ("cooldown_active",))

        sig = self._score_entry(
            state=state,
            et=et,
            symbol_cfg=symbol_cfg,
            risk_dist=risk_dist,
            atr=atr,
            bar_idx=bar_idx,
            last_opp=last_opp,
            last_dir=self._last_direction.get(sym),
            is_provisional=False,
        )
        if sig.signal_type in (SignalType.NEW_OPPORTUNITY, SignalType.CONTINUATION) and sig.direction is not None:
            self._last_opportunity_bar[sym] = bar_idx
            self._last_direction[sym] = sig.direction
        return sig

    def evaluate_provisional(
        self,
        state: MarketStateSnapshot,
        provisional_et: EarlyTrendSnapshot,
        symbol_cfg: SymbolProfile,
        *,
        bar_progress: float,
        active_position: Position | None = None,
    ) -> TradeSignal:
        """Evaluate a forming intrabar candle WITHOUT mutating closed-bar state."""
        if not provisional_et.is_ready or state.regime == MarketRegime.WARMUP:
            return self._no_action(state, ("provisional_warmup",), is_provisional=True, bar_progress=bar_progress)

        atr, risk_dist = self._compute_risk_distance(state, provisional_et, symbol_cfg)

        if active_position is not None:
            return self._evaluate_active_position_signal(
                state, provisional_et, active_position, risk_dist, is_provisional=True, bar_progress=bar_progress
            )

        if state.regime == MarketRegime.ABNORMAL_VOLATILITY:
            return self._no_action(state, ("abnormal_volatility_regime",), is_provisional=True, bar_progress=bar_progress)

        sym = state.symbol
        cur_bar = self._bar_counter.get(sym, 0) + 1
        last_opp = self._last_opportunity_bar.get(sym, -9999)
        if symbol_cfg.cooldown_bars > 0 and (cur_bar - last_opp) <= symbol_cfg.cooldown_bars:
            return self._no_action(state, ("cooldown_active",), is_provisional=True, bar_progress=bar_progress)
        return self._score_entry(
            state=state,
            et=provisional_et,
            symbol_cfg=symbol_cfg,
            risk_dist=risk_dist,
            atr=atr,
            bar_idx=cur_bar,
            last_opp=last_opp,
            last_dir=self._last_direction.get(sym),
            is_provisional=True,
            bar_progress=bar_progress,
        )

    def _score_entry(
        self,
        *,
        state: MarketStateSnapshot,
        et: EarlyTrendSnapshot,
        symbol_cfg: SymbolProfile,
        risk_dist: float,
        atr: float,
        bar_idx: int,
        last_opp: int,
        last_dir: TradeDirection | None,
        is_provisional: bool,
        bar_progress: float = 1.0,
    ) -> TradeSignal:
        cfg = self.config
        el = et.edge_long
        pel = 0.0 if et.prev_edge_long is None else et.prev_edge_long
        th = cfg.edge_threshold

        direction: TradeDirection | None = None
        sig_type = SignalType.NO_ACTION
        entry_style = ""
        reasons: list[str] = []

        # Validated M7 probability-edge onset (classify into Continuation vs Early-Entry sub-types)
        if el >= th and pel < th and et.pred_r6 > 0.0:
            direction = TradeDirection.BUY
        elif -el >= th and -pel < th and et.pred_r6 < 0.0:
            direction = TradeDirection.SELL

        if direction is not None:
            d_sign = 1.0 if direction == TradeDirection.BUY else -1.0
            if d_sign * et.kalman_vel_z >= 0.45 and d_sign * et.overextension_z <= 0.40 and abs(et.sweep_reject) < 0.25:
                sig_type = SignalType.CONTINUATION
                entry_style = "PULLBACK_RESUMPTION"
                reasons.extend(["pullback_resumption_continuation", "ml_probability_ignition", "kalman_velocity_aligned"])
            else:
                sig_type = SignalType.NEW_OPPORTUNITY
                if d_sign * et.sweep_reject >= 0.25:
                    entry_style = "SWEEP_REVERSAL"
                    reasons.extend(["early_trend_sweep_reversal", "ml_probability_ignition"])
                elif d_sign * et.ext_12 <= -0.75:
                    entry_style = "EXHAUSTION_TURN"
                    reasons.extend(["early_trend_exhaustion_turn", "ml_probability_ignition"])
                else:
                    entry_style = "EARLY_IGNITION"
                    reasons.extend(["early_trend_kinematic_ignition", "ml_probability_ignition"])

        if direction is None:
            return self._no_action(
                state,
                ("no_early_ignition_edge",),
                is_provisional=is_provisional,
                bar_progress=bar_progress,
            )

        # Suppress immediate duplicate triggers in the same direction within min_signal_gap_bars
        if last_dir == direction and (bar_idx - last_opp) < cfg.min_signal_gap_bars:
            return self._no_action(
                state,
                ("same_direction_gap_guard",),
                is_provisional=is_provisional,
                bar_progress=bar_progress,
            )

        d_sign = 1.0 if direction == TradeDirection.BUY else -1.0
        atr, stop_dist, eff_sl_atr, tp_r, cost_to_risk, _ = self._compute_trade_geometry(
            state, et, symbol_cfg, direction, entry_style
        )

        abs_edge = abs(el)
        aligned_r6 = max(0.0, d_sign * et.pred_r6)
        excess = max(0.0, abs_edge - cfg.edge_threshold)
        cost_penalty = 0.04 * max(0.0, cost_to_risk - 0.35)
        confidence = max(
            0.66,
            min(
                0.96,
                0.66 + 3.60 * excess + 0.06 * min(aligned_r6, 1.0) - cost_penalty,
            ),
        )
        if confidence < symbol_cfg.min_confidence:
            return self._no_action(
                state,
                ("below_confidence_floor",),
                is_provisional=is_provisional,
                bar_progress=bar_progress,
            )

        # Anti-martingale conviction & cost-efficiency position sizing weight [0.50, 1.25]
        if abs_edge >= 0.150:
            edge_f = 1.15
        elif abs_edge >= 0.110:
            edge_f = 1.20
        elif abs_edge >= 0.085:
            edge_f = 1.10
        elif abs_edge >= 0.065:
            edge_f = 0.95
        else:
            edge_f = 0.75

        if cost_to_risk <= 0.15:
            cost_f = 1.05
        elif cost_to_risk <= 0.30:
            cost_f = 1.00
        elif cost_to_risk <= 0.45:
            cost_f = 0.85
        else:
            cost_f = 0.70

        vol_f = 0.85 if state.volatility_ratio >= 2.2 else 1.00
        size_multiplier = round(max(0.50, min(1.25, edge_f * cost_f * vol_f)), 2)

        # Empirical ATR/structural stop & reachable scalping target geometry
        suggested_stop = state.close - stop_dist if direction == TradeDirection.BUY else state.close + stop_dist
        tp_dist = stop_dist * tp_r
        suggested_tp = state.close + tp_dist if direction == TradeDirection.BUY else state.close - tp_dist

        status = "PROVISIONAL" if is_provisional else "CONFIRMED"
        if is_provisional:
            reasons.append("provisional_intrabar_signal")

        meta: dict[str, object] = {
            "engine": "early_trend_v2",
            "model_cohort": et.model_cohort,
            "signal_status": status,
            "bar_progress": round(bar_progress, 3),
            "entry_style": entry_style,
            "edge_long": round(el, 5),
            "p_long": round(et.p_long, 4),
            "p_short": round(et.p_short, 4),
            "pred_r6": round(et.pred_r6, 4),
            "exhaustion_pressure": round(et.exhaustion_pressure, 4),
            "causal_persistence": round(et.causal_persistence, 4),
            "kalman_vel_z": round(et.kalman_vel_z, 4),
            "overextension_z": round(et.overextension_z, 4),
            "atr": round(atr, 6),
            "sl_atr_multiple": round(eff_sl_atr, 2),
            "take_profit_r": round(tp_r, 2),
            "cost_to_risk_r": round(cost_to_risk, 3),
            "size_multiplier": size_multiplier,
        }

        return TradeSignal(
            signal_id=self._make_id(state, sig_type, direction, status),
            symbol=state.symbol,
            direction=direction,
            signal_type=sig_type,
            squeeze_state=state.squeeze_state,
            momentum_state=state.momentum_state,
            momentum_strength=min(1.0, abs_edge / 0.15),
            confidence=round(confidence, 4),
            regime=state.regime,
            timestamp=state.timestamp,
            timeframe_sec=state.timeframe_sec,
            entry_price=state.close,
            suggested_stop=suggested_stop,
            initial_risk_distance=stop_dist,
            suggested_take_profit=suggested_tp,
            reasons=tuple(reasons),
            metadata=meta,
        )

    def _evaluate_active_position_signal(
        self,
        state: MarketStateSnapshot,
        et: EarlyTrendSnapshot,
        position: Position,
        risk_dist: float,
        *,
        is_provisional: bool = False,
        bar_progress: float = 1.0,
    ) -> TradeSignal:
        is_buy = position.direction == TradeDirection.BUY
        d_sign = 1.0 if is_buy else -1.0
        aligned_edge = d_sign * et.edge_long
        aligned_acc = d_sign * et.kalman_acc_z
        exh = et.exhaustion_pressure

        if state.regime == MarketRegime.ABNORMAL_VOLATILITY or (
            aligned_edge <= -self.config.edge_threshold and exh >= 0.55
        ):
            sig_type = SignalType.EXIT_WARNING
            reason = ("early_trend_exit_warning",)
        elif aligned_edge <= -self.config.continuation_edge_threshold or exh >= self.config.exhaustion_warn_threshold:
            sig_type = SignalType.REVERSAL_WARNING
            reason = ("early_trend_exhaustion_or_reversal_warning",)
        elif exh >= 0.45 or aligned_acc <= -0.35:
            sig_type = SignalType.MOMENTUM_WEAKENING
            reason = ("early_trend_momentum_weakening",)
        elif aligned_edge >= self.config.continuation_edge_threshold and aligned_acc > 0.0:
            sig_type = SignalType.MOMENTUM_STRENGTHENING
            reason = ("early_trend_momentum_strengthening",)
        else:
            sig_type = SignalType.NO_ACTION
            reason = ("active_position_steady",)

        status = "PROVISIONAL" if is_provisional else "CONFIRMED"
        return TradeSignal(
            signal_id=self._make_id(state, sig_type, position.direction, status),
            symbol=state.symbol,
            direction=position.direction,
            signal_type=sig_type,
            squeeze_state=state.squeeze_state,
            momentum_state=state.momentum_state,
            momentum_strength=min(1.0, abs(aligned_edge) / 0.15),
            confidence=round(max(0.50, min(0.95, 0.55 + 0.40 * max(exh, abs(aligned_edge) / 0.15))), 4),
            regime=state.regime,
            timestamp=state.timestamp,
            timeframe_sec=state.timeframe_sec,
            entry_price=state.close,
            suggested_stop=position.current_stop,
            initial_risk_distance=risk_dist,
            reasons=reason,
            metadata={
                "engine": "early_trend_v2",
                "signal_status": status,
                "bar_progress": round(bar_progress, 3),
                "exhaustion_pressure": round(exh, 4),
                "edge_long": round(et.edge_long, 5),
                "causal_persistence": round(et.causal_persistence, 4),
            },
        )

    def _no_action(
        self,
        state: MarketStateSnapshot,
        reasons: tuple[str, ...],
        *,
        is_provisional: bool = False,
        bar_progress: float = 1.0,
    ) -> TradeSignal:
        status = "PROVISIONAL" if is_provisional else "CONFIRMED"
        return TradeSignal(
            signal_id=self._make_id(state, SignalType.NO_ACTION, None, status),
            symbol=state.symbol,
            direction=None,
            signal_type=SignalType.NO_ACTION,
            squeeze_state=state.squeeze_state,
            momentum_state=state.momentum_state,
            momentum_strength=state.squeeze.momentum_strength,
            confidence=0.0,
            regime=state.regime,
            timestamp=state.timestamp,
            timeframe_sec=state.timeframe_sec,
            entry_price=state.close,
            suggested_stop=state.close,
            initial_risk_distance=0.0,
            reasons=reasons,
            metadata={
                "engine": "early_trend_v2",
                "signal_status": status,
                "bar_progress": round(bar_progress, 3),
            },
        )

    @staticmethod
    def _make_id(
        state: MarketStateSnapshot,
        sig_type: SignalType,
        direction: TradeDirection | None,
        status: str = "CONFIRMED",
    ) -> str:
        raw = f"et2:{state.symbol}:{state.timeframe_sec}:{state.timestamp.isoformat()}:{sig_type.value}:{direction}:{status}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

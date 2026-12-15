"""Adapter translating VICE5Brain FSM decisions into domain models for Slack, Google Chat & Reddit."""

from __future__ import annotations

import uuid
from datetime import UTC

from bot.core.enums import (
    ExitReason,
    ManagementAction,
    ManagementPolicy,
    MarketRegime,
    MomentumState,
    SignalType,
    SqueezeState,
    TradeDirection,
    TradeStage,
)
from bot.core.models import (
    ClosedTrade,
    ManagementDecision,
    ManagementEvent,
    MarketStateSnapshot,
    Position,
    SqueezeSnapshot,
    TradeSignal,
)
from bot.strategy.calendar import parse_et_timestamp
from bot.strategy.vice5_brain import (
    ActivePosition,
    Bar5m,
    Direction,
    ExitMode,
    OrderAction,
    PendingOrder,
    SignalDecision,
    VICE5Brain,
)


def direction_to_trade_direction(direction: Direction) -> TradeDirection | None:
    if direction == Direction.LONG:
        return TradeDirection.BUY
    if direction == Direction.SHORT:
        return TradeDirection.SELL
    return None


def map_vice5_exit_reason(reason_codes: list[str], final_r: float) -> ExitReason:
    joined = " ".join(reason_codes).upper()
    if "EOD_FLATTEN" in joined:
        return ExitReason.EOD_FLATTEN
    if "STRUCTURAL_THESIS_INVALIDATION" in joined:
        return ExitReason.THESIS_INVALIDATION
    if "DEAD_MONEY_TIME_STOP" in joined:
        return ExitReason.TIME_STAGNATION
    if "HARD_STOP_FILLED" in joined:
        if final_r > 0.10:
            return ExitReason.TRAILING_STOP
        if abs(final_r) <= 0.10:
            return ExitReason.BREAKEVEN_STOP
        return ExitReason.STOP_LOSS
    if "DAILY_LOSS" in joined:
        return ExitReason.RISK_CIRCUIT_BREAKER
    return ExitReason.STOP_LOSS


def compute_vice5_display_confidence(diagnostics: dict[str, float]) -> float:
    """
    Compute a display-only quality score (0.58-0.96) from VICE-5 orthogonal diagnostics.

    IMPORTANT: This score is purely informational for UI grade badges and is NEVER used
    to filter, throttle, or reject any valid VICE-5 signal.
    """
    tr_mult = float(diagnostics.get("tr_mult", 1.5))
    er10 = float(diagnostics.get("er10", 0.45))
    vcr = float(diagnostics.get("vcr_prev", 0.80))
    body_ratio = float(diagnostics.get("body_ratio", 0.70))
    cost_in_r = float(diagnostics.get("cost_in_r", 0.05))
    rvol = float(diagnostics.get("rvol_bar", 1.5))
    has_vol = float(diagnostics.get("has_volume", 1.0)) >= 0.5

    # Ideal Bar-1 displacement sits in 1.4x-2.1x ATR (non-exhausted impulse)
    tr_score = max(0.0, 1.0 - abs(tr_mult - 1.75) / 1.25)
    er_score = min(1.0, max(0.0, (er10 - 0.35) / 0.45))
    vcr_score = min(1.0, max(0.0, (0.95 - vcr) / 0.45))
    body_score = min(1.0, max(0.0, (body_ratio - 0.55) / 0.40))
    cost_cap = max(0.10, float(diagnostics.get("max_cost_in_r", 0.18)))
    cost_score = min(1.0, max(0.0, (cost_cap - cost_in_r) / cost_cap))
    vol_score = min(1.0, max(0.0, (rvol - 1.25) / 1.75)) if has_vol else 0.65

    weighted = (
        0.24 * tr_score
        + 0.22 * er_score
        + 0.18 * vcr_score
        + 0.14 * body_score
        + 0.12 * cost_score
        + 0.10 * vol_score
    )
    return round(min(0.96, max(0.68, 0.68 + 0.28 * weighted)), 4)


def build_market_state_from_brain(
    brain: VICE5Brain,
    bar: Bar5m,
    *,
    timeframe_sec: int = 60,
) -> MarketStateSnapshot:
    """Build a MarketStateSnapshot reflecting VICE-5's causal indicators for card formatters."""
    f = brain.last_features
    ts_utc = parse_et_timestamp(bar.timestamp_et).astimezone(UTC)
    atr14 = float(f.get("atr14", f.get("atr14_prev", 0.0)))
    vcr = float(f.get("vcr_prev", 1.0))
    er10 = float(f.get("er10", 0.0))
    vwap = float(f.get("vwap", bar.close))
    upper_bound = float(f.get("upper_bound", bar.close))
    lower_bound = float(f.get("lower_bound", bar.close))
    box_high = float(f.get("box_high", bar.high))
    box_low = float(f.get("box_low", bar.low))

    sqz_on = vcr <= brain.cfg.max_vcr
    if bar.close > upper_bound and bar.close > vwap:
        m_state = MomentumState.STRONG_BULLISH if er10 >= brain.cfg.min_er10 else MomentumState.WEAK_BULLISH
        regime = MarketRegime.EXPANSION_TREND
        val = max(atr14 * er10, 1e-6)
        bcolor = "lime"
    elif bar.close < lower_bound and bar.close < vwap:
        m_state = MomentumState.STRONG_BEARISH if er10 >= brain.cfg.min_er10 else MomentumState.WEAK_BEARISH
        regime = MarketRegime.EXPANSION_TREND
        val = -max(atr14 * er10, 1e-6)
        bcolor = "red"
    else:
        m_state = MomentumState.NEUTRAL
        regime = MarketRegime.COMPRESSION if sqz_on else MarketRegime.CHOP
        val = 0.0
        bcolor = "green" if bar.close >= bar.open else "maroon"

    snap = SqueezeSnapshot(
        val=val,
        prev_val=0.0,
        delta_val=val,
        accel_val=0.0,
        sqz_on=sqz_on,
        sqz_off=not sqz_on,
        no_sqz=False,
        sqz_fired=regime == MarketRegime.EXPANSION_TREND and sqz_on,
        squeeze_bars=brain.cfg.coil_lookback_bars if sqz_on else 0,
        bcolor=bcolor,  # type: ignore[arg-type]
        scolor="black" if sqz_on else "gray",
        basis=vwap,
        upper_bb=upper_bound,
        lower_bb=lower_bound,
        ma=vwap,
        range_ma=max(atr14, 1e-9),
        upper_kc=upper_bound,
        lower_kc=lower_bound,
        bb_kc_ratio=vcr,
        normalized_momentum=er10 if val >= 0 else -er10,
        momentum_strength=min(1.0, er10),
        is_ready=len(brain.bars) >= 21,
    )
    return MarketStateSnapshot(
        symbol=brain.cfg.symbol,
        timeframe_sec=timeframe_sec,
        timestamp=ts_utc,
        close=bar.close,
        high=bar.high,
        low=bar.low,
        open=bar.open,
        squeeze=snap,
        squeeze_state=SqueezeState.SQUEEZE_ON if sqz_on else SqueezeState.SQUEEZE_OFF,
        momentum_state=m_state,
        transitions=(),
        regime=regime,
        volatility_ratio=vcr,
        compression_high=box_high,
        compression_low=box_low,
        engine_stage="VICE5_BAR1_IGNITION",
        systematic_state=brain.state.value,
    )


def build_opened_signal_and_position(
    brain: VICE5Brain,
    decision: SignalDecision,
    bar: Bar5m,
    *,
    timeframe_sec: int = 60,
    trade_id: str | None = None,
) -> tuple[TradeSignal, Position, MarketStateSnapshot]:
    """
    Create TradeSignal + Position + MarketStateSnapshot for either:
      - OrderAction.ENTER_MARKETABLE_LIMIT (immediate Bar-1 ignition fill)
      - OrderAction.PLACE_PASSIVE_RETEST_LIMIT (climax / maker-only passive retest order, 2-bar TTL)
    """
    ts_utc = parse_et_timestamp(decision.timestamp_et).astimezone(UTC)
    t_dir = direction_to_trade_direction(decision.direction)
    assert t_dir is not None, "Entry signal must have LONG or SHORT direction"

    tid = trade_id or f"V5-{brain.cfg.symbol}-{ts_utc.strftime('%Y%m%d%H%M')}-{uuid.uuid4().hex[:6].upper()}"
    is_passive = decision.action == OrderAction.PLACE_PASSIVE_RETEST_LIMIT
    entry_px = (
        float(decision.limit_price)
        if (is_passive and decision.limit_price is not None)
        else (brain.position.entry_price if brain.position is not None else bar.close)
    )
    stop_px = float(
        decision.stop_loss
        if decision.stop_loss is not None
        else (brain.position.current_stop if brain.position is not None else entry_px)
    )
    risk_dist = abs(entry_px - stop_px)
    qty = float(decision.qty or (brain.position.qty_initial if brain.position is not None else 1.0))
    eff_mode = (
        brain.position.effective_exit_mode
        if brain.position is not None
        else brain.cfg.exit_mode
    )
    conf = compute_vice5_display_confidence(decision.diagnostics)
    ms = build_market_state_from_brain(brain, bar, timeframe_sec=timeframe_sec)

    atr_prev = float(decision.diagnostics.get("atr14_prev", 0.0))
    sl_atr_mult = (risk_dist / atr_prev) if atr_prev > 0 else brain.cfg.stop_atr_mult
    partial_tp = None
    if eff_mode == ExitMode.MODE_B_HYBRID_SCALP and risk_dist > 0:
        sign = 1.0 if t_dir == TradeDirection.BUY else -1.0
        partial_tp = brain._round_tick(entry_px + sign * brain.cfg.hybrid_partial_r * risk_dist)

    ttl_bars = max(1, brain.cfg.passive_ttl_bars)
    partial_r = brain.cfg.hybrid_partial_r
    partial_r_txt = f"+{partial_r:g}R"
    meta = {
        "engine": "vice5",
        "order_action": decision.action.value,
        "entry_order_type": f"PASSIVE RETEST LIMIT ({ttl_bars}-BAR TTL)" if is_passive else "MARKETABLE LIMIT",
        "exit_mode": eff_mode.value,
        "exit_mode_label": (
            f"Mode B · 50% @ {partial_r_txt} + Ratchet"
            if eff_mode == ExitMode.MODE_B_HYBRID_SCALP
            else "Mode A · Pure VWAP/Chandelier Ratchet"
        ),
        "hybrid_partial_r": partial_r,
        "limit_price": decision.limit_price,
        "partial_tp_1_5r": partial_tp,
        "sl_atr_multiple": round(sl_atr_mult, 2),
        "qty": qty,
        "timeframe_sec": timeframe_sec,
        "timestamp_et": decision.timestamp_et,
        "slot_hhmm": bar.slot_hhmm,
        "reason_codes": list(decision.reason_codes),
        "diagnostics": dict(decision.diagnostics),
        "pending_ttl_bars": ttl_bars if is_passive else 0,
    }

    sig = TradeSignal(
        signal_id=f"sig-{tid}",
        symbol=brain.cfg.symbol,
        direction=t_dir,
        signal_type=SignalType.NEW_OPPORTUNITY,
        squeeze_state=ms.squeeze_state,
        momentum_state=ms.momentum_state,
        momentum_strength=ms.squeeze.momentum_strength,
        confidence=conf,
        regime=ms.regime,
        timestamp=ts_utc,
        timeframe_sec=timeframe_sec,
        entry_price=entry_px,
        suggested_stop=stop_px,
        initial_risk_distance=risk_dist,
        suggested_take_profit=None,  # Dynamic asymmetric ratchet (never caps upside!)
        reasons=tuple(decision.reason_codes),
        metadata=meta,
    )

    risk_dollars = max(1.0, brain.equity * brain.cfg.risk_pct_per_trade)
    b_pos = brain.position
    b_po = brain.pending_order
    box_high = (
        b_pos.box_high
        if b_pos is not None
        else (b_po.box_high if b_po is not None else float(brain.last_features.get("box_high", bar.high)))
    )
    box_low = (
        b_pos.box_low
        if b_pos is not None
        else (b_po.box_low if b_po is not None else float(brain.last_features.get("box_low", bar.low)))
    )
    pos = Position(
        trade_id=tid,
        idempotency_key=f"vice5:{brain.cfg.symbol}:{decision.timestamp_et}:{decision.action.value}",
        symbol=brain.cfg.symbol,
        direction=t_dir,
        stage=TradeStage.PENDING if is_passive else TradeStage.ENTERED,
        entry_price=entry_px,
        current_price=bar.close,
        initial_stop=stop_px,
        current_stop=stop_px,
        take_profit=None,
        stake=round(risk_dollars, 2),
        remaining_fraction=1.0,
        multiplier=brain.cfg.point_value,
        initial_risk_amount=round(risk_dollars, 2),
        initial_risk_distance=risk_dist,
        opened_at=ts_utc,
        last_updated_at=ts_utc,
        bars_held=0,
        squeeze_state_at_entry=ms.squeeze_state.value,
        momentum_state_at_entry=ms.momentum_state.value,
        momentum_at_entry=float(decision.diagnostics.get("er10", 0.0)),
        policy=ManagementPolicy.DYNAMIC_MANAGEMENT,
        metadata={
            "signal_id": sig.signal_id,
            "confidence": conf,
            "timeframe_sec": timeframe_sec,
            "engine": "vice5",
            "order_action": decision.action.value,
            "exit_mode": eff_mode.value,
            "hybrid_partial_r": partial_r,
            "limit_price": decision.limit_price,
            "qty_initial": qty,
            "qty_remaining": qty,
            "box_high": box_high,
            "box_low": box_low,
            "highest_high": b_pos.highest_high if b_pos is not None else bar.high,
            "lowest_low": b_pos.lowest_low if b_pos is not None else bar.low,
            "partial_taken": False,
            "realized_r": 0.0,
            "pending_bars_remaining": b_po.bars_remaining if b_po is not None else 0,
            "trigger_bar_ts": decision.timestamp_et,
            "diagnostics": dict(decision.diagnostics),
        },
    )
    return sig, pos, ms


def sync_position_brain_metadata(position: Position, brain: VICE5Brain) -> None:
    """Keep Position.metadata synchronized with live VICE5Brain state for crash-safe restart recovery."""
    if brain.position is not None:
        bp = brain.position
        position.current_stop = bp.current_stop
        position.bars_held = bp.bars_held
        if bp.qty_initial > 0:
            position.remaining_fraction = round(bp.qty_remaining / bp.qty_initial, 6)
        position.metadata["qty_initial"] = bp.qty_initial
        position.metadata["qty_remaining"] = bp.qty_remaining
        position.metadata["box_high"] = bp.box_high
        position.metadata["box_low"] = bp.box_low
        position.metadata["highest_high"] = bp.highest_high
        position.metadata["lowest_low"] = bp.lowest_low
        position.metadata["partial_taken"] = bp.partial_taken
        position.metadata["realized_r"] = bp.realized_r
        position.metadata["exit_mode"] = bp.effective_exit_mode.value
        position.metadata["pending_bars_remaining"] = 0
    elif brain.pending_order is not None:
        po = brain.pending_order
        position.metadata["limit_price"] = po.limit_price
        position.metadata["box_high"] = po.box_high
        position.metadata["box_low"] = po.box_low
        position.metadata["pending_bars_remaining"] = po.bars_remaining
        position.metadata["trigger_bar_ts"] = po.trigger_bar_ts


def restore_brain_state_from_position(brain: VICE5Brain, position: Position) -> bool:
    """Rehydrate VICE5Brain.position or VICE5Brain.pending_order from a persisted SQLite Position."""
    v_dir = Direction.LONG if position.direction == TradeDirection.BUY else Direction.SHORT
    meta = position.metadata or {}
    box_h = float(meta.get("box_high", max(position.entry_price, position.initial_stop)))
    box_l = float(meta.get("box_low", min(position.entry_price, position.initial_stop)))

    if position.stage == TradeStage.PENDING:
        bars_rem = int(meta.get("pending_bars_remaining", 1))
        if bars_rem <= 0:
            return False
        lim_px = float(meta.get("limit_price", position.entry_price))
        order = PendingOrder(
            direction=v_dir,
            limit_price=lim_px,
            initial_stop=position.initial_stop,
            box_high=box_h,
            box_low=box_l,
            bars_remaining=bars_rem,
            trigger_bar_ts=str(meta.get("trigger_bar_ts", position.opened_at.isoformat())),
        )
        brain.restore_pending_order(order)
        return True

    risk_dist = position.initial_risk_distance or abs(position.entry_price - position.initial_stop)
    if risk_dist <= 0:
        return False
    qty_init = float(meta.get("qty_initial", 1.0))
    qty_rem = float(meta.get("qty_remaining", qty_init * position.remaining_fraction))
    if qty_init <= 0 or qty_rem <= 0:
        qty_init = max(brain.cfg.qty_step, 1.0)
        qty_rem = qty_init
    raw_mode = str(meta.get("exit_mode", brain.cfg.exit_mode.value))
    try:
        eff_mode = ExitMode(raw_mode)
    except ValueError:
        eff_mode = brain.cfg.exit_mode

    active = ActivePosition(
        direction=v_dir,
        entry_price=position.entry_price,
        qty_initial=qty_init,
        qty_remaining=qty_rem,
        initial_risk_per_unit=risk_dist,
        current_stop=position.current_stop,
        box_high=box_h,
        box_low=box_l,
        highest_high=float(meta.get("highest_high", max(position.entry_price, position.mfe_price))),
        lowest_low=float(meta.get("lowest_low", min(position.entry_price, position.mae_price))),
        bars_held=position.bars_held,
        partial_taken=bool(meta.get("partial_taken", position.remaining_fraction < 0.99)),
        realized_r=float(meta.get("realized_r", 0.0)),
        effective_exit_mode=eff_mode,
    )
    brain.restore_position(active)
    return True


def build_management_event_from_decision(
    position: Position,
    decision: SignalDecision,
    bar: Bar5m,
    *,
    brain_pos: ActivePosition | None = None,
) -> ManagementEvent:
    """Convert SCALE_OUT_PARTIAL, UPDATE_STOP, or PASSIVE_RETEST_LIMIT_FILLED into ManagementEvent."""
    ts_utc = parse_et_timestamp(decision.timestamp_et).astimezone(UTC)
    stage_before = position.stage

    if decision.action == OrderAction.SCALE_OUT_PARTIAL:
        action = ManagementAction.REDUCE
        target_stage = TradeStage.PROFIT_PROTECTION
        reduce_frac = (
            round(float(decision.qty) / brain_pos.qty_initial, 4)
            if (decision.qty is not None and brain_pos is not None and brain_pos.qty_initial > 0)
            else 0.50
        )
        partial_r = float(
            decision.diagnostics.get(
                "hybrid_partial_r",
                position.metadata.get("hybrid_partial_r", 1.5),
            )
        )
        reason = f"hybrid_partial_{partial_r:g}r_and_runner_breakeven"
    elif decision.action == OrderAction.UPDATE_STOP:
        new_stop = float(decision.stop_loss if decision.stop_loss is not None else position.current_stop)
        locked_r = position.r_for_price(new_stop)
        if abs(locked_r) <= 0.08:
            action = ManagementAction.MOVE_TO_BREAKEVEN
            target_stage = TradeStage.PROFITABLE
        elif locked_r >= 0.45:
            action = ManagementAction.TRAIL
            target_stage = TradeStage.TRAILING
        else:
            action = ManagementAction.TIGHTEN_STOP
            target_stage = TradeStage.PROFIT_PROTECTION
        reduce_frac = 0.0
        reason = "monotonic_asymmetric_ratchet"
    else:
        action = ManagementAction.HOLD
        target_stage = TradeStage.ENTERED
        reduce_frac = 0.0
        reason = ",".join(decision.reason_codes)

    new_stop_px = decision.stop_loss if decision.stop_loss is not None else position.current_stop
    mgmt_dec = ManagementDecision(
        action=action,
        reason=reason,
        confidence=float(position.metadata.get("confidence", 0.80)),
        risk_state="NORMAL",
        target_stage=target_stage,
        new_stop_price=new_stop_px,
        reduce_fraction=reduce_frac,
        inputs=dict(decision.diagnostics),
        timestamp=ts_utc,
    )

    if brain_pos is not None and brain_pos.qty_initial > 0:
        position.remaining_fraction = round(brain_pos.qty_remaining / brain_pos.qty_initial, 6)
        position.bars_held = brain_pos.bars_held

    return ManagementEvent(
        event_id=f"ev-{position.trade_id}-{decision.action.value.lower()}-{ts_utc.strftime('%Y%m%d%H%M')}",
        trade_id=position.trade_id,
        timestamp=ts_utc,
        stage_before=stage_before,
        stage_after=target_stage,
        decision=mgmt_dec,
        current_price=bar.close,
        unrealized_pnl=position.unrealized_pnl(),
        unrealized_r=position.unrealized_r(),
        mfe_r=position.mfe_r,
        mae_r=position.mae_r,
    )


def build_closed_trade_from_decision(
    position: Position,
    decision: SignalDecision,
    bar: Bar5m,
    *,
    brain_features: dict[str, float] | None = None,
) -> ClosedTrade:
    """Convert EXIT_FULL SignalDecision into a complete ClosedTrade settlement record."""
    ts_utc = parse_et_timestamp(decision.timestamp_et).astimezone(UTC)
    exit_px = float(decision.limit_price if decision.limit_price is not None else bar.close)
    trade_r = float(decision.diagnostics.get("trade_r", position.r_for_price(exit_px)))
    bars_held = int(decision.diagnostics.get("bars_held", position.bars_held))
    duration_sec = max(0.0, (ts_utc - position.opened_at).total_seconds())
    exit_reason = map_vice5_exit_reason(decision.reason_codes, trade_r)
    pnl_dollars = trade_r * position.initial_risk_amount

    return ClosedTrade(
        trade_id=position.trade_id,
        timestamp=position.opened_at,
        closed_at=ts_utc,
        symbol=position.symbol,
        direction=position.direction,
        entry=position.entry_price,
        initial_risk=position.initial_risk_amount,
        initial_stop=position.initial_stop,
        final_stop=position.current_stop,
        exit=exit_px,
        exit_reason=exit_reason,
        duration_sec=duration_sec,
        bars_held=bars_held,
        pnl=pnl_dollars,
        r_multiple=trade_r,
        mfe=position.mfe_r,
        mae=position.mae_r,
        highest_profit=position.max_unrealized_pnl,
        lowest_drawdown=position.min_unrealized_pnl,
        squeeze_state_at_entry=position.squeeze_state_at_entry,
        squeeze_state_at_exit="SQUEEZE_OFF",
        momentum_at_entry=position.momentum_at_entry,
        momentum_at_exit=float((brain_features or {}).get("er10", 0.0)),
        policy=position.policy,
        management_actions=tuple(ev.decision.action.value for ev in position.management_events),
        entry_quality="VICE5_BAR1_IGNITION",
        management_quality=str(position.metadata.get("exit_mode", "VICE5")),
        attribution_summary=" | ".join(decision.reason_codes),
    )

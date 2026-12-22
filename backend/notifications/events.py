"""Canonical notification event builders consumed identically by all platforms."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from backend.core.enums import AlertPriority, NotificationEventType
from backend.core.formatting import (
    MarketCategory,
    format_duration,
    format_timeframe_code,
    get_channel_slug,
)
from backend.core.models import NotificationEvent, Position, Signal, TradeEvent


def _slug_from_category(cat: str) -> str:
    try:
        return get_channel_slug(MarketCategory(cat))
    except ValueError:
        return "live-feed"


def build_new_signal_event(
    signal: Signal,
    decimals: int = 4,
    *,
    entry_mode: str = "IMMEDIATE_CLOSE",
    limit_price: float | None = None,
    config_version: str = "baseline_v1",
    max_stack: int = 1,
    stack_trail_mode: str = "INDEPENDENT",
    step1_trigger_r: float = 0.0,
    step1_stop_r: float = -0.5,
    breakeven_r: float = 1.0,
    breakeven_offset_r: float = 0.0,
    partial_r: float = 1.5,
    partial_pct: float = 50.0,
    trailing_mode: str = "STATIC_MILESTONE",
    test_tag: str = "",
) -> NotificationEvent:
    confirmed_utc = datetime.fromtimestamp(signal.candle_close_time, tz=UTC).strftime("%H:%M UTC")
    return NotificationEvent(
        event_id=uuid.uuid4().hex,
        event_type=NotificationEventType.NEW_SIGNAL,
        priority=AlertPriority.HIGH,
        dedupe_key=f"signal:{signal.idempotency_key}",
        symbol=signal.symbol,
        market_category=signal.market_category,
        channel_slug=_slug_from_category(signal.market_category),
        signal_id=signal.signal_id,
        correlation_id=signal.correlation_id,
        payload={
            "symbol": signal.symbol,
            "display_name": signal.display_name,
            "market_category": signal.market_category,
            "direction": signal.direction.value,
            "signal_type": signal.signal_type.value,
            "timeframe": format_timeframe_code(signal.execution_tf_sec),
            "entry": signal.entry_reference,
            "stop": signal.initial_stop_loss,
            "target": signal.reference_take_profit,
            "rr": signal.reward_risk_ratio,
            "htf": signal.htf_bias,
            "regime": signal.regime_label,
            "chop": round(signal.chop_value, 1),
            "er": round(signal.er_value, 2),
            "rvol_status": signal.rvol_status,
            "vwap_relation": signal.vwap_relation,
            "preset_id": signal.preset_id,
            "config_version": config_version,
            "entry_mode": entry_mode,
            "limit_price": limit_price,
            "max_stack": int(max_stack),
            "stack_trail_mode": stack_trail_mode,
            "step1_trigger_r": float(step1_trigger_r),
            "step1_stop_r": float(step1_stop_r),
            "breakeven_r": float(breakeven_r),
            "breakeven_offset_r": float(breakeven_offset_r),
            "partial_r": float(partial_r),
            "partial_pct": float(partial_pct),
            "trailing_mode": trailing_mode,
            "test_tag": test_tag,
            "confirmed_utc": confirmed_utc,
            "decimals": decimals,
        },
    )


def build_trade_event_notification(
    pos: Position,
    trade_event: TradeEvent,
    decimals: int = 4,
    *,
    test_tag: str = "",
) -> NotificationEvent | None:
    etype = trade_event.event_type
    md = trade_event.metadata or {}
    if etype == "OPENED":
        ne_type = NotificationEventType.POSITION_ACTIVE
        priority = AlertPriority.HIGH if int(md.get("stack_leg", 1)) > 1 else AlertPriority.NORMAL
    elif etype == "UPDATE":
        ne_type = NotificationEventType.POSITION_UPDATE
        priority = AlertPriority.LOW
    elif etype == "BREAKEVEN":
        ne_type = NotificationEventType.BREAKEVEN_REACHED
        priority = AlertPriority.HIGH
    elif etype == "STOP_UPDATED":
        ne_type = NotificationEventType.STOP_UPDATED
        priority = AlertPriority.HIGH
    elif etype == "PARTIAL":
        ne_type = NotificationEventType.PARTIAL_PROFIT
        priority = AlertPriority.HIGH
    elif etype == "RUNNER":
        ne_type = NotificationEventType.RUNNER_ACTIVE
        priority = AlertPriority.HIGH
    elif etype == "CLOSED":
        if trade_event.exit_reason and trade_event.exit_reason.value == "TAKE_PROFIT":
            ne_type = NotificationEventType.TAKE_PROFIT_HIT
        else:
            ne_type = NotificationEventType.POSITION_CLOSED
        priority = AlertPriority.HIGH
    else:
        return None

    r_val = float(trade_event.r_multiple)
    outcome = "WIN" if r_val > 0.01 else ("BREAKEVEN" if abs(r_val) <= 0.01 else "LOSS")
    return NotificationEvent(
        event_id=uuid.uuid4().hex,
        event_type=ne_type,
        priority=priority,
        dedupe_key=f"pos:{pos.position_id}:{etype}:{trade_event.event_id}",
        symbol=pos.symbol,
        market_category=pos.market_category,
        channel_slug=_slug_from_category(pos.market_category),
        signal_id=pos.signal_id,
        position_id=pos.position_id,
        correlation_id=pos.correlation_id,
        payload={
            "symbol": pos.symbol,
            "display_name": pos.display_name,
            "direction": pos.direction.value,
            "signal_type": pos.signal_type,
            "entry": pos.entry_price,
            "initial_stop": pos.initial_stop_price,
            "old_stop": md.get("old_stop"),
            "current_stop": pos.current_stop_price,
            "current_price": trade_event.price,
            "target": pos.ref_target_price,
            "r_multiple": round(r_val, 2),
            "mfe_r": round(pos.mfe_r, 2),
            "mae_r": round(pos.mae_r, 2),
            "stake_usd": pos.stake_usd,
            "multiplier": pos.multiplier,
            "remaining_size_pct": round(pos.remaining_size_pct, 1),
            "banked_r": round(pos.banked_r, 3),
            "partial_pct": md.get("partial_pct"),
            "trailing_mode": md.get("trailing_mode"),
            "entry_mode": pos.entry_mode,
            "entry_improvement_atr": round(pos.entry_improvement_atr, 3),
            "config_version": pos.config_version,
            "preset_id": pos.preset_id,
            "contract_id": pos.deriv_contract_id,
            "duration": format_duration(pos.duration_seconds()),
            "outcome": outcome,
            "exit_reason": trade_event.exit_reason.value if trade_event.exit_reason else "",
            "note": trade_event.note,
            "is_live": pos.is_live_execution,
            "execution_mode": pos.execution_mode.value,
            "stack_leg": int(md.get("stack_leg", 1)),
            "max_stack": int(md.get("max_stack", 1)),
            "stack_trail_mode": md.get("stack_trail_mode", "INDEPENDENT"),
            "active_net_risk_r": md.get("active_net_risk_r", 1.0),
            "is_step1_cut": bool(md.get("is_step1_cut", False)),
            "step1_stop_r": md.get("step1_stop_r"),
            "be_trigger_r": md.get("be_trigger_r"),
            "be_offset_r": md.get("be_offset_r"),
            "stacking_unlocked": bool(md.get("stacking_unlocked", False)),
            "test_tag": test_tag or str(md.get("test_tag") or ""),
            "decimals": decimals,
        },
    )


def build_signal_invalidated_event(signal: Signal, reason: str, decimals: int = 4) -> NotificationEvent:
    return NotificationEvent(
        event_id=uuid.uuid4().hex,
        event_type=NotificationEventType.SIGNAL_INVALIDATED,
        priority=AlertPriority.NORMAL,
        dedupe_key=f"invalid:{signal.signal_id}",
        symbol=signal.symbol,
        market_category=signal.market_category,
        channel_slug=_slug_from_category(signal.market_category),
        signal_id=signal.signal_id,
        correlation_id=signal.correlation_id,
        payload={
            "symbol": signal.symbol,
            "display_name": signal.display_name,
            "direction": signal.direction.value,
            "signal_type": signal.signal_type.value,
            "reason": reason,
            "decimals": decimals,
        },
    )


def build_execution_failed_event(
    signal: Signal,
    reason: str,
    *,
    execution_mode: str = "DERIV_MULTIPLIER_LIVE",
) -> NotificationEvent:
    return NotificationEvent(
        event_id=uuid.uuid4().hex,
        event_type=NotificationEventType.EXECUTION_FAILED,
        priority=AlertPriority.CRITICAL,
        dedupe_key=f"exec_fail:{signal.signal_id}:{uuid.uuid4().hex[:6]}",
        symbol=signal.symbol,
        market_category=signal.market_category,
        channel_slug=_slug_from_category(signal.market_category),
        signal_id=signal.signal_id,
        correlation_id=signal.correlation_id,
        payload={
            "symbol": signal.symbol,
            "display_name": signal.display_name,
            "direction": signal.direction.value,
            "signal_type": signal.signal_type.value,
            "execution_mode": execution_mode,
            "reason": reason,
        },
    )


def build_market_condition_event(snapshot: dict[str, Any]) -> NotificationEvent:
    bucket = datetime.now(UTC).strftime("%Y%m%d%H%M")
    return NotificationEvent(
        event_id=uuid.uuid4().hex,
        event_type=NotificationEventType.MARKET_CONDITION,
        priority=AlertPriority.LOW,
        dedupe_key=f"regime:{bucket}",
        channel_slug="live-feed",
        payload=snapshot,
    )


def build_portfolio_summary_event(summary: dict[str, Any]) -> NotificationEvent:
    bucket = datetime.now(UTC).strftime("%Y%m%d%H%M")
    return NotificationEvent(
        event_id=uuid.uuid4().hex,
        event_type=NotificationEventType.PORTFOLIO_SUMMARY,
        priority=AlertPriority.LOW,
        dedupe_key=f"summary:{bucket}",
        channel_slug="live-feed",
        payload=summary,
    )


def build_daily_recap_event(recap: dict[str, Any]) -> NotificationEvent:
    day_key = datetime.now(UTC).strftime("%Y%m%d")
    return NotificationEvent(
        event_id=uuid.uuid4().hex,
        event_type=NotificationEventType.DAILY_RECAP,
        priority=AlertPriority.HIGH,
        dedupe_key=f"daily_recap:{day_key}:{uuid.uuid4().hex[:6]}",
        channel_slug="live-feed",
        payload=recap,
    )


def build_system_alert_event(
    component: str, title: str, message: str, *, priority: AlertPriority = AlertPriority.CRITICAL
) -> NotificationEvent:
    return NotificationEvent(
        event_id=uuid.uuid4().hex,
        event_type=NotificationEventType.SYSTEM_ALERT,
        priority=priority,
        dedupe_key=f"sys:{component}:{uuid.uuid4().hex[:10]}",
        channel_slug="live-feed",
        payload={"component": component, "title": title, "message": message},
    )

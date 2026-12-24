"""Typed domain models for Pirate AMTS v6."""

from __future__ import annotations

import math
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from backend.core.enums import (
    AlertPriority,
    BaselineMode,
    ContractLegType,
    DeliveryStatus,
    Direction,
    EntryMode,
    ExecutionMode,
    ExitMode,
    ExitReason,
    LifecycleStage,
    MarketCategory,
    NotificationEventType,
    PositionStatus,
    SignalState,
    SignalType,
    TrailingMode,
    ValidationStatus,
)


def utc_now() -> datetime:
    return datetime.now(UTC)


def utc_now_ts() -> float:
    return time.time()


@dataclass(slots=True)
class InstrumentMeta:
    """Metadata describing a single discovered Deriv instrument."""

    symbol: str
    display_name: str
    category: MarketCategory
    category_label: str
    channel_slug: str
    submarket: str = ""
    subgroup: str = ""
    pip_size: float = 0.0001
    pip_decimals: int = 4
    is_open: bool = True
    preset_id: str = "default"
    updated_at: float = field(default_factory=utc_now_ts)


@dataclass(slots=True)
class Candle:
    """Validated OHLCV candle with explicit feed, open, close, and server timestamps."""

    epoch: int  # Candle open time in UNIX seconds
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    is_closed: bool = True
    timeframe_sec: int = 300
    feed_time: float | None = None
    server_time: float | None = None

    @property
    def open_time(self) -> int:
        return self.epoch

    @property
    def close_time(self) -> int:
        return self.epoch + self.timeframe_sec

    def validate(self) -> bool:
        values = (self.open, self.high, self.low, self.close, self.volume)
        if not all(math.isfinite(v) for v in values):
            return False
        if self.epoch <= 0 or self.high < self.low:
            return False
        if self.high < max(self.open, self.close) - 1e-12:
            return False
        if self.low > min(self.open, self.close) + 1e-12:
            return False
        if self.volume < 0:
            return False
        return True


@dataclass(slots=True)
class StrategyPreset:
    """Asset-specific AMTS v6 configuration preset with explicit provenance."""

    preset_id: str
    label: str
    source: Literal["pdf_documented", "platform_configurable"]
    description: str = ""
    execution_tf_sec: int = 300
    htf_tf_sec: int = 3600
    ma_mode: BaselineMode = BaselineMode.KAMA
    ma_len: int = 20
    kama_fast: int = 2
    kama_slow: int = 30
    atr_len: int = 14
    atr_mult: float = 2.2
    use_htf: bool = True
    htf_ema_len: int = 34
    use_vwap: bool = True
    use_chop: bool = True
    chop_len: int = 14
    max_chop: float = 50.0
    min_er: float = 0.25
    use_session: bool = False
    session_windows: str = "0800-1200"
    session_tz: str = "America/New_York"
    use_rvol: bool = True
    vol_len: int = 20
    min_rvol: float = 1.10
    show_flips: bool = True
    show_pullbacks: bool = True
    signal_cooldown_bars: int = 2
    stop_atr_mult: float = 1.5
    rr_target: float = 2.0
    breakeven_r: float = 1.0
    partial_r: float = 1.5
    partial_pct: float = 50.0
    runner_r: float = 2.0
    runner_lock_r: float = 1.5
    enforce_all_layers: bool = True
    # Execution friction assumptions for cost-aware backtesting (basis points per side)
    spread_bps: float = 0.0
    commission_bps: float = 0.0
    slippage_bps: float = 0.0
    # Entry precision & dynamic execution (defaults match exact immediate-close baseline)
    entry_mode: EntryMode = EntryMode.IMMEDIATE_CLOSE
    entry_offset_atr: float = 0.0
    entry_max_wait_bars: int = 2
    entry_extension_atr: float = 0.85
    entry_max_chase_atr: float = 0.60
    # Dynamic position management (defaults match exact static-milestone baseline)
    breakeven_offset_r: float = 0.0
    trailing_mode: TrailingMode = TrailingMode.STATIC_MILESTONE
    trail_activation_r: float = 1.5
    trail_atr_mult: float = 1.5
    trail_swing_bars: int = 5
    exit_mode: ExitMode = ExitMode.FIXED_RR
    # Stage 1 indicator calibration & Deriv zero-volume price-based proxies (baseline-neutral defaults)
    pb_touch_atr: float = 0.15
    use_twap_proxy: bool = False
    use_range_rvol_proxy: bool = False
    min_range_ratio: float = 1.05
    # Stage 2 elite trade management & risk-free trend stacking (baseline-neutral defaults)
    step1_trigger_r: float = 0.0
    step1_stop_r: float = -0.50
    stagnation_bars: int = 0
    stagnation_min_mfe_r: float = 0.30
    max_stack: int = 1
    stack_trail_mode: str = "INDEPENDENT"
    flip_mgmt_override: dict[str, Any] = field(default_factory=dict)
    # Phase 3 independent per-symbol profile fields (baseline-neutral defaults)
    allowed_directions: str = "BOTH"  # "BOTH" | "BUY_ONLY" | "SELL_ONLY"
    microstructure_class: str = ""
    promotion_tier: str = ""  # "" (auto) | "TIER_A" | "TIER_B" | "TIER_C"
    position_sizing_weight: float = 1.0
    stake_capped_sl: bool = False
    adverse_gap_buy_atr: float = 0.0
    adverse_gap_sell_atr: float = 0.0
    trail_step_r: float = 0.50
    hard_tp_enforced: bool = False
    max_spread_bps: float = 0.0
    allow_weekends: bool = True
    multiplier_override: int | None = None
    # Versioned research provenance
    config_version: str = "baseline_v1"
    validation_status: ValidationStatus = ValidationStatus.BASELINE
    research_provenance: dict[str, Any] = field(default_factory=dict)
    notes: str = ""

    @property
    def enabled_setups(self) -> list[str]:
        out: list[str] = []
        if self.show_pullbacks:
            out.append("PB")
        if self.show_flips:
            out.append("FLIP")
        return out

    def mgmt_for_signal(self, signal_type: str) -> dict[str, Any]:
        """Return effective trade-management settings for PB or FLIP signal."""
        base: dict[str, Any] = {
            "step1_trigger_r": self.step1_trigger_r,
            "step1_stop_r": self.step1_stop_r,
            "breakeven_r": self.breakeven_r,
            "breakeven_offset_r": self.breakeven_offset_r,
            "stagnation_bars": self.stagnation_bars,
            "stagnation_min_mfe_r": self.stagnation_min_mfe_r,
            "partial_r": self.partial_r,
            "partial_pct": self.partial_pct,
            "runner_r": self.runner_r,
            "runner_lock_r": self.runner_lock_r,
            "trailing_mode": self.trailing_mode,
            "trail_activation_r": self.trail_activation_r,
            "trail_atr_mult": self.trail_atr_mult,
            "trail_swing_bars": self.trail_swing_bars,
            "trail_step_r": self.trail_step_r,
            "exit_mode": self.exit_mode,
            "rr_target": self.rr_target,
        }
        if signal_type.upper() == "FLIP" and self.flip_mgmt_override:
            for k, v in self.flip_mgmt_override.items():
                if k not in base:
                    continue
                if k == "trailing_mode" and isinstance(v, str):
                    base[k] = TrailingMode(v)
                elif k == "exit_mode" and isinstance(v, str):
                    base[k] = ExitMode(v)
                else:
                    base[k] = v
        return base

    def to_dict(self) -> dict[str, Any]:
        return {
            "preset_id": self.preset_id,
            "label": self.label,
            "source": self.source,
            "description": self.description,
            "execution_tf_sec": self.execution_tf_sec,
            "htf_tf_sec": self.htf_tf_sec,
            "ma_mode": self.ma_mode.value,
            "ma_len": self.ma_len,
            "kama_fast": self.kama_fast,
            "kama_slow": self.kama_slow,
            "atr_len": self.atr_len,
            "atr_mult": self.atr_mult,
            "use_htf": self.use_htf,
            "htf_ema_len": self.htf_ema_len,
            "use_vwap": self.use_vwap,
            "use_chop": self.use_chop,
            "chop_len": self.chop_len,
            "max_chop": self.max_chop,
            "min_er": self.min_er,
            "use_session": self.use_session,
            "session_windows": self.session_windows,
            "session_tz": self.session_tz,
            "use_rvol": self.use_rvol,
            "vol_len": self.vol_len,
            "min_rvol": self.min_rvol,
            "show_flips": self.show_flips,
            "show_pullbacks": self.show_pullbacks,
            "signal_cooldown_bars": self.signal_cooldown_bars,
            "stop_atr_mult": self.stop_atr_mult,
            "rr_target": self.rr_target,
            "breakeven_r": self.breakeven_r,
            "partial_r": self.partial_r,
            "partial_pct": self.partial_pct,
            "runner_r": self.runner_r,
            "runner_lock_r": self.runner_lock_r,
            "enforce_all_layers": self.enforce_all_layers,
            "spread_bps": self.spread_bps,
            "commission_bps": self.commission_bps,
            "slippage_bps": self.slippage_bps,
            "entry_mode": self.entry_mode.value,
            "entry_offset_atr": self.entry_offset_atr,
            "entry_max_wait_bars": self.entry_max_wait_bars,
            "entry_extension_atr": self.entry_extension_atr,
            "entry_max_chase_atr": self.entry_max_chase_atr,
            "breakeven_offset_r": self.breakeven_offset_r,
            "trailing_mode": self.trailing_mode.value,
            "trail_activation_r": self.trail_activation_r,
            "trail_atr_mult": self.trail_atr_mult,
            "trail_swing_bars": self.trail_swing_bars,
            "exit_mode": self.exit_mode.value,
            "pb_touch_atr": self.pb_touch_atr,
            "use_twap_proxy": self.use_twap_proxy,
            "use_range_rvol_proxy": self.use_range_rvol_proxy,
            "min_range_ratio": self.min_range_ratio,
            "step1_trigger_r": self.step1_trigger_r,
            "step1_stop_r": self.step1_stop_r,
            "stagnation_bars": self.stagnation_bars,
            "stagnation_min_mfe_r": self.stagnation_min_mfe_r,
            "max_stack": self.max_stack,
            "stack_trail_mode": self.stack_trail_mode,
            "flip_mgmt_override": self.flip_mgmt_override,
            "enabled_setups": self.enabled_setups,
            "allowed_directions": self.allowed_directions,
            "microstructure_class": self.microstructure_class,
            "promotion_tier": self.promotion_tier,
            "position_sizing_weight": self.position_sizing_weight,
            "stake_capped_sl": self.stake_capped_sl,
            "adverse_gap_buy_atr": self.adverse_gap_buy_atr,
            "adverse_gap_sell_atr": self.adverse_gap_sell_atr,
            "trail_step_r": self.trail_step_r,
            "hard_tp_enforced": self.hard_tp_enforced,
            "max_spread_bps": self.max_spread_bps,
            "allow_weekends": self.allow_weekends,
            "multiplier_override": self.multiplier_override,
            "config_version": self.config_version,
            "validation_status": self.validation_status.value,
            "research_provenance": self.research_provenance,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> StrategyPreset:
        """Construct a StrategyPreset safely from persisted JSON or snapshot dict."""
        if "enabled_setups" in data and isinstance(data["enabled_setups"], (list, tuple, set)):
            es = {str(x).strip().upper() for x in data["enabled_setups"]}
            show_flips_val = "FLIP" in es
            show_pb_val = "PB" in es
        else:
            show_flips_val = bool(data.get("show_flips", True))
            show_pb_val = bool(data.get("show_pullbacks", True))
        mult_ov_raw = data.get("multiplier_override")
        mult_ov = int(mult_ov_raw) if (mult_ov_raw is not None and mult_ov_raw != "") else None
        return cls(
            preset_id=str(data["preset_id"]),
            label=str(data.get("label", data["preset_id"])),
            source="pdf_documented" if data.get("source") == "pdf_documented" else "platform_configurable",
            description=str(data.get("description", "")),
            execution_tf_sec=int(data.get("execution_tf_sec", 300)),
            htf_tf_sec=int(data.get("htf_tf_sec", 3600)),
            ma_mode=BaselineMode(data.get("ma_mode", BaselineMode.KAMA.value)),
            ma_len=int(data.get("ma_len", 20)),
            kama_fast=int(data.get("kama_fast", 2)),
            kama_slow=int(data.get("kama_slow", 30)),
            atr_len=int(data.get("atr_len", 14)),
            atr_mult=float(data.get("atr_mult", 2.2)),
            use_htf=bool(data.get("use_htf", True)),
            htf_ema_len=int(data.get("htf_ema_len", 34)),
            use_vwap=bool(data.get("use_vwap", True)),
            use_chop=bool(data.get("use_chop", True)),
            chop_len=int(data.get("chop_len", 14)),
            max_chop=float(data.get("max_chop", 50.0)),
            min_er=float(data.get("min_er", 0.25)),
            use_session=bool(data.get("use_session", False)),
            session_windows=str(data.get("session_windows", "0800-1200")),
            session_tz=str(data.get("session_tz", "America/New_York")),
            use_rvol=bool(data.get("use_rvol", True)),
            vol_len=int(data.get("vol_len", 20)),
            min_rvol=float(data.get("min_rvol", 1.10)),
            show_flips=show_flips_val,
            show_pullbacks=show_pb_val,
            signal_cooldown_bars=int(data.get("signal_cooldown_bars", 2)),
            stop_atr_mult=float(data.get("stop_atr_mult", 1.5)),
            rr_target=float(data.get("rr_target", 2.0)),
            breakeven_r=float(data.get("breakeven_r", 1.0)),
            partial_r=float(data.get("partial_r", 1.5)),
            partial_pct=float(data.get("partial_pct", 50.0)),
            runner_r=float(data.get("runner_r", 2.0)),
            runner_lock_r=float(data.get("runner_lock_r", 1.5)),
            enforce_all_layers=bool(data.get("enforce_all_layers", True)),
            spread_bps=float(data.get("spread_bps", 0.0)),
            commission_bps=float(data.get("commission_bps", 0.0)),
            slippage_bps=float(data.get("slippage_bps", 0.0)),
            entry_mode=EntryMode(data.get("entry_mode", EntryMode.IMMEDIATE_CLOSE.value)),
            entry_offset_atr=float(data.get("entry_offset_atr", 0.0)),
            entry_max_wait_bars=int(data.get("entry_max_wait_bars", 2)),
            entry_extension_atr=float(data.get("entry_extension_atr", 0.85)),
            entry_max_chase_atr=float(data.get("entry_max_chase_atr", 0.60)),
            breakeven_offset_r=float(data.get("breakeven_offset_r", 0.0)),
            trailing_mode=TrailingMode(data.get("trailing_mode", TrailingMode.STATIC_MILESTONE.value)),
            trail_activation_r=float(data.get("trail_activation_r", 1.5)),
            trail_atr_mult=float(data.get("trail_atr_mult", 1.5)),
            trail_swing_bars=int(data.get("trail_swing_bars", 5)),
            exit_mode=ExitMode(data.get("exit_mode", ExitMode.FIXED_RR.value)),
            pb_touch_atr=float(data.get("pb_touch_atr", 0.15)),
            use_twap_proxy=bool(data.get("use_twap_proxy", False)),
            use_range_rvol_proxy=bool(data.get("use_range_rvol_proxy", False)),
            min_range_ratio=float(data.get("min_range_ratio", 1.05)),
            step1_trigger_r=float(data.get("step1_trigger_r", 0.0)),
            step1_stop_r=float(data.get("step1_stop_r", -0.50)),
            stagnation_bars=int(data.get("stagnation_bars", 0)),
            stagnation_min_mfe_r=float(data.get("stagnation_min_mfe_r", 0.30)),
            max_stack=int(data.get("max_stack", 1)),
            stack_trail_mode=str(data.get("stack_trail_mode", "INDEPENDENT")),
            flip_mgmt_override=dict(data.get("flip_mgmt_override") or {}),
            allowed_directions=str(data.get("allowed_directions", "BOTH")).strip().upper(),
            microstructure_class=str(data.get("microstructure_class", "")),
            promotion_tier=str(data.get("promotion_tier", "")).strip().upper(),
            position_sizing_weight=float(data.get("position_sizing_weight", 1.0)),
            stake_capped_sl=bool(data.get("stake_capped_sl", False)),
            adverse_gap_buy_atr=float(data.get("adverse_gap_buy_atr", 0.0)),
            adverse_gap_sell_atr=float(data.get("adverse_gap_sell_atr", 0.0)),
            trail_step_r=float(data.get("trail_step_r", 0.50)),
            hard_tp_enforced=bool(data.get("hard_tp_enforced", False)),
            max_spread_bps=float(data.get("max_spread_bps", 0.0)),
            allow_weekends=bool(data.get("allow_weekends", True)),
            multiplier_override=mult_ov,
            config_version=str(data.get("config_version", "baseline_v1")),
            validation_status=ValidationStatus(data.get("validation_status", ValidationStatus.BASELINE.value)),
            research_provenance=dict(data.get("research_provenance") or {}),
            notes=str(data.get("notes", "")),
        )


@dataclass(slots=True)
class IndicatorSnapshot:
    """Computed AMTS v6 state for a single confirmed execution candle."""

    epoch: int
    bar_index: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    baseline: float
    atr: float
    raw_upper: float
    raw_lower: float
    final_upper: float
    final_lower: float
    active_trail: float
    trend_dir: int  # +1 bullish, -1 bearish
    prev_trend_dir: int
    er: float
    chop: float
    is_trending: bool
    in_session: bool
    htf_close: float | None
    htf_ema: float | None
    htf_ema_prev: float | None
    htf_bias: Literal["BULL", "BEAR", "NEUTRAL"]
    htf_bull: bool
    htf_bear: bool
    vwap: float | None
    vwap_bull: bool
    vwap_bear: bool
    rvol: float
    has_vol: bool
    vol_pass: bool
    ref_stop_dist: float
    ref_tgt_dist: float
    signal_direction: Direction | None = None
    signal_type: SignalType | None = None
    signal_reason: str = ""
    flip_long_raw: bool = False
    flip_short_raw: bool = False
    pb_long_raw: bool = False
    pb_short_raw: bool = False
    ready: bool = True


@dataclass(slots=True)
class Signal:
    """Canonical AMTS v6 signal with full analytical provenance and lifecycle state."""

    signal_id: str
    idempotency_key: str
    symbol: str
    display_name: str
    market_category: str
    direction: Direction
    signal_type: SignalType
    state: SignalState
    execution_tf_sec: int
    htf_tf_sec: int
    htf_bias: str
    htf_close: float | None
    htf_ema: float | None
    entry_reference: float
    initial_stop_loss: float
    reference_take_profit: float
    initial_risk_distance: float
    reward_risk_ratio: float
    baseline_value: float
    atr_value: float
    chop_value: float
    er_value: float
    vwap_value: float | None
    vwap_relation: str  # "ABOVE", "BELOW", "UNAVAILABLE", "AT"
    rvol_value: float
    rvol_status: str  # "PASS", "FAIL", "BYPASSED"
    regime_label: str  # "TRENDING", "CHOP"
    session_active: bool
    preset_id: str
    candle_open_time: int
    candle_close_time: int
    feed_time: float | None = None
    server_processed_time: float = field(default_factory=utc_now_ts)
    notification_delivered_time: float | None = None
    is_executed: bool = False
    invalidation_reason: str = ""
    reason: str = ""
    correlation_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])

    def to_dict(self) -> dict[str, Any]:
        return {
            "signal_id": self.signal_id,
            "idempotency_key": self.idempotency_key,
            "symbol": self.symbol,
            "display_name": self.display_name,
            "market_category": self.market_category,
            "direction": self.direction.value,
            "signal_type": self.signal_type.value,
            "state": self.state.value,
            "execution_tf_sec": self.execution_tf_sec,
            "htf_tf_sec": self.htf_tf_sec,
            "htf_bias": self.htf_bias,
            "htf_close": self.htf_close,
            "htf_ema": self.htf_ema,
            "entry_reference": self.entry_reference,
            "initial_stop_loss": self.initial_stop_loss,
            "reference_take_profit": self.reference_take_profit,
            "initial_risk_distance": self.initial_risk_distance,
            "reward_risk_ratio": self.reward_risk_ratio,
            "baseline_value": self.baseline_value,
            "atr_value": self.atr_value,
            "chop_value": self.chop_value,
            "er_value": self.er_value,
            "vwap_value": self.vwap_value,
            "vwap_relation": self.vwap_relation,
            "rvol_value": self.rvol_value,
            "rvol_status": self.rvol_status,
            "regime_label": self.regime_label,
            "session_active": self.session_active,
            "preset_id": self.preset_id,
            "candle_open_time": self.candle_open_time,
            "candle_close_time": self.candle_close_time,
            "feed_time": self.feed_time,
            "server_processed_time": self.server_processed_time,
            "notification_delivered_time": self.notification_delivered_time,
            "is_executed": self.is_executed,
            "invalidation_reason": self.invalidation_reason,
            "reason": self.reason,
            "correlation_id": self.correlation_id,
        }


@dataclass(slots=True)
class Position:
    """
    Authoritative position state.

    CRITICAL INVARIANT:
    `initial_stop_price` and `initial_risk_distance` are immutable after creation.
    Protective stop updates (breakeven, runner lock, trailing) modify ONLY
    `current_stop_price`, guaranteeing R-multiple never collapses.
    """

    position_id: str
    symbol: str
    display_name: str
    direction: Direction
    entry_price: float
    entry_time: float
    stake_usd: float
    atr_at_entry: float
    initial_stop_price: float
    ref_target_price: float
    current_stop_price: float
    active_trail_price: float
    signal_reason: str
    multiplier: int = 100
    status: PositionStatus = PositionStatus.OPEN
    lifecycle_stage: LifecycleStage = LifecycleStage.OPEN
    signal_id: str | None = None
    signal_type: str = "FLIP"
    preset_id: str = "default"
    market_category: str = "other"
    execution_mode: ExecutionMode = ExecutionMode.SIGNAL_AND_PAPER
    is_live_execution: bool = False
    correlation_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])

    # Live telemetry (always computed against immutable initial_risk_distance)
    initial_risk_distance: float = 0.0
    current_price: float = 0.0
    unrealized_pnl_pts: float = 0.0
    unrealized_pnl_pct: float = 0.0
    unrealized_pnl_usd: float = 0.0
    r_multiple: float = 0.0
    max_favorable_pts: float = 0.0
    max_adverse_pts: float = 0.0
    mfe_r: float = 0.0
    mae_r: float = 0.0
    updates_sent: int = 0
    break_even_active: bool = False
    partial_stage: int = 0
    runner_active: bool = False
    remaining_size_pct: float = 100.0
    banked_r: float = 0.0
    partial_exit_price: float | None = None
    partial_exit_r: float | None = None
    entry_mode: str = "IMMEDIATE_CLOSE"
    signal_reference_price: float | None = None
    entry_improvement_atr: float = 0.0
    config_version: str = "baseline_v1"
    stack_index: int = 1
    trading_mode: str = "PAPER"
    leg_mode: str = "SINGLE"

    # External delivery linkages
    discord_channel_id: str | None = None
    discord_thread_id: str | None = None
    discord_status_msg_id: str | None = None
    slack_channel: str | None = None
    slack_thread_ts: str | None = None
    gchat_space: str | None = None
    gchat_thread_name: str | None = None
    reddit_post_id: str | None = None
    deriv_contract_id: str | None = None
    monitor_thread_name: str = ""

    # Closure details
    exit_price: float | None = None
    exit_time: float | None = None
    realized_pnl_pts: float | None = None
    realized_pnl_pct: float | None = None
    realized_pnl_usd: float | None = None
    close_reason: str = ""
    exit_reason_code: str = ""
    updated_at: float = field(default_factory=utc_now_ts)

    def __post_init__(self) -> None:
        if self.initial_risk_distance <= 0.0:
            self.initial_risk_distance = abs(self.entry_price - self.initial_stop_price)
        if self.current_price == 0.0:
            self.current_price = self.entry_price

    @property
    def ref_stop_price(self) -> float:
        """Backward-compatible alias exposing the current protective stop price."""
        return self.current_stop_price

    def update_mark_to_market(self, live_price: float, current_trail: float | None = None) -> None:
        """Recalculates live PnL, R-multiple, MFE, and MAE using immutable initial risk."""
        self.current_price = live_price
        if current_trail is not None:
            self.active_trail_price = current_trail
        if self.direction == Direction.BUY:
            diff = live_price - self.entry_price
        else:
            diff = self.entry_price - live_price

        self.unrealized_pnl_pts = diff
        self.unrealized_pnl_pct = (diff / self.entry_price * 100.0) if self.entry_price else 0.0
        self.unrealized_pnl_usd = (
            self.stake_usd * (self.unrealized_pnl_pct / 100.0) * float(self.multiplier)
        )

        # Immutable initial risk — NEVER uses mutable current_stop_price
        risk_dist = self.initial_risk_distance
        self.r_multiple = (diff / risk_dist) if risk_dist > 1e-12 else 0.0

        if diff > self.max_favorable_pts:
            self.max_favorable_pts = diff
        if diff < self.max_adverse_pts:
            self.max_adverse_pts = diff
        if self.r_multiple > self.mfe_r:
            self.mfe_r = self.r_multiple
        if self.r_multiple < self.mae_r:
            self.mae_r = self.r_multiple
        self.updated_at = utc_now_ts()

    def duration_seconds(self) -> int:
        end_ts = self.exit_time if self.exit_time is not None else utc_now_ts()
        return max(0, int(end_ts - self.entry_time))

    def effective_total_r(self) -> float:
        """Total weighted R accounting for banked partial profits + remaining leg."""
        return self.banked_r + (self.remaining_size_pct / 100.0) * self.r_multiple

    def to_dict(self) -> dict[str, Any]:
        return {
            "position_id": self.position_id,
            "symbol": self.symbol,
            "display_name": self.display_name,
            "direction": self.direction.value,
            "entry_price": self.entry_price,
            "entry_time": self.entry_time,
            "stake_usd": self.stake_usd,
            "multiplier": self.multiplier,
            "atr_at_entry": self.atr_at_entry,
            "initial_stop_price": self.initial_stop_price,
            "current_stop_price": self.current_stop_price,
            "ref_stop_price": self.current_stop_price,
            "ref_target_price": self.ref_target_price,
            "initial_risk_distance": self.initial_risk_distance,
            "active_trail_price": self.active_trail_price,
            "signal_reason": self.signal_reason,
            "status": self.status.value,
            "lifecycle_stage": self.lifecycle_stage.value,
            "signal_id": self.signal_id,
            "signal_type": self.signal_type,
            "preset_id": self.preset_id,
            "market_category": self.market_category,
            "execution_mode": self.execution_mode.value,
            "is_live_execution": self.is_live_execution,
            "correlation_id": self.correlation_id,
            "current_price": self.current_price,
            "unrealized_pnl_pts": self.unrealized_pnl_pts,
            "unrealized_pnl_pct": self.unrealized_pnl_pct,
            "unrealized_pnl_usd": self.unrealized_pnl_usd,
            "r_multiple": self.r_multiple,
            "max_favorable_pts": self.max_favorable_pts,
            "max_adverse_pts": self.max_adverse_pts,
            "mfe_r": self.mfe_r,
            "mae_r": self.mae_r,
            "break_even_active": self.break_even_active,
            "partial_stage": self.partial_stage,
            "runner_active": self.runner_active,
            "remaining_size_pct": self.remaining_size_pct,
            "banked_r": self.banked_r,
            "partial_exit_price": self.partial_exit_price,
            "partial_exit_r": self.partial_exit_r,
            "entry_mode": self.entry_mode,
            "signal_reference_price": self.signal_reference_price,
            "entry_improvement_atr": self.entry_improvement_atr,
            "config_version": self.config_version,
            "stack_index": self.stack_index,
            "trading_mode": self.trading_mode,
            "leg_mode": self.leg_mode,
            "discord_channel_id": self.discord_channel_id,
            "discord_thread_id": self.discord_thread_id,
            "discord_status_msg_id": self.discord_status_msg_id,
            "slack_channel": self.slack_channel,
            "slack_thread_ts": self.slack_thread_ts,
            "gchat_space": self.gchat_space,
            "gchat_thread_name": self.gchat_thread_name,
            "reddit_post_id": self.reddit_post_id,
            "deriv_contract_id": self.deriv_contract_id,
            "exit_price": self.exit_price,
            "exit_time": self.exit_time,
            "realized_pnl_pts": self.realized_pnl_pts,
            "realized_pnl_pct": self.realized_pnl_pct,
            "realized_pnl_usd": self.realized_pnl_usd,
            "close_reason": self.close_reason,
            "exit_reason_code": self.exit_reason_code,
            "duration_sec": self.duration_seconds(),
            "updated_at": self.updated_at,
        }


@dataclass(slots=True)
class TradeEvent:
    """Append-only trade lifecycle audit event."""

    event_id: str
    position_id: str
    symbol: str
    event_type: str
    price: float
    r_multiple: float
    stop_price: float | None = None
    signal_id: str | None = None
    exit_reason: ExitReason | None = None
    note: str = ""
    correlation_id: str = ""
    timestamp: float = field(default_factory=utc_now_ts)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "position_id": self.position_id,
            "symbol": self.symbol,
            "event_type": self.event_type,
            "price": self.price,
            "r_multiple": self.r_multiple,
            "stop_price": self.stop_price,
            "signal_id": self.signal_id,
            "exit_reason": self.exit_reason.value if self.exit_reason else None,
            "note": self.note,
            "correlation_id": self.correlation_id,
            "timestamp": self.timestamp,
            "metadata": self.metadata,
        }


@dataclass(slots=True)
class NotificationEvent:
    """Canonical platform-agnostic notification event."""

    event_id: str
    event_type: NotificationEventType
    priority: AlertPriority
    dedupe_key: str
    symbol: str = ""
    market_category: str = ""
    channel_slug: str = "live-feed"
    signal_id: str | None = None
    position_id: str | None = None
    correlation_id: str = ""
    payload: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=utc_now_ts)


@dataclass(slots=True)
class PendingEntry:
    """Conditional pullback / baseline-proximity entry awaiting execution or invalidation."""

    pending_id: str
    signal: Signal
    meta: InstrumentMeta
    preset: StrategyPreset
    limit_price: float
    created_bar_epoch: int
    max_wait_bars: int
    max_chase_price: float
    invalidation_price: float
    bars_waited: int = 0
    created_at: float = field(default_factory=utc_now_ts)


@dataclass(slots=True)
class NotificationDelivery:
    """Per-provider delivery state tracked inside the durable outbox."""

    delivery_id: str
    event_id: str
    provider: str  # "discord", "slack", "gchat", "reddit"
    status: DeliveryStatus = DeliveryStatus.PENDING
    attempts: int = 0
    max_attempts: int = 4
    next_attempt_at: float = field(default_factory=utc_now_ts)
    external_message_id: str | None = None
    external_thread_id: str | None = None
    external_channel: str | None = None
    last_error: str | None = None
    delivered_at: float | None = None
    updated_at: float = field(default_factory=utc_now_ts)


@dataclass(slots=True)
class MultiplierContract:
    """Persisted Deriv Multiplier contract linked to a parent Position."""

    contract_id: str
    position_id: str
    symbol: str
    direction: Direction
    contract_type: str  # "MULTUP" | "MULTDOWN"
    trading_mode: str  # "DEMO" | "LIVE"
    leg_type: ContractLegType
    stack_index: int
    multiplier: int
    stake_usd: float
    entry_spot: float
    initial_stop_price: float
    current_stop_price: float
    target_price: float | None
    initial_risk_distance: float
    native_sl_usd: float | None = None
    native_tp_usd: float | None = None
    commission_usd: float = 0.0
    min_sl_usd: float | None = None
    max_sl_usd: float | None = None
    virtual_sl_price: float | None = None
    virtual_tp_price: float | None = None
    break_even_active: bool = False
    step1_active: bool = False
    trailing_stage: str = "OPEN"
    status: str = "OPEN"  # "OPEN" | "CLOSING" | "CLOSED"
    current_spot: float | None = None
    live_pnl_usd: float = 0.0
    live_r_multiple: float = 0.0
    realized_pnl_usd: float | None = None
    exit_spot: float | None = None
    close_reason: str = ""
    opened_at: float = field(default_factory=utc_now_ts)
    closed_at: float | None = None
    updated_at: float = field(default_factory=utc_now_ts)

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_id": self.contract_id,
            "position_id": self.position_id,
            "symbol": self.symbol,
            "direction": self.direction.value,
            "contract_type": self.contract_type,
            "trading_mode": self.trading_mode,
            "leg_type": self.leg_type.value,
            "stack_index": self.stack_index,
            "multiplier": self.multiplier,
            "stake_usd": self.stake_usd,
            "entry_spot": self.entry_spot,
            "initial_stop_price": self.initial_stop_price,
            "current_stop_price": self.current_stop_price,
            "target_price": self.target_price,
            "initial_risk_distance": self.initial_risk_distance,
            "native_sl_usd": self.native_sl_usd,
            "native_tp_usd": self.native_tp_usd,
            "commission_usd": self.commission_usd,
            "min_sl_usd": self.min_sl_usd,
            "max_sl_usd": self.max_sl_usd,
            "virtual_sl_price": self.virtual_sl_price,
            "virtual_tp_price": self.virtual_tp_price,
            "break_even_active": self.break_even_active,
            "step1_active": self.step1_active,
            "trailing_stage": self.trailing_stage,
            "status": self.status,
            "current_spot": self.current_spot,
            "live_pnl_usd": self.live_pnl_usd,
            "live_r_multiple": self.live_r_multiple,
            "realized_pnl_usd": self.realized_pnl_usd,
            "exit_spot": self.exit_spot,
            "close_reason": self.close_reason,
            "opened_at": self.opened_at,
            "closed_at": self.closed_at,
            "updated_at": self.updated_at,
        }


@dataclass(slots=True)
class SystemEvent:
    """Operational telemetry & audit event persisted to SQLite."""

    event_id: str
    level: str
    component: str
    message: str
    correlation_id: str = ""
    details: dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=utc_now_ts)

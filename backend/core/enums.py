"""Canonical enumerations for Pirate AMTS v6."""

from __future__ import annotations

from enum import IntEnum, StrEnum


class Direction(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class SignalType(StrEnum):
    FLIP = "FLIP"
    PB = "PB"


class SignalState(StrEnum):
    DETECTED = "DETECTED"
    VALIDATED = "VALIDATED"
    PUBLISHED = "PUBLISHED"
    ACTIVE = "ACTIVE"
    CLOSED = "CLOSED"
    INVALIDATED = "INVALIDATED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"


class PositionStatus(StrEnum):
    OPEN = "OPEN"
    CLOSED = "CLOSED"
    RESET = "RESET"


class LifecycleStage(StrEnum):
    OPEN = "OPEN"
    BREAKEVEN = "BREAKEVEN"
    PARTIAL = "PARTIAL"
    RUNNER = "RUNNER"
    CLOSED = "CLOSED"


class ExitReason(StrEnum):
    STOP_LOSS = "STOP_LOSS"
    BREAKEVEN_STOP = "BREAKEVEN_STOP"
    PROTECTED_STOP = "PROTECTED_STOP"
    TAKE_PROFIT = "TAKE_PROFIT"
    OPPOSITE_SIGNAL = "OPPOSITE_SIGNAL"
    STAGNATION_EXIT = "STAGNATION_EXIT"
    MANUAL_CLOSE = "MANUAL_CLOSE"
    INVALIDATED = "INVALIDATED"


class BaselineMode(StrEnum):
    KAMA = "KAMA"
    ULTIMATE_SMOOTHER = "Ultimate Smoother"
    SUPERSMOOTHER = "SuperSmoother"


class MarketCategory(StrEnum):
    VOLATILITY_INDICES = "volatility_indices"
    CRASH_BOOM = "crash_boom"
    JUMP_INDICES = "jump_indices"
    STEP_INDICES = "step_indices"
    RANGE_BREAK = "range_break"
    DAILY_RESET = "daily_reset"
    FOREX_MAJORS = "forex_majors"
    FOREX_MINORS = "forex_minors"
    FX_BASKETS = "fx_baskets"
    METALS = "metals"
    CRYPTO = "crypto"
    STOCK_INDICES = "stock_indices"
    COMMODITIES = "commodities"
    OTHER = "other"


class TradingMode(StrEnum):
    PAPER = "PAPER"
    DEMO = "DEMO"
    LIVE = "LIVE"


class ExecutionMode(StrEnum):
    SIGNAL_ONLY = "SIGNAL_ONLY"
    SIGNAL_AND_PAPER = "SIGNAL_AND_PAPER"
    DERIV_MULTIPLIER_DEMO = "DERIV_MULTIPLIER_DEMO"
    DERIV_MULTIPLIER_LIVE = "DERIV_MULTIPLIER_LIVE"


class ContractLegType(StrEnum):
    SINGLE = "SINGLE"
    PARTIAL_LEG = "PARTIAL_LEG"
    RUNNER_LEG = "RUNNER_LEG"


class EntryMode(StrEnum):
    IMMEDIATE_CLOSE = "IMMEDIATE_CLOSE"
    PULLBACK_OR_MARKET = "PULLBACK_OR_MARKET"
    PULLBACK_LIMIT_ONLY = "PULLBACK_LIMIT_ONLY"
    BASELINE_PROXIMITY_LIMIT = "BASELINE_PROXIMITY_LIMIT"


class TrailingMode(StrEnum):
    STATIC_MILESTONE = "STATIC_MILESTONE"
    STEP_TRAIL = "STEP_TRAIL"
    ATR_CHANDELIER = "ATR_CHANDELIER"
    AMTS_TRAIL = "AMTS_TRAIL"
    BASELINE_TRAIL = "BASELINE_TRAIL"
    SWING_TRAIL = "SWING_TRAIL"


class ExitMode(StrEnum):
    FIXED_RR = "FIXED_RR"
    TRAIL_AND_OPPOSITE = "TRAIL_AND_OPPOSITE"
    HYBRID_CAP = "HYBRID_CAP"


class ValidationStatus(StrEnum):
    BASELINE = "BASELINE"
    CONFIRMED = "CONFIRMED"
    PROMISING_UNVERIFIED = "PROMISING_UNVERIFIED"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
    REJECTED = "REJECTED"


class AlertPriority(IntEnum):
    LOW = 10
    NORMAL = 20
    HIGH = 30
    CRITICAL = 40

    @property
    def label(self) -> str:
        return self.name


class DeliveryStatus(StrEnum):
    PENDING = "PENDING"
    RETRYING = "RETRYING"
    DELIVERED = "DELIVERED"
    DEAD_LETTER = "DEAD_LETTER"
    SKIPPED = "SKIPPED"


class NotificationEventType(StrEnum):
    NEW_SIGNAL = "NEW_SIGNAL"
    POSITION_ACTIVE = "POSITION_ACTIVE"
    POSITION_UPDATE = "POSITION_UPDATE"
    BREAKEVEN_REACHED = "BREAKEVEN_REACHED"
    PARTIAL_PROFIT = "PARTIAL_PROFIT"
    RUNNER_ACTIVE = "RUNNER_ACTIVE"
    STOP_UPDATED = "STOP_UPDATED"
    TAKE_PROFIT_HIT = "TAKE_PROFIT_HIT"
    POSITION_CLOSED = "POSITION_CLOSED"
    SIGNAL_INVALIDATED = "SIGNAL_INVALIDATED"
    EXECUTION_FAILED = "EXECUTION_FAILED"
    MARKET_CONDITION = "MARKET_CONDITION"
    PORTFOLIO_SUMMARY = "PORTFOLIO_SUMMARY"
    DAILY_RECAP = "DAILY_RECAP"
    SYSTEM_ALERT = "SYSTEM_ALERT"

"""Shared test fixtures for notification payload snapshots."""

from __future__ import annotations

from datetime import UTC, datetime

from bot.core.enums import (
    MarketRegime,
    MomentumState,
    MomentumTransition,
    SqueezeState,
)
from bot.core.models import MarketStateSnapshot, SqueezeSnapshot


def make_market_state(
    *,
    symbol: str = "R_100",
    close: float = 100.0,
    high: float = 101.0,
    low: float = 99.0,
    val: float = 1.5,
    prev_val: float = 1.0,
    range_ma: float = 1.5,
    squeeze_state: SqueezeState = SqueezeState.SQUEEZE_OFF,
    momentum_state: MomentumState = MomentumState.STRONG_BULLISH,
    transitions: tuple[MomentumTransition, ...] = (MomentumTransition.BULLISH_ACCELERATION,),
    regime: MarketRegime = MarketRegime.EXPANSION_TREND,
    sqz_fired: bool = False,
    volatility_ratio: float = 1.0,
    epoch: int = 1767225600,
    **extra_fields: object,
) -> MarketStateSnapshot:
    snap = SqueezeSnapshot(
        val=val,
        prev_val=prev_val,
        delta_val=val - prev_val,
        accel_val=0.1,
        sqz_on=squeeze_state == SqueezeState.SQUEEZE_ON,
        sqz_off=squeeze_state == SqueezeState.SQUEEZE_OFF,
        no_sqz=squeeze_state == SqueezeState.NO_SQUEEZE,
        sqz_fired=sqz_fired,
        squeeze_bars=5 if sqz_fired else 0,
        bcolor="lime" if val > 0 else "red",
        scolor="black" if squeeze_state == SqueezeState.SQUEEZE_ON else "gray",
        basis=close,
        upper_bb=close + 2.0,
        lower_bb=close - 2.0,
        ma=close,
        range_ma=range_ma,
        upper_kc=close + 1.5,
        lower_kc=close - 1.5,
        bb_kc_ratio=1.3,
        normalized_momentum=val / max(range_ma, 1e-9),
        momentum_strength=min(1.0, abs(val / max(range_ma, 1e-9)) / 1.5),
        is_ready=True,
    )
    return MarketStateSnapshot(
        symbol=symbol,
        timeframe_sec=300,
        timestamp=datetime.fromtimestamp(epoch, tz=UTC),
        close=close,
        high=high,
        low=low,
        squeeze=snap,
        squeeze_state=squeeze_state,
        momentum_state=momentum_state,
        transitions=transitions,
        regime=regime,
        volatility_ratio=volatility_ratio,
        **extra_fields,  # type: ignore[arg-type]
    )

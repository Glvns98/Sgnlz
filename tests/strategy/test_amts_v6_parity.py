"""Strategy parity tests for AMTS v6 (FLIP, PB, causal HTF, cooldown, incremental == batch)."""

from __future__ import annotations

import math

import pytest

from backend.config.presets import PresetRegistry
from backend.core.enums import BaselineMode, Direction, SignalType
from backend.core.models import Candle, StrategyPreset
from backend.strategy.amts_v6.engine import AMTSv6Engine


def _base_preset(**overrides) -> StrategyPreset:
    p = PresetRegistry().get("default")
    for k, v in overrides.items():
        setattr(p, k, v)
    return p


def _synthetic_trend_series(n: int = 240, start_epoch: int = 1704067200) -> list[Candle]:
    """Deterministic multi-leg market series producing trends, reversals, and pullbacks."""
    candles: list[Candle] = []
    px = 1000.0
    for i in range(n):
        if i < 60:
            delta = 1.2 + 0.1 * math.sin(i * 0.4)
        elif i < 110:
            delta = -1.6 + 0.1 * math.cos(i * 0.3)
        elif i < 160:
            delta = 1.8 + 0.2 * math.sin(i * 0.5)
        elif i < 185:
            delta = -0.3 if i % 5 == 0 else 1.1
        else:
            delta = -1.9 + 0.15 * math.sin(i * 0.4)
        o = px
        c = px + delta
        h = max(o, c) + 0.8
        lo = min(o, c) - 0.8
        candles.append(
            Candle(
                epoch=start_epoch + i * 300,
                open=o,
                high=h,
                low=lo,
                close=c,
                volume=100.0 + (i % 7) * 20.0,
                is_closed=True,
                timeframe_sec=300,
            )
        )
        px = c
    return candles


@pytest.mark.parametrize(
    "ma_mode",
    [BaselineMode.KAMA, BaselineMode.ULTIMATE_SMOOTHER, BaselineMode.SUPERSMOOTHER],
)
def test_incremental_engine_matches_batch_reference_all_modes(ma_mode: BaselineMode) -> None:
    preset = _base_preset(ma_mode=ma_mode, use_htf=False, use_chop=False, use_rvol=False)
    candles = _synthetic_trend_series(160)

    batch = AMTSv6Engine.evaluate_series("TEST", preset, candles)
    eng = AMTSv6Engine("TEST", preset)
    inc = [eng.on_closed_candle(c) for c in candles]

    assert len(inc) == len(batch)
    for b, s in zip(batch, inc, strict=True):
        assert s is not None
        assert s.baseline == pytest.approx(b.baseline, rel=1e-10, abs=1e-10)
        assert s.atr == pytest.approx(b.atr, rel=1e-10, abs=1e-10)
        assert s.final_upper == pytest.approx(b.final_upper, rel=1e-10, abs=1e-10)
        assert s.final_lower == pytest.approx(b.final_lower, rel=1e-10, abs=1e-10)
        assert s.trend_dir == b.trend_dir
        assert s.chop == pytest.approx(b.chop, rel=1e-10, abs=1e-10)
        assert s.er == pytest.approx(b.er, rel=1e-10, abs=1e-10)
        assert s.signal_direction == b.signal_direction
        assert s.signal_type == b.signal_type


def test_causal_htf_has_zero_lookahead_bias() -> None:
    # Build enough 5m candles for multiple 1h HTF bars (> 45 hours with short htf_ema_len=5)
    preset = _base_preset(htf_ema_len=5, use_htf=True, use_chop=False, use_rvol=False)
    base_candles = _synthetic_trend_series(300)

    snaps_before = AMTSv6Engine.evaluate_series("XAU", preset, base_candles[:200])

    # Mutate future candles (200..299) dramatically
    mutated = list(base_candles[:200])
    for c in base_candles[200:]:
        mutated.append(
            Candle(
                epoch=c.epoch,
                open=c.open + 500.0,
                high=c.high + 520.0,
                low=c.low + 480.0,
                close=c.close + 500.0,
                volume=c.volume * 5.0,
                is_closed=True,
                timeframe_sec=300,
            )
        )
    snaps_after = AMTSv6Engine.evaluate_series("XAU", preset, mutated)[:200]

    for a, b in zip(snaps_before, snaps_after, strict=True):
        assert a.htf_close == b.htf_close
        assert a.htf_ema == b.htf_ema
        assert a.htf_bias == b.htf_bias
        assert a.signal_direction == b.signal_direction
        assert a.signal_type == b.signal_type


def test_flip_and_pullback_signals_and_rejection_boundaries() -> None:
    preset = _base_preset(
        use_htf=False,
        use_vwap=False,
        use_chop=False,
        use_rvol=False,
        use_session=False,
        signal_cooldown_bars=2,
        atr_mult=2.2,
    )
    eng = AMTSv6Engine("SIM", preset)
    start = 1704067200

    # Warm up in steady uptrend (trend_dir == +1)
    candles: list[Candle] = []
    px = 100.0
    for i in range(40):
        c = Candle(epoch=start + i * 300, open=px, high=px + 1.5, low=px - 0.5, close=px + 1.0, volume=0.0)
        candles.append(c)
        px += 1.0

    # Warm up without emitting alerts during historical ramp
    eng.load_history(candles)
    last = eng.latest_snapshot()
    assert last is not None and last.trend_dir == 1

    # Construct near-miss bar where low > baseline + 0.15 * atr -> NO PB
    miss_bar = Candle(
        epoch=start + 40 * 300,
        open=last.baseline + 3.0 * last.atr,
        high=last.baseline + 3.5 * last.atr,
        low=last.baseline + 2.8 * last.atr,
        close=last.baseline + 3.2 * last.atr,
        volume=0.0,
    )
    miss_snap = eng.on_closed_candle(miss_bar)
    assert miss_snap is not None and miss_snap.pb_long_raw is False and miss_snap.signal_direction is None

    # Construct valid bullish Pullback Continuation (PB):
    # low touches baseline + 0.15 * atr, stays above final_lower, closes above baseline and bullish
    pb_low = miss_snap.baseline - 0.1 * miss_snap.atr
    assert pb_low > miss_snap.final_lower
    pb_open = miss_snap.baseline + 0.2 * miss_snap.atr
    pb_close = miss_snap.baseline + 0.8 * miss_snap.atr
    pb_bar = Candle(
        epoch=start + 41 * 300,
        open=pb_open,
        high=pb_close + 0.2,
        low=pb_low,
        close=pb_close,
        volume=0.0,
    )
    pb_snap = eng.on_closed_candle(pb_bar)
    assert pb_snap is not None
    assert pb_snap.pb_long_raw is True
    assert pb_snap.signal_direction == Direction.BUY
    assert pb_snap.signal_type == SignalType.PB

    # Immediately next bar (bar_index diff == 1 < cooldown 2) MUST be blocked by 2-bar cooldown
    pb2_bar = Candle(
        epoch=start + 42 * 300,
        open=pb_snap.baseline + 0.1 * pb_snap.atr,
        high=pb_snap.baseline + 1.0 * pb_snap.atr,
        low=pb_snap.baseline,
        close=pb_snap.baseline + 0.8 * pb_snap.atr,
        volume=0.0,
    )
    pb2_snap = eng.on_closed_candle(pb2_bar)
    assert pb2_snap is not None
    assert pb2_snap.signal_direction is None

    # Force a sharp bearish FLIP crossing below final_lower
    flip_close = pb2_snap.final_lower - 5.0
    flip_bar = Candle(
        epoch=start + 43 * 300,
        open=pb2_snap.close,
        high=pb2_snap.close + 0.5,
        low=flip_close - 0.5,
        close=flip_close,
        volume=0.0,
    )
    flip_snap = eng.on_closed_candle(flip_bar)
    assert flip_snap is not None
    assert flip_snap.trend_dir == -1
    assert flip_snap.prev_trend_dir == 1
    assert flip_snap.flip_short_raw is True
    assert flip_snap.signal_direction == Direction.SELL
    assert flip_snap.signal_type == SignalType.FLIP


def test_idempotent_and_unclosed_candle_ignored() -> None:
    preset = _base_preset(use_htf=False, use_chop=False, use_rvol=False)
    eng = AMTSv6Engine("IDEMP", preset)
    candles = _synthetic_trend_series(40)
    eng.load_history(candles)

    # Duplicate epoch returns None
    assert eng.on_closed_candle(candles[-1]) is None
    # Unclosed candle returns None
    unclosed = Candle(
        epoch=candles[-1].epoch + 300,
        open=candles[-1].close,
        high=candles[-1].close + 1.0,
        low=candles[-1].close - 1.0,
        close=candles[-1].close + 0.5,
        is_closed=False,
    )
    assert eng.on_closed_candle(unclosed) is None
    assert len(eng.candles) == 40


def test_incremental_matches_batch_with_stage1_proxies_on_zero_volume() -> None:
    """Stage 1 volume-less proxies (TWAP anchor, range-RVOL, pb_touch_atr) match incremental == batch."""
    preset = _base_preset(
        use_htf=False,
        use_vwap=True,
        use_rvol=True,
        use_chop=True,
        pb_touch_atr=0.25,
        use_twap_proxy=True,
        use_range_rvol_proxy=True,
        min_range_ratio=0.95,
    )
    candles = [
        Candle(
            epoch=c.epoch,
            open=c.open,
            high=c.high + (0.4 if i % 4 == 0 else 0.0),
            low=c.low - (0.3 if i % 5 == 0 else 0.0),
            close=c.close,
            volume=0.0,
            is_closed=True,
            timeframe_sec=c.timeframe_sec,
        )
        for i, c in enumerate(_synthetic_trend_series(220))
    ]

    batch = AMTSv6Engine.evaluate_series("PROXY_TEST", preset, candles)
    eng = AMTSv6Engine("PROXY_TEST", preset)
    inc = [eng.on_closed_candle(c) for c in candles]

    assert len(inc) == len(batch)
    saw_vwap_false = False
    saw_vol_false = False
    for b, s in zip(batch, inc, strict=True):
        assert s is not None
        assert s.baseline == pytest.approx(b.baseline, rel=1e-10, abs=1e-10)
        assert s.vwap is None and b.vwap is None
        assert s.rvol == pytest.approx(b.rvol, rel=1e-10, abs=1e-10)
        assert s.vwap_bull == b.vwap_bull
        assert s.vwap_bear == b.vwap_bear
        assert s.vol_pass == b.vol_pass
        assert s.pb_long_raw == b.pb_long_raw
        assert s.pb_short_raw == b.pb_short_raw
        assert s.signal_direction == b.signal_direction
        assert s.signal_type == b.signal_type
        if not s.vwap_bull or not s.vwap_bear:
            saw_vwap_false = True
        if not s.vol_pass:
            saw_vol_false = True
    assert saw_vwap_false and saw_vol_false


"""Unit tests for exact Pine Script v6 indicator functions."""

from __future__ import annotations

import math

import pytest

from backend.core.models import Candle
from backend.strategy.amts_v6.indicators import (
    compute_atr,
    compute_chop,
    compute_ema,
    compute_kama,
    compute_ratcheting_trail,
    compute_rvol,
    compute_session_vwap,
    compute_super_smoother,
    compute_true_range,
    compute_ultimate_smoother,
)


def _make_candles(closes: list[float], spread: float = 1.0, volume: float = 0.0, start: int = 1700000000) -> list[Candle]:
    out = []
    for i, c in enumerate(closes):
        out.append(
            Candle(
                epoch=start + i * 300,
                open=c - spread * 0.2,
                high=c + spread,
                low=c - spread,
                close=c,
                volume=volume,
                is_closed=True,
                timeframe_sec=300,
            )
        )
    return out


def test_ema_matches_tradingview_sma_seed() -> None:
    vals = [float(i) for i in range(1, 11)]  # 1..10
    ema = compute_ema(vals, 4)
    assert ema[:3] == [None, None, None]
    assert ema[3] == pytest.approx(2.5)  # SMA(1,2,3,4)
    alpha = 2.0 / 5.0
    expected_4 = alpha * 5.0 + (1.0 - alpha) * 2.5
    assert ema[4] == pytest.approx(expected_4)


def test_atr_matches_tradingview_wilder_rma_seed() -> None:
    candles = _make_candles([100.0 + i for i in range(10)], spread=2.0)
    tr = compute_true_range(candles)
    assert tr[0] == pytest.approx(4.0)  # high - low
    atr = compute_atr(candles, 5)
    assert atr[:4] == [None, None, None, None]
    expected_seed = sum(tr[:5]) / 5.0
    assert atr[4] == pytest.approx(expected_seed)
    expected_5 = (expected_seed * 4.0 + tr[5]) / 5.0
    assert atr[5] == pytest.approx(expected_5)


def test_kama_er_flat_and_trending() -> None:
    # Perfectly monotonic ramp => ER -> 1.0
    ramp = [100.0 + i * 2.0 for i in range(40)]
    kama, er = compute_kama(ramp, er_len=20, fast_len=2, slow_len=30)
    assert er[-1] == pytest.approx(1.0)
    assert kama[-1] > kama[0]
    assert kama[-1] <= ramp[-1]  # zero step overshoot property

    # Flat constant series => ER = 0.0, KAMA stays flat
    flat = [50.0] * 30
    kama_f, er_f = compute_kama(flat, er_len=20)
    assert all(e == 0.0 for e in er_f)
    assert all(k == 50.0 for k in kama_f)


def test_ultimate_smoother_and_super_smoother_exact_coefficients() -> None:
    closes = [100.0 + math.sin(i * 0.3) * 10.0 + i * 0.4 for i in range(50)]
    us = compute_ultimate_smoother(closes, 20)
    ss = compute_super_smoother(closes, 20)

    # Exact warmup rules from Pine v6
    assert us[:4] == closes[:4]
    assert ss[:2] == closes[:2]

    # Independent check of bar 4 for Ultimate Smoother
    a1 = math.exp(-1.414 * math.pi / 20)
    b1 = 2.0 * a1 * math.cos(1.414 * math.pi / 20)
    c2, c3 = b1, -a1 * a1
    c1 = (1.0 + c2 - c3) / 4.0
    exp_us4 = (1.0 - c1) * closes[4] + (2.0 * c1 - c2) * closes[3] - (c1 + c3) * closes[2] + c2 * us[3] + c3 * us[2]
    assert us[4] == pytest.approx(exp_us4, rel=1e-12)

    # Independent check of bar 2 for SuperSmoother
    ss_c1 = 1.0 - c2 - c3
    exp_ss2 = ss_c1 * (closes[2] + closes[1]) * 0.5 + c2 * ss[1] + c3 * ss[0]
    assert ss[2] == pytest.approx(exp_ss2, rel=1e-12)


def test_chop_trending_vs_choppy_separation() -> None:
    trend = _make_candles([100.0 + i * 3.0 for i in range(50)], spread=0.5)
    chop_trend = compute_chop(trend, compute_true_range(trend), 14)
    assert chop_trend[-1] < 38.2

    osc = _make_candles([100.0 + (2.0 if i % 2 == 0 else -2.0) for i in range(50)], spread=2.5)
    chop_osc = compute_chop(osc, compute_true_range(osc), 14)
    assert chop_osc[-1] > 55.0


def test_vwap_volume_zero_bypass_and_day_reset() -> None:
    no_vol = _make_candles([100.0, 101.0, 102.0], volume=0.0)
    assert all(v is None for v in compute_session_vwap(no_vol, "UTC"))

    # Two candles on day 1, one candle on day 2
    day1_start = 1704067200  # 2024-01-01 00:00:00 UTC
    c = [
        Candle(epoch=day1_start, open=100, high=102, low=98, close=100, volume=10),
        Candle(epoch=day1_start + 300, open=110, high=112, low=108, close=110, volume=10),
        Candle(epoch=day1_start + 86400, open=200, high=202, low=198, close=200, volume=5),
    ]
    vwap = compute_session_vwap(c, "UTC")
    assert vwap[0] == pytest.approx(100.0)
    assert vwap[1] == pytest.approx(105.0)
    assert vwap[2] == pytest.approx(200.0)  # reset at midnight UTC


def test_rvol_volumeless_bypass() -> None:
    rvols_zero = compute_rvol([0.0] * 25, vol_len=20)
    assert rvols_zero[-1] == (1.0, False)

    vols = [100.0] * 19 + [200.0]
    rvols = compute_rvol(vols, vol_len=20)
    assert rvols[-1][1] is True
    assert rvols[-1][0] == pytest.approx(200.0 / 105.0)


def test_ratcheting_atr_trail_direction_and_reset() -> None:
    # Start rising (bullish), pull back slightly (lower trail MUST ratchet up or hold, never drop),
    # then crash sharply below final_lower (flip to -1), then spike above final_upper (flip to +1).
    closes = [100.0, 102.0, 104.0, 103.5, 103.2, 95.0, 94.0, 110.0]
    baselines = [100.0, 101.0, 103.0, 102.0, 101.0, 98.0, 96.0, 106.0]
    atrs: list[float | None] = [2.0] * len(closes)

    steps = compute_ratcheting_trail(closes, baselines, atrs, atr_mult=2.0)
    assert steps[0] is not None and steps[0].trend_dir == 1
    # Rising baseline raises final_lower
    assert steps[2].final_lower > steps[1].final_lower
    # Slight dip where prev_close >= prev_lower holds final_lower flat (does NOT drop)
    assert steps[3].final_lower == pytest.approx(steps[2].final_lower)
    assert steps[4].final_lower == pytest.approx(steps[2].final_lower)
    # Break below final_lower flips trend to -1
    assert steps[5].trend_dir == -1
    assert steps[5].prev_trend_dir == 1
    assert steps[5].active_trail == pytest.approx(steps[5].final_upper)
    # Rally above final_upper flips back to +1
    assert steps[7].trend_dir == 1
    assert steps[7].prev_trend_dir == -1

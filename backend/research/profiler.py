"""Empirical microstructure & regime behaviour profiler per symbol."""

from __future__ import annotations

import math
import statistics
from datetime import UTC, datetime
from typing import Any

from backend.core.models import Candle
from backend.strategy.amts_v6.indicators import (
    compute_atr,
    compute_chop,
    compute_kama,
    compute_true_range,
)


def _autocorr_lag1(xs: list[float]) -> float:
    n = len(xs)
    if n < 10:
        return 0.0
    mean = sum(xs) / n
    num = sum((xs[i] - mean) * (xs[i - 1] - mean) for i in range(1, n))
    den = sum((x - mean) ** 2 for x in xs)
    return (num / den) if den > 1e-18 else 0.0


def _variance_ratio(xs: list[float], q: int = 4) -> float:
    n = len(xs)
    if n < q * 10:
        return 1.0
    m1 = sum(xs) / n
    v1 = sum((x - m1) ** 2 for x in xs) / max(1, n - 1)
    if v1 <= 1e-18:
        return 1.0
    agg = [sum(xs[i : i + q]) for i in range(0, n - q + 1, q)]
    if len(agg) < 5:
        return 1.0
    mq = sum(agg) / len(agg)
    vq = sum((a - mq) ** 2 for a in agg) / max(1, len(agg) - 1)
    return vq / (q * v1)


def profile_symbol(symbol: str, category: str, candles: list[Candle]) -> dict[str, Any]:
    """Compute empirical volatility, efficiency, persistence, whipsaw & session profile."""
    n = len(candles)
    if n < 50:
        return {"symbol": symbol, "category": category, "bars": n, "behavioural_family": "insufficient_data"}

    closes = [c.close for c in candles]
    rets = [math.log(closes[i] / closes[i - 1]) for i in range(1, n) if closes[i - 1] > 0 and closes[i] > 0]
    if len(rets) < 30:
        return {"symbol": symbol, "category": category, "bars": n, "behavioural_family": "insufficient_data"}

    mean_r = sum(rets) / len(rets)
    var_r = sum((r - mean_r) ** 2 for r in rets) / max(1, len(rets) - 1)
    std_r = math.sqrt(max(var_r, 0.0))
    skew = (sum(((r - mean_r) / std_r) ** 3 for r in rets) / len(rets)) if std_r > 1e-12 else 0.0
    kurt = (sum(((r - mean_r) / std_r) ** 4 for r in rets) / len(rets) - 3.0) if std_r > 1e-12 else 0.0

    tr = compute_true_range(candles)
    atrs = compute_atr(candles, 14)
    atr_pcts = [
        (a / candles[i].close) * 100.0
        for i, a in enumerate(atrs)
        if a is not None and candles[i].close > 0
    ]
    med_atr_pct = statistics.median(atr_pcts) if atr_pcts else 0.0
    atr_cv = (statistics.pstdev(atr_pcts) / statistics.mean(atr_pcts)) if (atr_pcts and statistics.mean(atr_pcts) > 0) else 0.0

    _, ers = compute_kama(closes, 20, 2, 30)
    chops = compute_chop(candles, tr, 14)
    mean_er = sum(ers[20:]) / max(1, len(ers) - 20)
    med_chop = statistics.median(chops[14:]) if len(chops) > 14 else 50.0

    # 3-bar sign-flip whipsaw rate
    signs = [1 if r > 0 else (-1 if r < 0 else 0) for r in rets]
    flips = sum(1 for i in range(1, len(signs)) if signs[i] != 0 and signs[i - 1] != 0 and signs[i] != signs[i - 1])
    whipsaw_rate = flips / max(1, len(signs) - 1)

    # Retracement depth after directional bar (in ATR multiples)
    retraces = []
    for i in range(15, n - 1):
        a = atrs[i]
        if a is None or a <= 0:
            continue
        if candles[i].close > candles[i].open:
            retraces.append(max(0.0, candles[i].close - candles[i + 1].low) / a)
        elif candles[i].close < candles[i].open:
            retraces.append(max(0.0, candles[i + 1].high - candles[i].close) / a)
    med_retrace_atr = statistics.median(retraces) if retraces else 0.0

    # Active (07-17 UTC) vs quiet (21-05 UTC) volatility ratio
    act_rng, q_rng = [], []
    for i, c in enumerate(candles):
        hr = datetime.fromtimestamp(c.epoch, tz=UTC).hour
        rng = tr[i]
        if 7 <= hr < 17:
            act_rng.append(rng)
        elif hr >= 21 or hr < 5:
            q_rng.append(rng)
    session_ratio = (
        (statistics.mean(act_rng) / statistics.mean(q_rng))
        if (act_rng and q_rng and statistics.mean(q_rng) > 0)
        else 1.0
    )

    vr4 = _variance_ratio(rets, 4)
    ac1 = _autocorr_lag1(rets)
    up_pct = sum(1 for r in rets if r > 0) / len(rets) * 100.0

    # Assign descriptive behavioural family
    if abs(skew) >= 1.5 or kurt >= 10.0:
        family = "jump_spike_regime"
    elif vr4 >= 1.08 and mean_er >= 0.25:
        family = "trend_persistent"
    elif vr4 <= 0.92 or whipsaw_rate >= 0.52:
        family = "choppy_mean_reverting"
    elif session_ratio >= 1.35:
        family = "session_driven"
    else:
        family = "balanced_continuous"

    return {
        "symbol": symbol,
        "category": category,
        "bars": n,
        "median_atr_pct": round(med_atr_pct, 4),
        "atr_cv": round(atr_cv, 3),
        "return_skew": round(skew, 3),
        "return_kurtosis": round(kurt, 2),
        "autocorr_lag1": round(ac1, 4),
        "variance_ratio_4": round(vr4, 3),
        "mean_er": round(mean_er, 3),
        "median_chop": round(med_chop, 2),
        "whipsaw_rate": round(whipsaw_rate, 3),
        "up_bar_pct": round(up_pct, 2),
        "median_retrace_atr": round(med_retrace_atr, 3),
        "session_vol_ratio": round(session_ratio, 3),
        "behavioural_family": family,
    }

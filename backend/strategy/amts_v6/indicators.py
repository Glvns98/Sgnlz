"""Exact Pine Script v6 parity indicator functions for AMTS v6.

Reference: `bot/Pirate/TradingView 1m-15m Scalping Trend Indicators main.pdf`, pp. 18–25.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from backend.core.models import Candle


def compute_ema(values: list[float], length: int) -> list[float | None]:
    """TradingView-compatible `ta.ema`: SMA-seeded at index `length - 1`."""
    n = len(values)
    out: list[float | None] = [None] * n
    if n == 0 or length <= 0 or n < length:
        return out
    alpha = 2.0 / (length + 1.0)
    seed = sum(values[:length]) / length
    out[length - 1] = seed
    prev = seed
    for i in range(length, n):
        cur = alpha * values[i] + (1.0 - alpha) * prev
        out[i] = cur
        prev = cur
    return out


def compute_true_range(candles: list[Candle]) -> list[float]:
    """TradingView-compatible `ta.tr(true)`."""
    n = len(candles)
    if n == 0:
        return []
    tr = [candles[0].high - candles[0].low]
    for i in range(1, n):
        hi, lo, pc = candles[i].high, candles[i].low, candles[i - 1].close
        tr.append(max(hi - lo, abs(hi - pc), abs(lo - pc)))
    return tr


def compute_atr(candles: list[Candle], atr_len: int = 14) -> list[float | None]:
    """TradingView-compatible `ta.atr` using Wilder RMA seeded by SMA at `atr_len - 1`."""
    tr = compute_true_range(candles)
    n = len(tr)
    out: list[float | None] = [None] * n
    if n == 0 or atr_len <= 0 or n < atr_len:
        return out
    seed = sum(tr[:atr_len]) / atr_len
    out[atr_len - 1] = seed
    prev = seed
    for i in range(atr_len, n):
        cur = (prev * (atr_len - 1) + tr[i]) / atr_len
        out[i] = cur
        prev = cur
    return out


def compute_kama(
    closes: list[float],
    er_len: int = 20,
    fast_len: int = 2,
    slow_len: int = 30,
) -> tuple[list[float], list[float]]:
    """Exact match to Pine `f_kama(src, erLen, fastLen, slowLen)`."""
    n = len(closes)
    if n == 0:
        return [], []
    fast_sc = 2.0 / (fast_len + 1.0)
    slow_sc = 2.0 / (slow_len + 1.0)
    kama = [closes[0]] * n
    er_vals = [0.0] * n
    diffs = [0.0] + [abs(closes[i] - closes[i - 1]) for i in range(1, n)]
    prefix = [0.0] * (n + 1)
    for i in range(n):
        prefix[i + 1] = prefix[i] + diffs[i]

    for i in range(n):
        prev_src = closes[i - er_len] if i >= er_len else closes[i]
        change = abs(closes[i] - prev_src)
        start = max(0, i - er_len + 1)
        vol_sum = prefix[i + 1] - prefix[start]
        er = (change / vol_sum) if vol_sum > 0.0 else 0.0
        er_vals[i] = er
        sc = (er * (fast_sc - slow_sc) + slow_sc) ** 2
        kama[i] = closes[0] if i == 0 else kama[i - 1] + sc * (closes[i] - kama[i - 1])
    return kama, er_vals


def compute_ultimate_smoother(closes: list[float], length: int = 20) -> list[float]:
    """Exact match to Pine `f_ultimateSmoother(src, len)` (John Ehlers 2024)."""
    n = len(closes)
    if n == 0:
        return []
    a1 = math.exp(-1.414 * math.pi / length)
    b1 = 2.0 * a1 * math.cos(1.414 * math.pi / length)
    c2 = b1
    c3 = -a1 * a1
    c1 = (1.0 + c2 - c3) / 4.0
    us = [closes[0]] * n
    for i in range(n):
        if i < 4:
            us[i] = closes[i]
        else:
            us[i] = (
                (1.0 - c1) * closes[i]
                + (2.0 * c1 - c2) * closes[i - 1]
                - (c1 + c3) * closes[i - 2]
                + c2 * us[i - 1]
                + c3 * us[i - 2]
            )
    return us


def compute_super_smoother(closes: list[float], length: int = 20) -> list[float]:
    """Exact match to Pine `f_superSmoother(src, len)` (John Ehlers 2-pole)."""
    n = len(closes)
    if n == 0:
        return []
    a1 = math.exp(-1.414 * math.pi / length)
    b1 = 2.0 * a1 * math.cos(1.414 * math.pi / length)
    c2 = b1
    c3 = -a1 * a1
    c1 = 1.0 - c2 - c3
    ss = [closes[0]] * n
    for i in range(n):
        if i < 2:
            ss[i] = closes[i]
        else:
            ss[i] = c1 * (closes[i] + closes[i - 1]) * 0.5 + c2 * ss[i - 1] + c3 * ss[i - 2]
    return ss


def compute_chop(candles: list[Candle], tr: list[float], chop_len: int = 14) -> list[float]:
    """Exact match to Pine `f_chop(len)`."""
    n = len(candles)
    out = [50.0] * n
    if n == 0 or chop_len < 2:
        return out
    log_len = math.log10(chop_len)
    tr_prefix = [0.0] * (n + 1)
    for i in range(n):
        tr_prefix[i + 1] = tr_prefix[i] + tr[i]
    for i in range(chop_len - 1, n):
        start = i - chop_len + 1
        sum_tr = tr_prefix[i + 1] - tr_prefix[start]
        hh = max(candles[j].high for j in range(start, i + 1))
        ll = min(candles[j].low for j in range(start, i + 1))
        rng = hh - ll
        if rng > 0.0 and sum_tr > 0.0:
            out[i] = 100.0 * math.log10(sum_tr / rng) / log_len
        else:
            out[i] = 50.0
    return out


def compute_session_vwap(candles: list[Candle], tz_name: str = "UTC") -> list[float | None]:
    """TradingView `ta.vwap(hlc3)` anchored to calendar day in `tz_name` (volume=0 returns None)."""
    tz = ZoneInfo(tz_name)
    out: list[float | None] = []
    cum_pv = 0.0
    cum_v = 0.0
    current_day: tuple[int, int, int] | None = None
    for c in candles:
        dt = datetime.fromtimestamp(c.epoch, tz=UTC).astimezone(tz)
        day = (dt.year, dt.month, dt.day)
        if day != current_day:
            cum_pv = 0.0
            cum_v = 0.0
            current_day = day
        if c.volume > 0.0:
            hlc3 = (c.high + c.low + c.close) / 3.0
            cum_pv += hlc3 * c.volume
            cum_v += c.volume
        out.append((cum_pv / cum_v) if cum_v > 0.0 else None)
    return out


def compute_rvol(volumes: list[float], vol_len: int = 20) -> list[tuple[float, bool]]:
    """Compute `(rvol, has_vol)` matching Pine Layer 4 volume-less feed bypass."""
    n = len(volumes)
    out: list[tuple[float, bool]] = []
    prefix = [0.0] * (n + 1)
    for i in range(n):
        prefix[i + 1] = prefix[i] + volumes[i]
    for i in range(n):
        if i < vol_len - 1:
            out.append((1.0, False))
            continue
        start = i - vol_len + 1
        avg_vol = (prefix[i + 1] - prefix[start]) / vol_len
        vol = volumes[i]
        has_vol = vol > 0.0 and avg_vol > 0.0
        rvol = (vol / avg_vol) if has_vol else 1.0
        out.append((rvol, has_vol))
    return out


@dataclass(slots=True)
class TrailStep:
    raw_upper: float
    raw_lower: float
    final_upper: float
    final_lower: float
    trend_dir: int
    prev_trend_dir: int
    active_trail: float


def compute_ratcheting_trail(
    closes: list[float],
    baselines: list[float],
    atrs: list[float | None],
    atr_mult: float = 2.2,
) -> list[TrailStep | None]:
    """Exact match to Pine v6 ratcheting ATR trail state machine."""
    n = len(closes)
    out: list[TrailStep | None] = [None] * n
    final_upper: float | None = None
    final_lower: float | None = None
    trend_dir = 1

    for i in range(n):
        atr = atrs[i]
        if atr is None:
            continue
        base = baselines[i]
        raw_upper = base + atr_mult * atr
        raw_lower = base - atr_mult * atr

        if final_upper is None or final_lower is None:
            final_upper = raw_upper
            final_lower = raw_lower
            prev_trend = 1
        else:
            prev_trend = trend_dir
            prev_close = closes[i - 1]
            final_upper = raw_upper if (raw_upper < final_upper or prev_close > final_upper) else final_upper
            final_lower = raw_lower if (raw_lower > final_lower or prev_close < final_lower) else final_lower
            if trend_dir == 1 and closes[i] < final_lower:
                trend_dir = -1
            elif trend_dir == -1 and closes[i] > final_upper:
                trend_dir = 1

        active_trail = final_lower if trend_dir == 1 else final_upper
        out[i] = TrailStep(
            raw_upper=raw_upper,
            raw_lower=raw_lower,
            final_upper=final_upper,
            final_lower=final_lower,
            trend_dir=trend_dir,
            prev_trend_dir=prev_trend,
            active_trail=active_trail,
        )
    return out

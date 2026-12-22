"""Historical OHLCV data integrity auditor and cleaner."""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from typing import Any

from backend.core.models import Candle


@dataclass(slots=True)
class DataQualityReport:
    symbol: str
    timeframe_sec: int
    raw_count: int
    clean_count: int
    duplicate_count: int
    invalid_ohlc_count: int
    non_aligned_epochs: int
    intraday_gap_count: int
    max_gap_hours: float
    extreme_spike_count: int
    volume_nonzero_pct: float
    volume_available: bool
    span_days: float
    usable_for_optimization: bool
    issues: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "timeframe_sec": self.timeframe_sec,
            "raw_count": self.raw_count,
            "clean_count": self.clean_count,
            "duplicate_count": self.duplicate_count,
            "invalid_ohlc_count": self.invalid_ohlc_count,
            "non_aligned_epochs": self.non_aligned_epochs,
            "intraday_gap_count": self.intraday_gap_count,
            "max_gap_hours": round(self.max_gap_hours, 2),
            "extreme_spike_count": self.extreme_spike_count,
            "volume_nonzero_pct": round(self.volume_nonzero_pct, 2),
            "volume_available": self.volume_available,
            "span_days": round(self.span_days, 2),
            "usable_for_optimization": self.usable_for_optimization,
            "issues": self.issues,
        }


def clean_and_audit_candles(
    symbol: str,
    raw_rows: list[dict[str, Any]],
    timeframe_sec: int = 300,
    *,
    min_bars: int = 600,
) -> tuple[list[Candle], DataQualityReport]:
    """Validate, deduplicate, sort, and audit a raw candle series."""
    dedup: dict[int, Candle] = {}
    duplicates = 0
    invalid = 0
    non_aligned = 0

    for r in raw_rows:
        try:
            ep = int(r["epoch"])
            o = float(r["open"])
            h = float(r["high"])
            lo = float(r["low"])
            c = float(r["close"])
            v = float(r.get("volume", 0.0) or 0.0)
        except (KeyError, TypeError, ValueError):
            invalid += 1
            continue
        if not all(math.isfinite(x) for x in (o, h, lo, c, v)) or o <= 0 or h <= 0 or lo <= 0 or c <= 0:
            invalid += 1
            continue
        # Fix tiny rounding inversions if <= 1e-12; reject genuine OHLC corruption
        if h < lo - 1e-12 or h < max(o, c) - 1e-12 or lo > min(o, c) + 1e-12 or v < 0:
            invalid += 1
            continue
        if ep % timeframe_sec != 0:
            non_aligned += 1
        candle = Candle(
            epoch=ep,
            open=o,
            high=max(h, o, c),
            low=min(lo, o, c),
            close=c,
            volume=v,
            is_closed=True,
            timeframe_sec=timeframe_sec,
            feed_time=float(ep),
        )
        if ep in dedup:
            duplicates += 1
        dedup[ep] = candle

    ordered = [dedup[k] for k in sorted(dedup)]
    clean_n = len(ordered)
    issues: list[str] = []

    intraday_gaps = 0
    max_gap_sec = 0
    ranges: list[float] = []
    vol_nonzero = 0
    for idx, bar in enumerate(ordered):
        ranges.append(bar.high - bar.low)
        if bar.volume > 0:
            vol_nonzero += 1
        if idx > 0:
            dt = bar.epoch - ordered[idx - 1].epoch
            if dt > max_gap_sec:
                max_gap_sec = dt
            # Gaps larger than 2x TF and shorter than 36h weekend closure count as intraday gaps
            if timeframe_sec * 2 < dt < 36 * 3600:
                intraday_gaps += 1

    med_rng = statistics.median(ranges) if ranges else 0.0
    spikes = 0
    if med_rng > 0:
        thresh = med_rng * 5.0
        for idx in range(1, clean_n):
            if abs(ordered[idx].close - ordered[idx - 1].close) > thresh:
                spikes += 1

    vol_pct = (vol_nonzero / clean_n * 100.0) if clean_n else 0.0
    vol_avail = vol_pct >= 20.0
    span_days = ((ordered[-1].epoch - ordered[0].epoch) / 86400.0) if clean_n >= 2 else 0.0

    if not vol_avail:
        issues.append("volume_unavailable_bypass_active")
    if non_aligned > 0:
        issues.append(f"non_aligned_epochs:{non_aligned}")
    if intraday_gaps > 50:
        issues.append(f"frequent_intraday_gaps:{intraday_gaps}")
    if invalid > 0:
        issues.append(f"dropped_invalid_bars:{invalid}")
    if clean_n < min_bars:
        issues.append(f"insufficient_bars:{clean_n}<{min_bars}")

    report = DataQualityReport(
        symbol=symbol,
        timeframe_sec=timeframe_sec,
        raw_count=len(raw_rows),
        clean_count=clean_n,
        duplicate_count=duplicates,
        invalid_ohlc_count=invalid,
        non_aligned_epochs=non_aligned,
        intraday_gap_count=intraday_gaps,
        max_gap_hours=max_gap_sec / 3600.0,
        extreme_spike_count=spikes,
        volume_nonzero_pct=vol_pct,
        volume_available=vol_avail,
        span_days=span_days,
        usable_for_optimization=(clean_n >= min_bars),
        issues=issues,
    )
    return ordered, report

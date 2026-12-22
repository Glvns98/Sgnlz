"""Scheduled analytical & daily market recap reports computed from persisted SQLite data."""

from __future__ import annotations

import time
from collections import defaultdict
from typing import Any

from backend.analytics.metrics import compute_metrics_for_positions
from backend.storage.repository import SQLiteRepository


def build_daily_recap(
    repo: SQLiteRepository,
    *,
    lookback_hours: int = 24,
    system_status: str = "OPERATIONAL",
) -> dict[str, Any]:
    """Compute a factual recap strictly from persisted signals and closed positions."""
    cutoff = time.time() - (lookback_hours * 3600)
    signals = repo.list_signals(since_epoch=cutoff, limit=500)
    flip_count = sum(1 for s in signals if s.get("signal_type") == "FLIP")
    pb_count = sum(1 for s in signals if s.get("signal_type") == "PB")

    closed_all = repo.get_closed_positions(limit=1000)
    closed_window = [p for p in closed_all if (p.exit_time or p.entry_time) >= cutoff]
    metrics = compute_metrics_for_positions(closed_window)
    paper_closed = sum(1 for p in closed_window if not p.is_live_execution)
    live_closed = sum(1 for p in closed_window if p.is_live_execution)

    # Top market & best setup strictly from closed trades in window
    by_symbol: dict[str, float] = defaultdict(float)
    by_setup: dict[str, list[float]] = defaultdict(list)
    for p in closed_window:
        r = float(p.r_multiple or 0.0)
        by_symbol[p.symbol] += r
        by_setup[p.signal_type or "FLIP"].append(r)

    top_market = max(by_symbol.items(), key=lambda kv: kv[1])[0] if by_symbol else "NONE"
    best_setup = (
        max(by_setup.items(), key=lambda kv: sum(kv[1]) / max(1, len(kv[1])))[0]
        if by_setup
        else "N/A"
    )

    return {
        "lookback_hours": lookback_hours,
        "signals_count": len(signals),
        "flip_count": flip_count,
        "pb_count": pb_count,
        "closed_count": metrics["total_trades"],
        "paper_closed": paper_closed,
        "live_closed": live_closed,
        "win_rate": metrics["win_rate"],
        "net_r": metrics["total_r"],
        "profit_factor": metrics["profit_factor"],
        "average_r": metrics["average_r"],
        "max_drawdown_r": metrics["max_drawdown_r"],
        "top_market": top_market,
        "best_setup": best_setup,
        "system_status": system_status,
    }

"""Portfolio performance analytics strictly computed from persisted database records."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from backend.core.models import Position
from backend.storage.repository import SQLiteRepository


def compute_metrics_for_positions(positions: list[Position]) -> dict[str, Any]:
    """Compute complete quantitative metrics over a set of closed positions."""
    ordered = sorted(positions, key=lambda p: (p.exit_time or p.entry_time))
    total = len(ordered)
    if total == 0:
        return {
            "total_trades": 0,
            "wins": 0,
            "losses": 0,
            "breakevens": 0,
            "win_rate": 0.0,
            "profit_factor": 0.0,
            "average_r": 0.0,
            "expectancy_r": 0.0,
            "total_r": 0.0,
            "total_pnl_usd": 0.0,
            "max_drawdown_r": 0.0,
            "max_drawdown_usd": 0.0,
            "recovery_factor": 0.0,
            "max_consecutive_wins": 0,
            "max_consecutive_losses": 0,
            "current_streak": 0,
            "avg_holding_sec": 0.0,
            "avg_mfe_r": 0.0,
            "avg_mae_r": 0.0,
            "best_r": 0.0,
            "worst_r": 0.0,
        }

    r_vals = [float(p.r_multiple or 0.0) for p in ordered]
    usd_vals = [float(p.realized_pnl_usd or 0.0) for p in ordered]
    wins = [r for r in r_vals if r > 0.01]
    losses = [r for r in r_vals if r < -0.01]
    bes = total - len(wins) - len(losses)

    gross_win_r = sum(wins)
    gross_loss_r = abs(sum(losses))
    pf = (gross_win_r / gross_loss_r) if gross_loss_r > 0 else (99.9 if gross_win_r > 0 else 0.0)
    win_rate = len(wins) / total
    avg_win_r = (gross_win_r / len(wins)) if wins else 0.0
    avg_loss_r = (gross_loss_r / len(losses)) if losses else 0.0
    expectancy_r = (win_rate * avg_win_r) - ((len(losses) / total) * avg_loss_r)

    # Drawdown in R and USD
    cum_r = 0.0
    peak_r = 0.0
    max_dd_r = 0.0
    cum_usd = 0.0
    peak_usd = 0.0
    max_dd_usd = 0.0
    cur_w = cur_l = max_w = max_l = 0
    for r, u in zip(r_vals, usd_vals, strict=True):
        cum_r += r
        peak_r = max(peak_r, cum_r)
        max_dd_r = max(max_dd_r, peak_r - cum_r)
        cum_usd += u
        peak_usd = max(peak_usd, cum_usd)
        max_dd_usd = max(max_dd_usd, peak_usd - cum_usd)
        if r > 0.01:
            cur_w += 1
            cur_l = 0
            max_w = max(max_w, cur_w)
        elif r < -0.01:
            cur_l += 1
            cur_w = 0
            max_l = max(max_l, cur_l)
        else:
            cur_w = cur_l = 0

    streak = cur_w if cur_w > 0 else (-cur_l if cur_l > 0 else 0)
    recovery_factor = (cum_r / max_dd_r) if max_dd_r > 0 else (99.9 if cum_r > 0 else 0.0)
    avg_hold = sum(p.duration_seconds() for p in ordered) / total
    avg_mfe = sum(float(p.mfe_r or 0.0) for p in ordered) / total
    avg_mae = sum(float(p.mae_r or 0.0) for p in ordered) / total

    return {
        "total_trades": total,
        "wins": len(wins),
        "losses": len(losses),
        "breakevens": bes,
        "win_rate": round(win_rate * 100.0, 2),
        "profit_factor": round(pf, 2),
        "average_r": round(sum(r_vals) / total, 3),
        "expectancy_r": round(expectancy_r, 3),
        "total_r": round(cum_r, 3),
        "total_pnl_usd": round(cum_usd, 2),
        "max_drawdown_r": round(max_dd_r, 3),
        "max_drawdown_usd": round(max_dd_usd, 2),
        "recovery_factor": round(recovery_factor, 2),
        "max_consecutive_wins": max_w,
        "max_consecutive_losses": max_l,
        "current_streak": streak,
        "avg_holding_sec": round(avg_hold, 1),
        "avg_mfe_r": round(avg_mfe, 3),
        "avg_mae_r": round(avg_mae, 3),
        "best_r": round(max(r_vals), 3),
        "worst_r": round(min(r_vals), 3),
    }


def _session_bucket(epoch: float) -> str:
    hr = datetime.fromtimestamp(epoch, tz=UTC).hour
    if 0 <= hr < 7:
        return "ASIAN (00-07 UTC)"
    if 7 <= hr < 12:
        return "LONDON (07-12 UTC)"
    if 12 <= hr < 17:
        return "LON/NY OVERLAP (12-17 UTC)"
    return "NY / LATE (17-24 UTC)"


def build_analytics_summary(repo: SQLiteRepository, execution_mode: str | None = None) -> dict[str, Any]:
    closed_all = repo.get_closed_positions(limit=1000, execution_mode=execution_mode)
    paper_closed = [p for p in closed_all if not p.is_live_execution]
    live_closed = [p for p in closed_all if p.is_live_execution]
    open_positions = repo.get_open_positions()
    signals = repo.list_signals(limit=500)

    flip_signals = sum(1 for s in signals if s.get("signal_type") == "FLIP")
    pb_signals = sum(1 for s in signals if s.get("signal_type") == "PB")
    confirmed_signals = sum(
        1 for s in signals if s.get("state") in ("VALIDATED", "PUBLISHED", "ACTIVE", "CLOSED")
    )

    return {
        "combined": compute_metrics_for_positions(closed_all),
        "paper": compute_metrics_for_positions(paper_closed),
        "live": compute_metrics_for_positions(live_closed),
        "open_count": len(open_positions),
        "signals": {
            "total": len(signals),
            "confirmed": confirmed_signals,
            "flip": flip_signals,
            "pb": pb_signals,
        },
        "disclaimer": (
            "Simulated/paper metrics are strictly separated from live executed orders. "
            "Historical performance does not guarantee future results."
        ),
    }


def build_equity_curve(repo: SQLiteRepository, execution_mode: str | None = None) -> dict[str, Any]:
    closed = sorted(
        repo.get_closed_positions(limit=1000, execution_mode=execution_mode),
        key=lambda p: (p.exit_time or p.entry_time),
    )
    points: list[dict[str, Any]] = []
    cum_r = 0.0
    cum_usd = 0.0
    peak_r = 0.0
    hist: dict[str, int] = defaultdict(int)
    for idx, p in enumerate(closed, start=1):
        r = float(p.r_multiple or 0.0)
        u = float(p.realized_pnl_usd or 0.0)
        cum_r += r
        cum_usd += u
        peak_r = max(peak_r, cum_r)
        points.append(
            {
                "trade_num": idx,
                "position_id": p.position_id,
                "symbol": p.symbol,
                "timestamp": p.exit_time or p.entry_time,
                "r": round(r, 3),
                "cum_r": round(cum_r, 3),
                "drawdown_r": round(peak_r - cum_r, 3),
                "cum_usd": round(cum_usd, 2),
                "is_live": p.is_live_execution,
            }
        )
        # Histogram bucket
        if r <= -2.0:
            hist["<=-2R"] += 1
        elif r <= -1.0:
            hist["-2R to -1R"] += 1
        elif r < 0.0:
            hist["-1R to 0R"] += 1
        elif r < 1.0:
            hist["0R to +1R"] += 1
        elif r < 2.0:
            hist["+1R to +2R"] += 1
        else:
            hist[">=+2R"] += 1

    bucket_order = ["<=-2R", "-2R to -1R", "-1R to 0R", "0R to +1R", "+1R to +2R", ">=+2R"]
    distribution = [{"bucket": b, "count": hist.get(b, 0)} for b in bucket_order]
    return {"points": points, "distribution": distribution}


def build_breakdowns(repo: SQLiteRepository, execution_mode: str | None = None) -> dict[str, Any]:
    closed = repo.get_closed_positions(limit=1000, execution_mode=execution_mode)

    def _group(key_fn) -> list[dict[str, Any]]:
        buckets: dict[str, list[Position]] = defaultdict(list)
        for p in closed:
            buckets[key_fn(p)].append(p)
        rows = []
        for label, items in buckets.items():
            m = compute_metrics_for_positions(items)
            rows.append({"label": label, **m})
        rows.sort(key=lambda r: (r["total_r"], r["total_trades"]), reverse=True)
        return rows

    return {
        "by_instrument": _group(lambda p: p.symbol),
        "by_category": _group(lambda p: p.market_category or "other"),
        "by_signal_type": _group(lambda p: p.signal_type or "FLIP"),
        "by_preset": _group(lambda p: p.preset_id or "default"),
        "by_session": _group(lambda p: _session_bucket(p.entry_time)),
    }

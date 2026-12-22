"""Tests for cost-aware causal backtester, walk-forward validation, and analytics separation."""

from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

import pytest

from backend.analytics.backtester import run_backtest, run_walk_forward
from backend.analytics.metrics import (
    build_analytics_summary,
    build_breakdowns,
    build_equity_curve,
)
from backend.config.presets import PresetRegistry
from backend.core.enums import Direction, ExecutionMode, PositionStatus
from backend.core.models import Candle, Position
from backend.storage.repository import SQLiteRepository


def _trend_candles(n: int = 260, start: int = 1704067200) -> list[Candle]:
    out: list[Candle] = []
    px = 1000.0
    for i in range(n):
        wave = 1.8 if (i // 45) % 2 == 0 else -1.8
        delta = wave + 0.3 * math.sin(i * 0.5)
        o = px
        c = px + delta
        out.append(
            Candle(
                epoch=start + i * 300,
                open=o,
                high=max(o, c) + 0.9,
                low=min(o, c) - 0.9,
                close=c,
                volume=100.0,
                is_closed=True,
                timeframe_sec=300,
            )
        )
        px = c
    return out


def test_friction_reduces_net_return_and_no_lookahead_in_backtest() -> None:
    preset = PresetRegistry().get("default")
    preset.use_htf = False
    preset.use_chop = False
    preset.use_rvol = False
    preset.use_vwap = False
    candles = _trend_candles(220)

    zero_cost = run_backtest("SIM", preset, candles, spread_bps=0.0, commission_bps=0.0, slippage_bps=0.0)
    with_cost = run_backtest("SIM", preset, candles, spread_bps=3.0, commission_bps=2.0, slippage_bps=1.0)
    assert zero_cost.total_trades >= 1
    assert with_cost.total_trades == zero_cost.total_trades
    assert with_cost.total_net_r < zero_cost.total_net_r
    assert all(t.cost_r > 0.0 for t in with_cost.trades)

    # Mutate future candles strictly after bar 140 -> earlier trades must remain identical
    truncated = run_backtest("SIM", preset, candles[:140], spread_bps=1.0, commission_bps=0.0, slippage_bps=0.0)
    mutated = list(candles[:140]) + [
        Candle(epoch=c.epoch, open=c.open + 500, high=c.high + 520, low=c.low + 480, close=c.close + 500, volume=100)
        for c in candles[140:]
    ]
    after = run_backtest("SIM", preset, mutated, spread_bps=1.0, commission_bps=0.0, slippage_bps=0.0)
    cutoff_epoch = candles[139].epoch
    early_trunc = [t for t in truncated.trades if t.exit_epoch < cutoff_epoch]
    early_after = [t for t in after.trades if t.exit_epoch < cutoff_epoch]
    assert len(early_trunc) == len(early_after)
    for a, b in zip(early_trunc, early_after, strict=True):
        assert a.entry_epoch == b.entry_epoch
        assert a.exit_epoch == b.exit_epoch
        assert a.net_r == pytest.approx(b.net_r)


def test_conservative_sl_before_tp_intrabar_ordering() -> None:
    preset = PresetRegistry().get("default")
    preset.use_htf = False
    preset.use_chop = False
    preset.use_rvol = False
    preset.use_vwap = False
    preset.atr_mult = 2.0

    # Warm up uptrend then inject a signal bar, followed by a giant bar hitting BOTH SL and TP
    candles = _trend_candles(60)
    base_rep = run_backtest("SIM", preset, candles, hard_take_profit=True, spread_bps=0.0, commission_bps=0.0, slippage_bps=0.0)
    if base_rep.trades:
        first_entry = base_rep.trades[0]
        # Build modified series where the bar right after entry spans both SL and TP
        idx = next(i for i, c in enumerate(candles) if c.epoch == first_entry.entry_epoch)
        alt = list(candles[: idx + 1])
        next_ep = candles[idx].epoch + 300
        alt.append(
            Candle(
                epoch=next_ep,
                open=first_entry.entry_price,
                high=first_entry.entry_price + first_entry.risk_distance * 5.0,
                low=first_entry.entry_price - first_entry.risk_distance * 5.0,
                close=first_entry.entry_price,
                volume=100.0,
            )
        )
        rep = run_backtest("SIM", preset, alt, hard_take_profit=True, spread_bps=0.0, commission_bps=0.0, slippage_bps=0.0)
        assert rep.trades[0].exit_reason == "STOP_LOSS"
        assert rep.trades[0].gross_r == pytest.approx(-1.0)


def test_walk_forward_and_analytics_paper_vs_live_separation(tmp_path: Path) -> None:
    preset = PresetRegistry().get("default")
    preset.use_htf = False
    preset.use_chop = False
    preset.use_rvol = False
    preset.use_vwap = False
    candles = _trend_candles(280)

    wf = run_walk_forward("SIM", preset, candles, is_ratio=0.75, folds=3)
    assert "wfe_pct" in wf
    assert len(wf["parameter_stability"]) == 3
    assert len(wf["folds"]) >= 1

    # Verify CLI smoke test
    ohlc_file = tmp_path / "ohlc.json"
    ohlc_file.write_text(
        json.dumps([{"epoch": c.epoch, "open": c.open, "high": c.high, "low": c.low, "close": c.close, "volume": c.volume} for c in candles]),
        encoding="utf-8",
    )
    proc = subprocess.run(
        [sys.executable, "scripts/run_backtest.py", "--symbol", "SIM", "--file", str(ohlc_file), "--walk-forward"],
        capture_output=True,
        text=True,
        check=True,
    )
    parsed = json.loads(proc.stdout)
    assert "backtest" in parsed and "walk_forward" in parsed

    # Analytics strictly separates paper vs live
    repo = SQLiteRepository(str(tmp_path / "an.db"), backup_dir=str(tmp_path / "bkp"))
    p_paper = Position(
        position_id="p_paper", symbol="R_75", display_name="Vol 75", direction=Direction.BUY,
        entry_price=100.0, entry_time=1700000000.0, exit_price=106.0, exit_time=1700003600.0,
        stake_usd=10.0, atr_at_entry=2.0, initial_stop_price=97.0, current_stop_price=97.0,
        ref_target_price=106.0, active_trail_price=97.0, signal_reason="FLIP",
        status=PositionStatus.CLOSED, execution_mode=ExecutionMode.SIGNAL_AND_PAPER, is_live_execution=False,
        r_multiple=2.0, realized_pnl_usd=60.0, market_category="volatility_indices", signal_type="FLIP",
    )
    p_live = Position(
        position_id="p_live", symbol="frxXAUUSD", display_name="Gold/USD", direction=Direction.SELL,
        entry_price=2000.0, entry_time=1700004000.0, exit_price=2003.0, exit_time=1700007600.0,
        stake_usd=10.0, atr_at_entry=2.0, initial_stop_price=2003.0, current_stop_price=2003.0,
        ref_target_price=1994.0, active_trail_price=2003.0, signal_reason="PB",
        status=PositionStatus.CLOSED, execution_mode=ExecutionMode.DERIV_MULTIPLIER_LIVE, is_live_execution=True,
        r_multiple=-1.0, realized_pnl_usd=-15.0, market_category="metals", signal_type="PB",
    )
    repo.persist_position_and_event(p_paper)
    repo.persist_position_and_event(p_live)

    summary = build_analytics_summary(repo)
    assert summary["combined"]["total_trades"] == 2
    assert summary["paper"]["total_trades"] == 1
    assert summary["paper"]["win_rate"] == 100.0
    assert summary["live"]["total_trades"] == 1
    assert summary["live"]["win_rate"] == 0.0

    eq = build_equity_curve(repo)
    assert len(eq["points"]) == 2
    assert eq["points"][-1]["cum_r"] == pytest.approx(1.0)

    bd = build_breakdowns(repo)
    assert len(bd["by_instrument"]) == 2
    assert len(bd["by_signal_type"]) == 2

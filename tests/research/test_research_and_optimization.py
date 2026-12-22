"""Comprehensive tests for research data cleaning, simulator realism, WFO isolation & SymbolConfigManager."""

from __future__ import annotations

import copy
import math
from pathlib import Path

from backend.config.presets import PresetRegistry
from backend.config.symbol_configs import SymbolConfigManager
from backend.core.enums import EntryMode, ExitMode, TrailingMode, ValidationStatus
from backend.core.models import Candle
from backend.research.data_integrity import clean_and_audit_candles
from backend.research.optimizer import optimize_symbol
from backend.research.profiler import profile_symbol
from backend.research.simulator import simulate_on_snapshots, simulate_symbol
from backend.strategy.amts_v6.engine import AMTSv6Engine


def _make_trending_candles(n: int = 900, start_epoch: int = 1760000000) -> list[Candle]:
    bars: list[Candle] = []
    px = 100.0
    for i in range(n):
        wave = math.sin(i / 28.0) * 0.45 + math.cos(i / 11.0) * 0.25
        drift = 0.08 if (i // 180) % 2 == 0 else -0.07
        o = px
        c = max(10.0, px + drift + wave * 0.35)
        h = max(o, c) + 0.25 + abs(math.sin(i * 0.7)) * 0.2
        lo = min(o, c) - 0.25 - abs(math.cos(i * 0.5)) * 0.2
        bars.append(Candle(epoch=start_epoch + i * 300, open=o, high=h, low=lo, close=c, volume=0.0, timeframe_sec=300))
        px = c
    return bars


def test_data_integrity_cleans_duplicates_invalid_and_detects_volumeless() -> None:
    raw = [
        {"epoch": 1760000300, "open": 100, "high": 101, "low": 99, "close": 100.5, "volume": 0},
        {"epoch": 1760000300, "open": 100, "high": 102, "low": 99, "close": 101.0, "volume": 0},  # dup
        {"epoch": 1760000600, "open": 100, "high": 98, "low": 99, "close": 100.0, "volume": 0},   # invalid OHLC
        {"epoch": 1760000900, "open": 101, "high": 102, "low": 100, "close": 101.5, "volume": 0}, # valid
    ]
    bars, rep = clean_and_audit_candles("TEST", raw, timeframe_sec=300, min_bars=2)
    assert len(bars) == 2
    assert rep.duplicate_count == 1
    assert rep.invalid_ohlc_count == 1
    assert rep.volume_available is False
    assert "volume_unavailable_bypass_active" in rep.issues
    assert rep.usable_for_optimization is True


def test_simulator_weighted_partial_profit_and_trailing_modes() -> None:
    candles = _make_trending_candles(700)
    base = PresetRegistry(profile_dir=None).get("default")

    for tmode in (
        TrailingMode.STATIC_MILESTONE,
        TrailingMode.ATR_CHANDELIER,
        TrailingMode.AMTS_TRAIL,
        TrailingMode.BASELINE_TRAIL,
        TrailingMode.SWING_TRAIL,
    ):
        p = copy.deepcopy(base)
        p.trailing_mode = tmode
        p.partial_r = 1.5
        p.partial_pct = 50.0
        p.breakeven_r = 1.0
        p.exit_mode = ExitMode.HYBRID_CAP
        p.rr_target = 2.5
        rep = simulate_symbol("TEST", p, candles)
        assert rep.bars_evaluated == len(candles)
        # Verify partial-exit math consistency on any trade hitting partial
        for tr in rep.trades:
            if tr.reached_partial:
                assert tr.banked_r != 0.0 or p.spread_bps > 0


def test_simulator_entry_modes_zero_lookahead_and_retention() -> None:
    candles = _make_trending_candles(700)
    base = PresetRegistry(profile_dir=None).get("default")
    snaps = AMTSv6Engine.evaluate_series("TEST", base, candles)

    imm = simulate_on_snapshots("TEST", base, candles, snaps)
    for em in (EntryMode.PULLBACK_OR_MARKET, EntryMode.PULLBACK_LIMIT_ONLY, EntryMode.BASELINE_PROXIMITY_LIMIT):
        p = copy.deepcopy(base)
        p.entry_mode = em
        p.entry_offset_atr = 0.25
        p.entry_max_wait_bars = 2
        rep = simulate_on_snapshots("TEST", p, candles, snaps)
        assert rep.signal_count == imm.signal_count
        assert rep.executed_count + rep.missed_signals <= rep.signal_count + 5
        assert 0.0 <= rep.opportunity_retention <= 1.0
        for tr in rep.trades:
            # Causal invariant: entry cannot precede signal bar!
            assert tr.entry_epoch >= tr.signal_epoch


def test_walk_forward_oos_strict_isolation() -> None:
    candles_a = _make_trending_candles(900)
    candles_b = copy.deepcopy(candles_a)
    # Wildly mutate ONLY the held-out final 25% OOS bars!
    oos_start = int(len(candles_b) * 0.75)
    for i in range(oos_start, len(candles_b)):
        candles_b[i] = Candle(
            epoch=candles_b[i].epoch,
            open=candles_b[i].open * 1.5,
            high=candles_b[i].high * 1.6,
            low=candles_b[i].low * 1.4,
            close=candles_b[i].close * 1.55,
            volume=0.0,
            timeframe_sec=300,
        )
    base = PresetRegistry(profile_dir=None).get("default")
    res_a = optimize_symbol("TEST", base, candles_a, profile=profile_symbol("TEST", "other", candles_a), run_indicator_stage=False)
    res_b = optimize_symbol("TEST", base, candles_b, profile=profile_symbol("TEST", "other", candles_b), run_indicator_stage=False)
    # Selected candidate MUST be 100% identical because OOS is never inspected during selection!
    assert res_a["best_preset"] == res_b["best_preset"]


def test_symbol_config_manager_validation_checksum_and_rollback(tmp_path: Path) -> None:
    mgr = SymbolConfigManager(tmp_path)
    base = PresetRegistry(profile_dir=None).get("default")

    confirmed = copy.deepcopy(base)
    confirmed.preset_id = "metals_xauusd"
    confirmed.entry_mode = EntryMode.PULLBACK_OR_MARKET
    confirmed.entry_offset_atr = 0.25
    confirmed.validation_status = ValidationStatus.CONFIRMED
    confirmed.config_version = "validated_v2"

    unverified = copy.deepcopy(base)
    unverified.validation_status = ValidationStatus.PROMISING_UNVERIFIED

    mgr.save_snapshot("validated_v2", {"FRXXAUUSD": confirmed, "1HZ75V": unverified})
    ok, _msg = mgr.activate_version("validated_v2")
    assert ok is True

    loaded = mgr.load_active()
    assert "FRXXAUUSD" in loaded
    assert "1HZ75V" not in loaded  # non-CONFIRMED override strictly refused!
    assert any("1HZ75V" in e for e in mgr.load_errors)

    # Corrupt checksum must fall back safely to baseline_v1
    snap_path = tmp_path / "validated_v2.json"
    snap_path.write_text(snap_path.read_text().replace("0.25", "0.35"), encoding="utf-8")
    loaded_corrupt = mgr.load_active()
    assert loaded_corrupt == {}
    assert mgr.active_version == "baseline_v1"

    # Rollback restores baseline_v1 cleanly
    ok_rb, _ = mgr.rollback()
    assert ok_rb is True
    assert mgr.active_version == "baseline_v1"


def test_v3_simulator_2step_stagnation_steptrail_and_risk_free_stacking() -> None:
    from backend.research.gross_optimizer import optimize_symbol_gross

    candles = _make_trending_candles(900)
    p = PresetRegistry(profile_dir=None).get("default")
    p.step1_trigger_r = 0.45
    p.step1_stop_r = -0.50
    p.breakeven_r = 0.85
    p.breakeven_offset_r = 0.05
    p.stagnation_bars = 18
    p.stagnation_min_mfe_r = 0.30
    p.trailing_mode = TrailingMode.STEP_TRAIL
    p.trail_activation_r = 1.0
    p.exit_mode = ExitMode.TRAIL_AND_OPPOSITE
    p.rr_target = 4.0
    p.max_stack = 3
    p.stack_trail_mode = "UNIFIED"
    p.flip_mgmt_override = {"breakeven_r": 0.50, "breakeven_offset_r": 0.05, "step1_trigger_r": 0.0}

    rep = simulate_symbol("TEST", p, candles, spread_bps=0.0, commission_bps=0.0, slippage_bps=0.0)
    assert rep.max_concurrent_risk_r <= 1.01
    assert rep.executed_count > 0
    assert 0.0 <= rep.win_be_rate_pct <= 100.0
    assert 0.0 <= rep.full_sl_rate_pct <= 100.0

    # Strict OOS isolation in gross_optimizer
    candles_b = copy.deepcopy(candles)
    oos_start = int(len(candles_b) * 0.75)
    for i in range(oos_start, len(candles_b)):
        candles_b[i] = Candle(
            epoch=candles_b[i].epoch,
            open=candles_b[i].open * 1.4,
            high=candles_b[i].high * 1.5,
            low=candles_b[i].low * 1.3,
            close=candles_b[i].close * 1.45,
            volume=0.0,
            timeframe_sec=300,
        )
    base = PresetRegistry(profile_dir=None).get("default")
    ra = optimize_symbol_gross("TEST", "volatility_indices", base, candles)
    rb = optimize_symbol_gross("TEST", "volatility_indices", base, candles_b)
    assert ra["single_preset"] == rb["single_preset"]
    assert ra["stacked_preset"] == rb["stacked_preset"]

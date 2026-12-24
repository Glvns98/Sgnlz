"""Tests for ATR-aware multiplier sizing, commission caps, fallback loss clamp, and MTF Forex/Metals."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from backend.config.presets import PresetRegistry
from backend.config.settings import DerivSettings, ExecutionSettings
from backend.core.enums import (
    Direction,
    ExecutionMode,
    ExitReason,
    MarketCategory,
    PositionStatus,
    SignalType,
    TradingMode,
    ValidationStatus,
)
from backend.core.models import (
    Candle,
    IndicatorSnapshot,
    InstrumentMeta,
    Position,
)
from backend.execution.multiplier_executor import DerivMultiplierExecutor
from backend.market_data.deriv_pool import DerivMarketDataPool
from backend.market_data.multiplier_specs import MultiplierSpecStore, SymbolMultiplierSpec
from backend.positions.manager import PositionManager
from backend.research.slippage_wfo import optimize_forex_metals_mtf
from backend.signals.engine import SignalEngine
from backend.storage.repository import SQLiteRepository


def _mk_sig_parts(sym: str, cat: MarketCategory, entry: float, atr: float, stop_atr_mult: float = 1.5):
    meta = InstrumentMeta(
        symbol=sym,
        display_name=sym,
        category=cat,
        category_label=cat.value,
        channel_slug=cat.value,
        pip_size=0.0001 if entry < 10 else 0.01,
        pip_decimals=4 if entry < 10 else 2,
        preset_id=sym,
    )
    risk = stop_atr_mult * atr
    snap = IndicatorSnapshot(
        epoch=1704067200,
        bar_index=60,
        open=entry,
        high=entry + atr * 0.5,
        low=entry - atr * 0.5,
        close=entry,
        volume=0.0,
        baseline=entry - atr * 0.2,
        atr=atr,
        raw_upper=entry + atr * 2.0,
        raw_lower=entry - atr * 2.0,
        final_upper=entry + atr * 2.0,
        final_lower=entry - atr * 2.0,
        active_trail=entry - atr * 2.0,
        trend_dir=1,
        prev_trend_dir=-1,
        er=0.5,
        chop=35.0,
        is_trending=True,
        in_session=True,
        htf_close=entry + atr,
        htf_ema=entry - atr,
        htf_ema_prev=entry - atr * 1.1,
        htf_bias="BULL",
        htf_bull=True,
        htf_bear=False,
        vwap=None,
        vwap_bull=True,
        vwap_bear=True,
        rvol=1.0,
        has_vol=False,
        vol_pass=True,
        ref_stop_dist=risk,
        ref_tgt_dist=risk * 2.5,
        signal_direction=Direction.BUY,
        signal_type=SignalType.PB,
        signal_reason="Test",
        ready=True,
    )
    return meta, snap


@pytest.mark.asyncio
async def test_atr_aware_multiplier_step_down_and_commission_cap(tmp_path: Path) -> None:
    repo = SQLiteRepository(str(tmp_path / "atr_mult.db"), backup_dir=str(tmp_path / "bkp"))
    presets = PresetRegistry(profile_dir=None)

    def _reg_sym(sym: str, base_id: str, comm_bps: float, stake_cap: bool = False) -> None:
        p = presets.get(base_id)
        p.preset_id = sym.upper()
        p.promotion_tier = "TIER_A"
        p.validation_status = ValidationStatus.CONFIRMED
        p.config_version = "validated_v4_net"
        p.commission_bps = comm_bps
        p.stake_capped_sl = stake_cap
        p.position_sizing_weight = 1.0
        p.partial_pct = 0.0
        p.partial_r = 0.0
        presets.upsert(p)

    _reg_sym("stpRNG2", "volatility_indices", comm_bps=0.12)
    _reg_sym("1HZ90V", "volatility_indices", comm_bps=2.30)
    _reg_sym("cryETHUSD", "volatility_indices", comm_bps=3.45)
    _reg_sym("frxXAGUSD", "metals_xauusd", comm_bps=4.88)
    _reg_sym("frxEURUSD", "forex_majors", comm_bps=1.20)
    _reg_sym("RB100", "range_break", comm_bps=0.05, stake_cap=True)

    specs = MultiplierSpecStore()
    specs.specs = {
        "stpRNG2": SymbolMultiplierSpec(symbol="stpRNG2", multipliers_supported=True, available_multipliers=[400, 1000, 2000, 3000, 4000], selected_mid_multiplier=2000, min_stake=1.0, max_stake=1000.0),
        "1HZ90V": SymbolMultiplierSpec(symbol="1HZ90V", multipliers_supported=True, available_multipliers=[45, 100, 200, 300, 450], selected_mid_multiplier=200, min_stake=1.0, max_stake=1000.0),
        "cryETHUSD": SymbolMultiplierSpec(symbol="cryETHUSD", multipliers_supported=True, available_multipliers=[100, 200, 300, 500, 800], selected_mid_multiplier=300, min_stake=1.0, max_stake=2000.0),
        "frxXAGUSD": SymbolMultiplierSpec(symbol="frxXAGUSD", multipliers_supported=True, available_multipliers=[100, 200, 300, 500, 800], selected_mid_multiplier=300, min_stake=1.0, max_stake=2000.0),
        "frxEURUSD": SymbolMultiplierSpec(symbol="frxEURUSD", multipliers_supported=True, available_multipliers=[100, 200, 300, 500, 800], selected_mid_multiplier=300, min_stake=1.0, max_stake=2000.0),
        "RB100": SymbolMultiplierSpec(symbol="RB100", multipliers_supported=True, available_multipliers=[20, 40, 60, 80, 100], selected_mid_multiplier=60, min_stake=1.0, max_stake=1000.0),
    }
    specs._rebuild_index()

    ex = DerivMultiplierExecutor(
        DerivSettings(api_token="pat_dummy12345", app_id="12345", account_type="demo"),
        ExecutionSettings(trading_mode=TradingMode.DEMO, base_stake_usd=10.0),
        multiplier_specs=specs,
    )
    # Seed live cached commission rate for cryETHUSD x300 (20.6%) -> extrapolates x100 = 6.9%
    ex._commission_rate_cache[("cryETHUSD", 300)] = 0.206

    pm = PositionManager(
        repo,
        presets,
        ExecutionSettings(trading_mode=TradingMode.DEMO, trade_only_confirmed_v3=True, base_stake_usd=10.0),
        multiplier_specs=specs,
        live_executor=ex,
    )
    sig_eng = SignalEngine(repo, presets)

    async def _plan_for(sym: str, cat: MarketCategory, entry: float, stop_frac: float, epoch: int = 1704067200):
        meta, snap = _mk_sig_parts(sym, cat, entry, atr=(entry * stop_frac) / 1.5, stop_atr_mult=1.5)
        snap.epoch = epoch
        sig = await sig_eng.evaluate_snapshot(meta, Candle(epoch=epoch, open=entry, high=entry * 1.001, low=entry * 0.999, close=entry, is_closed=True), snap)
        assert sig is not None
        ok, plan = await pm._evaluate_live_plan(sig, presets.resolve(sym), presets.resolve(sym).mgmt_for_signal("PB"))
        assert ok is True
        return plan["multiplier"]

    # stpRNG2 0.133% SL -> x2000 would wipe at -0.37R -> steps down to x400 (53% + 1% = 54% <= 85%)
    assert await _plan_for("stpRNG2", MarketCategory.VOLATILITY_INDICES, 11811.0, 0.00133) == 400
    # 1HZ90V 1.44% SL -> x200 wipes at -0.36R -> steps down to x45 (lowest safe)
    assert await _plan_for("1HZ90V", MarketCategory.VOLATILITY_INDICES, 23875.0, 0.0144) == 45
    # cryETHUSD 0.343% SL + live comm 20.6% at x300 -> steps down to x100 (comm 6.9% <= 12%, risk 41.2% <= 85%)
    assert await _plan_for("cryETHUSD", MarketCategory.VOLATILITY_INDICES, 1569.0, 0.00343) == 100
    # frxXAGUSD 4.88 bps/s -> x300 comm 29.3% -> steps down to x100 (9.8% <= 12%)
    assert await _plan_for("frxXAGUSD", MarketCategory.METALS, 42.6, 0.002) == 100
    # frxEURUSD tight 0.25% SL stays at x300 (risk 75% + 7.2% = 82.2% <= 85%, comm 7.2% <= 12%)
    assert await _plan_for("frxEURUSD", MarketCategory.FOREX_MAJORS, 1.0700, 0.0025, epoch=1704067200) == 300
    # frxEURUSD wider 0.38% SL steps down to x200 (76% + 4.8% = 80.8% <= 85%)
    assert await _plan_for("frxEURUSD", MarketCategory.FOREX_MAJORS, 1.0700, 0.0038, epoch=1704067500) == 200
    # RB100 (stake_capped_sl=True) preserves spike-cap bump-up logic (needed=66.7 -> x80)
    assert await _plan_for("RB100", MarketCategory.VOLATILITY_INDICES, 100.0, 0.015) == 80


@pytest.mark.asyncio
async def test_live_fallback_loss_clamped_at_negative_stake(tmp_path: Path) -> None:
    repo = SQLiteRepository(str(tmp_path / "clamp.db"), backup_dir=str(tmp_path / "bkp"))
    presets = PresetRegistry(profile_dir=None)
    pm = PositionManager(repo, presets, ExecutionSettings(trading_mode=TradingMode.DEMO, base_stake_usd=15.0))
    pos = Position(
        position_id="p-clamp",
        symbol="1HZ90V",
        display_name="Vol 90",
        direction=Direction.BUY,
        entry_price=24000.0,
        entry_time=1704067200.0,
        stake_usd=15.0,
        multiplier=200,
        atr_at_entry=100.0,
        initial_stop_price=23500.0,
        current_stop_price=23750.0,
        ref_target_price=25000.0,
        active_trail_price=23750.0,
        signal_reason="PB",
        status=PositionStatus.OPEN,
        is_live_execution=True,
        execution_mode=ExecutionMode.DERIV_MULTIPLIER_DEMO,
        trading_mode="DEMO",
    )
    pm.active_stacks["1HZ90V"] = [pos]
    await pm._close_leg_locked(
        pos,
        exit_price=23700.0,  # would be -$37.50 un-clamped on $15 stake!
        exit_reason=ExitReason.STOP_LOSS,
        note="Disconnect fallback",
        skip_broker_sell=True,
    )
    assert pos.realized_pnl_usd == pytest.approx(-15.00)


def test_deriv_pool_binds_per_symbol_15m_1h_and_5m_granularities() -> None:
    reg = PresetRegistry(profile_dir=None)
    p15 = reg.get("forex_majors")
    p15.preset_id = "FRXEURUSD"
    p15.execution_tf_sec = 900
    p15.htf_tf_sec = 3600
    p15.use_session = True
    p15.session_windows = "0700-1700"
    p15.session_tz = "UTC"
    p15.allow_weekends = False
    reg.upsert(p15)

    p60 = reg.get("metals_xauusd")
    p60.preset_id = "FRXXAUUSD"
    p60.execution_tf_sec = 3600
    p60.htf_tf_sec = 14400
    reg.upsert(p60)

    pool = DerivMarketDataPool(DerivSettings(), reg)
    pool.register_instruments(
        [
            InstrumentMeta(symbol="frxEURUSD", display_name="EUR/USD", category=MarketCategory.FOREX_MAJORS, category_label="FX", channel_slug="fx", pip_size=0.0001, pip_decimals=5, preset_id="frxEURUSD"),
            InstrumentMeta(symbol="frxXAUUSD", display_name="XAU/USD", category=MarketCategory.METALS, category_label="Metals", channel_slug="metals", pip_size=0.01, pip_decimals=2, preset_id="frxXAUUSD"),
            InstrumentMeta(symbol="R_25", display_name="Vol 25", category=MarketCategory.VOLATILITY_INDICES, category_label="Vol", channel_slug="vol", pip_size=0.01, pip_decimals=2, preset_id="volatility_indices"),
        ]
    )
    assert pool.engines["frxEURUSD"].preset.execution_tf_sec == 900
    assert pool.engines["frxEURUSD"].preset.htf_tf_sec == 3600
    assert pool.engines["frxEURUSD"]._session.enabled is True
    assert pool.engines["frxEURUSD"]._session.allow_weekends is False
    assert pool.builders["frxEURUSD"].timeframe_sec == 900
    assert pool.engines["frxXAUUSD"].preset.execution_tf_sec == 3600
    assert pool.builders["frxXAUUSD"].timeframe_sec == 3600
    assert pool.engines["R_25"].preset.execution_tf_sec == 300
    assert pool.builders["R_25"].timeframe_sec == 300


def _synthetic_fx_bars(n: int, tf_sec: int, start_ep: int = 1704153600) -> list[Candle]:
    bars: list[Candle] = []
    px = 1.1000
    for i in range(n):
        drift = 0.00025 * math.sin(i / 28.0) + (0.00004 if (i // 120) % 2 == 0 else -0.00003)
        o = px
        c = max(0.8, px + drift)
        h = max(o, c) + 0.00045
        lo = min(o, c) - 0.00045
        bars.append(Candle(epoch=start_ep + i * tf_sec, open=o, high=h, low=lo, close=c, volume=0.0, timeframe_sec=tf_sec, is_closed=True))
        px = c
    return bars


def test_optimize_forex_metals_mtf_strict_oos_and_symmetry() -> None:
    bars_15a = _synthetic_fx_bars(800, 900)
    bars_1ha = _synthetic_fx_bars(720, 3600)
    bars_15b = list(bars_15a)
    bars_1hb = list(bars_1ha)
    # Perturb ONLY untouched 25% OOS tails
    for i in range(int(len(bars_15b) * 0.75), len(bars_15b)):
        b = bars_15b[i]
        bars_15b[i] = Candle(epoch=b.epoch, open=b.open * 1.15, high=b.high * 1.16, low=b.low * 1.14, close=b.close * 1.15, volume=0.0, timeframe_sec=900, is_closed=True)
    for i in range(int(len(bars_1hb) * 0.75), len(bars_1hb)):
        b = bars_1hb[i]
        bars_1hb[i] = Candle(epoch=b.epoch, open=b.open * 0.85, high=b.high * 0.86, low=b.low * 0.84, close=b.close * 0.85, volume=0.0, timeframe_sec=3600, is_closed=True)

    base = PresetRegistry(profile_dir=None).get("forex_majors")
    ra = optimize_forex_metals_mtf(
        "frxEURUSD", "FOREX_METALS_OTC", base, {900: bars_15a, 3600: bars_1ha},
        spread_bps=0.4, commission_bps=1.2, slippage_bps=0.2, multipliers_supported=True,
    )
    rb = optimize_forex_metals_mtf(
        "frxEURUSD", "FOREX_METALS_OTC", base, {900: bars_15b, 3600: bars_1hb},
        spread_bps=0.4, commission_bps=1.2, slippage_bps=0.2, multipliers_supported=True,
    )
    assert ra["active_preset"]["allowed_directions"] == "BOTH"
    assert rb["active_preset"]["allowed_directions"] == "BOTH"
    assert ra["chosen_tf_sec"] == rb["chosen_tf_sec"]
    for key in ("execution_tf_sec", "htf_tf_sec", "use_session", "session_windows", "ma_mode", "ma_len", "stop_atr_mult", "rr_target", "breakeven_r"):
        assert ra["active_preset"][key] == rb["active_preset"][key], f"OOS leaked into {key}"

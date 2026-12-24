"""Unit & integration tests for Phase 3 independent per-symbol profiles and Phase 4 slippage-aware WFO."""

from __future__ import annotations

import copy
import math
from pathlib import Path

import pytest

from backend.config.presets import PresetRegistry
from backend.config.settings import ExecutionSettings
from backend.config.symbol_configs import SymbolConfigManager, validate_preset_bounds
from backend.core.enums import (
    Direction,
    MarketCategory,
    SignalType,
    TradingMode,
    TrailingMode,
    ValidationStatus,
)
from backend.core.models import Candle, IndicatorSnapshot, InstrumentMeta, StrategyPreset
from backend.market_data.multiplier_specs import MultiplierSpecStore, SymbolMultiplierSpec
from backend.positions.manager import PositionManager
from backend.research.simulator import simulate_symbol
from backend.research.slippage_wfo import optimize_symbol_net
from backend.signals.engine import SignalEngine
from backend.storage.repository import SQLiteRepository
from backend.strategy.amts_v6.engine import AMTSv6Engine


def _make_trending_candles(n: int = 900, start_epoch: int = 1760000000) -> list[Candle]:
    bars: list[Candle] = []
    px = 100.0
    for i in range(n):
        wave = math.sin(i / 24.0) * 0.6 + math.cos(i / 9.0) * 0.3
        drift = 0.14 if (i // 180) % 2 == 0 else -0.10
        o = px
        c = max(10.0, px + drift + wave * 0.4)
        h = max(o, c) + 0.35 + abs(math.sin(i * 0.7)) * 0.25
        lo = min(o, c) - 0.35 - abs(math.cos(i * 0.5)) * 0.25
        bars.append(Candle(epoch=start_epoch + i * 300, open=o, high=h, low=lo, close=c, volume=0.0, timeframe_sec=300))
        px = c
    return bars


def test_strategy_preset_independent_fields_roundtrip_and_bounds() -> None:
    p = PresetRegistry(profile_dir=None).get("volatility_indices")
    d = p.to_dict()
    d["enabled_setups"] = ["PB"]
    d["allowed_directions"] = "SELL_ONLY"
    d["promotion_tier"] = "TIER_A"
    d["position_sizing_weight"] = 1.25
    d["stake_capped_sl"] = True
    d["trail_step_r"] = 0.75
    d["max_spread_bps"] = 4.5
    d["allow_weekends"] = False
    d["multiplier_override"] = 400
    d["adverse_gap_buy_atr"] = 0.25
    d["adverse_gap_sell_atr"] = 0.10

    loaded = StrategyPreset.from_dict(d)
    assert loaded.show_pullbacks is True
    assert loaded.show_flips is False
    assert loaded.enabled_setups == ["PB"]
    assert loaded.allowed_directions == "SELL_ONLY"
    assert loaded.promotion_tier == "TIER_A"
    assert loaded.position_sizing_weight == pytest.approx(1.25)
    assert loaded.stake_capped_sl is True
    assert loaded.trail_step_r == pytest.approx(0.75)
    assert loaded.multiplier_override == 400
    assert validate_preset_bounds(loaded) == []

    bad = copy.deepcopy(loaded)
    bad.allowed_directions = "SIDEWAYS"
    bad.position_sizing_weight = 3.0
    bad.promotion_tier = "TIER_Z"
    errs = validate_preset_bounds(bad)
    assert len(errs) >= 3


def test_engine_enforces_allowed_directions_live_and_batch() -> None:
    bars = _make_trending_candles(400)
    p_both = PresetRegistry(profile_dir=None).get("default")
    p_buy = copy.deepcopy(p_both)
    p_buy.allowed_directions = "BUY_ONLY"
    p_sell = copy.deepcopy(p_both)
    p_sell.allowed_directions = "SELL_ONLY"

    snaps_buy = AMTSv6Engine.evaluate_series("TEST", p_buy, bars)
    snaps_sell = AMTSv6Engine.evaluate_series("TEST", p_sell, bars)
    assert all(s.signal_direction != Direction.SELL for s in snaps_buy)
    assert all(s.signal_direction != Direction.BUY for s in snaps_sell)

    # Incremental live engine matches
    eng = AMTSv6Engine("TEST", p_buy)
    eng.load_history(bars[:200])
    live_dirs = {
        sn.signal_direction
        for b in bars[200:]
        if (sn := eng.on_closed_candle(b)) is not None and sn.signal_direction is not None
    }
    assert Direction.SELL not in live_dirs


def test_simulator_gap_through_and_stake_capped_sl() -> None:
    # Construct bars with a huge downward gap through stop
    bars = _make_trending_candles(250)
    p_uncapped = PresetRegistry(profile_dir=None).get("default")
    p_uncapped.spread_bps = 0.0
    p_uncapped.commission_bps = 0.0
    p_uncapped.slippage_bps = 0.0

    # Inject violent -10% gap candles every 15 bars
    gapped = []
    for i, b in enumerate(bars):
        if i >= 120 and i % 15 == 0:
            drop = b.open * 0.08
            gapped.append(
                Candle(
                    epoch=b.epoch,
                    open=b.open - drop,
                    high=b.high - drop,
                    low=b.low - drop,
                    close=b.close - drop,
                    volume=0.0,
                    timeframe_sec=300,
                )
            )
        else:
            gapped.append(b)

    rep_uncap = simulate_symbol(
        "GAPTEST",
        p_uncapped,
        gapped,
        model_bar_gap_through=True,
        gap_slippage_buy_atr=0.5,
        gap_slippage_sell_atr=0.5,
        use_stake_capped_sl=False,
    )
    rep_cap = simulate_symbol(
        "GAPTEST",
        p_uncapped,
        gapped,
        model_bar_gap_through=True,
        gap_slippage_buy_atr=0.5,
        gap_slippage_sell_atr=0.5,
        use_stake_capped_sl=True,
    )
    assert rep_cap.worst_trade_r >= -1.01
    if rep_uncap.worst_trade_r < -1.05:
        assert rep_cap.total_net_r > rep_uncap.total_net_r


def test_v4_wfo_strict_oos_isolation() -> None:
    bars_a = _make_trending_candles(800)
    bars_b = copy.deepcopy(bars_a)
    oos_start = int(len(bars_b) * 0.75)
    for i in range(oos_start, len(bars_b)):
        b = bars_b[i]
        bars_b[i] = Candle(
            epoch=b.epoch,
            open=b.open * 1.45,
            high=b.high * 1.55,
            low=b.low * 1.35,
            close=b.close * 1.50,
            volume=0.0,
            timeframe_sec=300,
        )
    base = PresetRegistry(profile_dir=None).get("volatility_indices")
    ra = optimize_symbol_net(
        "TESTV4", "VOLATILITY", base, bars_a,
        spread_bps=1.0, commission_bps=0.3, slippage_bps=0.5,
        gap_buy_atr=0.1, gap_sell_atr=0.1, multipliers_supported=True,
    )
    rb = optimize_symbol_net(
        "TESTV4", "VOLATILITY", base, bars_b,
        spread_bps=1.0, commission_bps=0.3, slippage_bps=0.5,
        gap_buy_atr=0.1, gap_sell_atr=0.1, multipliers_supported=True,
    )
    # Every strategy parameter chosen in Stages 1-3 MUST be identical (OOS untouched!)
    for key in ("allowed_directions", "enabled_setups", "ma_mode", "ma_len", "atr_mult", "stop_atr_mult", "breakeven_r", "breakeven_offset_r", "exit_mode", "rr_target", "trailing_mode", "stake_capped_sl"):
        assert ra["active_preset"][key] == rb["active_preset"][key], f"OOS leaked into {key}"


async def test_position_manager_enforces_tier_a_b_c_sizing_and_stake_cap(tmp_path: Path) -> None:
    repo = SQLiteRepository(str(tmp_path / "tiers.db"), backup_dir=str(tmp_path / "bkp"))
    presets = PresetRegistry(profile_dir=None)

    def _add(sym: str, tier: str, weight: float, stake_cap: bool = False) -> None:
        p = presets.get("range_break" if stake_cap else "volatility_indices")
        p.preset_id = sym
        p.promotion_tier = tier
        p.position_sizing_weight = weight
        p.stake_capped_sl = stake_cap
        p.validation_status = ValidationStatus.CONFIRMED if tier == "TIER_A" else ValidationStatus.PROMISING_UNVERIFIED
        p.config_version = "validated_v4_net"
        p.partial_r = 0.0
        p.partial_pct = 0.0
        presets.upsert(p)

    _add("SYM_A", "TIER_A", 1.25)
    _add("SYM_B", "TIER_B", 1.0)  # must cap at 0.25x even if weight=1.0!
    _add("SYM_C", "TIER_C", 0.0)
    _add("RB100", "TIER_A", 1.0, stake_cap=True)

    specs = MultiplierSpecStore()
    specs.specs = {
        "SYM_A": SymbolMultiplierSpec(symbol="SYM_A", multipliers_supported=True, available_multipliers=[100, 200], selected_mid_multiplier=100, min_stake=1.0, max_stake=1000.0),
        "SYM_B": SymbolMultiplierSpec(symbol="SYM_B", multipliers_supported=True, available_multipliers=[100, 200], selected_mid_multiplier=100, min_stake=1.0, max_stake=1000.0),
        "SYM_C": SymbolMultiplierSpec(symbol="SYM_C", multipliers_supported=True, available_multipliers=[100, 200], selected_mid_multiplier=100, min_stake=1.0, max_stake=1000.0),
        "RB100": SymbolMultiplierSpec(symbol="RB100", multipliers_supported=True, available_multipliers=[20, 40, 60, 80, 100], selected_mid_multiplier=60, min_stake=1.0, max_stake=1000.0),
    }
    specs._rebuild_index()

    def _mk_sig(sym: str):
        meta = InstrumentMeta(
            symbol=sym, display_name=sym,
            category=MarketCategory.VOLATILITY_INDICES, category_label="Vol",
            channel_slug="vol", pip_size=0.01, pip_decimals=2, preset_id=sym,
        )
        snap = IndicatorSnapshot(
            epoch=1704067200, bar_index=50, open=100.0, high=101.0, low=99.0, close=100.0, volume=0.0,
            baseline=99.5, atr=1.0, raw_upper=105, raw_lower=95, final_upper=105, final_lower=95,
            active_trail=95, trend_dir=1, prev_trend_dir=-1, er=0.5, chop=35.0, is_trending=True,
            in_session=True, htf_close=102, htf_ema=99, htf_ema_prev=98, htf_bias="BULL",
            htf_bull=True, htf_bear=False, vwap=None, vwap_bull=True, vwap_bear=True,
            rvol=1.0, has_vol=False, vol_pass=True, ref_stop_dist=1.5, ref_tgt_dist=3.0,
            signal_direction=Direction.BUY, signal_type=SignalType.PB, signal_reason="Test", ready=True,
        )
        return meta, snap

    sig_eng = SignalEngine(repo, presets)
    pm = PositionManager(
        repo, presets,
        ExecutionSettings(trading_mode=TradingMode.DEMO, trade_only_confirmed_v3=True, execute_tier_b_live=False, base_stake_usd=10.0),
        multiplier_specs=specs,
    )

    m_a, sn_a = _mk_sig("SYM_A")
    s_a = await sig_eng.evaluate_snapshot(m_a, Candle(epoch=1704067200, open=100, high=101, low=99, close=100, is_closed=True), sn_a)
    ok_a, plan_a = await pm._evaluate_live_plan(s_a, presets.resolve("SYM_A"), presets.resolve("SYM_A").mgmt_for_signal("PB"))
    assert ok_a is True and plan_a["total_stake"] == pytest.approx(12.50)

    # TIER_B shadow when EXECUTE_TIER_B_LIVE=False
    m_b, sn_b = _mk_sig("SYM_B")
    s_b = await sig_eng.evaluate_snapshot(m_b, Candle(epoch=1704067200, open=100, high=101, low=99, close=100, is_closed=True), sn_b)
    ok_b, plan_b = await pm._evaluate_live_plan(s_b, presets.resolve("SYM_B"), presets.resolve("SYM_B").mgmt_for_signal("PB"))
    assert ok_b is False and plan_b["reason"] == "tier_b_shadow"

    # TIER_B live capped at 0.25x ($2.50) when EXECUTE_TIER_B_LIVE=True
    pm.exec_cfg.execute_tier_b_live = True
    ok_b2, plan_b2 = await pm._evaluate_live_plan(s_b, presets.resolve("SYM_B"), presets.resolve("SYM_B").mgmt_for_signal("PB"))
    assert ok_b2 is True and plan_b2["total_stake"] == pytest.approx(2.50)

    # TIER_C always shadow
    m_c, sn_c = _mk_sig("SYM_C")
    s_c = await sig_eng.evaluate_snapshot(m_c, Candle(epoch=1704067200, open=100, high=101, low=99, close=100, is_closed=True), sn_c)
    ok_c, plan_c = await pm._evaluate_live_plan(s_c, presets.resolve("SYM_C"), presets.resolve("SYM_C").mgmt_for_signal("PB"))
    assert ok_c is False and plan_c["reason"] == "tier_c_shadow"

    # RB100 stake_capped_sl bumps multiplier up from mid(60) toward needed_mult (1/0.015 = 66.7 -> 80)
    m_rb, sn_rb = _mk_sig("RB100")
    s_rb = await sig_eng.evaluate_snapshot(m_rb, Candle(epoch=1704067200, open=100, high=101, low=99, close=100, is_closed=True), sn_rb)
    ok_rb, plan_rb = await pm._evaluate_live_plan(s_rb, presets.resolve("RB100"), presets.resolve("RB100").mgmt_for_signal("PB"))
    assert ok_rb is True and plan_rb["multiplier"] == 80


def test_symbol_config_manager_schema_v4_loads_all_tiers_and_keeps_v3_strict(tmp_path: Path) -> None:
    mgr = SymbolConfigManager(tmp_path)
    p_a = PresetRegistry(profile_dir=None).get("default")
    p_a.promotion_tier = "TIER_A"
    p_a.validation_status = ValidationStatus.CONFIRMED
    p_c = PresetRegistry(profile_dir=None).get("default")
    p_c.promotion_tier = "TIER_C"
    p_c.validation_status = ValidationStatus.REJECTED

    mgr.save_snapshot("validated_v4_net", {"SYMA": p_a, "SYMC": p_c}, schema_version=4)
    mgr.activate_version("validated_v4_net", staged_mode="slippage_aware_v4_net")
    loaded = mgr.load_active()
    assert set(loaded.keys()) == {"SYMA", "SYMC"}
    assert loaded["SYMA"].promotion_tier == "TIER_A"
    assert loaded["SYMC"].promotion_tier == "TIER_C"
    assert mgr.load_errors == []


def test_v4_wfo_enforces_symmetry_on_non_crash_boom_classes() -> None:
    # Strongly upward-drifting series that would tempt an unconstrained optimizer into BUY_ONLY
    bars: list[Candle] = []
    px = 100.0
    for i in range(800):
        wave = math.sin(i / 20.0) * 0.55
        drift = 0.25 if (i % 5 != 0) else -0.15
        o = px
        c = max(10.0, px + drift + wave * 0.35)
        h = max(o, c) + 0.30
        lo = min(o, c) - 0.30
        bars.append(Candle(epoch=1760000000 + i * 300, open=o, high=h, low=lo, close=c, volume=0.0, timeframe_sec=300))
        px = c

    base = PresetRegistry(profile_dir=None).get("volatility_indices")
    for mclass in ("VOLATILITY", "STEP_INDICES", "JUMP_INDICES", "RANGE_BREAK", "FOREX_METALS_OTC"):
        res = optimize_symbol_net(
            f"SYM_{mclass}",
            mclass,
            base,
            bars,
            spread_bps=0.1,
            commission_bps=0.2,
            slippage_bps=0.1,
            gap_buy_atr=0.05,
            gap_sell_atr=0.05,
            multipliers_supported=True,
        )
        assert res["active_preset"]["allowed_directions"] == "BOTH", f"{mclass} leaked one-sided lock!"


async def test_94_symbol_split_mode_tier_a_demo_and_tier_bc_paper_shadow(tmp_path: Path) -> None:
    from backend.core.enums import ExecutionMode, PositionStatus
    from backend.execution.multiplier_executor import BuyReceipt

    repo = SQLiteRepository(str(tmp_path / "split.db"), backup_dir=str(tmp_path / "bkp"))
    presets = PresetRegistry(profile_dir=None)

    for sym, tier, weight in (("TIER_A_SYM", "TIER_A", 1.0), ("TIER_B_SYM", "TIER_B", 0.25), ("TIER_C_SYM", "TIER_C", 0.0)):
        p = presets.get("volatility_indices")
        p.preset_id = sym
        p.promotion_tier = tier
        p.position_sizing_weight = weight
        p.validation_status = ValidationStatus.CONFIRMED if tier == "TIER_A" else ValidationStatus.REJECTED
        p.config_version = "validated_v4_net"
        p.partial_r = 0.0
        p.partial_pct = 0.0
        presets.upsert(p)

    specs = MultiplierSpecStore()
    specs.specs = {
        sym: SymbolMultiplierSpec(
            symbol=sym,
            multipliers_supported=True,
            available_multipliers=[100, 200],
            selected_mid_multiplier=100,
            min_stake=1.0,
            max_stake=1000.0,
        )
        for sym in ("TIER_A_SYM", "TIER_B_SYM", "TIER_C_SYM")
    }
    specs._rebuild_index()

    broker_orders: list[str] = []

    class _FakeExec:
        is_execution_enabled = True
        connected = True
        account_balance = 1000.0

        async def open_multiplier_contract(self, symbol: str, direction: str, stake: float, multiplier: int):
            broker_orders.append(symbol)
            return f"cid-{symbol}"

        async def open_multiplier_order(self, *, symbol: str, **_kw):
            broker_orders.append(symbol)
            return BuyReceipt(
                contract_id=f"cid-{symbol}",
                proposal_id="p1",
                symbol=symbol,
                contract_type="MULTUP",
                multiplier=100,
                stake_usd=10.0,
                buy_price=10.0,
                entry_spot=100.0,
            )

        async def close_contract(self, _cid: str) -> bool:
            return True

    pm = PositionManager(
        repo,
        presets,
        ExecutionSettings(
            trading_mode=TradingMode.DEMO,
            trade_only_confirmed_v3=True,
            execute_tier_b_live=False,
            base_stake_usd=10.0,
        ),
        multiplier_specs=specs,
        live_executor=_FakeExec(),  # type: ignore[arg-type]
    )
    sig_eng = SignalEngine(repo, presets)

    for sym in ("TIER_A_SYM", "TIER_B_SYM", "TIER_C_SYM"):
        meta = InstrumentMeta(
            symbol=sym,
            display_name=sym,
            category=MarketCategory.VOLATILITY_INDICES,
            category_label="Vol",
            channel_slug="vol",
            pip_size=0.01,
            pip_decimals=2,
            preset_id=sym,
        )
        snap = IndicatorSnapshot(
            epoch=1704067200, bar_index=50, open=100.0, high=101.0, low=99.0, close=100.0, volume=0.0,
            baseline=99.5, atr=1.0, raw_upper=105, raw_lower=95, final_upper=105, final_lower=95,
            active_trail=95, trend_dir=1, prev_trend_dir=-1, er=0.5, chop=35.0, is_trending=True,
            in_session=True, htf_close=102, htf_ema=99, htf_ema_prev=98, htf_bias="BULL",
            htf_bull=True, htf_bear=False, vwap=None, vwap_bull=True, vwap_bear=True,
            rvol=1.0, has_vol=False, vol_pass=True, ref_stop_dist=1.5, ref_tgt_dist=3.0,
            signal_direction=Direction.BUY, signal_type=SignalType.PB, signal_reason="Test", ready=True,
        )
        sig = await sig_eng.evaluate_snapshot(meta, Candle(epoch=1704067200, open=100, high=101, low=99, close=100, is_closed=True), snap)
        pos = await pm.handle_signal(sig, meta)
        assert pos is not None, f"{sym} must NOT be dropped!"

    # ONLY TIER_A hits the Deriv broker; TIER_B and TIER_C run in full SIGNAL_AND_PAPER shadow mode!
    assert broker_orders == ["TIER_A_SYM"]
    assert pm.active_positions["TIER_A_SYM"].execution_mode == ExecutionMode.DERIV_MULTIPLIER_DEMO
    assert pm.active_positions["TIER_B_SYM"].execution_mode == ExecutionMode.SIGNAL_AND_PAPER
    assert pm.active_positions["TIER_C_SYM"].execution_mode == ExecutionMode.SIGNAL_AND_PAPER

    # Verify shadow positions track BE/close and persist cleanly to SQLite
    b_pos_id = pm.active_positions["TIER_B_SYM"].position_id
    await pm.process_tick("TIER_B_SYM", 101.6)  # triggers BE (+1.0R)
    assert pm.active_positions["TIER_B_SYM"].break_even_active is True
    await pm.process_tick("TIER_B_SYM", 98.0)   # hits stop -> closes cleanly in shadow
    closed_b = repo.get_position(b_pos_id)
    assert closed_b is not None and closed_b.status == PositionStatus.CLOSED
    assert closed_b.execution_mode == ExecutionMode.SIGNAL_AND_PAPER

    c_pos_id = pm.active_positions["TIER_C_SYM"].position_id
    await pm.process_tick("TIER_C_SYM", 98.4)   # hits SL (-1.07R)
    closed_c = repo.get_position(c_pos_id)
    assert closed_c is not None and closed_c.status == PositionStatus.CLOSED
    assert closed_c.execution_mode == ExecutionMode.SIGNAL_AND_PAPER
    assert len(broker_orders) == 1


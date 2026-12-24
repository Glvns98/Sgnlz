"""Integration tests for SignalEngine idempotency, PositionManager lifecycle, and recovery."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from backend.config.presets import PresetRegistry
from backend.config.settings import DerivSettings, ExecutionSettings
from backend.core.enums import (
    Direction,
    ExecutionMode,
    ExitReason,
    LifecycleStage,
    MarketCategory,
    PositionStatus,
    SignalState,
    SignalType,
)
from backend.core.models import Candle, IndicatorSnapshot, InstrumentMeta
from backend.execution.deriv_live import DerivLiveExecutionClient, LiveExecutionDisabledError
from backend.positions.manager import PositionManager
from backend.signals.engine import SignalEngine
from backend.storage.repository import SQLiteRepository


def _meta(symbol: str = "frxXAUUSD") -> InstrumentMeta:
    return InstrumentMeta(
        symbol=symbol,
        display_name="Gold/USD",
        category=MarketCategory.METALS,
        category_label="Metals",
        channel_slug="metals",
        pip_size=0.01,
        pip_decimals=2,
        preset_id="metals_xauusd",
    )


def _snap(
    epoch: int,
    close: float,
    direction: Direction = Direction.BUY,
    sig_type: SignalType = SignalType.PB,
    atr: float = 2.0,
) -> IndicatorSnapshot:
    return IndicatorSnapshot(
        epoch=epoch,
        bar_index=50,
        open=close - 0.5,
        high=close + 0.5,
        low=close - 1.0,
        close=close,
        volume=0.0,
        baseline=close - 0.8,
        atr=atr,
        raw_upper=close + 5.0,
        raw_lower=close - 5.0,
        final_upper=close + 5.0,
        final_lower=close - 5.0,
        active_trail=close - 5.0,
        trend_dir=1 if direction == Direction.BUY else -1,
        prev_trend_dir=1 if direction == Direction.BUY else -1,
        er=0.55,
        chop=35.0,
        is_trending=True,
        in_session=True,
        htf_close=close + 1.0,
        htf_ema=close - 2.0,
        htf_ema_prev=close - 2.5,
        htf_bias="BULL" if direction == Direction.BUY else "BEAR",
        htf_bull=direction == Direction.BUY,
        htf_bear=direction == Direction.SELL,
        vwap=None,
        vwap_bull=True,
        vwap_bear=True,
        rvol=1.0,
        has_vol=False,
        vol_pass=True,
        ref_stop_dist=1.5 * atr,  # 3.0
        ref_tgt_dist=3.0 * atr,   # 6.0 (2.0R)
        signal_direction=direction,
        signal_type=sig_type,
        signal_reason=f"Test {sig_type.value} {direction.value}",
        ready=True,
    )


async def test_signal_idempotency_and_full_position_lifecycle_no_r_collapse(tmp_path: Path) -> None:
    repo = SQLiteRepository(str(tmp_path / "test.db"), backup_dir=str(tmp_path / "bkp"))
    presets = PresetRegistry(profile_dir=None)
    exec_cfg = ExecutionSettings(mode=ExecutionMode.SIGNAL_AND_PAPER, restore_open_positions=True)

    events_seen: list[tuple[str, str]] = []
    threads_before = threading.active_count()

    async def on_pos_event(pos, evt) -> None:
        # Verify persist-before-notify invariant: DB already has this event!
        db_events = repo.get_trade_events(pos.position_id)
        assert any(e["event_id"] == evt.event_id for e in db_events)
        events_seen.append((evt.event_type, f"{pos.r_multiple:.2f}"))

    sig_engine = SignalEngine(repo, presets)
    pos_mgr = PositionManager(
        repo,
        presets,
        exec_cfg,
        on_event=on_pos_event,
        on_position_closed_signal=sig_engine.mark_closed,
    )

    meta = _meta()
    candle = Candle(epoch=1704067200, open=100.0, high=101.0, low=99.0, close=100.0, is_closed=True)
    snap = _snap(candle.epoch, 100.0, Direction.BUY, SignalType.PB, atr=2.0)

    sig = await sig_engine.evaluate_snapshot(meta, candle, snap)
    assert sig is not None
    assert sig.state == SignalState.VALIDATED
    assert sig.initial_risk_distance == pytest.approx(3.0)
    assert sig.initial_stop_loss == pytest.approx(97.0)
    assert sig.reference_take_profit == pytest.approx(106.0)
    assert sig.is_executed is False

    # Duplicate candle MUST return None
    dup = await sig_engine.evaluate_snapshot(meta, candle, snap)
    assert dup is None

    # Open position (simulated/paper)
    await sig_engine.mark_published(sig)
    pos = await pos_mgr.handle_signal(sig, meta)
    assert pos is not None
    await sig_engine.mark_active(sig, executed=pos.is_live_execution)
    assert pos.is_live_execution is False
    assert pos.initial_stop_price == pytest.approx(97.0)

    # Zero extra OS threads spawned!
    assert threading.active_count() == threads_before

    # Tick +1.0R (103.0) -> BREAKEVEN
    await pos_mgr.process_tick(meta.symbol, 103.0)
    assert pos.break_even_active is True
    assert pos.current_stop_price == pytest.approx(100.0)
    assert pos.initial_stop_price == pytest.approx(97.0)
    assert pos.lifecycle_stage == LifecycleStage.BREAKEVEN

    # Tick +1.2R (103.6) -> R MUST BE +1.20 (NOT 0.0!)
    await pos_mgr.process_tick(meta.symbol, 103.6)
    assert pos.r_multiple == pytest.approx(1.2)

    # Tick +1.5R (104.5) -> PARTIAL (50% banked at +1.5R => +0.75R banked, 50% remaining!)
    await pos_mgr.process_tick(meta.symbol, 104.5)
    assert pos.partial_stage == 1
    assert pos.lifecycle_stage == LifecycleStage.PARTIAL
    assert pos.r_multiple == pytest.approx(1.5)
    assert pos.banked_r == pytest.approx(0.75)
    assert pos.remaining_size_pct == pytest.approx(50.0)

    # Tick +2.0R (106.0) -> RUNNER (locks +1.5R => 104.5)
    await pos_mgr.process_tick(meta.symbol, 106.0)
    assert pos.runner_active is True
    assert pos.lifecycle_stage == LifecycleStage.RUNNER
    assert pos.current_stop_price == pytest.approx(104.5)

    # Tick +2.35R (107.05) -> peak MFE updated
    await pos_mgr.process_tick(meta.symbol, 107.05)
    assert pos.r_multiple == pytest.approx(2.35)
    assert pos.mfe_r == pytest.approx(2.35)

    # Retrace to 104.4 (below locked 104.5 stop) -> PROTECTED_STOP closure
    await pos_mgr.process_tick(meta.symbol, 104.4)
    assert meta.symbol not in pos_mgr.active_positions

    closed_pos = repo.get_position(pos.position_id)
    assert closed_pos is not None
    assert closed_pos.status == PositionStatus.CLOSED
    assert closed_pos.exit_reason_code == ExitReason.PROTECTED_STOP.value
    # Weighted realized R = 50% banked at +1.5R + 50% closed at (104.4-100)/3.0
    expected_r = 0.5 * 1.5 + 0.5 * ((104.4 - 100.0) / 3.0)
    assert closed_pos.r_multiple == pytest.approx(expected_r)
    assert closed_pos.banked_r == pytest.approx(0.75)
    assert [e[0] for e in events_seen] == ["OPENED", "BREAKEVEN", "PARTIAL", "RUNNER", "CLOSED"]
    assert repo.get_signal(sig.signal_id)["state"] == SignalState.CLOSED.value


async def test_pending_pullback_entry_fill_and_invalidation(tmp_path: Path) -> None:
    from backend.core.enums import EntryMode
    repo = SQLiteRepository(str(tmp_path / "pend.db"), backup_dir=str(tmp_path / "bkp"))
    presets = PresetRegistry(profile_dir=None)
    presets.update("metals_xauusd", {"entry_mode": EntryMode.PULLBACK_OR_MARKET.value, "entry_offset_atr": 0.25, "entry_max_wait_bars": 2})
    exec_cfg = ExecutionSettings(mode=ExecutionMode.SIGNAL_AND_PAPER)

    invalidated: list[tuple[str, str]] = []

    async def on_inv(sig, reason):
        invalidated.append((sig.symbol, reason))

    sig_engine = SignalEngine(repo, presets)
    pos_mgr = PositionManager(repo, presets, exec_cfg, on_signal_invalidated=on_inv)
    meta = _meta("FRXXAUUSD")

    # Case 1: Limit fills cleanly at entry - 0.25 * ATR (100 - 0.5 = 99.5)
    c1 = Candle(epoch=1704067200, open=100.0, high=101.0, low=99.0, close=100.0, is_closed=True)
    s1 = await sig_engine.evaluate_snapshot(meta, c1, _snap(c1.epoch, 100.0, Direction.BUY, SignalType.PB, atr=2.0))
    assert s1 is not None
    opened_now = await pos_mgr.handle_signal(s1, meta)
    assert opened_now is None
    assert "FRXXAUUSD" in pos_mgr.pending_entries
    assert pos_mgr.pending_entries["FRXXAUUSD"].limit_price == pytest.approx(99.5)

    await pos_mgr.process_tick("FRXXAUUSD", 99.45)
    assert "FRXXAUUSD" not in pos_mgr.pending_entries
    pos = pos_mgr.active_positions["FRXXAUUSD"]
    assert pos.entry_price == pytest.approx(99.5)
    assert pos.entry_improvement_atr == pytest.approx(0.25)

    # Case 2: Second symbol breaches invalidation before fill -> SIGNAL_INVALIDATED (never SL!)
    meta2 = _meta("FRXXAGUSD")
    c2 = Candle(epoch=1704067200, open=25.0, high=25.5, low=24.8, close=25.0, is_closed=True)
    s2 = await sig_engine.evaluate_snapshot(meta2, c2, _snap(c2.epoch, 25.0, Direction.BUY, SignalType.FLIP, atr=1.0))
    assert s2 is not None
    await pos_mgr.handle_signal(s2, meta2)
    await pos_mgr.process_tick("FRXXAGUSD", 23.0)  # below 25.0 - 1.5*1.0 = 23.5
    assert "FRXXAGUSD" not in pos_mgr.pending_entries
    assert "FRXXAGUSD" not in pos_mgr.active_positions
    assert len(invalidated) == 1 and invalidated[0][0] == "FRXXAGUSD"


async def test_risk_free_stacking_2step_defense_and_stagnation_exit(tmp_path: Path) -> None:
    repo = SQLiteRepository(str(tmp_path / "stack.db"), backup_dir=str(tmp_path / "bkp"))
    presets = PresetRegistry(profile_dir=None)
    presets.update(
        "volatility_indices",
        {
            "step1_trigger_r": 0.45,
            "step1_stop_r": -0.50,
            "breakeven_r": 0.85,
            "breakeven_offset_r": 0.05,
            "stagnation_bars": 2,
            "stagnation_min_mfe_r": 0.30,
            "max_stack": 2,
            "stack_trail_mode": "UNIFIED",
        },
    )
    events: list[str] = []

    async def on_evt(_pos, evt):
        events.append(evt.event_type)

    sig_engine = SignalEngine(repo, presets)
    pos_mgr = PositionManager(repo, presets, ExecutionSettings(mode=ExecutionMode.SIGNAL_AND_PAPER), on_event=on_evt)
    meta = _meta("1HZ99V")
    meta.preset_id = "volatility_indices"

    # Leg 1 opens at 100 (risk=3.0, init SL=97.0)
    c1 = Candle(epoch=1704067200, open=100, high=101, low=99, close=100, is_closed=True)
    s1 = await sig_engine.evaluate_snapshot(meta, c1, _snap(c1.epoch, 100.0, Direction.BUY, SignalType.FLIP, atr=2.0))
    leg1 = await pos_mgr.handle_signal(s1, meta)
    assert leg1 is not None

    # Same-direction PB BEFORE BE MUST be blocked!
    c2 = Candle(epoch=1704067500, open=101, high=101.5, low=100.5, close=101.2, is_closed=True)
    s2 = await sig_engine.evaluate_snapshot(meta, c2, _snap(c2.epoch, 101.2, Direction.BUY, SignalType.PB, atr=2.0))
    assert await pos_mgr.handle_signal(s2, meta) is None

    # +0.50R (101.5) triggers 2-step risk cut to -0.50R (98.5) -> STOP_UPDATED
    await pos_mgr.process_tick("1HZ99V", 101.5)
    assert leg1.current_stop_price == pytest.approx(98.5)
    assert "STOP_UPDATED" in events

    # +0.90R (102.7) triggers BE (+0.05R = 100.15) -> risk-free!
    await pos_mgr.process_tick("1HZ99V", 102.7)
    assert leg1.break_even_active is True
    assert leg1.current_stop_price == pytest.approx(100.15)

    # Now same-direction PB MUST be allowed as STACK #2!
    c3 = Candle(epoch=1704067800, open=102.5, high=103.0, low=102.0, close=102.8, is_closed=True)
    s3 = await sig_engine.evaluate_snapshot(meta, c3, _snap(c3.epoch, 102.8, Direction.BUY, SignalType.PB, atr=2.0))
    leg2 = await pos_mgr.handle_signal(s3, meta)
    assert leg2 is not None
    assert "STACK #2" in leg2.signal_reason
    assert len(pos_mgr.active_stacks["1HZ99V"]) == 2

    # Stagnation exit on leg2 after 2 closed bars without reaching +0.30R MFE
    snap_flat = _snap(1704068100, 102.8, Direction.BUY, SignalType.PB, atr=2.0)
    await pos_mgr.on_bar_closed("1HZ99V", Candle(epoch=1704068100, open=102.8, high=102.9, low=102.7, close=102.8, is_closed=True), snap_flat)
    await pos_mgr.on_bar_closed("1HZ99V", Candle(epoch=1704068400, open=102.8, high=102.9, low=102.7, close=102.8, is_closed=True), snap_flat)
    closed2 = repo.get_position(leg2.position_id)
    assert closed2 is not None and closed2.exit_reason_code == ExitReason.STAGNATION_EXIT.value


async def test_pre_be_stop_loss_and_restart_recovery(tmp_path: Path) -> None:
    db_path = str(tmp_path / "recover.db")
    repo = SQLiteRepository(db_path, backup_dir=str(tmp_path / "bkp"))
    presets = PresetRegistry()
    exec_cfg = ExecutionSettings(mode=ExecutionMode.SIGNAL_AND_PAPER, restore_open_positions=True)
    sig_engine = SignalEngine(repo, presets)
    pos_mgr = PositionManager(repo, presets, exec_cfg)
    meta = _meta("1HZ75V")
    meta.preset_id = "volatility_indices"

    c1 = Candle(epoch=1704070000, open=200.0, high=202.0, low=198.0, close=200.0, is_closed=True)
    s1 = await sig_engine.evaluate_snapshot(meta, c1, _snap(c1.epoch, 200.0, Direction.BUY, SignalType.FLIP, atr=4.0))
    assert s1 is not None
    p1 = await pos_mgr.handle_signal(s1, meta)
    assert p1 is not None  # init SL = 194.0 (risk = 6.0)

    # Simulate process restart with a brand new PositionManager instance
    pos_mgr2 = PositionManager(repo, presets, exec_cfg)
    assert pos_mgr2.restore_open_positions() == 1
    restored = pos_mgr2.active_positions["1HZ75V"]
    assert restored.position_id == p1.position_id
    assert restored.initial_stop_price == pytest.approx(194.0)

    # Hit initial SL before BE
    await pos_mgr2.process_tick("1HZ75V", 193.5)
    closed = repo.get_position(p1.position_id)
    assert closed is not None and closed.status == PositionStatus.CLOSED
    assert closed.exit_reason_code == ExitReason.STOP_LOSS.value
    assert closed.r_multiple == pytest.approx((193.5 - 200.0) / 6.0)


async def test_live_execution_double_lock_blocks_unauthorized_orders() -> None:
    d_cfg = DerivSettings(api_token="pat_fake_test", app_id="12345")
    e_cfg = ExecutionSettings(mode=ExecutionMode.DERIV_MULTIPLIER_LIVE, live_execution_authorized=False)
    client = DerivLiveExecutionClient(d_cfg, e_cfg)
    assert client.is_authorized is False
    with pytest.raises(LiveExecutionDisabledError):
        await client.open_multiplier_contract("R_100", "BUY", 10.0, 100)

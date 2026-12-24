"""Targeted unit & integration tests verifying all 6 Phase 1 production bug fixes."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import pytest
from aiohttp import web

from backend.config.presets import PresetRegistry
from backend.config.settings import BridgeSettings, DerivSettings, ExecutionSettings, load_settings
from backend.core.enums import (
    ContractLegType,
    Direction,
    ExecutionMode,
    LifecycleStage,
    MarketCategory,
    PositionStatus,
    SignalType,
    TradingMode,
    TrailingMode,
    ValidationStatus,
)
from backend.core.models import (
    Candle,
    IndicatorSnapshot,
    InstrumentMeta,
    MultiplierContract,
    Position,
)
from backend.execution.multiplier_executor import (
    DerivMultiplierExecutor,
    validate_or_recalc_multiplier_limit_orders,
)
from backend.market_data.deriv_pool import DerivMarketDataPool, parse_market_reopen_epoch
from backend.positions.manager import PositionManager
from backend.signals.engine import SignalEngine
from backend.storage.repository import SQLiteRepository


def _meta(symbol: str = "OTC_AS51", preset_id: str = "stock_indices_es") -> InstrumentMeta:
    return InstrumentMeta(
        symbol=symbol,
        display_name=symbol,
        category=MarketCategory.STOCK_INDICES,
        category_label="Stock Indices",
        channel_slug="stock-indices",
        pip_size=0.1,
        pip_decimals=1,
        preset_id=preset_id,
    )


def _snap(epoch: int, close: float, atr: float = 5.0) -> IndicatorSnapshot:
    return IndicatorSnapshot(
        epoch=epoch,
        bar_index=60,
        open=close,
        high=close + 1.0,
        low=close - 1.0,
        close=close,
        volume=0.0,
        baseline=close - 1.0,
        atr=atr,
        raw_upper=close + 10.0,
        raw_lower=close - 10.0,
        final_upper=close + 10.0,
        final_lower=close - 10.0,
        active_trail=close - 10.0,
        trend_dir=1,
        prev_trend_dir=-1,
        er=0.5,
        chop=35.0,
        is_trending=True,
        in_session=True,
        htf_close=close + 2.0,
        htf_ema=close - 2.0,
        htf_ema_prev=close - 3.0,
        htf_bias="BULL",
        htf_bull=True,
        htf_bear=False,
        vwap=None,
        vwap_bull=True,
        vwap_bear=True,
        rvol=1.0,
        has_vol=False,
        vol_pass=True,
        ref_stop_dist=1.5 * atr,
        ref_tgt_dist=3.0 * atr,
        signal_direction=Direction.BUY,
        signal_type=SignalType.PB,
        signal_reason="Test",
        ready=True,
    )


def test_bug1_forex_tp_inversion_rejected_and_min_rr_recalc() -> None:
    # frxUSDCAD-style: stake=$5, x300, entry=1.44029, sl=0.00063 -> raw_gross_sl=$0.66, comm=$0.95 -> SL=$1.61
    # tp_dist=0.00063 -> raw_gross_tp=$0.66, comm=$0.95 -> net=-$0.29 clamped to $0.10 MUST BE REJECTED!
    ok, tp, reason = validate_or_recalc_multiplier_limit_orders(
        stake_usd=5.0,
        multiplier=300,
        entry_price=1.44029,
        sl_distance=0.00063,
        tp_distance=0.00063,
        commission_usd=0.95,
        sl_usd=1.61,
        tp_usd=0.10,
        min_rr_ratio=1.0,
    )
    assert ok is False
    assert tp is None
    assert "commission" in reason.lower()

    # Acceptable commission (<50% of gross TP) where net TP slightly dips below SL * min_rr -> recalculates cleanly
    ok2, tp2, reason2 = validate_or_recalc_multiplier_limit_orders(
        stake_usd=10.0,
        multiplier=300,
        entry_price=100.0,
        sl_distance=0.10,  # gross SL=$3.00 + $0.80 = $3.80
        tp_distance=0.15,  # gross TP=$4.50 - $0.80 = $3.70 (< $3.80!)
        commission_usd=0.80,
        sl_usd=3.80,
        tp_usd=3.70,
        min_rr_ratio=1.0,
    )
    assert ok2 is True
    assert tp2 == pytest.approx(3.80)
    assert reason2 == "recalculated_tp_for_min_rr"

    # Healthy 2:1 R:R passes unchanged
    ok3, tp3, reason3 = validate_or_recalc_multiplier_limit_orders(
        stake_usd=10.0,
        multiplier=300,
        entry_price=100.0,
        sl_distance=0.10,
        tp_distance=0.30,
        commission_usd=0.40,
        sl_usd=3.40,
        tp_usd=8.60,
        min_rr_ratio=1.0,
    )
    assert ok3 is True
    assert tp3 == pytest.approx(8.60)
    assert reason3 == ""


async def test_bug1_open_multiplier_order_blocks_inverted_forex_ticket(start_app) -> None:
    buy_sent = False

    async def ws_handler(request: web.Request) -> web.WebSocketResponse:
        nonlocal buy_sent
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        async for msg in ws:
            data = json.loads(msg.data)
            rid = data.get("req_id")
            if "authorize" in data:
                await ws.send_json({"req_id": rid, "authorize": {"loginid": "DOT1", "is_virtual": 1, "balance": 1000.0}})
            elif data.get("balance") == 1:
                await ws.send_json({"req_id": rid, "msg_type": "balance", "balance": {"balance": 1000.0}})
            elif data.get("proposal") == 1:
                await ws.send_json(
                    {
                        "req_id": rid,
                        "proposal": {
                            "id": "p-fx",
                            "ask_price": 5.0,
                            "spot": 1.44029,
                            "commission": 0.95,
                            "validation_params": {
                                "stake": {"min": "1.00", "max": "1000.00"},
                                "stop_loss": {"min": "0.96", "max": "5.00"},
                                "take_profit": {"min": "0.10", "max": "500.00"},
                            },
                        },
                    }
                )
            elif "buy" in data:
                buy_sent = True
                await ws.send_json({"req_id": rid, "buy": {"contract_id": 111, "buy_price": 5.0}})
        return ws

    app = web.Application()
    app.router.add_get("/ws", ws_handler)
    server = await start_app(app)
    ex = DerivMultiplierExecutor(
        DerivSettings(api_token="tok", ws_trading_url=f"{server.ws_url}/ws", account_type="demo"),
        ExecutionSettings(trading_mode=TradingMode.DEMO, min_multiplier_rr_ratio=1.0),
    )
    t = asyncio.create_task(ex.run_forever())
    try:
        for _ in range(40):
            if ex.connected:
                break
            await asyncio.sleep(0.05)
        rcpt = await ex.open_multiplier_order(
            symbol="frxUSDCAD",
            direction="BUY",
            stake=5.0,
            multiplier=300,
            entry_price=1.44029,
            sl_distance=0.00063,
            tp_distance=0.00063,
        )
        assert rcpt is None
        assert buy_sent is False
    finally:
        ex.stop()
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t


async def test_bug2_watchdog_and_frozen_runner_safeguard(tmp_path: Path) -> None:
    repo = SQLiteRepository(str(tmp_path / "wd.db"), backup_dir=str(tmp_path / "bkp"))
    presets = PresetRegistry(profile_dir=None)
    # Keep STATIC_MILESTONE with baseline_v1 so runner would otherwise stay frozen at +1.5R
    presets.update("stock_indices_es", {"trailing_mode": TrailingMode.STATIC_MILESTONE.value})
    exec_cfg = ExecutionSettings(mode=ExecutionMode.SIGNAL_AND_PAPER, restore_open_positions=True)

    current_px = {"px": 8913.60}
    pos_mgr = PositionManager(
        repo,
        presets,
        exec_cfg,
        price_lookup=lambda sym: (current_px["px"], None) if sym == "OTC_AS51" else (None, None),
        watchdog_interval_sec=1.0,
    )
    sig_eng = SignalEngine(repo, presets)
    meta = _meta("OTC_AS51", "stock_indices_es")
    c = Candle(epoch=1704067200, open=8913.0, high=8914.0, low=8912.0, close=8913.6, is_closed=True)
    sig = await sig_eng.evaluate_snapshot(meta, c, _snap(c.epoch, 8913.6, atr=3.7))
    pos = await pos_mgr.handle_signal(sig, meta)
    assert pos is not None

    # Watchdog drives stale open position when price jumps far past TP (+18R)
    current_px["px"] = 9017.60
    pos_mgr._last_tick_processed["OTC_AS51"] = 0.0
    await pos_mgr._watchdog_check_open_positions()
    assert pos.runner_active is True
    # Frozen-runner safeguard MUST ratchet SL well above entry (not stuck at +1.5R!)
    assert pos.current_stop_price > pos.entry_price + pos.initial_risk_distance * 10.0

    # Retrace below ratcheted stop closes position via watchdog!
    current_px["px"] = pos.current_stop_price - 0.5
    pos_mgr._last_tick_processed["OTC_AS51"] = 0.0
    await pos_mgr._watchdog_check_open_positions()
    assert "OTC_AS51" not in pos_mgr.active_positions
    assert repo.get_position(pos.position_id).status == PositionStatus.CLOSED


async def test_bug3_duplicate_sell_idempotent_on_expired_contract(start_app) -> None:
    sell_rpc_count = 0

    async def ws_handler(request: web.Request) -> web.WebSocketResponse:
        nonlocal sell_rpc_count
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        async for msg in ws:
            data = json.loads(msg.data)
            rid = data.get("req_id")
            if "authorize" in data:
                await ws.send_json({"req_id": rid, "authorize": {"loginid": "DOT1", "is_virtual": 1, "balance": 1000.0}})
            elif data.get("balance") == 1:
                await ws.send_json({"req_id": rid, "msg_type": "balance", "balance": {"balance": 1000.0}})
            elif "sell" in data:
                sell_rpc_count += 1
                await asyncio.sleep(0.05)
                await ws.send_json(
                    {"req_id": rid, "error": {"code": "ContractExpired", "message": "The contract has expired."}}
                )
            elif data.get("proposal_open_contract") == 1:
                await ws.send_json(
                    {
                        "req_id": rid,
                        "proposal_open_contract": {
                            "contract_id": 24864946539,
                            "is_sold": 1,
                            "status": "lost",
                            "sell_price": 0.0,
                            "profit": -5.0,
                            "exit_tick": 5529.0,
                        },
                    }
                )
        return ws

    app = web.Application()
    app.router.add_get("/ws", ws_handler)
    server = await start_app(app)
    ex = DerivMultiplierExecutor(
        DerivSettings(api_token="tok", ws_trading_url=f"{server.ws_url}/ws", account_type="demo"),
        ExecutionSettings(trading_mode=TradingMode.DEMO),
    )
    t = asyncio.create_task(ex.run_forever())
    try:
        for _ in range(40):
            if ex.connected:
                break
            await asyncio.sleep(0.05)
        # Concurrent double sell_contract calls MUST issue only 1 sell RPC!
        r1, r2 = await asyncio.gather(
            ex.sell_contract("24864946539"),
            ex.sell_contract("24864946539"),
        )
        r3 = await ex.sell_contract("24864946539")
        assert sell_rpc_count == 1
        assert r1 is not None and r1.already_closed is True and r1.profit_usd == pytest.approx(-5.0)
        assert r2 is not None and r2.already_closed is True
        assert r3 is not None and r3.already_closed is True
    finally:
        ex.stop()
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t


async def test_bug4_reconcile_and_be_tighten_broker_sl_even_without_min_sl(start_app, tmp_path: Path) -> None:
    update_calls: list[dict[str, Any]] = []

    async def ws_handler(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        async for msg in ws:
            data = json.loads(msg.data)
            rid = data.get("req_id")
            if "authorize" in data:
                await ws.send_json({"req_id": rid, "authorize": {"loginid": "DOT1", "is_virtual": 1, "balance": 1000.0}})
            elif data.get("balance") == 1:
                await ws.send_json({"req_id": rid, "msg_type": "balance", "balance": {"balance": 1000.0}})
            elif data.get("portfolio") == 1:
                await ws.send_json({"req_id": rid, "portfolio": {"contracts": [{"contract_id": 88001}]}})
            elif data.get("proposal_open_contract") == 1:
                await ws.send_json(
                    {
                        "req_id": rid,
                        "subscription": {"id": "sub-88001"},
                        "proposal_open_contract": {
                            "contract_id": 88001,
                            "underlying_symbol": "CRASH900",
                            "entry_spot": 15000.0,
                            "current_spot": 15050.0,
                            "profit": 5.0,
                            "is_sold": 0,
                            "status": "open",
                        },
                    }
                )
            elif data.get("contract_update") == 1:
                update_calls.append(dict(data))
                sl_val = float((data.get("limit_order") or {}).get("stop_loss") or 0.0)
                if sl_val < 0.25:
                    await ws.send_json(
                        {"req_id": rid, "error": {"message": "Stop loss must be between 0.25 and 5.00"}}
                    )
                else:
                    await ws.send_json({"req_id": rid, "contract_update": {"stop_loss": sl_val}})
        return ws

    app = web.Application()
    app.router.add_get("/ws", ws_handler)
    server = await start_app(app)

    repo = SQLiteRepository(str(tmp_path / "sl.db"), backup_dir=str(tmp_path / "bkp"))
    presets = PresetRegistry(profile_dir=None)
    exec_cfg = ExecutionSettings(trading_mode=TradingMode.DEMO, restore_open_positions=True)

    p = Position(
        position_id="pos-sl-1",
        symbol="CRASH900",
        display_name="Crash 900",
        direction=Direction.BUY,
        entry_price=15000.0,
        entry_time=time.time() - 300,
        stake_usd=5.0,
        multiplier=200,
        atr_at_entry=20.0,
        initial_stop_price=14970.0,
        current_stop_price=15005.0,
        ref_target_price=15060.0,
        active_trail_price=15005.0,
        signal_reason="PB",
        status=PositionStatus.OPEN,
        lifecycle_stage=LifecycleStage.BREAKEVEN,
        break_even_active=True,
        is_live_execution=True,
        execution_mode=ExecutionMode.DERIV_MULTIPLIER_DEMO,
        trading_mode="DEMO",
        deriv_contract_id="88001",
    )
    repo.persist_position_and_event(p)
    repo.upsert_multiplier_contract(
        MultiplierContract(
            contract_id="88001",
            position_id="pos-sl-1",
            symbol="CRASH900",
            direction=Direction.BUY,
            contract_type="MULTUP",
            trading_mode="DEMO",
            leg_type=ContractLegType.SINGLE,
            stack_index=1,
            multiplier=200,
            stake_usd=5.0,
            entry_spot=15000.0,
            initial_stop_price=14970.0,
            current_stop_price=15005.0,
            target_price=15060.0,
            initial_risk_distance=30.0,
            native_sl_usd=2.0,
            min_sl_usd=None,  # Unknown min SL!
            virtual_sl_price=15005.0,
            break_even_active=True,
            status="OPEN",
        )
    )

    ex = DerivMultiplierExecutor(
        DerivSettings(api_token="tok", ws_trading_url=f"{server.ws_url}/ws", account_type="demo"),
        exec_cfg,
    )
    pm = PositionManager(repo, presets, exec_cfg, live_executor=ex)
    pm.restore_open_positions()
    t = asyncio.create_task(ex.run_forever())
    try:
        for _ in range(40):
            if ex.connected:
                break
            await asyncio.sleep(0.05)
        await pm.reconcile_live_contracts()
        # First attempt used 0.10 fallback, parsed min 0.25 from broker error, retried with 0.25!
        assert len(update_calls) == 2
        assert pm.live_contracts["88001"].min_sl_usd == pytest.approx(0.25)
        assert pm.live_contracts["88001"].native_sl_usd == pytest.approx(0.25)
    finally:
        ex.stop()
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t


async def test_bug5_closed_market_reopen_cached_and_not_spammed(start_app) -> None:
    assert parse_market_reopen_epoch("This market is presently closed. Market will open at 2026-12-28 07:00:00.") is not None
    assert parse_market_reopen_epoch("No timestamp here") is None

    otc_attempts = 0
    base_epoch = 1704067200

    async def ws_handler(request: web.Request) -> web.WebSocketResponse:
        nonlocal otc_attempts
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        async for msg in ws:
            data = json.loads(msg.data)
            rid = data.get("req_id")
            if data.get("active_symbols") == "brief":
                await ws.send_json(
                    {
                        "req_id": rid,
                        "active_symbols": [
                            {"underlying_symbol": "OTC_SSMI", "underlying_symbol_name": "Swiss 20", "market": "indices", "submarket": "europe_OTC", "pip_size": 0.1, "exchange_is_open": 1},
                            {"underlying_symbol": "R_10", "underlying_symbol_name": "Vol 10", "market": "synthetic_index", "submarket": "random_index", "pip_size": 0.01, "exchange_is_open": 1},
                        ],
                    }
                )
            elif "ticks_history" in data:
                sym = data["ticks_history"]
                if sym == "OTC_SSMI":
                    otc_attempts += 1
                    await ws.send_json(
                        {
                            "req_id": rid,
                            "error": {
                                "message": "This market is presently closed. Market will open at 2030-01-01 08:00:00."
                            },
                        }
                    )
                else:
                    candles = [
                        {"epoch": base_epoch + i * 300, "open": 100 + i, "high": 101 + i, "low": 99 + i, "close": 100.5 + i}
                        for i in range(25)
                    ]
                    await ws.send_json({"req_id": rid, "candles": candles})
            elif data.get("ping") == 1:
                await ws.send_json({"pong": 1})
        return ws

    app = web.Application()
    app.router.add_get("/ws", ws_handler)
    server = await start_app(app)
    pool = DerivMarketDataPool(
        DerivSettings(
            ws_public_url=f"{server.ws_url}/ws",
            ws_pool_size=1,
            history_bars=25,
            subscribe_global_pace_sec=0.01,
            resubscribe_interval_sec=1.0,
            ping_interval_sec=5.0,
        ),
        PresetRegistry(profile_dir=None),
    )
    t = asyncio.create_task(pool.run_forever())
    try:
        await asyncio.sleep(2.5)  # would have fired 2+ resubscribe sweeps before fix!
        assert otc_attempts == 1
        assert pool.shards[0].status_dict()["symbols_market_closed"] == 1
    finally:
        pool.stop()
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t


def test_bug6_bridge_host_defaults_to_localhost(monkeypatch: pytest.MonkeyPatch) -> None:
    assert BridgeSettings().host == "127.0.0.1"
    monkeypatch.delenv("BRIDGE_HOST", raising=False)
    monkeypatch.delenv("API_HOST", raising=False)
    s = load_settings(env_file="__nonexistent__.env", yaml_file="__nonexistent__.yaml")
    assert s.bridge.host == "127.0.0.1"
    monkeypatch.setenv("BRIDGE_HOST", "0.0.0.0")
    s2 = load_settings(env_file="__nonexistent__.env", yaml_file="__nonexistent__.yaml")
    assert s2.bridge.host == "0.0.0.0"

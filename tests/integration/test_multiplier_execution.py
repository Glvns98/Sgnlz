"""Integration tests for DerivMultiplierExecutor, split-ticket partials, Virtual-SL, stacking & recovery."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import pytest
from aiohttp import web

from backend.config.presets import PresetRegistry
from backend.config.settings import DerivSettings, ExecutionSettings
from backend.core.enums import (
    ContractLegType,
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
    MultiplierContract,
)
from backend.execution.multiplier_executor import (
    DerivMultiplierExecutor,
    LiveExecutionDisabledError,
)
from backend.market_data.multiplier_specs import MultiplierSpecStore, SymbolMultiplierSpec
from backend.positions.manager import PositionManager
from backend.signals.engine import SignalEngine
from backend.storage.repository import SQLiteRepository


class MockDerivBroker:
    """In-memory mock Deriv trading WebSocket implementing full Multiplier lifecycle."""

    def __init__(self, *, is_virtual: int = 1, balance: float = 10000.0, spot: float = 100.0) -> None:
        self.is_virtual = is_virtual
        self.balance = balance
        self.spot = spot
        self.next_cid = 50001
        self.proposals: dict[str, dict[str, Any]] = {}
        self.contracts: dict[str, dict[str, Any]] = {}
        self.update_calls: list[dict[str, Any]] = []
        self.sell_calls: list[dict[str, Any]] = []
        self.buy_calls: list[dict[str, Any]] = []
        self.active_ws: web.WebSocketResponse | None = None

    async def push_poc(self, contract_id: str, spot: float, *, profit: float | None = None, is_sold: int = 0, status: str = "open") -> None:
        c = self.contracts[contract_id]
        c["current_spot"] = spot
        if profit is None:
            mult = int(c["multiplier"])
            stake = float(c["stake"])
            entry = float(c["entry_spot"])
            sign = 1.0 if c["contract_type"] == "MULTUP" else -1.0
            profit = round(sign * stake * mult * ((spot - entry) / entry), 2)
        c["profit"] = profit
        c["is_sold"] = is_sold
        c["status"] = status
        if is_sold:
            c["exit_tick"] = spot
        if self.active_ws and not self.active_ws.closed:
            await self.active_ws.send_json(
                {
                    "msg_type": "proposal_open_contract",
                    "subscription": {"id": f"sub-{contract_id}"},
                    "proposal_open_contract": dict(c),
                }
            )

    async def ws_handler(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.active_ws = ws
        async for msg in ws:
            data = json.loads(msg.data)
            rid = data.get("req_id")
            if "authorize" in data:
                await ws.send_json(
                    {
                        "req_id": rid,
                        "authorize": {
                            "loginid": "DOT123456" if self.is_virtual else "ROT987654",
                            "is_virtual": self.is_virtual,
                            "balance": self.balance,
                            "currency": "USD",
                        },
                    }
                )
            elif data.get("balance") == 1:
                await ws.send_json(
                    {
                        "req_id": rid,
                        "msg_type": "balance",
                        "balance": {"balance": self.balance, "currency": "USD"},
                    }
                )
            elif data.get("portfolio") == 1:
                open_list = [
                    {"contract_id": int(cid), "symbol": c["underlying_symbol"]}
                    for cid, c in self.contracts.items()
                    if c["is_sold"] == 0
                ]
                await ws.send_json({"req_id": rid, "portfolio": {"contracts": open_list}})
            elif data.get("proposal") == 1:
                pid = f"prop-{len(self.proposals) + 1}"
                stake = float(data["amount"])
                lo = data.get("limit_order") or {}
                self.proposals[pid] = {
                    "id": pid,
                    "symbol": data["underlying_symbol"],
                    "contract_type": data["contract_type"],
                    "multiplier": int(data["multiplier"]),
                    "stake": stake,
                    "ask_price": stake,
                    "spot": self.spot,
                    "commission": 0.20,
                    "limit_order": lo,
                }
                await ws.send_json(
                    {
                        "req_id": rid,
                        "msg_type": "proposal",
                        "proposal": {
                            "id": pid,
                            "ask_price": stake,
                            "spot": self.spot,
                            "commission": 0.20,
                            "contract_details": {"minimum_stake": "1.00", "maximum_stake": "1000.00"},
                            "validation_params": {
                                "stake": {"min": "1.00", "max": "1000.00"},
                                "stop_loss": {"min": "0.25", "max": f"{stake:.2f}"},
                                "take_profit": {"min": "0.10", "max": "500.00"},
                            },
                        },
                    }
                )
            elif "buy" in data:
                pid = str(data["buy"])
                prop = self.proposals[pid]
                cid = str(self.next_cid)
                self.next_cid += 1
                self.buy_calls.append({"contract_id": cid, **prop})
                self.contracts[cid] = {
                    "contract_id": int(cid),
                    "underlying_symbol": prop["symbol"],
                    "contract_type": prop["contract_type"],
                    "multiplier": prop["multiplier"],
                    "stake": prop["stake"],
                    "entry_spot": prop["spot"],
                    "current_spot": prop["spot"],
                    "profit": 0.0,
                    "is_sold": 0,
                    "status": "open",
                    "limit_order": dict(prop["limit_order"]),
                }
                await ws.send_json(
                    {
                        "req_id": rid,
                        "buy": {
                            "contract_id": int(cid),
                            "buy_price": prop["stake"],
                            "balance_after": self.balance - prop["stake"],
                        },
                    }
                )
            elif data.get("proposal_open_contract") == 1:
                cid = str(data["contract_id"])
                c = self.contracts.get(cid)
                if c is None:
                    await ws.send_json({"req_id": rid, "error": {"message": "Contract not found"}})
                else:
                    resp: dict[str, Any] = {
                        "req_id": rid,
                        "msg_type": "proposal_open_contract",
                        "proposal_open_contract": dict(c),
                    }
                    if data.get("subscribe") == 1:
                        resp["subscription"] = {"id": f"sub-{cid}"}
                    await ws.send_json(resp)
            elif data.get("contract_update") == 1:
                self.update_calls.append(dict(data))
                lo = data.get("limit_order") or {}
                sl = lo.get("stop_loss")
                if sl is not None and float(sl) <= 0:
                    await ws.send_json(
                        {"req_id": rid, "error": {"message": "Stop loss must be positive"}}
                    )
                else:
                    cid = str(data["contract_id"])
                    if cid in self.contracts:
                        self.contracts[cid]["limit_order"] = lo
                    await ws.send_json({"req_id": rid, "contract_update": {"stop_loss": lo}})
            elif "sell" in data:
                self.sell_calls.append(dict(data))
                cid = str(data["sell"])
                c = self.contracts.get(cid)
                if c is None or c["is_sold"] == 1:
                    await ws.send_json({"req_id": rid, "error": {"message": "Contract already sold"}})
                else:
                    c["is_sold"] = 1
                    c["status"] = "sold"
                    c["exit_tick"] = c["current_spot"]
                    await ws.send_json(
                        {
                            "req_id": rid,
                            "sell": {
                                "contract_id": int(cid),
                                "sold_for": c["stake"] + c["profit"],
                                "profit": c["profit"],
                                "exit_tick": c["current_spot"],
                                "balance_after": self.balance + c["profit"],
                            },
                        }
                    )
            elif "forget" in data:
                await ws.send_json({"req_id": rid, "forget": 1})
            elif data.get("ping") == 1:
                await ws.send_json({"pong": 1})
        return ws


def _make_meta(sym: str) -> InstrumentMeta:
    return InstrumentMeta(
        symbol=sym,
        display_name=sym,
        category=MarketCategory.VOLATILITY_INDICES,
        category_label="Volatility Indices",
        channel_slug="volatility-indices",
        pip_size=0.01,
        pip_decimals=2,
        preset_id="volatility_indices",
    )


def _make_snap(epoch: int, close: float, sig_type: SignalType = SignalType.PB, atr: float = 2.0) -> IndicatorSnapshot:
    return IndicatorSnapshot(
        epoch=epoch,
        bar_index=50,
        open=close,
        high=close + 0.5,
        low=close - 0.5,
        close=close,
        volume=0.0,
        baseline=close - 0.5,
        atr=atr,
        raw_upper=close + 5,
        raw_lower=close - 5,
        final_upper=close + 5,
        final_lower=close - 5,
        active_trail=close - 5,
        trend_dir=1,
        prev_trend_dir=-1,
        er=0.5,
        chop=35.0,
        is_trending=True,
        in_session=True,
        htf_close=close + 1,
        htf_ema=close - 1,
        htf_ema_prev=close - 2,
        htf_bias="BULL",
        htf_bull=True,
        htf_bear=False,
        vwap=None,
        vwap_bull=True,
        vwap_bear=True,
        rvol=1.0,
        has_vol=False,
        vol_pass=True,
        ref_stop_dist=1.5 * atr,  # 3.0
        ref_tgt_dist=3.0 * atr,   # 6.0
        signal_direction=Direction.BUY,
        signal_type=sig_type,
        signal_reason="Test",
        ready=True,
    )


def _make_store(specs: list[SymbolMultiplierSpec]) -> MultiplierSpecStore:
    s = MultiplierSpecStore()
    s.specs = {sp.symbol: sp for sp in specs}
    s._rebuild_index()
    return s


async def test_execution_mode_safety_guards_and_virtual_enforcement(start_app) -> None:
    # PAPER disables execution
    p_exec = DerivMultiplierExecutor(
        DerivSettings(api_token="pat_1", app_id="app1"),
        ExecutionSettings(trading_mode=TradingMode.PAPER),
    )
    assert p_exec.is_execution_enabled is False
    with pytest.raises(LiveExecutionDisabledError):
        await p_exec.open_multiplier_order(
            symbol="1HZ50V", direction="BUY", stake=10.0, multiplier=400, entry_price=100.0, sl_distance=3.0
        )

    # LIVE without double lock is blocked
    l_exec = DerivMultiplierExecutor(
        DerivSettings(api_token="pat_1", app_id="app1"),
        ExecutionSettings(trading_mode=TradingMode.LIVE, live_execution_authorized=False),
    )
    assert l_exec.is_execution_enabled is False

    # DEMO rejects real (non-virtual) account
    real_broker = MockDerivBroker(is_virtual=0)
    app = web.Application()
    app.router.add_get("/ws", real_broker.ws_handler)
    server = await start_app(app)
    d_exec = DerivMultiplierExecutor(
        DerivSettings(api_token="tok", ws_trading_url=f"{server.ws_url}/ws", account_type="demo"),
        ExecutionSettings(trading_mode=TradingMode.DEMO),
    )
    assert d_exec.is_execution_enabled is True
    task = asyncio.create_task(d_exec.run_forever())
    await asyncio.sleep(0.25)
    assert d_exec.connected is False  # safety abort prevented connecting to real account
    d_exec.stop()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_split_ticket_partial_2step_virtual_sl_and_v3_filter(start_app, tmp_path: Path) -> None:
    broker = MockDerivBroker(is_virtual=1, balance=1000.0, spot=100.0)
    app = web.Application()
    app.router.add_get("/ws", broker.ws_handler)
    server = await start_app(app)

    repo = SQLiteRepository(str(tmp_path / "m.db"), backup_dir=str(tmp_path / "bkp"))
    presets = PresetRegistry(profile_dir=None)
    presets.update(
        "volatility_indices",
        {
            "step1_trigger_r": 0.4,
            "step1_stop_r": -0.5,
            "breakeven_r": 0.8,
            "breakeven_offset_r": 0.05,
            "partial_r": 1.0,
            "partial_pct": 50.0,
            "rr_target": 2.0,
            "max_stack": 2,
        },
    )
    # Mark volatility_indices as CONFIRMED for 1HZ50V override; keep R_100 non-CONFIRMED
    v50 = presets.get("volatility_indices")
    v50.validation_status = ValidationStatus.CONFIRMED
    v50.config_version = "validated_v3_gross"
    v50.preset_id = "1HZ50V"
    presets.upsert(v50)

    specs = _make_store(
        [
            SymbolMultiplierSpec(
                symbol="1HZ50V",
                multipliers_supported=True,
                available_multipliers=[80, 200, 400, 600, 800],
                selected_mid_multiplier=400,
                min_stake=1.0,
                max_stake=1000.0,
            ),
            SymbolMultiplierSpec(
                symbol="R_100",
                multipliers_supported=True,
                available_multipliers=[40, 100, 200, 300, 400],
                selected_mid_multiplier=200,
                min_stake=1.0,
                max_stake=1000.0,
            ),
        ]
    )

    exec_cfg = ExecutionSettings(
        trading_mode=TradingMode.DEMO,
        trade_only_confirmed_v3=True,
        base_stake_usd=10.0,
        max_daily_loss_usd=50.0,
        max_concurrent_contracts=4,
    )
    deriv_cfg = DerivSettings(
        api_token="tok",
        ws_trading_url=f"{server.ws_url}/ws",
        account_type="demo",
    )

    events_seen: list[str] = []
    pos_mgr: PositionManager

    async def on_evt(_p, e) -> None:
        events_seen.append(e.event_type)

    executor = DerivMultiplierExecutor(
        deriv_cfg,
        exec_cfg,
        multiplier_specs=specs,
        on_contract_update=lambda poc: pos_mgr.on_contract_update(poc),
    )
    pos_mgr = PositionManager(
        repo,
        presets,
        exec_cfg,
        multiplier_specs=specs,
        live_executor=executor,
        on_event=on_evt,
    )
    sig_eng = SignalEngine(repo, presets)

    task = asyncio.create_task(executor.run_forever())
    try:
        for _ in range(40):
            if executor.connected:
                break
            await asyncio.sleep(0.05)
        assert executor.connected is True

        # 1. Non-CONFIRMED symbol (R_100) must fall back to PAPER (0 broker buys)
        s_unconf = await sig_eng.evaluate_snapshot(
            _make_meta("R_100"),
            Candle(epoch=1704067200, open=100, high=101, low=99, close=100, is_closed=True),
            _make_snap(1704067200, 100.0, SignalType.FLIP),
        )
        p_unconf = await pos_mgr.handle_signal(s_unconf, _make_meta("R_100"))
        assert p_unconf is not None and p_unconf.is_live_execution is False
        assert len(broker.buy_calls) == 0

        # 2. CONFIRMED symbol (1HZ50V) opens SPLIT_TICKET (2 contracts x400, $5 each)
        # Use realistic ATR=0.12 (risk=0.18 = 0.18% move -> 1R=$3.60+$0.20=$3.80 < $5 stake!)
        s_conf = await sig_eng.evaluate_snapshot(
            _make_meta("1HZ50V"),
            Candle(epoch=1704067500, open=100, high=100.1, low=99.9, close=100, is_closed=True),
            _make_snap(1704067500, 100.0, SignalType.FLIP, atr=0.12),
        )
        pos = await pos_mgr.handle_signal(s_conf, _make_meta("1HZ50V"))
        assert pos is not None
        assert pos.is_live_execution is True
        assert pos.leg_mode == "SPLIT_TICKET"
        assert pos.multiplier == 400
        assert len(broker.buy_calls) == 2
        assert all(b["multiplier"] == 400 and b["stake"] == 5.0 for b in broker.buy_calls)
        cid_a, cid_b = broker.buy_calls[0]["contract_id"], broker.buy_calls[1]["contract_id"]

        # 3. Same-direction PB BEFORE BE lock MUST be blocked (<= 1.0R risk invariant)
        s_pb1 = await sig_eng.evaluate_snapshot(
            _make_meta("1HZ50V"),
            Candle(epoch=1704067800, open=100.05, high=100.1, low=100.0, close=100.05, is_closed=True),
            _make_snap(1704067800, 100.05, SignalType.PB, atr=0.12),
        )
        assert await pos_mgr.handle_signal(s_pb1, _make_meta("1HZ50V")) is None

        # 4. Tick +0.45R (100.081) triggers 2-step defense -> native `contract_update` called!
        await broker.push_poc(cid_a, 100.081)
        await asyncio.sleep(0.15)
        assert len(broker.update_calls) >= 1
        assert pos.current_stop_price == pytest.approx(99.91)  # -0.50R

        # 5. Tick +0.85R (100.153) triggers BE lock (+0.05R = 100.009)
        await broker.push_poc(cid_b, 100.153)
        await asyncio.sleep(0.15)
        assert pos.break_even_active is True
        assert pos.current_stop_price == pytest.approx(100.009)
        mc_b = pos_mgr.live_contracts[cid_b]
        assert mc_b.virtual_sl_price == pytest.approx(100.009)

        # 6. Now Stack #2 PB MUST be allowed (Leg 1 is BE-locked!)
        s_pb2 = await sig_eng.evaluate_snapshot(
            _make_meta("1HZ50V"),
            Candle(epoch=1704068100, open=100.15, high=100.2, low=100.1, close=100.15, is_closed=True),
            _make_snap(1704068100, 100.15, SignalType.PB, atr=0.12),
        )
        pos2 = await pos_mgr.handle_signal(s_pb2, _make_meta("1HZ50V"))
        assert pos2 is not None and pos2.stack_index == 2
        assert len(pos_mgr.active_stacks["1HZ50V"]) == 2

        # 7. Ticket A hits TP1 (+1.0R -> 100.18) via POC close; Ticket B stays open
        await broker.push_poc(cid_a, 100.18, profit=3.40, is_sold=1, status="won")
        await asyncio.sleep(0.15)
        assert pos_mgr.live_contracts[cid_a].status == "CLOSED"
        assert pos_mgr.live_contracts[cid_b].status == "OPEN"
        assert pos.partial_stage == 1

        # 8. Price drops back below locked BE (+0.05R = 100.009) -> Virtual-SL immediately fires `sell`!
        sells_before = len(broker.sell_calls)
        await broker.push_poc(cid_b, 100.005, profit=0.10, is_sold=0)
        for _ in range(40):
            if (
                len(broker.sell_calls) >= sells_before + 1
                and pos_mgr.live_contracts[cid_b].status == "CLOSED"
                and pos.status == PositionStatus.CLOSED
            ):
                break
            await asyncio.sleep(0.05)
        assert len(broker.sell_calls) == sells_before + 1
        assert str(broker.sell_calls[-1]["sell"]) == cid_b
        assert pos_mgr.live_contracts[cid_b].status == "CLOSED"
        assert pos.status == PositionStatus.CLOSED
        assert pos.exit_reason_code in (ExitReason.PROTECTED_STOP.value, ExitReason.BREAKEVEN_STOP.value)
    finally:
        executor.stop()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


async def test_min_stake_fallback_single_and_daily_loss_cap(start_app, tmp_path: Path) -> None:
    broker = MockDerivBroker(is_virtual=1, balance=1000.0, spot=100.0)
    app = web.Application()
    app.router.add_get("/ws", broker.ws_handler)
    server = await start_app(app)

    repo = SQLiteRepository(str(tmp_path / "cap.db"), backup_dir=str(tmp_path / "bkp"))
    presets = PresetRegistry(profile_dir=None)
    v50 = presets.get("volatility_indices")
    v50.validation_status = ValidationStatus.CONFIRMED
    v50.config_version = "validated_v3_gross"
    v50.preset_id = "1HZ50V"
    v50.partial_r = 1.0
    v50.partial_pct = 25.0  # 25% of $2 = $0.50 < min_stake $1.00 -> SINGLE fallback!
    presets.upsert(v50)

    specs = _make_store(
        [
            SymbolMultiplierSpec(
                symbol="1HZ50V",
                multipliers_supported=True,
                available_multipliers=[80, 200, 400],
                selected_mid_multiplier=200,
                min_stake=1.0,
                max_stake=1000.0,
            )
        ]
    )
    exec_cfg = ExecutionSettings(
        trading_mode=TradingMode.DEMO,
        trade_only_confirmed_v3=True,
        base_stake_usd=2.0,
        max_daily_loss_usd=10.0,
    )
    executor = DerivMultiplierExecutor(
        DerivSettings(api_token="tok", ws_trading_url=f"{server.ws_url}/ws", account_type="demo"),
        exec_cfg,
        multiplier_specs=specs,
    )
    pos_mgr = PositionManager(repo, presets, exec_cfg, multiplier_specs=specs, live_executor=executor)
    sig_eng = SignalEngine(repo, presets)

    task = asyncio.create_task(executor.run_forever())
    try:
        for _ in range(40):
            if executor.connected:
                break
            await asyncio.sleep(0.05)

        s1 = await sig_eng.evaluate_snapshot(
            _make_meta("1HZ50V"),
            Candle(epoch=1704067200, open=100, high=101, low=99, close=100, is_closed=True),
            _make_snap(1704067200, 100.0, SignalType.FLIP),
        )
        p1 = await pos_mgr.handle_signal(s1, _make_meta("1HZ50V"))
        assert p1 is not None and p1.is_live_execution is True
        assert p1.leg_mode == "SINGLE"
        assert len(broker.buy_calls) == 1

        # Simulate daily loss breaching -$10.00 cap
        repo.upsert_multiplier_contract(
            MultiplierContract(
                contract_id="loss-1",
                position_id=p1.position_id,
                symbol="1HZ50V",
                direction=Direction.BUY,
                contract_type="MULTUP",
                trading_mode="DEMO",
                leg_type=ContractLegType.SINGLE,
                stack_index=1,
                multiplier=200,
                stake_usd=15.0,
                entry_spot=100.0,
                initial_stop_price=97.0,
                current_stop_price=97.0,
                target_price=None,
                initial_risk_distance=3.0,
                status="CLOSED",
                realized_pnl_usd=-12.50,
                closed_at=time.time(),
            )
        )
        # Next signal must NOT place another broker buy!
        s2 = await sig_eng.evaluate_snapshot(
            _make_meta("1HZ50V"),
            Candle(epoch=1704067500, open=100, high=101, low=99, close=100, is_closed=True),
            _make_snap(1704067500, 100.0, SignalType.PB),
        )
        buys_before = len(broker.buy_calls)
        await pos_mgr.handle_signal(s2, _make_meta("1HZ50V"))
        assert len(broker.buy_calls) == buys_before
    finally:
        executor.stop()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


async def test_crash_recovery_resubscribes_open_and_reconciles_offline_closed(start_app, tmp_path: Path) -> None:
    broker = MockDerivBroker(is_virtual=1, balance=1000.0, spot=102.0)
    # Seed broker with 1 OPEN contract (70001) and 1 offline-CLOSED contract (70002)
    broker.contracts["70001"] = {
        "contract_id": 70001,
        "underlying_symbol": "1HZ50V",
        "contract_type": "MULTUP",
        "multiplier": 400,
        "stake": 5.0,
        "entry_spot": 100.0,
        "current_spot": 102.0,
        "profit": 4.0,
        "is_sold": 0,
        "status": "open",
    }
    broker.contracts["70002"] = {
        "contract_id": 70002,
        "underlying_symbol": "1HZ50V",
        "contract_type": "MULTUP",
        "multiplier": 400,
        "stake": 5.0,
        "entry_spot": 100.0,
        "current_spot": 104.0,
        "exit_tick": 104.0,
        "profit": 8.0,
        "is_sold": 1,
        "status": "won",
    }
    app = web.Application()
    app.router.add_get("/ws", broker.ws_handler)
    server = await start_app(app)

    db_path = str(tmp_path / "rec.db")
    repo = SQLiteRepository(db_path, backup_dir=str(tmp_path / "bkp"))
    presets = PresetRegistry(profile_dir=None)
    exec_cfg = ExecutionSettings(trading_mode=TradingMode.DEMO, restore_open_positions=True)

    # Persist parent open position + 2 multiplier contracts before simulated restart
    from backend.core.models import Position

    p_open = Position(
        position_id="pos-rec-1",
        symbol="1HZ50V",
        display_name="Vol 50 (1s)",
        direction=Direction.BUY,
        entry_price=100.0,
        entry_time=time.time() - 600,
        stake_usd=10.0,
        multiplier=400,
        atr_at_entry=2.0,
        initial_stop_price=97.0,
        current_stop_price=100.15,
        ref_target_price=106.0,
        active_trail_price=100.15,
        signal_reason="Test",
        status=PositionStatus.OPEN,
        execution_mode=ExecutionMode.DERIV_MULTIPLIER_DEMO,
        is_live_execution=True,
        break_even_active=True,
        deriv_contract_id="70001",
        trading_mode="DEMO",
        leg_mode="SPLIT_TICKET",
    )
    repo.persist_position_and_event(p_open)
    for cid, ltype in (("70001", ContractLegType.RUNNER_LEG), ("70002", ContractLegType.PARTIAL_LEG)):
        repo.upsert_multiplier_contract(
            MultiplierContract(
                contract_id=cid,
                position_id="pos-rec-1",
                symbol="1HZ50V",
                direction=Direction.BUY,
                contract_type="MULTUP",
                trading_mode="DEMO",
                leg_type=ltype,
                stack_index=1,
                multiplier=400,
                stake_usd=5.0,
                entry_spot=100.0,
                initial_stop_price=97.0,
                current_stop_price=100.15,
                target_price=106.0,
                initial_risk_distance=3.0,
                virtual_sl_price=100.15,
                break_even_active=True,
                status="OPEN",
            )
        )

    # Simulate restart with brand new PositionManager & Executor
    pos_mgr2: PositionManager
    executor2 = DerivMultiplierExecutor(
        DerivSettings(api_token="tok", ws_trading_url=f"{server.ws_url}/ws", account_type="demo"),
        exec_cfg,
        on_contract_update=lambda poc: pos_mgr2.on_contract_update(poc),
    )
    pos_mgr2 = PositionManager(repo, presets, exec_cfg, live_executor=executor2)
    assert pos_mgr2.restore_open_positions() == 1
    assert set(pos_mgr2.live_contracts.keys()) == {"70001", "70002"}

    task = asyncio.create_task(executor2.run_forever())
    try:
        for _ in range(40):
            if executor2.connected:
                break
            await asyncio.sleep(0.05)
        rec = await pos_mgr2.reconcile_live_contracts()
        assert rec == {"resubscribed": 1, "reconciled_closed": 1}
        assert len(broker.buy_calls) == 0  # NO double-buying on restart!
        assert repo.get_multiplier_contract("70002").status == "CLOSED"
        assert repo.get_multiplier_contract("70002").realized_pnl_usd == pytest.approx(8.0)
        assert pos_mgr2.live_contracts["70001"].status == "OPEN"
        assert pos_mgr2.live_contracts["70001"].virtual_sl_price == pytest.approx(100.15)
    finally:
        executor2.stop()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


async def test_sell_contract_derives_exact_pnl_when_broker_omits_profit(start_app) -> None:
    """Matches real Deriv New Options API `sell` payload which omits `profit` (sold_for - buy_price)."""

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
            elif data.get("proposal") == 1:
                await ws.send_json(
                    {
                        "req_id": rid,
                        "proposal": {
                            "id": "p-pnl",
                            "ask_price": 10.0,
                            "spot": 100.0,
                            "commission": 1.22,
                            "validation_params": {
                                "stake": {"min": "1.00", "max": "1000.00"},
                                "stop_loss": {"min": "1.23", "max": "10.00"},
                                "take_profit": {"min": "0.10", "max": "500.00"},
                            },
                        },
                    }
                )
            elif "buy" in data:
                await ws.send_json({"req_id": rid, "buy": {"contract_id": 99001, "buy_price": 10.0, "balance_after": 990.0}})
            elif data.get("proposal_open_contract") == 1:
                await ws.send_json(
                    {
                        "req_id": rid,
                        "subscription": {"id": "sub-99001"},
                        "proposal_open_contract": {"contract_id": 99001, "entry_spot": 100.0, "is_sold": 0, "status": "open"},
                    }
                )
            elif "sell" in data:
                # Omit `profit` field just like live Deriv New Options API
                await ws.send_json({"req_id": rid, "sell": {"contract_id": 99001, "sold_for": 8.33, "balance_after": 998.33}})
            elif "forget" in data:
                await ws.send_json({"req_id": rid, "forget": 1})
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
        rcpt = await ex.open_multiplier_order(
            symbol="1HZ50V", direction="BUY", stake=10.0, multiplier=400, entry_price=100.0, sl_distance=0.2
        )
        assert rcpt is not None
        sell = await ex.sell_contract(rcpt.contract_id)
        assert sell is not None
        assert sell.sold_for == pytest.approx(8.33)
        assert sell.profit_usd == pytest.approx(-1.67)
    finally:
        ex.stop()
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t


async def test_zero_limits_disable_daily_loss_and_concurrency_barriers(start_app, tmp_path: Path) -> None:
    """max_daily_loss_usd=0, max_concurrent_contracts=0, max_concurrent_positions=0 impose no barriers."""
    broker = MockDerivBroker(is_virtual=1, balance=1000.0, spot=100.0)
    app = web.Application()
    app.router.add_get("/ws", broker.ws_handler)
    server = await start_app(app)

    repo = SQLiteRepository(str(tmp_path / "nolim.db"), backup_dir=str(tmp_path / "bkp"))
    presets = PresetRegistry(profile_dir=None)
    syms = ["1HZ50V", "1HZ30V", "R_10"]
    specs_list: list[SymbolMultiplierSpec] = []
    for sym in syms:
        p = presets.get("volatility_indices")
        p.validation_status = ValidationStatus.CONFIRMED
        p.config_version = "validated_v3_gross"
        p.preset_id = sym
        p.partial_r = 0.0
        p.partial_pct = 0.0
        presets.upsert(p)
        specs_list.append(
            SymbolMultiplierSpec(
                symbol=sym,
                multipliers_supported=True,
                available_multipliers=[100, 200, 400],
                selected_mid_multiplier=200,
                min_stake=1.0,
                max_stake=1000.0,
            )
        )
    specs = _make_store(specs_list)
    exec_cfg = ExecutionSettings(
        trading_mode=TradingMode.DEMO,
        trade_only_confirmed_v3=True,
        base_stake_usd=5.0,
        max_daily_loss_usd=0.0,
        max_concurrent_positions=0,
        max_concurrent_contracts=0,
    )
    executor = DerivMultiplierExecutor(
        DerivSettings(api_token="tok", ws_trading_url=f"{server.ws_url}/ws", account_type="demo"),
        exec_cfg,
        multiplier_specs=specs,
    )
    pos_mgr = PositionManager(repo, presets, exec_cfg, multiplier_specs=specs, live_executor=executor)
    sig_eng = SignalEngine(repo, presets)

    task = asyncio.create_task(executor.run_forever())
    try:
        for _ in range(40):
            if executor.connected:
                break
            await asyncio.sleep(0.05)
        assert executor.connected is True

        # Open first position and record a large prior daily loss (-$999)
        s0 = await sig_eng.evaluate_snapshot(
            _make_meta("1HZ50V"),
            Candle(epoch=1704067200, open=100, high=101, low=99, close=100, is_closed=True),
            _make_snap(1704067200, 100.0, SignalType.FLIP),
        )
        p0 = await pos_mgr.handle_signal(s0, _make_meta("1HZ50V"))
        assert p0 is not None and p0.is_live_execution is True
        repo.upsert_multiplier_contract(
            MultiplierContract(
                contract_id="prior-loss-big",
                position_id=p0.position_id,
                symbol="1HZ50V",
                direction=Direction.BUY,
                contract_type="MULTUP",
                trading_mode="DEMO",
                leg_type=ContractLegType.SINGLE,
                stack_index=1,
                multiplier=200,
                stake_usd=999.0,
                entry_spot=100.0,
                initial_stop_price=97.0,
                current_stop_price=97.0,
                target_price=None,
                initial_risk_distance=3.0,
                status="CLOSED",
                realized_pnl_usd=-999.0,
                closed_at=time.time(),
            )
        )

        # Both additional symbols must still execute live with zero barriers
        for idx, sym in enumerate(("1HZ30V", "R_10"), start=1):
            sig = await sig_eng.evaluate_snapshot(
                _make_meta(sym),
                Candle(epoch=1704067200 + idx * 300, open=100, high=101, low=99, close=100, is_closed=True),
                _make_snap(1704067200 + idx * 300, 100.0, SignalType.FLIP),
            )
            pos = await pos_mgr.handle_signal(sig, _make_meta(sym))
            assert pos is not None and pos.is_live_execution is True

        assert len(pos_mgr.active_positions) == 3
        assert len(broker.buy_calls) == 3
    finally:
        executor.stop()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

"""Integration tests for Deriv symbol discovery, candle validation, mock WS & isolation."""

from __future__ import annotations

import asyncio
import json

from aiohttp import web

from backend.config.presets import PresetRegistry
from backend.config.settings import DerivSettings
from backend.market_data.candle_store import CandleBuilder
from backend.market_data.deriv_pool import DerivMarketDataPool
from backend.market_data.discovery import discover_deriv_symbols, parse_active_symbols_payload


def test_parse_active_symbols_filters_and_binds_presets() -> None:
    reg = PresetRegistry()
    raw = [
        {"underlying_symbol": "1HZ75V", "underlying_symbol_name": "Volatility 75 (1s)", "market": "synthetic_index", "submarket": "random_index", "pip_size": 0.01, "exchange_is_open": 1, "is_trading_suspended": 0},
        {"underlying_symbol": "frxXAUUSD", "underlying_symbol_name": "Gold/USD", "market": "commodities", "submarket": "metals", "pip_size": 0.01, "exchange_is_open": 1, "is_trading_suspended": 0},
        {"underlying_symbol": "SUSPENDED1", "market": "forex", "exchange_is_open": 1, "is_trading_suspended": 1},
        {"underlying_symbol": "CLOSED1", "market": "forex", "exchange_is_open": 0, "is_trading_suspended": 0},
    ]
    metas = parse_active_symbols_payload(raw, reg)
    syms = {m.symbol for m in metas}
    assert syms == {"1HZ75V", "frxXAUUSD"}
    gold = next(m for m in metas if m.symbol == "frxXAUUSD")
    assert gold.preset_id == "metals_xauusd"
    assert gold.pip_decimals == 2


def test_candle_builder_validation_dedupe_and_closed_only() -> None:
    cb = CandleBuilder("R_100", timeframe_sec=300)
    confirmed = cb.seed_history(
        [
            {"epoch": 1704067200, "open": 100, "high": 102, "low": 99, "close": 101},
            {"epoch": 1704067500, "open": 101, "high": 103, "low": 100, "close": 102},
            {"epoch": 1704067800, "open": 102, "high": 104, "low": 101, "close": 103},
            {"epoch": 1704068100, "open": float("nan"), "high": 105, "low": 100, "close": 102},
        ]
    )
    assert len(confirmed) == 2
    assert cb.invalid_count == 1
    assert cb.forming is not None and cb.forming.epoch == 1704067800

    # Forming bar tick update emits NO closed bar
    px, closed = cb.ingest_ohlc({"open_time": 1704067800, "open": 102, "high": 105, "low": 101, "close": 104.5})
    assert px == 104.5 and closed is None

    # Stale out-of-order epoch rejected
    _, closed_stale = cb.ingest_ohlc({"open_time": 1704067500, "open": 101, "high": 103, "low": 100, "close": 102})
    assert closed_stale is None
    assert cb.duplicate_count == 1

    # Malformed OHLC rejected
    px_bad, closed_bad = cb.ingest_ohlc({"open_time": 1704068100, "open": 100, "high": 90, "low": 110, "close": "bad"})
    assert px_bad is None and closed_bad is None

    # Advancing open_time emits confirmed previous bar exactly once
    px_new, closed_new = cb.ingest_ohlc({"open_time": 1704068100, "open": 104.5, "high": 106, "low": 104, "close": 105.5})
    assert px_new == 105.5
    assert closed_new is not None
    assert closed_new.epoch == 1704067800
    assert closed_new.close == 104.5
    assert closed_new.is_closed is True


async def test_mock_deriv_ws_discovery_streaming_and_error_isolation(start_app) -> None:
    """End-to-end mock Deriv WebSocket verifying discovery, candle streaming, and symbol isolation."""
    base_epoch = 1704067200
    closed_events: list[tuple[str, int]] = []
    connections = 0

    async def ws_handler(request: web.Request) -> web.WebSocketResponse:
        nonlocal connections
        connections += 1
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        async for msg in ws:
            data = json.loads(msg.data)
            req_id = data.get("req_id")
            if data.get("active_symbols") == "brief":
                await ws.send_json(
                    {
                        "req_id": req_id,
                        "active_symbols": [
                            {"underlying_symbol": "SYM_A", "underlying_symbol_name": "Symbol A", "market": "synthetic_index", "submarket": "random_index", "pip_size": 0.01, "exchange_is_open": 1},
                            {"underlying_symbol": "SYM_B", "underlying_symbol_name": "Symbol B", "market": "synthetic_index", "submarket": "random_index", "pip_size": 0.01, "exchange_is_open": 1},
                        ],
                    }
                )
            elif "ticks_history" in data:
                sym = data["ticks_history"]
                candles = [
                    {
                        "epoch": base_epoch + i * 300,
                        "open": 100.0 + i,
                        "high": 101.5 + i,
                        "low": 99.5 + i,
                        "close": 101.0 + i,
                    }
                    for i in range(25)
                ]
                await ws.send_json({"req_id": req_id, "candles": candles})
                # Immediately push a tick closing bar 24 and opening bar 25
                await ws.send_json(
                    {
                        "msg_type": "ohlc",
                        "ohlc": {
                            "underlying_symbol": sym,
                            "open_time": base_epoch + 25 * 300,
                            "epoch": base_epoch + 25 * 300 + 5,
                            "open": 126.0,
                            "high": 127.0,
                            "low": 125.0,
                            "close": 126.5,
                        },
                    }
                )
            elif data.get("ping") == 1:
                await ws.send_json({"pong": 1})
        return ws

    app = web.Application()
    app.router.add_get("/ws", ws_handler)
    server = await start_app(app)
    ws_url = f"{server.ws_url}/ws"

    reg = PresetRegistry()
    metas = await discover_deriv_symbols(ws_url, reg)
    assert [m.symbol for m in metas] == ["SYM_A", "SYM_B"]

    async def on_closed(sym: str, bar, snap) -> None:
        if sym == "SYM_A":
            raise RuntimeError("Simulated isolated failure on SYM_A")
        closed_events.append((sym, bar.epoch))

    cfg = DerivSettings(
        ws_public_url=ws_url,
        ws_pool_size=2,
        history_bars=25,
        subscribe_global_pace_sec=0.01,
        ping_interval_sec=5.0,
        only_positive_profiles=False,
    )
    pool = DerivMarketDataPool(cfg, reg, on_closed_candle=on_closed)
    task = asyncio.create_task(pool.run_forever())
    try:
        for _ in range(40):
            if ("SYM_B", base_epoch + 24 * 300) in closed_events and "SYM_A" in pool.symbol_errors:
                break
            await asyncio.sleep(0.05)
        assert ("SYM_B", base_epoch + 24 * 300) in closed_events
        assert "SYM_A" in pool.symbol_errors
        assert "SYM_B" not in pool.symbol_errors
        assert pool.health_dict()["symbols_subscribed"] == 2
        assert pool.health_dict()["isolated_symbol_errors"] == 1
        assert connections >= 2
    finally:
        pool.stop()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


async def test_shard_retries_unsubscribed_symbol_and_rediscovery_adds_newly_opened(start_app) -> None:
    """Verify missing-symbol resubscribe recovery and periodic re-discovery of newly opened symbols."""
    base_epoch = 1704067200
    sym_a_attempts = 0
    expose_sym_c = False

    async def ws_handler(request: web.Request) -> web.WebSocketResponse:
        nonlocal sym_a_attempts
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        async for msg in ws:
            data = json.loads(msg.data)
            req_id = data.get("req_id")
            if data.get("active_symbols") == "brief":
                syms = [
                    {"underlying_symbol": "SYM_A", "underlying_symbol_name": "Symbol A", "market": "synthetic_index", "submarket": "random_index", "pip_size": 0.01, "exchange_is_open": 1},
                    {"underlying_symbol": "SYM_B", "underlying_symbol_name": "Symbol B", "market": "synthetic_index", "submarket": "random_index", "pip_size": 0.01, "exchange_is_open": 1},
                ]
                if expose_sym_c:
                    syms.append(
                        {"underlying_symbol": "SYM_C", "underlying_symbol_name": "Symbol C", "market": "forex", "submarket": "major_pairs", "pip_size": 0.0001, "exchange_is_open": 1}
                    )
                await ws.send_json({"req_id": req_id, "active_symbols": syms})
            elif "ticks_history" in data:
                sym = data["ticks_history"]
                if sym == "SYM_A":
                    sym_a_attempts += 1
                    if sym_a_attempts == 1:
                        await ws.send_json({"req_id": req_id, "error": {"message": "Temporary feed error"}})
                        continue
                candles = [
                    {
                        "epoch": base_epoch + i * 300,
                        "open": 100.0 + i,
                        "high": 101.5 + i,
                        "low": 99.5 + i,
                        "close": 101.0 + i,
                    }
                    for i in range(25)
                ]
                await ws.send_json({"req_id": req_id, "candles": candles})
            elif data.get("ping") == 1:
                await ws.send_json({"pong": 1})
        return ws

    app = web.Application()
    app.router.add_get("/ws", ws_handler)
    server = await start_app(app)
    ws_url = f"{server.ws_url}/ws"

    cfg = DerivSettings(
        ws_public_url=ws_url,
        ws_pool_size=2,
        history_bars=25,
        subscribe_global_pace_sec=0.01,
        resubscribe_interval_sec=1.0,
        rediscovery_interval_sec=60.0,
        ping_interval_sec=5.0,
        only_positive_profiles=False,
    )
    pool = DerivMarketDataPool(cfg, PresetRegistry())
    task = asyncio.create_task(pool.run_forever())
    try:
        # Wait until _resubscribe_missing_loop retries SYM_A and both subscribe
        for _ in range(60):
            if pool.health_dict()["symbols_subscribed"] == 2:
                break
            await asyncio.sleep(0.1)
        assert sym_a_attempts >= 2
        assert pool.health_dict()["symbols_subscribed"] == 2

        # Expose a newly opened market symbol and trigger _rediscovery_once()
        expose_sym_c = True
        added = await pool._rediscovery_once()
        assert added == 1
        h = pool.health_dict()
        assert h["symbols_discovered"] == 3
        assert h["symbols_subscribed"] == 3
        assert h["mode_label"] == "DERIV_LIVE_3"
    finally:
        pool.stop()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

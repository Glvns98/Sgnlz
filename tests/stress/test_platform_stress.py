"""Phase 8 Stress & Resilience Tests (95 instruments, 30+ positions, WS drop, outages, WAL)."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path

from aiohttp import web

from backend.analytics.metrics import build_analytics_summary
from backend.config.presets import PresetRegistry
from backend.config.settings import DerivSettings, ExecutionSettings, NotificationSettings
from backend.core.enums import (
    AlertPriority,
    DeliveryStatus,
    Direction,
    ExecutionMode,
    MarketCategory,
    NotificationEventType,
    PositionStatus,
    SignalType,
)
from backend.core.models import Candle, IndicatorSnapshot, InstrumentMeta, NotificationEvent
from backend.market_data.deriv_pool import DerivMarketDataPool
from backend.notifications.discord_adapter import DiscordAdapter
from backend.notifications.reddit_adapter import RedditAdapter
from backend.notifications.router import NotificationRouter
from backend.notifications.slack_adapter import SlackAdapter
from backend.positions.manager import PositionManager
from backend.signals.engine import SignalEngine
from backend.storage.repository import SQLiteRepository
from backend.strategy.amts_v6.engine import AMTSv6Engine


def _candles(n: int = 80, offset: float = 0.0) -> list[Candle]:
    start = 1704067200
    return [
        Candle(
            epoch=start + i * 300,
            open=100.0 + offset + i * 0.5,
            high=101.0 + offset + i * 0.5,
            low=99.0 + offset + i * 0.5,
            close=100.5 + offset + i * 0.5,
            volume=100.0 if i % 2 == 0 else 0.0,
            is_closed=True,
        )
        for i in range(n)
    ]


async def test_95_instruments_isolated_and_flat_thread_count(tmp_path: Path) -> None:
    presets = PresetRegistry()
    cats = list(MarketCategory)
    engines: dict[str, AMTSv6Engine] = {}
    t0 = time.perf_counter()
    for idx in range(95):
        sym = f"SYM_{idx:03d}"
        cat = cats[idx % len(cats)]
        preset = presets.resolve(sym, category=cat)
        eng = AMTSv6Engine(sym, preset)
        eng.load_history(_candles(60, offset=idx * 10.0))
        engines[sym] = eng

    # Synchronized candle close across all 95 instruments
    next_ep = 1704067200 + 60 * 300
    for idx, (_sym, eng) in enumerate(engines.items()):
        bar = Candle(epoch=next_ep, open=130 + idx * 10, high=132 + idx * 10, low=129 + idx * 10, close=131.5 + idx * 10, is_closed=True)
        snap = eng.on_closed_candle(bar)
        assert snap is not None
        assert snap.baseline > idx * 10.0  # strict per-instrument isolation

    elapsed = time.perf_counter() - t0
    assert elapsed < 3.0, f"95-instrument warmup+close took too long: {elapsed:.2f}s"

    # Trigger 35 simultaneous signals & manage 35 concurrent positions with ZERO extra OS threads
    repo = SQLiteRepository(str(tmp_path / "stress.db"), backup_dir=str(tmp_path / "bkp"))
    sig_eng = SignalEngine(repo, presets)
    pos_mgr = PositionManager(repo, presets, ExecutionSettings(mode=ExecutionMode.SIGNAL_AND_PAPER))
    threads_before = threading.active_count()

    for idx in range(35):
        sym = f"SYM_{idx:03d}"
        meta = InstrumentMeta(
            symbol=sym, display_name=sym, category=MarketCategory.VOLATILITY_INDICES,
            category_label="Volatility", channel_slug="volatility-indices", preset_id="volatility_indices",
        )
        ep = next_ep + 300
        entry = 100.0 + idx
        candle = Candle(epoch=ep, open=entry, high=entry + 1, low=entry - 1, close=entry, is_closed=True)
        snap = IndicatorSnapshot(
            epoch=ep, bar_index=61, open=entry, high=entry + 1, low=entry - 1, close=entry, volume=0,
            baseline=entry - 0.5, atr=2.0, raw_upper=entry + 5, raw_lower=entry - 5,
            final_upper=entry + 5, final_lower=entry - 5, active_trail=entry - 5,
            trend_dir=1, prev_trend_dir=-1, er=0.5, chop=35.0, is_trending=True, in_session=True,
            htf_close=entry + 1, htf_ema=entry - 1, htf_ema_prev=entry - 2, htf_bias="BULL",
            htf_bull=True, htf_bear=False, vwap=None, vwap_bull=True, vwap_bear=True,
            rvol=1.0, has_vol=False, vol_pass=True, ref_stop_dist=3.0, ref_tgt_dist=6.0,
            signal_direction=Direction.BUY, signal_type=(SignalType.FLIP if idx % 2 == 0 else SignalType.PB),
            signal_reason="Stress test", ready=True,
        )
        sig = await sig_eng.evaluate_snapshot(meta, candle, snap)
        assert sig is not None
        # Duplicate replay MUST be suppressed
        assert await sig_eng.evaluate_snapshot(meta, candle, snap) is None
        pos = await pos_mgr.handle_signal(sig, meta)
        assert pos is not None

        # Progress through +1.0R BE -> +1.5R Partial -> +2.0R Runner -> Close
        await pos_mgr.process_tick(sym, entry + 3.0)
        await pos_mgr.process_tick(sym, entry + 4.5)
        await pos_mgr.process_tick(sym, entry + 6.0)
        assert pos.r_multiple == 2.0
        await pos_mgr.process_tick(sym, entry + 4.4)  # protected stop hit

    assert threading.active_count() == threads_before
    assert repo.count_summary()["positions_closed"] == 35
    assert repo.count_summary()["signals"] == 35


async def test_mock_ws_disconnect_and_automatic_recovery(start_app) -> None:
    base_ep = 1704067200
    connect_count = 0
    closed_epochs: list[int] = []

    async def ws_handler(request: web.Request) -> web.WebSocketResponse:
        nonlocal connect_count
        connect_count += 1
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        async for msg in ws:
            data = json.loads(msg.data)
            req_id = data.get("req_id")
            if data.get("active_symbols") == "brief":
                await ws.send_json(
                    {"req_id": req_id, "active_symbols": [{"underlying_symbol": "REC1", "market": "synthetic_index", "exchange_is_open": 1, "pip_size": 0.01}]}
                )
            elif "ticks_history" in data:
                candles = [{"epoch": base_ep + i * 300, "open": 100 + i, "high": 101 + i, "low": 99 + i, "close": 100.5 + i} for i in range(15)]
                await ws.send_json({"req_id": req_id, "candles": candles})
                if connect_count == 2:
                    # Drop connection after seeding on first shard connect!
                    await ws.close()
                    return ws
                if connect_count >= 3:
                    # Emit next closed candle after reconnect
                    await ws.send_json(
                        {"msg_type": "ohlc", "ohlc": {"underlying_symbol": "REC1", "open_time": base_ep + 15 * 300, "epoch": base_ep + 15 * 300 + 5, "open": 116, "high": 117, "low": 115, "close": 116.5}}
                    )
        return ws

    app = web.Application()
    app.router.add_get("/ws", ws_handler)
    server = await start_app(app)

    cfg = DerivSettings(
        ws_public_url=f"{server.ws_url}/ws",
        ws_pool_size=1,
        history_bars=15,
        subscribe_global_pace_sec=0.01,
        reconnect_base_sec=0.05,
        reconnect_max_sec=0.1,
        only_positive_profiles=False,
    )

    async def on_closed(_sym: str, bar: Candle, _snap) -> None:
        closed_epochs.append(bar.epoch)

    pool = DerivMarketDataPool(cfg, PresetRegistry(), on_closed_candle=on_closed)
    task = asyncio.create_task(pool.run_forever())
    try:
        for _ in range(80):
            if (base_ep + 14 * 300) in closed_epochs:
                break
            await asyncio.sleep(0.05)
        assert connect_count >= 3
        assert closed_epochs.count(base_ep + 14 * 300) == 1
    finally:
        pool.stop()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


async def test_notification_outage_429_wal_concurrency_and_restart_recovery(start_app, tmp_path: Path) -> None:
    slack_ok_cnt = 0
    discord_cnt = 0

    async def slack_ok(req):
        nonlocal slack_ok_cnt
        slack_ok_cnt += 1
        return web.json_response({"ok": True, "channel": "C1", "ts": f"100.{slack_ok_cnt}"})

    async def discord_flaky(req):
        nonlocal discord_cnt
        discord_cnt += 1
        if discord_cnt == 1:
            return web.json_response({"retry_after": 0.05}, status=429)
        return web.json_response({"id": f"m{discord_cnt}"}, status=201)

    async def reddit_down(req):
        return web.Response(status=500, text="down")

    app = web.Application()
    app.router.add_post("/slack/chat.postMessage", slack_ok)
    app.router.add_post("/discord/channels/C1/messages", discord_flaky)
    app.router.add_post("/reddit/api/submit", reddit_down)
    server = await start_app(app)

    db_path = str(tmp_path / "stress_wal.db")
    repo = SQLiteRepository(db_path, backup_dir=str(tmp_path / "bkp"))
    ncfg = NotificationSettings(
        discord_enabled=True, discord_bot_token="tok", discord_default_channel_id="C1",
        slack_enabled=True, slack_bot_token="xoxb-t", slack_channel="C1",
        reddit_enabled=True, reddit_subreddit="s", reddit_client_id="c", reddit_client_secret="s",
        reddit_username="u", reddit_password="p", reddit_outbox_dir=str(tmp_path / "out"),
        min_reddit_priority=AlertPriority.HIGH, max_retries=2, base_backoff_sec=0.05, worker_poll_sec=0.05,
    )
    disc = DiscordAdapter(ncfg, api_base=f"{server.http_url}/discord")
    disc._channels_ready = True
    slk = SlackAdapter(ncfg, api_base=f"{server.http_url}/slack")
    red = RedditAdapter(ncfg, api_base=f"{server.http_url}/reddit")

    async def fake_tok(_s):
        return "tok"

    red._oauth_token = fake_tok  # type: ignore[method-assign]

    router = NotificationRouter(repo, ncfg, providers={"discord": disc, "slack": slk, "reddit": red})
    evt = NotificationEvent(
        event_id="e-stress-1",
        event_type=NotificationEventType.POSITION_CLOSED,
        priority=AlertPriority.HIGH,
        dedupe_key="stress:1",
        symbol="R_100",
        payload={"symbol": "R_100", "direction": "BUY", "r_multiple": 2.1, "outcome": "WIN", "duration": "15m", "decimals": 2},
    )
    assert router.enqueue(evt) is True
    assert router.enqueue(evt) is False  # idempotent

    # Simulate process restart BEFORE outbox delivered -> fresh router picks up pending deliveries
    router2 = NotificationRouter(repo, ncfg, providers={"discord": disc, "slack": slk, "reddit": red})
    router2.start()
    try:
        # Concurrent SQLite WAL reads & writes while workers run
        async def reader() -> None:
            for _ in range(15):
                build_analytics_summary(repo)
                await asyncio.sleep(0.01)

        await asyncio.gather(reader(), reader(), reader())

        for _ in range(50):
            st = repo.get_notification_stats()
            if (
                st.get("slack", {}).get("DELIVERED") == 1
                and st.get("discord", {}).get("DELIVERED") == 1
                and st.get("reddit", {}).get("DEAD_LETTER") == 1
            ):
                break
            await asyncio.sleep(0.05)

        st = repo.get_notification_stats()
        assert st["slack"][DeliveryStatus.DELIVERED.value] == 1
        assert st["discord"][DeliveryStatus.DELIVERED.value] == 1
        assert st["reddit"][DeliveryStatus.DEAD_LETTER.value] == 1
    finally:
        await router2.stop()

    # Verify open position restart recovery keeps exact initial_stop_price (baseline preset)
    presets = PresetRegistry(profile_dir=None)
    pos_mgr = PositionManager(repo, presets, ExecutionSettings(restore_open_positions=True))
    meta = InstrumentMeta(
        symbol="R_50", display_name="Vol 50", category=MarketCategory.VOLATILITY_INDICES,
        category_label="Volatility", channel_slug="volatility-indices", preset_id="volatility_indices",
    )
    sig_eng = SignalEngine(repo, presets)
    c = Candle(epoch=1704080000, open=100, high=101, low=99, close=100, is_closed=True)
    snap = IndicatorSnapshot(
        epoch=c.epoch, bar_index=50, open=100, high=101, low=99, close=100, volume=0,
        baseline=99, atr=2.0, raw_upper=105, raw_lower=95, final_upper=105, final_lower=95,
        active_trail=95, trend_dir=1, prev_trend_dir=-1, er=0.5, chop=35, is_trending=True, in_session=True,
        htf_close=101, htf_ema=99, htf_ema_prev=98, htf_bias="BULL", htf_bull=True, htf_bear=False,
        vwap=None, vwap_bull=True, vwap_bear=True, rvol=1.0, has_vol=False, vol_pass=True,
        ref_stop_dist=3.0, ref_tgt_dist=6.0, signal_direction=Direction.BUY, signal_type=SignalType.FLIP, ready=True,
    )
    s = await sig_eng.evaluate_snapshot(meta, c, snap)
    assert s is not None
    opened = await pos_mgr.handle_signal(s, meta)
    assert opened is not None
    await pos_mgr.process_tick("R_50", 103.5)  # triggers BE (+1.17R)

    pos_mgr_restarted = PositionManager(repo, presets, ExecutionSettings(restore_open_positions=True))
    assert pos_mgr_restarted.restore_open_positions() == 1
    restored = pos_mgr_restarted.active_positions["R_50"]
    assert restored.status == PositionStatus.OPEN
    assert restored.break_even_active is True
    assert restored.initial_stop_price == 97.0
    assert restored.current_stop_price == 100.0

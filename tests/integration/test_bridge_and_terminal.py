"""Integration tests for minimal headless bridge, operational CLI, execution safety & daily recap."""

from __future__ import annotations

import shutil
from pathlib import Path

import aiohttp
import pytest

from backend.analytics.reports import build_daily_recap
from backend.application.runtime import PirateRuntime
from backend.bridge.server import create_bridge_app
from backend.config.settings import (
    AppSettings,
    BridgeSettings,
    ExecutionSettings,
    NotificationSettings,
    StorageSettings,
    TerminalSettings,
)
from backend.core.enums import (
    Direction,
    ExecutionMode,
    MarketCategory,
    PositionStatus,
    SignalType,
)
from backend.core.models import Candle, IndicatorSnapshot, InstrumentMeta, Position
from backend.notifications.events import build_daily_recap_event
from backend.notifications.formatters import (
    format_discord_payload,
    format_gchat_payload,
    format_reddit_payload,
    format_slack_payload,
)


def _settings(tmp_path: Path, mode: ExecutionMode = ExecutionMode.SIGNAL_AND_PAPER) -> AppSettings:
    db_copy = tmp_path / "robot.db"
    shutil.copy2("bot/Pirate/amts_v6_multi_trades.db", db_copy)
    return AppSettings(
        storage=StorageSettings(sqlite_path=str(db_copy), backup_dir=str(tmp_path / "bkp")),
        execution=ExecutionSettings(mode=mode, restore_open_positions=False),
        notifications=NotificationSettings(
            discord_enabled=False,
            slack_enabled=False,
            gchat_enabled=False,
            reddit_enabled=False,
        ),
        bridge=BridgeSettings(enabled=True, api_bridge_token="bridge-tok", rate_limit_rpm=500),
        terminal=TerminalSettings(enable_interactive_cli=False, summary_interval_sec=60),
    )


def _meta(symbol: str = "1HZ75V") -> InstrumentMeta:
    return InstrumentMeta(
        symbol=symbol,
        display_name="Volatility 75 (1s) Index",
        category=MarketCategory.VOLATILITY_INDICES,
        category_label="Volatility Indices",
        channel_slug="volatility-indices",
        pip_size=0.01,
        pip_decimals=2,
        preset_id="volatility_indices",
    )


def _snap(epoch: int, close: float) -> IndicatorSnapshot:
    return IndicatorSnapshot(
        epoch=epoch, bar_index=50, open=close, high=close + 1, low=close - 1, close=close, volume=0,
        baseline=close - 0.5, atr=2.0, raw_upper=close + 5, raw_lower=close - 5,
        final_upper=close + 5, final_lower=close - 5, active_trail=close - 5,
        trend_dir=1, prev_trend_dir=-1, er=0.6, chop=30.0, is_trending=True, in_session=True,
        htf_close=close + 1, htf_ema=close - 1, htf_ema_prev=close - 2, htf_bias="BULL",
        htf_bull=True, htf_bear=False, vwap=None, vwap_bull=True, vwap_bear=True,
        rvol=1.0, has_vol=False, vol_pass=True, ref_stop_dist=3.0, ref_tgt_dist=6.0,
        signal_direction=Direction.BUY, signal_type=SignalType.PB, signal_reason="Test PB", ready=True,
    )


async def test_headless_bridge_routes_auth_and_no_frontend_endpoints(start_app, tmp_path: Path) -> None:
    rt = PirateRuntime(_settings(tmp_path))
    await rt.start(enable_market_feed=False, bind_bridge=False)
    try:
        app = create_bridge_app(rt)
        server = await start_app(app)
        base = server.http_url
        async with aiohttp.ClientSession() as s:
            # Probes OK
            assert (await s.get(f"{base}/health")).status == 200
            assert (await s.get(f"{base}/ready")).status == 200

            # Frontend / dashboard / WS routes completely removed (404)
            assert (await s.get(f"{base}/")).status == 404
            assert (await s.get(f"{base}/api/v1/overview")).status == 404
            assert (await s.get(f"{base}/ws/live")).status == 404

            # Bridge requires Bearer token
            assert (await s.get(f"{base}/api/overview")).status == 401
            assert (await s.get(f"{base}/api/feed")).status == 401
            hdr = {"Authorization": "Bearer bridge-tok"}
            ov = await (await s.get(f"{base}/api/overview", headers=hdr)).json()
            assert ov["status"]["connected"] is True
            assert (await s.get(f"{base}/api/feed", headers=hdr)).status == 200
            assert (await s.get(f"{base}/api/channel/metals", headers=hdr)).status == 200
            assert (await s.get(f"{base}/api/calc?entry=100&sl=98&equity=1000&risk_pct=1", headers=hdr)).status == 200
            assert (await s.get(f"{base}/api/playbook", headers=hdr)).status == 200
    finally:
        await rt.stop()


async def test_terminal_cli_commands_and_destructive_safeguard(tmp_path: Path) -> None:
    rt = PirateRuntime(_settings(tmp_path))
    await rt.start(enable_market_feed=False, bind_bridge=False)
    try:
        meta = _meta("1HZ75V")
        rt.market_pool.register_instruments([meta])
        c = Candle(epoch=1704067200, open=100, high=102, low=99, close=101, is_closed=True)
        sig = await rt.signal_engine.evaluate_snapshot(meta, c, _snap(c.epoch, 101.0))
        assert sig is not None
        pos = await rt.position_mgr.handle_signal(sig, meta)
        assert pos is not None

        t = rt.terminal
        assert "COMMANDS:" in await t.dispatch_command("help")
        assert "STATUS" in await t.dispatch_command("status")
        assert "1HZ75V" in await t.dispatch_command("positions")
        assert "1HZ75V" in await t.dispatch_command("scan open")
        assert "PERFORMANCE STATS" in await t.dispatch_command("stats")
        assert "CONFIG" in await t.dispatch_command("config status")
        assert "REGIME" in await t.dispatch_command("regime")
        assert "Refused" in await t.dispatch_command("mode DERIV_MULTIPLIER_LIVE")
        assert "SIGNAL_ONLY" in await t.dispatch_command("mode SIGNAL_ONLY")
        assert "SIGNAL_AND_PAPER" in await t.dispatch_command("mode SIGNAL_AND_PAPER")
        assert "PAUSED" in await t.dispatch_command("pause")
        assert "ACTIVE" in await t.dispatch_command("pause")
        assert "[TEST]" in await t.dispatch_command("test")
        assert "[NOTIFY]" in await t.dispatch_command("notify")
        assert "[CHANNELS]" in await t.dispatch_command("channels")

        # Safeguard: close ALL without --confirm MUST refuse
        refusal = await t.dispatch_command("close ALL")
        assert "Safeguard" in refusal
        assert len(rt.position_mgr.active_positions) == 1

        # With --confirm closes cleanly
        closed_msg = await t.dispatch_command("close ALL --confirm")
        assert "Closed 1" in closed_msg
        assert len(rt.position_mgr.active_positions) == 0

        # quit sets shutdown event
        assert "shutdown" in (await t.dispatch_command("quit")).lower()
    finally:
        await rt.stop()


async def test_signal_only_and_rejected_live_order_never_fabricate_positions(tmp_path: Path) -> None:
    rt = PirateRuntime(_settings(tmp_path, mode=ExecutionMode.SIGNAL_ONLY))
    await rt.start(enable_market_feed=False, bind_bridge=False)
    try:
        meta = _meta("R_75")
        c = Candle(epoch=1704070000, open=200, high=202, low=198, close=200, is_closed=True)
        sig = await rt.signal_engine.evaluate_snapshot(meta, c, _snap(c.epoch, 200.0))
        assert sig is not None
        assert await rt.position_mgr.handle_signal(sig, meta) is None
        assert len(rt.position_mgr.active_positions) == 0
    finally:
        await rt.stop()

    # Live mode with broker returning None MUST NOT open a fake live position
    (tmp_path / "live").mkdir(exist_ok=True)
    live_cfg = _settings(tmp_path / "live", mode=ExecutionMode.DERIV_MULTIPLIER_LIVE)
    live_cfg.execution.live_execution_authorized = True
    live_cfg.execution.trade_only_confirmed_v3 = False
    live_cfg.deriv.api_token = "pat_test_fake"
    live_cfg.deriv.app_id = "12345"
    rt_live = PirateRuntime(live_cfg)

    async def reject_order(**_kw):
        return None

    rt_live.live_executor.open_multiplier_contract = reject_order  # type: ignore[method-assign]
    rt_live.repo.record_system_event = rt_live.repo.record_system_event
    # Do not start real live WS in unit test
    sig2 = await rt_live.signal_engine.evaluate_snapshot(_meta("R_100"), Candle(epoch=1704070300, open=100, high=101, low=99, close=100, is_closed=True), _snap(1704070300, 100.0))
    assert sig2 is not None
    opened = await rt_live.position_mgr.handle_signal(sig2, _meta("R_100"))
    assert opened is None
    assert len(rt_live.position_mgr.active_positions) == 0
    logs = rt_live.repo.list_system_events(limit=10)
    assert any("rejected" in e["message"].lower() for e in logs)
    await rt_live.stop()


def test_daily_recap_accuracy_and_native_formatters(tmp_path: Path) -> None:
    from backend.storage.repository import SQLiteRepository

    repo = SQLiteRepository(str(tmp_path / "recap.db"), backup_dir=str(tmp_path / "bkp"))
    now = __import__("time").time()
    p1 = Position(
        position_id="p1", symbol="frxXAUUSD", display_name="Gold/USD", direction=Direction.BUY,
        entry_price=2600.0, entry_time=now - 3600, exit_price=2606.0, exit_time=now - 1800,
        stake_usd=10.0, atr_at_entry=2.0, initial_stop_price=2597.0, current_stop_price=2597.0,
        ref_target_price=2606.0, active_trail_price=2597.0, signal_reason="PB",
        status=PositionStatus.CLOSED, r_multiple=2.0, realized_pnl_usd=20.0, signal_type="PB",
    )
    repo.persist_position_and_event(p1)
    recap = build_daily_recap(repo, lookback_hours=24)
    assert recap["closed_count"] == 1
    assert recap["win_rate"] == pytest.approx(100.0)
    assert recap["net_r"] == pytest.approx(2.0)
    assert recap["top_market"] == "frxXAUUSD"
    assert recap["best_setup"] == "PB"

    evt = build_daily_recap_event(recap)
    _, d_pay = format_discord_payload(evt)
    assert "DAILY RECAP" in d_pay["embeds"][0]["title"]
    s_txt, s_blocks, _ = format_slack_payload(evt)
    assert "DAILY RECAP" in s_txt and s_blocks[0]["type"] == "header"
    g_txt, g_cards = format_gchat_payload(evt)
    assert "DAILY RECAP" in g_txt and g_cards
    r_title, r_body = format_reddit_payload(evt)
    assert "DAILY RECAP" in r_title and "frxXAUUSD" in r_body

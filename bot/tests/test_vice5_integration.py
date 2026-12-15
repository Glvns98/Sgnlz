"""Integration tests: ET DST clock, calendar, calibration, zero-filter multi-symbol release & SQLite auditing."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from bot.app.lifecycle import VICE5Orchestrator
from bot.config.settings import (
    EngineSettings,
    LoggingSettings,
    NotificationSettings,
    StorageSettings,
    SymbolProfile,
    Vice5Settings,
)
from bot.core.models import Candle
from bot.strategy.calendar import EconomicCalendar, bar_close_et, session_key_for_bar
from bot.strategy.calibration import build_asset_config, candle_to_bar5m
from bot.strategy.vice5_brain import (
    PRESET_CONFIGS,
    AssetClass,
    Bar5m,
    ExitMode,
    OrderAction,
    VICE5Brain,
)


def test_et_dst_bar_close_slot_and_economic_calendar() -> None:
    # Winter (EST, UTC-5): 14:30 UTC open -> 09:30 ET open -> 09:35 ET bar close!
    open_winter = int(datetime(2026, 12, 15, 14, 30, tzinfo=UTC).timestamp())
    ts_w, slot_w, dt_w = bar_close_et(open_winter, 300)
    assert slot_w == "09:35"
    assert "-05:00" in ts_w
    assert session_key_for_bar(open_winter, AssetClass.US_EQUITY) == "ET:2026-12-15"
    assert session_key_for_bar(open_winter, AssetClass.US_EQUITY, timeframe_sec=60) == "ET:2026-12-15"

    # Summer (EDT, UTC-4): 13:30 UTC open -> 09:30 ET open -> 09:35 ET bar close!
    open_summer = int(datetime(2026, 7, 15, 13, 30, tzinfo=UTC).timestamp())
    ts_s, slot_s, _ = bar_close_et(open_summer, 300)
    assert slot_s == "09:35"
    assert "-04:00" in ts_s

    # Pre-09:30 bar belongs to previous ET session
    open_pre = int(datetime(2026, 12, 15, 14, 20, tzinfo=UTC).timestamp())
    assert session_key_for_bar(open_pre, AssetClass.US_EQUITY) == "ET:2026-12-14"

    # Economic calendar +/- 5m Tier-1 macro blackout & half-day detection
    cal = EconomicCalendar()
    cal.add_event("2026-12-15T09:35:00-05:00", "CPI")
    assert cal.is_news_blackout(dt_w, asset_class=AssetClass.INDEX_FUTURES) is True
    assert cal.is_news_blackout(dt_w, asset_class=AssetClass.SYNTHETIC_24_7) is False

    xmas_eve = datetime(2026, 12, 24, 15, 0, tzinfo=UTC)
    assert cal.is_half_day(xmas_eve, asset_class=AssetClass.US_EQUITY) is True
    assert cal.is_half_day(xmas_eve, asset_class=AssetClass.SYNTHETIC_24_7) is False


def test_deriv_calibration_matrix_and_ohlc_fallback() -> None:
    vcfg = Vice5Settings(allow_ohlc_volume_fallback=True)
    p_fx = SymbolProfile(symbol="frxEURUSD", market="forex", submarket="major_pairs")
    p_us = SymbolProfile(symbol="OTC_NDX", market="indices", submarket="americas_OTC")
    p_cry = SymbolProfile(symbol="cryBTCUSD", market="cryptocurrency", submarket="non_stable_coin")
    p_vol = SymbolProfile(symbol="R_100", market="synthetic_index", submarket="random_index")
    p_cb = SymbolProfile(symbol="BOOM1000", market="synthetic_index", submarket="crash_index")

    c_fx = build_asset_config(p_fx, vcfg)
    assert c_fx.asset_class == AssetClass.FX_MAJOR
    assert c_fx.allowed_windows == (("08:00", "09:55"), ("11:00", "11:30"))
    assert c_fx.maker_only_entry is True
    assert c_fx.passive_ttl_bars == 3
    assert c_fx.opening_range_bars == 5
    assert c_fx.max_cost_to_atr == 0.24
    assert c_fx.tick_size == 0.00001
    assert c_fx.exit_mode == ExitMode.MODE_B_HYBRID_SCALP

    p_min = SymbolProfile(symbol="frxEURGBP", market="forex", submarket="minor_pairs")
    c_min = build_asset_config(p_min, vcfg)
    assert c_min.allowed_windows == (("02:00", "08:00"),)
    assert c_min.maker_only_entry is False
    assert c_min.exit_mode == ExitMode.MODE_A_PURE_RATCHET

    c_us = build_asset_config(p_us, vcfg)
    assert c_us.asset_class == AssetClass.INDEX_FUTURES
    assert c_us.allowed_windows == (("09:31", "15:45"),)
    assert c_us.require_footprint is False
    assert c_us.eod_flatten_hhmm == "15:55"

    c_cry = build_asset_config(p_cry, vcfg)
    assert c_cry.asset_class == AssetClass.CRYPTO_PERP
    assert c_cry.allowed_windows == (("00:00", "23:59"),)
    assert c_cry.eod_flatten_hhmm == ""
    assert c_cry.climax_tr_atr_mult == 1.90
    assert c_cry.hybrid_partial_r == 1.50
    assert c_cry.stop_atr_mult == 2.80
    assert c_cry.min_er10 == 0.55

    # Verify M5 (300s) profile still receives the preserved M5 calibration
    c_cry_m5 = build_asset_config(p_cry.model_copy(update={"primary_timeframe": 300}), vcfg)
    assert c_cry_m5.allowed_windows == (("08:00", "16:00"),)
    assert c_cry_m5.opening_range_bars == 1
    assert c_cry_m5.max_cost_to_atr == 0.15

    c_vol = build_asset_config(p_vol, vcfg)
    assert c_vol.asset_class == AssetClass.SYNTHETIC_24_7
    assert c_vol.allowed_windows == (("00:00", "23:59"),)
    assert c_vol.eod_flatten_hhmm == ""
    assert c_vol.exit_mode == ExitMode.MODE_B_HYBRID_SCALP
    assert c_vol.maker_only_entry is True
    assert c_vol.passive_ttl_bars == 3
    assert c_vol.hybrid_partial_r == 1.50
    assert c_vol.min_er10 == 0.55
    assert c_vol.max_vcr == 0.70
    assert c_vol.dead_money_bars == 0
    assert c_vol.trail_use_bound_anchor is False
    assert c_vol.trail_activation_r == 1.00

    c_cb = build_asset_config(p_cb, vcfg)
    assert c_cb.exit_mode == ExitMode.MODE_A_PURE_RATCHET
    assert c_cb.min_tr_atr_mult == 1.35
    assert c_cb.max_tr_atr_mult == 2.50
    assert c_cb.max_vcr == 0.75
    assert c_cb.min_er10 == 0.50
    assert c_cb.max_cost_to_atr == 0.24
    assert c_cb.dead_money_bars == 0

    # Verify parse_active_symbols captures broker-exact pip_size & volatility-tiered spreads (zero starved symbols)
    from bot.deriv.discovery import parse_active_symbols

    parsed = parse_active_symbols(
        [
            {"underlying_symbol": "RB100", "market": "synthetic_index", "submarket": "range_index", "pip_size": 0.1, "exchange_is_open": 1},
            {"underlying_symbol": "R_10", "market": "synthetic_index", "submarket": "random_index", "pip_size": 0.001, "exchange_is_open": 1},
            {"underlying_symbol": "BOOM50", "market": "synthetic_index", "submarket": "crash_index", "pip_size": 0.001, "exchange_is_open": 1},
            {"underlying_symbol": "JD10", "market": "synthetic_index", "submarket": "jump_index", "pip_size": 0.01, "exchange_is_open": 1},
            {"underlying_symbol": "WLDUSD", "market": "forex", "submarket": "forex_basket", "pip_size": 0.01, "exchange_is_open": 1},
        ]
    )
    assert parsed["RB100"].tick_size == 0.1
    assert parsed["RB100"].primary_timeframe == 60
    assert parsed["R_10"].spread_bps == 0.20
    assert parsed["BOOM50"].spread_bps == 0.10
    assert parsed["JD10"].spread_bps == 0.22
    c_wld = build_asset_config(parsed["WLDUSD"], vcfg)
    assert c_wld.point_value == 1.0
    assert c_wld.ignore_min_equity_gate is True

    # Verify 24/7 rollover preserves open position & daily-reset rollover isolates 15% reset gap
    b_247 = VICE5Brain(c_vol, account_equity=10_000.0)
    b_247.start_new_session(1000.0, 1000.0)
    b_247.position = b_247._open_position(
        direction=b_247.position.direction if b_247.position else __import__("bot.strategy.vice5_brain", fromlist=["Direction"]).Direction.LONG,
        entry_px=1010.0,
        stop_px=995.0,
        box_h=1002.0,
        box_l=998.0,
        qty=5.0,
        bar=Bar5m("2026-12-15T18:55:00-05:00", "18:55", 1005.0, 1012.0, 1004.0, 1010.0, 0.0, has_volume=False),
    )
    from bot.strategy.vice5_brain import EngineState
    b_247.state = EngineState.IN_POSITION
    b_247.start_new_session(1010.0, 1010.0, preserve_open_position=True)
    assert b_247.state == EngineState.IN_POSITION
    assert b_247.position is not None and b_247.position.entry_price == 1010.0

    b_rd = VICE5Brain(build_asset_config(SymbolProfile(symbol="RDBULL", submarket="random_daily"), vcfg), account_equity=10_000.0)
    b_rd.start_new_session(1000.0, 1000.0)
    b_rd.warmup_bar(Bar5m("2026-12-15T18:55:00-05:00", "18:55", 1165.0, 1172.0, 1164.0, 1170.0, 0.0, has_volume=False))
    b_rd.start_new_session(1000.0, 1170.0, reset_price_continuity=True)
    assert b_rd.prev_session_close == 1000.0
    assert len(b_rd.bars) == 0
    assert b_rd.ema20 is None

    # Deriv OHLC-only candle builds Bar5m with has_volume=False and fires cleanly via TWAP fallback
    # (M1 Volatility uses passive 3-bar retest; verify PLACE_PASSIVE_RETEST_LIMIT with 3-bar TTL)
    brain = VICE5Brain(c_vol, account_equity=10_000.0)
    brain.start_new_session(1000.0, 1000.0)
    base_ep = int(datetime(2026, 12, 15, 10, 0, tzinfo=UTC).timestamp())
    for i in range(11):
        s = 1.0 if i % 2 == 0 else -1.0
        c = Candle("R_100", 60, base_ep + i * 60, 1000.0 - s * 4, 1008.0, 992.0, 1000.0 + s * 4)
        brain.on_bar_close(candle_to_bar5m(c, p_vol))
    for i in range(11, 21):
        s = 1.0 if i % 2 == 0 else -1.0
        c = Candle("R_100", 60, base_ep + i * 60, 1000.0 - s * 0.3, 1001.0, 999.0, 1000.0 + s * 0.3)
        brain.on_bar_close(candle_to_bar5m(c, p_vol))
    # Bar-1 clean displacement thrust on OHLC-only feed (~1.9x ATR, VCR < 0.70, ER10 > 0.55)
    trig = Candle("R_100", 60, base_ep + 21 * 60, 1000.8, 1013.5, 1000.5, 1013.2)
    dec = brain.on_bar_close(candle_to_bar5m(trig, p_vol))
    assert dec.action == OrderAction.PLACE_PASSIVE_RETEST_LIMIT, dec.reason_codes
    assert dec.diagnostics["has_volume"] == 0.0
    assert brain.pending_order is not None and brain.pending_order.bars_remaining == 3


@pytest.mark.asyncio
async def test_zero_filter_release_of_every_valid_signal_and_full_thread_lifecycle(tmp_path) -> None:
    """
    Prove that when 10 distinct symbols simultaneously fire valid VICE-5 Bar-1 signals
    (mixing Marketable Limit and Passive Retest Limit), EVERY SINGLE ONE is released
    unconditionally to Slack, Google Chat & Reddit without capping, throttling, or filtering.
    """
    settings = EngineSettings(
        vice5=Vice5Settings(
            account_equity=100_000.0,
            release_all_valid_signals=True,
        ),
        storage=StorageSettings(sqlite_path=str(tmp_path / "vice5.db")),
        logging=LoggingSettings(
            json_log_path=str(tmp_path / "decisions.jsonl"),
            text_log_path=str(tmp_path / "engine.log"),
        ),
        notifications=NotificationSettings(
            slack_enabled=False,
            gchat_enabled=False,
            reddit_enabled=False,
            reddit_outbox_dir=str(tmp_path / "reddit"),
            release_all_valid_signals=True,
            send_unentered_analysis_signals=True,
        ),
    )
    orch = VICE5Orchestrator(settings)

    try:
        symbols = [f"SYM_{i:02d}" for i in range(10)]
        profiles: dict[str, SymbolProfile] = {}

        for idx, sym in enumerate(symbols):
            prof = SymbolProfile(
                symbol=sym,
                description=f"Test Instrument {idx}",
                slack_channel="C0CJWBD99QD",
                gchat_channel_key="volatility-indices",
            )
            profiles[sym] = prof
            base_cfg = replace(
                PRESET_CONFIGS["US_EQUITY_SIP"],
                symbol=sym,
                exit_mode=ExitMode.MODE_B_HYBRID_SCALP if idx % 2 == 0 else ExitMode.MODE_A_PURE_RATCHET,
            )
            brain = VICE5Brain(base_cfg, account_equity=100_000.0)
            brain.preload_noise_sigma({"09:45": [0.005] * 6, "09:50": [0.005] * 6, "09:55": [0.005] * 6})
            brain.start_new_session(100.0, 100.0)
            # Warmup 21 bars (14 volatile + 7 tight coil)
            for i in range(14):
                s = 1.0 if i % 2 == 0 else -1.0
                brain.warmup_bar(
                    Bar5m(f"2026-12-15T08:{i * 5:02d}:00-05:00" if i < 12 else f"2026-12-15T09:{(i - 12) * 5:02d}:00-05:00",
                          f"08:{i * 5:02d}" if i < 12 else f"09:{(i - 12) * 5:02d}",
                          100.0 - s * 0.5, 101.0, 99.0, 100.0 + s * 0.5, 1000.0, estimated_rt_cost_price=0.05)
                )
            for j, slot in enumerate(("09:10", "09:15", "09:20", "09:25", "09:30", "09:35", "09:40")):
                s = 1.0 if j % 2 == 0 else -1.0
                brain.warmup_bar(
                    Bar5m(f"2026-12-15T{slot}:00-05:00", slot, 100.0 - s * 0.1, 100.2, 99.8, 100.0 + s * 0.1, 900.0, estimated_rt_cost_price=0.05)
                )
            orch.register_brain(prof, brain)

        # Simultaneous sweep: even indices fire standard marketable limit; odd indices fire climax passive limit
        actions_seen: list[OrderAction] = []
        for idx, sym in enumerate(symbols):
            if idx % 2 == 0:
                bar = Bar5m("2026-12-15T09:45:00-05:00", "09:45", 100.1, 102.1, 100.05, 102.0, 2600.0, estimated_rt_cost_price=0.05)
            else:
                bar = Bar5m("2026-12-15T09:45:00-05:00", "09:45", 100.1, 103.1, 100.1, 103.0, 3000.0, estimated_rt_cost_price=0.05)
            dec = await orch.process_bar(bar, profiles[sym])
            actions_seen.append(dec.action)

        # ZERO FILTERING: all 10 valid signals released (5 marketable + 5 passive retest limit)
        assert actions_seen.count(OrderAction.ENTER_MARKETABLE_LIMIT) == 5
        assert actions_seen.count(OrderAction.PLACE_PASSIVE_RETEST_LIMIT) == 5
        assert orch.signals_released == 10
        assert len(orch.active_positions) == 10
        assert len(orch.notifier.slack.sent_messages) == 10
        assert len(orch.notifier.gchat.sent_messages) == 10

        # Verify passive limit card rendering & fill/partial/exit thread lifecycle
        sym0 = "SYM_00"  # Mode B marketable limit
        sym1 = "SYM_01"  # Mode A climax passive limit
        assert "PASSIVE LIMIT" in orch.notifier.slack.sent_messages[1]["text"]

        # SYM_01 passive limit fills on 09:50 retrace
        lim1 = orch.brains[sym1].pending_order.limit_price  # type: ignore[union-attr]
        dec_fill1 = await orch.process_bar(
            Bar5m("2026-12-15T09:50:00-05:00", "09:50", 102.8, 103.0, lim1 - 0.05, 102.5, 1200.0, estimated_rt_cost_price=0.05),
            profiles[sym1],
        )
        assert dec_fill1.reason_codes == ["PASSIVE_RETEST_LIMIT_FILLED"]
        assert "PASSIVE RETEST FILLED" in orch.notifier.slack.sent_messages[-1]["text"]

        # SYM_00 hits +1.5R partial scale-out -> then EOD flatten
        pos0 = orch.brains[sym0].position
        assert pos0 is not None
        tgt0 = pos0.entry_price + 1.5 * pos0.initial_risk_per_unit
        dec_part0 = await orch.process_bar(
            Bar5m("2026-12-15T09:50:00-05:00", "09:50", 102.0, tgt0 + 0.2, 101.9, tgt0, 1800.0, estimated_rt_cost_price=0.05),
            profiles[sym0],
        )
        assert dec_part0.action == OrderAction.SCALE_OUT_PARTIAL
        assert "PARTIAL TAKEN" in orch.notifier.slack.sent_messages[-1]["text"]

        dec_eod0 = await orch.process_bar(
            Bar5m("2026-12-15T15:55:00-05:00", "15:55", tgt0, tgt0 + 0.5, tgt0 - 0.1, tgt0 + 0.4, 1500.0, estimated_rt_cost_price=0.05),
            profiles[sym0],
        )
        assert dec_eod0.action == OrderAction.EXIT_FULL
        assert "WIN" in orch.notifier.slack.sent_messages[-1]["text"]
        assert sym0 not in orch.active_positions
        assert len(orch.storage.load_closed_trades(symbol=sym0)) == 1

        # Checklist #3: Structured Rejection & Decision Auditing persisted in SQLite & JSONL
        action_summary = orch.storage.action_frequency_summary()
        assert action_summary["ENTER_MARKETABLE_LIMIT"] == 5
        assert action_summary["PLACE_PASSIVE_RETEST_LIMIT"] == 5
        assert action_summary["SCALE_OUT_PARTIAL"] == 1
        assert action_summary["EXIT_FULL"] == 1
        assert (tmp_path / "decisions.jsonl").exists()
        assert len((tmp_path / "decisions.jsonl").read_text(encoding="utf-8").splitlines()) == 13
    finally:
        orch.storage.close()


@pytest.mark.asyncio
async def test_railway_volume_persistence_and_restart_recovery(tmp_path, monkeypatch) -> None:
    """Verify RAILWAY_VOLUME_MOUNT_PATH auto-resolution and full open-position restart recovery."""
    from bot.config.settings import load_settings
    from bot.strategy.vice5_brain import EngineState

    # 1. Railway persistent volume auto-resolution
    vol_dir = tmp_path / "railway_data"
    monkeypatch.setenv("RAILWAY_VOLUME_MOUNT_PATH", str(vol_dir))
    loaded = load_settings(settings_path=tmp_path / "nonexistent.yaml", env_file=None)
    assert loaded.storage.sqlite_path == str(vol_dir / "vice5_bot.db")
    assert loaded.logging.json_log_path == str(vol_dir / "logs" / "vice5_decisions.jsonl")
    assert loaded.notifications.reddit_outbox_dir == str(vol_dir / "outbox" / "reddit")

    # 2. Restart recovery preserves active position + Slack/GChat thread metadata cleanly
    db_path = str(tmp_path / "restart.db")
    settings = EngineSettings(
        vice5=Vice5Settings(account_equity=100_000.0, release_all_valid_signals=True),
        storage=StorageSettings(sqlite_path=db_path),
        logging=LoggingSettings(
            json_log_path=str(tmp_path / "dec.jsonl"),
            text_log_path=str(tmp_path / "eng.log"),
        ),
        notifications=NotificationSettings(
            slack_enabled=False,
            gchat_enabled=False,
            reddit_enabled=False,
            reddit_outbox_dir=str(tmp_path / "reddit_rec"),
        ),
    )

    prof = SymbolProfile(symbol="R_100", description="Volatility 100 Index", submarket="random_index")
    orch1 = VICE5Orchestrator(settings)
    try:
        cfg = replace(PRESET_CONFIGS["US_EQUITY_SIP"], symbol="R_100", eod_flatten_hhmm="", allowed_windows=(("00:00", "23:59"),))
        b1 = VICE5Brain(cfg, account_equity=100_000.0)
        b1.preload_noise_sigma({"09:45": [0.005] * 6, "09:50": [0.005] * 6})
        b1.start_new_session(100.0, 100.0)
        for i in range(14):
            s = 1.0 if i % 2 == 0 else -1.0
            b1.warmup_bar(Bar5m(f"2026-12-15T08:{i * 5:02d}:00-05:00" if i < 12 else f"2026-12-15T09:{(i - 12) * 5:02d}:00-05:00",
                                f"08:{i * 5:02d}" if i < 12 else f"09:{(i - 12) * 5:02d}",
                                100.0 - s * 0.5, 101.0, 99.0, 100.0 + s * 0.5, 1000.0, estimated_rt_cost_price=0.05))
        for j, slot in enumerate(("09:10", "09:15", "09:20", "09:25", "09:30", "09:35", "09:40")):
            s = 1.0 if j % 2 == 0 else -1.0
            b1.warmup_bar(Bar5m(f"2026-12-15T{slot}:00-05:00", slot, 100.0 - s * 0.1, 100.2, 99.8, 100.0 + s * 0.1, 900.0, estimated_rt_cost_price=0.05))
        orch1.register_brain(prof, b1)
        dec = await orch1.process_bar(
            Bar5m("2026-12-15T09:45:00-05:00", "09:45", 100.1, 102.1, 100.05, 102.0, 2600.0, estimated_rt_cost_price=0.05),
            prof,
        )
        assert dec.action == OrderAction.ENTER_MARKETABLE_LIMIT
        saved_pos = orch1.active_positions["R_100"]
        saved_pos.metadata["slack_thread_ts"] = "1797300000.123456"
        saved_pos.metadata["gchat_thread_name"] = "spaces/AAQAq8qjmNw/threads/abc"
        orch1.storage.upsert_position(saved_pos)
    finally:
        orch1.storage.close()

    # Reboot fresh orchestrator against same SQLite DB
    orch2 = VICE5Orchestrator(settings)
    try:
        persisted = orch2.storage.load_open_positions()
        assert len(persisted) == 1
        cfg2 = replace(PRESET_CONFIGS["US_EQUITY_SIP"], symbol="R_100", eod_flatten_hhmm="", allowed_windows=(("00:00", "23:59"),))
        b2 = VICE5Brain(cfg2, account_equity=100_000.0)
        b2.start_new_session(100.0, 100.0)
        orch2.register_brain(prof, b2)
        dummy_latest = Candle("R_100", 300, int(datetime(2026, 12, 15, 14, 45, tzinfo=UTC).timestamp()), 102.0, 102.2, 101.9, 102.1)
        ok = orch2._restore_persisted_position_for_symbol(prof, b2, persisted[0], dummy_latest)
        assert ok is True
        assert b2.state == EngineState.IN_POSITION
        assert b2.position is not None and b2.position.entry_price == saved_pos.entry_price
        assert orch2.active_positions["R_100"].metadata["slack_thread_ts"] == "1797300000.123456"
        assert orch2.active_positions["R_100"].metadata["gchat_thread_name"] == "spaces/AAQAq8qjmNw/threads/abc"

        # Next bar hits hard stop -> exits in the SAME Slack & Google Chat threads!
        stop_px = b2.position.current_stop
        dec_exit = await orch2.process_bar(
            Bar5m("2026-12-15T09:50:00-05:00", "09:50", 101.9, 102.0, stop_px - 0.1, stop_px, 1200.0, estimated_rt_cost_price=0.05),
            prof,
        )
        assert dec_exit.action == OrderAction.EXIT_FULL
        assert orch2.notifier.slack.sent_messages[-1]["thread_ts"] == "1797300000.123456"
        assert orch2.notifier.gchat.sent_messages[-1]["thread_name"] == "spaces/AAQAq8qjmNw/threads/abc"
        assert "R_100" not in orch2.active_positions
        assert len(orch2.storage.load_open_positions()) == 0
    finally:
        orch2.storage.close()


@pytest.mark.asyncio
async def test_m1_overnight_eod_wrap_opening_range_and_daily_reset_rollover(tmp_path) -> None:
    """Verify M1 overnight EOD wrap (asia_oceania_OTC), 5-bar opening range, dynamic partial-R,
    and clean settlement of open positions across discontinuous daily-reset rollovers."""
    from bot.config.settings import ManagementSettings
    from bot.notifications.formatter import build_trade_opened_bundle
    from bot.strategy.signal_bridge import build_opened_signal_and_position
    from bot.strategy.vice5_brain import Direction

    vcfg = Vice5Settings(allow_ohlc_volume_fallback=True)
    p_asia = SymbolProfile(symbol="OTC_N225", market="indices", submarket="asia_oceania_OTC")
    b_asia = VICE5Brain(build_asset_config(p_asia, vcfg), account_equity=10_000.0)
    assert b_asia.cfg.allowed_windows == (("19:05", "02:30"),)
    assert b_asia.cfg.eod_flatten_hhmm == "03:00"
    assert b_asia._is_eod_flatten("19:31") is False
    assert b_asia._is_eod_flatten("23:59") is False
    assert b_asia._is_eod_flatten("02:59") is False
    assert b_asia._is_eod_flatten("03:00") is True
    assert b_asia._is_eod_flatten("12:00") is True
    assert b_asia._is_eod_flatten("19:05") is False

    # Overnight Asia session anchor stays constant across 00:00 UTC in EDT (summer)
    ep_edt_before = int(datetime(2026, 7, 15, 23, 30, tzinfo=UTC).timestamp())  # 19:30 EDT
    ep_edt_after = int(datetime(2026, 7, 16, 1, 0, tzinfo=UTC).timestamp())     # 21:00 EDT
    assert session_key_for_bar(ep_edt_before, AssetClass.INDEX_FUTURES, submarket="asia_oceania_OTC") == (
        session_key_for_bar(ep_edt_after, AssetClass.INDEX_FUTURES, submarket="asia_oceania_OTC")
    )

    # 5-bar M1 opening range accumulates bars 1..5 and locks on bar 6
    b_asia.start_new_session(100.0, 100.0)
    for i, (h, lo) in enumerate([(101, 99), (103, 100), (102, 98), (104, 101), (102, 99.5), (120, 80)], start=1):
        b_asia.warmup_bar(Bar5m(f"2026-12-15T19:0{i}:00-05:00", f"19:0{i}", 100.0, float(h), float(lo), 100.0, 0.0, has_volume=False))
    assert b_asia.opening_range_high == 104.0
    assert b_asia.opening_range_low == 98.0

    # Dynamic hybrid_partial_r (1.75R) + passive_ttl_bars (4) rendered accurately
    cfg_dyn = replace(PRESET_CONFIGS["US_EQUITY_SIP"], exit_mode=ExitMode.MODE_B_HYBRID_SCALP, hybrid_partial_r=1.75, passive_ttl_bars=4)
    b_dyn = VICE5Brain(cfg_dyn, account_equity=100_000.0)
    b_dyn.start_new_session(100.0, 100.0)
    bar0 = Bar5m("2026-12-15T09:45:00-05:00", "09:45", 100.0, 102.0, 99.8, 101.8, 2000.0)
    b_dyn.warmup_bar(bar0)
    b_dyn.position = b_dyn._open_position(Direction.LONG, 101.0, 99.0, 100.5, 99.2, 10.0, bar0)
    from bot.strategy.vice5_brain import EngineState, SignalDecision
    b_dyn.state = EngineState.IN_POSITION
    dec_part = b_dyn.on_bar_close(Bar5m("2026-12-15T09:46:00-05:00", "09:46", 101.5, 104.8, 101.4, 104.6, 2000.0))
    assert dec_part.action == OrderAction.SCALE_OUT_PARTIAL
    assert "HYBRID_PARTIAL_1.75R_FILLED" in dec_part.reason_codes
    assert dec_part.diagnostics["hybrid_partial_r"] == 1.75
    fake_entry_dec = SignalDecision(bar0.timestamp_et, "NVDA", EngineState.PENDING_RETEST_LIMIT, OrderAction.PLACE_PASSIVE_RETEST_LIMIT, Direction.LONG, ["VICE5_BAR1_PASSIVE_LIMIT_ROUTED"], limit_price=101.0, stop_loss=99.0, qty=10.0)
    sig, pos, ms = build_opened_signal_and_position(b_dyn, fake_entry_dec, bar0, timeframe_sec=60)
    bundle = build_trade_opened_bundle(pos, sig, ms, SymbolProfile(symbol="NVDA", description="NVIDIA"), ManagementSettings(), 0.0075)
    assert "4-BAR TTL" in str(bundle.slack_blocks)
    assert "+1.75R" in bundle.reddit_markdown
    assert "PASSIVE LIMIT" in bundle.gchat_text

    # Daily-reset rollover settles active position cleanly (no orphan left in SQLite!)
    settings = EngineSettings(
        vice5=Vice5Settings(account_equity=10_000.0, release_all_valid_signals=True),
        storage=StorageSettings(sqlite_path=str(tmp_path / "rd.db")),
        logging=LoggingSettings(json_log_path=str(tmp_path / "rd.jsonl"), text_log_path=str(tmp_path / "rd.log")),
        notifications=NotificationSettings(slack_enabled=False, gchat_enabled=False, reddit_enabled=False, reddit_outbox_dir=str(tmp_path / "rd_red")),
    )
    orch = VICE5Orchestrator(settings)
    try:
        p_rd = SymbolProfile(symbol="RDBULL", submarket="random_daily", primary_timeframe=60)
        b_rd = orch.get_or_create_brain(p_rd, reference_price=1100.0)
        ep1 = int(datetime(2026, 12, 14, 23, 58, tzinfo=UTC).timestamp())
        ep2 = int(datetime(2026, 12, 15, 0, 0, tzinfo=UTC).timestamp())
        orch.hydrate_candles(p_rd, [Candle("RDBULL", 60, ep1, 1098.0, 1102.0, 1097.0, 1100.0)])
        bar_pre = candle_to_bar5m(Candle("RDBULL", 60, ep1, 1098.0, 1102.0, 1097.0, 1100.0), p_rd)
        b_rd.position = b_rd._open_position(Direction.LONG, 1090.0, 1080.0, 1092.0, 1085.0, 1.0, bar_pre)
        b_rd.state = EngineState.IN_POSITION
        edec = SignalDecision(bar_pre.timestamp_et, "RDBULL", EngineState.IN_POSITION, OrderAction.ENTER_MARKETABLE_LIMIT, Direction.LONG, ["VICE5_BAR1_IGNITION_CONFIRMED"], limit_price=1090.0, stop_loss=1080.0, qty=1.0)
        _, rd_pos, _ = build_opened_signal_and_position(b_rd, edec, bar_pre, timeframe_sec=60)
        orch.active_positions["RDBULL"] = rd_pos
        orch.storage.upsert_position(rd_pos)

        # Midnight UTC reset from 1100 -> 1000 must close the trade at prev_close (1100, +1.0R) and leave 0 open!
        await orch.process_closed_candle(Candle("RDBULL", 60, ep2, 1000.0, 1002.0, 999.0, 1001.0), p_rd)
        assert "RDBULL" not in orch.active_positions
        assert len(orch.storage.load_open_positions()) == 0
        closed = orch.storage.load_closed_trades(symbol="RDBULL")
        assert len(closed) == 1 and closed[0].exit == pytest.approx(1100.0) and closed[0].r_multiple == pytest.approx(1.0)
    finally:
        orch.storage.close()

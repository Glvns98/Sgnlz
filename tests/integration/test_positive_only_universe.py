"""Tests ensuring positive-only universe lock restricts bot strictly to 36 positive-OOS symbols."""

from __future__ import annotations

import logging
import time
from pathlib import Path

import pytest

from backend.application.runtime import PirateRuntime
from backend.config.presets import PresetRegistry
from backend.config.settings import (
    AppSettings,
    BridgeSettings,
    DerivSettings,
    ExecutionSettings,
    LoggingSettings,
    NotificationSettings,
    StorageSettings,
    TerminalSettings,
)
from backend.core.enums import Direction, ExecutionMode, PositionStatus, TradingMode
from backend.core.models import Position
from backend.market_data.discovery import (
    get_active_positive_symbols,
    is_symbol_active_in_profile,
    parse_active_symbols_payload,
)
from backend.storage.repository import SQLiteRepository


def test_validated_v4_net_positive_universe_is_exact_36_and_blocks_all_58_losers() -> None:
    presets = PresetRegistry(profile_dir="config/symbol_profiles")
    tier_a, tier_b, tier_c_pos, excluded = get_active_positive_symbols(presets)

    assert len(tier_a) == 12
    assert len(tier_b) == 17
    assert len(tier_c_pos) == 7
    assert len(excluded) == 58
    assert len(tier_a) + len(tier_b) + len(tier_c_pos) == 36
    assert len(tier_a) + len(tier_b) + len(tier_c_pos) + len(excluded) == 94

    for allowed in ("cryBTCUSD", "frxGBPAUD", "stpRNG2", "BOOM50", "frxGBPUSD", "CRASH50", "OTC_NDX"):
        assert is_symbol_active_in_profile(allowed, presets) is True, allowed

    for blocked in ("frxXAUUSD", "frxXAGUSD", "cryETHUSD", "BOOM150N", "JD50", "stpRNG", "WLDGBP", "RB100", "UNKNOWN_X"):
        assert is_symbol_active_in_profile(blocked, presets) is False, blocked


def test_discovery_filters_to_36_only_when_enabled_and_preserves_all_when_disabled() -> None:
    presets = PresetRegistry(profile_dir="config/symbol_profiles")
    assert presets.config_manager is not None
    all_syms = sorted(presets.config_manager.loaded_overrides.keys()) + ["FAKE_SYM"]
    raw_payload = [
        {
            "underlying_symbol": sym,
            "display_name": sym,
            "market": "synthetic_index",
            "submarket": "random_index",
            "pip_size": 0.01,
            "exchange_is_open": 1,
            "is_trading_suspended": 0,
        }
        for sym in all_syms
    ]

    filtered = parse_active_symbols_payload(
        raw_payload, presets, max_symbols=150, only_positive_profiles=True
    )
    assert len(filtered) == 36
    kept = {m.symbol.upper() for m in filtered}
    assert "FAKE_SYM" not in kept
    assert "FRXXAUUSD" not in kept
    assert "CRYETHUSD" not in kept
    assert "JD50" not in kept
    assert "CRYBTCUSD" in kept
    assert "FRXGBPAUD" in kept
    assert "FRXGBPUSD" in kept

    unfiltered = parse_active_symbols_payload(
        raw_payload, presets, max_symbols=150, only_positive_profiles=False
    )
    assert len(unfiltered) == 95


@pytest.mark.asyncio
async def test_runtime_prunes_zombie_paper_positions_on_excluded_symbols_and_keeps_live_intact(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    db_path = tmp_path / "universe.db"
    repo = SQLiteRepository(str(db_path), backup_dir=str(tmp_path / "bkp"))

    def _mk_pos(pid: str, sym: str, *, is_live: bool) -> Position:
        return Position(
            position_id=pid,
            symbol=sym,
            display_name=sym,
            direction=Direction.BUY,
            entry_price=100.0,
            entry_time=time.time() - 600,
            stake_usd=10.0,
            multiplier=100,
            atr_at_entry=1.0,
            initial_stop_price=98.0,
            current_stop_price=98.0,
            ref_target_price=104.0,
            active_trail_price=98.0,
            signal_reason="PB",
            status=PositionStatus.OPEN,
            is_live_execution=is_live,
            execution_mode=ExecutionMode.DERIV_MULTIPLIER_DEMO if is_live else ExecutionMode.SIGNAL_AND_PAPER,
            trading_mode="DEMO" if is_live else "PAPER",
        )

    repo.persist_position_and_event(_mk_pos("p-jd50-paper", "JD50", is_live=False))
    repo.persist_position_and_event(_mk_pos("p-c50-paper", "CRASH50", is_live=False))
    repo.persist_position_and_event(_mk_pos("p-b50-demo", "BOOM50", is_live=True))

    settings = AppSettings(
        app_env="production",
        active_profile="validated_v4_net",
        symbol_profile_dir="config/symbol_profiles",
        deriv=DerivSettings(api_token="pat_dummy12345", app_id="12345", account_type="demo", only_positive_profiles=True),
        storage=StorageSettings(sqlite_path=str(db_path), backup_dir=str(tmp_path / "bkp")),
        execution=ExecutionSettings(
            mode=ExecutionMode.DERIV_MULTIPLIER_DEMO,
            trading_mode=TradingMode.DEMO,
            trade_only_confirmed_v3=True,
            execute_tier_b_live=False,
            restore_open_positions=True,
            multiplier_sync_on_startup=False,
        ),
        notifications=NotificationSettings(
            discord_enabled=False, slack_enabled=False, gchat_enabled=False, reddit_enabled=False, startup_verify_broadcast=False
        ),
        bridge=BridgeSettings(enabled=False, host="127.0.0.1", port=0),
        terminal=TerminalSettings(enable_interactive_cli=False),
        logging=LoggingSettings(level="INFO", json_log_path=str(tmp_path / "p.jsonl"), text_log_path=str(tmp_path / "p.log")),
    )

    caplog.set_level(logging.INFO)
    rt = PirateRuntime(settings)
    await rt.start(enable_market_feed=False, bind_bridge=False, print_banner=False, enable_periodic_summary=False)
    try:
        open_ids = {p.position_id for p in rt.position_mgr.get_open_snapshot()}
        assert "p-jd50-paper" not in open_ids
        assert "p-c50-paper" in open_ids
        assert "p-b50-demo" in open_ids
    finally:
        await rt.stop()

    joined = "\n".join(r.getMessage() for r in caplog.records)
    assert "ActiveUniverse=36 (A=12 B=17 C+=7 | Excluded=58)" in joined
    assert "PositiveOnly=True" in joined

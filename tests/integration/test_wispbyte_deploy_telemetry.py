"""Tests for Wispbyte deployment packaging, 24-48h forensic log telemetry, and regex compatibility."""

from __future__ import annotations

import logging
import re
import zipfile
from pathlib import Path

import pytest

from backend.application.runtime import PirateRuntime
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
from backend.core.enums import ExecutionMode, TradingMode
from backend.monitoring.logging_setup import ConsoleLogFormatter
from scripts.build_wispbyte_bundle import build_bundle
from scripts.forensic_symbol_audit import CLOSE_RE, LOG_LINE_RE, MULT_OPEN_RE, OPEN_RE


def test_console_formatter_includes_utc_date_and_redacts_secrets() -> None:
    fmt = ConsoleLogFormatter()
    rec = logging.LogRecord(
        name="backend.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Connected with token=pat_abc1234567890xyz and api_key=supersecret",
        args=(),
        exc_info=None,
    )
    out = fmt.format(rec)
    assert re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \| INFO", out), out
    assert "pat_abc1234567890xyz" not in out
    assert "supersecret" not in out
    assert "[REDACTED]" in out


def test_enriched_position_and_signal_logs_parse_with_forensic_audit_regexes() -> None:
    sample_lines = [
        "2026-12-24 06:00:01 | INFO    | backend.execution.multiplier_executor | abc123     | "
        "[MULT-EXEC DEMO] OPENED MULTUP stpRNG2 x100 $10.00 | cid=30012345 | spot=1200.50000 | SL=$5.00 TP=$10.00 | Comm=$0.04",
        "2026-12-24 06:00:02 | INFO    | backend.positions.manager | abc123     | "
        "[POSITION OPEN] BUY stpRNG2 (PB leg#1 SINGLE) @ 1200.50000 | InitSL=1195.50000 | TP=1210.50000 | x100 | Mode=DERIV_MULTIPLIER_DEMO | Tier=TIER_A | Stake=$10.00 | CapSL=Y | Cfg=validated_v4_net",
        "2026-12-24 06:15:00 | INFO    | backend.positions.manager | abc123     | "
        "[POSITION BE] BUY stpRNG2 | Tier=TIER_A | R=+0.55R | NewSL=1200.75000 | Banked=+0.00R | Mode=DERIV_MULTIPLIER_DEMO",
        "2026-12-24 06:30:00 | INFO    | backend.positions.manager | abc123     | "
        "[POSITION PARTIAL] BUY stpRNG2 | Tier=TIER_A | R=+1.50R | NewSL=1200.75000 | Banked=+0.75R | Rem=50% | Mode=DERIV_MULTIPLIER_DEMO",
        "2026-12-24 07:05:00 | INFO    | backend.positions.manager | abc123     | "
        "[POSITION CLOSED] BUY stpRNG2 | WIN | R=+1.85R (banked=+0.75R) | Exit=1211.00000 | Reason=TAKE_PROFIT | Tier=TIER_A | Setup=PB | Mode=DERIV_MULTIPLIER_DEMO | USD=+9.25 | MFE=+2.10R | MAE=-0.20R | Dur=65m | Slip=+0.00R",
        # Legacy HH:MM:SS format must still parse cleanly
        "07:05:00 | INFO    | backend.positions.manager | abc123     | "
        "[POSITION CLOSED] SELL R_25 | LOSS | R=-1.00R (banked=+0.00R) | Exit=2500.00000 | Reason=STOP_LOSS",
    ]

    parsed = []
    for line in sample_lines:
        m = LOG_LINE_RE.match(line)
        assert m is not None, f"LOG_LINE_RE failed on: {line}"
        parsed.append(m.groups()[4])

    mm = MULT_OPEN_RE.search(parsed[0])
    assert mm is not None
    assert "Comm=$0.04" in parsed[0]

    mo = OPEN_RE.match(parsed[1])
    assert mo is not None
    for fld in ("Tier=TIER_A", "Stake=$10.00", "CapSL=Y", "Cfg=validated_v4_net"):
        assert fld in parsed[1]

    assert "R=+0.55R" in parsed[2] and "NewSL=1200.75000" in parsed[2]
    assert "Banked=+0.75R" in parsed[3] and "Rem=50%" in parsed[3]

    mc_new = CLOSE_RE.match(parsed[4])
    assert mc_new is not None
    for fld in ("Tier=TIER_A", "Setup=PB", "Mode=DERIV_MULTIPLIER_DEMO", "USD=+9.25", "MFE=+2.10R", "MAE=-0.20R", "Dur=65m", "Slip=+0.00R"):
        assert fld in parsed[4]

    mc_old = CLOSE_RE.match(parsed[5])
    assert mc_old is not None


@pytest.mark.asyncio
async def test_runtime_startup_manifest_and_hourly_snapshot_logs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    secret_tok = "pat_TOPSECRETVALUE999"
    settings = AppSettings(
        app_env="production",
        active_profile="validated_v4_net",
        symbol_profile_dir="config/symbol_profiles",
        deriv=DerivSettings(
            api_token=secret_tok,
            app_id="12345",
            account_type="demo",
            ws_pool_size=5,
        ),
        storage=StorageSettings(
            sqlite_path=str(tmp_path / "test_runtime.db"),
            backup_dir=str(tmp_path / "backups"),
        ),
        execution=ExecutionSettings(
            mode=ExecutionMode.DERIV_MULTIPLIER_DEMO,
            trading_mode=TradingMode.DEMO,
            trade_only_confirmed_v3=True,
            execute_tier_b_live=False,
            base_stake_usd=10.0,
            min_multiplier_rr_ratio=1.0,
            restore_open_positions=False,
            multiplier_sync_on_startup=False,
        ),
        notifications=NotificationSettings(
            discord_enabled=False,
            slack_enabled=False,
            gchat_enabled=False,
            reddit_enabled=False,
            startup_verify_broadcast=False,
        ),
        bridge=BridgeSettings(enabled=False, host="127.0.0.1", port=0),
        terminal=TerminalSettings(enable_interactive_cli=False),
        logging=LoggingSettings(
            level="INFO",
            json_log_path=str(tmp_path / "pirate.jsonl"),
            text_log_path=str(tmp_path / "pirate.log"),
        ),
    )

    caplog.set_level(logging.INFO)
    rt = PirateRuntime(settings)
    await rt.start(enable_market_feed=False, bind_bridge=False, print_banner=False, enable_periodic_summary=False)
    try:
        snap_line = rt.log_hourly_snapshot()
    finally:
        await rt.stop()

    joined = "\n".join(r.getMessage() for r in caplog.records)
    assert "[STARTUP]" in joined
    assert "Profile=validated_v4_net" in joined
    assert "Overrides=94 (A=" in joined
    assert re.search(r"Overrides=94 \(A=\d+ B=\d+ C=\d+\)", joined) is not None
    assert "Mode=DERIV_MULTIPLIER_DEMO" in joined
    assert "TierGate=True" in joined
    assert "TierBLive=False" in joined
    assert "Bridge=127.0.0.1:0" in joined
    assert "[HOURLY SNAPSHOT]" in snap_line
    assert "DEMO(" in snap_line and "SHADOW(" in snap_line
    assert secret_tok not in joined


def test_build_wispbyte_bundle_creates_clean_zip_without_secrets(tmp_path: Path) -> None:
    out_zip = tmp_path / "wispbyte_deploy.zip"
    summary = build_bundle(output_zip=out_zip, fresh_db=True, include_env=False, skip_env_check=True)
    assert out_zip.is_file()
    assert summary["zip_mb"] < 5.0
    assert summary["preflight"]["overrides"] == 94
    assert summary["preflight"]["symmetric_locks"] == 0

    with zipfile.ZipFile(out_zip, "r") as zf:
        names = set(zf.namelist())

    for required in (
        "main.py",
        "requirements.txt",
        "requirements.wispbyte.txt",
        "config/settings.yaml",
        "config/symbol_profiles.json",
        "config/symbol_profiles/active.json",
        "config/symbol_profiles/validated_v4_net.json",
        "config/symbol_profiles/multiplier_specs.json",
    ):
        assert required in names, f"Missing required file in bundle: {required}"

    for n in names:
        assert n != ".env", "Secrets file .env must not be bundled by default"
        assert not n.startswith("secrets/"), f"Forbidden secrets path: {n}"
        assert not n.startswith("backend/research/"), f"Research module leaked into bundle: {n}"
        assert not n.startswith("tests/"), f"Test leaked into bundle: {n}"
        assert not n.startswith(".venv/"), f"Venv leaked into bundle: {n}"
        assert "__pycache__" not in n, f"Pycache leaked into bundle: {n}"

"""Non-destructive SQLite schema migrations with automatic pre-migration backup."""

from __future__ import annotations

import logging
import shutil
import sqlite3
import time
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 4

_POSITION_EXTRA_COLUMNS: tuple[tuple[str, str], ...] = (
    ("initial_stop_price", "REAL"),
    ("current_stop_price", "REAL"),
    ("initial_risk_distance", "REAL"),
    ("signal_id", "TEXT"),
    ("signal_type", "TEXT NOT NULL DEFAULT 'FLIP'"),
    ("preset_id", "TEXT NOT NULL DEFAULT 'legacy_amts_v5_import'"),
    ("market_category", "TEXT NOT NULL DEFAULT 'other'"),
    ("execution_mode", "TEXT NOT NULL DEFAULT 'SIGNAL_AND_PAPER'"),
    ("is_live_execution", "INTEGER NOT NULL DEFAULT 0"),
    ("lifecycle_stage", "TEXT NOT NULL DEFAULT 'OPEN'"),
    ("mfe_r", "REAL NOT NULL DEFAULT 0.0"),
    ("mae_r", "REAL NOT NULL DEFAULT 0.0"),
    ("current_price", "REAL NOT NULL DEFAULT 0.0"),
    ("unrealized_pnl_usd", "REAL NOT NULL DEFAULT 0.0"),
    ("discord_channel_id", "TEXT"),
    ("slack_channel", "TEXT"),
    ("slack_thread_ts", "TEXT"),
    ("gchat_space", "TEXT"),
    ("gchat_thread_name", "TEXT"),
    ("reddit_post_id", "TEXT"),
    ("exit_reason_code", "TEXT NOT NULL DEFAULT ''"),
    ("correlation_id", "TEXT NOT NULL DEFAULT ''"),
    ("updated_at", "REAL"),
    # Schema v3: partial-profit accounting, entry precision & config version tracking
    ("remaining_size_pct", "REAL NOT NULL DEFAULT 100.0"),
    ("banked_r", "REAL NOT NULL DEFAULT 0.0"),
    ("partial_exit_price", "REAL"),
    ("partial_exit_r", "REAL"),
    ("entry_mode", "TEXT NOT NULL DEFAULT 'IMMEDIATE_CLOSE'"),
    ("signal_reference_price", "REAL"),
    ("entry_improvement_atr", "REAL NOT NULL DEFAULT 0.0"),
    ("config_version", "TEXT NOT NULL DEFAULT 'baseline_v1'"),
    # Schema v4: autonomous Deriv Multiplier execution metadata
    ("stack_index", "INTEGER NOT NULL DEFAULT 1"),
    ("trading_mode", "TEXT NOT NULL DEFAULT 'PAPER'"),
    ("leg_mode", "TEXT NOT NULL DEFAULT 'SINGLE'"),
)


def create_sqlite_backup(db_path: Path, backup_dir: Path) -> Path | None:
    """Create a consistent online backup using SQLite's backup API."""
    if not db_path.is_file() or db_path.stat().st_size == 0:
        return None
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    dest = backup_dir / f"{db_path.stem}_{ts}.db"
    if dest.exists():
        shutil.copy2(db_path, dest)
        return dest
    with closing(sqlite3.connect(str(db_path))) as src, closing(sqlite3.connect(str(dest))) as dst:
        src.backup(dst)
    logger.info("Created SQLite backup at %s", dest)
    return dest


def run_migrations(db_path: str | Path, backup_dir: str | Path = "data/backups") -> int:
    """
    Safely migrate SQLite DB to SCHEMA_VERSION without deleting any historical rows.
    Returns the applied schema version.
    """
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    existed_before = path.is_file() and path.stat().st_size > 0
    if existed_before:
        with closing(sqlite3.connect(str(path))) as check_conn:
            check_conn.execute("PRAGMA busy_timeout=5000")
            tables = {
                r[0]
                for r in check_conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            cur_ver = 0
            if "schema_migrations" in tables:
                row = check_conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
                cur_ver = int(row[0]) if row and row[0] is not None else 0
        if cur_ver < SCHEMA_VERSION:
            create_sqlite_backup(path, Path(backup_dir))

    with closing(sqlite3.connect(str(path))) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")

        with conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at REAL NOT NULL,
                    description TEXT NOT NULL
                )
                """
            )

            # Ensure base positions table exists (matches legacy bot/Pirate/amts.py columns)
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS positions (
                    position_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    status TEXT NOT NULL,
                    entry_price REAL NOT NULL,
                    entry_time REAL NOT NULL,
                    exit_price REAL,
                    exit_time REAL,
                    stake_usd REAL NOT NULL,
                    multiplier INTEGER NOT NULL DEFAULT 100,
                    atr_at_entry REAL NOT NULL,
                    ref_stop_price REAL NOT NULL,
                    ref_target_price REAL NOT NULL,
                    realized_pnl_pts REAL,
                    realized_pnl_pct REAL,
                    realized_pnl_usd REAL,
                    r_multiple REAL,
                    max_favorable_pts REAL,
                    max_adverse_pts REAL,
                    signal_reason TEXT,
                    close_reason TEXT,
                    discord_thread_id TEXT,
                    discord_status_msg_id TEXT,
                    deriv_contract_id TEXT,
                    monitor_thread_name TEXT,
                    break_even_active INTEGER NOT NULL DEFAULT 0,
                    partial_stage INTEGER NOT NULL DEFAULT 0,
                    runner_active INTEGER NOT NULL DEFAULT 0
                )
                """
            )

            existing_cols = {
                r["name"] for r in conn.execute("PRAGMA table_info(positions)").fetchall()
            }
            for col_name, col_def in _POSITION_EXTRA_COLUMNS:
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE positions ADD COLUMN {col_name} {col_def}")

            # Non-destructive backfill of immutable initial_stop_price & initial_risk_distance
            # Legacy rows with break_even_active=1 had ref_stop_price overwritten to entry_price;
            # reconstruct initial stop from entry ± 1.5 * atr_at_entry (exact legacy rule).
            conn.execute(
                """
                UPDATE positions
                SET
                    initial_stop_price = CASE
                        WHEN break_even_active = 1 AND atr_at_entry > 0 AND ABS(ref_stop_price - entry_price) < 1e-9 THEN
                            CASE WHEN direction = 'BUY'
                                 THEN entry_price - (1.5 * atr_at_entry)
                                 ELSE entry_price + (1.5 * atr_at_entry)
                            END
                        ELSE ref_stop_price
                    END,
                    current_stop_price = COALESCE(current_stop_price, ref_stop_price),
                    updated_at = COALESCE(updated_at, exit_time, entry_time)
                WHERE initial_stop_price IS NULL OR current_stop_price IS NULL
                """
            )
            conn.execute(
                """
                UPDATE positions
                SET
                    initial_risk_distance = ABS(entry_price - initial_stop_price),
                    lifecycle_stage = CASE
                        WHEN status = 'CLOSED' THEN 'CLOSED'
                        WHEN runner_active = 1 THEN 'RUNNER'
                        WHEN partial_stage >= 1 THEN 'PARTIAL'
                        WHEN break_even_active = 1 THEN 'BREAKEVEN'
                        ELSE 'OPEN'
                    END,
                    current_price = CASE
                        WHEN current_price = 0.0 THEN COALESCE(exit_price, entry_price)
                        ELSE current_price
                    END,
                    mfe_r = CASE
                        WHEN mfe_r = 0.0 AND ABS(entry_price - initial_stop_price) > 1e-12 AND max_favorable_pts IS NOT NULL
                        THEN max_favorable_pts / ABS(entry_price - initial_stop_price)
                        ELSE mfe_r
                    END,
                    mae_r = CASE
                        WHEN mae_r = 0.0 AND ABS(entry_price - initial_stop_price) > 1e-12 AND max_adverse_pts IS NOT NULL
                        THEN max_adverse_pts / ABS(entry_price - initial_stop_price)
                        ELSE mae_r
                    END
                WHERE initial_risk_distance IS NULL OR initial_risk_distance = 0.0
                """
            )

            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_positions_symbol_status ON positions (symbol, status)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_positions_entry_time ON positions (entry_time DESC)"
            )

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS instruments (
                    symbol TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    category_label TEXT NOT NULL,
                    channel_slug TEXT NOT NULL,
                    submarket TEXT NOT NULL DEFAULT '',
                    subgroup TEXT NOT NULL DEFAULT '',
                    pip_size REAL NOT NULL DEFAULT 0.0001,
                    pip_decimals INTEGER NOT NULL DEFAULT 4,
                    is_open INTEGER NOT NULL DEFAULT 1,
                    preset_id TEXT NOT NULL DEFAULT 'default',
                    updated_at REAL NOT NULL
                )
                """
            )

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS market_candles (
                    symbol TEXT NOT NULL,
                    timeframe_sec INTEGER NOT NULL,
                    epoch INTEGER NOT NULL,
                    open REAL NOT NULL,
                    high REAL NOT NULL,
                    low REAL NOT NULL,
                    close REAL NOT NULL,
                    volume REAL NOT NULL DEFAULT 0.0,
                    feed_time REAL,
                    server_time REAL,
                    PRIMARY KEY (symbol, timeframe_sec, epoch)
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_candles_sym_tf ON market_candles (symbol, timeframe_sec, epoch DESC)"
            )

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS strategy_configs (
                    preset_id TEXT PRIMARY KEY,
                    label TEXT NOT NULL,
                    source TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS signals (
                    signal_id TEXT PRIMARY KEY,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    symbol TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    market_category TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    signal_type TEXT NOT NULL,
                    state TEXT NOT NULL,
                    execution_tf_sec INTEGER NOT NULL,
                    htf_tf_sec INTEGER NOT NULL,
                    htf_bias TEXT NOT NULL,
                    htf_close REAL,
                    htf_ema REAL,
                    entry_reference REAL NOT NULL,
                    initial_stop_loss REAL NOT NULL,
                    reference_take_profit REAL NOT NULL,
                    initial_risk_distance REAL NOT NULL,
                    reward_risk_ratio REAL NOT NULL,
                    baseline_value REAL NOT NULL,
                    atr_value REAL NOT NULL,
                    chop_value REAL NOT NULL,
                    er_value REAL NOT NULL,
                    vwap_value REAL,
                    vwap_relation TEXT NOT NULL,
                    rvol_value REAL NOT NULL,
                    rvol_status TEXT NOT NULL,
                    regime_label TEXT NOT NULL,
                    session_active INTEGER NOT NULL,
                    preset_id TEXT NOT NULL,
                    candle_open_time INTEGER NOT NULL,
                    candle_close_time INTEGER NOT NULL,
                    feed_time REAL,
                    server_processed_time REAL NOT NULL,
                    notification_delivered_time REAL,
                    is_executed INTEGER NOT NULL DEFAULT 0,
                    invalidation_reason TEXT NOT NULL DEFAULT '',
                    reason TEXT NOT NULL DEFAULT '',
                    correlation_id TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_signals_sym_time ON signals (symbol, candle_close_time DESC)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_signals_state ON signals (state, candle_close_time DESC)"
            )

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS trade_events (
                    event_id TEXT PRIMARY KEY,
                    position_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    price REAL NOT NULL,
                    r_multiple REAL NOT NULL,
                    stop_price REAL,
                    signal_id TEXT,
                    exit_reason TEXT,
                    note TEXT NOT NULL DEFAULT '',
                    correlation_id TEXT NOT NULL DEFAULT '',
                    timestamp REAL NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    FOREIGN KEY (position_id) REFERENCES positions(position_id)
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_trade_events_pos ON trade_events (position_id, timestamp ASC)"
            )

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS notification_events (
                    event_id TEXT PRIMARY KEY,
                    event_type TEXT NOT NULL,
                    priority INTEGER NOT NULL,
                    dedupe_key TEXT NOT NULL UNIQUE,
                    symbol TEXT NOT NULL DEFAULT '',
                    market_category TEXT NOT NULL DEFAULT '',
                    channel_slug TEXT NOT NULL DEFAULT 'live-feed',
                    signal_id TEXT,
                    position_id TEXT,
                    correlation_id TEXT NOT NULL DEFAULT '',
                    payload_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS notification_deliveries (
                    delivery_id TEXT PRIMARY KEY,
                    event_id TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 4,
                    next_attempt_at REAL NOT NULL,
                    external_message_id TEXT,
                    external_thread_id TEXT,
                    external_channel TEXT,
                    last_error TEXT,
                    delivered_at REAL,
                    updated_at REAL NOT NULL,
                    UNIQUE (event_id, provider),
                    FOREIGN KEY (event_id) REFERENCES notification_events(event_id)
                )
                """
            )
            deliv_cols = {
                r["name"] for r in conn.execute("PRAGMA table_info(notification_deliveries)").fetchall()
            }
            if "external_channel" not in deliv_cols:
                conn.execute("ALTER TABLE notification_deliveries ADD COLUMN external_channel TEXT")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_notif_deliv_poll ON notification_deliveries (provider, status, next_attempt_at)"
            )

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS performance_snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    execution_mode TEXT NOT NULL,
                    timestamp REAL NOT NULL,
                    metrics_json TEXT NOT NULL
                )
                """
            )

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS system_events (
                    event_id TEXT PRIMARY KEY,
                    level TEXT NOT NULL,
                    component TEXT NOT NULL,
                    message TEXT NOT NULL,
                    correlation_id TEXT NOT NULL DEFAULT '',
                    details_json TEXT NOT NULL DEFAULT '{}',
                    timestamp REAL NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_system_events_time ON system_events (timestamp DESC)"
            )

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS user_preferences (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS multiplier_contracts (
                    contract_id TEXT PRIMARY KEY,
                    position_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    contract_type TEXT NOT NULL,
                    trading_mode TEXT NOT NULL DEFAULT 'DEMO',
                    leg_type TEXT NOT NULL DEFAULT 'SINGLE',
                    stack_index INTEGER NOT NULL DEFAULT 1,
                    multiplier INTEGER NOT NULL,
                    stake_usd REAL NOT NULL,
                    entry_spot REAL NOT NULL,
                    initial_stop_price REAL NOT NULL,
                    current_stop_price REAL NOT NULL,
                    target_price REAL,
                    initial_risk_distance REAL NOT NULL,
                    native_sl_usd REAL,
                    native_tp_usd REAL,
                    commission_usd REAL NOT NULL DEFAULT 0.0,
                    min_sl_usd REAL,
                    max_sl_usd REAL,
                    virtual_sl_price REAL,
                    virtual_tp_price REAL,
                    break_even_active INTEGER NOT NULL DEFAULT 0,
                    step1_active INTEGER NOT NULL DEFAULT 0,
                    trailing_stage TEXT NOT NULL DEFAULT 'OPEN',
                    status TEXT NOT NULL DEFAULT 'OPEN',
                    current_spot REAL,
                    live_pnl_usd REAL NOT NULL DEFAULT 0.0,
                    live_r_multiple REAL NOT NULL DEFAULT 0.0,
                    realized_pnl_usd REAL,
                    exit_spot REAL,
                    close_reason TEXT NOT NULL DEFAULT '',
                    opened_at REAL NOT NULL,
                    closed_at REAL,
                    updated_at REAL NOT NULL,
                    FOREIGN KEY (position_id) REFERENCES positions(position_id)
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_mult_contracts_pos ON multiplier_contracts (position_id)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_mult_contracts_status_sym ON multiplier_contracts (status, symbol)"
            )

            now = time.time()
            conn.execute(
                """
                INSERT OR IGNORE INTO schema_migrations (version, applied_at, description)
                VALUES (?, ?, ?)
                """,
                (
                    SCHEMA_VERSION,
                    now,
                    "Pirate AMTS v6 v4: autonomous Deriv multiplier_contracts table and position trading/leg metadata",
                ),
            )
    return SCHEMA_VERSION

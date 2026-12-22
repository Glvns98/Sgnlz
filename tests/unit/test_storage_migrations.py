"""Tests for non-destructive SQLite migrations against the real legacy DB copy."""

from __future__ import annotations

import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from backend.storage.migrations import SCHEMA_VERSION, run_migrations
from backend.storage.repository import SQLiteRepository


def test_migration_preserves_all_66_legacy_rows_and_repairs_be_initial_stop(tmp_path: Path) -> None:
    real_db = Path("bot/Pirate/amts_v6_multi_trades.db")
    if not real_db.is_file():
        pytest.skip("Legacy SQLite database not present in clean checkout")

    db_copy = tmp_path / "amts_copy.db"
    backup_dir = tmp_path / "backups"
    shutil.copy2(real_db, db_copy)

    # Record pre-migration counts
    with closing(sqlite3.connect(str(db_copy))) as conn:
        pre_total = conn.execute("SELECT COUNT(*) FROM positions").fetchone()[0]
        pre_by_status = dict(
            conn.execute("SELECT status, COUNT(*) FROM positions GROUP BY status").fetchall()
        )
        pre_be_rows = conn.execute(
            "SELECT position_id, direction, entry_price, atr_at_entry, ref_stop_price FROM positions WHERE break_even_active = 1"
        ).fetchall()

    assert pre_total == 66
    with closing(sqlite3.connect(str(db_copy))) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        already_migrated = False
        if "schema_migrations" in tables:
            row = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
            already_migrated = bool(row and row[0] is not None and int(row[0]) >= SCHEMA_VERSION)

    ver = run_migrations(db_copy, backup_dir=backup_dir)
    assert ver == SCHEMA_VERSION
    if not already_migrated:
        assert any(backup_dir.glob("amts_copy_*.db"))

    # Also verify pre-migration backup ALWAYS triggers when upgrading from legacy v1 schema
    legacy_db = tmp_path / "legacy_v1.db"
    legacy_bkp = tmp_path / "legacy_backups"
    with closing(sqlite3.connect(str(legacy_db))) as conn, conn:
        conn.execute(
            """
            CREATE TABLE positions (
                position_id TEXT PRIMARY KEY, symbol TEXT, display_name TEXT, direction TEXT,
                status TEXT, entry_price REAL, entry_time REAL, exit_price REAL, exit_time REAL,
                stake_usd REAL, multiplier INTEGER DEFAULT 100, atr_at_entry REAL,
                ref_stop_price REAL, ref_target_price REAL, realized_pnl_pts REAL,
                realized_pnl_pct REAL, realized_pnl_usd REAL, r_multiple REAL,
                max_favorable_pts REAL, max_adverse_pts REAL, signal_reason TEXT,
                close_reason TEXT, discord_thread_id TEXT, discord_status_msg_id TEXT,
                deriv_contract_id TEXT, monitor_thread_name TEXT,
                break_even_active INTEGER DEFAULT 0, partial_stage INTEGER DEFAULT 0,
                runner_active INTEGER DEFAULT 0
            )
            """
        )
        conn.execute(
            "INSERT INTO positions (position_id, symbol, display_name, direction, status, entry_price, entry_time, stake_usd, atr_at_entry, ref_stop_price, ref_target_price, break_even_active) VALUES ('b1','R_75','Vol 75','BUY','OPEN',100.0,1700000000.0,10.0,2.0,100.0,106.0,1)"
        )
    assert run_migrations(legacy_db, backup_dir=legacy_bkp) == SCHEMA_VERSION
    assert any(legacy_bkp.glob("legacy_v1_*.db"))
    legacy_repo = SQLiteRepository(str(legacy_db), backup_dir=str(legacy_bkp))
    repaired = legacy_repo.get_position("b1")
    assert repaired is not None and repaired.initial_stop_price == pytest.approx(97.0)

    # Verify idempotent re-run
    ver2 = run_migrations(db_copy, backup_dir=backup_dir)
    assert ver2 == SCHEMA_VERSION

    repo = SQLiteRepository(str(db_copy), backup_dir=str(backup_dir))
    assert repo.ping() is True
    summary = repo.count_summary()
    assert summary["positions"] == 66
    assert summary["positions_closed"] == pre_by_status.get("CLOSED", 0)
    assert summary["positions_open"] == pre_by_status.get("OPEN", 0)
    assert summary["positions_reset"] == pre_by_status.get("RESET", 0)

    # Verify every row has non-null initial_stop_price and positive initial_risk_distance
    for pid, direction, entry, atr, ref_sl in pre_be_rows:
        pos = repo.get_position(pid)
        assert pos is not None
        assert pos.initial_risk_distance > 0.0
        if abs(ref_sl - entry) < 1e-9 and atr > 0:
            expected_sl = entry - 1.5 * atr if direction == "BUY" else entry + 1.5 * atr
            assert pos.initial_stop_price == pytest.approx(expected_sl)

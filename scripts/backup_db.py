#!/usr/bin/env python3
"""Safe online SQLite backup, integrity verification, and retention utility."""

from __future__ import annotations

import argparse
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path


def backup_sqlite(db_path: Path, backup_dir: Path, keep: int = 10) -> Path:
    if not db_path.is_file():
        raise FileNotFoundError(f"Database file not found: {db_path}")
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    dest = backup_dir / f"{db_path.stem}_{ts}.db"
    with closing(sqlite3.connect(str(db_path))) as src, closing(sqlite3.connect(str(dest))) as dst:
        src.backup(dst)
    # Retention pruning
    existing = sorted(backup_dir.glob(f"{db_path.stem}_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in existing[max(1, keep) :]:
        old.unlink(missing_ok=True)
    return dest


def verify_sqlite(db_path: Path) -> dict[str, object]:
    with closing(sqlite3.connect(str(db_path))) as conn:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()]
        counts: dict[str, int] = {}
        for t in tables:
            counts[t] = int(conn.execute(f"SELECT COUNT(*) FROM [{t}]").fetchone()[0])
        status_breakdown = {}
        if "positions" in tables:
            status_breakdown = dict(
                conn.execute("SELECT status, COUNT(*) FROM positions GROUP BY status").fetchall()
            )
    return {
        "db_path": str(db_path),
        "integrity_check": integrity,
        "table_counts": counts,
        "positions_by_status": status_breakdown,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Online backup & integrity verifier for Pirate AMTS v6 SQLite DB.")
    parser.add_argument("--db", default="bot/Pirate/amts_v6_multi_trades.db")
    parser.add_argument("--backup-dir", default="data/backups")
    parser.add_argument("--keep", type=int, default=10)
    parser.add_argument("--verify", action="store_true", help="Run PRAGMA integrity_check and print counts.")
    args = parser.parse_args()

    db_path = Path(args.db)
    backup_path = backup_sqlite(db_path, Path(args.backup_dir), keep=args.keep)
    print(f"Backup created: {backup_path}")

    if args.verify:
        result = verify_sqlite(backup_path)
        print(f"Integrity check: {result['integrity_check']}")
        print(f"Positions by status: {result['positions_by_status']}")
        print(f"Table counts: {result['table_counts']}")
        if result["integrity_check"] != "ok":
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

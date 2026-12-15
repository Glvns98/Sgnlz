"""SQLite persistence for VICE-5 decisions, structured rejection auditing, positions, trades, and Noise Area cache.

Implements Checklist #3 (Structured Rejection Auditing):
  Every SignalDecision (both entries AND rejections) is persisted with its full
  reason_codes list and diagnostics JSON so regime shifts (e.g. GATE1_COST_TO_ATR_EXCEEDED
  or GATE3_LIQUIDITY_SWEEP_ABSORPTION_VOID spikes) can be monitored in real time.
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from bot.core.enums import (
    ExitReason,
    ManagementPolicy,
    TradeDirection,
    TradeStage,
)
from bot.core.models import ClosedTrade, Position, TradeSignal, utc_now
from bot.strategy.vice5_brain import SignalDecision


class SQLiteStorageEngine:
    """Thread-safe local SQLite store for VICE-5 state, trade journal, and rejection telemetry."""

    def __init__(self, db_path: str | Path = "data/vice5_bot.db") -> None:
        self.db_path = Path(db_path)
        if str(db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        cur = self._conn.cursor()
        cur.executescript(
            """
            PRAGMA journal_mode=WAL;

            CREATE TABLE IF NOT EXISTS config_versions (
                version TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                payload_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS signal_decisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recorded_at TEXT NOT NULL,
                timestamp_et TEXT NOT NULL,
                symbol TEXT NOT NULL,
                state TEXT NOT NULL,
                action TEXT NOT NULL,
                direction TEXT NOT NULL,
                limit_price REAL,
                stop_loss REAL,
                qty REAL,
                reason_codes_json TEXT NOT NULL,
                diagnostics_json TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_decisions_sym_ts
                ON signal_decisions(symbol, timestamp_et);
            CREATE INDEX IF NOT EXISTS idx_decisions_action
                ON signal_decisions(action);

            CREATE TABLE IF NOT EXISTS signals (
                signal_id TEXT PRIMARY KEY,
                timestamp TEXT NOT NULL,
                symbol TEXT NOT NULL,
                direction TEXT,
                signal_type TEXT NOT NULL,
                confidence REAL NOT NULL,
                entry_price REAL NOT NULL,
                suggested_stop REAL NOT NULL,
                initial_risk_distance REAL NOT NULL,
                released INTEGER NOT NULL DEFAULT 1,
                payload_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS open_positions (
                trade_id TEXT PRIMARY KEY,
                idempotency_key TEXT UNIQUE NOT NULL,
                symbol TEXT NOT NULL,
                direction TEXT NOT NULL,
                stage TEXT NOT NULL,
                entry_price REAL NOT NULL,
                current_price REAL NOT NULL,
                initial_stop REAL NOT NULL,
                current_stop REAL NOT NULL,
                take_profit REAL,
                stake REAL NOT NULL,
                remaining_fraction REAL NOT NULL,
                multiplier REAL NOT NULL,
                initial_risk_amount REAL NOT NULL,
                initial_risk_distance REAL NOT NULL,
                opened_at TEXT NOT NULL,
                last_updated_at TEXT NOT NULL,
                bars_held INTEGER NOT NULL,
                mfe_price REAL NOT NULL,
                mae_price REAL NOT NULL,
                mfe_r REAL NOT NULL,
                mae_r REAL NOT NULL,
                metadata_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS closed_trades (
                trade_id TEXT PRIMARY KEY,
                timestamp TEXT NOT NULL,
                closed_at TEXT NOT NULL,
                symbol TEXT NOT NULL,
                direction TEXT NOT NULL,
                entry REAL NOT NULL,
                initial_risk REAL NOT NULL,
                initial_stop REAL NOT NULL,
                final_stop REAL NOT NULL,
                exit REAL NOT NULL,
                exit_reason TEXT NOT NULL,
                duration_sec REAL NOT NULL,
                bars_held INTEGER NOT NULL,
                pnl REAL NOT NULL,
                r_multiple REAL NOT NULL,
                mfe REAL NOT NULL,
                mae REAL NOT NULL,
                payload_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS noise_sigma_cache (
                symbol TEXT PRIMARY KEY,
                updated_at TEXT NOT NULL,
                sigma_map_json TEXT NOT NULL
            );
            """
        )
        self._conn.commit()

    def prune_old_decisions(self, *, keep_no_action_rows: int = 200_000) -> int:
        """Retain all actionable decisions permanently while bounding routine NO_ACTION audit rows."""
        if keep_no_action_rows <= 0:
            return 0
        row = self._conn.execute(
            "SELECT MAX(id) AS mx FROM signal_decisions"
        ).fetchone()
        max_id = int(row["mx"]) if (row is not None and row["mx"] is not None) else 0
        cutoff = max_id - keep_no_action_rows
        if cutoff <= 0:
            return 0
        cur = self._conn.execute(
            "DELETE FROM signal_decisions WHERE id <= ? AND action = 'NO_ACTION'",
            (cutoff,),
        )
        self._conn.commit()
        return cur.rowcount

    def close(self) -> None:
        self._conn.close()

    def save_config_version(self, version: str, payload_json: str) -> None:
        self._conn.execute(
            """
            INSERT OR IGNORE INTO config_versions(version, created_at, payload_json)
            VALUES (?, ?, ?)
            """,
            (version, utc_now().isoformat(), payload_json),
        )
        self._conn.commit()

    def record_decision(self, decision: SignalDecision) -> None:
        """Persist every VICE-5 SignalDecision (entry, lifecycle, or rejection) for auditing."""
        self._conn.execute(
            """
            INSERT INTO signal_decisions(
                recorded_at, timestamp_et, symbol, state, action, direction,
                limit_price, stop_loss, qty, reason_codes_json, diagnostics_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                utc_now().isoformat(),
                decision.timestamp_et,
                decision.symbol,
                decision.state.value,
                decision.action.value,
                decision.direction.value,
                decision.limit_price,
                decision.stop_loss,
                decision.qty,
                json.dumps(list(decision.reason_codes)),
                json.dumps(dict(decision.diagnostics), default=str),
            ),
        )
        self._conn.commit()

    def rejection_frequency_summary(
        self,
        *,
        symbol: str | None = None,
        limit: int = 5000,
    ) -> dict[str, int]:
        """Aggregate structured reason_code frequencies to detect regime/friction shifts."""
        if symbol:
            rows = self._conn.execute(
                """
                SELECT reason_codes_json FROM signal_decisions
                WHERE symbol = ?
                ORDER BY id DESC LIMIT ?
                """,
                (symbol, limit),
            ).fetchall()
        else:
            rows = self._conn.execute(
                """
                SELECT reason_codes_json FROM signal_decisions
                ORDER BY id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()

        counts: Counter[str] = Counter()
        for row in rows:
            try:
                codes = json.loads(row["reason_codes_json"])
            except Exception:
                continue
            for code in codes:
                # Normalize parameterized codes like GATE1_COST_TO_ATR_EXCEEDED(18.2%)
                base = str(code).split("(", 1)[0]
                counts[base] += 1
        return dict(counts.most_common())

    def action_frequency_summary(self, *, symbol: str | None = None) -> dict[str, int]:
        if symbol:
            rows = self._conn.execute(
                "SELECT action, COUNT(*) AS cnt FROM signal_decisions WHERE symbol = ? GROUP BY action",
                (symbol,),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT action, COUNT(*) AS cnt FROM signal_decisions GROUP BY action"
            ).fetchall()
        return {str(r["action"]): int(r["cnt"]) for r in rows}

    def record_signal(self, signal: TradeSignal, *, released: bool = True) -> None:
        self._conn.execute(
            """
            INSERT OR REPLACE INTO signals(
                signal_id, timestamp, symbol, direction, signal_type, confidence,
                entry_price, suggested_stop, initial_risk_distance, released, payload_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                signal.signal_id,
                signal.timestamp.isoformat(),
                signal.symbol,
                signal.direction.value if signal.direction else None,
                signal.signal_type.value,
                signal.confidence,
                signal.entry_price,
                signal.suggested_stop,
                signal.initial_risk_distance,
                1 if released else 0,
                json.dumps(signal.to_dict(), default=str),
            ),
        )
        self._conn.commit()

    def upsert_position(self, pos: Position) -> None:
        self._conn.execute(
            """
            INSERT OR REPLACE INTO open_positions(
                trade_id, idempotency_key, symbol, direction, stage,
                entry_price, current_price, initial_stop, current_stop, take_profit,
                stake, remaining_fraction, multiplier, initial_risk_amount, initial_risk_distance,
                opened_at, last_updated_at, bars_held, mfe_price, mae_price, mfe_r, mae_r,
                metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pos.trade_id,
                pos.idempotency_key,
                pos.symbol,
                pos.direction.value,
                pos.stage.value,
                pos.entry_price,
                pos.current_price,
                pos.initial_stop,
                pos.current_stop,
                pos.take_profit,
                pos.stake,
                pos.remaining_fraction,
                pos.multiplier,
                pos.initial_risk_amount,
                pos.initial_risk_distance,
                pos.opened_at.isoformat(),
                pos.last_updated_at.isoformat(),
                pos.bars_held,
                pos.mfe_price,
                pos.mae_price,
                pos.mfe_r,
                pos.mae_r,
                json.dumps(pos.metadata, default=str),
            ),
        )
        self._conn.commit()

    def delete_position(self, trade_id: str) -> None:
        self._conn.execute("DELETE FROM open_positions WHERE trade_id = ?", (trade_id,))
        self._conn.commit()

    def load_open_positions(self) -> list[Position]:
        rows = self._conn.execute("SELECT * FROM open_positions ORDER BY opened_at ASC").fetchall()
        out: list[Position] = []
        for r in rows:
            meta: dict[str, Any] = {}
            try:
                meta = json.loads(r["metadata_json"])
            except Exception:
                meta = {}
            out.append(
                Position(
                    trade_id=str(r["trade_id"]),
                    idempotency_key=str(r["idempotency_key"]),
                    symbol=str(r["symbol"]),
                    direction=TradeDirection(str(r["direction"])),
                    stage=TradeStage(str(r["stage"])),
                    entry_price=float(r["entry_price"]),
                    current_price=float(r["current_price"]),
                    initial_stop=float(r["initial_stop"]),
                    current_stop=float(r["current_stop"]),
                    take_profit=float(r["take_profit"]) if r["take_profit"] is not None else None,
                    stake=float(r["stake"]),
                    remaining_fraction=float(r["remaining_fraction"]),
                    multiplier=float(r["multiplier"]),
                    initial_risk_amount=float(r["initial_risk_amount"]),
                    initial_risk_distance=float(r["initial_risk_distance"]),
                    opened_at=datetime.fromisoformat(str(r["opened_at"])),
                    last_updated_at=datetime.fromisoformat(str(r["last_updated_at"])),
                    bars_held=int(r["bars_held"]),
                    mfe_price=float(r["mfe_price"]),
                    mae_price=float(r["mae_price"]),
                    mfe_r=float(r["mfe_r"]),
                    mae_r=float(r["mae_r"]),
                    metadata=meta,
                )
            )
        return out

    def record_closed_trade(self, trade: ClosedTrade) -> None:
        self._conn.execute(
            """
            INSERT OR REPLACE INTO closed_trades(
                trade_id, timestamp, closed_at, symbol, direction,
                entry, initial_risk, initial_stop, final_stop, exit,
                exit_reason, duration_sec, bars_held, pnl, r_multiple, mfe, mae, payload_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                trade.trade_id,
                trade.timestamp.isoformat(),
                trade.closed_at.isoformat(),
                trade.symbol,
                trade.direction.value,
                trade.entry,
                trade.initial_risk,
                trade.initial_stop,
                trade.final_stop,
                trade.exit,
                trade.exit_reason.value,
                trade.duration_sec,
                trade.bars_held,
                trade.pnl,
                trade.r_multiple,
                trade.mfe,
                trade.mae,
                json.dumps(trade.to_dict(), default=str),
            ),
        )
        self._conn.commit()

    def load_closed_trades(self, *, symbol: str | None = None) -> list[ClosedTrade]:
        if symbol:
            rows = self._conn.execute(
                "SELECT payload_json FROM closed_trades WHERE symbol = ? ORDER BY closed_at ASC",
                (symbol,),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT payload_json FROM closed_trades ORDER BY closed_at ASC"
            ).fetchall()
        out: list[ClosedTrade] = []
        for r in rows:
            d = json.loads(r["payload_json"])
            out.append(
                ClosedTrade(
                    trade_id=str(d["trade_id"]),
                    timestamp=datetime.fromisoformat(str(d["timestamp"])),
                    closed_at=datetime.fromisoformat(str(d["closed_at"])),
                    symbol=str(d["symbol"]),
                    direction=TradeDirection(str(d["direction"])),
                    entry=float(d["entry"]),
                    initial_risk=float(d["initial_risk"]),
                    initial_stop=float(d["initial_stop"]),
                    final_stop=float(d["final_stop"]),
                    exit=float(d["exit"]),
                    exit_reason=ExitReason(str(d["exit_reason"])),
                    duration_sec=float(d["duration_sec"]),
                    bars_held=int(d["bars_held"]),
                    pnl=float(d["pnl"]),
                    r_multiple=float(d["r_multiple"]),
                    mfe=float(d["mfe"]),
                    mae=float(d["mae"]),
                    highest_profit=float(d["highest_profit"]),
                    lowest_drawdown=float(d["lowest_drawdown"]),
                    squeeze_state_at_entry=str(d["squeeze_state_at_entry"]),
                    squeeze_state_at_exit=str(d["squeeze_state_at_exit"]),
                    momentum_at_entry=float(d["momentum_at_entry"]),
                    momentum_at_exit=float(d["momentum_at_exit"]),
                    policy=ManagementPolicy(str(d["policy"])),
                    management_actions=tuple(d.get("management_actions", ())),
                    entry_quality=str(d.get("entry_quality", "UNKNOWN")),
                    management_quality=str(d.get("management_quality", "UNKNOWN")),
                    attribution_summary=str(d.get("attribution_summary", "")),
                )
            )
        return out

    def save_noise_sigma(self, symbol: str, sigma_map: dict[str, list[float]]) -> None:
        self._conn.execute(
            """
            INSERT OR REPLACE INTO noise_sigma_cache(symbol, updated_at, sigma_map_json)
            VALUES (?, ?, ?)
            """,
            (symbol, utc_now().isoformat(), json.dumps(sigma_map)),
        )
        self._conn.commit()

    def load_noise_sigma(self, symbol: str) -> dict[str, list[float]]:
        row = self._conn.execute(
            "SELECT sigma_map_json FROM noise_sigma_cache WHERE symbol = ?",
            (symbol,),
        ).fetchone()
        if row is None:
            return {}
        try:
            raw = json.loads(row["sigma_map_json"])
            return {str(k): [float(x) for x in v] for k, v in raw.items() if isinstance(v, list)}
        except Exception:
            return {}

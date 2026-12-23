"""Thread-safe SQLite WAL repository for Pirate AMTS v6."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from typing import Any

from backend.core.enums import (
    AlertPriority,
    ContractLegType,
    DeliveryStatus,
    Direction,
    ExecutionMode,
    LifecycleStage,
    NotificationEventType,
    PositionStatus,
    SignalState,
)
from backend.core.models import (
    Candle,
    InstrumentMeta,
    MultiplierContract,
    NotificationDelivery,
    NotificationEvent,
    Position,
    Signal,
    StrategyPreset,
    SystemEvent,
    TradeEvent,
)
from backend.storage.migrations import run_migrations


class SQLiteRepository:
    """Single authoritative persistence repository backed by SQLite WAL."""

    def __init__(self, db_path: str, backup_dir: str = "data/backups") -> None:
        self.db_path = db_path
        self.backup_dir = backup_dir
        self._lock = threading.RLock()
        run_migrations(db_path, backup_dir=backup_dir)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def ping(self) -> bool:
        try:
            with self._lock, closing(self._connect()) as conn:
                return conn.execute("SELECT 1").fetchone()[0] == 1
        except Exception:
            return False

    # ------------------------------------------------------------------
    # Instruments & Strategy Configs
    # ------------------------------------------------------------------
    def upsert_instruments(self, instruments: list[InstrumentMeta]) -> None:
        if not instruments:
            return
        with self._lock, closing(self._connect()) as conn, conn:
            conn.executemany(
                """
                INSERT INTO instruments (
                    symbol, display_name, category, category_label, channel_slug,
                    submarket, subgroup, pip_size, pip_decimals, is_open, preset_id, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol) DO UPDATE SET
                    display_name=excluded.display_name,
                    category=excluded.category,
                    category_label=excluded.category_label,
                    channel_slug=excluded.channel_slug,
                    submarket=excluded.submarket,
                    subgroup=excluded.subgroup,
                    pip_size=excluded.pip_size,
                    pip_decimals=excluded.pip_decimals,
                    is_open=excluded.is_open,
                    preset_id=excluded.preset_id,
                    updated_at=excluded.updated_at
                """,
                [
                    (
                        i.symbol,
                        i.display_name,
                        i.category.value,
                        i.category_label,
                        i.channel_slug,
                        i.submarket,
                        i.subgroup,
                        i.pip_size,
                        i.pip_decimals,
                        int(i.is_open),
                        i.preset_id,
                        i.updated_at,
                    )
                    for i in instruments
                ],
            )

    def list_instruments(self) -> list[dict[str, Any]]:
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM instruments ORDER BY category, symbol").fetchall()
            return [dict(r) for r in rows]

    def upsert_strategy_config(self, preset: StrategyPreset) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO strategy_configs (preset_id, label, source, config_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(preset_id) DO UPDATE SET
                    label=excluded.label,
                    source=excluded.source,
                    config_json=excluded.config_json,
                    updated_at=excluded.updated_at
                """,
                (
                    preset.preset_id,
                    preset.label,
                    preset.source,
                    json.dumps(preset.to_dict()),
                    time.time(),
                ),
            )

    def list_strategy_configs(self) -> list[dict[str, Any]]:
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM strategy_configs ORDER BY preset_id").fetchall()
            out = []
            for r in rows:
                data = json.loads(r["config_json"])
                data["updated_at"] = r["updated_at"]
                out.append(data)
            return out

    # ------------------------------------------------------------------
    # Candles
    # ------------------------------------------------------------------
    def save_candles(self, symbol: str, candles: list[Candle]) -> None:
        if not candles:
            return
        with self._lock, closing(self._connect()) as conn, conn:
            conn.executemany(
                """
                INSERT INTO market_candles (
                    symbol, timeframe_sec, epoch, open, high, low, close, volume, feed_time, server_time
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol, timeframe_sec, epoch) DO UPDATE SET
                    open=excluded.open,
                    high=excluded.high,
                    low=excluded.low,
                    close=excluded.close,
                    volume=excluded.volume,
                    feed_time=excluded.feed_time,
                    server_time=excluded.server_time
                """,
                [
                    (
                        symbol,
                        c.timeframe_sec,
                        c.epoch,
                        c.open,
                        c.high,
                        c.low,
                        c.close,
                        c.volume,
                        c.feed_time,
                        c.server_time,
                    )
                    for c in candles
                ],
            )

    def get_candles(self, symbol: str, timeframe_sec: int = 300, limit: int = 500) -> list[Candle]:
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT * FROM market_candles
                WHERE symbol = ? AND timeframe_sec = ?
                ORDER BY epoch DESC
                LIMIT ?
                """,
                (symbol, timeframe_sec, limit),
            ).fetchall()
            return [
                Candle(
                    epoch=int(r["epoch"]),
                    open=float(r["open"]),
                    high=float(r["high"]),
                    low=float(r["low"]),
                    close=float(r["close"]),
                    volume=float(r["volume"]),
                    is_closed=True,
                    timeframe_sec=int(r["timeframe_sec"]),
                    feed_time=r["feed_time"],
                    server_time=r["server_time"],
                )
                for r in reversed(rows)
            ]

    # ------------------------------------------------------------------
    # Signals
    # ------------------------------------------------------------------
    def insert_signal(self, sig: Signal) -> bool:
        """Insert a signal idempotently. Returns True if newly inserted, False if duplicate."""
        with self._lock, closing(self._connect()) as conn, conn:
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO signals (
                    signal_id, idempotency_key, symbol, display_name, market_category,
                    direction, signal_type, state, execution_tf_sec, htf_tf_sec,
                    htf_bias, htf_close, htf_ema, entry_reference, initial_stop_loss,
                    reference_take_profit, initial_risk_distance, reward_risk_ratio,
                    baseline_value, atr_value, chop_value, er_value, vwap_value,
                    vwap_relation, rvol_value, rvol_status, regime_label, session_active,
                    preset_id, candle_open_time, candle_close_time, feed_time,
                    server_processed_time, notification_delivered_time, is_executed,
                    invalidation_reason, reason, correlation_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sig.signal_id,
                    sig.idempotency_key,
                    sig.symbol,
                    sig.display_name,
                    sig.market_category,
                    sig.direction.value,
                    sig.signal_type.value,
                    sig.state.value,
                    sig.execution_tf_sec,
                    sig.htf_tf_sec,
                    sig.htf_bias,
                    sig.htf_close,
                    sig.htf_ema,
                    sig.entry_reference,
                    sig.initial_stop_loss,
                    sig.reference_take_profit,
                    sig.initial_risk_distance,
                    sig.reward_risk_ratio,
                    sig.baseline_value,
                    sig.atr_value,
                    sig.chop_value,
                    sig.er_value,
                    sig.vwap_value,
                    sig.vwap_relation,
                    sig.rvol_value,
                    sig.rvol_status,
                    sig.regime_label,
                    int(sig.session_active),
                    sig.preset_id,
                    sig.candle_open_time,
                    sig.candle_close_time,
                    sig.feed_time,
                    sig.server_processed_time,
                    sig.notification_delivered_time,
                    int(sig.is_executed),
                    sig.invalidation_reason,
                    sig.reason,
                    sig.correlation_id,
                ),
            )
            return cursor.rowcount > 0

    def update_signal_state(
        self,
        signal_id: str,
        state: SignalState,
        *,
        is_executed: bool | None = None,
        invalidation_reason: str | None = None,
        notification_delivered_time: float | None = None,
    ) -> None:
        sets = ["state = ?"]
        params: list[Any] = [state.value]
        if is_executed is not None:
            sets.append("is_executed = ?")
            params.append(int(is_executed))
        if invalidation_reason is not None:
            sets.append("invalidation_reason = ?")
            params.append(invalidation_reason)
        if notification_delivered_time is not None:
            sets.append("notification_delivered_time = ?")
            params.append(notification_delivered_time)
        params.append(signal_id)
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(f"UPDATE signals SET {', '.join(sets)} WHERE signal_id = ?", params)

    def get_signal(self, signal_id: str) -> dict[str, Any] | None:
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM signals WHERE signal_id = ?", (signal_id,)).fetchone()
            return dict(row) if row else None

    def list_signals(
        self,
        *,
        symbol: str | None = None,
        category: str | None = None,
        direction: str | None = None,
        signal_type: str | None = None,
        state: str | None = None,
        timeframe_sec: int | None = None,
        since_epoch: float | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if symbol:
            clauses.append("UPPER(symbol) = UPPER(?)")
            params.append(symbol)
        if category:
            clauses.append("LOWER(market_category) = LOWER(?)")
            params.append(category)
        if direction:
            clauses.append("UPPER(direction) = UPPER(?)")
            params.append(direction)
        if signal_type:
            clauses.append("UPPER(signal_type) = UPPER(?)")
            params.append(signal_type)
        if state:
            clauses.append("UPPER(state) = UPPER(?)")
            params.append(state)
        if timeframe_sec:
            clauses.append("execution_tf_sec = ?")
            params.append(timeframe_sec)
        if since_epoch is not None:
            clauses.append("candle_close_time >= ?")
            params.append(since_epoch)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(min(max(1, limit), 500))
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                f"SELECT * FROM signals {where} ORDER BY candle_close_time DESC LIMIT ?",
                params,
            ).fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Positions & Trade Events (persist-before-notify transactional API)
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_position(row: sqlite3.Row) -> Position:
        keys = set(row.keys())
        entry = float(row["entry_price"])
        init_sl = float(row["initial_stop_price"] if "initial_stop_price" in keys and row["initial_stop_price"] is not None else row["ref_stop_price"])
        cur_sl = float(row["current_stop_price"] if "current_stop_price" in keys and row["current_stop_price"] is not None else row["ref_stop_price"])
        init_risk = float(row["initial_risk_distance"] if "initial_risk_distance" in keys and row["initial_risk_distance"] else abs(entry - init_sl))
        return Position(
            position_id=str(row["position_id"]),
            symbol=str(row["symbol"]),
            display_name=str(row["display_name"]),
            direction=Direction(str(row["direction"])),
            entry_price=entry,
            entry_time=float(row["entry_time"]),
            stake_usd=float(row["stake_usd"]),
            multiplier=int(row["multiplier"] or 100),
            atr_at_entry=float(row["atr_at_entry"]),
            initial_stop_price=init_sl,
            current_stop_price=cur_sl,
            ref_target_price=float(row["ref_target_price"]),
            active_trail_price=cur_sl,
            signal_reason=str(row["signal_reason"] or ""),
            status=PositionStatus(str(row["status"])),
            lifecycle_stage=LifecycleStage(str(row["lifecycle_stage"] or "OPEN")) if "lifecycle_stage" in keys else LifecycleStage.OPEN,
            signal_id=row["signal_id"] if "signal_id" in keys else None,
            signal_type=str(row["signal_type"] or "FLIP") if "signal_type" in keys else "FLIP",
            preset_id=str(row["preset_id"] or "default") if "preset_id" in keys else "default",
            market_category=str(row["market_category"] or "other") if "market_category" in keys else "other",
            execution_mode=ExecutionMode(str(row["execution_mode"] or "SIGNAL_AND_PAPER")) if "execution_mode" in keys else ExecutionMode.SIGNAL_AND_PAPER,
            is_live_execution=bool(row["is_live_execution"]) if "is_live_execution" in keys else False,
            correlation_id=str(row["correlation_id"] or "") if "correlation_id" in keys else "",
            initial_risk_distance=init_risk,
            current_price=float(row["current_price"] or entry) if "current_price" in keys else entry,
            unrealized_pnl_usd=float(row["unrealized_pnl_usd"] or 0.0) if "unrealized_pnl_usd" in keys else 0.0,
            r_multiple=float(row["r_multiple"] or 0.0),
            max_favorable_pts=float(row["max_favorable_pts"] or 0.0),
            max_adverse_pts=float(row["max_adverse_pts"] or 0.0),
            mfe_r=float(row["mfe_r"] or 0.0) if "mfe_r" in keys else 0.0,
            mae_r=float(row["mae_r"] or 0.0) if "mae_r" in keys else 0.0,
            break_even_active=bool(row["break_even_active"]),
            partial_stage=int(row["partial_stage"] or 0),
            runner_active=bool(row["runner_active"]),
            remaining_size_pct=float(row["remaining_size_pct"] if "remaining_size_pct" in keys and row["remaining_size_pct"] is not None else 100.0),
            banked_r=float(row["banked_r"] if "banked_r" in keys and row["banked_r"] is not None else 0.0),
            partial_exit_price=float(row["partial_exit_price"]) if "partial_exit_price" in keys and row["partial_exit_price"] is not None else None,
            partial_exit_r=float(row["partial_exit_r"]) if "partial_exit_r" in keys and row["partial_exit_r"] is not None else None,
            entry_mode=str(row["entry_mode"] or "IMMEDIATE_CLOSE") if "entry_mode" in keys else "IMMEDIATE_CLOSE",
            signal_reference_price=float(row["signal_reference_price"]) if "signal_reference_price" in keys and row["signal_reference_price"] is not None else None,
            entry_improvement_atr=float(row["entry_improvement_atr"] or 0.0) if "entry_improvement_atr" in keys else 0.0,
            config_version=str(row["config_version"] or "baseline_v1") if "config_version" in keys else "baseline_v1",
            stack_index=int(row["stack_index"] or 1) if "stack_index" in keys else 1,
            trading_mode=str(row["trading_mode"] or "PAPER") if "trading_mode" in keys else "PAPER",
            leg_mode=str(row["leg_mode"] or "SINGLE") if "leg_mode" in keys else "SINGLE",
            discord_channel_id=row["discord_channel_id"] if "discord_channel_id" in keys else None,
            discord_thread_id=row["discord_thread_id"],
            discord_status_msg_id=row["discord_status_msg_id"],
            slack_channel=row["slack_channel"] if "slack_channel" in keys else None,
            slack_thread_ts=row["slack_thread_ts"] if "slack_thread_ts" in keys else None,
            gchat_space=row["gchat_space"] if "gchat_space" in keys else None,
            gchat_thread_name=row["gchat_thread_name"] if "gchat_thread_name" in keys else None,
            reddit_post_id=row["reddit_post_id"] if "reddit_post_id" in keys else None,
            deriv_contract_id=row["deriv_contract_id"],
            monitor_thread_name=str(row["monitor_thread_name"] or ""),
            exit_price=row["exit_price"],
            exit_time=row["exit_time"],
            realized_pnl_pts=row["realized_pnl_pts"],
            realized_pnl_pct=row["realized_pnl_pct"],
            realized_pnl_usd=row["realized_pnl_usd"],
            close_reason=str(row["close_reason"] or ""),
            exit_reason_code=str(row["exit_reason_code"] or "") if "exit_reason_code" in keys else "",
            updated_at=float(row["updated_at"] or row["entry_time"]) if "updated_at" in keys else float(row["entry_time"]),
        )

    def persist_position_and_event(self, pos: Position, event: TradeEvent | None = None) -> None:
        """Atomically persist position state and optional lifecycle audit event."""
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO positions (
                    position_id, symbol, display_name, direction, status, entry_price, entry_time,
                    exit_price, exit_time, stake_usd, multiplier, atr_at_entry, ref_stop_price,
                    ref_target_price, initial_stop_price, current_stop_price, initial_risk_distance,
                    realized_pnl_pts, realized_pnl_pct, realized_pnl_usd, r_multiple,
                    max_favorable_pts, max_adverse_pts, mfe_r, mae_r, signal_reason, close_reason,
                    exit_reason_code, discord_channel_id, discord_thread_id, discord_status_msg_id,
                    slack_channel, slack_thread_ts, gchat_space, gchat_thread_name, reddit_post_id,
                    deriv_contract_id, monitor_thread_name, break_even_active, partial_stage,
                    runner_active, signal_id, signal_type, preset_id, market_category,
                    execution_mode, is_live_execution, lifecycle_stage, current_price,
                    unrealized_pnl_usd, correlation_id, updated_at,
                    remaining_size_pct, banked_r, partial_exit_price, partial_exit_r,
                    entry_mode, signal_reference_price, entry_improvement_atr, config_version,
                    stack_index, trading_mode, leg_mode
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                ON CONFLICT(position_id) DO UPDATE SET
                    status=excluded.status,
                    exit_price=excluded.exit_price,
                    exit_time=excluded.exit_time,
                    ref_stop_price=excluded.ref_stop_price,
                    current_stop_price=excluded.current_stop_price,
                    realized_pnl_pts=excluded.realized_pnl_pts,
                    realized_pnl_pct=excluded.realized_pnl_pct,
                    realized_pnl_usd=excluded.realized_pnl_usd,
                    r_multiple=excluded.r_multiple,
                    max_favorable_pts=excluded.max_favorable_pts,
                    max_adverse_pts=excluded.max_adverse_pts,
                    mfe_r=excluded.mfe_r,
                    mae_r=excluded.mae_r,
                    close_reason=excluded.close_reason,
                    exit_reason_code=excluded.exit_reason_code,
                    discord_channel_id=COALESCE(excluded.discord_channel_id, positions.discord_channel_id),
                    discord_thread_id=COALESCE(excluded.discord_thread_id, positions.discord_thread_id),
                    discord_status_msg_id=COALESCE(excluded.discord_status_msg_id, positions.discord_status_msg_id),
                    slack_channel=COALESCE(excluded.slack_channel, positions.slack_channel),
                    slack_thread_ts=COALESCE(excluded.slack_thread_ts, positions.slack_thread_ts),
                    gchat_space=COALESCE(excluded.gchat_space, positions.gchat_space),
                    gchat_thread_name=COALESCE(excluded.gchat_thread_name, positions.gchat_thread_name),
                    reddit_post_id=COALESCE(excluded.reddit_post_id, positions.reddit_post_id),
                    deriv_contract_id=COALESCE(excluded.deriv_contract_id, positions.deriv_contract_id),
                    break_even_active=excluded.break_even_active,
                    partial_stage=excluded.partial_stage,
                    runner_active=excluded.runner_active,
                    remaining_size_pct=excluded.remaining_size_pct,
                    banked_r=excluded.banked_r,
                    partial_exit_price=COALESCE(excluded.partial_exit_price, positions.partial_exit_price),
                    partial_exit_r=COALESCE(excluded.partial_exit_r, positions.partial_exit_r),
                    entry_mode=excluded.entry_mode,
                    signal_reference_price=COALESCE(excluded.signal_reference_price, positions.signal_reference_price),
                    entry_improvement_atr=excluded.entry_improvement_atr,
                    config_version=excluded.config_version,
                    stack_index=excluded.stack_index,
                    trading_mode=excluded.trading_mode,
                    leg_mode=excluded.leg_mode,
                    lifecycle_stage=excluded.lifecycle_stage,
                    current_price=excluded.current_price,
                    unrealized_pnl_usd=excluded.unrealized_pnl_usd,
                    updated_at=excluded.updated_at
                """,
                (
                    pos.position_id,
                    pos.symbol,
                    pos.display_name,
                    pos.direction.value,
                    pos.status.value,
                    pos.entry_price,
                    pos.entry_time,
                    pos.exit_price,
                    pos.exit_time,
                    pos.stake_usd,
                    pos.multiplier,
                    pos.atr_at_entry,
                    pos.current_stop_price,
                    pos.ref_target_price,
                    pos.initial_stop_price,
                    pos.current_stop_price,
                    pos.initial_risk_distance,
                    pos.realized_pnl_pts,
                    pos.realized_pnl_pct,
                    pos.realized_pnl_usd,
                    pos.r_multiple,
                    pos.max_favorable_pts,
                    pos.max_adverse_pts,
                    pos.mfe_r,
                    pos.mae_r,
                    pos.signal_reason,
                    pos.close_reason,
                    pos.exit_reason_code,
                    pos.discord_channel_id,
                    pos.discord_thread_id,
                    pos.discord_status_msg_id,
                    pos.slack_channel,
                    pos.slack_thread_ts,
                    pos.gchat_space,
                    pos.gchat_thread_name,
                    pos.reddit_post_id,
                    pos.deriv_contract_id,
                    pos.monitor_thread_name,
                    int(pos.break_even_active),
                    pos.partial_stage,
                    int(pos.runner_active),
                    pos.signal_id,
                    pos.signal_type,
                    pos.preset_id,
                    pos.market_category,
                    pos.execution_mode.value,
                    int(pos.is_live_execution),
                    pos.lifecycle_stage.value,
                    pos.current_price,
                    pos.unrealized_pnl_usd,
                    pos.correlation_id,
                    pos.updated_at,
                    pos.remaining_size_pct,
                    pos.banked_r,
                    pos.partial_exit_price,
                    pos.partial_exit_r,
                    pos.entry_mode,
                    pos.signal_reference_price,
                    pos.entry_improvement_atr,
                    pos.config_version,
                    pos.stack_index,
                    pos.trading_mode,
                    pos.leg_mode,
                ),
            )
            if event is not None:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO trade_events (
                        event_id, position_id, symbol, event_type, price, r_multiple,
                        stop_price, signal_id, exit_reason, note, correlation_id,
                        timestamp, metadata_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        event.event_id,
                        event.position_id,
                        event.symbol,
                        event.event_type,
                        event.price,
                        event.r_multiple,
                        event.stop_price,
                        event.signal_id,
                        event.exit_reason.value if event.exit_reason else None,
                        event.note,
                        event.correlation_id,
                        event.timestamp,
                        json.dumps(event.metadata),
                    ),
                )

    def update_position_linkages(
        self,
        position_id: str,
        *,
        provider: str,
        message_id: str | None = None,
        thread_id: str | None = None,
        channel: str | None = None,
    ) -> None:
        updates: list[str] = ["updated_at = ?"]
        params: list[Any] = [time.time()]
        if provider == "discord":
            if message_id:
                updates.append("discord_status_msg_id = ?")
                params.append(message_id)
            if thread_id:
                updates.append("discord_thread_id = ?")
                params.append(thread_id)
            if channel:
                updates.append("discord_channel_id = ?")
                params.append(channel)
        elif provider == "slack":
            if thread_id or message_id:
                updates.append("slack_thread_ts = COALESCE(slack_thread_ts, ?)")
                params.append(thread_id or message_id)
            if channel:
                updates.append("slack_channel = COALESCE(slack_channel, ?)")
                params.append(channel)
        elif provider == "gchat":
            if thread_id:
                updates.append("gchat_thread_name = COALESCE(gchat_thread_name, ?)")
                params.append(thread_id)
            if channel:
                updates.append("gchat_space = COALESCE(gchat_space, ?)")
                params.append(channel)
        elif provider == "reddit":
            if message_id:
                updates.append("reddit_post_id = COALESCE(reddit_post_id, ?)")
                params.append(message_id)
        params.append(position_id)
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(f"UPDATE positions SET {', '.join(updates)} WHERE position_id = ?", params)

    def get_open_positions(self) -> list[Position]:
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM positions WHERE status = 'OPEN' ORDER BY entry_time ASC"
            ).fetchall()
            return [self._row_to_position(r) for r in rows]

    def get_position(self, position_id: str) -> Position | None:
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM positions WHERE position_id = ?",
                (position_id,),
            ).fetchone()
            return self._row_to_position(row) if row else None

    def get_closed_positions(
        self,
        *,
        limit: int = 200,
        execution_mode: str | None = None,
        symbol: str | None = None,
    ) -> list[Position]:
        clauses = ["status = 'CLOSED'"]
        params: list[Any] = []
        if execution_mode:
            clauses.append("execution_mode = ?")
            params.append(execution_mode)
        if symbol:
            clauses.append("UPPER(symbol) = UPPER(?)")
            params.append(symbol)
        params.append(min(max(1, limit), 1000))
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                f"SELECT * FROM positions WHERE {' AND '.join(clauses)} ORDER BY exit_time DESC LIMIT ?",
                params,
            ).fetchall()
            return [self._row_to_position(r) for r in rows]

    def get_all_positions_raw(self, status: str | None = None) -> list[dict[str, Any]]:
        with self._lock, closing(self._connect()) as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM positions WHERE status = ? ORDER BY entry_time DESC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM positions ORDER BY entry_time DESC").fetchall()
            return [dict(r) for r in rows]

    def get_trade_events(self, position_id: str) -> list[dict[str, Any]]:
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM trade_events WHERE position_id = ? ORDER BY timestamp ASC",
                (position_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["metadata"] = json.loads(d.pop("metadata_json") or "{}")
                except json.JSONDecodeError:
                    d["metadata"] = {}
                out.append(d)
            return out

    # ------------------------------------------------------------------
    # Durable Notification Outbox
    # ------------------------------------------------------------------
    def enqueue_notification(
        self,
        event: NotificationEvent,
        providers: list[str],
        *,
        max_attempts: int = 4,
    ) -> bool:
        """Persist event and per-provider delivery rows atomically. Returns False if dedupe_key exists."""
        now = time.time()
        with self._lock, closing(self._connect()) as conn, conn:
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO notification_events (
                    event_id, event_type, priority, dedupe_key, symbol, market_category,
                    channel_slug, signal_id, position_id, correlation_id, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.event_id,
                    event.event_type.value,
                    int(event.priority),
                    event.dedupe_key,
                    event.symbol,
                    event.market_category,
                    event.channel_slug,
                    event.signal_id,
                    event.position_id,
                    event.correlation_id,
                    json.dumps(event.payload),
                    event.created_at,
                ),
            )
            if cursor.rowcount == 0:
                return False
            for provider in providers:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO notification_deliveries (
                        delivery_id, event_id, provider, status, attempts, max_attempts,
                        next_attempt_at, updated_at
                    ) VALUES (?, ?, ?, ?, 0, ?, ?, ?)
                    """,
                    (
                        uuid.uuid4().hex,
                        event.event_id,
                        provider,
                        DeliveryStatus.PENDING.value,
                        max_attempts,
                        now,
                        now,
                    ),
                )
            return True

    def fetch_due_deliveries(
        self, provider: str, limit: int = 10
    ) -> list[tuple[NotificationDelivery, NotificationEvent]]:
        now = time.time()
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT
                    d.delivery_id, d.event_id, d.provider, d.status, d.attempts, d.max_attempts,
                    d.next_attempt_at, d.external_message_id, d.external_thread_id, d.external_channel,
                    d.last_error, d.delivered_at, d.updated_at,
                    e.event_type, e.priority, e.dedupe_key, e.symbol, e.market_category,
                    e.channel_slug, e.signal_id, e.position_id, e.correlation_id,
                    e.payload_json, e.created_at
                FROM notification_deliveries d
                JOIN notification_events e ON e.event_id = d.event_id
                WHERE d.provider = ?
                  AND d.status IN ('PENDING', 'RETRYING')
                  AND d.next_attempt_at <= ?
                ORDER BY e.priority DESC, e.created_at ASC
                LIMIT ?
                """,
                (provider, now, limit),
            ).fetchall()
            out: list[tuple[NotificationDelivery, NotificationEvent]] = []
            for r in rows:
                deliv = NotificationDelivery(
                    delivery_id=r["delivery_id"],
                    event_id=r["event_id"],
                    provider=r["provider"],
                    status=DeliveryStatus(r["status"]),
                    attempts=int(r["attempts"]),
                    max_attempts=int(r["max_attempts"]),
                    next_attempt_at=float(r["next_attempt_at"]),
                    external_message_id=r["external_message_id"],
                    external_thread_id=r["external_thread_id"],
                    external_channel=r["external_channel"],
                    last_error=r["last_error"],
                    delivered_at=r["delivered_at"],
                    updated_at=float(r["updated_at"]),
                )
                evt = NotificationEvent(
                    event_id=r["event_id"],
                    event_type=NotificationEventType(r["event_type"]),
                    priority=AlertPriority(int(r["priority"])),
                    dedupe_key=r["dedupe_key"],
                    symbol=r["symbol"],
                    market_category=r["market_category"],
                    channel_slug=r["channel_slug"],
                    signal_id=r["signal_id"],
                    position_id=r["position_id"],
                    correlation_id=r["correlation_id"],
                    payload=json.loads(r["payload_json"]),
                    created_at=float(r["created_at"]),
                )
                out.append((deliv, evt))
            return out

    def update_delivery(
        self,
        delivery_id: str,
        *,
        status: DeliveryStatus,
        attempts: int,
        next_attempt_at: float | None = None,
        external_message_id: str | None = None,
        external_thread_id: str | None = None,
        external_channel: str | None = None,
        last_error: str | None = None,
        delivered_at: float | None = None,
    ) -> None:
        now = time.time()
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                UPDATE notification_deliveries
                SET status = ?,
                    attempts = ?,
                    next_attempt_at = COALESCE(?, next_attempt_at),
                    external_message_id = COALESCE(?, external_message_id),
                    external_thread_id = COALESCE(?, external_thread_id),
                    external_channel = COALESCE(?, external_channel),
                    last_error = ?,
                    delivered_at = COALESCE(?, delivered_at),
                    updated_at = ?
                WHERE delivery_id = ?
                """,
                (
                    status.value,
                    attempts,
                    next_attempt_at,
                    external_message_id,
                    external_thread_id,
                    external_channel,
                    last_error,
                    delivered_at,
                    now,
                    delivery_id,
                ),
            )

    def get_signal_thread_context(self, signal_id: str, provider: str) -> dict[str, Any]:
        """Resolve thread/root message ID from the earliest delivered notification for a signal."""
        if not signal_id:
            return {}
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT d.external_message_id, d.external_thread_id, d.external_channel, e.channel_slug
                FROM notification_deliveries d
                JOIN notification_events e ON e.event_id = d.event_id
                WHERE e.signal_id = ?
                  AND d.provider = ?
                  AND d.status = 'DELIVERED'
                ORDER BY d.delivered_at ASC, e.created_at ASC
                LIMIT 1
                """,
                (signal_id, provider),
            ).fetchone()
            if not row:
                return {}
            return {
                "message_id": row["external_message_id"],
                "thread_id": row["external_thread_id"],
                "channel": row["external_channel"],
                "channel_slug": row["channel_slug"],
            }

    def reset_delivery_for_retry(self, delivery_id: str) -> bool:
        now = time.time()
        with self._lock, closing(self._connect()) as conn, conn:
            cur = conn.execute(
                """
                UPDATE notification_deliveries
                SET status = 'PENDING', attempts = 0, next_attempt_at = ?, last_error = NULL, updated_at = ?
                WHERE delivery_id = ?
                """,
                (now, now, delivery_id),
            )
            return cur.rowcount > 0

    def get_notification_stats(self) -> dict[str, dict[str, int]]:
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT provider, status, COUNT(*) AS cnt
                FROM notification_deliveries
                GROUP BY provider, status
                """
            ).fetchall()
            stats: dict[str, dict[str, int]] = {}
            for r in rows:
                stats.setdefault(r["provider"], {})[r["status"]] = int(r["cnt"])
            return stats

    def list_notification_history(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT
                    d.delivery_id, d.event_id, d.provider, d.status, d.attempts, d.max_attempts,
                    d.external_message_id, d.external_thread_id, d.last_error, d.delivered_at, d.updated_at,
                    e.event_type, e.priority, e.symbol, e.market_category, e.channel_slug,
                    e.signal_id, e.position_id, e.correlation_id, e.created_at
                FROM notification_deliveries d
                JOIN notification_events e ON e.event_id = d.event_id
                ORDER BY e.created_at DESC, d.provider ASC
                LIMIT ?
                """,
                (min(max(1, limit), 500),),
            ).fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # System Events & Preferences
    # ------------------------------------------------------------------
    def record_system_event(self, event: SystemEvent) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO system_events (
                    event_id, level, component, message, correlation_id, details_json, timestamp
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.event_id,
                    event.level,
                    event.component,
                    event.message,
                    event.correlation_id,
                    json.dumps(event.details),
                    event.timestamp,
                ),
            )

    def list_system_events(self, limit: int = 100, level: str | None = None) -> list[dict[str, Any]]:
        with self._lock, closing(self._connect()) as conn:
            if level:
                rows = conn.execute(
                    "SELECT * FROM system_events WHERE UPPER(level) = UPPER(?) ORDER BY timestamp DESC LIMIT ?",
                    (level, min(max(1, limit), 500)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM system_events ORDER BY timestamp DESC LIMIT ?",
                    (min(max(1, limit), 500),),
                ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["details"] = json.loads(d.pop("details_json") or "{}")
                except json.JSONDecodeError:
                    d["details"] = {}
                out.append(d)
            return out

    def set_preference(self, key: str, value: Any) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO user_preferences (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
                """,
                (key, json.dumps(value), time.time()),
            )

    def get_preference(self, key: str, default: Any = None) -> Any:
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute("SELECT value_json FROM user_preferences WHERE key = ?", (key,)).fetchone()
            if not row:
                return default
            try:
                return json.loads(row["value_json"])
            except json.JSONDecodeError:
                return default

    def save_performance_snapshot(self, execution_mode: str, metrics: dict[str, Any]) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO performance_snapshots (snapshot_id, execution_mode, timestamp, metrics_json)
                VALUES (?, ?, ?, ?)
                """,
                (uuid.uuid4().hex, execution_mode, time.time(), json.dumps(metrics)),
            )

    def prune_old_telemetry(
        self, *, candle_days: int = 14, system_event_days: int = 30
    ) -> tuple[int, int]:
        """Prune old candle cache & diagnostic logs ONLY (never deletes trades/signals/outbox)."""
        now = time.time()
        candle_cutoff = int(now - max(1, candle_days) * 86400)
        evt_cutoff = now - max(1, system_event_days) * 86400
        with self._lock, closing(self._connect()) as conn, conn:
            c_del = conn.execute(
                "DELETE FROM market_candles WHERE epoch < ?", (candle_cutoff,)
            ).rowcount
            e_del = conn.execute(
                "DELETE FROM system_events WHERE timestamp < ?", (evt_cutoff,)
            ).rowcount
        return int(c_del or 0), int(e_del or 0)

    # ------------------------------------------------------------------
    # Multiplier Contracts (Phase 2/3 live execution & crash recovery)
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_multiplier_contract(row: sqlite3.Row) -> MultiplierContract:
        return MultiplierContract(
            contract_id=str(row["contract_id"]),
            position_id=str(row["position_id"]),
            symbol=str(row["symbol"]),
            direction=Direction(str(row["direction"])),
            contract_type=str(row["contract_type"]),
            trading_mode=str(row["trading_mode"] or "DEMO"),
            leg_type=ContractLegType(str(row["leg_type"] or "SINGLE")),
            stack_index=int(row["stack_index"] or 1),
            multiplier=int(row["multiplier"]),
            stake_usd=float(row["stake_usd"]),
            entry_spot=float(row["entry_spot"]),
            initial_stop_price=float(row["initial_stop_price"]),
            current_stop_price=float(row["current_stop_price"]),
            target_price=float(row["target_price"]) if row["target_price"] is not None else None,
            initial_risk_distance=float(row["initial_risk_distance"]),
            native_sl_usd=float(row["native_sl_usd"]) if row["native_sl_usd"] is not None else None,
            native_tp_usd=float(row["native_tp_usd"]) if row["native_tp_usd"] is not None else None,
            commission_usd=float(row["commission_usd"] or 0.0),
            min_sl_usd=float(row["min_sl_usd"]) if row["min_sl_usd"] is not None else None,
            max_sl_usd=float(row["max_sl_usd"]) if row["max_sl_usd"] is not None else None,
            virtual_sl_price=float(row["virtual_sl_price"]) if row["virtual_sl_price"] is not None else None,
            virtual_tp_price=float(row["virtual_tp_price"]) if row["virtual_tp_price"] is not None else None,
            break_even_active=bool(row["break_even_active"]),
            step1_active=bool(row["step1_active"]),
            trailing_stage=str(row["trailing_stage"] or "OPEN"),
            status=str(row["status"] or "OPEN"),
            current_spot=float(row["current_spot"]) if row["current_spot"] is not None else None,
            live_pnl_usd=float(row["live_pnl_usd"] or 0.0),
            live_r_multiple=float(row["live_r_multiple"] or 0.0),
            realized_pnl_usd=float(row["realized_pnl_usd"]) if row["realized_pnl_usd"] is not None else None,
            exit_spot=float(row["exit_spot"]) if row["exit_spot"] is not None else None,
            close_reason=str(row["close_reason"] or ""),
            opened_at=float(row["opened_at"]),
            closed_at=float(row["closed_at"]) if row["closed_at"] is not None else None,
            updated_at=float(row["updated_at"]),
        )

    def upsert_multiplier_contract(self, mc: MultiplierContract) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO multiplier_contracts (
                    contract_id, position_id, symbol, direction, contract_type, trading_mode,
                    leg_type, stack_index, multiplier, stake_usd, entry_spot, initial_stop_price,
                    current_stop_price, target_price, initial_risk_distance, native_sl_usd,
                    native_tp_usd, commission_usd, min_sl_usd, max_sl_usd, virtual_sl_price,
                    virtual_tp_price, break_even_active, step1_active, trailing_stage, status,
                    current_spot, live_pnl_usd, live_r_multiple, realized_pnl_usd, exit_spot,
                    close_reason, opened_at, closed_at, updated_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                ON CONFLICT(contract_id) DO UPDATE SET
                    leg_type=excluded.leg_type,
                    current_stop_price=excluded.current_stop_price,
                    target_price=excluded.target_price,
                    native_sl_usd=excluded.native_sl_usd,
                    native_tp_usd=excluded.native_tp_usd,
                    commission_usd=excluded.commission_usd,
                    min_sl_usd=excluded.min_sl_usd,
                    max_sl_usd=excluded.max_sl_usd,
                    virtual_sl_price=excluded.virtual_sl_price,
                    virtual_tp_price=excluded.virtual_tp_price,
                    break_even_active=excluded.break_even_active,
                    step1_active=excluded.step1_active,
                    trailing_stage=excluded.trailing_stage,
                    status=excluded.status,
                    current_spot=excluded.current_spot,
                    live_pnl_usd=excluded.live_pnl_usd,
                    live_r_multiple=excluded.live_r_multiple,
                    realized_pnl_usd=excluded.realized_pnl_usd,
                    exit_spot=excluded.exit_spot,
                    close_reason=excluded.close_reason,
                    closed_at=excluded.closed_at,
                    updated_at=excluded.updated_at
                """,
                (
                    mc.contract_id,
                    mc.position_id,
                    mc.symbol,
                    mc.direction.value,
                    mc.contract_type,
                    mc.trading_mode,
                    mc.leg_type.value,
                    mc.stack_index,
                    mc.multiplier,
                    mc.stake_usd,
                    mc.entry_spot,
                    mc.initial_stop_price,
                    mc.current_stop_price,
                    mc.target_price,
                    mc.initial_risk_distance,
                    mc.native_sl_usd,
                    mc.native_tp_usd,
                    mc.commission_usd,
                    mc.min_sl_usd,
                    mc.max_sl_usd,
                    mc.virtual_sl_price,
                    mc.virtual_tp_price,
                    int(mc.break_even_active),
                    int(mc.step1_active),
                    mc.trailing_stage,
                    mc.status,
                    mc.current_spot,
                    mc.live_pnl_usd,
                    mc.live_r_multiple,
                    mc.realized_pnl_usd,
                    mc.exit_spot,
                    mc.close_reason,
                    mc.opened_at,
                    mc.closed_at,
                    mc.updated_at,
                ),
            )

    def get_multiplier_contract(self, contract_id: str) -> MultiplierContract | None:
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM multiplier_contracts WHERE contract_id = ?", (str(contract_id),)
            ).fetchone()
            return self._row_to_multiplier_contract(row) if row else None

    def get_open_multiplier_contracts(self) -> list[MultiplierContract]:
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM multiplier_contracts WHERE status IN ('OPEN', 'CLOSING') ORDER BY opened_at ASC"
            ).fetchall()
            return [self._row_to_multiplier_contract(r) for r in rows]

    def get_contracts_for_position(self, position_id: str) -> list[MultiplierContract]:
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM multiplier_contracts WHERE position_id = ? ORDER BY opened_at ASC",
                (position_id,),
            ).fetchall()
            return [self._row_to_multiplier_contract(r) for r in rows]

    def get_daily_realized_pnl_usd(
        self,
        *,
        trading_modes: tuple[str, ...] = ("DEMO", "LIVE"),
        utc_day_start: float | None = None,
    ) -> float:
        if utc_day_start is None:
            import calendar

            now_t = time.gmtime()
            utc_day_start = float(calendar.timegm((now_t.tm_year, now_t.tm_mon, now_t.tm_mday, 0, 0, 0)))
        placeholders = ",".join("?" for _ in trading_modes)
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute(
                f"""
                SELECT COALESCE(SUM(realized_pnl_usd), 0.0) AS total
                FROM multiplier_contracts
                WHERE status = 'CLOSED'
                  AND closed_at >= ?
                  AND trading_mode IN ({placeholders})
                """,
                (utc_day_start, *trading_modes),
            ).fetchone()
            return float(row["total"]) if row and row["total"] is not None else 0.0

    def count_summary(self) -> dict[str, int]:
        with self._lock, closing(self._connect()) as conn:
            out: dict[str, int] = {}
            for table in (
                "positions",
                "signals",
                "trade_events",
                "notification_events",
                "notification_deliveries",
                "instruments",
                "system_events",
                "multiplier_contracts",
            ):
                out[table] = int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for status_row in conn.execute("SELECT status, COUNT(*) AS cnt FROM positions GROUP BY status").fetchall():
                out[f"positions_{status_row['status'].lower()}"] = int(status_row["cnt"])
            return out

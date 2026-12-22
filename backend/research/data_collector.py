"""Dedicated resumable async collector for Deriv historical OHLC candles (research only)."""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import ssl
import time
from contextlib import closing
from pathlib import Path
from typing import Any

import websockets

from backend.config.presets import PresetRegistry
from backend.core.models import InstrumentMeta
from backend.market_data.discovery import discover_deriv_symbols

logger = logging.getLogger(__name__)


class ResearchCandleStore:
    """Isolated SQLite store for historical research candles (never touches live trades DB)."""

    def __init__(self, db_path: str | Path = "data/research_candles.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS research_instruments (
                    symbol TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    category_label TEXT NOT NULL,
                    submarket TEXT NOT NULL DEFAULT '',
                    pip_size REAL NOT NULL DEFAULT 0.0001,
                    pip_decimals INTEGER NOT NULL DEFAULT 4,
                    preset_id TEXT NOT NULL DEFAULT 'default',
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS research_candles (
                    symbol TEXT NOT NULL,
                    timeframe_sec INTEGER NOT NULL,
                    epoch INTEGER NOT NULL,
                    open REAL NOT NULL,
                    high REAL NOT NULL,
                    low REAL NOT NULL,
                    close REAL NOT NULL,
                    volume REAL NOT NULL DEFAULT 0.0,
                    PRIMARY KEY (symbol, timeframe_sec, epoch)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS collection_runs (
                    symbol TEXT NOT NULL,
                    timeframe_sec INTEGER NOT NULL,
                    bars_count INTEGER NOT NULL,
                    first_epoch INTEGER,
                    last_epoch INTEGER,
                    collected_at REAL NOT NULL,
                    error TEXT,
                    PRIMARY KEY (symbol, timeframe_sec)
                )
                """
            )

    def save_instruments(self, metas: list[InstrumentMeta]) -> None:
        now = time.time()
        with closing(self._connect()) as conn, conn:
            conn.executemany(
                """
                INSERT INTO research_instruments (
                    symbol, display_name, category, category_label, submarket,
                    pip_size, pip_decimals, preset_id, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol) DO UPDATE SET
                    display_name=excluded.display_name,
                    category=excluded.category,
                    category_label=excluded.category_label,
                    submarket=excluded.submarket,
                    pip_size=excluded.pip_size,
                    pip_decimals=excluded.pip_decimals,
                    preset_id=excluded.preset_id,
                    updated_at=excluded.updated_at
                """,
                [
                    (
                        m.symbol, m.display_name, m.category.value, m.category_label,
                        m.submarket, m.pip_size, m.pip_decimals, m.preset_id, now,
                    )
                    for m in metas
                ],
            )

    def save_candles(
        self, symbol: str, timeframe_sec: int, rows: list[dict[str, Any]], error: str | None = None
    ) -> int:
        now = time.time()
        valid = []
        for r in rows:
            try:
                ep = int(r["epoch"])
                o, h, lo, c = float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"])
                v = float(r.get("volume", 0.0) or 0.0)
                valid.append((symbol, timeframe_sec, ep, o, h, lo, c, v))
            except (KeyError, TypeError, ValueError):
                continue
        with closing(self._connect()) as conn, conn:
            if valid:
                conn.executemany(
                    """
                    INSERT INTO research_candles (symbol, timeframe_sec, epoch, open, high, low, close, volume)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(symbol, timeframe_sec, epoch) DO UPDATE SET
                        open=excluded.open, high=excluded.high, low=excluded.low, close=excluded.close, volume=excluded.volume
                    """,
                    valid,
                )
            row_stat = conn.execute(
                "SELECT COUNT(*), MIN(epoch), MAX(epoch) FROM research_candles WHERE symbol = ? AND timeframe_sec = ?",
                (symbol, timeframe_sec),
            ).fetchone()
            cnt, first_ep, last_ep = int(row_stat[0]), row_stat[1], row_stat[2]
            conn.execute(
                """
                INSERT INTO collection_runs (symbol, timeframe_sec, bars_count, first_epoch, last_epoch, collected_at, error)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol, timeframe_sec) DO UPDATE SET
                    bars_count=excluded.bars_count, first_epoch=excluded.first_epoch,
                    last_epoch=excluded.last_epoch, collected_at=excluded.collected_at, error=excluded.error
                """,
                (symbol, timeframe_sec, cnt, first_ep, last_ep, now, error),
            )
            return cnt

    def get_collection_status(self, symbol: str, timeframe_sec: int) -> tuple[int, float]:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT bars_count, collected_at FROM collection_runs WHERE symbol = ? AND timeframe_sec = ?",
                (symbol, timeframe_sec),
            ).fetchone()
            return (int(row[0]), float(row[1])) if row else (0, 0.0)

    def load_instruments(self) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM research_instruments ORDER BY category, symbol").fetchall()
            return [dict(r) for r in rows]

    def load_raw_candles(self, symbol: str, timeframe_sec: int) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT epoch, open, high, low, close, volume
                FROM research_candles
                WHERE symbol = ? AND timeframe_sec = ?
                ORDER BY epoch ASC
                """,
                (symbol, timeframe_sec),
            ).fetchall()
            return [dict(r) for r in rows]


async def _fetch_paginated(
    ws: Any,
    symbol: str,
    granularity: int,
    pages: int,
    pace_lock: asyncio.Lock,
    last_ts: list[float],
    pace_sec: float = 0.22,
    page_size: int = 2000,
) -> tuple[list[dict[str, Any]], str | None]:
    collected: dict[int, dict[str, Any]] = {}
    end_cursor: str | int = "latest"
    err_msg: str | None = None

    for _page in range(pages):
        async with pace_lock:
            wait = pace_sec - (time.monotonic() - last_ts[0])
            if wait > 0:
                await asyncio.sleep(wait)
            last_ts[0] = time.monotonic()

        req = {
            "ticks_history": symbol,
            "adjust_start_time": 1,
            "count": page_size,
            "end": end_cursor,
            "granularity": granularity,
            "style": "candles",
        }
        await ws.send(json.dumps(req))
        raw = await asyncio.wait_for(ws.recv(), timeout=20.0)
        resp = json.loads(raw)
        if "error" in resp:
            err_msg = str(resp["error"].get("message", "ticks_history_error"))
            break
        batch = resp.get("candles", [])
        if not isinstance(batch, list) or not batch:
            break
        new_count = 0
        oldest = None
        for c in batch:
            ep = int(c["epoch"])
            if ep not in collected:
                collected[ep] = c
                new_count += 1
            if oldest is None or ep < oldest:
                oldest = ep
        if new_count == 0 or oldest is None or len(batch) < 50:
            break
        end_cursor = oldest - granularity

    ordered = [collected[k] for k in sorted(collected)]
    return ordered, err_msg


async def collect_all_symbols(
    *,
    ws_url: str = "wss://api.derivws.com/trading/v1/options/ws/public",
    db_path: str | Path = "data/research_candles.db",
    pages_5m: int = 4,
    pages_1m: int = 2,
    workers: int = 6,
    refresh: bool = False,
    max_symbols: int = 150,
    custom_symbols: str = "",
) -> dict[str, Any]:
    """Discover all open Deriv symbols and download paginated 5m + 1m historical candles."""
    store = ResearchCandleStore(db_path)
    presets = PresetRegistry(profile_dir=None)
    metas = await discover_deriv_symbols(
        ws_url, presets, max_symbols=max_symbols, custom_symbols=custom_symbols
    )
    store.save_instruments(metas)
    symbols = [m.symbol for m in metas]

    # Build work queue skipping fresh cached symbols unless --refresh
    now = time.time()
    queue: asyncio.Queue[str] = asyncio.Queue()
    skipped = 0
    for sym in symbols:
        c5, t5 = store.get_collection_status(sym, 300)
        c1, t1 = store.get_collection_status(sym, 60)
        fresh = (now - t5) < 6 * 3600 and (now - t1) < 6 * 3600
        if not refresh and fresh and c5 >= 1000 and c1 >= 500:
            skipped += 1
        else:
            queue.put_nowait(sym)

    pace_lock = asyncio.Lock()
    last_ts = [0.0]
    ssl_ctx = ssl.create_default_context()
    stats = {"total_symbols": len(symbols), "skipped_cached": skipped, "succeeded": 0, "failed": 0, "bars_5m_total": 0, "bars_1m_total": 0}
    stats_lock = asyncio.Lock()

    async def _worker(wid: int) -> None:
        while not queue.empty():
            try:
                sym = queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            done = False
            for attempt in range(3):
                try:
                    async with websockets.connect(
                        ws_url, ssl=ssl_ctx, open_timeout=15, ping_interval=25, max_size=8 * 1024 * 1024
                    ) as ws:
                        rows5, err5 = await _fetch_paginated(ws, sym, 300, pages_5m, pace_lock, last_ts)
                        cnt5 = store.save_candles(sym, 300, rows5, error=err5)
                        rows1, err1 = await _fetch_paginated(ws, sym, 60, pages_1m, pace_lock, last_ts)
                        cnt1 = store.save_candles(sym, 60, rows1, error=err1)
                        async with stats_lock:
                            stats["succeeded"] += 1
                            stats["bars_5m_total"] += cnt5
                            stats["bars_1m_total"] += cnt1
                        logger.info("[W%d] %s: 5m=%d 1m=%d", wid, sym, cnt5, cnt1)
                        done = True
                        break
                except Exception as exc:
                    if attempt == 2:
                        logger.warning("[W%d] %s failed after 3 attempts: %s", wid, sym, exc)
                    await asyncio.sleep(1.5 * (attempt + 1))
            if not done:
                async with stats_lock:
                    stats["failed"] += 1

    # Actually keep a single WS open per worker across symbols for much faster collection!
    async def _fast_worker(wid: int) -> None:
        ws = None
        try:
            while True:
                try:
                    sym = queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
                for attempt in range(3):
                    try:
                        if ws is None or ws.state.name != "OPEN":
                            ws = await websockets.connect(
                                ws_url, ssl=ssl_ctx, open_timeout=15, ping_interval=25, max_size=8 * 1024 * 1024
                            )
                        rows5, err5 = await _fetch_paginated(ws, sym, 300, pages_5m, pace_lock, last_ts)
                        cnt5 = store.save_candles(sym, 300, rows5, error=err5)
                        rows1, err1 = await _fetch_paginated(ws, sym, 60, pages_1m, pace_lock, last_ts)
                        cnt1 = store.save_candles(sym, 60, rows1, error=err1)
                        async with stats_lock:
                            stats["succeeded"] += 1
                            stats["bars_5m_total"] += cnt5
                            stats["bars_1m_total"] += cnt1
                        if (stats["succeeded"] + stats["failed"]) % 10 == 0 or queue.empty():
                            logger.info(
                                "Progress: %d/%d done (last=%s 5m=%d 1m=%d)",
                                stats["succeeded"] + stats["failed"] + stats["skipped_cached"],
                                len(symbols), sym, cnt5, cnt1,
                            )
                        break
                    except Exception as exc:
                        if ws is not None:
                            try:
                                await ws.close()
                            except Exception:
                                pass
                            ws = None
                        if attempt == 2:
                            async with stats_lock:
                                stats["failed"] += 1
                            logger.warning("[W%d] %s failed: %s", wid, sym, exc)
                        else:
                            await asyncio.sleep(1.5 * (attempt + 1))
        finally:
            if ws is not None:
                try:
                    await ws.close()
                except Exception:
                    pass

    n_workers = max(1, min(workers, queue.qsize() or 1))
    await asyncio.gather(*[_fast_worker(i) for i in range(n_workers)])
    return stats

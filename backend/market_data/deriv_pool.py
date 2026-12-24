"""Sharded Deriv Public WebSocket Market-Data Pool with watchdog & recovery."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import random
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import aiohttp

from backend.config.presets import PresetRegistry
from backend.config.settings import DerivSettings
from backend.core.models import Candle, IndicatorSnapshot, InstrumentMeta, SystemEvent
from backend.market_data.candle_store import CandleBuilder
from backend.market_data.discovery import discover_deriv_symbols
from backend.strategy.amts_v6.engine import AMTSv6Engine

logger = logging.getLogger(__name__)

_MARKET_REOPEN_RE = re.compile(
    r"Market will open at\s+(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})",
    re.IGNORECASE,
)


def parse_market_reopen_epoch(err_msg: str) -> float | None:
    """Parse Deriv's 'Market will open at YYYY-MM-DD HH:MM:SS' timestamp as UTC epoch."""
    if not err_msg:
        return None
    m = _MARKET_REOPEN_RE.search(err_msg)
    if not m:
        return None
    try:
        dt = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
        return dt.timestamp()
    except ValueError:
        return None

OnClosedCandleFn = Callable[[str, Candle, IndicatorSnapshot], Awaitable[None]]
OnTickFn = Callable[[str, float, float], None]
OnSystemEventFn = Callable[[SystemEvent], None]


class DerivShardWorker:
    """One public WebSocket connection handling a shard of Deriv symbols with auto-reconnect."""

    def __init__(self, shard_id: int, symbols: list[str], pool: DerivMarketDataPool) -> None:
        self.shard_id = shard_id
        self.symbols = symbols
        self.pool = pool
        self.cfg = pool.cfg
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._pending_rpc: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._req_id: int = shard_id * 100_000 + 1
        self._seeding_symbols: set[str] = set()
        self._subscribed_symbols: set[str] = set()
        self._closed_until: dict[str, float] = {}
        self._closed_backoff: dict[str, float] = {}
        self._early_ohlc_buffer: dict[str, list[dict[str, Any]]] = {}
        self.connected: bool = False
        self.subscribed_count: int = 0
        self.last_message_ts: float = 0.0
        self.reconnect_count: int = 0
        self.last_error: str = ""

    def _next_req_id(self) -> int:
        self._req_id += 1
        return self._req_id

    async def send_rpc(self, payload: dict[str, Any], timeout: float = 15.0) -> dict[str, Any]:
        if not self._ws or self._ws.closed:
            raise RuntimeError(f"Shard #{self.shard_id} WebSocket not connected")
        req_id = self._next_req_id()
        payload = {**payload, "req_id": req_id}
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending_rpc[req_id] = fut
        try:
            await self._ws.send_json(payload)
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._pending_rpc.pop(req_id, None)

    async def force_reconnect(self, reason: str) -> None:
        self.last_error = reason
        if self._ws and not self._ws.closed:
            await self._ws.close()

    async def run_forever(self) -> None:
        backoff = self.cfg.reconnect_base_sec
        client_timeout = aiohttp.ClientTimeout(total=None, sock_connect=20.0)

        while not self.pool.stop_flag:
            try:
                async with aiohttp.ClientSession(timeout=client_timeout) as session:
                    async with session.ws_connect(
                        self.cfg.ws_public_url,
                        headers={"User-Agent": "Pirate-AMTS-v6/6.0"},
                        heartbeat=self.cfg.ping_interval_sec,
                        max_msg_size=8 * 1024 * 1024,
                    ) as ws:
                        self._ws = ws
                        self.connected = True
                        self._subscribed_symbols.clear()
                        self.subscribed_count = 0
                        self.last_message_ts = time.time()
                        backoff = self.cfg.reconnect_base_sec

                        reader_task = asyncio.create_task(self._reader_loop(ws))
                        ping_task = asyncio.create_task(self._ping_loop(ws))
                        resub_task = asyncio.create_task(self._resubscribe_missing_loop(ws))
                        try:
                            for sym in list(self.symbols):
                                if self.pool.stop_flag or ws.closed:
                                    break
                                if time.time() < self._closed_until.get(sym, 0.0):
                                    continue
                                await self._subscribe_symbol(sym)
                            logger.info(
                                "[Shard #%d] Streaming %d/%d symbols",
                                self.shard_id,
                                self.subscribed_count,
                                len(self.symbols),
                            )
                            await reader_task
                        finally:
                            resub_task.cancel()
                            ping_task.cancel()
                            reader_task.cancel()
                            await asyncio.gather(resub_task, ping_task, reader_task, return_exceptions=True)
                            for fut in list(self._pending_rpc.values()):
                                if not fut.done():
                                    fut.set_exception(ConnectionError(f"Shard #{self.shard_id} disconnected"))
                            self._pending_rpc.clear()
                            self._ws = None
                            self.connected = False
            except asyncio.CancelledError:
                self.connected = False
                raise
            except Exception as exc:
                self.connected = False
                self.reconnect_count += 1
                self.last_error = str(exc)[:200]
                if self.pool.stop_flag:
                    break
                logger.warning(
                    "[Shard #%d] Disconnected (%s). Reconnecting in %.1fs",
                    self.shard_id,
                    exc,
                    backoff,
                )
                self.pool._emit_system_event(
                    "WARNING",
                    f"deriv_shard_{self.shard_id}",
                    f"Shard #{self.shard_id} disconnected; reconnecting in {backoff:.1f}s",
                    {"error": self.last_error},
                )
                await asyncio.sleep(min(backoff, self.cfg.reconnect_max_sec))
                backoff = min(backoff * 2.0, self.cfg.reconnect_max_sec)

    async def _subscribe_symbol(self, symbol: str) -> None:
        await self.pool.wait_subscribe_slot()
        eng = self.pool.engines.get(symbol)
        tf_sec = eng.preset.execution_tf_sec if eng else 300
        self._seeding_symbols.add(symbol)
        self._early_ohlc_buffer.setdefault(symbol, [])
        try:
            resp = await self.send_rpc(
                {
                    "ticks_history": symbol,
                    "adjust_start_time": 1,
                    "count": self.cfg.history_bars,
                    "end": "latest",
                    "granularity": tf_sec,
                    "style": "candles",
                    "subscribe": 1,
                },
                timeout=15.0,
            )
            if "error" in resp:
                err_msg = str(resp["error"].get("message") or "")
                err_l = err_msg.lower()
                if "presently closed" in err_l or "market is closed" in err_l:
                    now = time.time()
                    reopen_epoch = parse_market_reopen_epoch(err_msg)
                    jitter = random.uniform(5.0, 20.0)
                    if reopen_epoch is not None and reopen_epoch > now:
                        wait_until = min(reopen_epoch, now + 7.0 * 86400.0) + jitter
                    else:
                        prev_bo = self._closed_backoff.get(symbol, 0.0)
                        bo = 600.0 if prev_bo <= 0.0 else min(prev_bo * 2.0, 3600.0)
                        self._closed_backoff[symbol] = bo
                        wait_until = now + bo + jitter
                    self._closed_until[symbol] = wait_until
                    reopen_lbl = datetime.fromtimestamp(wait_until, tz=UTC).strftime("%Y-%m-%d %H:%M:%S")
                    logger.info(
                        "[Shard #%d] Market closed for %s; deferring re-subscribe until %s UTC",
                        self.shard_id,
                        symbol,
                        reopen_lbl,
                    )
                else:
                    logger.warning("[Shard #%d] Skip %s: %s", self.shard_id, symbol, err_msg)
                return
            raw_candles = resp.get("candles", [])
            if not isinstance(raw_candles, list) or len(raw_candles) < 5:
                return
            builder = self.pool.builders.get(symbol)
            if builder is None:
                builder = CandleBuilder(symbol, timeframe_sec=tf_sec)
                self.pool.builders[symbol] = builder
            confirmed = builder.seed_history(raw_candles)
            if confirmed and eng is not None:
                # Avoid replaying identical history if reconnecting
                if eng.latest_snapshot() is None:
                    eng.load_history(confirmed)
                else:
                    # Feed any bars missed while disconnected so indicators & stagnation counters stay synced
                    for bar in confirmed:
                        snap = eng.on_closed_candle(bar)
                        if snap is not None:
                            await self.pool._dispatch_closed(symbol, bar, snap)
                if builder.last_price is not None:
                    self.pool.latest_prices[symbol] = builder.last_price
                    if self.pool.on_tick:
                        snap_now = eng.latest_snapshot()
                        trail = snap_now.active_trail if snap_now is not None else builder.last_price
                        self.pool.on_tick(symbol, builder.last_price, trail)
                self._closed_until.pop(symbol, None)
                self._closed_backoff.pop(symbol, None)
                self._subscribed_symbols.add(symbol)
                self.subscribed_count = len(self._subscribed_symbols)
        except Exception as exc:
            logger.debug("[Shard #%d] Subscribe error on %s: %s", self.shard_id, symbol, exc)
        finally:
            self._seeding_symbols.discard(symbol)
            buffered = self._early_ohlc_buffer.pop(symbol, [])
            for item in buffered:
                await self.pool.process_ohlc_message(item)

    async def _resubscribe_missing_loop(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        """Periodically retry any assigned symbols that missed initial history/subscription."""
        interval = max(1.0, float(self.cfg.resubscribe_interval_sec))
        while not self.pool.stop_flag and not ws.closed:
            await asyncio.sleep(interval)
            now = time.time()
            eligible = [
                s
                for s in list(self.symbols)
                if s not in self._subscribed_symbols and now >= self._closed_until.get(s, 0.0)
            ]
            if not eligible:
                continue
            for sym in eligible:
                if self.pool.stop_flag or ws.closed:
                    break
                await self._subscribe_symbol(sym)
            logger.info(
                "[Shard #%d] Re-subscribe sweep complete (%d/%d active, %d deferred closed)",
                self.shard_id,
                self.subscribed_count,
                len(self.symbols),
                sum(1 for s in self.symbols if time.time() < self._closed_until.get(s, 0.0)),
            )

    async def _ping_loop(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        while not self.pool.stop_flag and not ws.closed:
            await asyncio.sleep(self.cfg.ping_interval_sec)
            try:
                await ws.send_json({"ping": 1})
            except Exception:
                break

    async def _reader_loop(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        async for msg in ws:
            if msg.type == aiohttp.WSMsgType.TEXT:
                self.last_message_ts = time.time()
                try:
                    data = json.loads(msg.data)
                except json.JSONDecodeError:
                    continue
                if not isinstance(data, dict):
                    continue
                req_id = data.get("req_id")
                if req_id and req_id in self._pending_rpc:
                    fut = self._pending_rpc[req_id]
                    if not fut.done():
                        fut.set_result(data)
                if data.get("msg_type") == "ohlc" and isinstance(data.get("ohlc"), dict):
                    ohlc_obj = data["ohlc"]
                    sym = ohlc_obj.get("symbol") or ohlc_obj.get("underlying_symbol")
                    if sym and sym in self._seeding_symbols:
                        self._early_ohlc_buffer.setdefault(sym, []).append(ohlc_obj)
                    else:
                        await self.pool.process_ohlc_message(ohlc_obj)
            elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                break

    def status_dict(self) -> dict[str, Any]:
        now = time.time()
        age = max(0.0, now - self.last_message_ts) if self.last_message_ts else None
        return {
            "shard_id": self.shard_id,
            "connected": self.connected,
            "symbols_assigned": len(self.symbols),
            "symbols_subscribed": self.subscribed_count,
            "symbols_market_closed": sum(1 for s in self.symbols if now < self._closed_until.get(s, 0.0)),
            "last_message_age_sec": round(age, 1) if age is not None else None,
            "reconnect_count": self.reconnect_count,
            "last_error": self.last_error,
        }


class DerivMarketDataPool:
    """Discovers instruments, shards WS subscriptions, isolates per-symbol errors, and detects stale feeds."""

    def __init__(
        self,
        cfg: DerivSettings,
        presets: PresetRegistry,
        *,
        on_closed_candle: OnClosedCandleFn | None = None,
        on_tick: OnTickFn | None = None,
        on_system_event: OnSystemEventFn | None = None,
    ) -> None:
        self.cfg = cfg
        self.presets = presets
        self.on_closed_candle = on_closed_candle
        self.on_tick = on_tick
        self.on_system_event = on_system_event

        self.instruments: dict[str, InstrumentMeta] = {}
        self.engines: dict[str, AMTSv6Engine] = {}
        self.builders: dict[str, CandleBuilder] = {}
        self.latest_prices: dict[str, float] = {}
        self.symbol_errors: dict[str, str] = {}
        self.shards: list[DerivShardWorker] = []

        self._pace_lock = asyncio.Lock()
        self._last_subscribe_ts: float = 0.0
        self.stop_flag: bool = False
        self.mode_label: str = "INITIALIZING"
        self.ticks_received: int = 0
        self.bars_closed: int = 0
        self.avg_candle_latency_ms: float = 0.0
        self.avg_strategy_latency_ms: float = 0.0

    def stop(self) -> None:
        self.stop_flag = True

    def _emit_system_event(
        self, level: str, component: str, message: str, details: dict[str, Any] | None = None
    ) -> None:
        if self.on_system_event:
            self.on_system_event(
                SystemEvent(
                    event_id=uuid.uuid4().hex,
                    level=level,
                    component=component,
                    message=message,
                    details=details or {},
                )
            )

    async def wait_subscribe_slot(self) -> None:
        async with self._pace_lock:
            now = time.monotonic()
            wait_for = self.cfg.subscribe_global_pace_sec - (now - self._last_subscribe_ts)
            if wait_for > 0:
                await asyncio.sleep(wait_for)
            self._last_subscribe_ts = time.monotonic()

    def register_instruments(self, metas: list[InstrumentMeta]) -> list[str]:
        symbols: list[str] = []
        for meta in metas:
            self.instruments[meta.symbol] = meta
            preset = self.presets.resolve(meta.symbol, meta.category)
            if meta.symbol not in self.engines:
                self.engines[meta.symbol] = AMTSv6Engine(
                    meta.symbol,
                    preset,
                    max_candles=self.cfg.engine_max_candles,
                    max_htf_candles=self.cfg.engine_max_htf_candles,
                )
            if meta.symbol not in self.builders:
                self.builders[meta.symbol] = CandleBuilder(meta.symbol, timeframe_sec=preset.execution_tf_sec)
            symbols.append(meta.symbol)
        return symbols

    def reload_preset_for_engines(self, preset_id: str) -> int:
        updated = 0
        for sym, meta in self.instruments.items():
            if sym in self.engines and (
                meta.preset_id == preset_id or sym.upper() == preset_id.upper()
            ):
                preset = self.presets.resolve(meta.symbol, meta.category)
                self.engines[sym].update_preset(preset)
                updated += 1
        return updated

    async def _dispatch_closed(self, sym: str, closed_bar: Candle, snap: IndicatorSnapshot) -> bool:
        if self.on_closed_candle:
            try:
                await self.on_closed_candle(sym, closed_bar, snap)
            except Exception as exc:
                self.symbol_errors[sym] = str(exc)[:200]
                logger.error("[%s] Error handling closed candle: %s", sym, exc)
                self._emit_system_event("ERROR", "strategy_dispatch", f"Closed candle handler failed for {sym}", {"error": str(exc)[:200]})
                return False
        return True

    async def process_ohlc_message(self, ohlc: dict[str, Any]) -> None:
        """Process one incoming OHLC frame with strict per-instrument error isolation."""
        t0 = time.perf_counter()
        sym = ohlc.get("symbol") or ohlc.get("underlying_symbol")
        if not sym or sym not in self.engines:
            return
        try:
            builder = self.builders[sym]
            live_px, closed_bar = builder.ingest_ohlc(ohlc)
            if live_px is None:
                return
            self.latest_prices[sym] = live_px
            self.ticks_received += 1

            dispatch_ok = True
            if closed_bar is not None:
                self.bars_closed += 1
                ts0 = time.perf_counter()
                snap = self.engines[sym].on_closed_candle(closed_bar)
                strat_ms = (time.perf_counter() - ts0) * 1000.0
                self.avg_strategy_latency_ms = (
                    strat_ms if self.avg_strategy_latency_ms == 0.0 else (0.9 * self.avg_strategy_latency_ms + 0.1 * strat_ms)
                )
                if snap is not None:
                    dispatch_ok = await self._dispatch_closed(sym, closed_bar, snap)

            snap_latest = self.engines[sym].latest_snapshot()
            trail = snap_latest.active_trail if snap_latest else live_px
            if self.on_tick:
                self.on_tick(sym, live_px, trail)

            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.avg_candle_latency_ms = (
                elapsed_ms if self.avg_candle_latency_ms == 0.0 else (0.9 * self.avg_candle_latency_ms + 0.1 * elapsed_ms)
            )
            if dispatch_ok:
                self.symbol_errors.pop(sym, None)
        except Exception as exc:
            self.symbol_errors[sym] = str(exc)[:200]
            logger.error("[%s] Isolated market-data error: %s", sym, exc)
            self._emit_system_event("ERROR", "market_data", f"Isolated error on {sym}", {"error": str(exc)[:200]})

    async def _rediscovery_once(
        self,
        *,
        on_discovered: Callable[[list[InstrumentMeta]], None] | None = None,
    ) -> int:
        """Discover newly opened Deriv symbols (e.g. Forex/Metals after weekend) and subscribe live."""
        metas = await discover_deriv_symbols(
            self.cfg.ws_public_url,
            self.presets,
            max_symbols=self.cfg.max_symbols,
            custom_symbols=self.cfg.custom_symbols,
            only_positive_profiles=self.cfg.only_positive_profiles,
        )
        remaining_slots = max(0, self.cfg.max_symbols - len(self.instruments))
        new_metas = [m for m in metas if m.symbol not in self.instruments][:remaining_slots]
        if not new_metas:
            return 0
        self.register_instruments(new_metas)
        if on_discovered:
            on_discovered(new_metas)
        if self.shards:
            for meta in new_metas:
                target = min(self.shards, key=lambda sh: len(sh.symbols))
                target.symbols.append(meta.symbol)
                if target.connected:
                    await target._subscribe_symbol(meta.symbol)
        self.mode_label = f"DERIV_LIVE_{len(self.instruments)}"
        self._emit_system_event(
            "INFO",
            "deriv_discovery",
            f"Re-discovered {len(new_metas)} newly opened Deriv symbols (total={len(self.instruments)})",
        )
        logger.info(
            "Re-discovered %d newly opened Deriv symbols (total=%d)",
            len(new_metas),
            len(self.instruments),
        )
        return len(new_metas)

    async def _rediscovery_loop(
        self,
        *,
        on_discovered: Callable[[list[InstrumentMeta]], None] | None = None,
    ) -> None:
        interval = max(5.0, float(self.cfg.rediscovery_interval_sec))
        while not self.stop_flag:
            await asyncio.sleep(interval)
            if self.stop_flag:
                break
            try:
                await self._rediscovery_once(on_discovered=on_discovered)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Periodic Deriv re-discovery skipped: %s", exc)

    async def _watchdog_loop(self) -> None:
        """Detect stale shards whose WebSocket stopped delivering messages."""
        while not self.stop_flag:
            await asyncio.sleep(30.0)
            now = time.time()
            for shard in self.shards:
                if shard.connected and shard.last_message_ts > 0:
                    silence = now - shard.last_message_ts
                    if silence > self.cfg.stale_feed_sec:
                        logger.warning(
                            "[Watchdog] Shard #%d silent for %.0fs (>%.0fs); forcing reconnect",
                            shard.shard_id,
                            silence,
                            self.cfg.stale_feed_sec,
                        )
                        self._emit_system_event(
                            "WARNING",
                            "feed_watchdog",
                            f"Shard #{shard.shard_id} stale ({silence:.0f}s); reconnecting",
                        )
                        await shard.force_reconnect("stale_feed_watchdog")

    async def run_forever(self, *, on_discovered: Callable[[list[InstrumentMeta]], None] | None = None) -> None:
        backoff = self.cfg.reconnect_base_sec
        symbols: list[str] = []

        while not self.stop_flag:
            try:
                self.mode_label = "DISCOVERING_DERIV"
                metas = await discover_deriv_symbols(
                    self.cfg.ws_public_url,
                    self.presets,
                    max_symbols=self.cfg.max_symbols,
                    custom_symbols=self.cfg.custom_symbols,
                    only_positive_profiles=self.cfg.only_positive_profiles,
                )
                if not metas:
                    raise RuntimeError("Deriv returned zero open symbols")
                symbols = self.register_instruments(metas)
                if on_discovered:
                    on_discovered(metas)
                self._emit_system_event(
                    "INFO",
                    "deriv_discovery",
                    f"Discovered {len(symbols)} live Deriv symbols",
                )
                break
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.mode_label = "DISCOVERY_RETRYING"
                logger.warning("Deriv discovery failed: %s (retrying in %.1fs)", exc, backoff)
                self._emit_system_event(
                    "WARNING",
                    "deriv_discovery",
                    f"Deriv symbol discovery failed; retrying in {backoff:.1f}s",
                    {"error": str(exc)[:200]},
                )
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2.0, self.cfg.reconnect_max_sec)

        if self.stop_flag or not symbols:
            return

        min_shards_for_cap = max(1, math.ceil(len(symbols) / 22))
        n_shards = max(1, min(max(self.cfg.ws_pool_size, min_shards_for_cap), len(symbols)))
        buckets: list[list[str]] = [[] for _ in range(n_shards)]
        for idx, sym in enumerate(symbols):
            buckets[idx % n_shards].append(sym)

        self.shards = [DerivShardWorker(i, chunk, self) for i, chunk in enumerate(buckets)]
        self.mode_label = f"DERIV_LIVE_{len(symbols)}"
        tasks = [
            asyncio.create_task(w.run_forever(), name=f"DerivShard-{w.shard_id}")
            for w in self.shards
        ]
        tasks.append(asyncio.create_task(self._watchdog_loop(), name="DerivWatchdog"))
        tasks.append(
            asyncio.create_task(
                self._rediscovery_loop(on_discovered=on_discovered),
                name="DerivRediscovery",
            )
        )
        try:
            await asyncio.gather(*tasks)
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    def get_scanner_rows(
        self,
        active_positions: dict[str, Any] | None = None,
        latest_signals: dict[str, dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        active_map = active_positions or {}
        sig_map = latest_signals or {}
        rows: list[dict[str, Any]] = []
        now = time.time()
        for sym, eng in self.engines.items():
            meta = self.instruments.get(sym)
            snap = eng.latest_snapshot()
            builder = self.builders.get(sym)
            pos = active_map.get(sym)
            sig = sig_map.get(sym)
            px = self.latest_prices.get(sym, snap.close if snap else 0.0)
            age = (now - builder.last_tick_time) if (builder and builder.last_tick_time) else None
            conn_state = (
                "ERROR"
                if sym in self.symbol_errors
                else ("STALE" if age is not None and age > self.cfg.stale_feed_sec else ("LIVE" if builder and builder.last_tick_time else "SYNCING"))
            )
            rows.append(
                {
                    "symbol": sym,
                    "display_name": meta.display_name if meta else sym,
                    "category": meta.category.value if meta else "other",
                    "category_label": meta.category_label if meta else "Other",
                    "channel_slug": meta.channel_slug if meta else "live-feed",
                    "preset_id": meta.preset_id if meta else "default",
                    "decimals": meta.pip_decimals if meta else 4,
                    "price": px,
                    "trend_dir": snap.trend_dir if snap else 0,
                    "baseline": snap.baseline if snap else 0.0,
                    "active_trail": snap.active_trail if snap else 0.0,
                    "atr": snap.atr if snap else 0.0,
                    "chop": round(snap.chop, 1) if snap else 50.0,
                    "er": round(snap.er, 2) if snap else 0.0,
                    "rvol": round(snap.rvol, 2) if snap else 1.0,
                    "is_trending": snap.is_trending if snap else False,
                    "in_session": snap.in_session if snap else True,
                    "htf_bias": snap.htf_bias if snap else "NEUTRAL",
                    "vwap": snap.vwap if snap else None,
                    "latest_signal": sig,
                    "connection_status": conn_state,
                    "pos_id": pos.position_id if pos else None,
                    "pos_dir": pos.direction.value if pos else None,
                    "pos_r": round(pos.r_multiple, 2) if pos else None,
                    "pos_pnl_usd": round(pos.unrealized_pnl_usd, 2) if pos else None,
                    "pos_stage": pos.lifecycle_stage.value if pos else None,
                }
            )
        rows.sort(key=lambda r: (0 if r["pos_dir"] else 1, r["category"], r["symbol"]))
        return rows

    def health_dict(self) -> dict[str, Any]:
        connected_shards = sum(1 for s in self.shards if s.connected)
        subscribed = sum(s.subscribed_count for s in self.shards)
        return {
            "mode_label": self.mode_label,
            "shards_total": len(self.shards),
            "shards_connected": connected_shards,
            "symbols_discovered": len(self.instruments),
            "symbols_subscribed": subscribed,
            "ticks_received": self.ticks_received,
            "bars_closed": self.bars_closed,
            "avg_candle_latency_ms": round(self.avg_candle_latency_ms, 3),
            "avg_strategy_latency_ms": round(self.avg_strategy_latency_ms, 3),
            "isolated_symbol_errors": len(self.symbol_errors),
            "shards": [s.status_dict() for s in self.shards],
        }

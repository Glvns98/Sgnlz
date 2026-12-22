"""Candle validation, live forming-bar tracking, and idempotent closed-bar emission."""

from __future__ import annotations

import math
import time
from typing import Any

from backend.core.models import Candle


class CandleBuilder:
    """Per-instrument candle stream guard ensuring valid, monotonic, closed-only candles."""

    def __init__(self, symbol: str, timeframe_sec: int = 300) -> None:
        self.symbol = symbol
        self.timeframe_sec = timeframe_sec
        self.forming: Candle | None = None
        self.last_closed_epoch: int | None = None
        self.last_tick_time: float = 0.0
        self.last_price: float | None = None
        self.invalid_count: int = 0
        self.duplicate_count: int = 0

    def seed_history(self, raw_candles: list[dict[str, Any]]) -> list[Candle]:
        """Parse and validate historical candles; keeps last candle as forming bar."""
        parsed: list[Candle] = []
        now = time.time()
        for c in raw_candles:
            if not isinstance(c, dict):
                self.invalid_count += 1
                continue
            try:
                epoch_raw = c.get("epoch")
                if epoch_raw is None:
                    self.invalid_count += 1
                    continue
                candle = Candle(
                    epoch=int(epoch_raw),
                    open=float(c["open"]),
                    high=float(c["high"]),
                    low=float(c["low"]),
                    close=float(c["close"]),
                    volume=float(c.get("volume", 0.0) or 0.0),
                    is_closed=True,
                    timeframe_sec=self.timeframe_sec,
                    feed_time=float(epoch_raw),
                    server_time=now,
                )
            except (KeyError, TypeError, ValueError):
                self.invalid_count += 1
                continue
            if not candle.validate():
                self.invalid_count += 1
                continue
            parsed.append(candle)

        parsed.sort(key=lambda b: b.epoch)
        dedup: dict[int, Candle] = {}
        for b in parsed:
            dedup[b.epoch] = b
        ordered = list(dedup.values())
        if len(ordered) >= 2:
            self.forming = ordered[-1]
            self.forming.is_closed = False
            confirmed = ordered[:-1]
            self.last_closed_epoch = confirmed[-1].epoch
            self.last_price = self.forming.close
            self.last_tick_time = now
            return confirmed
        if len(ordered) == 1:
            self.forming = ordered[0]
            self.forming.is_closed = False
            self.last_price = self.forming.close
            self.last_tick_time = now
        return []

    def ingest_ohlc(self, ohlc: dict[str, Any]) -> tuple[float | None, Candle | None]:
        """
        Ingest a live Deriv `ohlc` message.
        Returns `(live_price, newly_closed_candle)`.
        Never emits an unclosed bar or a duplicate/out-of-order closed epoch.
        """
        now = time.time()
        try:
            open_time_raw = ohlc.get("open_time") if ohlc.get("open_time") is not None else ohlc.get("epoch")
            close_raw = ohlc.get("close")
            if open_time_raw is None or close_raw is None:
                self.invalid_count += 1
                return None, None
            open_time = int(open_time_raw)
            c = float(close_raw)
            o = float(ohlc.get("open", c))
            h = float(ohlc.get("high", c))
            low = float(ohlc.get("low", c))
            v = float(ohlc.get("volume", 0.0) or 0.0)
            feed_epoch_raw = ohlc.get("epoch")
            feed_time = float(feed_epoch_raw) if feed_epoch_raw is not None else now
        except (TypeError, ValueError):
            self.invalid_count += 1
            return None, None

        if not all(math.isfinite(x) for x in (o, h, low, c, v)) or v < 0:
            self.invalid_count += 1
            return None, None

        live_bar = Candle(
            epoch=open_time,
            open=o,
            high=max(h, o, c),
            low=min(low, o, c),
            close=c,
            volume=v,
            is_closed=False,
            timeframe_sec=self.timeframe_sec,
            feed_time=feed_time,
            server_time=now,
        )
        if not live_bar.validate():
            self.invalid_count += 1
            return None, None

        self.last_price = c
        self.last_tick_time = now
        closed_bar: Candle | None = None

        if self.forming is not None:
            if open_time > self.forming.epoch:
                candidate = Candle(
                    epoch=self.forming.epoch,
                    open=self.forming.open,
                    high=self.forming.high,
                    low=self.forming.low,
                    close=self.forming.close,
                    volume=self.forming.volume,
                    is_closed=True,
                    timeframe_sec=self.timeframe_sec,
                    feed_time=self.forming.feed_time,
                    server_time=now,
                )
                if self.last_closed_epoch is None or candidate.epoch > self.last_closed_epoch:
                    self.last_closed_epoch = candidate.epoch
                    closed_bar = candidate
                else:
                    self.duplicate_count += 1
            elif open_time < self.forming.epoch:
                # Stale out-of-order OHLC frame; ignore completely
                self.duplicate_count += 1
                return c, None

        self.forming = live_bar
        return c, closed_bar

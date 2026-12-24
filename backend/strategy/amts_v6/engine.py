"""Isolated, causal, non-repainting per-instrument AMTS v6 strategy engine.

Implements all 4 authoritative layers from Pine Script v6:
  Layer 1 — Non-repainting confirmed HTF EMA anchor + Session VWAP (vol=0 bypass)
  Layer 2 — Adaptive baseline (KAMA / Ultimate Smoother / SuperSmoother) + Ratcheting ATR Trail
  Layer 3 — Choppiness Index + Kaufman Efficiency Ratio + IANA Session Filter
  Layer 4 — Relative Volume (vol=0 bypass), confirmed-bar check, FLIP + PB signals, 2-bar cooldown
"""

from __future__ import annotations

import math
import threading
from collections import deque
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from backend.core.enums import BaselineMode, Direction, SignalType
from backend.core.models import Candle, IndicatorSnapshot, StrategyPreset
from backend.strategy.amts_v6.indicators import (
    compute_atr,
    compute_chop,
    compute_kama,
    compute_ratcheting_trail,
    compute_rvol,
    compute_session_vwap,
    compute_super_smoother,
    compute_true_range,
    compute_ultimate_smoother,
)
from backend.strategy.amts_v6.session import SessionFilter


class AMTSv6Engine:
    """Per-instrument AMTS v6 engine with incremental O(1)/bounded updates and zero lookahead."""

    def __init__(
        self,
        symbol: str,
        preset: StrategyPreset,
        *,
        max_candles: int = 600,
        max_htf_candles: int = 300,
    ) -> None:
        self.symbol = symbol
        self.preset = preset
        self.max_candles = max(100, max_candles)
        self.max_htf_candles = max(100, max_htf_candles)
        self._lock = threading.RLock()

        self._session = SessionFilter(
            session_str=preset.session_windows,
            tz_name=preset.session_tz,
            enabled=preset.use_session,
            allow_weekends=preset.allow_weekends,
        )
        self._vwap_tz = ZoneInfo(preset.session_tz if preset.use_session else "UTC")

        # Rolling bounded history for API charts / inspection
        self.candles: deque[Candle] = deque(maxlen=self.max_candles)
        self.htf_candles: deque[Candle] = deque(maxlen=self.max_htf_candles)
        self.snapshots: deque[IndicatorSnapshot] = deque(maxlen=self.max_candles)
        self._current_htf_bucket: Candle | None = None

        # Incremental causal state
        self._bar_index: int = -1
        self._last_processed_epoch: int | None = None
        self._last_signal_bar_index: int = -1000
        self._closes_ring: deque[float] = deque(maxlen=max(preset.ma_len + 5, 10))
        self._highs_ring: deque[float] = deque(maxlen=max(preset.chop_len, 10))
        self._lows_ring: deque[float] = deque(maxlen=max(preset.chop_len, 10))
        self._tr_ring: deque[float] = deque(maxlen=max(preset.chop_len, preset.atr_len, 10))
        self._vol_ring: deque[float] = deque(maxlen=max(preset.vol_len, 10))
        self._range_ring: deque[float] = deque(maxlen=max(preset.vol_len, 10))

        self._prev_close: float | None = None
        self._kama: float | None = None
        self._us_hist: deque[float] = deque(maxlen=3)
        self._ss_hist: deque[float] = deque(maxlen=3)
        self._atr_seed_sum: float = 0.0
        self._atr: float | None = None
        self._final_upper: float | None = None
        self._final_lower: float | None = None
        self._trend_dir: int = 1
        self._vwap_day: tuple[int, int, int] | None = None
        self._vwap_pv: float = 0.0
        self._vwap_v: float = 0.0
        self._twap_sum: float = 0.0
        self._twap_cnt: int = 0

        # Incremental confirmed HTF EMA state
        self._htf_count: int = 0
        self._htf_ema_seed_sum: float = 0.0
        self._htf_ema: float | None = None
        self._htf_ema_prev: float | None = None
        self._htf_last_close: float | None = None

        # Precompute Ehlers coefficients
        a1 = math.exp(-1.414 * math.pi / preset.ma_len)
        b1 = 2.0 * a1 * math.cos(1.414 * math.pi / preset.ma_len)
        self._c2 = b1
        self._c3 = -a1 * a1
        self._us_c1 = (1.0 + self._c2 - self._c3) / 4.0
        self._ss_c1 = 1.0 - self._c2 - self._c3
        self._kama_fast_sc = 2.0 / (preset.kama_fast + 1.0)
        self._kama_slow_sc = 2.0 / (preset.kama_slow + 1.0)
        self._htf_alpha = 2.0 / (preset.htf_ema_len + 1.0)
        self._chop_log_len = math.log10(max(2, preset.chop_len))

    def _reset_state(self) -> None:
        self.candles.clear()
        self.htf_candles.clear()
        self.snapshots.clear()
        self._current_htf_bucket = None
        self._bar_index = -1
        self._last_processed_epoch = None
        self._last_signal_bar_index = -1000
        self._closes_ring.clear()
        self._highs_ring.clear()
        self._lows_ring.clear()
        self._tr_ring.clear()
        self._vol_ring.clear()
        self._range_ring.clear()
        self._prev_close = None
        self._kama = None
        self._us_hist.clear()
        self._ss_hist.clear()
        self._atr_seed_sum = 0.0
        self._atr = None
        self._final_upper = None
        self._final_lower = None
        self._trend_dir = 1
        self._vwap_day = None
        self._vwap_pv = 0.0
        self._vwap_v = 0.0
        self._twap_sum = 0.0
        self._twap_cnt = 0
        self._htf_count = 0
        self._htf_ema_seed_sum = 0.0
        self._htf_ema = None
        self._htf_ema_prev = None
        self._htf_last_close = None

    def update_preset(self, preset: StrategyPreset) -> None:
        """Hot-reload preset parameters cleanly by replaying buffered closed candles."""
        with self._lock:
            existing = list(self.candles)
            self.preset = preset
            self._session = SessionFilter(
                session_str=preset.session_windows,
                tz_name=preset.session_tz,
                enabled=preset.use_session,
                allow_weekends=preset.allow_weekends,
            )
            self._vwap_tz = ZoneInfo(preset.session_tz if preset.use_session else "UTC")
            self._closes_ring = deque(maxlen=max(preset.ma_len + 5, 10))
            self._highs_ring = deque(maxlen=max(preset.chop_len, 10))
            self._lows_ring = deque(maxlen=max(preset.chop_len, 10))
            self._tr_ring = deque(maxlen=max(preset.chop_len, preset.atr_len, 10))
            self._vol_ring = deque(maxlen=max(preset.vol_len, 10))
            self._range_ring = deque(maxlen=max(preset.vol_len, 10))
            a1 = math.exp(-1.414 * math.pi / preset.ma_len)
            b1 = 2.0 * a1 * math.cos(1.414 * math.pi / preset.ma_len)
            self._c2 = b1
            self._c3 = -a1 * a1
            self._us_c1 = (1.0 + self._c2 - self._c3) / 4.0
            self._ss_c1 = 1.0 - self._c2 - self._c3
            self._kama_fast_sc = 2.0 / (preset.kama_fast + 1.0)
            self._kama_slow_sc = 2.0 / (preset.kama_slow + 1.0)
            self._htf_alpha = 2.0 / (preset.htf_ema_len + 1.0)
            self._chop_log_len = math.log10(max(2, preset.chop_len))
            if existing:
                self.load_history(existing)
            else:
                self._reset_state()

    def _ingest_htf_confirmed(self, htf_bar: Candle) -> None:
        self.htf_candles.append(htf_bar)
        self._htf_count += 1
        self._htf_last_close = htf_bar.close
        if self._htf_ema is None:
            self._htf_ema_seed_sum += htf_bar.close
            if self._htf_count == self.preset.htf_ema_len:
                self._htf_ema = self._htf_ema_seed_sum / self.preset.htf_ema_len
                self._htf_ema_prev = self._htf_ema
        else:
            self._htf_ema_prev = self._htf_ema
            self._htf_ema = self._htf_alpha * htf_bar.close + (1.0 - self._htf_alpha) * self._htf_ema

    def _update_htf_from_ltf(self, candle: Candle) -> None:
        htf_sec = self.preset.htf_tf_sec
        if htf_sec <= self.preset.execution_tf_sec:
            return
        bucket = (candle.epoch // htf_sec) * htf_sec
        if self._current_htf_bucket is None:
            self._current_htf_bucket = Candle(
                epoch=bucket,
                open=candle.open,
                high=candle.high,
                low=candle.low,
                close=candle.close,
                volume=candle.volume,
                is_closed=False,
                timeframe_sec=htf_sec,
            )
            return
        if bucket > self._current_htf_bucket.epoch:
            closed_htf = self._current_htf_bucket
            closed_htf.is_closed = True
            self._ingest_htf_confirmed(closed_htf)
            self._current_htf_bucket = Candle(
                epoch=bucket,
                open=candle.open,
                high=candle.high,
                low=candle.low,
                close=candle.close,
                volume=candle.volume,
                is_closed=False,
                timeframe_sec=htf_sec,
            )
        else:
            self._current_htf_bucket.high = max(self._current_htf_bucket.high, candle.high)
            self._current_htf_bucket.low = min(self._current_htf_bucket.low, candle.low)
            self._current_htf_bucket.close = candle.close
            self._current_htf_bucket.volume += candle.volume

    def _step_candle(self, candle: Candle, *, allow_signal: bool) -> IndicatorSnapshot:
        """Advance engine state incrementally by exactly ONE confirmed closed candle."""
        p = self.preset
        # Update HTF aggregator BEFORE evaluating Layer 1 so newly completed HTF bar is visible
        # at the exact open of the next HTF bucket (matching Pine [1] + lookahead_on).
        self._update_htf_from_ltf(candle)

        self._bar_index += 1
        i = self._bar_index
        prev_close = self._prev_close if self._prev_close is not None else candle.close
        prev_closes_len = len(self._closes_ring)

        # True Range & Wilder ATR (SMA seeded at atr_len - 1)
        tr = (
            candle.high - candle.low
            if i == 0
            else max(candle.high - candle.low, abs(candle.high - prev_close), abs(candle.low - prev_close))
        )
        self._tr_ring.append(tr)
        if self._atr is None:
            self._atr_seed_sum += tr
            if i == p.atr_len - 1:
                self._atr = self._atr_seed_sum / p.atr_len
        else:
            self._atr = (self._atr * (p.atr_len - 1) + tr) / p.atr_len

        # Compute ER & KAMA
        closes_list = list(self._closes_ring)
        closes_list.append(candle.close)
        prev_er_src = closes_list[-1 - p.ma_len] if len(closes_list) > p.ma_len else candle.close
        change = abs(candle.close - prev_er_src)
        # Sum of last ma_len |close[j] - close[j-1]|
        start_idx = max(1, len(closes_list) - p.ma_len)
        vol_sum = 0.0
        for j in range(start_idx, len(closes_list)):
            vol_sum += abs(closes_list[j] - closes_list[j - 1])
        er = (change / vol_sum) if vol_sum > 0.0 else 0.0
        sc = (er * (self._kama_fast_sc - self._kama_slow_sc) + self._kama_slow_sc) ** 2
        self._kama = candle.close if self._kama is None else self._kama + sc * (candle.close - self._kama)

        # Ultimate Smoother
        if i < 4:
            us_val = candle.close
        else:
            c1_prev = self._closes_ring[-1]
            c2_prev = self._closes_ring[-2]
            us_val = (
                (1.0 - self._us_c1) * candle.close
                + (2.0 * self._us_c1 - self._c2) * c1_prev
                - (self._us_c1 + self._c3) * c2_prev
                + self._c2 * self._us_hist[-1]
                + self._c3 * self._us_hist[-2]
            )
        self._us_hist.append(us_val)

        # SuperSmoother
        if i < 2:
            ss_val = candle.close
        else:
            c1_prev = self._closes_ring[-1]
            ss_val = (
                self._ss_c1 * (candle.close + c1_prev) * 0.5
                + self._c2 * self._ss_hist[-1]
                + self._c3 * self._ss_hist[-2]
            )
        self._ss_hist.append(ss_val)

        if p.ma_mode == BaselineMode.KAMA:
            baseline = self._kama
        elif p.ma_mode == BaselineMode.ULTIMATE_SMOOTHER:
            baseline = us_val
        else:
            baseline = ss_val

        # Update OHLC rings
        self._closes_ring.append(candle.close)
        self._highs_ring.append(candle.high)
        self._lows_ring.append(candle.low)
        self._vol_ring.append(candle.volume)
        cur_range = candle.high - candle.low
        self._range_ring.append(cur_range)

        # Choppiness Index
        if len(self._tr_ring) >= p.chop_len and len(self._highs_ring) >= p.chop_len:
            tr_slice = list(self._tr_ring)[-p.chop_len :]
            hh = max(list(self._highs_ring)[-p.chop_len :])
            ll = min(list(self._lows_ring)[-p.chop_len :])
            sum_tr = sum(tr_slice)
            rng = hh - ll
            chop = (
                100.0 * math.log10(sum_tr / rng) / self._chop_log_len
                if rng > 0.0 and sum_tr > 0.0
                else 50.0
            )
        else:
            chop = 50.0

        # Session VWAP (plus optional equal-weighted TWAP proxy on volume-less feeds)
        dt_local = datetime.fromtimestamp(candle.epoch, tz=UTC).astimezone(self._vwap_tz)
        day = (dt_local.year, dt_local.month, dt_local.day)
        if day != self._vwap_day:
            self._vwap_day = day
            self._vwap_pv = 0.0
            self._vwap_v = 0.0
            self._twap_sum = 0.0
            self._twap_cnt = 0
        hlc3 = (candle.high + candle.low + candle.close) / 3.0
        if candle.volume > 0.0:
            self._vwap_pv += hlc3 * candle.volume
            self._vwap_v += candle.volume
        self._twap_sum += hlc3
        self._twap_cnt += 1
        vwap = (self._vwap_pv / self._vwap_v) if self._vwap_v > 0.0 else None
        twap_anchor = (self._twap_sum / self._twap_cnt) if self._twap_cnt > 0 else None

        # Relative Volume (plus optional candle-range expansion proxy on volume-less feeds)
        if len(self._vol_ring) >= p.vol_len:
            avg_vol = sum(list(self._vol_ring)[-p.vol_len :]) / p.vol_len
            has_vol = candle.volume > 0.0 and avg_vol > 0.0
            rvol = (candle.volume / avg_vol) if has_vol else 1.0
        else:
            has_vol = False
            rvol = 1.0
        range_ratio = 1.0
        range_ready = len(self._range_ring) >= p.vol_len
        if range_ready:
            avg_rng = sum(list(self._range_ring)[-p.vol_len :]) / p.vol_len
            if avg_rng > 0.0:
                range_ratio = cur_range / avg_rng

        # Layer 1: Confirmed HTF bias (strictly causal — no current/future HTF bar!)
        if p.htf_tf_sec > p.execution_tf_sec:
            htf_close = self._htf_last_close
            htf_ema = self._htf_ema
            htf_ema_prev = self._htf_ema_prev
        else:
            htf_close = candle.close
            htf_ema = baseline
            htf_ema_prev = self.snapshots[-1].baseline if self.snapshots else baseline

        if not p.use_htf:
            htf_bull = True
            htf_bear = True
            htf_bias = "NEUTRAL"
        elif htf_close is not None and htf_ema is not None and htf_ema_prev is not None:
            htf_bull = htf_close > htf_ema and htf_ema >= htf_ema_prev
            htf_bear = htf_close < htf_ema and htf_ema <= htf_ema_prev
            htf_bias = "BULL" if (htf_bull and not htf_bear) else ("BEAR" if (htf_bear and not htf_bull) else "NEUTRAL")
        else:
            # Insufficient confirmed HTF history — never fabricate bias
            htf_bull = False
            htf_bear = False
            htf_bias = "NEUTRAL"

        anchor_px = vwap if vwap is not None else (twap_anchor if p.use_twap_proxy else None)
        vwap_bull = (not p.use_vwap) or (anchor_px is None) or (candle.close > anchor_px)
        vwap_bear = (not p.use_vwap) or (anchor_px is None) or (candle.close < anchor_px)

        # Layer 2: Ratcheting ATR Trail
        atr_val = self._atr
        ready = atr_val is not None and prev_closes_len >= 1
        if atr_val is None:
            raw_upper = baseline
            raw_lower = baseline
            final_upper = baseline
            final_lower = baseline
            prev_trend = self._trend_dir
            active_trail = baseline
            ref_stop_dist = 0.0
            ref_tgt_dist = 0.0
        else:
            raw_upper = baseline + p.atr_mult * atr_val
            raw_lower = baseline - p.atr_mult * atr_val
            if self._final_upper is None or self._final_lower is None:
                self._final_upper = raw_upper
                self._final_lower = raw_lower
                prev_trend = 1
            else:
                prev_trend = self._trend_dir
                self._final_upper = (
                    raw_upper
                    if (raw_upper < self._final_upper or prev_close > self._final_upper)
                    else self._final_upper
                )
                self._final_lower = (
                    raw_lower
                    if (raw_lower > self._final_lower or prev_close < self._final_lower)
                    else self._final_lower
                )
                if self._trend_dir == 1 and candle.close < self._final_lower:
                    self._trend_dir = -1
                elif self._trend_dir == -1 and candle.close > self._final_upper:
                    self._trend_dir = 1
            final_upper = self._final_upper
            final_lower = self._final_lower
            active_trail = final_lower if self._trend_dir == 1 else final_upper
            ref_stop_dist = p.stop_atr_mult * atr_val
            ref_tgt_dist = ref_stop_dist * p.rr_target

        # Layer 3 & Layer 4 gates
        is_trending = (not p.use_chop) or (chop < p.max_chop and er >= p.min_er)
        in_session = self._session.is_in_session(candle.epoch)
        if not p.use_rvol:
            vol_pass = True
        elif has_vol:
            vol_pass = rvol >= p.min_rvol
        elif p.use_range_rvol_proxy and range_ready:
            vol_pass = range_ratio >= p.min_range_ratio
        else:
            vol_pass = True

        # Raw signal evaluations (exact Pine v6 definitions)
        flip_long_raw = False
        flip_short_raw = False
        pb_long_raw = False
        pb_short_raw = False
        sig_dir: Direction | None = None
        sig_type: SignalType | None = None
        sig_reason = ""

        if ready and atr_val is not None and atr_val > 0.0:
            trend_flipped_long = self._trend_dir == 1 and prev_trend == -1
            trend_flipped_short = self._trend_dir == -1 and prev_trend == 1

            touched_base_long = (
                candle.low <= baseline + p.pb_touch_atr * atr_val and candle.low > final_lower
            )
            touched_base_short = (
                candle.high >= baseline - p.pb_touch_atr * atr_val and candle.high < final_upper
            )

            allow_buy = p.allowed_directions in ("BOTH", "BUY_ONLY")
            allow_sell = p.allowed_directions in ("BOTH", "SELL_ONLY")

            long_gates = (
                (htf_bull and vwap_bull and is_trending and in_session and vol_pass)
                if p.enforce_all_layers
                else True
            ) and allow_buy
            short_gates = (
                (htf_bear and vwap_bear and is_trending and in_session and vol_pass)
                if p.enforce_all_layers
                else True
            ) and allow_sell

            flip_long_raw = p.show_flips and trend_flipped_long and long_gates
            flip_short_raw = p.show_flips and trend_flipped_short and short_gates

            pb_long_raw = (
                p.show_pullbacks
                and self._trend_dir == 1
                and prev_trend == 1
                and touched_base_long
                and candle.close > baseline
                and candle.close > candle.open
                and long_gates
                and not flip_long_raw
            )
            pb_short_raw = (
                p.show_pullbacks
                and self._trend_dir == -1
                and prev_trend == -1
                and touched_base_short
                and candle.close < baseline
                and candle.close < candle.open
                and short_gates
                and not flip_short_raw
            )

            cooldown_ok = (i - self._last_signal_bar_index) >= p.signal_cooldown_bars
            if allow_signal and candle.is_closed and cooldown_ok:
                if flip_long_raw:
                    sig_dir = Direction.BUY
                    sig_type = SignalType.FLIP
                    sig_reason = "Confirmed AMTS v6 regime flip LONG"
                    self._last_signal_bar_index = i
                elif flip_short_raw:
                    sig_dir = Direction.SELL
                    sig_type = SignalType.FLIP
                    sig_reason = "Confirmed AMTS v6 regime flip SHORT"
                    self._last_signal_bar_index = i
                elif pb_long_raw:
                    sig_dir = Direction.BUY
                    sig_type = SignalType.PB
                    sig_reason = "Confirmed AMTS v6 pullback continuation LONG"
                    self._last_signal_bar_index = i
                elif pb_short_raw:
                    sig_dir = Direction.SELL
                    sig_type = SignalType.PB
                    sig_reason = "Confirmed AMTS v6 pullback continuation SHORT"
                    self._last_signal_bar_index = i

        self._prev_close = candle.close
        self._last_processed_epoch = candle.epoch
        self.candles.append(candle)

        snap = IndicatorSnapshot(
            epoch=candle.epoch,
            bar_index=i,
            open=candle.open,
            high=candle.high,
            low=candle.low,
            close=candle.close,
            volume=candle.volume,
            baseline=baseline,
            atr=atr_val if atr_val is not None else 0.0,
            raw_upper=raw_upper,
            raw_lower=raw_lower,
            final_upper=final_upper,
            final_lower=final_lower,
            active_trail=active_trail,
            trend_dir=self._trend_dir,
            prev_trend_dir=prev_trend,
            er=er,
            chop=chop,
            is_trending=is_trending,
            in_session=in_session,
            htf_close=htf_close,
            htf_ema=htf_ema,
            htf_ema_prev=htf_ema_prev,
            htf_bias=htf_bias,
            htf_bull=htf_bull,
            htf_bear=htf_bear,
            vwap=vwap,
            vwap_bull=vwap_bull,
            vwap_bear=vwap_bear,
            rvol=rvol,
            has_vol=has_vol,
            vol_pass=vol_pass,
            ref_stop_dist=ref_stop_dist,
            ref_tgt_dist=ref_tgt_dist,
            signal_direction=sig_dir,
            signal_type=sig_type,
            signal_reason=sig_reason,
            flip_long_raw=flip_long_raw,
            flip_short_raw=flip_short_raw,
            pb_long_raw=pb_long_raw,
            pb_short_raw=pb_short_raw,
            ready=ready,
        )
        self.snapshots.append(snap)
        return snap

    def load_history(self, candles: list[Candle]) -> IndicatorSnapshot | None:
        """Warm up the engine causally on historical closed candles without emitting live alerts."""
        with self._lock:
            self._reset_state()
            ordered = sorted(
                (c for c in candles if c.validate()),
                key=lambda c: c.epoch,
            )
            # Deduplicate by epoch (keep last)
            dedup: dict[int, Candle] = {}
            for c in ordered:
                dedup[c.epoch] = c
            for c in dedup.values():
                self._step_candle(c, allow_signal=False)
            # Initialize cooldown baseline cleanly without blocking valid upcoming bars
            self._last_signal_bar_index = -1000
            return self.snapshots[-1] if self.snapshots else None

    def on_closed_candle(self, candle: Candle) -> IndicatorSnapshot | None:
        """
        Process a confirmed closed candle idempotently.
        Returns None if candle is unclosed, invalid, or duplicate/older than last processed epoch.
        """
        with self._lock:
            if not candle.is_closed or not candle.validate():
                return None
            if self._last_processed_epoch is not None and candle.epoch <= self._last_processed_epoch:
                return None
            return self._step_candle(candle, allow_signal=True)

    def latest_snapshot(self) -> IndicatorSnapshot | None:
        with self._lock:
            return self.snapshots[-1] if self.snapshots else None

    def get_candles(self, limit: int = 200) -> list[Candle]:
        with self._lock:
            items = list(self.candles)
            return items[-limit:] if limit > 0 else items

    def get_snapshots(self, limit: int = 200) -> list[IndicatorSnapshot]:
        with self._lock:
            items = list(self.snapshots)
            return items[-limit:] if limit > 0 else items

    @classmethod
    def evaluate_series(
        cls,
        symbol: str,
        preset: StrategyPreset,
        candles: list[Candle],
    ) -> list[IndicatorSnapshot]:
        """
        Deterministic vectorized-reference evaluator for parity tests & backtesting.
        Produces causal, non-repainting snapshots identical to step-by-step live ingestion.
        """
        ordered = sorted((c for c in candles if c.validate()), key=lambda c: c.epoch)
        if not ordered:
            return []

        closes = [c.close for c in ordered]
        vols = [c.volume for c in ordered]
        tr = compute_true_range(ordered)
        atrs = compute_atr(ordered, preset.atr_len)
        kama_vals, er_vals = compute_kama(closes, preset.ma_len, preset.kama_fast, preset.kama_slow)
        if preset.ma_mode == BaselineMode.KAMA:
            baselines = kama_vals
        elif preset.ma_mode == BaselineMode.ULTIMATE_SMOOTHER:
            baselines = compute_ultimate_smoother(closes, preset.ma_len)
        else:
            baselines = compute_super_smoother(closes, preset.ma_len)
        chops = compute_chop(ordered, tr, preset.chop_len)
        vwap_tz = preset.session_tz if preset.use_session else "UTC"
        vwaps = compute_session_vwap(ordered, vwap_tz)
        rvols = compute_rvol(vols, preset.vol_len)
        trails = compute_ratcheting_trail(closes, baselines, atrs, preset.atr_mult)
        sess = SessionFilter(
            session_str=preset.session_windows,
            tz_name=preset.session_tz,
            enabled=preset.use_session,
            allow_weekends=preset.allow_weekends,
        )

        # Build causal HTF stream aligned strictly to bar_epoch (O(1) incremental EMA matching _ingest_htf_confirmed)
        htf_sec = preset.htf_tf_sec
        htf_cur: Candle | None = None
        htf_count = 0
        htf_seed_sum = 0.0
        htf_ema: float | None = None
        htf_ema_prev: float | None = None
        htf_last_close: float | None = None
        htf_alpha = 2.0 / (preset.htf_ema_len + 1.0)
        bar_htf_state: list[tuple[float | None, float | None, float | None]] = []

        if htf_sec > preset.execution_tf_sec:
            for c in ordered:
                bucket = (c.epoch // htf_sec) * htf_sec
                if htf_cur is None:
                    htf_cur = Candle(
                        epoch=bucket, open=c.open, high=c.high, low=c.low, close=c.close, volume=c.volume, timeframe_sec=htf_sec
                    )
                elif bucket > htf_cur.epoch:
                    htf_cur.is_closed = True
                    htf_count += 1
                    htf_last_close = htf_cur.close
                    if htf_ema is None:
                        htf_seed_sum += htf_cur.close
                        if htf_count == preset.htf_ema_len:
                            htf_ema = htf_seed_sum / preset.htf_ema_len
                            htf_ema_prev = htf_ema
                    else:
                        htf_ema_prev = htf_ema
                        htf_ema = htf_alpha * htf_cur.close + (1.0 - htf_alpha) * htf_ema
                    htf_cur = Candle(
                        epoch=bucket, open=c.open, high=c.high, low=c.low, close=c.close, volume=c.volume, timeframe_sec=htf_sec
                    )
                else:
                    htf_cur.high = max(htf_cur.high, c.high)
                    htf_cur.low = min(htf_cur.low, c.low)
                    htf_cur.close = c.close
                    htf_cur.volume += c.volume
                bar_htf_state.append((htf_last_close, htf_ema, htf_ema_prev))
        else:
            for i, c in enumerate(ordered):
                bar_htf_state.append(
                    (c.close, baselines[i], baselines[i - 1] if i > 0 else baselines[i])
                )

        # Precompute optional volume-less price proxies for batch parity
        tz_twap = ZoneInfo(vwap_tz)
        twap_vals: list[float | None] = []
        twap_sum = 0.0
        twap_cnt = 0
        twap_day: tuple[int, int, int] | None = None
        ranges = [c.high - c.low for c in ordered]
        rng_prefix = [0.0] * (len(ranges) + 1)
        for idx_r, rv in enumerate(ranges):
            rng_prefix[idx_r + 1] = rng_prefix[idx_r] + rv
        for c in ordered:
            dt_l = datetime.fromtimestamp(c.epoch, tz=UTC).astimezone(tz_twap)
            dk = (dt_l.year, dt_l.month, dt_l.day)
            if dk != twap_day:
                twap_day = dk
                twap_sum = 0.0
                twap_cnt = 0
            twap_sum += (c.high + c.low + c.close) / 3.0
            twap_cnt += 1
            twap_vals.append(twap_sum / twap_cnt)

        last_sig_idx = -1000
        out: list[IndicatorSnapshot] = []
        for i, c in enumerate(ordered):
            step = trails[i]
            atr_val = atrs[i]
            base = baselines[i]
            hc, he, hep = bar_htf_state[i]
            if not preset.use_htf:
                htf_bull, htf_bear, htf_bias = True, True, "NEUTRAL"
            elif hc is not None and he is not None and hep is not None:
                htf_bull = hc > he and he >= hep
                htf_bear = hc < he and he <= hep
                htf_bias = "BULL" if (htf_bull and not htf_bear) else ("BEAR" if (htf_bear and not htf_bull) else "NEUTRAL")
            else:
                htf_bull, htf_bear, htf_bias = False, False, "NEUTRAL"

            vwap = vwaps[i]
            anchor_px = vwap if vwap is not None else (twap_vals[i] if preset.use_twap_proxy else None)
            vwap_bull = (not preset.use_vwap) or (anchor_px is None) or (c.close > anchor_px)
            vwap_bear = (not preset.use_vwap) or (anchor_px is None) or (c.close < anchor_px)
            rvol, has_vol = rvols[i]
            if not preset.use_rvol:
                vol_pass = True
            elif has_vol:
                vol_pass = rvol >= preset.min_rvol
            elif preset.use_range_rvol_proxy and i >= preset.vol_len - 1:
                avg_rng = (rng_prefix[i + 1] - rng_prefix[i + 1 - preset.vol_len]) / preset.vol_len
                vol_pass = (ranges[i] / avg_rng >= preset.min_range_ratio) if avg_rng > 0.0 else True
            else:
                vol_pass = True
            is_trending = (not preset.use_chop) or (chops[i] < preset.max_chop and er_vals[i] >= preset.min_er)
            in_session = sess.is_in_session(c.epoch)

            ready = step is not None and atr_val is not None and i >= 1
            flip_long_raw = flip_short_raw = pb_long_raw = pb_short_raw = False
            sig_dir: Direction | None = None
            sig_type: SignalType | None = None
            sig_reason = ""

            if ready and step is not None and atr_val is not None and atr_val > 0.0:
                allow_buy = preset.allowed_directions in ("BOTH", "BUY_ONLY")
                allow_sell = preset.allowed_directions in ("BOTH", "SELL_ONLY")
                long_gates = (
                    (htf_bull and vwap_bull and is_trending and in_session and vol_pass)
                    if preset.enforce_all_layers
                    else True
                ) and allow_buy
                short_gates = (
                    (htf_bear and vwap_bear and is_trending and in_session and vol_pass)
                    if preset.enforce_all_layers
                    else True
                ) and allow_sell
                flip_long_raw = preset.show_flips and step.trend_dir == 1 and step.prev_trend_dir == -1 and long_gates
                flip_short_raw = preset.show_flips and step.trend_dir == -1 and step.prev_trend_dir == 1 and short_gates
                pb_long_raw = (
                    preset.show_pullbacks
                    and step.trend_dir == 1
                    and step.prev_trend_dir == 1
                    and c.low <= base + preset.pb_touch_atr * atr_val
                    and c.low > step.final_lower
                    and c.close > base
                    and c.close > c.open
                    and long_gates
                    and not flip_long_raw
                )
                pb_short_raw = (
                    preset.show_pullbacks
                    and step.trend_dir == -1
                    and step.prev_trend_dir == -1
                    and c.high >= base - preset.pb_touch_atr * atr_val
                    and c.high < step.final_upper
                    and c.close < base
                    and c.close < c.open
                    and short_gates
                    and not flip_short_raw
                )
                if c.is_closed and (i - last_sig_idx) >= preset.signal_cooldown_bars:
                    if flip_long_raw:
                        sig_dir, sig_type, sig_reason = Direction.BUY, SignalType.FLIP, "Confirmed AMTS v6 regime flip LONG"
                        last_sig_idx = i
                    elif flip_short_raw:
                        sig_dir, sig_type, sig_reason = Direction.SELL, SignalType.FLIP, "Confirmed AMTS v6 regime flip SHORT"
                        last_sig_idx = i
                    elif pb_long_raw:
                        sig_dir, sig_type, sig_reason = Direction.BUY, SignalType.PB, "Confirmed AMTS v6 pullback continuation LONG"
                        last_sig_idx = i
                    elif pb_short_raw:
                        sig_dir, sig_type, sig_reason = Direction.SELL, SignalType.PB, "Confirmed AMTS v6 pullback continuation SHORT"
                        last_sig_idx = i

            out.append(
                IndicatorSnapshot(
                    epoch=c.epoch,
                    bar_index=i,
                    open=c.open,
                    high=c.high,
                    low=c.low,
                    close=c.close,
                    volume=c.volume,
                    baseline=base,
                    atr=atr_val if atr_val is not None else 0.0,
                    raw_upper=step.raw_upper if step else base,
                    raw_lower=step.raw_lower if step else base,
                    final_upper=step.final_upper if step else base,
                    final_lower=step.final_lower if step else base,
                    active_trail=step.active_trail if step else base,
                    trend_dir=step.trend_dir if step else 1,
                    prev_trend_dir=step.prev_trend_dir if step else 1,
                    er=er_vals[i],
                    chop=chops[i],
                    is_trending=is_trending,
                    in_session=in_session,
                    htf_close=hc,
                    htf_ema=he,
                    htf_ema_prev=hep,
                    htf_bias=htf_bias,
                    htf_bull=htf_bull,
                    htf_bear=htf_bear,
                    vwap=vwap,
                    vwap_bull=vwap_bull,
                    vwap_bear=vwap_bear,
                    rvol=rvol,
                    has_vol=has_vol,
                    vol_pass=vol_pass,
                    ref_stop_dist=(preset.stop_atr_mult * atr_val) if atr_val else 0.0,
                    ref_tgt_dist=(preset.stop_atr_mult * atr_val * preset.rr_target) if atr_val else 0.0,
                    signal_direction=sig_dir,
                    signal_type=sig_type,
                    signal_reason=sig_reason,
                    flip_long_raw=flip_long_raw,
                    flip_short_raw=flip_short_raw,
                    pb_long_raw=pb_long_raw,
                    pb_short_raw=pb_short_raw,
                    ready=ready,
                )
            )
        return out

"""Symbol-by-Symbol 5-Minute Squeeze Indicator Optimization & Entry-Timing Study Engine."""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import math
import time
import warnings
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from bot.analytics.performance import PerformanceMetrics, compute_performance_metrics
from bot.backtest.replay import HistoricalReplayEngine, load_candles_from_csv
from bot.config.settings import EngineSettings, SqueezeSettings, SymbolProfile, load_settings
from bot.core.enums import (
    ExitReason,
    ManagementAction,
    ManagementPolicy,
    SignalType,
    TradeDirection,
    TradeStage,
)
from bot.core.models import (
    Candle,
    ClosedTrade,
    MarketStateSnapshot,
    Position,
    SqueezeSnapshot,
    TradeSignal,
)
from bot.deriv.client import DerivAPIClient
from bot.deriv.discovery import discover_active_symbols
from bot.deriv.execution import PaperBroker
from bot.indicators.squeeze import SqueezeConfig, _linreg_weights, true_range
from bot.management.trade_manager import TradeManager
from bot.risk.risk_manager import RiskManager
from bot.strategy.market_state import MarketStateEngine
from bot.strategy.signals import SignalEngine

BASELINE_SQUEEZE = SqueezeSettings(
    bb_length=20,
    bb_mult=2.0,
    kc_length=20,
    kc_mult=1.5,
    use_true_range=True,
    lazybear_mult_parity=True,
    tr_handle_na=False,
)


@dataclass(frozen=True)
class PriceTransition:
    """Indicator-independent 5m structural trend transition (ZigZag pivot swing)."""

    start_idx: int
    end_idx: int
    direction: str  # "BUY" or "SELL"
    start_price: float
    end_price: float
    move_atr: float
    duration_bars: int


@dataclass
class GroundTruthTimingData:
    """Precomputed raw-price transition & forward excursion arrays for O(1) entry timing scoring."""

    transitions: list[PriceTransition]
    atr_ref: np.ndarray
    active_dir: np.ndarray  # 1 (BUY), -1 (SELL), 0 (none)
    active_start_idx: np.ndarray
    active_start_price: np.ndarray
    active_end_price: np.ndarray
    prior_elapsed_frac: np.ndarray
    prior_move_atr: np.ndarray
    remaining_move_atr: np.ndarray
    fwd_mfe_atr_buy: np.ndarray
    fwd_mae_atr_buy: np.ndarray
    imm3_mae_atr_buy: np.ndarray
    mae_before_mfe_buy: np.ndarray
    fwd_mfe_atr_sell: np.ndarray
    fwd_mae_atr_sell: np.ndarray
    imm3_mae_atr_sell: np.ndarray
    mae_before_mfe_sell: np.ndarray
    high_vol_mask: np.ndarray


@dataclass(frozen=True)
class UnmaskedSignalRecord:
    """Signal emitted when evaluating bar state without an active position mask."""

    bar_idx: int
    direction: TradeDirection
    entry_style: str  # SQUEEZE_FIRE | ZERO_LINE_FLIP | ZERO_LINE_BOUNCE
    confidence: float
    entry_price: float
    normalized_momentum: float
    squeeze_bars: int


@dataclass
class FastReplayOutput:
    """Output of evaluate_squeeze_config_fast over a specific bar range."""

    trades: list[ClosedTrade]
    trade_entry_bars: list[int]
    trade_entry_styles: list[str]
    unmasked_signals: list[UnmaskedSignalRecord]
    executed_signals: list[TradeSignal]
    ending_balance: float


class _PrecomputedSqueezeShim:
    """Drop-in indicator shim returning precomputed SqueezeSnapshots sequentially."""

    def __init__(self, snapshots: list[SqueezeSnapshot]) -> None:
        self._snapshots = snapshots
        self._idx = 0
        self.last: SqueezeSnapshot | None = None

    def reset(self) -> None:
        self._idx = 0
        self.last = None

    def update(self, high: float, low: float, close: float, source: float | None = None) -> SqueezeSnapshot:
        snap = self._snapshots[self._idx]
        self._idx += 1
        self.last = snap
        return snap


class _FastSignalEngine(SignalEngine):
    """SignalEngine subclass skipping SHA-256 ID generation during parameter search."""

    @staticmethod
    def _make_id(
        state: MarketStateSnapshot,
        sig_type: SignalType,
        direction: TradeDirection | None,
    ) -> str:
        return ""


@dataclass
class _PrecomputedCandleArrays:
    """Pure-OHLC rolling structure arrays precomputed once per symbol."""

    timestamps: list[datetime]
    day_keys: list[str]
    opens: list[float]
    highs: list[float]
    lows: list[float]
    closes: list[float]
    bar_ranges: list[float]
    safe_bar_ranges: list[float]
    swing_highs: list[float]
    swing_lows: list[float]
    recent_struct_lows: list[float]
    recent_struct_highs: list[float]
    prev2_max_high: list[float]
    prev2_min_low: list[float]
    prev3_min_low: list[float]
    prev3_max_high: list[float]


def _precompute_candle_arrays(candles: list[Candle]) -> _PrecomputedCandleArrays:
    n = len(candles)
    timestamps = [c.timestamp for c in candles]
    day_keys = [ts.strftime("%Y-%m-%d") for ts in timestamps]
    opens = [c.open for c in candles]
    highs = [c.high for c in candles]
    lows = [c.low for c in candles]
    closes = [c.close for c in candles]
    bar_ranges = [max(0.0, highs[i] - lows[i]) for i in range(n)]
    safe_bar_ranges = [max(r, 1e-9) for r in bar_ranges]

    swing_highs = [0.0] * n
    swing_lows = [0.0] * n
    recent_struct_lows = [0.0] * n
    recent_struct_highs = [0.0] * n
    prev2_max_high = [0.0] * n
    prev2_min_low = [0.0] * n
    prev3_min_low = [0.0] * n
    prev3_max_high = [0.0] * n

    for i in range(n):
        h_i = highs[i]
        l_i = lows[i]
        if i == 0:
            swing_highs[i] = h_i
            swing_lows[i] = l_i
            recent_struct_lows[i] = l_i
            recent_struct_highs[i] = h_i
        else:
            s20 = max(0, i - 20)
            s3 = max(0, i - 3)
            swing_highs[i] = max(highs[s20:i])
            swing_lows[i] = min(lows[s20:i])
            recent_struct_lows[i] = min(min(lows[s3:i]), l_i)
            recent_struct_highs[i] = max(max(highs[s3:i]), h_i)
            if i >= 2:
                prev2_max_high[i] = max(highs[i - 2], highs[i - 1])
                prev2_min_low[i] = min(lows[i - 2], lows[i - 1])
            if i >= 3:
                prev3_min_low[i] = min(lows[i - 3], lows[i - 2], lows[i - 1])
                prev3_max_high[i] = max(highs[i - 3], highs[i - 2], highs[i - 1])

    return _PrecomputedCandleArrays(
        timestamps=timestamps,
        day_keys=day_keys,
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        bar_ranges=bar_ranges,
        safe_bar_ranges=safe_bar_ranges,
        swing_highs=swing_highs,
        swing_lows=swing_lows,
        recent_struct_lows=recent_struct_lows,
        recent_struct_highs=recent_struct_highs,
        prev2_max_high=prev2_max_high,
        prev2_min_low=prev2_min_low,
        prev3_min_low=prev3_min_low,
        prev3_max_high=prev3_max_high,
    )


def _build_market_states_fast(
    symbol: str,
    timeframe_sec: int,
    ca: _PrecomputedCandleArrays,
    snapshots: list[SqueezeSnapshot],
    count: int,
) -> list[MarketStateSnapshot]:
    """Build exact MarketStateSnapshots using precomputed OHLC rolling structure arrays."""
    from collections import deque

    from bot.core.enums import MarketRegime, MomentumState, MomentumTransition, SqueezeState

    norm_hist: deque[float] = deque(maxlen=12)
    zc_hist: deque[int] = deque(maxlen=10)
    sqz_high = 0.0
    sqz_low = 0.0
    last_comp_high = 0.0
    last_comp_low = 0.0
    was_sqz_on = False
    prev_bcolor: str | None = None
    accel_run_bars = 0

    states: list[MarketStateSnapshot] = []
    timestamps = ca.timestamps
    opens = ca.opens
    highs = ca.highs
    lows = ca.lows
    closes = ca.closes
    bar_ranges = ca.bar_ranges
    safe_bar_ranges = ca.safe_bar_ranges
    swing_highs = ca.swing_highs
    swing_lows = ca.swing_lows
    recent_struct_lows = ca.recent_struct_lows
    recent_struct_highs = ca.recent_struct_highs
    p2_max_h = ca.prev2_max_high
    p2_min_l = ca.prev2_min_low
    p3_min_l = ca.prev3_min_low
    p3_max_h = ca.prev3_max_high

    for i in range(count):
        snap = snapshots[i]
        o_i = opens[i]
        h_i = highs[i]
        l_i = lows[i]
        c_i = closes[i]
        br = bar_ranges[i]
        sbr = safe_bar_ranges[i]

        if math.isnan(snap.upper_bb) or math.isnan(snap.upper_kc):
            sq_state = SqueezeState.WARMUP
        elif snap.sqz_on:
            sq_state = SqueezeState.SQUEEZE_ON
        elif snap.sqz_off:
            sq_state = SqueezeState.SQUEEZE_OFF
        else:
            sq_state = SqueezeState.NO_SQUEEZE

        if not snap.is_ready:
            mom_state = MomentumState.NEUTRAL
            transitions: tuple[MomentumTransition, ...] = (MomentumTransition.STEADY,)
        else:
            nm = snap.normalized_momentum
            if nm >= 0.65:
                mom_state = MomentumState.STRONG_BULLISH
            elif nm >= 0.15:
                mom_state = MomentumState.WEAK_BULLISH
            elif nm <= -0.65:
                mom_state = MomentumState.STRONG_BEARISH
            elif nm <= -0.15:
                mom_state = MomentumState.WEAK_BEARISH
            else:
                mom_state = MomentumState.NEUTRAL

            tr_list: list[MomentumTransition] = []
            val = snap.val
            prev = snap.prev_val
            norm_hist.append(nm)
            crossed = 0
            if prev is not None and not math.isnan(prev):
                if val > prev:
                    tr_list.append(MomentumTransition.INCREASING)
                elif val < prev:
                    tr_list.append(MomentumTransition.DECREASING)
                if val > 0.0 and prev <= 0.0:
                    tr_list.append(MomentumTransition.ZERO_CROSS_UP)
                    tr_list.append(MomentumTransition.MOMENTUM_REVERSAL)
                    crossed = 1
                elif val < 0.0 and prev >= 0.0:
                    tr_list.append(MomentumTransition.ZERO_CROSS_DOWN)
                    tr_list.append(MomentumTransition.MOMENTUM_REVERSAL)
                    crossed = 1
                if val > 0.0:
                    if val > prev:
                        tr_list.append(MomentumTransition.BULLISH_ACCELERATION)
                    elif val < prev:
                        tr_list.append(MomentumTransition.BULLISH_DECELERATION)
                elif val < 0.0:
                    if val < prev:
                        tr_list.append(MomentumTransition.BEARISH_ACCELERATION)
                    elif val > prev:
                        tr_list.append(MomentumTransition.BEARISH_DECELERATION)
            zc_hist.append(crossed)
            if len(norm_hist) >= 4:
                r4 = list(norm_hist)[-4:]
                if max(abs(x) for x in norm_hist) >= 0.65 and abs(r4[0]) > abs(r4[1]) > abs(r4[2]) > abs(r4[3]):
                    tr_list.append(MomentumTransition.MOMENTUM_EXHAUSTION)
            if not tr_list:
                tr_list.append(MomentumTransition.STEADY)
            transitions = tuple(dict.fromkeys(tr_list))

        vol_ratio = (
            br / snap.range_ma
            if (snap.is_ready and not math.isnan(snap.range_ma) and snap.range_ma > 1e-12)
            else 1.0
        )

        if not snap.is_ready or sq_state == SqueezeState.WARMUP:
            regime = MarketRegime.WARMUP
        elif vol_ratio >= 3.2 or (not math.isnan(snap.bb_kc_ratio) and snap.bb_kc_ratio >= 2.8):
            regime = MarketRegime.ABNORMAL_VOLATILITY
        elif sq_state == SqueezeState.SQUEEZE_ON:
            regime = MarketRegime.COMPRESSION
        elif MomentumTransition.MOMENTUM_EXHAUSTION in transitions:
            regime = MarketRegime.MOMENTUM_EXHAUSTION
        elif sq_state == SqueezeState.SQUEEZE_OFF and mom_state in (
            MomentumState.STRONG_BULLISH,
            MomentumState.STRONG_BEARISH,
        ):
            regime = MarketRegime.EXPANSION_TREND
        elif sq_state == SqueezeState.SQUEEZE_OFF and (
            MomentumTransition.BULLISH_ACCELERATION in transitions
            or MomentumTransition.BEARISH_ACCELERATION in transitions
        ):
            regime = MarketRegime.EXPANSION_TREND
        elif sum(zc_hist) >= 3 or mom_state == MomentumState.NEUTRAL or sq_state == SqueezeState.NO_SQUEEZE:
            regime = MarketRegime.CHOP
        else:
            regime = MarketRegime.EXPANSION_TREND

        if snap.sqz_on:
            if not was_sqz_on:
                sqz_high = h_i
                sqz_low = l_i
            else:
                if h_i > sqz_high:
                    sqz_high = h_i
                if l_i < sqz_low:
                    sqz_low = l_i
            last_comp_high = sqz_high
            last_comp_low = sqz_low
        was_sqz_on = snap.sqz_on

        sh = swing_highs[i]
        sl = swing_lows[i]
        comp_high = last_comp_high or sh
        comp_low = last_comp_low or sl

        if sq_state == SqueezeState.SQUEEZE_ON:
            eng_stage, sys_state = "STAGE_1_ENERGY_STORAGE", "SQUEEZE"
        elif snap.sqz_fired:
            eng_stage, sys_state = "STAGE_2_IGNITION", "RELEASE"
        elif snap.bcolor == "lime":
            eng_stage, sys_state = "STAGE_3_DIRECTIONAL_EXPANSION", "BULLISH_EXPANSION"
        elif snap.bcolor == "red":
            eng_stage, sys_state = "STAGE_3_DIRECTIONAL_EXPANSION", "BEARISH_EXPANSION"
        else:
            eng_stage, sys_state = "STAGE_4_EXHAUSTION", "EXHAUSTION"

        atr = (
            snap.range_ma
            if (not math.isnan(snap.range_ma) and snap.range_ma > 0)
            else max(br, c_i * 0.001, 1e-6)
        )
        ma_valid = not math.isnan(snap.ma) and snap.ma > 0
        struct_bull_conf = (c_i >= o_i or (c_i - l_i) >= 0.45 * sbr) and (not ma_valid or c_i >= snap.ma - 0.10 * atr)
        struct_bear_conf = (c_i <= o_i or (h_i - c_i) >= 0.45 * sbr) and (not ma_valid or c_i <= snap.ma + 0.10 * atr)
        ov_room = 5.0 if (i == 0 or c_i >= sh) else max(0.0, (sh - c_i) / atr)
        un_room = 5.0 if (i == 0 or c_i <= sl) else max(0.0, (c_i - sl) / atr)

        pp_bull = True if i < 2 else (h_i >= p2_max_h[i] or l_i >= p2_min_l[i])
        pp_bear = True if i < 2 else (l_i <= p2_min_l[i] or h_i <= p2_max_h[i])
        sb_bull = False if i < 3 else (c_i < p3_min_l[i] or (ma_valid and c_i < snap.ma - 0.15 * atr))
        sb_bear = False if i < 3 else (c_i > p3_max_h[i] or (ma_valid and c_i > snap.ma + 0.15 * atr))

        pb = prev_bcolor
        if snap.bcolor in ("lime", "red"):
            accel_run_bars = (accel_run_bars + 1) if (snap.bcolor == pb) else 1
        else:
            accel_run_bars = 0
        prev_bcolor = snap.bcolor

        states.append(
            MarketStateSnapshot(
                symbol=symbol,
                timeframe_sec=timeframe_sec,
                timestamp=timestamps[i],
                close=c_i,
                high=h_i,
                low=l_i,
                squeeze=snap,
                squeeze_state=sq_state,
                momentum_state=mom_state,
                transitions=transitions,
                regime=regime,
                volatility_ratio=vol_ratio,
                open=o_i,
                engine_stage=eng_stage,
                systematic_state=sys_state,
                swing_high=sh,
                swing_low=sl,
                compression_high=comp_high,
                compression_low=comp_low,
                recent_structure_low=recent_struct_lows[i],
                recent_structure_high=recent_struct_highs[i],
                structure_bullish_confirmed=struct_bull_conf,
                structure_bearish_confirmed=struct_bear_conf,
                overhead_room_atr=ov_room,
                underneath_room_atr=un_room,
                price_progressing_bull=pp_bull,
                price_progressing_bear=pp_bear,
                structure_broken_bull=sb_bull,
                structure_broken_bear=sb_bear,
                prev_bcolor=pb,
                accel_run_bars=accel_run_bars,
            )
        )
    return states


def squeeze_to_config(sq: SqueezeSettings) -> SqueezeConfig:
    bb_m = 2.0 if sq.lazybear_mult_parity else sq.bb_mult
    return SqueezeConfig(
        bb_length=sq.bb_length,
        bb_mult=bb_m,
        kc_length=sq.kc_length,
        kc_mult=sq.kc_mult,
        use_true_range=sq.use_true_range,
        lazybear_mult_parity=sq.lazybear_mult_parity,
        tr_handle_na=sq.tr_handle_na,
    )


def squeeze_label(sq: SqueezeSettings) -> str:
    bb_m = 2.0 if sq.lazybear_mult_parity else sq.bb_mult
    tr_s = "TR" if sq.use_true_range else "HL"
    lb_s = "LB" if sq.lazybear_mult_parity else "IND"
    return f"BB{sq.bb_length}({bb_m:.2f})/KC{sq.kc_length}({sq.kc_mult:.2f})/{tr_s}/{lb_s}"


def squeeze_key(sq: SqueezeSettings) -> tuple[Any, ...]:
    bb_m = 2.0 if sq.lazybear_mult_parity else round(sq.bb_mult, 4)
    kc_m = 1.5 if (sq.lazybear_mult_parity and sq.bb_length == sq.kc_length) else round(sq.kc_mult, 4)
    return (
        sq.bb_length,
        bb_m,
        sq.kc_length,
        kc_m,
        sq.use_true_range,
        sq.lazybear_mult_parity,
        sq.tr_handle_na,
    )


def candles_to_dataframe(candles: list[Candle]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "epoch": [c.epoch for c in candles],
            "open": [c.open for c in candles],
            "high": [c.high for c in candles],
            "low": [c.low for c in candles],
            "close": [c.close for c in candles],
        }
    )


def precompute_squeeze_snapshots(df: pd.DataFrame, sq_cfg: SqueezeConfig) -> list[SqueezeSnapshot]:
    """Build exact per-bar SqueezeSnapshot objects matching SqueezeMomentumIndicator.update()."""
    n = len(df)
    close_arr = df["close"].to_numpy(dtype=np.float64)
    high_arr = df["high"].to_numpy(dtype=np.float64)
    low_arr = df["low"].to_numpy(dtype=np.float64)

    bb_len = sq_cfg.bb_length
    kc_len = sq_cfg.kc_length
    bb_m_eff = sq_cfg.kc_mult if sq_cfg.lazybear_mult_parity else sq_cfg.bb_mult

    basis_arr = np.full(n, np.nan, dtype=np.float64)
    ubb_arr = np.full(n, np.nan, dtype=np.float64)
    lbb_arr = np.full(n, np.nan, dtype=np.float64)
    if n >= bb_len:
        bb_win = np.lib.stride_tricks.sliding_window_view(close_arr, window_shape=bb_len)
        b_mean = bb_win.mean(axis=1)
        b_std = bb_win.std(axis=1, ddof=0)
        b_dev = bb_m_eff * b_std
        basis_arr[bb_len - 1 :] = b_mean
        ubb_arr[bb_len - 1 :] = b_mean + b_dev
        lbb_arr[bb_len - 1 :] = b_mean - b_dev

    ma_arr = np.full(n, np.nan, dtype=np.float64)
    rma_arr = np.full(n, np.nan, dtype=np.float64)
    ukc_arr = np.full(n, np.nan, dtype=np.float64)
    lkc_arr = np.full(n, np.nan, dtype=np.float64)
    if sq_cfg.use_true_range:
        tr_arr = true_range(df["high"], df["low"], df["close"], handle_na=sq_cfg.tr_handle_na).to_numpy(dtype=np.float64)
    else:
        tr_arr = high_arr - low_arr

    if n >= kc_len:
        kc_win = np.lib.stride_tricks.sliding_window_view(close_arr, window_shape=kc_len)
        rng_win = np.lib.stride_tricks.sliding_window_view(tr_arr, window_shape=kc_len)
        kc_m = kc_win.mean(axis=1)
        r_m = rng_win.mean(axis=1)
        ma_arr[kc_len - 1 :] = kc_m
        rma_arr[kc_len - 1 :] = r_m
        ukc_arr[kc_len - 1 :] = kc_m + r_m * sq_cfg.kc_mult
        lkc_arr[kc_len - 1 :] = kc_m - r_m * sq_cfg.kc_mult

    bands_valid_arr = (~np.isnan(ubb_arr)) & (~np.isnan(lbb_arr)) & (~np.isnan(ukc_arr)) & (~np.isnan(lkc_arr))
    sqz_on_arr = ((lbb_arr > lkc_arr) & (ubb_arr < ukc_arr)) & bands_valid_arr
    sqz_off_arr = ((lbb_arr < lkc_arr) & (ubb_arr > ukc_arr)) & bands_valid_arr
    no_sqz_arr = (~sqz_on_arr) & (~sqz_off_arr) & bands_valid_arr

    # Exact delta & linreg matching SqueezeMomentumIndicator.update()
    val_arr = np.full(n, np.nan, dtype=np.float64)
    if n >= kc_len:
        h_win = np.lib.stride_tricks.sliding_window_view(high_arr, window_shape=kc_len)
        l_win = np.lib.stride_tricks.sliding_window_view(low_arr, window_shape=kc_len)
        kc_win = np.lib.stride_tricks.sliding_window_view(close_arr, window_shape=kc_len)
        donchian_mid = 0.5 * (h_win.max(axis=1) + l_win.min(axis=1))
        baseline = 0.5 * (donchian_mid + kc_win.mean(axis=1))
        deltas = np.full(n, np.nan, dtype=np.float64)
        deltas[kc_len - 1 :] = close_arr[kc_len - 1 :] - baseline
        w = _linreg_weights(kc_len, offset=0)
        d_win = np.lib.stride_tricks.sliding_window_view(deltas, window_shape=kc_len)
        val_arr[kc_len - 1 :] = d_win @ w

    prev_nz_arr = np.empty(n, dtype=np.float64)
    prev_nz_arr[0] = 0.0
    if n > 1:
        prev_nz_arr[1:] = np.where(np.isnan(val_arr[:-1]), 0.0, val_arr[:-1])
    valid_val = ~np.isnan(val_arr)
    pos_v = valid_val & (val_arr > 0.0)
    non_pos_v = valid_val & (val_arr <= 0.0)
    bcolor_arr = np.empty(n, dtype=object)
    bcolor_arr[:] = None
    bcolor_arr[pos_v & (val_arr > prev_nz_arr)] = "lime"
    bcolor_arr[pos_v & (val_arr <= prev_nz_arr)] = "green"
    bcolor_arr[non_pos_v & (val_arr < prev_nz_arr)] = "red"
    bcolor_arr[non_pos_v & (val_arr >= prev_nz_arr)] = "maroon"

    scolor_arr = np.empty(n, dtype=object)
    scolor_arr[:] = None
    scolor_arr[no_sqz_arr] = "blue"
    scolor_arr[sqz_on_arr] = "black"
    scolor_arr[sqz_off_arr] = "gray"

    snapshots: list[SqueezeSnapshot] = []
    prev_val: float | None = None
    prev_delta_val: float | None = None
    prev_sqz_on = False
    squeeze_bars = 0

    for i in range(n):
        sqz_on = bool(sqz_on_arr[i])
        sqz_off = bool(sqz_off_arr[i])
        no_sqz = bool(no_sqz_arr[i])
        ubb = float(ubb_arr[i])
        lbb = float(lbb_arr[i])
        ukc = float(ukc_arr[i])
        lkc = float(lkc_arr[i])
        bands_valid = not (math.isnan(ubb) or math.isnan(lbb) or math.isnan(ukc) or math.isnan(lkc))

        bb_kc_ratio = (ubb - lbb) / max(ukc - lkc, 1e-12) if bands_valid else math.nan

        if sqz_on:
            squeeze_bars += 1
        elif bands_valid and not sqz_off:
            squeeze_bars = 0

        sqz_fired = bool(prev_sqz_on and sqz_off)
        squeeze_bars_out = squeeze_bars
        if sqz_off:
            squeeze_bars = 0

        val = float(val_arr[i])
        rma = float(rma_arr[i])
        if math.isnan(val):
            bcolor = None
            delta_val = 0.0
            accel_val = 0.0
            normalized_momentum = 0.0
            momentum_strength = 0.0
            is_ready = False
        else:
            is_ready = True
            bcolor = bcolor_arr[i]
            delta_val = 0.0 if (prev_val is None or math.isnan(prev_val)) else (val - prev_val)
            prev_d = 0.0 if prev_delta_val is None else prev_delta_val
            accel_val = delta_val - prev_d
            scale = rma if (not math.isnan(rma) and rma > 1e-12) else max(abs(val), 1e-12)
            normalized_momentum = val / scale
            momentum_strength = min(1.0, abs(math.tanh(normalized_momentum / 1.5)))
            prev_delta_val = delta_val

        snap = SqueezeSnapshot(
            val=val,
            prev_val=prev_val,
            delta_val=delta_val,
            accel_val=accel_val,
            sqz_on=sqz_on,
            sqz_off=sqz_off,
            no_sqz=no_sqz,
            sqz_fired=sqz_fired,
            squeeze_bars=squeeze_bars_out,
            bcolor=bcolor,
            scolor=scolor_arr[i],
            basis=float(basis_arr[i]),
            upper_bb=ubb,
            lower_bb=lbb,
            ma=float(ma_arr[i]),
            range_ma=rma,
            upper_kc=ukc,
            lower_kc=lkc,
            bb_kc_ratio=bb_kc_ratio,
            normalized_momentum=normalized_momentum,
            momentum_strength=momentum_strength,
            is_ready=is_ready,
        )
        snapshots.append(snap)
        prev_val = val
        prev_sqz_on = sqz_on

    return snapshots


def evaluate_squeeze_config_fast(
    candles: list[Candle],
    df: pd.DataFrame,
    profile: SymbolProfile,
    base_settings: EngineSettings,
    squeeze_cfg: SqueezeSettings,
    *,
    eval_start_idx: int = 0,
    eval_end_idx: int | None = None,
    warmup_bars: int = 90,
    policy: ManagementPolicy = ManagementPolicy.DYNAMIC_MANAGEMENT,
    close_open_at_end: bool = True,
) -> FastReplayOutput:
    """Causal bar-by-bar replay matching HistoricalReplayEngine with precomputed SqueezeSnapshots."""
    n = len(candles)
    end_idx = n if eval_end_idx is None else min(n, eval_end_idx)
    run_start = max(0, eval_start_idx - warmup_bars) if eval_start_idx > 0 else 0

    sub_candles = candles[run_start:end_idx]
    sub_df = df.iloc[run_start:end_idx]
    sq_c = squeeze_to_config(squeeze_cfg)
    snapshots = precompute_squeeze_snapshots(sub_df, sq_c)

    ms_engine = MarketStateEngine(profile.symbol, profile.primary_timeframe, squeeze_config=sq_c)
    ms_engine.indicator = _PrecomputedSqueezeShim(snapshots)  # type: ignore[assignment]

    signal_engine = SignalEngine()
    unmasked_signal_engine = SignalEngine()
    risk_manager = RiskManager(base_settings.risk)
    trade_manager = TradeManager(base_settings.management)
    broker = PaperBroker()

    balance = base_settings.risk.account_balance
    daily_pnl = 0.0
    current_day: str | None = None
    consecutive_losses = 0
    open_positions: list[Position] = []
    closed_trades: list[ClosedTrade] = []
    trade_entry_bars: list[int] = []
    trade_entry_styles: list[str] = []
    executed_signals: list[TradeSignal] = []
    unmasked_signals: list[UnmaskedSignalRecord] = []
    pos_meta_entry: dict[str, tuple[int, str]] = {}
    trade_counter = 0
    latest_state: MarketStateSnapshot | None = None

    for local_i, candle in enumerate(sub_candles):
        global_i = run_start + local_i
        in_eval = global_i >= eval_start_idx

        day_key = candle.timestamp.strftime("%Y-%m-%d")
        if current_day != day_key:
            current_day = day_key
            daily_pnl = 0.0

        state = ms_engine.update(candle)
        latest_state = state

        # Unmasked signal check (always tracks bar_counter + recent_fired_bars causally)
        unmasked_sig = unmasked_signal_engine.evaluate(state, profile, active_position=None)
        if in_eval and unmasked_sig.signal_type in (SignalType.NEW_OPPORTUNITY, SignalType.CONTINUATION):
            if unmasked_sig.direction is not None:
                unmasked_signals.append(
                    UnmaskedSignalRecord(
                        bar_idx=global_i,
                        direction=unmasked_sig.direction,
                        entry_style=str(unmasked_sig.metadata.get("entry_style", "UNKNOWN")),
                        confidence=unmasked_sig.confidence,
                        entry_price=unmasked_sig.entry_price,
                        normalized_momentum=float(unmasked_sig.metadata.get("normalized_momentum", 0.0)),
                        squeeze_bars=state.squeeze.squeeze_bars,
                    )
                )

        if not in_eval:
            # Advance signal_engine state symmetrically during warmup
            signal_engine.evaluate(state, profile, active_position=None)
            continue

        # 1. Manage open positions
        for pos in list(open_positions):
            pos.update_mark(candle.close, candle.high, candle.low, candle.timestamp, is_new_bar=True)

            if trade_manager.stop_manager.check_stop_hit(pos, candle.high, candle.low):
                exit_px = broker.execute_exit(pos, profile, pos.current_stop)
                stop_reason = HistoricalReplayEngine._classify_stop_exit_reason(pos)
                closed = trade_manager.build_closed_trade(pos, exit_px, stop_reason, state)
                closed_trades.append(closed)
                eb, es = pos_meta_entry.pop(pos.trade_id, (-1, "UNKNOWN"))
                trade_entry_bars.append(eb)
                trade_entry_styles.append(es)
                open_positions.remove(pos)
                balance += closed.pnl
                daily_pnl += closed.pnl
                consecutive_losses = 0 if closed.pnl >= 0 else consecutive_losses + 1
                continue

            risk_state = risk_manager.evaluate_risk_state(balance, open_positions, daily_pnl, consecutive_losses)
            decision = trade_manager.evaluate(pos, state, symbol_cfg=profile, risk_level=risk_state.level.value)
            trade_manager.apply_decision(pos, decision)

            if decision.action in (ManagementAction.EXIT, ManagementAction.EMERGENCY_EXIT):
                exit_px = broker.execute_exit(pos, profile, candle.close)
                closed = trade_manager.build_closed_trade(
                    pos,
                    exit_px,
                    decision.exit_reason or ExitReason.MOMENTUM_DETERIORATION,
                    state,
                )
                closed_trades.append(closed)
                eb, es = pos_meta_entry.pop(pos.trade_id, (-1, "UNKNOWN"))
                trade_entry_bars.append(eb)
                trade_entry_styles.append(es)
                open_positions.remove(pos)
                balance += closed.pnl
                daily_pnl += closed.pnl
                consecutive_losses = 0 if closed.pnl >= 0 else consecutive_losses + 1

        # 2. Evaluate entry signal
        active_pos = open_positions[0] if open_positions else None
        sig = signal_engine.evaluate(state, profile, active_position=active_pos)
        if sig.signal_type != SignalType.NO_ACTION:
            executed_signals.append(sig)

        if active_pos is None and sig.signal_type in (SignalType.NEW_OPPORTUNITY, SignalType.CONTINUATION):
            risk_state = risk_manager.evaluate_risk_state(balance, open_positions, daily_pnl, consecutive_losses)
            approval = risk_manager.check_entry_allowed(sig, profile, open_positions, risk_state, state)
            if approval.allowed and sig.direction is not None:
                trade_counter += 1
                contract_id, fill_price = broker.execute_entry(sig, profile, approval.stake)
                tid = f"RPL-{trade_counter:05d}"
                pos = Position(
                    trade_id=tid,
                    idempotency_key=f"{profile.symbol}:{sig.timestamp.isoformat()}",
                    symbol=profile.symbol,
                    direction=sig.direction,
                    stage=TradeStage.ENTERED,
                    entry_price=fill_price,
                    current_price=fill_price,
                    initial_stop=sig.suggested_stop,
                    current_stop=sig.suggested_stop,
                    take_profit=None,
                    stake=approval.stake,
                    remaining_fraction=1.0,
                    multiplier=profile.multiplier,
                    initial_risk_amount=approval.risk_amount,
                    initial_risk_distance=max(abs(fill_price - sig.suggested_stop), sig.initial_risk_distance),
                    opened_at=sig.timestamp,
                    last_updated_at=sig.timestamp,
                    squeeze_state_at_entry=sig.squeeze_state.value,
                    momentum_state_at_entry=sig.momentum_state.value,
                    momentum_at_entry=state.squeeze.val,
                    contract_id=contract_id,
                    policy=policy,
                )
                open_positions.append(pos)
                pos_meta_entry[tid] = (global_i, str(sig.metadata.get("entry_style", "UNKNOWN")))

    if close_open_at_end and latest_state is not None:
        for pos in list(open_positions):
            exit_px = broker.execute_exit(pos, profile, pos.current_price)
            closed = trade_manager.build_closed_trade(pos, exit_px, ExitReason.END_OF_REPLAY, latest_state)
            closed_trades.append(closed)
            eb, es = pos_meta_entry.pop(pos.trade_id, (-1, "UNKNOWN"))
            trade_entry_bars.append(eb)
            trade_entry_styles.append(es)
            balance += closed.pnl

    return FastReplayOutput(
        trades=closed_trades,
        trade_entry_bars=trade_entry_bars,
        trade_entry_styles=trade_entry_styles,
        unmasked_signals=unmasked_signals,
        executed_signals=executed_signals,
        ending_balance=round(balance, 2),
    )


def build_ground_truth_transitions(
    df: pd.DataFrame,
    *,
    atr_window: int = 20,
    zigzag_mult: float = 2.5,
    horizon_bars: int = 12,
) -> GroundTruthTimingData:
    """Detect indicator-independent 5m trend transitions and forward excursion horizons."""
    high = df["high"].to_numpy(dtype=np.float64)
    low = df["low"].to_numpy(dtype=np.float64)
    close = df["close"].to_numpy(dtype=np.float64)
    n = len(df)

    tr_s = true_range(df["high"], df["low"], df["close"], handle_na=True)
    atr_s = tr_s.rolling(window=atr_window, min_periods=1).mean()
    atr_ref = np.maximum(atr_s.to_numpy(dtype=np.float64), np.maximum(close * 1e-5, 1e-9))

    # Volatility regime split using rolling 50-bar ATR ratio vs median
    atr_50 = tr_s.rolling(window=50, min_periods=10).mean().bfill().to_numpy(dtype=np.float64)
    med_atr_50 = float(np.nanmedian(atr_50)) if n > 0 else 1.0
    high_vol_mask = atr_50 >= med_atr_50

    # Causal-pivot confirmation ZigZag to label actual realized trend swings
    pivots: list[tuple[int, float, int]] = []  # (idx, price, type: 1=high, -1=low)
    if n >= 3:
        trend = 0
        ext_high = high[0]
        ext_high_idx = 0
        ext_low = low[0]
        ext_low_idx = 0

        for i in range(1, n):
            thresh = zigzag_mult * atr_ref[i]
            if trend == 0:
                if high[i] > ext_high:
                    ext_high = high[i]
                    ext_high_idx = i
                if low[i] < ext_low:
                    ext_low = low[i]
                    ext_low_idx = i
                if ext_high - low[i] >= thresh and ext_high_idx < i:
                    pivots.append((ext_high_idx, ext_high, 1))
                    trend = -1
                    ext_low = low[i]
                    ext_low_idx = i
                elif high[i] - ext_low >= thresh and ext_low_idx < i:
                    pivots.append((ext_low_idx, ext_low, -1))
                    trend = 1
                    ext_high = high[i]
                    ext_high_idx = i
            elif trend == 1:
                if high[i] >= ext_high:
                    ext_high = high[i]
                    ext_high_idx = i
                elif ext_high - low[i] >= thresh:
                    pivots.append((ext_high_idx, ext_high, 1))
                    trend = -1
                    ext_low = low[i]
                    ext_low_idx = i
            else:
                if low[i] <= ext_low:
                    ext_low = low[i]
                    ext_low_idx = i
                elif high[i] - ext_low >= thresh:
                    pivots.append((ext_low_idx, ext_low, -1))
                    trend = 1
                    ext_high = high[i]
                    ext_high_idx = i

        # Append final terminal extreme
        if pivots:
            last_idx, _, last_type = pivots[-1]
            if last_type == -1 and ext_high_idx > last_idx:
                pivots.append((ext_high_idx, ext_high, 1))
            elif last_type == 1 and ext_low_idx > last_idx:
                pivots.append((ext_low_idx, ext_low, -1))

    transitions: list[PriceTransition] = []
    active_dir = np.zeros(n, dtype=np.int8)
    active_start_idx = np.full(n, -1, dtype=np.int32)
    active_start_price = np.full(n, np.nan, dtype=np.float64)
    active_end_price = np.full(n, np.nan, dtype=np.float64)
    prior_elapsed_frac = np.full(n, 0.5, dtype=np.float64)
    prior_move_atr = np.zeros(n, dtype=np.float64)
    remaining_move_atr = np.zeros(n, dtype=np.float64)

    for k in range(len(pivots) - 1):
        i0, p0, t0 = pivots[k]
        i1, p1, t1 = pivots[k + 1]
        if i1 <= i0:
            continue
        if t0 == -1 and t1 == 1:
            direction = "BUY"
            d_int = 1
            move = p1 - p0
        elif t0 == 1 and t1 == -1:
            direction = "SELL"
            d_int = -1
            move = p0 - p1
        else:
            continue
        mid_atr = float(np.median(atr_ref[i0 : i1 + 1]))
        move_atr = move / max(mid_atr, 1e-9)
        if move_atr < 1.5:
            continue
        transitions.append(
            PriceTransition(
                start_idx=i0,
                end_idx=i1,
                direction=direction,
                start_price=float(p0),
                end_price=float(p1),
                move_atr=float(move_atr),
                duration_bars=i1 - i0,
            )
        )
        safe_move = max(move, 1e-9)
        for j in range(i0, min(i1 + 1, n)):
            active_dir[j] = d_int
            active_start_idx[j] = i0
            active_start_price[j] = p0
            active_end_price[j] = p1
            if d_int == 1:
                elapsed = (close[j] - p0) / safe_move
                prior_atr = (close[j] - p0) / atr_ref[j]
                rem_atr = (p1 - close[j]) / atr_ref[j]
            else:
                elapsed = (p0 - close[j]) / safe_move
                prior_atr = (p0 - close[j]) / atr_ref[j]
                rem_atr = (close[j] - p1) / atr_ref[j]
            prior_elapsed_frac[j] = float(np.clip(elapsed, 0.0, 1.2))
            prior_move_atr[j] = float(max(0.0, prior_atr))
            remaining_move_atr[j] = float(max(0.0, rem_atr))

    # Forward horizon excursion arrays (for bar t, looking at [t+1 .. t+H])
    fwd_mfe_buy = np.zeros(n, dtype=np.float64)
    fwd_mae_buy = np.zeros(n, dtype=np.float64)
    imm3_mae_buy = np.zeros(n, dtype=np.float64)
    mae_before_mfe_buy = np.zeros(n, dtype=bool)

    fwd_mfe_sell = np.zeros(n, dtype=np.float64)
    fwd_mae_sell = np.zeros(n, dtype=np.float64)
    imm3_mae_sell = np.zeros(n, dtype=np.float64)
    mae_before_mfe_sell = np.zeros(n, dtype=bool)

    for i in range(n - 1):
        end_h = min(n, i + 1 + horizon_bars)
        end_3 = min(n, i + 1 + 3)
        c0 = close[i]
        a0 = atr_ref[i]

        h_win = high[i + 1 : end_h]
        l_win = low[i + 1 : end_h]
        h_3 = high[i + 1 : end_3]
        l_3 = low[i + 1 : end_3]

        # BUY
        fav_b = np.maximum(0.0, (h_win - c0) / a0)
        adv_b = np.maximum(0.0, (c0 - l_win) / a0)
        fwd_mfe_buy[i] = float(fav_b.max()) if len(fav_b) else 0.0
        fwd_mae_buy[i] = float(adv_b.max()) if len(adv_b) else 0.0
        imm3_mae_buy[i] = float(max(0.0, (c0 - float(l_3.min())) / a0)) if len(l_3) else 0.0
        if len(fav_b) and len(adv_b):
            mae_idx = int(np.argmax(adv_b))
            mfe_idx = int(np.argmax(fav_b))
            mae_before_mfe_buy[i] = (mae_idx < mfe_idx) and (adv_b[mae_idx] >= 0.8)

        # SELL
        fav_s = np.maximum(0.0, (c0 - l_win) / a0)
        adv_s = np.maximum(0.0, (h_win - c0) / a0)
        fwd_mfe_sell[i] = float(fav_s.max()) if len(fav_s) else 0.0
        fwd_mae_sell[i] = float(adv_s.max()) if len(adv_s) else 0.0
        imm3_mae_sell[i] = float(max(0.0, (float(h_3.max()) - c0) / a0)) if len(h_3) else 0.0
        if len(fav_s) and len(adv_s):
            mae_idx_s = int(np.argmax(adv_s))
            mfe_idx_s = int(np.argmax(fav_s))
            mae_before_mfe_sell[i] = (mae_idx_s < mfe_idx_s) and (adv_s[mae_idx_s] >= 0.8)

    return GroundTruthTimingData(
        transitions=transitions,
        atr_ref=atr_ref,
        active_dir=active_dir,
        active_start_idx=active_start_idx,
        active_start_price=active_start_price,
        active_end_price=active_end_price,
        prior_elapsed_frac=prior_elapsed_frac,
        prior_move_atr=prior_move_atr,
        remaining_move_atr=remaining_move_atr,
        fwd_mfe_atr_buy=fwd_mfe_buy,
        fwd_mae_atr_buy=fwd_mae_buy,
        imm3_mae_atr_buy=imm3_mae_buy,
        mae_before_mfe_buy=mae_before_mfe_buy,
        fwd_mfe_atr_sell=fwd_mfe_sell,
        fwd_mae_atr_sell=fwd_mae_sell,
        imm3_mae_atr_sell=imm3_mae_sell,
        mae_before_mfe_sell=mae_before_mfe_sell,
        high_vol_mask=high_vol_mask,
    )


def measure_entry_timing(
    signals: list[UnmaskedSignalRecord],
    gt: GroundTruthTimingData,
    slice_start: int,
    slice_end: int,
) -> dict[str, Any]:
    """Measure direct entry timing buckets and ground-truth trend-shift detection delay."""
    n_sig = len(signals)
    buckets = {
        "too_early": 0,
        "slightly_early": 0,
        "well_timed": 0,
        "slightly_late": 0,
        "too_late": 0,
    }
    fwd_mfes: list[float] = []
    fwd_maes: list[float] = []
    elapsed_fracs: list[float] = []

    sig_by_dir_bar: dict[tuple[int, int], list[int]] = {1: [], -1: []}
    for s in signals:
        t = s.bar_idx
        if t < slice_start or t >= slice_end - 1:
            continue
        is_buy = s.direction == TradeDirection.BUY
        d_int = 1 if is_buy else -1
        sig_by_dir_bar[d_int].append(t)

        fwd_mfe = float(gt.fwd_mfe_atr_buy[t] if is_buy else gt.fwd_mfe_atr_sell[t])
        fwd_mae = float(gt.fwd_mae_atr_buy[t] if is_buy else gt.fwd_mae_atr_sell[t])
        imm3_mae = float(gt.imm3_mae_atr_buy[t] if is_buy else gt.imm3_mae_atr_sell[t])
        mae_first = bool(gt.mae_before_mfe_buy[t] if is_buy else gt.mae_before_mfe_sell[t])

        fwd_mfes.append(fwd_mfe)
        fwd_maes.append(fwd_mae)

        in_aligned_swing = gt.active_dir[t] == d_int
        elapsed_frac = float(gt.prior_elapsed_frac[t]) if in_aligned_swing else 0.50
        prior_atr = float(gt.prior_move_atr[t]) if in_aligned_swing else 0.0
        rem_atr = float(gt.remaining_move_atr[t]) if in_aligned_swing else fwd_mfe
        if in_aligned_swing:
            elapsed_fracs.append(elapsed_frac)

        # 5-bucket classification
        if imm3_mae >= 1.0 and (mae_first or fwd_mfe < 0.8):
            buckets["too_early"] += 1
        elif (in_aligned_swing and elapsed_frac > 0.65) or (
            in_aligned_swing and prior_atr >= 1.8 and rem_atr < 0.6 and fwd_mfe < 0.8
        ):
            buckets["too_late"] += 1
        elif (
            (not in_aligned_swing or elapsed_frac <= 0.40)
            and imm3_mae < 0.60
            and fwd_mfe >= 1.0
            and (fwd_mfe / max(fwd_mae, 0.15) >= 1.4)
        ):
            buckets["well_timed"] += 1
        elif imm3_mae >= 0.50 and fwd_mfe >= 1.0:
            buckets["slightly_early"] += 1
        else:
            buckets["slightly_late"] += 1

    denom = max(sum(buckets.values()), 1)
    pct = {f"{k}_pct": round(v / denom, 4) for k, v in buckets.items()}

    # Trend-shift detection delay on ground-truth transitions fully inside [slice_start, slice_end)
    slice_transitions = [
        tr for tr in gt.transitions if tr.start_idx >= slice_start and tr.end_idx < slice_end
    ]
    delays: list[int] = []
    missed_fracs: list[float] = []
    early_caught = 0
    matched = 0
    for tr in slice_transitions:
        d_int = 1 if tr.direction == "BUY" else -1
        bars_list = sig_by_dir_bar[d_int]
        hit = next((b for b in bars_list if tr.start_idx <= b <= tr.end_idx), None)
        if hit is not None:
            matched += 1
            delays.append(hit - tr.start_idx)
            ef = float(gt.prior_elapsed_frac[hit])
            missed_fracs.append(ef)
            if ef <= 0.50:
                early_caught += 1

    total_tr = len(slice_transitions)
    median_delay = float(np.median(delays)) if delays else float("nan")
    mean_delay = float(np.mean(delays)) if delays else float("nan")
    capture_rate = (early_caught / total_tr) if total_tr > 0 else 0.0
    match_rate = (matched / total_tr) if total_tr > 0 else 0.0
    mean_missed_frac = float(np.mean(missed_fracs)) if missed_fracs else 1.0

    avg_fwd_mfe = float(np.mean(fwd_mfes)) if fwd_mfes else 0.0
    avg_fwd_mae = float(np.mean(fwd_maes)) if fwd_maes else 0.0
    fwd_ratio = avg_fwd_mfe / max(avg_fwd_mae, 0.05)

    # Composite timing quality scalar in [0, 1.5]
    good_pct = pct["well_timed_pct"]
    bad_pct = pct["too_early_pct"] + pct["too_late_pct"]
    delay_penalty = (median_delay / 20.0) if not math.isnan(median_delay) else 0.6
    timing_score = (
        1.10 * good_pct
        + 0.35 * pct["slightly_early_pct"]
        - 0.90 * bad_pct
        + 0.55 * capture_rate
        + 0.25 * min(2.0, fwd_ratio) / 2.0
        - 0.35 * delay_penalty
    )

    return {
        "signal_count": n_sig,
        "scored_signals": sum(buckets.values()),
        "buckets": buckets,
        **pct,
        "good_timing_pct": round(good_pct, 4),
        "bad_timing_pct": round(bad_pct, 4),
        "avg_fwd_mfe_atr": round(avg_fwd_mfe, 4),
        "avg_fwd_mae_atr": round(avg_fwd_mae, 4),
        "fwd_mfe_mae_ratio": round(fwd_ratio, 4),
        "mean_prior_elapsed_frac": round(float(np.mean(elapsed_fracs)) if elapsed_fracs else 0.5, 4),
        "total_transitions": total_tr,
        "matched_transitions": matched,
        "match_rate": round(match_rate, 4),
        "transition_capture_rate": round(capture_rate, 4),
        "median_delay_bars": None if math.isnan(median_delay) else round(median_delay, 2),
        "mean_delay_bars": None if math.isnan(mean_delay) else round(mean_delay, 2),
        "mean_missed_move_frac": round(mean_missed_frac, 4),
        "timing_score": round(timing_score, 4),
    }


def compute_style_breakdown(
    replay_out: FastReplayOutput,
    gt: GroundTruthTimingData,
) -> dict[str, Any]:
    """Break down performance and timing by entry style."""
    styles = ("SQUEEZE_FIRE", "ZERO_LINE_FLIP", "ZERO_LINE_BOUNCE")
    out: dict[str, Any] = {}
    for st in styles:
        st_trades = [t for t, s in zip(replay_out.trades, replay_out.trade_entry_styles, strict=True) if s == st]
        st_sigs = [s for s in replay_out.unmasked_signals if s.entry_style == st]
        wins = sum(1 for t in st_trades if t.pnl > 1e-9)
        exp_r = float(np.mean([t.r_multiple for t in st_trades])) if st_trades else 0.0
        elapsed = [
            float(gt.prior_elapsed_frac[s.bar_idx])
            for s in st_sigs
            if gt.active_dir[s.bar_idx] == (1 if s.direction == TradeDirection.BUY else -1)
        ]
        out[st] = {
            "signals": len(st_sigs),
            "trades": len(st_trades),
            "win_rate": round(wins / len(st_trades), 4) if st_trades else 0.0,
            "expectancy_r": round(exp_r, 4),
            "mean_prior_elapsed_frac": round(float(np.mean(elapsed)), 4) if elapsed else None,
        }
    return out


def compute_regime_breakdown(
    replay_out: FastReplayOutput,
    gt: GroundTruthTimingData,
    starting_balance: float,
) -> dict[str, Any]:
    """Split trades into Low-Vol vs High-Vol regimes at entry bar."""
    low_trades: list[ClosedTrade] = []
    high_trades: list[ClosedTrade] = []
    for tr, bar_i in zip(replay_out.trades, replay_out.trade_entry_bars, strict=True):
        if 0 <= bar_i < len(gt.high_vol_mask) and gt.high_vol_mask[bar_i]:
            high_trades.append(tr)
        else:
            low_trades.append(tr)
    low_m = compute_performance_metrics(low_trades, starting_balance)
    high_m = compute_performance_metrics(high_trades, starting_balance)
    return {
        "low_vol": {
            "trades": low_m.total_trades,
            "win_rate": low_m.win_rate,
            "expectancy_r": low_m.expectancy_r,
            "profit_factor": low_m.profit_factor,
        },
        "high_vol": {
            "trades": high_m.total_trades,
            "win_rate": high_m.win_rate,
            "expectancy_r": high_m.expectancy_r,
            "profit_factor": high_m.profit_factor,
        },
    }


def summarize_eval_slice(
    replay_out: FastReplayOutput,
    gt: GroundTruthTimingData,
    slice_start: int,
    slice_end: int,
    starting_balance: float,
) -> dict[str, Any]:
    perf: PerformanceMetrics = compute_performance_metrics(replay_out.trades, starting_balance)
    timing = measure_entry_timing(replay_out.unmasked_signals, gt, slice_start, slice_end)
    styles = compute_style_breakdown(replay_out, gt)
    regimes = compute_regime_breakdown(replay_out, gt, starting_balance)
    return {
        "performance": perf.to_dict(),
        "timing": timing,
        "styles": styles,
        "regimes": regimes,
        "ending_balance": replay_out.ending_balance,
    }


def build_stage1_grid() -> list[SqueezeSettings]:
    """Generate ~96 distinct, algebraically non-redundant SqueezeSettings candidates."""
    candidates: list[SqueezeSettings] = [BASELINE_SQUEEZE]
    seen: set[tuple[Any, ...]] = {squeeze_key(BASELINE_SQUEEZE)}

    def _add(sq: SqueezeSettings) -> None:
        k = squeeze_key(sq)
        if k not in seen:
            seen.add(k)
            candidates.append(sq)

    # 1. Coupled responsiveness sweep (LB parity, bb == kc)
    for length in (8, 10, 12, 14, 16, 18, 20, 22, 24, 28, 32):
        for tr in (True, False):
            _add(
                SqueezeSettings(
                    bb_length=length,
                    bb_mult=2.0,
                    kc_length=length,
                    kc_mult=1.5,
                    use_true_range=tr,
                    lazybear_mult_parity=True,
                    tr_handle_na=False,
                )
            )

    # 2. Decoupled BB/KC timing pairs (LB parity)
    decoupled_pairs = [
        (10, 14), (10, 16), (12, 16), (12, 18), (12, 20), (14, 20), (14, 24),
        (16, 20), (16, 24), (18, 24), (20, 28), (16, 12), (20, 12), (20, 14),
        (20, 16), (24, 16), (24, 18), (24, 20), (28, 20), (14, 10),
    ]
    for bb_l, kc_l in decoupled_pairs:
        _add(
            SqueezeSettings(
                bb_length=bb_l,
                bb_mult=2.0,
                kc_length=kc_l,
                kc_mult=1.5,
                use_true_range=True,
                lazybear_mult_parity=True,
                tr_handle_na=False,
            )
        )
    for bb_l, kc_l in [(12, 16), (12, 20), (14, 20), (16, 24), (20, 14), (24, 18), (16, 12), (10, 14), (18, 24), (24, 20)]:
        _add(
            SqueezeSettings(
                bb_length=bb_l,
                bb_mult=2.0,
                kc_length=kc_l,
                kc_mult=1.5,
                use_true_range=False,
                lazybear_mult_parity=True,
                tr_handle_na=False,
            )
        )

    # 3. Independent BB/KC multiplier sensitivity sweep (lazybear_mult_parity=False)
    for length in (10, 12, 14, 16, 18, 20, 24, 28):
        for bb_m, kc_m in ((2.0, 1.5), (1.8, 1.5), (2.0, 1.75), (2.0, 1.25)):
            _add(
                SqueezeSettings(
                    bb_length=length,
                    bb_mult=bb_m,
                    kc_length=length,
                    kc_mult=kc_m,
                    use_true_range=True,
                    lazybear_mult_parity=False,
                    tr_handle_na=False,
                )
            )
    for length in (12, 16, 20, 24):
        for bb_m, kc_m in ((2.0, 1.5), (2.0, 1.25)):
            _add(
                SqueezeSettings(
                    bb_length=length,
                    bb_mult=bb_m,
                    kc_length=length,
                    kc_mult=kc_m,
                    use_true_range=False,
                    lazybear_mult_parity=False,
                    tr_handle_na=False,
                )
            )
        _add(
            SqueezeSettings(
                bb_length=length,
                bb_mult=1.5,
                kc_length=length,
                kc_mult=1.75,
                use_true_range=True,
                lazybear_mult_parity=False,
                tr_handle_na=False,
            )
        )

    return candidates


def build_stage2_neighbors(
    centers: list[SqueezeSettings],
    existing_keys: set[tuple[Any, ...]],
) -> list[SqueezeSettings]:
    """Generate +-2 neighborhood refinement configs around top IS centers."""
    neighbors: list[SqueezeSettings] = []
    seen = set(existing_keys)
    for c in centers:
        for d_bb in (-2, 0, 2):
            for d_kc in (-2, 0, 2):
                if d_bb == 0 and d_kc == 0:
                    continue
                n_bb = max(8, min(32, c.bb_length + d_bb))
                n_kc = max(8, min(32, c.kc_length + d_kc))
                if c.bb_length == c.kc_length and abs(d_bb) != abs(d_kc):
                    # Also include symmetric +-2 steps
                    pass
                cand = SqueezeSettings(
                    bb_length=n_bb,
                    bb_mult=2.0 if c.lazybear_mult_parity else c.bb_mult,
                    kc_length=n_kc,
                    kc_mult=c.kc_mult,
                    use_true_range=c.use_true_range,
                    lazybear_mult_parity=c.lazybear_mult_parity,
                    tr_handle_na=False,
                )
                k = squeeze_key(cand)
                if k not in seen:
                    seen.add(k)
                    neighbors.append(cand)
    return neighbors


def _capped_pf(pf: float) -> float:
    return min(float(pf), 4.0)


def _score_candidate_vs_baseline(
    cand_is: dict[str, Any],
    base_is: dict[str, Any],
    cand_folds: list[dict[str, Any]],
    base_folds: list[dict[str, Any]],
) -> tuple[float, bool, str]:
    """Compute anti-overfitting composite IS score (35% timing, 35% strategy, 20% WF/regime, 10% freq)."""
    c_perf = cand_is["performance"]
    b_perf = base_is["performance"]
    c_tim = cand_is["timing"]
    b_tim = base_is["timing"]

    base_sigs = max(b_tim["signal_count"], 1)
    base_trades = max(b_perf["total_trades"], 1)
    sig_ratio = c_tim["signal_count"] / base_sigs
    tr_ratio = c_perf["total_trades"] / base_trades

    # Hard frequency preservation filter
    if b_tim["signal_count"] >= 15 and sig_ratio < 0.80:
        return -999.0, False, f"signal_freq_drop({sig_ratio:.2f})"
    if b_perf["total_trades"] >= 10 and tr_ratio < 0.75:
        return -999.0, False, f"trade_freq_drop({tr_ratio:.2f})"

    # 1. Timing delta (35%)
    d_well = (c_tim["well_timed_pct"] - b_tim["well_timed_pct"]) * 2.5
    d_bad = -(c_tim["bad_timing_pct"] - b_tim["bad_timing_pct"]) * 2.2
    c_del = c_tim["median_delay_bars"] if c_tim["median_delay_bars"] is not None else 12.0
    b_del = b_tim["median_delay_bars"] if b_tim["median_delay_bars"] is not None else 12.0
    d_delay = -(c_del - b_del) / 8.0
    d_cap = (c_tim["transition_capture_rate"] - b_tim["transition_capture_rate"]) * 1.5
    d_ratio = (min(3.0, c_tim["fwd_mfe_mae_ratio"]) - min(3.0, b_tim["fwd_mfe_mae_ratio"])) * 0.45
    timing_comp = 0.30 * d_well + 0.25 * d_bad + 0.20 * d_delay + 0.15 * d_cap + 0.10 * d_ratio

    # 2. Strategy quality delta (35%)
    d_exp = max(-0.6, min(0.6, c_perf["expectancy_r"] - b_perf["expectancy_r"])) * 2.0
    d_pf = (_capped_pf(c_perf["profit_factor"]) - _capped_pf(b_perf["profit_factor"])) * 0.55
    d_dd = -(c_perf["max_drawdown_r"] - b_perf["max_drawdown_r"]) * 0.08
    d_wr = (c_perf["win_rate"] - b_perf["win_rate"]) * 1.5
    strat_comp = 0.40 * d_exp + 0.25 * d_pf + 0.20 * d_dd + 0.15 * d_wr

    # 3. Walk-forward + Regime robustness (20%)
    wf_wins = 0
    wf_deltas: list[float] = []
    for cf, bf in zip(cand_folds, base_folds, strict=True):
        f_exp_d = cf["performance"]["expectancy_r"] - bf["performance"]["expectancy_r"]
        f_tim_d = cf["timing"]["timing_score"] - bf["timing"]["timing_score"]
        comb = 0.55 * f_exp_d + 0.45 * f_tim_d
        wf_deltas.append(comb)
        if comb > -0.01:
            wf_wins += 1
    wf_win_frac = wf_wins / max(len(cand_folds), 1)
    worst_fold_exp = min((cf["performance"]["expectancy_r"] for cf in cand_folds), default=0.0)
    worst_base_exp = min((bf["performance"]["expectancy_r"] for bf in base_folds), default=0.0)

    c_reg = cand_is["regimes"]
    b_reg = base_is["regimes"]
    low_d = c_reg["low_vol"]["expectancy_r"] - b_reg["low_vol"]["expectancy_r"]
    high_d = c_reg["high_vol"]["expectancy_r"] - b_reg["high_vol"]["expectancy_r"]
    regime_consistency = 0.5 * max(-0.4, min(0.4, low_d)) + 0.5 * max(-0.4, min(0.4, high_d))
    robust_comp = (
        0.50 * (wf_win_frac - 0.5)
        + 0.25 * (max(-0.5, min(0.5, worst_fold_exp - worst_base_exp)))
        + 0.25 * regime_consistency
    )

    # 4. Signal frequency balance (10%)
    if 0.88 <= sig_ratio <= 1.35:
        freq_comp = 0.15
    elif sig_ratio > 1.65:
        freq_comp = -0.35 * (sig_ratio - 1.65)
    elif sig_ratio > 1.35:
        freq_comp = 0.05 - 0.15 * (sig_ratio - 1.35)
    else:
        freq_comp = -0.25 * (0.88 - sig_ratio)

    total = 0.35 * timing_comp + 0.35 * strat_comp + 0.20 * robust_comp + 0.10 * freq_comp
    return round(float(total), 5), True, "ok"


def _bootstrap_ci_diff(
    cand_vals: np.ndarray,
    base_vals: np.ndarray,
    *,
    n_boot: int = 1000,
    seed: int = 42,
) -> dict[str, float]:
    if len(cand_vals) == 0 or len(base_vals) == 0:
        return {"mean_diff": 0.0, "ci_low": 0.0, "ci_high": 0.0, "p_positive": 0.5}
    rng = np.random.default_rng(seed)
    diffs = np.empty(n_boot, dtype=np.float64)
    nc = len(cand_vals)
    nb = len(base_vals)
    for b in range(n_boot):
        c_s = cand_vals[rng.integers(0, nc, size=nc)]
        b_s = base_vals[rng.integers(0, nb, size=nb)]
        diffs[b] = float(c_s.mean() - b_s.mean())
    return {
        "mean_diff": round(float(cand_vals.mean() - base_vals.mean()), 4),
        "ci_low": round(float(np.percentile(diffs, 2.5)), 4),
        "ci_high": round(float(np.percentile(diffs, 97.5)), 4),
        "p_positive": round(float((diffs > 0.0).mean()), 4),
    }


def _signal_quality_array(signals: list[UnmaskedSignalRecord], gt: GroundTruthTimingData, slice_end: int) -> np.ndarray:
    vals: list[float] = []
    for s in signals:
        t = s.bar_idx
        if t >= slice_end - 1:
            continue
        is_buy = s.direction == TradeDirection.BUY
        d_int = 1 if is_buy else -1
        fwd_mfe = float(gt.fwd_mfe_atr_buy[t] if is_buy else gt.fwd_mfe_atr_sell[t])
        fwd_mae = float(gt.fwd_mae_atr_buy[t] if is_buy else gt.fwd_mae_atr_sell[t])
        imm3_mae = float(gt.imm3_mae_atr_buy[t] if is_buy else gt.imm3_mae_atr_sell[t])
        mae_first = bool(gt.mae_before_mfe_buy[t] if is_buy else gt.mae_before_mfe_sell[t])
        in_aligned = gt.active_dir[t] == d_int
        ef = float(gt.prior_elapsed_frac[t]) if in_aligned else 0.50
        if imm3_mae >= 1.0 and (mae_first or fwd_mfe < 0.8):
            vals.append(-1.0)
        elif in_aligned and ef > 0.65:
            vals.append(-0.8)
        elif (not in_aligned or ef <= 0.40) and imm3_mae < 0.60 and fwd_mfe >= 1.0 and (fwd_mfe / max(fwd_mae, 0.15) >= 1.4):
            vals.append(1.0)
        elif imm3_mae >= 0.50 and fwd_mfe >= 1.0:
            vals.append(0.35)
        else:
            vals.append(0.10)
    return np.array(vals, dtype=np.float64)


def compute_microstructure_stats(candles: list[Candle], df: pd.DataFrame) -> dict[str, Any]:
    """Compute symbol 5m microstructure statistics for behavioral profiling & data audit."""
    n = len(df)
    if n < 50:
        return {"bars": n}
    o = df["open"].to_numpy(dtype=np.float64)
    h = df["high"].to_numpy(dtype=np.float64)
    lo = df["low"].to_numpy(dtype=np.float64)
    c = df["close"].to_numpy(dtype=np.float64)
    ep = df["epoch"].to_numpy(dtype=np.int64)

    epochs_diff = np.diff(ep)
    gaps = int((epochs_diff > 300).sum())
    span_days = (ep[-1] - ep[0]) / 86400.0

    rets = np.diff(np.log(np.maximum(c, 1e-12)))
    ret_std = float(np.std(rets))
    ret_kurt = float(pd.Series(rets).kurtosis()) if len(rets) > 10 else 0.0
    lag1_ac = float(pd.Series(rets).autocorr(lag=1)) if len(rets) > 10 else 0.0
    if math.isnan(lag1_ac):
        lag1_ac = 0.0
    if math.isnan(ret_kurt):
        ret_kurt = 0.0

    raw_hl = np.maximum(h - lo, 0.0)
    hl = np.maximum(raw_hl, 1e-12)
    bar_range_pct = raw_hl / np.maximum(c, 1e-12)
    body = np.abs(c - o)
    wick = np.maximum(0.0, raw_hl - body)
    wick_body_ratio = float(np.median(wick / np.maximum(body, hl * 0.05)))

    tr = true_range(df["high"], df["low"], df["close"], handle_na=True).to_numpy(dtype=np.float64)
    atr20 = pd.Series(tr).rolling(20, min_periods=5).mean().bfill().to_numpy(dtype=np.float64)
    spike_rate = float((raw_hl > 3.0 * np.maximum(atr20, 1e-12)).mean())
    gap_tr_ratio = float(np.nansum(tr) / max(float(np.sum(raw_hl)), 1e-12))

    return {
        "bars": n,
        "start_utc": datetime.fromtimestamp(int(ep[0]), tz=UTC).isoformat(),
        "end_utc": datetime.fromtimestamp(int(ep[-1]), tz=UTC).isoformat(),
        "span_days": round(float(span_days), 2),
        "epoch_gaps": gaps,
        "median_bar_range_bps": round(float(np.median(bar_range_pct) * 10000.0), 2),
        "iqr_bar_range_bps": round(float((np.percentile(bar_range_pct, 75) - np.percentile(bar_range_pct, 25)) * 10000.0), 2),
        "return_vol_bps": round(ret_std * 10000.0, 2),
        "return_kurtosis": round(ret_kurt, 2),
        "lag1_autocorr": round(lag1_ac, 4),
        "spike_rate": round(spike_rate, 4),
        "median_wick_body_ratio": round(wick_body_ratio, 3),
        "tr_to_hl_ratio": round(gap_tr_ratio, 4),
    }


def _replay_from_precomputed_states(
    candles: list[Candle],
    states: list[MarketStateSnapshot],
    unmasked_signals_all: list[UnmaskedSignalRecord],
    unmasked_trade_sigs: dict[int, TradeSignal],
    day_keys: list[str],
    profile: SymbolProfile,
    base_settings: EngineSettings,
    *,
    eval_start_idx: int,
    eval_end_idx: int,
    policy: ManagementPolicy = ManagementPolicy.DYNAMIC_MANAGEMENT,
    close_open_at_end: bool = True,
) -> FastReplayOutput:
    """Replay trades over [eval_start_idx, eval_end_idx) using precomputed MarketStateSnapshots."""
    signal_engine = _FastSignalEngine() if profile.cooldown_bars > 0 else None
    risk_manager = RiskManager(base_settings.risk)
    trade_manager = TradeManager(base_settings.management)
    broker = PaperBroker()

    balance = base_settings.risk.account_balance
    daily_pnl = 0.0
    current_day: str | None = None
    consecutive_losses = 0
    open_positions: list[Position] = []
    closed_trades: list[ClosedTrade] = []
    trade_entry_bars: list[int] = []
    trade_entry_styles: list[str] = []
    executed_signals: list[TradeSignal] = []
    pos_meta_entry: dict[str, tuple[int, str]] = {}
    trade_counter = 0
    latest_state: MarketStateSnapshot | None = None

    warmup_prefix = max(0, eval_start_idx - 10) if signal_engine is not None else eval_start_idx
    for global_i in range(warmup_prefix, eval_end_idx):
        candle = candles[global_i]
        state = states[global_i]
        latest_state = state

        if global_i < eval_start_idx:
            if signal_engine is not None:
                signal_engine.evaluate(state, profile, active_position=None)
            continue

        day_key = day_keys[global_i]
        if current_day != day_key:
            current_day = day_key
            daily_pnl = 0.0

        # 1. Manage open positions
        for pos in list(open_positions):
            pos.update_mark(candle.close, candle.high, candle.low, candle.timestamp, is_new_bar=True)

            if trade_manager.stop_manager.check_stop_hit(pos, candle.high, candle.low):
                exit_px = broker.execute_exit(pos, profile, pos.current_stop)
                stop_reason = HistoricalReplayEngine._classify_stop_exit_reason(pos)
                closed = trade_manager.build_closed_trade(pos, exit_px, stop_reason, state)
                closed_trades.append(closed)
                eb, es = pos_meta_entry.pop(pos.trade_id, (-1, "UNKNOWN"))
                trade_entry_bars.append(eb)
                trade_entry_styles.append(es)
                open_positions.remove(pos)
                balance += closed.pnl
                daily_pnl += closed.pnl
                consecutive_losses = 0 if closed.pnl >= 0 else consecutive_losses + 1
                continue

            risk_state = risk_manager.evaluate_risk_state(balance, open_positions, daily_pnl, consecutive_losses)
            decision = trade_manager.evaluate(pos, state, symbol_cfg=profile, risk_level=risk_state.level.value)
            trade_manager.apply_decision(pos, decision)

            if decision.action in (ManagementAction.EXIT, ManagementAction.EMERGENCY_EXIT):
                exit_px = broker.execute_exit(pos, profile, candle.close)
                closed = trade_manager.build_closed_trade(
                    pos,
                    exit_px,
                    decision.exit_reason or ExitReason.MOMENTUM_DETERIORATION,
                    state,
                )
                closed_trades.append(closed)
                eb, es = pos_meta_entry.pop(pos.trade_id, (-1, "UNKNOWN"))
                trade_entry_bars.append(eb)
                trade_entry_styles.append(es)
                open_positions.remove(pos)
                balance += closed.pnl
                daily_pnl += closed.pnl
                consecutive_losses = 0 if closed.pnl >= 0 else consecutive_losses + 1

        # 2. Evaluate entry signal
        active_pos = open_positions[0] if open_positions else None
        if signal_engine is not None:
            sig: TradeSignal | None = signal_engine.evaluate(state, profile, active_position=active_pos)
            if sig.signal_type != SignalType.NO_ACTION:
                executed_signals.append(sig)
        else:
            sig = unmasked_trade_sigs.get(global_i) if active_pos is None else None
            if sig is not None:
                executed_signals.append(sig)

        if active_pos is None and sig is not None and sig.signal_type in (SignalType.NEW_OPPORTUNITY, SignalType.CONTINUATION):
            risk_state = risk_manager.evaluate_risk_state(balance, open_positions, daily_pnl, consecutive_losses)
            approval = risk_manager.check_entry_allowed(sig, profile, open_positions, risk_state, state)
            if approval.allowed and sig.direction is not None:
                trade_counter += 1
                contract_id, fill_price = broker.execute_entry(sig, profile, approval.stake)
                tid = f"RPL-{trade_counter:05d}"
                pos = Position(
                    trade_id=tid,
                    idempotency_key=f"{profile.symbol}:{sig.timestamp.isoformat()}",
                    symbol=profile.symbol,
                    direction=sig.direction,
                    stage=TradeStage.ENTERED,
                    entry_price=fill_price,
                    current_price=fill_price,
                    initial_stop=sig.suggested_stop,
                    current_stop=sig.suggested_stop,
                    take_profit=None,
                    stake=approval.stake,
                    remaining_fraction=1.0,
                    multiplier=profile.multiplier,
                    initial_risk_amount=approval.risk_amount,
                    initial_risk_distance=max(abs(fill_price - sig.suggested_stop), sig.initial_risk_distance),
                    opened_at=sig.timestamp,
                    last_updated_at=sig.timestamp,
                    squeeze_state_at_entry=sig.squeeze_state.value,
                    momentum_state_at_entry=sig.momentum_state.value,
                    momentum_at_entry=state.squeeze.val,
                    contract_id=contract_id,
                    policy=policy,
                )
                open_positions.append(pos)
                pos_meta_entry[tid] = (global_i, str(sig.metadata.get("entry_style", "UNKNOWN")))

    if close_open_at_end and latest_state is not None:
        for pos in list(open_positions):
            exit_px = broker.execute_exit(pos, profile, pos.current_price)
            closed = trade_manager.build_closed_trade(pos, exit_px, ExitReason.END_OF_REPLAY, latest_state)
            closed_trades.append(closed)
            eb, es = pos_meta_entry.pop(pos.trade_id, (-1, "UNKNOWN"))
            trade_entry_bars.append(eb)
            trade_entry_styles.append(es)
            balance += closed.pnl

    unmasked_slice = [s for s in unmasked_signals_all if eval_start_idx <= s.bar_idx < eval_end_idx]
    return FastReplayOutput(
        trades=closed_trades,
        trade_entry_bars=trade_entry_bars,
        trade_entry_styles=trade_entry_styles,
        unmasked_signals=unmasked_slice,
        executed_signals=executed_signals,
        ending_balance=round(balance, 2),
    )


def _evaluate_candidate_is_wf(
    candles: list[Candle],
    df: pd.DataFrame,
    ca: _PrecomputedCandleArrays,
    profile: SymbolProfile,
    base_settings: EngineSettings,
    gt: GroundTruthTimingData,
    sq: SqueezeSettings,
    is_end: int,
    wf_slices: list[tuple[int, int]],
) -> dict[str, Any]:
    starting_bal = base_settings.risk.account_balance
    sub_df = df.iloc[:is_end]
    sq_c = squeeze_to_config(sq)
    snapshots = precompute_squeeze_snapshots(sub_df, sq_c)
    states = _build_market_states_fast(profile.symbol, profile.primary_timeframe, ca, snapshots, is_end)

    unmasked_engine = _FastSignalEngine()
    unmasked_all: list[UnmaskedSignalRecord] = []
    unmasked_trade_sigs: dict[int, TradeSignal] = {}
    for i in range(is_end):
        st = states[i]
        usig = unmasked_engine.evaluate(st, profile, active_position=None)
        if usig.signal_type in (SignalType.NEW_OPPORTUNITY, SignalType.CONTINUATION) and usig.direction is not None:
            unmasked_trade_sigs[i] = usig
            unmasked_all.append(
                UnmaskedSignalRecord(
                    bar_idx=i,
                    direction=usig.direction,
                    entry_style=str(usig.metadata.get("entry_style", "UNKNOWN")),
                    confidence=usig.confidence,
                    entry_price=usig.entry_price,
                    normalized_momentum=float(usig.metadata.get("normalized_momentum", 0.0)),
                    squeeze_bars=st.squeeze.squeeze_bars,
                )
            )

    is_out = _replay_from_precomputed_states(
        candles,
        states,
        unmasked_all,
        unmasked_trade_sigs,
        ca.day_keys,
        profile,
        base_settings,
        eval_start_idx=0,
        eval_end_idx=is_end,
    )
    is_summary = summarize_eval_slice(is_out, gt, 0, is_end, starting_bal)

    # Slice WF folds directly from continuous IS replay by entry bar & signal bar
    fold_summaries: list[dict[str, Any]] = []
    for f_start, f_end in wf_slices:
        f_trades: list[ClosedTrade] = []
        f_eb: list[int] = []
        f_es: list[str] = []
        for tr, eb, es in zip(is_out.trades, is_out.trade_entry_bars, is_out.trade_entry_styles, strict=True):
            if f_start <= eb < f_end:
                f_trades.append(tr)
                f_eb.append(eb)
                f_es.append(es)
        f_usig = [s for s in is_out.unmasked_signals if f_start <= s.bar_idx < f_end]
        f_bal = round(starting_bal + sum(t.pnl for t in f_trades), 2)
        f_out = FastReplayOutput(
            trades=f_trades,
            trade_entry_bars=f_eb,
            trade_entry_styles=f_es,
            unmasked_signals=f_usig,
            executed_signals=[],
            ending_balance=f_bal,
        )
        fold_summaries.append(summarize_eval_slice(f_out, gt, f_start, f_end, starting_bal))
    return {"squeeze": sq, "is": is_summary, "folds": fold_summaries}


def optimize_symbol_5m(
    symbol: str,
    candles: list[Candle],
    profile: SymbolProfile,
    base_settings: EngineSettings,
    *,
    verify_production_parity: bool = True,
) -> dict[str, Any]:
    """Run full anti-overfitting 2-stage 5m Squeeze optimization for a single symbol."""
    t0 = time.perf_counter()
    df = candles_to_dataframe(candles)
    ca = _precompute_candle_arrays(candles)
    n = len(candles)
    micro = compute_microstructure_stats(candles, df)
    gt = build_ground_truth_transitions(df)

    # Strict 70% IS / 30% untouched OOS holdout split
    is_end = int(n * 0.70)
    oos_start = is_end
    oos_end = n

    # 3 rolling Walk-Forward validation slices inside IS (30%-43%, 43%-56%, 56%-70%)
    f1 = int(n * 0.30)
    f2 = int(n * 0.43)
    f3 = int(n * 0.56)
    wf_slices = [(f1, f2), (f2, f3), (f3, is_end)]

    # 1. Baseline evaluation on IS + WF + OOS
    base_eval = _evaluate_candidate_is_wf(candles, df, ca, profile, base_settings, gt, BASELINE_SQUEEZE, is_end, wf_slices)
    base_oos_out = evaluate_squeeze_config_fast(
        candles, df, profile, base_settings, BASELINE_SQUEEZE, eval_start_idx=oos_start, eval_end_idx=oos_end
    )
    base_oos_summary = summarize_eval_slice(
        base_oos_out, gt, oos_start, oos_end, base_settings.risk.account_balance
    )
    base_full_out = evaluate_squeeze_config_fast(
        candles, df, profile, base_settings, BASELINE_SQUEEZE, eval_start_idx=0, eval_end_idx=n
    )
    base_full_summary = summarize_eval_slice(
        base_full_out, gt, 0, n, base_settings.risk.account_balance
    )

    # 2. Stage 1 global grid search (strictly on IS + WF)
    stage1_grid = build_stage1_grid()
    eval_cache: dict[tuple[Any, ...], dict[str, Any]] = {squeeze_key(BASELINE_SQUEEZE): base_eval}
    scored_records: list[dict[str, Any]] = []

    for sq in stage1_grid:
        k = squeeze_key(sq)
        if k not in eval_cache:
            eval_cache[k] = _evaluate_candidate_is_wf(
                candles, df, ca, profile, base_settings, gt, sq, is_end, wf_slices
            )
        ev = eval_cache[k]
        score, eligible, reason = _score_candidate_vs_baseline(
            ev["is"], base_eval["is"], ev["folds"], base_eval["folds"]
        )
        scored_records.append({"squeeze": sq, "key": k, "score": score, "eligible": eligible, "reason": reason, "eval": ev})

    # Top 3 distinct eligible IS candidates -> Stage 2 local +-2 neighborhood refinement
    eligible_s1 = sorted([r for r in scored_records if r["eligible"] and r["key"] != squeeze_key(BASELINE_SQUEEZE)], key=lambda x: x["score"], reverse=True)
    top3_centers = [r["squeeze"] for r in eligible_s1[:3]]
    stage2_neighbors = build_stage2_neighbors(top3_centers, set(eval_cache.keys()))

    for sq in stage2_neighbors:
        k = squeeze_key(sq)
        if k not in eval_cache:
            eval_cache[k] = _evaluate_candidate_is_wf(
                candles, df, ca, profile, base_settings, gt, sq, is_end, wf_slices
            )
        ev = eval_cache[k]
        score, eligible, reason = _score_candidate_vs_baseline(
            ev["is"], base_eval["is"], ev["folds"], base_eval["folds"]
        )
        scored_records.append({"squeeze": sq, "key": k, "score": score, "eligible": eligible, "reason": reason, "eval": ev})

    # Compute plateau stability score over eligible candidates
    score_by_key = {r["key"]: r["score"] for r in scored_records if r["eligible"]}
    all_eligible = [r for r in scored_records if r["eligible"]]
    for r in all_eligible:
        sq = r["squeeze"]
        neigh_scores = [r["score"]]
        for d_bb, d_kc in ((-2, 0), (2, 0), (0, -2), (0, 2), (-2, -2), (2, 2)):
            nb = SqueezeSettings(
                bb_length=max(8, min(32, sq.bb_length + d_bb)),
                bb_mult=2.0 if sq.lazybear_mult_parity else sq.bb_mult,
                kc_length=max(8, min(32, sq.kc_length + d_kc)),
                kc_mult=sq.kc_mult,
                use_true_range=sq.use_true_range,
                lazybear_mult_parity=sq.lazybear_mult_parity,
                tr_handle_na=False,
            )
            nk = squeeze_key(nb)
            if nk in score_by_key:
                neigh_scores.append(score_by_key[nk])
        plateau_mean = float(np.mean(neigh_scores))
        r["plateau_score"] = round(0.65 * r["score"] + 0.35 * plateau_mean, 5)
        r["plateau_neighbors"] = len(neigh_scores)

    non_base_eligible = sorted(
        [r for r in all_eligible if r["key"] != squeeze_key(BASELINE_SQUEEZE)],
        key=lambda x: x["plateau_score"],
        reverse=True,
    )

    if non_base_eligible:
        best_rec = non_base_eligible[0]
        cand_sq: SqueezeSettings = best_rec["squeeze"]
    else:
        best_rec = next(r for r in scored_records if r["key"] == squeeze_key(BASELINE_SQUEEZE))
        cand_sq = BASELINE_SQUEEZE

    # 3. Evaluate winning IS candidate on UNTOUCHED 30% OOS Holdout
    cand_oos_out = evaluate_squeeze_config_fast(
        candles, df, profile, base_settings, cand_sq, eval_start_idx=oos_start, eval_end_idx=oos_end
    )
    cand_oos_summary = summarize_eval_slice(
        cand_oos_out, gt, oos_start, oos_end, base_settings.risk.account_balance
    )

    # Bootstrap 95% CIs on OOS Expectancy(R) and OOS Timing Quality
    boot_exp = _bootstrap_ci_diff(
        np.array([t.r_multiple for t in cand_oos_out.trades], dtype=np.float64),
        np.array([t.r_multiple for t in base_oos_out.trades], dtype=np.float64),
        seed=42,
    )
    boot_timing = _bootstrap_ci_diff(
        _signal_quality_array(cand_oos_out.unmasked_signals, gt, oos_end),
        _signal_quality_array(base_oos_out.unmasked_signals, gt, oos_end),
        seed=99,
    )

    # 4. Honest OOS Adoption Gate
    b_oos_p = base_oos_summary["performance"]
    c_oos_p = cand_oos_summary["performance"]
    b_oos_t = base_oos_summary["timing"]
    c_oos_t = cand_oos_summary["timing"]

    oos_sig_ratio = c_oos_t["signal_count"] / max(b_oos_t["signal_count"], 1)
    oos_tr_ratio = c_oos_p["total_trades"] / max(b_oos_p["total_trades"], 1)

    oos_comp_delta = (
        0.55 * (c_oos_t["timing_score"] - b_oos_t["timing_score"])
        + 0.45 * (
            max(-0.5, min(0.5, c_oos_p["expectancy_r"] - b_oos_p["expectancy_r"]))
            + 0.35 * (_capped_pf(c_oos_p["profit_factor"]) - _capped_pf(b_oos_p["profit_factor"]))
            + 0.30 * (c_oos_p["win_rate"] - b_oos_p["win_rate"])
        )
    )

    freq_ok = (b_oos_t["signal_count"] < 5) or (oos_sig_ratio >= 0.75)
    no_exp_collapse = c_oos_p["expectancy_r"] >= b_oos_p["expectancy_r"] - 0.08
    no_tim_collapse = c_oos_t["timing_score"] >= b_oos_t["timing_score"] - 0.03
    is_improved = squeeze_key(cand_sq) != squeeze_key(BASELINE_SQUEEZE) and best_rec["score"] > 0.0

    adopted = bool(is_improved and freq_ok and oos_comp_delta > 0.0 and no_exp_collapse and no_tim_collapse)
    final_sq = cand_sq if adopted else BASELINE_SQUEEZE
    verdict = "ADOPTED" if adopted else "RETAIN_BASELINE"

    if not is_improved:
        gate_reason = "no_eligible_is_improvement"
    elif not freq_ok:
        gate_reason = f"oos_freq_drop({oos_sig_ratio:.2f})"
    elif oos_comp_delta <= 0.0:
        gate_reason = f"oos_composite_negative({oos_comp_delta:+.4f})"
    elif not no_exp_collapse:
        gate_reason = f"oos_expectancy_collapse({c_oos_p['expectancy_r']:+.3f} vs {b_oos_p['expectancy_r']:+.3f})"
    elif not no_tim_collapse:
        gate_reason = f"oos_timing_collapse({c_oos_t['timing_score']:+.3f} vs {b_oos_t['timing_score']:+.3f})"
    else:
        gate_reason = "passed_is_wf_plateau_and_oos_gate"

    # Full dataset summary for Final Config
    if adopted:
        final_full_out = evaluate_squeeze_config_fast(
            candles, df, profile, base_settings, final_sq, eval_start_idx=0, eval_end_idx=n
        )
        final_full_summary = summarize_eval_slice(
            final_full_out, gt, 0, n, base_settings.risk.account_balance
        )
    else:
        final_full_out = base_full_out
        final_full_summary = base_full_summary

    # 5. Production HistoricalReplayEngine Parity Check
    parity_ok = True
    if verify_production_parity:
        for sq_check, fast_res in ((BASELINE_SQUEEZE, base_full_out), (final_sq, final_full_out)):
            check_profile = profile.model_copy(update={"squeeze": sq_check})
            check_settings = base_settings.model_copy(update={"symbols": {symbol: check_profile}})
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                prod_res = HistoricalReplayEngine(check_settings).replay(
                    {symbol: candles}, policy=ManagementPolicy.DYNAMIC_MANAGEMENT
                )
            if len(prod_res.trades) != len(fast_res.trades) or abs(prod_res.ending_balance - fast_res.ending_balance) > 1e-6:
                parity_ok = False
                raise AssertionError(
                    f"Parity mismatch for {symbol} ({squeeze_label(sq_check)}): "
                    f"prod trades={len(prod_res.trades)} bal={prod_res.ending_balance} vs "
                    f"fast trades={len(fast_res.trades)} bal={fast_res.ending_balance}"
                )

    # Top 5 tested alternatives summary for transparency
    top_alternatives = []
    for r in non_base_eligible[:5]:
        ri = r["eval"]["is"]
        top_alternatives.append(
            {
                "label": squeeze_label(r["squeeze"]),
                "squeeze": r["squeeze"].model_dump(),
                "is_score": r["score"],
                "plateau_score": r["plateau_score"],
                "is_win_rate": ri["performance"]["win_rate"],
                "is_expectancy_r": ri["performance"]["expectancy_r"],
                "is_pf": ri["performance"]["profit_factor"],
                "is_well_timed_pct": ri["timing"]["well_timed_pct"],
                "is_median_delay": ri["timing"]["median_delay_bars"],
                "is_signals": ri["timing"]["signal_count"],
            }
        )

    elapsed_sec = round(time.perf_counter() - t0, 2)
    return {
        "symbol": symbol,
        "description": profile.description,
        "market": profile.market,
        "submarket": profile.submarket,
        "microstructure": micro,
        "split": {
            "total_bars": n,
            "is_bars": is_end,
            "oos_bars": oos_end - oos_start,
            "wf_folds": wf_slices,
        },
        "baseline_squeeze": BASELINE_SQUEEZE.model_dump(),
        "candidate_squeeze": cand_sq.model_dump(),
        "final_squeeze": final_sq.model_dump(),
        "candidate_label": squeeze_label(cand_sq),
        "final_label": squeeze_label(final_sq),
        "verdict": verdict,
        "gate_reason": gate_reason,
        "parity_verified": parity_ok,
        "candidates_tested": len(scored_records),
        "eligible_candidates": len(non_base_eligible),
        "candidate_is_score": best_rec["score"],
        "candidate_plateau_score": best_rec.get("plateau_score", best_rec["score"]),
        "oos_composite_delta": round(oos_comp_delta, 4),
        "oos_signal_freq_ratio": round(oos_sig_ratio, 4),
        "oos_trade_freq_ratio": round(oos_tr_ratio, 4),
        "bootstrap_oos_expectancy_r": boot_exp,
        "bootstrap_oos_timing": boot_timing,
        "baseline": {
            "is": base_eval["is"],
            "wf_folds": base_eval["folds"],
            "oos": base_oos_summary,
            "full": base_full_summary,
        },
        "candidate_is_wf": {
            "is": best_rec["eval"]["is"],
            "wf_folds": best_rec["eval"]["folds"],
            "oos": cand_oos_summary,
        },
        "final": {
            "is": best_rec["eval"]["is"] if adopted else base_eval["is"],
            "wf_folds": best_rec["eval"]["folds"] if adopted else base_eval["folds"],
            "oos": cand_oos_summary if adopted else base_oos_summary,
            "full": final_full_summary,
        },
        "top_alternatives": top_alternatives,
        "elapsed_sec": elapsed_sec,
    }


def _worker_optimize_symbol(args: tuple[str, str, dict[str, Any], dict[str, Any]]) -> dict[str, Any]:
    sym, csv_path, profile_dict, settings_dict = args
    profile = SymbolProfile(**profile_dict)
    settings = EngineSettings(**settings_dict)
    candles = load_candles_from_csv(csv_path, sym, timeframe_sec=300)
    return optimize_symbol_5m(sym, candles, profile, settings, verify_production_parity=True)


async def fetch_and_cache_5m_history(
    cache_dir: Path,
    *,
    symbols_filter: list[str] | None = None,
    force_refresh: bool = False,
) -> dict[str, SymbolProfile]:
    """Discover all active Deriv symbols and cache multi-page 5m OHLC history locally."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    settings = load_settings()
    deriv_cfg = settings.deriv.model_copy(update={"max_requests_per_sec": 4.0})
    client = DerivAPIClient(deriv_cfg)
    await client.connect()
    try:
        discovered = await discover_active_symbols(client, overrides=settings.symbols)
        profiles_path = cache_dir / "discovered_profiles.json"
        profiles_path.write_text(
            json.dumps({s: p.model_dump() for s, p in sorted(discovered.items())}, indent=2),
            encoding="utf-8",
        )

        target_syms = sorted(discovered.keys())
        if symbols_filter:
            wanted = set(symbols_filter)
            target_syms = [s for s in target_syms if s in wanted]

        now_epoch = int(datetime.now(UTC).timestamp())
        for idx, sym in enumerate(target_syms, start=1):
            csv_path = cache_dir / f"{sym}.csv"
            if csv_path.exists() and not force_refresh:
                continue

            prof = discovered[sym]
            if prof.market == "indices":
                max_pages = 6
            elif prof.market in ("forex", "commodities") or prof.submarket in ("forex_basket", "commodity_basket"):
                max_pages = 5
            else:
                max_pages = 4

            all_raw: list[dict[str, Any]] = []
            end_param: int | str = "latest"
            for page in range(max_pages):
                resp = None
                for attempt in range(2):
                    try:
                        resp = await client.request(
                            {
                                "ticks_history": sym,
                                "adjust_start_time": 1,
                                "count": 5000,
                                "end": end_param,
                                "granularity": 300,
                                "style": "candles",
                            },
                            timeout=20.0,
                        )
                        break
                    except Exception as exc:
                        if attempt == 0:
                            await asyncio.sleep(1.0)
                        else:
                            print(f"[{idx}/{len(target_syms)}] {sym} page {page + 1} failed: {exc}")
                if resp is None:
                    break
                batch = resp.get("candles", [])
                if not batch:
                    break
                all_raw.extend(batch)
                oldest_ep = int(batch[0]["epoch"])
                end_param = oldest_ep - 300
                if len(batch) < 50:
                    break

            # Deduplicate, drop forming bar, validate OHLC, sort ascending
            by_ep: dict[int, tuple[float, float, float, float]] = {}
            for item in all_raw:
                ep = int(item["epoch"])
                if ep + 300 > now_epoch:
                    continue
                o = float(item["open"])
                h = float(item["high"])
                lo = float(item["low"])
                c = float(item["close"])
                if not (math.isfinite(o) and math.isfinite(h) and math.isfinite(lo) and math.isfinite(c)):
                    continue
                if min(o, h, lo, c) <= 0.0:
                    continue
                h_fix = max(h, o, c)
                lo_fix = min(lo, o, c)
                by_ep[ep] = (o, h_fix, lo_fix, c)

            sorted_eps = sorted(by_ep.keys())
            with csv_path.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow(["epoch", "open", "high", "low", "close"])
                for ep in sorted_eps:
                    o, h, lo, c = by_ep[ep]
                    writer.writerow([ep, o, h, lo, c])

            print(f"[{idx}/{len(target_syms)}] Cached {sym:<12} ({prof.submarket}): {len(sorted_eps)} bars")

        return discovered
    finally:
        await client.close()


def run_full_study(
    cache_dir: Path = Path("data/study_5m_cache"),
    output_dir: Path = Path("reports"),
    *,
    symbols_filter: list[str] | None = None,
    workers: int = 8,
    force_study: bool = False,
) -> dict[str, Any]:
    """Run parallel 95-symbol study from cached 5m CSVs and emit JSON + CSV artifacts."""
    output_dir.mkdir(parents=True, exist_ok=True)
    per_sym_dir = output_dir / "per_symbol"
    per_sym_dir.mkdir(parents=True, exist_ok=True)
    profiles_path = cache_dir / "discovered_profiles.json"
    if not profiles_path.exists():
        raise FileNotFoundError(f"Missing {profiles_path}; run --fetch-only or --fetch-and-study first.")

    raw_profiles = json.loads(profiles_path.read_text(encoding="utf-8"))
    settings = load_settings()
    settings_dict = settings.model_dump()
    settings_dict["symbols"] = {}

    target_syms = sorted(raw_profiles.keys())
    if symbols_filter:
        wanted = set(symbols_filter)
        target_syms = [s for s in target_syms if s in wanted]

    results_by_sym: dict[str, dict[str, Any]] = {}
    tasks: list[tuple[str, str, dict[str, Any], dict[str, Any]]] = []
    for sym in target_syms:
        sym_json = per_sym_dir / f"{sym}.json"
        if sym_json.exists() and not force_study:
            try:
                results_by_sym[sym] = json.loads(sym_json.read_text(encoding="utf-8"))
                continue
            except Exception:
                pass
        csv_path = cache_dir / f"{sym}.csv"
        if csv_path.exists():
            tasks.append((sym, str(csv_path), raw_profiles[sym], settings_dict))

    t_start = time.perf_counter()
    print(
        f"Starting 5M Squeeze optimization study for {len(tasks)} pending symbols "
        f"({len(results_by_sym)} cached) across {workers} workers...",
        flush=True,
    )

    if tasks and (workers <= 1 or len(tasks) == 1):
        for idx, t in enumerate(tasks, start=1):
            res = _worker_optimize_symbol(t)
            results_by_sym[res["symbol"]] = res
            (per_sym_dir / f"{res['symbol']}.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
            print(f"[{idx}/{len(tasks)}] {res['symbol']:<12} -> {res['verdict']:<15} {res['final_label']} ({res['elapsed_sec']}s)", flush=True)
    elif tasks:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            fut_map = {pool.submit(_worker_optimize_symbol, t): t[0] for t in tasks}
            done_cnt = 0
            for fut in as_completed(fut_map):
                sym = fut_map[fut]
                done_cnt += 1
                res = fut.result()
                results_by_sym[sym] = res
                (per_sym_dir / f"{sym}.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
                c_oos_t = res["final"]["oos"]["timing"]
                b_oos_t = res["baseline"]["oos"]["timing"]
                c_oos_p = res["final"]["oos"]["performance"]
                b_oos_p = res["baseline"]["oos"]["performance"]
                print(
                    f"[{done_cnt}/{len(tasks)}] {sym:<12} {res['verdict']:<15} {res['final_label']:<28} "
                    f"OOS ExpR: {b_oos_p['expectancy_r']:+.3f}->{c_oos_p['expectancy_r']:+.3f} | "
                    f"Well%: {b_oos_t['well_timed_pct']*100:.1f}->{c_oos_t['well_timed_pct']*100:.1f}% | "
                    f"SigRatio: {res['oos_signal_freq_ratio']:.2f} ({res['elapsed_sec']}s)",
                    flush=True,
                )

    ordered = [results_by_sym[s] for s in sorted(results_by_sym.keys())]
    adopted_n = sum(1 for r in ordered if r["verdict"] == "ADOPTED")
    retained_n = len(ordered) - adopted_n

    summary_payload = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "total_symbols": len(ordered),
        "adopted_count": adopted_n,
        "retained_baseline_count": retained_n,
        "study_duration_sec": round(time.perf_counter() - t_start, 2),
        "symbols": ordered,
    }

    json_path = output_dir / "symbol_5m_study_results.json"
    json_path.write_text(json.dumps(summary_payload, indent=2), encoding="utf-8")

    csv_out = output_dir / "symbol_5m_profiles.csv"
    with csv_out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(
            [
                "symbol",
                "description",
                "market",
                "submarket",
                "bars",
                "span_days",
                "verdict",
                "gate_reason",
                "final_label",
                "bb_length",
                "bb_mult",
                "kc_length",
                "kc_mult",
                "use_true_range",
                "lazybear_mult_parity",
                "base_oos_signals",
                "final_oos_signals",
                "oos_sig_ratio",
                "base_oos_trades",
                "final_oos_trades",
                "base_oos_win_rate",
                "final_oos_win_rate",
                "base_oos_exp_r",
                "final_oos_exp_r",
                "base_oos_pf",
                "final_oos_pf",
                "base_oos_well_pct",
                "final_oos_well_pct",
                "base_oos_bad_pct",
                "final_oos_bad_pct",
                "base_oos_delay",
                "final_oos_delay",
                "base_oos_capture_pct",
                "final_oos_capture_pct",
                "base_full_exp_r",
                "final_full_exp_r",
            ]
        )
        for r in ordered:
            fsq = r["final_squeeze"]
            bo_p = r["baseline"]["oos"]["performance"]
            fo_p = r["final"]["oos"]["performance"]
            bo_t = r["baseline"]["oos"]["timing"]
            fo_t = r["final"]["oos"]["timing"]
            bf_p = r["baseline"]["full"]["performance"]
            ff_p = r["final"]["full"]["performance"]
            w.writerow(
                [
                    r["symbol"],
                    r["description"],
                    r["market"],
                    r["submarket"],
                    r["microstructure"]["bars"],
                    r["microstructure"]["span_days"],
                    r["verdict"],
                    r["gate_reason"],
                    r["final_label"],
                    fsq["bb_length"],
                    fsq["bb_mult"],
                    fsq["kc_length"],
                    fsq["kc_mult"],
                    fsq["use_true_range"],
                    fsq["lazybear_mult_parity"],
                    bo_t["signal_count"],
                    fo_t["signal_count"],
                    r["oos_signal_freq_ratio"],
                    bo_p["total_trades"],
                    fo_p["total_trades"],
                    bo_p["win_rate"],
                    fo_p["win_rate"],
                    bo_p["expectancy_r"],
                    fo_p["expectancy_r"],
                    bo_p["profit_factor"],
                    fo_p["profit_factor"],
                    bo_t["well_timed_pct"],
                    fo_t["well_timed_pct"],
                    bo_t["bad_timing_pct"],
                    fo_t["bad_timing_pct"],
                    bo_t["median_delay_bars"],
                    fo_t["median_delay_bars"],
                    bo_t["transition_capture_rate"],
                    fo_t["transition_capture_rate"],
                    bf_p["expectancy_r"],
                    ff_p["expectancy_r"],
                ]
            )

    print(
        f"\nStudy complete in {summary_payload['study_duration_sec']}s: "
        f"{adopted_n}/{len(ordered)} adopted, {retained_n} retained baseline. "
        f"Saved {json_path} and {csv_out}."
    )
    return summary_payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="5-Minute Symbol-by-Symbol Squeeze Optimizer")
    parser.add_argument("--fetch-only", action="store_true", help="Fetch and cache 5m Deriv candles only")
    parser.add_argument("--study-only", action="store_true", help="Run study from cached 5m CSVs only")
    parser.add_argument("--fetch-and-study", action="store_true", help="Fetch missing 5m CSVs and run full study")
    parser.add_argument("--symbols", default=None, help="Optional comma-separated symbol subset")
    parser.add_argument("--workers", type=int, default=8, help="Parallel worker processes")
    parser.add_argument("--force-refresh", action="store_true", help="Re-fetch cached CSVs")
    parser.add_argument("--force-study", action="store_true", help="Re-run cached per-symbol JSONs")
    parser.add_argument("--cache-dir", default="data/study_5m_cache", help="Cache directory")
    parser.add_argument("--output-dir", default="reports", help="Output reports directory")
    args = parser.parse_args(argv)

    sym_list = [s.strip() for s in args.symbols.split(",") if s.strip()] if args.symbols else None
    cache_dir = Path(args.cache_dir)
    output_dir = Path(args.output_dir)

    if args.fetch_only or args.fetch_and_study:
        asyncio.run(
            fetch_and_cache_5m_history(
                cache_dir, symbols_filter=sym_list, force_refresh=args.force_refresh
            )
        )
    if args.study_only or args.fetch_and_study:
        run_full_study(
            cache_dir,
            output_dir,
            symbols_filter=sym_list,
            workers=args.workers,
            force_study=args.force_study,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

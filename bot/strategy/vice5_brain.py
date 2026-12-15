"""VICE-5 (Volatility-Imbalance Compression Expansion) Market Analysis & Signal Brain.

Strictly causal, zero-lookahead, bar-close deterministic 4-state Finite State Machine (FSM)
implementing the 4-layer orthogonal Bar-1 trend-inception architecture:

  - Layer 0: Cross-Sectional Screener (Stocks in Play / High-RVOL Catalyst Selection)
  - Layer 1: Session, Catalyst & Cost-to-ATR Regime Gate
  - Layer 2: Dynamic 14-Session Time-of-Day Noise Area, Session VWAP & Compression Coil
  - Layer 3: Bar-1 Orthogonal Ignition & Liquidity-Sweep Absorption Invalidation
  - Layer 4: Stop Geometry, Cost-in-R Gate, Climax Passive Retest Routing & Monotonic Ratchet

Self-contained zero-dependency module designed for direct use in event-driven backtesters,
the 5-gate pre-deployment validation suite, paper simulators, and live OMS/EMS engines.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from enum import StrEnum
from statistics import median

# =============================================================================
# DOMAIN ENUMS & DATA CONTRACTS
# =============================================================================


class AssetClass(StrEnum):
    US_EQUITY = "US_EQUITY"
    INDEX_FUTURES = "INDEX_FUTURES"
    FX_MAJOR = "FX_MAJOR"
    CRYPTO_PERP = "CRYPTO_PERP"
    SYNTHETIC_24_7 = "SYNTHETIC_24_7"


class Direction(StrEnum):
    FLAT = "FLAT"
    LONG = "LONG"
    SHORT = "SHORT"


class OrderAction(StrEnum):
    NO_ACTION = "NO_ACTION"
    ENTER_MARKETABLE_LIMIT = "ENTER_MARKETABLE_LIMIT"
    PLACE_PASSIVE_RETEST_LIMIT = "PLACE_PASSIVE_RETEST_LIMIT"
    CANCEL_PENDING_LIMIT = "CANCEL_PENDING_LIMIT"
    SCALE_OUT_PARTIAL = "SCALE_OUT_PARTIAL"
    UPDATE_STOP = "UPDATE_STOP"
    EXIT_FULL = "EXIT_FULL"
    HALT_SYSTEM = "HALT_SYSTEM"


class ExitMode(StrEnum):
    MODE_A_PURE_RATCHET = "MODE_A_PURE_RATCHET"
    MODE_B_HYBRID_SCALP = "MODE_B_HYBRID_SCALP"


class EngineState(StrEnum):
    IDLE_SCANNING = "IDLE_SCANNING"
    PENDING_RETEST_LIMIT = "PENDING_RETEST_LIMIT"
    IN_POSITION = "IN_POSITION"
    HALTED_DAILY_LIMIT = "HALTED_DAILY_LIMIT"


@dataclass(frozen=True)
class Bar5m:
    """Normalized, closed 5-minute OHLCV + optional microstructure telemetry."""

    timestamp_et: str                      # ISO-8601 ET string, e.g. "2026-12-15T09:55:00"
    slot_hhmm: str                         # 5m bar-close clock slot "HH:MM" in ET
    open: float
    high: float
    low: float
    close: float
    volume: float
    # Optional L2 / Footprint / Regime Feed Inputs
    bar_delta: float | None = None      # Ask volume - Bid volume across the bar
    stacked_buy_imbalances: int = 0        # Max consecutive >= 3:1 ask/bid imbalance levels
    stacked_sell_imbalances: int = 0       # Max consecutive >= 3:1 bid/ask imbalance levels
    absorption_at_extreme: bool = False    # High volume stall at bar extreme without follow-through
    is_news_blackout: bool = False         # +/- 5m around Tier-1 macro releases (CPI/NFP/FOMC)
    is_half_day: bool = False              # Exchange early-close session flag
    positive_gamma_pin: bool = False       # External dealer +GEX pin regime flag
    estimated_rt_cost_price: float = 0.0   # Live round-trip spread + comm + slippage in price units
    # Optional Broker Feed Metadata (strict defaults preserve exact OHLCV spec)
    has_volume: bool = True                # False only for OHLC-only broker APIs lacking exchange volume
    atr14_20d_median: float | None = None  # Optional external 20-day session median 5m ATR(14)


@dataclass(frozen=True)
class AssetConfig:
    """Instrument-specific calibration parameters for VICE-5."""

    symbol: str
    asset_class: AssetClass
    tick_size: float
    point_value: float                     # Dollar P&L per 1.0 price move per 1.0 unit
    qty_step: float                        # 1.0 for futures/stocks, 0.001 for BTC perps
    exit_mode: ExitMode
    allowed_windows: tuple[tuple[str, str], ...]
    eod_flatten_hhmm: str
    # Risk & Circuit Breakers
    risk_pct_per_trade: float = 0.0075     # 0.75% account equity risked per trade
    daily_loss_limit_r: float = 2.5        # Halt session at -2.5R realized loss
    # Friction Gates
    max_cost_to_atr: float = 0.15          # Max 15% of prior 5m ATR(14)
    max_cost_in_r: float = 0.10            # Max 0.10R of initial stop distance
    min_atr_pct_price: float = 0.0         # Optional floor (e.g., 0.005 for crypto taker)
    # Compression & Ignition Thresholds
    coil_lookback_bars: int = 8
    max_vcr: float = 0.85                  # ATR(5)/ATR(20) compression ceiling
    min_chop14: float = 55.0               # CHOP(14) compression floor
    min_tr_atr_mult: float = 1.25          # Minimum Bar-1 displacement thrust
    climax_tr_atr_mult: float = 2.25       # Threshold routing to passive retest limit
    max_tr_atr_mult: float = 2.75          # Exhaustion cap (reject spike bars)
    min_body_ratio: float = 0.60           # |Close - Open| / (High - Low)
    min_close_loc_pct: float = 0.75        # Close in top 25% (or bottom 25% short)
    min_rvol_bar: float = 1.50             # Relative volume vs prior 20-bar SMA
    min_er10: float = 0.40                 # Kaufman Efficiency Ratio floor
    # Stop, Exit & Execution Calibration
    stop_atr_mult: float = 1.50
    coil_stop_buffer_atr: float = 0.15
    trail_vwap_buffer_atr: float = 0.25
    trail_chandelier_atr: float = 1.50
    trail_activation_r: float = 0.50       # Unrealized R threshold activating monotonic ratchet
    trail_use_bound_anchor: bool = True    # True = max(VWAP, Bound); False = pure VWAP + Chandelier
    hybrid_partial_r: float = 1.50
    hybrid_partial_pct: float = 0.50
    dead_money_bars: int = 7               # 35 minutes without reaching +0.50R
    dead_money_min_r: float = 0.50
    max_marketable_slip_ticks: int = 2
    passive_ttl_bars: int = 2              # Bars a passive retest limit stays active before expiring
    opening_range_bars: int = 1            # Bars forming initial opening range (1 on M5, 5 on M1)
    require_footprint: bool = False
    maker_only_entry: bool = False         # Force passive limit entries (e.g., crypto perp)
    # Optional Broker / Operational Flags (defaults preserve strict institutional spec)
    allow_ohlc_volume_fallback: bool = False  # Allow Session TWAP + non-collinear bypass on OHLC-only feeds
    require_atr_above_20d_median: bool = False  # Enforce 5m ATR(14) >= 20d session median when available
    enforce_daily_loss_halt: bool = True   # Enforce -daily_loss_limit_r session lockout
    ignore_min_equity_gate: bool = False   # Pure signal-release mode: never drop valid signals on virtual equity floor


@dataclass
class PendingOrder:
    direction: Direction
    limit_price: float
    initial_stop: float
    box_high: float
    box_low: float
    bars_remaining: int
    trigger_bar_ts: str


@dataclass
class ActivePosition:
    direction: Direction
    entry_price: float
    qty_initial: float
    qty_remaining: float
    initial_risk_per_unit: float
    current_stop: float
    box_high: float
    box_low: float
    highest_high: float
    lowest_low: float
    bars_held: int = 0
    partial_taken: bool = False
    realized_r: float = 0.0
    effective_exit_mode: ExitMode = ExitMode.MODE_A_PURE_RATCHET


@dataclass
class SignalDecision:
    """Structured output contract consumed by an OMS/EMS or backtest engine."""

    timestamp_et: str
    symbol: str
    state: EngineState
    action: OrderAction
    direction: Direction
    reason_codes: list[str]
    limit_price: float | None = None
    stop_loss: float | None = None
    qty: float | None = None
    diagnostics: dict[str, float] = field(default_factory=dict)


# =============================================================================
# LAYER 0: CROSS-SECTIONAL EQUITY "STOCKS IN PLAY" & CATALYST SCREENERS
# =============================================================================


class EquityStocksInPlayScreener:
    """
    09:35 ET cross-sectional universe filter based on Zarattini, Barbon & Aziz (2024).
    Ranks eligible liquid equities by first-5-minute Relative Volume (RVOL).
    """

    @staticmethod
    def select_top_n(
        candidates: list[dict[str, float]],
        top_n: int = 20,
        min_rvol: float = 1.50,
    ) -> list[dict[str, float]]:
        qualified: list[dict[str, float]] = []
        for c in candidates:
            if c["open_price"] <= 5.0:
                continue
            if c["adv_14d"] < 1_000_000:
                continue
            if c["atr_14d"] < 0.50:
                continue
            avg_5m = c["avg_first5m_vol_14d"]
            rvol = (c["today_first5m_vol"] / avg_5m) if avg_5m > 0 else 0.0
            if rvol >= min_rvol:
                item = dict(c)
                item["opening_5m_rvol"] = round(rvol, 3)
                qualified.append(item)

        qualified.sort(key=lambda x: x["opening_5m_rvol"], reverse=True)
        return qualified[:top_n]


class MultiAssetRvolScreener:
    """Cross-sectional RVOL catalyst ranker for crypto perpetuals & liquid multi-asset universes."""

    @staticmethod
    def select_top_catalysts(
        candidates: list[dict[str, float]],
        top_n: int = 3,
        min_rvol: float = 1.50,
        min_atr_pct: float = 0.005,
        allow_maker_zero_fee: bool = False,
    ) -> list[dict[str, float]]:
        qualified: list[dict[str, float]] = []
        for c in candidates:
            rvol = float(c.get("rvol", 0.0))
            atr_pct = float(c.get("atr_pct_price", 0.0))
            is_maker_zero = bool(c.get("zero_maker_fee", False))
            if rvol < min_rvol:
                continue
            if atr_pct < min_atr_pct and not (allow_maker_zero_fee and is_maker_zero):
                continue
            item = dict(c)
            item["rvol"] = round(rvol, 3)
            qualified.append(item)
        qualified.sort(key=lambda x: x["rvol"], reverse=True)
        return qualified[:top_n]


# =============================================================================
# CORE ENGINE: VICE-5 INDUSTRIAL ANALYSIS & SIGNAL BRAIN
# =============================================================================


class VICE5Brain:
    """
    Causal, zero-lookahead 5-minute trend-inception market analysis and
    signal generation brain implementing the 4-layer VICE-5 architecture.
    """

    def __init__(self, config: AssetConfig, account_equity: float) -> None:
        self.cfg = config
        self.equity = account_equity
        self.state = EngineState.IDLE_SCANNING
        self.daily_realized_r: float = 0.0

        # Causal rolling feature buffers
        self.bars: deque[Bar5m] = deque(maxlen=120)
        self.tr_hist: deque[float] = deque(maxlen=60)
        self.vol_hist: deque[float] = deque(maxlen=60)
        self.er_hist: deque[float] = deque(maxlen=10)
        self.chop_hist: deque[float] = deque(maxlen=10)

        # Intraday session state
        self.session_open: float | None = None
        self.prev_session_close: float | None = None
        self.opening_range_high: float | None = None
        self.opening_range_low: float | None = None
        self.session_bar_count: int = 0
        self.cum_pv: float = 0.0
        self.cum_vol: float = 0.0
        self.ema20: float | None = None

        # 14-session rolling absolute move from open per HH:MM slot (Noise Area)
        self.noise_sigma_history: dict[str, deque[float]] = {}
        self.current_session_moves: dict[str, float] = {}
        self.current_session_is_half_day: bool = False

        # 20-session rolling 5m ATR(14) median history (causal, committed on rollover)
        self.session_atr14_history: deque[float] = deque(maxlen=20)
        self._current_session_atr14_samples: list[float] = []

        # Active order/position tracking & last computed feature snapshot
        self.pending_order: PendingOrder | None = None
        self.position: ActivePosition | None = None
        self._last_features: dict[str, float] = {}

    # -------------------------------------------------------------------------
    # Session, State & Precision Utilities
    # -------------------------------------------------------------------------

    @property
    def last_features(self) -> dict[str, float]:
        """Read-only copy of the most recently computed causal feature vector."""
        return dict(self._last_features)

    def update_equity(self, new_equity: float) -> None:
        """Update marked-to-market account equity between sessions or trades."""
        self.equity = max(0.0, new_equity)

    def preload_noise_sigma(self, slot_sigma_map: dict[str, list[float]]) -> None:
        """Bootstrap the 14-session Noise Area table from historical full sessions."""
        for slot, vals in slot_sigma_map.items():
            self.noise_sigma_history[slot] = deque(vals[-14:], maxlen=14)

    def export_noise_sigma(self) -> dict[str, list[float]]:
        """Serialize the 14-session Noise Area history for persistence across restarts."""
        return {slot: list(vals) for slot, vals in self.noise_sigma_history.items()}

    def preload_session_atr_history(self, session_atr_medians: list[float]) -> None:
        """Bootstrap the 20-session 5m ATR(14) history for median volatility gating."""
        self.session_atr14_history = deque(
            [float(v) for v in session_atr_medians[-20:] if float(v) > 0.0],
            maxlen=20,
        )

    def start_new_session(
        self,
        session_open: float,
        prev_close: float,
        is_half_day: bool = False,
        *,
        preserve_open_position: bool = False,
        reset_price_continuity: bool = False,
    ) -> None:
        """
        Roll over intraday accumulators and commit prior full-session absolute
        moves into the 14-session Noise Area history without look-ahead bias.

        - preserve_open_position=True: used for 24/7 continuous markets (no cash EOD close)
          so 00:00 UTC commits Noise Area & resets intraday VWAP without wiping a live runner.
        - reset_price_continuity=True: used for discontinuous daily-reset indices (e.g. RDBULL/
          RDBEAR resetting back to 1000.0 at 00:00 UTC) so the synthetic gap does not poison
          ATR(14), VCR, EMA(20), or Noise Area bounds.
        """
        if self.current_session_moves and not self.current_session_is_half_day:
            for slot, abs_move in self.current_session_moves.items():
                if slot not in self.noise_sigma_history:
                    self.noise_sigma_history[slot] = deque(maxlen=14)
                self.noise_sigma_history[slot].append(abs_move)

        if self._current_session_atr14_samples and not self.current_session_is_half_day:
            self.session_atr14_history.append(median(self._current_session_atr14_samples))

        self.session_open = session_open
        self.prev_session_close = session_open if reset_price_continuity else prev_close
        self.opening_range_high = None
        self.opening_range_low = None
        self.session_bar_count = 0
        self.current_session_moves = {}
        self._current_session_atr14_samples = []
        self.current_session_is_half_day = is_half_day
        self.cum_pv = 0.0
        self.cum_vol = 0.0
        self.daily_realized_r = 0.0

        if reset_price_continuity:
            # Clear price-level buffers while retaining 14-session Noise Area & causal tr_hist
            self.bars.clear()
            self.ema20 = None
            self.er_hist.clear()
            self.chop_hist.clear()

        if preserve_open_position and not reset_price_continuity and self.position is not None:
            self.pending_order = None
            self.state = EngineState.IN_POSITION
        else:
            self.pending_order = None
            self.position = None
            self.state = EngineState.IDLE_SCANNING

    def warmup_bar(self, bar: Bar5m) -> dict[str, float]:
        """Advance causal buffers & Noise Area tracking on historical warmup bars without trading."""
        f = self._compute_features(bar)
        self._last_features = f
        return f

    def restore_position(self, pos: ActivePosition) -> None:
        """Restore a persisted ActivePosition cleanly after a process restart."""
        self.position = pos
        self.pending_order = None
        self.state = EngineState.IN_POSITION

    def restore_pending_order(self, order: PendingOrder) -> None:
        """Restore a persisted PendingOrder cleanly after a process restart."""
        self.pending_order = order
        self.position = None
        self.state = EngineState.PENDING_RETEST_LIMIT

    def reconcile_live_fill(
        self,
        actual_fill_price: float,
        actual_qty: float | None = None,
    ) -> None:
        """
        Checklist #1: Reconcile actual broker fill price (and optional filled qty)
        into ActivePosition so R-multiple accounting and Mode B partial sizing stay exact.
        """
        pos = self.position
        if pos is None:
            return
        fill_px = self._round_tick(actual_fill_price)
        pos.entry_price = fill_px
        valid_dist = (
            (fill_px - pos.current_stop)
            if pos.direction == Direction.LONG
            else (pos.current_stop - fill_px)
        )
        if valid_dist > 0:
            pos.initial_risk_per_unit = valid_dist

        if actual_qty is not None and actual_qty > 0:
            qty = self._floor_qty(actual_qty)
            if qty >= self.cfg.qty_step:
                pos.qty_initial = qty
                pos.qty_remaining = qty
                if self.cfg.exit_mode == ExitMode.MODE_B_HYBRID_SCALP and not pos.partial_taken:
                    part = self._floor_qty(qty * self.cfg.hybrid_partial_pct)
                    pos.effective_exit_mode = (
                        ExitMode.MODE_A_PURE_RATCHET
                        if (part <= 0 or (qty - part) <= 0)
                        else ExitMode.MODE_B_HYBRID_SCALP
                    )

    def _round_tick(self, price: float, mode: str = "nearest") -> float:
        t = self.cfg.tick_size
        if mode == "down":
            return round(math.floor(price / t + 1e-9) * t, 8)
        if mode == "up":
            return round(math.ceil(price / t - 1e-9) * t, 8)
        return round(round(price / t) * t, 8)

    def _floor_qty(self, raw_qty: float) -> float:
        step = self.cfg.qty_step
        return round(math.floor(raw_qty / step + 1e-9) * step, 8)

    def _in_allowed_window(self, hhmm: str) -> bool:
        for start, end in self.cfg.allowed_windows:
            if start <= end:
                if start <= hhmm <= end:
                    return True
            else:
                # Overnight window wrap (e.g., Asia/Oceania session in ET)
                if hhmm >= start or hhmm <= end:
                    return True
        return False

    def _is_eod_flatten(self, hhmm: str) -> bool:
        eod = self.cfg.eod_flatten_hhmm
        if not eod:
            return False
        # Overnight-wrapping sessions (e.g., Asia/Oceania 19:05-02:30 ET with eod="03:00")
        # must flatten in the morning leg [eod, wrap_start) rather than immediately after wrap_start.
        wrap_starts = [start for start, end in self.cfg.allowed_windows if start > end]
        if wrap_starts:
            earliest_start = min(wrap_starts)
            if eod < earliest_start:
                return eod <= hhmm < earliest_start
        return hhmm >= eod

    def _size_position(self, stop_dist: float) -> float:
        risk_dollars = self.equity * self.cfg.risk_pct_per_trade
        dollar_risk_per_unit = stop_dist * self.cfg.point_value
        if dollar_risk_per_unit <= 0:
            return 0.0
        return self._floor_qty(risk_dollars / dollar_risk_per_unit)

    # -------------------------------------------------------------------------
    # Feature Engineering Engine (Strictly Causal)
    # -------------------------------------------------------------------------

    def _compute_features(self, bar: Bar5m) -> dict[str, float]:
        prev_close = self.bars[-1].close if self.bars else bar.open
        tr = max(
            bar.high - bar.low,
            abs(bar.high - prev_close),
            abs(bar.low - prev_close),
        )
        self.bars.append(bar)
        self.tr_hist.append(tr)
        self.vol_hist.append(bar.volume)
        self.session_bar_count += 1

        # Capture Opening Range (first 1 bar on M5, first 5 bars on M1 = 09:30-09:35 ET)
        if self.session_bar_count <= max(1, self.cfg.opening_range_bars):
            self.opening_range_high = (
                bar.high if self.opening_range_high is None else max(self.opening_range_high, bar.high)
            )
            self.opening_range_low = (
                bar.low if self.opening_range_low is None else min(self.opening_range_low, bar.low)
            )

        # Session Anchored VWAP (HLC/3) — falls back cleanly to Session TWAP on OHLC-only feeds
        typical = (bar.high + bar.low + bar.close) / 3.0
        if bar.has_volume:
            self.cum_pv += typical * bar.volume
            self.cum_vol += bar.volume
        elif self.cfg.allow_ohlc_volume_fallback:
            self.cum_pv += typical
            self.cum_vol += 1.0
        vwap = self.cum_pv / self.cum_vol if self.cum_vol > 0 else bar.close

        # Store session move from open for future sessions' Noise Area calculation
        if self.session_open and self.session_open > 0:
            self.current_session_moves[bar.slot_hhmm] = abs(bar.close / self.session_open - 1.0)

        # EMA(20) for 24h Keltner fallback boundary
        alpha20 = 2.0 / 21.0
        self.ema20 = (
            bar.close
            if self.ema20 is None
            else (alpha20 * bar.close + (1.0 - alpha20) * self.ema20)
        )

        # Rolling ATRs & Pre-Breakout Volatility Compression Ratio (VCR)
        tr_list = list(self.tr_hist)
        atr10 = sum(tr_list[-10:]) / min(len(tr_list), 10)
        atr14 = sum(tr_list[-14:]) / min(len(tr_list), 14)
        atr14_prev = (sum(tr_list[-15:-1]) / 14.0) if len(tr_list) >= 15 else atr14
        if len(tr_list) >= 14 and atr14 > 0:
            self._current_session_atr14_samples.append(atr14)

        if len(tr_list) >= 21:
            atr5_prev = sum(tr_list[-6:-1]) / 5.0
            atr20_prev = sum(tr_list[-21:-1]) / 20.0
            vcr_prev = atr5_prev / atr20_prev if atr20_prev > 0 else 1.0
        else:
            vcr_prev = 1.0

        # Relative Bar Volume vs. prior 20-bar baseline
        vol_list = list(self.vol_hist)
        if len(vol_list) >= 21:
            vol_sma20_prev = sum(vol_list[-21:-1]) / 20.0
        else:
            vol_sma20_prev = sum(vol_list[:-1]) / max(1, len(vol_list) - 1)
        rvol_bar = bar.volume / vol_sma20_prev if vol_sma20_prev > 0 else 0.0

        # Kaufman Efficiency Ratio ER(10)
        if len(self.bars) >= 11:
            b11 = list(self.bars)[-11:]
            direction_net = abs(b11[-1].close - b11[0].close)
            path_sum = sum(abs(b11[i].close - b11[i - 1].close) for i in range(1, 11))
            er10 = direction_net / path_sum if path_sum > 0 else 0.0
        else:
            er10 = 0.0
        er10_prev = self.er_hist[-1] if self.er_hist else 0.0
        self.er_hist.append(er10)

        # Choppiness Index CHOP(14)
        if len(self.bars) >= 14 and len(tr_list) >= 14:
            b14 = list(self.bars)[-14:]
            sum_tr14 = sum(tr_list[-14:])
            rng14 = max(b.high for b in b14) - min(b.low for b in b14)
            chop14 = (
                100.0 * math.log10(sum_tr14 / rng14) / math.log10(14.0)
                if (rng14 > 0 and sum_tr14 > 0)
                else 50.0
            )
        else:
            chop14 = 50.0
        chop14_prev = self.chop_hist[-1] if self.chop_hist else chop14
        self.chop_hist.append(chop14)

        # Dynamic Noise Area (gap-adjusted) or 20 EMA +/- 1.5 ATR(10) Keltner Fallback
        slot_hist = self.noise_sigma_history.get(bar.slot_hhmm)
        if slot_hist and len(slot_hist) >= 5 and self.session_open and self.prev_session_close:
            sigma = sum(slot_hist) / len(slot_hist)
            upper_bound = max(self.session_open, self.prev_session_close) * (1.0 + sigma)
            lower_bound = min(self.session_open, self.prev_session_close) * (1.0 - sigma)
            bound_mode = 1.0  # Noise Area active
        else:
            upper_bound = self.ema20 + 1.5 * atr10
            lower_bound = self.ema20 - 1.5 * atr10
            bound_mode = 0.0  # Keltner fallback

        # Pre-breakout Compression Coil (strictly prior K bars, excluding current bar)
        prior_bars = list(self.bars)[:-1]
        coil_bars = prior_bars[-min(len(prior_bars), self.cfg.coil_lookback_bars):]
        box_high = max(b.high for b in coil_bars) if coil_bars else bar.open
        box_low = min(b.low for b in coil_bars) if coil_bars else bar.open

        bar_range = max(bar.high - bar.low, 1e-9)
        return {
            "tr": tr,
            "atr10": atr10,
            "atr14": atr14,
            "atr14_prev": atr14_prev,
            "vcr_prev": vcr_prev,
            "vwap": vwap,
            "rvol_bar": rvol_bar,
            "er10": er10,
            "er10_prev": er10_prev,
            "chop14": chop14,
            "chop14_prev": chop14_prev,
            "upper_bound": upper_bound,
            "lower_bound": lower_bound,
            "bound_mode": bound_mode,
            "box_high": box_high,
            "box_low": box_low,
            "body_ratio": abs(bar.close - bar.open) / bar_range,
            "close_loc": (bar.close - bar.low) / bar_range,
        }

    # -------------------------------------------------------------------------
    # Position Lifecycle & Asymmetric Exit Engine (Layer 4)
    # -------------------------------------------------------------------------

    def _open_position(
        self,
        direction: Direction,
        entry_px: float,
        stop_px: float,
        box_h: float,
        box_l: float,
        qty: float,
        bar: Bar5m,
    ) -> ActivePosition:
        # Odd-lot safety: auto-promote to Mode A if partial scale-out leaves zero runner
        eff_mode = self.cfg.exit_mode
        if eff_mode == ExitMode.MODE_B_HYBRID_SCALP:
            part = self._floor_qty(qty * self.cfg.hybrid_partial_pct)
            if part <= 0 or (qty - part) <= 0:
                eff_mode = ExitMode.MODE_A_PURE_RATCHET

        return ActivePosition(
            direction=direction,
            entry_price=entry_px,
            qty_initial=qty,
            qty_remaining=qty,
            initial_risk_per_unit=abs(entry_px - stop_px),
            current_stop=stop_px,
            box_high=box_h,
            box_low=box_l,
            highest_high=bar.high,
            lowest_low=bar.low,
            effective_exit_mode=eff_mode,
        )

    def _close_position_r(self, exit_px: float, reason: str, bar: Bar5m) -> SignalDecision:
        pos = self.position
        assert pos is not None
        pnl_r = (
            (exit_px - pos.entry_price)
            if pos.direction == Direction.LONG
            else (pos.entry_price - exit_px)
        ) / pos.initial_risk_per_unit
        total_r = pos.realized_r + (pos.qty_remaining / pos.qty_initial) * pnl_r
        self.daily_realized_r += total_r

        qty_closed = pos.qty_remaining
        d = pos.direction
        bars_held = pos.bars_held
        self.position = None
        should_halt = (
            self.cfg.enforce_daily_loss_halt
            and self.daily_realized_r <= -self.cfg.daily_loss_limit_r
        )
        self.state = EngineState.HALTED_DAILY_LIMIT if should_halt else EngineState.IDLE_SCANNING
        return SignalDecision(
            timestamp_et=bar.timestamp_et,
            symbol=self.cfg.symbol,
            state=self.state,
            action=OrderAction.EXIT_FULL,
            direction=d,
            reason_codes=[reason],
            limit_price=exit_px,
            qty=qty_closed,
            diagnostics={
                "trade_r": round(total_r, 3),
                "daily_r": round(self.daily_realized_r, 3),
                "bars_held": float(bars_held),
            },
        )

    def _manage_active_position(self, bar: Bar5m, f: dict[str, float]) -> SignalDecision:
        pos = self.position
        assert pos is not None
        pos.bars_held += 1
        pos.highest_high = max(pos.highest_high, bar.high)
        pos.lowest_low = min(pos.lowest_low, bar.low)

        # Priority 1: Mandatory End-of-Day Flatten
        if self._is_eod_flatten(bar.slot_hhmm):
            return self._close_position_r(bar.close, "EOD_FLATTEN", bar)

        # Priority 2: Hard Stop Hit (conservative intra-bar stop precedence)
        hit_stop = (
            (bar.low <= pos.current_stop)
            if pos.direction == Direction.LONG
            else (bar.high >= pos.current_stop)
        )
        if hit_stop:
            return self._close_position_r(pos.current_stop, "HARD_STOP_FILLED", bar)

        # Priority 3: Mode B Hybrid Partial Scale-Out (+1.5R) + Breakeven Floor
        if pos.effective_exit_mode == ExitMode.MODE_B_HYBRID_SCALP and not pos.partial_taken:
            raw_tgt = (
                (pos.entry_price + self.cfg.hybrid_partial_r * pos.initial_risk_per_unit)
                if pos.direction == Direction.LONG
                else (pos.entry_price - self.cfg.hybrid_partial_r * pos.initial_risk_per_unit)
            )
            tgt = self._round_tick(raw_tgt)
            hit_partial = (
                (bar.high >= tgt) if pos.direction == Direction.LONG else (bar.low <= tgt)
            )
            if hit_partial:
                scale_qty = self._floor_qty(pos.qty_initial * self.cfg.hybrid_partial_pct)
                pos.qty_remaining = round(pos.qty_initial - scale_qty, 8)
                pos.partial_taken = True
                pos.realized_r += (scale_qty / pos.qty_initial) * self.cfg.hybrid_partial_r
                pos.current_stop = (
                    max(pos.current_stop, pos.entry_price)
                    if pos.direction == Direction.LONG
                    else min(pos.current_stop, pos.entry_price)
                )
                partial_tag = f"HYBRID_PARTIAL_{self.cfg.hybrid_partial_r:g}R_FILLED"
                return SignalDecision(
                    timestamp_et=bar.timestamp_et,
                    symbol=self.cfg.symbol,
                    state=self.state,
                    action=OrderAction.SCALE_OUT_PARTIAL,
                    direction=pos.direction,
                    reason_codes=[partial_tag, "RUNNER_STOP_MOVED_TO_BE"],
                    limit_price=tgt,
                    stop_loss=pos.current_stop,
                    qty=scale_qty,
                    diagnostics={
                        "qty_remaining": pos.qty_remaining,
                        "locked_r": round(pos.realized_r, 3),
                        "hybrid_partial_r": self.cfg.hybrid_partial_r,
                    },
                )

        # Priority 4: Structural Thesis Invalidation (close back inside coil & opposite VWAP)
        invalidated = (
            (bar.close < pos.box_high and bar.close < f["vwap"])
            if pos.direction == Direction.LONG
            else (bar.close > pos.box_low and bar.close > f["vwap"])
        )
        if invalidated:
            return self._close_position_r(bar.close, "STRUCTURAL_THESIS_INVALIDATION", bar)

        # Priority 5: Wide Dead-Money Time Stop (disabled if dead_money_bars <= 0)
        cur_r = (
            (bar.close - pos.entry_price)
            if pos.direction == Direction.LONG
            else (pos.entry_price - bar.close)
        ) / pos.initial_risk_per_unit
        if (
            self.cfg.dead_money_bars > 0
            and not pos.partial_taken
            and pos.bars_held >= self.cfg.dead_money_bars
            and cur_r < self.cfg.dead_money_min_r
        ):
            return self._close_position_r(bar.close, "DEAD_MONEY_TIME_STOP", bar)

        # Priority 6: Monotonic Asymmetric Ratchet Stop Update
        old_stop = pos.current_stop
        if cur_r >= self.cfg.trail_activation_r or pos.partial_taken:
            if pos.direction == Direction.LONG:
                anchor = (
                    max(f["vwap"], f["upper_bound"])
                    if self.cfg.trail_use_bound_anchor
                    else f["vwap"]
                )
                vwap_bound = anchor - self.cfg.trail_vwap_buffer_atr * f["atr14"]
                chandelier = pos.highest_high - self.cfg.trail_chandelier_atr * f["atr14"]
                candidate = self._round_tick(max(vwap_bound, chandelier), "down")
                pos.current_stop = max(pos.current_stop, candidate)
            else:
                anchor = (
                    min(f["vwap"], f["lower_bound"])
                    if self.cfg.trail_use_bound_anchor
                    else f["vwap"]
                )
                vwap_bound = anchor + self.cfg.trail_vwap_buffer_atr * f["atr14"]
                chandelier = pos.lowest_low + self.cfg.trail_chandelier_atr * f["atr14"]
                candidate = self._round_tick(min(vwap_bound, chandelier), "up")
                pos.current_stop = min(pos.current_stop, candidate)

        if abs(pos.current_stop - old_stop) >= self.cfg.tick_size:
            return SignalDecision(
                timestamp_et=bar.timestamp_et,
                symbol=self.cfg.symbol,
                state=self.state,
                action=OrderAction.UPDATE_STOP,
                direction=pos.direction,
                reason_codes=["MONOTONIC_RATCHET_ADVANCE"],
                stop_loss=pos.current_stop,
                diagnostics={"cur_r": round(cur_r, 3), "vwap": round(f["vwap"], 4)},
            )

        return SignalDecision(
            timestamp_et=bar.timestamp_et,
            symbol=self.cfg.symbol,
            state=self.state,
            action=OrderAction.NO_ACTION,
            direction=pos.direction,
            reason_codes=["HOLD_ACTIVE_TREND"],
            stop_loss=pos.current_stop,
            diagnostics={"cur_r": round(cur_r, 3)},
        )

    # -------------------------------------------------------------------------
    # Main Event Entrypoint (Call Once Per Closed 5-Minute Bar)
    # -------------------------------------------------------------------------

    def on_bar_close(self, bar: Bar5m) -> SignalDecision:
        f = self._compute_features(bar)
        self._last_features = f

        # 0. Daily Loss Circuit Breaker
        if self.cfg.enforce_daily_loss_halt and (
            self.state == EngineState.HALTED_DAILY_LIMIT
            or self.daily_realized_r <= -self.cfg.daily_loss_limit_r
        ):
            self.state = EngineState.HALTED_DAILY_LIMIT
            return SignalDecision(
                bar.timestamp_et,
                self.cfg.symbol,
                self.state,
                OrderAction.HALT_SYSTEM,
                Direction.FLAT,
                ["DAILY_LOSS_CIRCUIT_BREAKER_ACTIVE"],
                diagnostics={"daily_r": round(self.daily_realized_r, 3)},
            )

        # 1. Active Position Management
        if self.state == EngineState.IN_POSITION and self.position is not None:
            return self._manage_active_position(bar, f)

        # 2. Pending Passive Retest Limit Order Lifecycle
        if self.state == EngineState.PENDING_RETEST_LIMIT and self.pending_order is not None:
            po = self.pending_order
            if self._is_eod_flatten(bar.slot_hhmm) or bar.is_news_blackout:
                self.pending_order = None
                self.state = EngineState.IDLE_SCANNING
                return SignalDecision(
                    bar.timestamp_et,
                    self.cfg.symbol,
                    self.state,
                    OrderAction.CANCEL_PENDING_LIMIT,
                    Direction.FLAT,
                    ["PASSIVE_RETEST_CANCELLED_SESSION_OR_NEWS"],
                )

            filled = (
                (bar.low <= po.limit_price)
                if po.direction == Direction.LONG
                else (bar.high >= po.limit_price)
            )
            if filled:
                stop_dist = abs(po.limit_price - po.initial_stop)
                qty = self._size_position(stop_dist)
                if qty < self.cfg.qty_step and self.cfg.ignore_min_equity_gate and stop_dist > 0:
                    qty = self.cfg.qty_step
                if stop_dist <= 0 or qty < self.cfg.qty_step:
                    self.pending_order = None
                    self.state = EngineState.IDLE_SCANNING
                    return SignalDecision(
                        bar.timestamp_et,
                        self.cfg.symbol,
                        self.state,
                        OrderAction.CANCEL_PENDING_LIMIT,
                        Direction.FLAT,
                        ["PASSIVE_RETEST_CANCELLED_INSUFFICIENT_EQUITY"],
                    )
                self.position = self._open_position(
                    po.direction,
                    po.limit_price,
                    po.initial_stop,
                    po.box_high,
                    po.box_low,
                    qty,
                    bar,
                )
                self.pending_order = None
                self.state = EngineState.IN_POSITION
                # Conservative intra-bar OCO stop check: if the same fill bar also slices
                # through the protective stop, settle immediately at initial_stop.
                same_bar_stop = (
                    (bar.low <= po.initial_stop)
                    if po.direction == Direction.LONG
                    else (bar.high >= po.initial_stop)
                )
                if same_bar_stop:
                    self.position.bars_held = 1
                    exit_dec = self._close_position_r(
                        po.initial_stop, "HARD_STOP_FILLED", bar
                    )
                    exit_dec.reason_codes.insert(0, "PASSIVE_RETEST_LIMIT_FILLED")
                    exit_dec.stop_loss = po.initial_stop
                    exit_dec.diagnostics["entry_price"] = po.limit_price
                    return exit_dec
                return SignalDecision(
                    bar.timestamp_et,
                    self.cfg.symbol,
                    self.state,
                    OrderAction.NO_ACTION,
                    po.direction,
                    ["PASSIVE_RETEST_LIMIT_FILLED"],
                    limit_price=po.limit_price,
                    stop_loss=po.initial_stop,
                    qty=qty,
                )

            po.bars_remaining -= 1
            if po.bars_remaining <= 0:
                self.pending_order = None
                self.state = EngineState.IDLE_SCANNING
                return SignalDecision(
                    bar.timestamp_et,
                    self.cfg.symbol,
                    self.state,
                    OrderAction.CANCEL_PENDING_LIMIT,
                    Direction.FLAT,
                    ["PASSIVE_RETEST_TTL_EXPIRED"],
                )
            return SignalDecision(
                bar.timestamp_et,
                self.cfg.symbol,
                self.state,
                OrderAction.NO_ACTION,
                po.direction,
                ["WAITING_PASSIVE_RETEST_FILL"],
            )

        # Warmup guard (minimum 21 bars for causal VCR & 20-bar volume SMA)
        if len(self.bars) < 21:
            return SignalDecision(
                bar.timestamp_et,
                self.cfg.symbol,
                self.state,
                OrderAction.NO_ACTION,
                Direction.FLAT,
                ["WARMUP_INSUFFICIENT_BARS"],
            )

        # =====================================================================
        # LAYER 1: SESSION, CATALYST & COST-TO-ATR REGIME GATE
        # =====================================================================
        reasons: list[str] = []
        if bar.is_half_day:
            reasons.append("GATE1_HALF_DAY_DISABLED")
        if bar.is_news_blackout:
            reasons.append("GATE1_MACRO_NEWS_BLACKOUT")
        if not self._in_allowed_window(bar.slot_hhmm):
            reasons.append("GATE1_OUTSIDE_SESSION_WINDOW")
        if bar.positive_gamma_pin:
            reasons.append("GATE1_POSITIVE_GAMMA_PIN_SUPPRESSED")
        if (
            self.cfg.asset_class == AssetClass.INDEX_FUTURES
            and "10:00" <= bar.slot_hhmm <= "10:59"
            and f["bound_mode"] < 0.5
        ):
            reasons.append("GATE1_10AM_REVERSAL_REQUIRES_NOISE_AREA")

        cost_to_atr = (
            bar.estimated_rt_cost_price / f["atr14_prev"] if f["atr14_prev"] > 0 else 1.0
        )
        if cost_to_atr > self.cfg.max_cost_to_atr:
            reasons.append(f"GATE1_COST_TO_ATR_EXCEEDED({cost_to_atr:.2%})")
        if (
            self.cfg.min_atr_pct_price > 0
            and bar.close > 0
            and (f["atr14_prev"] / bar.close) < self.cfg.min_atr_pct_price
        ):
            reasons.append("GATE1_MIN_VOLATILITY_NOT_MET")

        if self.cfg.require_atr_above_20d_median:
            atr_med: float | None = bar.atr14_20d_median
            if atr_med is None and len(self.session_atr14_history) >= 5:
                atr_med = median(self.session_atr14_history)
            if atr_med is not None and atr_med > 0 and f["atr14_prev"] < atr_med:
                reasons.append("GATE1_ATR_BELOW_20D_SESSION_MEDIAN")

        if reasons:
            return SignalDecision(
                bar.timestamp_et,
                self.cfg.symbol,
                self.state,
                OrderAction.NO_ACTION,
                Direction.FLAT,
                reasons,
                diagnostics={"cost_to_atr": round(cost_to_atr, 4)},
            )

        # =====================================================================
        # LAYER 2: PRE-BREAKOUT COMPRESSION COIL ("BUILDUP") VERIFICATION
        # =====================================================================
        or_coil_ok = (
            "09:35" <= bar.slot_hhmm <= "09:45"
            and self.opening_range_high is not None
            and self.opening_range_low is not None
            and (self.opening_range_high - self.opening_range_low) <= 1.5 * f["atr14_prev"]
        )
        compression_ok = (
            (f["vcr_prev"] <= self.cfg.max_vcr)
            or (f["chop14_prev"] >= self.cfg.min_chop14 and f["chop14"] < f["chop14_prev"])
            or or_coil_ok
        )
        if not compression_ok:
            return SignalDecision(
                bar.timestamp_et,
                self.cfg.symbol,
                self.state,
                OrderAction.NO_ACTION,
                Direction.FLAT,
                ["GATE2_NO_PRE_BREAKOUT_COMPRESSION"],
                diagnostics={
                    "vcr_prev": round(f["vcr_prev"], 3),
                    "chop14_prev": round(f["chop14_prev"], 2),
                },
            )

        # =====================================================================
        # LAYER 3: BAR-1 ORTHOGONAL IGNITION & LIQUIDITY-SWEEP INVALIDATION
        # =====================================================================
        long_sweep = (bar.high > f["box_high"]) and (bar.close <= f["box_high"])
        short_sweep = (bar.low < f["box_low"]) and (bar.close >= f["box_low"])
        if long_sweep or short_sweep:
            return SignalDecision(
                bar.timestamp_et,
                self.cfg.symbol,
                self.state,
                OrderAction.NO_ACTION,
                Direction.FLAT,
                ["GATE3_LIQUIDITY_SWEEP_ABSORPTION_VOID"],
            )

        long_clear = (
            (bar.close > f["box_high"])
            and (bar.close > f["vwap"])
            and (bar.close > f["upper_bound"])
        )
        short_clear = (
            (bar.close < f["box_low"])
            and (bar.close < f["vwap"])
            and (bar.close < f["lower_bound"])
        )
        if not (long_clear or short_clear):
            return SignalDecision(
                bar.timestamp_et,
                self.cfg.symbol,
                self.state,
                OrderAction.NO_ACTION,
                Direction.FLAT,
                ["GATE3_INSIDE_EQUILIBRIUM_OR_VWAP_MISALIGNED"],
            )

        cand_dir = Direction.LONG if long_clear else Direction.SHORT
        tr_mult = f["tr"] / f["atr14_prev"] if f["atr14_prev"] > 0 else 0.0
        close_ok = (
            (f["close_loc"] >= self.cfg.min_close_loc_pct)
            if cand_dir == Direction.LONG
            else (f["close_loc"] <= (1.0 - self.cfg.min_close_loc_pct))
        )
        if not (
            self.cfg.min_tr_atr_mult <= tr_mult <= self.cfg.max_tr_atr_mult
            and f["body_ratio"] >= self.cfg.min_body_ratio
            and close_ok
        ):
            return SignalDecision(
                bar.timestamp_et,
                self.cfg.symbol,
                self.state,
                OrderAction.NO_ACTION,
                Direction.FLAT,
                ["GATE3_DISPLACEMENT_CRITERIA_FAILED"],
                diagnostics={
                    "tr_mult": round(tr_mult, 3),
                    "body_ratio": round(f["body_ratio"], 3),
                },
            )

        enforce_volume_gate = bar.has_volume or not self.cfg.allow_ohlc_volume_fallback
        if enforce_volume_gate and f["rvol_bar"] < self.cfg.min_rvol_bar:
            return SignalDecision(
                bar.timestamp_et,
                self.cfg.symbol,
                self.state,
                OrderAction.NO_ACTION,
                Direction.FLAT,
                ["GATE3_INSUFFICIENT_RELATIVE_VOLUME"],
                diagnostics={"rvol_bar": round(f["rvol_bar"], 2)},
            )

        if self.cfg.require_footprint:
            fp_ok = (
                (
                    (bar.bar_delta or 0.0) > 0
                    and bar.stacked_buy_imbalances >= 3
                    and not bar.absorption_at_extreme
                )
                if cand_dir == Direction.LONG
                else (
                    (bar.bar_delta or 0.0) < 0
                    and bar.stacked_sell_imbalances >= 3
                    and not bar.absorption_at_extreme
                )
            )
            if not fp_ok:
                return SignalDecision(
                    bar.timestamp_et,
                    self.cfg.symbol,
                    self.state,
                    OrderAction.NO_ACTION,
                    Direction.FLAT,
                    ["GATE3_FOOTPRINT_IMBALANCE_UNCONFIRMED"],
                )

        if not (f["er10"] >= self.cfg.min_er10 and f["er10"] > f["er10_prev"]):
            return SignalDecision(
                bar.timestamp_et,
                self.cfg.symbol,
                self.state,
                OrderAction.NO_ACTION,
                Direction.FLAT,
                ["GATE3_EFFICIENCY_RATIO_TOO_CHOPPY"],
                diagnostics={
                    "er10": round(f["er10"], 3),
                    "er10_prev": round(f["er10_prev"], 3),
                },
            )

        # =====================================================================
        # LAYER 4: STOP GEOMETRY, COST-IN-R GATE & ORDER ROUTING
        # =====================================================================
        use_passive = (tr_mult > self.cfg.climax_tr_atr_mult) or self.cfg.maker_only_entry
        if cand_dir == Direction.LONG:
            raw_entry = (
                max(f["box_high"], bar.close - 0.35 * (bar.high - bar.low))
                if use_passive
                else (bar.close + self.cfg.max_marketable_slip_ticks * self.cfg.tick_size)
            )
            planned_entry = self._round_tick(raw_entry, "down" if use_passive else "up")
            struct_stop = f["box_low"] - self.cfg.coil_stop_buffer_atr * f["atr14_prev"]
            atr_stop = planned_entry - self.cfg.stop_atr_mult * f["atr14_prev"]
            initial_stop = self._round_tick(max(struct_stop, atr_stop), "down")
            stop_dist = planned_entry - initial_stop
        else:
            raw_entry = (
                min(f["box_low"], bar.close + 0.35 * (bar.high - bar.low))
                if use_passive
                else (bar.close - self.cfg.max_marketable_slip_ticks * self.cfg.tick_size)
            )
            planned_entry = self._round_tick(raw_entry, "up" if use_passive else "down")
            struct_stop = f["box_high"] + self.cfg.coil_stop_buffer_atr * f["atr14_prev"]
            atr_stop = planned_entry + self.cfg.stop_atr_mult * f["atr14_prev"]
            initial_stop = self._round_tick(min(struct_stop, atr_stop), "up")
            stop_dist = initial_stop - planned_entry

        if stop_dist <= 0:
            return SignalDecision(
                bar.timestamp_et,
                self.cfg.symbol,
                self.state,
                OrderAction.NO_ACTION,
                Direction.FLAT,
                ["GATE4_INVALID_STOP_GEOMETRY"],
            )

        cost_in_r = bar.estimated_rt_cost_price / stop_dist
        if cost_in_r > self.cfg.max_cost_in_r:
            return SignalDecision(
                bar.timestamp_et,
                self.cfg.symbol,
                self.state,
                OrderAction.NO_ACTION,
                Direction.FLAT,
                [f"GATE4_COST_IN_R_EXCEEDED({cost_in_r:.3f}R)"],
                diagnostics={"cost_in_r": round(cost_in_r, 4)},
            )

        qty = self._size_position(stop_dist)
        if qty < self.cfg.qty_step and self.cfg.ignore_min_equity_gate:
            qty = self.cfg.qty_step
        if qty < self.cfg.qty_step:
            return SignalDecision(
                bar.timestamp_et,
                self.cfg.symbol,
                self.state,
                OrderAction.NO_ACTION,
                Direction.FLAT,
                ["GATE4_INSUFFICIENT_EQUITY_FOR_MIN_UNIT"],
            )

        diag = {
            "tr_mult": round(tr_mult, 2),
            "rvol_bar": round(f["rvol_bar"], 2),
            "er10": round(f["er10"], 3),
            "vcr_prev": round(f["vcr_prev"], 3),
            "chop14": round(f["chop14"], 2),
            "cost_to_atr": round(cost_to_atr, 3),
            "cost_in_r": round(cost_in_r, 3),
            "max_cost_in_r": round(self.cfg.max_cost_in_r, 3),
            "atr14_prev": round(f["atr14_prev"], 6),
            "vwap": round(f["vwap"], 6),
            "upper_bound": round(f["upper_bound"], 6),
            "lower_bound": round(f["lower_bound"], 6),
            "bound_mode": f["bound_mode"],
            "box_high": round(f["box_high"], 6),
            "box_low": round(f["box_low"], 6),
            "body_ratio": round(f["body_ratio"], 3),
            "close_loc": round(f["close_loc"], 3),
            "has_volume": 1.0 if bar.has_volume else 0.0,
        }

        if use_passive:
            self.pending_order = PendingOrder(
                direction=cand_dir,
                limit_price=planned_entry,
                initial_stop=initial_stop,
                box_high=f["box_high"],
                box_low=f["box_low"],
                bars_remaining=max(1, self.cfg.passive_ttl_bars),
                trigger_bar_ts=bar.timestamp_et,
            )
            self.state = EngineState.PENDING_RETEST_LIMIT
            return SignalDecision(
                bar.timestamp_et,
                self.cfg.symbol,
                self.state,
                OrderAction.PLACE_PASSIVE_RETEST_LIMIT,
                cand_dir,
                ["VICE5_BAR1_PASSIVE_LIMIT_ROUTED"],
                limit_price=planned_entry,
                stop_loss=initial_stop,
                qty=qty,
                diagnostics=diag,
            )

        # Deterministic state tracking assumes fill near Bar-1 close; live EMS
        # should reconcile actual fill price back into ActivePosition.entry_price.
        fill_px = self._round_tick(bar.close)
        self.position = self._open_position(
            cand_dir,
            fill_px,
            initial_stop,
            f["box_high"],
            f["box_low"],
            qty,
            bar,
        )
        self.state = EngineState.IN_POSITION
        return SignalDecision(
            bar.timestamp_et,
            self.cfg.symbol,
            self.state,
            OrderAction.ENTER_MARKETABLE_LIMIT,
            cand_dir,
            ["VICE5_BAR1_IGNITION_CONFIRMED"],
            limit_price=planned_entry,
            stop_loss=initial_stop,
            qty=qty,
            diagnostics=diag,
        )


# =============================================================================
# ASSET-SPECIFIC CALIBRATION PRESETS (FROM REPORT MATRIX)
# =============================================================================

PRESET_CONFIGS: dict[str, AssetConfig] = {
    "US_EQUITY_SIP": AssetConfig(
        symbol="NVDA",
        asset_class=AssetClass.US_EQUITY,
        tick_size=0.01,
        point_value=1.0,
        qty_step=1.0,
        exit_mode=ExitMode.MODE_A_PURE_RATCHET,
        allowed_windows=(("09:35", "11:15"), ("13:30", "15:30")),
        eod_flatten_hhmm="15:55",
        require_footprint=False,
    ),
    "CME_NQ": AssetConfig(
        symbol="NQ",
        asset_class=AssetClass.INDEX_FUTURES,
        tick_size=0.25,
        point_value=20.0,
        qty_step=1.0,
        exit_mode=ExitMode.MODE_B_HYBRID_SCALP,
        allowed_windows=(("09:35", "11:15"), ("13:00", "15:30")),
        eod_flatten_hhmm="15:55",
        require_footprint=True,
    ),
    "CME_ES": AssetConfig(
        symbol="ES",
        asset_class=AssetClass.INDEX_FUTURES,
        tick_size=0.25,
        point_value=50.0,
        qty_step=1.0,
        exit_mode=ExitMode.MODE_B_HYBRID_SCALP,
        allowed_windows=(("09:35", "11:15"), ("13:00", "15:30")),
        eod_flatten_hhmm="15:55",
        require_footprint=True,
    ),
    "FX_EURUSD": AssetConfig(
        symbol="EURUSD",
        asset_class=AssetClass.FX_MAJOR,
        tick_size=0.00001,
        point_value=100_000.0,  # 1.0 standard lot
        qty_step=0.01,          # Micro-lot granularity
        exit_mode=ExitMode.MODE_B_HYBRID_SCALP,
        allowed_windows=(("08:00", "11:30"),),
        eod_flatten_hhmm="16:45",
        require_footprint=False,
    ),
    "CRYPTO_BTCUSDC_PERP": AssetConfig(
        symbol="BTCUSDC-PERP",
        asset_class=AssetClass.CRYPTO_PERP,
        tick_size=0.10,
        point_value=1.0,
        qty_step=0.001,
        exit_mode=ExitMode.MODE_B_HYBRID_SCALP,
        allowed_windows=(("08:00", "16:00"),),
        eod_flatten_hhmm="23:55",
        maker_only_entry=True,  # Avoids 5 bps taker drag on entry
        min_atr_pct_price=0.005,
        require_footprint=False,
    ),
}

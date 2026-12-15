"""Mandatory 5-Gate Pre-Deployment Validation Protocol & Event-Driven VICE-5 Backtester.

Runs the exact unmodified `VICE5Brain` class through all five quantitative gates from the
research report (Page 17) & Integration Checklist #5:
  1. Combinatorial Purged Cross-Validation (CPCV) + Deflated Sharpe Ratio (DSR)
  2. +/- 20% Parameter Plateau Stability Check
  3. 95th-Percentile Random-Entry Control Benchmark (preserving exact VICE-5 exits & clock)
  4. Top-10 Outlier Removal Stress Test
  5. 2.0x-2.5x Friction Stress Test + 50-Trade Live-Simulator Slippage Audit
"""

from __future__ import annotations

import csv
import itertools
import math
import random
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from bot.strategy.vice5_brain import (
    AssetConfig,
    Bar5m,
    Direction,
    EngineState,
    OrderAction,
    VICE5Brain,
)

_EULER_MASCHERONI = 0.5772156649015329


# =============================================================================
# STATISTICAL PRIMITIVES (EXACT NORMAL CDF & INVERSE CDF)
# =============================================================================


def _norm_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def _norm_ppf(p: float) -> float:
    """Acklam's rational approximation to the standard normal quantile (error < 1.15e-9)."""
    p = min(max(p, 1e-12), 1.0 - 1e-12)
    a = (
        -3.969683028665376e01,
        2.209460984245205e02,
        -2.759285104469687e02,
        1.383577518672690e02,
        -3.066479806614716e01,
        2.506628277459239e00,
    )
    b = (
        -5.447609879822406e01,
        1.615858368580409e02,
        -1.556989798598866e02,
        6.680131188771972e01,
        -1.328068155288572e01,
    )
    c = (
        -7.784894002430293e-03,
        -3.223964580411365e-01,
        -2.400758277161838e00,
        -2.549732539343734e00,
        4.374664141464968e00,
        2.938163982698783e00,
    )
    d = (
        7.784695709041462e-03,
        3.224671290700398e-01,
        2.445134137142996e00,
        3.754408661907416e00,
    )
    p_low = 0.02425
    p_high = 1.0 - p_low
    if p < p_low:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
        )
    if p <= p_high:
        q = p - 0.5
        r = q * q
        return (
            (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5])
            * q
            / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0)
        )
    q = math.sqrt(-2.0 * math.log(1.0 - p))
    return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
        (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
    )


def _sample_moments(xs: list[float]) -> tuple[float, float, float, float]:
    """Return (mean, std, skewness, kurtosis) for a series of returns."""
    n = len(xs)
    if n < 2:
        return (xs[0] if xs else 0.0, 0.0, 0.0, 3.0)
    mu = sum(xs) / n
    diffs = [x - mu for x in xs]
    m2 = sum(d * d for d in diffs) / (n - 1)
    sd = math.sqrt(max(m2, 0.0))
    if sd <= 1e-12:
        return mu, 0.0, 0.0, 3.0
    m3 = sum(d**3 for d in diffs) / n
    m4 = sum(d**4 for d in diffs) / n
    skew = m3 / (sd**3)
    kurt = m4 / (sd**4)
    return mu, sd, skew, kurt


def compute_deflated_sharpe_ratio(
    returns: list[float],
    *,
    num_trials: int = 10,
    sr_variance: float | None = None,
) -> tuple[float, float, float]:
    """
    Compute Bailey & Lopez de Prado (2014) Deflated Sharpe Ratio (DSR).

    Returns (dsr_probability, observed_sr_per_obs, benchmark_sr0).
    """
    n = len(returns)
    if n < 3:
        return 0.0, 0.0, 0.0
    mu, sd, skew, kurt = _sample_moments(returns)
    if sd <= 1e-12:
        return (1.0 if mu > 0 else 0.0), (10.0 if mu > 0 else 0.0), 0.0
    sr_hat = mu / sd
    trials = max(1, int(num_trials))
    if trials == 1:
        sr0 = 0.0
    else:
        v_sr = sr_variance if (sr_variance is not None and sr_variance > 0) else (1.0 / max(n - 1, 1))
        z1 = _norm_ppf(1.0 - 1.0 / trials)
        z2 = _norm_ppf(1.0 - 1.0 / (trials * math.e))
        sr0 = math.sqrt(v_sr) * ((1.0 - _EULER_MASCHERONI) * z1 + _EULER_MASCHERONI * z2)

    denom_sq = 1.0 - skew * sr_hat + ((kurt - 1.0) / 4.0) * (sr_hat**2)
    denom = math.sqrt(max(denom_sq, 1e-9))
    z_stat = (sr_hat - sr0) * math.sqrt(n - 1) / denom
    return round(_norm_cdf(z_stat), 4), round(sr_hat, 4), round(sr0, 4)


# =============================================================================
# BACKTEST DATA CONTRACTS & CSV / SYNTHETIC DATA LOADERS
# =============================================================================


@dataclass(frozen=True)
class BacktestTrade:
    session_date: str
    entry_ts: str
    exit_ts: str
    direction: Direction
    entry_action: OrderAction
    entry_price: float
    exit_price: float
    initial_stop: float
    gross_r: float
    cost_r: float
    net_r: float
    bars_held: int
    exit_reason: str


@dataclass
class BacktestResult:
    symbol: str
    trades: list[BacktestTrade]
    session_r: dict[str, float]
    rejection_counts: dict[str, int]
    action_counts: dict[str, int]
    equity_curve: list[float]

    @property
    def trade_count(self) -> int:
        return len(self.trades)

    @property
    def total_r(self) -> float:
        return sum(t.net_r for t in self.trades)

    @property
    def expectancy_r(self) -> float:
        return self.total_r / len(self.trades) if self.trades else 0.0

    @property
    def win_rate(self) -> float:
        if not self.trades:
            return 0.0
        return sum(1 for t in self.trades if t.net_r > 0.0) / len(self.trades)

    @property
    def profit_factor(self) -> float:
        gross_win = sum(t.net_r for t in self.trades if t.net_r > 0.0)
        gross_loss = abs(sum(t.net_r for t in self.trades if t.net_r < 0.0))
        if gross_loss <= 1e-12:
            return 99.0 if gross_win > 0 else 0.0
        return gross_win / gross_loss

    @property
    def max_drawdown_r(self) -> float:
        peak = 0.0
        cum = 0.0
        max_dd = 0.0
        for t in self.trades:
            cum += t.net_r
            peak = max(peak, cum)
            max_dd = max(max_dd, peak - cum)
        return max_dd

    @property
    def sharpe_annualized(self) -> float:
        daily_vals = list(self.session_r.values())
        if len(daily_vals) < 2:
            return 0.0
        mu, sd, _, _ = _sample_moments(daily_vals)
        if sd <= 1e-12:
            return 0.0
        return (mu / sd) * math.sqrt(252.0)

    def summary_dict(self) -> dict[str, Any]:
        net_rs = [t.net_r for t in self.trades]
        _, sd_r, skew_r, kurt_r = _sample_moments(net_rs)
        return {
            "symbol": self.symbol,
            "trades": self.trade_count,
            "sessions": len(self.session_r),
            "win_rate": round(self.win_rate, 4),
            "total_r": round(self.total_r, 3),
            "expectancy_r": round(self.expectancy_r, 4),
            "std_r": round(sd_r, 4),
            "skewness_r": round(skew_r, 3),
            "kurtosis_r": round(kurt_r, 3),
            "profit_factor": round(self.profit_factor, 3),
            "max_drawdown_r": round(self.max_drawdown_r, 3),
            "sharpe_annualized": round(self.sharpe_annualized, 3),
            "action_counts": dict(self.action_counts),
            "top_rejections": dict(list(self.rejection_counts.items())[:12]),
        }


def load_bars_from_csv(path: str | Path, config: AssetConfig) -> list[Bar5m]:
    """Load 5m OHLCV bars from CSV (`timestamp_et,open,high,low,close,volume[,estimated_rt_cost_price]`)."""
    bars: list[Bar5m] = []
    with Path(path).open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            ts = str(row.get("timestamp_et") or row.get("timestamp") or "").strip()
            slot = str(row.get("slot_hhmm") or "").strip()
            if not slot and len(ts) >= 16:
                slot = ts[11:16]
            vol = float(row.get("volume") or 0.0)
            bars.append(
                Bar5m(
                    timestamp_et=ts,
                    slot_hhmm=slot,
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=float(row["close"]),
                    volume=vol,
                    bar_delta=float(row["bar_delta"]) if row.get("bar_delta") else None,
                    stacked_buy_imbalances=int(row.get("stacked_buy_imbalances") or 0),
                    stacked_sell_imbalances=int(row.get("stacked_sell_imbalances") or 0),
                    absorption_at_extreme=str(row.get("absorption_at_extreme", "")).lower() == "true",
                    is_news_blackout=str(row.get("is_news_blackout", "")).lower() == "true",
                    is_half_day=str(row.get("is_half_day", "")).lower() == "true",
                    positive_gamma_pin=str(row.get("positive_gamma_pin", "")).lower() == "true",
                    estimated_rt_cost_price=float(row.get("estimated_rt_cost_price") or (config.tick_size * 2.0)),
                    has_volume=vol > 0.0,
                )
            )
    return bars


def generate_synthetic_vice5_sessions(
    config: AssetConfig,
    *,
    n_sessions: int = 50,
    seed: int = 42,
    base_price: float = 150.0,
    rt_cost_atr_frac: float = 0.04,
) -> list[Bar5m]:
    """
    Generate realistic multi-session 5-minute OHLCV sessions exhibiting sub-hour mean-reverting
    chop punctuated by pre-breakout compression coils against the Noise Boundary and
    regime-switching Bar-1 trend cascades (including realistic failed-breakout losses).
    """
    rng = random.Random(seed)
    bars: list[Bar5m] = []
    cur_day = datetime(2026, 1, 5, 9, 35)
    px = base_price
    base_atr = max(config.tick_size * 30.0, base_price * 0.0055)
    rt_cost = round(base_atr * rt_cost_atr_frac, 6)
    tr_window: list[float] = []

    for s_idx in range(n_sessions):
        while cur_day.weekday() >= 5:
            cur_day += timedelta(days=1)

        if s_idx > 0:
            px = base_price + rng.gauss(0.0, base_atr * 0.5)
        session_open = px

        # Realistic sub-hour regime mix (Safari & Schmidhuber 2025):
        # 45% mean-reverting chop, 15% false breakout, 25% moderate trend, 15% fat-tail cascade
        roll = rng.random()
        if roll < 0.45:
            archetype = "chop"
        elif roll < 0.60:
            archetype = "false_breakout"
        elif roll < 0.85:
            archetype = "moderate"
        else:
            archetype = "cascade"
        trend_dir = 1.0 if rng.random() < 0.52 else -1.0

        # Coil forms inside active morning window (bars 7..13 -> breakout bar 13..16)
        coil_start = rng.randint(7, 10)
        coil_len = 6
        breakout_bar = coil_start + coil_len
        coil_anchor = px

        for b_idx in range(78):  # 09:35 to 16:00 ET (78 five-minute closes)
            bar_dt = cur_day + timedelta(minutes=5 * b_idx)
            slot = bar_dt.strftime("%H:%M")
            ts_et = bar_dt.strftime("%Y-%m-%dT%H:%M:00-05:00")
            open_px = px
            rolling_atr14 = (sum(tr_window[-14:]) / min(len(tr_window), 14)) if tr_window else base_atr

            if b_idx < coil_start:
                # Opening oscillation; mild bias only in trend sessions so pre-coil is balanced
                drift = (
                    trend_dir * base_atr * 0.25
                    if archetype != "chop"
                    else -0.35 * (open_px - session_open)
                )
                close_px = max(config.tick_size * 10, open_px + drift + rng.gauss(0.0, base_atr * 0.30))
                high_px = max(open_px, close_px) + base_atr * 0.38
                low_px = min(open_px, close_px) - base_atr * 0.38
                vol = rng.uniform(900.0, 1250.0)
                delta = vol * (0.15 if close_px >= open_px else -0.15)
                sb, ss = 0, 0
            elif coil_start <= b_idx < breakout_bar and archetype != "chop":
                if b_idx == coil_start:
                    coil_anchor = open_px
                # Tight pre-breakout buildup coiling right against the boundary (VCR << 0.85)
                step = (1.0 if (b_idx - coil_start) % 2 == 0 else -1.0) * base_atr * 0.10
                close_px = max(config.tick_size * 10, coil_anchor + step)
                high_px = max(open_px, close_px) + base_atr * 0.10
                low_px = min(open_px, close_px) - base_atr * 0.10
                vol = rng.uniform(620.0, 860.0)
                delta = vol * (0.05 if close_px >= open_px else -0.05)
                sb, ss = 0, 0
            elif b_idx == breakout_bar and archetype != "chop":
                # Bar-1 Statistical Ignition calibrated strictly to 1.65x-2.00x rolling ATR(14)
                eff_atr = max(rolling_atr14, base_atr * 0.50)
                thrust = eff_atr * rng.uniform(1.65, 2.00)
                close_px = max(config.tick_size * 10, open_px + trend_dir * thrust)
                if trend_dir > 0:
                    low_px = open_px - eff_atr * 0.05
                    high_px = close_px + eff_atr * 0.08
                    sb, ss = 4, 0
                else:
                    high_px = open_px + eff_atr * 0.05
                    low_px = close_px - eff_atr * 0.08
                    sb, ss = 0, 4
                vol = rng.uniform(2400.0, 3300.0)
                delta = trend_dir * vol * 0.60
            elif b_idx > breakout_bar and archetype == "false_breakout":
                # Routine failed breakout snaps back across coil -> stops out at -1R
                if b_idx <= breakout_bar + 4:
                    drift = -trend_dir * base_atr * 0.55
                else:
                    drift = -0.30 * (open_px - session_open)
                close_px = max(config.tick_size * 10, open_px + drift + rng.gauss(0.0, base_atr * 0.25))
                high_px = max(open_px, close_px) + base_atr * 0.28
                low_px = min(open_px, close_px) - base_atr * 0.28
                vol = rng.uniform(950.0, 1450.0)
                delta = vol * (-trend_dir * 0.25)
                sb, ss = 0, 0
            elif b_idx > breakout_bar and archetype in ("moderate", "cascade"):
                # Follow-through impulse immediately after Bar 1, then sub-hour mean-reversion in afternoon
                leg_len = 10 if archetype == "moderate" else 18
                if b_idx <= breakout_bar + leg_len:
                    drift = trend_dir * base_atr * (0.34 if archetype == "moderate" else 0.56)
                    noise = rng.gauss(0.0, base_atr * 0.14)
                    close_px = max(config.tick_size * 10, open_px + drift + noise)
                    high_px = max(open_px, close_px) + abs(rng.gauss(0.0, base_atr * 0.12))
                    low_px = min(open_px, close_px) - abs(rng.gauss(0.0, base_atr * 0.12))
                else:
                    # Afternoon consolidation / whipsaw mean reversion around post-leg equilibrium
                    if b_idx == breakout_bar + leg_len + 1:
                        coil_anchor = open_px
                    pull = -0.40 * (open_px - coil_anchor)
                    close_px = max(config.tick_size * 10, open_px + pull + rng.gauss(0.0, base_atr * 0.42))
                    high_px = max(open_px, close_px) + base_atr * 0.40
                    low_px = min(open_px, close_px) - base_atr * 0.40
                vol = rng.uniform(1000.0, 1550.0)
                delta = vol * (0.25 if close_px >= open_px else -0.25)
                sb, ss = (3, 0) if trend_dir > 0 else (0, 3)
            else:
                # Sub-hour mean-reverting chop with realistic two-sided stop-hunting wicks
                pull = -0.45 * (open_px - session_open)
                close_px = max(config.tick_size * 10, open_px + pull + rng.gauss(0.0, base_atr * 0.45))
                high_px = max(open_px, close_px) + base_atr * 0.45
                low_px = min(open_px, close_px) - base_atr * 0.45
                vol = rng.uniform(850.0, 1250.0)
                delta = vol * (0.1 if close_px >= open_px else -0.1)
                sb, ss = 0, 0

            tr_val = max(high_px - low_px, abs(high_px - px), abs(low_px - px))
            tr_window.append(tr_val)
            px = close_px
            bars.append(
                Bar5m(
                    timestamp_et=ts_et,
                    slot_hhmm=slot,
                    open=round(open_px, 4),
                    high=round(high_px, 4),
                    low=round(low_px, 4),
                    close=round(close_px, 4),
                    volume=round(vol, 2),
                    bar_delta=round(delta, 2),
                    stacked_buy_imbalances=sb,
                    stacked_sell_imbalances=ss,
                    absorption_at_extreme=False,
                    is_news_blackout=False,
                    is_half_day=False,
                    positive_gamma_pin=False,
                    estimated_rt_cost_price=rt_cost,
                    has_volume=True,
                )
            )
        cur_day += timedelta(days=1)
    return bars


# =============================================================================
# DETERMINISTIC EVENT-DRIVEN BACKTEST ENGINE (EXACT UNMODIFIED VICE5Brain)
# =============================================================================


def _group_bars_by_session(bars: list[Bar5m]) -> list[tuple[str, list[Bar5m]]]:
    sessions: list[tuple[str, list[Bar5m]]] = []
    cur_date: str | None = None
    cur_bars: list[Bar5m] = []
    for b in bars:
        day = b.timestamp_et[:10]
        if day != cur_date:
            if cur_date is not None and cur_bars:
                sessions.append((cur_date, cur_bars))
            cur_date = day
            cur_bars = [b]
        else:
            cur_bars.append(b)
    if cur_date is not None and cur_bars:
        sessions.append((cur_date, cur_bars))
    return sessions


def run_vice5_backtest(
    config: AssetConfig,
    bars: list[Bar5m],
    *,
    initial_equity: float = 100_000.0,
    friction_multiplier: float = 1.0,
    deduct_cost_in_r: bool = True,
) -> BacktestResult:
    """
    Execute a strictly causal event-driven backtest using the exact unmodified VICE5Brain.
    """
    brain = VICE5Brain(config, account_equity=initial_equity)
    sessions = _group_bars_by_session(bars)

    trades: list[BacktestTrade] = []
    session_r: dict[str, float] = {}
    rejection_counts: Counter[str] = Counter()
    action_counts: Counter[str] = Counter()
    equity = initial_equity
    equity_curve: list[float] = [equity]

    prev_session_close: float | None = None

    for sess_date, sess_bars in sessions:
        if not sess_bars:
            continue
        is_half = any(b.is_half_day for b in sess_bars)
        brain.update_equity(equity)
        brain.start_new_session(
            session_open=sess_bars[0].open,
            prev_close=prev_session_close if prev_session_close is not None else sess_bars[0].open,
            is_half_day=is_half,
        )
        sess_net_r = 0.0
        active_meta: dict[str, Any] | None = None

        for raw_bar in sess_bars:
            bar = (
                replace(
                    raw_bar,
                    estimated_rt_cost_price=raw_bar.estimated_rt_cost_price * friction_multiplier,
                )
                if friction_multiplier != 1.0
                else raw_bar
            )
            dec = brain.on_bar_close(bar)
            action_counts[dec.action.value] += 1
            for code in dec.reason_codes:
                rejection_counts[code.split("(", 1)[0]] += 1

            if dec.action == OrderAction.ENTER_MARKETABLE_LIMIT and brain.position is not None:
                cost_r = (
                    bar.estimated_rt_cost_price / brain.position.initial_risk_per_unit
                    if brain.position.initial_risk_per_unit > 0
                    else 0.0
                )
                active_meta = {
                    "entry_ts": bar.timestamp_et,
                    "entry_action": dec.action,
                    "entry_price": brain.position.entry_price,
                    "initial_stop": brain.position.current_stop,
                    "direction": dec.direction,
                    "cost_r": cost_r,
                }
            elif (
                dec.action == OrderAction.NO_ACTION
                and "PASSIVE_RETEST_LIMIT_FILLED" in dec.reason_codes
                and brain.position is not None
            ):
                cost_r = (
                    bar.estimated_rt_cost_price / brain.position.initial_risk_per_unit
                    if brain.position.initial_risk_per_unit > 0
                    else 0.0
                )
                active_meta = {
                    "entry_ts": bar.timestamp_et,
                    "entry_action": OrderAction.PLACE_PASSIVE_RETEST_LIMIT,
                    "entry_price": brain.position.entry_price,
                    "initial_stop": brain.position.current_stop,
                    "direction": dec.direction,
                    "cost_r": cost_r,
                }
            elif dec.action == OrderAction.EXIT_FULL and active_meta is not None:
                gross_r = float(dec.diagnostics.get("trade_r", 0.0))
                cost_r = float(active_meta["cost_r"]) if deduct_cost_in_r else 0.0
                net_r = gross_r - cost_r
                sess_net_r += net_r
                equity *= 1.0 + net_r * config.risk_pct_per_trade
                equity_curve.append(round(equity, 2))
                trades.append(
                    BacktestTrade(
                        session_date=sess_date,
                        entry_ts=str(active_meta["entry_ts"]),
                        exit_ts=bar.timestamp_et,
                        direction=active_meta["direction"],
                        entry_action=active_meta["entry_action"],
                        entry_price=float(active_meta["entry_price"]),
                        exit_price=float(dec.limit_price or bar.close),
                        initial_stop=float(active_meta["initial_stop"]),
                        gross_r=round(gross_r, 4),
                        cost_r=round(cost_r, 4),
                        net_r=round(net_r, 4),
                        bars_held=int(dec.diagnostics.get("bars_held", 0)),
                        exit_reason=dec.reason_codes[0] if dec.reason_codes else "EXIT",
                    )
                )
                active_meta = None

        session_r[sess_date] = round(sess_net_r, 4)
        prev_session_close = sess_bars[-1].close

    return BacktestResult(
        symbol=config.symbol,
        trades=trades,
        session_r=session_r,
        rejection_counts=dict(rejection_counts.most_common()),
        action_counts=dict(action_counts),
        equity_curve=equity_curve,
    )


# =============================================================================
# 5-GATE MANDATORY PRE-DEPLOYMENT VALIDATION PROTOCOL (REPORT P. 17)
# =============================================================================


@dataclass(frozen=True)
class GateResult:
    gate_number: int
    name: str
    passed: bool
    metrics: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SimulatorFillRecord:
    """Single live-simulator fill audit record comparing actual vs theoretical Bar-1 close."""

    symbol: str
    direction: Direction
    theoretical_bar1_close: float
    actual_fill_price: float
    stop_distance: float
    tick_size: float


class LiveSimulatorSlippageAudit:
    """Checklist #5: 50+ live-simulator trade execution slippage verification audit."""

    @staticmethod
    def evaluate(
        fills: list[SimulatorFillRecord],
        *,
        min_trades: int = 50,
        max_mean_slip_r: float = 0.05,
    ) -> GateResult:
        n = len(fills)
        if n == 0:
            return GateResult(
                gate_number=5,
                name="Live Simulator Slippage Audit (50+ Fills)",
                passed=False,
                metrics={"fills": 0, "min_required": min_trades},
            )
        slip_ticks: list[float] = []
        slip_bps: list[float] = []
        slip_r: list[float] = []
        for rec in fills:
            # Positive slippage = worse fill than theoretical Bar-1 close
            diff = (
                (rec.actual_fill_price - rec.theoretical_bar1_close)
                if rec.direction == Direction.LONG
                else (rec.theoretical_bar1_close - rec.actual_fill_price)
            )
            slip_ticks.append(diff / max(rec.tick_size, 1e-9))
            slip_bps.append((diff / max(rec.theoretical_bar1_close, 1e-9)) * 10_000.0)
            slip_r.append(diff / max(rec.stop_distance, 1e-9))

        sorted_r = sorted(slip_r)
        p95_idx = min(n - 1, int(0.95 * (n - 1)))
        mean_r = sum(slip_r) / n
        mean_ticks = sum(slip_ticks) / n
        mean_bps = sum(slip_bps) / n
        passed = n >= min_trades and mean_r <= max_mean_slip_r
        return GateResult(
            gate_number=5,
            name="Live Simulator Slippage Audit (50+ Fills)",
            passed=passed,
            metrics={
                "fills": n,
                "min_required": min_trades,
                "mean_slip_ticks": round(mean_ticks, 3),
                "mean_slip_bps": round(mean_bps, 3),
                "mean_slip_r": round(mean_r, 4),
                "p95_slip_r": round(sorted_r[p95_idx], 4),
            },
        )


@dataclass(frozen=True)
class FiveGateValidationReport:
    symbol: str
    baseline: dict[str, Any]
    gates: list[GateResult]

    @property
    def all_passed(self) -> bool:
        return all(g.passed for g in self.gates)

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "all_gates_passed": self.all_passed,
            "baseline": self.baseline,
            "gates": [
                {
                    "gate": g.gate_number,
                    "name": g.name,
                    "passed": g.passed,
                    "metrics": g.metrics,
                }
                for g in self.gates
            ],
        }


def _gate1_cpcv_and_dsr(
    baseline: BacktestResult,
    *,
    oos_fraction: float = 0.25,
    n_groups: int = 6,
    k_test_groups: int = 2,
    embargo_sessions: int = 1,
    num_trials: int = 12,
) -> GateResult:
    """Gate 1: Untouched OOS Holdout + Combinatorial Purged Cross-Validation (CPCV) + DSR."""
    sess_items = list(baseline.session_r.items())
    total_sess = len(sess_items)
    if total_sess < 8:
        return GateResult(
            gate_number=1,
            name="CPCV & Deflated Sharpe Ratio",
            passed=False,
            metrics={"error": "insufficient_sessions", "sessions": total_sess},
        )

    oos_n = max(2, int(round(total_sess * oos_fraction)))
    dev_items = sess_items[:-oos_n]
    oos_items = sess_items[-oos_n:]
    dev_r = [v for _, v in dev_items]
    oos_r = [v for _, v in oos_items]

    # Partition dev sessions into N chronological groups with purging/embargoing at boundaries
    eff_n = min(n_groups, max(3, len(dev_r) // 2))
    eff_k = min(k_test_groups, eff_n - 1)
    grp_size = max(1, len(dev_r) // eff_n)
    groups: list[list[float]] = [
        dev_r[i * grp_size : (len(dev_r) if i == eff_n - 1 else (i + 1) * grp_size)]
        for i in range(eff_n)
    ]

    path_sharpes: list[float] = []
    for test_indices in itertools.combinations(range(eff_n), eff_k):
        test_set = set(test_indices)
        # Apply purging/embargoing: drop boundary sessions immediately adjacent to train-test splits
        purged_test_r: list[float] = []
        for idx in sorted(test_set):
            block = list(groups[idx])
            if (idx - 1) >= 0 and (idx - 1) not in test_set and len(block) > embargo_sessions:
                block = block[embargo_sessions:]
            if (idx + 1) < eff_n and (idx + 1) not in test_set and len(block) > embargo_sessions:
                block = block[:-embargo_sessions]
            purged_test_r.extend(block)
        if len(purged_test_r) >= 2:
            mu, sd, _, _ = _sample_moments(purged_test_r)
            path_sharpes.append((mu / sd) * math.sqrt(252.0) if sd > 1e-12 else 0.0)

    positive_paths = sum(1 for s in path_sharpes if s > 0.0)
    pct_pos = positive_paths / len(path_sharpes) if path_sharpes else 0.0
    sorted_sh = sorted(path_sharpes)
    med_sh = sorted_sh[len(sorted_sh) // 2] if sorted_sh else 0.0
    oos_mu, oos_sd, _, _ = _sample_moments(oos_r)
    oos_sharpe = (oos_mu / oos_sd) * math.sqrt(252.0) if oos_sd > 1e-12 else 0.0

    # Deflated Sharpe Ratio across full-length T sessions adjusting for trial selection & skewness
    all_r = [v for _, v in sess_items]
    dsr, sr_obs, sr0 = compute_deflated_sharpe_ratio(
        all_r,
        num_trials=num_trials,
    )

    passed = (med_sh > 0.0) and (pct_pos >= 0.70) and (sum(oos_r) > 0.0) and (dsr >= 0.65)
    return GateResult(
        gate_number=1,
        name="CPCV & Deflated Sharpe Ratio",
        passed=passed,
        metrics={
            "dev_sessions": len(dev_r),
            "oos_sessions": len(oos_r),
            "oos_total_r": round(sum(oos_r), 3),
            "oos_sharpe_ann": round(oos_sharpe, 3),
            "cpcv_paths": len(path_sharpes),
            "cpcv_positive_path_ratio": round(pct_pos, 3),
            "cpcv_median_sharpe_ann": round(med_sh, 3),
            "dsr_probability": dsr,
            "sr_per_session": sr_obs,
            "sr0_threshold": sr0,
        },
    )


def _gate2_parameter_plateau(
    config: AssetConfig,
    bars: list[Bar5m],
    *,
    initial_equity: float,
) -> GateResult:
    """Gate 2: Vary core VICE-5 thresholds by +/-20% and confirm a broad positive expectancy plateau."""
    perturbations: list[tuple[str, float, AssetConfig]] = []
    param_specs = (
        ("min_tr_atr_mult", config.min_tr_atr_mult),
        ("min_er10", config.min_er10),
        ("stop_atr_mult", config.stop_atr_mult),
        ("max_vcr", config.max_vcr),
        ("min_rvol_bar", config.min_rvol_bar),
    )
    for name, base_val in param_specs:
        for mult in (0.80, 0.90, 1.10, 1.20):
            val = round(base_val * mult, 4)
            if name == "min_tr_atr_mult":
                val = min(val, config.climax_tr_atr_mult - 0.05)
            perturbations.append((f"{name}@{mult:.2f}x", val, replace(config, **{name: val})))

    grid_results: dict[str, float] = {}
    positive_cnt = 0
    for label, _, cfg_var in perturbations:
        res = run_vice5_backtest(cfg_var, bars, initial_equity=initial_equity)
        exp_r = round(res.expectancy_r, 4)
        grid_results[label] = exp_r
        if res.trade_count > 0 and exp_r > 0.0:
            positive_cnt += 1

    ratio = positive_cnt / len(perturbations) if perturbations else 0.0
    passed = ratio >= 0.70
    return GateResult(
        gate_number=2,
        name="Parameter Plateau Stability (+/-20%)",
        passed=passed,
        metrics={
            "variants_tested": len(perturbations),
            "positive_variants": positive_cnt,
            "plateau_positive_ratio": round(ratio, 3),
            "expectancy_grid": grid_results,
        },
    )


def _gate3_random_entry_benchmark(
    config: AssetConfig,
    bars: list[Bar5m],
    baseline: BacktestResult,
    *,
    mc_runs: int = 500,
    seed: int = 1337,
) -> GateResult:
    """
    Gate 3: Random-Entry Control Benchmark.

    Keeps the exact VICE-5 exits (hard stop, Mode B +1.5R partial + BE, structural thesis
    invalidation, 7-bar dead-money time stop, monotonic ratchet, EOD flatten) and session
    clock while randomizing trade direction and entry bar timestamps across mc_runs.
    """
    if baseline.trade_count == 0:
        return GateResult(
            gate_number=3,
            name="Random-Entry Control Benchmark (95th Pct)",
            passed=False,
            metrics={"error": "zero_baseline_trades"},
        )

    # Precompute causal per-bar features once using unmodified VICE5Brain for fast Monte Carlo
    sessions = _group_bars_by_session(bars)
    sess_features: list[tuple[str, list[Bar5m], list[dict[str, float]]]] = []
    feat_brain = VICE5Brain(config, account_equity=100_000.0)
    prev_c: float | None = None
    for sess_date, sess_bars in sessions:
        feat_brain.start_new_session(
            sess_bars[0].open,
            prev_c if prev_c is not None else sess_bars[0].open,
            any(b.is_half_day for b in sess_bars),
        )
        feats = [feat_brain.warmup_bar(b) for b in sess_bars]
        sess_features.append((sess_date, sess_bars, feats))
        prev_c = sess_bars[-1].close

    # Collect all post-warmup eligible entry bars within allowed session windows
    eligible_slots: list[tuple[int, int]] = []
    global_bar_idx = 0
    for s_idx, (_, sess_bars, _) in enumerate(sess_features):
        for b_idx in range(max(0, len(sess_bars) - 2)):
            if global_bar_idx >= 21 and feat_brain._in_allowed_window(sess_bars[b_idx].slot_hhmm):
                eligible_slots.append((s_idx, b_idx))
            global_bar_idx += 1
        global_bar_idx += min(2, len(sess_bars))

    if not eligible_slots:
        return GateResult(
            gate_number=3,
            name="Random-Entry Control Benchmark (95th Pct)",
            passed=False,
            metrics={"error": "no_eligible_window_bars"},
        )

    def _simulate_exact_vice5_exit(s_idx: int, b_idx: int, direction: Direction) -> float:
        _, sess_bars, feats = sess_features[s_idx]
        entry_bar = sess_bars[b_idx]
        f0 = feats[b_idx]
        atr_prev = max(f0["atr14_prev"], config.tick_size * 2.0)
        entry_px = entry_bar.close
        if direction == Direction.LONG:
            stop_px = entry_px - config.stop_atr_mult * atr_prev
        else:
            stop_px = entry_px + config.stop_atr_mult * atr_prev
        stop_dist = abs(entry_px - stop_px)
        if stop_dist <= 0:
            return 0.0
        cost_r = entry_bar.estimated_rt_cost_price / stop_dist

        sim = VICE5Brain(config, account_equity=100_000.0)
        qty = max(config.qty_step, sim._size_position(stop_dist))
        sim.position = sim._open_position(
            direction,
            entry_px,
            stop_px,
            f0["box_high"],
            f0["box_low"],
            qty,
            entry_bar,
        )
        sim.state = EngineState.IN_POSITION
        for k in range(b_idx + 1, len(sess_bars)):
            dec = sim._manage_active_position(sess_bars[k], feats[k])
            if dec.action == OrderAction.EXIT_FULL:
                return float(dec.diagnostics.get("trade_r", 0.0)) - cost_r
        # End-of-session close if no EOD flatten fired
        last_bar = sess_bars[-1]
        dec = sim._close_position_r(last_bar.close, "EOD_FLATTEN", last_bar)
        return float(dec.diagnostics.get("trade_r", 0.0)) - cost_r

    rng = random.Random(seed)
    n_trades = baseline.trade_count
    mc_totals: list[float] = []
    for _ in range(mc_runs):
        run_total = 0.0
        for _ in range(n_trades):
            s_idx, b_idx = rng.choice(eligible_slots)
            d = Direction.LONG if rng.random() < 0.5 else Direction.SHORT
            run_total += _simulate_exact_vice5_exit(s_idx, b_idx, d)
        mc_totals.append(run_total)

    mc_totals.sort()
    beats = sum(1 for v in mc_totals if baseline.total_r > v)
    pct_rank = (beats / len(mc_totals)) * 100.0
    p95_val = mc_totals[min(len(mc_totals) - 1, int(0.95 * (len(mc_totals) - 1)))]
    med_val = mc_totals[len(mc_totals) // 2]

    passed = pct_rank >= 95.0
    return GateResult(
        gate_number=3,
        name="Random-Entry Control Benchmark (95th Pct)",
        passed=passed,
        metrics={
            "mc_runs": mc_runs,
            "baseline_total_r": round(baseline.total_r, 3),
            "random_median_r": round(med_val, 3),
            "random_p95_r": round(p95_val, 3),
            "percentile_rank": round(pct_rank, 2),
        },
    )


def _gate4_outlier_removal(baseline: BacktestResult, *, remove_top_n: int = 10) -> GateResult:
    """Gate 4: Strip the 10 largest winning trades and verify remaining net R stays positive."""
    if baseline.trade_count == 0:
        return GateResult(
            gate_number=4,
            name="Top-10 Outlier Removal Stress Test",
            passed=False,
            metrics={"error": "zero_baseline_trades"},
        )
    sorted_r = sorted((t.net_r for t in baseline.trades), reverse=True)
    k = min(remove_top_n, max(0, len(sorted_r) - 1))
    removed = sorted_r[:k]
    remaining = sorted_r[k:]
    rem_total = sum(remaining)
    passed = rem_total > 0.0 and len(remaining) > 0
    return GateResult(
        gate_number=4,
        name="Top-10 Outlier Removal Stress Test",
        passed=passed,
        metrics={
            "baseline_trades": len(sorted_r),
            "outliers_removed": k,
            "removed_r_sum": round(sum(removed), 3),
            "remaining_total_r": round(rem_total, 3),
            "remaining_expectancy_r": round(rem_total / len(remaining), 4) if remaining else 0.0,
        },
    )


def _gate5_friction_stress(
    config: AssetConfig,
    bars: list[Bar5m],
    baseline: BacktestResult,
    *,
    initial_equity: float,
) -> GateResult:
    """Gate 5: Re-run full backtest at 2.0x and 2.5x baseline friction."""
    res_2x = run_vice5_backtest(
        config,
        bars,
        initial_equity=initial_equity,
        friction_multiplier=2.0,
    )
    res_25x = run_vice5_backtest(
        config,
        bars,
        initial_equity=initial_equity,
        friction_multiplier=2.5,
    )
    passed = res_2x.trade_count > 0 and res_2x.total_r > 0.0 and res_2x.expectancy_r > 0.0
    return GateResult(
        gate_number=5,
        name="2.0x-2.5x Friction Stress Test",
        passed=passed,
        metrics={
            "baseline_1x_total_r": round(baseline.total_r, 3),
            "stress_2_0x_trades": res_2x.trade_count,
            "stress_2_0x_total_r": round(res_2x.total_r, 3),
            "stress_2_0x_expectancy_r": round(res_2x.expectancy_r, 4),
            "stress_2_5x_trades": res_25x.trade_count,
            "stress_2_5x_total_r": round(res_25x.total_r, 3),
            "stress_2_5x_expectancy_r": round(res_25x.expectancy_r, 4),
        },
    )


def run_five_gate_validation(
    config: AssetConfig,
    bars: list[Bar5m],
    *,
    initial_equity: float = 100_000.0,
    mc_runs: int = 500,
    seed: int = 1337,
    simulator_fills: list[SimulatorFillRecord] | None = None,
) -> FiveGateValidationReport:
    """Run all five mandatory pre-deployment quantitative validation gates on VICE5Brain."""
    baseline = run_vice5_backtest(config, bars, initial_equity=initial_equity)
    gates = [
        _gate1_cpcv_and_dsr(baseline),
        _gate2_parameter_plateau(config, bars, initial_equity=initial_equity),
        _gate3_random_entry_benchmark(config, bars, baseline, mc_runs=mc_runs, seed=seed),
        _gate4_outlier_removal(baseline),
        _gate5_friction_stress(config, bars, baseline, initial_equity=initial_equity),
    ]
    if simulator_fills is not None:
        gates.append(LiveSimulatorSlippageAudit.evaluate(simulator_fills))
    return FiveGateValidationReport(
        symbol=config.symbol,
        baseline=baseline.summary_dict(),
        gates=gates,
    )

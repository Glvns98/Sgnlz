"""Shared dataset loading, cohort taxonomy, pure-NumPy stats, and barrier evaluation."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from bot.backtest.optimizer import GroundTruthTimingData, build_ground_truth_transitions
from bot.config.settings import EngineSettings, SymbolProfile, load_settings

COHORT_REAL = "real_markets"
COHORT_STRUCTURED = "structured_synthetics"
COHORT_PRNG = "prng_synthetics"

_SUBMARKET_TO_COHORT = {
    "americas_OTC": COHORT_REAL,
    "asia_oceania_OTC": COHORT_REAL,
    "europe_OTC": COHORT_REAL,
    "non_stable_coin": COHORT_REAL,
    "metals": COHORT_REAL,
    "commodity_basket": COHORT_REAL,
    "major_pairs": COHORT_REAL,
    "minor_pairs": COHORT_REAL,
    "forex_basket": COHORT_REAL,
    "crash_index": COHORT_STRUCTURED,
    "random_daily": COHORT_STRUCTURED,
    "range_index": COHORT_STRUCTURED,
    "random_index": COHORT_PRNG,
    "step_index": COHORT_PRNG,
    "jump_index": COHORT_PRNG,
}

_SUBMARKET_TO_CLASS = {
    "americas_OTC": "otc_indices",
    "asia_oceania_OTC": "otc_indices",
    "europe_OTC": "otc_indices",
    "non_stable_coin": "crypto",
    "metals": "metals",
    "commodity_basket": "metals",
    "major_pairs": "fx_majors",
    "minor_pairs": "fx_minors",
    "forex_basket": "fx_baskets",
    "crash_index": "crash_boom",
    "random_daily": "daily_reset",
    "range_index": "range_break",
    "random_index": "vol_indices",
    "step_index": "step_indices",
    "jump_index": "jump_indices",
}

# Realistic institutional / retail CFD per-side M5 cost (0.5 * spread + slippage) in bps
_REALISTIC_PER_SIDE_CAP_BPS = {
    "otc_indices": 1.5,
    "crypto": 2.5,
    "metals": 1.5,
    "fx_majors": 0.6,
    "fx_minors": 1.1,
    "fx_baskets": 1.2,
}


@dataclass(frozen=True)
class SymbolDataset:
    """Loaded M5 OHLC dataset + taxonomy + split indices for one Deriv symbol."""

    symbol: str
    description: str
    market: str
    submarket: str
    cohort: str
    asset_class: str
    profile: SymbolProfile
    df: pd.DataFrame
    epoch: np.ndarray
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    n: int
    train_end: int
    val_end: int
    realistic_cost_bps_per_side: float
    legacy_cost_bps_per_side: float


def load_universe(
    cache_dir: str | Path = "data/study_5m_cache",
    profiles_csv: str | Path = "reports/symbol_5m_profiles.csv",
) -> tuple[EngineSettings, dict[str, SymbolDataset]]:
    """Load all cached 5m symbols with canonical submarkets and 55/15/30 chronological splits."""
    settings = load_settings("config/settings.yaml", "config/symbols.yaml", env_file=None)
    meta_map: dict[str, dict[str, str]] = {}
    p_csv = Path(profiles_csv)
    if p_csv.exists():
        meta_df = pd.read_csv(p_csv)
        for _, row in meta_df.iterrows():
            meta_map[str(row["symbol"])] = {
                "market": str(row["market"]),
                "submarket": str(row["submarket"]),
                "description": str(row["description"]),
            }

    datasets: dict[str, SymbolDataset] = {}
    for csv_path in sorted(Path(cache_dir).glob("*.csv")):
        sym = csv_path.stem
        if sym not in settings.symbols:
            continue
        prof = settings.symbols[sym]
        m_info = meta_map.get(sym, {})
        market = m_info.get("market", prof.market)
        submarket = m_info.get("submarket", prof.submarket)
        desc = m_info.get("description", prof.description)
        cohort = _SUBMARKET_TO_COHORT.get(submarket, COHORT_PRNG)
        asset_class = _SUBMARKET_TO_CLASS.get(submarket, "vol_indices")

        df = pd.read_csv(csv_path)
        n = len(df)
        train_end = int(n * 0.55)
        val_end = int(n * 0.70)

        legacy_side = float(prof.spread_bps + prof.slippage_bps)
        half_spread_side = 0.5 * float(prof.spread_bps) + 0.5 * float(prof.slippage_bps)
        if asset_class in _REALISTIC_PER_SIDE_CAP_BPS:
            realistic_side = min(half_spread_side, _REALISTIC_PER_SIDE_CAP_BPS[asset_class])
        else:
            realistic_side = half_spread_side

        datasets[sym] = SymbolDataset(
            symbol=sym,
            description=desc,
            market=market,
            submarket=submarket,
            cohort=cohort,
            asset_class=asset_class,
            profile=prof.model_copy(update={"market": market, "submarket": submarket}),
            df=df,
            epoch=df["epoch"].to_numpy(dtype=np.int64),
            open=df["open"].to_numpy(dtype=np.float64),
            high=df["high"].to_numpy(dtype=np.float64),
            low=df["low"].to_numpy(dtype=np.float64),
            close=df["close"].to_numpy(dtype=np.float64),
            n=n,
            train_end=train_end,
            val_end=val_end,
            realistic_cost_bps_per_side=realistic_side,
            legacy_cost_bps_per_side=legacy_side,
        )
    return settings, datasets


def chi2_5_sf(x: float) -> float:
    """Exact survival function P(chi^2_5 >= x) using erfc + closed-form half-integer term."""
    if not math.isfinite(x) or x <= 0.0:
        return 1.0
    t = math.sqrt(x / 2.0)
    val = math.erfc(t) + (2.0 / math.sqrt(math.pi)) * t * math.exp(-t * t) * (1.0 + (2.0 * t * t) / 3.0)
    return float(max(0.0, min(1.0, val)))


def ljung_box_q5(x: np.ndarray) -> tuple[float, float]:
    """Compute Ljung-Box Q(5) statistic and exact p-value under IID null."""
    n = len(x)
    if n < 20:
        return 0.0, 1.0
    xc = x - np.mean(x)
    denom = float(np.dot(xc, xc))
    if denom <= 1e-24:
        return 0.0, 1.0
    q = 0.0
    for k in range(1, 6):
        rk = float(np.dot(xc[:-k], xc[k:])) / denom
        q += (rk * rk) / (n - k)
    q *= n * (n + 2)
    return float(q), chi2_5_sf(q)


def variance_ratio(log_close: np.ndarray, k: int) -> float:
    """Lo-MacKinlay Variance Ratio VR(k) = Var(k-bar log return) / (k * Var(1-bar log return))."""
    if len(log_close) <= k + 2:
        return 1.0
    r1 = np.diff(log_close)
    v1 = float(np.var(r1, ddof=1))
    if v1 <= 1e-24:
        return 1.0
    rk = log_close[k:] - log_close[:-k]
    vk = float(np.var(rk, ddof=1))
    return float(vk / (k * v1))


def causal_tr(high: np.ndarray, low: np.ndarray, close: np.ndarray) -> np.ndarray:
    """True Range with bar-0 = high[0] - low[0] (strictly causal)."""
    n = len(close)
    tr = np.empty(n, dtype=np.float64)
    if n == 0:
        return tr
    tr[0] = max(0.0, high[0] - low[0])
    if n > 1:
        hl = high[1:] - low[1:]
        hc = np.abs(high[1:] - close[:-1])
        lc = np.abs(low[1:] - close[:-1])
        tr[1:] = np.maximum(hl, np.maximum(hc, lc))
    return tr


def causal_atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int = 14) -> np.ndarray:
    """Wilder-style / SMA causal ATR floored safely above numerical zero."""
    tr = causal_tr(high, low, close)
    atr = pd.Series(tr).rolling(window=period, min_periods=1).mean().to_numpy(dtype=np.float64)
    floor = np.maximum(close * 1e-5, 1e-9)
    return np.maximum(atr, floor)


def spearman_ic(x: np.ndarray, y: np.ndarray) -> float:
    """Tie-aware Spearman rank correlation using pure pandas/NumPy."""
    mask = np.isfinite(x) & np.isfinite(y)
    if mask.sum() < 20:
        return 0.0
    rx = pd.Series(x[mask]).rank(method="average").to_numpy(dtype=np.float64)
    ry = pd.Series(y[mask]).rank(method="average").to_numpy(dtype=np.float64)
    rx = rx - rx.mean()
    ry = ry - ry.mean()
    denom = math.sqrt(float(np.dot(rx, rx) * np.dot(ry, ry)))
    if denom <= 1e-18:
        return 0.0
    return float(np.dot(rx, ry) / denom)


def roc_auc_pure(y_true: np.ndarray, y_score: np.ndarray) -> float:
    """Exact ROC-AUC via Mann-Whitney U statistic on tie-averaged ranks."""
    mask = np.isfinite(y_true) & np.isfinite(y_score)
    yt = y_true[mask].astype(bool)
    ys = y_score[mask]
    n1 = int(yt.sum())
    n0 = int((~yt).sum())
    if n1 == 0 or n0 == 0:
        return 0.5
    ranks = pd.Series(ys).rank(method="average").to_numpy(dtype=np.float64)
    u1 = float(ranks[yt].sum()) - n1 * (n1 + 1) / 2.0
    return float(u1 / (n1 * n0))


def bootstrap_ci(values: np.ndarray, n_boot: int = 1000, seed: int = 42) -> tuple[float, float, float]:
    """Return (mean, lo95, hi95) via vectorized bootstrap resampling."""
    arr = np.asarray(values, dtype=np.float64)
    arr = arr[np.isfinite(arr)]
    n = len(arr)
    if n == 0:
        return 0.0, 0.0, 0.0
    mean_v = float(arr.mean())
    if n < 2:
        return mean_v, mean_v, mean_v
    rng = np.random.default_rng(seed)
    # Chunk bootstrap to keep memory tiny even for large n
    means = np.empty(n_boot, dtype=np.float64)
    chunk = 200
    for s in range(0, n_boot, chunk):
        m = min(chunk, n_boot - s)
        idx = rng.integers(0, n, size=(m, n))
        means[s : s + m] = arr[idx].mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return mean_v, float(lo), float(hi)


def build_zigzag_eval_ruler(ds: SymbolDataset) -> GroundTruthTimingData:
    """Build indicator-independent ZigZag transition ruler strictly for post-hoc evaluation."""
    return build_ground_truth_transitions(ds.df, atr_window=20, zigzag_mult=2.5, horizon_bars=12)


@dataclass
class BarrierTradeOutcome:
    """Outcome of a single causal barrier trade on M5 OHLC."""

    bar_idx: int
    direction: int  # +1 BUY, -1 SELL
    entry_style: str
    confidence: float
    entry_price: float
    risk_dist: float
    r_gross: float
    r_net_realistic: float
    r_net_legacy: float
    bars_held: int
    mfe_r: float
    mae_r: float
    imm_rev: bool
    short_lived_exhaustion: bool
    fwd_6b_r: float


def simulate_barrier_trades(
    open_arr: np.ndarray,
    high_arr: np.ndarray,
    low_arr: np.ndarray,
    close_arr: np.ndarray,
    sig_indices: np.ndarray,
    sig_dirs: np.ndarray,
    sig_risk_dists: np.ndarray,
    sig_styles: list[str],
    sig_confs: np.ndarray,
    *,
    tp_r: float = 1.5,
    sl_r: float = 1.0,
    max_hold: int = 36,
    realistic_cost_bps_side: float = 1.0,
    legacy_cost_bps_side: float = 3.0,
    non_overlapping: bool = True,
) -> list[BarrierTradeOutcome]:
    """Simulate strict causal intra-bar SL/TP trades with gap-through open fills & SL-first tie-break."""
    n = len(close_arr)
    outcomes: list[BarrierTradeOutcome] = []
    next_allowed_bar = 0

    for k in range(len(sig_indices)):
        i = int(sig_indices[k])
        if non_overlapping and i < next_allowed_bar:
            continue
        if i + 1 >= n:
            continue
        d = int(sig_dirs[k])
        ep = float(close_arr[i])
        rd = max(float(sig_risk_dists[k]), ep * 1e-5, 1e-9)

        stop_px = ep - sl_r * rd if d > 0 else ep + sl_r * rd
        tp_px = ep + tp_r * rd if d > 0 else ep - tp_r * rd

        # Immediate next-bar reversal check
        imm_rev = bool((close_arr[i + 1] - ep) * d < 0.0)
        idx6 = min(n - 1, i + 6)
        fwd_6b_r = float((close_arr[idx6] - ep) * d / rd)

        mfe_r = 0.0
        mae_r = 0.0
        exit_r_gross = 0.0
        exit_bar = min(n - 1, i + max_hold)
        closed = False

        # Short-lived exhaustion: reached < 0.5R MFE and either hit SL or reversed below -0.5R within 6 bars
        for j in range(i + 1, min(n, i + max_hold + 1)):
            o_j = float(open_arr[j])
            h_j = float(high_arr[j])
            l_j = float(low_arr[j])
            c_j = float(close_arr[j])

            if d > 0:
                fav = (h_j - ep) / rd
                adv = (l_j - ep) / rd
            else:
                fav = (ep - l_j) / rd
                adv = (ep - h_j) / rd
            if fav > mfe_r:
                mfe_r = fav
            if adv < mae_r:
                mae_r = adv

            # 1. Check gap-through SL at open
            if (d > 0 and o_j <= stop_px) or (d < 0 and o_j >= stop_px):
                exit_r_gross = (o_j - ep) * d / rd
                exit_bar = j
                closed = True
                break
            # 2. Conservative tie-breaking: SL checked BEFORE TP on the same bar
            sl_hit = (l_j <= stop_px) if d > 0 else (h_j >= stop_px)
            if sl_hit:
                exit_r_gross = -sl_r
                exit_bar = j
                closed = True
                break
            # 3. Check TP (gap-through open or intrabar)
            if (d > 0 and o_j >= tp_px) or (d < 0 and o_j <= tp_px):
                exit_r_gross = (o_j - ep) * d / rd
                exit_bar = j
                closed = True
                break
            tp_hit = (h_j >= tp_px) if d > 0 else (l_j <= tp_px)
            if tp_hit:
                exit_r_gross = tp_r
                exit_bar = j
                closed = True
                break

            if j == min(n - 1, i + max_hold):
                exit_r_gross = (c_j - ep) * d / rd
                exit_bar = j
                closed = True
                break

        if not closed:
            exit_r_gross = (float(close_arr[exit_bar]) - ep) * d / rd

        # Round-trip cost in R units
        cost_real_r = (2.0 * (realistic_cost_bps_side / 10000.0) * ep) / rd
        cost_leg_r = (2.0 * (legacy_cost_bps_side / 10000.0) * ep) / rd

        # Short-lived exhaustion definition: MFE < 0.50R and trade ends negative (or < 0.75R MFE and reversed <= 0 within 6 bars)
        end6_r = float((close_arr[min(n - 1, i + 6)] - ep) * d / rd)
        sle = bool((mfe_r < 0.50 and exit_r_gross < 0.0) or (mfe_r < 0.75 and end6_r <= -0.25))

        outcomes.append(
            BarrierTradeOutcome(
                bar_idx=i,
                direction=d,
                entry_style=sig_styles[k],
                confidence=float(sig_confs[k]),
                entry_price=ep,
                risk_dist=rd,
                r_gross=float(exit_r_gross),
                r_net_realistic=float(exit_r_gross - cost_real_r),
                r_net_legacy=float(exit_r_gross - cost_leg_r),
                bars_held=max(1, exit_bar - i),
                mfe_r=float(mfe_r),
                mae_r=float(mae_r),
                imm_rev=imm_rev,
                short_lived_exhaustion=sle,
                fwd_6b_r=fwd_6b_r,
            )
        )
        if non_overlapping:
            next_allowed_bar = exit_bar + 1

    return outcomes


def summarize_barrier_outcomes(
    outcomes: list[BarrierTradeOutcome],
    *,
    n_bars: int,
    timing_delays: list[float],
    early_35_flags: list[bool],
    early_50_flags: list[bool],
    cost_mode: str = "r_net_realistic",
    n_boot: int = 1000,
) -> dict[str, Any]:
    """Compute all 11+ quantitative validation metrics with bootstrap CIs."""
    n = len(outcomes)
    sessions = max(n_bars / 288.0, 1e-6)
    if n == 0:
        return {
            "trades": 0,
            "signals_per_session": 0.0,
            "win_rate": 0.0,
            "profit_factor": 0.0,
            "expectancy_r": 0.0,
            "exp_ci95": [0.0, 0.0],
            "avg_win_r": 0.0,
            "avg_loss_r": 0.0,
            "risk_reward": 0.0,
            "max_dd_r": 0.0,
            "max_consec_losses": 0,
            "imm_reversal_rate": 0.0,
            "short_lived_exhaustion_rate": 0.0,
            "median_delay_bars": None,
            "mean_delay_bars": None,
            "early_capture_35_pct": 0.0,
            "early_capture_50_pct": 0.0,
        }

    rs = np.array([getattr(o, cost_mode) for o in outcomes], dtype=np.float64)
    wins_mask = rs > 1e-9
    losses_mask = rs < -1e-9
    wins = int(wins_mask.sum())
    losses = int(losses_mask.sum())
    win_rate = wins / n
    gross_p = float(rs[wins_mask].sum()) if wins > 0 else 0.0
    gross_l = float(-rs[losses_mask].sum()) if losses > 0 else 0.0
    pf = min(9.99, gross_p / gross_l) if gross_l > 1e-9 else (9.99 if gross_p > 0 else 0.0)
    avg_win = float(rs[wins_mask].mean()) if wins > 0 else 0.0
    avg_loss = float(rs[losses_mask].mean()) if losses > 0 else 0.0
    rr = abs(avg_win / avg_loss) if abs(avg_loss) > 1e-9 else 0.0

    cum_r = np.cumsum(rs)
    peak_r = np.maximum.accumulate(np.insert(cum_r, 0, 0.0))[1:]
    max_dd_r = float((peak_r - cum_r).max()) if len(cum_r) > 0 else 0.0

    max_cl = cur_cl = 0
    for r in rs:
        if r < -1e-9:
            cur_cl += 1
            if cur_cl > max_cl:
                max_cl = cur_cl
        elif r > 1e-9:
            cur_cl = 0

    exp_mean, ci_lo, ci_hi = bootstrap_ci(rs, n_boot=n_boot, seed=42)
    imm_rev = float(np.mean([o.imm_rev for o in outcomes]))
    sle = float(np.mean([o.short_lived_exhaustion for o in outcomes]))

    return {
        "trades": n,
        "signals_per_session": round(n / sessions, 3),
        "win_rate": round(win_rate, 4),
        "profit_factor": round(pf, 4),
        "expectancy_r": round(exp_mean, 4),
        "exp_ci95": [round(ci_lo, 4), round(ci_hi, 4)],
        "avg_win_r": round(avg_win, 4),
        "avg_loss_r": round(avg_loss, 4),
        "risk_reward": round(rr, 4),
        "max_dd_r": round(max_dd_r, 2),
        "max_consec_losses": int(max_cl),
        "imm_reversal_rate": round(imm_rev, 4),
        "short_lived_exhaustion_rate": round(sle, 4),
        "median_delay_bars": round(float(np.median(timing_delays)), 2) if timing_delays else None,
        "mean_delay_bars": round(float(np.mean(timing_delays)), 2) if timing_delays else None,
        "early_capture_35_pct": round(float(np.mean(early_35_flags)), 4) if early_35_flags else 0.0,
        "early_capture_50_pct": round(float(np.mean(early_50_flags)), 4) if early_50_flags else 0.0,
    }

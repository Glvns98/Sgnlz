"""Step 2: 22-Feature Orthogonal Information-Content & Redundancy Audit (Train Split 0%-55%)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from bot.indicators.squeeze import SqueezeConfig, compute_squeeze_momentum
from bot.research.common import (
    COHORT_PRNG,
    COHORT_REAL,
    COHORT_STRUCTURED,
    build_zigzag_eval_ruler,
    causal_atr,
    load_universe,
    roc_auc_pure,
    spearman_ic,
)

FEATURE_NAMES: tuple[str, ...] = (
    # A. Trend & Kinematics
    "kalman_vel_z",
    "kalman_acc_z",
    "kalman_innov_z",
    "hma_slope_z",
    "hma_curv_z",
    "quad_slope_z",
    "quad_accel_z",
    "multiscale_align",
    "ker_12",
    # B. Momentum & Acceleration
    "roc_accel",
    "rsi_deriv",
    "macd_jerk",
    "sqz_mom_z",
    # C. Volatility & Change-Point
    "cusum_signed",
    "vol_expansion",
    "vol_delta",
    "dir_range_asym",
    # D. Price Action, Market Structure & Exhaustion
    "clv_impulse",
    "struct_bos",
    "sweep_reject",
    "overextension_z",
    "causal_vr_regime",
)


def _ema(arr: np.ndarray, period: int) -> np.ndarray:
    alpha = 2.0 / (period + 1.0)
    out = np.empty_like(arr, dtype=np.float64)
    out[0] = arr[0]
    for i in range(1, len(arr)):
        out[i] = alpha * arr[i] + (1.0 - alpha) * out[i - 1]
    return out


def _wma(arr: np.ndarray, period: int) -> np.ndarray:
    n = len(arr)
    out = np.copy(arr).astype(np.float64)
    if n < period or period < 2:
        return out
    w = np.arange(1, period + 1, dtype=np.float64)
    w /= w.sum()
    win = np.lib.stride_tricks.sliding_window_view(arr, window_shape=period)
    out[period - 1 :] = win @ w
    for i in range(1, period - 1):
        wi = np.arange(1, i + 2, dtype=np.float64)
        wi /= wi.sum()
        out[i] = float(np.dot(arr[: i + 1], wi))
    return out


def _hma(arr: np.ndarray, period: int = 9) -> np.ndarray:
    half_p = max(2, period // 2)
    sqrt_p = max(2, int(round(math.sqrt(period))))
    raw = 2.0 * _wma(arr, half_p) - _wma(arr, period)
    return _wma(raw, sqrt_p)


def _zlema(arr: np.ndarray, period: int) -> np.ndarray:
    lag = max(1, (period - 1) // 2)
    src = np.copy(arr)
    if len(arr) > lag:
        src[lag:] = 2.0 * arr[lag:] - arr[:-lag]
    return _ema(src, period)


def _quad_weights(window: int = 9) -> tuple[np.ndarray, np.ndarray]:
    """Closed-form OLS weights for quadratic y(t) = b0 + b1*u + b2*u^2 evaluated at u=0 (newest bar)."""
    # u = [-(W-1), ..., 0], so at newest bar u=0: dy/du|_{u=0} = b1, d2y/du2 = 2*b2
    u = np.arange(-(window - 1), 1, dtype=np.float64)
    X = np.column_stack([np.ones(window), u, u * u])
    pinv = np.linalg.pinv(X)  # (3, W)
    return pinv[1], 2.0 * pinv[2]


_QUAD_W1, _QUAD_W2 = _quad_weights(9)


def _kalman_3state(close: np.ndarray, park_var: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Causal 3-state constant-acceleration Kalman filter [pos, vel, acc]."""
    n = len(close)
    vel_z = np.zeros(n, dtype=np.float64)
    acc_z = np.zeros(n, dtype=np.float64)
    innov_z = np.zeros(n, dtype=np.float64)
    if n == 0:
        return vel_z, acc_z, innov_z

    # Transition matrix F with damped acceleration (0.75) to avoid runaway drift
    F = np.array([[1.0, 1.0, 0.5], [0.0, 1.0, 1.0], [0.0, 0.0, 0.75]], dtype=np.float64)
    FT = F.T

    x0 = float(close[0])
    x = np.array([x0, 0.0, 0.0], dtype=np.float64)
    r0 = max(float(park_var[0]), (x0 * 1e-4) ** 2, 1e-12)
    P = np.diag([r0, r0 * 0.25, r0 * 0.10])

    for i in range(n):
        c_i = float(close[i])
        r_t = max(float(park_var[i]), (c_i * 1e-4) ** 2, 1e-12)
        Q00 = 0.01 * r_t
        Q11 = 0.08 * r_t
        Q22 = 0.15 * r_t

        # Predict
        x_pred = F @ x
        P_pred = F @ P @ FT
        P_pred[0, 0] += Q00
        P_pred[1, 1] += Q11
        P_pred[2, 2] += Q22

        # Innovation (H = [1, 0, 0])
        y = c_i - x_pred[0]
        S = max(P_pred[0, 0] + r_t, 1e-18)
        innov_z[i] = y / math.sqrt(S)

        # Kalman gain K = P_pred[:, 0] / S
        k0 = P_pred[0, 0] / S
        k1 = P_pred[1, 0] / S
        k2 = P_pred[2, 0] / S

        x[0] = x_pred[0] + k0 * y
        x[1] = x_pred[1] + k1 * y
        x[2] = x_pred[2] + k2 * y

        # P = (I - K H) P_pred
        p00, p01, p02 = P_pred[0, 0], P_pred[0, 1], P_pred[0, 2]
        P[0, 0] = P_pred[0, 0] - k0 * p00
        P[0, 1] = P_pred[0, 1] - k0 * p01
        P[0, 2] = P_pred[0, 2] - k0 * p02
        P[1, 0] = P_pred[1, 0] - k1 * p00
        P[1, 1] = P_pred[1, 1] - k1 * p01
        P[1, 2] = P_pred[1, 2] - k1 * p02
        P[2, 0] = P_pred[2, 0] - k2 * p00
        P[2, 1] = P_pred[2, 1] - k2 * p01
        P[2, 2] = P_pred[2, 2] - k2 * p02

        vel_z[i] = x[1] / math.sqrt(max(P[1, 1], 1e-18))
        acc_z[i] = x[2] / math.sqrt(max(P[2, 2], 1e-18))

    return np.clip(vel_z, -6.0, 6.0), np.clip(acc_z, -6.0, 6.0), np.clip(innov_z, -6.0, 6.0)


def compute_22_features(
    open_p: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    df: pd.DataFrame | None = None,
) -> dict[str, np.ndarray]:
    """Compute all 22 strictly causal features over OHLC arrays."""
    n = len(close)
    atr = causal_atr(high, low, close, period=14)
    eps = np.maximum(close * 1e-5, 1e-9)

    # Parkinson bar variance in price^2 units for Kalman adaptive R_t
    hl_range = np.maximum(high - low, eps)
    park_bar_var = (hl_range * hl_range) / (4.0 * math.log(2.0))
    park_var = pd.Series(park_bar_var).rolling(14, min_periods=1).mean().to_numpy(dtype=np.float64)

    # 1-3: Kalman 3-state
    kal_v, kal_a, kal_i = _kalman_3state(close, park_var)

    # 4-5: HMA(9) slope & curvature
    hma9 = _hma(close, 9)
    hma_slope = np.zeros(n, dtype=np.float64)
    hma_curv = np.zeros(n, dtype=np.float64)
    if n > 1:
        hma_slope[1:] = (hma9[1:] - hma9[:-1]) / atr[1:]
    if n > 2:
        hma_curv[2:] = (hma9[2:] - 2.0 * hma9[1:-1] + hma9[:-2]) / atr[2:]

    # 6-7: Local Quadratic OLS (W=9)
    quad_s = np.zeros(n, dtype=np.float64)
    quad_a = np.zeros(n, dtype=np.float64)
    if n >= 9:
        win = np.lib.stride_tricks.sliding_window_view(close, window_shape=9)
        quad_s[8:] = (win @ _QUAD_W1) / atr[8:]
        quad_a[8:] = (win @ _QUAD_W2) / atr[8:]

    # 8: Multiscale ZLEMA(8) - ZLEMA(21)
    zl8 = _zlema(close, 8)
    zl21 = _zlema(close, 21)
    ms_align = np.tanh((zl8 - zl21) / (1.5 * atr))

    # 9: Kaufman Efficiency Ratio (12)
    abs_dc = np.abs(np.diff(close, prepend=close[0]))
    sum_abs = pd.Series(abs_dc).rolling(12, min_periods=1).sum().to_numpy(dtype=np.float64)
    net_dc = np.zeros(n, dtype=np.float64)
    if n > 12:
        net_dc[12:] = np.abs(close[12:] - close[:-12])
    ker_12 = np.clip(net_dc / np.maximum(sum_abs, eps), 0.0, 1.0)

    # 10: ROC Acceleration (3 vs 9)
    roc3 = np.zeros(n, dtype=np.float64)
    roc9 = np.zeros(n, dtype=np.float64)
    if n > 3:
        roc3[3:] = (close[3:] - close[:-3]) / (math.sqrt(3.0) * atr[3:])
    if n > 9:
        roc9[9:] = (close[9:] - close[:-9]) / (math.sqrt(9.0) * atr[9:])
    roc_acc = np.clip(roc3 - roc9, -6.0, 6.0)

    # 11: RSI(7) derivative
    dc = np.diff(close, prepend=close[0])
    up = np.maximum(dc, 0.0)
    dn = np.maximum(-dc, 0.0)
    # Wilder smoothing alpha=1/7
    avg_u = np.zeros(n, dtype=np.float64)
    avg_d = np.zeros(n, dtype=np.float64)
    a_rsi = 1.0 / 7.0
    for i in range(1, n):
        avg_u[i] = a_rsi * up[i] + (1.0 - a_rsi) * avg_u[i - 1]
        avg_d[i] = a_rsi * dn[i] + (1.0 - a_rsi) * avg_d[i - 1]
    rs = avg_u / np.maximum(avg_d, 1e-12)
    rsi7 = 100.0 - (100.0 / (1.0 + rs))
    rsi_deriv = np.zeros(n, dtype=np.float64)
    if n > 1:
        rsi_deriv[1:] = (rsi7[1:] - rsi7[:-1]) / 20.0

    # 12: Fast MACD(5,13,4) histogram jerk (2nd diff)
    macd_line = _ema(close, 5) - _ema(close, 13)
    macd_sig = _ema(macd_line, 4)
    macd_hist = macd_line - macd_sig
    macd_jerk = np.zeros(n, dtype=np.float64)
    if n > 2:
        macd_jerk[2:] = (macd_hist[2:] - 2.0 * macd_hist[1:-1] + macd_hist[:-2]) / atr[2:]

    # 13: Legacy Squeeze.pine val / range_ma
    if df is None:
        df = pd.DataFrame({"open": open_p, "high": high, "low": low, "close": close})
    sq_df = compute_squeeze_momentum(df, SqueezeConfig(), include_bands=True)
    sq_val = sq_df["val"].to_numpy(dtype=np.float64)
    sq_rma = sq_df["range_ma"].to_numpy(dtype=np.float64)
    sqz_mom = np.where(
        np.isfinite(sq_val) & np.isfinite(sq_rma) & (sq_rma > 1e-12),
        sq_val / np.maximum(sq_rma, 1e-12),
        0.0,
    )

    # 14: Two-sided decaying CUSUM on ATR-normalized bar returns
    z_ret = np.zeros(n, dtype=np.float64)
    if n > 1:
        z_ret[1:] = (close[1:] - close[:-1]) / atr[1:]
    cusum = np.zeros(n, dtype=np.float64)
    s_pos = 0.0
    s_neg = 0.0
    k_drift = 0.20
    for i in range(1, n):
        zi = float(z_ret[i])
        s_pos = max(0.0, 0.90 * s_pos + zi - k_drift)
        s_neg = max(0.0, 0.90 * s_neg - zi - k_drift)
        cusum[i] = max(-6.0, min(6.0, s_pos - s_neg))

    # 15-16: Garman-Klass vol expansion log(sigma5 / sigma24) and vol_delta
    log_hl = np.log(np.maximum(high, eps) / np.maximum(low, eps))
    log_co = np.log(np.maximum(close, eps) / np.maximum(open_p, eps))
    gk_var = np.maximum(0.5 * log_hl * log_hl - (2.0 * math.log(2.0) - 1.0) * log_co * log_co, 1e-14)
    sig5 = np.sqrt(pd.Series(gk_var).rolling(5, min_periods=1).mean().to_numpy(dtype=np.float64))
    sig24 = np.sqrt(pd.Series(gk_var).rolling(24, min_periods=1).mean().to_numpy(dtype=np.float64))
    vol_exp = np.clip(np.log(sig5 / np.maximum(sig24, 1e-12)), -3.0, 3.0)
    vol_delta = np.zeros(n, dtype=np.float64)
    if n > 2:
        vol_delta[2:] = vol_exp[2:] - vol_exp[:-2]

    # 17: Directional bar asymmetry
    dir_asym = np.clip((close - open_p) / atr, -5.0, 5.0)

    # 18: CLV impulse
    clv = ((2.0 * close - high - low) / hl_range) * np.minimum(2.0, hl_range / atr)

    # 19: Structural BOS (breakout beyond trailing 8-bar high/low)
    prev_h8 = pd.Series(high).shift(1).rolling(8, min_periods=1).max().to_numpy(dtype=np.float64)
    prev_l8 = pd.Series(low).shift(1).rolling(8, min_periods=1).min().to_numpy(dtype=np.float64)
    bos = np.zeros(n, dtype=np.float64)
    bull_bos = np.isfinite(prev_h8) & (close > prev_h8)
    bear_bos = np.isfinite(prev_l8) & (close < prev_l8)
    bos[bull_bos] = (close[bull_bos] - prev_h8[bull_bos]) / atr[bull_bos]
    bos[bear_bos] = -(prev_l8[bear_bos] - close[bear_bos]) / atr[bear_bos]
    bos = np.clip(bos, -5.0, 5.0)

    # 20: Liquidity sweep / failed-breakout rejection vs trailing 10-bar range
    prev_h10 = pd.Series(high).shift(1).rolling(10, min_periods=1).max().to_numpy(dtype=np.float64)
    prev_l10 = pd.Series(low).shift(1).rolling(10, min_periods=1).min().to_numpy(dtype=np.float64)
    sweep = np.zeros(n, dtype=np.float64)
    bear_swp = np.isfinite(prev_h10) & (high > prev_h10) & (close < prev_h10)
    bull_swp = np.isfinite(prev_l10) & (low < prev_l10) & (close > prev_l10)
    body_top = np.maximum(open_p, close)
    body_bot = np.minimum(open_p, close)
    sweep[bear_swp] -= (high[bear_swp] - body_top[bear_swp]) / atr[bear_swp]
    sweep[bull_swp] += (body_bot[bull_swp] - low[bull_swp]) / atr[bull_swp]
    sweep = np.clip(sweep, -5.0, 5.0)

    # 21: Overextension vs EMA(8)
    ema8 = _ema(close, 8)
    overext = np.clip((close - ema8) / atr, -6.0, 6.0)

    # 22: Causal rolling 120-bar Variance Ratio (VR_5 - 1)
    log_c = np.log(np.maximum(close, eps))
    r1 = np.diff(log_c, prepend=log_c[0])
    r5 = np.zeros(n, dtype=np.float64)
    if n > 5:
        r5[5:] = log_c[5:] - log_c[:-5]
    v1 = pd.Series(r1).rolling(120, min_periods=30).var(ddof=1).to_numpy(dtype=np.float64)
    v5 = pd.Series(r5).rolling(120, min_periods=30).var(ddof=1).to_numpy(dtype=np.float64)
    vr_reg = np.where(np.isfinite(v1) & np.isfinite(v5) & (v1 > 1e-16), (v5 / (5.0 * v1)) - 1.0, 0.0)
    vr_reg = np.clip(vr_reg, -0.6, 0.6)

    return {
        "kalman_vel_z": kal_v,
        "kalman_acc_z": kal_a,
        "kalman_innov_z": kal_i,
        "hma_slope_z": np.clip(hma_slope, -6.0, 6.0),
        "hma_curv_z": np.clip(hma_curv, -6.0, 6.0),
        "quad_slope_z": np.clip(quad_s, -6.0, 6.0),
        "quad_accel_z": np.clip(quad_a, -6.0, 6.0),
        "multiscale_align": ms_align,
        "ker_12": ker_12,
        "roc_accel": roc_acc,
        "rsi_deriv": np.clip(rsi_deriv, -5.0, 5.0),
        "macd_jerk": np.clip(macd_jerk, -5.0, 5.0),
        "sqz_mom_z": np.clip(sqz_mom, -6.0, 6.0),
        "cusum_signed": cusum,
        "vol_expansion": vol_exp,
        "vol_delta": np.clip(vol_delta, -3.0, 3.0),
        "dir_range_asym": dir_asym,
        "clv_impulse": np.clip(clv, -3.0, 3.0),
        "struct_bos": bos,
        "sweep_reject": sweep,
        "overextension_z": overext,
        "causal_vr_regime": vr_reg,
    }


def _ridge_r2_cv(X: np.ndarray, y: np.ndarray, alpha: float = 25.0) -> float:
    """In-train 2-split chronological cross-validated correlation for forward selection."""
    n = len(y)
    if n < 300 or X.shape[1] == 0:
        return 0.0
    # Chronological 2-train -> 1-val split inside 0..55%
    splits = [
        (slice(0, int(n * 0.6)), slice(int(n * 0.6), int(n * 0.8))),
        (slice(0, int(n * 0.8)), slice(int(n * 0.8), n)),
    ]
    preds_all = []
    ys_all = []
    p = X.shape[1]
    for tr_s, va_s in splits:
        X_tr, y_tr = X[tr_s], y[tr_s]
        X_va, y_va = X[va_s], y[va_s]
        mu = X_tr.mean(axis=0)
        sd = np.maximum(X_tr.std(axis=0), 1e-6)
        X_trs = (X_tr - mu) / sd
        X_vas = (X_va - mu) / sd
        ym = y_tr.mean()
        w = np.linalg.solve(X_trs.T @ X_trs + alpha * np.eye(p), X_trs.T @ (y_tr - ym))
        preds_all.append(ym + X_vas @ w)
        ys_all.append(y_va)
    yp = np.concatenate(preds_all)
    yt = np.concatenate(ys_all)
    return float(np.corrcoef(yp, yt)[0, 1]) if np.std(yp) > 1e-12 else 0.0


def run_feature_study() -> dict[str, Any]:
    _, universe = load_universe()
    out_dir = Path("reports/m5_research")
    out_dir.mkdir(parents=True, exist_ok=True)

    # Collect strictly Training Split (0%..55%) matrices per cohort and asset class
    cohort_buckets: dict[str, dict[str, list[np.ndarray]]] = {}
    target_keys = ("ret1", "ret3", "ret6", "ret12", "early_swing", "imm_rev")

    for ds in universe.values():
        feats = compute_22_features(ds.open, ds.high, ds.low, ds.close, ds.df)
        atr = causal_atr(ds.high, ds.low, ds.close, period=14)
        gt = build_zigzag_eval_ruler(ds)

        # Restrict strictly to train_end - 12 (zero leakage across val boundary)
        s0 = 45
        s1 = max(s0 + 10, ds.train_end - 12)
        c = ds.close
        a = atr

        ret1 = (c[s0 + 1 : s1 + 1] - c[s0:s1]) / a[s0:s1]
        ret3 = (c[s0 + 3 : s1 + 3] - c[s0:s1]) / a[s0:s1]
        ret6 = (c[s0 + 6 : s1 + 6] - c[s0:s1]) / a[s0:s1]
        ret12 = (c[s0 + 12 : s1 + 12] - c[s0:s1]) / a[s0:s1]

        # Early swing target: +1 if bar is inside first 35% of an active >=2.5 ATR bullish swing, -1 bearish, 0 else
        early_sw = np.where(
            (gt.active_dir[s0:s1] != 0) & (gt.prior_elapsed_frac[s0:s1] <= 0.35),
            gt.active_dir[s0:s1].astype(np.float64),
            0.0,
        )
        # Immediate reversal intensity: signed next-bar return vs current candle move
        cur_dir = np.sign(c[s0:s1] - ds.open[s0:s1])
        imm_rev = np.where(cur_dir != 0, np.where((ret1 * cur_dir) < 0, 1.0, 0.0), np.nan)

        X_mat = np.column_stack([feats[fname][s0:s1] for fname in FEATURE_NAMES])
        t_dict = {
            "ret1": ret1,
            "ret3": ret3,
            "ret6": ret6,
            "ret12": ret12,
            "early_swing": early_sw,
            "imm_rev": imm_rev,
        }

        for grp_name in (ds.cohort, ds.asset_class, "all"):
            bkt = cohort_buckets.setdefault(grp_name, {"X": [], **{k: [] for k in target_keys}})
            bkt["X"].append(X_mat)
            for k in target_keys:
                bkt[k].append(t_dict[k])

    def _analyze_group(grp_name: str) -> dict[str, Any]:
        bkt = cohort_buckets[grp_name]
        X = np.vstack(bkt["X"])
        targets = {k: np.concatenate(bkt[k]) for k in target_keys}

        # Pairwise Pearson correlation matrix & VIF on standardized X
        X_std = (X - X.mean(axis=0)) / np.maximum(X.std(axis=0), 1e-8)
        corr = np.corrcoef(X_std, rowvar=False)
        try:
            inv_corr = np.linalg.inv(corr + 1e-6 * np.eye(len(FEATURE_NAMES)))
            vifs = np.diag(inv_corr)
        except np.linalg.LinAlgError:
            vifs = np.ones(len(FEATURE_NAMES))

        # High-redundancy pairs (|r| >= 0.70)
        redundant_pairs = []
        for i in range(len(FEATURE_NAMES)):
            for j in range(i + 1, len(FEATURE_NAMES)):
                if abs(corr[i, j]) >= 0.70:
                    redundant_pairs.append(
                        {"f1": FEATURE_NAMES[i], "f2": FEATURE_NAMES[j], "corr": round(float(corr[i, j]), 4)}
                    )

        # Univariate ICs & Early-Swing AUCs
        # Subsample deterministically if >120k rows so Spearman rank is fast
        step = max(1, len(X) // 80000)
        Xs = X[::step]
        feat_rows = []
        for idx_f, fname in enumerate(FEATURE_NAMES):
            fv = Xs[:, idx_f]
            ic1 = spearman_ic(fv, targets["ret1"][::step])
            ic3 = spearman_ic(fv, targets["ret3"][::step])
            ic6 = spearman_ic(fv, targets["ret6"][::step])
            ic12 = spearman_ic(fv, targets["ret12"][::step])
            es = targets["early_swing"][::step]
            es_mask = es != 0
            auc_es = roc_auc_pure(es[es_mask] > 0, fv[es_mask]) if es_mask.sum() > 50 else 0.5
            # Unsigned magnitude vs |ret6| (volatility / expansion power)
            ic_abs6 = spearman_ic(np.abs(fv), np.abs(targets["ret6"][::step]))
            feat_rows.append(
                {
                    "feature": fname,
                    "vif": round(float(vifs[idx_f]), 2),
                    "ic_1b": round(ic1, 5),
                    "ic_3b": round(ic3, 5),
                    "ic_6b": round(ic6, 5),
                    "ic_12b": round(ic12, 5),
                    "ic_abs6": round(ic_abs6, 5),
                    "early_swing_auc": round(auc_es, 4),
                }
            )

        # Forward greedy selection on ret6 inside Train split (top 8 orthogonal features)
        selected_idx: list[int] = []
        remaining = list(range(len(FEATURE_NAMES)))
        y6 = targets["ret6"][::step]
        forward_trace = []
        for step_k in range(8):
            best_i = -1
            best_score = -999.0
            for cand in remaining:
                sc = _ridge_r2_cv(Xs[:, selected_idx + [cand]], y6)
                if sc > best_score:
                    best_score = sc
                    best_i = cand
            if best_i >= 0:
                selected_idx.append(best_i)
                remaining.remove(best_i)
                forward_trace.append(
                    {"step": step_k + 1, "added": FEATURE_NAMES[best_i], "cv_corr": round(best_score, 5)}
                )

        return {
            "n_train_bars": int(len(X)),
            "features": feat_rows,
            "redundant_pairs_ge_070": sorted(redundant_pairs, key=lambda d: -abs(d["corr"])),
            "forward_selection_ret6": forward_trace,
            "corr_matrix": np.round(corr, 3).tolist(),
        }

    groups_to_run = [COHORT_REAL, "otc_indices", "crypto", "metals", "fx_majors", "fx_minors", COHORT_STRUCTURED, COHORT_PRNG, "all"]
    report = {
        "feature_names": list(FEATURE_NAMES),
        "groups": {g: _analyze_group(g) for g in groups_to_run if g in cohort_buckets},
    }

    out_path = out_dir / "feature_orthogonality.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print("=== STEP 2: FEATURE ORTHOGONALITY & TRAIN IC (0%-55% SPLIT) ===")
    for g in (COHORT_REAL, "otc_indices", "fx_majors", "metals", "crypto", COHORT_STRUCTURED, COHORT_PRNG):
        if g not in report["groups"]:
            continue
        gdf = pd.DataFrame(report["groups"][g]["features"])
        print(f"\n--- Group: {g} (n={report['groups'][g]['n_train_bars']}) ---")
        print(gdf.sort_values("ic_6b", key=np.abs, ascending=False).head(12).to_string(index=False))
        print("  Forward selection (ret6):", report["groups"][g]["forward_selection_ret6"][:6])
        print("  Top redundant pairs:", report["groups"][g]["redundant_pairs_ge_070"][:5])
    print(f"\nSaved: {out_path}")
    return report


if __name__ == "__main__":
    run_feature_study()

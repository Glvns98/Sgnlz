"""Step 3b: 8-Model Comparative Signal-Generation Lab, Pareto Sweep, Regimes & Walk-Forward."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from bot.backtest.optimizer import GroundTruthTimingData
from bot.indicators.squeeze import SqueezeConfig
from bot.notifications.formatter import score_and_grade
from bot.research.audit_baseline import _extract_legacy_signals_vectorized
from bot.research.common import (
    COHORT_PRNG,
    COHORT_REAL,
    COHORT_STRUCTURED,
    BarrierTradeOutcome,
    SymbolDataset,
    build_zigzag_eval_ruler,
    causal_atr,
    load_universe,
    simulate_barrier_trades,
    summarize_barrier_outcomes,
)
from bot.research.feature_orthogonality import _ema, compute_22_features

ML_FEATURES: tuple[str, ...] = (
    "kalman_vel_z",
    "kalman_acc_z",
    "roc_accel",
    "cusum_signed",
    "vol_expansion",
    "vol_delta",
    "clv_impulse",
    "struct_bos",
    "sweep_reject",
    "overextension_z",
    "ext_12",
    "ker_12",
    "causal_vr_regime",
    "causal_persistence",
)


@dataclass
class SymbolContext:
    ds: SymbolDataset
    atr: np.ndarray
    feats: dict[str, np.ndarray]
    gt: GroundTruthTimingData
    regimes: np.ndarray
    m0_idx: np.ndarray
    m0_dirs: np.ndarray
    m0_risk: np.ndarray
    m0_styles: list[str]
    m0_confs: np.ndarray


def _add_causal_regime_features(ds: SymbolDataset, atr: np.ndarray, feats: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """Attach strictly causal ext_12 and 240-bar causal_persistence pi_t in [0, 1]."""
    c = ds.close
    n = ds.n
    ema12 = _ema(c, 12)
    ext_12 = np.clip((c - ema12) / atr, -5.0, 5.0)

    eps = np.maximum(c * 1e-5, 1e-9)
    log_c = np.log(np.maximum(c, eps))
    r1 = np.diff(log_c, prepend=log_c[0])
    r12 = np.zeros(n, dtype=np.float64)
    if n > 12:
        r12[12:] = log_c[12:] - log_c[:-12]

    s_r1 = pd.Series(r1)
    s_r12 = pd.Series(r12)
    v1 = s_r1.rolling(240, min_periods=40).var(ddof=1).to_numpy(dtype=np.float64)
    v12 = s_r12.rolling(240, min_periods=40).var(ddof=1).to_numpy(dtype=np.float64)
    vr12_roll = np.where(np.isfinite(v1) & np.isfinite(v12) & (v1 > 1e-16), v12 / (12.0 * v1), 1.0)

    r1_lag = s_r1.shift(1)
    ac1_roll = s_r1.rolling(240, min_periods=40).corr(r1_lag).fillna(0.0).to_numpy(dtype=np.float64)
    ac1_roll = np.where(np.isfinite(ac1_roll), ac1_roll, 0.0)

    logit_pi = np.clip(8.0 * (vr12_roll - 1.02) + 25.0 * ac1_roll, -10.0, 10.0)
    pi_t = 1.0 / (1.0 + np.exp(-logit_pi))

    out = dict(feats)
    out["ext_12"] = ext_12
    out["causal_persistence"] = pi_t
    return out


def _classify_causal_regimes(atr: np.ndarray, feats: dict[str, np.ndarray]) -> np.ndarray:
    """Classify each bar strictly causally into 6 evaluation regimes (0..5)."""
    n = len(atr)
    atr_s = pd.Series(atr)
    atr_p75 = atr_s.rolling(100, min_periods=20).quantile(0.75).bfill().to_numpy(dtype=np.float64)
    atr_p25 = atr_s.rolling(100, min_periods=20).quantile(0.25).bfill().to_numpy(dtype=np.float64)

    ker = feats["ker_12"]
    vexp = feats["vol_expansion"]
    vdelta = feats["vol_delta"]
    kal_v = np.abs(feats["kalman_vel_z"])
    kal_a = np.abs(feats["kalman_acc_z"])

    reg = np.full(n, 2, dtype=np.int8)  # 2: SIDEWAYS_CHOP
    sudden = (vdelta >= 0.25) & (kal_a >= 1.2)
    high_vol = (atr >= atr_p75) & (vexp >= 0.15)
    low_vol = (atr <= atr_p25) & (vexp <= -0.15)
    strong_tr = (ker >= 0.42) & (kal_v >= 1.25)
    weak_tr = (ker >= 0.22) & (kal_v >= 0.55)

    reg[weak_tr] = 1
    reg[strong_tr] = 0
    reg[low_vol] = 4
    reg[high_vol] = 3
    reg[sudden] = 5
    return reg


REGIME_NAMES = {
    0: "STRONG_TREND",
    1: "WEAK_DEVELOPING_TREND",
    2: "SIDEWAYS_CHOP",
    3: "HIGH_VOLATILITY",
    4: "LOW_VOLATILITY",
    5: "SUDDEN_TRANSITION",
}


@dataclass
class PureL2LogitModel:
    mu: np.ndarray
    sd: np.ndarray
    w_long: np.ndarray
    b_long: float
    w_short: np.ndarray
    b_short: float
    ridge_w: np.ndarray
    ridge_b: float


def _fit_l2_logit(Xs: np.ndarray, y: np.ndarray, l2: float = 40.0, max_iter: int = 12) -> tuple[np.ndarray, float]:
    n, p = Xs.shape
    Xb = np.column_stack([np.ones(n, dtype=np.float64), Xs])
    w = np.zeros(p + 1, dtype=np.float64)
    reg = np.eye(p + 1, dtype=np.float64) * l2
    reg[0, 0] = 1e-6
    for _ in range(max_iter):
        z = np.clip(Xb @ w, -20.0, 20.0)
        prob = 1.0 / (1.0 + np.exp(-z))
        wt = np.maximum(prob * (1.0 - prob), 1e-6)
        grad = Xb.T @ (prob - y) + reg @ w
        H = (Xb * wt[:, None]).T @ Xb + reg
        try:
            step = np.linalg.solve(H, grad)
        except np.linalg.LinAlgError:
            break
        w = w - step
        if float(np.max(np.abs(step))) < 1e-5:
            break
    return w[1:], float(w[0])


def _build_ml_matrix(feats: dict[str, np.ndarray]) -> np.ndarray:
    cols = [feats[name] for name in ML_FEATURES]
    vr = feats["causal_vr_regime"]
    pi = feats["causal_persistence"]
    roc_a = feats["roc_accel"]
    ext = feats["overextension_z"]
    cus = feats["cusum_signed"]
    cols.append(roc_a * vr)
    cols.append(ext * np.abs(ext))
    cols.append(pi * ext)
    cols.append(pi * cus)
    return np.column_stack(cols)


def fit_m7_on_slice(contexts: list[SymbolContext], start_frac: float = 0.0, end_frac: float = 0.55) -> PureL2LogitModel:
    X_list, y_long_list, y_short_list, y_ret_list = [], [], [], []
    for ctx in contexts:
        n = ctx.ds.n
        s0 = max(45, int(n * start_frac))
        s1 = max(s0 + 20, int(n * end_frac) - 7)
        X_raw = _build_ml_matrix(ctx.feats)[s0:s1]
        r6 = (ctx.ds.close[s0 + 6 : s1 + 6] - ctx.ds.close[s0:s1]) / ctx.atr[s0:s1]
        X_list.append(X_raw[::2])
        y_long_list.append((r6[::2] > 0.35).astype(np.float64))
        y_short_list.append((r6[::2] < -0.35).astype(np.float64))
        y_ret_list.append(np.clip(r6[::2], -4.0, 4.0))

    X_all = np.vstack(X_list)
    yl = np.concatenate(y_long_list)
    ys = np.concatenate(y_short_list)
    yr = np.concatenate(y_ret_list)

    mu = X_all.mean(axis=0)
    sd = np.maximum(X_all.std(axis=0), 1e-6)
    Xs = (X_all - mu) / sd

    wl, bl = _fit_l2_logit(Xs, yl, l2=45.0)
    ws, bs = _fit_l2_logit(Xs, ys, l2=45.0)
    p = Xs.shape[1]
    ym = float(yr.mean())
    rw = np.linalg.solve(Xs.T @ Xs + 80.0 * np.eye(p), Xs.T @ (yr - ym))
    return PureL2LogitModel(mu=mu, sd=sd, w_long=wl, b_long=bl, w_short=ws, b_short=bs, ridge_w=rw, ridge_b=ym)


def predict_m7_scores(model: PureL2LogitModel, feats: dict[str, np.ndarray]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    X = _build_ml_matrix(feats)
    Xs = (X - model.mu) / model.sd
    p_long = 1.0 / (1.0 + np.exp(-np.clip(Xs @ model.w_long + model.b_long, -15.0, 15.0)))
    p_short = 1.0 / (1.0 + np.exp(-np.clip(Xs @ model.w_short + model.b_short, -15.0, 15.0)))
    pred_r6 = model.ridge_b + Xs @ model.ridge_w
    return p_long, p_short, pred_r6


def compute_m6_v2_scores(f: dict[str, np.ndarray]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute M6_REGIME_KINEMATIC (ignition_score, pb_cont, exhaustion_pressure)."""
    kv = f["kalman_vel_z"]
    ka = f["kalman_acc_z"]
    cs = f["cusum_signed"]
    clv = f["clv_impulse"]
    swp = f["sweep_reject"]
    ext = f["overextension_z"]
    ext12 = f["ext_12"]
    ms = f["multiscale_align"]
    vd = f["vol_delta"]
    ve = f["vol_expansion"]
    pi = f["causal_persistence"]

    # Branch 1: Turn / Pullback Regime (mean-reverting / short-horizon fading M5 dynamics)
    stretch = 0.45 * np.tanh(ext12 / 1.3) + 0.30 * np.tanh(cs / 2.0) + 0.25 * ms
    turn = 0.45 * np.tanh(clv / 1.0) + 0.30 * np.tanh(swp / 0.7) + 0.25 * np.tanh(ka / 1.5)
    early_turn = -0.85 * stretch + 0.45 * turn
    pb_cont = 0.55 * np.tanh(kv / 1.5) - 0.75 * np.tanh(ext / 1.2) + 0.35 * np.tanh(clv / 1.0)
    score_turn_regime = 0.60 * early_turn + 0.40 * pb_cont

    # Branch 2: Persistent / Breakout Regime (positive serial correlation / trending M5 dynamics)
    fresh = np.exp(-0.45 * np.square(np.maximum(0.0, np.abs(ext) - 1.35)))
    vol_gate = np.clip(0.80 + 0.20 * np.tanh(vd / 0.30) + 0.15 * np.tanh(ve / 0.50), 0.60, 1.25)
    score_trend_regime = (0.45 * np.tanh(kv / 1.6) + 0.30 * np.tanh(ka / 1.4) + 0.25 * np.tanh(clv / 1.1)) * vol_gate * fresh

    ign_score = np.clip((1.0 - pi) * score_turn_regime + pi * score_trend_regime, -1.5, 1.5)

    sgn_v = np.sign(kv)
    exh_pressure = np.clip(
        0.50 * np.tanh(np.maximum(0.0, np.abs(ext12) - 1.1) / 1.2)
        + 0.30 * np.maximum(0.0, -sgn_v * np.tanh(ka / 1.2))
        + 0.20 * np.maximum(0.0, -sgn_v * np.tanh(swp / 0.6)),
        0.0,
        1.0,
    )
    return ign_score, pb_cont, exh_pressure


def _suppress_same_bar_runs(raw_dir: np.ndarray, raw_conf: np.ndarray, raw_styles: list[str], min_gap: int = 3) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[str]]:
    n = len(raw_dir)
    idxs, dirs, confs, styles = [], [], [], []
    last_bar, last_dir = -999, 0
    for i in range(45, n):
        d = int(raw_dir[i])
        if d == 0:
            continue
        if d != last_dir or (i - last_bar) >= min_gap:
            idxs.append(i)
            dirs.append(d)
            confs.append(float(raw_conf[i]))
            styles.append(raw_styles[i])
            last_bar, last_dir = i, d
    return (
        np.array(idxs, dtype=np.int32),
        np.array(dirs, dtype=np.int8),
        np.array(confs, dtype=np.float64),
        styles,
    )


def generate_model_signals(
    model_name: str,
    ctx: SymbolContext,
    threshold: float,
    ml_model: PureL2LogitModel | None = None,
    cal_bins: tuple[np.ndarray, np.ndarray] | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[str], np.ndarray]:
    if model_name == "M0_SGNLZ_BASELINE":
        return ctx.m0_idx, ctx.m0_dirs, ctx.m0_risk, ctx.m0_styles, ctx.m0_confs

    f = ctx.feats
    atr = ctx.atr
    close = ctx.ds.close
    open_p = ctx.ds.open
    n = ctx.ds.n
    stop_mult = ctx.ds.profile.atr_stop_multiple
    risk_dists_all = np.maximum(atr * stop_mult, close * 0.001)

    raw_dir = np.zeros(n, dtype=np.int8)
    raw_conf = np.zeros(n, dtype=np.float64)
    raw_styles = [""] * n
    min_gap = 2

    if model_name == "M1_KALMAN_KINEMATIC":
        kv, ka, ext = f["kalman_vel_z"], f["kalman_acc_z"], f["overextension_z"]
        prev_kv, prev_ka = np.concatenate([[0.0], kv[:-1]]), np.concatenate([[0.0], ka[:-1]])
        buy_ign = (kv >= threshold) & (prev_kv < threshold) & (ka > 0.15) & (ext <= 1.6)
        sell_ign = (kv <= -threshold) & (prev_kv > -threshold) & (ka < -0.15) & (ext >= -1.6)
        buy_cont = (kv > 0.35) & (ka >= threshold * 0.9) & (prev_ka < threshold * 0.5) & (ext <= 1.25)
        sell_cont = (kv < -0.35) & (ka <= -threshold * 0.9) & (prev_ka > -threshold * 0.5) & (ext >= -1.25)
        for i in range(45, n):
            if buy_ign[i]:
                raw_dir[i] = 1
                raw_styles[i] = "KALMAN_IGNITION"
                raw_conf[i] = min(0.95, 0.58 + 0.12 * min(abs(kv[i]), 2.5))
            elif sell_ign[i]:
                raw_dir[i] = -1
                raw_styles[i] = "KALMAN_IGNITION"
                raw_conf[i] = min(0.95, 0.58 + 0.12 * min(abs(kv[i]), 2.5))
            elif buy_cont[i]:
                raw_dir[i] = 1
                raw_styles[i] = "KALMAN_CONT"
                raw_conf[i] = min(0.90, 0.56 + 0.10 * min(abs(ka[i]), 2.5))
            elif sell_cont[i]:
                raw_dir[i] = -1
                raw_styles[i] = "KALMAN_CONT"
                raw_conf[i] = min(0.90, 0.56 + 0.10 * min(abs(ka[i]), 2.5))

    elif model_name == "M2_LOWLAG_CURVATURE":
        hs, hc, qa, ms, ker, ext = f["hma_slope_z"], f["hma_curv_z"], f["quad_accel_z"], f["multiscale_align"], f["ker_12"], f["overextension_z"]
        prev_hs = np.concatenate([[0.0], hs[:-1]])
        buy_turn = (hs >= threshold * 0.35) & (prev_hs < threshold * 0.35) & (hc > 0.05) & (qa > 0.0) & (ext <= 1.6)
        sell_turn = (hs <= -threshold * 0.35) & (prev_hs > -threshold * 0.35) & (hc < -0.05) & (qa < 0.0) & (ext >= -1.6)
        buy_cont = (ms > 0.25) & (hs > 0.10) & (hc >= threshold * 0.25) & (ker >= 0.20) & (ext <= 1.2)
        sell_cont = (ms < -0.25) & (hs < -0.10) & (hc <= -threshold * 0.25) & (ker >= 0.20) & (ext >= -1.2)
        for i in range(45, n):
            if buy_turn[i]:
                raw_dir[i] = 1
                raw_styles[i] = "QUAD_TURN"
                raw_conf[i] = min(0.95, 0.58 + 0.20 * min(abs(hs[i]), 1.5))
            elif sell_turn[i]:
                raw_dir[i] = -1
                raw_styles[i] = "QUAD_TURN"
                raw_conf[i] = min(0.95, 0.58 + 0.20 * min(abs(hs[i]), 1.5))
            elif buy_cont[i]:
                raw_dir[i] = 1
                raw_styles[i] = "HMA_CONT"
                raw_conf[i] = min(0.90, 0.56 + 0.18 * ker[i])
            elif sell_cont[i]:
                raw_dir[i] = -1
                raw_styles[i] = "HMA_CONT"
                raw_conf[i] = min(0.90, 0.56 + 0.18 * ker[i])

    elif model_name == "M3_MOMENTUM_ACCEL":
        ra, rdv, mj, ms, ext = f["roc_accel"], f["rsi_deriv"], f["macd_jerk"], f["multiscale_align"], f["overextension_z"]
        prev_ra = np.concatenate([[0.0], ra[:-1]])
        buy_mom = (ra >= threshold) & (prev_ra < threshold) & (rdv > 0.05) & (ext <= 1.5)
        sell_mom = (ra <= -threshold) & (prev_ra > -threshold) & (rdv < -0.05) & (ext >= -1.5)
        buy_cont = (ms > 0.20) & (ra > 0.20) & (mj > 0.05) & (ext <= 1.1)
        sell_cont = (ms < -0.20) & (ra < -0.20) & (mj < -0.05) & (ext >= -1.1)
        for i in range(45, n):
            if buy_mom[i]:
                raw_dir[i] = 1
                raw_styles[i] = "MOM_THRUST"
                raw_conf[i] = min(0.95, 0.58 + 0.14 * min(abs(ra[i]), 2.0))
            elif sell_mom[i]:
                raw_dir[i] = -1
                raw_styles[i] = "MOM_THRUST"
                raw_conf[i] = min(0.95, 0.58 + 0.14 * min(abs(ra[i]), 2.0))
            elif buy_cont[i]:
                raw_dir[i] = 1
                raw_styles[i] = "MACD_JERK_CONT"
                raw_conf[i] = min(0.90, 0.55 + 0.12 * min(abs(ra[i]), 2.0))
            elif sell_cont[i]:
                raw_dir[i] = -1
                raw_styles[i] = "MACD_JERK_CONT"
                raw_conf[i] = min(0.90, 0.55 + 0.12 * min(abs(ra[i]), 2.0))

    elif model_name == "M4_VOL_CUSUM_IGNITION":
        cs, vd, ve, clv, ext = f["cusum_signed"], f["vol_delta"], f["vol_expansion"], f["clv_impulse"], f["overextension_z"]
        prev_cs = np.concatenate([[0.0], cs[:-1]])
        buy_cu = (cs >= threshold) & (prev_cs < threshold) & ((vd > 0.0) | (ve > -0.25)) & (clv > 0.20) & (ext <= 1.8)
        sell_cu = (cs <= -threshold) & (prev_cs > -threshold) & ((vd > 0.0) | (ve > -0.25)) & (clv < -0.20) & (ext >= -1.8)
        buy_cont = (cs > 0.6) & (vd > 0.15) & (clv > 0.45) & (ext <= 1.3)
        sell_cont = (cs < -0.6) & (vd > 0.15) & (clv < -0.45) & (ext >= -1.3)
        for i in range(45, n):
            if buy_cu[i]:
                raw_dir[i] = 1
                raw_styles[i] = "CUSUM_IGNITION"
                raw_conf[i] = min(0.95, 0.58 + 0.10 * min(abs(cs[i]), 3.0))
            elif sell_cu[i]:
                raw_dir[i] = -1
                raw_styles[i] = "CUSUM_IGNITION"
                raw_conf[i] = min(0.95, 0.58 + 0.10 * min(abs(cs[i]), 3.0))
            elif buy_cont[i]:
                raw_dir[i] = 1
                raw_styles[i] = "VOL_REEXP_CONT"
                raw_conf[i] = min(0.90, 0.56 + 0.12 * min(abs(clv[i]), 2.0))
            elif sell_cont[i]:
                raw_dir[i] = -1
                raw_styles[i] = "VOL_REEXP_CONT"
                raw_conf[i] = min(0.90, 0.56 + 0.12 * min(abs(clv[i]), 2.0))

    elif model_name == "M5_PRICE_ACTION_MSS":
        bos, swp, clv, ms, ext = f["struct_bos"], f["sweep_reject"], f["clv_impulse"], f["multiscale_align"], f["overextension_z"]
        prev_bos = np.concatenate([[0.0], bos[:-1]])
        buy_swp = (swp >= threshold * 0.45) & (clv > 0.10)
        sell_swp = (swp <= -threshold * 0.45) & (clv < -0.10)
        buy_bos = (bos > 0.05) & (prev_bos <= 0.0) & (clv >= threshold * 0.5) & (ext <= 1.65)
        sell_bos = (bos < -0.05) & (prev_bos >= 0.0) & (clv <= -threshold * 0.5) & (ext >= -1.65)
        buy_pb = (ms > 0.25) & (close > open_p) & (clv >= threshold * 0.7) & (ext >= -0.8) & (ext <= 0.9)
        sell_pb = (ms < -0.25) & (close < open_p) & (clv <= -threshold * 0.7) & (ext <= 0.8) & (ext >= -0.9)
        for i in range(45, n):
            if buy_swp[i]:
                raw_dir[i] = 1
                raw_styles[i] = "SWEEP_REVERSAL"
                raw_conf[i] = min(0.95, 0.60 + 0.15 * min(abs(swp[i]), 2.0))
            elif sell_swp[i]:
                raw_dir[i] = -1
                raw_styles[i] = "SWEEP_REVERSAL"
                raw_conf[i] = min(0.95, 0.60 + 0.15 * min(abs(swp[i]), 2.0))
            elif buy_bos[i]:
                raw_dir[i] = 1
                raw_styles[i] = "MICRO_BOS"
                raw_conf[i] = min(0.92, 0.58 + 0.15 * min(abs(clv[i]), 2.0))
            elif sell_bos[i]:
                raw_dir[i] = -1
                raw_styles[i] = "MICRO_BOS"
                raw_conf[i] = min(0.92, 0.58 + 0.15 * min(abs(clv[i]), 2.0))
            elif buy_pb[i]:
                raw_dir[i] = 1
                raw_styles[i] = "PA_PULLBACK_CONT"
                raw_conf[i] = min(0.88, 0.56 + 0.10 * min(abs(clv[i]), 2.0))
            elif sell_pb[i]:
                raw_dir[i] = -1
                raw_styles[i] = "PA_PULLBACK_CONT"
                raw_conf[i] = min(0.88, 0.56 + 0.10 * min(abs(clv[i]), 2.0))

    elif model_name == "M6_REGIME_KINEMATIC":
        min_gap = 3
        ign_score, pb_cont, _ = compute_m6_v2_scores(f)
        prev_ign = np.concatenate([[0.0], ign_score[:-1]])
        prev_pb = np.concatenate([[0.0], pb_cont[:-1]])
        ms = f["multiscale_align"]
        swp = f["sweep_reject"]
        ext12 = f["ext_12"]
        pb_th = 0.85 * threshold

        for i in range(45, n):
            sc = float(ign_score[i])
            psc = float(prev_ign[i])
            pb = float(pb_cont[i])
            ppb = float(prev_pb[i])
            d_i = 0
            st_i = ""
            raw_strength = abs(sc)

            if sc >= threshold and psc < threshold:
                d_i = 1
                if swp[i] >= 0.25:
                    st_i = "SWEEP_REVERSAL"
                elif ext12[i] <= -0.8:
                    st_i = "EXHAUSTION_TURN"
                else:
                    st_i = "EARLY_IGNITION"
            elif sc <= -threshold and psc > -threshold:
                d_i = -1
                if swp[i] <= -0.25:
                    st_i = "SWEEP_REVERSAL"
                elif ext12[i] >= 0.8:
                    st_i = "EXHAUSTION_TURN"
                else:
                    st_i = "EARLY_IGNITION"
            elif ms[i] >= 0.20 and pb >= pb_th and ppb < pb_th:
                d_i = 1
                st_i = "PULLBACK_RESUMPTION"
                raw_strength = max(abs(sc), abs(pb))
            elif ms[i] <= -0.20 and pb <= -pb_th and ppb > -pb_th:
                d_i = -1
                st_i = "PULLBACK_RESUMPTION"
                raw_strength = max(abs(sc), abs(pb))

            if d_i != 0:
                raw_dir[i] = d_i
                raw_styles[i] = st_i
                if cal_bins is not None:
                    edges, probs = cal_bins
                    raw_conf[i] = float(np.interp(raw_strength, edges, probs))
                else:
                    raw_conf[i] = min(0.96, 0.54 + 0.36 * min(raw_strength, 1.15))

    elif model_name == "M7_WALKFORWARD_ML":
        assert ml_model is not None
        min_gap = 3
        p_long, p_short, pred_r6 = predict_m7_scores(ml_model, f)
        edge_long = p_long - p_short
        prev_edge = np.concatenate([[0.0], edge_long[:-1]])
        for i in range(45, n):
            el = float(edge_long[i])
            pel = float(prev_edge[i])
            if el >= threshold and pel < threshold and pred_r6[i] > 0.0:
                raw_dir[i] = 1
                raw_styles[i] = "ML_IGNITION" if abs(f["overextension_z"][i]) < 1.2 else "ML_CONT"
                raw_conf[i] = float(np.clip(0.52 + 1.8 * el, 0.52, 0.96))
            elif -el >= threshold and -pel < threshold and pred_r6[i] < 0.0:
                raw_dir[i] = -1
                raw_styles[i] = "ML_IGNITION" if abs(f["overextension_z"][i]) < 1.2 else "ML_CONT"
                raw_conf[i] = float(np.clip(0.52 + 1.8 * (-el), 0.52, 0.96))

    idxs, dirs, confs, styles = _suppress_same_bar_runs(raw_dir, raw_conf, raw_styles, min_gap=min_gap)
    rdist = risk_dists_all[idxs] if len(idxs) > 0 else np.array([], dtype=np.float64)
    return idxs, dirs, rdist, styles, confs


def _fit_m6_val_calibration(contexts: list[SymbolContext], threshold: float) -> tuple[np.ndarray, np.ndarray]:
    """Fit monotonic 5-bin score-to-grade probability curve strictly on Validation (55%-70%) Real Markets."""
    strengths: list[float] = []
    wins: list[float] = []
    for ctx in contexts:
        if ctx.ds.cohort != COHORT_REAL:
            continue
        ign, pb, _ = compute_m6_v2_scores(ctx.feats)
        idxs, dirs, rdist, _, _ = generate_model_signals("M6_REGIME_KINEMATIC", ctx, threshold)
        mk = (idxs >= ctx.ds.train_end) & (idxs < ctx.ds.val_end)
        outs = simulate_barrier_trades(
            ctx.ds.open, ctx.ds.high, ctx.ds.low, ctx.ds.close,
            idxs[mk], dirs[mk], rdist[mk], ["CAL"] * int(mk.sum()), np.ones(int(mk.sum())),
            tp_r=1.5, sl_r=1.0, max_hold=36,
            realistic_cost_bps_side=ctx.ds.realistic_cost_bps_per_side,
            legacy_cost_bps_side=ctx.ds.legacy_cost_bps_per_side,
            non_overlapping=True,
        )
        for o in outs:
            strengths.append(float(max(abs(ign[o.bar_idx]), abs(pb[o.bar_idx]))))
            wins.append(1.0 if o.r_gross > 0 else 0.0)

    if len(strengths) < 50:
        return np.array([0.4, 0.6, 0.8, 1.0, 1.2]), np.array([0.58, 0.66, 0.74, 0.82, 0.90])

    s_arr = np.array(strengths)
    w_arr = np.array(wins)
    qs = np.quantile(s_arr, [0.10, 0.30, 0.50, 0.70, 0.90])
    bin_probs = []
    edges_q = np.quantile(s_arr, [0.0, 0.2, 0.4, 0.6, 0.8, 1.0])
    for b in range(5):
        m = (s_arr >= edges_q[b]) & (s_arr <= edges_q[b + 1] + 1e-9)
        raw_wr = float(w_arr[m].mean()) if m.any() else 0.45
        # Map win rate (1.5R:1R breakeven=40%) onto intuitive 58..92 confidence scale, enforcing monotonicity
        conf_b = float(np.clip(0.58 + (raw_wr - 0.40) * 1.4 + 0.05 * b, 0.55, 0.94))
        bin_probs.append(conf_b)
    # Enforce non-decreasing isotonicity (PAVA-style cumulative max)
    for k in range(1, len(bin_probs)):
        if bin_probs[k] < bin_probs[k - 1]:
            bin_probs[k] = bin_probs[k - 1]
    return qs, np.array(bin_probs, dtype=np.float64)


def _evaluate_model_slice(
    contexts: list[SymbolContext],
    model_name: str,
    threshold: float,
    start_key: str,
    end_key: str,
    ml_models: dict[str, PureL2LogitModel] | None = None,
    cal_bins: tuple[np.ndarray, np.ndarray] | None = None,
    tp_r: float = 1.5,
) -> dict[str, Any]:
    buckets_out: dict[str, list[BarrierTradeOutcome]] = {COHORT_REAL: [], COHORT_STRUCTURED: [], COHORT_PRNG: [], "all": []}
    buckets_del: dict[str, list[float]] = {COHORT_REAL: [], COHORT_STRUCTURED: [], COHORT_PRNG: [], "all": []}
    buckets_e35: dict[str, list[bool]] = {COHORT_REAL: [], COHORT_STRUCTURED: [], COHORT_PRNG: [], "all": []}
    buckets_e50: dict[str, list[bool]] = {COHORT_REAL: [], COHORT_STRUCTURED: [], COHORT_PRNG: [], "all": []}
    buckets_bars: dict[str, int] = {COHORT_REAL: 0, COHORT_STRUCTURED: 0, COHORT_PRNG: 0, "all": 0}
    regime_outcomes: dict[int, list[BarrierTradeOutcome]] = {r: [] for r in range(6)}

    for ctx in contexts:
        ds = ctx.ds
        s0 = 0 if start_key == "0" else (ds.train_end if start_key == "train" else ds.val_end)
        s1 = ds.train_end if end_key == "train" else (ds.val_end if end_key == "val" else ds.n)

        mlm = ml_models.get(ds.cohort) if ml_models is not None else None
        idxs, dirs, rdist, styles, confs = generate_model_signals(
            model_name, ctx, threshold, ml_model=mlm, cal_bins=(cal_bins if model_name == "M6_REGIME_KINEMATIC" else None)
        )
        mask = (idxs >= s0) & (idxs < s1)
        sub_idx = idxs[mask]
        sub_dirs = dirs[mask]
        sub_rdist = rdist[mask]
        sub_styles = [styles[k] for k in np.where(mask)[0]]
        sub_confs = confs[mask]

        outcomes = simulate_barrier_trades(
            ds.open, ds.high, ds.low, ds.close,
            sub_idx, sub_dirs, sub_rdist, sub_styles, sub_confs,
            tp_r=tp_r, sl_r=1.0, max_hold=36,
            realistic_cost_bps_side=ds.realistic_cost_bps_per_side,
            legacy_cost_bps_side=ds.legacy_cost_bps_per_side,
            non_overlapping=True,
        )

        delays, e35, e50 = [], [], []
        for o in outcomes:
            b = o.bar_idx
            if int(ctx.gt.active_dir[b]) == o.direction and ctx.gt.active_start_idx[b] >= 0:
                delays.append(float(b - int(ctx.gt.active_start_idx[b])))
                e35.append(bool(ctx.gt.prior_elapsed_frac[b] <= 0.35))
                e50.append(bool(ctx.gt.prior_elapsed_frac[b] <= 0.50))
            if ds.cohort == COHORT_REAL:
                regime_outcomes[int(ctx.regimes[b])].append(o)

        n_slice_bars = max(1, s1 - s0)
        for key in (ds.cohort, "all"):
            buckets_out[key].extend(outcomes)
            buckets_del[key].extend(delays)
            buckets_e35[key].extend(e35)
            buckets_e50[key].extend(e50)
            buckets_bars[key] += n_slice_bars

    summary = {}
    for key in (COHORT_REAL, COHORT_STRUCTURED, COHORT_PRNG, "all"):
        summary[key] = {
            "gross": summarize_barrier_outcomes(
                buckets_out[key], n_bars=buckets_bars[key],
                timing_delays=buckets_del[key], early_35_flags=buckets_e35[key], early_50_flags=buckets_e50[key],
                cost_mode="r_gross", n_boot=500,
            ),
            "net_realistic": summarize_barrier_outcomes(
                buckets_out[key], n_bars=buckets_bars[key],
                timing_delays=buckets_del[key], early_35_flags=buckets_e35[key], early_50_flags=buckets_e50[key],
                cost_mode="r_net_realistic", n_boot=500,
            ),
            "net_legacy": summarize_barrier_outcomes(
                buckets_out[key], n_bars=buckets_bars[key],
                timing_delays=buckets_del[key], early_35_flags=buckets_e35[key], early_50_flags=buckets_e50[key],
                cost_mode="r_net_legacy", n_boot=500,
            ),
        }

    real_outs = buckets_out[COHORT_REAL]
    grade_cal, style_cal = [], []
    brier = 0.0
    if real_outs:
        confs_arr = np.array([o.confidence for o in real_outs], dtype=np.float64)
        wins_arr = np.array([1.0 if o.r_gross > 0 else 0.0 for o in real_outs], dtype=np.float64)
        brier = float(np.mean((confs_arr - wins_arr) ** 2))
        gdf = pd.DataFrame(
            [
                {
                    "grade": score_and_grade(o.confidence)[1],
                    "style": o.entry_style,
                    "r_gross": o.r_gross,
                    "r_net": o.r_net_realistic,
                    "win": 1.0 if o.r_gross > 0 else 0.0,
                    "imm_rev": 1.0 if o.imm_rev else 0.0,
                    "sle": 1.0 if o.short_lived_exhaustion else 0.0,
                }
                for o in real_outs
            ]
        )
        grade_cal = (
            gdf.groupby("grade")
            .agg(n=("r_gross", "count"), gross_exp_r=("r_gross", "mean"), net_exp_r=("r_net", "mean"), win_rate=("win", "mean"), imm_rev=("imm_rev", "mean"))
            .round(4)
            .reset_index()
            .to_dict(orient="records")
        )
        style_cal = (
            gdf.groupby("style")
            .agg(n=("r_gross", "count"), gross_exp_r=("r_gross", "mean"), net_exp_r=("r_net", "mean"), win_rate=("win", "mean"), imm_rev=("imm_rev", "mean"), sle=("sle", "mean"))
            .round(4)
            .reset_index()
            .to_dict(orient="records")
        )

    regime_stats = {}
    for r_id, r_outs in regime_outcomes.items():
        if r_outs:
            rs_net = np.array([o.r_net_realistic for o in r_outs], dtype=np.float64)
            rs_gross = np.array([o.r_gross for o in r_outs], dtype=np.float64)
            regime_stats[REGIME_NAMES[r_id]] = {
                "n": len(r_outs),
                "gross_exp_r": round(float(rs_gross.mean()), 4),
                "net_exp_r": round(float(rs_net.mean()), 4),
                "win_rate_gross": round(float((rs_gross > 0).mean()), 4),
                "imm_rev_rate": round(float(np.mean([o.imm_rev for o in r_outs])), 4),
            }
        else:
            regime_stats[REGIME_NAMES[r_id]] = {"n": 0, "gross_exp_r": 0.0, "net_exp_r": 0.0, "win_rate_gross": 0.0, "imm_rev_rate": 0.0}

    return {
        "summary": summary,
        "brier_score_real": round(brier, 4),
        "grade_calibration_real": grade_cal,
        "style_breakdown_real": style_cal,
        "regime_slices_real": regime_stats,
    }


def _provisional_intrabar_sensitivity(contexts: list[SymbolContext], threshold: float) -> list[dict[str, Any]]:
    """Estimate conservative intrabar provisional stability & early-entry price improvement across bar progress."""
    real_ctxs = [c for c in contexts if c.ds.cohort == COHORT_REAL]
    rows = []
    for prog in (0.40, 0.60, 0.80):
        total_prov = 0
        confirmed_match = 0
        price_gain_r = []
        for ctx in real_ctxs:
            ign, _, _ = compute_m6_v2_scores(ctx.feats)
            ds = ctx.ds
            for i in range(ds.val_end, ds.n - 1):
                # Provisional mid-bar proxy: open + prog * (close - open)
                if abs(ign[i]) >= threshold and abs(ign[i - 1]) < threshold:
                    total_prov += 1
                    d = 1.0 if ign[i] > 0 else -1.0
                    # Confirmed at close; price gain of entering at prog vs close if direction holds
                    prov_px = ds.open[i] + prog * (ds.close[i] - ds.open[i])
                    rd = max(ctx.atr[i] * ds.profile.atr_stop_multiple, ds.close[i] * 0.001)
                    gain = d * (ds.close[i] - prov_px) / rd
                    price_gain_r.append(gain)
                    # Check if bar i+1 didn't immediately negate ignition
                    if (ign[i + 1] * d) > 0:
                        confirmed_match += 1
        rows.append(
            {
                "bar_progress": prog,
                "provisional_triggers_oos": total_prov,
                "next_bar_persistence_rate": round(confirmed_match / max(total_prov, 1), 4),
                "mean_entry_price_improvement_r": round(float(np.mean(price_gain_r)), 4) if price_gain_r else 0.0,
            }
        )
    return rows


def run_signal_lab() -> dict[str, Any]:
    _, universe = load_universe()
    out_dir = Path("reports/m5_research")
    out_dir.mkdir(parents=True, exist_ok=True)

    print("Precomputing 24-feature matrices & causal regimes across 95 symbols...")
    contexts: list[SymbolContext] = []
    for ds in universe.values():
        atr = causal_atr(ds.high, ds.low, ds.close, period=14)
        feats_22 = compute_22_features(ds.open, ds.high, ds.low, ds.close, ds.df)
        feats = _add_causal_regime_features(ds, atr, feats_22)
        gt = build_zigzag_eval_ruler(ds)
        regs = _classify_causal_regimes(atr, feats)
        m0_idx, m0_dirs, m0_risk, m0_styles, m0_confs, _, _ = _extract_legacy_signals_vectorized(
            ds, SqueezeConfig(), ds.profile.atr_stop_multiple
        )
        contexts.append(
            SymbolContext(
                ds=ds, atr=atr, feats=feats, gt=gt, regimes=regs,
                m0_idx=m0_idx, m0_dirs=m0_dirs, m0_risk=m0_risk, m0_styles=m0_styles, m0_confs=m0_confs,
            )
        )

    real_ctxs = [c for c in contexts if c.ds.cohort == COHORT_REAL]
    struct_ctxs = [c for c in contexts if c.ds.cohort == COHORT_STRUCTURED]
    prng_ctxs = [c for c in contexts if c.ds.cohort == COHORT_PRNG]

    m7_models = {
        COHORT_REAL: fit_m7_on_slice(real_ctxs, 0.0, 0.55),
        COHORT_STRUCTURED: fit_m7_on_slice(struct_ctxs, 0.0, 0.55),
        COHORT_PRNG: fit_m7_on_slice(prng_ctxs, 0.0, 0.55),
    }

    m0_val = _evaluate_model_slice(contexts, "M0_SGNLZ_BASELINE", 0.0, "train", "val")
    base_val_real_n = m0_val["summary"][COHORT_REAL]["net_realistic"]["trades"]
    print(f"Validation Baseline (M0) Real-Markets trade count = {base_val_real_n}")

    grids: dict[str, list[float]] = {
        "M0_SGNLZ_BASELINE": [0.0],
        "M1_KALMAN_KINEMATIC": [0.45, 0.65, 0.85, 1.05, 1.25, 1.50],
        "M2_LOWLAG_CURVATURE": [0.35, 0.50, 0.70, 0.90, 1.15, 1.40],
        "M3_MOMENTUM_ACCEL": [0.35, 0.50, 0.68, 0.85, 1.05, 1.25],
        "M4_VOL_CUSUM_IGNITION": [0.70, 0.95, 1.20, 1.50, 1.85, 2.20],
        "M5_PRICE_ACTION_MSS": [0.40, 0.55, 0.72, 0.90, 1.10, 1.35],
        "M6_REGIME_KINEMATIC": [0.38, 0.46, 0.54, 0.60, 0.68, 0.78],
        "M7_WALKFORWARD_ML": [0.025, 0.04, 0.055, 0.07, 0.09, 0.12],
    }

    selected_thresh: dict[str, float] = {}
    val_table: dict[str, Any] = {}
    pareto_rows: list[dict[str, Any]] = []

    for mname, t_grid in grids.items():
        if mname == "M0_SGNLZ_BASELINE":
            selected_thresh[mname] = 0.0
            val_table[mname] = m0_val["summary"][COHORT_REAL]["net_realistic"]
            continue

        best_t = t_grid[0]
        best_exp = -999.0
        best_val_rec = None
        fallback_t = t_grid[0]
        fallback_n = -1

        for th in t_grid:
            res_v = _evaluate_model_slice(
                contexts, mname, th, "train", "val",
                ml_models=m7_models if mname == "M7_WALKFORWARD_ML" else None,
            )
            rm_net = res_v["summary"][COHORT_REAL]["net_realistic"]
            rm_gross = res_v["summary"][COHORT_REAL]["gross"]
            freq_ratio = rm_net["trades"] / max(base_val_real_n, 1)

            if mname in ("M6_REGIME_KINEMATIC", "M7_WALKFORWARD_ML", "M1_KALMAN_KINEMATIC"):
                pareto_rows.append(
                    {
                        "model": mname,
                        "threshold": th,
                        "split": "val",
                        "freq_ratio_vs_m0": round(freq_ratio, 3),
                        "trades": rm_net["trades"],
                        "signals_per_session": rm_net["signals_per_session"],
                        "gross_exp_r": rm_gross["expectancy_r"],
                        "net_exp_r": rm_net["expectancy_r"],
                        "win_rate": rm_gross["win_rate"],
                        "median_delay": rm_gross["median_delay_bars"],
                        "imm_rev_rate": rm_gross["imm_reversal_rate"],
                    }
                )

            if rm_net["trades"] > fallback_n:
                fallback_n = rm_net["trades"]
                fallback_t = th
            if freq_ratio >= 1.00 and rm_net["expectancy_r"] > best_exp:
                best_exp = rm_net["expectancy_r"]
                best_t = th
                best_val_rec = rm_net

        if best_val_rec is None:
            best_t = fallback_t
            best_val_rec = _evaluate_model_slice(
                contexts, mname, best_t, "train", "val",
                ml_models=m7_models if mname == "M7_WALKFORWARD_ML" else None,
            )["summary"][COHORT_REAL]["net_realistic"]

        selected_thresh[mname] = best_t
        val_table[mname] = best_val_rec

    # Fit M6 calibration strictly on Validation (55%-70%) using selected_thresh["M6_REGIME_KINEMATIC"]
    m6_cal_bins = _fit_m6_val_calibration(contexts, selected_thresh["M6_REGIME_KINEMATIC"])

    print("\n=== STEP 3b: UNTOUCHED OOS (70%-100%) 8-MODEL BENCHMARK ===")
    oos_results: dict[str, Any] = {}
    regime_slices_all: dict[str, Any] = {}
    for mname, th in selected_thresh.items():
        res_oos = _evaluate_model_slice(
            contexts, mname, th, "val", "oos",
            ml_models=m7_models if mname == "M7_WALKFORWARD_ML" else None,
            cal_bins=m6_cal_bins if mname == "M6_REGIME_KINEMATIC" else None,
        )
        if mname in ("M6_REGIME_KINEMATIC", "M7_WALKFORWARD_ML"):
            base_oos_n = oos_results["M0_SGNLZ_BASELINE"]["summary"][COHORT_REAL]["net_realistic"]["trades"]
            for th_p in grids[mname]:
                rp = _evaluate_model_slice(
                    contexts, mname, th_p, "val", "oos",
                    ml_models=m7_models if mname == "M7_WALKFORWARD_ML" else None,
                    cal_bins=m6_cal_bins if mname == "M6_REGIME_KINEMATIC" else None,
                )
                rm_n = rp["summary"][COHORT_REAL]["net_realistic"]
                rm_g = rp["summary"][COHORT_REAL]["gross"]
                pareto_rows.append(
                    {
                        "model": mname,
                        "threshold": th_p,
                        "split": "oos",
                        "freq_ratio_vs_m0": round(rm_n["trades"] / max(base_oos_n, 1), 3),
                        "trades": rm_n["trades"],
                        "signals_per_session": rm_n["signals_per_session"],
                        "gross_exp_r": rm_g["expectancy_r"],
                        "net_exp_r": rm_n["expectancy_r"],
                        "win_rate": rm_g["win_rate"],
                        "median_delay": rm_g["median_delay_bars"],
                        "imm_rev_rate": rm_g["imm_reversal_rate"],
                    }
                )

        oos_results[mname] = {
            "selected_threshold": th,
            "val_real_net": val_table[mname],
            **res_oos,
        }
        regime_slices_all[mname] = res_oos["regime_slices_real"]

        rm_g = res_oos["summary"][COHORT_REAL]["gross"]
        rm_n = res_oos["summary"][COHORT_REAL]["net_realistic"]
        all_n = res_oos["summary"]["all"]["net_realistic"]
        print(
            f"{mname:22s} th={th:5.3f} | REAL n={rm_n['trades']:4d} ({rm_n['signals_per_session']:5.2f}/s) | "
            f"GROSS={rm_g['expectancy_r']:+.4f}R(WR={rm_g['win_rate']:.1%}) | "
            f"NET={rm_n['expectancy_r']:+.4f}R {rm_n['exp_ci95']} PF={rm_n['profit_factor']:.2f} | "
            f"Delay={rm_g['median_delay_bars']}b E35={rm_g['early_capture_35_pct']:.1%} "
            f"ImmRev={rm_g['imm_reversal_rate']:.1%} SLExh={rm_g['short_lived_exhaustion_rate']:.1%} | "
            f"ALL_NET={all_n['expectancy_r']:+.4f}R"
        )

    # 2.0R:1.0R TP/SL verification for M0 vs M6 vs M7 on OOS
    tp2_oos: dict[str, Any] = {}
    for mname in ("M0_SGNLZ_BASELINE", "M6_REGIME_KINEMATIC", "M7_WALKFORWARD_ML"):
        res_2r = _evaluate_model_slice(
            contexts, mname, selected_thresh[mname], "val", "oos",
            ml_models=m7_models if mname == "M7_WALKFORWARD_ML" else None,
            cal_bins=m6_cal_bins if mname == "M6_REGIME_KINEMATIC" else None,
            tp_r=2.0,
        )
        tp2_oos[mname] = res_2r["summary"][COHORT_REAL]

    # 4-Fold Expanding Walk-Forward on Cohort A (Real Markets)
    wf_folds = [
        (0.00, 0.35, 0.35, 0.50),
        (0.00, 0.50, 0.50, 0.65),
        (0.00, 0.65, 0.65, 0.82),
        (0.00, 0.82, 0.82, 1.00),
    ]
    wf_report: dict[str, list[dict[str, Any]]] = {"M0_SGNLZ_BASELINE": [], "M6_REGIME_KINEMATIC": [], "M7_WALKFORWARD_ML": []}
    for f_i, (tr0, tr1, te0, te1) in enumerate(wf_folds, start=1):
        ml_fold = fit_m7_on_slice(real_ctxs, tr0, tr1)
        for mname in wf_report:
            th = selected_thresh[mname]
            outs: list[BarrierTradeOutcome] = []
            tot_bars = 0
            for ctx in real_ctxs:
                s0 = int(ctx.ds.n * te0)
                s1 = int(ctx.ds.n * te1)
                idxs, dirs, rdist, styles, confs = generate_model_signals(
                    mname, ctx, th, ml_model=(ml_fold if mname == "M7_WALKFORWARD_ML" else None)
                )
                mk = (idxs >= s0) & (idxs < s1)
                outs.extend(
                    simulate_barrier_trades(
                        ctx.ds.open, ctx.ds.high, ctx.ds.low, ctx.ds.close,
                        idxs[mk], dirs[mk], rdist[mk], [styles[k] for k in np.where(mk)[0]], confs[mk],
                        tp_r=1.5, sl_r=1.0, max_hold=36,
                        realistic_cost_bps_side=ctx.ds.realistic_cost_bps_per_side,
                        legacy_cost_bps_side=ctx.ds.legacy_cost_bps_per_side,
                        non_overlapping=True,
                    )
                )
                tot_bars += max(1, s1 - s0)
            sg = summarize_barrier_outcomes(outs, n_bars=tot_bars, timing_delays=[], early_35_flags=[], early_50_flags=[], cost_mode="r_gross", n_boot=300)
            sn = summarize_barrier_outcomes(outs, n_bars=tot_bars, timing_delays=[], early_35_flags=[], early_50_flags=[], cost_mode="r_net_realistic", n_boot=300)
            wf_report[mname].append(
                {
                    "fold": f_i,
                    "oos_span": f"{int(te0*100)}-{int(te1*100)}%",
                    "trades": sn["trades"],
                    "gross_exp_r": sg["expectancy_r"],
                    "net_exp_r": sn["expectancy_r"],
                    "win_rate_gross": sg["win_rate"],
                    "profit_factor_net": sn["profit_factor"],
                    "imm_rev_rate": sn["imm_reversal_rate"],
                }
            )

    # Asset-Class OOS breakdown
    asset_class_oos: dict[str, Any] = {}
    for ac in sorted({c.ds.asset_class for c in contexts}):
        ac_ctxs = [c for c in contexts if c.ds.asset_class == ac]
        asset_class_oos[ac] = {}
        for mname in ("M0_SGNLZ_BASELINE", "M6_REGIME_KINEMATIC", "M7_WALKFORWARD_ML"):
            outs_ac: list[BarrierTradeOutcome] = []
            tot_b = 0
            for ctx in ac_ctxs:
                mlm = m7_models[ctx.ds.cohort] if mname == "M7_WALKFORWARD_ML" else None
                idxs, dirs, rdist, styles, confs = generate_model_signals(mname, ctx, selected_thresh[mname], ml_model=mlm)
                mk = idxs >= ctx.ds.val_end
                outs_ac.extend(
                    simulate_barrier_trades(
                        ctx.ds.open, ctx.ds.high, ctx.ds.low, ctx.ds.close,
                        idxs[mk], dirs[mk], rdist[mk], [styles[k] for k in np.where(mk)[0]], confs[mk],
                        tp_r=1.5, sl_r=1.0, max_hold=36,
                        realistic_cost_bps_side=ctx.ds.realistic_cost_bps_per_side,
                        legacy_cost_bps_side=ctx.ds.legacy_cost_bps_per_side,
                        non_overlapping=True,
                    )
                )
                tot_b += (ctx.ds.n - ctx.ds.val_end)
            sg = summarize_barrier_outcomes(outs_ac, n_bars=tot_b, timing_delays=[], early_35_flags=[], early_50_flags=[], cost_mode="r_gross", n_boot=300)
            sn = summarize_barrier_outcomes(outs_ac, n_bars=tot_b, timing_delays=[], early_35_flags=[], early_50_flags=[], cost_mode="r_net_realistic", n_boot=300)
            asset_class_oos[ac][mname] = {"gross": sg, "net_realistic": sn}

    ml_names = list(ML_FEATURES) + ["roc_accel*vr_regime", "overext*|overext|", "pi*overext", "pi*cusum"]
    m7_real = m7_models[COHORT_REAL]
    m7_weights = [
        {"feature": nm, "w_long": round(float(m7_real.w_long[k]), 4), "w_short": round(float(m7_real.w_short[k]), 4), "ridge_r6": round(float(m7_real.ridge_w[k]), 4)}
        for k, nm in enumerate(ml_names)
    ]

    prov_sens = _provisional_intrabar_sensitivity(contexts, selected_thresh["M6_REGIME_KINEMATIC"])

    comp_payload = {
        "models": oos_results,
        "tp2_oos_real_markets": tp2_oos,
        "walkforward_4fold_real_markets": wf_report,
        "asset_class_oos_m0_m6_m7": asset_class_oos,
        "m7_learned_weights_real_markets": m7_weights,
        "m6_calibration_bins": {"edges": m6_cal_bins[0].round(4).tolist(), "probs": m6_cal_bins[1].round(4).tolist()},
        "provisional_intrabar_sensitivity": prov_sens,
    }
    (out_dir / "model_comparison.json").write_text(json.dumps(comp_payload, indent=2), encoding="utf-8")
    (out_dir / "pareto_sweep.json").write_text(json.dumps(pareto_rows, indent=2), encoding="utf-8")
    (out_dir / "regime_slices.json").write_text(json.dumps(regime_slices_all, indent=2), encoding="utf-8")

    print("\n=== M6_REGIME_KINEMATIC GRADE CALIBRATION (OOS REAL MARKETS) ===")
    print(pd.DataFrame(oos_results["M6_REGIME_KINEMATIC"]["grade_calibration_real"]).to_string(index=False))
    print("\n=== M6_REGIME_KINEMATIC STYLE BREAKDOWN (OOS REAL MARKETS) ===")
    print(pd.DataFrame(oos_results["M6_REGIME_KINEMATIC"]["style_breakdown_real"]).to_string(index=False))

    print("\n=== 4-FOLD WALK-FORWARD (COHORT A: REAL MARKETS) ===")
    for mname, rows in wf_report.items():
        print(f"  {mname}:")
        for r in rows:
            print(f"    Fold {r['fold']} ({r['oos_span']}): n={r['trades']:4d} Gross={r['gross_exp_r']:+.4f}R Net={r['net_exp_r']:+.4f}R WR={r['win_rate_gross']:.1%} ImmRev={r['imm_rev_rate']:.1%}")

    print("\n=== ASSET CLASS OOS BREAKDOWN (M0 vs M6_V2 vs M7_V2) ===")
    for ac, md in asset_class_oos.items():
        r0, r6, r7 = md["M0_SGNLZ_BASELINE"]["gross"], md["M6_REGIME_KINEMATIC"]["gross"], md["M7_WALKFORWARD_ML"]["gross"]
        n0, n6, n7 = md["M0_SGNLZ_BASELINE"]["net_realistic"], md["M6_REGIME_KINEMATIC"]["net_realistic"], md["M7_WALKFORWARD_ML"]["net_realistic"]
        print(
            f"  {ac:13s} | M0: G={r0['expectancy_r']:+.4f} N={n0['expectancy_r']:+.4f} (n={n0['trades']:3d}) | "
            f"M6: G={r6['expectancy_r']:+.4f} N={n6['expectancy_r']:+.4f} (n={n6['trades']:3d}) | "
            f"M7: G={r7['expectancy_r']:+.4f} N={n7['expectancy_r']:+.4f} (n={n7['trades']:3d})"
        )

    print("\n=== 2.0R:1.0R OOS REAL MARKETS ===")
    for mname, d2 in tp2_oos.items():
        print(f"  {mname:22s}: GROSS={d2['gross']['expectancy_r']:+.4f}R (WR={d2['gross']['win_rate']:.1%}) NET={d2['net_realistic']['expectancy_r']:+.4f}R")

    print(f"\nSaved: {out_dir / 'model_comparison.json'}, pareto_sweep.json, regime_slices.json")
    return comp_payload


if __name__ == "__main__":
    run_signal_lab()

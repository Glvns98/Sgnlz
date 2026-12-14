"""Early Trend Kinematic & L2-Logit Signal Indicator (Vectorized + Streaming + Non-Mutating Provisional).

Implements the empirically validated M5 Early-Trend Signal Engine (M7_WALKFORWARD_ML
closed-form L2 logistic/ridge scorer fitted strictly on the 0%-55% Real Markets
training split, combined with causal kinematic velocity/acceleration, CUSUM change-point,
Garman-Klass volatility expansion, liquidity-sweep rejection, and exhaustion pressure).
"""

from __future__ import annotations

import copy
import math
from collections import deque
from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

_DEFAULT_MU: tuple[float, ...] = (
    0.00241537, 0.00061284, -0.00209208, 0.00815683, -0.0766766, 0.00017975,
    0.0133123, 0.00054222, 0.00096292, 0.00733433, 0.01271525, 0.29343555,
    -0.05849436, 0.37429198, -0.00173836, 0.0029774, 0.00678466, 0.00709216,
)
_DEFAULT_SD: tuple[float, ...] = (
    0.88475556, 0.24658333, 0.62575508, 1.15192798, 0.29428692, 0.19459015,
    0.71313475, 0.32234366, 0.2188144, 0.85406343, 1.08431844, 0.21099967,
    0.23356316, 0.38568108, 0.1522828, 1.52344325, 0.46932782, 0.64679909,
)
_DEFAULT_W_LONG: tuple[float, ...] = (
    0.09573964, -0.01764537, 0.00501133, -0.04105456, 0.02087594, 0.01584582,
    0.04417501, -0.02876649, -0.02162566, -0.25693697, 0.09294402, 0.01909305,
    0.01455284, 0.01035043, -0.00212091, 0.07463536, 0.0233219, 0.00090219,
)
_DEFAULT_B_LONG: float = -0.35609167
_DEFAULT_W_SHORT: tuple[float, ...] = (
    -0.11647059, 0.01963342, 0.01898496, 0.04512282, 0.03437147, 0.01046066,
    -0.04948483, 0.01196146, 0.02880646, 0.27084256, -0.09205886, -0.01574075,
    -0.01567063, 0.00188939, 0.00811013, -0.06549425, -0.01418266, -0.01817229,
)
_DEFAULT_B_SHORT: float = -0.3714809
_DEFAULT_RIDGE_W: tuple[float, ...] = (
    0.06384252, -0.0142165, 0.00950212, -0.0686768, 0.00152951, -0.00724052,
    0.04976919, -0.02300433, -0.02624352, -0.20822614, 0.09772561, 0.01195026,
    0.02283498, 0.00369948, 0.00053366, 0.08198441, -0.00024258, 0.04237282,
)
_DEFAULT_RIDGE_B: float = 0.00202435

# Directionally symmetric-intercept cohort models fitted strictly on Train split (0%-55%)
_TRENDING_REAL_MU: tuple[float, ...] = (
    0.00365691, 0.00036811, -0.00805760, 0.01113236, -0.07406649, 0.00008475,
    0.02652906, -0.00072549, 0.00555253, 0.01655793, 0.03126736, 0.29893726,
    -0.03882334, 0.42935455, -0.00037026, 0.00018529, 0.01094598, 0.00727770,
)
_TRENDING_REAL_SD: tuple[float, ...] = (
    0.94926059, 0.26851088, 0.64327446, 1.20908271, 0.27688984, 0.19373739,
    0.69872700, 0.35355821, 0.22406591, 0.87990346, 1.11841412, 0.21392888,
    0.23661822, 0.39853844, 0.15656790, 1.76943767, 0.51819713, 0.73265619,
)
_TRENDING_REAL_W_LONG: tuple[float, ...] = (
    -0.03736501, -0.01264407, 0.01246776, -0.02515541, 0.02505864, -0.01326711,
    0.01614590, -0.03217133, -0.03143254, -0.18066685, 0.11457648, -0.00533302,
    0.00365718, 0.01561663, -0.04158188, 0.10678168, -0.01934230, 0.03193700,
)
_TRENDING_REAL_B_LONG: float = -0.36570329
_TRENDING_REAL_W_SHORT: tuple[float, ...] = (
    -0.03758964, 0.02038861, 0.01737038, 0.04012083, 0.02890433, 0.01169807,
    -0.02644602, -0.01268436, 0.04562810, 0.20957033, -0.09750940, -0.02358747,
    0.03447581, -0.01680141, 0.02326044, -0.07997242, 0.04350382, -0.07170658,
)
_TRENDING_REAL_B_SHORT: float = -0.36570329
_TRENDING_REAL_RIDGE_W: tuple[float, ...] = (
    -0.02342793, -0.00778059, 0.00862290, -0.05190801, 0.00750758, -0.02406849,
    0.05313300, -0.02209962, -0.04477268, -0.30184746, 0.20069058, -0.00160358,
    -0.02021343, 0.01882063, -0.01777918, 0.13387580, -0.01937352, 0.06950027,
)
_TRENDING_REAL_RIDGE_B: float = 0.0

_METALS_REAL_MU: tuple[float, ...] = (
    -0.00572480, 0.00366434, 0.02190222, 0.02521110, -0.06666460, -0.00021119,
    0.01089455, 0.00699644, 0.00435890, -0.02608128, -0.04909138, 0.28710820,
    -0.11618271, 0.35096410, -0.00657961, 0.01623459, -0.00824428, 0.01360149,
)
_METALS_REAL_SD: tuple[float, ...] = (
    0.89843480, 0.25338158, 0.61944064, 1.14388244, 0.27843274, 0.17701996,
    0.72451569, 0.32808044, 0.22245115, 0.84343807, 1.07203898, 0.20468283,
    0.22965344, 0.37822984, 0.15596772, 1.44753240, 0.44362032, 0.61233678,
)
_METALS_REAL_W_LONG: tuple[float, ...] = (
    0.05120856, -0.03537312, -0.01178314, 0.00646200, -0.01143003, 0.02561396,
    -0.07453922, -0.01183138, -0.00483717, -0.05320783, -0.01838926, 0.02757207,
    0.05208953, -0.00169616, 0.02399980, 0.06801069, -0.03008437, 0.06043436,
)
_METALS_REAL_B_LONG: float = -0.35913475
_METALS_REAL_W_SHORT: tuple[float, ...] = (
    0.04874212, 0.02707556, 0.00248024, -0.04621638, 0.04380921, 0.01106581,
    0.04536699, -0.01038808, 0.00005684, 0.04200154, -0.02805393, -0.02847086,
    -0.05565808, 0.01044163, -0.00634186, -0.02125915, 0.03672547, -0.02628077,
)
_METALS_REAL_B_SHORT: float = -0.35913475
_METALS_REAL_RIDGE_W: tuple[float, ...] = (
    -0.02353827, -0.01430263, 0.01019403, 0.01138584, -0.00841911, 0.02306965,
    -0.02775625, -0.01834629, 0.01080397, -0.11351015, 0.07770504, 0.00800855,
    0.05008554, -0.02094349, 0.01389298, 0.07904525, -0.03072051, 0.07779344,
)
_METALS_REAL_RIDGE_B: float = 0.0

_STRUCTURED_SYNTH_MU: tuple[float, ...] = (
    0.00345091, -0.00019103, -0.00209470, 0.00566354, -0.10127076, 0.00005773,
    -0.00078943, 0.00101358, -0.00116099, 0.00522037, 0.00840689, 0.30581080,
    -0.04298003, 0.38778500, 0.00029472, 0.00420961, 0.00195352, 0.00143178,
)
_STRUCTURED_SYNTH_SD: tuple[float, ...] = (
    1.06387126, 0.30149471, 0.82653991, 1.67588803, 0.35987991, 0.33149129,
    0.80206334, 0.45707908, 0.15615979, 1.15560297, 1.50037223, 0.22840642,
    0.19455784, 0.36254294, 0.16533084, 2.59321673, 0.63589780, 0.93969180,
)
_STRUCTURED_SYNTH_W_LONG: tuple[float, ...] = (
    0.01959434, -0.01707326, -0.00832594, -0.09931605, -0.01464867, 0.00829096,
    0.02384944, -0.01513866, -0.02255623, -0.00557282, 0.01560802, -0.00075171,
    0.01815449, 0.01079272, 0.01307952, 0.05164246, -0.00265487, 0.05410699,
)
_STRUCTURED_SYNTH_B_LONG: float = -0.27860422
_STRUCTURED_SYNTH_W_SHORT: tuple[float, ...] = (
    0.02541175, 0.00389848, -0.00591149, 0.09613201, -0.03037251, 0.01582180,
    -0.00620549, 0.01221255, 0.01290940, -0.00812471, -0.03491241, -0.00174159,
    -0.01458020, 0.01891241, -0.00982551, -0.04498626, -0.01943767, -0.03755029,
)
_STRUCTURED_SYNTH_B_SHORT: float = -0.27860422
_STRUCTURED_SYNTH_RIDGE_W: tuple[float, ...] = (
    -0.04938791, -0.00123234, 0.01325770, -0.08798769, 0.01009976, -0.00196892,
    0.01985238, -0.02202169, -0.02394207, -0.02699511, 0.11838820, -0.00256008,
    0.02361715, -0.01108740, 0.01230097, 0.07559912, -0.04145742, 0.08457652,
)
_STRUCTURED_SYNTH_RIDGE_B: float = 0.0


_COHORT_PARAMS: dict[str, dict[str, object]] = {
    "pooled_real": {
        "mu": _DEFAULT_MU,
        "sd": _DEFAULT_SD,
        "w_long": _DEFAULT_W_LONG,
        "b_long": _DEFAULT_B_LONG,
        "w_short": _DEFAULT_W_SHORT,
        "b_short": _DEFAULT_B_SHORT,
        "ridge_w": _DEFAULT_RIDGE_W,
        "ridge_b": _DEFAULT_RIDGE_B,
    },
    "trending_real": {
        "mu": _TRENDING_REAL_MU,
        "sd": _TRENDING_REAL_SD,
        "w_long": _TRENDING_REAL_W_LONG,
        "b_long": _TRENDING_REAL_B_LONG,
        "w_short": _TRENDING_REAL_W_SHORT,
        "b_short": _TRENDING_REAL_B_SHORT,
        "ridge_w": _TRENDING_REAL_RIDGE_W,
        "ridge_b": _TRENDING_REAL_RIDGE_B,
    },
    "metals_real": {
        "mu": _METALS_REAL_MU,
        "sd": _METALS_REAL_SD,
        "w_long": _METALS_REAL_W_LONG,
        "b_long": _METALS_REAL_B_LONG,
        "w_short": _METALS_REAL_W_SHORT,
        "b_short": _METALS_REAL_B_SHORT,
        "ridge_w": _METALS_REAL_RIDGE_W,
        "ridge_b": _METALS_REAL_RIDGE_B,
    },
    "structured_synth": {
        "mu": _STRUCTURED_SYNTH_MU,
        "sd": _STRUCTURED_SYNTH_SD,
        "w_long": _STRUCTURED_SYNTH_W_LONG,
        "b_long": _STRUCTURED_SYNTH_B_LONG,
        "w_short": _STRUCTURED_SYNTH_W_SHORT,
        "b_short": _STRUCTURED_SYNTH_B_SHORT,
        "ridge_w": _STRUCTURED_SYNTH_RIDGE_W,
        "ridge_b": _STRUCTURED_SYNTH_RIDGE_B,
    },
}

_SUBMARKET_TO_MODEL_COHORT: dict[str, str] = {
    "americas_OTC": "trending_real",
    "asia_oceania_OTC": "trending_real",
    "europe_OTC": "trending_real",
    "metals": "metals_real",
    "commodity_basket": "metals_real",
    "energy": "metals_real",
    "crash_index": "structured_synth",
    "random_daily": "structured_synth",
    "range_index": "structured_synth",
    "range_break": "structured_synth",
}


@dataclass(frozen=True)
class EarlyTrendConfig:
    """Configuration & calibrated parameters for the M5 Early-Trend Signal Engine."""

    atr_period: int = 14
    ema_fast: int = 8
    ema_slow: int = 12
    cusum_drift: float = 0.20
    cusum_decay: float = 0.90
    warmup_bars: int = 45
    edge_threshold: float = 0.055
    continuation_edge_threshold: float = 0.035
    exhaustion_warn_threshold: float = 0.62
    min_signal_gap_bars: int = 3
    scalp_stop_atr_multiple: float | None = None
    scalp_take_profit_r: float | None = None
    model_cohort: str = "pooled_real"
    mu: tuple[float, ...] = _DEFAULT_MU
    sd: tuple[float, ...] = _DEFAULT_SD
    w_long: tuple[float, ...] = _DEFAULT_W_LONG
    b_long: float = _DEFAULT_B_LONG
    w_short: tuple[float, ...] = _DEFAULT_W_SHORT
    b_short: float = _DEFAULT_B_SHORT
    ridge_w: tuple[float, ...] = _DEFAULT_RIDGE_W
    ridge_b: float = _DEFAULT_RIDGE_B


def cohort_name_for_submarket(submarket: str) -> str:
    """Return the calibrated EarlyTrend model cohort name for a Deriv submarket."""
    return _SUBMARKET_TO_MODEL_COHORT.get(submarket, "pooled_real")


def early_trend_config_for_submarket(base: EarlyTrendConfig, submarket: str) -> EarlyTrendConfig:
    """Return an EarlyTrendConfig parameterized with the submarket's cohort weights."""
    cohort = cohort_name_for_submarket(submarket)
    params = _COHORT_PARAMS[cohort]
    return replace(
        base,
        model_cohort=cohort,
        mu=params["mu"],  # type: ignore[arg-type]
        sd=params["sd"],  # type: ignore[arg-type]
        w_long=params["w_long"],  # type: ignore[arg-type]
        b_long=params["b_long"],  # type: ignore[arg-type]
        w_short=params["w_short"],  # type: ignore[arg-type]
        b_short=params["b_short"],  # type: ignore[arg-type]
        ridge_w=params["ridge_w"],  # type: ignore[arg-type]
        ridge_b=params["ridge_b"],  # type: ignore[arg-type]
    )


@dataclass(frozen=True)
class EarlyTrendSnapshot:
    """Complete causal M5 Early-Trend feature & directional probability state."""

    atr: float
    kalman_vel_z: float
    kalman_acc_z: float
    roc_accel: float
    cusum_signed: float
    vol_expansion: float
    vol_delta: float
    clv_impulse: float
    struct_bos: float
    sweep_reject: float
    overextension_z: float
    ext_12: float
    ker_12: float
    causal_vr_regime: float
    causal_persistence: float
    p_long: float
    p_short: float
    edge_long: float
    prev_edge_long: float | None
    pred_r6: float
    exhaustion_pressure: float
    is_ready: bool
    model_cohort: str = "pooled_real"
    is_provisional: bool = False
    bar_progress: float = 1.0


def _causal_atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int = 14) -> np.ndarray:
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
    atr = pd.Series(tr).rolling(window=period, min_periods=1).mean().to_numpy(dtype=np.float64)
    return np.maximum(atr, np.maximum(close * 1e-5, 1e-9))


def _ema(arr: np.ndarray, period: int) -> np.ndarray:
    alpha = 2.0 / (period + 1.0)
    out = np.empty_like(arr, dtype=np.float64)
    out[0] = arr[0]
    for i in range(1, len(arr)):
        out[i] = alpha * arr[i] + (1.0 - alpha) * out[i - 1]
    return out


def _kalman_3state(close: np.ndarray, park_var: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    n = len(close)
    vel_z = np.zeros(n, dtype=np.float64)
    acc_z = np.zeros(n, dtype=np.float64)
    if n == 0:
        return vel_z, acc_z
    F = np.array([[1.0, 1.0, 0.5], [0.0, 1.0, 1.0], [0.0, 0.0, 0.75]], dtype=np.float64)
    FT = F.T
    x0 = float(close[0])
    x = np.array([x0, 0.0, 0.0], dtype=np.float64)
    r0 = max(float(park_var[0]), (x0 * 1e-4) ** 2, 1e-12)
    P = np.diag([r0, r0 * 0.25, r0 * 0.10])
    for i in range(n):
        c_i = float(close[i])
        r_t = max(float(park_var[i]), (c_i * 1e-4) ** 2, 1e-12)
        x_pred = F @ x
        P_pred = F @ P @ FT
        P_pred[0, 0] += 0.01 * r_t
        P_pred[1, 1] += 0.08 * r_t
        P_pred[2, 2] += 0.15 * r_t
        y = c_i - x_pred[0]
        S = max(P_pred[0, 0] + r_t, 1e-18)
        k0, k1, k2 = P_pred[0, 0] / S, P_pred[1, 0] / S, P_pred[2, 0] / S
        x[0], x[1], x[2] = x_pred[0] + k0 * y, x_pred[1] + k1 * y, x_pred[2] + k2 * y
        p00, p01, p02 = P_pred[0, 0], P_pred[0, 1], P_pred[0, 2]
        P[0, 0], P[0, 1], P[0, 2] = P_pred[0, 0] - k0 * p00, P_pred[0, 1] - k0 * p01, P_pred[0, 2] - k0 * p02
        P[1, 0], P[1, 1], P[1, 2] = P_pred[1, 0] - k1 * p00, P_pred[1, 1] - k1 * p01, P_pred[1, 2] - k1 * p02
        P[2, 0], P[2, 1], P[2, 2] = P_pred[2, 0] - k2 * p00, P_pred[2, 1] - k2 * p01, P_pred[2, 2] - k2 * p02
        vel_z[i] = x[1] / math.sqrt(max(P[1, 1], 1e-18))
        acc_z[i] = x[2] / math.sqrt(max(P[2, 2], 1e-18))
    return np.clip(vel_z, -6.0, 6.0), np.clip(acc_z, -6.0, 6.0)


def _score_vector(feat_vec: np.ndarray, cfg: EarlyTrendConfig) -> tuple[float, float, float, float]:
    mu = np.asarray(cfg.mu, dtype=np.float64)
    sd = np.asarray(cfg.sd, dtype=np.float64)
    xs = (feat_vec - mu) / sd
    wl = np.asarray(cfg.w_long, dtype=np.float64)
    ws = np.asarray(cfg.w_short, dtype=np.float64)
    rw = np.asarray(cfg.ridge_w, dtype=np.float64)
    zl = max(-15.0, min(15.0, float(np.dot(xs, wl) + cfg.b_long)))
    zs = max(-15.0, min(15.0, float(np.dot(xs, ws) + cfg.b_short)))
    p_long = 1.0 / (1.0 + math.exp(-zl))
    p_short = 1.0 / (1.0 + math.exp(-zs))
    pred_r6 = float(np.dot(xs, rw) + cfg.ridge_b)
    return p_long, p_short, p_long - p_short, pred_r6


def compute_early_trend(df: pd.DataFrame, config: EarlyTrendConfig | None = None) -> pd.DataFrame:
    """Vectorized Early-Trend computation over an OHLC DataFrame (exact parity with streaming)."""
    cfg = config or EarlyTrendConfig()
    col_lookup = {str(c).lower(): c for c in df.columns}
    high = pd.to_numeric(df[col_lookup["high"]], errors="raise").to_numpy(dtype=np.float64)
    low = pd.to_numeric(df[col_lookup["low"]], errors="raise").to_numpy(dtype=np.float64)
    close = pd.to_numeric(df[col_lookup["close"]], errors="raise").to_numpy(dtype=np.float64)
    open_p = (
        pd.to_numeric(df[col_lookup["open"]], errors="raise").to_numpy(dtype=np.float64)
        if "open" in col_lookup
        else close.copy()
    )
    n = len(close)
    if n == 0:
        return pd.DataFrame(index=df.index)

    atr = _causal_atr(high, low, close, period=cfg.atr_period)
    eps = np.maximum(close * 1e-5, 1e-9)
    hl_range = np.maximum(high - low, eps)
    park_bar_var = (hl_range * hl_range) / (4.0 * math.log(2.0))
    park_var = pd.Series(park_bar_var).rolling(14, min_periods=1).mean().to_numpy(dtype=np.float64)

    kal_v, kal_a = _kalman_3state(close, park_var)

    roc3 = np.zeros(n, dtype=np.float64)
    roc9 = np.zeros(n, dtype=np.float64)
    if n > 3:
        roc3[3:] = (close[3:] - close[:-3]) / (math.sqrt(3.0) * atr[3:])
    if n > 9:
        roc9[9:] = (close[9:] - close[:-9]) / (math.sqrt(9.0) * atr[9:])
    roc_acc = np.clip(roc3 - roc9, -6.0, 6.0)

    z_ret = np.zeros(n, dtype=np.float64)
    if n > 1:
        z_ret[1:] = (close[1:] - close[:-1]) / atr[1:]
    cusum = np.zeros(n, dtype=np.float64)
    s_pos = 0.0
    s_neg = 0.0
    for i in range(1, n):
        zi = float(z_ret[i])
        s_pos = max(0.0, cfg.cusum_decay * s_pos + zi - cfg.cusum_drift)
        s_neg = max(0.0, cfg.cusum_decay * s_neg - zi - cfg.cusum_drift)
        cusum[i] = max(-6.0, min(6.0, s_pos - s_neg))

    log_hl = np.log(np.maximum(high, eps) / np.maximum(low, eps))
    log_co = np.log(np.maximum(close, eps) / np.maximum(open_p, eps))
    gk_var = np.maximum(0.5 * log_hl * log_hl - (2.0 * math.log(2.0) - 1.0) * log_co * log_co, 1e-14)
    sig5 = np.sqrt(pd.Series(gk_var).rolling(5, min_periods=1).mean().to_numpy(dtype=np.float64))
    sig24 = np.sqrt(pd.Series(gk_var).rolling(24, min_periods=1).mean().to_numpy(dtype=np.float64))
    vol_exp = np.clip(np.log(sig5 / np.maximum(sig24, 1e-12)), -3.0, 3.0)
    vol_delta = np.zeros(n, dtype=np.float64)
    if n > 2:
        vol_delta[2:] = vol_exp[2:] - vol_exp[:-2]

    clv = np.clip(((2.0 * close - high - low) / hl_range) * np.minimum(2.0, hl_range / atr), -3.0, 3.0)

    prev_h8 = pd.Series(high).shift(1).rolling(8, min_periods=1).max().to_numpy(dtype=np.float64)
    prev_l8 = pd.Series(low).shift(1).rolling(8, min_periods=1).min().to_numpy(dtype=np.float64)
    bos = np.zeros(n, dtype=np.float64)
    bull_bos = np.isfinite(prev_h8) & (close > prev_h8)
    bear_bos = np.isfinite(prev_l8) & (close < prev_l8)
    bos[bull_bos] = (close[bull_bos] - prev_h8[bull_bos]) / atr[bull_bos]
    bos[bear_bos] = -(prev_l8[bear_bos] - close[bear_bos]) / atr[bear_bos]
    bos = np.clip(bos, -5.0, 5.0)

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

    ema8 = _ema(close, cfg.ema_fast)
    ema12 = _ema(close, cfg.ema_slow)
    overext = np.clip((close - ema8) / atr, -6.0, 6.0)
    ext12 = np.clip((close - ema12) / atr, -5.0, 5.0)

    abs_dc = np.abs(np.diff(close, prepend=close[0]))
    sum_abs = pd.Series(abs_dc).rolling(12, min_periods=1).sum().to_numpy(dtype=np.float64)
    net_dc = np.zeros(n, dtype=np.float64)
    if n > 12:
        net_dc[12:] = np.abs(close[12:] - close[:-12])
    ker_12 = np.clip(net_dc / np.maximum(sum_abs, eps), 0.0, 1.0)

    log_c = np.log(np.maximum(close, eps))
    r1 = np.diff(log_c, prepend=log_c[0])
    r5 = np.zeros(n, dtype=np.float64)
    r12 = np.zeros(n, dtype=np.float64)
    if n > 5:
        r5[5:] = log_c[5:] - log_c[:-5]
    if n > 12:
        r12[12:] = log_c[12:] - log_c[:-12]

    s_r1 = pd.Series(r1)
    v1_120 = s_r1.rolling(120, min_periods=30).var(ddof=1).to_numpy(dtype=np.float64)
    v5_120 = pd.Series(r5).rolling(120, min_periods=30).var(ddof=1).to_numpy(dtype=np.float64)
    vr_reg = np.where(np.isfinite(v1_120) & np.isfinite(v5_120) & (v1_120 > 1e-16), (v5_120 / (5.0 * v1_120)) - 1.0, 0.0)
    vr_reg = np.clip(vr_reg, -0.6, 0.6)

    v1_240 = s_r1.rolling(240, min_periods=40).var(ddof=1).to_numpy(dtype=np.float64)
    v12_240 = pd.Series(r12).rolling(240, min_periods=40).var(ddof=1).to_numpy(dtype=np.float64)
    vr12_roll = np.where(np.isfinite(v1_240) & np.isfinite(v12_240) & (v1_240 > 1e-16), v12_240 / (12.0 * v1_240), 1.0)
    ac1_roll = s_r1.rolling(240, min_periods=40).corr(s_r1.shift(1)).fillna(0.0).to_numpy(dtype=np.float64)
    ac1_roll = np.where(np.isfinite(ac1_roll), ac1_roll, 0.0)
    pi_t = 1.0 / (1.0 + np.exp(-np.clip(8.0 * (vr12_roll - 1.02) + 25.0 * ac1_roll, -10.0, 10.0)))

    X = np.column_stack([
        kal_v, kal_a, roc_acc, cusum, vol_exp, vol_delta, clv, bos, sweep,
        overext, ext12, ker_12, vr_reg, pi_t,
        roc_acc * vr_reg, overext * np.abs(overext), pi_t * overext, pi_t * cusum,
    ])
    mu = np.asarray(cfg.mu, dtype=np.float64)
    sd = np.asarray(cfg.sd, dtype=np.float64)
    Xs = (X - mu) / sd
    p_long = 1.0 / (1.0 + np.exp(-np.clip(Xs @ np.asarray(cfg.w_long) + cfg.b_long, -15.0, 15.0)))
    p_short = 1.0 / (1.0 + np.exp(-np.clip(Xs @ np.asarray(cfg.w_short) + cfg.b_short, -15.0, 15.0)))
    edge_long = p_long - p_short
    pred_r6 = cfg.ridge_b + Xs @ np.asarray(cfg.ridge_w)

    sgn_v = np.sign(kal_v)
    exh_pressure = np.clip(
        0.50 * np.tanh(np.maximum(0.0, np.abs(ext12) - 1.1) / 1.2)
        + 0.30 * np.maximum(0.0, -sgn_v * np.tanh(kal_a / 1.2))
        + 0.20 * np.maximum(0.0, -sgn_v * np.tanh(sweep / 0.6)),
        0.0,
        1.0,
    )

    is_ready = np.arange(n) >= cfg.warmup_bars
    return pd.DataFrame(
        {
            "atr": atr,
            "kalman_vel_z": kal_v,
            "kalman_acc_z": kal_a,
            "roc_accel": roc_acc,
            "cusum_signed": cusum,
            "vol_expansion": vol_exp,
            "vol_delta": vol_delta,
            "clv_impulse": clv,
            "struct_bos": bos,
            "sweep_reject": sweep,
            "overextension_z": overext,
            "ext_12": ext12,
            "ker_12": ker_12,
            "causal_vr_regime": vr_reg,
            "causal_persistence": pi_t,
            "p_long": p_long,
            "p_short": p_short,
            "edge_long": edge_long,
            "pred_r6": pred_r6,
            "exhaustion_pressure": exh_pressure,
            "is_ready": is_ready,
        },
        index=df.index,
    )


class EarlyTrendIndicator:
    """Streaming bar-by-bar M5 Early-Trend sensor with exact vectorized parity & non-mutating provisional peek."""

    def __init__(self, config: EarlyTrendConfig | None = None) -> None:
        self.config = config or EarlyTrendConfig()
        self._F = np.array([[1.0, 1.0, 0.5], [0.0, 1.0, 1.0], [0.0, 0.0, 0.75]], dtype=np.float64)
        self._FT = self._F.T
        self.reset()

    def reset(self) -> None:
        self._count: int = 0
        self._tr_win: deque[float] = deque(maxlen=self.config.atr_period)
        self._park_win: deque[float] = deque(maxlen=14)
        self._gk_win: deque[float] = deque(maxlen=24)
        self._vol_exp_win: deque[float] = deque(maxlen=3)
        self._close_win: deque[float] = deque(maxlen=13)
        self._abs_dc_win: deque[float] = deque(maxlen=12)
        self._prev_highs: deque[float] = deque(maxlen=10)
        self._prev_lows: deque[float] = deque(maxlen=10)
        self._log_c_win: deque[float] = deque(maxlen=13)
        self._r1_win_241: deque[float] = deque(maxlen=241)
        self._r5_win_120: deque[float] = deque(maxlen=120)
        self._r12_win_240: deque[float] = deque(maxlen=240)
        self._prev_close: float | None = None
        self._ema8: float | None = None
        self._ema12: float | None = None
        self._s_pos: float = 0.0
        self._s_neg: float = 0.0
        self._kal_x: np.ndarray | None = None
        self._kal_P: np.ndarray | None = None
        self._prev_edge_long: float | None = None
        self.last: EarlyTrendSnapshot | None = None

    def update(
        self,
        open_p: float,
        high: float,
        low: float,
        close: float,
        *,
        is_provisional: bool = False,
        bar_progress: float = 1.0,
    ) -> EarlyTrendSnapshot:
        """Ingest one OHLC bar and return EarlyTrendSnapshot."""
        cfg = self.config
        o = float(open_p)
        h = float(high)
        lo = float(low)
        c = float(close)
        idx = self._count
        self._count += 1

        # 1. True range & ATR(14)
        if self._prev_close is None:
            tr = max(0.0, h - lo)
        else:
            tr = max(h - lo, abs(h - self._prev_close), abs(lo - self._prev_close))
        self._tr_win.append(tr)
        atr = max(float(sum(self._tr_win) / len(self._tr_win)), c * 1e-5, 1e-9)

        eps = max(c * 1e-5, 1e-9)
        hl_range = max(h - lo, eps)
        park_bar_var = (hl_range * hl_range) / (4.0 * math.log(2.0))
        self._park_win.append(park_bar_var)
        park_var = float(sum(self._park_win) / len(self._park_win))

        # 2. Kalman 3-state
        if self._kal_x is None or self._kal_P is None:
            self._kal_x = np.array([c, 0.0, 0.0], dtype=np.float64)
            r0 = max(park_var, (c * 1e-4) ** 2, 1e-12)
            self._kal_P = np.diag([r0, r0 * 0.25, r0 * 0.10])
        r_t = max(park_var, (c * 1e-4) ** 2, 1e-12)
        x_pred = self._F @ self._kal_x
        P_pred = self._F @ self._kal_P @ self._FT
        P_pred[0, 0] += 0.01 * r_t
        P_pred[1, 1] += 0.08 * r_t
        P_pred[2, 2] += 0.15 * r_t
        y = c - x_pred[0]
        S = max(P_pred[0, 0] + r_t, 1e-18)
        k0, k1, k2 = P_pred[0, 0] / S, P_pred[1, 0] / S, P_pred[2, 0] / S
        self._kal_x[0] = x_pred[0] + k0 * y
        self._kal_x[1] = x_pred[1] + k1 * y
        self._kal_x[2] = x_pred[2] + k2 * y
        p00, p01, p02 = P_pred[0, 0], P_pred[0, 1], P_pred[0, 2]
        self._kal_P[0, 0] = P_pred[0, 0] - k0 * p00
        self._kal_P[0, 1] = P_pred[0, 1] - k0 * p01
        self._kal_P[0, 2] = P_pred[0, 2] - k0 * p02
        self._kal_P[1, 0] = P_pred[1, 0] - k1 * p00
        self._kal_P[1, 1] = P_pred[1, 1] - k1 * p01
        self._kal_P[1, 2] = P_pred[1, 2] - k1 * p02
        self._kal_P[2, 0] = P_pred[2, 0] - k2 * p00
        self._kal_P[2, 1] = P_pred[2, 1] - k2 * p01
        self._kal_P[2, 2] = P_pred[2, 2] - k2 * p02
        kal_v = max(-6.0, min(6.0, self._kal_x[1] / math.sqrt(max(self._kal_P[1, 1], 1e-18))))
        kal_a = max(-6.0, min(6.0, self._kal_x[2] / math.sqrt(max(self._kal_P[2, 2], 1e-18))))

        # 3. ROC acceleration & KER_12
        dc = 0.0 if self._prev_close is None else (c - self._prev_close)
        self._abs_dc_win.append(abs(dc))
        self._close_win.append(c)
        roc3 = (c - self._close_win[-4]) / (math.sqrt(3.0) * atr) if len(self._close_win) >= 4 else 0.0
        roc9 = (c - self._close_win[-10]) / (math.sqrt(9.0) * atr) if len(self._close_win) >= 10 else 0.0
        roc_acc = max(-6.0, min(6.0, roc3 - roc9))

        net_dc = abs(c - self._close_win[0]) if len(self._close_win) == 13 else 0.0
        sum_abs = max(float(sum(self._abs_dc_win)), eps)
        ker_12 = max(0.0, min(1.0, net_dc / sum_abs))

        # 4. CUSUM
        if self._prev_close is not None:
            zi = dc / atr
            self._s_pos = max(0.0, cfg.cusum_decay * self._s_pos + zi - cfg.cusum_drift)
            self._s_neg = max(0.0, cfg.cusum_decay * self._s_neg - zi - cfg.cusum_drift)
        cusum = max(-6.0, min(6.0, self._s_pos - self._s_neg))

        # 5. Garman-Klass vol expansion & vol_delta
        log_hl = math.log(max(h, eps) / max(lo, eps))
        log_co = math.log(max(c, eps) / max(o, eps))
        gk_v = max(0.5 * log_hl * log_hl - (2.0 * math.log(2.0) - 1.0) * log_co * log_co, 1e-14)
        self._gk_win.append(gk_v)
        gk_list = list(self._gk_win)
        sig5 = math.sqrt(sum(gk_list[-5:]) / min(len(gk_list), 5))
        sig24 = math.sqrt(sum(gk_list) / len(gk_list))
        vol_exp = max(-3.0, min(3.0, math.log(sig5 / max(sig24, 1e-12))))
        self._vol_exp_win.append(vol_exp)
        vol_delta = max(-3.0, min(3.0, self._vol_exp_win[-1] - self._vol_exp_win[0])) if len(self._vol_exp_win) == 3 else 0.0

        # 6. CLV, BOS, Sweep
        clv = max(-3.0, min(3.0, ((2.0 * c - h - lo) / hl_range) * min(2.0, hl_range / atr)))
        bos = 0.0
        sweep = 0.0
        if len(self._prev_highs) >= 1:
            ph_list = list(self._prev_highs)
            pl_list = list(self._prev_lows)
            ph8 = max(ph_list[-8:])
            pl8 = min(pl_list[-8:])
            if c > ph8:
                bos = (c - ph8) / atr
            elif c < pl8:
                bos = -(pl8 - c) / atr
            bos = max(-5.0, min(5.0, bos))

            ph10 = max(ph_list)
            pl10 = min(pl_list)
            body_top = max(o, c)
            body_bot = min(o, c)
            if h > ph10 and c < ph10:
                sweep -= (h - body_top) / atr
            if lo < pl10 and c > pl10:
                sweep += (body_bot - lo) / atr
            sweep = max(-5.0, min(5.0, sweep))

        self._prev_highs.append(h)
        self._prev_lows.append(lo)

        # 7. EMAs & overextensions
        a8 = 2.0 / (cfg.ema_fast + 1.0)
        a12 = 2.0 / (cfg.ema_slow + 1.0)
        self._ema8 = c if self._ema8 is None else (a8 * c + (1.0 - a8) * self._ema8)
        self._ema12 = c if self._ema12 is None else (a12 * c + (1.0 - a12) * self._ema12)
        overext = max(-6.0, min(6.0, (c - self._ema8) / atr))
        ext12 = max(-5.0, min(5.0, (c - self._ema12) / atr))

        # 8. Rolling VR & causal persistence (matching pandas rolling ddof=1 / corr exactly)
        lc = math.log(max(c, eps))
        r1_val = 0.0 if not self._log_c_win else (lc - self._log_c_win[-1])
        self._log_c_win.append(lc)
        r5_val = (lc - self._log_c_win[-6]) if len(self._log_c_win) >= 6 else 0.0
        r12_val = (lc - self._log_c_win[-13]) if len(self._log_c_win) >= 13 else 0.0
        self._r1_win_241.append(r1_val)
        self._r5_win_120.append(r5_val)
        self._r12_win_240.append(r12_val)

        vr_reg = 0.0
        if len(self._r1_win_241) >= 30:
            r1_120 = np.asarray(list(self._r1_win_241)[-120:], dtype=np.float64)
            r5_120 = np.asarray(self._r5_win_120, dtype=np.float64)
            v1_120 = float(np.var(r1_120, ddof=1))
            v5_120 = float(np.var(r5_120, ddof=1))
            if v1_120 > 1e-16:
                vr_reg = max(-0.6, min(0.6, (v5_120 / (5.0 * v1_120)) - 1.0))

        vr12_roll = 1.0
        ac1_roll = 0.0
        if len(self._r1_win_241) >= 40:
            r1_list = list(self._r1_win_241)
            r1_240 = np.asarray(r1_list[-240:], dtype=np.float64)
            r12_240 = np.asarray(self._r12_win_240, dtype=np.float64)
            v1_240 = float(np.var(r1_240, ddof=1))
            v12_240 = float(np.var(r12_240, ddof=1))
            if v1_240 > 1e-16:
                vr12_roll = v12_240 / (12.0 * v1_240)
            r1_241 = np.asarray(r1_list, dtype=np.float64)
            a_cur = r1_241[1:]
            a_lag = r1_241[:-1]
            if len(a_cur) >= 40:
                sa = float(np.std(a_cur))
                sb = float(np.std(a_lag))
                if sa > 1e-15 and sb > 1e-15:
                    ac1_roll = float(np.corrcoef(a_cur, a_lag)[0, 1])

        logit_pi = max(-10.0, min(10.0, 8.0 * (vr12_roll - 1.02) + 25.0 * ac1_roll))
        pi_t = 1.0 / (1.0 + math.exp(-logit_pi))

        feat_vec = np.array([
            kal_v, kal_a, roc_acc, cusum, vol_exp, vol_delta, clv, bos, sweep,
            overext, ext12, ker_12, vr_reg, pi_t,
            roc_acc * vr_reg, overext * abs(overext), pi_t * overext, pi_t * cusum,
        ], dtype=np.float64)
        p_long, p_short, edge_long, pred_r6 = _score_vector(feat_vec, cfg)

        sgn_v = 1.0 if kal_v > 0 else (-1.0 if kal_v < 0 else 0.0)
        exh_pressure = max(
            0.0,
            min(
                1.0,
                0.50 * math.tanh(max(0.0, abs(ext12) - 1.1) / 1.2)
                + 0.30 * max(0.0, -sgn_v * math.tanh(kal_a / 1.2))
                + 0.20 * max(0.0, -sgn_v * math.tanh(sweep / 0.6)),
            ),
        )

        prev_edge = self._prev_edge_long
        self._prev_edge_long = edge_long
        self._prev_close = c

        snap = EarlyTrendSnapshot(
            atr=atr,
            kalman_vel_z=kal_v,
            kalman_acc_z=kal_a,
            roc_accel=roc_acc,
            cusum_signed=cusum,
            vol_expansion=vol_exp,
            vol_delta=vol_delta,
            clv_impulse=clv,
            struct_bos=bos,
            sweep_reject=sweep,
            overextension_z=overext,
            ext_12=ext12,
            ker_12=ker_12,
            causal_vr_regime=vr_reg,
            causal_persistence=pi_t,
            p_long=p_long,
            p_short=p_short,
            edge_long=edge_long,
            prev_edge_long=prev_edge,
            pred_r6=pred_r6,
            exhaustion_pressure=exh_pressure,
            is_ready=(idx >= cfg.warmup_bars),
            model_cohort=cfg.model_cohort,
            is_provisional=is_provisional,
            bar_progress=float(bar_progress),
        )
        self.last = snap
        return snap

    def peek_provisional(
        self,
        open_p: float,
        high: float,
        low: float,
        close: float,
        bar_progress: float = 0.5,
    ) -> EarlyTrendSnapshot:
        """Evaluate a forming intrabar candle WITHOUT mutating closed-bar internal state."""
        clone = copy.deepcopy(self)
        return clone.update(
            open_p,
            high,
            low,
            close,
            is_provisional=True,
            bar_progress=bar_progress,
        )

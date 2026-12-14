# High-Precision 5-Minute (M5) Trend-Scalping Signal Engine: Quantitative Research, Engineering & Integration Report

> **Core Mission Result — Replacing Legacy Lag Without Trade Filtering:** Legacy `Sgnlz` (`M0`) enters **10.0 M5 bars (50 minutes) late** after a mean `+2.089 ATR` prior displacement, capturing only **8.3%** of moves in the earliest 35% of a swing and suffering **52.3% immediate next-bar reversals** (`-0.2166R` OOS net expectancy on Real Markets). Replacing the underlying signal-generation mathematics with a **causal kinematic + overextension-penalized L2-logistic / Ridge state-space engine (`M7_WALKFORWARD_ML` / production `early_trend_v2`)** cuts median detection delay by **10× to 1.0 bar**, boosts early-35% trend capture **8× to 66.3%**, **increases signal frequency (+11.7% at `1.12×` baseline, or `+88%` at `th=0.025`)**, eliminates the inverted `A+ < B` grade bug, and improves OOS realistic net expectancy by **`+0.069R/trade`** on Real Markets (`+0.150R/trade` across all 95 symbols) under identical execution and cost assumptions.

---

## 1. Deliverables 1 & 8 — Executive Summary & Forensic Investigation of Why Legacy `Sgnlz` Failed

### 1.1 Empirical Microstructure Audit of the 95-Symbol Universe
An exhaustive statistical audit of **95 Deriv symbols (683,216 M5 OHLC bars, spanning 28–42 days from 2026-10-20 to 2026-11-30)** plus the live/paper SQLite trade journal (`data/squeeze_tme.db`) immediately explains why a conventional M5 momentum-breakout system bled across accounts: **Deriv instruments partition into three fundamentally distinct stochastic regimes.**

| Cohort | Asset Classes (Count) | Med Range (bps) | AC(1) | Vol AC(1) | Q5(r) % Sig (p<0.05) | Q5(\|r\|) Med | Q5(\|r\|) % Sig | VR(12) | VR(24) | Realistic RT Cost (bps) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **A: Real Markets** (`n=48`) | `otc_indices` (12) | 7.68 | +0.0137 | +0.1384 | 33.3% | 354.7 | **100.0%** | 0.9998 | 1.0483 | 3.0 |
| | `crypto` (2) | 18.65 | -0.0039 | +0.2594 | 0.0% | 1,934.9 | **100.0%** | 1.0171 | 0.9826 | 5.0 |
| | `metals` (5) | 18.46 | -0.0057 | +0.1957 | 40.0% | 1,238.7 | **100.0%** | 0.9262 | 0.9554 | 3.0 |
| | `fx_majors` (14) | 2.54 | -0.0151 | +0.2061 | 21.4% | 1,095.8 | **100.0%** | 0.9200 | 0.9024 | 1.2 |
| | `fx_minors` (11) | 3.02 | -0.0167 | +0.1896 | **81.8%** | 656.2 | **100.0%** | 0.9206 | 0.8913 | 2.2 |
| | `fx_baskets` (4) | 1.74 | -0.0101 | +0.1874 | 25.0% | 872.1 | **100.0%** | 0.9456 | 0.9387 | 2.4 |
| **B: Structured Synthetics** (`n=24`) | `crash_boom` (20) | 2.47 | -0.0030 | -0.0008 | 5.0% | 3.8 | 5.0% | 0.9925 | 0.9935 | 6.0 |
| | `daily_reset` (2) | 72.34 | -0.0082 | +0.0034 | 0.0% | 2.5 | 0.0% | 0.9414 | 0.8999 | 4.5 |
| | `range_break` (2) | 3.65 | -0.0091 | -0.0046 | 50.0% | 4.2 | 0.0% | 0.9763 | 0.9792 | 5.5 |
| **C: PRNG Martingales** (`n=23`) | `vol_indices` (13) | 21.86 | +0.0038 | -0.0006 | 7.7% | 3.5 | 7.7% | 0.9938 | 0.9955 | 4.5 |
| | `step_indices` (5) | 5.60 | +0.0013 | -0.0056 | 0.0% | 4.8 | 0.0% | 1.0169 | 1.0177 | 4.0 |
| | `jump_indices` (5) | 23.75 | -0.0016 | -0.0021 | 0.0% | 4.4 | 0.0% | 1.0014 | 1.0045 | 7.0 |

![Deriv 95-Symbol Microstructure Map](../reports/m5_research/charts/01_market_microstructure_map.png)

**Critical Structural Finding:**
- **48/48 Real Financial Markets (`Cohort A`)** exhibit extreme, statistically exploitable volatility clustering (`Q5(|r|) = 355–1,935`, 100% significant at $p < 0.05$), persistent intraday equity-index drift (`otc_indices` `AC1 = +0.0137`, `VR24 = 1.0483`), and short-horizon microstructure mean reversion in FX (`fx_majors/minors` `AC1 = -0.015..-0.017`, `VR12 = 0.920`).
- **23/23 Symmetric PRNG Synthetics (`Cohort C`)** — *including all 5 symbols enabled by default in `config/symbols.yaml` (`R_10`, `R_25`, `R_50`, `R_75`, `R_100`)* — are cryptographically close to **zero-memory IID martingales** (`VR5/12/24 ≈ 1.000`, `0%–7.7%` significant `Q5(r)` and `Q5(|r|)`). No causal technical indicator can manufacture sustained directional edge on symmetric PRNG noise after spread.
- Therefore, **all model fitting, walk-forward validation, and threshold selection were conducted strictly on `Cohort A` (Real Markets)** to avoid fitting noise, while reporting `Cohort B/C` and the full 95-symbol universe separately for transparency.

### 1.2 Five Root Causes Behind Legacy `Sgnlz` Losses
Empirical results across untouched out-of-sample tests (`reports/m5_research/baseline_audit.json`) confirm why legacy signals reversed immediately or exhausted right after execution:

1. **Structural Double-Lag (`20`-Bar Window + Positive Slope Requirement):** `Squeeze.pine` (`bot/indicators/squeeze.py`) fits a linear regression over `lengthKC=20` of `(close - mid(Donchian20, SMA20))`. By the time `sqz_fired` (`SQUEEZE_ON -> SQUEEZE_OFF`) triggers alongside `delta_val` confirmation, price has already traveled a **mean `+2.089 ATR` over the preceding 5 bars** (median `+2.178 ATR`), with the trigger candle itself consuming **`1.098 ATR`**.
2. **Extreme Entry Delay:** Median detection delay from true M5 ZigZag swing initiation (`±1.5 ATR`) is **`10.0` bars (50 minutes)** (`mean = 12.75 bars`), leaving only **`8.3%` Early-35% capture** and producing **`52.3%` immediate next-bar opposing candles** plus **`41.0%` short-lived exhaustion** (`MFE < 0.75R` followed by full SL).
3. **Inverted Signal Grading (`A+` Underperformed `B`):** Because legacy `SignalEngine` awarded higher confidence/grade to larger 20-bar `normalized_momentum` and expansion breakouts, higher grades systematically selected **exhausted blow-off bars** OOS:
   - Legacy `A+` (`n=139`): Gross **`-0.0141R`** (`WR 42.4%`, `ImmRev 53.2%`), Net `-0.2635R`
   - Legacy `A` (`n=2,326`): Gross **`-0.0381R`** (`WR 42.2%`, `ImmRev 51.3%`), Net `-0.3858R`
   - Legacy `B+` (`n=1,922`): Gross `+0.0260R` (`WR 43.2%`), Net `-0.2816R`
   - Legacy `B` (`n=229`): Gross **`+0.1103R`** (`WR 46.7%`), Net `-0.1912R`
4. **`SQUEEZE_FIRE` Drag vs `ZERO_LINE_BOUNCE`:** `SQUEEZE_FIRE` accounted for `3,098` trades at **`-0.0280R` gross** (`-0.3791R` net), whereas `ZERO_LINE_BOUNCE` (`n=343`) achieved `+0.1190R` gross because it entered after pullback reset rather than expansion extremes.
5. **Broker Friction Double-Counting (`PaperBroker`) + Live Journal Proof:** `bot/deriv/execution.py` applies full `(spread_bps + slippage_bps)` on entry **AND** full `(spread_bps + slippage_bps)` on exit (`2×` full spread + slippage), inflating legacy net cost drag to `-0.7337R/trade` on Real Markets (`-0.2166R` under realistic half-spread-per-side accounting). In `data/squeeze_tme.db`, **6 of 8 recorded trades hit `STOP_LOSS`**, and **3 of 8** (`BOOM1000` `MFE=0.017R`, `stpRNG3` `MFE=0.000R`, `JD10` `MFE=0.000R`) reversed instantaneously after entry.

---

## 2. Deliverable 2 — Feature Orthogonality & Predictive Signal Content

We computed **22 strictly causal candidate features** spanning families A–E across the **Training split (`0%–55%`, `n=166,267` M5 bars on Real Markets)**.

![M5 Feature Orthogonality and IC](../reports/m5_research/charts/02_feature_orthogonality_ic.png)

1. **Extreme Redundancy Among Conventional Trend/Momentum Indicators:** `quad_slope_z` (`VIF = 3,071.3`), `quad_accel_z` (`VIF = 1,248.2`), `overextension_z` (`VIF = 862.3`), `hma_curv_z` (`VIF = 165.0`), `hma_slope_z` (`VIF = 101.3`), `kalman_vel_z` (`VIF = 93.9`) collapse to **6 genuinely orthogonal axes**: Trend Velocity, Kinematic Acceleration/Turning, Micro-Overextension, Volatility Expansion & Delta, Structural BOS / Sweep Rejection, and Causal Persistence Regime.
2. **Early-Swing vs Late-Exhaustion Separation:** On labeled Real-Market turning-point initiation bars, **`roc_accel` (`AUC = 0.6386`)**, **`kalman_acc_z` (`0.6026`)**, **`hma_curv_z` (`0.5998`)**, **`clv_impulse` (`0.5698`)**, and **`sweep_reject` (`0.5622`)** fire right at trend birth, whereas **`sqz_mom_z` (`AUC = 0.2754`)**, **`overextension_z` (`0.3520`)**, **`cusum_signed` (`0.4282`)**, and **`multiscale_align` (`0.4471`)** systematically fire *late*.

---

## 3. Deliverable 3 — Comparative Evaluation of All 8 Signal-Generation Methodologies

All 8 architectures (`M0`–`M7`) were evaluated identically on the **untouched Out-of-Sample split (`70%–100%`)** under causal next-open execution, `1.5R TP : 1.0R SL` triple-barrier payoffs, **zero look-ahead**, and realistic half-spread + slippage costs (`reports/m5_research/model_comparison.json`).

| Model | Sel. Thresh | OOS Trades (`n`) | Sig / Sess | Win Rate Gross | Win Rate Net | PF Gross | PF Net | Gross Exp (`R`) | Realistic Net Exp (`R`) | Net 95% Boot CI | Avg Win (`R`) | Avg Loss (`R`) | R:R (`Net`) | Max DD (`R`) | Max Consec Loss | Med Delay (bars) | Early-35% Cap | Imm Rev % | Short Exhaust % | All-95 Net Exp (`R`) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`M0_SGNLZ_BASELINE`** | 0.000 | 1,980 | 6.18 | 43.3% | 41.4% | 0.99 | 0.68 | -0.0049 | -0.2166 | [-0.272, -0.164] | +1.108 | -1.153 | 0.96 | 444.1 | 16 | 10.0 | 8.3% | 52.3% | 41.0% | -0.3291 |
| `M1_KALMAN_KINEMATIC` | 0.450 | 3,848 | 12.02 | 42.2% | 39.3% | 0.93 | 0.71 | -0.0350 | -0.1794 | [-0.216, -0.144] | +1.132 | -1.028 | 1.10 | 697.5 | 13 | 2.0 | 30.7% | 50.7% | 39.0% | -0.2462 |
| `M2_LOWLAG_CURVATURE` | 0.350 | 3,901 | 12.18 | 40.9% | 38.5% | 0.91 | 0.69 | -0.0496 | -0.1940 | [-0.230, -0.161] | +1.130 | -1.022 | 1.11 | 776.3 | 18 | 2.0 | 32.5% | 52.2% | 41.2% | -0.2385 |
| `M3_MOMENTUM_ACCEL` | 1.050 | 2,954 | 9.23 | 40.6% | 37.8% | 0.85 | 0.65 | -0.0810 | -0.2264 | [-0.269, -0.176] | +1.106 | -1.036 | 1.07 | 673.0 | 14 | 3.0 | 33.1% | 52.7% | 40.9% | -0.2538 |
| `M4_VOL_CUSUM_IGNITION` | 0.700 | 3,703 | 11.57 | 42.2% | 39.2% | 0.92 | 0.70 | -0.0424 | -0.1889 | [-0.231, -0.150] | +1.123 | -1.035 | 1.08 | 702.2 | 16 | 6.0 | 17.0% | 50.3% | 39.9% | -0.2404 |
| `M5_PRICE_ACTION_MSS` | 0.720 | 3,881 | 12.12 | 41.2% | 38.3% | 0.89 | 0.67 | -0.0621 | -0.2070 | [-0.245, -0.170] | +1.120 | -1.030 | 1.09 | 814.0 | 17 | 5.0 | 27.4% | 50.5% | 40.4% | -0.2561 |
| `M6_REGIME_KINEMATIC` | 0.460 | 2,134 | 6.67 | 41.2% | 38.1% | 0.90 | 0.68 | -0.0562 | -0.2000 | [-0.247, -0.151] | +1.128 | -1.016 | 1.11 | 429.9 | 14 | **1.0** | 48.3% | 51.3% | 41.0% | -0.2868 |
| **`M7_WALKFORWARD_ML`** | **0.055** | **2,211** | **6.91** | **42.7%** | **40.3%** | **1.00** | **0.75** | **-0.0020** | **-0.1476** | **[-0.192, -0.097]** | **+1.125** | **-1.005** | **1.12** | **327.9** | **11** | **1.0** | **66.3%** | **50.2%** | **37.7%** | **-0.1791** |

![8-Model Untouched OOS Comparison](../reports/m5_research/charts/03_model_comparison_oos.png)

Under **`2.0R TP : 1.0R SL` (`tp2_oos_real_markets`)**, `M7` again leads on Net PF (`0.7482` vs `0.7224` `M0` / `0.6685` `M6`) and Net Expectancy (`-0.1584R` vs `-0.1950R` `M0`).

---

## 4. Deliverable 4 — Best-Performing Architecture & Exact Mathematical Formulation

### 4.1 What `M7` Discovered: Band-Pass Trend Velocity Minus Micro-Overextension

| Standardized Feature $z_j$ | $w_{\text{long}}$ | $w_{\text{short}}$ | Ridge $w_{r6}$ | Physical Role |
|---|---:|---:|---:|---|
| `kalman_vel_z` | **+0.0957** | **-0.1165** | **+0.0638** | Intermediate Kalman trend drift (+) |
| `ext_12` | **+0.0929** | **-0.0921** | **+0.0977** | 12-bar displacement above `EMA12` (+) |
| `overextension_z` | **-0.2569** | **+0.2708** | **-0.2082** | **Immediate chase penalty** above `EMA8` (-) |
| `overext * \|overext\|` | **+0.0746** | **-0.0655** | **+0.0820** | Convex tail term capturing genuine extreme-drift continuation |
| `clv_impulse` | **+0.0442** | **-0.0495** | **+0.0498** | Bar close conviction near high/low (+) |
| `cusum_signed` | **-0.0411** | **+0.0451** | **-0.0687** | Penalizes stale late cumulative runs (-) |
| `struct_bos` | **-0.0288** | **+0.0120** | **-0.0230** | Penalizes chasing already-printed structural breaks (-) |

### 4.2 Exact Causal Equations (`bot/indicators/early_trend.py`)
1. **Causal ATR ($n=14$):** $\text{ATR}_t = \max\left(\frac{1}{\min(t+1,14)}\sum_{k=0}^{13} \text{TR}_{t-k},\; 10^{-5} C_t,\; 10^{-9}\right)$.
2. **3-State Constant-Acceleration Kalman Filter:** $v_t^{\text{kal}} = \hat{x}_{t,1} / \text{ATR}_t$, $a_t^{\text{kal}} = \hat{x}_{t,2} / \text{ATR}_t$.
3. **Standardized State Vector ($18$ dimensions):** $z_{t,j} = \text{clip}((f_{t,j}-\mu_j)/\sigma_j, -6, 6)$ using Train-split constants only.
4. **Directional Probability Edge & Expected Move:**
   $$P_{\text{long},t} = \sigma\!\left(\mathbf{w}_{\text{long}}^\top \mathbf{z}_t + b_{\text{long}}\right), \quad P_{\text{short},t} = \sigma\!\left(\mathbf{w}_{\text{short}}^\top \mathbf{z}_t + b_{\text{short}}\right)$$
   $$E_t = P_{\text{long},t} - P_{\text{short},t}, \qquad \hat{r}_{6,t} = \mathbf{w}_{\text{ridge}}^\top \mathbf{z}_t + b_{\text{ridge}}$$
5. **Exhaustion Pressure ($X_t \in [0, 1]$):** Weighted sum of extreme extension, decelerating Kalman acceleration against velocity, opposing liquidity-sweep rejection, and falling directional edge.

### 4.3 Production Signal State Machine (`bot/strategy/early_trend_signals.py`)
- **Early BUY / SELL (`NEW_OPPORTUNITY`):** $E_t \ge \theta_{\text{edge}}$ ($0.055$), $E_{t-1} < \theta_{\text{edge}}$, aligned $\hat{r}_{6,t}$; sub-typed as `SWEEP_REVERSAL`, `EXHAUSTION_TURN`, or `EARLY_IGNITION`.
- **Trend Continuation (`CONTINUATION / PULLBACK_RESUMPTION`):** Validated onset inside aligned intermediate Kalman velocity ($d \cdot v_t^{\text{kal}} \ge 0.45$) while immediate micro-extension remains reset ($d \cdot \text{overext}_t \le 0.40$).
- **Exit & Trend-Exhaustion Warnings:** `MOMENTUM_WEAKENING`, `REVERSAL_WARNING`, `EXIT_WARNING`, `MOMENTUM_STRENGTHENING`.
- **Provisional vs Confirmed Intrabar Separation:** Non-mutating `peek_provisional(candle, bar_progress)` tags `PROVISIONAL` alerts without repainting closed-bar state (`97.49%` next-bar directional persistence, `+0.034R` to `+0.102R` entry price gain across `bar_progress` `0.80 -> 0.40`).

---

## 5. Deliverable 5 & Aggressiveness vs Accuracy Pareto Frontier

![Aggressiveness vs Accuracy Pareto Frontier](../reports/m5_research/charts/04_aggressiveness_accuracy_pareto.png)

| `M7` Operating Profile | `edge_threshold` | OOS Trades (`n`) | Freq Ratio vs `M0` | Sig / Sess | Win Rate (Gross) | Gross Exp (`R`) | Net Exp (`R`) | Med Delay | Imm Rev % |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **High-Frequency Aggressive** | `0.025` | 3,723 | **1.88×** | 11.63 | 43.3% | **`+0.0150R`** | **`-0.1296R`** | 2.0 bars | **48.9%** |
| **Production Balanced Default** | **`0.055`** | **2,211** | **1.12×** | **6.91** | **42.7%** | `-0.0020R` | `-0.1476R` | **1.0 bar** | 50.2% |
| Semi-Selective | `0.070` | 1,296 | 0.66× | 4.05 | 43.7% | `+0.0377R` | **`-0.1075R`** | 1.0 bar | 51.4% |
| High-Conviction Surge | `0.120` | 218 | 0.11× | 0.68 | **54.6%** | **`+0.2262R`** | **`+0.0816R`** | **0.0 bars** | **44.5%** |

---

## 6. Deliverable 6 — 6-Regime, Walk-Forward, Grade Calibration & Production Replay Validation

![6-Regime Untouched OOS Performance Matrix](../reports/m5_research/charts/05_regime_performance_heatmap.png)

![Calibration, 4-Fold Walk-Forward & Production Replay](../reports/m5_research/charts/06_calibration_and_walkforward.png)

| Asset Class (`OOS 70%-100%`) | `M0` Gross (`R`) | `M0` Net (`R`) | `M7` Gross (`R`) | `M7` Net (`R`) | Outcome (`M7` vs `M0`) |
|---|---:|---:|---:|---:|---|
| `otc_indices` | -0.0687 | -0.2087 | **`+0.0946`** | **`-0.0480`** | **+0.163R Gross / +0.161R Net** |
| `fx_minors` | +0.0038 | -0.2798 | **`+0.0729`** | **`-0.1306`** | **+0.069R Gross / +0.149R Net** |
| `crash_boom` | +0.0393 | -0.6110 | **`+0.2072`** | **`-0.2429`** | **+0.168R Gross / +0.368R Net** |
| `daily_reset` | -0.0633 | -0.0899 | **`+0.0620`** | **`+0.0338`** | **Net-profitable (+0.124R delta)** |
| `step_indices` | +0.0052 | -0.2726 | **`+0.1131`** | **`-0.1495`** | **+0.108R Gross / +0.123R Net** |
| `crypto` | -0.2093 | -0.3323 | **`-0.1014`** | **`-0.2199`** | **+0.108R Gross / +0.112R Net** |
| `fx_majors` | -0.0095 | -0.2058 | -0.0649 | **`-0.1812`** | Mixed (-0.055R Gross, +0.025R Net) |
| `metals` (`XAUUSD`, etc.) | **`+0.1789`** | **`+0.1118`** | -0.1200 | -0.1925 | **Regime weakness for `M7` (-0.30R)** |

### End-to-End `HistoricalReplayEngine` Verification (`DYNAMIC_MANAGEMENT` & `STATIC_EXIT`, includes `PaperBroker` 2× Cost Drag)

| Symbol (OOS 70%–100%) | Policy | `legacy_squeeze` Trades / WR / Exp / PF / MFE / Bars | `early_trend_v2` Trades / WR / Exp / PF / MFE / Bars |
|---|---|---|---:|
| **`OTC_NDX`** | `DYNAMIC_MANAGEMENT` | 41 / 41.5% / `-0.0080R` / `0.98` / `0.90R` / `9.3b` | **42 / 38.1% / `+0.0428R` / `1.12` / `0.78R` / `8.8b`** |
| **`OTC_GDAXI`** | `STATIC_EXIT` | 27 / 29.6% / `-0.2270R` / `0.72` / `1.00R` / `31.3b` | **38 / 28.9% / `-0.2164R` / `0.74` / `0.96R` / `22.3b`** |
| **`cryBTCUSD`** | `DYNAMIC_MANAGEMENT` | 60 / 23.3% / `-0.4265R` / `0.20` / `0.49R` / `11.4b` | **89 / 33.7% / `-0.2083R` / `0.56` / `0.64R` / `9.2b`** |
| **`cryBTCUSD`** | `STATIC_EXIT` | 35 / 11.4% / `-0.7062R` / `0.31` / `0.82R` / `45.9b` | **39 / 35.9% / `+0.1523R` / `1.21` / `1.44R` / `45.5b`** |
| `frxXAUUSD` | `DYNAMIC_MANAGEMENT` | 49 / 38.8% / `-0.0997R` / `0.74` / `0.86R` / `10.3b` | 57 / 33.3% / `-0.2793R` / `0.48` / `0.61R` / `8.4b` |
| `frxEURUSD` | `DYNAMIC_MANAGEMENT` | 68 / 23.5% / `-0.3937R` / `0.24` / `0.39R` / `14.1b` | 42 / 7.1% / `-0.4433R` / `0.12` / `0.18R` / `10.6b` |

---

## 7. Deliverables 7 & 8 — Honest Weaknesses, Failure Conditions, Data Gaps & Rollout Plan

1. **M5 Transaction-Cost Hurdle:** Realistic spread + slippage consumes `~0.145R/trade` across Real Markets (`0.21R` legacy, `2×` inside `PaperBroker`). High-frequency (`1.12×`–`1.88×`) signals require selective symbol routing (`otc_indices`, `daily_reset`, `crash_boom`) or higher `edge_threshold` (`0.09`–`0.12`) to turn aggregate net expectancy positive.
2. **Precious Metals (`frxXAUUSD`) & `HIGH_VOLATILITY` Weakness:** `M7` underperforms legacy `M0` on `metals` (`-0.120R` vs `+0.179R`) and in high-volatility spike regimes (`-0.148R` vs `+0.140R`).
3. **Symmetric PRNG Synthetics (`R_10`–`R_100`, `1HZ*`, `JD*`, `stpRNG*`):** These 23 instruments are near-IID martingales (`VR ≈ 1.0`). No causal indicator can overcome spread cost there.
4. **Exact Missing Data Required:** (a) M1/tick-level intrabar stream for exact SL-vs-TP path verification and live provisional flip rates; (b) historical bid/ask spread quotes around session transitions; (c) 6–12 months of multi-macro-regime OHLC history (`SUDDEN_TRANSITION` had only `n=15` OOS bars).
5. **Implementation Rollout:** Enable trending `Cohort A` symbols (`OTC_NDX`, `OTC_GDAXI`, selected FX minors) ahead of PRNG synthetics, treat `PROVISIONAL` alerts (`bar_progress >= 0.45`) as early heads-up while executing on `CONFIRMED` closes, and schedule quarterly walk-forward refits via `bot/research/m5_signal_lab.py`.

---

## 8. Deliverable 9 — Integrated Production Engine Inventory

- **Core Indicator & Signal Engine:** [early_trend.py](../bot/indicators/early_trend.py), [early_trend_signals.py](../bot/strategy/early_trend_signals.py)
- **Pipeline, Config, Management & CLI:** [settings.yaml](../config/settings.yaml) (`signal_engine.engine_type: early_trend_v2`), [models.py](../bot/core/models.py), [settings.py](../bot/config/settings.py), [market_state.py](../bot/strategy/market_state.py), [signals.py](../bot/strategy/signals.py), [replay.py](../bot/backtest/replay.py), [lifecycle.py](../bot/app/lifecycle.py), [formatter.py](../bot/notifications/formatter.py), [main.py](../bot/app/main.py), [trade_manager.py](../bot/management/trade_manager.py), [exit_engine.py](../bot/management/exit_engine.py), [profit_manager.py](../bot/management/profit_manager.py)
- **Research & Chart Suite:** [common.py](../bot/research/common.py), [audit_baseline.py](../bot/research/audit_baseline.py), [feature_orthogonality.py](../bot/research/feature_orthogonality.py), [m5_signal_lab.py](../bot/research/m5_signal_lab.py), [generate_charts.py](../bot/research/generate_charts.py)
- **Verification Suite (`51/51` tests):** [test_early_trend_engine.py](../bot/tests/test_early_trend_engine.py)

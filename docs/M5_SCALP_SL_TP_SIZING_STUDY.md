# M5 Empirical SL / TP / R:R & Anti-Martingale Sizing Study

Calibrated **95 Deriv symbols** strictly on the Train+Val split (`0%–70%`) of `data/study_5m_cache/` and evaluated on untouched Out-of-Sample (`70%–100%`) M5 data.

## 1. Untouched OOS Aggregate Comparison (Before vs After)

| Cohort | Variant | OOS Trades | Avg SL (ATR) | Avg TP (R) | Gross Exp | Unweighted Net | Conviction-Sized Net | Net Delta |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| **Real Markets (48)** | Old (Pooled + 1.25x / 1.40R) | 4005 | 1.46x | 1.40R | -0.0020R | -0.3376R | -0.3376R | — |
| **Real Markets (48)** | **New (Cohort + Empirical)** | 4938 | 2.01x | 1.53R | **+0.0288R** | **-0.1845R** | **-0.1525R** | **`+0.1851R`** |
| **All Symbols (95)** | Old (Pooled + 1.25x / 1.40R) | 8969 | 1.77x | 1.40R | -0.0008R | -0.4154R | -0.4154R | — |
| **All Symbols (95)** | **New (Cohort + Empirical)** | 7739 | 2.07x | 1.55R | **+0.0315R** | **-0.2237R** | **-0.1899R** | **`+0.2255R`** |

## 2. Per-Asset-Class OOS SL / TP / R:R Breakdown

| Asset Class | Old Net | New SL (ATR) | New TP (R) | New Gross | New Sized Net | Net Delta | TP Hit % |
|---|---:|---:|---:|---:|---:|---:|---:|
| `crash_boom` | -0.5721R | 2.87x | 1.81R | +0.1245R | -0.3145R | **+0.2576R** | 22.5% |
| `crypto` | -0.2547R | 1.94x | 1.36R | -0.0354R | -0.1524R | **+0.1023R** | 23.7% |
| `daily_reset` | -0.1268R | 1.37x | 1.95R | +0.1279R | +0.0761R | **+0.2029R** | 32.3% |
| `fx_baskets` | -0.5593R | 2.67x | 1.42R | +0.0053R | -0.4403R | **+0.1190R** | 23.4% |
| `fx_majors` | -0.3869R | 2.05x | 1.57R | -0.0689R | -0.3036R | **+0.0833R** | 21.2% |
| `fx_minors` | -0.3924R | 2.05x | 1.50R | +0.0712R | -0.2030R | **+0.1894R** | 28.2% |
| `jump_indices` | -0.3302R | 1.75x | 1.48R | -0.0251R | -0.2376R | **+0.0926R** | 29.4% |
| `metals` | -0.0999R | 1.79x | 1.52R | +0.0383R | -0.0394R | **+0.0605R** | 28.0% |
| `otc_indices` | -0.2492R | 2.00x | 1.61R | +0.1607R | +0.0165R | **+0.2657R** | 31.1% |
| `range_break` | -0.4848R | 1.86x | 1.30R | +0.1218R | -0.3390R | **+0.1458R** | 29.8% |
| `step_indices` | -0.3316R | 1.80x | 1.38R | +0.1092R | -0.1732R | **+0.1584R** | 33.8% |
| `vol_indices` | -0.3417R | 1.67x | 1.47R | -0.0805R | -0.2685R | **+0.0732R** | 28.0% |

## 3. `HistoricalReplayEngine` (`DYNAMIC_MANAGEMENT`, OOS 70%–100%)

| Symbol | Variant | Trades | Win Rate | Expectancy (R) | Avg MFE (R) |
|---|---|---:|---:|---:|---:|
| `OTC_NDX` | OLD_UNIFORM | 56 | 28.6% | -0.3390R | 0.80R |
| `OTC_NDX` | NEW_EMPIRICAL | 60 | 46.7% | -0.1693R | 0.75R |
| `OTC_GDAXI` | OLD_UNIFORM | 62 | 17.7% | -0.6757R | 0.53R |
| `OTC_GDAXI` | NEW_EMPIRICAL | 31 | 29.0% | -0.4611R | 0.69R |
| `frxXAUUSD` | OLD_UNIFORM | 64 | 29.7% | -0.3875R | 0.78R |
| `frxXAUUSD` | NEW_EMPIRICAL | 205 | 34.6% | -0.3655R | 0.54R |
| `frxXAGUSD` | OLD_UNIFORM | 85 | 48.2% | +0.0169R | 1.02R |
| `frxXAGUSD` | NEW_EMPIRICAL | 207 | 44.4% | -0.2109R | 0.58R |
| `frxEURUSD` | OLD_UNIFORM | 64 | 12.5% | -0.6650R | 0.34R |
| `frxEURUSD` | NEW_EMPIRICAL | 63 | 12.7% | -0.6483R | 0.32R |
| `cryBTCUSD` | OLD_UNIFORM | 113 | 27.4% | -0.4616R | 0.77R |
| `cryBTCUSD` | NEW_EMPIRICAL | 108 | 34.3% | -0.2918R | 0.72R |
| `BOOM500` | OLD_UNIFORM | 190 | 32.6% | -0.5463R | 0.57R |
| `BOOM500` | NEW_EMPIRICAL | 69 | 34.8% | -0.4272R | 0.70R |
| `RDBULL` | OLD_UNIFORM | 51 | 51.0% | +0.0142R | 1.06R |
| `RDBULL` | NEW_EMPIRICAL | 18 | 77.8% | +0.5173R | 1.33R |
| `R_100` | OLD_UNIFORM | 75 | 22.7% | -0.4520R | 0.61R |
| `R_100` | NEW_EMPIRICAL | 68 | 27.9% | -0.4600R | 0.59R |

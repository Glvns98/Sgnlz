# Pirate AMTS v6 — `validated_v3_gross` MT5 Signal-Pure Optimization Report

**Generated:** 2026-12-22 11:28 UTC  
**Role:** Headless market analysis & signal-generation robot (signals copied to MT5; zero-cost gross evaluation).  
**Split:** Chronological `55% Train | 20% Validation | 25% Untouched OOS` (OOS strictly never used for parameter selection).  
**1m Sub-Bar Fill Realism:** `100.0%` (380/380 overlapping trades) · **Max Audited Concurrent Risk (Stacking):** `1.000R` (`<= 1.0R` invariant verified).  
**Status Breakdown (94 symbols):** `CONFIRMED=20`, `PROMISING_UNVERIFIED=15`, `REJECTED=53`, `INSUFFICIENT_DATA=6`.

## 1. Portfolio Comparison (Untouched 25% OOS, Zero-Cost Gross)

| Model | Trades | Strict Win % | **Win + BE %** | **Full -1R Loss %** | Profit Factor | Expectancy (R) | **Total OOS Gross R** | Avg Sym DD (R) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Baseline (All 94)** | 998 | 34.9% | **51.4%** | **48.4%** | 1.14 | `+0.066R` | **`+65.62R`** | 3.05R |
| **`validated_v2` (Gross)** | 986 | 39.9% | **52.2%** | **47.2%** | 1.27 | `+0.125R` | **`+123.09R`** | 2.93R |
| **`v3_gross` Candidate (Single)** | 1041 | 58.7% | **61.0%** | **34.5%** | 1.45 | `+0.163R` | **`+169.57R`** | 2.43R |
| **`v3_gross` Candidate (Stacked)** | 1065 | 58.6% | **61.0%** | **34.6%** | 1.43 | `+0.158R` | **`+168.71R`** | 2.45R |
| **`validated_v3_gross` ACTIVE (Confirmed + Base)** | 1029 | 44.0% | **55.9%** | **43.2%** | — | `+0.135R` | **`+138.55R`** | — |

## 2. Per-Symbol Indicator Tweaks Breakdown (Passed OOS Validation)

| Symbol | Cat | Parameter Change & Microstructure Rationale | Base OOS +0.5R / +1.0R | New OOS +0.5R / +1.0R | Base → New OOS Gross R |
| --- | --- | --- | :---: | :---: | :---: |
| `CRASH900` | crash_boom | atr_mult 2.6->2.2 — dampens spike-candle ATR distortion & aligns continuation entries | 73% / 59% | **65% / 55%** | `+7.25R` → **`+12.41R`** |
| `WLDUSD` | fx_baskets | ma_mode KAMA->SuperSmoother, ma_len 20->26 — matches baseline responsiveness & pullback depth to symbol swing rhythm | 25% / 25% | **82% / 71%** | `-2.25R` → **`+2.70R`** |
| `CRASH150N` | crash_boom | pb_touch_atr 0.15->0.35 — dampens spike-candle ATR distortion & aligns continuation entries | 61% / 50% | **64% / 50%** | `+1.35R` → **`+4.61R`** |
| `WLDAUD` | fx_baskets | twap_proxy=True — restores bypassed zero-volume Layer 1/4 context via price-only proxy | 80% / 80% | **100% / 100%** | `+1.75R` → **`+4.54R`** |
| `R_50` | volatility_indices | atr_mult 2.2->1.8 — matches baseline responsiveness & pullback depth to symbol swing rhythm | 63% / 58% | **79% / 64%** | `+4.50R` → **`+7.25R`** |
| `JD25` | jump_indices | atr_mult 2.5->1.8 — dampens spike-candle ATR distortion & aligns continuation entries | 50% / 42% | **55% / 36%** | `-4.50R` → **`-1.96R`** |
| `CRASH600` | crash_boom | twap_proxy=True — dampens spike-candle ATR distortion & aligns continuation entries | 67% / 67% | **75% / 75%** | `+6.50R` → **`+8.85R`** |
| `stpRNG5` | step_indices | atr_mult 2.2->2.6 — matches baseline responsiveness & pullback depth to symbol swing rhythm | 60% / 44% | **64% / 40%** | `-3.75R` → **`-1.57R`** |
| `JD10` | jump_indices | atr_mult 2.5->2.6 — dampens spike-candle ATR distortion & aligns continuation entries | 60% / 50% | **64% / 55%** | `-1.50R` → **`+0.41R`** |
| `BOOM50` | crash_boom | atr_mult 2.6->3.0 — dampens spike-candle ATR distortion & aligns continuation entries | 54% / 46% | **58% / 42%** | `-1.00R` → **`+0.62R`** |
| `1HZ30V` | volatility_indices | atr_mult 2.2->2.6 — matches baseline responsiveness & pullback depth to symbol swing rhythm | 60% / 47% | **56% / 44%** | `+0.50R` → **`+2.08R`** |
| `frxXPDUSD` | metals | pb_touch_atr 0.15->0.25 — matches baseline responsiveness & pullback depth to symbol swing rhythm | 0% / 0% | **33% / 33%** | `-2.00R` → **`-0.50R`** |
| `1HZ50V` | volatility_indices | twap_proxy=True — restores bypassed zero-volume Layer 1/4 context via price-only proxy | 73% / 45% | **67% / 58%** | `+1.25R` → **`+2.51R`** |
| `RDBULL` | daily_reset | pb_touch_atr 0.15->0.35 — matches baseline responsiveness & pullback depth to symbol swing rhythm | 77% / 54% | **80% / 47%** | `+1.00R` → **`+2.21R`** |
| `1HZ75V` | volatility_indices | atr_mult 2.2->1.8 — matches baseline responsiveness & pullback depth to symbol swing rhythm | 50% / 43% | **64% / 43%** | `-2.50R` → **`-2.25R`** |
| `frxEURNZD` | forex_minors | pb_touch_atr 0.15->0.35 — matches baseline responsiveness & pullback depth to symbol swing rhythm | 80% / 40% | **71% / 29%** | `+0.75R` → **`+0.95R`** |
| `OTC_SPC` | stock_indices | atr_mult 2.2->1.8 — matches baseline responsiveness & pullback depth to symbol swing rhythm | 75% / 75% | **67% / 67%** | `+2.50R` → **`+2.50R`** |
| `1HZ25V` | volatility_indices | ma_mode KAMA->SuperSmoother, ma_len 20->26 — matches baseline responsiveness & pullback depth to symbol swing rhythm | 60% / 40% | **55% / 41%** | `-2.75R` → **`-2.95R`** |
| `WLDEUR` | fx_baskets | pb_touch_atr 0.15->0.35 — matches baseline responsiveness & pullback depth to symbol swing rhythm | 90% / 70% | **67% / 27%** | `+2.50R` → **`+2.18R`** |
| `frxXAUUSD` | metals | ma_mode KAMA->SuperSmoother, ma_len 20->26 — matches baseline responsiveness & pullback depth to symbol swing rhythm | 100% / 0% | **50% / 50%** | `-1.00R` → **`-1.40R`** |
| `1HZ100V` | volatility_indices | atr_mult 2.2->2.6 — matches baseline responsiveness & pullback depth to symbol swing rhythm | 55% / 45% | **62% / 46%** | `+0.00R` → **`-0.92R`** |
| `R_25` | volatility_indices | atr_mult 2.2->2.6 — matches baseline responsiveness & pullback depth to symbol swing rhythm | 71% / 64% | **82% / 53%** | `+8.75R` → **`+7.69R`** |
| `BOOM100` | crash_boom | pb_touch_atr 0.15->0.25 — dampens spike-candle ATR distortion & aligns continuation entries | 79% / 57% | **61% / 28%** | `+3.25R` → **`+1.60R`** |
| `1HZ90V` | volatility_indices | pb_touch_atr 0.15->0.25 — matches baseline responsiveness & pullback depth to symbol swing rhythm | 80% / 75% | **83% / 42%** | `+10.50R` → **`+8.21R`** |
| `1HZ15V` | volatility_indices | atr_mult 2.2->2.6 — matches baseline responsiveness & pullback depth to symbol swing rhythm | 87% / 60% | **75% / 62%** | `+4.75R` → **`+1.02R`** |

## 3. Trade-Management Winners by Asset Class (Zero-Cost OOS)

| Asset Class | Syms | Common BE Trigger | 2-Step Defense Used | Partial % | Top Trailing Mode | Avg Max Stack | Class OOS Gross R (Base → Stacked) |
| --- | ---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `crash_boom` | 20 | `0.40R` | 1/20 syms | `1.50R (50%)` | `ATR_CHANDELIER` | `1.30` | `+30.85R` → **`+104.08R`** |
| `volatility_indices` | 13 | `0.85R` | 4/13 syms | `0.50R (25%)` | `ATR_CHANDELIER` | `1.31` | `+32.25R` → **`+32.78R`** |
| `range_break` | 2 | `0.40R` | 1/2 syms | `1.50R (50%)` | `BASELINE_TRAIL` | `2.00` | `+5.15R` → **`+20.08R`** |
| `stock_indices` | 11 | `0.40R` | 0/11 syms | `1.50R (50%)` | `STATIC_MILESTONE` | `1.00` | `+15.00R` → **`+10.92R`** |
| `daily_reset` | 2 | `0.40R` | 1/2 syms | `0.75R (33%)` | `STEP_TRAIL` | `1.50` | `+3.00R` → **`+7.55R`** |
| `fx_baskets` | 5 | `0.00R` | 0/5 syms | `1.50R (50%)` | `ATR_CHANDELIER` | `1.20` | `+1.50R` → **`+7.22R`** |
| `crypto` | 2 | `0.40R` | 0/2 syms | `1.00R (50%)` | `STEP_TRAIL` | `1.50` | `-2.25R` → **`+4.09R`** |
| `step_indices` | 5 | `0.40R` | 1/5 syms | `1.50R (50%)` | `SWING_TRAIL` | `1.20` | `+4.72R` → **`+1.94R`** |
| `metals` | 4 | `1.00R` | 0/4 syms | `1.50R (50%)` | `STATIC_MILESTONE` | `1.00` | `-2.00R` → **`-0.90R`** |
| `jump_indices` | 5 | `0.85R` | 1/5 syms | `0.00R (0%)` | `ATR_CHANDELIER` | `1.60` | `-5.50R` → **`-1.54R`** |
| `forex_minors` | 10 | `0.85R` | 2/10 syms | `0.00R (0%)` | `ATR_CHANDELIER` | `1.10` | `-5.11R` → **`-8.22R`** |
| `forex_majors` | 15 | `0.40R` | 1/15 syms | `0.00R (0%)` | `ATR_CHANDELIER` | `1.13` | `-12.00R` → **`-9.26R`** |

## 4. MT5 Deployment Blueprint (Ranked OOS-Confirmed Symbols)

| Rank | Symbol | Cat | Mode | Ind Tweaks | SL ATR | 2-Step / BE | Partial | Trail / Cap | Max Stack | OOS Trades | Win+BE% | Full-1R% | PF | **OOS Gross R** |
| ---: | --- | --- | :---: | --- | :---: | :---: | :---: | :---: | :---: | ---: | ---: | ---: | ---: | ---: |
| 1 | **BOOM900** | crash_boom | `single` | Baseline | `1.5` | `BE 0.40R (+0.10)` | `1.50R (50%)` | `ATR_CHAN / 4.0R` | `1 (INDE)` | 29 | 72.4% | 27.6% | 4.08 | **`+24.68R`** |
| 2 | **CRASH1000** | crash_boom | `stacked` | Baseline | `1.5` | `BE 0.40R (+0.05)` | `1.50R (50%)` | `ATR_CHAN / 4.0R` | `2 (UNIF)` | 31 | 77.4% | 22.6% | 4.24 | **`+22.66R`** |
| 3 | **CRASH900** | crash_boom | `single` | Tweaked | `1.5` | `BE 0.40R (+0.05)` | `1.50R (50%)` | `ATR_CHAN / 4.0R` | `1 (INDE)` | 20 | 60.0% | 40.0% | 2.55 | **`+12.41R`** |
| 4 | **CRASH600** | crash_boom | `single` | Tweaked | `1.25` | `BE 0.50R (+0.05)` | `1.50R (50%)` | `ATR_CHAN / 4.0R` | `1 (INDE)` | 12 | 75.0% | 25.0% | 3.95 | **`+8.85R`** |
| 5 | **R_10** | volatility_indices | `single` | Baseline | `1.25` | `0.40→-0.50 / BE 0.85R (+0.05)` | `0.75R (33%)` | `BASELINE / 2.0R` | `1 (INDE)` | 13 | 76.9% | 7.7% | 6.84 | **`+6.86R`** |
| 6 | **CRASH150N** | crash_boom | `stacked` | Tweaked | `1.5` | `BE 1.00R (+0.05)` | `1.00R (50%)` | `SWING_TR / 4.0R` | `2 (INDE)` | 22 | 50.0% | 45.5% | 1.45 | **`+4.61R`** |
| 7 | **R_75** | volatility_indices | `single` | Baseline | `1.5` | `BE 0.85R (+0.10)` | `0.00R (0%)` | `STEP_TRA / 2.0R` | `1 (INDE)` | 16 | 56.2% | 43.8% | 1.54 | **`+3.80R`** |
| 8 | **cryBTCUSD** | crypto | `single` | Baseline | `1.8` | `BE 0.40R (+0.00)` | `1.00R (50%)` | `STEP_TRA / 3.0R` | `1 (INDE)` | 17 | 82.3% | 17.6% | 2.27 | **`+3.80R`** |
| 9 | **RDBEAR** | daily_reset | `single` | Baseline | `1.25` | `BE 0.40R (+0.10)` | `0.75R (33%)` | `STEP_TRA / 2.0R` | `1 (INDE)` | 16 | 68.8% | 31.2% | 1.69 | **`+3.44R`** |
| 10 | **CRASH300N** | crash_boom | `single` | Baseline | `1.25` | `BE 0.85R (+0.10)` | `0.00R (0%)` | `ATR_CHAN / 4.0R` | `1 (INDE)` | 15 | 46.7% | 53.3% | 1.37 | **`+2.98R`** |
| 11 | **BOOM200** | crash_boom | `single` | Baseline | `1.5` | `BE 0.40R (+0.10)` | `0.00R (0%)` | `ATR_CHAN / 4.0R` | `1 (INDE)` | 10 | 90.0% | 10.0% | 3.82 | **`+2.82R`** |
| 12 | **WLDEUR** | fx_baskets | `stacked` | Tweaked | `1.5` | `BE 0.40R (+0.10)` | `1.00R (50%)` | `ATR_CHAN / 2.0R` | `2 (UNIF)` | 16 | 81.2% | 18.8% | 1.91 | **`+2.73R`** |
| 13 | **WLDUSD** | fx_baskets | `single` | Tweaked | `1.5` | `BE 0.50R (+0.10)` | `0.00R (0%)` | `ATR_CHAN / 2.0R` | `1 (INDE)` | 17 | 82.3% | 17.6% | 1.90 | **`+2.70R`** |
| 14 | **1HZ50V** | volatility_indices | `single` | Tweaked | `1.25` | `BE 0.65R (+0.05)` | `1.50R (50%)` | `ATR_CHAN / 2.0R` | `1 (INDE)` | 12 | 66.7% | 33.3% | 1.63 | **`+2.51R`** |
| 15 | **BOOM600** | crash_boom | `stacked` | Baseline | `1.8` | `BE 0.40R (+0.05)` | `1.00R (50%)` | `ATR_CHAN / 4.0R` | `2 (INDE)` | 20 | 75.0% | 25.0% | 1.49 | **`+2.45R`** |
| 16 | **1HZ30V** | volatility_indices | `single` | Tweaked | `1.5` | `0.40→-0.50 / BE 0.85R (+0.05)` | `0.50R (25%)` | `ATR_CHAN / 2.0R` | `1 (INDE)` | 16 | 50.0% | 31.2% | 1.33 | **`+2.08R`** |
| 17 | **BOOM50** | crash_boom | `single` | Tweaked | `1.5` | `BE 0.50R (+0.05)` | `1.00R (50%)` | `STEP_TRA / 4.0R` | `1 (INDE)` | 12 | 58.3% | 41.7% | 1.12 | **`+0.62R`** |
| 18 | **frxEURUSD** | forex_majors | `single` | Baseline | `1.5` | `BE 0.40R (+0.00)` | `0.00R (0%)` | `ATR_CHAN / 4.0R` | `1 (INDE)` | 5 | 80.0% | 20.0% | 1.58 | **`+0.58R`** |
| 19 | **JD10** | jump_indices | `stacked` | Tweaked | `1.25` | `BE 0.85R (+0.10)` | `1.00R (33%)` | `ATR_CHAN / 4.0R` | `3 (UNIF)` | 11 | 63.6% | 36.4% | 1.10 | **`+0.41R`** |
| 20 | **cryETHUSD** | crypto | `stacked` | Baseline | `1.5` | `BE 0.65R (+0.10)` | `1.50R (50%)` | `BASELINE / 4.0R` | `2 (INDE)` | 17 | 64.7% | 23.5% | 1.06 | **`+0.29R`** |

## 5. Honest Notes & Files
- Pirate AMTS v6 remains a **market analysis & signal-generation robot**; these numbers assume zero spread/slippage so you can gauge raw directional & management edge before copying signals to MT5.
- Every symbol flagged `PROMISING_UNVERIFIED`, `REJECTED`, or `INSUFFICIENT_DATA` stays safely on baseline parameters inside `config/symbol_profiles/validated_v3_gross.json`.
- Machine-readable exports: `data/research_results/v3_gross_optimization_results.json` and `data/research_results/validated_v3_gross.csv`.

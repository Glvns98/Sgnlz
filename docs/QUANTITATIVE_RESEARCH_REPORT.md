# Pirate AMTS v6 — Quantitative Symbol Optimization Report

**Generated:** 2026-12-22 10:20 UTC  
**Dataset:** Real paginated Deriv Public WebSocket 5m (`granularity=300`) & 1m (`granularity=60`) historical candles (`data/research_candles.db`).  
**Split:** Chronological `55% Train` | `20% Validation` | `25% Held-Out Out-of-Sample` (OOS strictly untouched during search).  
**Disclaimer:** Hypothetical chronological backtest with spread/commission/slippage friction assumptions. Does NOT represent guaranteed or live verified trading returns.

## 1. Executive Summary

| Metric | Value |
| --- | --- |
| Symbols Audited | **94** |
| `CONFIRMED` Overrides Activated (`validated_v2`) | **15** |
| `PROMISING_UNVERIFIED` (held at baseline) | **18** |
| `BASELINE` (original remained optimal) | **0** |
| `REJECTED` (failed OOS/stability/retention gate) | **55** |
| `INSUFFICIENT_DATA` (`<600` bars or `<10` signals) | **6** |
| Symbols with Real Volume (`>=20%` nonzero) | **0 / 94** (remaining auto-bypass VWAP/RVOL) |
| 1-Minute Sub-Bar Fill Realism Agreement | **100.0%** (380/380 overlapping trades) |
| Portfolio OOS Net R (All Baseline) | `-182.43R` (`998` trades) |
| Portfolio OOS Net R (Active `validated_v2` = Confirmed + Baseline) | `-118.45R` (`986` trades, delta `+63.98R`) |

## 2. Confirmed OOS Improvements (`validated_v2`)

| Symbol | Family | Entry Mode | SL/RR/BE/Part/Trail | Base OOS Exp (Net, n) | Opt OOS Exp (Net, n) | OOS PF | Ret | Stab |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **BOOM900** | jump_spike_regime | `IMMEDIAT(0.0)` | `1.25/3.0/0.85/0.0(0%)/ATR_CH` | `+0.028R` (`+0.82R`, n=29) | `+0.523R` (`+15.18R`, n=29) | `1.98` | `100%` | `1.00` |
| **CRASH150N** | balanced_continuous | `IMMEDIAT(0.0)` | `1.8/3.0/1.25/0.0(0%)/BASELI` | `-0.479R` (`-8.63R`, n=18) | `+0.032R` (`+0.54R`, n=17) | `1.04` | `89%` | `1.00` |
| **stpRNG** | balanced_continuous | `IMMEDIAT(0.0)` | `1.8/2.0/0.0/0.0(0%)/STATIC` | `-0.219R` (`-4.15R`, n=19) | `+0.218R` (`+3.93R`, n=18) | `1.37` | `78%` | `1.00` |
| **cryBTCUSD** | jump_spike_regime | `IMMEDIAT(0.0)` | `1.8/3.0/1.0/0.0(0%)/BASELI` | `-0.296R` (`-5.03R`, n=17) | `+0.101R` (`+1.71R`, n=17) | `1.22` | `85%` | `1.00` |
| **CRASH300N** | jump_spike_regime | `IMMEDIAT(0.0)` | `1.25/3.0/0.85/0.0(0%)/ATR_CH` | `-0.367R` (`-5.51R`, n=15) | `+0.048R` (`+0.73R`, n=15) | `1.09` | `100%` | `1.00` |
| **JD50** | balanced_continuous | `IMMEDIAT(0.0)` | `1.25/1.8/0.85/1.5(50%)/ATR_CH` | `-0.256R` (`-4.10R`, n=16) | `+0.104R` (`+1.67R`, n=16) | `1.25` | `89%` | `1.00` |
| **R_10** | balanced_continuous | `BASELINE(0.25)` | `1.8/1.8/0.85/0.0(0%)/STATIC` | `-0.160R` (`-1.92R`, n=12) | `+0.059R` (`+0.65R`, n=11) | `1.13` | `85%` | `1.00` |
| **CRASH500** | jump_spike_regime | `IMMEDIAT(0.0)` | `1.25/1.8/0.85/0.0(0%)/BASELI` | `+0.200R` (`+4.60R`, n=23) | `+0.338R` (`+7.09R`, n=21) | `1.92` | `100%` | `1.00` |
| **1HZ30V** | balanced_continuous | `IMMEDIAT(0.0)` | `1.8/2.0/0.85/0.0(0%)/ATR_CH` | `-0.095R` (`-1.43R`, n=15) | `+0.043R` (`+0.64R`, n=15) | `1.08` | `94%` | `1.00` |
| **CRASH99** | balanced_continuous | `IMMEDIAT(0.0)` | `2.25/3.0/0.0/0.0(0%)/AMTS_T` | `+0.113R` (`+1.58R`, n=14) | `+0.278R` (`+3.33R`, n=12) | `1.43` | `80%` | `1.00` |
| **R_100** | balanced_continuous | `IMMEDIAT(0.0)` | `1.25/1.8/1.25/1.5(50%)/STATIC` | `-0.090R` (`-0.90R`, n=10) | `+0.059R` (`+0.60R`, n=10) | `1.11` | `91%` | `0.50` |
| **WLDXAU** | jump_spike_regime | `IMMEDIAT(0.0)` | `1.5/1.8/0.85/1.5(50%)/ATR_CH` | `+0.139R` (`+1.11R`, n=8) | `+0.283R` (`+2.26R`, n=8) | `1.66` | `89%` | `0.75` |
| **1HZ50V** | balanced_continuous | `IMMEDIAT(0.0)` | `1.5/2.0/0.85/0.0(0%)/STATIC` | `+0.035R` (`+0.39R`, n=11) | `+0.123R` (`+1.35R`, n=11) | `1.31` | `85%` | `1.00` |
| **R_50** | balanced_continuous | `BASELINE(0.25)` | `1.25/1.8/1.5/1.5(50%)/BASELI` | `+0.157R` (`+2.98R`, n=19) | `+0.241R` (`+3.62R`, n=15) | `1.48` | `79%` | `1.00` |
| **RDBEAR** | jump_spike_regime | `IMMEDIAT(0.0)` | `1.25/2.0/0.85/0.0(0%)/ATR_CH` | `+0.123R` (`+1.72R`, n=14) | `+0.171R` (`+2.22R`, n=13) | `1.43` | `87%` | `1.00` |

## 3. Largest Entry-Quality Improvements (Signal-Frozen Stage 1)

| Symbol | Status | Entry Mode | Offset ATR | Avg Imp (ATR) | OOS Retention | Entry Δ Score |
| --- | --- | --- | --- | --- | --- | --- |
| `frxGBPAUD` | `REJECTED` | `PULLBACK_OR_MARKET` | `0.35` | `+0.284` | `83%` | `+0.532` |
| `frxXPDUSD` | `REJECTED` | `IMMEDIATE_CLOSE` | `0.0` | `+0.000` | `100%` | `+0.438` |
| `frxGBPCHF` | `REJECTED` | `PULLBACK_OR_MARKET` | `0.35` | `+0.300` | `20%` | `+0.427` |
| `frxAUDCAD` | `REJECTED` | `PULLBACK_LIMIT_ONLY` | `0.2` | `+0.200` | `67%` | `+0.399` |
| `frxGBPNZD` | `PROMISING_UNVERIFIED` | `PULLBACK_OR_MARKET` | `0.15` | `+0.150` | `100%` | `+0.383` |
| `frxGBPJPY` | `REJECTED` | `BASELINE_PROXIMITY_LIMIT` | `0.25` | `+0.094` | `60%` | `+0.313` |
| `frxGBPUSD` | `REJECTED` | `BASELINE_PROXIMITY_LIMIT` | `0.25` | `+0.067` | `71%` | `+0.297` |
| `OTC_SX5E` | `REJECTED` | `BASELINE_PROXIMITY_LIMIT` | `0.25` | `+0.139` | `100%` | `+0.290` |
| `frxUSDCHF` | `REJECTED` | `PULLBACK_OR_MARKET` | `0.35` | `+0.297` | `62%` | `+0.274` |
| `frxEURCHF` | `REJECTED` | `BASELINE_PROXIMITY_LIMIT` | `0.25` | `+0.096` | `71%` | `+0.262` |
| `frxAUDJPY` | `PROMISING_UNVERIFIED` | `PULLBACK_OR_MARKET` | `0.35` | `+0.284` | `100%` | `+0.247` |
| `frxEURAUD` | `REJECTED` | `PULLBACK_OR_MARKET` | `0.35` | `+0.270` | `80%` | `+0.225` |
| `frxUSDCAD` | `REJECTED` | `PULLBACK_OR_MARKET` | `0.35` | `+0.299` | `75%` | `+0.210` |
| `cryETHUSD` | `REJECTED` | `BASELINE_PROXIMITY_LIMIT` | `0.25` | `+0.120` | `67%` | `+0.181` |
| `RB200` | `REJECTED` | `PULLBACK_OR_MARKET` | `0.25` | `+0.179` | `42%` | `+0.175` |

## 4. Complete Universe Audit (All Symbols)

| Symbol | Cat | Bars | Sig (Base/Opt) | Base Gross R | Avg Cost/Tr | Base Full Exp (WR/PF) | Base OOS Net | Opt OOS Net | Ret | Stab | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `BOOM900` | crash_boom | 8000 | 90/85 | `+37.00R` | `0.24R` | `+0.199R` (50.6%/1.44) | `+0.82R` | `+15.18R` | `100%` | `1.00` | `CONFIRMED` |
| `CRASH500` | crash_boom | 8000 | 69/72 | `+11.75R` | `0.14R` | `+0.039R` (42.4%/1.08) | `+4.60R` | `+7.09R` | `100%` | `1.00` | `CONFIRMED` |
| `stpRNG` | step_indices | 8000 | 117/107 | `-6.78R` | `0.22R` | `-0.295R` (29.7%/0.57) | `-4.15R` | `+3.93R` | `78%` | `1.00` | `CONFIRMED` |
| `R_50` | volatility_indices | 8000 | 59/54 | `+3.00R` | `0.08R` | `-0.021R` (33.3%/0.96) | `+2.98R` | `+3.62R` | `79%` | `1.00` | `CONFIRMED` |
| `CRASH99` | crash_boom | 8000 | 62/58 | `+14.00R` | `0.61R` | `-0.350R` (40.0%/0.54) | `+1.58R` | `+3.33R` | `80%` | `1.00` | `CONFIRMED` |
| `WLDXAU` | fx_baskets | 5273 | 32/30 | `+5.50R` | `0.10R` | `+0.099R` (46.4%/1.18) | `+1.11R` | `+2.26R` | `89%` | `0.75` | `CONFIRMED` |
| `RDBEAR` | daily_reset | 8000 | 67/57 | `-1.00R` | `0.02R` | `-0.038R` (31.0%/0.93) | `+1.72R` | `+2.22R` | `87%` | `1.00` | `CONFIRMED` |
| `cryBTCUSD` | crypto | 7992 | 53/57 | `+6.25R` | `0.24R` | `-0.119R` (32.0%/0.80) | `-5.03R` | `+1.71R` | `85%` | `1.00` | `CONFIRMED` |
| `JD50` | jump_indices | 8000 | 75/79 | `-4.75R` | `0.07R` | `-0.140R` (30.8%/0.75) | `-4.10R` | `+1.67R` | `89%` | `1.00` | `CONFIRMED` |
| `1HZ50V` | volatility_indices | 8000 | 53/49 | `+10.25R` | `0.08R` | `+0.144R` (41.3%/1.29) | `+0.39R` | `+1.35R` | `85%` | `1.00` | `CONFIRMED` |
| `CRASH300N` | crash_boom | 8000 | 71/69 | `-2.75R` | `0.03R` | `-0.075R` (33.3%/0.87) | `-5.51R` | `+0.73R` | `100%` | `1.00` | `CONFIRMED` |
| `R_10` | volatility_indices | 8000 | 55/52 | `+3.00R` | `0.41R` | `-0.343R` (34.0%/0.51) | `-1.92R` | `+0.65R` | `85%` | `1.00` | `CONFIRMED` |
| `1HZ30V` | volatility_indices | 8000 | 52/53 | `-6.00R` | `0.13R` | `-0.263R` (31.1%/0.61) | `-1.43R` | `+0.64R` | `94%` | `1.00` | `CONFIRMED` |
| `R_100` | volatility_indices | 8000 | 61/59 | `+19.25R` | `0.04R` | `+0.345R` (46.0%/2.01) | `-0.90R` | `+0.60R` | `91%` | `0.50` | `CONFIRMED` |
| `CRASH150N` | crash_boom | 8000 | 61/58 | `+9.10R` | `0.57R` | `-0.395R` (34.0%/0.47) | `-8.63R` | `+0.54R` | `89%` | `1.00` | `CONFIRMED` |
| `frxXPTUSD` | metals | 5273 | 7/7 | `+0.75R` | `0.06R` | `+0.066R` (33.3%/1.12) | `+0.86R` | `+0.86R` | `100%` | `0.00` | `INSUFFICIENT_DATA` |
| `OTC_N225` | stock_indices | 4466 | 7/7 | `-2.25R` | `0.09R` | `-0.408R` (14.3%/0.37) | `+0.46R` | `+0.46R` | `100%` | `0.00` | `INSUFFICIENT_DATA` |
| `OTC_SSMI` | stock_indices | 2113 | 4/4 | `-0.25R` | `0.16R` | `-0.218R` (25.0%/0.64) | `+0.00R` | `+0.00R` | `100%` | `0.00` | `INSUFFICIENT_DATA` |
| `frxXAGUSD` | metals | 5273 | 8/8 | `-1.75R` | `0.06R` | `-0.279R` (37.5%/0.58) | `+0.00R` | `+0.00R` | `100%` | `0.00` | `INSUFFICIENT_DATA` |
| `OTC_AS51` | stock_indices | 4276 | 9/9 | `-0.25R` | `0.19R` | `-0.222R` (28.6%/0.69) | `-1.19R` | `-1.19R` | `100%` | `0.00` | `INSUFFICIENT_DATA` |
| `OTC_DJI` | stock_indices | 3122 | 9/9 | `-3.00R` | `0.12R` | `-0.623R` (0.0%/0.00) | `-1.36R` | `-1.36R` | `50%` | `0.00` | `INSUFFICIENT_DATA` |
| `CRASH600` | crash_boom | 8000 | 89/94 | `+22.25R` | `0.16R` | `+0.131R` (42.9%/1.27) | `+4.67R` | `+5.08R` | `87%` | `1.00` | `PROMISING_UNVERIFIED` |
| `OTC_AEX` | stock_indices | 3179 | 10/10 | `+2.25R` | `0.21R` | `+0.043R` (33.3%/1.09) | `+1.39R` | `+2.70R` | `100%` | `1.00` | `PROMISING_UNVERIFIED` |
| `frxUSDMXN` | forex_minors | 5556 | 23/23 | `-7.25R` | `0.23R` | `-0.631R` (11.1%/0.22) | `-3.95R` | `+1.51R` | `80%` | `1.00` | `PROMISING_UNVERIFIED` |
| `frxAUDJPY` | forex_majors | 5556 | 20/19 | `-4.75R` | `0.20R` | `-0.514R` (20.0%/0.38) | `-2.45R` | `+0.20R` | `100%` | `1.00` | `PROMISING_UNVERIFIED` |
| `1HZ100V` | volatility_indices | 8000 | 56/58 | `-3.25R` | `0.04R` | `-0.104R` (34.0%/0.83) | `-0.43R` | `-0.49R` | `93%` | `1.00` | `PROMISING_UNVERIFIED` |
| `CRASH50` | crash_boom | 8000 | 62/58 | `+1.75R` | `0.71R` | `-0.677R` (32.1%/0.28) | `-2.75R` | `-0.71R` | `81%` | `1.00` | `PROMISING_UNVERIFIED` |
| `frxUSDJPY` | forex_majors | 5556 | 23/25 | `-1.25R` | `0.39R` | `-0.463R` (27.8%/0.45) | `-1.13R` | `-0.97R` | `100%` | `1.00` | `PROMISING_UNVERIFIED` |
| `frxAUDNZD` | forex_minors | 5556 | 14/14 | `+3.00R` | `0.49R` | `-0.190R` (50.0%/0.74) | `-1.53R` | `-1.53R` | `100%` | `0.75` | `PROMISING_UNVERIFIED` |
| `frxGBPNZD` | forex_minors | 5556 | 10/9 | `+0.39R` | `0.48R` | `-0.430R` (37.5%/0.43) | `-1.67R` | `-1.57R` | `100%` | `0.75` | `PROMISING_UNVERIFIED` |
| `1HZ75V` | volatility_indices | 8000 | 51/46 | `+10.75R` | `0.05R` | `+0.192R` (40.9%/1.42) | `-3.22R` | `-2.56R` | `86%` | `1.00` | `PROMISING_UNVERIFIED` |
| `frxAUDUSD` | forex_majors | 5556 | 23/20 | `+6.75R` | `0.20R` | `+0.154R` (52.6%/1.30) | `-4.75R` | `-3.70R` | `100%` | `0.75` | `PROMISING_UNVERIFIED` |
| `JD25` | jump_indices | 8000 | 56/65 | `+0.50R` | `0.14R` | `-0.125R` (31.2%/0.77) | `-6.14R` | `-3.82R` | `88%` | `0.75` | `PROMISING_UNVERIFIED` |
| `BOOM100` | crash_boom | 8000 | 66/60 | `+2.75R` | `0.60R` | `-0.556R` (37.9%/0.38) | `-5.64R` | `-4.64R` | `93%` | `1.00` | `PROMISING_UNVERIFIED` |
| `JD10` | jump_indices | 8000 | 48/48 | `+5.75R` | `0.33R` | `-0.196R` (35.7%/0.68) | `-4.79R` | `-5.01R` | `100%` | `1.00` | `PROMISING_UNVERIFIED` |
| `1HZ25V` | volatility_indices | 8000 | 60/66 | `-6.00R` | `0.16R` | `-0.275R` (25.5%/0.55) | `-5.10R` | `-6.31R` | `100%` | `1.00` | `PROMISING_UNVERIFIED` |
| `CRASH100` | crash_boom | 8000 | 70/67 | `+5.25R` | `0.58R` | `-0.495R` (32.8%/0.43) | `-7.80R` | `-7.55R` | `84%` | `1.00` | `PROMISING_UNVERIFIED` |
| `BOOM99` | crash_boom | 8000 | 69/65 | `-5.25R` | `0.58R` | `-0.668R` (26.2%/0.30) | `-16.10R` | `-10.96R` | `90%` | `1.00` | `PROMISING_UNVERIFIED` |
| `BOOM1000` | crash_boom | 8000 | 99/99 | `+3.00R` | `0.24R` | `-0.206R` (33.3%/0.69) | `-22.02R` | `-18.84R` | `96%` | `1.00` | `PROMISING_UNVERIFIED` |
| `RB200` | range_break | 8000 | 133/122 | `+37.40R` | `0.29R` | `+0.124R` (47.8%/1.19) | `+2.11R` | `+38.87R` | `42%` | `1.00` | `REJECTED` |
| `1HZ90V` | volatility_indices | 8000 | 76/76 | `+5.25R` | `0.04R` | `+0.031R` (34.3%/1.06) | `+9.64R` | `+11.10R` | `67%` | `1.00` | `REJECTED` |
| `CRASH1000` | crash_boom | 8000 | 98/96 | `+31.25R` | `0.26R` | `+0.080R` (47.8%/1.15) | `+7.69R` | `+5.38R` | `97%` | `0.25` | `REJECTED` |
| `OTC_NDX` | stock_indices | 3117 | 30/25 | `+5.50R` | `0.06R` | `+0.244R` (50.0%/1.46) | `+3.53R` | `+4.02R` | `50%` | `1.00` | `REJECTED` |
| `CRASH900` | crash_boom | 8000 | 81/84 | `-0.25R` | `0.22R` | `-0.219R` (36.7%/0.69) | `+2.12R` | `+3.92R` | `57%` | `1.00` | `REJECTED` |
| `WLDAUD` | fx_baskets | 5556 | 25/30 | `-2.00R` | `0.36R` | `-0.451R` (27.3%/0.45) | `-0.11R` | `+3.31R` | `67%` | `1.00` | `REJECTED` |
| `OTC_FTSE` | stock_indices | 3317 | 12/12 | `+3.25R` | `0.29R` | `+0.004R` (45.5%/1.00) | `+1.94R` | `+2.98R` | `75%` | `1.00` | `REJECTED` |
| `OTC_SX5E` | stock_indices | 3066 | 10/10 | `+1.50R` | `0.15R` | `+0.066R` (42.9%/1.13) | `+3.47R` | `+2.49R` | `100%` | `1.00` | `REJECTED` |
| `frxUSDCHF` | forex_majors | 5556 | 22/20 | `+1.75R` | `0.19R` | `-0.096R` (31.6%/0.83) | `+1.40R` | `+2.44R` | `62%` | `0.75` | `REJECTED` |
| `R_25` | volatility_indices | 8000 | 60/56 | `+9.00R` | `0.16R` | `+0.007R` (35.2%/1.01) | `+6.52R` | `+2.40R` | `67%` | `1.00` | `REJECTED` |
| `OTC_SPC` | stock_indices | 3118 | 11/9 | `+3.50R` | `0.11R` | `+0.241R` (40.0%/1.52) | `+1.97R` | `+2.37R` | `75%` | `1.00` | `REJECTED` |
| `OTC_GDAXI` | stock_indices | 3193 | 10/9 | `+0.50R` | `0.17R` | `-0.111R` (37.5%/0.81) | `+1.60R` | `+1.45R` | `50%` | `1.00` | `REJECTED` |
| `frxEURCAD` | forex_majors | 5556 | 21/18 | `+8.25R` | `0.26R` | `+0.177R` (52.6%/1.33) | `+1.88R` | `+1.19R` | `25%` | `1.00` | `REJECTED` |
| `frxGBPCHF` | forex_minors | 5556 | 21/19 | `-2.50R` | `0.40R` | `-0.549R` (23.5%/0.35) | `+1.31R` | `+1.18R` | `20%` | `1.00` | `REJECTED` |
| `frxEURGBP` | forex_majors | 5556 | 15/15 | `+6.75R` | `0.38R` | `+0.230R` (63.6%/1.55) | `-0.69R` | `+0.27R` | `50%` | `0.75` | `REJECTED` |
| `frxGBPJPY` | forex_majors | 5556 | 25/22 | `+6.25R` | `0.25R` | `+0.099R` (44.4%/1.21) | `-0.30R` | `+0.16R` | `60%` | `1.00` | `REJECTED` |
| `frxEURCHF` | forex_majors | 5556 | 13/18 | `-2.00R` | `0.27R` | `-0.468R` (40.0%/0.39) | `-1.75R` | `+0.13R` | `71%` | `1.00` | `REJECTED` |
| `OTC_FCHI` | stock_indices | 3191 | 11/9 | `+3.00R` | `0.16R` | `+0.136R` (50.0%/1.23) | `+0.00R` | `+0.00R` | `100%` | `1.00` | `REJECTED` |
| `stpRNG3` | step_indices | 8000 | 117/102 | `+5.50R` | `0.13R` | `-0.064R` (36.2%/0.89) | `+0.69R` | `-0.27R` | `80%` | `1.00` | `REJECTED` |
| `R_75` | volatility_indices | 8000 | 69/57 | `+13.25R` | `0.05R` | `+0.171R` (40.7%/1.34) | `+1.14R` | `-0.35R` | `71%` | `1.00` | `REJECTED` |
| `frxAUDCHF` | forex_minors | 5556 | 15/15 | `-0.50R` | `0.29R` | `-0.340R` (27.3%/0.49) | `+0.19R` | `-0.37R` | `67%` | `1.00` | `REJECTED` |
| `JD100` | jump_indices | 8000 | 67/68 | `+0.50R` | `0.03R` | `-0.025R` (35.2%/0.95) | `+5.86R` | `-0.40R` | `86%` | `1.00` | `REJECTED` |
| `RDBULL` | daily_reset | 8000 | 71/67 | `-5.25R` | `0.02R` | `-0.103R` (27.4%/0.82) | `+0.75R` | `-0.79R` | `77%` | `0.50` | `REJECTED` |
| `1HZ15V` | volatility_indices | 8000 | 56/53 | `+4.00R` | `0.26R` | `-0.179R` (37.5%/0.74) | `+0.72R` | `-0.91R` | `74%` | `0.75` | `REJECTED` |
| `frxXAUUSD` | metals | 5273 | 11/11 | `-2.25R` | `0.13R` | `-0.332R` (27.3%/0.54) | `-1.10R` | `-1.12R` | `100%` | `1.00` | `REJECTED` |
| `frxNZDJPY` | forex_minors | 5556 | 18/17 | `+12.00R` | `0.35R` | `+0.452R` (60.0%/2.07) | `-1.86R` | `-1.22R` | `75%` | `0.75` | `REJECTED` |
| `frxEURAUD` | forex_majors | 5556 | 15/15 | `+1.00R` | `0.24R` | `-0.152R` (36.4%/0.71) | `-0.56R` | `-1.36R` | `80%` | `1.00` | `REJECTED` |
| `stpRNG4` | step_indices | 8000 | 119/109 | `+5.25R` | `0.07R` | `-0.007R` (34.1%/0.99) | `+0.52R` | `-1.38R` | `72%` | `1.00` | `REJECTED` |
| `frxEURUSD` | forex_majors | 5556 | 26/24 | `-1.25R` | `0.25R` | `-0.316R` (35.0%/0.56) | `-0.45R` | `-1.48R` | `80%` | `1.00` | `REJECTED` |
| `cryETHUSD` | crypto | 7992 | 65/60 | `-0.75R` | `0.20R` | `-0.213R` (32.1%/0.67) | `-3.85R` | `-1.60R` | `67%` | `1.00` | `REJECTED` |
| `CRASH200` | crash_boom | 8000 | 69/64 | `+1.25R` | `0.56R` | `-0.538R` (32.8%/0.35) | `-6.08R` | `-1.73R` | `45%` | `1.00` | `REJECTED` |
| `frxXPDUSD` | metals | 5272 | 12/11 | `-1.50R` | `0.05R` | `-0.203R` (20.0%/0.62) | `-2.13R` | `-2.13R` | `100%` | `1.00` | `REJECTED` |
| `frxEURNZD` | forex_minors | 5556 | 14/13 | `-3.50R` | `0.49R` | `-0.763R` (23.1%/0.29) | `-1.72R` | `-2.27R` | `67%` | `1.00` | `REJECTED` |
| `frxNZDUSD` | forex_majors | 5556 | 27/25 | `+13.00R` | `0.19R` | `+0.425R` (61.9%/2.03) | `-1.44R` | `-2.44R` | `83%` | `0.75` | `REJECTED` |
| `frxEURJPY` | forex_majors | 5555 | 16/16 | `+5.25R` | `0.24R` | `+0.199R` (41.7%/1.42) | `-2.01R` | `-2.59R` | `50%` | `0.75` | `REJECTED` |
| `frxGBPCAD` | forex_minors | 5556 | 17/16 | `+2.75R` | `0.45R` | `-0.272R` (46.7%/0.52) | `-2.83R` | `-2.83R` | `100%` | `0.75` | `REJECTED` |
| `frxAUDCAD` | forex_minors | 5556 | 21/18 | `-0.25R` | `0.38R` | `-0.396R` (33.3%/0.44) | `-2.60R` | `-2.89R` | `67%` | `1.00` | `REJECTED` |
| `WLDEUR` | fx_baskets | 5556 | 32/32 | `-2.50R` | `0.68R` | `-0.775R` (25.9%/0.21) | `-4.94R` | `-3.21R` | `67%` | `1.00` | `REJECTED` |
| `JD75` | jump_indices | 8000 | 41/41 | `+13.75R` | `0.04R` | `+0.337R` (47.2%/2.12) | `-3.44R` | `-3.39R` | `77%` | `0.25` | `REJECTED` |
| `RB100` | range_break | 8000 | 134/124 | `+32.25R` | `0.23R` | `+0.126R` (47.8%/1.22) | `-8.67R` | `-3.75R` | `67%` | `1.00` | `REJECTED` |
| `frxUSDCAD` | forex_majors | 5556 | 23/29 | `-9.50R` | `0.28R` | `-0.755R` (15.0%/0.24) | `-5.05R` | `-4.42R` | `75%` | `1.00` | `REJECTED` |
| `frxUSDPLN` | forex_minors | 5556 | 23/21 | `+4.00R` | `0.30R` | `-0.090R` (42.1%/0.86) | `-3.27R` | `-4.42R` | `88%` | `1.00` | `REJECTED` |
| `BOOM200` | crash_boom | 8000 | 55/53 | `-0.00R` | `0.56R` | `-0.558R` (33.3%/0.38) | `-4.11R` | `-5.15R` | `91%` | `1.00` | `REJECTED` |
| `1HZ10V` | volatility_indices | 8000 | 79/65 | `+10.25R` | `0.39R` | `-0.239R` (36.4%/0.65) | `-3.94R` | `-5.50R` | `93%` | `0.75` | `REJECTED` |
| `WLDUSD` | fx_baskets | 5556 | 35/30 | `-9.50R` | `0.58R` | `-0.871R` (18.2%/0.20) | `-4.75R` | `-5.66R` | `100%` | `1.00` | `REJECTED` |
| `frxGBPAUD` | forex_majors | 5556 | 15/13 | `-5.50R` | `0.23R` | `-0.688R` (16.7%/0.19) | `-3.42R` | `-5.78R` | `83%` | `1.00` | `REJECTED` |
| `frxGBPUSD` | forex_majors | 5556 | 27/24 | `-5.00R` | `0.23R` | `-0.493R` (26.3%/0.39) | `-6.31R` | `-5.88R` | `71%` | `1.00` | `REJECTED` |
| `BOOM50` | crash_boom | 8000 | 51/48 | `-11.75R` | `0.70R` | `-0.946R` (23.4%/0.16) | `-9.98R` | `-5.95R` | `77%` | `1.00` | `REJECTED` |
| `BOOM600` | crash_boom | 8000 | 78/76 | `+5.75R` | `0.16R` | `-0.079R` (35.2%/0.86) | `-4.17R` | `-7.16R` | `91%` | `1.00` | `REJECTED` |
| `stpRNG5` | step_indices | 8000 | 124/124 | `-4.00R` | `0.02R` | `-0.069R` (31.8%/0.87) | `-4.35R` | `-7.81R` | `66%` | `1.00` | `REJECTED` |
| `stpRNG2` | step_indices | 8000 | 120/106 | `-0.25R` | `0.17R` | `-0.177R` (36.0%/0.72) | `-1.53R` | `-8.15R` | `80%` | `0.50` | `REJECTED` |
| `BOOM300N` | crash_boom | 8000 | 65/63 | `+14.50R` | `0.03R` | `+0.211R` (45.8%/1.44) | `-3.12R` | `-8.58R` | `100%` | `0.75` | `REJECTED` |
| `BOOM500` | crash_boom | 8000 | 66/69 | `-9.50R` | `0.13R` | `-0.283R` (27.4%/0.56) | `-7.15R` | `-9.68R` | `94%` | `1.00` | `REJECTED` |
| `WLDGBP` | fx_baskets | 5556 | 31/31 | `-5.25R` | `0.65R` | `-0.827R` (23.3%/0.22) | `-9.91R` | `-11.67R` | `80%` | `1.00` | `REJECTED` |
| `BOOM150N` | crash_boom | 8000 | 74/70 | `+9.00R` | `0.58R` | `-0.449R` (37.3%/0.46) | `-16.78R` | `-20.96R` | `100%` | `0.75` | `REJECTED` |

## 5. Key Honest Limitations & Methodology Notes

- **Volume-less Deriv feeds:** `94` of `94` symbols report zero volume; Layer 1 Session VWAP and Layer 4 RVOL bypass automatically as specified in the authoritative Pine v6 indicator.
- **Spike risk on Crash/Boom & Jump indices:** All-in per-side friction assumptions (`crash_boom`: 0.9 bps/side, `jump_indices`: 1.4 bps/side, `forex_majors`: 0.7 bps/side, `crypto`: 4.3 bps/side) are applied; real spike gaps can exceed assumed slippage.
- **Unverified / Rejected / Insufficient breakdown:** `18` promising-but-unverified, `55` rejected by OOS/stability gate, `0` unchanged baseline, `6` insufficient data/signals. None of these were deployed into live overrides.
- **Full machine-readable audit:** `data/research_results/symbol_optimization_results.json` and `data/research_results/symbol_comparison.csv`.

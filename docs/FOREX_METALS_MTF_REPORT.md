# Forex, Metals, Baskets & Crypto — Multi-Timeframe (15m/1H) WFO Report

* **Symbols Evaluated:** `36` (`34` FX/Metals/Baskets + `2` Crypto) · `allowed_directions="BOTH"` enforced on ALL symbols.
* **Timeframes Tested (IS only):** `15m / 1H HTF` and `1H / 4H HTF` with 5 London/NY/24-5 session filters (`allow_weekends=False`).
* **Updated Full 94-Symbol Portfolio Tiers:** **`TIER_A=12`** · **`TIER_B=17`** · **`TIER_C=65`**

## 1. Before (5m Baseline) vs. After (15m/1H MTF + Session + Exact Live Fees) — Untouched 25% OOS

| Cohort | Trades | Win Rate | Gross R | Cost Drag R | **Net R** | Trade PF | Worst Trade | Positive |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **FX/Metals/Baskets — 5m Baseline** | 189 | 29.1% | -28.16R | -112.34R | **-140.50R** | 0.27 | -2.70R | 2/34 |
| **FX/Metals/Baskets — 15m/1H MTF** | 202 | 29.2% | -50.44R | -30.87R | **-81.31R** | 0.43 | -1.95R | 10/34 |
| **All 36 (incl. Crypto) — 5m** | 228 | 29.4% | -30.11R | -118.83R | **-148.95R** | 0.31 | -2.70R | 2/36 |
| **All 36 (incl. Crypto) — MTF** | 220 | 30.0% | -43.22R | -32.16R | **-75.37R** | 0.51 | -1.95R | 11/36 |

## 2. Exact Measured Live Deriv Multiplier Commissions vs. Old Estimates

| Symbol | Subtype | Mult OK | Old Est (bps/s) | **Live Deriv (bps/s)** | Round-Trip (bps) | Probe Mult / Fee |
| :--- | :--- | :---: | ---: | ---: | ---: | :--- |
| `WLDAUD` | `FX_BASKET` | Y | 0.35 | **1.10** | 2.20 | x50 / $0.11 |
| `WLDEUR` | `FX_BASKET` | Y | 0.35 | **0.70** | 1.40 | x50 / $0.07 |
| `WLDGBP` | `FX_BASKET` | Y | 0.35 | **0.80** | 1.60 | x50 / $0.08 |
| `WLDUSD` | `FX_BASKET` | Y | 0.35 | **0.60** | 1.20 | x50 / $0.06 |
| `WLDXAU` | `GOLD_BASKET` | Y | 0.35 | **1.80** | 3.60 | x50 / $0.18 |
| `cryBTCUSD` | `CRYPTO` | Y | 1.50 | **1.65** | 3.30 | x100 / $0.33 |
| `cryETHUSD` | `CRYPTO` | Y | 1.50 | **3.45** | 6.90 | x100 / $0.69 |
| `frxAUDCAD` | `FOREX` | N | 3.20 | **0.50** | 1.00 | benchmark_mt5 |
| `frxAUDCHF` | `FOREX` | N | 3.20 | **0.50** | 1.00 | benchmark_mt5 |
| `frxAUDJPY` | `FOREX` | Y | 3.20 | **1.90** | 3.80 | x100 / $0.38 |
| `frxAUDNZD` | `FOREX` | N | 3.20 | **0.50** | 1.00 | benchmark_mt5 |
| `frxAUDUSD` | `FOREX` | Y | 3.20 | **2.00** | 4.00 | x100 / $0.40 |
| `frxEURAUD` | `FOREX` | Y | 3.20 | **1.30** | 2.60 | x100 / $0.26 |
| `frxEURCAD` | `FOREX` | Y | 3.62 | **1.20** | 2.40 | x100 / $0.24 |
| `frxEURCHF` | `FOREX` | Y | 3.20 | **1.75** | 3.50 | x100 / $0.35 |
| `frxEURGBP` | `FOREX` | Y | 3.20 | **1.20** | 2.40 | x100 / $0.24 |
| `frxEURJPY` | `FOREX` | Y | 3.20 | **1.25** | 2.50 | x100 / $0.25 |
| `frxEURNZD` | `FOREX` | N | 3.20 | **0.50** | 1.00 | benchmark_mt5 |
| `frxEURUSD` | `FOREX` | Y | 3.20 | **1.20** | 2.40 | x100 / $0.24 |
| `frxGBPAUD` | `FOREX` | Y | 3.20 | **1.05** | 2.10 | x100 / $0.21 |
| `frxGBPCAD` | `FOREX` | N | 3.20 | **0.50** | 1.00 | benchmark_mt5 |
| `frxGBPCHF` | `FOREX` | N | 3.20 | **0.50** | 1.00 | benchmark_mt5 |
| `frxGBPJPY` | `FOREX` | Y | 3.20 | **1.20** | 2.40 | x100 / $0.24 |
| `frxGBPNZD` | `FOREX` | N | 3.20 | **0.50** | 1.00 | benchmark_mt5 |
| `frxGBPUSD` | `FOREX` | Y | 3.20 | **1.00** | 2.00 | x100 / $0.20 |
| `frxNZDJPY` | `FOREX` | N | 3.20 | **0.50** | 1.00 | benchmark_mt5 |
| `frxNZDUSD` | `FOREX` | N | 3.20 | **0.50** | 1.00 | benchmark_mt5 |
| `frxUSDCAD` | `FOREX` | Y | 3.20 | **1.05** | 2.10 | x100 / $0.21 |
| `frxUSDCHF` | `FOREX` | Y | 3.20 | **1.80** | 3.60 | x100 / $0.36 |
| `frxUSDJPY` | `FOREX` | Y | 3.20 | **1.45** | 2.90 | x100 / $0.29 |
| `frxUSDMXN` | `FOREX` | N | 3.20 | **0.50** | 1.00 | benchmark_mt5 |
| `frxUSDPLN` | `FOREX` | N | 3.20 | **0.50** | 1.00 | benchmark_mt5 |
| `frxXAGUSD` | `METAL` | Y | 0.80 | **4.90** | 9.80 | x100 / $0.98 |
| `frxXAUUSD` | `METAL` | Y | 0.80 | **1.05** | 2.10 | x100 / $0.21 |
| `frxXPDUSD` | `METAL` | N | 0.80 | **0.50** | 1.00 | benchmark_mt5 |
| `frxXPTUSD` | `METAL` | N | 0.80 | **0.50** | 1.00 | benchmark_mt5 |

## 3. Per-Symbol MTF Out-of-Sample Results (Sorted by Net R)

| Symbol | Subtype | Tier | Mult | TF | Session | Setups | OOS N | Gross R | Cost R | **Net R** | PF | Cost/t | Stab |
| :--- | :--- | :---: | :---: | :---: | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `cryBTCUSD` | `CRYPTO` | **`TIER_A`** | Y | `60m` | `24/5` | `PB,FLIP` | 9 | +10.65R | -0.59R | **+10.06R** | 2.72 | 0.07R | 1.00 |
| `frxGBPUSD` | `FOREX` | **`TIER_C`** | Y | `15m` | `1200-1700 UTC` | `PB,FLIP` | 3 | +4.55R | -0.48R | **+4.07R** | 8.50 | 0.16R | 1.00 |
| `frxNZDUSD` | `FOREX` | **`TIER_C`** | N | `60m` | `24/5` | `FLIP` | 3 | +2.29R | -0.24R | **+2.05R** | 99.90 | 0.08R | 1.00 |
| `frxGBPCAD` | `FOREX` | **`TIER_B`** | N | `60m` | `24/5` | `PB,FLIP` | 4 | +2.38R | -0.34R | **+2.05R** | 2.76 | 0.08R | 0.75 |
| `frxGBPAUD` | `FOREX` | **`TIER_A`** | Y | `60m` | `24/5` | `PB,FLIP` | 8 | +2.69R | -1.05R | **+1.64R** | 1.46 | 0.13R | 1.00 |
| `frxEURAUD` | `FOREX` | **`TIER_B`** | Y | `60m` | `0300-0600,0800-1100 America/New_York` | `PB` | 4 | +1.88R | -0.65R | **+1.24R** | 1.51 | 0.16R | 1.00 |
| `frxUSDPLN` | `FOREX` | **`TIER_B`** | N | `15m` | `0300-0600,0800-1100 America/New_York` | `PB` | 9 | +2.08R | -1.17R | **+0.90R** | 1.19 | 0.13R | 1.00 |
| `frxAUDJPY` | `FOREX` | **`TIER_B`** | Y | `60m` | `24/5` | `PB,FLIP` | 5 | +1.15R | -0.84R | **+0.31R** | 1.13 | 0.17R | 0.50 |
| `frxAUDCAD` | `FOREX` | **`TIER_B`** | N | `15m` | `0700-1700 UTC` | `PB,FLIP` | 5 | +0.84R | -0.64R | **+0.20R** | 1.06 | 0.13R | 0.75 |
| `frxAUDUSD` | `FOREX` | **`TIER_B`** | Y | `60m` | `24/5` | `PB,FLIP` | 4 | +0.60R | -0.41R | **+0.19R** | 1.12 | 0.10R | 1.00 |
| `frxAUDCHF` | `FOREX` | **`TIER_C`** | N | `60m` | `24/5` | `PB,FLIP` | 2 | +0.17R | -0.14R | **+0.03R** | 99.90 | 0.07R | 0.75 |
| `frxEURGBP` | `FOREX` | **`TIER_C`** | Y | `60m` | `1200-1700 UTC` | `PB` | 6 | +0.60R | -1.01R | **-0.41R** | 0.87 | 0.17R | 1.00 |
| `frxGBPCHF` | `FOREX` | **`TIER_C`** | N | `60m` | `24/5` | `PB` | 6 | +0.10R | -0.81R | **-0.71R** | 0.81 | 0.13R | 1.00 |
| `frxEURCHF` | `FOREX` | **`TIER_C`** | Y | `60m` | `24/5` | `PB,FLIP` | 1 | -0.60R | -0.26R | **-0.85R** | 0.00 | 0.26R | 1.00 |
| `WLDXAU` | `GOLD_BASKET` | **`TIER_C`** | Y | `15m` | `1200-1700 UTC` | `PB,FLIP` | 1 | -1.10R | -0.17R | **-1.27R** | 0.00 | 0.17R | 1.00 |
| `WLDAUD` | `FX_BASKET` | **`TIER_C`** | Y | `15m` | `24/5` | `PB` | 3 | -0.68R | -0.72R | **-1.40R** | 0.47 | 0.24R | 1.00 |
| `frxGBPNZD` | `FOREX` | **`TIER_C`** | N | `15m` | `0300-1130 America/New_York` | `PB` | 7 | -0.43R | -1.26R | **-1.69R** | 0.73 | 0.18R | 1.00 |
| `frxAUDNZD` | `FOREX` | **`TIER_C`** | N | `15m` | `0700-1600 UTC` | `PB,FLIP` | 2 | -1.60R | -0.24R | **-1.83R** | 0.00 | 0.12R | 1.00 |
| `frxUSDCAD` | `FOREX` | **`TIER_C`** | Y | `60m` | `24/5` | `PB,FLIP` | 4 | -1.52R | -0.61R | **-2.13R** | 0.14 | 0.15R | 1.00 |
| `frxEURNZD` | `FOREX` | **`TIER_C`** | N | `15m` | `24/5` | `PB,FLIP` | 4 | -1.77R | -1.03R | **-2.80R** | 0.00 | 0.26R | 0.00 |
| `frxUSDCHF` | `FOREX` | **`TIER_C`** | Y | `60m` | `0700-1700 UTC` | `PB,FLIP` | 5 | -2.36R | -0.56R | **-2.92R** | 0.31 | 0.11R | 0.00 |
| `frxEURUSD` | `FOREX` | **`TIER_C`** | Y | `60m` | `24/5` | `PB` | 4 | -2.40R | -0.57R | **-2.97R** | 0.00 | 0.14R | 1.00 |
| `frxUSDMXN` | `FOREX` | **`TIER_C`** | N | `15m` | `1200-1700 UTC` | `PB` | 6 | -3.46R | -0.44R | **-3.90R** | 0.14 | 0.07R | 1.00 |
| `cryETHUSD` | `CRYPTO` | **`TIER_C`** | Y | `15m` | `24/5` | `FLIP` | 9 | -3.43R | -0.69R | **-4.12R** | 0.26 | 0.08R | 1.00 |
| `frxGBPJPY` | `FOREX` | **`TIER_C`** | Y | `15m` | `0700-1600 UTC` | `PB,FLIP` | 7 | -2.88R | -1.48R | **-4.36R** | 0.13 | 0.21R | 1.00 |
| `frxNZDJPY` | `FOREX` | **`TIER_C`** | N | `15m` | `24/5` | `PB,FLIP` | 5 | -4.06R | -0.45R | **-4.51R** | 0.01 | 0.09R | 1.00 |
| `frxEURJPY` | `FOREX` | **`TIER_C`** | Y | `15m` | `1200-1700 UTC` | `PB,FLIP` | 11 | -1.21R | -3.49R | **-4.70R** | 0.34 | 0.32R | 0.50 |
| `WLDUSD` | `FX_BASKET` | **`TIER_C`** | Y | `15m` | `0700-1700 UTC` | `PB,FLIP` | 6 | -4.10R | -0.73R | **-4.83R** | 0.00 | 0.12R | 1.00 |
| `WLDEUR` | `FX_BASKET` | **`TIER_C`** | Y | `60m` | `24/5` | `PB,FLIP` | 7 | -4.42R | -0.84R | **-5.25R** | 0.00 | 0.12R | 1.00 |
| `frxUSDJPY` | `FOREX` | **`TIER_C`** | Y | `15m` | `1200-1700 UTC` | `PB,FLIP` | 6 | -2.18R | -3.26R | **-5.44R** | 0.33 | 0.54R | 1.00 |
| `frxXPDUSD` | `METAL` | **`TIER_C`** | N | `60m` | `24/5` | `PB,FLIP` | 8 | -5.44R | -0.08R | **-5.52R** | 0.03 | 0.01R | 0.50 |
| `frxEURCAD` | `FOREX` | **`TIER_C`** | Y | `15m` | `0300-1130 America/New_York` | `PB,FLIP` | 7 | -4.26R | -1.75R | **-6.01R** | 0.00 | 0.25R | 1.00 |
| `frxXAUUSD` | `METAL` | **`TIER_C`** | Y | `15m` | `0800-1200 America/New_York` | `PB,FLIP` | 13 | -4.79R | -1.27R | **-6.06R** | 0.21 | 0.10R | 1.00 |
| `frxXAGUSD` | `METAL` | **`TIER_C`** | Y | `60m` | `24/5` | `PB,FLIP` | 8 | -6.10R | -0.57R | **-6.68R** | 0.04 | 0.07R | 0.75 |
| `WLDGBP` | `FX_BASKET` | **`TIER_C`** | Y | `15m` | `0700-1700 UTC` | `PB` | 11 | -4.72R | -2.66R | **-7.38R** | 0.13 | 0.24R | 1.00 |
| `frxXPTUSD` | `METAL` | **`TIER_C`** | N | `15m` | `24/5` | `PB,FLIP` | 17 | -9.72R | -0.66R | **-10.38R** | 0.34 | 0.04R | 1.00 |

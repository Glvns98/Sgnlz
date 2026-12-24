# Pirate AMTS v6 — Per-Symbol Forensic Audit (All 94 Deriv Symbols)

* **Symbols Audited:** `94`
* **Live/Demo Log (`server logs.txt`):** `161` closed trades across `66` symbols
* **Trades DB (`amts_v6_multi_trades.db`):** available=`True`, closed=`27`, open=`4`, multiplier_table=`False`

## 1. Microstructure Class Summary

| Class | Symbols | Mult OK | Avg Friction (bps/side) | Sim Gross R | Sim Cost R | Sim Net R | Positive | Live Log Trades | Live Log Net R |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `CRASH_BOOM` | 20 | 14 | 0.50 | +228.92R | -194.11R | **+34.81R** | 10/20 | 51 | +10.98R |
| `FOREX_METALS_OTC` | 47 | 23 | 2.65 | -3.56R | -608.98R | **-612.54R** | 4/47 | 41 | -14.51R |
| `JUMP_INDICES` | 5 | 5 | 0.50 | +18.67R | -12.06R | **+6.61R** | 2/5 | 12 | +4.29R |
| `RANGE_BREAK` | 2 | 2 | 0.72 | +41.65R | -28.27R | **+13.38R** | 2/2 | 5 | -13.21R |
| `STEP_INDICES` | 5 | 5 | 0.30 | -12.42R | -27.06R | **-39.48R** | 0/5 | 16 | -4.35R |
| `VOLATILITY` | 15 | 13 | 0.65 | +49.08R | -51.04R | **-1.96R** | 8/15 | 36 | -9.82R |

## 2. Root-Cause Bleed Breakdown

| Bleed Cause | Symbols |
| :--- | ---: |
| `COMMISSION_SPREAD_DRAG` | 27 |
| `LOW_TREND_PERSISTENCE` | 20 |
| `FLIP_BLEED` | 13 |
| `POSITIVE_EDGE` | 13 |
| `BE_WHIPSAW` | 10 |
| `DIRECTION_ASYMMETRY` | 8 |
| `GAP_THROUGH_SL` | 3 |

## 3. Live Log Worst Offenders (`server logs.txt`)

| Symbol | Class | Trades | Net R | Worst R | Max SL Overshoot | PB Net R | FLIP Net R | BUY Net R | SELL Net R | Implied Comm (bps) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `RB100` | `RANGE_BREAK` | 3 | **-8.33R** | -3.67R | 2.67R | -3.67R | -4.66R | -8.33R | +0.00R | 0.49 |
| `RB200` | `RANGE_BREAK` | 2 | **-4.88R** | -3.88R | 2.88R | -1.00R | -3.88R | -3.88R | -1.00R | 0.32 |
| `WLDEUR` | `FOREX_METALS_OTC` | 4 | **-4.18R** | -1.08R | 0.08R | -2.10R | -2.08R | +0.00R | -4.18R | 0.00 |
| `stpRNG2` | `STEP_INDICES` | 6 | **-3.56R** | -1.02R | 0.02R | -3.56R | +0.00R | -2.55R | -1.01R | 0.00 |
| `CRASH500` | `CRASH_BOOM` | 5 | **-3.27R** | -1.29R | 0.29R | -2.31R | -0.96R | -3.27R | +0.00R | 0.00 |
| `R_10` | `VOLATILITY` | 3 | **-2.79R** | -1.02R | 0.02R | -2.02R | -0.77R | -0.77R | -2.02R | 0.00 |
| `CRASH100` | `CRASH_BOOM` | 2 | **-2.34R** | -1.22R | 0.22R | +0.00R | -2.34R | -2.34R | +0.00R | 0.00 |
| `1HZ90V` | `VOLATILITY` | 4 | **-2.29R** | -1.03R | 0.03R | -1.29R | -1.00R | -2.04R | -0.25R | 0.00 |
| `stpRNG5` | `STEP_INDICES` | 4 | **-2.26R** | -1.02R | 0.02R | -2.26R | +0.00R | +0.00R | -2.26R | 0.00 |
| `WLDGBP` | `FOREX_METALS_OTC` | 2 | **-2.06R** | -1.05R | 0.05R | +0.00R | -2.06R | -1.01R | -1.05R | 0.00 |
| `frxAUDJPY` | `FOREX_METALS_OTC` | 2 | **-2.06R** | -1.05R | 0.05R | -2.06R | +0.00R | -1.01R | -1.05R | 0.00 |
| `1HZ15V` | `VOLATILITY` | 2 | **-2.03R** | -1.03R | 0.03R | -1.00R | -1.03R | -1.00R | -1.03R | 0.00 |
| `R_25` | `VOLATILITY` | 3 | **-1.79R** | -1.01R | 0.01R | -0.82R | -0.97R | -1.01R | -0.78R | 0.00 |
| `CRASH600` | `CRASH_BOOM` | 4 | **-1.47R** | -2.74R | 0.00R | -1.47R | +0.00R | -0.47R | -1.00R | 0.64 |
| `WLDUSD` | `FOREX_METALS_OTC` | 3 | **-1.42R** | -1.05R | 0.05R | -1.42R | +0.00R | -0.81R | -0.61R | 0.00 |
| `RDBEAR` | `VOLATILITY` | 5 | **-1.37R** | -1.05R | 0.05R | -1.76R | +0.39R | -1.69R | +0.32R | 0.00 |
| `BOOM300N` | `CRASH_BOOM` | 4 | **-1.16R** | -1.58R | 0.58R | -1.16R | +0.00R | +0.51R | -1.67R | 0.00 |
| `CRASH99` | `CRASH_BOOM` | 2 | **-1.13R** | -1.05R | 0.05R | +0.00R | -1.13R | -1.13R | +0.00R | 0.00 |
| `frxAUDCHF` | `FOREX_METALS_OTC` | 1 | **-1.09R** | -1.09R | 0.09R | -1.09R | +0.00R | -1.09R | +0.00R | 0.00 |
| `JD50` | `JUMP_INDICES` | 4 | **-1.05R** | -1.01R | 0.01R | -3.01R | +1.96R | -0.05R | -1.00R | 0.00 |
| `OTC_NDX` | `FOREX_METALS_OTC` | 1 | **-1.05R** | -1.05R | 0.05R | -1.05R | +0.00R | -1.05R | +0.00R | 0.00 |
| `frxEURAUD` | `FOREX_METALS_OTC` | 1 | **-1.04R** | -1.04R | 0.04R | -1.04R | +0.00R | +0.00R | -1.04R | 0.00 |
| `WLDXAU` | `FOREX_METALS_OTC` | 6 | **-1.04R** | -1.25R | 0.25R | +0.32R | -1.36R | +1.57R | -2.61R | 0.00 |
| `RDBULL` | `VOLATILITY` | 1 | **-1.02R** | -1.02R | 0.02R | -1.02R | +0.00R | +0.00R | -1.02R | 0.00 |
| `frxEURGBP` | `FOREX_METALS_OTC` | 1 | **-1.02R** | -1.02R | 0.02R | -1.02R | +0.00R | +0.00R | -1.02R | 0.00 |

## 4. Full 94-Symbol Forensic Table (Friction-Aware Historical Attribution)

| Symbol | Class | Mult | Fric (bps) | Gap B/S (ATR) | N | WR% | PF | Net R | PB R | FLIP R | BUY R | SELL R | SL Avg | BE Avg | Log R | Diagnosis |
| :--- | :--- | :---: | ---: | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| `frxUSDCAD` | `FOREX_METALS_OTC` | Y | 3.80 | 0.17/0.17 | 20 | 15.0 | 0.04 | -41.58R | -38.4 | -3.2 | -16.8 | -24.8 | -2.76 | -0.94 | -0.98R | `COMMISSION_SPREAD_DRAG` |
| `frxUSDJPY` | `FOREX_METALS_OTC` | Y | 3.80 | 0.21/0.20 | 18 | 5.6 | 0.01 | -41.12R | -38.5 | -2.6 | -27.0 | -14.1 | -3.25 | -2.11 | - | `LOW_TREND_PERSISTENCE` |
| `RDBULL` | `VOLATILITY` | N | 0.65 | 0.13/0.12 | 62 | 27.4 | 0.48 | -31.50R | -15.2 | -16.3 | -19.8 | -11.7 | -1.72 | -0.09 | -1.02R | `BE_WHIPSAW` |
| `frxGBPUSD` | `FOREX_METALS_OTC` | Y | 3.80 | 0.21/0.21 | 19 | 15.8 | 0.05 | -30.33R | -30.3 | +0.0 | -12.6 | -17.7 | -2.44 | -1.39 | +0.00R | `LOW_TREND_PERSISTENCE` |
| `frxEURUSD` | `FOREX_METALS_OTC` | Y | 3.80 | 0.19/0.19 | 22 | 13.6 | 0.20 | -26.53R | -24.7 | -1.8 | -15.5 | -11.1 | -2.51 | -1.46 | +0.14R | `COMMISSION_SPREAD_DRAG` |
| `frxGBPCHF` | `FOREX_METALS_OTC` | N | 3.80 | 0.24/0.25 | 17 | 17.6 | 0.09 | -25.38R | -23.3 | -2.1 | -22.0 | -3.4 | -2.44 | -1.29 | -0.02R | `LOW_TREND_PERSISTENCE` |
| `BOOM1000` | `CRASH_BOOM` | Y | 0.80 | 0.02/0.29 | 93 | 33.3 | 0.63 | -25.12R | -10.5 | -14.6 | -14.7 | -10.4 | -1.30 | -0.46 | +2.18R | `FLIP_BLEED` |
| `frxEURNZD` | `FOREX_METALS_OTC` | N | 3.80 | 0.17/0.15 | 13 | 15.4 | 0.03 | -25.11R | -25.1 | +0.0 | -17.9 | -7.2 | -2.62 | -2.34 | - | `LOW_TREND_PERSISTENCE` |
| `WLDGBP` | `FOREX_METALS_OTC` | Y | 0.70 | 0.20/0.22 | 30 | 23.3 | 0.25 | -23.47R | -9.3 | -14.1 | -5.1 | -18.4 | -1.61 | -0.77 | -2.06R | `FLIP_BLEED` |
| `frxEURCAD` | `FOREX_METALS_OTC` | Y | 4.22 | 0.18/0.16 | 19 | 26.3 | 0.11 | -22.28R | -23.3 | +1.0 | -8.4 | -13.9 | -2.67 | -1.39 | -1.01R | `COMMISSION_SPREAD_DRAG` |
| `frxUSDMXN` | `FOREX_METALS_OTC` | N | 3.80 | 0.20/0.20 | 18 | 11.1 | 0.09 | -21.97R | -22.0 | +0.0 | -9.6 | -12.4 | -1.83 | -0.82 | +1.50R | `BE_WHIPSAW` |
| `frxAUDJPY` | `FOREX_METALS_OTC` | Y | 3.80 | 0.17/0.15 | 15 | 20.0 | 0.09 | -21.92R | -21.9 | +0.0 | -12.8 | -9.1 | -2.17 | -1.13 | -2.06R | `LOW_TREND_PERSISTENCE` |
| `frxGBPAUD` | `FOREX_METALS_OTC` | Y | 3.80 | 0.16/0.18 | 12 | 8.3 | 0.01 | -21.57R | -17.4 | -4.2 | -12.3 | -9.3 | -2.27 | -1.35 | - | `LOW_TREND_PERSISTENCE` |
| `WLDEUR` | `FOREX_METALS_OTC` | Y | 0.70 | 0.18/0.18 | 41 | 19.5 | 0.15 | -21.39R | -14.7 | -6.7 | -8.1 | -13.2 | -1.63 | -0.59 | -4.18R | `COMMISSION_SPREAD_DRAG` |
| `frxGBPCAD` | `FOREX_METALS_OTC` | N | 3.80 | 0.21/0.20 | 15 | 13.3 | 0.06 | -20.07R | -19.9 | -0.2 | -12.1 | -8.0 | -2.40 | -1.71 | - | `COMMISSION_SPREAD_DRAG` |
| `BOOM500` | `CRASH_BOOM` | Y | 0.80 | 0.02/0.18 | 62 | 27.4 | 0.53 | -19.89R | -20.2 | +0.3 | -12.6 | -7.3 | -1.17 | -0.22 | +1.65R | `BE_WHIPSAW` |
| `stpRNG` | `STEP_INDICES` | Y | 0.30 | 0.07/0.07 | 91 | 30.8 | 0.66 | -19.61R | -18.8 | -0.8 | -6.2 | -13.4 | -1.15 | -0.15 | -1.00R | `BE_WHIPSAW` |
| `frxGBPJPY` | `FOREX_METALS_OTC` | Y | 3.80 | 0.21/0.20 | 18 | 38.9 | 0.12 | -19.30R | -19.3 | +0.0 | -5.7 | -13.6 | -2.56 | -1.46 | - | `COMMISSION_SPREAD_DRAG` |
| `frxAUDCAD` | `FOREX_METALS_OTC` | N | 3.80 | 0.16/0.17 | 15 | 20.0 | 0.07 | -19.27R | -19.3 | +0.0 | -8.6 | -10.7 | -2.23 | -1.28 | -1.00R | `LOW_TREND_PERSISTENCE` |
| `frxUSDCHF` | `FOREX_METALS_OTC` | Y | 3.80 | 0.18/0.17 | 19 | 26.3 | 0.20 | -18.78R | -18.8 | +0.0 | -14.3 | -4.4 | -2.19 | -1.16 | - | `COMMISSION_SPREAD_DRAG` |
| `WLDUSD` | `FOREX_METALS_OTC` | Y | 0.70 | 0.16/0.19 | 52 | 26.9 | 0.43 | -18.66R | -18.0 | -0.6 | -7.1 | -11.6 | -1.49 | -0.24 | -1.42R | `COMMISSION_SPREAD_DRAG` |
| `BOOM99` | `CRASH_BOOM` | N | 0.20 | 0.02/0.28 | 61 | 26.2 | 0.58 | -17.60R | -15.3 | -2.3 | -3.1 | -14.5 | -1.22 | -0.26 | - | `BE_WHIPSAW` |
| `frxEURCHF` | `FOREX_METALS_OTC` | Y | 3.80 | 0.19/0.19 | 10 | 10.0 | 0.03 | -17.49R | -17.5 | +0.0 | -6.7 | -10.8 | -2.58 | +0.00 | - | `LOW_TREND_PERSISTENCE` |
| `frxEURGBP` | `FOREX_METALS_OTC` | Y | 3.80 | 0.22/0.19 | 11 | 9.1 | 0.00 | -16.82R | -16.8 | +0.0 | -6.3 | -10.5 | -3.33 | -2.21 | -1.02R | `COMMISSION_SPREAD_DRAG` |
| `frxUSDPLN` | `FOREX_METALS_OTC` | N | 3.80 | 0.22/0.21 | 19 | 36.8 | 0.29 | -15.35R | -15.3 | +0.0 | -5.2 | -10.1 | -2.10 | -1.13 | - | `COMMISSION_SPREAD_DRAG` |
| `frxAUDUSD` | `FOREX_METALS_OTC` | Y | 3.80 | 0.18/0.16 | 19 | 36.8 | 0.26 | -15.09R | -15.1 | +0.0 | -8.0 | -7.1 | -2.10 | -1.18 | -1.02R | `COMMISSION_SPREAD_DRAG` |
| `frxEURAUD` | `FOREX_METALS_OTC` | Y | 3.80 | 0.16/0.17 | 11 | 18.2 | 0.04 | -14.64R | -13.1 | -1.5 | -8.8 | -5.8 | -2.52 | -1.40 | -1.04R | `LOW_TREND_PERSISTENCE` |
| `frxAUDNZD` | `FOREX_METALS_OTC` | N | 3.80 | 0.16/0.17 | 10 | 20.0 | 0.07 | -13.03R | -13.0 | +0.0 | -7.5 | -5.5 | -2.54 | +0.00 | - | `COMMISSION_SPREAD_DRAG` |
| `frxGBPNZD` | `FOREX_METALS_OTC` | N | 3.80 | 0.17/0.19 | 8 | 25.0 | 0.03 | -12.16R | -12.2 | +0.0 | -4.1 | -8.0 | -2.42 | +0.00 | - | `LOW_TREND_PERSISTENCE` |
| `1HZ25V` | `VOLATILITY` | Y | 0.65 | 0.09/0.10 | 51 | 25.5 | 0.60 | -12.08R | -0.6 | -11.5 | -5.9 | -6.1 | -1.13 | -0.14 | - | `FLIP_BLEED` |
| `frxAUDCHF` | `FOREX_METALS_OTC` | N | 3.80 | 0.17/0.17 | 11 | 18.2 | 0.13 | -11.66R | -11.7 | +0.0 | -6.8 | -4.9 | -2.03 | -1.10 | -1.09R | `LOW_TREND_PERSISTENCE` |
| `frxEURJPY` | `FOREX_METALS_OTC` | Y | 3.80 | 0.20/0.16 | 12 | 41.7 | 0.21 | -10.97R | -11.0 | +0.0 | -8.7 | -2.3 | -2.40 | -1.42 | - | `COMMISSION_SPREAD_DRAG` |
| `stpRNG2` | `STEP_INDICES` | Y | 0.30 | 0.07/0.07 | 89 | 36.0 | 0.81 | -10.56R | -7.8 | -2.8 | -2.0 | -8.5 | -1.13 | -0.12 | -3.56R | `BE_WHIPSAW` |
| `JD50` | `JUMP_INDICES` | Y | 0.50 | 0.15/0.14 | 65 | 30.8 | 0.73 | -10.30R | -5.0 | -5.3 | -15.5 | +5.2 | -1.10 | -0.11 | -1.05R | `DIRECTION_ASYMMETRY` |
| `frxNZDUSD` | `FOREX_METALS_OTC` | N | 3.80 | 0.20/0.16 | 21 | 47.6 | 0.42 | -9.99R | -10.0 | +0.0 | +0.1 | -10.1 | -2.17 | -1.40 | - | `COMMISSION_SPREAD_DRAG` |
| `CRASH50` | `CRASH_BOOM` | Y | 0.20 | 0.20/0.03 | 56 | 37.5 | 0.73 | -9.76R | -12.5 | +2.7 | -5.2 | -4.6 | -1.23 | -0.23 | -0.50R | `BE_WHIPSAW` |
| `WLDAUD` | `FOREX_METALS_OTC` | Y | 0.70 | 0.18/0.15 | 22 | 27.3 | 0.47 | -9.61R | -9.0 | -0.6 | -2.8 | -6.8 | -1.37 | -0.39 | -1.00R | `LOW_TREND_PERSISTENCE` |
| `BOOM50` | `CRASH_BOOM` | Y | 0.20 | 0.04/0.23 | 46 | 34.8 | 0.61 | -9.47R | -6.8 | -2.7 | -3.7 | -5.8 | -1.22 | -0.19 | -1.01R | `BE_WHIPSAW` |
| `OTC_DJI` | `FOREX_METALS_OTC` | N | 1.25 | 0.18/0.19 | 6 | 0.0 | 0.00 | -9.35R | -7.9 | -1.5 | -9.2 | -0.2 | -2.87 | -0.25 | +1.45R | `LOW_TREND_PERSISTENCE` |
| `BOOM100` | `CRASH_BOOM` | N | 0.20 | 0.02/0.28 | 58 | 37.9 | 0.77 | -8.83R | +1.5 | -10.3 | -7.3 | -1.5 | -1.23 | -0.23 | +1.54R | `FLIP_BLEED` |
| `CRASH200` | `CRASH_BOOM` | N | 0.20 | 0.12/0.02 | 58 | 32.8 | 0.75 | -8.34R | +2.6 | -10.9 | -5.8 | -2.5 | -1.18 | -0.18 | +3.07R | `FLIP_BLEED` |
| `OTC_AEX` | `FOREX_METALS_OTC` | N | 1.25 | 0.18/0.20 | 9 | 33.3 | 0.34 | -7.93R | -6.8 | -1.1 | -2.9 | -5.0 | -1.29 | -2.75 | - | `LOW_TREND_PERSISTENCE` |
| `stpRNG5` | `STEP_INDICES` | Y | 0.30 | 0.06/0.07 | 88 | 31.8 | 0.85 | -7.29R | -8.0 | +0.7 | +5.3 | -12.6 | -1.05 | -0.04 | -2.26R | `DIRECTION_ASYMMETRY` |
| `1HZ100V` | `VOLATILITY` | Y | 0.65 | 0.10/0.10 | 50 | 34.0 | 0.80 | -6.21R | -2.3 | -3.9 | -0.7 | -5.5 | -1.07 | -0.09 | -0.54R | `FLIP_BLEED` |
| `CRASH100` | `CRASH_BOOM` | N | 0.20 | 0.28/0.02 | 61 | 32.8 | 0.84 | -6.13R | +8.5 | -14.6 | -14.4 | +8.3 | -1.21 | -0.23 | -2.34R | `COMMISSION_SPREAD_DRAG` |
| `OTC_GDAXI` | `FOREX_METALS_OTC` | N | 1.25 | 0.17/0.19 | 8 | 25.0 | 0.37 | -5.63R | -1.8 | -3.9 | +1.4 | -7.0 | -2.08 | -0.28 | - | `FLIP_BLEED` |
| `frxNZDJPY` | `FOREX_METALS_OTC` | N | 3.80 | 0.17/0.16 | 15 | 60.0 | 0.57 | -5.07R | -5.1 | +0.0 | -6.9 | +1.8 | -2.37 | -1.20 | +0.00R | `COMMISSION_SPREAD_DRAG` |
| `JD25` | `JUMP_INDICES` | Y | 0.50 | 0.14/0.16 | 48 | 31.2 | 0.81 | -4.90R | +0.6 | -5.5 | -5.0 | +0.1 | -1.13 | -0.14 | +3.02R | `FLIP_BLEED` |
| `frxXAUUSD` | `FOREX_METALS_OTC` | Y | 1.50 | 0.15/0.16 | 11 | 27.3 | 0.47 | -4.63R | -5.5 | +0.9 | -2.5 | -2.1 | -1.22 | -0.26 | - | `LOW_TREND_PERSISTENCE` |
| `BOOM150N` | `CRASH_BOOM` | Y | 0.20 | 0.02/0.23 | 67 | 37.3 | 0.89 | -4.58R | +3.2 | -7.7 | +1.7 | -6.3 | -1.22 | -0.29 | +0.77R | `COMMISSION_SPREAD_DRAG` |
| `1HZ10V` | `VOLATILITY` | Y | 0.65 | 0.10/0.10 | 66 | 36.4 | 0.89 | -4.46R | -5.1 | +0.7 | -11.0 | +6.5 | -1.24 | -0.25 | - | `COMMISSION_SPREAD_DRAG` |
| `cryETHUSD` | `FOREX_METALS_OTC` | Y | 3.00 | 0.22/0.20 | 56 | 44.6 | 0.84 | -3.97R | -2.7 | -1.3 | -10.0 | +6.0 | -1.26 | -0.10 | +0.84R | `COMMISSION_SPREAD_DRAG` |
| `OTC_N225` | `FOREX_METALS_OTC` | N | 1.25 | 0.18/0.15 | 7 | 14.3 | 0.31 | -3.64R | -2.3 | -1.3 | -0.0 | -3.6 | -1.21 | -0.22 | - | `LOW_TREND_PERSISTENCE` |
| `1HZ30V` | `VOLATILITY` | Y | 0.65 | 0.10/0.10 | 51 | 51.0 | 0.84 | -3.59R | -9.2 | +5.6 | -2.7 | -0.9 | -0.98 | +0.00 | +0.45R | `LOW_TREND_PERSISTENCE` |
| `1HZ15V` | `VOLATILITY` | Y | 0.65 | 0.10/0.09 | 48 | 37.5 | 0.89 | -3.50R | -9.6 | +6.1 | -9.4 | +5.9 | -1.18 | -0.17 | -2.03R | `COMMISSION_SPREAD_DRAG` |
| `JD100` | `JUMP_INDICES` | Y | 0.50 | 0.14/0.13 | 54 | 35.2 | 0.91 | -3.03R | +2.3 | -5.3 | -9.1 | +6.1 | -1.09 | -0.07 | +1.48R | `FLIP_BLEED` |
| `OTC_SX5E` | `FOREX_METALS_OTC` | N | 1.25 | 0.18/0.20 | 7 | 42.9 | 0.57 | -2.95R | -5.6 | +2.6 | -3.5 | +0.6 | -2.18 | -0.30 | - | `DIRECTION_ASYMMETRY` |
| `frxXPDUSD` | `FOREX_METALS_OTC` | N | 1.50 | 0.19/0.21 | 10 | 20.0 | 0.53 | -2.93R | -0.5 | -2.4 | +0.6 | -3.6 | -1.17 | -0.15 | - | `FLIP_BLEED` |
| `frxXAGUSD` | `FOREX_METALS_OTC` | Y | 1.50 | 0.16/0.16 | 8 | 37.5 | 0.51 | -2.83R | -2.3 | -0.5 | -1.7 | -1.1 | -1.15 | +0.00 | - | `LOW_TREND_PERSISTENCE` |
| `OTC_AS51` | `FOREX_METALS_OTC` | N | 1.25 | 0.19/0.19 | 7 | 28.6 | 0.57 | -2.47R | -3.0 | +0.5 | -1.3 | -1.2 | -1.36 | -0.33 | - | `LOW_TREND_PERSISTENCE` |
| `stpRNG3` | `STEP_INDICES` | Y | 0.30 | 0.07/0.07 | 80 | 36.2 | 0.96 | -1.96R | -3.5 | +1.6 | -6.8 | +4.8 | -1.11 | -0.11 | -0.52R | `COMMISSION_SPREAD_DRAG` |
| `OTC_FTSE` | `FOREX_METALS_OTC` | N | 1.25 | 0.19/0.23 | 11 | 45.5 | 0.81 | -1.71R | +1.6 | -3.3 | -1.9 | +0.2 | -1.50 | +0.00 | - | `COMMISSION_SPREAD_DRAG` |
| `OTC_SSMI` | `FOREX_METALS_OTC` | N | 1.25 | 0.21/0.21 | 4 | 25.0 | 0.50 | -1.54R | -1.5 | +0.0 | -1.5 | +0.0 | -1.34 | -0.36 | - | `LOW_TREND_PERSISTENCE` |
| `R_50` | `VOLATILITY` | Y | 0.65 | 0.12/0.12 | 51 | 33.3 | 0.95 | -1.37R | +7.0 | -8.3 | +0.9 | -2.2 | -1.11 | -0.10 | +0.47R | `COMMISSION_SPREAD_DRAG` |
| `OTC_FCHI` | `FOREX_METALS_OTC` | N | 1.25 | 0.19/0.18 | 10 | 50.0 | 0.86 | -1.10R | +2.7 | -3.8 | +1.3 | -2.4 | -1.60 | +0.00 | - | `COMMISSION_SPREAD_DRAG` |
| `CRASH900` | `CRASH_BOOM` | Y | 0.80 | 0.27/0.02 | 77 | 37.7 | 0.98 | -1.00R | +0.3 | -1.3 | +12.2 | -13.2 | -1.24 | -0.22 | +0.32R | `COMMISSION_SPREAD_DRAG` |
| `OTC_SPC` | `FOREX_METALS_OTC` | N | 1.25 | 0.21/0.21 | 10 | 40.0 | 0.98 | -0.12R | +1.3 | -1.4 | -1.0 | +0.9 | -1.34 | -0.85 | +1.39R | `COMMISSION_SPREAD_DRAG` |
| `stpRNG4` | `STEP_INDICES` | Y | 0.30 | 0.07/0.07 | 85 | 34.1 | 1.00 | -0.07R | +2.1 | -2.1 | +4.5 | -4.6 | -1.08 | -0.07 | +2.99R | `COMMISSION_SPREAD_DRAG` |
| `frxXPTUSD` | `FOREX_METALS_OTC` | N | 1.50 | 0.16/0.19 | 6 | 33.3 | 1.00 | +0.01R | -0.8 | +0.8 | +0.4 | -0.4 | -1.17 | -0.09 | - | `POSITIVE_EDGE` |
| `CRASH500` | `CRASH_BOOM` | Y | 0.80 | 0.16/0.02 | 66 | 42.4 | 1.00 | +0.03R | -1.4 | +1.5 | +1.1 | -1.1 | -1.20 | -0.24 | -3.27R | `BE_WHIPSAW` |
| `R_10` | `VOLATILITY` | Y | 0.65 | 0.12/0.12 | 49 | 36.7 | 1.02 | +0.40R | +0.5 | -0.1 | +3.7 | -3.3 | -1.20 | +0.00 | -2.79R | `DIRECTION_ASYMMETRY` |
| `1HZ90V` | `VOLATILITY` | Y | 0.65 | 0.10/0.10 | 70 | 34.3 | 1.03 | +1.08R | -1.3 | +2.4 | -2.8 | +3.9 | -1.08 | -0.08 | -2.29R | `DIRECTION_ASYMMETRY` |
| `WLDXAU` | `FOREX_METALS_OTC` | Y | 0.70 | 0.14/0.15 | 28 | 46.4 | 1.12 | +1.94R | -0.5 | +2.5 | -2.7 | +4.6 | -1.16 | -0.14 | -1.04R | `DIRECTION_ASYMMETRY` |
| `R_25` | `VOLATILITY` | Y | 0.65 | 0.13/0.12 | 54 | 35.2 | 1.09 | +2.51R | +2.6 | -0.0 | -9.6 | +12.1 | -1.14 | -0.14 | -1.79R | `DIRECTION_ASYMMETRY` |
| `OTC_NDX` | `FOREX_METALS_OTC` | N | 1.25 | 0.19/0.20 | 18 | 44.4 | 1.25 | +2.56R | +3.7 | -1.1 | +7.5 | -5.0 | -1.15 | +0.00 | -1.05R | `FLIP_BLEED` |
| `CRASH99` | `CRASH_BOOM` | N | 0.20 | 0.25/0.02 | 55 | 40.0 | 1.10 | +3.08R | +7.1 | -4.0 | +7.6 | -4.5 | -1.23 | -0.24 | -1.13R | `FLIP_BLEED` |
| `RB100` | `RANGE_BREAK` | Y | 0.74 | 0.46/0.49 | 90 | 47.8 | 1.07 | +4.29R | +16.0 | -11.7 | +1.1 | +3.2 | -1.43 | -0.47 | -8.33R | `GAP_THROUGH_SL` |
| `cryBTCUSD` | `FOREX_METALS_OTC` | Y | 3.00 | 0.20/0.19 | 48 | 45.8 | 1.33 | +4.37R | +3.5 | +0.9 | -6.0 | +10.3 | -1.26 | -0.19 | +0.16R | `POSITIVE_EDGE` |
| `BOOM200` | `CRASH_BOOM` | N | 0.20 | 0.02/0.11 | 53 | 30.2 | 1.32 | +6.53R | +3.3 | +3.3 | -4.8 | +11.4 | -1.16 | +0.00 | - | `POSITIVE_EDGE` |
| `1HZ75V` | `VOLATILITY` | Y | 0.65 | 0.10/0.10 | 44 | 40.9 | 1.38 | +8.11R | +12.3 | -4.2 | +1.0 | +7.1 | -1.09 | -0.07 | -1.02R | `FLIP_BLEED` |
| `RDBEAR` | `VOLATILITY` | N | 0.65 | 0.12/0.12 | 62 | 58.1 | 1.53 | +8.57R | +4.5 | +4.1 | +2.8 | +5.8 | -1.10 | -0.07 | -1.37R | `BE_WHIPSAW` |
| `BOOM600` | `CRASH_BOOM` | Y | 0.80 | 0.02/0.21 | 74 | 47.3 | 1.35 | +8.64R | +8.6 | -0.0 | -1.1 | +9.8 | -1.18 | -0.18 | +1.17R | `POSITIVE_EDGE` |
| `RB200` | `RANGE_BREAK` | Y | 0.70 | 0.54/0.43 | 90 | 47.8 | 1.14 | +9.09R | -1.5 | +10.6 | -7.2 | +16.3 | -1.45 | -0.24 | -4.88R | `GAP_THROUGH_SL` |
| `BOOM300N` | `CRASH_BOOM` | Y | 0.80 | 0.02/0.14 | 59 | 45.8 | 1.32 | +9.86R | +6.6 | +3.3 | +2.2 | +7.7 | -1.09 | -0.23 | -1.16R | `GAP_THROUGH_SL` |
| `1HZ50V` | `VOLATILITY` | Y | 0.65 | 0.10/0.10 | 46 | 34.8 | 1.73 | +9.95R | +9.5 | +0.4 | +7.5 | +2.5 | -1.11 | -0.07 | +0.87R | `POSITIVE_EDGE` |
| `JD75` | `JUMP_INDICES` | Y | 0.50 | 0.15/0.14 | 36 | 47.2 | 1.97 | +11.38R | +10.4 | +1.0 | +2.7 | +8.7 | -1.09 | -0.10 | -0.50R | `POSITIVE_EDGE` |
| `CRASH150N` | `CRASH_BOOM` | Y | 0.20 | 0.18/0.02 | 63 | 61.9 | 1.43 | +11.72R | +5.5 | +6.2 | +12.7 | -0.9 | -1.19 | +0.00 | +2.50R | `POSITIVE_EDGE` |
| `JD10` | `JUMP_INDICES` | Y | 0.50 | 0.15/0.14 | 49 | 65.3 | 1.72 | +13.46R | +11.6 | +1.9 | +6.8 | +6.6 | -1.23 | -0.16 | +1.34R | `POSITIVE_EDGE` |
| `R_75` | `VOLATILITY` | Y | 0.65 | 0.12/0.12 | 59 | 45.8 | 1.55 | +13.81R | +10.3 | +3.5 | +6.4 | +7.4 | -1.09 | +0.08 | -0.72R | `POSITIVE_EDGE` |
| `R_100` | `VOLATILITY` | Y | 0.65 | 0.12/0.12 | 50 | 46.0 | 1.89 | +16.33R | +10.2 | +6.1 | -0.5 | +16.8 | -1.08 | -0.09 | +1.96R | `POSITIVE_EDGE` |
| `CRASH600` | `CRASH_BOOM` | Y | 0.86 | 0.19/0.02 | 74 | 50.0 | 1.60 | +18.55R | +14.2 | +4.4 | +16.9 | +1.6 | -1.19 | -0.24 | -1.47R | `DIRECTION_ASYMMETRY` |
| `CRASH300N` | `CRASH_BOOM` | Y | 0.80 | 0.14/0.02 | 66 | 39.4 | 1.65 | +21.68R | +6.9 | +14.7 | +19.3 | +2.4 | -1.08 | -0.00 | +0.10R | `POSITIVE_EDGE` |
| `CRASH1000` | `CRASH_BOOM` | Y | 0.81 | 0.24/0.02 | 98 | 40.8 | 1.46 | +21.88R | +14.3 | +7.6 | +28.1 | -6.3 | -1.31 | -0.32 | +1.17R | `POSITIVE_EDGE` |
| `BOOM900` | `CRASH_BOOM` | Y | 0.80 | 0.02/0.25 | 85 | 50.6 | 2.43 | +43.56R | +25.8 | +17.8 | +0.3 | +43.3 | -1.31 | -0.18 | +7.39R | `POSITIVE_EDGE` |

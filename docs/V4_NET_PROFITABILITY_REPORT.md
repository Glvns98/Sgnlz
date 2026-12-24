# Pirate AMTS v6 — Slippage-Aware v4_net Profitability Report

* **Symbols Evaluated:** `94` (Train 55% | Val 20% | Untouched OOS 25%)
* **Promotion Tiers:** **`TIER_A` (Live Capital): 11** · **`TIER_B` (Incubation 0.25x/Shadow): 12** · **`TIER_C` (Research Queue/Shadow): 71**
* **Snapshot:** `config\symbol_profiles\validated_v4_net.json` (Activated validated_v4_net (94 confirmed overrides)) | **Top-level export:** `config/symbol_profiles.json`

## 1. Before vs. After — Untouched 25% OOS (Full Real Friction + Gap-Through Model)

| Portfolio | Symbols | Trades | Win Rate | Gross R | Friction R | **Net R** | Trade PF | Max Sym DD | Worst Trade | Positive |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Before** (Baseline w/ friction+gaps) | 94 | 998 | 33.5% | -13.05R | -231.28R | **-244.33R** | 0.66 | -23.51R | -12.28R | 29/94 |
| **After** (All 94 v4 profiles) | 94 | 670 | 35.4% | -16.15R | -120.16R | **-136.31R** | 0.69 | -14.08R | -5.47R | 33/94 |
| **After — `TIER_A` Live Capital** | 11 | 106 | 49.1% | +45.80R | -8.46R | **+37.34R** | 1.78 | -3.22R | -1.25R | 11/11 |
| **After — `TIER_A + TIER_B`** | 23 | 180 | 52.2% | +86.21R | -17.17R | **+69.04R** | 1.93 | -3.52R | -1.33R | 23/23 |

## 2. Counterfactual Replay of `server logs.txt` (32h 14m Live/Demo Session)

| Scenario | Trades | Win Rate | **Net R** | Profit Factor | Max DD | Worst Single Trade |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| Actual `server logs.txt` | 161 | 39.8% | **-26.62R** | 0.73 | -35.66R | -3.88R |
| `v4_net` `TIER_A` Gating + Dir/Setup + SL Cap | 15 | 33.3% | **-3.07R** | 0.66 | -4.66R | -1.02R |
| `v4_net` `TIER_A` + `TIER_B` (0.25x) | 26 | 30.8% | **-3.52R** | 0.66 | -5.24R | -1.02R |

## 3. `TIER_A` Live Capital Roster

| Symbol | Class | Dir | Setups | SLx | BE(R/off) | Exit | CapSL | Weight | OOS N | WR% | PF | Net R | Worst R | Stab |
| :--- | :--- | :--- | :--- | ---: | :---: | :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `stpRNG2` | `STEP_INDICES` | `BUY_ONLY` | `PB,FLIP` | 3.0 | 0.00/0.00 | `FIXED_RR` | N | 1.50x | 16 | 56.2 | 2.09 | **+8.10R** | -1.07R | 0.75 |
| `RB200` | `RANGE_BREAK` | `SELL_ONLY` | `PB,FLIP` | 2.5 | 0.85/0.25 | `HYBRID_CAP` | Y | 1.30x | 18 | 44.4 | 1.72 | **+6.43R** | -1.13R | 1.00 |
| `stpRNG3` | `STEP_INDICES` | `SELL_ONLY` | `PB` | 1.5 | 1.50/0.25 | `FIXED_RR` | N | 1.50x | 8 | 50.0 | 2.96 | **+5.75R** | -1.11R | 1.00 |
| `1HZ90V` | `VOLATILITY` | `SELL_ONLY` | `PB,FLIP` | 3.5 | 1.00/0.00 | `TRAIL_AND_OPPOSITE` | N | 1.50x | 9 | 44.4 | 2.15 | **+3.64R** | -1.04R | 1.00 |
| `BOOM50` | `CRASH_BOOM` | `SELL_ONLY` | `PB,FLIP` | 3.0 | 0.00/0.00 | `FIXED_RR` | Y | 1.15x | 13 | 53.9 | 1.51 | **+3.32R** | -1.08R | 1.00 |
| `R_50` | `VOLATILITY` | `BOTH` | `PB` | 2.0 | 1.00/0.00 | `HYBRID_CAP` | N | 1.19x | 8 | 50.0 | 1.57 | **+2.44R** | -1.09R | 1.00 |
| `R_25` | `VOLATILITY` | `SELL_ONLY` | `PB` | 1.5 | 0.85/0.25 | `FIXED_RR` | N | 1.23x | 6 | 50.0 | 1.62 | **+2.15R** | -1.16R | 1.00 |
| `cryETHUSD` | `FOREX_METALS_OTC` | `BOTH` | `PB` | 1.5 | 0.85/0.10 | `HYBRID_CAP` | N | 1.20x | 8 | 37.5 | 1.58 | **+1.65R** | -1.25R | 1.00 |
| `BOOM900` | `CRASH_BOOM` | `BOTH` | `FLIP` | 3.5 | 0.00/0.00 | `FIXED_RR` | Y | 1.11x | 6 | 33.3 | 1.46 | **+1.51R** | -1.09R | 1.00 |
| `CRASH600` | `CRASH_BOOM` | `BOTH` | `FLIP` | 2.0 | 1.25/0.10 | `TRAIL_AND_OPPOSITE` | Y | 1.09x | 6 | 50.0 | 1.42 | **+1.18R** | -1.12R | 1.00 |
| `1HZ10V` | `VOLATILITY` | `BOTH` | `FLIP` | 1.5 | 0.85/0.25 | `FIXED_RR` | N | 1.13x | 8 | 62.5 | 1.48 | **+1.16R** | -1.20R | 1.00 |

## 4. `TIER_B` Incubation Roster (0.25x / Paper-Shadow)

| Symbol | Class | Mult | Dir | Setups | SLx | OOS N | WR% | PF | Net R | Worst R | Stab |
| :--- | :--- | :---: | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `OTC_NDX` | `FOREX_METALS_OTC` | N | `BOTH` | `PB` | 1.5 | 9 | 66.7 | 3.24 | +7.88R | -1.26R | 1.00 |
| `CRASH99` | `CRASH_BOOM` | N | `BUY_ONLY` | `PB,FLIP` | 3.0 | 9 | 77.8 | 3.70 | +6.23R | -1.16R | 1.00 |
| `OTC_GDAXI` | `FOREX_METALS_OTC` | N | `BOTH` | `PB` | 1.5 | 8 | 62.5 | 4.49 | +5.57R | -1.28R | 1.00 |
| `OTC_AEX` | `FOREX_METALS_OTC` | N | `BOTH` | `PB,FLIP` | 1.5 | 8 | 50.0 | 1.92 | +3.08R | -1.33R | 0.50 |
| `OTC_FTSE` | `FOREX_METALS_OTC` | N | `BOTH` | `PB` | 2.0 | 5 | 60.0 | 2.80 | +2.37R | -1.23R | 1.00 |
| `frxXAGUSD` | `FOREX_METALS_OTC` | Y | `SELL_ONLY` | `PB,FLIP` | 1.5 | 5 | 60.0 | 2.00 | +2.35R | -1.19R | 1.00 |
| `1HZ15V` | `VOLATILITY` | Y | `SELL_ONLY` | `PB,FLIP` | 1.5 | 4 | 50.0 | 2.22 | +1.45R | -1.15R | 1.00 |
| `JD75` | `JUMP_INDICES` | Y | `SELL_ONLY` | `PB,FLIP` | 2.0 | 5 | 40.0 | 1.27 | +0.82R | -1.01R | 1.00 |
| `R_100` | `VOLATILITY` | Y | `SELL_ONLY` | `PB` | 1.5 | 4 | 50.0 | 1.63 | +0.69R | -1.10R | 1.00 |
| `CRASH100` | `CRASH_BOOM` | N | `SELL_ONLY` | `PB` | 2.0 | 7 | 57.1 | 1.19 | +0.62R | -1.11R | 1.00 |
| `OTC_FCHI` | `FOREX_METALS_OTC` | N | `BUY_ONLY` | `PB,FLIP` | 1.5 | 5 | 20.0 | 1.25 | +0.42R | -1.29R | 1.00 |
| `CRASH50` | `CRASH_BOOM` | Y | `BUY_ONLY` | `PB,FLIP` | 3.5 | 5 | 60.0 | 1.17 | +0.22R | -0.62R | 1.00 |

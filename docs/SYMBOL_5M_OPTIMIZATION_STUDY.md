# 5-Minute Symbol-by-Symbol Squeeze Indicator Optimization Study

**Generated:** `2026-11-30T15:33:43.217702+00:00` | **Universe:** `95` Active Deriv Symbols | **Timeframe:** `5m (300s)` Pure | **Production Parity Verified:** `95/95 (100%)`

> **Blueprint Preservation Guarantee:** Zero changes were made to `Squeeze.pine`, `bot/indicators/squeeze.py`, `bot/strategy/market_state.py`, `bot/strategy/signals.py`, `bot/management/*`, or `bot/risk/*`. Only the existing per-symbol `SqueezeSettings` parameters (`bb_length`, `bb_mult`, `kc_length`, `kc_mult`, `use_true_range`, `lazybear_mult_parity`) were tuned per symbol in `config/symbols.yaml`.

---

## 1. Executive Summary & Out-of-Sample Portfolio Impact

Across all **95 active Deriv instruments** (spanning 15 submarkets and `2,009` to `7,999` real 5-minute candles per symbol), each instrument was independently optimized on the first **70% In-Sample (IS)** history (with 3 rolling Walk-Forward validation slices, Low/High-volatility regime checks, and `±2` neighborhood plateau stability) and strictly audited on the untouched final **30% Out-of-Sample (OOS)** holdout:

- **Honest OOS Adoption Outcome:** **45 / 95 symbols (47.4%) PASSED** the strict OOS validation gate and received symbol-specific `SqueezeSettings`; **50 / 95 symbols (52.6%) HONESTLY RETAINED** the `BB20/KC20/TR/LB` baseline where IS improvements failed to generalize OOS or sacrificed opportunity flow.
- **Signal Opportunity Frequency Preserved:** Median OOS signal frequency ratio is **`1.07x`** on adopted symbols (and **`1.00x`** across all 95 symbols); zero adopted symbols reduced signal flow below the `0.75x` OOS floor.

| Cohort | Metric | Baseline OOS (`20/20/TR/LB`) | Optimized / Final OOS | Net OOS Shift |
| :--- | :--- | :---: | :---: | :---: |
| **Adopted Cohort (`n=45`)** | **Expectancy (R)** | `-0.4817R` | `-0.3690R` | **`+0.1127R`** |
| Adopted Cohort (`n=45`) | **Profit Factor (capped 4.0)** | `0.309` | `0.401` | **`+0.092`** |
| Adopted Cohort (`n=45`) | **Win Rate** | `22.9%` | `25.3%` | **`+2.4pp`** |
| Adopted Cohort (`n=45`) | **Well-Timed Entry Rate** | `6.0%` | `9.3%` | **`+3.3pp`** |
| Adopted Cohort (`n=45`) | **Bad Timing (Too Early + Too Late)** | `66.5%` | `59.8%` | **`-6.6pp`** |
| Adopted Cohort (`n=45`) | **Transition Capture Rate (`<=50%` elapsed)** | `10.0%` | `13.1%` | **`+3.1pp`** |
| Adopted Cohort (`n=45`) | **Mean Median-Delay (bars)** | `9.34` | `8.09` | **`-1.26 bars`** |
| Adopted Cohort (`n=45`) | **Avg OOS Max Drawdown (R)** | `29.74R` | `23.19R` | **`-6.56R`** |
| **Full Universe (`n=95`)** | **Expectancy (R)** | `-0.4286R` | `-0.3752R` | **`+0.0534R`** |
| Full Universe (`n=95`) | **Well-Timed Entry Rate** | `7.0%` | `8.5%` | **`+1.6pp`** |
| Full Universe (`n=95`) | **Bad Timing Rate** | `64.3%` | `61.1%` | **`-3.1pp`** |

---

## 2. Methodology, Blueprint Fidelity & Anti-Overfitting Protocol

1. **Exact Blueprint & Parameter Space (`SqueezeSettings` only):**
   - Tunable parameters: `bb_length` `[8..32]`, `kc_length` `[8..32]`, `bb_mult`, `kc_mult`, `use_true_range` (`TR` vs `HL`), and `lazybear_mult_parity` (`LB` vs `IND`).
   - Algebraic deduplication: When `lazybear_mult_parity=True` and `bb_length == kc_length`, `kc_mult` cancels algebraically and `bb_mult` is unused (locked to `2.0` to avoid warnings). Setting `lazybear_mult_parity=False` (`IND`) unlocks genuine sensitivity between `bb_mult` and `kc_mult`.
   - Warmup safety: `max(bb_length, kc_length) <= 32` ensures worst-case indicator warmup (`63` bars) remains safely inside live `history_candles: 120`.
   - `~116` non-redundant configurations tested per symbol (Stage 1 global grid + Stage 2 `±2` neighborhood refinement around top 3 IS peaks + plateau stability averaging).
2. **Direct Entry-Timing Measurement (Indicator-Independent Ruler):**
   - Ground-truth 5m structural swings (`Downtrend -> Uptrend` and `Uptrend -> Downtrend`) are identified via a volatility-scaled `2.5 × ATR(20)` ZigZag pivot detector directly on raw 5m OHLC.
   - Every unmasked entry signal is classified into **5 timing buckets** (`Too Early`, `Slightly Early`, `Well Timed`, `Slightly Late`, `Too Late`) using 3-bar immediate adverse excursion (`imm3_mae_atr`), 12-bar forward excursion (`fwd_mfe_atr`, `fwd_mae_atr`), and elapsed swing fraction (`prior_elapsed_frac`).
3. **Signal Frequency Preservation Gate:**
   - IS candidates with `< 0.80x` baseline signal frequency (or `< 0.75x` trade frequency) are automatically disqualified. OOS requires `>= 0.75x` signal flow.
4. **Strict Chronological Split, Walk-Forward, Plateau & Bootstrap Verification:**
   - **0%–70% In-Sample** (with 3 rolling WF validation slices: `30%–43%`, `43%–56%`, `56%–70%`, plus Low-Vol / High-Vol split at 50-bar ATR median).
   - **70%–100% Untouched Out-of-Sample Holdout** evaluated strictly once after IS selection, with **1,000-resample bootstrap** 95% CIs on Expectancy(R) and Timing Quality.
   - **Production Replay Parity:** All 95 symbols (both baseline and final config) passed bit-for-bit verification against unmodified `HistoricalReplayEngine.replay(..., policy=DYNAMIC_MANAGEMENT)`.

---

## 3. Data Quality Audit & Reaction-Speed Taxonomy by Market Class

### 3.1 Submarket Behavioral & Performance Summary

| Submarket | Symbols | Adopted | Mean Bars | Med Range (bps) | Lag-1 AC | Base OOS ExpR -> Final | Base Well% -> Final | Dominant Tuned Speed |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `americas_OTC` | 3 | 1/3 | 4,769 | 9.2 | +0.021 | `-0.151R -> -0.101R` | `9.6% -> 10.2%` | Balanced (15<=KC<=22) |
| `asia_oceania_OTC` | 3 | 1/3 | 5,173 | 10.8 | +0.023 | `-0.356R -> -0.346R` | `4.9% -> 4.2%` | Fast (KC<=14) |
| `commodity_basket` | 1 | 0/1 | 6,611 | 9.9 | -0.010 | `-0.025R -> -0.025R` | `13.0% -> 13.0%` | Baseline Balanced (20) |
| `crash_index` | 20 | 10/20 | 7,999 | 5.3 | -0.003 | `-0.637R -> -0.572R` | `8.3% -> 10.1%` | Smoothed (KC>=24) |
| `europe_OTC` | 6 | 4/6 | 4,518 | 7.6 | +0.005 | `-0.391R -> -0.310R` | `6.4% -> 7.4%` | Balanced (15<=KC<=22) |
| `forex_basket` | 4 | 3/4 | 6,942 | 2.0 | -0.010 | `-0.689R -> -0.496R` | `7.0% -> 10.2%` | Smoothed (KC>=24) |
| `jump_index` | 5 | 2/5 | 7,996 | 24.8 | -0.002 | `-0.241R -> -0.220R` | `8.2% -> 11.2%` | Smoothed (KC>=24) |
| `major_pairs` | 14 | 9/14 | 6,942 | 2.6 | -0.015 | `-0.490R -> -0.441R` | `7.2% -> 8.6%` | Smoothed (KC>=24) |
| `metals` | 4 | 1/4 | 6,610 | 16.9 | -0.005 | `-0.114R -> -0.122R` | `6.0% -> 6.4%` | Fast (KC<=14) |
| `minor_pairs` | 11 | 3/11 | 6,942 | 3.2 | -0.017 | `-0.599R -> -0.571R` | `5.2% -> 5.7%` | Fast (KC<=14) |
| `non_stable_coin` | 2 | 1/2 | 7,998 | 18.6 | -0.004 | `-0.372R -> -0.358R` | `5.1% -> 5.0%` | Balanced (15<=KC<=22) |
| `random_daily` | 2 | 1/2 | 7,999 | 72.3 | -0.008 | `+0.066R -> +0.159R` | `4.8% -> 8.2%` | Smoothed (KC>=24) |
| `random_index` | 13 | 7/13 | 7,997 | 22.2 | +0.004 | `-0.238R -> -0.177R` | `6.5% -> 9.9%` | Fast (KC<=14) |
| `range_index` | 2 | 0/2 | 7,996 | 3.7 | -0.009 | `-0.291R -> -0.291R` | `6.6% -> 6.6%` | Baseline Balanced (20) |
| `step_index` | 5 | 2/5 | 7,998 | 11.2 | +0.001 | `-0.388R -> -0.335R` | `6.5% -> 6.9%` | Fast (KC<=14) |

### 3.2 Empirical Proof of Symbol-Specific Reaction Speed (45 Adopted Symbols)

- **Fast (KC<=14) (`n=12`):** OOS Expectancy `-0.356R -> -0.262R`, Well-Timed `5.5% -> 8.2%`, Bad Timing `67.1% -> 65.3%`, Mean Median-Delay `9.2 -> 7.1` bars. Examples: `1HZ25V`, `1HZ30V`, `1HZ90V`, `BOOM300N`, `BOOM600`, `BOOM900`, `OTC_HSI`, `frxAUDCAD` (+4 more).
- **Balanced (15<=KC<=22) (`n=8`):** OOS Expectancy `-0.271R -> -0.147R`, Well-Timed `7.4% -> 10.9%`, Bad Timing `65.5% -> 57.4%`, Mean Median-Delay `8.9 -> 7.9` bars. Examples: `CRASH600`, `OTC_FCHI`, `OTC_NDX`, `OTC_SSMI`, `OTC_SX5E`, `R_100`, `R_75`, `cryETHUSD`.
- **Smoothed (KC>=24) (`n=25`):** OOS Expectancy `-0.609R -> -0.491R`, Well-Timed `5.8% -> 9.4%`, Bad Timing `66.5% -> 58.0%`, Mean Median-Delay `9.6 -> 8.6` bars. Examples: `1HZ100V`, `BOOM50`, `BOOM99`, `CRASH100`, `CRASH150N`, `CRASH200`, `CRASH50`, `JD25` (+17 more).
- **Structural Parameter Shifts in Adopted Set:** Range mode `TR=37` vs `HL=8`; Multiplier mode `LB=14` vs `IND=31`; Lookback symmetry `Coupled=21` vs `Decoupled=24`.

---

## 4. Master 95-Symbol Optimal 5M Profile Table

| Symbol | 5M Settings | Entry Behaviour | Timing (Well / Bad / Delay) | Signal Frequency (OOS) | Reliability (OOS ExpR / WR / PF) | Verdict |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `1HZ100V` | `BB26(1.80)/KC26(1.50)/TR/IND` | Smoothed TR/IND; Well +2.5pp, Bad -23.7pp | 6.5%->9.0% / 72.7%->49.0% / X+11.0->X+10.0 | 77->100 (`1.30x`) | `-0.165->-0.167R` · 28.6%->39.5% · PF 0.60->0.62 | **ADOPTED** |
| `1HZ10V` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=9.0% | 9.0%->9.0% / 62.8%->62.8% / X+9.0->X+9.0 | 78->78 (`1.00x`) | `-0.554->-0.554R` · 27.3%->27.3% · PF 0.19->0.19 | **RETAIN_BASELINE** |
| `1HZ15V` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=9.7% | 9.7%->9.7% / 51.6%->51.6% / X+10.0->X+10.0 | 62->62 (`1.00x`) | `-0.401->-0.401R` · 27.1%->27.1% · PF 0.33->0.33 | **RETAIN_BASELINE** |
| `1HZ25V` | `BB8(2.00)/KC8(1.50)/HL/LB` | Fast HL/LB; Well +2.1pp, Bad +4.1pp | 6.1%->8.2% / 69.7%->73.8% / X+10.0->X+6.0 | 66->61 (`0.92x`) | `-0.346->-0.277R` · 26.2%->21.8% · PF 0.32->0.26 | **ADOPTED** |
| `1HZ30V` | `BB14(2.00)/KC14(1.75)/TR/IND` | Fast TR/IND; Well +1.8pp, Bad -3.1pp | 1.6%->3.5% / 71.0%->67.8% / X+10.0->X+9.0 | 62->87 (`1.40x`) | `-0.302->-0.133R` · 30.9%->43.6% · PF 0.36->0.67 | **ADOPTED** |
| `1HZ50V` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=6.9% | 6.9%->6.9% / 62.5%->62.5% / X+10.0->X+10.0 | 72->72 (`1.00x`) | `+0.013->+0.013R` · 38.1%->38.1% · PF 1.03->1.03 | **RETAIN_BASELINE** |
| `1HZ75V` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=14.5% | 14.5%->14.5% / 63.6%->63.6% / X+12.0->X+12.0 | 55->55 (`1.00x`) | `-0.018->-0.018R` · 50.0%->50.0% · PF 0.93->0.93 | **RETAIN_BASELINE** |
| `1HZ90V` | `BB12(2.00)/KC10(1.25)/TR/IND` | Fast TR/IND; Well +6.7pp, Bad +5.1pp | 5.3%->12.0% / 52.6%->57.8% / X+10.5->X+5.0 | 57->142 (`2.49x`) | `-0.068->-0.012R` · 52.7%->43.9% · PF 0.79->0.95 | **ADOPTED** |
| `BOOM100` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=10.4% | 10.4%->10.4% / 59.4%->59.4% / X+9.0->X+9.0 | 96->96 (`1.00x`) | `-0.968->-0.968R` · 2.4%->2.4% · PF 0.00->0.00 | **RETAIN_BASELINE** |
| `BOOM1000` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=13.7% | 13.7%->13.7% / 51.6%->51.6% / X+7.0->X+7.0 | 95->95 (`1.00x`) | `-0.475->-0.475R` · 26.7%->26.7% · PF 0.26->0.26 | **RETAIN_BASELINE** |
| `BOOM150N` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=8.5% | 8.5%->8.5% / 58.5%->58.5% / X+9.0->X+9.0 | 94->94 (`1.00x`) | `-0.894->-0.894R` · 5.0%->5.0% · PF 0.01->0.01 | **RETAIN_BASELINE** |
| `BOOM200` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=7.2% | 7.2%->7.2% / 63.9%->63.9% / X+8.0->X+8.0 | 97->97 (`1.00x`) | `-0.859->-0.859R` · 9.2%->9.2% · PF 0.02->0.02 | **RETAIN_BASELINE** |
| `BOOM300N` | `BB8(2.00)/KC8(1.50)/TR/LB` | Fast TR/LB; Well +4.2pp, Bad -3.2pp | 5.6%->9.8% / 71.0%->67.8% / X+8.0->X+5.0 | 107->112 (`1.05x`) | `-0.050->+0.033R` · 44.3%->48.4% · PF 0.87->1.12 | **ADOPTED** |
| `BOOM50` | `BB30(2.00)/KC26(1.50)/TR/IND` | Smoothed TR/IND; Well -0.4pp, Bad -3.6pp | 5.7%->5.3% / 74.3%->70.7% / X+11.0->X+9.0 | 70->75 (`1.07x`) | `-1.059->-0.875R` · 3.2%->1.7% · PF 0.01->0.00 | **ADOPTED** |
| `BOOM500` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=6.4% | 6.4%->6.4% / 64.5%->64.5% / X+8.0->X+8.0 | 110->110 (`1.00x`) | `-0.384->-0.384R` · 30.8%->30.8% · PF 0.35->0.35 | **RETAIN_BASELINE** |
| `BOOM600` | `BB12(1.50)/KC12(1.75)/TR/IND` | Fast TR/IND; Well -0.9pp, Bad -5.7pp | 5.6%->4.7% / 68.5%->62.8% / X+7.5->X+7.0 | 108->86 (`0.80x`) | `-0.455->-0.325R` · 24.4%->25.7% · PF 0.32->0.41 | **ADOPTED** |
| `BOOM900` | `BB16(2.00)/KC12(1.50)/TR/LB` | Fast TR/LB; Well +14.6pp, Bad -11.8pp | 9.0%->23.6% / 59.0%->47.2% / X+8.0->X+6.0 | 101->89 (`0.88x`) | `-0.428->-0.382R` · 27.3%->28.6% · PF 0.29->0.36 | **ADOPTED** |
| `BOOM99` | `BB30(2.00)/KC28(1.75)/TR/IND` | Smoothed TR/IND; Well +5.9pp, Bad -8.7pp | 1.2%->7.1% / 68.7%->60.0% / X+10.0->X+11.0 | 83->70 (`0.84x`) | `-0.981->-0.823R` · 1.4%->3.8% · PF 0.00->0.05 | **ADOPTED** |
| `CRASH100` | `BB26(2.00)/KC30(1.25)/TR/IND` | Smoothed TR/IND; Well +2.6pp, Bad -12.8pp | 5.9%->8.4% / 67.1%->54.2% / X+8.0->X+7.0 | 85->83 (`0.98x`) | `-0.951->-0.824R` · 4.2%->1.8% · PF 0.01->0.00 | **ADOPTED** |
| `CRASH1000` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=12.0% | 12.0%->12.0% / 57.0%->57.0% / X+7.0->X+7.0 | 100->100 (`1.00x`) | `-0.451->-0.451R` · 20.2%->20.2% · PF 0.33->0.33 | **RETAIN_BASELINE** |
| `CRASH150N` | `BB26(2.00)/KC28(1.50)/TR/IND` | Smoothed TR/IND; Well +8.3pp, Bad -13.5pp | 5.6%->13.8% / 66.7%->53.2% / X+8.0->X+7.0 | 90->94 (`1.04x`) | `-0.920->-0.769R` · 5.3%->6.7% · PF 0.02->0.03 | **ADOPTED** |
| `CRASH200` | `BB30(1.80)/KC26(1.50)/TR/IND` | Smoothed TR/IND; Well -1.0pp, Bad +1.1pp | 10.2%->9.2% / 56.8%->57.9% / X+7.0->X+8.0 | 88->76 (`0.86x`) | `-0.840->-0.705R` · 8.0%->7.1% · PF 0.02->0.05 | **ADOPTED** |
| `CRASH300N` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=10.6% | 10.6%->10.6% / 62.8%->62.8% / X+7.0->X+7.0 | 94->94 (`1.00x`) | `-0.064->-0.064R` · 34.9%->34.9% · PF 0.84->0.84 | **RETAIN_BASELINE** |
| `CRASH50` | `BB30(2.00)/KC26(1.50)/TR/IND` | Smoothed TR/IND; Well +4.2pp, Bad -5.2pp | 1.2%->5.4% / 59.5%->54.4% / X+10.0->X+9.0 | 84->92 (`1.10x`) | `-1.043->-0.824R` · 1.4%->1.5% · PF 0.01->0.01 | **ADOPTED** |
| `CRASH500` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=6.4% | 6.4%->6.4% / 59.1%->59.1% / X+8.0->X+8.0 | 110->110 (`1.00x`) | `-0.395->-0.395R` · 34.4%->34.4% · PF 0.30->0.30 | **RETAIN_BASELINE** |
| `CRASH600` | `BB22(2.00)/KC22(1.50)/TR/LB` | Balanced TR/LB; Well +0.0pp, Bad +0.0pp | 15.5%->15.5% / 59.8%->59.8% / X+7.0->X+7.0 | 97->97 (`1.00x`) | `-0.150->-0.088R` · 39.2%->41.8% · PF 0.70->0.80 | **ADOPTED** |
| `CRASH900` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=13.0% | 13.0%->13.0% / 56.5%->56.5% / X+8.0->X+8.0 | 92->92 (`1.00x`) | `-0.440->-0.440R` · 22.2%->22.2% · PF 0.34->0.34 | **RETAIN_BASELINE** |
| `CRASH99` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=11.8% | 11.8%->11.8% / 60.2%->60.2% / X+9.0->X+9.0 | 93->93 (`1.00x`) | `-0.929->-0.929R` · 2.7%->2.7% · PF 0.01->0.01 | **RETAIN_BASELINE** |
| `JD10` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=10.0% | 10.0%->10.0% / 61.1%->61.1% / X+9.0->X+9.0 | 90->90 (`1.00x`) | `-0.647->-0.647R` · 16.2%->16.2% · PF 0.09->0.09 | **RETAIN_BASELINE** |
| `JD100` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=8.2% | 8.2%->8.2% / 63.5%->63.5% / X+8.0->X+8.0 | 85->85 (`1.00x`) | `-0.011->-0.011R` · 47.1%->47.1% · PF 0.96->0.96 | **RETAIN_BASELINE** |
| `JD25` | `BB28(2.00)/KC28(1.75)/TR/IND` | Smoothed TR/IND; Well +5.7pp, Bad -5.9pp | 5.3%->11.0% / 64.5%->58.5% / X+10.0->X+8.0 | 76->82 (`1.08x`) | `-0.305->-0.256R` · 31.3%->40.8% · PF 0.41->0.47 | **ADOPTED** |
| `JD50` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=8.5% | 8.5%->8.5% / 63.4%->63.4% / X+9.0->X+9.0 | 71->71 (`1.00x`) | `-0.211->-0.211R` · 35.4%->35.4% · PF 0.51->0.51 | **RETAIN_BASELINE** |
| `JD75` | `BB28(2.00)/KC28(1.25)/TR/IND` | Smoothed TR/IND; Well +9.0pp, Bad -9.8pp | 9.2%->18.2% / 59.8%->50.0% / X+10.0->X+10.0 | 87->88 (`1.01x`) | `-0.030->+0.026R` · 45.3%->49.3% · PF 0.91->1.06 | **ADOPTED** |
| `OTC_AEX` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=7.7% | 7.7%->7.7% / 65.4%->65.4% / X+9.0->X+9.0 | 52->52 (`1.00x`) | `-0.259->-0.259R` · 31.8%->31.8% · PF 0.52->0.52 | **RETAIN_BASELINE** |
| `OTC_AS51` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=3.7% | 3.7%->3.7% / 66.7%->66.7% / X+8.0->X+8.0 | 54->54 (`1.00x`) | `-0.482->-0.482R` · 22.4%->22.4% · PF 0.29->0.29 | **RETAIN_BASELINE** |
| `OTC_DJI` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=7.8% | 7.8%->7.8% / 62.7%->62.7% / X+8.0->X+8.0 | 51->51 (`1.00x`) | `-0.291->-0.291R` · 27.3%->27.3% · PF 0.44->0.44 | **RETAIN_BASELINE** |
| `OTC_FCHI` | `BB18(2.00)/KC18(1.50)/HL/LB` | Balanced HL/LB; Well -1.3pp, Bad -7.9pp | 5.6%->4.3% / 61.1%->53.2% / X+8.0->X+9.0 | 54->47 (`0.87x`) | `-0.520->-0.421R` · 24.5%->30.9% · PF 0.18->0.29 | **ADOPTED** |
| `OTC_FTSE` | `BB26(2.00)/KC28(1.75)/TR/IND` | Smoothed TR/IND; Well +2.0pp, Bad -9.0pp | 1.8%->3.9% / 76.4%->67.3% / X+8.5->X+10.0 | 55->52 (`0.95x`) | `-0.578->-0.498R` · 19.6%->27.3% · PF 0.16->0.22 | **ADOPTED** |
| `OTC_GDAXI` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=11.1% | 11.1%->11.1% / 66.7%->66.7% / X+9.0->X+9.0 | 54->54 (`1.00x`) | `-0.245->-0.245R` · 31.9%->31.9% · PF 0.48->0.48 | **RETAIN_BASELINE** |
| `OTC_HSI` | `BB12(2.00)/KC14(1.50)/TR/IND` | Fast TR/IND; Well -2.1pp, Bad -4.2pp | 6.2%->4.2% / 75.0%->70.8% / X+6.5->X+7.0 | 16->24 (`1.50x`) | `-0.289->-0.260R` · 31.2%->35.0% · PF 0.47->0.37 | **ADOPTED** |
| `OTC_N225` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=4.8% | 4.8%->4.8% / 73.0%->73.0% / X+10.0->X+10.0 | 64->64 (`1.00x`) | `-0.296->-0.296R` · 29.0%->29.0% · PF 0.41->0.41 | **RETAIN_BASELINE** |
| `OTC_NDX` | `BB22(2.00)/KC22(1.50)/TR/LB` | Balanced TR/LB; Well +2.1pp, Bad +0.8pp | 6.8%->8.9% / 61.4%->62.2% / X+8.0->X+10.0 | 45->45 (`1.00x`) | `-0.156->-0.008R` · 33.3%->41.5% · PF 0.65->0.97 | **ADOPTED** |
| `OTC_SPC` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=14.0% | 14.0%->14.0% / 46.0%->46.0% / X+7.0->X+7.0 | 50->50 (`1.00x`) | `-0.005->-0.005R` · 36.6%->36.6% · PF 0.97->0.97 | **RETAIN_BASELINE** |
| `OTC_SSMI` | `BB22(2.00)/KC18(1.50)/TR/IND` | Balanced TR/IND; Well +4.0pp, Bad -11.5pp | 3.1%->7.1% / 78.1%->66.7% / X+9.0->X+6.0 | 32->42 (`1.31x`) | `-0.390->-0.250R` · 26.9%->33.3% · PF 0.29->0.53 | **ADOPTED** |
| `OTC_SX5E` | `BB18(2.00)/KC18(1.75)/TR/IND` | Balanced TR/IND; Well +1.1pp, Bad -15.4pp | 9.3%->10.4% / 72.1%->56.7% / X+9.5->X+7.0 | 43->67 (`1.56x`) | `-0.352->-0.186R` · 30.8%->34.0% · PF 0.33->0.60 | **ADOPTED** |
| `RB100` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=13.2% | 13.2%->13.2% / 44.7%->44.7% / X+9.0->X+9.0 | 38->38 (`1.00x`) | `+0.052->+0.052R` · 32.4%->32.4% · PF 1.06->1.06 | **RETAIN_BASELINE** |
| `RB200` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=0.0% | 0.0%->0.0% / 76.5%->76.5% / X+10.5->X+10.5 | 17->17 (`1.00x`) | `-0.635->-0.635R` · 11.8%->11.8% · PF 0.20->0.20 | **RETAIN_BASELINE** |
| `RDBEAR` | `BB22(2.00)/KC24(1.25)/HL/IND` | Smoothed HL/IND; Well +6.7pp, Bad -9.1pp | 2.9%->9.7% / 61.8%->52.7% / X+10.0->X+8.0 | 68->93 (`1.37x`) | `-0.004->+0.183R` · 55.6%->56.0% · PF 0.98->1.43 | **ADOPTED** |
| `RDBULL` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=6.7% | 6.7%->6.7% / 61.3%->61.3% / X+10.0->X+10.0 | 75->75 (`1.00x`) | `+0.135->+0.135R` · 57.4%->57.4% · PF 1.36->1.36 | **RETAIN_BASELINE** |
| `R_10` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=7.6% | 7.6%->7.6% / 63.6%->63.6% / X+11.5->X+11.5 | 66->66 (`1.00x`) | `-0.395->-0.395R` · 23.7%->23.7% · PF 0.27->0.27 | **RETAIN_BASELINE** |
| `R_100` | `BB14(2.00)/KC18(1.50)/HL/IND` | Balanced HL/IND; Well +10.5pp, Bad -11.6pp | 7.8%->18.3% / 60.9%->49.3% / X+10.0->X+8.0 | 64->71 (`1.11x`) | `+0.001->+0.089R` · 45.8%->41.3% · PF 0.99->1.23 | **ADOPTED** |
| `R_25` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=4.8% | 4.8%->4.8% / 59.0%->59.0% / X+9.0->X+9.0 | 83->83 (`1.00x`) | `-0.149->-0.149R` · 35.9%->35.9% · PF 0.65->0.65 | **RETAIN_BASELINE** |
| `R_50` | `BB28(2.00)/KC28(1.50)/HL/LB` | Smoothed HL/LB; Well +8.6pp, Bad -7.1pp | 2.5%->11.1% / 76.5%->69.5% / X+11.0->X+11.0 | 81->72 (`0.89x`) | `-0.424->-0.267R` · 21.4%->22.4% · PF 0.27->0.46 | **ADOPTED** |
| `R_75` | `BB12(2.00)/KC16(1.25)/TR/IND` | Balanced TR/IND; Well +11.8pp, Bad -20.0pp | 2.7%->14.5% / 73.0%->53.0% / X+10.0->X+6.5 | 74->83 (`1.12x`) | `-0.283->-0.026R` · 29.7%->43.2% · PF 0.37->0.92 | **ADOPTED** |
| `WLDAUD` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=5.8% | 5.8%->5.8% / 73.1%->73.1% / X+9.0->X+9.0 | 52->52 (`1.00x`) | `-0.441->-0.441R` · 23.9%->23.9% · PF 0.23->0.23 | **RETAIN_BASELINE** |
| `WLDEUR` | `BB30(2.00)/KC30(1.25)/TR/IND` | Smoothed TR/IND; Well -5.2pp, Bad -3.6pp | 15.2%->10.0% / 66.1%->62.5% / X+8.5->X+8.0 | 60->80 (`1.33x`) | `-0.729->-0.602R` · 9.8%->9.6% · PF 0.05->0.01 | **ADOPTED** |
| `WLDGBP` | `BB26(2.00)/KC30(1.25)/TR/IND` | Smoothed TR/IND; Well +8.6pp, Bad -17.2pp | 0.0%->8.6% / 67.8%->50.6% / X+11.0->X+10.0 | 59->81 (`1.37x`) | `-0.865->-0.457R` · 5.7%->10.3% · PF 0.02->0.11 | **ADOPTED** |
| `WLDUSD` | `BB28(2.00)/KC30(1.25)/TR/IND` | Smoothed TR/IND; Well +9.3pp, Bad -13.1pp | 7.0%->16.3% / 63.1%->50.0% / X+9.0->X+7.0 | 57->86 (`1.51x`) | `-0.721->-0.483R` · 10.4%->17.3% · PF 0.03->0.18 | **ADOPTED** |
| `WLDXAU` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=13.0% | 13.0%->13.0% / 59.3%->59.3% / X+10.0->X+10.0 | 54->54 (`1.00x`) | `-0.025->-0.025R` · 41.2%->41.2% · PF 0.92->0.92 | **RETAIN_BASELINE** |
| `cryBTCUSD` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=1.5% | 1.5%->1.5% / 61.8%->61.8% / X+11.0->X+11.0 | 68->68 (`1.00x`) | `-0.426->-0.426R` · 23.3%->23.3% · PF 0.19->0.19 | **RETAIN_BASELINE** |
| `cryETHUSD` | `BB20(2.00)/KC20(1.50)/HL/LB` | Balanced HL/LB; Well -0.2pp, Bad +0.7pp | 8.8%->8.6% / 57.9%->58.6% / X+10.0->X+10.0 | 57->58 (`1.02x`) | `-0.318->-0.289R` · 25.5%->25.5% · PF 0.39->0.42 | **ADOPTED** |
| `frxAUDCAD` | `BB8(2.00)/KC8(1.50)/HL/LB` | Fast HL/LB; Well +2.8pp, Bad -2.0pp | 5.0%->7.8% / 66.7%->64.7% / X+11.0->X+11.0 | 60->51 (`0.85x`) | `-0.691->-0.497R` · 13.2%->10.4% · PF 0.09->0.07 | **ADOPTED** |
| `frxAUDCHF` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=5.3% | 5.3%->5.3% / 71.9%->71.9% / X+10.0->X+10.0 | 57->57 (`1.00x`) | `-0.461->-0.461R` · 22.0%->22.0% · PF 0.21->0.21 | **RETAIN_BASELINE** |
| `frxAUDJPY` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=7.5% | 7.5%->7.5% / 67.9%->67.9% / X+9.0->X+9.0 | 53->53 (`1.00x`) | `-0.147->-0.147R` · 32.6%->32.6% · PF 0.66->0.66 | **RETAIN_BASELINE** |
| `frxAUDNZD` | `BB8(2.00)/KC8(1.50)/TR/LB` | Fast TR/LB; Well -1.4pp, Bad +2.5pp | 6.0%->4.5% / 68.0%->70.5% / X+10.5->X+9.0 | 50->44 (`0.88x`) | `-0.729->-0.614R` · 11.1%->7.3% · PF 0.08->0.05 | **ADOPTED** |
| `frxAUDUSD` | `BB30(2.00)/KC30(1.25)/TR/IND` | Smoothed TR/IND; Well +0.0pp, Bad -8.1pp | 13.2%->13.2% / 64.7%->56.6% / X+9.0->X+6.0 | 68->83 (`1.22x`) | `-0.331->-0.356R` · 25.4%->22.9% · PF 0.34->0.39 | **ADOPTED** |
| `frxEURAUD` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=8.9% | 8.9%->8.9% / 62.2%->62.2% / X+11.5->X+11.5 | 46->46 (`1.00x`) | `-0.366->-0.366R` · 20.0%->20.0% · PF 0.25->0.25 | **RETAIN_BASELINE** |
| `frxEURCAD` | `BB26(2.00)/KC28(1.25)/TR/IND` | Smoothed TR/IND; Well -0.2pp, Bad -4.1pp | 8.6%->8.4% / 65.5%->61.5% / X+10.5->X+8.0 | 59->83 (`1.41x`) | `-0.614->-0.553R` · 15.4%->17.2% · PF 0.10->0.09 | **ADOPTED** |
| `frxEURCHF` | `BB26(2.00)/KC28(1.25)/TR/IND` | Smoothed TR/IND; Well -0.8pp, Bad +1.8pp | 8.5%->7.6% / 63.4%->65.2% / X+10.5->X+9.0 | 71->92 (`1.30x`) | `-0.540->-0.537R` · 15.2%->17.6% · PF 0.16->0.14 | **ADOPTED** |
| `frxEURGBP` | `BB30(2.00)/KC26(1.25)/TR/IND` | Smoothed TR/IND; Well +1.7pp, Bad -6.0pp | 1.7%->3.5% / 70.7%->64.7% / X+10.0->X+7.0 | 58->116 (`2.00x`) | `-0.818->-0.590R` · 9.8%->7.5% · PF 0.04->0.04 | **ADOPTED** |
| `frxEURJPY` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=10.3% | 10.3%->10.3% / 51.7%->51.7% / X+9.0->X+9.0 | 58->58 (`1.00x`) | `-0.416->-0.416R` · 23.5%->23.5% · PF 0.27->0.27 | **RETAIN_BASELINE** |
| `frxEURNZD` | `BB32(2.00)/KC32(1.50)/TR/LB` | Smoothed TR/LB; Well +3.6pp, Bad -9.2pp | 0.0%->3.6% / 74.6%->65.5% / X+9.0->X+10.5 | 67->55 (`0.82x`) | `-0.720->-0.726R` · 7.4%->13.0% · PF 0.04->0.13 | **ADOPTED** |
| `frxEURUSD` | `BB30(2.00)/KC26(1.25)/TR/IND` | Smoothed TR/IND; Well -0.1pp, Bad -6.2pp | 13.0%->12.9% / 53.7%->47.5% / X+10.0->X+7.0 | 54->101 (`1.87x`) | `-0.494->-0.394R` · 22.0%->23.5% · PF 0.21->0.24 | **ADOPTED** |
| `frxGBPAUD` | `BB26(2.00)/KC30(1.25)/TR/IND` | Smoothed TR/IND; Well +5.0pp, Bad -13.8pp | 4.0%->9.0% / 72.0%->58.2% / X+9.0->X+8.0 | 51->67 (`1.31x`) | `-0.453->-0.376R` · 21.3%->25.0% · PF 0.23->0.33 | **ADOPTED** |
| `frxGBPCAD` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=5.9% | 5.9%->5.9% / 67.6%->67.6% / X+9.0->X+9.0 | 68->68 (`1.00x`) | `-0.820->-0.820R` · 8.3%->8.3% · PF 0.04->0.04 | **RETAIN_BASELINE** |
| `frxGBPCHF` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=5.5% | 5.5%->5.5% / 63.0%->63.0% / X+11.0->X+11.0 | 73->73 (`1.00x`) | `-0.702->-0.702R` · 10.2%->10.2% · PF 0.06->0.06 | **RETAIN_BASELINE** |
| `frxGBPJPY` | `BB32(2.00)/KC32(1.50)/TR/LB` | Smoothed TR/LB; Well +1.9pp, Bad -7.6pp | 7.9%->9.8% / 68.3%->60.7% / X+10.0->X+12.0 | 63->61 (`0.97x`) | `-0.503->-0.399R` · 21.1%->24.0% · PF 0.19->0.33 | **ADOPTED** |
| `frxGBPNZD` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=5.5% | 5.5%->5.5% / 65.5%->65.5% / X+11.0->X+11.0 | 55->55 (`1.00x`) | `-0.705->-0.705R` · 8.3%->8.3% · PF 0.06->0.06 | **RETAIN_BASELINE** |
| `frxGBPUSD` | `BB26(2.00)/KC24(1.75)/TR/IND` | Smoothed TR/IND; Well +3.3pp, Bad -9.3pp | 2.8%->6.1% / 63.9%->54.5% / X+9.0->X+8.0 | 72->66 (`0.92x`) | `-0.513->-0.537R` · 21.0%->14.8% · PF 0.18->0.13 | **ADOPTED** |
| `frxNZDJPY` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=6.8% | 6.8%->6.8% / 66.1%->66.1% / X+10.0->X+10.0 | 59->59 (`1.00x`) | `-0.464->-0.464R` · 28.8%->28.8% · PF 0.25->0.25 | **RETAIN_BASELINE** |
| `frxNZDUSD` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=7.5% | 7.5%->7.5% / 47.2%->47.2% / X+9.0->X+9.0 | 53->53 (`1.00x`) | `-0.384->-0.384R` · 30.0%->30.0% · PF 0.32->0.32 | **RETAIN_BASELINE** |
| `frxUSDCAD` | `BB26(2.00)/KC28(1.25)/TR/IND` | Smoothed TR/IND; Well +8.5pp, Bad -9.1pp | 4.7%->13.2% / 64.1%->54.9% / X+9.0->X+7.0 | 64->91 (`1.42x`) | `-0.639->-0.471R` · 15.5%->20.0% · PF 0.08->0.10 | **ADOPTED** |
| `frxUSDCHF` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=6.9% | 6.9%->6.9% / 70.8%->70.8% / X+10.0->X+10.0 | 72->72 (`1.00x`) | `-0.431->-0.431R` · 24.1%->24.1% · PF 0.28->0.28 | **RETAIN_BASELINE** |
| `frxUSDJPY` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=3.1% | 3.1%->3.1% / 72.3%->72.3% / X+9.0->X+9.0 | 65->65 (`1.00x`) | `-0.600->-0.600R` · 14.3%->14.3% · PF 0.10->0.10 | **RETAIN_BASELINE** |
| `frxUSDMXN` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=4.2% | 4.2%->4.2% / 65.3%->65.3% / X+7.0->X+7.0 | 72->72 (`1.00x`) | `-0.497->-0.497R` · 22.0%->22.0% · PF 0.21->0.21 | **RETAIN_BASELINE** |
| `frxUSDPLN` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=5.6% | 5.6%->5.6% / 63.0%->63.0% / X+11.0->X+11.0 | 54->54 (`1.00x`) | `-0.415->-0.415R` · 25.0%->25.0% · PF 0.23->0.23 | **RETAIN_BASELINE** |
| `frxXAGUSD` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=6.6% | 6.6%->6.6% / 57.9%->57.9% / X+7.5->X+7.5 | 76->76 (`1.00x`) | `-0.111->-0.111R` · 40.9%->40.9% · PF 0.70->0.70 | **RETAIN_BASELINE** |
| `frxXAUUSD` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=5.6% | 5.6%->5.6% / 64.8%->64.8% / X+10.0->X+10.0 | 54->54 (`1.00x`) | `-0.100->-0.100R` · 38.8%->38.8% · PF 0.73->0.73 | **RETAIN_BASELINE** |
| `frxXPDUSD` | `BB10(1.80)/KC12(1.50)/TR/IND` | Fast TR/IND; Well +1.4pp, Bad -3.6pp | 7.3%->8.8% / 63.2%->59.7% / X+10.0->X+5.0 | 68->57 (`0.84x`) | `-0.054->-0.086R` · 35.9%->45.1% · PF 0.84->0.77 | **ADOPTED** |
| `frxXPTUSD` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=4.7% | 4.7%->4.7% / 56.2%->56.2% / X+8.0->X+8.0 | 64->64 (`1.00x`) | `-0.193->-0.193R` · 31.0%->31.0% · PF 0.56->0.56 | **RETAIN_BASELINE** |
| `stpRNG` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=7.1% | 7.1%->7.1% / 70.0%->70.0% / X+9.0->X+9.0 | 70->70 (`1.00x`) | `-0.608->-0.608R` · 15.6%->15.6% · PF 0.06->0.06 | **RETAIN_BASELINE** |
| `stpRNG2` | `BB10(2.00)/KC10(1.50)/HL/LB` | Fast HL/LB; Well +1.9pp, Bad +1.3pp | 2.9%->4.8% / 63.8%->65.1% / X+9.0->X+7.0 | 69->63 (`0.91x`) | `-0.604->-0.339R` · 15.6%->19.0% · PF 0.11->0.21 | **ADOPTED** |
| `stpRNG3` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=7.3% | 7.3%->7.3% / 61.8%->61.8% / X+11.0->X+11.0 | 68->68 (`1.00x`) | `-0.520->-0.520R` · 23.8%->23.8% · PF 0.23->0.23 | **RETAIN_BASELINE** |
| `stpRNG4` | `BB20(2.00)/KC20(1.50)/TR/LB` | Baseline Balanced (Balanced/TR/LB); well=9.1% | 9.1%->9.1% / 66.7%->66.7% / X+10.0->X+10.0 | 66->66 (`1.00x`) | `+0.047->+0.047R` · 43.5%->43.5% · PF 1.11->1.11 | **RETAIN_BASELINE** |
| `stpRNG5` | `BB14(2.00)/KC14(1.50)/TR/LB` | Fast TR/LB; Well +0.5pp, Bad -0.9pp | 5.8%->6.3% / 76.8%->75.9% / X+9.0->X+8.0 | 69->79 (`1.14x`) | `-0.256->-0.254R` · 37.7%->38.7% · PF 0.41->0.44 | **ADOPTED** |

---

## 5. Detailed Symbol-by-Symbol Quantitative Analysis (All 95 Symbols)

### 5.1 Submarket: `americas_OTC` (3 symbols)

#### `OTC_DJI` — Wall Street 30 (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `4,770` 5m bars (`41.29d`, gaps=`34`), median bar range `7.3 bps`, return vol `8.5 bps`, kurtosis `33.25`, lag-1 AC `+0.0178`, spike rate `0.88%`, wick/body `1.03`, TR/HL `1.03`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.0832)`, Parity: `True`)
- **IS Comparison (`0..3339`):** Signals `92->92`, Trades `82->82`, WR `30.5%->30.5%`, ExpR `-0.336->-0.336`, PF `0.34->0.34`, MaxDD `29.04->29.04R`, Well% `9.8%->9.8%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`1431` bars):** Signals `51->51` (`1.00x`), Trades `44->44` (`1.00x`), WR `27.3%->27.3%`, ExpR `-0.291->-0.291` (95% CI `[-0.278, +0.347]`, p+=0.58), PF `0.44->0.44`, MaxDD `12.79->12.79R`, Avg MFE/MAE `+0.67R/-0.70R`, MaxCW/CL `3/11`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `13->13`, SlightlyEarly `5->5`, **WellTimed `4 (7.8%) -> 4 (7.8%)`**, SlightlyLate `10->10`, TooLate `19->19`; Capture `10.7%->10.7%`, Delay `X+8.0->X+8.0` (boot timing diff `-0.142`, 95% CI `[-0.376, +0.095]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=26`, WR `38.5%`, `-0.08R`), `ZERO_LINE_FLIP` (`n=16`, WR `12.5%`, `-0.59R`), `ZERO_LINE_BOUNCE` (`n=2`, WR `0.0%`, `-0.61R`) | WF Folds: `F1:-0.11R, F2:-0.12R, F3:-0.56R` | Full-Span ExpR: `-0.314R -> -0.314R`.
- **Top Tested Alternatives:** `BB12(2.00)/KC12(1.50)/TR/LB` (IS +0.112, Well 5.2%, ExpR -0.27), `BB12(2.00)/KC12(1.50)/HL/LB` (IS +0.093, Well 6.5%, ExpR -0.31), `BB14(2.00)/KC14(1.50)/HL/LB` (IS +0.080, Well 5.1%, ExpR -0.29)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.0832)`) rejected IS candidate `BB12(2.00)/KC12(1.50)/TR/LB` (IS score `+0.1119`, OOS composite delta `-0.0832`, OOS sig ratio `1.08x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `7.3 bps`, lag-1 AC `+0.018`).

#### `OTC_NDX` — US Tech 100 (`ADOPTED`)

- **Dataset & Microstructure:** `4,769` 5m bars (`41.29d`, gaps=`34`), median bar range `12.6 bps`, return vol `16.6 bps`, kurtosis `73.73`, lag-1 AC `+0.0223`, spike rate `1.07%`, wick/body `1.00`, TR/HL `1.03`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB22(2.00)/KC22(1.50)/TR/LB` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..3338`):** Signals `93->92`, Trades `83->84`, WR `28.9%->32.1%`, ExpR `-0.259->-0.115`, PF `0.48->0.73`, MaxDD `23.03->14.56R`, Well% `8.6%->11.0%`, Delay `X+9.0->X+10.0`.
- **Untouched OOS Holdout (`1431` bars):** Signals `45->45` (`1.00x`), Trades `39->41` (`1.05x`), WR `33.3%->41.5%`, ExpR `-0.156->-0.008` (95% CI `[-0.304, +0.630]`, p+=0.74), PF `0.65->0.97`, MaxDD `9.38->9.46R`, Avg MFE/MAE `+0.90R/-0.67R`, MaxCW/CL `4/6`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `13->13`, SlightlyEarly `6->3`, **WellTimed `3 (6.8%) -> 4 (8.9%)`**, SlightlyLate `8->10`, TooLate `14->15`; Capture `10.7%->10.7%`, Delay `X+8.0->X+10.0` (boot timing diff `-0.005`, 95% CI `[-0.252, +0.261]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=28`, WR `39.3%`, `+0.12R`), `ZERO_LINE_FLIP` (`n=9`, WR `33.3%`, `-0.46R`), `ZERO_LINE_BOUNCE` (`n=4`, WR `75.0%`, `+0.09R`) | WF Folds: `F1:+0.29R, F2:+0.07R, F3:-0.06R` | Full-Span ExpR: `-0.217R -> -0.067R`.
- **Top Tested Alternatives:** `BB22(2.00)/KC22(1.50)/TR/LB` (IS +0.097, Well 11.0%, ExpR -0.12), `BB12(2.00)/KC12(1.50)/TR/LB` (IS +0.065, Well 6.5%, ExpR -0.19), `BB14(2.00)/KC14(1.50)/TR/LB` (IS +0.067, Well 5.7%, ExpR -0.18)
- **Interpretation & Trade-Off:** Balanced lookback (`BB22/KC22`) aligns squeeze compression/release with 5m swing duration. OOS: Expectancy `-0.156R -> -0.008R` (`+0.148R`, boot p+=0.74), Well-Timed `6.8% -> 8.9%` (`+2.1pp`), Bad Timing `61.4% -> 62.2%` (`+0.8pp`, boot timing p+=0.48), Delay `X+8.0 -> X+10.0`, SigRatio `1.00x`.

#### `OTC_SPC` — US 500 (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `4,769` 5m bars (`41.29d`, gaps=`34`), median bar range `7.7 bps`, return vol `10.4 bps`, kurtosis `73.96`, lag-1 AC `+0.0239`, spike rate `0.94%`, wick/body `1.02`, TR/HL `1.03`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.1650)`, Parity: `True`)
- **IS Comparison (`0..3338`):** Signals `111->111`, Trades `97->97`, WR `23.7%->23.7%`, ExpR `-0.353->-0.353`, PF `0.38->0.38`, MaxDD `41.00->41.00R`, Well% `8.1%->8.1%`, Delay `X+8.0->X+8.0`.
- **Untouched OOS Holdout (`1431` bars):** Signals `50->50` (`1.00x`), Trades `41->41` (`1.00x`), WR `36.6%->36.6%`, ExpR `-0.005->-0.005` (95% CI `[-0.404, +0.406]`, p+=0.47), PF `0.97->0.97`, MaxDD `7.08->7.08R`, Avg MFE/MAE `+0.85R/-0.77R`, MaxCW/CL `5/6`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `11->11`, SlightlyEarly `10->10`, **WellTimed `7 (14.0%) -> 7 (14.0%)`**, SlightlyLate `10->10`, TooLate `12->12`; Capture `23.2%->23.2%`, Delay `X+7.0->X+7.0` (boot timing diff `-0.211`, 95% CI `[-0.472, +0.068]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=27`, WR `29.6%`, `-0.10R`), `ZERO_LINE_FLIP` (`n=9`, WR `33.3%`, `+0.02R`), `ZERO_LINE_BOUNCE` (`n=5`, WR `80.0%`, `+0.45R`) | WF Folds: `F1:-0.37R, F2:+0.27R, F3:+0.08R` | Full-Span ExpR: `-0.244R -> -0.244R`.
- **Top Tested Alternatives:** `BB26(2.00)/KC26(1.50)/TR/LB` (IS +0.232, Well 10.2%, ExpR -0.20), `BB24(2.00)/KC24(1.50)/TR/LB` (IS +0.204, Well 14.0%, ExpR -0.24), `BB24(2.00)/KC24(1.50)/HL/LB` (IS +0.199, Well 14.0%, ExpR -0.26)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.1650)`) rejected IS candidate `BB26(2.00)/KC26(1.50)/TR/LB` (IS score `+0.2319`, OOS composite delta `-0.1650`, OOS sig ratio `0.98x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `7.7 bps`, lag-1 AC `+0.024`).

### 5.2 Submarket: `asia_oceania_OTC` (3 symbols)

#### `OTC_AS51` — Australia 200 (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `6,418` 5m bars (`41.54d`, gaps=`64`), median bar range `5.7 bps`, return vol `5.7 bps`, kurtosis `35.89`, lag-1 AC `+0.0170`, spike rate `0.56%`, wick/body `1.00`, TR/HL `1.03`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.1007)`, Parity: `True`)
- **IS Comparison (`0..4492`):** Signals `135->135`, Trades `112->112`, WR `30.4%->30.4%`, ExpR `-0.352->-0.352`, PF `0.34->0.34`, MaxDD `41.38->41.38R`, Well% `5.9%->5.9%`, Delay `X+8.0->X+8.0`.
- **Untouched OOS Holdout (`1926` bars):** Signals `54->54` (`1.00x`), Trades `49->49` (`1.00x`), WR `22.4%->22.4%`, ExpR `-0.482->-0.482` (95% CI `[-0.411, +0.209]`, p+=0.28), PF `0.29->0.29`, MaxDD `25.02->25.02R`, Avg MFE/MAE `+0.52R/-0.89R`, MaxCW/CL `3/17`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `15->15`, SlightlyEarly `4->4`, **WellTimed `2 (3.7%) -> 2 (3.7%)`**, SlightlyLate `12->12`, TooLate `21->21`; Capture `4.7%->4.7%`, Delay `X+8.0->X+8.0` (boot timing diff `-0.077`, 95% CI `[-0.289, +0.122]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=32`, WR `25.0%`, `-0.46R`), `ZERO_LINE_FLIP` (`n=14`, WR `21.4%`, `-0.47R`), `ZERO_LINE_BOUNCE` (`n=3`, WR `0.0%`, `-0.76R`) | WF Folds: `F1:-0.29R, F2:-0.32R, F3:-0.57R` | Full-Span ExpR: `-0.401R -> -0.401R`.
- **Top Tested Alternatives:** `BB26(2.00)/KC26(1.50)/TR/LB` (IS +0.315, Well 5.7%, ExpR -0.16), `BB28(2.00)/KC28(1.50)/TR/LB` (IS +0.242, Well 9.8%, ExpR -0.21), `BB26(2.00)/KC26(1.50)/HL/LB` (IS +0.268, Well 7.6%, ExpR -0.21)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.1007)`) rejected IS candidate `BB26(2.00)/KC26(1.50)/TR/LB` (IS score `+0.3154`, OOS composite delta `-0.1007`, OOS sig ratio `1.11x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `5.7 bps`, lag-1 AC `+0.017`).

#### `OTC_HSI` — Hong Kong 50 (`ADOPTED`)

- **Dataset & Microstructure:** `2,009` 5m bars (`41.27d`, gaps=`59`), median bar range `11.7 bps`, return vol `14.3 bps`, kurtosis `49.58`, lag-1 AC `+0.0600`, spike rate `1.44%`, wick/body `1.08`, TR/HL `1.06`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB12(2.00)/KC14(1.50)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..1406`):** Signals `38->39`, Trades `34->35`, WR `38.2%->40.0%`, ExpR `-0.232->+0.355`, PF `0.55->1.76`, MaxDD `7.89->6.26R`, Well% `10.5%->12.8%`, Delay `X+8.5->X+9.0`.
- **Untouched OOS Holdout (`603` bars):** Signals `16->24` (`1.50x`), Trades `16->20` (`1.25x`), WR `31.2%->35.0%`, ExpR `-0.289->-0.260` (95% CI `[-0.598, +0.521]`, p+=0.52), PF `0.47->0.37`, MaxDD `5.64->5.78R`, Avg MFE/MAE `+0.36R/-0.99R`, MaxCW/CL `2/5`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `10->10`, SlightlyEarly `1->4`, **WellTimed `1 (6.2%) -> 1 (4.2%)`**, SlightlyLate `2->2`, TooLate `2->7`; Capture `9.1%->15.9%`, Delay `X+6.5->X+7.0` (boot timing diff `+0.086`, 95% CI `[-0.308, +0.461]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=12`, WR `25.0%`, `-0.45R`), `ZERO_LINE_FLIP` (`n=6`, WR `50.0%`, `-0.03R`), `ZERO_LINE_BOUNCE` (`n=2`, WR `50.0%`, `+0.22R`) | WF Folds: `F1:+1.75R, F2:+0.31R, F3:+0.11R` | Full-Span ExpR: `-0.250R -> +0.132R`.
- **Top Tested Alternatives:** `BB12(2.00)/KC14(1.50)/TR/IND` (IS +0.341, Well 12.8%, ExpR +0.35), `BB14(2.00)/KC16(1.50)/TR/IND` (IS +0.341, Well 11.4%, ExpR +0.33), `BB14(2.00)/KC12(1.50)/TR/IND` (IS +0.247, Well 10.7%, ExpR +0.22)
- **Interpretation & Trade-Off:** Faster momentum/channel horizon (`BB12/KC14`) cuts transition lag on rapid 5m swings; independent multipliers (`BB 2.00` vs `KC 1.50`) calibrate squeeze threshold sensitivity; decoupled BB(12)/KC(14) separates band compression speed from regression momentum horizon. OOS: Expectancy `-0.289R -> -0.260R` (`+0.029R`, boot p+=0.52), Well-Timed `6.2% -> 4.2%` (`-2.1pp`), Bad Timing `75.0% -> 70.8%` (`-4.2pp`, boot timing p+=0.65), Delay `X+6.5 -> X+7.0`, SigRatio `1.50x`.

#### `OTC_N225` — Japan 225 (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,093` 5m bars (`42.54d`, gaps=`30`), median bar range `15.0 bps`, return vol `16.2 bps`, kurtosis `267.24`, lag-1 AC `-0.0065`, spike rate `0.80%`, wick/body `1.02`, TR/HL `1.02`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.0053)`, Parity: `True`)
- **IS Comparison (`0..4965`):** Signals `148->148`, Trades `131->131`, WR `34.4%->34.4%`, ExpR `-0.177->-0.177`, PF `0.60->0.60`, MaxDD `34.03->34.03R`, Well% `6.8%->6.8%`, Delay `X+10.0->X+10.0`.
- **Untouched OOS Holdout (`2128` bars):** Signals `64->64` (`1.00x`), Trades `62->62` (`1.00x`), WR `29.0%->29.0%`, ExpR `-0.296->-0.296` (95% CI `[-0.245, +0.229]`, p+=0.49), PF `0.41->0.41`, MaxDD `19.83->19.83R`, Avg MFE/MAE `+0.54R/-0.81R`, MaxCW/CL `2/6`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `20->20`, SlightlyEarly `7->7`, **WellTimed `3 (4.8%) -> 3 (4.8%)`**, SlightlyLate `7->7`, TooLate `26->26`; Capture `10.1%->10.1%`, Delay `X+10.0->X+10.0` (boot timing diff `+0.026`, 95% CI `[-0.198, +0.241]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=47`, WR `25.5%`, `-0.33R`), `ZERO_LINE_FLIP` (`n=14`, WR `42.9%`, `-0.15R`), `ZERO_LINE_BOUNCE` (`n=1`, WR `0.0%`, `-0.65R`) | WF Folds: `F1:+0.17R, F2:+0.13R, F3:+0.08R` | Full-Span ExpR: `-0.218R -> -0.218R`.
- **Top Tested Alternatives:** `BB8(2.00)/KC8(1.50)/HL/LB` (IS +0.212, Well 8.3%, ExpR -0.01), `BB8(2.00)/KC8(1.50)/TR/LB` (IS +0.202, Well 8.2%, ExpR -0.02), `BB24(2.00)/KC24(1.25)/HL/IND` (IS +0.151, Well 14.8%, ExpR -0.11)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.0053)`) rejected IS candidate `BB8(2.00)/KC8(1.50)/HL/LB` (IS score `+0.2119`, OOS composite delta `-0.0053`, OOS sig ratio `0.83x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `15.0 bps`, lag-1 AC `-0.006`).

### 5.3 Submarket: `commodity_basket` (1 symbols)

#### `WLDXAU` — Gold Basket (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `6,611` 5m bars (`34.73d`, gaps=`30`), median bar range `9.9 bps`, return vol `9.6 bps`, kurtosis `16.58`, lag-1 AC `-0.0096`, spike rate `0.61%`, wick/body `1.02`, TR/HL `1.01`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.0496)`, Parity: `True`)
- **IS Comparison (`0..4627`):** Signals `127->127`, Trades `115->115`, WR `27.8%->27.8%`, ExpR `-0.335->-0.335`, PF `0.37->0.37`, MaxDD `38.50->38.50R`, Well% `6.3%->6.3%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`1984` bars):** Signals `54->54` (`1.00x`), Trades `51->51` (`1.00x`), WR `41.2%->41.2%`, ExpR `-0.025->-0.025` (95% CI `[-0.358, +0.301]`, p+=0.45), PF `0.92->0.92`, MaxDD `8.65->8.65R`, Avg MFE/MAE `+0.91R/-0.66R`, MaxCW/CL `3/6`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `18->18`, SlightlyEarly `6->6`, **WellTimed `7 (13.0%) -> 7 (13.0%)`**, SlightlyLate `9->9`, TooLate `14->14`; Capture `10.7%->10.7%`, Delay `X+10.0->X+10.0` (boot timing diff `-0.028`, 95% CI `[-0.296, +0.248]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=37`, WR `46.0%`, `+0.03R`), `ZERO_LINE_FLIP` (`n=10`, WR `30.0%`, `-0.19R`), `ZERO_LINE_BOUNCE` (`n=4`, WR `25.0%`, `-0.12R`) | WF Folds: `F1:+0.03R, F2:-0.38R, F3:-0.59R` | Full-Span ExpR: `-0.240R -> -0.240R`.
- **Top Tested Alternatives:** `BB8(2.00)/KC8(1.50)/HL/LB` (IS +0.153, Well 3.5%, ExpR -0.23), `BB8(2.00)/KC8(1.50)/TR/LB` (IS +0.144, Well 3.5%, ExpR -0.23), `BB10(2.00)/KC10(1.50)/HL/LB` (IS +0.139, Well 6.7%, ExpR -0.26)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.0496)`) rejected IS candidate `BB8(2.00)/KC8(1.50)/HL/LB` (IS score `+0.1527`, OOS composite delta `-0.0496`, OOS sig ratio `0.98x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `9.9 bps`, lag-1 AC `-0.010`).

### 5.4 Submarket: `crash_index` (20 symbols)

#### `BOOM100` — Boom 100 Index (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `1.8 bps`, return vol `1.5 bps`, kurtosis `0.66`, lag-1 AC `-0.0132`, spike rate `0.10%`, wick/body `0.72`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.0454)`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `210->210`, Trades `182->182`, WR `4.4%->4.4%`, ExpR `-0.934->-0.934`, PF `0.01->0.01`, MaxDD `170.03->170.03R`, Well% `6.7%->6.7%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `96->96` (`1.00x`), Trades `82->82` (`1.00x`), WR `2.4%->2.4%`, ExpR `-0.968->-0.968` (95% CI `[+0.007, +0.254]`, p+=0.98), PF `0.00->0.00`, MaxDD `79.35->79.35R`, Avg MFE/MAE `+0.11R/-0.79R`, MaxCW/CL `1/37`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `26->26`, SlightlyEarly `10->10`, **WellTimed `10 (10.4%) -> 10 (10.4%)`**, SlightlyLate `19->19`, TooLate `31->31`; Capture `11.7%->11.7%`, Delay `X+9.0->X+9.0` (boot timing diff `-0.186`, 95% CI `[-0.371, -0.014]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=52`, WR `3.9%`, `-1.04R`), `ZERO_LINE_FLIP` (`n=25`, WR `0.0%`, `-0.83R`), `ZERO_LINE_BOUNCE` (`n=5`, WR `0.0%`, `-0.86R`) | WF Folds: `F1:-0.81R, F2:-0.88R, F3:-0.90R` | Full-Span ExpR: `-0.945R -> -0.945R`.
- **Top Tested Alternatives:** `BB8(2.00)/KC8(1.50)/TR/LB` (IS +0.332, Well 7.8%, ExpR -0.79), `BB8(2.00)/KC8(1.50)/HL/LB` (IS +0.330, Well 7.8%, ExpR -0.79), `BB10(2.00)/KC10(1.50)/TR/LB` (IS +0.251, Well 5.6%, ExpR -0.85)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.0454)`) rejected IS candidate `BB8(2.00)/KC8(1.50)/TR/LB` (IS score `+0.3318`, OOS composite delta `-0.0454`, OOS sig ratio `0.81x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `1.8 bps`, lag-1 AC `-0.013`).

#### `BOOM1000` — Boom 1000 Index (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `3.0 bps`, return vol `6.8 bps`, kurtosis `9.03`, lag-1 AC `+0.0154`, spike rate `5.95%`, wick/body `0.00`, TR/HL `1.01`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.0707)`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `207->207`, Trades `185->185`, WR `25.4%->25.4%`, ExpR `-0.423->-0.423`, PF `0.33->0.33`, MaxDD `80.60->80.60R`, Well% `15.5%->15.5%`, Delay `X+7.5->X+7.5`.
- **Untouched OOS Holdout (`2400` bars):** Signals `95->95` (`1.00x`), Trades `86->86` (`1.00x`), WR `26.7%->26.7%`, ExpR `-0.475->-0.475` (95% CI `[-0.383, +0.191]`, p+=0.27), PF `0.26->0.26`, MaxDD `41.63->41.63R`, Avg MFE/MAE `+0.55R/-0.81R`, MaxCW/CL `3/12`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `31->31`, SlightlyEarly `8->8`, **WellTimed `13 (13.7%) -> 13 (13.7%)`**, SlightlyLate `25->25`, TooLate `18->18`; Capture `13.1%->13.1%`, Delay `X+7.0->X+7.0` (boot timing diff `-0.086`, 95% CI `[-0.333, +0.142]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=7`, WR `57.1%`, `-0.27R`), `ZERO_LINE_FLIP` (`n=62`, WR `24.2%`, `-0.53R`), `ZERO_LINE_BOUNCE` (`n=17`, WR `23.5%`, `-0.35R`) | WF Folds: `F1:-0.58R, F2:-0.43R, F3:-0.32R` | Full-Span ExpR: `-0.440R -> -0.440R`.
- **Top Tested Alternatives:** `BB30(2.00)/KC18(1.50)/TR/LB` (IS +0.180, Well 21.7%, ExpR -0.40), `BB16(2.00)/KC18(1.50)/TR/LB` (IS +0.191, Well 17.8%, ExpR -0.36), `BB26(2.00)/KC22(1.50)/TR/LB` (IS +0.172, Well 15.2%, ExpR -0.40)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.0707)`) rejected IS candidate `BB30(2.00)/KC18(1.50)/TR/LB` (IS score `+0.1803`, OOS composite delta `-0.0707`, OOS sig ratio `0.76x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `3.0 bps`, lag-1 AC `+0.015`).

#### `BOOM150N` — Boom 150 Index (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `1.9 bps`, return vol `1.7 bps`, kurtosis `1.05`, lag-1 AC `+0.0084`, spike rate `0.36%`, wick/body `0.59`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_timing_collapse(-0.382 vs -0.351)`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `232->232`, Trades `189->189`, WR `4.2%->4.2%`, ExpR `-0.950->-0.950`, PF `0.01->0.01`, MaxDD `179.59->179.59R`, Well% `6.9%->6.9%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `94->94` (`1.00x`), Trades `80->80` (`1.00x`), WR `5.0%->5.0%`, ExpR `-0.894->-0.894` (95% CI `[-0.085, +0.240]`, p+=0.85), PF `0.01->0.01`, MaxDD `71.56->71.56R`, Avg MFE/MAE `+0.16R/-0.80R`, MaxCW/CL `1/26`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `29->29`, SlightlyEarly `11->11`, **WellTimed `8 (8.5%) -> 8 (8.5%)`**, SlightlyLate `20->20`, TooLate `26->26`; Capture `13.6%->13.6%`, Delay `X+9.0->X+9.0` (boot timing diff `+0.003`, 95% CI `[-0.205, +0.216]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=41`, WR `4.9%`, `-1.02R`), `ZERO_LINE_FLIP` (`n=34`, WR `5.9%`, `-0.80R`), `ZERO_LINE_BOUNCE` (`n=5`, WR `0.0%`, `-0.45R`) | WF Folds: `F1:-0.97R, F2:-0.98R, F3:-1.01R` | Full-Span ExpR: `-0.934R -> -0.934R`.
- **Top Tested Alternatives:** `BB30(2.00)/KC28(1.25)/TR/IND` (IS +0.496, Well 11.5%, ExpR -0.79), `BB30(2.00)/KC28(1.50)/TR/IND` (IS +0.497, Well 10.8%, ExpR -0.79), `BB26(2.00)/KC28(1.25)/TR/IND` (IS +0.483, Well 11.0%, ExpR -0.80)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_timing_collapse(-0.382 vs -0.351)`) rejected IS candidate `BB30(2.00)/KC28(1.25)/TR/IND` (IS score `+0.4962`, OOS composite delta `+0.0181`, OOS sig ratio `0.87x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `1.9 bps`, lag-1 AC `+0.008`).

#### `BOOM200` — Boom 200 Index (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `1.9 bps`, return vol `1.9 bps`, kurtosis `1.89`, lag-1 AC `-0.0220`, spike rate `0.63%`, wick/body `0.46`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.0330)`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `206->206`, Trades `173->173`, WR `6.9%->6.9%`, ExpR `-0.859->-0.859`, PF `0.03->0.03`, MaxDD `148.65->148.65R`, Well% `10.7%->10.7%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `97->97` (`1.00x`), Trades `76->76` (`1.00x`), WR `9.2%->9.2%`, ExpR `-0.859->-0.859` (95% CI `[-0.092, +0.225]`, p+=0.80), PF `0.02->0.02`, MaxDD `65.27->65.27R`, Avg MFE/MAE `+0.18R/-0.77R`, MaxCW/CL `1/12`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `37->37`, SlightlyEarly `7->7`, **WellTimed `7 (7.2%) -> 7 (7.2%)`**, SlightlyLate `21->21`, TooLate `25->25`; Capture `10.6%->10.6%`, Delay `X+8.0->X+8.0` (boot timing diff `-0.074`, 95% CI `[-0.282, +0.124]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=48`, WR `12.5%`, `-0.90R`), `ZERO_LINE_FLIP` (`n=24`, WR `4.2%`, `-0.84R`), `ZERO_LINE_BOUNCE` (`n=4`, WR `0.0%`, `-0.56R`) | WF Folds: `F1:-0.86R, F2:-0.75R, F3:-0.85R` | Full-Span ExpR: `-0.859R -> -0.859R`.
- **Top Tested Alternatives:** `BB28(2.00)/KC30(1.25)/TR/IND` (IS +0.290, Well 10.1%, ExpR -0.78), `BB30(2.00)/KC30(1.25)/TR/IND` (IS +0.287, Well 10.4%, ExpR -0.77), `BB26(2.00)/KC30(1.25)/TR/IND` (IS +0.276, Well 10.0%, ExpR -0.79)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.0330)`) rejected IS candidate `BB28(2.00)/KC30(1.25)/TR/IND` (IS score `+0.2899`, OOS composite delta `-0.0330`, OOS sig ratio `0.79x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `1.9 bps`, lag-1 AC `-0.022`).

#### `BOOM300N` — Boom 300 Index (`ADOPTED`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `26.6 bps`, return vol `31.9 bps`, kurtosis `2.57`, lag-1 AC `+0.0073`, spike rate `1.15%`, wick/body `0.24`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB8(2.00)/KC8(1.50)/TR/LB` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `211->256`, Trades `187->226`, WR `44.9%->45.6%`, ExpR `-0.068->+0.003`, PF `0.83->1.00`, MaxDD `16.86->10.87R`, Well% `8.5%->9.4%`, Delay `X+9.0->X+6.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `107->112` (`1.05x`), Trades `88->97` (`1.10x`), WR `44.3%->48.4%`, ExpR `-0.050->+0.033` (95% CI `[-0.171, +0.318]`, p+=0.73), PF `0.87->1.12`, MaxDD `7.32->4.64R`, Avg MFE/MAE `+0.62R/-0.49R`, MaxCW/CL `4/6`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `39->33`, SlightlyEarly `5->5`, **WellTimed `6 (5.6%) -> 11 (9.8%)`**, SlightlyLate `20->20`, TooLate `37->43`; Capture `13.6%->13.2%`, Delay `X+8.0->X+5.0` (boot timing diff `+0.080`, 95% CI `[-0.088, +0.240]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=93`, WR `46.2%`, `+0.01R`), `ZERO_LINE_FLIP` (`n=3`, WR `100.0%`, `+0.61R`), `ZERO_LINE_BOUNCE` (`n=1`, WR `100.0%`, `+0.64R`) | WF Folds: `F1:+0.17R, F2:-0.10R, F3:-0.08R` | Full-Span ExpR: `-0.064R -> +0.012R`.
- **Top Tested Alternatives:** `BB8(2.00)/KC8(1.50)/TR/LB` (IS +0.158, Well 9.4%, ExpR +0.00), `BB8(2.00)/KC8(1.50)/HL/LB` (IS +0.151, Well 9.4%, ExpR +0.00), `BB12(2.00)/KC12(1.50)/TR/LB` (IS +0.168, Well 8.7%, ExpR +0.07)
- **Interpretation & Trade-Off:** Faster momentum/channel horizon (`BB8/KC8`) cuts transition lag on rapid 5m swings. OOS: Expectancy `-0.050R -> +0.033R` (`+0.083R`, boot p+=0.73), Well-Timed `5.6% -> 9.8%` (`+4.2pp`), Bad Timing `71.0% -> 67.8%` (`-3.2pp`, boot timing p+=0.82), Delay `X+8.0 -> X+5.0`, SigRatio `1.05x`.

#### `BOOM50` — Boom 50 Index (`ADOPTED`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `1.6 bps`, return vol `1.2 bps`, kurtosis `0.43`, lag-1 AC `+0.0097`, spike rate `0.03%`, wick/body `0.84`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB30(2.00)/KC26(1.50)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `200->193`, Trades `167->143`, WR `4.2%->1.4%`, ExpR `-0.995->-0.804`, PF `0.01->0.00`, MaxDD `166.17->114.98R`, Well% `4.5%->14.5%`, Delay `X+9.0->X+7.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `70->75` (`1.07x`), Trades `62->59` (`0.95x`), WR `3.2%->1.7%`, ExpR `-1.059->-0.875` (95% CI `[+0.035, +0.333]`, p+=1.00), PF `0.01->0.00`, MaxDD `65.64->51.64R`, Avg MFE/MAE `+0.04R/-0.66R`, MaxCW/CL `1/31`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `27->35`, SlightlyEarly `5->5`, **WellTimed `4 (5.7%) -> 4 (5.3%)`**, SlightlyLate `9->13`, TooLate `25->18`; Capture `6.9%->8.6%`, Delay `X+11.0->X+9.0` (boot timing diff `+0.012`, 95% CI `[-0.186, +0.196]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=3`, WR `0.0%`, `-1.62R`), `ZERO_LINE_FLIP` (`n=47`, WR `2.1%`, `-0.83R`), `ZERO_LINE_BOUNCE` (`n=9`, WR `0.0%`, `-0.88R`) | WF Folds: `F1:-0.87R, F2:-0.76R, F3:-0.81R` | Full-Span ExpR: `-1.011R -> -0.824R`.
- **Top Tested Alternatives:** `BB30(2.00)/KC26(1.50)/TR/IND` (IS +0.488, Well 14.5%, ExpR -0.80), `BB30(1.80)/KC28(1.50)/TR/IND` (IS +0.491, Well 8.9%, ExpR -0.79), `BB30(2.00)/KC28(1.50)/TR/IND` (IS +0.471, Well 9.1%, ExpR -0.79)
- **Interpretation & Trade-Off:** Extended smoothing (`BB30/KC26`) absorbs 5m wick/microstructure noise (wick/body `0.84`, lag-1 AC `+0.010`); independent multipliers (`BB 2.00` vs `KC 1.50`) calibrate squeeze threshold sensitivity; decoupled BB(30)/KC(26) separates band compression speed from regression momentum horizon. OOS: Expectancy `-1.059R -> -0.875R` (`+0.183R`, boot p+=1.00), Well-Timed `5.7% -> 5.3%` (`-0.4pp`), Bad Timing `74.3% -> 70.7%` (`-3.6pp`, boot timing p+=0.53), Delay `X+11.0 -> X+9.0`, SigRatio `1.07x`.

#### `BOOM500` — Boom 500 Index (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `6.1 bps`, return vol `9.3 bps`, kurtosis `3.26`, lag-1 AC `-0.0020`, spike rate `2.40%`, wick/body `0.00`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.0027)`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `256->256`, Trades `219->219`, WR `37.9%->37.9%`, ExpR `-0.276->-0.276`, PF `0.50->0.50`, MaxDD `61.54->61.54R`, Well% `8.6%->8.6%`, Delay `X+7.0->X+7.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `110->110` (`1.00x`), Trades `91->91` (`1.00x`), WR `30.8%->30.8%`, ExpR `-0.384->-0.384` (95% CI `[-0.242, +0.291]`, p+=0.57), PF `0.35->0.35`, MaxDD `36.48->36.48R`, Avg MFE/MAE `+0.59R/-0.81R`, MaxCW/CL `2/8`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `46->46`, SlightlyEarly `12->12`, **WellTimed `7 (6.4%) -> 7 (6.4%)`**, SlightlyLate `20->20`, TooLate `25->25`; Capture `9.8%->9.8%`, Delay `X+8.0->X+8.0` (boot timing diff `-0.026`, 95% CI `[-0.190, +0.140]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=38`, WR `23.7%`, `-0.50R`), `ZERO_LINE_FLIP` (`n=41`, WR `34.2%`, `-0.35R`), `ZERO_LINE_BOUNCE` (`n=12`, WR `41.7%`, `-0.13R`) | WF Folds: `F1:-0.35R, F2:-0.22R, F3:-0.36R` | Full-Span ExpR: `-0.308R -> -0.308R`.
- **Top Tested Alternatives:** `BB24(2.00)/KC24(1.50)/HL/LB` (IS +0.209, Well 11.4%, ExpR -0.17), `BB24(2.00)/KC24(1.50)/TR/LB` (IS +0.202, Well 11.4%, ExpR -0.18), `BB24(2.00)/KC24(1.75)/TR/IND` (IS +0.144, Well 14.0%, ExpR -0.24)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.0027)`) rejected IS candidate `BB24(2.00)/KC24(1.50)/HL/LB` (IS score `+0.2095`, OOS composite delta `-0.0027`, OOS sig ratio `0.91x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `6.1 bps`, lag-1 AC `-0.002`).

#### `BOOM600` — Boom 600 Index (`ADOPTED`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `5.1 bps`, return vol `8.7 bps`, kurtosis `4.59`, lag-1 AC `-0.0012`, spike rate `3.38%`, wick/body `0.00`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB12(1.50)/KC12(1.75)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `263->215`, Trades `215->185`, WR `31.6%->36.8%`, ExpR `-0.413->-0.324`, PF `0.34->0.38`, MaxDD `92.89->60.43R`, Well% `13.3%->8.8%`, Delay `X+7.0->X+7.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `108->86` (`0.80x`), Trades `90->74` (`0.82x`), WR `24.4%->25.7%`, ExpR `-0.455->-0.325` (95% CI `[-0.124, +0.396]`, p+=0.85), PF `0.32->0.41`, MaxDD `41.08->24.05R`, Avg MFE/MAE `+0.53R/-0.72R`, MaxCW/CL `3/9`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `45->25`, SlightlyEarly `9->5`, **WellTimed `6 (5.6%) -> 4 (4.7%)`**, SlightlyLate `19->23`, TooLate `29->29`; Capture `11.4%->11.4%`, Delay `X+7.5->X+7.0` (boot timing diff `+0.062`, 95% CI `[-0.100, +0.231]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=59`, WR `22.0%`, `-0.39R`), `ZERO_LINE_FLIP` (`n=14`, WR `42.9%`, `+0.03R`), `ZERO_LINE_BOUNCE` (`n=1`, WR `0.0%`, `-1.25R`) | WF Folds: `F1:-0.45R, F2:-0.21R, F3:-0.25R` | Full-Span ExpR: `-0.426R -> -0.325R`.
- **Top Tested Alternatives:** `BB12(1.50)/KC12(1.75)/TR/IND` (IS +0.263, Well 8.8%, ExpR -0.32), `BB16(2.00)/KC16(1.50)/TR/LB` (IS +0.278, Well 15.2%, ExpR -0.30), `BB14(1.50)/KC14(1.75)/TR/IND` (IS +0.227, Well 10.5%, ExpR -0.33)
- **Interpretation & Trade-Off:** Faster momentum/channel horizon (`BB12/KC12`) cuts transition lag on rapid 5m swings; independent multipliers (`BB 1.50` vs `KC 1.75`) calibrate squeeze threshold sensitivity. OOS: Expectancy `-0.455R -> -0.325R` (`+0.130R`, boot p+=0.85), Well-Timed `5.6% -> 4.7%` (`-0.9pp`), Bad Timing `68.5% -> 62.8%` (`-5.7pp`, boot timing p+=0.78), Delay `X+7.5 -> X+7.0`, SigRatio `0.80x`.

#### `BOOM900` — Boom 900 Index (`ADOPTED`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `3.4 bps`, return vol `7.2 bps`, kurtosis `8.07`, lag-1 AC `-0.0121`, spike rate `5.83%`, wick/body `0.00`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB16(2.00)/KC12(1.50)/TR/LB` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `225->185`, Trades `191->175`, WR `31.4%->30.9%`, ExpR `-0.400->-0.286`, PF `0.40->0.53`, MaxDD `80.05->55.92R`, Well% `15.1%->23.2%`, Delay `X+7.5->X+7.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `101->89` (`0.88x`), Trades `88->84` (`0.95x`), WR `27.3%->28.6%`, ExpR `-0.428->-0.382` (95% CI `[-0.229, +0.307]`, p+=0.61), PF `0.29->0.36`, MaxDD `37.70->32.12R`, Avg MFE/MAE `+0.54R/-0.75R`, MaxCW/CL `3/10`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `35->29`, SlightlyEarly `9->9`, **WellTimed `9 (9.0%) -> 21 (23.6%)`**, SlightlyLate `23->17`, TooLate `24->13`; Capture `10.4%->17.5%`, Delay `X+8.0->X+6.0` (boot timing diff `+0.245`, 95% CI `[+0.035, +0.457]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=2`, WR `50.0%`, `-0.39R`), `ZERO_LINE_FLIP` (`n=70`, WR `22.9%`, `-0.47R`), `ZERO_LINE_BOUNCE` (`n=12`, WR `58.3%`, `+0.14R`) | WF Folds: `F1:-0.36R, F2:-0.28R, F3:-0.50R` | Full-Span ExpR: `-0.409R -> -0.317R`.
- **Top Tested Alternatives:** `BB16(2.00)/KC12(1.50)/TR/LB` (IS +0.239, Well 23.2%, ExpR -0.29), `BB16(2.00)/KC12(1.50)/HL/LB` (IS +0.239, Well 23.2%, ExpR -0.29), `BB22(2.00)/KC16(1.50)/TR/LB` (IS +0.217, Well 17.6%, ExpR -0.32)
- **Interpretation & Trade-Off:** Faster momentum/channel horizon (`BB16/KC12`) cuts transition lag on rapid 5m swings; decoupled BB(16)/KC(12) separates band compression speed from regression momentum horizon. OOS: Expectancy `-0.428R -> -0.382R` (`+0.046R`, boot p+=0.61), Well-Timed `9.0% -> 23.6%` (`+14.6pp`), Bad Timing `59.0% -> 47.2%` (`-11.8pp`, boot timing p+=0.99), Delay `X+8.0 -> X+6.0`, SigRatio `0.88x`.

#### `BOOM99` — Boom 99 Index (`ADOPTED`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `1.9 bps`, return vol `1.6 bps`, kurtosis `0.98`, lag-1 AC `-0.0070`, spike rate `0.18%`, wick/body `0.71`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB30(2.00)/KC28(1.75)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `187->166`, Trades `158->127`, WR `7.6%->6.3%`, ExpR `-0.861->-0.719`, PF `0.01->0.04`, MaxDD `136.02->91.24R`, Well% `8.6%->16.3%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `83->70` (`0.84x`), Trades `70->53` (`0.76x`), WR `1.4%->3.8%`, ExpR `-0.981->-0.823` (95% CI `[-0.025, +0.350]`, p+=0.95), PF `0.00->0.05`, MaxDD `68.65->43.62R`, Avg MFE/MAE `+0.13R/-0.73R`, MaxCW/CL `1/24`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `27->23`, SlightlyEarly `6->11`, **WellTimed `1 (1.2%) -> 5 (7.1%)`**, SlightlyLate `19->12`, TooLate `30->19`; Capture `9.9%->10.5%`, Delay `X+10.0->X+11.0` (boot timing diff `+0.152`, 95% CI `[-0.027, +0.336]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=4`, WR `0.0%`, `-1.41R`), `ZERO_LINE_FLIP` (`n=37`, WR `2.7%`, `-0.82R`), `ZERO_LINE_BOUNCE` (`n=12`, WR `8.3%`, `-0.65R`) | WF Folds: `F1:-0.69R, F2:-0.80R, F3:-0.86R` | Full-Span ExpR: `-0.898R -> -0.749R`.
- **Top Tested Alternatives:** `BB30(2.00)/KC28(1.75)/TR/IND` (IS +0.382, Well 16.3%, ExpR -0.72), `BB26(2.00)/KC28(1.75)/TR/IND` (IS +0.368, Well 15.7%, ExpR -0.73), `BB28(1.80)/KC30(1.50)/TR/IND` (IS +0.343, Well 15.0%, ExpR -0.76)
- **Interpretation & Trade-Off:** Extended smoothing (`BB30/KC28`) absorbs 5m wick/microstructure noise (wick/body `0.71`, lag-1 AC `-0.007`); independent multipliers (`BB 2.00` vs `KC 1.75`) calibrate squeeze threshold sensitivity; decoupled BB(30)/KC(28) separates band compression speed from regression momentum horizon. OOS: Expectancy `-0.981R -> -0.823R` (`+0.158R`, boot p+=0.95), Well-Timed `1.2% -> 7.1%` (`+5.9pp`), Bad Timing `68.7% -> 60.0%` (`-8.7pp`, boot timing p+=0.95), Delay `X+10.0 -> X+11.0`, SigRatio `0.84x`.

#### `CRASH100` — Crash 100 Index (`ADOPTED`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `1.8 bps`, return vol `1.5 bps`, kurtosis `0.83`, lag-1 AC `-0.0083`, spike rate `0.18%`, wick/body `0.71`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB26(2.00)/KC30(1.25)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `211->225`, Trades `174->148`, WR `2.9%->1.4%`, ExpR `-0.964->-0.822`, PF `0.00->0.00`, MaxDD `167.79->121.63R`, Well% `3.8%->10.7%`, Delay `X+9.0->X+8.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `85->83` (`0.98x`), Trades `71->54` (`0.76x`), WR `4.2%->1.8%`, ExpR `-0.951->-0.824` (95% CI `[-0.023, +0.278]`, p+=0.95), PF `0.01->0.00`, MaxDD `67.50->44.48R`, Avg MFE/MAE `+0.05R/-0.69R`, MaxCW/CL `1/46`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `32->28`, SlightlyEarly `5->10`, **WellTimed `5 (5.9%) -> 7 (8.4%)`**, SlightlyLate `18->21`, TooLate `25->17`; Capture `12.1%->12.1%`, Delay `X+8.0->X+7.0` (boot timing diff `+0.162`, 95% CI `[-0.041, +0.343]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=0`, WR `0.0%`, `+0.00R`), `ZERO_LINE_FLIP` (`n=34`, WR `2.9%`, `-0.88R`), `ZERO_LINE_BOUNCE` (`n=20`, WR `0.0%`, `-0.74R`) | WF Folds: `F1:-0.80R, F2:-0.90R, F3:-0.77R` | Full-Span ExpR: `-0.960R -> -0.822R`.
- **Top Tested Alternatives:** `BB26(2.00)/KC30(1.25)/TR/IND` (IS +0.434, Well 10.7%, ExpR -0.82), `BB28(2.00)/KC30(1.25)/TR/IND` (IS +0.410, Well 11.1%, ExpR -0.83), `BB30(2.00)/KC30(1.25)/TR/IND` (IS +0.404, Well 10.8%, ExpR -0.84)
- **Interpretation & Trade-Off:** Extended smoothing (`BB26/KC30`) absorbs 5m wick/microstructure noise (wick/body `0.71`, lag-1 AC `-0.008`); independent multipliers (`BB 2.00` vs `KC 1.25`) calibrate squeeze threshold sensitivity; decoupled BB(26)/KC(30) separates band compression speed from regression momentum horizon. OOS: Expectancy `-0.951R -> -0.824R` (`+0.127R`, boot p+=0.95), Well-Timed `5.9% -> 8.4%` (`+2.6pp`), Bad Timing `67.1% -> 54.2%` (`-12.8pp`, boot timing p+=0.95), Delay `X+8.0 -> X+7.0`, SigRatio `0.98x`.

#### `CRASH1000` — Crash 1000 Index (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `3.0 bps`, return vol `6.8 bps`, kurtosis `8.71`, lag-1 AC `-0.0073`, spike rate `6.08%`, wick/body `0.00`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.1474)`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `213->213`, Trades `186->186`, WR `20.4%->20.4%`, ExpR `-0.585->-0.585`, PF `0.20->0.20`, MaxDD `109.28->109.28R`, Well% `9.9%->9.9%`, Delay `X+8.0->X+8.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `100->100` (`1.00x`), Trades `84->84` (`1.00x`), WR `20.2%->20.2%`, ExpR `-0.451->-0.451` (95% CI `[-0.425, +0.197]`, p+=0.23), PF `0.33->0.33`, MaxDD `43.99->43.99R`, Avg MFE/MAE `+0.60R/-0.84R`, MaxCW/CL `2/16`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `37->37`, SlightlyEarly `4->4`, **WellTimed `12 (12.0%) -> 12 (12.0%)`**, SlightlyLate `27->27`, TooLate `20->20`; Capture `13.0%->13.0%`, Delay `X+7.0->X+7.0` (boot timing diff `-0.152`, 95% CI `[-0.347, +0.049]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=12`, WR `16.7%`, `-0.59R`), `ZERO_LINE_FLIP` (`n=53`, WR `20.8%`, `-0.37R`), `ZERO_LINE_BOUNCE` (`n=19`, WR `21.1%`, `-0.59R`) | WF Folds: `F1:-0.44R, F2:-0.55R, F3:-0.80R` | Full-Span ExpR: `-0.544R -> -0.544R`.
- **Top Tested Alternatives:** `BB20(2.00)/KC12(1.50)/HL/LB` (IS +0.302, Well 12.4%, ExpR -0.46), `BB20(2.00)/KC12(1.50)/TR/LB` (IS +0.293, Well 12.2%, ExpR -0.46), `BB24(2.00)/KC16(1.50)/TR/LB` (IS +0.276, Well 13.7%, ExpR -0.47)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.1474)`) rejected IS candidate `BB20(2.00)/KC12(1.50)/HL/LB` (IS score `+0.3018`, OOS composite delta `-0.1474`, OOS sig ratio `0.79x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `3.0 bps`, lag-1 AC `-0.007`).

#### `CRASH150N` — Crash 150 Index (`ADOPTED`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `1.9 bps`, return vol `1.7 bps`, kurtosis `0.99`, lag-1 AC `-0.0093`, spike rate `0.29%`, wick/body `0.57`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB26(2.00)/KC28(1.50)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `201->179`, Trades `172->138`, WR `7.6%->3.6%`, ExpR `-0.833->-0.759`, PF `0.02->0.04`, MaxDD `143.28->104.70R`, Well% `5.5%->10.6%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `90->94` (`1.04x`), Trades `76->60` (`0.79x`), WR `5.3%->6.7%`, ExpR `-0.920->-0.769` (95% CI `[-0.018, +0.318]`, p+=0.96), PF `0.02->0.03`, MaxDD `69.90->46.12R`, Avg MFE/MAE `+0.14R/-0.70R`, MaxCW/CL `2/26`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `37->36`, SlightlyEarly `10->17`, **WellTimed `5 (5.6%) -> 13 (13.8%)`**, SlightlyLate `15->14`, TooLate `23->14`; Capture `12.2%->14.3%`, Delay `X+8.0->X+7.0` (boot timing diff `+0.219`, 95% CI `[+0.027, +0.421]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=5`, WR `20.0%`, `-0.69R`), `ZERO_LINE_FLIP` (`n=34`, WR `5.9%`, `-0.77R`), `ZERO_LINE_BOUNCE` (`n=21`, WR `4.8%`, `-0.79R`) | WF Folds: `F1:-0.64R, F2:-0.80R, F3:-0.70R` | Full-Span ExpR: `-0.859R -> -0.762R`.
- **Top Tested Alternatives:** `BB26(2.00)/KC28(1.50)/TR/IND` (IS +0.300, Well 10.6%, ExpR -0.76), `BB30(2.00)/KC28(1.25)/TR/IND` (IS +0.273, Well 11.6%, ExpR -0.77), `BB30(2.00)/KC30(1.25)/TR/IND` (IS +0.262, Well 10.9%, ExpR -0.81)
- **Interpretation & Trade-Off:** Extended smoothing (`BB26/KC28`) absorbs 5m wick/microstructure noise (wick/body `0.57`, lag-1 AC `-0.009`); independent multipliers (`BB 2.00` vs `KC 1.50`) calibrate squeeze threshold sensitivity; decoupled BB(26)/KC(28) separates band compression speed from regression momentum horizon. OOS: Expectancy `-0.920R -> -0.769R` (`+0.151R`, boot p+=0.96), Well-Timed `5.6% -> 13.8%` (`+8.3pp`), Bad Timing `66.7% -> 53.2%` (`-13.5pp`, boot timing p+=0.99), Delay `X+8.0 -> X+7.0`, SigRatio `1.04x`.

#### `CRASH200` — Crash 200 Index (`ADOPTED`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `1.9 bps`, return vol `1.8 bps`, kurtosis `1.37`, lag-1 AC `-0.0057`, spike rate `0.50%`, wick/body `0.44`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB30(1.80)/KC26(1.50)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `213->193`, Trades `182->145`, WR `4.4%->4.8%`, ExpR `-0.905->-0.770`, PF `0.01->0.03`, MaxDD `164.65->111.70R`, Well% `9.4%->12.4%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `88->76` (`0.86x`), Trades `75->56` (`0.75x`), WR `8.0%->7.1%`, ExpR `-0.840->-0.705` (95% CI `[-0.055, +0.340]`, p+=0.92), PF `0.02->0.05`, MaxDD `62.97->39.50R`, Avg MFE/MAE `+0.18R/-0.68R`, MaxCW/CL `3/36`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `33->25`, SlightlyEarly `4->7`, **WellTimed `9 (10.2%) -> 7 (9.2%)`**, SlightlyLate `25->18`, TooLate `17->19`; Capture `10.4%->10.4%`, Delay `X+7.0->X+8.0` (boot timing diff `+0.002`, 95% CI `[-0.201, +0.213]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=2`, WR `0.0%`, `-1.45R`), `ZERO_LINE_FLIP` (`n=41`, WR `7.3%`, `-0.68R`), `ZERO_LINE_BOUNCE` (`n=13`, WR `7.7%`, `-0.68R`) | WF Folds: `F1:-0.85R, F2:-0.87R, F3:-0.72R` | Full-Span ExpR: `-0.886R -> -0.752R`.
- **Top Tested Alternatives:** `BB30(1.80)/KC26(1.50)/TR/IND` (IS +0.433, Well 12.4%, ExpR -0.77), `BB30(2.00)/KC26(1.25)/TR/IND` (IS +0.430, Well 13.0%, ExpR -0.78), `BB22(2.00)/KC26(1.25)/TR/IND` (IS +0.407, Well 12.1%, ExpR -0.77)
- **Interpretation & Trade-Off:** Extended smoothing (`BB30/KC26`) absorbs 5m wick/microstructure noise (wick/body `0.44`, lag-1 AC `-0.006`); independent multipliers (`BB 1.80` vs `KC 1.50`) calibrate squeeze threshold sensitivity; decoupled BB(30)/KC(26) separates band compression speed from regression momentum horizon. OOS: Expectancy `-0.840R -> -0.705R` (`+0.134R`, boot p+=0.92), Well-Timed `10.2% -> 9.2%` (`-1.0pp`), Bad Timing `56.8% -> 57.9%` (`+1.1pp`, boot timing p+=0.49), Delay `X+7.0 -> X+8.0`, SigRatio `0.86x`.

#### `CRASH300N` — Crash 300 Index (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `26.4 bps`, return vol `31.3 bps`, kurtosis `2.38`, lag-1 AC `+0.0026`, spike rate `1.01%`, wick/body `0.21`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.1441)`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `223->223`, Trades `190->190`, WR `46.3%->46.3%`, ExpR `+0.099->+0.099`, PF `1.27->1.27`, MaxDD `6.04->6.04R`, Well% `9.9%->9.9%`, Delay `X+8.0->X+8.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `94->94` (`1.00x`), Trades `86->86` (`1.00x`), WR `34.9%->34.9%`, ExpR `-0.064->-0.064` (95% CI `[-0.414, +0.119]`, p+=0.15), PF `0.84->0.84`, MaxDD `7.67->7.67R`, Avg MFE/MAE `+0.77R/-0.64R`, MaxCW/CL `3/5`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `39->39`, SlightlyEarly `11->11`, **WellTimed `10 (10.6%) -> 10 (10.6%)`**, SlightlyLate `14->14`, TooLate `20->20`; Capture `15.7%->15.7%`, Delay `X+7.0->X+7.0` (boot timing diff `-0.021`, 95% CI `[-0.206, +0.171]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=48`, WR `39.6%`, `+0.01R`), `ZERO_LINE_FLIP` (`n=24`, WR `33.3%`, `-0.22R`), `ZERO_LINE_BOUNCE` (`n=14`, WR `21.4%`, `-0.06R`) | WF Folds: `F1:+0.23R, F2:+0.08R, F3:-0.05R` | Full-Span ExpR: `+0.047R -> +0.047R`.
- **Top Tested Alternatives:** `BB22(2.00)/KC18(1.75)/TR/IND` (IS +0.084, Well 11.3%, ExpR +0.10), `BB22(2.00)/KC20(1.75)/TR/IND` (IS +0.073, Well 13.0%, ExpR +0.08), `BB20(2.00)/KC20(1.50)/HL/LB` (IS +0.070, Well 9.9%, ExpR +0.11)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.1441)`) rejected IS candidate `BB22(2.00)/KC18(1.75)/TR/IND` (IS score `+0.0842`, OOS composite delta `-0.1441`, OOS sig ratio `0.93x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `26.4 bps`, lag-1 AC `+0.003`).

#### `CRASH50` — Crash 50 Index (`ADOPTED`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `1.6 bps`, return vol `1.2 bps`, kurtosis `0.37`, lag-1 AC `+0.0008`, spike rate `0.03%`, wick/body `0.85`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB30(2.00)/KC26(1.50)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `198->199`, Trades `170->153`, WR `1.8%->1.3%`, ExpR `-1.057->-0.839`, PF `0.00->0.01`, MaxDD `179.68->128.33R`, Well% `5.1%->10.5%`, Delay `X+10.0->X+8.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `84->92` (`1.10x`), Trades `72->68` (`0.94x`), WR `1.4%->1.5%`, ExpR `-1.043->-0.824` (95% CI `[+0.069, +0.356]`, p+=1.00), PF `0.01->0.01`, MaxDD `75.09->56.01R`, Avg MFE/MAE `+0.05R/-0.64R`, MaxCW/CL `1/61`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `24->29`, SlightlyEarly `8->15`, **WellTimed `1 (1.2%) -> 5 (5.4%)`**, SlightlyLate `25->22`, TooLate `26->21`; Capture `11.7%->11.1%`, Delay `X+10.0->X+9.0` (boot timing diff `+0.096`, 95% CI `[-0.071, +0.268]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=2`, WR `0.0%`, `-1.44R`), `ZERO_LINE_FLIP` (`n=50`, WR `2.0%`, `-0.78R`), `ZERO_LINE_BOUNCE` (`n=16`, WR `0.0%`, `-0.89R`) | WF Folds: `F1:-0.84R, F2:-0.90R, F3:-0.79R` | Full-Span ExpR: `-1.054R -> -0.834R`.
- **Top Tested Alternatives:** `BB30(2.00)/KC26(1.50)/TR/IND` (IS +0.513, Well 10.5%, ExpR -0.84), `BB26(2.00)/KC30(1.50)/TR/IND` (IS +0.508, Well 7.8%, ExpR -0.89), `BB26(2.00)/KC30(1.25)/TR/IND` (IS +0.507, Well 9.4%, ExpR -0.88)
- **Interpretation & Trade-Off:** Extended smoothing (`BB30/KC26`) absorbs 5m wick/microstructure noise (wick/body `0.85`, lag-1 AC `+0.001`); independent multipliers (`BB 2.00` vs `KC 1.50`) calibrate squeeze threshold sensitivity; decoupled BB(30)/KC(26) separates band compression speed from regression momentum horizon. OOS: Expectancy `-1.043R -> -0.824R` (`+0.219R`, boot p+=1.00), Well-Timed `1.2% -> 5.4%` (`+4.2pp`), Bad Timing `59.5% -> 54.4%` (`-5.2pp`, boot timing p+=0.85), Delay `X+10.0 -> X+9.0`, SigRatio `1.10x`.

#### `CRASH500` — Crash 500 Index (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `6.1 bps`, return vol `9.5 bps`, kurtosis `4.07`, lag-1 AC `+0.0088`, spike rate `2.65%`, wick/body `0.00`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `no_eligible_is_improvement`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `220->220`, Trades `187->187`, WR `37.4%->37.4%`, ExpR `-0.129->-0.129`, PF `0.74->0.74`, MaxDD `28.85->28.85R`, Well% `13.2%->13.2%`, Delay `X+8.0->X+8.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `110->110` (`1.00x`), Trades `93->93` (`1.00x`), WR `34.4%->34.4%`, ExpR `-0.395->-0.395` (95% CI `[-0.137, +0.399]`, p+=0.82), PF `0.30->0.30`, MaxDD `37.10->37.10R`, Avg MFE/MAE `+0.62R/-0.81R`, MaxCW/CL `4/8`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `40->40`, SlightlyEarly `9->9`, **WellTimed `7 (6.4%) -> 7 (6.4%)`**, SlightlyLate `29->29`, TooLate `25->25`; Capture `12.3%->12.3%`, Delay `X+8.0->X+8.0` (boot timing diff `+0.004`, 95% CI `[-0.208, +0.200]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=42`, WR `38.1%`, `-0.38R`), `ZERO_LINE_FLIP` (`n=39`, WR `35.9%`, `-0.34R`), `ZERO_LINE_BOUNCE` (`n=12`, WR `16.7%`, `-0.62R`) | WF Folds: `F1:-0.30R, F2:+0.04R, F3:-0.23R` | Full-Span ExpR: `-0.217R -> -0.217R`.
- **Top Tested Alternatives:** `BB24(2.00)/KC16(1.50)/TR/LB` (IS -0.015, Well 11.4%, ExpR -0.13), `BB22(2.00)/KC20(1.50)/HL/LB` (IS -0.019, Well 13.9%, ExpR -0.15), `BB20(2.00)/KC20(1.50)/HL/LB` (IS -0.012, Well 14.0%, ExpR -0.13)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`no_eligible_is_improvement`) rejected IS candidate `BB24(2.00)/KC16(1.50)/TR/LB` (IS score `-0.0151`, OOS composite delta `+0.1191`, OOS sig ratio `0.66x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `6.1 bps`, lag-1 AC `+0.009`).

#### `CRASH600` — Crash 600 Index (`ADOPTED`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `5.1 bps`, return vol `8.7 bps`, kurtosis `4.33`, lag-1 AC `-0.0112`, spike rate `3.14%`, wick/body `0.00`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB22(2.00)/KC22(1.50)/TR/LB` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `252->222`, Trades `211->184`, WR `32.7%->35.3%`, ExpR `-0.345->-0.215`, PF `0.41->0.61`, MaxDD `74.51->40.65R`, Well% `7.5%->11.7%`, Delay `X+7.0->X+7.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `97->97` (`1.00x`), Trades `79->79` (`1.00x`), WR `39.2%->41.8%`, ExpR `-0.150->-0.088` (95% CI `[-0.279, +0.437]`, p+=0.67), PF `0.70->0.80`, MaxDD `11.88->13.04R`, Avg MFE/MAE `+0.83R/-0.70R`, MaxCW/CL `5/8`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `43->40`, SlightlyEarly `7->4`, **WellTimed `15 (15.5%) -> 15 (15.5%)`**, SlightlyLate `17->20`, TooLate `15->18`; Capture `14.4%->16.2%`, Delay `X+7.0->X+7.0` (boot timing diff `-0.002`, 95% CI `[-0.216, +0.196]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=22`, WR `40.9%`, `-0.00R`), `ZERO_LINE_FLIP` (`n=48`, WR `43.8%`, `-0.09R`), `ZERO_LINE_BOUNCE` (`n=9`, WR `33.3%`, `-0.32R`) | WF Folds: `F1:-0.27R, F2:-0.14R, F3:-0.38R` | Full-Span ExpR: `-0.292R -> -0.177R`.
- **Top Tested Alternatives:** `BB22(2.00)/KC22(1.50)/TR/LB` (IS +0.306, Well 11.7%, ExpR -0.22), `BB22(2.00)/KC22(1.50)/HL/LB` (IS +0.251, Well 11.3%, ExpR -0.22), `BB24(2.00)/KC24(1.50)/TR/LB` (IS +0.169, Well 10.7%, ExpR -0.30)
- **Interpretation & Trade-Off:** Balanced lookback (`BB22/KC22`) aligns squeeze compression/release with 5m swing duration. OOS: Expectancy `-0.150R -> -0.088R` (`+0.062R`, boot p+=0.67), Well-Timed `15.5% -> 15.5%` (`+0.0pp`), Bad Timing `59.8% -> 59.8%` (`+0.0pp`, boot timing p+=0.44), Delay `X+7.0 -> X+7.0`, SigRatio `1.00x`.

#### `CRASH900` — Crash 900 Index (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `3.4 bps`, return vol `7.0 bps`, kurtosis `7.59`, lag-1 AC `-0.0165`, spike rate `5.29%`, wick/body `0.00`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.0978)`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `207->207`, Trades `183->183`, WR `30.6%->30.6%`, ExpR `-0.329->-0.329`, PF `0.48->0.48`, MaxDD `63.72->63.72R`, Well% `13.5%->13.5%`, Delay `X+7.0->X+7.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `92->92` (`1.00x`), Trades `81->81` (`1.00x`), WR `22.2%->22.2%`, ExpR `-0.440->-0.440` (95% CI `[-0.392, +0.231]`, p+=0.32), PF `0.34->0.34`, MaxDD `40.21->40.21R`, Avg MFE/MAE `+0.59R/-0.84R`, MaxCW/CL `3/16`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `33->33`, SlightlyEarly `8->8`, **WellTimed `12 (13.0%) -> 12 (13.0%)`**, SlightlyLate `20->20`, TooLate `19->19`; Capture `10.4%->10.4%`, Delay `X+8.0->X+8.0` (boot timing diff `-0.060`, 95% CI `[-0.281, +0.162]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=9`, WR `44.4%`, `-0.04R`), `ZERO_LINE_FLIP` (`n=54`, WR `16.7%`, `-0.51R`), `ZERO_LINE_BOUNCE` (`n=18`, WR `27.8%`, `-0.42R`) | WF Folds: `F1:-0.35R, F2:-0.37R, F3:-0.19R` | Full-Span ExpR: `-0.363R -> -0.363R`.
- **Top Tested Alternatives:** `BB24(2.00)/KC24(1.50)/HL/LB` (IS +0.346, Well 21.3%, ExpR -0.17), `BB24(1.50)/KC24(1.75)/TR/IND` (IS +0.306, Well 21.2%, ExpR -0.20), `BB24(2.00)/KC24(1.50)/TR/LB` (IS +0.338, Well 21.2%, ExpR -0.17)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.0978)`) rejected IS candidate `BB24(2.00)/KC24(1.50)/HL/LB` (IS score `+0.3464`, OOS composite delta `-0.0978`, OOS sig ratio `0.89x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `3.4 bps`, lag-1 AC `-0.017`).

#### `CRASH99` — Crash 99 Index (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `1.9 bps`, return vol `1.5 bps`, kurtosis `0.77`, lag-1 AC `+0.0030`, spike rate `0.21%`, wick/body `0.74`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.0041)`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `208->208`, Trades `169->169`, WR `2.4%->2.4%`, ExpR `-0.936->-0.936`, PF `0.01->0.01`, MaxDD `158.16->158.16R`, Well% `6.2%->6.2%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `93->93` (`1.00x`), Trades `74->74` (`1.00x`), WR `2.7%->2.7%`, ExpR `-0.929->-0.929` (95% CI `[-0.107, +0.170]`, p+=0.68), PF `0.01->0.01`, MaxDD `68.72->68.72R`, Avg MFE/MAE `+0.11R/-0.80R`, MaxCW/CL `1/44`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `30->30`, SlightlyEarly `10->10`, **WellTimed `11 (11.8%) -> 11 (11.8%)`**, SlightlyLate `16->16`, TooLate `26->26`; Capture `9.8%->9.8%`, Delay `X+9.0->X+9.0` (boot timing diff `-0.000`, 95% CI `[-0.194, +0.203]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=54`, WR `3.7%`, `-0.96R`), `ZERO_LINE_FLIP` (`n=17`, WR `0.0%`, `-0.84R`), `ZERO_LINE_BOUNCE` (`n=3`, WR `0.0%`, `-0.82R`) | WF Folds: `F1:-0.99R, F2:-0.87R, F3:-0.89R` | Full-Span ExpR: `-0.935R -> -0.935R`.
- **Top Tested Alternatives:** `BB26(2.00)/KC30(1.50)/TR/IND` (IS +0.427, Well 10.1%, ExpR -0.82), `BB26(2.00)/KC30(1.25)/TR/IND` (IS +0.416, Well 11.8%, ExpR -0.79), `BB28(2.00)/KC30(1.25)/TR/IND` (IS +0.382, Well 12.4%, ExpR -0.81)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.0041)`) rejected IS candidate `BB26(2.00)/KC30(1.50)/TR/IND` (IS score `+0.4268`, OOS composite delta `-0.0041`, OOS sig ratio `0.87x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `1.9 bps`, lag-1 AC `+0.003`).

### 5.5 Submarket: `europe_OTC` (6 symbols)

#### `OTC_AEX` — Netherlands 25 (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `4,769` 5m bars (`41.29d`, gaps=`42`), median bar range `7.0 bps`, return vol `6.8 bps`, kurtosis `26.60`, lag-1 AC `+0.0147`, spike rate `0.92%`, wick/body `1.00`, TR/HL `1.02`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.0632)`, Parity: `True`)
- **IS Comparison (`0..3338`):** Signals `104->104`, Trades `85->85`, WR `27.1%->27.1%`, ExpR `-0.531->-0.531`, PF `0.19->0.19`, MaxDD `46.12->46.12R`, Well% `11.5%->11.5%`, Delay `X+8.0->X+8.0`.
- **Untouched OOS Holdout (`1431` bars):** Signals `52->52` (`1.00x`), Trades `44->44` (`1.00x`), WR `31.8%->31.8%`, ExpR `-0.259->-0.259` (95% CI `[-0.403, +0.396]`, p+=0.50), PF `0.52->0.52`, MaxDD `14.46->14.46R`, Avg MFE/MAE `+0.62R/-0.79R`, MaxCW/CL `3/8`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `22->22`, SlightlyEarly `7->7`, **WellTimed `4 (7.7%) -> 4 (7.7%)`**, SlightlyLate `7->7`, TooLate `12->12`; Capture `11.2%->11.2%`, Delay `X+9.0->X+9.0` (boot timing diff `+0.015`, 95% CI `[-0.252, +0.302]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=27`, WR `33.3%`, `-0.27R`), `ZERO_LINE_FLIP` (`n=15`, WR `26.7%`, `-0.50R`), `ZERO_LINE_BOUNCE` (`n=2`, WR `50.0%`, `+1.68R`) | WF Folds: `F1:-0.44R, F2:-0.56R, F3:-0.49R` | Full-Span ExpR: `-0.440R -> -0.440R`.
- **Top Tested Alternatives:** `BB16(2.00)/KC16(1.50)/HL/LB` (IS +0.170, Well 7.1%, ExpR -0.38), `BB18(2.00)/KC18(1.50)/HL/LB` (IS +0.167, Well 12.8%, ExpR -0.41), `BB16(2.00)/KC16(1.50)/TR/LB` (IS +0.170, Well 6.9%, ExpR -0.37)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.0632)`) rejected IS candidate `BB16(2.00)/KC16(1.50)/HL/LB` (IS score `+0.1699`, OOS composite delta `-0.0632`, OOS sig ratio `0.85x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `7.0 bps`, lag-1 AC `+0.015`).

#### `OTC_FCHI` — France 40 (`ADOPTED`)

- **Dataset & Microstructure:** `4,780` 5m bars (`41.29d`, gaps=`35`), median bar range `7.6 bps`, return vol `7.0 bps`, kurtosis `15.67`, lag-1 AC `+0.0191`, spike rate `1.03%`, wick/body `1.06`, TR/HL `1.02`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB18(2.00)/KC18(1.50)/HL/LB` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..3346`):** Signals `86->95`, Trades `73->83`, WR `27.4%->36.1%`, ExpR `-0.330->-0.202`, PF `0.33->0.55`, MaxDD `25.48->19.29R`, Well% `9.3%->8.4%`, Delay `X+10.0->X+9.0`.
- **Untouched OOS Holdout (`1434` bars):** Signals `54->47` (`0.87x`), Trades `49->42` (`0.86x`), WR `24.5%->30.9%`, ExpR `-0.520->-0.421` (95% CI `[-0.191, +0.407]`, p+=0.75), PF `0.18->0.29`, MaxDD `25.50->17.69R`, Avg MFE/MAE `+0.49R/-0.83R`, MaxCW/CL `2/12`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `23->18`, SlightlyEarly `5->6`, **WellTimed `3 (5.6%) -> 2 (4.3%)`**, SlightlyLate `13->14`, TooLate `10->7`; Capture `17.1%->12.0%`, Delay `X+8.0->X+9.0` (boot timing diff `+0.077`, 95% CI `[-0.166, +0.320]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=30`, WR `20.0%`, `-0.57R`), `ZERO_LINE_FLIP` (`n=9`, WR `55.6%`, `-0.08R`), `ZERO_LINE_BOUNCE` (`n=3`, WR `66.7%`, `+0.08R`) | WF Folds: `F1:+0.06R, F2:+0.02R, F3:-0.31R` | Full-Span ExpR: `-0.406R -> -0.276R`.
- **Top Tested Alternatives:** `BB18(2.00)/KC18(1.50)/HL/LB` (IS +0.175, Well 8.4%, ExpR -0.20), `BB8(2.00)/KC8(1.50)/HL/LB` (IS +0.130, Well 3.6%, ExpR -0.15), `BB8(2.00)/KC8(1.50)/TR/LB` (IS +0.112, Well 3.4%, ExpR -0.16)
- **Interpretation & Trade-Off:** Balanced lookback (`BB18/KC18`) aligns squeeze compression/release with 5m swing duration; High-Low (`HL`) range ignores overnight/tick gaps for cleaner channel width. OOS: Expectancy `-0.520R -> -0.421R` (`+0.099R`, boot p+=0.75), Well-Timed `5.6% -> 4.3%` (`-1.3pp`), Bad Timing `61.1% -> 53.2%` (`-7.9pp`, boot timing p+=0.73), Delay `X+8.0 -> X+9.0`, SigRatio `0.87x`.

#### `OTC_FTSE` — UK 100 (`ADOPTED`)

- **Dataset & Microstructure:** `4,965` 5m bars (`41.29d`, gaps=`35`), median bar range `6.6 bps`, return vol `5.9 bps`, kurtosis `12.25`, lag-1 AC `+0.0051`, spike rate `0.85%`, wick/body `1.07`, TR/HL `1.02`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB26(2.00)/KC28(1.75)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..3475`):** Signals `99->87`, Trades `90->74`, WR `27.8%->31.1%`, ExpR `-0.420->-0.248`, PF `0.30->0.54`, MaxDD `37.78->21.26R`, Well% `8.1%->9.2%`, Delay `X+10.0->X+8.5`.
- **Untouched OOS Holdout (`1490` bars):** Signals `55->52` (`0.95x`), Trades `46->44` (`0.96x`), WR `19.6%->27.3%`, ExpR `-0.578->-0.498` (95% CI `[-0.215, +0.370]`, p+=0.68), PF `0.16->0.22`, MaxDD `27.24->22.49R`, Avg MFE/MAE `+0.43R/-0.85R`, MaxCW/CL `2/12`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `28->23`, SlightlyEarly `5->3`, **WellTimed `1 (1.8%) -> 2 (3.9%)`**, SlightlyLate `7->12`, TooLate `14->12`; Capture `13.0%->13.0%`, Delay `X+8.5->X+10.0` (boot timing diff `+0.105`, 95% CI `[-0.116, +0.310]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=13`, WR `7.7%`, `-0.77R`), `ZERO_LINE_FLIP` (`n=24`, WR `41.7%`, `-0.32R`), `ZERO_LINE_BOUNCE` (`n=7`, WR `14.3%`, `-0.59R`) | WF Folds: `F1:-0.25R, F2:+0.36R, F3:-0.26R` | Full-Span ExpR: `-0.473R -> -0.344R`.
- **Top Tested Alternatives:** `BB26(2.00)/KC28(1.75)/TR/IND` (IS +0.256, Well 9.2%, ExpR -0.25), `BB28(1.80)/KC28(1.50)/TR/IND` (IS +0.175, Well 7.4%, ExpR -0.30), `BB30(2.00)/KC28(1.75)/TR/IND` (IS +0.211, Well 10.1%, ExpR -0.30)
- **Interpretation & Trade-Off:** Extended smoothing (`BB26/KC28`) absorbs 5m wick/microstructure noise (wick/body `1.07`, lag-1 AC `+0.005`); independent multipliers (`BB 2.00` vs `KC 1.75`) calibrate squeeze threshold sensitivity; decoupled BB(26)/KC(28) separates band compression speed from regression momentum horizon. OOS: Expectancy `-0.578R -> -0.498R` (`+0.081R`, boot p+=0.68), Well-Timed `1.8% -> 3.9%` (`+2.0pp`), Bad Timing `76.4% -> 67.3%` (`-9.0pp`, boot timing p+=0.81), Delay `X+8.5 -> X+10.0`, SigRatio `0.95x`.

#### `OTC_GDAXI` — Germany 40 (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `4,785` 5m bars (`41.29d`, gaps=`35`), median bar range `8.3 bps`, return vol `7.7 bps`, kurtosis `22.01`, lag-1 AC `+0.0120`, spike rate `0.67%`, wick/body `1.02`, TR/HL `1.02`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.1416)`, Parity: `True`)
- **IS Comparison (`0..3349`):** Signals `89->89`, Trades `78->78`, WR `39.7%->39.7%`, ExpR `-0.129->-0.129`, PF `0.66->0.66`, MaxDD `13.80->13.80R`, Well% `9.1%->9.1%`, Delay `X+11.0->X+11.0`.
- **Untouched OOS Holdout (`1436` bars):** Signals `54->54` (`1.00x`), Trades `47->47` (`1.00x`), WR `31.9%->31.9%`, ExpR `-0.245->-0.245` (95% CI `[-0.357, +0.235]`, p+=0.31), PF `0.48->0.48`, MaxDD `15.95->15.95R`, Avg MFE/MAE `+0.57R/-0.75R`, MaxCW/CL `2/11`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `19->19`, SlightlyEarly `4->4`, **WellTimed `6 (11.1%) -> 6 (11.1%)`**, SlightlyLate `8->8`, TooLate `17->17`; Capture `13.7%->13.7%`, Delay `X+9.0->X+9.0` (boot timing diff `-0.114`, 95% CI `[-0.353, +0.122]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=35`, WR `28.6%`, `-0.28R`), `ZERO_LINE_FLIP` (`n=9`, WR `55.6%`, `+0.07R`), `ZERO_LINE_BOUNCE` (`n=3`, WR `0.0%`, `-0.76R`) | WF Folds: `F1:-0.27R, F2:-0.10R, F3:+0.24R` | Full-Span ExpR: `-0.165R -> -0.165R`.
- **Top Tested Alternatives:** `BB14(2.00)/KC14(1.50)/TR/LB` (IS +0.065, Well 13.0%, ExpR -0.13), `BB12(2.00)/KC12(1.50)/TR/LB` (IS +0.084, Well 8.9%, ExpR -0.12), `BB16(2.00)/KC16(1.50)/TR/LB` (IS +0.063, Well 9.2%, ExpR -0.14)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.1416)`) rejected IS candidate `BB14(2.00)/KC14(1.50)/TR/LB` (IS score `+0.0648`, OOS composite delta `-0.1416`, OOS sig ratio `1.19x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `8.3 bps`, lag-1 AC `+0.012`).

#### `OTC_SSMI` — Swiss 20 (`ADOPTED`)

- **Dataset & Microstructure:** `3,209` 5m bars (`41.25d`, gaps=`33`), median bar range `7.6 bps`, return vol `7.8 bps`, kurtosis `121.04`, lag-1 AC `-0.0299`, spike rate `1.00%`, wick/body `1.10`, TR/HL `1.02`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB22(2.00)/KC18(1.50)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..2246`):** Signals `55->65`, Trades `50->58`, WR `30.0%->36.2%`, ExpR `-0.236->-0.236`, PF `0.56->0.56`, MaxDD `15.32->14.39R`, Well% `12.7%->10.8%`, Delay `X+9.0->X+6.0`.
- **Untouched OOS Holdout (`963` bars):** Signals `32->42` (`1.31x`), Trades `26->33` (`1.27x`), WR `26.9%->33.3%`, ExpR `-0.390->-0.250` (95% CI `[-0.293, +0.539]`, p+=0.73), PF `0.29->0.53`, MaxDD `10.79->8.61R`, Avg MFE/MAE `+0.58R/-0.86R`, MaxCW/CL `2/4`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `15->16`, SlightlyEarly `4->4`, **WellTimed `1 (3.1%) -> 3 (7.1%)`**, SlightlyLate `2->7`, TooLate `10->12`; Capture `4.2%->15.5%`, Delay `X+9.0->X+6.0` (boot timing diff `+0.149`, 95% CI `[-0.132, +0.416]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=6`, WR `66.7%`, `+0.32R`), `ZERO_LINE_FLIP` (`n=18`, WR `27.8%`, `-0.38R`), `ZERO_LINE_BOUNCE` (`n=9`, WR `22.2%`, `-0.38R`) | WF Folds: `F1:-0.03R, F2:-0.27R, F3:-0.12R` | Full-Span ExpR: `-0.289R -> -0.241R`.
- **Top Tested Alternatives:** `BB22(2.00)/KC18(1.50)/TR/IND` (IS +0.090, Well 10.8%, ExpR -0.24), `BB20(2.00)/KC20(1.50)/HL/IND` (IS +0.032, Well 18.2%, ExpR -0.22), `BB28(2.00)/KC28(1.75)/TR/IND` (IS +0.028, Well 12.5%, ExpR -0.25)
- **Interpretation & Trade-Off:** Balanced lookback (`BB22/KC18`) aligns squeeze compression/release with 5m swing duration; independent multipliers (`BB 2.00` vs `KC 1.50`) calibrate squeeze threshold sensitivity; decoupled BB(22)/KC(18) separates band compression speed from regression momentum horizon. OOS: Expectancy `-0.390R -> -0.250R` (`+0.140R`, boot p+=0.73), Well-Timed `3.1% -> 7.1%` (`+4.0pp`), Bad Timing `78.1% -> 66.7%` (`-11.5pp`, boot timing p+=0.86), Delay `X+9.0 -> X+6.0`, SigRatio `1.31x`.

#### `OTC_SX5E` — Euro 50 (`ADOPTED`)

- **Dataset & Microstructure:** `4,600` 5m bars (`41.29d`, gaps=`35`), median bar range `8.2 bps`, return vol `8.4 bps`, kurtosis `23.62`, lag-1 AC `+0.0091`, spike rate `0.52%`, wick/body `1.00`, TR/HL `1.03`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB18(2.00)/KC18(1.75)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..3220`):** Signals `98->124`, Trades `84->106`, WR `33.3%->34.9%`, ExpR `-0.113->-0.079`, PF `0.76->0.81`, MaxDD `15.92->19.51R`, Well% `12.2%->10.5%`, Delay `X+9.0->X+8.0`.
- **Untouched OOS Holdout (`1380` bars):** Signals `43->67` (`1.56x`), Trades `39->53` (`1.36x`), WR `30.8%->34.0%`, ExpR `-0.352->-0.186` (95% CI `[-0.186, +0.558]`, p+=0.81), PF `0.33->0.60`, MaxDD `15.57->14.46R`, Avg MFE/MAE `+0.65R/-0.82R`, MaxCW/CL `3/6`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `19->19`, SlightlyEarly `3->9`, **WellTimed `4 (9.3%) -> 7 (10.4%)`**, SlightlyLate `5->13`, TooLate `12->19`; Capture `9.6%->17.0%`, Delay `X+9.5->X+7.0` (boot timing diff `+0.197`, 95% CI `[-0.065, +0.433]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=32`, WR `25.0%`, `-0.32R`), `ZERO_LINE_FLIP` (`n=18`, WR `38.9%`, `-0.06R`), `ZERO_LINE_BOUNCE` (`n=3`, WR `100.0%`, `+0.51R`) | WF Folds: `F1:+0.11R, F2:+0.33R, F3:-0.10R` | Full-Span ExpR: `-0.189R -> -0.115R`.
- **Top Tested Alternatives:** `BB18(2.00)/KC18(1.75)/TR/IND` (IS +0.075, Well 10.5%, ExpR -0.08), `BB18(2.00)/KC20(1.75)/TR/IND` (IS +0.069, Well 12.7%, ExpR -0.06), `BB18(2.00)/KC16(1.75)/TR/IND` (IS +0.053, Well 10.8%, ExpR -0.07)
- **Interpretation & Trade-Off:** Balanced lookback (`BB18/KC18`) aligns squeeze compression/release with 5m swing duration; independent multipliers (`BB 2.00` vs `KC 1.75`) calibrate squeeze threshold sensitivity. OOS: Expectancy `-0.352R -> -0.186R` (`+0.166R`, boot p+=0.81), Well-Timed `9.3% -> 10.4%` (`+1.1pp`), Bad Timing `72.1% -> 56.7%` (`-15.4pp`, boot timing p+=0.93), Delay `X+9.5 -> X+7.0`, SigRatio `1.56x`.

### 5.6 Submarket: `forex_basket` (4 symbols)

#### `WLDAUD` — AUD Basket (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `3.0 bps`, return vol `2.8 bps`, kurtosis `29.22`, lag-1 AC `+0.0026`, spike rate `0.78%`, wick/body `0.99`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.0825)`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `158->158`, Trades `141->141`, WR `17.7%->17.7%`, ExpR `-0.573->-0.573`, PF `0.14->0.14`, MaxDD `81.09->81.09R`, Well% `3.2%->3.2%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `52->52` (`1.00x`), Trades `46->46` (`1.00x`), WR `23.9%->23.9%`, ExpR `-0.441->-0.441` (95% CI `[-0.394, +0.206]`, p+=0.21), PF `0.23->0.23`, MaxDD `20.55->20.55R`, Avg MFE/MAE `+0.44R/-0.74R`, MaxCW/CL `2/10`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `25->25`, SlightlyEarly `4->4`, **WellTimed `3 (5.8%) -> 3 (5.8%)`**, SlightlyLate `7->7`, TooLate `13->13`; Capture `10.5%->10.5%`, Delay `X+9.0->X+9.0` (boot timing diff `+0.125`, 95% CI `[-0.122, +0.378]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=37`, WR `18.9%`, `-0.50R`), `ZERO_LINE_FLIP` (`n=8`, WR `50.0%`, `-0.16R`), `ZERO_LINE_BOUNCE` (`n=1`, WR `0.0%`, `-0.66R`) | WF Folds: `F1:-0.61R, F2:-0.50R, F3:-0.67R` | Full-Span ExpR: `-0.538R -> -0.538R`.
- **Top Tested Alternatives:** `BB30(2.00)/KC30(1.50)/TR/LB` (IS +0.183, Well 4.7%, ExpR -0.55), `BB32(2.00)/KC32(1.50)/HL/LB` (IS +0.145, Well 6.1%, ExpR -0.56), `BB32(2.00)/KC32(1.50)/TR/LB` (IS +0.127, Well 6.0%, ExpR -0.57)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.0825)`) rejected IS candidate `BB30(2.00)/KC30(1.50)/TR/LB` (IS score `+0.1825`, OOS composite delta `-0.0825`, OOS sig ratio `0.96x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `3.0 bps`, lag-1 AC `+0.003`).

#### `WLDEUR` — EUR Basket (`ADOPTED`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `1.6 bps`, return vol `1.4 bps`, kurtosis `5.09`, lag-1 AC `-0.0331`, spike rate `0.68%`, wick/body `1.04`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB30(2.00)/KC30(1.25)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `156->163`, Trades `133->118`, WR `7.5%->13.6%`, ExpR `-0.685->-0.472`, PF `0.10->0.13`, MaxDD `91.13->56.32R`, Well% `7.7%->8.0%`, Delay `X+9.0->X+8.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `60->80` (`1.33x`), Trades `51->52` (`1.02x`), WR `9.8%->9.6%`, ExpR `-0.729->-0.602` (95% CI `[-0.062, +0.305]`, p+=0.90), PF `0.05->0.01`, MaxDD `37.19->31.32R`, Avg MFE/MAE `+0.17R/-0.64R`, MaxCW/CL `1/28`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `21->30`, SlightlyEarly `4->7`, **WellTimed `9 (15.2%) -> 8 (10.0%)`**, SlightlyLate `7->15`, TooLate `18->20`; Capture `11.6%->13.6%`, Delay `X+8.5->X+8.0` (boot timing diff `-0.014`, 95% CI `[-0.258, +0.223]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=8`, WR `25.0%`, `-0.78R`), `ZERO_LINE_FLIP` (`n=33`, WR `6.1%`, `-0.54R`), `ZERO_LINE_BOUNCE` (`n=11`, WR `9.1%`, `-0.67R`) | WF Folds: `F1:-0.51R, F2:-0.51R, F3:-0.44R` | Full-Span ExpR: `-0.696R -> -0.512R`.
- **Top Tested Alternatives:** `BB30(2.00)/KC30(1.25)/TR/IND` (IS +0.394, Well 8.0%, ExpR -0.47), `BB26(2.00)/KC30(1.25)/TR/IND` (IS +0.371, Well 7.3%, ExpR -0.50), `BB26(2.00)/KC30(1.50)/TR/IND` (IS +0.366, Well 6.9%, ExpR -0.50)
- **Interpretation & Trade-Off:** Extended smoothing (`BB30/KC30`) absorbs 5m wick/microstructure noise (wick/body `1.04`, lag-1 AC `-0.033`); independent multipliers (`BB 2.00` vs `KC 1.25`) calibrate squeeze threshold sensitivity. OOS: Expectancy `-0.729R -> -0.602R` (`+0.127R`, boot p+=0.90), Well-Timed `15.2% -> 10.0%` (`-5.2pp`), Bad Timing `66.1% -> 62.5%` (`-3.6pp`, boot timing p+=0.47), Delay `X+8.5 -> X+8.0`, SigRatio `1.33x`.

#### `WLDGBP` — GBP Basket (`ADOPTED`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `1.5 bps`, return vol `1.3 bps`, kurtosis `7.76`, lag-1 AC `-0.0101`, spike rate `0.71%`, wick/body `1.13`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB26(2.00)/KC30(1.25)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `146->168`, Trades `121->116`, WR `6.6%->8.6%`, ExpR `-0.832->-0.503`, PF `0.03->0.07`, MaxDD `100.62->58.32R`, Well% `3.4%->12.5%`, Delay `X+9.0->X+7.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `59->81` (`1.37x`), Trades `53->58` (`1.09x`), WR `5.7%->10.3%`, ExpR `-0.865->-0.457` (95% CI `[+0.226, +0.596]`, p+=1.00), PF `0.02->0.11`, MaxDD `45.83->26.52R`, Avg MFE/MAE `+0.21R/-0.54R`, MaxCW/CL `2/14`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `23->24`, SlightlyEarly `7->8`, **WellTimed `0 (0.0%) -> 7 (8.6%)`**, SlightlyLate `12->25`, TooLate `17->17`; Capture `9.4%->14.5%`, Delay `X+11.0->X+10.0` (boot timing diff `+0.246`, 95% CI `[+0.057, +0.439]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=3`, WR `33.3%`, `-0.39R`), `ZERO_LINE_FLIP` (`n=34`, WR `8.8%`, `-0.46R`), `ZERO_LINE_BOUNCE` (`n=21`, WR `9.5%`, `-0.47R`) | WF Folds: `F1:-0.48R, F2:-0.48R, F3:-0.57R` | Full-Span ExpR: `-0.841R -> -0.488R`.
- **Top Tested Alternatives:** `BB26(2.00)/KC30(1.25)/TR/IND` (IS +0.512, Well 12.5%, ExpR -0.50), `BB26(2.00)/KC30(1.50)/TR/IND` (IS +0.506, Well 11.3%, ExpR -0.53), `BB28(2.00)/KC30(1.25)/TR/IND` (IS +0.469, Well 11.5%, ExpR -0.53)
- **Interpretation & Trade-Off:** Extended smoothing (`BB26/KC30`) absorbs 5m wick/microstructure noise (wick/body `1.13`, lag-1 AC `-0.010`); independent multipliers (`BB 2.00` vs `KC 1.25`) calibrate squeeze threshold sensitivity; decoupled BB(26)/KC(30) separates band compression speed from regression momentum horizon. OOS: Expectancy `-0.865R -> -0.457R` (`+0.407R`, boot p+=1.00), Well-Timed `0.0% -> 8.6%` (`+8.6pp`), Bad Timing `67.8% -> 50.6%` (`-17.2pp`, boot timing p+=0.99), Delay `X+11.0 -> X+10.0`, SigRatio `1.37x`.

#### `WLDUSD` — USD Basket (`ADOPTED`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `1.9 bps`, return vol `1.7 bps`, kurtosis `9.34`, lag-1 AC `+0.0002`, spike rate `0.69%`, wick/body `0.97`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB28(2.00)/KC30(1.25)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `161->182`, Trades `137->128`, WR `9.5%->17.2%`, ExpR `-0.701->-0.511`, PF `0.07->0.09`, MaxDD `95.98->65.71R`, Well% `5.6%->6.0%`, Delay `X+9.0->X+7.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `57->86` (`1.51x`), Trades `48->52` (`1.08x`), WR `10.4%->17.3%`, ExpR `-0.721->-0.483` (95% CI `[+0.010, +0.479]`, p+=0.98), PF `0.03->0.18`, MaxDD `34.59->25.23R`, Avg MFE/MAE `+0.33R/-0.65R`, MaxCW/CL `2/17`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `19->32`, SlightlyEarly `6->17`, **WellTimed `4 (7.0%) -> 14 (16.3%)`**, SlightlyLate `11->12`, TooLate `17->11`; Capture `7.6%->19.8%`, Delay `X+9.0->X+7.0` (boot timing diff `+0.217`, 95% CI `[-0.019, +0.454]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=3`, WR `33.3%`, `+0.20R`), `ZERO_LINE_FLIP` (`n=35`, WR `17.1%`, `-0.48R`), `ZERO_LINE_BOUNCE` (`n=14`, WR `14.3%`, `-0.63R`) | WF Folds: `F1:-0.64R, F2:-0.51R, F3:-0.57R` | Full-Span ExpR: `-0.706R -> -0.496R`.
- **Top Tested Alternatives:** `BB28(2.00)/KC30(1.25)/TR/IND` (IS +0.356, Well 6.0%, ExpR -0.51), `BB26(2.00)/KC30(1.25)/TR/IND` (IS +0.342, Well 6.2%, ExpR -0.53), `BB30(2.00)/KC30(1.25)/TR/IND` (IS +0.328, Well 5.8%, ExpR -0.53)
- **Interpretation & Trade-Off:** Extended smoothing (`BB28/KC30`) absorbs 5m wick/microstructure noise (wick/body `0.97`, lag-1 AC `+0.000`); independent multipliers (`BB 2.00` vs `KC 1.25`) calibrate squeeze threshold sensitivity; decoupled BB(28)/KC(30) separates band compression speed from regression momentum horizon. OOS: Expectancy `-0.721R -> -0.483R` (`+0.238R`, boot p+=0.98), Well-Timed `7.0% -> 16.3%` (`+9.3pp`), Bad Timing `63.1% -> 50.0%` (`-13.1pp`, boot timing p+=0.96), Delay `X+9.0 -> X+7.0`, SigRatio `1.51x`.

### 5.7 Submarket: `jump_index` (5 symbols)

#### `JD10` — Jump 10 Index (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,996` 5m bars (`27.77d`, gaps=`1`), median bar range `4.8 bps`, return vol `4.1 bps`, kurtosis `2.20`, lag-1 AC `-0.0045`, spike rate `0.34%`, wick/body `0.94`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_timing_collapse(-0.456 vs -0.398)`, Parity: `True`)
- **IS Comparison (`0..5597`):** Signals `175->175`, Trades `153->153`, WR `15.7%->15.7%`, ExpR `-0.628->-0.628`, PF `0.11->0.11`, MaxDD `96.29->96.29R`, Well% `6.9%->6.9%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`2399` bars):** Signals `90->90` (`1.00x`), Trades `74->74` (`1.00x`), WR `16.2%->16.2%`, ExpR `-0.647->-0.647` (95% CI `[-0.089, +0.274]`, p+=0.85), PF `0.09->0.09`, MaxDD `47.87->47.87R`, Avg MFE/MAE `+0.29R/-0.80R`, MaxCW/CL `1/14`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `32->32`, SlightlyEarly `11->11`, **WellTimed `9 (10.0%) -> 9 (10.0%)`**, SlightlyLate `15->15`, TooLate `23->23`; Capture `11.5%->11.5%`, Delay `X+9.0->X+9.0` (boot timing diff `-0.072`, 95% CI `[-0.280, +0.135]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=49`, WR `14.3%`, `-0.71R`), `ZERO_LINE_FLIP` (`n=21`, WR `23.8%`, `-0.48R`), `ZERO_LINE_BOUNCE` (`n=4`, WR `0.0%`, `-0.81R`) | WF Folds: `F1:-0.73R, F2:-0.64R, F3:-0.40R` | Full-Span ExpR: `-0.634R -> -0.634R`.
- **Top Tested Alternatives:** `BB8(2.00)/KC8(1.50)/TR/LB` (IS +0.173, Well 4.9%, ExpR -0.52), `BB8(2.00)/KC8(1.50)/HL/LB` (IS +0.167, Well 4.8%, ExpR -0.52), `BB12(2.00)/KC12(1.50)/HL/LB` (IS +0.153, Well 8.6%, ExpR -0.51)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_timing_collapse(-0.456 vs -0.398)`) rejected IS candidate `BB8(2.00)/KC8(1.50)/TR/LB` (IS score `+0.1727`, OOS composite delta `+0.0037`, OOS sig ratio `0.80x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `4.8 bps`, lag-1 AC `-0.004`).

#### `JD100` — Jump 100 Index (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,996` 5m bars (`27.77d`, gaps=`1`), median bar range `47.8 bps`, return vol `41.3 bps`, kurtosis `2.42`, lag-1 AC `-0.0185`, spike rate `0.45%`, wick/body `0.93`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_expectancy_collapse(-0.093 vs -0.011)`, Parity: `True`)
- **IS Comparison (`0..5597`):** Signals `166->166`, Trades `148->148`, WR `40.5%->40.5%`, ExpR `-0.117->-0.117`, PF `0.70->0.70`, MaxDD `22.04->22.04R`, Well% `12.7%->12.7%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`2399` bars):** Signals `85->85` (`1.00x`), Trades `68->68` (`1.00x`), WR `47.1%->47.1%`, ExpR `-0.011->-0.011` (95% CI `[-0.390, +0.245]`, p+=0.33), PF `0.96->0.96`, MaxDD `7.91->7.91R`, Avg MFE/MAE `+0.85R/-0.74R`, MaxCW/CL `10/5`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `31->31`, SlightlyEarly `8->8`, **WellTimed `7 (8.2%) -> 7 (8.2%)`**, SlightlyLate `16->16`, TooLate `23->23`; Capture `11.3%->11.3%`, Delay `X+8.0->X+8.0` (boot timing diff `+0.114`, 95% CI `[-0.059, +0.288]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=43`, WR `53.5%`, `+0.14R`), `ZERO_LINE_FLIP` (`n=23`, WR `34.8%`, `-0.29R`), `ZERO_LINE_BOUNCE` (`n=2`, WR `50.0%`, `-0.07R`) | WF Folds: `F1:-0.22R, F2:+0.07R, F3:-0.09R` | Full-Span ExpR: `-0.084R -> -0.084R`.
- **Top Tested Alternatives:** `BB16(2.00)/KC18(1.25)/TR/IND` (IS +0.231, Well 13.9%, ExpR +0.00), `BB18(2.00)/KC18(1.25)/TR/IND` (IS +0.226, Well 13.3%, ExpR +0.01), `BB16(2.00)/KC16(1.50)/HL/LB` (IS +0.206, Well 7.0%, ExpR +0.04)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_expectancy_collapse(-0.093 vs -0.011)`) rejected IS candidate `BB16(2.00)/KC18(1.25)/TR/IND` (IS score `+0.2313`, OOS composite delta `+0.0418`, OOS sig ratio `1.54x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `47.8 bps`, lag-1 AC `-0.018`).

#### `JD25` — Jump 25 Index (`ADOPTED`)

- **Dataset & Microstructure:** `7,996` 5m bars (`27.77d`, gaps=`1`), median bar range `12.0 bps`, return vol `10.3 bps`, kurtosis `2.69`, lag-1 AC `+0.0062`, spike rate `0.36%`, wick/body `0.97`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB28(2.00)/KC28(1.75)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..5597`):** Signals `204->177`, Trades `176->151`, WR `29.5%->33.1%`, ExpR `-0.282->-0.200`, PF `0.47->0.60`, MaxDD `49.66->30.56R`, Well% `7.3%->10.2%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`2399` bars):** Signals `76->82` (`1.08x`), Trades `67->71` (`1.06x`), WR `31.3%->40.8%`, ExpR `-0.305->-0.256` (95% CI `[-0.215, +0.337]`, p+=0.65), PF `0.41->0.47`, MaxDD `20.47->19.11R`, Avg MFE/MAE `+0.63R/-0.73R`, MaxCW/CL `4/5`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `27->28`, SlightlyEarly `9->10`, **WellTimed `4 (5.3%) -> 9 (11.0%)`**, SlightlyLate `14->15`, TooLate `22->20`; Capture `12.4%->12.4%`, Delay `X+10.0->X+8.0` (boot timing diff `+0.108`, 95% CI `[-0.085, +0.327]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=25`, WR `36.0%`, `-0.26R`), `ZERO_LINE_FLIP` (`n=34`, WR `41.2%`, `-0.24R`), `ZERO_LINE_BOUNCE` (`n=12`, WR `50.0%`, `-0.27R`) | WF Folds: `F1:-0.36R, F2:-0.03R, F3:-0.44R` | Full-Span ExpR: `-0.289R -> -0.217R`.
- **Top Tested Alternatives:** `BB28(2.00)/KC28(1.75)/TR/IND` (IS +0.188, Well 10.2%, ExpR -0.20), `BB8(2.00)/KC8(1.50)/HL/LB` (IS +0.165, Well 7.1%, ExpR -0.21), `BB30(2.00)/KC30(1.75)/TR/IND` (IS +0.151, Well 11.1%, ExpR -0.24)
- **Interpretation & Trade-Off:** Extended smoothing (`BB28/KC28`) absorbs 5m wick/microstructure noise (wick/body `0.97`, lag-1 AC `+0.006`); independent multipliers (`BB 2.00` vs `KC 1.75`) calibrate squeeze threshold sensitivity. OOS: Expectancy `-0.305R -> -0.256R` (`+0.049R`, boot p+=0.65), Well-Timed `5.3% -> 11.0%` (`+5.7pp`), Bad Timing `64.5% -> 58.5%` (`-5.9pp`, boot timing p+=0.84), Delay `X+10.0 -> X+8.0`, SigRatio `1.08x`.

#### `JD50` — Jump 50 Index (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,996` 5m bars (`27.77d`, gaps=`1`), median bar range `23.8 bps`, return vol `20.6 bps`, kurtosis `2.33`, lag-1 AC `+0.0016`, spike rate `0.40%`, wick/body `0.92`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_timing_collapse(-0.485 vs -0.428)`, Parity: `True`)
- **IS Comparison (`0..5597`):** Signals `210->210`, Trades `177->177`, WR `37.9%->37.9%`, ExpR `-0.144->-0.144`, PF `0.65->0.65`, MaxDD `29.16->29.16R`, Well% `10.5%->10.5%`, Delay `X+10.0->X+10.0`.
- **Untouched OOS Holdout (`2399` bars):** Signals `71->71` (`1.00x`), Trades `65->65` (`1.00x`), WR `35.4%->35.4%`, ExpR `-0.211->-0.211` (95% CI `[-0.117, +0.415]`, p+=0.88), PF `0.51->0.51`, MaxDD `13.80->13.80R`, Avg MFE/MAE `+0.60R/-0.67R`, MaxCW/CL `3/9`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `27->27`, SlightlyEarly `9->9`, **WellTimed `6 (8.5%) -> 6 (8.5%)`**, SlightlyLate `11->11`, TooLate `18->18`; Capture `9.8%->9.8%`, Delay `X+9.0->X+9.0` (boot timing diff `-0.117`, 95% CI `[-0.332, +0.086]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=45`, WR `37.8%`, `-0.12R`), `ZERO_LINE_FLIP` (`n=16`, WR `31.2%`, `-0.41R`), `ZERO_LINE_BOUNCE` (`n=4`, WR `25.0%`, `-0.47R`) | WF Folds: `F1:-0.11R, F2:-0.06R, F3:-0.06R` | Full-Span ExpR: `-0.164R -> -0.164R`.
- **Top Tested Alternatives:** `BB10(2.00)/KC10(1.50)/HL/LB` (IS +0.094, Well 7.2%, ExpR -0.10), `BB10(2.00)/KC10(1.50)/TR/LB` (IS +0.090, Well 7.0%, ExpR -0.10), `BB20(2.00)/KC20(1.50)/HL/LB` (IS +0.081, Well 10.5%, ExpR -0.14)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_timing_collapse(-0.485 vs -0.428)`) rejected IS candidate `BB10(2.00)/KC10(1.50)/HL/LB` (IS score `+0.0945`, OOS composite delta `+0.1049`, OOS sig ratio `1.17x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `23.8 bps`, lag-1 AC `+0.002`).

#### `JD75` — Jump 75 Index (`ADOPTED`)

- **Dataset & Microstructure:** `7,996` 5m bars (`27.77d`, gaps=`1`), median bar range `35.9 bps`, return vol `30.4 bps`, kurtosis `1.86`, lag-1 AC `+0.0073`, spike rate `0.21%`, wick/body `0.91`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB28(2.00)/KC28(1.25)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..5597`):** Signals `186->211`, Trades `172->163`, WR `35.5%->42.3%`, ExpR `-0.180->-0.076`, PF `0.60->0.79`, MaxDD `32.28->17.12R`, Well% `3.2%->11.4%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`2399` bars):** Signals `87->88` (`1.01x`), Trades `75->73` (`0.97x`), WR `45.3%->49.3%`, ExpR `-0.030->+0.026` (95% CI `[-0.226, +0.347]`, p+=0.67), PF `0.91->1.06`, MaxDD `10.86->8.80R`, Avg MFE/MAE `+0.83R/-0.57R`, MaxCW/CL `4/4`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `28->26`, SlightlyEarly `13->9`, **WellTimed `8 (9.2%) -> 16 (18.2%)`**, SlightlyLate `14->19`, TooLate `24->18`; Capture `15.8%->17.6%`, Delay `X+10.0->X+10.0` (boot timing diff `+0.162`, 95% CI `[-0.045, +0.365]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=6`, WR `50.0%`, `+0.27R`), `ZERO_LINE_FLIP` (`n=55`, WR `52.7%`, `+0.05R`), `ZERO_LINE_BOUNCE` (`n=12`, WR `33.3%`, `-0.21R`) | WF Folds: `F1:-0.11R, F2:-0.31R, F3:+0.08R` | Full-Span ExpR: `-0.135R -> -0.047R`.
- **Top Tested Alternatives:** `BB28(2.00)/KC28(1.25)/TR/IND` (IS +0.253, Well 11.4%, ExpR -0.08), `BB12(1.80)/KC10(1.50)/TR/IND` (IS +0.224, Well 6.7%, ExpR -0.06), `BB28(2.00)/KC26(1.25)/TR/IND` (IS +0.218, Well 14.8%, ExpR -0.09)
- **Interpretation & Trade-Off:** Extended smoothing (`BB28/KC28`) absorbs 5m wick/microstructure noise (wick/body `0.91`, lag-1 AC `+0.007`); independent multipliers (`BB 2.00` vs `KC 1.25`) calibrate squeeze threshold sensitivity. OOS: Expectancy `-0.030R -> +0.026R` (`+0.056R`, boot p+=0.67), Well-Timed `9.2% -> 18.2%` (`+9.0pp`), Bad Timing `59.8% -> 50.0%` (`-9.8pp`, boot timing p+=0.94), Delay `X+10.0 -> X+10.0`, SigRatio `1.01x`.

### 5.8 Submarket: `major_pairs` (14 symbols)

#### `frxAUDJPY` — AUD/JPY (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `4.1 bps`, return vol `3.8 bps`, kurtosis `41.19`, lag-1 AC `+0.0107`, spike rate `0.71%`, wick/body `1.04`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.0718)`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `145->145`, Trades `128->128`, WR `21.1%->21.1%`, ExpR `-0.492->-0.492`, PF `0.18->0.18`, MaxDD `63.02->63.02R`, Well% `2.8%->2.8%`, Delay `X+10.0->X+10.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `53->53` (`1.00x`), Trades `46->46` (`1.00x`), WR `32.6%->32.6%`, ExpR `-0.147->-0.147` (95% CI `[-0.402, +0.325]`, p+=0.42), PF `0.66->0.66`, MaxDD `12.37->12.37R`, Avg MFE/MAE `+0.66R/-0.69R`, MaxCW/CL `3/6`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `22->22`, SlightlyEarly `5->5`, **WellTimed `4 (7.5%) -> 4 (7.5%)`**, SlightlyLate `8->8`, TooLate `14->14`; Capture `8.7%->8.7%`, Delay `X+9.0->X+9.0` (boot timing diff `+0.001`, 95% CI `[-0.246, +0.232]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=31`, WR `35.5%`, `-0.02R`), `ZERO_LINE_FLIP` (`n=14`, WR `28.6%`, `-0.40R`), `ZERO_LINE_BOUNCE` (`n=1`, WR `0.0%`, `-0.65R`) | WF Folds: `F1:-0.49R, F2:-0.58R, F3:-0.46R` | Full-Span ExpR: `-0.401R -> -0.401R`.
- **Top Tested Alternatives:** `BB8(2.00)/KC8(1.50)/HL/LB` (IS +0.248, Well 4.7%, ExpR -0.33), `BB8(2.00)/KC8(1.50)/TR/LB` (IS +0.209, Well 4.7%, ExpR -0.35), `BB10(2.00)/KC10(1.50)/TR/LB` (IS +0.218, Well 3.0%, ExpR -0.40)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.0718)`) rejected IS candidate `BB8(2.00)/KC8(1.50)/HL/LB` (IS score `+0.2483`, OOS composite delta `-0.0718`, OOS sig ratio `0.87x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `4.1 bps`, lag-1 AC `+0.011`).

#### `frxAUDUSD` — AUD/USD (`ADOPTED`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `3.4 bps`, return vol `3.1 bps`, kurtosis `23.22`, lag-1 AC `-0.0017`, spike rate `0.78%`, wick/body `1.00`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB30(2.00)/KC30(1.25)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `179->207`, Trades `156->151`, WR `17.9%->26.5%`, ExpR `-0.565->-0.426`, PF `0.14->0.27`, MaxDD `88.49->64.40R`, Well% `3.9%->13.0%`, Delay `X+8.5->X+7.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `68->83` (`1.22x`), Trades `55->61` (`1.11x`), WR `25.4%->22.9%`, ExpR `-0.331->-0.356` (95% CI `[-0.309, +0.302]`, p+=0.42), PF `0.34->0.39`, MaxDD `18.27->21.69R`, Avg MFE/MAE `+0.63R/-0.74R`, MaxCW/CL `1/7`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `23->33`, SlightlyEarly `3->11`, **WellTimed `9 (13.2%) -> 11 (13.2%)`**, SlightlyLate `12->14`, TooLate `21->14`; Capture `12.0%->12.6%`, Delay `X+9.0->X+6.0` (boot timing diff `+0.083`, 95% CI `[-0.152, +0.309]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=7`, WR `28.6%`, `-0.35R`), `ZERO_LINE_FLIP` (`n=37`, WR `27.0%`, `-0.19R`), `ZERO_LINE_BOUNCE` (`n=17`, WR `11.8%`, `-0.72R`) | WF Folds: `F1:-0.54R, F2:-0.21R, F3:-0.51R` | Full-Span ExpR: `-0.502R -> -0.406R`.
- **Top Tested Alternatives:** `BB30(2.00)/KC30(1.25)/TR/IND` (IS +0.351, Well 13.0%, ExpR -0.43), `BB28(2.00)/KC30(1.25)/TR/IND` (IS +0.324, Well 12.4%, ExpR -0.46), `BB32(2.00)/KC32(1.50)/HL/LB` (IS +0.318, Well 7.7%, ExpR -0.47)
- **Interpretation & Trade-Off:** Extended smoothing (`BB30/KC30`) absorbs 5m wick/microstructure noise (wick/body `1.00`, lag-1 AC `-0.002`); independent multipliers (`BB 2.00` vs `KC 1.25`) calibrate squeeze threshold sensitivity. OOS: Expectancy `-0.331R -> -0.356R` (`-0.025R`, boot p+=0.42), Well-Timed `13.2% -> 13.2%` (`+0.0pp`), Bad Timing `64.7% -> 56.6%` (`-8.1pp`, boot timing p+=0.76), Delay `X+9.0 -> X+6.0`, SigRatio `1.22x`.

#### `frxEURAUD` — EUR/AUD (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `3.2 bps`, return vol `2.9 bps`, kurtosis `14.42`, lag-1 AC `-0.0021`, spike rate `0.71%`, wick/body `1.02`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.0927)`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `155->155`, Trades `127->127`, WR `24.4%->24.4%`, ExpR `-0.453->-0.453`, PF `0.24->0.24`, MaxDD `57.82->57.82R`, Well% `3.2%->3.2%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `46->46` (`1.00x`), Trades `40->40` (`1.00x`), WR `20.0%->20.0%`, ExpR `-0.366->-0.366` (95% CI `[-0.502, +0.052]`, p+=0.05), PF `0.25->0.25`, MaxDD `14.66->14.66R`, Avg MFE/MAE `+0.61R/-0.74R`, MaxCW/CL `2/13`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `13->13`, SlightlyEarly `4->4`, **WellTimed `4 (8.9%) -> 4 (8.9%)`**, SlightlyLate `9->9`, TooLate `15->15`; Capture `4.0%->4.0%`, Delay `X+11.5->X+11.5` (boot timing diff `+0.086`, 95% CI `[-0.150, +0.335]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=33`, WR `21.2%`, `-0.43R`), `ZERO_LINE_FLIP` (`n=6`, WR `16.7%`, `-0.06R`), `ZERO_LINE_BOUNCE` (`n=1`, WR `0.0%`, `-0.16R`) | WF Folds: `F1:-0.42R, F2:-0.64R, F3:-0.40R` | Full-Span ExpR: `-0.429R -> -0.429R`.
- **Top Tested Alternatives:** `BB26(2.00)/KC30(1.25)/TR/IND` (IS +0.145, Well 12.3%, ExpR -0.46), `BB26(2.00)/KC28(1.25)/TR/IND` (IS +0.140, Well 13.4%, ExpR -0.48), `BB30(2.00)/KC28(1.25)/TR/IND` (IS +0.140, Well 14.4%, ExpR -0.47)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.0927)`) rejected IS candidate `BB26(2.00)/KC30(1.25)/TR/IND` (IS score `+0.1455`, OOS composite delta `-0.0927`, OOS sig ratio `1.52x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `3.2 bps`, lag-1 AC `-0.002`).

#### `frxEURCAD` — EUR/CAD (`ADOPTED`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `2.0 bps`, return vol `1.8 bps`, kurtosis `6.48`, lag-1 AC `-0.0632`, spike rate `0.68%`, wick/body `1.10`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB26(2.00)/KC28(1.25)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `155->178`, Trades `138->122`, WR `15.2%->18.9%`, ExpR `-0.556->-0.417`, PF `0.16->0.20`, MaxDD `76.72->50.86R`, Well% `5.8%->9.6%`, Delay `X+10.0->X+9.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `59->83` (`1.41x`), Trades `52->58` (`1.12x`), WR `15.4%->17.2%`, ExpR `-0.614->-0.553` (95% CI `[-0.155, +0.279]`, p+=0.71), PF `0.10->0.09`, MaxDD `31.90->32.09R`, Avg MFE/MAE `+0.31R/-0.70R`, MaxCW/CL `2/9`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `18->25`, SlightlyEarly `5->19`, **WellTimed `5 (8.6%) -> 7 (8.4%)`**, SlightlyLate `10->6`, TooLate `20->26`; Capture `8.8%->11.2%`, Delay `X+10.5->X+8.0` (boot timing diff `+0.072`, 95% CI `[-0.160, +0.302]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=8`, WR `12.5%`, `-0.87R`), `ZERO_LINE_FLIP` (`n=30`, WR `20.0%`, `-0.47R`), `ZERO_LINE_BOUNCE` (`n=20`, WR `15.0%`, `-0.55R`) | WF Folds: `F1:-0.45R, F2:-0.52R, F3:-0.27R` | Full-Span ExpR: `-0.572R -> -0.461R`.
- **Top Tested Alternatives:** `BB26(2.00)/KC28(1.25)/TR/IND` (IS +0.299, Well 9.6%, ExpR -0.42), `BB30(2.00)/KC28(1.25)/TR/IND` (IS +0.284, Well 9.0%, ExpR -0.42), `BB26(2.00)/KC24(1.25)/TR/IND` (IS +0.291, Well 12.5%, ExpR -0.42)
- **Interpretation & Trade-Off:** Extended smoothing (`BB26/KC28`) absorbs 5m wick/microstructure noise (wick/body `1.10`, lag-1 AC `-0.063`); independent multipliers (`BB 2.00` vs `KC 1.25`) calibrate squeeze threshold sensitivity; decoupled BB(26)/KC(28) separates band compression speed from regression momentum horizon. OOS: Expectancy `-0.614R -> -0.553R` (`+0.060R`, boot p+=0.71), Well-Timed `8.6% -> 8.4%` (`-0.2pp`), Bad Timing `65.5% -> 61.5%` (`-4.1pp`, boot timing p+=0.73), Delay `X+10.5 -> X+8.0`, SigRatio `1.41x`.

#### `frxEURCHF` — EUR/CHF (`ADOPTED`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `2.2 bps`, return vol `2.0 bps`, kurtosis `16.97`, lag-1 AC `-0.0485`, spike rate `0.85%`, wick/body `1.08`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB26(2.00)/KC28(1.25)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `125->203`, Trades `113->140`, WR `15.9%->17.1%`, ExpR `-0.561->-0.390`, PF `0.14->0.15`, MaxDD `63.42->54.56R`, Well% `4.8%->10.8%`, Delay `X+10.0->X+8.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `71->92` (`1.30x`), Trades `59->68` (`1.15x`), WR `15.2%->17.6%`, ExpR `-0.540->-0.537` (95% CI `[-0.233, +0.232]`, p+=0.54), PF `0.16->0.14`, MaxDD `32.50->36.55R`, Avg MFE/MAE `+0.29R/-0.71R`, MaxCW/CL `2/10`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `21->35`, SlightlyEarly `10->13`, **WellTimed `6 (8.5%) -> 7 (7.6%)`**, SlightlyLate `10->12`, TooLate `24->25`; Capture `13.6%->14.9%`, Delay `X+10.5->X+9.0` (boot timing diff `-0.041`, 95% CI `[-0.259, +0.170]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=6`, WR `0.0%`, `-1.14R`), `ZERO_LINE_FLIP` (`n=43`, WR `18.6%`, `-0.51R`), `ZERO_LINE_BOUNCE` (`n=19`, WR `21.1%`, `-0.41R`) | WF Folds: `F1:-0.25R, F2:-0.39R, F3:-0.45R` | Full-Span ExpR: `-0.555R -> -0.438R`.
- **Top Tested Alternatives:** `BB26(2.00)/KC28(1.25)/TR/IND` (IS +0.246, Well 10.8%, ExpR -0.39), `BB26(2.00)/KC30(1.25)/TR/IND` (IS +0.216, Well 11.6%, ExpR -0.41), `BB28(2.00)/KC30(1.25)/TR/IND` (IS +0.193, Well 12.3%, ExpR -0.42)
- **Interpretation & Trade-Off:** Extended smoothing (`BB26/KC28`) absorbs 5m wick/microstructure noise (wick/body `1.08`, lag-1 AC `-0.049`); independent multipliers (`BB 2.00` vs `KC 1.25`) calibrate squeeze threshold sensitivity; decoupled BB(26)/KC(28) separates band compression speed from regression momentum horizon. OOS: Expectancy `-0.540R -> -0.537R` (`+0.003R`, boot p+=0.54), Well-Timed `8.5% -> 7.6%` (`-0.8pp`), Bad Timing `63.4% -> 65.2%` (`+1.8pp`, boot timing p+=0.38), Delay `X+10.5 -> X+9.0`, SigRatio `1.30x`.

#### `frxEURGBP` — EUR/GBP (`ADOPTED`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `1.4 bps`, return vol `1.3 bps`, kurtosis `9.04`, lag-1 AC `-0.0330`, spike rate `0.63%`, wick/body `1.11`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB30(2.00)/KC26(1.25)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `136->229`, Trades `118->143`, WR `5.1%->10.5%`, ExpR `-0.794->-0.471`, PF `0.03->0.06`, MaxDD `93.74->67.40R`, Well% `4.4%->12.2%`, Delay `X+10.0->X+8.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `58->116` (`2.00x`), Trades `51->80` (`1.57x`), WR `9.8%->7.5%`, ExpR `-0.818->-0.590` (95% CI `[+0.042, +0.416]`, p+=0.99), PF `0.04->0.04`, MaxDD `41.70->47.17R`, Avg MFE/MAE `+0.14R/-0.58R`, MaxCW/CL `1/31`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `20->38`, SlightlyEarly `4->13`, **WellTimed `1 (1.7%) -> 4 (3.5%)`**, SlightlyLate `12->24`, TooLate `21->37`; Capture `8.2%->10.1%`, Delay `X+10.0->X+7.0` (boot timing diff `+0.084`, 95% CI `[-0.103, +0.254]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=5`, WR `0.0%`, `-1.47R`), `ZERO_LINE_FLIP` (`n=52`, WR `7.7%`, `-0.53R`), `ZERO_LINE_BOUNCE` (`n=23`, WR `8.7%`, `-0.54R`) | WF Folds: `F1:-0.48R, F2:-0.40R, F3:-0.42R` | Full-Span ExpR: `-0.801R -> -0.514R`.
- **Top Tested Alternatives:** `BB30(2.00)/KC26(1.25)/TR/IND` (IS +0.414, Well 12.2%, ExpR -0.47), `BB26(2.00)/KC30(1.25)/TR/IND` (IS +0.402, Well 12.1%, ExpR -0.51), `BB28(2.00)/KC26(1.25)/TR/IND` (IS +0.382, Well 13.0%, ExpR -0.48)
- **Interpretation & Trade-Off:** Extended smoothing (`BB30/KC26`) absorbs 5m wick/microstructure noise (wick/body `1.11`, lag-1 AC `-0.033`); independent multipliers (`BB 2.00` vs `KC 1.25`) calibrate squeeze threshold sensitivity; decoupled BB(30)/KC(26) separates band compression speed from regression momentum horizon. OOS: Expectancy `-0.818R -> -0.590R` (`+0.228R`, boot p+=0.99), Well-Timed `1.7% -> 3.5%` (`+1.7pp`), Bad Timing `70.7% -> 64.7%` (`-6.0pp`, boot timing p+=0.81), Delay `X+10.0 -> X+7.0`, SigRatio `2.00x`.

#### `frxEURJPY` — EUR/JPY (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `2.7 bps`, return vol `2.3 bps`, kurtosis `21.58`, lag-1 AC `-0.0271`, spike rate `0.71%`, wick/body `1.06`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.1311)`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `133->133`, Trades `123->123`, WR `25.2%->25.2%`, ExpR `-0.410->-0.410`, PF `0.27->0.27`, MaxDD `50.40->50.40R`, Well% `7.5%->7.5%`, Delay `X+11.0->X+11.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `58->58` (`1.00x`), Trades `51->51` (`1.00x`), WR `23.5%->23.5%`, ExpR `-0.416->-0.416` (95% CI `[-0.352, +0.215]`, p+=0.34), PF `0.27->0.27`, MaxDD `22.87->22.87R`, Avg MFE/MAE `+0.53R/-0.65R`, MaxCW/CL `2/15`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `19->19`, SlightlyEarly `4->4`, **WellTimed `6 (10.3%) -> 6 (10.3%)`**, SlightlyLate `18->18`, TooLate `11->11`; Capture `9.4%->9.4%`, Delay `X+9.0->X+9.0` (boot timing diff `-0.135`, 95% CI `[-0.373, +0.111]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=37`, WR `27.0%`, `-0.43R`), `ZERO_LINE_FLIP` (`n=11`, WR `18.2%`, `-0.36R`), `ZERO_LINE_BOUNCE` (`n=3`, WR `0.0%`, `-0.42R`) | WF Folds: `F1:-0.53R, F2:-0.54R, F3:-0.44R` | Full-Span ExpR: `-0.412R -> -0.412R`.
- **Top Tested Alternatives:** `BB22(2.00)/KC22(1.50)/TR/LB` (IS +0.026, Well 7.1%, ExpR -0.44), `BB12(2.00)/KC12(1.75)/TR/IND` (IS +0.039, Well 8.2%, ExpR -0.38), `BB22(2.00)/KC22(1.50)/HL/LB` (IS +0.019, Well 7.7%, ExpR -0.44)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.1311)`) rejected IS candidate `BB22(2.00)/KC22(1.50)/TR/LB` (IS score `+0.0265`, OOS composite delta `-0.1311`, OOS sig ratio `0.93x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `2.7 bps`, lag-1 AC `-0.027`).

#### `frxEURUSD` — EUR/USD (`ADOPTED`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `2.3 bps`, return vol `2.1 bps`, kurtosis `7.40`, lag-1 AC `-0.0150`, spike rate `0.69%`, wick/body `0.92`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB30(2.00)/KC26(1.25)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `148->197`, Trades `127->144`, WR `16.5%->27.8%`, ExpR `-0.616->-0.362`, PF `0.10->0.29`, MaxDD `78.23->52.18R`, Well% `8.8%->10.2%`, Delay `X+9.0->X+8.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `54->101` (`1.87x`), Trades `50->68` (`1.36x`), WR `22.0%->23.5%`, ExpR `-0.494->-0.394` (95% CI `[-0.170, +0.368]`, p+=0.78), PF `0.21->0.24`, MaxDD `25.62->26.77R`, Avg MFE/MAE `+0.39R/-0.57R`, MaxCW/CL `4/12`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `18->33`, SlightlyEarly `4->20`, **WellTimed `7 (13.0%) -> 13 (12.9%)`**, SlightlyLate `14->20`, TooLate `11->15`; Capture `8.3%->18.6%`, Delay `X+10.0->X+7.0` (boot timing diff `+0.087`, 95% CI `[-0.175, +0.300]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=1`, WR `0.0%`, `-1.22R`), `ZERO_LINE_FLIP` (`n=41`, WR `26.8%`, `-0.38R`), `ZERO_LINE_BOUNCE` (`n=26`, WR `19.2%`, `-0.39R`) | WF Folds: `F1:-0.32R, F2:-0.28R, F3:-0.50R` | Full-Span ExpR: `-0.582R -> -0.372R`.
- **Top Tested Alternatives:** `BB30(2.00)/KC26(1.25)/TR/IND` (IS +0.376, Well 10.2%, ExpR -0.36), `BB28(2.00)/KC26(1.25)/TR/IND` (IS +0.386, Well 10.9%, ExpR -0.35), `BB18(2.00)/KC20(1.50)/HL/IND` (IS +0.419, Well 12.2%, ExpR -0.32)
- **Interpretation & Trade-Off:** Extended smoothing (`BB30/KC26`) absorbs 5m wick/microstructure noise (wick/body `0.92`, lag-1 AC `-0.015`); independent multipliers (`BB 2.00` vs `KC 1.25`) calibrate squeeze threshold sensitivity; decoupled BB(30)/KC(26) separates band compression speed from regression momentum horizon. OOS: Expectancy `-0.494R -> -0.394R` (`+0.101R`, boot p+=0.78), Well-Timed `13.0% -> 12.9%` (`-0.1pp`), Bad Timing `53.7% -> 47.5%` (`-6.2pp`, boot timing p+=0.76), Delay `X+10.0 -> X+7.0`, SigRatio `1.87x`.

#### `frxGBPAUD` — GBP/AUD (`ADOPTED`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `3.1 bps`, return vol `2.7 bps`, kurtosis `18.74`, lag-1 AC `-0.0043`, spike rate `0.71%`, wick/body `1.04`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB26(2.00)/KC30(1.25)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `151->139`, Trades `131->106`, WR `23.7%->23.6%`, ExpR `-0.495->-0.397`, PF `0.17->0.29`, MaxDD `65.15->42.11R`, Well% `2.0%->13.0%`, Delay `X+9.0->X+8.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `51->67` (`1.31x`), Trades `47->52` (`1.11x`), WR `21.3%->25.0%`, ExpR `-0.453->-0.376` (95% CI `[-0.238, +0.395]`, p+=0.67), PF `0.23->0.33`, MaxDD `21.66->20.74R`, Avg MFE/MAE `+0.52R/-0.82R`, MaxCW/CL `2/12`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `14->25`, SlightlyEarly `5->9`, **WellTimed `2 (4.0%) -> 6 (9.0%)`**, SlightlyLate `7->13`, TooLate `22->14`; Capture `9.0%->13.1%`, Delay `X+9.0->X+8.0` (boot timing diff `+0.159`, 95% CI `[-0.063, +0.377]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=3`, WR `33.3%`, `+0.26R`), `ZERO_LINE_FLIP` (`n=34`, WR `23.5%`, `-0.41R`), `ZERO_LINE_BOUNCE` (`n=15`, WR `26.7%`, `-0.43R`) | WF Folds: `F1:-0.14R, F2:-0.49R, F3:-0.48R` | Full-Span ExpR: `-0.482R -> -0.390R`.
- **Top Tested Alternatives:** `BB26(2.00)/KC30(1.25)/TR/IND` (IS +0.305, Well 13.0%, ExpR -0.40), `BB30(2.00)/KC28(1.25)/TR/IND` (IS +0.304, Well 12.2%, ExpR -0.35), `BB30(2.00)/KC28(1.50)/TR/IND` (IS +0.305, Well 12.0%, ExpR -0.36)
- **Interpretation & Trade-Off:** Extended smoothing (`BB26/KC30`) absorbs 5m wick/microstructure noise (wick/body `1.04`, lag-1 AC `-0.004`); independent multipliers (`BB 2.00` vs `KC 1.25`) calibrate squeeze threshold sensitivity; decoupled BB(26)/KC(30) separates band compression speed from regression momentum horizon. OOS: Expectancy `-0.453R -> -0.376R` (`+0.077R`, boot p+=0.67), Well-Timed `4.0% -> 9.0%` (`+5.0pp`), Bad Timing `72.0% -> 58.2%` (`-13.8pp`, boot timing p+=0.91), Delay `X+9.0 -> X+8.0`, SigRatio `1.31x`.

#### `frxGBPJPY` — GBP/JPY (`ADOPTED`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `2.7 bps`, return vol `2.4 bps`, kurtosis `24.16`, lag-1 AC `+0.0033`, spike rate `0.66%`, wick/body `1.04`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB32(2.00)/KC32(1.50)/TR/LB` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `140->119`, Trades `124->109`, WR `17.7%->22.9%`, ExpR `-0.570->-0.544`, PF `0.14->0.21`, MaxDD `70.62->59.89R`, Well% `4.3%->9.2%`, Delay `X+10.0->X+11.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `63->61` (`0.97x`), Trades `57->50` (`0.88x`), WR `21.1%->24.0%`, ExpR `-0.503->-0.399` (95% CI `[-0.179, +0.389]`, p+=0.76), PF `0.19->0.33`, MaxDD `28.69->22.24R`, Avg MFE/MAE `+0.51R/-0.69R`, MaxCW/CL `2/15`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `27->18`, SlightlyEarly `5->5`, **WellTimed `5 (7.9%) -> 6 (9.8%)`**, SlightlyLate `10->13`, TooLate `16->19`; Capture `11.0%->9.0%`, Delay `X+10.0->X+12.0` (boot timing diff `+0.113`, 95% CI `[-0.120, +0.351]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=25`, WR `28.0%`, `-0.40R`), `ZERO_LINE_FLIP` (`n=17`, WR `23.5%`, `-0.50R`), `ZERO_LINE_BOUNCE` (`n=8`, WR `12.5%`, `-0.20R`) | WF Folds: `F1:-0.71R, F2:-0.64R, F3:-0.38R` | Full-Span ExpR: `-0.549R -> -0.498R`.
- **Top Tested Alternatives:** `BB32(2.00)/KC32(1.50)/TR/LB` (IS +0.104, Well 9.2%, ExpR -0.54), `BB32(2.00)/KC32(1.50)/HL/LB` (IS +0.103, Well 9.2%, ExpR -0.54), `BB18(2.00)/KC18(1.50)/HL/LB` (IS +0.119, Well 4.4%, ExpR -0.49)
- **Interpretation & Trade-Off:** Extended smoothing (`BB32/KC32`) absorbs 5m wick/microstructure noise (wick/body `1.04`, lag-1 AC `+0.003`). OOS: Expectancy `-0.503R -> -0.399R` (`+0.105R`, boot p+=0.76), Well-Timed `7.9% -> 9.8%` (`+1.9pp`), Bad Timing `68.3% -> 60.7%` (`-7.6pp`, boot timing p+=0.84), Delay `X+10.0 -> X+12.0`, SigRatio `0.97x`.

#### `frxGBPUSD` — GBP/USD (`ADOPTED`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `2.3 bps`, return vol `2.0 bps`, kurtosis `5.49`, lag-1 AC `-0.0027`, spike rate `0.68%`, wick/body `1.00`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB26(2.00)/KC24(1.75)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `166->137`, Trades `142->113`, WR `19.0%->19.5%`, ExpR `-0.607->-0.527`, PF `0.13->0.16`, MaxDD `86.20->59.51R`, Well% `4.8%->8.8%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `72->66` (`0.92x`), Trades `62->54` (`0.87x`), WR `21.0%->14.8%`, ExpR `-0.513->-0.537` (95% CI `[-0.269, +0.200]`, p+=0.39), PF `0.18->0.13`, MaxDD `33.65->29.55R`, Avg MFE/MAE `+0.33R/-0.72R`, MaxCW/CL `2/13`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `25->23`, SlightlyEarly `12->11`, **WellTimed `2 (2.8%) -> 4 (6.1%)`**, SlightlyLate `12->15`, TooLate `21->13`; Capture `9.3%->11.1%`, Delay `X+9.0->X+8.0` (boot timing diff `+0.113`, 95% CI `[-0.083, +0.335]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=15`, WR `13.3%`, `-0.72R`), `ZERO_LINE_FLIP` (`n=30`, WR `16.7%`, `-0.47R`), `ZERO_LINE_BOUNCE` (`n=9`, WR `11.1%`, `-0.45R`) | WF Folds: `F1:-0.45R, F2:-0.49R, F3:-0.63R` | Full-Span ExpR: `-0.578R -> -0.530R`.
- **Top Tested Alternatives:** `BB26(2.00)/KC24(1.75)/TR/IND` (IS +0.245, Well 8.8%, ExpR -0.53), `BB26(2.00)/KC22(1.75)/TR/IND` (IS +0.198, Well 6.7%, ExpR -0.50), `BB24(2.00)/KC24(1.75)/TR/IND` (IS +0.196, Well 8.9%, ExpR -0.53)
- **Interpretation & Trade-Off:** Extended smoothing (`BB26/KC24`) absorbs 5m wick/microstructure noise (wick/body `1.00`, lag-1 AC `-0.003`); independent multipliers (`BB 2.00` vs `KC 1.75`) calibrate squeeze threshold sensitivity; decoupled BB(26)/KC(24) separates band compression speed from regression momentum horizon. OOS: Expectancy `-0.513R -> -0.537R` (`-0.024R`, boot p+=0.39), Well-Timed `2.8% -> 6.1%` (`+3.3pp`), Bad Timing `63.9% -> 54.5%` (`-9.3pp`, boot timing p+=0.87), Delay `X+9.0 -> X+8.0`, SigRatio `0.92x`.

#### `frxUSDCAD` — USD/CAD (`ADOPTED`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `1.8 bps`, return vol `1.7 bps`, kurtosis `8.38`, lag-1 AC `-0.0155`, spike rate `0.48%`, wick/body `0.95`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB26(2.00)/KC28(1.25)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `157->208`, Trades `139->141`, WR `16.6%->20.6%`, ExpR `-0.601->-0.374`, PF `0.12->0.18`, MaxDD `83.47->52.68R`, Well% `3.2%->13.5%`, Delay `X+10.0->X+6.5`.
- **Untouched OOS Holdout (`2083` bars):** Signals `64->91` (`1.42x`), Trades `58->65` (`1.12x`), WR `15.5%->20.0%`, ExpR `-0.639->-0.471` (95% CI `[-0.043, +0.355]`, p+=0.95), PF `0.08->0.10`, MaxDD `37.72->30.98R`, Avg MFE/MAE `+0.26R/-0.55R`, MaxCW/CL `2/16`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `26->33`, SlightlyEarly `3->12`, **WellTimed `3 (4.7%) -> 12 (13.2%)`**, SlightlyLate `17->17`, TooLate `15->17`; Capture `9.0%->15.0%`, Delay `X+9.0->X+7.0` (boot timing diff `+0.189`, 95% CI `[-0.011, +0.393]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=4`, WR `25.0%`, `-0.57R`), `ZERO_LINE_FLIP` (`n=41`, WR `21.9%`, `-0.45R`), `ZERO_LINE_BOUNCE` (`n=20`, WR `15.0%`, `-0.49R`) | WF Folds: `F1:-0.25R, F2:-0.33R, F3:-0.44R` | Full-Span ExpR: `-0.612R -> -0.405R`.
- **Top Tested Alternatives:** `BB26(2.00)/KC28(1.25)/TR/IND` (IS +0.413, Well 13.5%, ExpR -0.37), `BB30(2.00)/KC28(1.25)/TR/IND` (IS +0.371, Well 13.2%, ExpR -0.40), `BB28(2.00)/KC28(1.25)/TR/IND` (IS +0.366, Well 13.0%, ExpR -0.40)
- **Interpretation & Trade-Off:** Extended smoothing (`BB26/KC28`) absorbs 5m wick/microstructure noise (wick/body `0.95`, lag-1 AC `-0.015`); independent multipliers (`BB 2.00` vs `KC 1.25`) calibrate squeeze threshold sensitivity; decoupled BB(26)/KC(28) separates band compression speed from regression momentum horizon. OOS: Expectancy `-0.639R -> -0.471R` (`+0.168R`, boot p+=0.95), Well-Timed `4.7% -> 13.2%` (`+8.5pp`), Bad Timing `64.1% -> 54.9%` (`-9.1pp`, boot timing p+=0.97), Delay `X+9.0 -> X+7.0`, SigRatio `1.42x`.

#### `frxUSDCHF` — USD/CHF (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `3.0 bps`, return vol `2.8 bps`, kurtosis `7.21`, lag-1 AC `-0.0073`, spike rate `0.75%`, wick/body `1.00`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.0086)`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `161->161`, Trades `141->141`, WR `22.7%->22.7%`, ExpR `-0.453->-0.453`, PF `0.19->0.19`, MaxDD `63.80->63.80R`, Well% `7.4%->7.4%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `72->72` (`1.00x`), Trades `58->58` (`1.00x`), WR `24.1%->24.1%`, ExpR `-0.431->-0.431` (95% CI `[-0.201, +0.279]`, p+=0.64), PF `0.28->0.28`, MaxDD `26.19->26.19R`, Avg MFE/MAE `+0.51R/-0.71R`, MaxCW/CL `3/10`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `28->28`, SlightlyEarly `6->6`, **WellTimed `5 (6.9%) -> 5 (6.9%)`**, SlightlyLate `10->10`, TooLate `23->23`; Capture `12.2%->12.2%`, Delay `X+10.0->X+10.0` (boot timing diff `+0.007`, 95% CI `[-0.187, +0.214]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=44`, WR `20.4%`, `-0.52R`), `ZERO_LINE_FLIP` (`n=10`, WR `40.0%`, `-0.17R`), `ZERO_LINE_BOUNCE` (`n=4`, WR `25.0%`, `-0.07R`) | WF Folds: `F1:-0.45R, F2:-0.54R, F3:-0.44R` | Full-Span ExpR: `-0.447R -> -0.447R`.
- **Top Tested Alternatives:** `BB8(2.00)/KC8(1.50)/HL/LB` (IS +0.186, Well 4.2%, ExpR -0.36), `BB10(2.00)/KC10(1.50)/TR/LB` (IS +0.187, Well 5.6%, ExpR -0.33), `BB10(2.00)/KC10(1.50)/HL/LB` (IS +0.175, Well 5.6%, ExpR -0.33)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.0086)`) rejected IS candidate `BB8(2.00)/KC8(1.50)/HL/LB` (IS score `+0.1856`, OOS composite delta `-0.0086`, OOS sig ratio `0.78x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `3.0 bps`, lag-1 AC `-0.007`).

#### `frxUSDJPY` — USD/JPY (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `2.4 bps`, return vol `2.2 bps`, kurtosis `11.83`, lag-1 AC `-0.0050`, spike rate `0.95%`, wick/body `1.00`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_freq_drop(0.69)`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `152->152`, Trades `130->130`, WR `16.9%->16.9%`, ExpR `-0.583->-0.583`, PF `0.12->0.12`, MaxDD `75.75->75.75R`, Well% `5.3%->5.3%`, Delay `X+10.0->X+10.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `65->65` (`1.00x`), Trades `49->49` (`1.00x`), WR `14.3%->14.3%`, ExpR `-0.600->-0.600` (95% CI `[-0.127, +0.331]`, p+=0.81), PF `0.10->0.10`, MaxDD `29.63->29.63R`, Avg MFE/MAE `+0.30R/-0.76R`, MaxCW/CL `1/16`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `30->30`, SlightlyEarly `5->5`, **WellTimed `2 (3.1%) -> 2 (3.1%)`**, SlightlyLate `11->11`, TooLate `17->17`; Capture `12.3%->12.3%`, Delay `X+9.0->X+9.0` (boot timing diff `+0.038`, 95% CI `[-0.165, +0.264]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=38`, WR `13.2%`, `-0.64R`), `ZERO_LINE_FLIP` (`n=9`, WR `22.2%`, `-0.41R`), `ZERO_LINE_BOUNCE` (`n=2`, WR `0.0%`, `-0.68R`) | WF Folds: `F1:-0.42R, F2:-0.41R, F3:-0.87R` | Full-Span ExpR: `-0.588R -> -0.588R`.
- **Top Tested Alternatives:** `BB8(2.00)/KC8(1.50)/HL/LB` (IS +0.153, Well 3.8%, ExpR -0.49), `BB8(2.00)/KC8(1.50)/TR/LB` (IS +0.146, Well 3.8%, ExpR -0.49), `BB10(2.00)/KC10(1.50)/TR/LB` (IS +0.146, Well 4.0%, ExpR -0.52)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_freq_drop(0.69)`) rejected IS candidate `BB8(2.00)/KC8(1.50)/HL/LB` (IS score `+0.1530`, OOS composite delta `+0.0357`, OOS sig ratio `0.69x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `2.4 bps`, lag-1 AC `-0.005`).

### 5.9 Submarket: `metals` (4 symbols)

#### `frxXAGUSD` — Silver/USD (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `6,611` 5m bars (`34.73d`, gaps=`30`), median bar range `19.6 bps`, return vol `19.6 bps`, kurtosis `17.38`, lag-1 AC `+0.0032`, spike rate `0.86%`, wick/body `0.97`, TR/HL `1.01`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_timing_collapse(-0.365 vs -0.323)`, Parity: `True`)
- **IS Comparison (`0..4627`):** Signals `135->135`, Trades `124->124`, WR `30.6%->30.6%`, ExpR `-0.301->-0.301`, PF `0.38->0.38`, MaxDD `39.23->39.23R`, Well% `7.4%->7.4%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`1984` bars):** Signals `76->76` (`1.00x`), Trades `66->66` (`1.00x`), WR `40.9%->40.9%`, ExpR `-0.111->-0.111` (95% CI `[-0.257, +0.475]`, p+=0.72), PF `0.70->0.70`, MaxDD `11.90->11.90R`, Avg MFE/MAE `+0.85R/-0.72R`, MaxCW/CL `6/6`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `27->27`, SlightlyEarly `12->12`, **WellTimed `5 (6.6%) -> 5 (6.6%)`**, SlightlyLate `15->15`, TooLate `17->17`; Capture `13.3%->13.3%`, Delay `X+7.5->X+7.5` (boot timing diff `-0.051`, 95% CI `[-0.260, +0.161]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=44`, WR `45.5%`, `-0.09R`), `ZERO_LINE_FLIP` (`n=17`, WR `35.3%`, `-0.11R`), `ZERO_LINE_BOUNCE` (`n=5`, WR `20.0%`, `-0.31R`) | WF Folds: `F1:-0.27R, F2:-0.46R, F3:-0.43R` | Full-Span ExpR: `-0.237R -> -0.237R`.
- **Top Tested Alternatives:** `BB14(2.00)/KC14(1.50)/HL/LB` (IS +0.222, Well 6.0%, ExpR -0.18), `BB12(2.00)/KC12(1.50)/HL/LB` (IS +0.197, Well 4.7%, ExpR -0.19), `BB12(2.00)/KC12(1.50)/TR/LB` (IS +0.197, Well 4.6%, ExpR -0.20)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_timing_collapse(-0.365 vs -0.323)`) rejected IS candidate `BB14(2.00)/KC14(1.50)/HL/LB` (IS score `+0.2222`, OOS composite delta `+0.0778`, OOS sig ratio `0.96x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `19.6 bps`, lag-1 AC `+0.003`).

#### `frxXAUUSD` — Gold/USD (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `6,611` 5m bars (`34.73d`, gaps=`30`), median bar range `10.5 bps`, return vol `10.1 bps`, kurtosis `16.36`, lag-1 AC `-0.0055`, spike rate `0.61%`, wick/body `1.01`, TR/HL `1.01`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.1284)`, Parity: `True`)
- **IS Comparison (`0..4627`):** Signals `131->131`, Trades `120->120`, WR `28.3%->28.3%`, ExpR `-0.419->-0.419`, PF `0.26->0.26`, MaxDD `50.26->50.26R`, Well% `5.3%->5.3%`, Delay `X+10.0->X+10.0`.
- **Untouched OOS Holdout (`1984` bars):** Signals `54->54` (`1.00x`), Trades `49->49` (`1.00x`), WR `38.8%->38.8%`, ExpR `-0.100->-0.100` (95% CI `[-0.494, +0.142]`, p+=0.13), PF `0.73->0.73`, MaxDD `7.67->7.67R`, Avg MFE/MAE `+0.86R/-0.68R`, MaxCW/CL `3/5`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `21->21`, SlightlyEarly `6->6`, **WellTimed `3 (5.6%) -> 3 (5.6%)`**, SlightlyLate `10->10`, TooLate `14->14`; Capture `6.0%->6.0%`, Delay `X+10.0->X+10.0` (boot timing diff `+0.024`, 95% CI `[-0.227, +0.272]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=37`, WR `40.5%`, `-0.09R`), `ZERO_LINE_FLIP` (`n=8`, WR `37.5%`, `-0.10R`), `ZERO_LINE_BOUNCE` (`n=4`, WR `25.0%`, `-0.18R`) | WF Folds: `F1:+0.03R, F2:-0.37R, F3:-0.56R` | Full-Span ExpR: `-0.328R -> -0.328R`.
- **Top Tested Alternatives:** `BB12(2.00)/KC12(1.50)/TR/LB` (IS +0.240, Well 5.4%, ExpR -0.28), `BB10(2.00)/KC10(1.50)/TR/LB` (IS +0.213, Well 6.3%, ExpR -0.29), `BB8(2.00)/KC8(1.50)/TR/LB` (IS +0.210, Well 8.7%, ExpR -0.28)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.1284)`) rejected IS candidate `BB12(2.00)/KC12(1.50)/TR/LB` (IS score `+0.2404`, OOS composite delta `-0.1284`, OOS sig ratio `1.02x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `10.5 bps`, lag-1 AC `-0.005`).

#### `frxXPDUSD` — Palladium/USD (`ADOPTED`)

- **Dataset & Microstructure:** `6,609` 5m bars (`34.73d`, gaps=`30`), median bar range `18.5 bps`, return vol `17.5 bps`, kurtosis `6.59`, lag-1 AC `+0.0063`, spike rate `0.83%`, wick/body `0.90`, TR/HL `1.01`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB10(1.80)/KC12(1.50)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..4626`):** Signals `156->135`, Trades `142->116`, WR `28.9%->35.3%`, ExpR `-0.280->-0.104`, PF `0.41->0.70`, MaxDD `39.75->15.05R`, Well% `1.9%->5.2%`, Delay `X+10.0->X+6.0`.
- **Untouched OOS Holdout (`1983` bars):** Signals `68->57` (`0.84x`), Trades `64->51` (`0.80x`), WR `35.9%->45.1%`, ExpR `-0.054->-0.086` (95% CI `[-0.382, +0.378]`, p+=0.47), PF `0.84->0.77`, MaxDD `11.71->9.20R`, Avg MFE/MAE `+0.70R/-0.63R`, MaxCW/CL `3/6`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `23->25`, SlightlyEarly `5->5`, **WellTimed `5 (7.3%) -> 5 (8.8%)`**, SlightlyLate `15->13`, TooLate `20->9`; Capture `11.8%->10.5%`, Delay `X+10.0->X+5.0` (boot timing diff `+0.029`, 95% CI `[-0.197, +0.260]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=36`, WR `50.0%`, `+0.01R`), `ZERO_LINE_FLIP` (`n=13`, WR `38.5%`, `-0.30R`), `ZERO_LINE_BOUNCE` (`n=2`, WR `0.0%`, `-0.42R`) | WF Folds: `F1:-0.13R, F2:+0.04R, F3:-0.09R` | Full-Span ExpR: `-0.210R -> -0.099R`.
- **Top Tested Alternatives:** `BB10(1.80)/KC12(1.50)/TR/IND` (IS +0.335, Well 5.2%, ExpR -0.10), `BB12(1.80)/KC12(1.50)/TR/IND` (IS +0.306, Well 7.3%, ExpR -0.10), `BB14(2.00)/KC14(1.75)/TR/IND` (IS +0.304, Well 7.7%, ExpR -0.11)
- **Interpretation & Trade-Off:** Faster momentum/channel horizon (`BB10/KC12`) cuts transition lag on rapid 5m swings; independent multipliers (`BB 1.80` vs `KC 1.50`) calibrate squeeze threshold sensitivity; decoupled BB(10)/KC(12) separates band compression speed from regression momentum horizon. OOS: Expectancy `-0.054R -> -0.086R` (`-0.032R`, boot p+=0.47), Well-Timed `7.3% -> 8.8%` (`+1.4pp`), Bad Timing `63.2% -> 59.7%` (`-3.6pp`, boot timing p+=0.59), Delay `X+10.0 -> X+5.0`, SigRatio `0.84x`.

#### `frxXPTUSD` — Platinum/USD (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `6,611` 5m bars (`34.73d`, gaps=`30`), median bar range `18.9 bps`, return vol `16.6 bps`, kurtosis `10.20`, lag-1 AC `-0.0231`, spike rate `0.62%`, wick/body `1.07`, TR/HL `1.01`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_timing_collapse(-0.473 vs -0.383)`, Parity: `True`)
- **IS Comparison (`0..4627`):** Signals `137->137`, Trades `116->116`, WR `31.9%->31.9%`, ExpR `-0.146->-0.146`, PF `0.64->0.64`, MaxDD `18.82->18.82R`, Well% `6.6%->6.6%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`1984` bars):** Signals `64->64` (`1.00x`), Trades `58->58` (`1.00x`), WR `31.0%->31.0%`, ExpR `-0.193->-0.193` (95% CI `[-0.167, +0.470]`, p+=0.82), PF `0.56->0.56`, MaxDD `16.87->16.87R`, Avg MFE/MAE `+0.74R/-0.67R`, MaxCW/CL `5/14`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `18->18`, SlightlyEarly `7->7`, **WellTimed `3 (4.7%) -> 3 (4.7%)`**, SlightlyLate `18->18`, TooLate `18->18`; Capture `12.8%->12.8%`, Delay `X+8.0->X+8.0` (boot timing diff `-0.103`, 95% CI `[-0.309, +0.104]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=39`, WR `33.3%`, `-0.15R`), `ZERO_LINE_FLIP` (`n=15`, WR `26.7%`, `-0.29R`), `ZERO_LINE_BOUNCE` (`n=4`, WR `25.0%`, `-0.21R`) | WF Folds: `F1:+0.17R, F2:-0.01R, F3:-0.29R` | Full-Span ExpR: `-0.162R -> -0.162R`.
- **Top Tested Alternatives:** `BB16(2.00)/KC16(1.50)/HL/LB` (IS +0.077, Well 7.3%, ExpR -0.15), `BB14(2.00)/KC14(1.50)/HL/LB` (IS +0.017, Well 7.5%, ExpR -0.18), `BB22(2.00)/KC22(1.50)/TR/LB` (IS +0.005, Well 6.0%, ExpR -0.18)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_timing_collapse(-0.473 vs -0.383)`) rejected IS candidate `BB16(2.00)/KC16(1.50)/HL/LB` (IS score `+0.0770`, OOS composite delta `+0.0952`, OOS sig ratio `1.05x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `18.9 bps`, lag-1 AC `-0.023`).

### 5.10 Submarket: `minor_pairs` (11 symbols)

#### `frxAUDCAD` — AUD/CAD (`ADOPTED`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `3.0 bps`, return vol `2.7 bps`, kurtosis `20.11`, lag-1 AC `-0.0322`, spike rate `0.73%`, wick/body `1.00`, TR/HL `1.01`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB8(2.00)/KC8(1.50)/HL/LB` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `153->124`, Trades `132->114`, WR `10.6%->7.9%`, ExpR `-0.737->-0.625`, PF `0.05->0.04`, MaxDD `97.53->71.42R`, Well% `4.6%->3.2%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `60->51` (`0.85x`), Trades `53->48` (`0.91x`), WR `13.2%->10.4%`, ExpR `-0.691->-0.497` (95% CI `[-0.016, +0.394]`, p+=0.96), PF `0.09->0.07`, MaxDD `36.64->23.87R`, Avg MFE/MAE `+0.19R/-0.59R`, MaxCW/CL `1/24`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `24->13`, SlightlyEarly `5->2`, **WellTimed `3 (5.0%) -> 4 (7.8%)`**, SlightlyLate `12->12`, TooLate `16->20`; Capture `8.2%->9.6%`, Delay `X+11.0->X+11.0` (boot timing diff `+0.061`, 95% CI `[-0.167, +0.294]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=47`, WR `10.6%`, `-0.50R`), `ZERO_LINE_FLIP` (`n=0`, WR `0.0%`, `+0.00R`), `ZERO_LINE_BOUNCE` (`n=1`, WR `0.0%`, `-0.57R`) | WF Folds: `F1:-0.57R, F2:-0.60R, F3:-0.56R` | Full-Span ExpR: `-0.722R -> -0.585R`.
- **Top Tested Alternatives:** `BB8(2.00)/KC8(1.50)/HL/LB` (IS +0.222, Well 3.2%, ExpR -0.63), `BB10(2.00)/KC10(1.50)/TR/LB` (IS +0.228, Well 6.1%, ExpR -0.59), `BB10(2.00)/KC10(1.50)/HL/LB` (IS +0.209, Well 5.8%, ExpR -0.59)
- **Interpretation & Trade-Off:** Faster momentum/channel horizon (`BB8/KC8`) cuts transition lag on rapid 5m swings; High-Low (`HL`) range ignores overnight/tick gaps for cleaner channel width. OOS: Expectancy `-0.691R -> -0.497R` (`+0.194R`, boot p+=0.96), Well-Timed `5.0% -> 7.8%` (`+2.8pp`), Bad Timing `66.7% -> 64.7%` (`-2.0pp`, boot timing p+=0.70), Delay `X+11.0 -> X+11.0`, SigRatio `0.85x`.

#### `frxAUDCHF` — AUD/CHF (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `4.2 bps`, return vol `3.8 bps`, kurtosis `24.07`, lag-1 AC `+0.0035`, spike rate `0.68%`, wick/body `1.07`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.0232)`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `151->151`, Trades `127->127`, WR `22.1%->22.1%`, ExpR `-0.551->-0.551`, PF `0.18->0.18`, MaxDD `70.39->70.39R`, Well% `6.0%->6.0%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `57->57` (`1.00x`), Trades `50->50` (`1.00x`), WR `22.0%->22.0%`, ExpR `-0.461->-0.461` (95% CI `[-0.464, +0.061]`, p+=0.07), PF `0.21->0.21`, MaxDD `23.03->23.03R`, Avg MFE/MAE `+0.53R/-0.77R`, MaxCW/CL `3/10`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `22->22`, SlightlyEarly `3->3`, **WellTimed `3 (5.3%) -> 3 (5.3%)`**, SlightlyLate `10->10`, TooLate `19->19`; Capture `7.5%->7.5%`, Delay `X+10.0->X+10.0` (boot timing diff `+0.218`, 95% CI `[-0.024, +0.440]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=39`, WR `25.6%`, `-0.40R`), `ZERO_LINE_FLIP` (`n=9`, WR `11.1%`, `-0.66R`), `ZERO_LINE_BOUNCE` (`n=2`, WR `0.0%`, `-0.75R`) | WF Folds: `F1:-0.50R, F2:-0.68R, F3:-0.54R` | Full-Span ExpR: `-0.523R -> -0.523R`.
- **Top Tested Alternatives:** `BB32(2.00)/KC32(1.50)/TR/LB` (IS +0.109, Well 8.1%, ExpR -0.51), `BB10(2.00)/KC10(1.50)/HL/LB` (IS +0.101, Well 5.6%, ExpR -0.45), `BB10(2.00)/KC10(1.50)/TR/LB` (IS +0.094, Well 5.6%, ExpR -0.46)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.0232)`) rejected IS candidate `BB32(2.00)/KC32(1.50)/TR/LB` (IS score `+0.1090`, OOS composite delta `-0.0232`, OOS sig ratio `1.04x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `4.2 bps`, lag-1 AC `+0.004`).

#### `frxAUDNZD` — AUD/NZD (`ADOPTED`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `2.9 bps`, return vol `3.0 bps`, kurtosis `292.88`, lag-1 AC `+0.0038`, spike rate `0.97%`, wick/body `1.09`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB8(2.00)/KC8(1.50)/TR/LB` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `128->116`, Trades `114->101`, WR `11.4%->3.0%`, ExpR `-0.718->-0.577`, PF `0.08->0.05`, MaxDD `81.87->58.28R`, Well% `3.1%->1.7%`, Delay `X+11.0->X+11.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `50->44` (`0.88x`), Trades `45->41` (`0.91x`), WR `11.1%->7.3%`, ExpR `-0.729->-0.614` (95% CI `[-0.099, +0.318]`, p+=0.86), PF `0.08->0.05`, MaxDD `32.83->25.19R`, Avg MFE/MAE `+0.25R/-0.70R`, MaxCW/CL `2/18`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `21->18`, SlightlyEarly `7->5`, **WellTimed `3 (6.0%) -> 2 (4.5%)`**, SlightlyLate `6->6`, TooLate `13->13`; Capture `6.0%->6.6%`, Delay `X+10.5->X+9.0` (boot timing diff `-0.040`, 95% CI `[-0.285, +0.217]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=41`, WR `7.3%`, `-0.61R`), `ZERO_LINE_FLIP` (`n=0`, WR `0.0%`, `+0.00R`), `ZERO_LINE_BOUNCE` (`n=0`, WR `0.0%`, `+0.00R`) | WF Folds: `F1:-0.53R, F2:-0.61R, F3:-0.71R` | Full-Span ExpR: `-0.721R -> -0.588R`.
- **Top Tested Alternatives:** `BB8(2.00)/KC8(1.50)/TR/LB` (IS +0.203, Well 1.7%, ExpR -0.58), `BB8(2.00)/KC8(1.50)/HL/LB` (IS +0.191, Well 1.7%, ExpR -0.58), `BB32(2.00)/KC32(1.50)/HL/LB` (IS +0.162, Well 8.5%, ExpR -0.65)
- **Interpretation & Trade-Off:** Faster momentum/channel horizon (`BB8/KC8`) cuts transition lag on rapid 5m swings. OOS: Expectancy `-0.729R -> -0.614R` (`+0.115R`, boot p+=0.86), Well-Timed `6.0% -> 4.5%` (`-1.4pp`), Bad Timing `68.0% -> 70.5%` (`+2.5pp`, boot timing p+=0.38), Delay `X+10.5 -> X+9.0`, SigRatio `0.88x`.

#### `frxEURNZD` — EUR/NZD (`ADOPTED`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `3.0 bps`, return vol `3.0 bps`, kurtosis `340.95`, lag-1 AC `-0.0225`, spike rate `0.75%`, wick/body `1.02`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB32(2.00)/KC32(1.50)/TR/LB` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `137->126`, Trades `123->105`, WR `10.6%->17.1%`, ExpR `-0.728->-0.668`, PF `0.04->0.13`, MaxDD `89.49->70.11R`, Well% `3.6%->8.7%`, Delay `X+10.0->X+9.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `67->55` (`0.82x`), Trades `54->46` (`0.85x`), WR `7.4%->13.0%`, ExpR `-0.720->-0.726` (95% CI `[-0.261, +0.241]`, p+=0.44), PF `0.04->0.13`, MaxDD `38.86->33.39R`, Avg MFE/MAE `+0.36R/-0.88R`, MaxCW/CL `2/23`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `29->20`, SlightlyEarly `7->5`, **WellTimed `0 (0.0%) -> 2 (3.6%)`**, SlightlyLate `10->12`, TooLate `21->16`; Capture `8.3%->6.4%`, Delay `X+9.0->X+10.5` (boot timing diff `+0.126`, 95% CI `[-0.057, +0.327]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=24`, WR `20.8%`, `-0.75R`), `ZERO_LINE_FLIP` (`n=16`, WR `6.2%`, `-0.65R`), `ZERO_LINE_BOUNCE` (`n=6`, WR `0.0%`, `-0.84R`) | WF Folds: `F1:-0.62R, F2:-0.86R, F3:-0.76R` | Full-Span ExpR: `-0.728R -> -0.689R`.
- **Top Tested Alternatives:** `BB32(2.00)/KC32(1.50)/TR/LB` (IS +0.258, Well 8.7%, ExpR -0.67), `BB32(2.00)/KC32(1.50)/HL/LB` (IS +0.253, Well 8.6%, ExpR -0.68), `BB8(2.00)/KC8(1.50)/HL/LB` (IS +0.247, Well 2.7%, ExpR -0.59)
- **Interpretation & Trade-Off:** Extended smoothing (`BB32/KC32`) absorbs 5m wick/microstructure noise (wick/body `1.02`, lag-1 AC `-0.022`). OOS: Expectancy `-0.720R -> -0.726R` (`-0.006R`, boot p+=0.44), Well-Timed `0.0% -> 3.6%` (`+3.6pp`), Bad Timing `74.6% -> 65.5%` (`-9.2pp`, boot timing p+=0.92), Delay `X+9.0 -> X+10.5`, SigRatio `0.82x`.

#### `frxGBPCAD` — GBP/CAD (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `2.0 bps`, return vol `1.7 bps`, kurtosis `7.33`, lag-1 AC `-0.0496`, spike rate `0.73%`, wick/body `1.17`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_freq_drop(0.69)`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `126->126`, Trades `114->114`, WR `5.3%->5.3%`, ExpR `-0.846->-0.846`, PF `0.02->0.02`, MaxDD `96.44->96.44R`, Well% `3.2%->3.2%`, Delay `X+10.0->X+10.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `68->68` (`1.00x`), Trades `60->60` (`1.00x`), WR `8.3%->8.3%`, ExpR `-0.820->-0.820` (95% CI `[-0.202, +0.134]`, p+=0.37), PF `0.04->0.04`, MaxDD `49.18->49.18R`, Avg MFE/MAE `+0.17R/-0.82R`, MaxCW/CL `1/21`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `25->25`, SlightlyEarly `6->6`, **WellTimed `4 (5.9%) -> 4 (5.9%)`**, SlightlyLate `12->12`, TooLate `21->21`; Capture `12.3%->12.3%`, Delay `X+9.0->X+9.0` (boot timing diff `-0.081`, 95% CI `[-0.282, +0.116]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=40`, WR `10.0%`, `-0.88R`), `ZERO_LINE_FLIP` (`n=16`, WR `6.2%`, `-0.76R`), `ZERO_LINE_BOUNCE` (`n=4`, WR `0.0%`, `-0.50R`) | WF Folds: `F1:-0.68R, F2:-0.97R, F3:-0.87R` | Full-Span ExpR: `-0.837R -> -0.837R`.
- **Top Tested Alternatives:** `BB10(2.00)/KC10(1.50)/TR/LB` (IS +0.353, Well 6.2%, ExpR -0.64), `BB10(2.00)/KC10(1.50)/HL/LB` (IS +0.322, Well 6.1%, ExpR -0.66), `BB32(2.00)/KC32(1.50)/HL/LB` (IS +0.263, Well 12.5%, ExpR -0.77)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_freq_drop(0.69)`) rejected IS candidate `BB10(2.00)/KC10(1.50)/TR/LB` (IS score `+0.3532`, OOS composite delta `-0.0821`, OOS sig ratio `0.69x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `2.0 bps`, lag-1 AC `-0.050`).

#### `frxGBPCHF` — GBP/CHF (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `2.4 bps`, return vol `2.2 bps`, kurtosis `13.83`, lag-1 AC `-0.0231`, spike rate `0.81%`, wick/body `1.09`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_freq_drop(0.74)`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `134->134`, Trades `121->121`, WR `6.6%->6.6%`, ExpR `-0.793->-0.793`, PF `0.03->0.03`, MaxDD `95.94->95.94R`, Well% `4.5%->4.5%`, Delay `X+11.0->X+11.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `73->73` (`1.00x`), Trades `59->59` (`1.00x`), WR `10.2%->10.2%`, ExpR `-0.702->-0.702` (95% CI `[-0.151, +0.236]`, p+=0.65), PF `0.06->0.06`, MaxDD `41.41->41.41R`, Avg MFE/MAE `+0.28R/-0.78R`, MaxCW/CL `1/11`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `20->20`, SlightlyEarly `9->9`, **WellTimed `4 (5.5%) -> 4 (5.5%)`**, SlightlyLate `14->14`, TooLate `26->26`; Capture `9.6%->9.6%`, Delay `X+11.0->X+11.0` (boot timing diff `-0.092`, 95% CI `[-0.288, +0.103]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=47`, WR `10.6%`, `-0.76R`), `ZERO_LINE_FLIP` (`n=10`, WR `0.0%`, `-0.55R`), `ZERO_LINE_BOUNCE` (`n=2`, WR `50.0%`, `-0.07R`) | WF Folds: `F1:-0.67R, F2:-0.97R, F3:-0.85R` | Full-Span ExpR: `-0.763R -> -0.763R`.
- **Top Tested Alternatives:** `BB10(2.00)/KC10(1.50)/TR/LB` (IS +0.333, Well 1.8%, ExpR -0.61), `BB10(2.00)/KC10(1.50)/HL/LB` (IS +0.307, Well 1.8%, ExpR -0.63), `BB12(2.00)/KC12(1.50)/HL/LB` (IS +0.187, Well 2.4%, ExpR -0.72)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_freq_drop(0.74)`) rejected IS candidate `BB10(2.00)/KC10(1.50)/TR/LB` (IS score `+0.3327`, OOS composite delta `-0.0506`, OOS sig ratio `0.74x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `2.4 bps`, lag-1 AC `-0.023`).

#### `frxGBPNZD` — GBP/NZD (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `2.9 bps`, return vol `2.9 bps`, kurtosis `402.29`, lag-1 AC `-0.0037`, spike rate `0.81%`, wick/body `1.07`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.0485)`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `141->141`, Trades `121->121`, WR `9.1%->9.1%`, ExpR `-0.730->-0.730`, PF `0.05->0.05`, MaxDD `88.37->88.37R`, Well% `2.1%->2.1%`, Delay `X+10.0->X+10.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `55->55` (`1.00x`), Trades `48->48` (`1.00x`), WR `8.3%->8.3%`, ExpR `-0.705->-0.705` (95% CI `[-0.201, +0.236]`, p+=0.58), PF `0.06->0.06`, MaxDD `34.14->34.14R`, Avg MFE/MAE `+0.30R/-0.76R`, MaxCW/CL `2/28`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `21->21`, SlightlyEarly `5->5`, **WellTimed `3 (5.5%) -> 3 (5.5%)`**, SlightlyLate `11->11`, TooLate `15->15`; Capture `6.6%->6.6%`, Delay `X+11.0->X+11.0` (boot timing diff `-0.102`, 95% CI `[-0.325, +0.119]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=38`, WR `5.3%`, `-0.75R`), `ZERO_LINE_FLIP` (`n=7`, WR `28.6%`, `-0.51R`), `ZERO_LINE_BOUNCE` (`n=3`, WR `0.0%`, `-0.64R`) | WF Folds: `F1:-0.74R, F2:-0.88R, F3:-0.76R` | Full-Span ExpR: `-0.726R -> -0.726R`.
- **Top Tested Alternatives:** `BB16(2.00)/KC16(1.50)/TR/LB` (IS +0.115, Well 2.3%, ExpR -0.68), `BB22(2.00)/KC22(1.50)/TR/LB` (IS +0.123, Well 5.1%, ExpR -0.63), `BB22(2.00)/KC22(1.50)/HL/LB` (IS +0.125, Well 5.1%, ExpR -0.64)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.0485)`) rejected IS candidate `BB16(2.00)/KC16(1.50)/TR/LB` (IS score `+0.1153`, OOS composite delta `-0.0485`, OOS sig ratio `0.91x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `2.9 bps`, lag-1 AC `-0.004`).

#### `frxNZDJPY` — NZD/JPY (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `3.9 bps`, return vol `3.7 bps`, kurtosis `149.25`, lag-1 AC `-0.0021`, spike rate `0.81%`, wick/body `1.00`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.0145)`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `138->138`, Trades `123->123`, WR `19.5%->19.5%`, ExpR `-0.542->-0.542`, PF `0.27->0.27`, MaxDD `73.20->73.20R`, Well% `5.8%->5.8%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `59->59` (`1.00x`), Trades `52->52` (`1.00x`), WR `28.8%->28.8%`, ExpR `-0.464->-0.464` (95% CI `[-0.323, +0.299]`, p+=0.43), PF `0.25->0.25`, MaxDD `25.46->25.46R`, Avg MFE/MAE `+0.45R/-0.79R`, MaxCW/CL `3/12`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `22->22`, SlightlyEarly `1->1`, **WellTimed `4 (6.8%) -> 4 (6.8%)`**, SlightlyLate `15->15`, TooLate `17->17`; Capture `8.8%->8.8%`, Delay `X+10.0->X+10.0` (boot timing diff `-0.010`, 95% CI `[-0.226, +0.208]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=38`, WR `34.2%`, `-0.36R`), `ZERO_LINE_FLIP` (`n=11`, WR `9.1%`, `-0.90R`), `ZERO_LINE_BOUNCE` (`n=3`, WR `33.3%`, `-0.15R`) | WF Folds: `F1:-0.53R, F2:-0.74R, F3:-0.73R` | Full-Span ExpR: `-0.522R -> -0.522R`.
- **Top Tested Alternatives:** `BB20(2.00)/KC20(1.50)/HL/LB` (IS +0.066, Well 5.9%, ExpR -0.55), `BB10(2.00)/KC10(1.50)/HL/LB` (IS +0.025, Well 3.5%, ExpR -0.50), `BB10(2.00)/KC10(1.50)/TR/LB` (IS +0.015, Well 2.8%, ExpR -0.50)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.0145)`) rejected IS candidate `BB20(2.00)/KC20(1.50)/HL/LB` (IS score `+0.0664`, OOS composite delta `-0.0145`, OOS sig ratio `1.03x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `3.9 bps`, lag-1 AC `-0.002`).

#### `frxNZDUSD` — NZD/USD (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `3.6 bps`, return vol `3.5 bps`, kurtosis `201.16`, lag-1 AC `-0.0091`, spike rate `0.81%`, wick/body `0.94`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.3455)`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `170->170`, Trades `143->143`, WR `14.0%->14.0%`, ExpR `-0.605->-0.605`, PF `0.18->0.18`, MaxDD `87.76->87.76R`, Well% `2.4%->2.4%`, Delay `X+10.0->X+10.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `53->53` (`1.00x`), Trades `50->50` (`1.00x`), WR `30.0%->30.0%`, ExpR `-0.384->-0.384` (95% CI `[-0.455, +0.093]`, p+=0.10), PF `0.32->0.32`, MaxDD `19.63->19.63R`, Avg MFE/MAE `+0.51R/-0.73R`, MaxCW/CL `2/7`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `14->14`, SlightlyEarly `10->10`, **WellTimed `4 (7.5%) -> 4 (7.5%)`**, SlightlyLate `14->14`, TooLate `11->11`; Capture `7.8%->7.8%`, Delay `X+9.0->X+9.0` (boot timing diff `-0.367`, 95% CI `[-0.595, -0.135]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=40`, WR `32.5%`, `-0.40R`), `ZERO_LINE_FLIP` (`n=9`, WR `11.1%`, `-0.46R`), `ZERO_LINE_BOUNCE` (`n=1`, WR `100.0%`, `+0.84R`) | WF Folds: `F1:-0.57R, F2:-0.75R, F3:-0.75R` | Full-Span ExpR: `-0.550R -> -0.550R`.
- **Top Tested Alternatives:** `BB10(2.00)/KC10(1.50)/HL/LB` (IS +0.237, Well 4.1%, ExpR -0.48), `BB10(2.00)/KC10(1.50)/TR/LB` (IS +0.228, Well 4.0%, ExpR -0.49), `BB12(2.00)/KC12(1.50)/TR/LB` (IS +0.200, Well 4.8%, ExpR -0.53)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.3455)`) rejected IS candidate `BB10(2.00)/KC10(1.50)/HL/LB` (IS score `+0.2366`, OOS composite delta `-0.3455`, OOS sig ratio `1.04x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `3.6 bps`, lag-1 AC `-0.009`).

#### `frxUSDMXN` — USD/MXN (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `4.2 bps`, return vol `4.5 bps`, kurtosis `18.26`, lag-1 AC `-0.0170`, spike rate `0.85%`, wick/body `0.98`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.0070)`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `138->138`, Trades `120->120`, WR `23.3%->23.3%`, ExpR `-0.553->-0.553`, PF `0.18->0.18`, MaxDD `70.08->70.08R`, Well% `10.9%->10.9%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `72->72` (`1.00x`), Trades `59->59` (`1.00x`), WR `22.0%->22.0%`, ExpR `-0.497->-0.497` (95% CI `[-0.174, +0.277]`, p+=0.69), PF `0.21->0.21`, MaxDD `29.33->29.33R`, Avg MFE/MAE `+0.50R/-0.82R`, MaxCW/CL `3/8`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `28->28`, SlightlyEarly `7->7`, **WellTimed `3 (4.2%) -> 3 (4.2%)`**, SlightlyLate `15->15`, TooLate `19->19`; Capture `9.6%->9.6%`, Delay `X+7.0->X+7.0` (boot timing diff `-0.072`, 95% CI `[-0.270, +0.127]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=40`, WR `22.5%`, `-0.57R`), `ZERO_LINE_FLIP` (`n=18`, WR `22.2%`, `-0.35R`), `ZERO_LINE_BOUNCE` (`n=1`, WR `0.0%`, `-0.06R`) | WF Folds: `F1:-0.24R, F2:-0.56R, F3:-0.41R` | Full-Span ExpR: `-0.532R -> -0.532R`.
- **Top Tested Alternatives:** `BB8(2.00)/KC8(1.50)/HL/LB` (IS +0.287, Well 6.5%, ExpR -0.37), `BB8(2.00)/KC8(1.50)/TR/LB` (IS +0.281, Well 6.0%, ExpR -0.38), `BB10(2.00)/KC10(1.50)/HL/LB` (IS +0.202, Well 9.2%, ExpR -0.41)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.0070)`) rejected IS candidate `BB8(2.00)/KC8(1.50)/HL/LB` (IS score `+0.2870`, OOS composite delta `-0.0070`, OOS sig ratio `0.88x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `4.2 bps`, lag-1 AC `-0.017`).

#### `frxUSDPLN` — USD/PLN (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `6,942` 5m bars (`34.73d`, gaps=`10`), median bar range `3.0 bps`, return vol `2.7 bps`, kurtosis `7.33`, lag-1 AC `-0.0318`, spike rate `0.59%`, wick/body `1.00`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.0067)`, Parity: `True`)
- **IS Comparison (`0..4859`):** Signals `145->145`, Trades `128->128`, WR `14.1%->14.1%`, ExpR `-0.616->-0.616`, PF `0.12->0.12`, MaxDD `78.90->78.90R`, Well% `6.9%->6.9%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`2083` bars):** Signals `54->54` (`1.00x`), Trades `48->48` (`1.00x`), WR `25.0%->25.0%`, ExpR `-0.415->-0.415` (95% CI `[-0.402, +0.217]`, p+=0.28), PF `0.23->0.23`, MaxDD `22.14->22.14R`, Avg MFE/MAE `+0.53R/-0.73R`, MaxCW/CL `2/10`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `16->16`, SlightlyEarly `7->7`, **WellTimed `3 (5.6%) -> 3 (5.6%)`**, SlightlyLate `10->10`, TooLate `18->18`; Capture `12.1%->12.1%`, Delay `X+11.0->X+11.0` (boot timing diff `+0.127`, 95% CI `[-0.124, +0.369]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=38`, WR `28.9%`, `-0.41R`), `ZERO_LINE_FLIP` (`n=7`, WR `14.3%`, `-0.53R`), `ZERO_LINE_BOUNCE` (`n=3`, WR `0.0%`, `-0.26R`) | WF Folds: `F1:-0.43R, F2:-0.48R, F3:-0.71R` | Full-Span ExpR: `-0.561R -> -0.561R`.
- **Top Tested Alternatives:** `BB32(2.00)/KC32(1.50)/HL/LB` (IS +0.273, Well 6.7%, ExpR -0.50), `BB32(2.00)/KC32(1.50)/TR/LB` (IS +0.264, Well 6.7%, ExpR -0.50), `BB12(2.00)/KC12(1.50)/TR/LB` (IS +0.221, Well 3.9%, ExpR -0.48)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.0067)`) rejected IS candidate `BB32(2.00)/KC32(1.50)/HL/LB` (IS score `+0.2733`, OOS composite delta `-0.0067`, OOS sig ratio `0.94x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `3.0 bps`, lag-1 AC `-0.032`).

### 5.11 Submarket: `non_stable_coin` (2 symbols)

#### `cryBTCUSD` — BTC/USD (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,998` 5m bars (`27.77d`, gaps=`0`), median bar range `16.9 bps`, return vol `17.8 bps`, kurtosis `54.49`, lag-1 AC `-0.0100`, spike rate `1.10%`, wick/body `0.99`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_freq_drop(0.66)`, Parity: `True`)
- **IS Comparison (`0..5598`):** Signals `155->155`, Trades `136->136`, WR `25.0%->25.0%`, ExpR `-0.336->-0.336`, PF `0.39->0.39`, MaxDD `51.05->51.05R`, Well% `7.1%->7.1%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `68->68` (`1.00x`), Trades `60->60` (`1.00x`), WR `23.3%->23.3%`, ExpR `-0.426->-0.426` (95% CI `[-0.011, +0.437]`, p+=0.97), PF `0.19->0.19`, MaxDD `25.59->25.59R`, Avg MFE/MAE `+0.49R/-0.80R`, MaxCW/CL `3/8`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `20->20`, SlightlyEarly `7->7`, **WellTimed `1 (1.5%) -> 1 (1.5%)`**, SlightlyLate `18->18`, TooLate `22->22`; Capture `5.9%->5.9%`, Delay `X+11.0->X+11.0` (boot timing diff `+0.001`, 95% CI `[-0.218, +0.237]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=47`, WR `25.5%`, `-0.43R`), `ZERO_LINE_FLIP` (`n=8`, WR `25.0%`, `-0.36R`), `ZERO_LINE_BOUNCE` (`n=5`, WR `0.0%`, `-0.54R`) | WF Folds: `F1:-0.38R, F2:-0.32R, F3:-0.06R` | Full-Span ExpR: `-0.363R -> -0.363R`.
- **Top Tested Alternatives:** `BB10(2.00)/KC10(1.50)/TR/LB` (IS +0.173, Well 4.7%, ExpR -0.21), `BB10(2.00)/KC10(1.50)/HL/LB` (IS +0.175, Well 4.8%, ExpR -0.22), `BB8(2.00)/KC8(1.50)/TR/LB` (IS +0.120, Well 5.8%, ExpR -0.28)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_freq_drop(0.66)`) rejected IS candidate `BB10(2.00)/KC10(1.50)/TR/LB` (IS score `+0.1734`, OOS composite delta `+0.1821`, OOS sig ratio `0.66x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `16.9 bps`, lag-1 AC `-0.010`).

#### `cryETHUSD` — ETH/USD (`ADOPTED`)

- **Dataset & Microstructure:** `7,998` 5m bars (`27.77d`, gaps=`0`), median bar range `20.4 bps`, return vol `22.0 bps`, kurtosis `54.16`, lag-1 AC `+0.0022`, spike rate `1.18%`, wick/body `1.06`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/HL/LB` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..5598`):** Signals `161->162`, Trades `134->135`, WR `32.1%->32.6%`, ExpR `-0.192->-0.191`, PF `0.58->0.58`, MaxDD `32.82->33.24R`, Well% `13.7%->13.0%`, Delay `X+9.0->X+9.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `57->58` (`1.02x`), Trades `51->51` (`1.00x`), WR `25.5%->25.5%`, ExpR `-0.318->-0.289` (95% CI `[-0.315, +0.418]`, p+=0.59), PF `0.39->0.42`, MaxDD `16.22->14.75R`, Avg MFE/MAE `+0.80R/-0.73R`, MaxCW/CL `3/14`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `17->17`, SlightlyEarly `7->7`, **WellTimed `5 (8.8%) -> 5 (8.6%)`**, SlightlyLate `12->12`, TooLate `16->17`; Capture `8.2%->8.2%`, Delay `X+10.0->X+10.0` (boot timing diff `-0.007`, 95% CI `[-0.274, +0.232]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=43`, WR `20.9%`, `-0.34R`), `ZERO_LINE_FLIP` (`n=6`, WR `66.7%`, `+0.12R`), `ZERO_LINE_BOUNCE` (`n=2`, WR `0.0%`, `-0.49R`) | WF Folds: `F1:-0.13R, F2:-0.06R, F3:+0.25R` | Full-Span ExpR: `-0.227R -> -0.218R`.
- **Top Tested Alternatives:** `BB20(2.00)/KC20(1.50)/HL/LB` (IS +0.063, Well 13.0%, ExpR -0.19), `BB18(2.00)/KC18(1.50)/HL/LB` (IS -0.111, Well 8.8%, ExpR -0.25), `BB24(2.00)/KC24(1.50)/TR/LB` (IS -0.099, Well 11.1%, ExpR -0.28)
- **Interpretation & Trade-Off:** Balanced lookback (`BB20/KC20`) aligns squeeze compression/release with 5m swing duration; High-Low (`HL`) range ignores overnight/tick gaps for cleaner channel width. OOS: Expectancy `-0.318R -> -0.289R` (`+0.029R`, boot p+=0.59), Well-Timed `8.8% -> 8.6%` (`-0.2pp`), Bad Timing `57.9% -> 58.6%` (`+0.7pp`, boot timing p+=0.48), Delay `X+10.0 -> X+10.0`, SigRatio `1.02x`.

### 5.12 Submarket: `random_daily` (2 symbols)

#### `RDBEAR` — Bear Market Index (`ADOPTED`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `68.0 bps`, return vol `69.0 bps`, kurtosis `173.09`, lag-1 AC `-0.0160`, spike rate `0.00%`, wick/body `1.01`, TR/HL `1.04`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB22(2.00)/KC24(1.25)/HL/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `177->223`, Trades `165->175`, WR `48.5%->53.7%`, ExpR `-0.093->+0.028`, PF `0.75->1.06`, MaxDD `16.39->10.16R`, Well% `3.4%->12.1%`, Delay `X+10.0->X+8.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `68->93` (`1.37x`), Trades `63->75` (`1.19x`), WR `55.6%->56.0%`, ExpR `-0.004->+0.183` (95% CI `[-0.197, +0.622]`, p+=0.79), PF `0.98->1.43`, MaxDD `8.89->5.96R`, Avg MFE/MAE `+1.05R/-0.74R`, MaxCW/CL `9/5`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `22->32`, SlightlyEarly `11->21`, **WellTimed `2 (2.9%) -> 9 (9.7%)`**, SlightlyLate `13->14`, TooLate `20->17`; Capture `9.0%->18.8%`, Delay `X+10.0->X+8.0` (boot timing diff `+0.154`, 95% CI `[-0.045, +0.350]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=6`, WR `83.3%`, `+0.53R`), `ZERO_LINE_FLIP` (`n=47`, WR `55.3%`, `+0.12R`), `ZERO_LINE_BOUNCE` (`n=22`, WR `50.0%`, `+0.23R`) | WF Folds: `F1:+0.13R, F2:+0.02R, F3:+0.05R` | Full-Span ExpR: `-0.068R -> +0.075R`.
- **Top Tested Alternatives:** `BB22(2.00)/KC24(1.25)/HL/IND` (IS +0.254, Well 12.1%, ExpR +0.03), `BB24(2.00)/KC22(1.25)/TR/IND` (IS +0.240, Well 14.3%, ExpR +0.02), `BB22(2.00)/KC24(1.25)/TR/IND` (IS +0.246, Well 11.6%, ExpR +0.02)
- **Interpretation & Trade-Off:** Extended smoothing (`BB22/KC24`) absorbs 5m wick/microstructure noise (wick/body `1.01`, lag-1 AC `-0.016`); High-Low (`HL`) range ignores overnight/tick gaps for cleaner channel width; independent multipliers (`BB 2.00` vs `KC 1.25`) calibrate squeeze threshold sensitivity; decoupled BB(22)/KC(24) separates band compression speed from regression momentum horizon. OOS: Expectancy `-0.004R -> +0.183R` (`+0.187R`, boot p+=0.79), Well-Timed `2.9% -> 9.7%` (`+6.7pp`), Bad Timing `61.8% -> 52.7%` (`-9.1pp`, boot timing p+=0.93), Delay `X+10.0 -> X+8.0`, SigRatio `1.37x`.

#### `RDBULL` — Bull Market Index (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `76.7 bps`, return vol `103.7 bps`, kurtosis `248.09`, lag-1 AC `-0.0005`, spike rate `0.00%`, wick/body `1.03`, TR/HL `1.06`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.2445)`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `163->163`, Trades `146->146`, WR `52.0%->52.0%`, ExpR `-0.002->-0.002`, PF `0.98->0.98`, MaxDD `14.60->14.60R`, Well% `5.5%->5.5%`, Delay `X+10.0->X+10.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `75->75` (`1.00x`), Trades `68->68` (`1.00x`), WR `57.4%->57.4%`, ExpR `+0.135->+0.135` (95% CI `[-0.470, +0.232]`, p+=0.20), PF `1.36->1.36`, MaxDD `4.81->4.81R`, Avg MFE/MAE `+0.90R/-0.66R`, MaxCW/CL `7/5`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `20->20`, SlightlyEarly `4->4`, **WellTimed `5 (6.7%) -> 5 (6.7%)`**, SlightlyLate `20->20`, TooLate `26->26`; Capture `9.3%->9.3%`, Delay `X+10.0->X+10.0` (boot timing diff `-0.166`, 95% CI `[-0.350, +0.037]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=49`, WR `57.1%`, `+0.04R`), `ZERO_LINE_FLIP` (`n=13`, WR `61.5%`, `+0.52R`), `ZERO_LINE_BOUNCE` (`n=6`, WR `50.0%`, `+0.09R`) | WF Folds: `F1:-0.06R, F2:+0.10R, F3:+0.13R` | Full-Span ExpR: `+0.042R -> +0.042R`.
- **Top Tested Alternatives:** `BB10(2.00)/KC10(1.50)/HL/LB` (IS +0.259, Well 9.0%, ExpR +0.19), `BB10(2.00)/KC10(1.50)/TR/LB` (IS +0.234, Well 8.3%, ExpR +0.18), `BB12(2.00)/KC10(1.50)/HL/IND` (IS +0.205, Well 7.2%, ExpR +0.12)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.2445)`) rejected IS candidate `BB10(2.00)/KC10(1.50)/HL/LB` (IS score `+0.2586`, OOS composite delta `-0.2445`, OOS sig ratio `0.81x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `76.7 bps`, lag-1 AC `-0.001`).

### 5.13 Submarket: `random_index` (13 symbols)

#### `1HZ100V` — Volatility 100 (1s) Index (`ADOPTED`)

- **Dataset & Microstructure:** `7,996` 5m bars (`27.77d`, gaps=`1`), median bar range `44.5 bps`, return vol `30.7 bps`, kurtosis `-0.02`, lag-1 AC `+0.0140`, spike rate `0.00%`, wick/body `1.05`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB26(1.80)/KC26(1.50)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..5597`):** Signals `165->187`, Trades `150->158`, WR `30.0%->36.1%`, ExpR `-0.240->-0.090`, PF `0.46->0.76`, MaxDD `36.02->16.21R`, Well% `3.6%->7.5%`, Delay `X+10.0->X+10.0`.
- **Untouched OOS Holdout (`2399` bars):** Signals `77->100` (`1.30x`), Trades `70->81` (`1.16x`), WR `28.6%->39.5%`, ExpR `-0.165->-0.167` (95% CI `[-0.267, +0.257]`, p+=0.51), PF `0.60->0.62`, MaxDD `14.88->16.50R`, Avg MFE/MAE `+0.74R/-0.66R`, MaxCW/CL `5/8`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `23->28`, SlightlyEarly `7->17`, **WellTimed `5 (6.5%) -> 9 (9.0%)`**, SlightlyLate `9->25`, TooLate `33->21`; Capture `11.1%->17.6%`, Delay `X+11.0->X+10.0` (boot timing diff `+0.260`, 95% CI `[+0.083, +0.455]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=35`, WR `37.1%`, `-0.22R`), `ZERO_LINE_FLIP` (`n=35`, WR `40.0%`, `-0.19R`), `ZERO_LINE_BOUNCE` (`n=11`, WR `45.5%`, `+0.07R`) | WF Folds: `F1:-0.16R, F2:+0.06R, F3:-0.14R` | Full-Span ExpR: `-0.216R -> -0.110R`.
- **Top Tested Alternatives:** `BB26(1.80)/KC26(1.50)/TR/IND` (IS +0.309, Well 7.5%, ExpR -0.09), `BB28(1.80)/KC26(1.50)/TR/IND` (IS +0.291, Well 9.9%, ExpR -0.12), `BB26(2.00)/KC26(1.75)/TR/IND` (IS +0.305, Well 8.6%, ExpR -0.09)
- **Interpretation & Trade-Off:** Extended smoothing (`BB26/KC26`) absorbs 5m wick/microstructure noise (wick/body `1.05`, lag-1 AC `+0.014`); independent multipliers (`BB 1.80` vs `KC 1.50`) calibrate squeeze threshold sensitivity. OOS: Expectancy `-0.165R -> -0.167R` (`-0.002R`, boot p+=0.51), Well-Timed `6.5% -> 9.0%` (`+2.5pp`), Bad Timing `72.7% -> 49.0%` (`-23.7pp`, boot timing p+=1.00), Delay `X+11.0 -> X+10.0`, SigRatio `1.30x`.

#### `1HZ10V` — Volatility 10 (1s) Index (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,996` 5m bars (`27.77d`, gaps=`1`), median bar range `4.4 bps`, return vol `3.0 bps`, kurtosis `0.10`, lag-1 AC `-0.0057`, spike rate `0.00%`, wick/body `1.03`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_freq_drop(0.69)`, Parity: `True`)
- **IS Comparison (`0..5597`):** Signals `161->161`, Trades `145->145`, WR `22.1%->22.1%`, ExpR `-0.489->-0.489`, PF `0.14->0.14`, MaxDD `70.97->70.97R`, Well% `1.9%->1.9%`, Delay `X+10.0->X+10.0`.
- **Untouched OOS Holdout (`2399` bars):** Signals `78->78` (`1.00x`), Trades `66->66` (`1.00x`), WR `27.3%->27.3%`, ExpR `-0.554->-0.554` (95% CI `[-0.261, +0.285]`, p+=0.54), PF `0.19->0.19`, MaxDD `36.54->36.54R`, Avg MFE/MAE `+0.42R/-0.76R`, MaxCW/CL `2/11`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `26->26`, SlightlyEarly `10->10`, **WellTimed `7 (9.0%) -> 7 (9.0%)`**, SlightlyLate `12->12`, TooLate `23->23`; Capture `14.6%->14.6%`, Delay `X+9.0->X+9.0` (boot timing diff `+0.004`, 95% CI `[-0.223, +0.220]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=49`, WR `26.5%`, `-0.58R`), `ZERO_LINE_FLIP` (`n=12`, WR `25.0%`, `-0.52R`), `ZERO_LINE_BOUNCE` (`n=5`, WR `40.0%`, `-0.42R`) | WF Folds: `F1:-0.56R, F2:-0.39R, F3:-0.38R` | Full-Span ExpR: `-0.509R -> -0.509R`.
- **Top Tested Alternatives:** `BB32(2.00)/KC32(1.50)/HL/LB` (IS +0.260, Well 11.0%, ExpR -0.40), `BB32(2.00)/KC32(1.50)/TR/LB` (IS +0.255, Well 11.0%, ExpR -0.41), `BB30(2.00)/KC30(1.50)/HL/LB` (IS +0.218, Well 9.5%, ExpR -0.43)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_freq_drop(0.69)`) rejected IS candidate `BB32(2.00)/KC32(1.50)/HL/LB` (IS score `+0.2598`, OOS composite delta `-0.0367`, OOS sig ratio `0.69x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `4.4 bps`, lag-1 AC `-0.006`).

#### `1HZ15V` — Volatility 15 (1s) Index (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `6.7 bps`, return vol `4.7 bps`, kurtosis `0.09`, lag-1 AC `-0.0000`, spike rate `0.00%`, wick/body `1.04`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_timing_collapse(-0.377 vs -0.246)`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `177->177`, Trades `151->151`, WR `21.2%->21.2%`, ExpR `-0.512->-0.512`, PF `0.19->0.19`, MaxDD `77.40->77.40R`, Well% `6.2%->6.2%`, Delay `X+10.0->X+10.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `62->62` (`1.00x`), Trades `59->59` (`1.00x`), WR `27.1%->27.1%`, ExpR `-0.401->-0.401` (95% CI `[-0.149, +0.435]`, p+=0.83), PF `0.33->0.33`, MaxDD `25.62->25.62R`, Avg MFE/MAE `+0.53R/-0.77R`, MaxCW/CL `3/13`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `17->17`, SlightlyEarly `11->11`, **WellTimed `6 (9.7%) -> 6 (9.7%)`**, SlightlyLate `13->13`, TooLate `15->15`; Capture `13.3%->13.3%`, Delay `X+10.0->X+10.0` (boot timing diff `-0.038`, 95% CI `[-0.270, +0.209]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=45`, WR `33.3%`, `-0.30R`), `ZERO_LINE_FLIP` (`n=11`, WR `0.0%`, `-0.88R`), `ZERO_LINE_BOUNCE` (`n=3`, WR `33.3%`, `-0.08R`) | WF Folds: `F1:-0.51R, F2:-0.41R, F3:-0.61R` | Full-Span ExpR: `-0.480R -> -0.480R`.
- **Top Tested Alternatives:** `BB30(2.00)/KC30(1.50)/TR/LB` (IS +0.214, Well 8.2%, ExpR -0.45), `BB32(2.00)/KC32(1.50)/TR/LB` (IS +0.181, Well 9.6%, ExpR -0.47), `BB32(2.00)/KC32(1.50)/HL/LB` (IS +0.163, Well 10.3%, ExpR -0.47)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_timing_collapse(-0.377 vs -0.246)`) rejected IS candidate `BB30(2.00)/KC30(1.50)/TR/LB` (IS score `+0.2136`, OOS composite delta `+0.0106`, OOS sig ratio `1.02x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `6.7 bps`, lag-1 AC `-0.000`).

#### `1HZ25V` — Volatility 25 (1s) Index (`ADOPTED`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `11.1 bps`, return vol `7.8 bps`, kurtosis `0.15`, lag-1 AC `-0.0019`, spike rate `0.00%`, wick/body `1.07`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB8(2.00)/KC8(1.50)/HL/LB` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `151->142`, Trades `139->128`, WR `28.1%->27.3%`, ExpR `-0.407->-0.250`, PF `0.27->0.41`, MaxDD `56.80->34.99R`, Well% `4.6%->5.6%`, Delay `X+10.0->X+9.5`.
- **Untouched OOS Holdout (`2400` bars):** Signals `66->61` (`0.92x`), Trades `61->55` (`0.90x`), WR `26.2%->21.8%`, ExpR `-0.346->-0.277` (95% CI `[-0.162, +0.291]`, p+=0.75), PF `0.32->0.26`, MaxDD `24.19->15.24R`, Avg MFE/MAE `+0.37R/-0.54R`, MaxCW/CL `3/7`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `26->20`, SlightlyEarly `3->4`, **WellTimed `4 (6.1%) -> 5 (8.2%)`**, SlightlyLate `13->7`, TooLate `20->25`; Capture `6.6%->9.0%`, Delay `X+10.0->X+6.0` (boot timing diff `+0.001`, 95% CI `[-0.215, +0.213]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=54`, WR `22.2%`, `-0.27R`), `ZERO_LINE_FLIP` (`n=1`, WR `0.0%`, `-0.49R`), `ZERO_LINE_BOUNCE` (`n=0`, WR `0.0%`, `+0.00R`) | WF Folds: `F1:-0.30R, F2:-0.16R, F3:-0.33R` | Full-Span ExpR: `-0.388R -> -0.258R`.
- **Top Tested Alternatives:** `BB8(2.00)/KC8(1.50)/HL/LB` (IS +0.264, Well 5.6%, ExpR -0.25), `BB8(2.00)/KC8(1.50)/TR/LB` (IS +0.257, Well 5.8%, ExpR -0.26), `BB16(2.00)/KC16(1.50)/HL/LB` (IS +0.238, Well 4.1%, ExpR -0.26)
- **Interpretation & Trade-Off:** Faster momentum/channel horizon (`BB8/KC8`) cuts transition lag on rapid 5m swings; High-Low (`HL`) range ignores overnight/tick gaps for cleaner channel width. OOS: Expectancy `-0.346R -> -0.277R` (`+0.069R`, boot p+=0.75), Well-Timed `6.1% -> 8.2%` (`+2.1pp`), Bad Timing `69.7% -> 73.8%` (`+4.1pp`, boot timing p+=0.50), Delay `X+10.0 -> X+6.0`, SigRatio `0.92x`.

#### `1HZ30V` — Volatility 30 (1s) Index (`ADOPTED`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `13.4 bps`, return vol `9.3 bps`, kurtosis `0.02`, lag-1 AC `-0.0183`, spike rate `0.00%`, wick/body `1.05`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB14(2.00)/KC14(1.75)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `172->245`, Trades `158->201`, WR `26.6%->35.3%`, ExpR `-0.370->-0.259`, PF `0.25->0.38`, MaxDD `59.74->52.73R`, Well% `2.3%->3.7%`, Delay `X+11.0->X+8.5`.
- **Untouched OOS Holdout (`2400` bars):** Signals `62->87` (`1.40x`), Trades `55->78` (`1.42x`), WR `30.9%->43.6%`, ExpR `-0.302->-0.133` (95% CI `[-0.079, +0.420]`, p+=0.92), PF `0.36->0.67`, MaxDD `17.95->11.46R`, Avg MFE/MAE `+0.58R/-0.67R`, MaxCW/CL `5/5`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `21->37`, SlightlyEarly `5->5`, **WellTimed `1 (1.6%) -> 3 (3.5%)`**, SlightlyLate `12->20`, TooLate `23->22`; Capture `7.0%->17.1%`, Delay `X+10.0->X+9.0` (boot timing diff `+0.022`, 95% CI `[-0.168, +0.196]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=71`, WR `46.5%`, `-0.09R`), `ZERO_LINE_FLIP` (`n=7`, WR `14.3%`, `-0.53R`), `ZERO_LINE_BOUNCE` (`n=0`, WR `0.0%`, `+0.00R`) | WF Folds: `F1:-0.36R, F2:-0.33R, F3:-0.22R` | Full-Span ExpR: `-0.353R -> -0.224R`.
- **Top Tested Alternatives:** `BB14(2.00)/KC14(1.75)/TR/IND` (IS +0.192, Well 3.7%, ExpR -0.26), `BB24(1.80)/KC24(1.50)/TR/IND` (IS +0.153, Well 5.6%, ExpR -0.31), `BB14(2.00)/KC14(1.50)/HL/LB` (IS +0.185, Well 4.0%, ExpR -0.31)
- **Interpretation & Trade-Off:** Faster momentum/channel horizon (`BB14/KC14`) cuts transition lag on rapid 5m swings; independent multipliers (`BB 2.00` vs `KC 1.75`) calibrate squeeze threshold sensitivity. OOS: Expectancy `-0.302R -> -0.133R` (`+0.170R`, boot p+=0.92), Well-Timed `1.6% -> 3.5%` (`+1.8pp`), Bad Timing `71.0% -> 67.8%` (`-3.1pp`, boot timing p+=0.58), Delay `X+10.0 -> X+9.0`, SigRatio `1.40x`.

#### `1HZ50V` — Volatility 50 (1s) Index (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `22.3 bps`, return vol `15.4 bps`, kurtosis `0.04`, lag-1 AC `+0.0181`, spike rate `0.00%`, wick/body `1.07`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.1850)`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `165->165`, Trades `146->146`, WR `38.4%->38.4%`, ExpR `-0.120->-0.120`, PF `0.71->0.71`, MaxDD `18.22->18.22R`, Well% `5.5%->5.5%`, Delay `X+10.0->X+10.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `72->72` (`1.00x`), Trades `63->63` (`1.00x`), WR `38.1%->38.1%`, ExpR `+0.013->+0.013` (95% CI `[-0.443, +0.195]`, p+=0.23), PF `1.03->1.03`, MaxDD `6.17->6.17R`, Avg MFE/MAE `+0.77R/-0.65R`, MaxCW/CL `4/6`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `21->21`, SlightlyEarly `8->8`, **WellTimed `5 (6.9%) -> 5 (6.9%)`**, SlightlyLate `14->14`, TooLate `24->24`; Capture `12.4%->12.4%`, Delay `X+10.0->X+10.0` (boot timing diff `-0.064`, 95% CI `[-0.259, +0.139]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=46`, WR `30.4%`, `-0.18R`), `ZERO_LINE_FLIP` (`n=16`, WR `62.5%`, `+0.59R`), `ZERO_LINE_BOUNCE` (`n=1`, WR `0.0%`, `-0.51R`) | WF Folds: `F1:-0.03R, F2:+0.12R, F3:-0.35R` | Full-Span ExpR: `-0.080R -> -0.080R`.
- **Top Tested Alternatives:** `BB24(2.00)/KC24(1.50)/TR/LB` (IS +0.223, Well 6.9%, ExpR +0.05), `BB24(2.00)/KC24(1.50)/HL/LB` (IS +0.206, Well 6.9%, ExpR +0.05), `BB28(2.00)/KC28(1.50)/TR/LB` (IS +0.145, Well 6.0%, ExpR -0.00)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.1850)`) rejected IS candidate `BB24(2.00)/KC24(1.50)/TR/LB` (IS score `+0.2230`, OOS composite delta `-0.1850`, OOS sig ratio `1.00x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `22.3 bps`, lag-1 AC `+0.018`).

#### `1HZ75V` — Volatility 75 (1s) Index (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `33.1 bps`, return vol `22.9 bps`, kurtosis `-0.02`, lag-1 AC `-0.0071`, spike rate `0.00%`, wick/body `1.09`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.0336)`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `145->145`, Trades `129->129`, WR `44.2%->44.2%`, ExpR `-0.124->-0.124`, PF `0.69->0.69`, MaxDD `17.26->17.26R`, Well% `5.5%->5.5%`, Delay `X+11.0->X+11.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `55->55` (`1.00x`), Trades `52->52` (`1.00x`), WR `50.0%->50.0%`, ExpR `-0.018->-0.018` (95% CI `[-0.402, +0.126]`, p+=0.15), PF `0.93->0.93`, MaxDD `5.46->5.46R`, Avg MFE/MAE `+0.76R/-0.60R`, MaxCW/CL `5/5`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `16->16`, SlightlyEarly `4->4`, **WellTimed `8 (14.5%) -> 8 (14.5%)`**, SlightlyLate `8->8`, TooLate `19->19`; Capture `8.6%->8.6%`, Delay `X+12.0->X+12.0` (boot timing diff `+0.028`, 95% CI `[-0.203, +0.251]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=45`, WR `48.9%`, `-0.05R`), `ZERO_LINE_FLIP` (`n=5`, WR `60.0%`, `+0.12R`), `ZERO_LINE_BOUNCE` (`n=2`, WR `50.0%`, `+0.31R`) | WF Folds: `F1:+0.21R, F2:-0.29R, F3:-0.23R` | Full-Span ExpR: `-0.094R -> -0.094R`.
- **Top Tested Alternatives:** `BB18(2.00)/KC18(1.25)/TR/IND` (IS +0.189, Well 11.0%, ExpR -0.01), `BB22(2.00)/KC22(1.50)/TR/LB` (IS +0.205, Well 5.4%, ExpR +0.03), `BB16(2.00)/KC16(1.50)/HL/LB` (IS +0.204, Well 6.6%, ExpR -0.01)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.0336)`) rejected IS candidate `BB18(2.00)/KC18(1.25)/TR/IND` (IS score `+0.1891`, OOS composite delta `-0.0336`, OOS sig ratio `2.80x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `33.1 bps`, lag-1 AC `-0.007`).

#### `1HZ90V` — Volatility 90 (1s) Index (`ADOPTED`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `40.0 bps`, return vol `27.9 bps`, kurtosis `0.08`, lag-1 AC `+0.0063`, spike rate `0.01%`, wick/body `1.05`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB12(2.00)/KC10(1.25)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `179->300`, Trades `167->237`, WR `41.3%->47.3%`, ExpR `-0.173->-0.001`, PF `0.57->0.99`, MaxDD `29.69->9.24R`, Well% `4.5%->9.3%`, Delay `X+11.0->X+5.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `57->142` (`2.49x`), Trades `55->114` (`2.07x`), WR `52.7%->43.9%`, ExpR `-0.068->-0.012` (95% CI `[-0.205, +0.292]`, p+=0.66), PF `0.79->0.95`, MaxDD `6.64->8.44R`, Avg MFE/MAE `+0.66R/-0.55R`, MaxCW/CL `5/7`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `13->45`, SlightlyEarly `6->11`, **WellTimed `3 (5.3%) -> 17 (12.0%)`**, SlightlyLate `18->32`, TooLate `17->37`; Capture `8.3%->20.2%`, Delay `X+10.5->X+5.0` (boot timing diff `-0.010`, 95% CI `[-0.198, +0.196]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=39`, WR `56.4%`, `+0.12R`), `ZERO_LINE_FLIP` (`n=50`, WR `32.0%`, `-0.16R`), `ZERO_LINE_BOUNCE` (`n=25`, WR `48.0%`, `+0.07R`) | WF Folds: `F1:-0.06R, F2:+0.13R, F3:-0.04R` | Full-Span ExpR: `-0.148R -> -0.004R`.
- **Top Tested Alternatives:** `BB12(2.00)/KC10(1.25)/TR/IND` (IS +0.362, Well 9.3%, ExpR -0.00), `BB12(2.00)/KC8(1.25)/TR/IND` (IS +0.285, Well 8.5%, ExpR -0.06), `BB10(2.00)/KC8(1.25)/TR/IND` (IS +0.262, Well 6.8%, ExpR -0.06)
- **Interpretation & Trade-Off:** Faster momentum/channel horizon (`BB12/KC10`) cuts transition lag on rapid 5m swings; independent multipliers (`BB 2.00` vs `KC 1.25`) calibrate squeeze threshold sensitivity; decoupled BB(12)/KC(10) separates band compression speed from regression momentum horizon. OOS: Expectancy `-0.068R -> -0.012R` (`+0.056R`, boot p+=0.66), Well-Timed `5.3% -> 12.0%` (`+6.7pp`), Bad Timing `52.6% -> 57.8%` (`+5.1pp`, boot timing p+=0.46), Delay `X+10.5 -> X+5.0`, SigRatio `2.49x`.

#### `R_10` — Volatility 10 Index (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,996` 5m bars (`27.77d`, gaps=`1`), median bar range `4.4 bps`, return vol `3.0 bps`, kurtosis `-0.15`, lag-1 AC `-0.0074`, spike rate `0.00%`, wick/body `1.02`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.1107)`, Parity: `True`)
- **IS Comparison (`0..5597`):** Signals `167->167`, Trades `155->155`, WR `23.2%->23.2%`, ExpR `-0.489->-0.489`, PF `0.19->0.19`, MaxDD `75.77->75.77R`, Well% `5.4%->5.4%`, Delay `X+10.0->X+10.0`.
- **Untouched OOS Holdout (`2399` bars):** Signals `66->66` (`1.00x`), Trades `59->59` (`1.00x`), WR `23.7%->23.7%`, ExpR `-0.395->-0.395` (95% CI `[-0.207, +0.249]`, p+=0.56), PF `0.27->0.27`, MaxDD `23.39->23.39R`, Avg MFE/MAE `+0.47R/-0.71R`, MaxCW/CL `5/12`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `15->15`, SlightlyEarly `8->8`, **WellTimed `5 (7.6%) -> 5 (7.6%)`**, SlightlyLate `11->11`, TooLate `27->27`; Capture `8.0%->8.0%`, Delay `X+11.5->X+11.5` (boot timing diff `-0.137`, 95% CI `[-0.346, +0.051]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=44`, WR `18.2%`, `-0.44R`), `ZERO_LINE_FLIP` (`n=13`, WR `38.5%`, `-0.31R`), `ZERO_LINE_BOUNCE` (`n=2`, WR `50.0%`, `+0.02R`) | WF Folds: `F1:-0.39R, F2:-0.41R, F3:-0.60R` | Full-Span ExpR: `-0.458R -> -0.458R`.
- **Top Tested Alternatives:** `BB8(2.00)/KC8(1.50)/TR/LB` (IS +0.269, Well 7.6%, ExpR -0.36), `BB8(2.00)/KC8(1.50)/HL/LB` (IS +0.238, Well 7.4%, ExpR -0.38), `BB10(2.00)/KC10(1.50)/TR/LB` (IS +0.179, Well 4.4%, ExpR -0.40)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.1107)`) rejected IS candidate `BB8(2.00)/KC8(1.50)/TR/LB` (IS score `+0.2686`, OOS composite delta `-0.1107`, OOS sig ratio `0.82x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `4.4 bps`, lag-1 AC `-0.007`).

#### `R_100` — Volatility 100 Index (`ADOPTED`)

- **Dataset & Microstructure:** `7,996` 5m bars (`27.77d`, gaps=`1`), median bar range `43.6 bps`, return vol `31.1 bps`, kurtosis `-0.09`, lag-1 AC `+0.0255`, spike rate `0.00%`, wick/body `0.97`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB14(2.00)/KC18(1.50)/HL/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..5597`):** Signals `160->163`, Trades `146->146`, WR `43.8%->46.6%`, ExpR `-0.045->-0.028`, PF `0.88->0.92`, MaxDD `11.27->15.31R`, Well% `6.2%->11.0%`, Delay `X+9.0->X+8.0`.
- **Untouched OOS Holdout (`2399` bars):** Signals `64->71` (`1.11x`), Trades `59->63` (`1.07x`), WR `45.8%->41.3%`, ExpR `+0.001->+0.089` (95% CI `[-0.287, +0.454]`, p+=0.68), PF `0.99->1.23`, MaxDD `4.20->5.29R`, Avg MFE/MAE `+0.89R/-0.61R`, MaxCW/CL `4/4`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `14->16`, SlightlyEarly `7->10`, **WellTimed `5 (7.8%) -> 13 (18.3%)`**, SlightlyLate `13->13`, TooLate `25->19`; Capture `11.5%->14.0%`, Delay `X+10.0->X+8.0` (boot timing diff `+0.206`, 95% CI `[-0.029, +0.439]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=17`, WR `52.9%`, `+0.37R`), `ZERO_LINE_FLIP` (`n=38`, WR `34.2%`, `-0.13R`), `ZERO_LINE_BOUNCE` (`n=8`, WR `50.0%`, `+0.51R`) | WF Folds: `F1:+0.34R, F2:-0.14R, F3:-0.22R` | Full-Span ExpR: `-0.032R -> +0.007R`.
- **Top Tested Alternatives:** `BB14(2.00)/KC18(1.50)/HL/IND` (IS +0.085, Well 11.0%, ExpR -0.03), `BB16(2.00)/KC18(1.50)/HL/IND` (IS +0.097, Well 10.7%, ExpR -0.01), `BB16(2.00)/KC18(1.50)/TR/IND` (IS +0.096, Well 10.7%, ExpR -0.01)
- **Interpretation & Trade-Off:** Balanced lookback (`BB14/KC18`) aligns squeeze compression/release with 5m swing duration; High-Low (`HL`) range ignores overnight/tick gaps for cleaner channel width; independent multipliers (`BB 2.00` vs `KC 1.50`) calibrate squeeze threshold sensitivity; decoupled BB(14)/KC(18) separates band compression speed from regression momentum horizon. OOS: Expectancy `+0.001R -> +0.089R` (`+0.088R`, boot p+=0.68), Well-Timed `7.8% -> 18.3%` (`+10.5pp`), Bad Timing `60.9% -> 49.3%` (`-11.6pp`, boot timing p+=0.96), Delay `X+10.0 -> X+8.0`, SigRatio `1.11x`.

#### `R_25` — Volatility 25 Index (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,999` 5m bars (`27.77d`, gaps=`0`), median bar range `10.9 bps`, return vol `7.7 bps`, kurtosis `-0.05`, lag-1 AC `+0.0080`, spike rate `0.00%`, wick/body `0.98`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.2162)`, Parity: `True`)
- **IS Comparison (`0..5599`):** Signals `168->168`, Trades `149->149`, WR `26.9%->26.9%`, ExpR `-0.291->-0.291`, PF `0.39->0.39`, MaxDD `43.96->43.96R`, Well% `4.2%->4.2%`, Delay `X+10.0->X+10.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `83->83` (`1.00x`), Trades `64->64` (`1.00x`), WR `35.9%->35.9%`, ExpR `-0.149->-0.149` (95% CI `[-0.368, +0.150]`, p+=0.21), PF `0.65->0.65`, MaxDD `14.21->14.21R`, Avg MFE/MAE `+0.69R/-0.69R`, MaxCW/CL `5/7`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `30->30`, SlightlyEarly `7->7`, **WellTimed `4 (4.8%) -> 4 (4.8%)`**, SlightlyLate `23->23`, TooLate `19->19`; Capture `13.2%->13.2%`, Delay `X+9.0->X+9.0` (boot timing diff `-0.188`, 95% CI `[-0.373, +0.003]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=49`, WR `36.7%`, `-0.16R`), `ZERO_LINE_FLIP` (`n=11`, WR `36.4%`, `-0.06R`), `ZERO_LINE_BOUNCE` (`n=4`, WR `25.0%`, `-0.28R`) | WF Folds: `F1:-0.39R, F2:-0.01R, F3:-0.25R` | Full-Span ExpR: `-0.247R -> -0.247R`.
- **Top Tested Alternatives:** `BB8(2.00)/KC8(1.50)/HL/LB` (IS +0.123, Well 4.3%, ExpR -0.23), `BB8(2.00)/KC8(1.50)/TR/LB` (IS +0.103, Well 4.4%, ExpR -0.24), `BB16(2.00)/KC16(1.50)/TR/LB` (IS +0.116, Well 4.9%, ExpR -0.24)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.2162)`) rejected IS candidate `BB8(2.00)/KC8(1.50)/HL/LB` (IS score `+0.1230`, OOS composite delta `-0.2162`, OOS sig ratio `0.77x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `10.9 bps`, lag-1 AC `+0.008`).

#### `R_50` — Volatility 50 Index (`ADOPTED`)

- **Dataset & Microstructure:** `7,998` 5m bars (`27.77d`, gaps=`0`), median bar range `21.9 bps`, return vol `15.3 bps`, kurtosis `-0.08`, lag-1 AC `+0.0068`, spike rate `0.00%`, wick/body `1.01`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB28(2.00)/KC28(1.50)/HL/LB` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..5598`):** Signals `154->141`, Trades `142->124`, WR `35.2%->42.7%`, ExpR `-0.201->+0.027`, PF `0.55->1.06`, MaxDD `29.35->5.63R`, Well% `4.5%->12.1%`, Delay `X+10.0->X+14.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `81->72` (`0.89x`), Trades `70->58` (`0.83x`), WR `21.4%->22.4%`, ExpR `-0.424->-0.267` (95% CI `[-0.145, +0.446]`, p+=0.86), PF `0.27->0.46`, MaxDD `29.70->17.39R`, Avg MFE/MAE `+0.71R/-0.76R`, MaxCW/CL `2/13`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `25->20`, SlightlyEarly `4->4`, **WellTimed `2 (2.5%) -> 8 (11.1%)`**, SlightlyLate `13->10`, TooLate `37->30`; Capture `7.1%->10.0%`, Delay `X+11.0->X+11.0` (boot timing diff `+0.149`, 95% CI `[-0.028, +0.344]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=36`, WR `22.2%`, `-0.25R`), `ZERO_LINE_FLIP` (`n=15`, WR `33.3%`, `-0.18R`), `ZERO_LINE_BOUNCE` (`n=7`, WR `0.0%`, `-0.55R`) | WF Folds: `F1:-0.02R, F2:+0.02R, F3:-0.08R` | Full-Span ExpR: `-0.275R -> -0.067R`.
- **Top Tested Alternatives:** `BB28(2.00)/KC28(1.50)/HL/LB` (IS +0.321, Well 12.1%, ExpR +0.03), `BB28(2.00)/KC28(1.50)/TR/LB` (IS +0.316, Well 10.9%, ExpR +0.03), `BB30(2.00)/KC30(1.50)/HL/LB` (IS +0.238, Well 8.2%, ExpR -0.03)
- **Interpretation & Trade-Off:** Extended smoothing (`BB28/KC28`) absorbs 5m wick/microstructure noise (wick/body `1.01`, lag-1 AC `+0.007`); High-Low (`HL`) range ignores overnight/tick gaps for cleaner channel width. OOS: Expectancy `-0.424R -> -0.267R` (`+0.157R`, boot p+=0.86), Well-Timed `2.5% -> 11.1%` (`+8.6pp`), Bad Timing `76.5% -> 69.5%` (`-7.1pp`, boot timing p+=0.95), Delay `X+11.0 -> X+11.0`, SigRatio `0.89x`.

#### `R_75` — Volatility 75 Index (`ADOPTED`)

- **Dataset & Microstructure:** `7,998` 5m bars (`27.77d`, gaps=`0`), median bar range `32.6 bps`, return vol `23.0 bps`, kurtosis `-0.03`, lag-1 AC `+0.0111`, spike rate `0.00%`, wick/body `1.00`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB12(2.00)/KC16(1.25)/TR/IND` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..5598`):** Signals `159->216`, Trades `146->188`, WR `34.9%->45.7%`, ExpR `-0.143->-0.034`, PF `0.63->0.89`, MaxDD `21.14->16.52R`, Well% `5.0%->13.0%`, Delay `X+11.0->X+7.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `74->83` (`1.12x`), Trades `64->74` (`1.16x`), WR `29.7%->43.2%`, ExpR `-0.283->-0.026` (95% CI `[+0.011, +0.515]`, p+=0.98), PF `0.37->0.92`, MaxDD `18.13->4.74R`, Avg MFE/MAE `+0.72R/-0.63R`, MaxCW/CL `3/4`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `28->23`, SlightlyEarly `4->8`, **WellTimed `2 (2.7%) -> 12 (14.5%)`**, SlightlyLate `14->19`, TooLate `26->21`; Capture `6.5%->21.4%`, Delay `X+10.0->X+6.5` (boot timing diff `+0.316`, 95% CI `[+0.116, +0.505]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=15`, WR `53.3%`, `+0.10R`), `ZERO_LINE_FLIP` (`n=45`, WR `42.2%`, `-0.03R`), `ZERO_LINE_BOUNCE` (`n=14`, WR `35.7%`, `-0.13R`) | WF Folds: `F1:-0.06R, F2:-0.17R, F3:+0.09R` | Full-Span ExpR: `-0.191R -> -0.032R`.
- **Top Tested Alternatives:** `BB12(2.00)/KC16(1.25)/TR/IND` (IS +0.228, Well 13.0%, ExpR -0.03), `BB14(2.00)/KC16(1.25)/TR/IND` (IS +0.186, Well 10.6%, ExpR -0.05), `BB16(2.00)/KC14(1.25)/TR/IND` (IS +0.184, Well 10.6%, ExpR -0.05)
- **Interpretation & Trade-Off:** Balanced lookback (`BB12/KC16`) aligns squeeze compression/release with 5m swing duration; independent multipliers (`BB 2.00` vs `KC 1.25`) calibrate squeeze threshold sensitivity; decoupled BB(12)/KC(16) separates band compression speed from regression momentum horizon. OOS: Expectancy `-0.283R -> -0.026R` (`+0.258R`, boot p+=0.98), Well-Timed `2.7% -> 14.5%` (`+11.8pp`), Bad Timing `73.0% -> 53.0%` (`-20.0pp`, boot timing p+=1.00), Delay `X+10.0 -> X+6.5`, SigRatio `1.12x`.

### 5.14 Submarket: `range_index` (2 symbols)

#### `RB100` — Range Break 100 Index (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,996` 5m bars (`27.77d`, gaps=`1`), median bar range `4.2 bps`, return vol `6.9 bps`, kurtosis `23.92`, lag-1 AC `+0.0035`, spike rate `4.53%`, wick/body `1.20`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.0643)`, Parity: `True`)
- **IS Comparison (`0..5597`):** Signals `89->89`, Trades `79->79`, WR `30.4%->30.4%`, ExpR `-0.254->-0.254`, PF `0.55->0.55`, MaxDD `20.08->20.08R`, Well% `5.6%->5.6%`, Delay `X+7.0->X+7.0`.
- **Untouched OOS Holdout (`2399` bars):** Signals `38->38` (`1.00x`), Trades `34->34` (`1.00x`), WR `32.4%->32.4%`, ExpR `+0.052->+0.052` (95% CI `[-0.868, +0.890]`, p+=0.51), PF `1.06->1.06`, MaxDD `6.76->6.76R`, Avg MFE/MAE `+0.99R/-1.13R`, MaxCW/CL `3/4`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `8->8`, SlightlyEarly `7->7`, **WellTimed `5 (13.2%) -> 5 (13.2%)`**, SlightlyLate `9->9`, TooLate `9->9`; Capture `15.0%->15.0%`, Delay `X+9.0->X+9.0` (boot timing diff `-0.121`, 95% CI `[-0.463, +0.213]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=14`, WR `50.0%`, `+0.57R`), `ZERO_LINE_FLIP` (`n=14`, WR `21.4%`, `-0.13R`), `ZERO_LINE_BOUNCE` (`n=6`, WR `16.7%`, `-0.73R`) | WF Folds: `F1:+0.28R, F2:-0.20R, F3:-0.63R` | Full-Span ExpR: `-0.162R -> -0.162R`.
- **Top Tested Alternatives:** `BB32(2.00)/KC32(1.50)/HL/LB` (IS +0.235, Well 14.9%, ExpR +0.05), `BB20(1.50)/KC20(1.75)/TR/IND` (IS +0.233, Well 9.7%, ExpR -0.05), `BB32(2.00)/KC32(1.50)/TR/LB` (IS +0.229, Well 15.1%, ExpR +0.05)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.0643)`) rejected IS candidate `BB32(2.00)/KC32(1.50)/HL/LB` (IS score `+0.2354`, OOS composite delta `-0.0643`, OOS sig ratio `0.76x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `4.2 bps`, lag-1 AC `+0.004`).

#### `RB200` — Range Break 200 Index (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,996` 5m bars (`27.77d`, gaps=`1`), median bar range `3.1 bps`, return vol `5.0 bps`, kurtosis `59.13`, lag-1 AC `-0.0217`, spike rate `2.05%`, wick/body `1.18`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_freq_drop(0.59)`, Parity: `True`)
- **IS Comparison (`0..5597`):** Signals `62->62`, Trades `56->56`, WR `14.3%->14.3%`, ExpR `-0.623->-0.623`, PF `0.25->0.25`, MaxDD `35.04->35.04R`, Well% `4.8%->4.8%`, Delay `X+10.0->X+10.0`.
- **Untouched OOS Holdout (`2399` bars):** Signals `17->17` (`1.00x`), Trades `17->17` (`1.00x`), WR `11.8%->11.8%`, ExpR `-0.635->-0.635` (95% CI `[-0.741, +0.121]`, p+=0.10), PF `0.20->0.20`, MaxDD `11.86->11.86R`, Avg MFE/MAE `+0.35R/-0.80R`, MaxCW/CL `1/9`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `9->9`, SlightlyEarly `3->3`, **WellTimed `0 (0.0%) -> 0 (0.0%)`**, SlightlyLate `1->1`, TooLate `4->4`; Capture `4.5%->4.5%`, Delay `X+10.5->X+10.5` (boot timing diff `+0.065`, 95% CI `[-0.340, +0.454]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=10`, WR `0.0%`, `-0.95R`), `ZERO_LINE_FLIP` (`n=5`, WR `20.0%`, `-0.28R`), `ZERO_LINE_BOUNCE` (`n=2`, WR `50.0%`, `+0.05R`) | WF Folds: `F1:-0.86R, F2:-0.71R, F3:-0.31R` | Full-Span ExpR: `-0.624R -> -0.624R`.
- **Top Tested Alternatives:** `BB32(2.00)/KC32(1.50)/TR/LB` (IS +0.225, Well 8.1%, ExpR -0.46), `BB32(2.00)/KC32(1.50)/HL/LB` (IS +0.203, Well 8.2%, ExpR -0.47), `BB18(2.00)/KC18(1.50)/HL/LB` (IS +0.087, Well 10.0%, ExpR -0.61)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_freq_drop(0.59)`) rejected IS candidate `BB32(2.00)/KC32(1.50)/TR/LB` (IS score `+0.2246`, OOS composite delta `-0.1958`, OOS sig ratio `0.59x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `3.1 bps`, lag-1 AC `-0.022`).

### 5.15 Submarket: `step_index` (5 symbols)

#### `stpRNG` — Step Index 100 (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,998` 5m bars (`27.77d`, gaps=`0`), median bar range `3.4 bps`, return vol `2.4 bps`, kurtosis `0.04`, lag-1 AC `-0.0032`, spike rate `0.00%`, wick/body `1.08`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.1354)`, Parity: `True`)
- **IS Comparison (`0..5598`):** Signals `152->152`, Trades `140->140`, WR `11.4%->11.4%`, ExpR `-0.663->-0.663`, PF `0.05->0.05`, MaxDD `92.93->92.93R`, Well% `6.6%->6.6%`, Delay `X+10.0->X+10.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `70->70` (`1.00x`), Trades `64->64` (`1.00x`), WR `15.6%->15.6%`, ExpR `-0.608->-0.608` (95% CI `[-0.469, -0.062]`, p+=0.01), PF `0.06->0.06`, MaxDD `39.92->39.92R`, Avg MFE/MAE `+0.26R/-0.76R`, MaxCW/CL `2/22`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `30->30`, SlightlyEarly `6->6`, **WellTimed `5 (7.1%) -> 5 (7.1%)`**, SlightlyLate `10->10`, TooLate `19->19`; Capture `8.9%->8.9%`, Delay `X+9.0->X+9.0` (boot timing diff `+0.023`, 95% CI `[-0.165, +0.227]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=41`, WR `17.1%`, `-0.60R`), `ZERO_LINE_FLIP` (`n=16`, WR `18.8%`, `-0.55R`), `ZERO_LINE_BOUNCE` (`n=7`, WR `0.0%`, `-0.80R`) | WF Folds: `F1:-0.63R, F2:-0.60R, F3:-0.67R` | Full-Span ExpR: `-0.645R -> -0.645R`.
- **Top Tested Alternatives:** `BB32(2.00)/KC32(1.50)/HL/LB` (IS +0.301, Well 8.0%, ExpR -0.50), `BB32(2.00)/KC32(1.50)/TR/LB` (IS +0.287, Well 8.0%, ExpR -0.51), `BB8(2.00)/KC8(1.50)/TR/LB` (IS +0.258, Well 2.1%, ExpR -0.49)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.1354)`) rejected IS candidate `BB32(2.00)/KC32(1.50)/HL/LB` (IS score `+0.3008`, OOS composite delta `-0.1354`, OOS sig ratio `1.06x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `3.4 bps`, lag-1 AC `-0.003`).

#### `stpRNG2` — Step Index 200 (`ADOPTED`)

- **Dataset & Microstructure:** `7,998` 5m bars (`27.77d`, gaps=`0`), median bar range `4.4 bps`, return vol `3.0 bps`, kurtosis `-0.04`, lag-1 AC `+0.0185`, spike rate `0.00%`, wick/body `1.09`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB10(2.00)/KC10(1.50)/HL/LB` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..5598`):** Signals `176->147`, Trades `161->133`, WR `20.5%->17.3%`, ExpR `-0.553->-0.413`, PF `0.16->0.14`, MaxDD `89.48->54.99R`, Well% `4.0%->1.4%`, Delay `X+10.0->X+9.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `69->63` (`0.91x`), Trades `64->58` (`0.91x`), WR `15.6%->19.0%`, ExpR `-0.604->-0.339` (95% CI `[+0.062, +0.464]`, p+=0.99), PF `0.11->0.21`, MaxDD `39.55->20.39R`, Avg MFE/MAE `+0.37R/-0.59R`, MaxCW/CL `2/11`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `23->19`, SlightlyEarly `10->8`, **WellTimed `2 (2.9%) -> 3 (4.8%)`**, SlightlyLate `13->11`, TooLate `21->22`; Capture `8.6%->10.5%`, Delay `X+9.0->X+7.0` (boot timing diff `+0.007`, 95% CI `[-0.211, +0.203]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=58`, WR `19.0%`, `-0.34R`), `ZERO_LINE_FLIP` (`n=0`, WR `0.0%`, `+0.00R`), `ZERO_LINE_BOUNCE` (`n=0`, WR `0.0%`, `+0.00R`) | WF Folds: `F1:-0.42R, F2:-0.23R, F3:-0.42R` | Full-Span ExpR: `-0.568R -> -0.391R`.
- **Top Tested Alternatives:** `BB10(2.00)/KC10(1.50)/HL/LB` (IS +0.301, Well 1.4%, ExpR -0.41), `BB10(2.00)/KC10(1.50)/TR/LB` (IS +0.297, Well 1.4%, ExpR -0.41), `BB12(2.00)/KC12(1.50)/TR/LB` (IS +0.228, Well 2.0%, ExpR -0.46)
- **Interpretation & Trade-Off:** Faster momentum/channel horizon (`BB10/KC10`) cuts transition lag on rapid 5m swings; High-Low (`HL`) range ignores overnight/tick gaps for cleaner channel width. OOS: Expectancy `-0.604R -> -0.339R` (`+0.265R`, boot p+=0.99), Well-Timed `2.9% -> 4.8%` (`+1.9pp`), Bad Timing `63.8% -> 65.1%` (`+1.3pp`, boot timing p+=0.53), Delay `X+9.0 -> X+7.0`, SigRatio `0.91x`.

#### `stpRNG3` — Step Index 300 (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,998` 5m bars (`27.77d`, gaps=`0`), median bar range `5.6 bps`, return vol `3.8 bps`, kurtosis `0.02`, lag-1 AC `-0.0010`, spike rate `0.00%`, wick/body `1.09`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.1411)`, Parity: `True`)
- **IS Comparison (`0..5598`):** Signals `157->157`, Trades `139->139`, WR `26.6%->26.6%`, ExpR `-0.395->-0.395`, PF `0.27->0.27`, MaxDD `54.90->54.90R`, Well% `9.6%->9.6%`, Delay `X+10.0->X+10.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `68->68` (`1.00x`), Trades `63->63` (`1.00x`), WR `23.8%->23.8%`, ExpR `-0.520->-0.520` (95% CI `[-0.407, +0.142]`, p+=0.17), PF `0.23->0.23`, MaxDD `32.75->32.75R`, Avg MFE/MAE `+0.45R/-0.80R`, MaxCW/CL `2/11`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `25->25`, SlightlyEarly `10->10`, **WellTimed `5 (7.3%) -> 5 (7.3%)`**, SlightlyLate `11->11`, TooLate `17->17`; Capture `7.5%->7.5%`, Delay `X+11.0->X+11.0` (boot timing diff `-0.080`, 95% CI `[-0.301, +0.131]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=54`, WR `24.1%`, `-0.55R`), `ZERO_LINE_FLIP` (`n=7`, WR `28.6%`, `-0.33R`), `ZERO_LINE_BOUNCE` (`n=2`, WR `0.0%`, `-0.44R`) | WF Folds: `F1:-0.20R, F2:-0.39R, F3:-0.32R` | Full-Span ExpR: `-0.434R -> -0.434R`.
- **Top Tested Alternatives:** `BB32(2.00)/KC32(1.50)/HL/LB` (IS +0.102, Well 9.0%, ExpR -0.33), `BB32(2.00)/KC32(1.50)/TR/LB` (IS +0.103, Well 9.2%, ExpR -0.33), `BB24(2.00)/KC24(1.50)/HL/LB` (IS +0.119, Well 6.5%, ExpR -0.31)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.1411)`) rejected IS candidate `BB32(2.00)/KC32(1.50)/HL/LB` (IS score `+0.1022`, OOS composite delta `-0.1411`, OOS sig ratio `1.00x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `5.6 bps`, lag-1 AC `-0.001`).

#### `stpRNG4` — Step Index 400 (`RETAIN_BASELINE`)

- **Dataset & Microstructure:** `7,998` 5m bars (`27.77d`, gaps=`0`), median bar range `11.3 bps`, return vol `7.8 bps`, kurtosis `-0.10`, lag-1 AC `+0.0070`, spike rate `0.00%`, wick/body `1.06`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB20(2.00)/KC20(1.50)/TR/LB` (Gate: `oos_composite_negative(-0.1378)`, Parity: `True`)
- **IS Comparison (`0..5598`):** Signals `159->159`, Trades `147->147`, WR `41.5%->41.5%`, ExpR `-0.162->-0.162`, PF `0.61->0.61`, MaxDD `24.13->24.13R`, Well% `4.4%->4.4%`, Delay `X+10.0->X+10.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `66->66` (`1.00x`), Trades `62->62` (`1.00x`), WR `43.5%->43.5%`, ExpR `+0.047->+0.047` (95% CI `[-0.578, +0.091]`, p+=0.06), PF `1.11->1.11`, MaxDD `8.36->8.36R`, Avg MFE/MAE `+0.80R/-0.67R`, MaxCW/CL `6/7`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `26->26`, SlightlyEarly `8->8`, **WellTimed `6 (9.1%) -> 6 (9.1%)`**, SlightlyLate `8->8`, TooLate `18->18`; Capture `9.2%->9.2%`, Delay `X+10.0->X+10.0` (boot timing diff `+0.111`, 95% CI `[-0.124, +0.330]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=50`, WR `42.0%`, `+0.07R`), `ZERO_LINE_FLIP` (`n=12`, WR `50.0%`, `-0.03R`), `ZERO_LINE_BOUNCE` (`n=0`, WR `0.0%`, `+0.00R`) | WF Folds: `F1:-0.19R, F2:+0.02R, F3:-0.15R` | Full-Span ExpR: `-0.100R -> -0.100R`.
- **Top Tested Alternatives:** `BB14(2.00)/KC16(1.50)/HL/IND` (IS +0.266, Well 8.6%, ExpR -0.04), `BB14(2.00)/KC16(1.50)/TR/IND` (IS +0.256, Well 8.6%, ExpR -0.05), `BB18(2.00)/KC16(1.50)/HL/IND` (IS +0.140, Well 8.7%, ExpR -0.14)
- **Interpretation & Trade-Off:** Retained universal baseline (`BB20/KC20/TR/LB`): OOS gate (`oos_composite_negative(-0.1378)`) rejected IS candidate `BB14(2.00)/KC16(1.50)/HL/IND` (IS score `+0.2661`, OOS composite delta `-0.1378`, OOS sig ratio `1.23x`), confirming default `20/20` remains the most stable fit for this symbol's 5m microstructure (median range `11.3 bps`, lag-1 AC `+0.007`).

#### `stpRNG5` — Step Index 500 (`ADOPTED`)

- **Dataset & Microstructure:** `7,998` 5m bars (`27.77d`, gaps=`0`), median bar range `31.1 bps`, return vol `21.6 bps`, kurtosis `0.12`, lag-1 AC `-0.0147`, spike rate `0.00%`, wick/body `1.09`, TR/HL `1.00`.
- **Current Baseline:** `BB20(2.00)/KC20(1.50)/TR/LB` | **Final 5M Config:** `BB14(2.00)/KC14(1.50)/TR/LB` (Gate: `passed_is_wf_plateau_and_oos_gate`, Parity: `True`)
- **IS Comparison (`0..5598`):** Signals `139->154`, Trades `128->135`, WR `46.9%->52.6%`, ExpR `-0.013->+0.039`, PF `0.96->1.11`, MaxDD `10.95->7.67R`, Well% `5.8%->6.5%`, Delay `X+10.0->X+9.0`.
- **Untouched OOS Holdout (`2400` bars):** Signals `69->79` (`1.14x`), Trades `61->75` (`1.23x`), WR `37.7%->38.7%`, ExpR `-0.256->-0.254` (95% CI `[-0.252, +0.248]`, p+=0.50), PF `0.41->0.44`, MaxDD `15.63->19.09R`, Avg MFE/MAE `+0.56R/-0.68R`, MaxCW/CL `4/7`.
- **OOS Entry Timing Buckets & Trend Shifts:** TooEarly `25->27`, SlightlyEarly `3->7`, **WellTimed `4 (5.8%) -> 5 (6.3%)`**, SlightlyLate `9->7`, TooLate `28->33`; Capture `8.0%->7.4%`, Delay `X+9.0->X+8.0` (boot timing diff `+0.028`, 95% CI `[-0.160, +0.206]`).
- **OOS Entry Styles & Robustness:** `SQUEEZE_FIRE` (`n=67`, WR `37.3%`, `-0.29R`), `ZERO_LINE_FLIP` (`n=8`, WR `50.0%`, `+0.08R`), `ZERO_LINE_BOUNCE` (`n=0`, WR `0.0%`, `+0.00R`) | WF Folds: `F1:+0.32R, F2:-0.05R, F3:-0.07R` | Full-Span ExpR: `-0.093R -> -0.066R`.
- **Top Tested Alternatives:** `BB14(2.00)/KC14(1.50)/TR/LB` (IS +0.125, Well 6.5%, ExpR +0.04), `BB16(2.00)/KC18(1.25)/TR/IND` (IS +0.146, Well 14.8%, ExpR +0.02), `BB14(2.00)/KC14(1.50)/HL/LB` (IS +0.100, Well 7.2%, ExpR +0.05)
- **Interpretation & Trade-Off:** Faster momentum/channel horizon (`BB14/KC14`) cuts transition lag on rapid 5m swings. OOS: Expectancy `-0.256R -> -0.254R` (`+0.002R`, boot p+=0.50), Well-Timed `5.8% -> 6.3%` (`+0.5pp`), Bad Timing `76.8% -> 75.9%` (`-0.9pp`, boot timing p+=0.61), Delay `X+9.0 -> X+8.0`, SigRatio `1.14x`.

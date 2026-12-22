# Pirate AMTS v6 — Notification Design Showcase

Generated automatically by `scripts/verify_notifications.py --validate-layouts`.
Every sample below uses illustrative placeholder values solely to preview rendering structure.

## NEW_SIGNAL

**Reddit Title:** `🟢 BUY · Gold/USD (FRXXAUUSD) · M5 | #S-SIGDEM`

### 🟢 BUY · Gold/USD (FRXXAUUSD) · M5
*PIRATE AMTS v6 · SIGNAL CONFIRMED · #S-SIGDEM* · PB Setup  ·  R:R 1:2.0  ·  HTF BULL  ·  validated_v2

> **Trade Plan**  
> 🎯 **TARGET** · `2,656.00` · `+2.0R` · (+0.28%)  
> 📍 **ENTRY** · `2,648.50` · `0.0R`  
> ↳ **LIMIT** · `2,647.80` · `+0.19R` · (-0.03%)  
> 🛑 **STOP** · `2,644.75` · `-1.0R` · (-0.14%)

> **Action:** Execute BUY PB @ 2,648.50 · BE @1.00R (+0.00R) · Partial 50% @1.50R · Trail Static Milestone

**R:R:** `1:2.0` · **Profile:** `validated_v2` · **Stacking:** `Single Leg` · **HTF Anchor:** `BULL` · **Regime:** `TRENDING (42/0.41)` · **Execution:** `Pullback / Market @ 2,647.80`

**Stage:** **Signal ◉** ─ Entry ○ ─ BE ○ ─ Partial ○ ─ Trail ○ ─ Close ○  
^(Confirmed 10:40 UTC · #S-SIGDEM · metals_xauusd (validated_v2))

<sub>Validated: Discord Embed (`6 fields`) · Slack Block Kit (`7 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`3 sections`)</sub>

---

## POSITION_ACTIVE

**Reddit Title:** `🟢 ACTIVE · FRXXAUUSD BUY | #P-POSDEM`

### 🟢 ACTIVE · FRXXAUUSD BUY
*PIRATE AMTS v6 · POSITION OPEN · #P-POSDEM* · Gold/USD · PB · PAPER

> **Trade Plan**  
> 🎯 **TARGET** · `2,655.35` · `+2.0R` · (+0.28%)  
> ◆ **LIVE** · `2,648.40` · (+0.02%)  
> 📍 **ENTRY** · `2,647.85` · `0.0R`  
> 🛑 **INIT SL** · `2,644.10` · `-1.0R` · (-0.14%)

> **Action:** Track BUY @ 2,647.85 · SL 2,644.10 · TP 2,655.35
> `-1R [───◆──────] +2R · +0.15R`

**Entry Mode:** `Pullback / Market` · **Size:** `100% ($10 × 100x)` · **Mode:** `PAPER` · **Live R:** `+0.15R` · **Fill vs Ref:** `+0.26 ATR`

_Paper reference position active; initial risk locked._

**Stage:** Signal ● ─ **Entry ◉** ─ BE ○ ─ Partial ○ ─ Trail ○ ─ Close ○  
^(Opened 10:42 UTC · #P-POSDEM · PAPER · validated_v2)

<sub>Validated: Discord Embed (`5 fields`) · Slack Block Kit (`9 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`3 sections`)</sub>

---

## POSITION_UPDATE

**Reddit Title:** `🟢 FRXXAUUSD BUY · +0.72R | #P-POSDEM`

### 🟢 FRXXAUUSD BUY · +0.72R
*PIRATE AMTS v6 · LIVE UPDATE · #P-POSDEM* · Gold/USD · 10m elapsed · PAPER

> `-1R [───│━◆────] +2R · +0.72R`

**Price:** `2,650.55` · **Entry:** `2,647.85` · **Active SL:** `2,644.10` · **Target:** `2,655.35` · **MFE / MAE:** `+0.85R / -0.18R` · **Remaining:** `100%`

**Stage:** Signal ● ─ **Entry ◉** ─ BE ○ ─ Partial ○ ─ Trail ○ ─ Close ○  
^(10:50 UTC · #P-POSDEM · PAPER)

<sub>Validated: Discord Embed (`6 fields`) · Slack Block Kit (`6 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`3 sections`)</sub>

---

## BREAKEVEN_REACHED

**Reddit Title:** `🛡️ BREAKEVEN SECURED · FRXXAUUSD BUY | #P-POSDEM`

### 🛡️ BREAKEVEN SECURED · FRXXAUUSD BUY
*PIRATE AMTS v6 · RISK PROTECTED · #P-POSDEM* · Milestone +1.03R hit · PAPER

> **Action:** Move SL 2,644.10 ➜ 2,648.04 (+0.05R lock)
> **Path:** `SL 2,644.10 ➜ 2,648.04 (+0.05R lock)`
> `-1R [───│━━◆───] +2R · +1.03R`

**Entry:** `2,647.85` · **Protected SL:** `2,648.04` · **Current:** `2,651.70` · **Live R:** `+1.03R`

_Initial risk distance remains immutable for accurate R tracking._

**Stage:** Signal ● ─ Entry ● ─ **BE ◉** ─ Partial ○ ─ Trail ○ ─ Close ○  
^(10:55 UTC · #P-POSDEM · PAPER)

<sub>Validated: Discord Embed (`4 fields`) · Slack Block Kit (`8 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`3 sections`)</sub>

---

## PARTIAL_PROFIT

**Reddit Title:** `💰 PARTIAL TAKEN · FRXXAUUSD BUY | #P-POSDEM`

### 💰 PARTIAL TAKEN · FRXXAUUSD BUY
*PIRATE AMTS v6 · PARTIAL SECURED · #P-POSDEM* · 50% banked at +1.51R · 50% runner active

> **Action:** Bank 50% at 2,653.50 (+0.76R locked) · Trail 50% via ATR Chandelier
> `-1R [───│━━━━◆─] +2R · +1.51R`

**Fill Price:** `2,653.50` · **Banked R:** `+0.76R` · **Remaining:** `50%` · **Active SL:** `2,648.04` · **Peak MFE:** `+1.55R`

**Stage:** Signal ● ─ Entry ● ─ BE ● ─ **Partial ◉** ─ Trail ○ ─ Close ○  
^(11:03 UTC · #P-POSDEM · PAPER)

<sub>Validated: Discord Embed (`5 fields`) · Slack Block Kit (`7 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`3 sections`)</sub>

---

## STOP_UPDATED

**Reddit Title:** `📐 TRAILING STOP MOVED · FRXXAUUSD BUY | #P-POSDEM`

### 📐 TRAILING STOP MOVED · FRXXAUUSD BUY
*PIRATE AMTS v6 · STOP ADJUSTED · #P-POSDEM* · ATR Chandelier · +1.08R secured

> **Action:** Shift SL 2,648.04 ➜ 2,651.90 (+1.08R locked) · ATR Chandelier
> **Path:** `SL 2,648.04 ➜ 2,651.90 (+1.08R)`
> `-1R [───│━━━━◆─] +2R · +1.75R`

**New Stop:** `2,651.90` · **Stop R:** `+1.08R` · **Current:** `2,654.40` · **Engine:** `ATR Chandelier`

**Stage:** Signal ● ─ Entry ● ─ BE ● ─ Partial ● ─ **Trail ◉** ─ Close ○  
^(11:10 UTC · #P-POSDEM · PAPER)

<sub>Validated: Discord Embed (`4 fields`) · Slack Block Kit (`7 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`3 sections`)</sub>

---

## RUNNER_ACTIVE

**Reddit Title:** `⚡ PROFIT LOCKED · RUNNER · FRXXAUUSD BUY | #P-POSDEM`

### ⚡ PROFIT LOCKED · RUNNER · FRXXAUUSD BUY
*PIRATE AMTS v6 · RUNNER ENGAGED · #P-POSDEM* · Milestone +2.01R · Trailing 50% position

> **Action:** Raise floor to 2,653.47 · Let 50% runner ride
> `-1R [──│━━━━◆──] +3R · +2.01R`

**Current:** `2,655.40` · **Locked SL:** `2,653.47` · **Live R:** `+2.01R` · **Runner Size:** `50%`

**Stage:** Signal ● ─ Entry ● ─ BE ● ─ Partial ● ─ **Trail ◉** ─ Close ○  
^(11:15 UTC · #P-POSDEM · PAPER)

<sub>Validated: Discord Embed (`4 fields`) · Slack Block Kit (`7 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`3 sections`)</sub>

---

## TAKE_PROFIT_HIT

**Reddit Title:** `🏆 TARGET HIT · FRXXAUUSD BUY · +1.76R | #P-POSDEM`

### 🏆 TARGET HIT · FRXXAUUSD BUY · +1.76R
*PIRATE AMTS v6 · TARGET HIT · #P-POSDEM* · Gold/USD · PAPER · TP Hit

> **Action:** Settled +1.76R · TP Hit · 39m
> **Path:** `2,647.85 ➜ 2,655.35 (+0.28%)`

**Net Result:** `+1.76R` · **Outcome:** `WIN` · **Exit Reason:** `TP Hit` · **Duration:** `39m` · **MFE / MAE:** `+2.05R / -0.18R` · **Banked Partial:** `+0.76R`

**Stage:** Signal ● ─ Entry ● ─ BE ● ─ Partial ● ─ Trail ● ─ **Close ◉**  
^(Settled 11:21 UTC · #P-POSDEM · PAPER)

<sub>Validated: Discord Embed (`6 fields`) · Slack Block Kit (`7 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`3 sections`)</sub>

---

## POSITION_CLOSED

**Reddit Title:** `🛑 LOSS CAPPED · 1HZ75V SELL · -1.00R | #P-POSV75`

### 🛑 LOSS CAPPED · 1HZ75V SELL · -1.00R
*PIRATE AMTS v6 · TRADE SETTLED · #P-POSV75* · Volatility 75 (1s) Index · PAPER · SL Hit

> **Action:** Settled -1.00R · SL Hit · 24m
> **Path:** `12,450.25 ➜ 12,492.80 (+0.34%)`

**Net Result:** `-1.00R` · **Outcome:** `LOSS` · **Exit Reason:** `SL Hit` · **Duration:** `24m` · **MFE / MAE:** `+0.42R / -1.03R`

**Stage:** Signal ● ─ Entry ● ─ BE ● ─ Partial ● ─ Trail ● ─ **Close ◉**  
^(Settled 11:30 UTC · #P-POSV75 · PAPER)

<sub>Validated: Discord Embed (`5 fields`) · Slack Block Kit (`7 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`3 sections`)</sub>

---

## SIGNAL_INVALIDATED

**Reddit Title:** `⊘ INVALIDATED · FRXEURUSD BUY | #S-SIGEUR`

### ⊘ INVALIDATED · FRXEURUSD BUY
*PIRATE AMTS v6 · SIGNAL INVALIDATED · #S-SIGEUR* · EUR/USD · FLIP · No position opened

> **Action:** Cancel pending FRXEURUSD BUY order — not a stop-loss event

**Reason:** `Pending pullback limit expired after 2 bars without fill.` · **Status:** `Not Executed`

^(11:33 UTC · #S-SIGEUR)

<sub>Validated: Discord Embed (`2 fields`) · Slack Block Kit (`6 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`3 sections`)</sub>

---

## EXECUTION_FAILED

**Reddit Title:** `✕ ORDER REJECTED · R_100 BUY | #S-SIGR10`

### ✕ ORDER REJECTED · R_100 BUY
*PIRATE AMTS v6 · EXECUTION FAILED · #S-SIGR10* · PAPER execution attempt did not fill

> **Action:** No position opened — operator review recommended

**Instrument:** `R_100` · **Attempted Mode:** `DERIV_MULTIPLIER_LIVE` · **Error:** `Insufficient margin / broker timeout` · **Position:** `NONE OPENED`

^(11:35 UTC · #S-SIGR10)

<sub>Validated: Discord Embed (`4 fields`) · Slack Block Kit (`6 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`3 sections`)</sub>

---

## MARKET_CONDITION

**Reddit Title:** `◎ REGIME BRIEF · 94 INSTRUMENTS | #E-E12`

### ◎ REGIME BRIEF · 94 INSTRUMENTS
*PIRATE AMTS v6 · MARKET REGIME* · 51 Bull · 43 Bear · 38 Trending (60% Chop)

| Category | Direction | Regime |
| --- | --- | --- |
| **Crash / Boom** | `12▲ / 8▼` | 9 trending |
| **Volatility Indices** | `7▲ / 6▼` | 6 trending |
| **Forex Majors** | `8▲ / 5▼` | 5 trending |

^(11:40 UTC · Cross-Market Snapshot)

<sub>Validated: Discord Embed (`4 fields`) · Slack Block Kit (`6 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`3 sections`)</sub>

---

## DAILY_RECAP

**Reddit Title:** `◈ DAILY RECAP · +6.45R | #E-E13`

### ◈ DAILY RECAP · +6.45R
*PIRATE AMTS v6 · DAILY PERFORMANCE* · Last 24h · Paper 19 / Live 0 · OPERATIONAL

| Metric | Primary | Detail |
| --- | --- | --- |
| **Signals** | `28` | FLIP 17 / PB 11 |
| **Closed** | `19` | Paper 19 / Live 0 |
| **Win Rate** | `57.9%` | PF 1.62 |
| **Net Result** | `+6.45R` | Avg +0.34R |
| **Max Drawdown** | `-2.80R` | Top: 1HZ75V |

^(11:46 UTC · Paper & Live separated)

<sub>Validated: Discord Embed (`6 fields`) · Slack Block Kit (`6 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`3 sections`)</sub>

---

## PORTFOLIO_SUMMARY

**Reddit Title:** `◈ PORTFOLIO SNAPSHOT | #E-E14`

### ◈ PORTFOLIO SNAPSHOT
*PIRATE AMTS v6 · PORTFOLIO DIGEST* · Feed: DERIV_LIVE_94 · 94 Instruments

**Open Positions:** `3` · **Closed Trades:** `27` · **Win Rate:** `14.8%` · **Avg R:** `-1.65R` · **Profit Factor:** `0.22` · **Symbols:** `94`

^(11:48 UTC · Autonomous Robot)

<sub>Validated: Discord Embed (`6 fields`) · Slack Block Kit (`5 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`3 sections`)</sub>

---

## SYSTEM_ALERT

**Reddit Title:** `⚠ WebSocket Reconnecting | #E-E15`

### ⚠ WebSocket Reconnecting
*PIRATE AMTS v6 · CRITICAL ALERT* · Component: deriv_shard_2

**Component:** `deriv_shard_2` · **Severity:** `CRITICAL`

_Shard #2 exceeded stale threshold (180s); automatic recovery initiated._

^(11:50 UTC · #E-E15)

<sub>Validated: Discord Embed (`2 fields`) · Slack Block Kit (`6 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`3 sections`)</sub>

---

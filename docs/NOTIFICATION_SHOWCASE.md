# Pirate AMTS v6 — Notification Design Showcase

Generated automatically by `scripts/verify_notifications.py --validate-layouts`.
Every sample below uses illustrative placeholder values solely to preview rendering structure.

## NEW_SIGNAL

**Reddit Title:** `🟢 BUY · FRXXAUUSD · M5 | #S-SIGD`

### 🟢 BUY · FRXXAUUSD · M5  
*Gold/USD · PB · 1:2.0R*

> 🎯 **TP** · `2,656.00` · `+2.0R` · (+0.28%)  
> 📍 **ENTRY** · `2,648.50`  
> ↳ **LIMIT** · `2,647.80` · `+0.19R`  
> 🛡️ **SL** · `2,644.75` · `-1.0R` · (-0.14%)

⚡ BE +1.0R · 50% @ +1.5R · ATR Trail  
**Stage:** **Entry** › BE › Partial › Trail › Exit  
^(📊 BULL · validated_v2 · ⏱️ 10:40 UTC · #S-SIGD)

<sub>Validated: Discord Embed (`4 fields`) · Slack Block Kit (`3 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`1 sections`)</sub>

---

## POSITION_ACTIVE

**Reddit Title:** `🟢 ACTIVE · FRXXAUUSD BUY | #P-POSD`

### 🟢 ACTIVE · FRXXAUUSD BUY  
*Gold/USD · PB · PAPER*

> 🎯 **TP** · `2,655.35` · `+2.0R` · (+0.28%)  
> 📍 **ENTRY** · `2,647.85`  
> 🛡️ **SL** · `2,644.10` · `-1.0R` · (-0.14%)

⚡ Open @ 2,647.85 · Now 2,648.40  
**Stage:** **Entry** › BE › Partial › Trail › Exit  
^(PAPER · ⏱️ 10:42 UTC · #P-POSD)

<sub>Validated: Discord Embed (`3 fields`) · Slack Block Kit (`3 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`1 sections`)</sub>

---

## POSITION_UPDATE

**Reddit Title:** `🟢 FRXXAUUSD BUY · +0.72R | #P-POSD`

### 🟢 FRXXAUUSD BUY · +0.72R  
*PAPER · 10m*

> **`NOW 2,650.55 · SL 2,644.10`**

⚡ Peak +0.85R · Active  
**Stage:** **Entry** › BE › Partial › Trail › Exit  
^(⏱️ 10:50 UTC · #P-POSD)

<sub>Validated: Discord Embed (`0 fields`) · Slack Block Kit (`3 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`1 sections`)</sub>

---

## BREAKEVEN_REACHED

**Reddit Title:** `🛡️ BREAKEVEN · FRXXAUUSD BUY | #P-POSD`

### 🛡️ BREAKEVEN · FRXXAUUSD BUY  
*Move SL to +0.05R*

> **`SL 2,644.10 ➜ 2,648.04 (+0.05R)`**

⚡ Now 2,651.70 (+1.03R)  
**Stage:** Entry › **BE** › Partial › Trail › Exit  
^(PAPER · ⏱️ 10:55 UTC · #P-POSD)

<sub>Validated: Discord Embed (`0 fields`) · Slack Block Kit (`3 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`1 sections`)</sub>

---

## PARTIAL_PROFIT

**Reddit Title:** `🚀 PARTIAL 50% · FRXXAUUSD BUY | #P-POSD`

### 🚀 PARTIAL 50% · FRXXAUUSD BUY  
*+0.76R banked @ +1.51R*

> **`BANK 50% @ 2,653.50 (+0.76R)`**

⚡ 50% Runner · SL 2,648.04 · ATR Trail  
**Stage:** Entry › BE › **Partial** › Trail › Exit  
^(PAPER · ⏱️ 11:03 UTC · #P-POSD)

<sub>Validated: Discord Embed (`0 fields`) · Slack Block Kit (`3 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`1 sections`)</sub>

---

## STOP_UPDATED

**Reddit Title:** `📐 TRAIL SL · FRXXAUUSD BUY | #P-POSD`

### 📐 TRAIL SL · FRXXAUUSD BUY  
*ATR Trail · +1.08R locked*

> **`SL 2,648.04 ➜ 2,651.90 (+1.08R)`**

⚡ Now 2,654.40 (+1.75R) · ATR Trail  
**Stage:** Entry › BE › Partial › **Trail** › Exit  
^(PAPER · ⏱️ 11:10 UTC · #P-POSD)

<sub>Validated: Discord Embed (`0 fields`) · Slack Block Kit (`3 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`1 sections`)</sub>

---

## RUNNER_ACTIVE

**Reddit Title:** `🚀 RUNNER · FRXXAUUSD BUY · +2.01R | #P-POSD`

### 🚀 RUNNER · FRXXAUUSD BUY · +2.01R  
*50% active · Floor locked*

> **`NOW 2,655.40 · LOCK SL 2,653.47`**

⚡ 50% riding trend  
**Stage:** Entry › BE › Partial › **Trail** › Exit  
^(PAPER · ⏱️ 11:15 UTC · #P-POSD)

<sub>Validated: Discord Embed (`0 fields`) · Slack Block Kit (`3 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`1 sections`)</sub>

---

## TAKE_PROFIT_HIT

**Reddit Title:** `🏆 TP HIT · FRXXAUUSD BUY · +1.76R | #P-POSD`

### 🏆 TP HIT · FRXXAUUSD BUY · +1.76R  
*TP Hit · 39m*

> **`2,647.85 ➜ 2,655.35 (+0.28%)`**

⚡ TP Hit · Banked +0.76R · ⏱️ 39m  
**Stage:** Entry › BE › Partial › Trail › **Exit**  
^(PAPER · ⏱️ 11:21 UTC · #P-POSD)

<sub>Validated: Discord Embed (`0 fields`) · Slack Block Kit (`3 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`1 sections`)</sub>

---

## POSITION_CLOSED

**Reddit Title:** `🔴 SL HIT · 1HZ75V SELL · -1.00R | #P-POSV`

### 🔴 SL HIT · 1HZ75V SELL · -1.00R  
*SL Hit · 24m*

> **`12,450.25 ➜ 12,492.80 (+0.34%)`**

⚡ SL Hit · ⏱️ 24m  
**Stage:** Entry › BE › Partial › Trail › **Exit**  
^(PAPER · ⏱️ 11:30 UTC · #P-POSV)

<sub>Validated: Discord Embed (`0 fields`) · Slack Block Kit (`3 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`1 sections`)</sub>

---

## SIGNAL_INVALIDATED

**Reddit Title:** `⊘ CANCELLED · FRXEURUSD BUY | #S-SIGE`

### ⊘ CANCELLED · FRXEURUSD BUY  
*No position opened*

⚡ Pending pullback limit expired after 2 bars without fill.  
^(⏱️ 11:33 UTC · #S-SIGE)

<sub>Validated: Discord Embed (`0 fields`) · Slack Block Kit (`3 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`1 sections`)</sub>

---

## EXECUTION_FAILED

**Reddit Title:** `✕ REJECTED · R_100 BUY | #S-SIGR`

### ✕ REJECTED · R_100 BUY  
*No position opened*

⚡ Insufficient margin / broker timeout  
^(⏱️ 11:35 UTC · #S-SIGR)

<sub>Validated: Discord Embed (`0 fields`) · Slack Block Kit (`3 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`1 sections`)</sub>

---

## MARKET_CONDITION

**Reddit Title:** `📊 REGIME · 94 MARKETS | #E-E12`

### 📊 REGIME · 94 MARKETS  
*🟢 51 · 🔴 43 · ⚡ 38 Trending*

> **Crash / Boom:** `12▲ / 8▼` 9 trend
> **Volatility Indices:** `7▲ / 6▼` 6 trend
> **Forex Majors:** `8▲ / 5▼` 5 trend

^(⏱️ 11:40 UTC)

<sub>Validated: Discord Embed (`0 fields`) · Slack Block Kit (`3 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`1 sections`)</sub>

---

## DAILY_RECAP

**Reddit Title:** `📊 DAILY RECAP · +6.45R | #E-E13`

### 📊 DAILY RECAP · +6.45R  
*WR 57.9% · PF 1.62 · 19 Closed*

**Signals:** `28` · **Max DD:** `-2.80R` · **Top:** `1HZ75V` · **Setup:** `PB`

^(⏱️ 11:46 UTC · OPERATIONAL)

<sub>Validated: Discord Embed (`4 fields`) · Slack Block Kit (`3 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`1 sections`)</sub>

---

## PORTFOLIO_SUMMARY

**Reddit Title:** `📊 PORTFOLIO · 3 OPEN | #E-E14`

### 📊 PORTFOLIO · 3 OPEN  
*27 Closed · WR 14.8% · Avg -1.65R*

**PF:** `0.22` · **Symbols:** `94`

^(⏱️ 11:48 UTC)

<sub>Validated: Discord Embed (`2 fields`) · Slack Block Kit (`3 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`1 sections`)</sub>

---

## SYSTEM_ALERT

**Reddit Title:** `⚠️ WebSocket Reconnecting | #E-E15`

### ⚠️ WebSocket Reconnecting  
*deriv_shard_2*

⚡ Shard #2 exceeded stale threshold (180s); automatic recovery initiated.  
^(⏱️ 11:50 UTC · #E-E15)

<sub>Validated: Discord Embed (`0 fields`) · Slack Block Kit (`3 blocks`, `blocks.validate=ok`) · Google Chat Cards v2 (`1 sections`)</sub>

---

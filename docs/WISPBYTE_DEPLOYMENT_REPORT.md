# Pirate AMTS v6 — Wispbyte Production Deployment Runbook (`validated_v4_net`)

**Target:** Wispbyte Free Tier (`FREE-EU-RO-25` · `35% CPU` · `512 MB RAM` · `1024 MB Disk`)  
**Active Profile:** `validated_v4_net` (`94` evaluated profiles; **`ONLY_POSITIVE_PROFILES=true`** locks the live bot to **`36`** positive-OOS symbols only — `58` chronic losers completely shut off)  
**Split-Mode Architecture:**
- **`TIER_A` (12 symbols):** Live **`DERIV_MULTIPLIER_DEMO`** execution (`stake_capped_sl`, ATR-aware multiplier sizing, 12% commission cap, broker-side SL/TP, idempotent close lock, R:R sanity guard).
- **`TIER_B` (17 symbols) + `TIER_C+` positive watchlist (7 symbols) = 24 symbols:** Active **`SIGNAL_AND_PAPER`** shadow tracking — signals, alerts, virtual fills/exits, and R-multiples tracked with zero DEMO margin risk.
- **Excluded (58 chronic losers):** Completely excluded from WebSocket streaming, candle building, signals, notifications, shadow tracking, and live execution.
- **Market-Physics Symmetry:** `0` non-`CRASH_BOOM` one-sided directional locks (`allowed_directions="BOTH"` on Volatility, Step, Jump, Range Break, and Forex/Metals/OTC).
- **Phase 1 Production Fixes Active:** Pre-order Multiplier R:R sanity guard (`MIN_MULTIPLIER_RR_RATIO=1.0`), active open-position watchdog (`OTC_AS51`), idempotent contract close lock (zero duplicate `sell` spam), broker-side SL/TP attachment & restart sync, closed-market reopen-time cache (kills 87% WS spam), and `BRIDGE_HOST=127.0.0.1` loopback security binding.

---

## 1. Build the Lean Deployment Bundle

Run locally whenever code or profiles change:

```powershell
.\.venv\Scripts\python.exe scripts\build_wispbyte_bundle.py
```

This runs strict preflight validation (`validated_v4_net` 94 overrides, `TIER_A=11`/`TIER_B=12`/`TIER_C=71`, 0 symmetric locks, `py_compile` across `main.py` + `backend/`, matching `requirements.txt` & `requirements.wispbyte.txt`, and `settings.validate_startup()`), then builds:

- **`dist/wispbyte_deploy.zip`** — excludes `.env`, `secrets/`, `.venv/`, `tests/`, `docs/`, `data/research_candles.db`, `data/backups/`, `backend/research/`, and `__pycache__/`.

Optional flags:
- `--fresh-db` — omit the existing historical SQLite DB so Wispbyte starts a brand-new 48h DB.
- `--include-env` — opt-in only if you want `.env` inside a **private** single zip (keep strictly confidential).

---

## 2. Upload Checklist (Wispbyte File Manager)

Upload **only 2 files** to the Wispbyte container root (`/`):

1. **`dist/wispbyte_deploy.zip`** → extract directly into `/`
2. **`.env`** → upload separately to `/` *(contains your preserved Deriv, Discord, Slack, Google Chat, and Bridge credentials; `GOOGLE_CHAT_SERVICE_ACCOUNT_JSON` is already self-contained Base64 so you do **not** need to upload `secrets/`)*

> [!NOTE]
> `logs/` and `data/backups/` are created automatically on startup. Logs rotate at **`10 MB × 3 backups`** per stream (`40 MB` cap for `.log` + `40 MB` cap for `.jsonl` = `80 MB` max total), preserving 48–72 hours of complete history safely inside the `1024 MB` disk quota.

---

## 3. Wispbyte Startup Settings

- **Startup File / Command:**
  - If Wispbyte auto-installs `requirements.txt`: set **Startup File** to `main.py` (command: `python main.py`).
  - If Wispbyte uses a single shell command:
    ```bash
    pip install -r requirements.wispbyte.txt && python main.py
    ```
- **Critical Production `.env` Flags (already set in your local `.env`):**
  - `APP_ENV=production`
  - `ACTIVE_PROFILE=validated_v4_net`
  - `SYMBOL_PROFILE_DIR=config/symbol_profiles`
  - `ENABLE_INTERACTIVE_CLI=false`
  - `TRADING_MODE=DEMO` / `EXECUTION_MODE=DERIV_MULTIPLIER_DEMO` / `LIVE_EXECUTION_AUTHORIZED=false`
  - `TRADE_ONLY_CONFIRMED_V3=true` / `EXECUTE_TIER_B_LIVE=false` / `MIN_MULTIPLIER_RR_RATIO=1.0`
  - `WS_POOL_SIZE=5` / `HISTORY_BARS=600` / `ENGINE_MAX_CANDLES=300` / `ENGINE_MAX_HTF_CANDLES=120`
  - `BRIDGE_ENABLED=true` / `BRIDGE_HOST=127.0.0.1` *(leave `BRIDGE_PORT` **unset** so Wispbyte's injected `SERVER_PORT` binds automatically)*
  - `STARTUP_VERIFY_BROADCAST=false` *(prevents restart alert spam; run `python scripts/wispbyte_preflight.py --broadcast-only` manually if you want to verify Discord/Slack/GChat from EU-RO)*

---

## 4. 24–48 Hour Forensic Log Telemetry Guide

Every console and text log line now carries a full UTC date and time (`YYYY-MM-DD HH:MM:SS`), and JSONL logs carry ISO-8601 UTC timestamps. All prefixes remain backward-compatible with `scripts/forensic_symbol_audit.py`.

| Log Tag | Key Fields Captured |
| :--- | :--- |
| `[STARTUP]` | `Profile`, `Checksum`, `Overrides=94 (A=11 B=12 C=71)`, `LoadErrors`, `Mode`, `TierGate`, `TierBLive`, `BaseStake`, `MinRR`, `Bridge`, `Restored`, `DB`, `Logs` |
| `[SIGNAL PB/FLIP]` | `Entry`, `SL`, `TP`, `HTF`, `Tier`, `Class`, `ATR`, `CHOP`, `ER`, `Dir`, `Cfg` |
| `[MULT-EXEC DEMO] OPENED` | `MULTUP/MULTDOWN`, `Multiplier`, `Stake`, `cid`, `spot`, `SL=$`, `TP=$`, **`Comm=$`** (actual Deriv commission) |
| `[POSITION OPEN]` | `Setup`, `Leg#`, `Entry`, `InitSL`, `TP`, `Mult`, `Mode`, `Tier`, `Stake`, `CapSL`, `Cfg` |
| `[POSITION STEP1/BE/PARTIAL/RUNNER]` | `Tier`, `R`, `NewSL`, `Banked`, `Rem` (on partial), `Mode` |
| `[POSITION CLOSED]` | `Outcome`, `R`, `banked`, `Exit`, `Reason`, `Tier`, `Setup`, `Mode`, **`USD`**, **`MFE`**, **`MAE`**, **`Dur`**, **`Slip`** (signed stop overshoot in R) |
| `[HOURLY SNAPSHOT]` | `Open`, `DEMO(n netR usd pf)`, `SHADOW(n netR pf)`, `Bal`, `Feed=connected/total sub=N closed=N ticks=N`, `RSS` |

---

## 5. Post-48h Audit Workflow

After 24–48 hours of deployment, download these **3 files** from Wispbyte:

1. `logs/pirate_amts.log` *(and any rotated `.log.1` / `.log.2` if present)*
2. `logs/pirate_amts.jsonl`
3. `bot/Pirate/amts_v6_multi_trades.db`

Place them in the workspace and run the forensic audit script to compare **DEMO (`TIER_A`) vs. SHADOW (`TIER_B`/`TIER_C`)**, actual Deriv commissions (`Comm=$`), stop slippage (`Slip=`), and MFE/MAE efficiency across all 94 symbols.

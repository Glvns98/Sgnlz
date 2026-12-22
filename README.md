# Pirate AMTS v6 — Headless Autonomous Trading Robot

**ONE MARKET ENGINE. ONE SOURCE OF TRUTH. ONE TRADE LIFECYCLE. MULTIPLE INTELLIGENT DELIVERY CHANNELS.**

Pirate AMTS v6 is an **autonomous, headless Python market analysis & signal generation robot** built on the Adaptive MTF Trend Scalper [v6] specification. It is **not** an MT5 trading bot — the signals and trade-lifecycle alerts it produces are copied and executed externally (e.g. on MT5). It requires **no web dashboard, no React app, and no browser**.

**The notification ecosystem IS the primary user interface. The terminal IS for the operator.**

## Architecture
- **Strategy Engine (`backend/strategy/amts_v6/`):** Exact Pine Script v6 four-layer implementation:
  1. Non-repainting confirmed HTF EMA(34) anchor & Session VWAP (volume-zero bypass).
  2. Adaptive baseline (`KAMA`, Ehlers `Ultimate Smoother`, `SuperSmoother`) + monotonic ratcheting ATR trail.
  3. Choppiness Index, Kaufman Efficiency Ratio & IANA timezone-aware session filter (`zoneinfo`).
  4. Relative Volume (volume-less bypass), confirmed close-only bars, 2-bar cooldown, **both `FLIP` and `PB` signals**.
- **Asset Presets & Versioned Symbol Profiles (`backend/config/presets.py`, `backend/config/symbol_configs.py`):** 15 baseline presets (`pdf_documented` vs `platform_configurable`) plus SHA-256 checksummed `config/symbol_profiles/{baseline_v1,validated_v2,validated_v3_gross,active}.json` currently activating **`validated_v3_gross`** (**20 OOS-confirmed** zero-cost MT5 signal-pure overrides with automatic rollback & `baseline_v1` fallback).
- **Quantitative Research Engine (`backend/research/`):** Resumable Deriv 5m+1m collector (`scripts/collect_research_data.py`), data-integrity auditor, microstructure profiler, realistic causal multi-leg simulator (entry precision, weighted partial profit, 6 trailing modes incl. `STEP_TRAIL`, 2-step risk-cut defense, stagnation time-stop, Risk-Free Trend Stacking, 1m sub-bar fill realism), net-of-cost optimizer (`scripts/run_symbol_research.py`), and two-stage zero-cost MT5 optimizer (`scripts/run_v3_gross_research.py`).
- **Deriv Market-Data Pool (`backend/market_data/`):** Dynamic discovery + sharded WebSocket pool (90+ symbols), global rate pacing, candle validation, OHLC seeding buffer, stale-feed watchdog & isolated per-symbol errors.
- **Signals & Positions (`backend/signals/`, `backend/positions/`, `backend/execution/`):** Idempotent signal state machine, single async `PositionManager` (zero per-position OS threads, immutable `initial_stop_price` / `initial_risk_distance`, conditional `PendingEntry` pullback/baseline limits, 2-step defense, stagnation exits, true partial-profit `banked_r`, `STEP_TRAIL` / dynamic trailing stops, **Risk-Free Trend Stacking** with hard `all(break_even_active)` gate, persist-before-notify, restart recovery), and strict execution modes (`SIGNAL_ONLY`, `SIGNAL_AND_PAPER`, double-locked `DERIV_MULTIPLIER_LIVE` requiring confirmed broker contract ID).
- **Unified Multi-Channel Notifications (`backend/notifications/`):** Semantic design system (`design_system.py`: Price Ladder, R-Gauge, Lifecycle Stage Ribbon, secret/account redaction) rendered natively across **all 15 event types** for **Discord** (Embeds + root `PATCH`), **Slack** (validated Block Kit), **Google Chat** (Cards v2 `materialIcon` + 2-column layout), and **Reddit** (editorial Markdown + local outbox), with durable SQLite outbox and signal-to-position thread coherence.
- **Reddit Devvit Community (`my-reddit-app/`):** Existing `r/GlvnsOrg` community app integrated directly with Pirate's minimal authenticated headless bridge (`backend/bridge/server.py`: `/health`, `/ready`, Bearer-protected `/api/overview`, `/api/feed`, `/api/channel/{id}`, `/api/scan`, `/api/calc`, `/api/playbook`), with Slack relay kept strictly as an optional fallback.
- **Operational Terminal & CLI (`backend/terminal/console.py`):** Compact ANSI status output and interactive CLI (`help`, `status`, `positions`, `scan`, `stats`, `config [status|show|rollback]`, `regime [publish]`, `mode`, `pause`, `test`, `notify`, `channels`, `close <SYMBOL|ALL> --confirm`, `quit`).
- **Analytics, Daily Recaps & Backtesting (`backend/analytics/`):** Real persisted KPIs (paper vs live separated), UTC scheduled `DAILY_RECAP` reports, causal cost-aware OHLC backtester (SL-before-TP conservative order), and 3:1 Walk-Forward Efficiency (`WFE`) validator.

## Quick Start
```powershell
# 1. Copy environment template and populate credentials
Copy-Item .env.example .env

# 2. Run the robot with interactive operational terminal
.\.venv\Scripts\python.exe -m backend.main

# Headless server / Docker / systemd mode (no stdin CLI)
.\.venv\Scripts\python.exe -m backend.main --headless

# Pure robot mode (also disables the optional Devvit/health HTTP bridge)
.\.venv\Scripts\python.exe -m backend.main --headless --no-bridge
```

## Verification & Operations Commands
```powershell
# Lint & full automated test suite
.\.venv\Scripts\python.exe -m ruff check backend tests scripts
.\.venv\Scripts\python.exe -m pytest tests -v

# Validate all 15 redesigned notification layouts (incl. live Slack blocks.validate)
.\.venv\Scripts\python.exe scripts/verify_notifications.py --validate-layouts --dry-run

# Collect real Deriv historical candles & run 94-symbol WFO research
.\.venv\Scripts\python.exe scripts/collect_research_data.py --pages-5m 4 --pages-1m 2 --workers 6
.\.venv\Scripts\python.exe scripts/run_symbol_research.py --workers 6
.\.venv\Scripts\python.exe scripts/run_v3_gross_research.py --workers 6

# Online SQLite backup & integrity check
.\.venv\Scripts\python.exe scripts/backup_db.py --verify

# Cost-aware backtest & walk-forward CLI
.\.venv\Scripts\python.exe scripts/run_backtest.py --symbol 1HZ75V --file path/to/ohlc.json --walk-forward

# Existing Reddit Devvit community app
Set-Location my-reddit-app; npm run typecheck; npm test; npm run build; Set-Location ..
```

## Documentation
- [Repository Audit (incl. Frontend-Debt Removal)](docs/REPOSITORY_AUDIT.md)
- [Headless Robot Architecture](docs/ARCHITECTURE.md)
- [Implementation Roadmap](docs/IMPLEMENTATION_ROADMAP.md)
- [Implementation Status](docs/IMPLEMENTATION_STATUS.md)
- [Quantitative Research Report (94 Symbols, Net-of-Cost `validated_v2`)](docs/QUANTITATIVE_RESEARCH_REPORT.md)
- [MT5 Signal-Pure Gross Report (`validated_v3_gross`)](docs/V3_GROSS_MT5_REPORT.md)
- [Notification Design Showcase (15 Event Types)](docs/NOTIFICATION_SHOWCASE.md)
- [Operations Runbook](docs/OPERATIONS_RUNBOOK.md)

# Pirate AMTS v6 — Implementation Status

**Last Updated:** 2026-12-22  
**Architecture:** Autonomous Headless Market Analysis & Signal Generation Robot (signals copied to MT5; NOT an MT5 trading bot; no web frontend / no React dashboard / no `/ws/live`)  
**Status:** Complete & Verified (incl. Notification Redesign + `validated_v2` Net-of-Cost + `validated_v3_gross` MT5 Signal-Pure WFO)

## Major Upgrades Delivered
1. **World-Class Notification Redesign (`backend/notifications/`):**
   - Separated semantic data model (`design_system.py`: `NotificationSpec`, institutional chromatic palette, high-to-low **Price Ladder**, monospace **R-Gauge**, **Lifecycle Stage Ribbon**, strengthened `sanitize_public_text`) from platform-specific renderers (`formatters.py`).
   - Built distinct intentional layouts for **all 15 `NotificationEventType` values** (`NEW_SIGNAL`, `POSITION_ACTIVE`, `POSITION_UPDATE`, `BREAKEVEN_REACHED`, `PARTIAL_PROFIT`, `STOP_UPDATED`, `RUNNER_ACTIVE`, `TAKE_PROFIT_HIT`, `POSITION_CLOSED`, `SIGNAL_INVALIDATED`, `EXECUTION_FAILED`, `MARKET_CONDITION`, `DAILY_RECAP`, `PORTFOLIO_SUMMARY`, `SYSTEM_ALERT`).
   - Native platform capabilities: **Discord** Embeds + best-effort root message `PATCH` updates; **Slack** Block Kit (`header`, `context`, `section`/`fields`, `divider`, `rich_text`, single-asterisk `mrkdwn`, `<!date^...>`); **Google Chat** Cards v2 (`decoratedText`, `materialIcon`, 2-column `columns`, recursive 100-widget cap); **Reddit** editorial Markdown trade tickets & summary tables.
   - Fixed root-cause `NEW_SIGNAL → POSITION_ACTIVE` thread-splitting bug via `repo.get_signal_thread_context(signal_id, provider)` and `external_channel` persistence; canonical `sig-{signal_id}` Google Chat `threadKey`.
   - Validated **15/15 PASS** across all 4 platforms including live `https://slack.com/api/blocks.validate` (`docs/NOTIFICATION_SHOWCASE.md`).

2. **Signal Precision & 94-Symbol Quantitative Optimization (`backend/research/`, `config/symbol_profiles/`):**
   - Collected **94/94** open Deriv symbols (`0` failed) into isolated `data/research_candles.db`: **615,629** 5-minute candles and **289,322** 1-minute candles (**904,951** real OHLC bars).
   - Fixed 3 bugs identified during audit:
     - `frxAUD*` misclassification (`"XAU" in "FRXAUDUSD"` matched `FR[XAU]DUSD`); moved all 5 AUD pairs properly into `forex_majors` / `forex_minors`.
     - Realistic per-side friction calibration across all presets (`crash_boom`: `0.9 bps/side`, `jump_indices`: `1.4 bps/side`, `forex_majors`: `0.7 bps/side`, `crypto`: `4.3 bps/side`).
     - Off-by-one 5m boundary in `validate_1m_fill_realism()` → exact post-entry window & preset `rr_target` (`100.0%` agreement across `380/380` overlapping trades).
   - Optimized `AMTSv6Engine.evaluate_series()` HTF EMA to O(1) incremental (`7.3×` speedup: 733s → 100.6s for all 94 symbols).
   - Ran strict anti-overfitting chronological split (`55% Train | 20% Val | 25% untouched OOS`, neighborhood stability, `>=78%` opportunity retention, conservative SL-before-TP, true partial-profit accounting):
     - **`CONFIRMED`: 15 symbols** (`BOOM900`, `CRASH500`, `stpRNG`, `R_50`, `CRASH99`, `WLDXAU`, `RDBEAR`, `cryBTCUSD`, `JD50`, `1HZ50V`, `CRASH300N`, `R_10`, `1HZ30V`, `R_100`, `CRASH150N`) saved to `config/symbol_profiles/validated_v2.json` (SHA-256 checksummed) and staged in `config/symbol_profiles/active.json`.
     - **`PROMISING_UNVERIFIED`: 18** (held at baseline).
     - **`REJECTED`: 55** (held at baseline).
     - **`INSUFFICIENT_DATA`: 6** (held at baseline).
     - **Portfolio OOS Net R:** `-182.43R` (`998` baseline trades) → **`-118.45R`** (`986` active trades, **`+63.98R` delta**).
   - Full transparent report: `docs/QUANTITATIVE_RESEARCH_REPORT.md` + `data/research_results/{baseline_benchmark.json,symbol_optimization_results.json,symbol_comparison.csv}`.

3. **Zero-Cost (`gross` / MT5 Signal-Pure) Two-Stage Optimization (`validated_v3_gross`):**
   - Built `backend/research/gross_optimizer.py`, `backend/research/v3_reporter.py`, and `scripts/run_v3_gross_research.py` running strict chronological `55% Train | 20% Val | 25% Untouched OOS` with `1m` sub-bar fill realism (`100.0%` on 380/380 overlapping trades) and `max_concurrent_risk_r <= 1.000R`.
   - **Stage 1 (Behavior-Matched Indicator Calibration, `>= 80%` signal retention):** Added `pb_touch_atr`, `use_twap_proxy`, `use_range_rvol_proxy`, and `min_range_ratio` identically to incremental & batch `AMTSv6Engine` (parity-tested on zero-volume candles). `25` symbols passed Stage 1 OOS tweak validation.
   - **Stage 2 (Elite Position Management & Risk-Free Trend Stacking):** Added `STEP_TRAIL`, 2-step risk-cut defense (`step1_trigger_r -> step1_stop_r`, BE-choking guard), `STAGNATION_EXIT`, distinct `FLIP` vs `PB` overrides, and **Risk-Free Trend Stacking** (`active_stacks`, `INDEPENDENT`/`UNIFIED`, hard `all(break_even_active)` gate).
   - **Active Profile (`config/symbol_profiles/validated_v3_gross.json`):** `20 CONFIRMED` overrides activated in `active.json` (`15 PROMISING_UNVERIFIED`, `53 REJECTED`, `6 INSUFFICIENT_DATA` held at baseline). Note: `active.json` records `previous_version: "baseline_v1"`; `validated_v2.json` remains preserved on disk.
   - **Portfolio Untouched OOS Gross R:** Baseline `+65.62R` (51.4% Win+BE, 48.4% full -1R) → `validated_v2` gross `+123.09R` (52.2% Win+BE, 47.2% full -1R) → `v3_gross` Candidate Single **`+169.57R`** (61.0% Win+BE, 34.5% full -1R) / Stacked **`+168.71R`** (61.0% Win+BE, 34.6% full -1R) → `validated_v3_gross` ACTIVE **`+138.55R`** (55.9% Win+BE, 43.2% full -1R).
   - Full 4-section report & exports: `docs/V3_GROSS_MT5_REPORT.md`, `data/research_results/{validated_v3_gross.csv,v3_gross_optimization_results.json}`.

4. **Versioned Configs, Live Entry Precision & Schema v3 (`backend/config/symbol_configs.py`, `backend/positions/manager.py`, `backend/storage/`):**
   - Migrated real `bot/Pirate/amts_v6_multi_trades.db` non-destructively to **schema version 3** (latest verified online backup `data/backups/amts_v6_multi_trades_20261222T112904Z.db`; `Integrity check: ok`; all **66 historical positions** intact: `27 CLOSED`, `4 OPEN`, `35 RESET`).
   - Added `SymbolConfigManager` (SHA-256 checksum, `CONFIRMED`-only gate, automatic `baseline_v1` fallback, rollback).
   - Upgraded `PositionManager` with `PendingEntry` conditional pullback/baseline limits, true partial-profit `banked_r` + weighted closing R, 6 dynamic trailing modes incl. `STEP_TRAIL` (`STOP_UPDATED`), 2-step risk-cut defense, stagnation exits, Risk-Free Trend Stacking (`active_stacks`), `on_signal_invalidated`, and `on_execution_failed` callbacks.
   - Added operator CLI commands: `config [status|show <SYMBOL>|rollback]` (displaying `ind`, `atr_len`, `pb`, `twap`, `rng`, `s1`, `be`, `stag`, `partial`, `trail`, `stack`) and `regime [publish]`.

## Final Verification Results
- `ruff check backend tests scripts`: **All checks passed (0 errors)**
- `pytest tests -v`: **50/50 passed in 6.38s** (incl. incremental==batch parity for Stage 1 zero-volume proxies, `frxAUD*` regression, notification threading, WFO OOS isolation, `v3_gross` 2-step/stagnation/STEP_TRAIL/risk-free stacking, config rollback, pending entries, partial-profit math, and stress tests)
- `scripts/verify_notifications.py --validate-layouts --dry-run`: **15/15 PASS** (Discord, Slack, Google Chat, Reddit)
- `my-reddit-app`: `npm test` **18/18 passed**
- `scripts/backup_db.py --verify`: `Integrity check: ok`, **66 positions preserved**, `schema_migrations: 2` (v3)
- Isolated headless smoke test (temp DB & temp `symbol_profiles/` copy): `SMOKE_OK` (`/health=200`, `/ready=200`, `/=404`, `/ws/live=404`, `/api/overview=401`, `validated_v3_gross` loaded with `20` confirmed overrides and `0` errors, `config show BOOM900`/`CRASH1000` OK, `config rollback` reverted temp copy cleanly to `baseline_v1`)

## Operational Notes
- **Volume-less Deriv feeds:** `0/94` symbols provide volume; Layer 1 Session VWAP and Layer 4 RVOL bypass automatically as specified in the authoritative Pine v6 indicator.
- **External providers:** Earlier `--live-check` passed Slack (`auth.test=OK`), Google Chat (`oauth_jwt=OK`), and Reddit local outbox sanitizer (`OK`; OAuth unconfigured). Discord REST endpoint `discord.com` timed out (`TimeoutError`) from this host network — re-test from a host with outbound Discord access.
- **Live execution & legacy rows:** Double-locked (`EXECUTION_MODE=SIGNAL_AND_PAPER`, `LIVE_EXECUTION_AUTHORIZED=false`). `RESTORE_OPEN_POSITIONS=false` keeps the 4 legacy `OPEN` rows safely untouched in SQLite.

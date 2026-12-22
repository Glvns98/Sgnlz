# Pirate AMTS v6 — Complete Repository Forensic Audit

**Audit Date:** 2026-12-22  
**Workspace:** `c:\Users\Gelvinus\OneDrive\Documents\Projects\Bots`  
**Reference Specification:** `bot/Pirate/TradingView 1m-15m Scalping Trend Indicators main.pdf` (35 pages; Pine Script v6 source pp. 18–25, asset presets pp. 26–28, validation protocol pp. 29–31)

---

## 1. Executive Summary

The repository contains three partially disconnected ecosystems left over from the migration away from the deleted `VICE-5` trading engine toward **Pirate AMTS v6**:

1. **Monolithic AMTS v6 Terminal Bot (`bot/Pirate/amts.py`, 3,269 lines):** Working Deriv New Options API sharded WebSocket feed (90+ symbols, 5m primary), SQLite trade store (`bot/Pirate/amts_v6_multi_trades.db`, 66 historical rows), and Discord Bot/Webhook notifier. Contains **8 critical strategy, risk, and scalability defects**.
2. **Legacy Multi-Platform Notifiers (`bot/notifications/`):** High-quality Slack Block Kit, Google Chat REST API v1 (service-account JWT + Cards v2 sanitizer), and Reddit OAuth + sanitized Markdown outbox modules. Currently **cannot import** because their dependencies (`bot.config.settings`, `bot.core.enums`, `bot.core.models`) were deleted in the working tree.
3. **Reddit Devvit Community Application (`my-reddit-app/`):** Working Devvit Web `0.15.4` + React `19.1` + TypeScript `5.8` application for `r/GlvnsOrg` (16/16 Vitest tests passing). Contains a `BridgeClient` ready to consume a backend HTTP bridge, but currently operates in **Slack-dependent relay mode** (`slackRelay.ts`) making Slack an unnecessary single point of failure.

---

## 2. Environment & Runtime Inventory

| Component | Detected Version / State | Notes |
| --- | --- | --- |
| OS / Shell | Windows, PowerShell 5.1 | Use `;` instead of `&&`; avoid POSIX-only CLI utilities |
| Root `.venv` Python | Python `3.14.8` | Has `aiohttp 3.14.5`, `pydantic 2.14.3`, `PyYAML`, `python-dotenv`, `google-auth`, `tzdata`, `websockets`, `numpy`, `pandas`, `psutil`, `pytest 9.2.0`, `pytest-asyncio 1.5.0`, `ruff` |
| `bot/Pirate/env` | Python `3.14.8` | Minimal (`aiohttp` only); root `.venv` is the unified runtime |
| Node.js / npm | `v24.21.0` / `11.19.0` | Drives `my-reddit-app` and `frontend` |
| Devvit App Tests | `16/16` passed (Vitest `3.2.7`) | `tests/redditBot.test.ts` |

---

## 3. Existing File Inventory & Health

| Path | Size | Role | Status / Finding |
| --- | --- | --- | --- |
| `bot/Pirate/TradingView 1m-15m Scalping Trend Indicators main.pdf` | 1.05 MB | Authoritative AMTS v6 Pine Script v6 spec | Valid (35 pages) |
| `bot/Pirate/amts.py` | 149 KB | Monolithic Deriv 90+ symbol 5m bot + Discord | Running code; **8 critical defects** (Section 4) |
| `bot/Pirate/amts_v6_multi_trades.db` | 40 KB | Existing SQLite position history | **66 rows** intact (`27 CLOSED`, `4 OPEN`, `35 RESET` across 36 symbols) |
| `bot/Pirate/Discord.txt` | 111 B | Discord public `Application_ID` & `Public_key` | Non-secret metadata; keep values redacted in logs |
| `bot/notifications/router.py` | 10.9 KB | Priority router & cooldowns | **Broken imports** (`bot.config`, `bot.core`) |
| `bot/notifications/formatter.py` | 63.9 KB | VICE-5 Slack/GChat/Reddit formatters | **Broken imports**; reusable helpers (`normalize_symbol_description`, Cards v2 sanitization) |
| `bot/notifications/slack.py` | 11.7 KB | Slack Bot API + Webhook notifier | **Broken imports** |
| `bot/notifications/gchat.py` | 27.2 KB | Google Chat REST v1 JWT + Webhook + Cards v2 | **Broken imports**; strong retry/JWT/threading design to preserve |
| `bot/notifications/reddit.py` | 12.2 KB | Reddit OAuth + `sanitize_public_text()` + outbox | **Broken imports**; strong sanitization/outbox design to preserve |
| `bot/notifications/__init__.py` | 574 B | Package exports | **Broken imports** |
| `config/settings.yaml` | 2.8 KB | Legacy VICE-5 YAML config | References Slack channel `C09C9FGM8QY`, GChat, Reddit outbox |
| `my-reddit-app/` | Devvit Web | `r/GlvnsOrg` community app | Working tests (16/16), but Slack-relay SPOF & VICE-5 copy |
| `secrets/gchat-service-account.json` | 2.4 KB | Google Chat service account credentials | Valid JSON structure (`type=service_account`, has `project_id`, `client_email`, `private_key`). Must never be committed or logged |
| `.env` | 607 B | Local runtime secrets | Present; audited by key names only (Section 6) |

### Deleted Git-Tracked Files (Legacy VICE-5)
`git status` shows the old VICE-5 codebase (`app.py`, `bot/app/`, `bot/config/`, `bot/core/`, `bot/deriv/`, `bot/storage/`, `bot/strategy/`, `bot/tests/`, `bot/validation/`, `pyproject.toml`, `requirements.txt`, `.gitignore`, `README.md`) was removed from the working tree prior to this assignment. `bot/notifications/` still references those deleted packages.

---

## 4. Critical Strategy & Architecture Defects in `bot/Pirate/amts.py`

### Defect 1 — R-Multiple Collapse at Breakeven (CRITICAL)
- `PositionMonitorThread.run()` mutates `pos.ref_stop_price = pos.entry_price` when `r_multiple >= BREAKEVEN_R (1.0)`.
- On the next tick, `Position.update_mark_to_market()` computes `risk_dist = abs(self.entry_price - self.ref_stop_price)`.
- That equals `0.0`, forcing `self.r_multiple = 0.0` permanently.
- Result: `+1.5R` Partial Profit and `+2.0R` Runner Lock can never reliably trigger after BE is set, and closed-trade R-multiples are corrupted.
- **Fix:** Introduce immutable `initial_stop_price` and `initial_risk_distance` alongside mutable `current_stop_price`. Never overwrite initial risk on protective stop moves.

### Defect 2 — Missing Signal B: Pullback Continuation (`PB`)
- Pine Script v6 defines both `FLIP` (trend reversal) and `PB` (pullback continuation within `0.15 * atr` of baseline without violating final trail, closing back with trend & bullish/bearish candle body).
- `amts.py` `_evaluate_signal()` implements `FLIP` only; `PB` is completely absent.
- **Fix:** Implement exact mirrored `pb_long` / `pb_short` logic matching PDF p. 23 verbatim.

### Defect 3 — Missing Layer 3 IANA Session Liquidity Gate
- Pine Script v6 supports `useSess`, `sessStr`, and `sessTz` (IANA timezone).
- `amts.py` omits session filtering completely.
- **Fix:** Implement `backend/strategy/amts_v6/session.py` using Python `zoneinfo.ZoneInfo` with multi-window `"HHMM-HHMM"` parsing, DST handling, and midnight wrap-around support.

### Defect 4 — Incorrect Defaults & Signal Cooldown
- `amts.py` defaults to `SIGNAL_MODE="CROSSOVER_PURE"` (bypassing Layers 1, 3, and 4) and `SIGNAL_COOLDOWN_BARS=1`.
- Authoritative Pine Script v6 enforces all 4 layers and uses a **2-bar cooldown** (`bar_index - lastSignalBar >= 2`).
- **Fix:** Default to full 4-layer AMTS v6 evaluation (`enforce_all_layers=True`) and `signal_cooldown_bars=2`.

### Defect 5 — Historical HTF Lookahead Bias in `_recompute_all()`
- `amts.py` calls `_compute_htf_state()` once at the end of `_recompute_all()`, producing a single `(htf_close, htf_ema, htf_ema_prev)` tuple and stamping it onto **every** historical bar snapshot.
- This leaks future HTF information into past bars during history initialization and backtesting.
- **Fix:** Causal per-bar HTF alignment: for any LTF bar at `bar_epoch`, use only confirmed HTF candles with `htf.epoch + htf_sec <= bar_epoch` (matching Pine `request.security(..., [close[1], chartEma[1], chartEma[2]], lookahead=barmerge.lookahead_on)`).

### Defect 6 — ATR & EMA Warmup Mismatch vs TradingView Pine v6
- `amts.py` starts Wilder RMA at `i == atr_len` using `tr[1 : atr_len + 1]` instead of `i == atr_len - 1` using `tr[0 : atr_len]`.
- `amts.py` seeds EMA at bar `0` with `values[0]` instead of `SMA(values[0 : length])` at index `length - 1`.
- **Fix:** Exact Pine `ta.atr` (`ta.rma`) and `ta.ema` warmup semantics in `backend/strategy/amts_v6/indicators.py`.

### Defect 7 — Missing Pre-BE Stop-Loss Execution & Unpersisted Milestones
- `PositionMonitorThread.run()` only evaluates `stop_hit` when `self.position.break_even_active` is `True`.
- BE, Partial, and Runner transitions are never persisted to SQLite until final position closure, so a restart loses protection state.
- **Fix:** Check stop hits for all open positions (`STOP_LOSS`, `BREAKEVEN_STOP`, `PROTECTED_STOP`), and enforce **persist-before-notify** transactional updates into `positions` and `trade_events`.

### Defect 8 — Scalability, Restart Destructiveness & Missing Platform Layers
- Spawns **1 OS thread per open position** (`PositionMonitorThread`), risking up to 150 concurrent threads.
- Recomputes all 500 bars from scratch on every closed candle.
- No asset-specific preset registry (one global config applied to every market).
- Defaults `RESTORE_OPEN_POSITIONS=false` and archives `OPEN` positions to `RESET` on every fresh boot.
- No durable notification outbox, no REST/WebSocket API, no frontend dashboard, no analytics/backtesting engine, and `bot/Pirate/amts.py` lacks Slack/GChat/Reddit routing.

---

## 5. Existing SQLite Database Audit (`bot/Pirate/amts_v6_multi_trades.db`)

- **Tables:** `positions` (1 index: `idx_positions_symbol_status` on `(symbol, status)`).
- **Total rows:** `66` across `36` unique Deriv symbols (`1HZ*`, `R_*`, `BOOM*`, `CRASH*`, `JD*`, `RB*`, `RDBEAR/RDBULL`, `cryBTCUSD`, `cryETHUSD`, `stpRNG*`).
- **Status breakdown:**
  - `CLOSED`: `27` (4 wins, 23 losses, min R `-5.295`, max R `+7.891`, avg R `-1.646`, total realized USD `-$119.64`).
  - `OPEN`: `4` (must be preserved during migration; never silently wiped).
  - `RESET`: `35` (archived from prior fresh starts).
- **Protection flags:** `break_even_active=1` (1 row), `partial_stage=1` (1 row), `runner_active=1` (1 row).
  - That single BE-active row is directly exposed to Defect 1 (R-multiple collapse). During migration, `initial_stop_price` will be safely reconstructed from `entry_price ± 1.5 * atr_at_entry` when `break_even_active=1`, and copied from `ref_stop_price` otherwise.
- **Note on historical records:** Existing 27 closed rows were produced under legacy `CROSSOVER_PURE` mode with no stop-loss enforcement before BE and no session/HTF gates. They will be preserved verbatim with `execution_mode='SIGNAL_AND_PAPER'` and `preset_id='legacy_amts_v5_import'` for full audit integrity.

---

## 6. Credential Presence Matrix (Key Names ONLY — Zero Secret Values)

| Key | Source | Present | Notes |
| --- | --- | --- | --- |
| `DERIV_API_TOKEN` | `.env` | YES | Needed only for live execution (disabled by default) |
| `DERIV_APP_ID` | `.env` | YES | Paired with Deriv PAT |
| `SLACK_BOT_TOKEN` | `.env` | YES | Ready for Slack Bot API delivery |
| `SLACK_APP_TOKEN` | `.env` | YES | Available for Socket Mode if needed |
| `API_BRIDGE_TOKEN` | `.env` | YES | Secures Pirate Backend ↔ Devvit Bridge & protected APIs |
| `GOOGLE_CHAT_SERVICE_ACCOUNT_FILE` | `.env` | YES | Points to `secrets/gchat-service-account.json` (verified valid structure) |
| `GOOGLE_CHAT_SPACE` | `.env` | YES | Target Google Chat Space |
| `DISCORD_GUILD_ID` | `.env` | YES | Target Discord Guild ID |
| `DISCORD_DEFAULT_CHANNEL_ID` | `.env` | YES | Target Discord Default Channel ID |
| `DISCORD_APPLICATION_ID` | `Discord.txt` | YES | Public metadata |
| `DISCORD_PUBLIC_KEY` | `Discord.txt` | YES | Public metadata |
| `DISCORD_BOT_TOKEN` | `.env` | NO | Required for live Discord Bot API delivery |
| `DISCORD_WEBHOOK` | `.env` | NO | Optional Discord Webhook fallback |
| `REDDIT_CLIENT_ID` / `SECRET` / `USER` / `PASS` / `SUBREDDIT` | `.env` | NO | Reddit adapter safely writes sanitized Markdown to `outbox/reddit/` until configured |

---

## 7. Security & Data-Integrity Risks

1. **Secret handling:** `.env` and `secrets/gchat-service-account.json` exist on disk; `.gitignore` must explicitly exclude them along with `*.db-wal`, `*.db-shm`, `logs/`, and `outbox/`.
2. **Legacy database backup:** Always create a timestamped SQLite backup under `data/backups/` before running any schema migration.
3. **Live trading safeguard:** Live Deriv Multiplier execution must be doubly gated (`EXECUTION_MODE=DERIV_MULTIPLIER_LIVE` **AND** `LIVE_EXECUTION_AUTHORIZED=true`).
4. **Public Reddit sanitization:** All Reddit posts, comments, and local Markdown outbox files must pass regex redaction for tokens, keys, webhook URLs, balances, and profit-guarantee phrases.
5. **Devvit Slack-SPOF:** `my-reddit-app` currently reads live signals from Slack channels via `slackRelay.ts`. It must treat the authenticated Pirate Backend Bridge API (`/api/overview`, `/api/feed`, `/api/channel/:id`, `/api/scan`, `/api/calc`, `/api/playbook`) as primary and keep Slack relay strictly as an optional fallback.


---

## 8. Frontend-Debt Audit & Classification (Headless Robot Correction)

| Component / Path | Classification | Action Taken | Rationale |
| --- | --- | --- | --- |
| `frontend/` (React, Vite, TS dashboard + `node_modules/` + `dist/`) | **1. Pure unnecessary frontend** | **DELETED** | Pirate AMTS v6 is a headless autonomous trading robot; notifications are the primary user interface. |
| `infrastructure/Dockerfile.frontend`, `infrastructure/nginx.conf` | **1. Pure unnecessary frontend** | **DELETED** | Browser hosting / SPA nginx proxy not required for headless robot. |
| `backend/api/` (`routes.py`, `server.py`, `websocket.py`) | **1. Dashboard API & WS hub** | **DELETED** | Created primarily for the React dashboard (`/api/v1/*`, `/ws/live`, static SPA serving, browser CORS). |
| `tests/integration/test_api_and_ws.py` | **1. Dashboard API/WS test** | **DELETED** | Replaced by `tests/integration/test_bridge_and_terminal.py`. |
| `my-reddit-app/` (Devvit Web app for `r/GlvnsOrg`) | **2. Existing community app** | **PRESERVED** | Existing Reddit community distribution channel; consumes minimal headless bridge API with Slack relay fallback. |
| `backend/core/security.py` | **3. Coupled to frontend** | **DECOUPLED** | Removed browser CORS middleware & dashboard admin/public split; retained constant-time Bearer auth, rate limiter & safe error handler for headless Devvit bridge. |
| `backend/config/settings.py` & `backend/monitoring/health.py` | **3. Coupled to frontend** | **DECOUPLED** | Removed `frontend_dist_dir`, `cors_origins`, `enable_public_read`, `admin_api_token`, and `ws_clients`; added `BridgeSettings` & `TerminalSettings`. |
| `backend/strategy/amts_v6/`, `backend/market_data/`, `backend/signals/`, `backend/positions/`, `backend/execution/`, `backend/notifications/`, `backend/analytics/`, `backend/storage/`, `bot/notifications/`, `scripts/` | **4. Shared robot core** | **RETAINED** | Core headless robot brain, nervous system, execution intelligence, durable multi-channel communication, analytics, and persistence. |

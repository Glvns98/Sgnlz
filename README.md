# VICE-5 Trading & Multi-Surface Signal Bot

Production implementation of the **VICE-5 (Volatility-Imbalance Compression Expansion)** 5-minute trend-inception market analysis and signal generation brain, wired to Deriv 5m market data, SQLite structured rejection auditing, the 5-gate pre-deployment validation suite, and **zero-filter signal delivery** across **Slack**, **Google Chat (Cards v2 + strict threading)**, and **Reddit (`my-reddit-app/`)**.

## Architecture

- **Core Causal FSM Brain ([`bot/strategy/vice5_brain.py`](bot/strategy/vice5_brain.py))**
  - Zero external dependencies, strictly causal zero-lookahead 4-state FSM (`IDLE_SCANNING`, `PENDING_RETEST_LIMIT`, `IN_POSITION`, `HALTED_DAILY_LIMIT`).
  - Layer 0 (`EquityStocksInPlayScreener`, `MultiAssetRvolScreener`), Layer 1 (Session, Macro Blackout, Half-Day, Positive-Gamma Pin, 10:00 AM Futures Noise Area & Cost-to-ATR `<= 15%`), Layer 2 (14-Session Time-of-Day Dynamic Noise Area / Keltner Fallback + Session VWAP + Pre-Breakout Compression Coil via `VCR <= 0.85` / `CHOP(14) >= 55` / Tight Opening Range), Layer 3 (Bar-1 Orthogonal Ignition + Liquidity-Sweep Absorption Invalidation + `ER(10) >= 0.40` rising + optional 3:1 stacked footprint), Layer 4 (Stop Geometry, `Cost-in-R <= 0.10R`, Climax `> 2.25× ATR` & Maker-Only Passive Retest Limit routing with 2-bar TTL, Mode A Pure Ratchet & Mode B `+1.5R` 50% Partial + BE Runner + Monotonic Asymmetric Ratchet).
  - Exact asset presets (`PRESET_CONFIGS`): `US_EQUITY_SIP`, `CME_NQ`, `CME_ES`, `FX_EURUSD`, `CRYPTO_BTCUSDC_PERP`.
- **Clock Sync, Calendar & Calibration ([`bot/strategy/calendar.py`](bot/strategy/calendar.py), [`bot/strategy/calibration.py`](bot/strategy/calibration.py))**
  - Automatic `America/New_York` (ET) DST normalization mapping bar-open epochs to bar-close clock slots (`HH:MM`).
  - External economic calendar (`±5m` Tier-1 CPI/NFP/FOMC blackout & US half-day flags) + causal session rollover detector.
  - Asset-specific calibration matrix across Equities, OTC Stock Indices, FX Majors/Minors/Baskets, Metals, Crypto, and 24/7 Deriv Synthetics, with honest Session TWAP fallback for OHLC-only broker feeds.
- **Zero-Filter Signal Orchestrator & Multi-Surface Notifiers ([`bot/app/lifecycle.py`](bot/app/lifecycle.py), [`bot/notifications/`](bot/notifications/))**
  - Releases **every valid VICE-5 signal** (`ENTER_MARKETABLE_LIMIT` and `PLACE_PASSIVE_RETEST_LIMIT`) and every lifecycle event (`PASSIVE_RETEST_LIMIT_FILLED`, `CANCEL_PENDING_LIMIT`, `SCALE_OUT_PARTIAL`, `UPDATE_STOP`, `EXIT_FULL`, `HALT_SYSTEM`) immediately to Slack, Google Chat, and Reddit with zero sweep caps, confidence cutoffs, balance blocks, or cooldown filtering.
  - Persists every `SignalDecision` (`reason_codes` + `diagnostics`) to SQLite ([`bot/storage/database.py`](bot/storage/database.py)) and JSONL ([`bot/app/logging_setup.py`](bot/app/logging_setup.py)) for structured rejection auditing.
- **5-Gate Mandatory Pre-Deployment Validation ([`bot/validation/vice5_validator.py`](bot/validation/vice5_validator.py))**
  - Gate 1: Combinatorial Purged Cross-Validation (CPCV) + Bailey & López de Prado Deflated Sharpe Ratio (DSR) + Untouched OOS Holdout.
  - Gate 2: `±20%` Parameter Plateau Stability Check.
  - Gate 3: 95th-Percentile Random-Entry Control Benchmark (preserving exact VICE-5 exits & session clock).
  - Gate 4: Top-10 Outlier Removal Stress Test.
  - Gate 5: `2.0×–2.5×` Friction Stress Test + 50-Trade Live Simulator Slippage Audit (`LiveSimulatorSlippageAudit`).

## Commands

```powershell
# Run live 24/7 VICE-5 signal engine (or python app.py on Railway)
.\.venv\Scripts\python.exe -m bot.app.main run --mode analysis

# Run deterministic event-driven backtest (synthetic or CSV)
.\.venv\Scripts\python.exe -m bot.app.main backtest --preset US_EQUITY_SIP --sessions 45

# Run all 5 Mandatory Pre-Deployment Validation Gates
.\.venv\Scripts\python.exe -m bot.app.main validate --preset US_EQUITY_SIP --sessions 60 --mc-runs 500

# Inspect structured gate-rejection frequencies & trade journal from SQLite
.\.venv\Scripts\python.exe -m bot.app.main audit-report

# Preview Google Chat Cards v2 payload
.\.venv\Scripts\python.exe -m bot.app.main gchat-test --dry-run

# Run full lint + test suite
.\.venv\Scripts\ruff.exe check bot app.py
.\.venv\Scripts\pytest.exe -v
```

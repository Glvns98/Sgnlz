# Pirate AMTS v6 — Headless Autonomous Robot Architecture

**Core Principle:**  
**ONE MARKET ENGINE. ONE SOURCE OF TRUTH. ONE TRADE LIFECYCLE. MULTIPLE INTELLIGENT DELIVERY CHANNELS.**

Pirate AMTS v6 is a headless Python trading robot. It contains **no web dashboard, no React frontend, no browser UI, and no dashboard WebSocket server**. Operators use the compact ANSI terminal CLI; communities receive real-time curated notifications across Discord, Slack, Google Chat, Reddit, and the existing `my-reddit-app` Devvit community app.

---

## 1. High-Level Architecture

```mermaid
flowchart TB
    subgraph External["External Feeds & Channels"]
        DERIV_PUB["Deriv Public WS (90+ Symbols)"]
        DERIV_EXEC["Deriv OTP Live WS (Double-Locked)"]
        DISCORD["Discord Bot API v10 / Webhook"]
        SLACK["Slack Block Kit API / Webhook"]
        GCHAT["Google Chat REST v1 Cards v2 / Webhook"]
        REDDIT_API["Reddit OAuth API + Markdown Outbox"]
        DEVVIT["Existing Reddit Devvit App (my-reddit-app)"]
    end

    subgraph Robot["Pirate AMTS v6 Headless Robot (Python 3.14 / asyncio)"]
        MD["Market Data Pool\n(Sharded WS, Discovery, Watchdog)"]
        STRAT["AMTS v6 Strategy Engine\n(4-Layer Causal, Per-Instrument, Presets)"]
        SIG["Signal Engine\n(Idempotent FLIP & PB Pipeline)"]
        POS["Position Manager\n(Async, Immutable Initial Risk, Persist-First)"]
        EXEC["Live Execution Guard\n(SIGNAL_ONLY | PAPER | Double-Locked LIVE)"]
        OUTBOX["Durable Notification Outbox\n(Priority, Dedupe, Backoff, Dead-Letter)"]
        ANALYTICS["Analytics, Daily Recap & Backtester\n(Cost-Aware, Walk-Forward WFE)"]
        BRIDGE["Minimal Headless Bridge\n(/health, /ready, Bearer /api/* for Devvit)"]
        TERM["Operational Terminal & CLI\n(help, status, positions, scan, stats, close)"]
        MON["Monitoring & Supervision\n(Structured Logs, Secret Redaction, Supervisor)"]
    end

    subgraph Storage["Persistence Layer"]
        SQLITE[("SQLite WAL\n(Default, Preserves 66 Legacy Rows)")]
        PG[("PostgreSQL DDL\n(Optional Multi-Instance Profile)")]
    end

    DERIV_PUB --> MD --> STRAT --> SIG --> POS
    POS --> EXEC --> DERIV_EXEC
    SIG --> SQLITE
    POS --> SQLITE
    MD --> SQLITE
    POS --> OUTBOX
    SIG --> OUTBOX
    ANALYTICS --> OUTBOX
    OUTBOX --> DISCORD
    OUTBOX --> SLACK
    OUTBOX --> GCHAT
    OUTBOX --> REDDIT_API
    SQLITE --> ANALYTICS
    SQLITE --> BRIDGE <--> DEVVIT
    TERM --> Robot
    MON --> Robot
```

---

## 2. Module Boundaries

```text
Bots/
├── backend/
│   ├── main.py             # Entrypoint (python -m backend.main [--headless] [--no-bridge])
│   ├── application/        # PirateRuntime orchestrating all headless subsystems & shutdown
│   ├── bridge/             # Minimal headless HTTP bridge (/health, /ready, Devvit /api/*)
│   ├── terminal/           # Compact ANSI OperationalTerminal & safe interactive CLI
│   ├── config/             # Settings loader (.env + YAML + Discord.txt) & PresetRegistry
│   ├── core/               # Pure enums, typed models, formatting & bridge Bearer auth
│   ├── market_data/        # Discovery, candle validation/dedupe & sharded Deriv WS pool
│   ├── strategy/amts_v6/   # Exact Pine v6 indicators, IANA sessions & causal AMTSv6Engine
│   ├── signals/            # Deterministic idempotent FLIP/PB SignalEngine
│   ├── positions/          # Single async event-driven PositionManager
│   ├── execution/          # Double-locked DerivLiveExecutionClient
│   ├── notifications/      # Canonical events, formatters, outbox router & 4 adapters
│   ├── analytics/          # Metrics, daily recap report generator & cost-aware backtester
│   ├── storage/            # Non-destructive SQLite migrations, repository & postgres DDL
│   └── monitoring/         # Secret-redacting JSON/ANSI logs, health & task supervisor
├── bot/
│   ├── notifications/      # Compatibility shims delegating to backend.notifications
│   └── Pirate/             # Original PDF spec, legacy amts.py, existing DB & Discord.txt
├── my-reddit-app/          # Preserved Reddit Devvit community app (r/GlvnsOrg)
├── config/                 # settings.yaml
├── infrastructure/         # Dockerfile.backend (headless robot image)
├── scripts/                # backup_db.py, verify_notifications.py, run_backtest.py
├── tests/                  # unit/, strategy/, integration/, backtesting/, stress/
├── docs/                   # Audit, Architecture, Roadmap, Status, Operations Runbook
├── docker-compose.yml      # Headless robot + optional postgres profile
├── pyproject.toml
├── requirements.txt
└── .env.example
```

---

## 3. Execution Safety & Persist-Before-Notify Invariant

- **Three explicit execution modes:**
  1. `SIGNAL_ONLY`: evaluates, persists, and notifies confirmed signals; opens zero positions.
  2. `SIGNAL_AND_PAPER` *(default)*: tracks reference positions with immutable `initial_stop_price` & `initial_risk_distance` clearly labelled `PAPER`.
  3. `DERIV_MULTIPLIER_LIVE`: double-locked (`EXECUTION_MODE=DERIV_MULTIPLIER_LIVE` **AND** `LIVE_EXECUTION_AUTHORIZED=true` **AND** valid Deriv PAT/App ID). Never fabricates a live position unless Deriv confirms a `contract_id`.
- **Persist-before-notify:** Every trade lifecycle transition writes to `positions` and `trade_events` in SQLite before enqueueing downstream notifications into the durable outbox.
- **Fault isolation:** One independent async worker runs per notification provider (`discord`, `slack`, `gchat`, `reddit`). A rate limit or outage on one provider never blocks others or the strategy engine.

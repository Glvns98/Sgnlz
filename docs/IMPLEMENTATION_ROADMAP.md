# Pirate AMTS v6 — Headless Robot Implementation Roadmap

| Phase | Deliverable | Status |
| --- | --- | --- |
| **Phase 0** | Forensics, frontend-debt audit & complete removal (`frontend/`, `backend/api/`, nginx, frontend Dockerfile) | Complete |
| **Phase 1** | Exact Pine v6 4-layer strategy (`KAMA`, `Ultimate Smoother`, `SuperSmoother`, ATR trail, causal HTF, CHOP/ER, IANA sessions, VWAP/RVOL bypass, `FLIP` + `PB`, 2-bar cooldown) & 15 asset presets | Complete |
| **Phase 2** | Deriv discovery + sharded WS pool (90+ symbols, OHLC seeding buffer, watchdog, isolation) & non-destructive SQLite WAL migration (66 legacy rows preserved) | Complete |
| **Phase 3** | Idempotent `SignalEngine`, single async `PositionManager` (immutable initial risk, persist-before-notify, restart recovery), `SIGNAL_ONLY` / `SIGNAL_AND_PAPER` / double-locked `DERIV_MULTIPLIER_LIVE` | Complete |
| **Phase 4** | Unified durable notification outbox, native minimal formatters (Discord, Slack, Google Chat, Reddit + sanitized outbox), per-market routing & individual channel auth verifier | Complete |
| **Phase 5** | Existing `my-reddit-app` Devvit community app integrated with minimal authenticated headless bridge (Slack relay optional fallback) | Complete |
| **Phase 6** | Compact ANSI `OperationalTerminal` & safe interactive CLI (`help`, `status`, `positions`, `scan`, `stats`, `mode`, `pause`, `test`, `notify`, `channels`, `close <SYM|ALL> --confirm`, `quit`) + structured monitoring | Complete |
| **Phase 7** | Persisted analytics (paper vs live separated), UTC `DAILY_RECAP` reports, cost-aware causal OHLC backtester & 3:1 Walk-Forward Efficiency (`WFE`) validator | Complete |
| **Phase 8** | Integration, recovery & stress tests (95 instruments, 35 simultaneous positions, flat OS thread count, WS disconnect/recovery, notification outage/429s, WAL concurrency, restart recovery) | Complete |
| **Phase 9** | Headless Docker/compose deployment, online SQLite backup utility, runbook, lint & live end-to-end verification | Complete |

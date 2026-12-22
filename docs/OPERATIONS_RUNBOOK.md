# Pirate AMTS v6 — Headless Robot Operations Runbook

## 1. Starting the Robot
```powershell
# Interactive operator terminal + headless Devvit/health bridge
.\.venv\Scripts\python.exe -m backend.main

# Pure headless background / Docker / systemd mode (no stdin CLI)
.\.venv\Scripts\python.exe -m backend.main --headless

# Pure robot mode (also disables the optional HTTP bridge)
.\.venv\Scripts\python.exe -m backend.main --headless --no-bridge
```

## 2. Interactive Terminal Commands
- `help` — list commands
- `status` — feed, shard, breadth, position, outbox, and runtime diagnostics
- `positions` — open monitored positions with immutable `INIT_SL`, `CUR_SL`, live R, and stage
- `scan [filter]` — filter instruments (`metals`, `open`, `trending`, or symbol substring)
- `stats` — persisted Paper vs Live stats and recent closed trades
- `mode [SIGNAL_ONLY|SIGNAL_AND_PAPER]` — inspect or switch mode (live mode cannot be enabled via CLI)
- `pause` — toggle pausing new position opens
- `test` — enqueue a safe operational test alert
- `notify` — enqueue an immediate `DAILY_RECAP` across configured channels
- `channels` — run Discord idempotent channel discovery
- `close <SYMBOL|ALL> [--confirm]` — close one position or all (`ALL` requires `--confirm`)
- `quit` — graceful shutdown

## 3. Graceful Shutdown
Send `SIGINT` (Ctrl+C), `SIGTERM`, or type `quit`. The runtime stops Deriv shards, the async position monitor, supervised background workers, notification outbox workers, and the optional Devvit/health bridge, then persists a shutdown event to `system_events`.

## 4. Database Migrations, Backup & Restore
- Startup runs `backend.storage.migrations.run_migrations()`, creating a timestamped online backup in `data/backups/` before applying schema updates.
- Historical positions are never deleted or overwritten on startup.
- Manual backup & verification:
  ```powershell
  .\.venv\Scripts\python.exe scripts/backup_db.py --verify --keep 14
  ```
- Restore: stop the robot, copy the verified backup to `SQLITE_DB_PATH`, remove stale `*.db-wal` / `*.db-shm` files, restart, and verify `/ready`.

## 5. Individual Notification Channel Verification
```powershell
# Inspect configuration presence without network calls or printing secrets
.\.venv\Scripts\python.exe scripts/verify_notifications.py --dry-run

# Test live auth individually per provider (non-spammy)
.\.venv\Scripts\python.exe scripts/verify_notifications.py --live-check
```

## 6. Execution Safety
- Live Deriv Multiplier orders are blocked unless **both** `EXECUTION_MODE=DERIV_MULTIPLIER_LIVE` and `LIVE_EXECUTION_AUTHORIZED=true` are set alongside valid `DERIV_API_TOKEN` + `DERIV_APP_ID`.
- Rejected or unconfirmed live orders never create fake live positions; they are logged as `EXECUTION_REJECTED` / `ERROR` events in `system_events`.

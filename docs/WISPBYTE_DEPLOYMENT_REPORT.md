# Pirate AMTS v6 — Wispbyte Free Tier Deployment Report

**Generated:** 2026-12-22 15:41 UTC *(Obsidian Desk Redesign + `#crash-boom` Slack→Reddit Devvit Routing Verified)*  
**Target:** Wispbyte Free Tier (`FREE-EU-RO-25` · `35% CPU` · `512 MB RAM` · `1 GB Disk`)  
**Active Profile:** `validated_v3_gross` (20 OOS-confirmed overrides; zero-cost MT5 signal-pure)  
**Role:** Autonomous headless **market analysis & signal generation robot** (signals copied externally to MT5).

## 1. Resource & Disk Footprint Audit

| Metric | Measured | Wispbyte Limit | Status |
| --- | ---: | ---: | :---: |
| **Peak RSS RAM** | **80.07 MB** | 512 MB (target `< 350 MB`) | PASS |
| **Average RSS RAM** | 71.82 MB | 512 MB | — |
| **Average CPU %** | **5.19%** (peak `23.1%`) | 35% | PASS |
| **Upload Bundle Disk** | 0.79 MB | 1024 MB | PASS |
| **Installed Runtime Deps (`requirements.wispbyte.txt`)** | 35.28 MB | 1024 MB | PASS |
| **Estimated Total Container Disk** | **36.07 MB** (headroom `987.93 MB`) | 1024 MB (target `< 400 MB`) | PASS |

**Live Deriv Smoke Test:** `wss://api.derivws.com/trading/v1/options/ws/public` · Discovered **`94`** symbols · Subscribed **`44`** · Live ticks **`558`** · Active profile **`validated_v3_gross`** (`20` overrides; `CRASH900 atr_mult=2.2`, `WLDUSD ma_mode=SuperSmoother`) · Max candle ring **`300/300`** · Uncaught exceptions: **`0`**.

> [!NOTE]
> Legacy `wss://ws.derivws.com/websockets/v3` currently returns **Cloudflare HTTP 530** on public probes. `wss://api.derivws.com/trading/v1/options/ws/public` is the verified live Deriv endpoint configured in `.env.example`.

## 2. Channel-by-Channel Live Delivery Matrix (`[TEST / PRE-DEPLOY VERIFICATION]`)

| Lifecycle Stage | Discord | Slack (`#crash-boom` → Reddit Devvit) | Google Chat | Reddit (`outbox`) |
| --- | :---: | :---: | :---: | :---: |
| 1. New Signal Alert | FAIL (`TimeoutError`) | PASS `HTTP 200` (`C0CJWBE5E2Z`) | PASS `HTTP 200` | PASS `200` *(outbox)* |
| 2a. 2-Step Risk Reduction | FAIL (`TimeoutError`) | PASS `HTTP 200` *(thread)* | PASS `HTTP 200` *(thread)* | PASS `200` *(outbox)* |
| 2b. Breakeven Lock | FAIL (`TimeoutError`) | PASS `HTTP 200` *(thread)* | PASS `HTTP 200` *(thread)* | PASS `200` *(outbox)* |
| 3. Partial Profit Scaling | FAIL (`TimeoutError`) | PASS `HTTP 200` *(thread)* | PASS `HTTP 200` *(thread)* | PASS `200` *(outbox)* |
| 4. Dynamic Trailing Stop | FAIL (`TimeoutError`) | PASS `HTTP 200` *(thread)* | PASS `HTTP 200` *(thread)* | PASS `200` *(outbox)* |
| 5. Risk-Free Trend Stack #2 | FAIL (`TimeoutError`) | PASS `HTTP 200` *(thread)* | PASS `HTTP 200` *(thread)* | PASS `200` *(outbox)* |
| 6. Position Closed / Summary | FAIL (`TimeoutError`) | PASS `HTTP 200` *(thread)* | PASS `HTTP 200` *(thread)* | PASS `200` *(outbox)* |

- **Slack → Reddit (`r/GlvnsOrg`) Auto-Sync Fix:** `SlackAdapter` now routes signals to the exact market channel (`#crash-boom` `C0CJWBE5E2Z`, thread `1797954076.009449`, `#volatility-indices`, `#metals-commodities`, etc.) using native `rich_text_quote` Block Kit + `🏷️ SYMBOL` tags, and we fixed a surrogate-pair emoji regex bug in `my-reddit-app/src/server/slackRelay.ts` (`19/19` Vitest passing). Re-deploy `my-reddit-app` (`npx devvit upload && npx devvit install r/GlvnsOrg`) to apply the parser fix live on Reddit.
- **Discord note:** Offline embed/length validation passed 7/7 (`DiscordBot` User-Agent, `trust_env=True`, webhook fallback on 401/403). On this local Windows host, `TCP 443` to `discord.com` succeeds but the TLS handshake times out (local ISP/network filtering). Also note `DISCORD_BOT_TOKEN` and `DISCORD_WEBHOOK` are currently in local OS env vars, **not** `.env` — paste them directly into Wispbyte's Environment Variables tab, then run `python scripts/wispbyte_preflight.py --broadcast-only` on `FREE-EU-RO-25` to verify Discord `HTTP 200/201`.
- **Reddit direct OAuth note:** Live subreddit OAuth configured = `False` (`REDDIT_*` empty in `.env`); sanitized editorial Markdown posts persist to `outbox/reddit/` (`200`).

## 3. Wispbyte Upload Checklist & Startup Command

### Upload ONLY these files/folders (exclude `.venv/`, `tests/`, `docs/`, `my-reddit-app/`, `data/research_candles.db`, `data/backups/`, `backend/research/`):
- `main.py`
- `requirements.wispbyte.txt` *(rename/copy as `requirements.txt` on Wispbyte if the panel expects `requirements.txt`)*
- `backend/` *(exclude `backend/research/` and `__pycache__/`)*
- `config/settings.yaml`
- `config/symbol_profiles/active.json`
- `config/symbol_profiles/baseline_v1.json`
- `config/symbol_profiles/validated_v3_gross.json`
- `bot/Pirate/amts_v6_multi_trades.db` *(preserves all 66 legacy trade rows)*
- `secrets/gchat-service-account.json` *(or pass via `GOOGLE_CHAT_SERVICE_ACCOUNT_JSON` env var)*

### Startup Command (Wispbyte Panel)
```bash
pip install -r requirements.wispbyte.txt && python main.py
```
*(If Wispbyte auto-installs `requirements.txt`, upload `requirements.wispbyte.txt` as `requirements.txt` and set Startup File to `main.py` / Command `python main.py`.)*

### Key Environment Variables (Wispbyte Startup Tab)
Copy from `.env.example` — mandatory production settings:
- `APP_ENV=production`
- `ACTIVE_PROFILE=validated_v3_gross`
- `ENABLE_INTERACTIVE_CLI=false`
- `DERIV_WS_PUBLIC_URL=wss://api.derivws.com/trading/v1/options/ws/public`
- `WS_POOL_SIZE=3`, `HISTORY_BARS=600`, `ENGINE_MAX_CANDLES=300`, `ENGINE_MAX_HTF_CANDLES=120`
- `EXECUTION_MODE=SIGNAL_AND_PAPER`, `LIVE_EXECUTION_AUTHORIZED=false`
- `MIN_SLACK_PRIORITY=NORMAL`, `MIN_GCHAT_PRIORITY=NORMAL`, `MIN_REDDIT_PRIORITY=NORMAL`
- Provider secrets: `DISCORD_BOT_TOKEN`, `DISCORD_GUILD_ID`, `DISCORD_DEFAULT_CHANNEL_ID` (or `DISCORD_WEBHOOK`), `SLACK_BOT_TOKEN`, `SLACK_CHANNEL`, `GOOGLE_CHAT_SPACE` + `GOOGLE_CHAT_SERVICE_ACCOUNT_FILE` (or `_JSON`), optional `REDDIT_*`.

### Re-verify Discord from EU-RO After Deploy
```bash
python scripts/wispbyte_preflight.py --broadcast-only
```

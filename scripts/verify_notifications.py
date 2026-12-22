#!/usr/bin/env python3
"""Safe notification configuration & individual live auth verifier (never prints secrets)."""

from __future__ import annotations

import argparse
import asyncio
import sys
import tempfile
from pathlib import Path

import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config.settings import load_settings
from backend.core.enums import AlertPriority, NotificationEventType
from backend.core.models import NotificationEvent
from backend.notifications.discord_adapter import DiscordAdapter
from backend.notifications.formatters import (
    format_discord_payload,
    format_gchat_payload,
    format_reddit_payload,
    format_slack_payload,
    sanitize_public_text,
)
from backend.notifications.gchat_adapter import GoogleChatAdapter, load_gchat_service_account
from backend.notifications.reddit_adapter import RedditAdapter
from backend.notifications.slack_adapter import SlackAdapter


def _build_showcase_events() -> list[NotificationEvent]:
    base_ts = 1766400000.0
    sig_id = "sigdemo1234567890"
    pos_id = "posdemo1234567890"
    return [
        NotificationEvent(
            event_id="e01", event_type=NotificationEventType.NEW_SIGNAL, priority=AlertPriority.HIGH,
            dedupe_key="demo:sig", symbol="frxXAUUSD", market_category="metals", channel_slug="metals",
            signal_id=sig_id, created_at=base_ts,
            payload={"symbol": "frxXAUUSD", "display_name": "Gold/USD", "direction": "BUY", "signal_type": "PB",
                     "timeframe": "5M", "entry": 2648.50, "stop": 2644.75, "target": 2656.00, "rr": 2.0,
                     "htf": "BULL", "regime": "TRENDING", "chop": 42.3, "er": 0.41, "rvol_status": "BYPASSED",
                     "preset_id": "metals_xauusd", "config_version": "validated_v2",
                     "entry_mode": "PULLBACK_OR_MARKET", "limit_price": 2647.80, "confirmed_utc": "10:40 UTC", "decimals": 2},
        ),
        NotificationEvent(
            event_id="e02", event_type=NotificationEventType.POSITION_ACTIVE, priority=AlertPriority.NORMAL,
            dedupe_key="demo:act", symbol="frxXAUUSD", market_category="metals", channel_slug="metals",
            signal_id=sig_id, position_id=pos_id, created_at=base_ts + 120,
            payload={"symbol": "frxXAUUSD", "display_name": "Gold/USD", "direction": "BUY", "signal_type": "PB",
                     "entry": 2647.85, "initial_stop": 2644.10, "current_price": 2648.40, "target": 2655.35,
                     "r_multiple": 0.15, "stake_usd": 10.0, "multiplier": 100, "remaining_size_pct": 100.0,
                     "entry_mode": "PULLBACK_OR_MARKET", "entry_improvement_atr": 0.26, "is_live": False,
                     "preset_id": "metals_xauusd", "config_version": "validated_v2", "decimals": 2},
        ),
        NotificationEvent(
            event_id="e03", event_type=NotificationEventType.POSITION_UPDATE, priority=AlertPriority.LOW,
            dedupe_key="demo:upd", symbol="frxXAUUSD", market_category="metals", channel_slug="metals",
            signal_id=sig_id, position_id=pos_id, created_at=base_ts + 600,
            payload={"symbol": "frxXAUUSD", "display_name": "Gold/USD", "direction": "BUY",
                     "entry": 2647.85, "current_price": 2650.55, "current_stop": 2644.10, "target": 2655.35,
                     "r_multiple": 0.72, "mfe_r": 0.85, "mae_r": -0.18, "remaining_size_pct": 100.0,
                     "duration": "10m", "is_live": False, "decimals": 2},
        ),
        NotificationEvent(
            event_id="e04", event_type=NotificationEventType.BREAKEVEN_REACHED, priority=AlertPriority.HIGH,
            dedupe_key="demo:be", symbol="frxXAUUSD", market_category="metals", channel_slug="metals",
            signal_id=sig_id, position_id=pos_id, created_at=base_ts + 900,
            payload={"symbol": "frxXAUUSD", "display_name": "Gold/USD", "direction": "BUY",
                     "entry": 2647.85, "initial_stop": 2644.10, "current_stop": 2648.04, "current_price": 2651.70,
                     "r_multiple": 1.03, "is_live": False, "decimals": 2},
        ),
        NotificationEvent(
            event_id="e05", event_type=NotificationEventType.PARTIAL_PROFIT, priority=AlertPriority.HIGH,
            dedupe_key="demo:part", symbol="frxXAUUSD", market_category="metals", channel_slug="metals",
            signal_id=sig_id, position_id=pos_id, created_at=base_ts + 1400,
            payload={"symbol": "frxXAUUSD", "display_name": "Gold/USD", "direction": "BUY",
                     "current_price": 2653.50, "current_stop": 2648.04, "r_multiple": 1.51, "mfe_r": 1.55,
                     "partial_pct": 50.0, "remaining_size_pct": 50.0, "banked_r": 0.755, "is_live": False, "decimals": 2},
        ),
        NotificationEvent(
            event_id="e06", event_type=NotificationEventType.STOP_UPDATED, priority=AlertPriority.NORMAL,
            dedupe_key="demo:sl", symbol="frxXAUUSD", market_category="metals", channel_slug="metals",
            signal_id=sig_id, position_id=pos_id, created_at=base_ts + 1800,
            payload={"symbol": "frxXAUUSD", "display_name": "Gold/USD", "direction": "BUY",
                     "entry": 2647.85, "initial_stop": 2644.10, "old_stop": 2648.04, "current_stop": 2651.90,
                     "current_price": 2654.40, "r_multiple": 1.75, "trailing_mode": "ATR_CHANDELIER",
                     "is_live": False, "decimals": 2},
        ),
        NotificationEvent(
            event_id="e07", event_type=NotificationEventType.RUNNER_ACTIVE, priority=AlertPriority.NORMAL,
            dedupe_key="demo:run", symbol="frxXAUUSD", market_category="metals", channel_slug="metals",
            signal_id=sig_id, position_id=pos_id, created_at=base_ts + 2100,
            payload={"symbol": "frxXAUUSD", "display_name": "Gold/USD", "direction": "BUY",
                     "current_price": 2655.40, "current_stop": 2653.47, "r_multiple": 2.01,
                     "remaining_size_pct": 50.0, "is_live": False, "decimals": 2},
        ),
        NotificationEvent(
            event_id="e08", event_type=NotificationEventType.TAKE_PROFIT_HIT, priority=AlertPriority.HIGH,
            dedupe_key="demo:tp", symbol="frxXAUUSD", market_category="metals", channel_slug="metals",
            signal_id=sig_id, position_id=pos_id, created_at=base_ts + 2500,
            payload={"symbol": "frxXAUUSD", "display_name": "Gold/USD", "direction": "BUY",
                     "entry": 2647.85, "current_price": 2655.35, "r_multiple": 1.76, "banked_r": 0.755,
                     "mfe_r": 2.05, "mae_r": -0.18, "duration": "39m", "outcome": "WIN",
                     "exit_reason": "TAKE_PROFIT", "is_live": False, "decimals": 2},
        ),
        NotificationEvent(
            event_id="e09", event_type=NotificationEventType.POSITION_CLOSED, priority=AlertPriority.HIGH,
            dedupe_key="demo:cls", symbol="1HZ75V", market_category="volatility_indices", channel_slug="volatility-indices",
            signal_id="sigv75", position_id="posv75", created_at=base_ts + 3000,
            payload={"symbol": "1HZ75V", "display_name": "Volatility 75 (1s) Index", "direction": "SELL",
                     "entry": 12450.25, "current_price": 12492.80, "r_multiple": -1.00, "mfe_r": 0.42,
                     "mae_r": -1.03, "duration": "24m", "outcome": "LOSS", "exit_reason": "STOP_LOSS",
                     "is_live": False, "decimals": 2},
        ),
        NotificationEvent(
            event_id="e10", event_type=NotificationEventType.SIGNAL_INVALIDATED, priority=AlertPriority.NORMAL,
            dedupe_key="demo:inv", symbol="frxEURUSD", market_category="forex_majors", channel_slug="forex-majors",
            signal_id="sigeur", created_at=base_ts + 3200,
            payload={"symbol": "frxEURUSD", "display_name": "EUR/USD", "direction": "BUY", "signal_type": "FLIP",
                     "reason": "Pending pullback limit expired after 2 bars without fill.", "decimals": 5},
        ),
        NotificationEvent(
            event_id="e11", event_type=NotificationEventType.EXECUTION_FAILED, priority=AlertPriority.CRITICAL,
            dedupe_key="demo:fail", symbol="R_100", market_category="volatility_indices", channel_slug="volatility-indices",
            signal_id="sigr100", created_at=base_ts + 3300,
            payload={"symbol": "R_100", "display_name": "Volatility 100 Index", "direction": "BUY",
                     "execution_mode": "DERIV_MULTIPLIER_LIVE", "reason": "Insufficient margin / broker timeout"},
        ),
        NotificationEvent(
            event_id="e12", event_type=NotificationEventType.MARKET_CONDITION, priority=AlertPriority.LOW,
            dedupe_key="demo:reg", channel_slug="live-feed", created_at=base_ts + 3600,
            payload={"total_symbols": 94, "bull_count": 51, "bear_count": 43, "trending_count": 38,
                     "top_categories": [
                         {"label": "Crash / Boom", "bull": 12, "bear": 8, "trending": 9},
                         {"label": "Volatility Indices", "bull": 7, "bear": 6, "trending": 6},
                         {"label": "Forex Majors", "bull": 8, "bear": 5, "trending": 5},
                     ]},
        ),
        NotificationEvent(
            event_id="e13", event_type=NotificationEventType.DAILY_RECAP, priority=AlertPriority.HIGH,
            dedupe_key="demo:recap", channel_slug="live-feed", created_at=base_ts + 4000,
            payload={"lookback_hours": 24, "signals_count": 28, "flip_count": 17, "pb_count": 11,
                     "closed_count": 19, "paper_closed": 19, "live_closed": 0, "win_rate": 57.9,
                     "profit_factor": 1.62, "net_r": 6.45, "average_r": 0.34, "max_drawdown_r": 2.8,
                     "top_market": "1HZ75V", "best_setup": "PB", "system_status": "OPERATIONAL"},
        ),
        NotificationEvent(
            event_id="e14", event_type=NotificationEventType.PORTFOLIO_SUMMARY, priority=AlertPriority.LOW,
            dedupe_key="demo:pf", channel_slug="live-feed", created_at=base_ts + 4100,
            payload={"feed_mode": "DERIV_LIVE_94", "symbols_monitored": 94, "open_count": 3,
                     "closed_count": 27, "win_rate": 14.8, "avg_r": -1.65, "profit_factor": 0.22},
        ),
        NotificationEvent(
            event_id="e15", event_type=NotificationEventType.SYSTEM_ALERT, priority=AlertPriority.CRITICAL,
            dedupe_key="demo:sys", channel_slug="live-feed", created_at=base_ts + 4200,
            payload={"component": "deriv_shard_2", "title": "WebSocket Reconnecting",
                     "message": "Shard #2 exceeded stale threshold (180s); automatic recovery initiated."},
        ),
    ]


async def _validate_layouts(write_showcase: bool = True) -> int:
    import json

    events = _build_showcase_events()
    print(f"=== Validating {len(events)} Redesigned Notification Layouts Across 4 Platforms ===")
    failures = 0
    showcase_sections: list[str] = [
        "# Pirate AMTS v6 — Notification Design Showcase",
        "",
        "Generated automatically by `scripts/verify_notifications.py --validate-layouts`.",
        "Every sample below uses illustrative placeholder values solely to preview rendering structure.",
        "",
    ]
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
        for evt in events:
            et = evt.event_type.value
            # 1. Discord limits
            _, d_payload = format_discord_payload(evt)
            emb = d_payload["embeds"][0]
            d_ok = len(emb.get("title", "")) <= 256 and len(emb.get("description", "")) <= 4096 and len(emb.get("fields", [])) <= 25
            # 2. Slack Block Kit live API validation
            s_fb, s_blocks, _ = format_slack_payload(evt)
            s_ok = bool(s_fb) and len(s_blocks) <= 50
            s_err = ""
            if s_ok:
                try:
                    async with session.post(
                        "https://slack.com/api/blocks.validate",
                        data={"blocks": json.dumps(s_blocks)},
                    ) as resp:
                        vdata = await resp.json()
                        s_ok = bool(vdata.get("ok"))
                        if not s_ok:
                            s_err = str(vdata.get("errors") or vdata.get("error"))
                except Exception as exc:
                    s_ok = False
                    s_err = type(exc).__name__
            # Check no raw **bold** slipped into Slack mrkdwn
            for blk in s_blocks:
                if blk.get("type") == "section":
                    txt = (blk.get("text") or {}).get("text", "")
                    if "**" in txt:
                        s_ok = False
                        s_err = "double_asterisk_in_mrkdwn"
            # 3. Google Chat Cards v2
            g_fb, g_cards = format_gchat_payload(evt)
            g_ok = bool(g_fb) and len(g_cards) == 1 and bool(g_cards[0]["card"]["header"]["title"])
            # 4. Reddit Markdown
            r_title, r_body = format_reddit_payload(evt)
            r_ok = bool(r_title) and len(r_title) <= 300 and bool(r_body)

            row_ok = d_ok and s_ok and g_ok and r_ok
            if not row_ok:
                failures += 1
            print(
                f"  - {et:<20} | Discord={'OK' if d_ok else 'FAIL'} | Slack={'OK' if s_ok else f'FAIL({s_err})'} | GChat={'OK' if g_ok else 'FAIL'} | Reddit={'OK' if r_ok else 'FAIL'}"
            )
            if write_showcase:
                showcase_sections.extend(
                    [
                        f"## {et}",
                        "",
                        f"**Reddit Title:** `{r_title}`",
                        "",
                        r_body,
                        "",
                        f"<sub>Validated: Discord Embed (`{len(emb.get('fields', []))} fields`) · Slack Block Kit (`{len(s_blocks)} blocks`, `blocks.validate={'ok' if s_ok else 'fail'}`) · Google Chat Cards v2 (`{len(g_cards[0]['card']['sections'])} sections`)</sub>",
                        "",
                        "---",
                        "",
                    ]
                )
    if write_showcase:
        out_path = Path("docs/NOTIFICATION_SHOWCASE.md")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text("\n".join(showcase_sections), encoding="utf-8")
        print(f"Showcase written to {out_path}")
    return 0 if failures == 0 else 1


async def _check_discord(adapter: DiscordAdapter) -> tuple[bool, str]:
    results: list[str] = []
    ok_any = False
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
        if adapter.cfg.discord_bot_token:
            headers = {"Authorization": f"Bot {adapter.cfg.discord_bot_token}"}
            async with session.get("https://discord.com/api/v10/users/@me", headers=headers) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    results.append(f"bot_auth=OK ({data.get('username', 'bot')})")
                    ok_any = True
                else:
                    results.append(f"bot_auth=FAIL(http_{resp.status})")
            if adapter.cfg.discord_guild_id:
                async with session.get(
                    f"https://discord.com/api/v10/guilds/{adapter.cfg.discord_guild_id}/channels",
                    headers=headers,
                ) as gresp:
                    if gresp.status == 200:
                        chans = await gresp.json()
                        results.append(f"guild_channels=OK({len(chans)})")
                    else:
                        results.append(f"guild_channels=FAIL(http_{gresp.status})")
        if adapter.cfg.discord_webhook:
            async with session.get(adapter.cfg.discord_webhook) as wresp:
                if wresp.status == 200:
                    results.append("webhook=OK")
                    ok_any = True
                else:
                    results.append(f"webhook=FAIL(http_{wresp.status})")
    return ok_any, "; ".join(results) if results else "no_credentials"


async def _check_slack(adapter: SlackAdapter) -> tuple[bool, str]:
    if not adapter.cfg.slack_bot_token:
        return False, "no_bot_token"
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
        headers = {"Authorization": f"Bearer {adapter.cfg.slack_bot_token}"}
        async with session.post("https://slack.com/api/auth.test", headers=headers) as resp:
            data = await resp.json()
            if data.get("ok"):
                return True, f"auth.test=OK (team={data.get('team', '?')}, user={data.get('user', '?')})"
            return False, f"auth.test=FAIL({data.get('error', resp.status)})"


async def _check_gchat(adapter: GoogleChatAdapter) -> tuple[bool, str]:
    info = load_gchat_service_account(adapter.cfg)
    if not info:
        return bool(adapter.cfg.gchat_webhook_url), "service_account=MISSING; webhook_configured=" + str(bool(adapter.cfg.gchat_webhook_url))
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
        tok, err = await adapter._get_access_token(session, force=True)
        if tok:
            return True, f"oauth_jwt=OK (space={bool(adapter.cfg.gchat_space)})"
        return False, f"oauth_jwt=FAIL({err})"


async def _check_reddit(adapter: RedditAdapter) -> tuple[bool, str]:
    sample = "token: secret_123 xoxb-abc-123 balance: $9,999 guarantees profit"
    cleaned = sanitize_public_text(sample)
    sanitized_ok = all(bad not in cleaned for bad in ("secret_123", "xoxb-", "9,999", "guarantees profit"))
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "sample.md"
        p.write_text(cleaned, encoding="utf-8")
        outbox_ok = p.is_file()
    if adapter.has_oauth():
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            tok = await adapter._oauth_token(session)
            if tok:
                return sanitized_ok and outbox_ok, "outbox_sanitizer=OK; oauth=OK"
            return False, "outbox_sanitizer=OK; oauth=FAIL"
    return sanitized_ok and outbox_ok, f"outbox_sanitizer={'OK' if sanitized_ok else 'FAIL'}; oauth=UNCONFIGURED(local_outbox_only)"


async def _run(live_check: bool) -> int:
    settings = load_settings()
    ncfg = settings.notifications
    discord = DiscordAdapter(ncfg)
    slack = SlackAdapter(ncfg)
    gchat = GoogleChatAdapter(ncfg)
    reddit = RedditAdapter(ncfg)

    print("=== Pirate AMTS v6 Notification Channel Verification ===")
    if not live_check:
        for name, adapter, detail in (
            ("discord", discord, f"bot_token={bool(ncfg.discord_bot_token)} webhook={bool(ncfg.discord_webhook)} guild={bool(ncfg.discord_guild_id)}"),
            ("slack", slack, f"bot_token={bool(ncfg.slack_bot_token)} channel={bool(ncfg.slack_channel)} webhook={bool(ncfg.slack_webhook_url)}"),
            ("gchat", gchat, f"service_account={load_gchat_service_account(ncfg) is not None} space={bool(ncfg.gchat_space)} webhook={bool(ncfg.gchat_webhook_url)}"),
            ("reddit", reddit, f"oauth={reddit.has_oauth()} outbox_dir={ncfg.reddit_outbox_dir}"),
        ):
            print(f"  - {name:<8}: {'CONFIGURED' if adapter.is_configured() else 'UNCONFIGURED':<12} | {detail}")
        print("Mode: dry-run (zero network calls)")
        return 0

    exit_code = 0
    try:
        for name, coro_fn in (
            ("discord", lambda: _check_discord(discord)),
            ("slack", lambda: _check_slack(slack)),
            ("gchat", lambda: _check_gchat(gchat)),
            ("reddit", lambda: _check_reddit(reddit)),
        ):
            try:
                ok, msg = await coro_fn()
            except Exception as exc:
                ok, msg = False, f"error={type(exc).__name__}"
            print(f"  - {name:<8}: {'PASS' if ok else 'FAIL':<6} | {msg}")
            if not ok:
                exit_code = 1
    finally:
        for a in (discord, slack, gchat, reddit):
            await a.close()
    return exit_code


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Pirate AMTS v6 notification providers safely.")
    parser.add_argument("--dry-run", action="store_true", help="Report provider configuration without network calls.")
    parser.add_argument("--live-check", action="store_true", help="Test live auth individually for each provider (non-spammy).")
    parser.add_argument("--validate-layouts", action="store_true", help="Validate all 15 redesigned layouts across 4 platforms + Slack blocks.validate.")
    args = parser.parse_args()
    rc = 0
    if args.validate_layouts:
        rc = asyncio.run(_validate_layouts(write_showcase=True))
    if args.dry_run or args.live_check or not args.validate_layouts:
        rc2 = asyncio.run(_run(live_check=args.live_check))
        rc = rc or rc2
    return rc


if __name__ == "__main__":
    raise SystemExit(main())

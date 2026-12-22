"""Integration tests for native formatters, sanitization, durable outbox & fault isolation."""

from __future__ import annotations

import asyncio
from pathlib import Path

from aiohttp import web

from backend.config.settings import NotificationSettings
from backend.core.enums import (
    AlertPriority,
    DeliveryStatus,
    Direction,
    NotificationEventType,
)
from backend.core.models import NotificationEvent
from backend.notifications.discord_adapter import DiscordAdapter
from backend.notifications.formatters import (
    format_discord_payload,
    format_gchat_payload,
    format_reddit_payload,
    format_slack_payload,
    sanitize_cards_v2,
    sanitize_public_text,
)
from backend.notifications.reddit_adapter import RedditAdapter
from backend.notifications.router import NotificationRouter
from backend.notifications.slack_adapter import SlackAdapter
from backend.storage.repository import SQLiteRepository


def _sample_signal_event(dedupe: str = "sig:1") -> NotificationEvent:
    return NotificationEvent(
        event_id=f"evt-{dedupe.replace(':', '-')}",
        event_type=NotificationEventType.NEW_SIGNAL,
        priority=AlertPriority.HIGH,
        dedupe_key=dedupe,
        symbol="frxXAUUSD",
        market_category="metals",
        channel_slug="metals",
        signal_id="sig123",
        payload={
            "symbol": "frxXAUUSD",
            "display_name": "Gold/USD",
            "direction": Direction.BUY.value,
            "signal_type": "PB",
            "timeframe": "5M",
            "entry": 2648.50,
            "stop": 2644.75,
            "target": 2656.00,
            "rr": 2.0,
            "htf": "BULLISH",
            "regime": "TRENDING",
            "confirmed_utc": "09:35 UTC",
            "preset_id": "metals_xauusd",
            "decimals": 2,
        },
    )


def test_native_formatters_and_sanitization() -> None:
    evt = _sample_signal_event()

    # Discord embed — ultra-compact single horizontal 3-field row (ENTRY | STOP | TARGET)
    thread_title, d_payload = format_discord_payload(evt)
    assert "frxXAUUSD" in thread_title
    embed = d_payload["embeds"][0]
    assert "FRXXAUUSD" in embed["title"]
    assert "BUY" in embed["title"]
    assert embed["color"] == 0x00D26A
    field_names = [f["name"] for f in embed["fields"]]
    assert field_names == ["📌 ENTRY", "🛑 STOP", "💎 TARGET"]

    # Slack Block Kit — ultra-compact 3 blocks total + rich_text_quote Devvit parity
    s_text, s_blocks, s_color = format_slack_payload(evt)
    assert "FRXXAUUSD" in s_text
    assert len(s_blocks) == 3
    assert s_blocks[0]["type"] == "header"
    assert s_blocks[1]["type"] == "rich_text"
    assert "🏷️ FRXXAUUSD" in s_blocks[2]["elements"][0]["text"]
    assert s_color == "#00D26A"
    for blk in s_blocks:
        if blk.get("type") == "section" and "text" in blk:
            assert "**" not in blk["text"]["text"]

    # Google Chat Cards v2 — single ultra-compact section + recursive 100-widget cap
    g_text, g_cards = format_gchat_payload(evt)
    assert "FRXXAUUSD" in g_text
    assert g_cards[0]["cardId"].startswith("amts-")
    assert len(g_cards[0]["card"]["sections"]) == 1
    assert len(g_cards[0]["card"]["sections"][0]["widgets"]) <= 3
    bloated_nested = [{
        "cardId": "big",
        "card": {
            "sections": [{
                "widgets": [
                    {"columns": {"columnItems": [{"widgets": [{"textParagraph": {"text": "x"}}] * 80}, {"widgets": [{"textParagraph": {"text": "y"}}] * 80}]}}
                ]
            }]
        },
    }]
    sanitized = sanitize_cards_v2(bloated_nested)
    col_items = sanitized[0]["card"]["sections"][0]["widgets"][0]["columns"]["columnItems"]
    total_nested = 1 + sum(len(ci["widgets"]) for ci in col_items)
    assert total_nested <= 100

    # Reddit sanitization (tokens, account IDs, balances, profit guarantees)
    dirty = "token: secret_123 xoxb-12345-abcde pat_abcdefgh123 CR1234567 balance: $10,500 guarantees profit!"
    cleaned = sanitize_public_text(dirty)
    assert "secret_123" not in cleaned
    assert "xoxb-" not in cleaned
    assert "pat_" not in cleaned
    assert "CR1234567" not in cleaned
    assert "10,500" not in cleaned
    assert "guarantees profit" not in cleaned.lower()
    r_title, r_body = format_reddit_payload(evt)
    assert "FRXXAUUSD" in r_title
    assert "2,648.50" in r_body
    assert "Stage:" in r_body


async def test_signal_to_position_thread_coherence_and_root_patch(start_app, tmp_path: Path) -> None:
    """Verify POSITION_ACTIVE reuses NEW_SIGNAL's thread ID and root PATCH never breaks delivery."""
    posted_paths: list[str] = []
    patch_hits = 0

    async def post_root(req: web.Request) -> web.Response:
        posted_paths.append(req.path)
        return web.json_response({"id": "root_msg_1"}, status=201)

    async def post_thread(req: web.Request) -> web.Response:
        posted_paths.append(req.path)
        return web.json_response({"id": "thr_abc"}, status=201)

    async def post_reply(req: web.Request) -> web.Response:
        posted_paths.append(req.path)
        return web.json_response({"id": f"rep_{len(posted_paths)}"}, status=201)

    async def patch_root_fail(req: web.Request) -> web.Response:
        nonlocal patch_hits
        patch_hits += 1
        return web.Response(text="forbidden", status=403)

    app = web.Application()
    app.router.add_post("/channels/C_DEF/messages", post_root)
    app.router.add_post("/channels/C_DEF/messages/root_msg_1/threads", post_thread)
    app.router.add_post("/channels/thr_abc/messages", post_reply)
    app.router.add_patch("/channels/C_DEF/messages/root_msg_1", patch_root_fail)
    server = await start_app(app)

    cfg = NotificationSettings(
        discord_enabled=True,
        discord_bot_token="fake_bot",
        discord_default_channel_id="C_DEF",
        worker_poll_sec=0.05,
        cooldown_sec=0.0,
    )
    repo = SQLiteRepository(str(tmp_path / "thread.db"), backup_dir=str(tmp_path / "bkp"))
    ad = DiscordAdapter(cfg, api_base=server.http_url)
    ad._channels_ready = True
    router = NotificationRouter(repo, cfg, providers={"discord": ad})
    router.start()
    try:
        sig_evt = _sample_signal_event("sig:coherent")
        assert router.enqueue(sig_evt) is True
        for _ in range(40):
            if repo.get_notification_stats().get("discord", {}).get("DELIVERED") == 1:
                break
            await asyncio.sleep(0.05)

        act_evt = NotificationEvent(
            event_id="evt-act-1",
            event_type=NotificationEventType.POSITION_ACTIVE,
            priority=AlertPriority.NORMAL,
            dedupe_key="pos:p1:OPENED",
            symbol="frxXAUUSD",
            market_category="metals",
            channel_slug="metals",
            signal_id="sig123",
            position_id="pos999",
            payload={"symbol": "frxXAUUSD", "direction": "BUY", "entry": 2648.50, "initial_stop": 2644.75, "target": 2656.00, "decimals": 2},
        )
        assert router.enqueue(act_evt) is True
        for _ in range(40):
            if repo.get_notification_stats().get("discord", {}).get("DELIVERED") == 2:
                break
            await asyncio.sleep(0.05)

        # Follow-up landed inside thr_abc (NOT a second root channel message!) and PATCH failure didn't fail delivery
        assert "/channels/thr_abc/messages" in posted_paths
        assert posted_paths.count("/channels/C_DEF/messages") == 1
        assert patch_hits == 1
        assert repo.get_notification_stats()["discord"]["DELIVERED"] == 2
    finally:
        await router.stop()


async def test_discord_idempotent_channel_discovery(start_app) -> None:
    created_posts = 0
    existing_channels = [
        {"id": "cat1", "type": 4, "name": "AMTS • Live Markets"},
        {"id": "ch1", "type": 0, "parent_id": "cat1", "name": "📡・live-feed"},
    ]

    async def get_channels(req: web.Request) -> web.Response:
        return web.json_response(existing_channels)

    async def post_channel(req: web.Request) -> web.Response:
        nonlocal created_posts
        created_posts += 1
        body = await req.json()
        new_ch = {"id": f"ch-new-{created_posts}", **body}
        existing_channels.append(new_ch)
        return web.json_response(new_ch, status=201)

    app = web.Application()
    app.router.add_get("/guilds/g1/channels", get_channels)
    app.router.add_post("/guilds/g1/channels", post_channel)
    server = await start_app(app)

    cfg = NotificationSettings(discord_bot_token="fake_bot", discord_guild_id="g1")
    adapter = DiscordAdapter(cfg, api_base=server.http_url)
    try:
        cnt1 = await adapter.ensure_bot_channels()
        first_created = created_posts
        assert cnt1 >= 12
        # Second call MUST create ZERO new channels
        cnt2 = await adapter.ensure_bot_channels()
        assert cnt2 == cnt1
        assert created_posts == first_created
    finally:
        await adapter.close()


async def test_outbox_fault_isolation_retry_and_dead_letter(start_app, tmp_path: Path) -> None:
    slack_hits = 0
    discord_hits = 0
    reddit_hits = 0

    async def slack_ok(req: web.Request) -> web.Response:
        nonlocal slack_hits
        slack_hits += 1
        return web.json_response({"ok": True, "channel": "C1", "ts": "123.456"})

    async def discord_429_then_ok(req: web.Request) -> web.Response:
        nonlocal discord_hits
        discord_hits += 1
        if discord_hits == 1:
            return web.json_response({"retry_after": 0.05}, status=429)
        return web.json_response({"id": "msg1"}, status=201)

    async def discord_thread(req: web.Request) -> web.Response:
        return web.json_response({"id": "thr1"}, status=201)

    async def reddit_fail(req: web.Request) -> web.Response:
        nonlocal reddit_hits
        reddit_hits += 1
        return web.Response(text="error", status=500)

    app = web.Application()
    app.router.add_post("/slack/chat.postMessage", slack_ok)
    app.router.add_post("/discord/channels/C_DEF/messages", discord_429_then_ok)
    app.router.add_post("/discord/channels/C_DEF/messages/msg1/threads", discord_thread)
    app.router.add_post("/reddit/api/submit", reddit_fail)
    server = await start_app(app)

    cfg = NotificationSettings(
        discord_enabled=True,
        discord_bot_token="fake_bot",
        discord_default_channel_id="C_DEF",
        slack_enabled=True,
        slack_bot_token="xoxb-fake",
        slack_channel="C1",
        reddit_enabled=True,
        reddit_subreddit="testsub",
        reddit_client_id="cid",
        reddit_client_secret="sec",
        reddit_username="u",
        reddit_password="p",
        reddit_outbox_dir=str(tmp_path / "reddit_outbox"),
        min_reddit_priority=AlertPriority.HIGH,
        max_retries=2,
        base_backoff_sec=0.05,
        worker_poll_sec=0.05,
    )

    repo = SQLiteRepository(str(tmp_path / "outbox.db"), backup_dir=str(tmp_path / "bkp"))
    discord_ad = DiscordAdapter(cfg, api_base=f"{server.http_url}/discord")
    discord_ad._channels_ready = True
    slack_ad = SlackAdapter(cfg, api_base=f"{server.http_url}/slack")
    reddit_ad = RedditAdapter(cfg, api_base=f"{server.http_url}/reddit")

    async def fake_oauth(_session):
        return "fake_tok"

    reddit_ad._oauth_token = fake_oauth  # type: ignore[method-assign]

    router = NotificationRouter(
        repo,
        cfg,
        providers={"discord": discord_ad, "slack": slack_ad, "reddit": reddit_ad},
    )
    router.start()
    try:
        evt = _sample_signal_event("sig:fault-iso")
        assert router.enqueue(evt) is True
        # Duplicate enqueue MUST be suppressed
        assert router.enqueue(evt) is False

        for _ in range(50):
            stats = repo.get_notification_stats()
            if (
                stats.get("slack", {}).get("DELIVERED") == 1
                and stats.get("discord", {}).get("DELIVERED") == 1
                and stats.get("reddit", {}).get("DEAD_LETTER") == 1
            ):
                break
            await asyncio.sleep(0.05)

        stats = repo.get_notification_stats()
        assert slack_hits == 1
        assert discord_hits == 2
        assert reddit_hits == 2
        assert stats["slack"][DeliveryStatus.DELIVERED.value] == 1
        assert stats["discord"][DeliveryStatus.DELIVERED.value] == 1
        assert stats["reddit"][DeliveryStatus.DEAD_LETTER.value] == 1
        # Local sanitized Markdown outbox file was still written even though Reddit HTTP failed
        assert list((tmp_path / "reddit_outbox").rglob("*.md"))
    finally:
        await router.stop()


def test_profit_scaling_lifecycle_cards_and_sanitization() -> None:
    from backend.notifications.design_system import sanitize_public_text
    from backend.notifications.formatters import (
        format_discord_payload,
        format_gchat_payload,
        format_reddit_payload,
        format_slack_payload,
    )

    assert "Risk-Free Stack" in sanitize_public_text("Risk-Free Stack #2 unlocked")
    assert "[REDACTED]" in sanitize_public_text("Guaranteed risk-free profit every day")

    tag = "[TEST / PRE-DEPLOY VERIFICATION]"
    events = [
        NotificationEvent(
            event_id="ev1", event_type=NotificationEventType.NEW_SIGNAL,
            priority=AlertPriority.HIGH, dedupe_key="d1", symbol="CRASH1000",
            market_category="crash_boom", channel_slug="crash-boom", signal_id="s1",
            payload={
                "symbol": "CRASH1000", "display_name": "Crash 1000", "direction": "BUY",
                "signal_type": "PB", "timeframe": "5M", "entry": 6000.0, "stop": 5985.0,
                "target": 6060.0, "rr": 4.0, "htf": "BULL", "regime": "TRENDING",
                "config_version": "validated_v3_gross", "max_stack": 2, "stack_trail_mode": "UNIFIED",
                "step1_trigger_r": 0.4, "step1_stop_r": -0.5, "breakeven_r": 0.4, "breakeven_offset_r": 0.05,
                "partial_r": 1.5, "partial_pct": 50.0, "trailing_mode": "ATR_CHANDELIER",
                "decimals": 2, "test_tag": tag,
            },
        ),
        NotificationEvent(
            event_id="ev2", event_type=NotificationEventType.STOP_UPDATED,
            priority=AlertPriority.HIGH, dedupe_key="d2", symbol="CRASH1000",
            market_category="crash_boom", channel_slug="crash-boom", signal_id="s1", position_id="p1",
            payload={
                "symbol": "CRASH1000", "direction": "BUY", "entry": 6000.0, "initial_stop": 5985.0,
                "old_stop": 5985.0, "current_stop": 5992.5, "current_price": 6006.0, "r_multiple": 0.40,
                "trailing_mode": "2-Step Defense", "is_step1_cut": True, "decimals": 2, "test_tag": tag,
            },
        ),
        NotificationEvent(
            event_id="ev3", event_type=NotificationEventType.BREAKEVEN_REACHED,
            priority=AlertPriority.HIGH, dedupe_key="d3", symbol="CRASH1000",
            market_category="crash_boom", channel_slug="crash-boom", signal_id="s1", position_id="p1",
            payload={
                "symbol": "CRASH1000", "direction": "BUY", "entry": 6000.0, "initial_stop": 5985.0,
                "current_stop": 6000.75, "current_price": 6006.5, "r_multiple": 0.43,
                "max_stack": 2, "stacking_unlocked": True, "decimals": 2, "test_tag": tag,
            },
        ),
        NotificationEvent(
            event_id="ev4", event_type=NotificationEventType.PARTIAL_PROFIT,
            priority=AlertPriority.HIGH, dedupe_key="d4", symbol="CRASH1000",
            market_category="crash_boom", channel_slug="crash-boom", signal_id="s1", position_id="p1",
            payload={
                "symbol": "CRASH1000", "direction": "BUY", "current_price": 6022.5, "current_stop": 6000.75,
                "r_multiple": 1.50, "mfe_r": 1.55, "partial_pct": 50.0, "remaining_size_pct": 50.0,
                "banked_r": 0.75, "trailing_mode": "ATR_CHANDELIER", "decimals": 2, "test_tag": tag,
            },
        ),
        NotificationEvent(
            event_id="ev5", event_type=NotificationEventType.STOP_UPDATED,
            priority=AlertPriority.HIGH, dedupe_key="d5", symbol="CRASH1000",
            market_category="crash_boom", channel_slug="crash-boom", signal_id="s1", position_id="p1",
            payload={
                "symbol": "CRASH1000", "direction": "BUY", "entry": 6000.0, "initial_stop": 5985.0,
                "old_stop": 6000.75, "current_stop": 6020.25, "current_price": 6035.0, "r_multiple": 2.33,
                "trailing_mode": "STEP_TRAIL", "decimals": 2, "test_tag": tag,
            },
        ),
        NotificationEvent(
            event_id="ev6", event_type=NotificationEventType.POSITION_ACTIVE,
            priority=AlertPriority.HIGH, dedupe_key="d6", symbol="CRASH1000",
            market_category="crash_boom", channel_slug="crash-boom", signal_id="s1", position_id="p2",
            payload={
                "symbol": "CRASH1000", "display_name": "Crash 1000", "direction": "BUY", "signal_type": "PB",
                "entry": 6020.0, "initial_stop": 6005.0, "current_price": 6021.0, "target": 6080.0,
                "r_multiple": 0.07, "remaining_size_pct": 100.0, "config_version": "validated_v3_gross",
                "stack_leg": 2, "max_stack": 2, "stack_trail_mode": "UNIFIED", "active_net_risk_r": 1.0,
                "decimals": 2, "test_tag": tag,
            },
        ),
        NotificationEvent(
            event_id="ev7", event_type=NotificationEventType.POSITION_CLOSED,
            priority=AlertPriority.HIGH, dedupe_key="d7", symbol="CRASH1000",
            market_category="crash_boom", channel_slug="crash-boom", signal_id="s1", position_id="p1",
            payload={
                "symbol": "CRASH1000", "display_name": "Crash 1000", "direction": "BUY",
                "entry": 6000.0, "current_price": 6051.0, "r_multiple": 2.45, "banked_r": 0.75,
                "mfe_r": 3.55, "mae_r": -0.22, "duration": "1h 18m", "outcome": "WIN",
                "exit_reason": "PROTECTED_STOP", "decimals": 2, "test_tag": tag,
            },
        ),
    ]

    for ev in events:
        _, d_body = format_discord_payload(ev)
        d_emb = d_body["embeds"][0]
        assert "[TEST]" in (d_emb.get("title", "") + d_emb.get("description", "") + d_emb.get("footer", {}).get("text", ""))
        s_text, s_blocks, _ = format_slack_payload(ev)
        assert "[TEST]" in s_text and len(s_blocks) == 3
        g_fb, g_cards = format_gchat_payload(ev)
        assert "[TEST]" in g_fb and len(g_cards[0]["card"]["sections"]) == 1
        r_title, r_body = format_reddit_payload(ev)
        assert "[TEST]" in r_body and r_title

    _, d_sig = format_discord_payload(events[0])
    assert "validated_v3_gross" in str(d_sig)
    assert "RISK CUT" in format_discord_payload(events[1])[1]["embeds"][0]["title"]
    assert "unlocked" in format_discord_payload(events[2])[1]["embeds"][0]["description"].lower()
    assert "Step Trail" in str(format_discord_payload(events[4])[1]["embeds"][0])
    assert "STACK #2/2" in format_discord_payload(events[5])[1]["embeds"][0]["title"]
    assert "Trail Stop Hit" in str(format_discord_payload(events[6])[1]["embeds"][0])
    titles = [format_discord_payload(ev)[1]["embeds"][0]["title"] for ev in events]
    assert len({t.split()[0] for t in titles}) == 7
    # Verify Slack emits 3-block rich_text_quote + 🏷️ CRASH1000 so my-reddit-app parses it natively
    _, s_sig_blocks, _ = format_slack_payload(events[0])
    assert s_sig_blocks[0]["type"] == "header"
    assert "(CRASH1000)" in s_sig_blocks[0]["text"]["text"]
    assert "🏷️ CRASH1000" in s_sig_blocks[2]["elements"][0]["text"]
    assert s_sig_blocks[1]["type"] == "rich_text"


async def test_slack_routes_to_discovered_market_channel(start_app) -> None:
    posted_channels: list[str] = []

    async def list_channels(req: web.Request) -> web.Response:
        return web.json_response({
            "ok": True,
            "channels": [
                {"id": "C_TRADING", "name": "trading"},
                {"id": "C_CRASH", "name": "crash-boom"},
                {"id": "C_METALS", "name": "metals-commodities"},
            ],
        })

    async def post_msg(req: web.Request) -> web.Response:
        body = await req.json()
        posted_channels.append(body["channel"])
        return web.json_response({"ok": True, "channel": body["channel"], "ts": "111.222"})

    app = web.Application()
    app.router.add_get("/conversations.list", list_channels)
    app.router.add_post("/chat.postMessage", post_msg)
    server = await start_app(app)

    cfg = NotificationSettings(slack_enabled=True, slack_bot_token="fake_tok", slack_channel="C_TRADING")
    ad = SlackAdapter(cfg, api_base=server.http_url)
    try:
        cb_evt = NotificationEvent(
            event_id="cb1", event_type=NotificationEventType.NEW_SIGNAL,
            priority=AlertPriority.HIGH, dedupe_key="d:cb1", symbol="CRASH1000",
            market_category="crash_boom", channel_slug="crash-boom", signal_id="s-cb1",
            payload={"symbol": "CRASH1000", "direction": "BUY", "entry": 6000.0, "stop": 5985.0, "target": 6060.0, "decimals": 2},
        )
        res_cb = await ad.deliver(cb_evt)
        assert res_cb.ok and res_cb.channel == "C_CRASH"

        metals_evt = _sample_signal_event("d:m1")
        res_m = await ad.deliver(metals_evt)
        assert res_m.ok and res_m.channel == "C_METALS"

        recap_evt = NotificationEvent(
            event_id="rc1", event_type=NotificationEventType.DAILY_RECAP,
            priority=AlertPriority.HIGH, dedupe_key="d:rc1", channel_slug="live-feed",
            payload={"net_r": 4.2, "win_rate": 60.0, "signals_count": 10, "closed_count": 8},
        )
        res_rc = await ad.deliver(recap_evt)
        assert res_rc.ok and res_rc.channel == "C_TRADING"
        assert posted_channels == ["C_CRASH", "C_METALS", "C_TRADING"]
    finally:
        await ad.close()


async def test_startup_verify_broadcast_runs_once_and_maps_discord_aliases(tmp_path: Path) -> None:
    from backend.application.runtime import PirateRuntime
    from backend.config.settings import AppSettings, StorageSettings

    cfg = NotificationSettings(
        discord_enabled=True,
        discord_bot_token="fake_bot",
        discord_default_channel_id="CH_LIVE",
        discord_channel_map={
            "live-feed": "CH_LIVE",
            "crash-indices": "CH_CRASH",
            "metals": "CH_METALS",
            "forex": "CH_FX",
            "crypto": "CH_CRYPTO",
            "indices": "CH_IDX",
            "baskets": "CH_BSK",
            "drift-switch": "CH_DS",
        },
        startup_verify_broadcast=True,
        startup_verify_once=True,
        startup_verify_delay_sec=0.0,
    )
    ad = DiscordAdapter(cfg)
    try:
        assert ad.channel_ids["crash-boom"] == "CH_CRASH"
        assert ad.channel_ids["forex-majors"] == "CH_FX"
        assert ad.channel_ids["forex-minors"] == "CH_FX"
        assert ad.channel_ids["fx-baskets"] == "CH_BSK"
        assert ad.channel_ids["crypto-signals"] == "CH_CRYPTO"
        assert ad.channel_ids["stock-indices"] == "CH_IDX"
        assert ad.channel_ids["daily-reset"] == "CH_DS"
    finally:
        await ad.close()

    settings = AppSettings(
        active_profile="validated_v3_gross",
        storage=StorageSettings(
            sqlite_path=str(tmp_path / "boot_verify.db"),
            backup_dir=str(tmp_path / "bkp"),
        ),
        notifications=cfg,
    )
    rt = PirateRuntime(settings)
    rt.notif_router.providers = {"discord": DiscordAdapter(cfg)}
    rt.notif_router.providers["discord"]._channels_ready = True  # type: ignore[attr-defined]
    try:
        first = await rt._run_startup_verification(thread_wait_sec=0.0, reply_pace_sec=0.0)
        assert first == 9
        assert rt.repo.get_preference("startup_verify_completed") is True
        second = await rt._run_startup_verification(thread_wait_sec=0.0, reply_pace_sec=0.0)
        assert second == 0
    finally:
        await rt.notif_router.stop()


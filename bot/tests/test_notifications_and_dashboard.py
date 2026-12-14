"""Tests for AlertPriority router, Slack message templates, Reddit sanitizer, and Terminal Dashboard."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from bot.config.settings import ManagementSettings, NotificationSettings, SymbolProfile
from bot.core.enums import (
    AlertPriority,
    ExitReason,
    ManagementAction,
    ManagementPolicy,
    MarketRegime,
    MomentumState,
    RiskLevel,
    SignalType,
    SqueezeState,
    TradeDirection,
    TradeStage,
)
from bot.core.models import (
    ClosedTrade,
    ManagementDecision,
    ManagementEvent,
    Position,
    RiskState,
    TradeSignal,
)
from bot.dashboard.terminal import DashboardState, TerminalDashboard
from bot.notifications.formatter import (
    build_management_comment_bundle,
    build_position_warning_comment_bundle,
    build_trade_closed_comment_bundle,
    build_trade_opened_bundle,
)
from bot.notifications.reddit import RedditPublisher, sanitize_public_text
from bot.notifications.router import NotificationRouter
from bot.notifications.slack import SlackNotifier
from bot.tests.conftest import make_market_state


def test_reddit_sanitizer_strips_secrets_balances_and_guarantees() -> None:
    unsafe = (
        "token=my_secret_123 xoxb-12345-abcde account balance: $12,345.67 "
        "This setup guarantees profit every single day!"
    )
    cleaned = sanitize_public_text(unsafe)
    assert "my_secret_123" not in cleaned
    assert "xoxb-12345" not in cleaned
    assert "12,345.67" not in cleaned
    assert "guarantees profit" not in cleaned.lower()


@pytest.mark.asyncio
async def test_notification_priority_cooldown_and_formatters(tmp_path) -> None:
    cfg = NotificationSettings(
        slack_enabled=False,
        reddit_enabled=False,
        reddit_outbox_dir=str(tmp_path / "reddit"),
        min_slack_priority=AlertPriority.NOTICE,
        min_reddit_priority=AlertPriority.NOTICE,
    )
    router = NotificationRouter(cfg, cooldown_sec=60.0)

    # INFO filtered out by min priority
    r_info = await router.notify(
        dedupe_key="state:R_100",
        priority=AlertPriority.INFO,
        slack_text="routine state",
    )
    assert len(router.slack.sent_messages) == 0
    assert r_info["filtered"] is False

    # NOTICE accepted once, duplicate suppressed by cooldown
    now = datetime(2026, 1, 1, tzinfo=UTC)
    sig = TradeSignal(
        signal_id="s1",
        symbol="R_100",
        direction=TradeDirection.BUY,
        signal_type=SignalType.NEW_OPPORTUNITY,
        squeeze_state=SqueezeState.SQUEEZE_OFF,
        momentum_state=MomentumState.STRONG_BULLISH,
        momentum_strength=0.82,
        confidence=0.76,
        regime=MarketRegime.EXPANSION_TREND,
        timestamp=now,
        timeframe_sec=900,
        entry_price=100.0,
        suggested_stop=98.0,
        initial_risk_distance=2.0,
    )
    msg = SlackNotifier.format_signal(sig)
    assert "NEW TRADE OPPORTUNITY" in msg

    await router.notify(dedupe_key="sig:R_100", priority=AlertPriority.NOTICE, slack_text=msg)
    dup = await router.notify(dedupe_key="sig:R_100", priority=AlertPriority.NOTICE, slack_text=msg)
    assert dup["filtered"] is True
    assert len(router.slack.sent_messages) == 1

    # CRITICAL bypasses cooldown
    rs = RiskState(RiskLevel.HALTED, 9500.0, 10000.0, -500.0, 0.05, 5, 0, 0.0, False, ("max_daily_loss",))
    await router.notify(
        dedupe_key="sig:R_100",
        priority=AlertPriority.CRITICAL,
        slack_text=SlackNotifier.format_risk_alert(rs, 0.05),
    )
    assert len(router.slack.sent_messages) == 2

    # Reddit educational recap writes sanitized markdown preview
    ct = ClosedTrade(
        trade_id="T-9",
        timestamp=now,
        closed_at=now,
        symbol="R_100",
        direction=TradeDirection.BUY,
        entry=100.0,
        initial_risk=100.0,
        initial_stop=98.0,
        final_stop=101.0,
        exit=102.5,
        exit_reason=ExitReason.TRAILING_STOP,
        duration_sec=900.0,
        bars_held=4,
        pnl=125.0,
        r_multiple=1.25,
        mfe=1.50,
        mae=-0.10,
        highest_profit=150.0,
        lowest_drawdown=-10.0,
        squeeze_state_at_entry="SQUEEZE_OFF",
        squeeze_state_at_exit="SQUEEZE_OFF",
        momentum_at_entry=1.5,
        momentum_at_exit=0.8,
        policy=ManagementPolicy.DYNAMIC_MANAGEMENT,
        management_actions=("MOVE_TO_BREAKEVEN", "TRAIL"),
        entry_quality="GOOD_ENTRY",
        management_quality="WELL_MANAGED",
        attribution_summary="Clean trend follow-through",
    )
    title, body = RedditPublisher.build_trade_recap_post(ct)
    await router.notify(dedupe_key="red:T-9", priority=AlertPriority.NOTICE, reddit_post=(title, body))
    assert (tmp_path / "reddit" / "reddit_0001.md").exists()


def test_terminal_dashboard_renders_cleanly() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    pos = Position(
        trade_id="T-DASH",
        idempotency_key="kdash",
        symbol="R_100",
        direction=TradeDirection.BUY,
        stage=TradeStage.TRAILING,
        entry_price=100.0,
        current_price=103.0,
        initial_stop=98.0,
        current_stop=101.5,
        take_profit=None,
        stake=100.0,
        remaining_fraction=1.0,
        multiplier=20.0,
        initial_risk_amount=100.0,
        initial_risk_distance=2.0,
        opened_at=now,
        last_updated_at=now,
    )
    dash = TerminalDashboard()
    rendered = dash.render_text(
        DashboardState(
            api_connected=True,
            engine_status="RUNNING",
            mode="PAPER_TRADING",
            market_states={"R_100": make_market_state(close=103.0)},
            open_positions=[pos],
            risk_state=RiskState(RiskLevel.NORMAL, 10150.0, 10150.0, 150.0, 0.0, 0, 1, 0.01, True),
            latest_action="TRAIL",
            latest_reason="strong_trend_continuation",
            daily_pnl_r=1.5,
        )
    )
    assert "GLVNS SQUEEZE TRADE MANAGEMENT ENGINE" in rendered
    assert "R_100" in rendered
    assert "TRAIL" in rendered


@pytest.mark.asyncio
async def test_rich_glvnsorg_card_and_threaded_comments(tmp_path) -> None:
    now = datetime(2026, 1, 1, 13, 15, tzinfo=UTC)
    profile = SymbolProfile(symbol="R_100", description="Volatility 100 Index", slack_channel="C0CJWBD99QD")
    mgmt_cfg = ManagementSettings()
    ms = make_market_state(close=1653.50, val=7.1658, prev_val=3.8587, sqz_fired=True)
    sig = TradeSignal(
        signal_id="sig-rich-1",
        symbol="R_100",
        direction=TradeDirection.BUY,
        signal_type=SignalType.NEW_OPPORTUNITY,
        squeeze_state=SqueezeState.SQUEEZE_OFF,
        momentum_state=MomentumState.STRONG_BULLISH,
        momentum_strength=0.82,
        confidence=0.78,
        regime=MarketRegime.EXPANSION_TREND,
        timestamp=now,
        timeframe_sec=300,
        entry_price=1653.50,
        suggested_stop=1622.00,
        initial_risk_distance=31.50,
        reasons=("squeeze_release_bar", "strong_aligned_momentum"),
    )
    pos = Position(
        trade_id="TRD-RICH1",
        idempotency_key="idem-rich",
        symbol="R_100",
        direction=TradeDirection.BUY,
        stage=TradeStage.ENTERED,
        entry_price=1653.50,
        current_price=1653.50,
        initial_stop=1622.00,
        current_stop=1622.00,
        take_profit=None,
        stake=100.0,
        remaining_fraction=1.0,
        multiplier=20.0,
        initial_risk_amount=100.0,
        initial_risk_distance=31.50,
        opened_at=now,
        last_updated_at=now,
        bars_held=12,
    )

    bundle = build_trade_opened_bundle(pos, sig, ms, profile, mgmt_cfg, risk_pct=0.01)
    assert bundle.title == "🟢 LONG · Volatility 100 Index (R_100) · M5 · 🔥 B+"
    md = bundle.reddit_markdown
    assert md.startswith("### 🟢 LONG — Volatility 100 Index (`R_100`)")
    assert "> **Targets (Est.)**" in md
    assert "> 🎯 **TP3** · `1,716.50` · `+2.0R` (+3.81%)" in md
    assert "> **📍 ENTRY · `1,653.50`** · Market" in md
    assert "> 🛑 **STOP** · `1,622.00` · `-1.0R` (-1.91%)" in md
    assert md.index("**TP3**") < md.index("**TP2**") < md.index("**TP1**") < md.index("ENTRY") < md.index("**STOP**")
    assert "**R:R `1:2.0`**" in md
    assert "**Stage:** **Entry** › BE › Lock › Trail › Exit" in md
    assert "Est. targets" in md
    for forbidden_fmt in ("BUY · LONG", "SELL · SHORT", "|---", "|:--", "Scalp Readout", "Why This Setup", "Track Record", "> 💡", "```", "🟥", "▰", "▓", "▒", "█", "▕", "╭"):
        assert forbidden_fmt not in md
    assert "[REDACTED]" not in md
    assert bundle.slack_color == "#00D68F"
    assert bundle.slack_blocks[0]["type"] == "header"
    assert len(bundle.slack_blocks[0]["text"]["text"]) <= 150
    assert bundle.slack_blocks[0]["text"]["text"].startswith("LONG ·")
    assert bundle.slack_blocks[1]["type"] == "rich_text"
    assert [el["type"] for el in bundle.slack_blocks[1]["elements"]] == ["rich_text_section", "rich_text_quote"]
    assert all(b["type"] not in ("table", "rich_text_preformatted") for b in bundle.slack_blocks)
    assert "BUY · LONG" not in bundle.slack_text
    assert len(bundle.slack_blocks) == 3

    router = NotificationRouter(
        NotificationSettings(slack_enabled=False, reddit_enabled=False, reddit_outbox_dir=str(tmp_path / "reddit"))
    )
    await router.notify_trade_opened(
        trade_id=pos.trade_id,
        channel=profile.slack_channel,
        slack_text=bundle.slack_text,
        slack_blocks=bundle.slack_blocks,
        reddit_title=bundle.title,
        reddit_body=bundle.reddit_markdown,
        reddit_flair=profile.reddit_flair,
    )

    dec = ManagementDecision(
        action=ManagementAction.TRAIL,
        reason="profit_lock_and_trail",
        confidence=0.84,
        risk_state="NORMAL",
        target_stage=TradeStage.TRAILING,
        new_stop_price=1672.16,
        timestamp=now,
    )
    ev = ManagementEvent(
        event_id="ev-rich-1",
        trade_id=pos.trade_id,
        timestamp=now,
        stage_before=TradeStage.PROFIT_PROTECTION,
        stage_after=TradeStage.TRAILING,
        decision=dec,
        current_price=1691.78,
        unrealized_pnl=121.5,
        unrealized_r=1.22,
        mfe_r=1.30,
        mae_r=-0.10,
    )
    mgmt_bundle = build_management_comment_bundle(pos, ev, ms, profile, prev_stop=1653.50)
    assert "📐 TRAILING STOP MOVED" in mgmt_bundle.reddit_markdown
    assert "💚 Protected" in mgmt_bundle.reddit_markdown
    assert "Entry › BE › Lock › **Trail** › Exit" in mgmt_bundle.reddit_markdown
    assert mgmt_bundle.slack_color == "#10B981"
    assert "`1,653.50` ➜ **`1,672.16`**" in mgmt_bundle.reddit_markdown
    assert "1h 00m" in mgmt_bundle.reddit_markdown
    for forbidden_fmt in ("|---", "|:--", "BUY · LONG", "▰", "▓", "▕", "> 💡"):
        assert forbidden_fmt not in mgmt_bundle.reddit_markdown
    assert mgmt_bundle.slack_blocks[0]["type"] == "rich_text"
    assert [el["type"] for el in mgmt_bundle.slack_blocks[0]["elements"]] == ["rich_text_section", "rich_text_quote"]
    assert len(mgmt_bundle.slack_blocks) == 2

    await router.notify_trade_comment(
        dedupe_key="mgmt:TRD-RICH1:trail:12",
        trade_id=pos.trade_id,
        priority=AlertPriority.NOTICE,
        channel=profile.slack_channel,
        thread_ts="1795543168.175089",
        slack_text=mgmt_bundle.slack_text,
        slack_blocks=mgmt_bundle.slack_blocks,
        reddit_post_id=None,
        reddit_comment_body=mgmt_bundle.reddit_markdown,
        label="trail",
    )

    ct = ClosedTrade(
        trade_id=pos.trade_id,
        timestamp=now,
        closed_at=now,
        symbol="R_100",
        direction=TradeDirection.BUY,
        entry=1653.50,
        initial_risk=100.0,
        initial_stop=1622.00,
        final_stop=1707.52,
        exit=1707.52,
        exit_reason=ExitReason.TRAILING_STOP,
        duration_sec=14400.0,
        bars_held=16,
        pnl=171.49,
        r_multiple=1.71,
        mfe=2.10,
        mae=-0.10,
        highest_profit=210.0,
        lowest_drawdown=-10.0,
        squeeze_state_at_entry="SQUEEZE_OFF",
        squeeze_state_at_exit="SQUEEZE_OFF",
        momentum_at_entry=7.16,
        momentum_at_exit=2.10,
        policy=ManagementPolicy.DYNAMIC_MANAGEMENT,
        management_actions=("MOVE_TO_BREAKEVEN", "TRAIL"),
        entry_quality="GOOD_ENTRY",
        management_quality="WELL_MANAGED",
        attribution_summary="GOOD_ENTRY | WELL_MANAGED",
    )
    close_bundle = build_trade_closed_comment_bundle(ct, ms, profile)
    assert "🏆 WIN · +1.71R" in close_bundle.reddit_markdown
    assert "📐 Trailing stop hit" in close_bundle.reddit_markdown
    assert "Entry › BE › Lock › Trail › **Exit**" in close_bundle.reddit_markdown
    assert "peak capture" in close_bundle.reddit_markdown
    assert close_bundle.slack_color == "#F5B700"
    for forbidden_fmt in ("|---", "|:--", "BUY · LONG", "▰", "▓", "▕", "> 💡"):
        assert forbidden_fmt not in close_bundle.reddit_markdown
    assert close_bundle.slack_blocks[0]["type"] == "rich_text"
    assert [el["type"] for el in close_bundle.slack_blocks[0]["elements"]] == ["rich_text_section", "rich_text_quote"]
    assert len(close_bundle.slack_blocks) == 2
    await router.notify_trade_comment(
        dedupe_key="close:TRD-RICH1",
        trade_id=pos.trade_id,
        priority=AlertPriority.NOTICE,
        channel=profile.slack_channel,
        thread_ts="1795543168.175089",
        slack_text=close_bundle.slack_text,
        slack_blocks=close_bundle.slack_blocks,
        reddit_post_id=None,
        reddit_comment_body=close_bundle.reddit_markdown,
        label="closed",
        reply_broadcast=True,
    )

    t_dir = tmp_path / "reddit" / "TRD-RICH1"
    assert (t_dir / "00_post.md").exists()
    assert (t_dir / "01_comment_trail.md").exists()
    assert (t_dir / "02_comment_closed.md").exists()
    assert "Trailing stop hit" in (t_dir / "thread_preview.md").read_text(encoding="utf-8")
    assert router.slack.sent_messages[-1]["thread_ts"] == "1795543168.175089"
    assert router.slack.sent_messages[-1]["reply_broadcast"] is True
    assert router.slack.sent_messages[-1]["blocks"] is not None


def test_noise_suppression_settings_defaults() -> None:
    cfg = NotificationSettings()
    assert cfg.send_market_pulses is False
    assert cfg.send_unentered_analysis_signals is False
    assert cfg.min_stop_change_r_for_alert == 0.25
    assert cfg.min_tighten_change_r_for_alert == 0.10
    assert cfg.broadcast_management_updates is True
    assert cfg.notify_thesis_warnings is True
    assert cfg.thesis_warning_escalation_only is True
    assert cfg.drawdown_warning_levels_r == [-0.50, -0.75]


@pytest.mark.asyncio
async def test_warning_comment_bundle_and_alert_mention(tmp_path) -> None:
    now = datetime(2026, 1, 1, 13, 15, tzinfo=UTC)
    profile = SymbolProfile(symbol="R_100", description="Volatility 100 Index", slack_channel="C0CJWBD99QD")
    ms = make_market_state(close=98.9, val=-0.6, prev_val=-0.2, momentum_state=MomentumState.WEAK_BEARISH)
    pos = Position(
        trade_id="TRD-WARN-1",
        idempotency_key="idem-warn-1",
        symbol="R_100",
        direction=TradeDirection.BUY,
        stage=TradeStage.INITIAL_PROTECTION,
        entry_price=100.0,
        current_price=98.9,
        initial_stop=98.0,
        current_stop=98.0,
        take_profit=None,
        stake=100.0,
        remaining_fraction=1.0,
        multiplier=20.0,
        initial_risk_amount=100.0,
        initial_risk_distance=2.0,
        opened_at=now,
        last_updated_at=now,
        bars_held=3,
        mfe_r=0.20,
        mae_r=-0.55,
    )
    bundle = build_position_warning_comment_bundle(
        pos,
        ms,
        profile,
        warning_kind="DRAWDOWN_WARNING",
        headline="⚠️ RISK WARNING · DRAWDOWN",
        note="Position moved against entry. Watch protective stop and momentum closely.",
    )
    assert bundle.slack_blocks[0]["type"] == "rich_text"
    warn_rt_text = str(bundle.slack_blocks[0])
    assert "⚠️ RISK WARNING · DRAWDOWN" in warn_rt_text
    assert "Pressure" in warn_rt_text
    assert all(b["type"] != "table" for b in bundle.slack_blocks)
    assert "⚠️ RISK WARNING · DRAWDOWN" in bundle.reddit_markdown
    assert "> **Protective SL:**" in bundle.reddit_markdown
    for forbidden_fmt in ("|---", "|:--", "▓", "▰", "BUY · LONG", "> 💡"):
        assert forbidden_fmt not in bundle.reddit_markdown
    combined_text = (
        bundle.slack_text
        + "\n"
        + bundle.reddit_markdown
        + "\n"
        + str(bundle.slack_blocks)
    ).lower()
    for forbidden in ("stop loss", "closed", "stop hit"):
        assert forbidden not in combined_text

    router = NotificationRouter(
        NotificationSettings(
            slack_enabled=False,
            reddit_enabled=False,
            reddit_outbox_dir=str(tmp_path / "reddit"),
            slack_alert_mention="<!here>",
            reddit_alert_mention="u/Gelvinus",
        )
    )
    await router.notify_trade_comment(
        dedupe_key="warn:TRD-WARN-1:dd:-0.50",
        trade_id=pos.trade_id,
        priority=AlertPriority.WARNING,
        channel=profile.slack_channel,
        thread_ts="1795543168.175089",
        slack_text=bundle.slack_text,
        slack_blocks=bundle.slack_blocks,
        reddit_post_id=None,
        reddit_comment_body=bundle.reddit_markdown,
        label="risk_warning",
        reply_broadcast=True,
    )
    sent_warn = router.slack.sent_messages[-1]
    assert sent_warn["text"].startswith("<!here> ")
    assert sent_warn["reply_broadcast"] is True
    assert sent_warn["blocks"][0]["type"] == "rich_text"
    assert sent_warn["blocks"][-1]["type"] == "context"
    assert "<!here>" in sent_warn["blocks"][-1]["elements"][0]["text"]

    await router.notify_trade_comment(
        dedupe_key="mgmt:TRD-WARN-1:be",
        trade_id=pos.trade_id,
        priority=AlertPriority.NOTICE,
        channel=profile.slack_channel,
        thread_ts="1795543168.175089",
        slack_text="🛡️ BREAKEVEN SECURED · R_100",
        slack_blocks=[{"type": "section", "text": {"type": "mrkdwn", "text": "*🛡️ BREAKEVEN SECURED*"}}],
        reddit_post_id=None,
        reddit_comment_body="Breakeven secured",
        label="move_to_breakeven",
        reply_broadcast=True,
    )
    sent_notice = router.slack.sent_messages[-1]
    assert "<!here>" not in sent_notice["text"]
    assert len(sent_notice["blocks"]) == 1

    warn_comment = (tmp_path / "reddit" / "TRD-WARN-1" / "01_comment_risk_warning.md").read_text(encoding="utf-8")
    notice_comment = (tmp_path / "reddit" / "TRD-WARN-1" / "02_comment_move_to_breakeven.md").read_text(encoding="utf-8")
    assert "🔔 *Alert:* u/Gelvinus" in warn_comment
    assert "🔔 *Alert:* u/Gelvinus" in notice_comment


def test_volatility_1s_vs_standard_index_disambiguation() -> None:
    now = datetime(2026, 1, 1, 14, 0, tzinfo=UTC)
    prof_1s = SymbolProfile(symbol="1HZ15V", description="Volatility 15 Index")
    ms_1s = make_market_state(symbol="1HZ15V", close=2450.0, val=1.8, prev_val=1.2)
    sig_1s = TradeSignal(
        signal_id="sig-1hz15v",
        symbol="1HZ15V",
        direction=TradeDirection.BUY,
        signal_type=SignalType.NEW_OPPORTUNITY,
        squeeze_state=SqueezeState.SQUEEZE_OFF,
        momentum_state=MomentumState.STRONG_BULLISH,
        momentum_strength=0.8,
        confidence=0.82,
        regime=MarketRegime.EXPANSION_TREND,
        timestamp=now,
        timeframe_sec=900,
        entry_price=2450.0,
        suggested_stop=2430.0,
        initial_risk_distance=20.0,
    )
    pos_1s = Position(
        trade_id="TRD-1HZ15V",
        idempotency_key="idem-1hz15v",
        symbol="1HZ15V",
        direction=TradeDirection.BUY,
        stage=TradeStage.ENTERED,
        entry_price=2450.0,
        current_price=2450.0,
        initial_stop=2430.0,
        current_stop=2430.0,
        take_profit=None,
        stake=100.0,
        remaining_fraction=1.0,
        multiplier=40.0,
        initial_risk_amount=100.0,
        initial_risk_distance=20.0,
        opened_at=now,
        last_updated_at=now,
    )
    opened = build_trade_opened_bundle(pos_1s, sig_1s, ms_1s, prof_1s, ManagementSettings(), risk_pct=0.01)
    assert "Volatility 15 (1s) Index (1HZ15V)" in opened.title
    assert "Volatility 15 (1s) Index (1HZ15V)" in opened.slack_blocks[0]["text"]["text"]
    assert "Volatility 15 (1s) Index (1HZ15V)" in opened.slack_text

    warn = build_position_warning_comment_bundle(
        pos_1s,
        ms_1s,
        prof_1s,
        warning_kind="MOMENTUM_WEAKENING",
        headline="🟡 TREND WEAKENING · MOMENTUM FADING",
        note="Histogram shifted from bright to dark.",
    )
    assert "Volatility 15 (1s) Index (`1HZ15V`)" in warn.reddit_markdown
    assert "Volatility 15 (1s) Index (1HZ15V)" in warn.slack_text


def test_explicit_tp_vs_dynamic_est_tp_and_concise_surfaces() -> None:
    now = datetime(2026, 1, 1, 15, 0, tzinfo=UTC)
    profile = SymbolProfile(symbol="frxEURUSD", description="EUR/USD", primary_timeframe=300)
    ms = make_market_state(symbol="frxEURUSD", close=1.0845, val=0.5, prev_val=0.2)
    sig_no_conf = TradeSignal(
        signal_id="sig-fx-1",
        symbol="frxEURUSD",
        direction=TradeDirection.BUY,
        signal_type=SignalType.NEW_OPPORTUNITY,
        squeeze_state=SqueezeState.SQUEEZE_OFF,
        momentum_state=MomentumState.STRONG_BULLISH,
        momentum_strength=0.75,
        confidence=0.0,
        regime=MarketRegime.EXPANSION_TREND,
        timestamp=now,
        timeframe_sec=300,
        entry_price=1.0845,
        suggested_stop=1.0825,
        initial_risk_distance=0.0020,
    )
    pos_explicit_tp = Position(
        trade_id="TRD-FX-1",
        idempotency_key="idem-fx-1",
        symbol="frxEURUSD",
        direction=TradeDirection.BUY,
        stage=TradeStage.ENTERED,
        entry_price=1.0845,
        current_price=1.0845,
        initial_stop=1.0825,
        current_stop=1.0825,
        take_profit=1.0885,
        stake=100.0,
        remaining_fraction=1.0,
        multiplier=100.0,
        initial_risk_amount=100.0,
        initial_risk_distance=0.0020,
        opened_at=now,
        last_updated_at=now,
    )
    bundle = build_trade_opened_bundle(pos_explicit_tp, sig_no_conf, ms, profile, ManagementSettings(), risk_pct=0.01)
    assert "`1.08850`" not in bundle.reddit_markdown
    assert "> 🎯 **TARGET** · `1.0885` · `+2.0R` (+0.37%)" in bundle.reddit_markdown
    assert "**R:R `1:2.0`**" in bundle.reddit_markdown
    assert "Fixed target" in bundle.reddit_markdown
    assert "TP3" not in bundle.reddit_markdown
    assert "Est. targets" not in bundle.reddit_markdown
    assert "Signal Strength" not in bundle.reddit_markdown
    assert "▰" not in bundle.reddit_markdown
    assert "|---" not in bundle.reddit_markdown

    sig_msg = SlackNotifier.format_signal(
        TradeSignal(
            signal_id="sig-fx-2",
            symbol="frxEURUSD",
            direction=TradeDirection.SELL,
            signal_type=SignalType.NEW_OPPORTUNITY,
            squeeze_state=SqueezeState.SQUEEZE_OFF,
            momentum_state=MomentumState.STRONG_BEARISH,
            momentum_strength=0.80,
            confidence=0.84,
            regime=MarketRegime.EXPANSION_TREND,
            timestamp=now,
            timeframe_sec=900,
            entry_price=1.0845,
            suggested_stop=1.0865,
            initial_risk_distance=0.0020,
        )
    )
    assert "SHORT" in sig_msg and "SELL · SHORT" not in sig_msg
    assert "M15" in sig_msg
    assert "Est. Take Profit" in sig_msg
    assert "Squeeze:" not in sig_msg

    ct = ClosedTrade(
        trade_id="TRD-FX-1",
        timestamp=now,
        closed_at=now,
        symbol="frxEURUSD",
        direction=TradeDirection.BUY,
        entry=1.0845,
        initial_risk=100.0,
        initial_stop=1.0825,
        final_stop=1.0885,
        exit=1.0885,
        exit_reason=ExitReason.TAKE_PROFIT,
        duration_sec=1200.0,
        bars_held=4,
        pnl=200.0,
        r_multiple=2.0,
        mfe=2.0,
        mae=-0.1,
        highest_profit=200.0,
        lowest_drawdown=-10.0,
        squeeze_state_at_entry="SQUEEZE_OFF",
        squeeze_state_at_exit="SQUEEZE_OFF",
        momentum_at_entry=0.5,
        momentum_at_exit=0.8,
        policy=ManagementPolicy.DYNAMIC_MANAGEMENT,
    )
    recap_title, recap_body = RedditPublisher.build_trade_recap_post(ct)
    assert "LONG" in recap_title and "BUY · LONG" not in recap_title
    assert "|---" not in recap_body
    assert "WHAT HAPPENED" not in recap_body

    pulse_title, pulse_body = RedditPublisher.build_market_pulse_post({"frxEURUSD": ms})
    assert "Market Pulse" in pulse_title
    assert "|---" not in pulse_body
    assert "WHAT HAPPENED" not in pulse_body

    # Mirrored SHORT verification (STOP above ENTRY above TP1..TP3)
    short_sig = TradeSignal(
        signal_id="sig-short-1",
        symbol="frxEURUSD",
        direction=TradeDirection.SELL,
        signal_type=SignalType.NEW_OPPORTUNITY,
        squeeze_state=SqueezeState.SQUEEZE_OFF,
        momentum_state=MomentumState.STRONG_BEARISH,
        momentum_strength=0.81,
        confidence=0.84,
        regime=MarketRegime.EXPANSION_TREND,
        timestamp=now,
        timeframe_sec=900,
        entry_price=1.0845,
        suggested_stop=1.0865,
        initial_risk_distance=0.0020,
    )
    short_pos = Position(
        trade_id="TRD-SHORT-1",
        idempotency_key="idem-short-1",
        symbol="frxEURUSD",
        direction=TradeDirection.SELL,
        stage=TradeStage.ENTERED,
        entry_price=1.0845,
        current_price=1.0845,
        initial_stop=1.0865,
        current_stop=1.0865,
        take_profit=None,
        stake=100.0,
        remaining_fraction=1.0,
        multiplier=100.0,
        initial_risk_amount=100.0,
        initial_risk_distance=0.0020,
        opened_at=now,
        last_updated_at=now,
    )
    short_bundle = build_trade_opened_bundle(short_pos, short_sig, ms, profile, ManagementSettings(), risk_pct=0.01)
    assert short_bundle.slack_color == "#FF4D6A"
    s_md = short_bundle.reddit_markdown
    assert s_md.startswith("### 🔴 SHORT — EUR/USD (`frxEURUSD`)")
    assert "SELL · SHORT" not in s_md
    assert s_md.index("**STOP**") < s_md.index("ENTRY") < s_md.index("**TP1**") < s_md.index("**TP2**") < s_md.index("**TP3**")
    s_quote = str(short_bundle.slack_blocks[1])
    assert "TP1" in s_quote and "STOP" in s_quote and "ENTRY" in s_quote


def test_stoat_bundles_and_sanitizer() -> None:
    now = datetime(2026, 1, 1, 13, 15, tzinfo=UTC)
    profile = SymbolProfile(
        symbol="R_100",
        description="Volatility 100 Index",
        slack_channel="C0CJWBD99QD",
        stoat_channel="01M9TZ98SDBGMDTWPGQX6BQXJ8",
        stoat_channel_key="volatility-indices",
    )
    ms = make_market_state(close=1653.50, val=7.1658, prev_val=3.8587, sqz_fired=True)
    sig = TradeSignal(
        signal_id="sig-stoat-1",
        symbol="R_100",
        direction=TradeDirection.BUY,
        signal_type=SignalType.NEW_OPPORTUNITY,
        squeeze_state=SqueezeState.SQUEEZE_OFF,
        momentum_state=MomentumState.STRONG_BULLISH,
        momentum_strength=0.82,
        confidence=0.78,
        regime=MarketRegime.EXPANSION_TREND,
        timestamp=now,
        timeframe_sec=300,
        entry_price=1653.50,
        suggested_stop=1622.00,
        initial_risk_distance=31.50,
    )
    pos = Position(
        trade_id="TRD-STOAT1",
        idempotency_key="idem-stoat-1",
        symbol="R_100",
        direction=TradeDirection.BUY,
        stage=TradeStage.ENTERED,
        entry_price=1653.50,
        current_price=1653.50,
        initial_stop=1622.00,
        current_stop=1622.00,
        take_profit=None,
        stake=100.0,
        remaining_fraction=1.0,
        multiplier=20.0,
        initial_risk_amount=100.0,
        initial_risk_distance=31.50,
        opened_at=now,
        last_updated_at=now,
        bars_held=4,
    )
    opened = build_trade_opened_bundle(pos, sig, ms, profile, ManagementSettings(), risk_pct=0.01)
    assert "LONG" in opened.stoat_content
    assert len(opened.stoat_embeds) == 1
    emb = opened.stoat_embeds[0]
    assert emb["colour"] == "#00D68F"
    assert "type" not in emb
    assert "^(" not in emb["description"]
    assert "|---" not in emb["description"]
    assert "TRD-STOAT1" in emb["description"]

    dec = ManagementDecision(
        action=ManagementAction.MOVE_TO_BREAKEVEN,
        reason="breakeven_protection",
        confidence=0.85,
        risk_state="NORMAL",
        target_stage=TradeStage.PROFITABLE,
        new_stop_price=1655.08,
        timestamp=now,
    )
    ev = ManagementEvent(
        event_id="ev-stoat-1",
        trade_id=pos.trade_id,
        timestamp=now,
        stage_before=TradeStage.ENTERED,
        stage_after=TradeStage.PROFITABLE,
        decision=dec,
        current_price=1670.00,
        unrealized_pnl=52.0,
        unrealized_r=0.52,
        mfe_r=0.60,
        mae_r=-0.05,
    )
    mgmt = build_management_comment_bundle(pos, ev, ms, profile, prev_stop=1622.00)
    assert "BREAKEVEN SECURED" in mgmt.stoat_content
    assert mgmt.stoat_embeds[0]["colour"] == mgmt.slack_color == "#10B981"

    warn = build_position_warning_comment_bundle(
        pos,
        ms,
        profile,
        warning_kind="DRAWDOWN_WARNING",
        headline="⚠️ RISK WARNING · DRAWDOWN",
        note="Drawdown check",
    )
    warn_text = (warn.stoat_content + "\n" + str(warn.stoat_embeds)).lower()
    for forbidden in ("stop loss", "closed", "stop hit"):
        assert forbidden not in warn_text

    ct = ClosedTrade(
        trade_id=pos.trade_id,
        timestamp=now,
        closed_at=now,
        symbol="R_100",
        direction=TradeDirection.BUY,
        entry=1653.50,
        initial_risk=100.0,
        initial_stop=1622.00,
        final_stop=1700.00,
        exit=1700.00,
        exit_reason=ExitReason.TRAILING_STOP,
        duration_sec=1200.0,
        bars_held=4,
        pnl=147.6,
        r_multiple=1.48,
        mfe=1.70,
        mae=-0.05,
        highest_profit=170.0,
        lowest_drawdown=-5.0,
        squeeze_state_at_entry="SQUEEZE_OFF",
        squeeze_state_at_exit="SQUEEZE_OFF",
        momentum_at_entry=7.16,
        momentum_at_exit=2.10,
        policy=ManagementPolicy.DYNAMIC_MANAGEMENT,
    )
    closed_b = build_trade_closed_comment_bundle(ct, ms, profile)
    assert "WIN · +1.48R" in closed_b.stoat_content
    assert closed_b.stoat_embeds[0]["colour"] == "#F5B700"

    cleaned = sanitize_public_text("Leaked webhook https://api.stoat.chat/webhooks/01ABC/secretTok123 here")
    assert "secretTok123" not in cleaned
    assert "[REDACTED]" in cleaned


@pytest.mark.asyncio
async def test_stoat_notifier_delivery_fallback_retry_and_router(monkeypatch, tmp_path) -> None:
    from bot.config.settings import load_settings
    from bot.notifications.stoat import StoatNotifier

    calls: list[dict] = []
    responses: list[tuple[int, dict, dict]] = [
        (200, {"_id": "01MSG_WH_1"}, {}),
        (500, {"type": "InternalError"}, {}),
        (200, {"_id": "01MSG_BOT_FALLBACK"}, {}),
        (429, {"retry_after": 1}, {"Retry-After": "0.01"}),
        (200, {"_id": "01MSG_RETRY_OK"}, {}),
    ]

    class _FakeResp:
        def __init__(self, status: int, data: dict, headers: dict) -> None:
            self.status = status
            self._data = data
            self.headers = headers

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def text(self) -> str:
            import json

            return json.dumps(self._data)

    class _FakeSession:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def post(self, url, headers=None, json=None):
            calls.append({"url": url, "headers": headers or {}, "json": json})
            st, data, hdrs = responses.pop(0)
            return _FakeResp(st, data, hdrs)

    monkeypatch.setattr("bot.notifications.stoat.aiohttp.ClientSession", _FakeSession)

    cfg = NotificationSettings(
        stoat_enabled=True,
        stoat_bot_token="bot_secret_tok",
        stoat_channel="01CH_DEFAULT",
        stoat_channel_webhooks_json='{"volatility-indices": "https://api.stoat.chat/webhooks/wh1/tok1"}',
        stoat_delivery_mode="webhook_first",
        stoat_alert_mention="@everyone",
        reddit_outbox_dir=str(tmp_path / "reddit"),
    )
    assert cfg.stoat_channel_webhooks["volatility-indices"] == "https://api.stoat.chat/webhooks/wh1/tok1"

    notifier = StoatNotifier(cfg)
    r1 = await notifier.send(
        "Opening signal",
        channel="01CH_VOL",
        channel_key="volatility-indices",
        embeds=[{"title": "LONG R_100", "description": "desc", "colour": "#00D68F"}],
    )
    assert r1.ok is True
    assert r1.via == "webhook"
    assert r1.message_id == "01MSG_WH_1"
    assert calls[-1]["url"] == "https://api.stoat.chat/webhooks/wh1/tok1"

    # Webhook fails 500 -> automatically falls back to bot API with reply_to_id
    r2 = await notifier.send(
        "Update signal",
        channel="01CH_VOL",
        channel_key="volatility-indices",
        reply_to_id="01MSG_WH_1",
    )
    assert r2.ok is True
    assert r2.via == "bot"
    assert r2.message_id == "01MSG_BOT_FALLBACK"
    assert calls[-1]["url"] == "https://api.stoat.chat/channels/01CH_VOL/messages"
    assert calls[-1]["headers"]["X-Bot-Token"] == "bot_secret_tok"
    assert calls[-1]["json"]["replies"] == [{"id": "01MSG_WH_1", "mention": False}]

    # 429 retry via bot_only
    cfg_bot = cfg.model_copy(update={"stoat_delivery_mode": "bot_only"})
    r3 = await StoatNotifier(cfg_bot).send("Retry test", channel="01CH_VOL")
    assert r3.ok is True
    assert r3.message_id == "01MSG_RETRY_OK"

    # Disabled notifier still records sent_messages cleanly
    disabled_res = await StoatNotifier(NotificationSettings(stoat_enabled=False)).send("offline", channel="01CH")
    assert disabled_res.ok is False
    assert disabled_res.error == "stoat_disabled"

    # Router dual delivery + WARNING mention
    router = NotificationRouter(
        NotificationSettings(
            slack_enabled=False,
            stoat_enabled=False,
            reddit_enabled=False,
            reddit_outbox_dir=str(tmp_path / "reddit"),
            stoat_alert_mention="@here",
        )
    )
    await router.notify_trade_comment(
        dedupe_key="stoat-warn-1",
        trade_id="TRD-1",
        priority=AlertPriority.WARNING,
        channel="C1",
        thread_ts="1.1",
        slack_text="warn",
        stoat_channel="01CH_VOL",
        stoat_channel_key="volatility-indices",
        stoat_reply_to_id="01MSG_WH_1",
        stoat_content="⚠️ RISK WARNING",
        reddit_post_id=None,
        reddit_comment_body="warn",
    )
    assert router.stoat.sent_messages[-1]["content"].startswith("@here ")
    assert router.stoat.sent_messages[-1]["reply_to_id"] == "01MSG_WH_1"

    await router.notify_trade_comment(
        dedupe_key="stoat-notice-1",
        trade_id="TRD-1",
        priority=AlertPriority.NOTICE,
        channel="C1",
        thread_ts="1.1",
        slack_text="notice",
        stoat_channel="01CH_VOL",
        stoat_content="🛡️ BREAKEVEN",
        reddit_post_id=None,
        reddit_comment_body="notice",
    )
    assert not router.stoat.sent_messages[-1]["content"].startswith("@here ")

    # Malformed stoat_channel_webhooks_json raises ValueError
    with pytest.raises(ValueError):
        NotificationSettings(stoat_channel_webhooks_json="{bad json")

    # Config version hashing redacts Stoat secrets
    monkeypatch.setenv("STOAT_BOT_TOKEN", "secret_a")
    monkeypatch.setenv("STOAT_CHANNEL_WEBHOOKS_JSON", '{"trading":"https://api.stoat.chat/webhooks/a/b"}')
    s1 = load_settings("config/settings.yaml", "config/symbols.yaml", env_file=None)
    monkeypatch.setenv("STOAT_BOT_TOKEN", "secret_b")
    monkeypatch.setenv("STOAT_CHANNEL_WEBHOOKS_JSON", '{"trading":"https://api.stoat.chat/webhooks/c/d"}')
    s2 = load_settings("config/settings.yaml", "config/symbols.yaml", env_file=None)
    assert s1.config_version == s2.config_version

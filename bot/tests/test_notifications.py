"""Tests for Slack, Google Chat, and Reddit notification bots, formatting, and routing."""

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


def test_gchat_bundles_cards_v2_and_sanitizer() -> None:
    now = datetime(2026, 1, 1, 13, 15, tzinfo=UTC)
    profile = SymbolProfile(
        symbol="R_100",
        description="Crash & Boom 100 Index",
        gchat_space="spaces/AAAABBBB",
        gchat_channel_key="volatility-indices",
    )
    ms = make_market_state(close=1653.50, val=7.1658, prev_val=3.8587, sqz_fired=True)

    # 1. LONG dynamic targets + provisional M1 metadata
    sig_long = TradeSignal(
        signal_id="sig-gchat-1",
        symbol="R_100",
        direction=TradeDirection.BUY,
        signal_type=SignalType.NEW_OPPORTUNITY,
        squeeze_state=SqueezeState.SQUEEZE_OFF,
        momentum_state=MomentumState.STRONG_BULLISH,
        momentum_strength=0.82,
        confidence=0.78,
        regime=MarketRegime.EXPANSION_TREND,
        timestamp=now,
        timeframe_sec=60,
        entry_price=1653.50,
        suggested_stop=1622.00,
        initial_risk_distance=31.50,
        metadata={"engine": "early_trend_v2", "signal_status": "PROVISIONAL", "bar_progress": 0.5, "entry_style": "BREAKOUT"},
    )
    pos_long = Position(
        trade_id="TRD-GCHAT1",
        idempotency_key="idem-gchat-1",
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
    opened_long = build_trade_opened_bundle(pos_long, sig_long, ms, profile, ManagementSettings(), risk_pct=0.01)
    assert "LONG" in opened_long.gchat_text
    assert "BUY · LONG" not in opened_long.gchat_text
    assert "`" not in opened_long.gchat_text and "*" not in opened_long.gchat_text
    assert len(opened_long.gchat_cards) == 1
    card_json = str(opened_long.gchat_cards[0])
    assert "PROVISIONAL (50% FORMING M1)" in opened_long.gchat_cards[0]["card"]["header"]["subtitle"]
    assert "ENTRY" in card_json and "STOP" in card_json and "TP1" in card_json
    assert "Follow thread for live updates" in card_json
    assert "columns" in card_json and "columnItems" in card_json and "materialIcon" in card_json
    for forbidden in ("**", "`", "^(", "|---", "BUY · LONG", "SELL · SHORT"):
        assert forbidden not in card_json

    # Verify plain-text header keeps '&' unescaped while HTML textParagraph escapes '&' and '<'
    from bot.notifications.gchat import GoogleChatNotifier

    custom_prof = SymbolProfile(symbol="CUSTOM_AMP", description="Gold & Silver", submarket="Metals & <Gems>")
    sig_amp = TradeSignal(
        signal_id="sig-amp",
        symbol="CUSTOM_AMP",
        direction=TradeDirection.SELL,
        signal_type=SignalType.NEW_OPPORTUNITY,
        squeeze_state=SqueezeState.SQUEEZE_OFF,
        momentum_state=MomentumState.STRONG_BEARISH,
        momentum_strength=0.80,
        confidence=0.84,
        regime=MarketRegime.EXPANSION_TREND,
        timestamp=now,
        timeframe_sec=300,
        entry_price=100.0,
        suggested_stop=102.0,
        initial_risk_distance=2.0,
    )
    pos_amp = Position(
        trade_id="TRD-AMP",
        idempotency_key="idem-amp",
        symbol="CUSTOM_AMP",
        direction=TradeDirection.SELL,
        stage=TradeStage.ENTERED,
        entry_price=100.0,
        current_price=100.0,
        initial_stop=102.0,
        current_stop=102.0,
        take_profit=96.0,
        stake=100.0,
        remaining_fraction=1.0,
        multiplier=20.0,
        initial_risk_amount=100.0,
        initial_risk_distance=2.0,
        opened_at=now,
        last_updated_at=now,
    )
    opened_short = build_trade_opened_bundle(pos_amp, sig_amp, ms, custom_prof, ManagementSettings(), risk_pct=0.01)
    assert "SHORT" in opened_short.gchat_text
    assert "FIXED TARGET" in str(opened_short.gchat_cards[0])
    assert "Gold & Silver (CUSTOM_AMP)" in opened_short.gchat_cards[0]["card"]["header"]["title"]
    _, amp_pulse_cards = GoogleChatNotifier.format_market_pulse(
        "PAPER_TRADING",
        {"A&B<1>": make_market_state(symbol="A&B<1>")},
        [],
        RiskState(RiskLevel.NORMAL, 10000.0, 10000.0, 0.0, 0.0, 0, 0, 0.0, True),
    )
    assert "A&amp;B&lt;1&gt;" in str(amp_pulse_cards[0])

    # 2. Management update card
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
        event_id="ev-gchat-1",
        trade_id=pos_long.trade_id,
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
    mgmt = build_management_comment_bundle(pos_long, ev, ms, profile, prev_stop=1622.00)
    assert "BREAKEVEN SECURED" in mgmt.gchat_text
    assert "`" not in mgmt.gchat_text and "*" not in mgmt.gchat_text
    assert "<b>BE</b>" in str(mgmt.gchat_cards[0])
    assert "columns" in str(mgmt.gchat_cards[0]) and "materialIcon" in str(mgmt.gchat_cards[0])
    assert "**" not in str(mgmt.gchat_cards[0])

    # 3. Warning card must never include exit keywords
    warn = build_position_warning_comment_bundle(
        pos_long,
        ms,
        profile,
        warning_kind="DRAWDOWN_WARNING",
        headline="⚠️ RISK WARNING · DRAWDOWN",
        note="Drawdown check",
    )
    assert "`" not in warn.gchat_text and "*" not in warn.gchat_text
    warn_combined = (warn.gchat_text + "\n" + str(warn.gchat_cards)).lower()
    assert "columns" in str(warn.gchat_cards[0]) and "materialicon" in warn_combined
    for forbidden in ("stop loss", "closed", "stop hit"):
        assert forbidden not in warn_combined

    # 4. Closed trade card
    ct = ClosedTrade(
        trade_id=pos_long.trade_id,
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
    assert "WIN · +1.48R" in closed_b.gchat_text
    assert "`" not in closed_b.gchat_text and "*" not in closed_b.gchat_text
    assert "<b>Exit</b>" in str(closed_b.gchat_cards[0])
    assert "columns" in str(closed_b.gchat_cards[0]) and "materialIcon" in str(closed_b.gchat_cards[0])

    # 5. Sanitizer strips Google Chat webhook URLs and PEM private keys
    leaked = (
        "Webhook https://chat.googleapis.com/v1/spaces/AAAA/messages?key=AIzaSySecret&token=abc123 "
        "and -----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0\n-----END PRIVATE KEY-----"
    )
    cleaned = sanitize_public_text(leaked)
    assert "AIzaSySecret" not in cleaned
    assert "MIIEvQIBADANBgkqhkiG9w0" not in cleaned
    assert "[REDACTED]" in cleaned


@pytest.mark.asyncio
async def test_gchat_notifier_api_oauth_webhook_fallback_retry_and_router(monkeypatch, tmp_path) -> None:
    import json

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    from bot.config.settings import load_settings
    from bot.notifications.gchat import GoogleChatNotifier

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    sa_info = {
        "type": "service_account",
        "project_id": "test-proj",
        "private_key_id": "key-1",
        "private_key": pem.replace("\n", "\\n"),
        "client_email": "bot@test-proj.iam.gserviceaccount.com",
        "token_uri": "https://oauth2.googleapis.com/token",
    }
    sa_json = json.dumps(sa_info)

    calls: list[dict] = []
    responses: list[tuple[int, dict, dict]] = [
        # 1. OAuth token exchange
        (200, {"access_token": "tok_1", "expires_in": 3600}, {}),
        # 2. API create parent message
        (200, {"name": "spaces/AAAABBBB/messages/M1", "thread": {"name": "spaces/AAAABBBB/threads/T1"}}, {}),
        # 3. API reply hits 401 -> refresh token -> retry succeeds
        (401, {"error": {"code": 401, "status": "UNAUTHENTICATED", "message": "expired"}}, {}),
        (200, {"access_token": "tok_2", "expires_in": 3600}, {}),
        (200, {"name": "spaces/AAAABBBB/messages/M2", "thread": {"name": "spaces/AAAABBBB/threads/T1"}}, {}),
        # 4. API 500 -> fallback to per-channel webhook (hits 429 then 200)
        (500, {"error": {"code": 500, "status": "INTERNAL", "message": "boom"}}, {}),
        (429, {"error": {"code": 429}}, {"Retry-After": "0.01"}),
        (200, {"name": "spaces/AAAABBBB/messages/M3", "space": {"name": "spaces/AAAABBBB"}, "thread": {"name": "spaces/AAAABBBB/threads/T2"}}, {}),
        # 5. Webhook_only hits 503 then 200
        (503, {"error": {"code": 503}}, {}),
        (200, {"name": "spaces/CCC/messages/M4"}, {}),
        # 6. Strict webhook reply uses REPLY_MESSAGE_OR_FAIL
        (200, {"name": "spaces/AAAABBBB/messages/M5", "space": {"name": "spaces/AAAABBBB"}, "thread": {"name": "spaces/AAAABBBB/threads/T2"}}, {}),
        # 7. Strict API reply hits 404 NOT_FOUND and must NOT fall back to webhook
        (404, {"error": {"code": 404, "status": "NOT_FOUND", "message": "Thread not found"}}, {}),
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
            return json.dumps(self._data)

    class _FakeSession:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def post(self, url, headers=None, json=None, data=None):
            calls.append({"url": url, "headers": headers or {}, "json": json, "data": data})
            st, body, hdrs = responses.pop(0)
            return _FakeResp(st, body, hdrs)

    monkeypatch.setattr("bot.notifications.gchat.aiohttp.ClientSession", _FakeSession)

    cfg = NotificationSettings(
        gchat_enabled=True,
        gchat_service_account_json=sa_json,
        gchat_space="spaces/DEFAULT",
        gchat_spaces_json='{"volatility-indices": "spaces/AAAABBBB"}',
        gchat_webhook_url="https://chat.googleapis.com/v1/spaces/DEFAULT/messages?key=k0&token=t0",
        gchat_channel_webhooks_json='{"volatility-indices": "https://chat.googleapis.com/v1/spaces/AAAABBBB/messages?key=k1&token=t1"}',
        gchat_delivery_mode="api_first",
        gchat_alert_mention="<users/all>",
        reddit_outbox_dir=str(tmp_path / "reddit"),
    )
    assert cfg.gchat_spaces["volatility-indices"] == "spaces/AAAABBBB"
    assert cfg.gchat_channel_webhooks["volatility-indices"].startswith("https://chat.googleapis.com/")

    notifier = GoogleChatNotifier(cfg)
    r1 = await notifier.send(
        "Opening signal",
        channel_key="volatility-indices",
        thread_key="trade-TRD-1",
        cards_v2=[{"cardId": "c1", "card": {"header": {"title": "LONG"}}}],
    )
    assert r1.ok is True
    assert r1.via == "api"
    assert r1.space == "spaces/AAAABBBB"
    assert r1.thread_name == "spaces/AAAABBBB/threads/T1"
    # Call 0 = token, Call 1 = spaces.messages.create
    assert calls[0]["url"] == "https://oauth2.googleapis.com/token"
    assert "messageReplyOption=REPLY_MESSAGE_FALLBACK_TO_NEW_THREAD" in calls[1]["url"]
    assert calls[1]["headers"]["Authorization"] == "Bearer tok_1"
    assert calls[1]["json"]["fallbackText"] == "Opening signal"
    assert "text" not in calls[1]["json"]
    assert calls[1]["json"]["thread"] == {"threadKey": "trade-TRD-1"}
    assert "name" not in calls[1]["json"]["thread"]

    # When a <users/...> mention is present alongside cardsV2, both text and fallbackText are included
    mention_payload = GoogleChatNotifier._build_payload(
        "<users/all> Warning",
        cards_v2=[{"cardId": "c-warn", "card": {"header": {"title": "WARN"}}}],
    )
    assert mention_payload["text"] == "<users/all> Warning"
    assert mention_payload["fallbackText"] == "<users/all> Warning"

    # Reply uses thread.name (and never both thread.name and thread.threadKey), and handles 401 token refresh
    r2 = await notifier.send(
        "Update signal",
        channel_key="volatility-indices",
        thread_name=r1.thread_name,
        thread_key="trade-TRD-1",
        reply_only=True,
    )
    assert r2.ok is True
    assert r2.via == "api"
    assert calls[4]["headers"]["Authorization"] == "Bearer tok_2"
    assert "messageReplyOption=REPLY_MESSAGE_OR_FAIL" in calls[4]["url"]
    assert calls[4]["json"]["thread"] == {"name": "spaces/AAAABBBB/threads/T1"}
    assert "threadKey" not in calls[4]["json"]["thread"]

    # API 500 falls back to per-channel webhook, preserves key/token query params, retries 429, uses threadKey
    r3 = await notifier.send(
        "Fallback signal",
        channel_key="volatility-indices",
        thread_key="trade-TRD-2",
    )
    assert r3.ok is True
    assert r3.via == "webhook"
    assert "key=k1" in calls[-1]["url"] and "token=t1" in calls[-1]["url"]
    assert "messageReplyOption=REPLY_MESSAGE_FALLBACK_TO_NEW_THREAD" in calls[-1]["url"]
    assert calls[-1]["json"]["thread"] == {"threadKey": "trade-TRD-2"}

    # Single-space fallback for unknown key via webhook_only + 503 retry
    cfg_wh = cfg.model_copy(update={"gchat_delivery_mode": "webhook_only"})
    r4 = await GoogleChatNotifier(cfg_wh).send("Default space msg", channel_key="unknown-key")
    assert r4.ok is True
    assert r4.via == "webhook"
    assert "key=k0" in calls[-1]["url"]

    # Strict reply via webhook uses REPLY_MESSAGE_OR_FAIL
    r5 = await GoogleChatNotifier(cfg_wh).send(
        "Strict webhook reply",
        channel_key="volatility-indices",
        thread_key="trade-TRD-2",
        reply_only=True,
    )
    assert r5.ok is True
    assert r5.via == "webhook"
    assert "messageReplyOption=REPLY_MESSAGE_OR_FAIL" in calls[-1]["url"]

    # Strict reply without any thread target fails safely without sending an HTTP request
    pre_calls = len(calls)
    r_missing = await notifier.send("Orphan reply", channel_key="volatility-indices", reply_only=True)
    assert r_missing.ok is False
    assert r_missing.error == "missing_gchat_thread_target"
    assert len(calls) == pre_calls

    # Strict API reply hitting 404 NOT_FOUND must NOT fall back to webhook
    pre_calls = len(calls)
    r_404 = await notifier.send(
        "Missing thread reply",
        channel_key="volatility-indices",
        thread_name="spaces/AAAABBBB/threads/NOPE",
        thread_key="trade-MISSING",
        reply_only=True,
    )
    assert r_404.ok is False
    assert r_404.via == "api"
    assert r_404.error is not None and "NOT_FOUND" in r_404.error
    assert len(calls) == pre_calls + 1

    # Disabled notifier still records sent_messages cleanly
    disabled_res = await GoogleChatNotifier(NotificationSettings(gchat_enabled=False)).send(
        "offline", channel_key="trading"
    )
    assert disabled_res.ok is False
    assert disabled_res.error == "gchat_disabled"

    # Router thread-follow semantics:
    # - New signals use reply_only=False and only mention when gchat_signal_mention is explicitly configured.
    # - Thread updates pass reply_only=True and never inject <users/...> mentions by default
    #   (even when gchat_alert_mention="<users/all>"), unless gchat_mention_on_updates=True.
    router = NotificationRouter(
        NotificationSettings(
            slack_enabled=False,
            gchat_enabled=False,
            reddit_enabled=False,
            reddit_outbox_dir=str(tmp_path / "reddit"),
            gchat_alert_mention="<users/all>",
        )
    )
    await router.notify_trade_opened(
        trade_id="TRD-1",
        channel="C1",
        slack_text="open",
        slack_blocks=[],
        reddit_title="open",
        reddit_body="open",
        gchat_space="spaces/AAAABBBB",
        gchat_channel_key="volatility-indices",
        gchat_text="🟢 LONG · Volatility 100",
        gchat_thread_key="trade-TRD-1",
    )
    assert router.gchat.sent_messages[-1]["reply_only"] is False
    assert "<users/" not in router.gchat.sent_messages[-1]["text"]

    await router.notify_trade_comment(
        dedupe_key="gc-warn-1",
        trade_id="TRD-1",
        priority=AlertPriority.WARNING,
        channel="C1",
        thread_ts="1.1",
        slack_text="warn",
        gchat_space="spaces/AAAABBBB",
        gchat_channel_key="volatility-indices",
        gchat_thread_name="spaces/AAAABBBB/threads/T1",
        gchat_thread_key="trade-TRD-1",
        gchat_text="⚠️ RISK WARNING",
        reddit_post_id=None,
        reddit_comment_body="warn",
    )
    assert router.gchat.sent_messages[-1]["reply_only"] is True
    assert not router.gchat.sent_messages[-1]["text"].startswith("<users/all> ")
    assert router.gchat.sent_messages[-1]["thread_name"] == "spaces/AAAABBBB/threads/T1"

    await router.notify_trade_comment(
        dedupe_key="gc-crit-1",
        trade_id="TRD-1",
        priority=AlertPriority.CRITICAL,
        channel="C1",
        thread_ts="1.1",
        slack_text="crit",
        gchat_space="spaces/AAAABBBB",
        gchat_channel_key="volatility-indices",
        gchat_thread_name="spaces/AAAABBBB/threads/T1",
        gchat_thread_key="trade-TRD-1",
        gchat_text="🚨 DANGER ZONE",
        reddit_post_id=None,
        reddit_comment_body="crit",
    )
    assert router.gchat.sent_messages[-1]["reply_only"] is True
    assert "<users/all>" not in router.gchat.sent_messages[-1]["text"]

    # gchat_skip=True skips Google Chat cleanly without affecting Slack/Reddit recording
    pre_gchat_count = len(router.gchat.sent_messages)
    pre_slack_count = len(router.slack.sent_messages)
    _, _, skipped_gc_res = await router.notify_trade_comment(
        dedupe_key="gc-skip-1",
        trade_id="TRD-2",
        priority=AlertPriority.NOTICE,
        channel="C1",
        thread_ts="2.2",
        slack_text="closed",
        gchat_channel_key="volatility-indices",
        gchat_thread_key="trade-TRD-2",
        gchat_text="✅ CLOSED",
        gchat_skip=True,
        reddit_post_id=None,
        reddit_comment_body="closed",
    )
    assert skipped_gc_res.ok is False
    assert skipped_gc_res.error == "gchat_parent_missing"
    assert len(router.gchat.sent_messages) == pre_gchat_count
    assert len(router.slack.sent_messages) == pre_slack_count + 1

    # Opt-in gchat_signal_mention (on signals) and gchat_mention_on_updates (on WARNING+ updates)
    opt_in_router = NotificationRouter(
        NotificationSettings(
            slack_enabled=False,
            gchat_enabled=False,
            reddit_enabled=False,
            reddit_outbox_dir=str(tmp_path / "reddit"),
            gchat_signal_mention="<users/all>",
            gchat_alert_mention="<users/all>",
            gchat_mention_on_updates=True,
        )
    )
    await opt_in_router.notify_trade_opened(
        trade_id="TRD-OPT",
        channel="C1",
        slack_text="open",
        slack_blocks=[],
        reddit_title="open",
        reddit_body="open",
        gchat_text="🟢 LONG · R_100",
    )
    assert opt_in_router.gchat.sent_messages[-1]["text"].startswith("<users/all> ")
    assert opt_in_router.gchat.sent_messages[-1]["reply_only"] is False

    await opt_in_router.notify_trade_comment(
        dedupe_key="gc-opt-warn",
        trade_id="TRD-OPT",
        priority=AlertPriority.WARNING,
        channel="C1",
        thread_ts="1.1",
        slack_text="warn",
        gchat_thread_key="trade-TRD-OPT",
        gchat_text="⚠️ RISK WARNING",
        reddit_post_id=None,
        reddit_comment_body="warn",
    )
    assert opt_in_router.gchat.sent_messages[-1]["text"].startswith("<users/all> ")

    await opt_in_router.notify_trade_comment(
        dedupe_key="gc-notice-1",
        trade_id="TRD-OPT",
        priority=AlertPriority.NOTICE,
        channel="C1",
        thread_ts="1.1",
        slack_text="notice",
        gchat_channel_key="volatility-indices",
        gchat_text="🛡️ BREAKEVEN",
        reddit_post_id=None,
        reddit_comment_body="notice",
    )
    assert not opt_in_router.gchat.sent_messages[-1]["text"].startswith("<users/all> ")

    # Risk alert and market pulse formatters (small & grouped catalogs)
    rs = RiskState(RiskLevel.HALTED, 9500.0, 10000.0, -500.0, 0.05, 5, 0, 0.0, False, ("max_daily_loss",))
    risk_txt, risk_cards = GoogleChatNotifier.format_risk_alert(rs, 0.05)
    assert "RISK GUARD" in risk_txt and "Entries Restricted" in str(risk_cards)

    small_states = {"R_100": make_market_state(symbol="R_100")}
    p_txt1, p_cards1 = GoogleChatNotifier.format_market_pulse("PAPER_TRADING", small_states, [], rs)
    assert "Analyzed 1" in p_txt1 and "R_100" in str(p_cards1)

    many_states = {f"SYM_{i:02d}": make_market_state(symbol=f"SYM_{i:02d}") for i in range(15)}
    many_cfgs = {f"SYM_{i:02d}": SymbolProfile(symbol=f"SYM_{i:02d}", submarket="random_index") for i in range(15)}
    p_txt2, p_cards2 = GoogleChatNotifier.format_market_pulse("PAPER_TRADING", many_states, [], rs, symbols_cfg=many_cfgs)
    assert "Analyzed 15" in p_txt2 and "random_index" in str(p_cards2)

    # Malformed gchat JSON maps raise ValueError
    with pytest.raises(ValueError):
        NotificationSettings(gchat_spaces_json="{bad json")
    with pytest.raises(ValueError):
        NotificationSettings(gchat_channel_webhooks_json='["not-a-dict"]')

    # Config version hashing redacts Google Chat secrets
    monkeypatch.setenv("GOOGLE_CHAT_SERVICE_ACCOUNT_JSON", '{"client_email":"a@b.iam.gserviceaccount.com","private_key":"k1"}')
    monkeypatch.setenv("GOOGLE_CHAT_WEBHOOKS_JSON", '{"trading":"https://chat.googleapis.com/v1/spaces/A/messages?key=1&token=a"}')
    s1 = load_settings("config/settings.yaml", env_file=None)
    monkeypatch.setenv("GOOGLE_CHAT_SERVICE_ACCOUNT_JSON", '{"client_email":"b@b.iam.gserviceaccount.com","private_key":"k2"}')
    monkeypatch.setenv("GOOGLE_CHAT_WEBHOOKS_JSON", '{"trading":"https://chat.googleapis.com/v1/spaces/A/messages?key=2&token=b"}')
    s2 = load_settings("config/settings.yaml", env_file=None)
    assert s1.config_version == s2.config_version

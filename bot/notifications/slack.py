"""Slack event-driven notifier with Block Kit cards and threaded lifecycle updates."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

import aiohttp

from bot.config.settings import NotificationSettings
from bot.core.enums import TradeDirection
from bot.core.models import (
    ClosedTrade,
    ManagementEvent,
    MarketStateSnapshot,
    Position,
    RiskState,
    TradeSignal,
)
from bot.notifications.formatter import format_price, format_timeframe_code, score_and_grade

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SlackDeliveryResult:
    ok: bool
    channel: str | None = None
    ts: str | None = None
    error: str | None = None


class SlackNotifier:
    """Formats clean, non-spammy Slack messages & threaded replies via Bot Token or Webhook."""

    def __init__(self, settings: NotificationSettings) -> None:
        self.settings = settings
        self.sent_messages: list[dict[str, Any]] = []

    @staticmethod
    def format_signal(signal: TradeSignal, risk_pct: float = 0.01) -> str:
        del risk_pct
        is_buy = signal.direction == TradeDirection.BUY
        if signal.direction is None:
            action, emoji = "NEUTRAL", "⚪"
        elif is_buy:
            action, emoji = "LONG", "🟢"
        else:
            action, emoji = "SHORT", "🔴"

        tf_code = format_timeframe_code(signal.timeframe_sec)
        lines = [
            f"{emoji} *NEW TRADE OPPORTUNITY · {action} · `{signal.symbol}` · {tf_code}*",
        ]
        if signal.entry_price > 0 and signal.suggested_stop > 0:
            lines.append(f"📍 *Entry:* `{format_price(signal.entry_price)}` · 🛑 *Stop:* `{format_price(signal.suggested_stop)}`")
        elif signal.entry_price > 0:
            lines.append(f"📍 *Entry:* `{format_price(signal.entry_price)}`")
        elif signal.suggested_stop > 0:
            lines.append(f"🛑 *Stop:* `{format_price(signal.suggested_stop)}`")
        if signal.entry_price > 0 and signal.initial_risk_distance > 0 and signal.direction is not None:
            sign = 1.0 if is_buy else -1.0
            est_tp = signal.entry_price + sign * signal.initial_risk_distance * 2.0
            lines.append(f"🎯 *Est. Take Profit:* `{format_price(est_tp)}` (`R:R 1:2.0`)")
        if signal.confidence > 0:
            score, grade = score_and_grade(signal.confidence)
            lines.append(f"⚡ *Strength:* *{grade}* (`{score}/100`)")
        return "\n".join(lines)

    @staticmethod
    def format_trade_opened(position: Position) -> str:
        is_buy = position.direction == TradeDirection.BUY
        emoji, action = ("🟢", "LONG") if is_buy else ("🔴", "SHORT")
        lines = [
            f"{emoji} *POSITION OPENED · {action} · `{position.symbol}`*",
            f"📍 Entry `{format_price(position.entry_price)}` · 🛑 Stop `{format_price(position.initial_stop)}`",
        ]
        if position.take_profit is not None and position.initial_risk_distance > 0:
            rr = abs(position.take_profit - position.entry_price) / position.initial_risk_distance
            lines.append(f"🎯 *Take Profit:* `{format_price(position.take_profit)}` (`R:R 1:{rr:.1f}`)")
        lines.append(f"ID: `{position.trade_id}`")
        return "\n".join(lines)

    @staticmethod
    def format_management_update(event: ManagementEvent, symbol: str) -> str:
        stop_part = (
            f" · Stop ➜ `{format_price(event.decision.new_stop_price)}`"
            if event.decision.new_stop_price is not None
            else ""
        )
        return (
            f"🛡️ *POSITION UPDATE · `{symbol}`*\n"
            f"*{event.decision.action.value}* · Live `{event.unrealized_r:+.2f}R`{stop_part} · "
            f"Stage `{event.stage_after.value}` · ID: `{event.trade_id}`"
        )

    @staticmethod
    def format_trade_closed(trade: ClosedTrade) -> str:
        emoji = "🏆" if trade.r_multiple > 0.05 else ("⚖️" if abs(trade.r_multiple) <= 0.05 else "🛡️")
        mins = trade.duration_sec / 60.0
        return (
            f"{emoji} *SETTLED · `{trade.symbol}` {trade.direction.value} · {trade.r_multiple:+.2f}R*\n"
            f"`{format_price(trade.entry)}` ➜ `{format_price(trade.exit)}` · Peak `{trade.mfe:+.2f}R` · "
            f"{trade.exit_reason.value} · `{mins:.1f}m` ({trade.bars_held} bars)"
        )

    @staticmethod
    def format_risk_alert(risk_state: RiskState, max_dd_pct: float) -> str:
        posture = "Entries Restricted" if not risk_state.entries_allowed else "Entries Active"
        return (
            f"⚠️ *RISK GUARD · `{risk_state.level.value}`*\n"
            f"Daily DD `{risk_state.daily_drawdown_pct * 100:.1f}%` / `{max_dd_pct * 100:.1f}%` · *{posture}*"
        )

    @staticmethod
    def format_market_pulse(
        mode: str,
        market_states: dict[str, MarketStateSnapshot],
        open_positions: list[Position],
        risk_state: RiskState,
        symbols_cfg: dict[str, Any] | None = None,
    ) -> str:
        lines = [
            f"📡 *MARKET PULSE* · Mode `{mode}` · Risk `{risk_state.level.value}` · Analyzed: `{len(market_states)}` · Open `{len(open_positions)}`",
        ]
        if not market_states:
            lines.append("No symbols active.")
            return "\n".join(lines)

        if len(market_states) <= 12:
            for sym, ms in sorted(market_states.items()):
                bias = "🟢 Bull" if "BULLISH" in ms.momentum_state.value else ("🔴 Bear" if "BEARISH" in ms.momentum_state.value else "⚪ Neutral")
                lines.append(f"• `{sym}` `{format_price(ms.close)}` · {bias}")
            return "\n".join(lines)

        grouped: dict[str, list[MarketStateSnapshot]] = {}
        for sym, ms in market_states.items():
            grp = getattr(symbols_cfg.get(sym), "submarket", "other") if symbols_cfg and sym in symbols_cfg else "other"
            grouped.setdefault(grp, []).append(ms)

        for grp, items in sorted(grouped.items()):
            bull = sum(1 for s in items if "BULLISH" in s.momentum_state.value)
            bear = sum(1 for s in items if "BEARISH" in s.momentum_state.value)
            lines.append(f"• *{grp}* (`{len(items)}`): 🟢 {bull} Bull · 🔴 {bear} Bear")

        if open_positions:
            lines.append("*Open:* " + " · ".join(f"`{p.symbol}` {p.direction.value} (`{p.unrealized_r():+.2f}R`)" for p in open_positions[:8]))

        return "\n".join(lines)[:2900]

    async def send(
        self,
        text: str,
        *,
        channel: str | None = None,
        thread_ts: str | None = None,
        reply_broadcast: bool = False,
        blocks: list[dict[str, Any]] | None = None,
        meta: dict[str, Any] | None = None,
        color: str | None = None,
    ) -> SlackDeliveryResult:
        target_channel = channel or self.settings.slack_channel
        self.sent_messages.append(
            {
                "text": text,
                "channel": target_channel,
                "thread_ts": thread_ts,
                "reply_broadcast": reply_broadcast,
                "blocks": blocks,
                "color": color,
                "meta": meta or {},
            }
        )
        if not self.settings.slack_enabled:
            return SlackDeliveryResult(ok=False, channel=target_channel, error="slack_disabled")

        def _attach(payload: dict[str, Any]) -> None:
            """Blocks inside a colour-bar attachment when a colour is given, else plain blocks."""
            if not blocks:
                return
            if color:
                payload["attachments"] = [{"color": color, "blocks": blocks}]
            else:
                payload["blocks"] = blocks

        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
                if self.settings.slack_webhook_url:
                    wh_payload: dict[str, Any] = {"text": text}
                    _attach(wh_payload)
                    for attempt in range(3):
                        async with session.post(self.settings.slack_webhook_url, json=wh_payload) as resp:
                            if resp.status == 429 and attempt < 2:
                                try:
                                    retry_sec = float(resp.headers.get("Retry-After", "1.0"))
                                except ValueError:
                                    retry_sec = 1.0
                                await asyncio.sleep(min(max(retry_sec, 0.3), 3.0))
                                continue
                            ok = resp.status < 300
                            logger.info("Slack webhook delivery status=%s ok=%s", resp.status, ok)
                            return SlackDeliveryResult(
                                ok=ok,
                                channel=target_channel,
                                error=None if ok else f"http_{resp.status}",
                            )
                if self.settings.slack_bot_token and target_channel:
                    headers = {"Authorization": f"Bearer {self.settings.slack_bot_token}"}
                    payload: dict[str, Any] = {"channel": target_channel, "text": text}
                    _attach(payload)
                    if thread_ts:
                        payload["thread_ts"] = thread_ts
                        if reply_broadcast:
                            payload["reply_broadcast"] = True
                    for attempt in range(3):
                        async with session.post(
                            "https://slack.com/api/chat.postMessage",
                            headers=headers,
                            json=payload,
                        ) as resp:
                            data = await resp.json()
                            err = str(data.get("error", "unknown_error"))
                            if (resp.status == 429 or err == "ratelimited") and attempt < 2:
                                try:
                                    retry_sec = float(resp.headers.get("Retry-After", "1.0"))
                                except ValueError:
                                    retry_sec = 1.0
                                await asyncio.sleep(min(max(retry_sec, 0.3), 3.0))
                                continue
                            ok = bool(data.get("ok"))
                            if ok:
                                logger.info(
                                    "Slack message posted to %s (ts=%s, thread_ts=%s, broadcast=%s)",
                                    data.get("channel"),
                                    data.get("ts"),
                                    thread_ts,
                                    reply_broadcast,
                                )
                                return SlackDeliveryResult(
                                    ok=True,
                                    channel=str(data.get("channel", target_channel)),
                                    ts=str(data.get("ts")) if data.get("ts") else None,
                                )
                            logger.warning("Slack chat.postMessage error (%s): %s", target_channel, err)
                            return SlackDeliveryResult(ok=False, channel=target_channel, error=err)
        except Exception as exc:
            logger.warning("Slack delivery failed safely: %s", exc)
            return SlackDeliveryResult(ok=False, channel=target_channel, error=str(exc))
        return SlackDeliveryResult(ok=False, channel=target_channel, error="missing_slack_credentials")

"""Stoat (Revolt-compatible) event-driven notifier with embeds, webhooks, and reply threading."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from typing import Any

import aiohttp

from bot.config.settings import NotificationSettings
from bot.core.models import MarketStateSnapshot, Position, RiskState
from bot.notifications.formatter import COLOR_CRITICAL, COLOR_LONG, COLOR_WATCH, format_price

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class StoatDeliveryResult:
    ok: bool
    channel: str | None = None
    message_id: str | None = None
    via: str | None = None
    error: str | None = None


def _sanitize_embeds(embeds: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
    if not embeds:
        return None
    cleaned: list[dict[str, Any]] = []
    for raw in embeds[:10]:
        if not isinstance(raw, dict):
            continue
        item: dict[str, Any] = {}
        if raw.get("title"):
            item["title"] = str(raw["title"])[:100]
        if raw.get("description"):
            item["description"] = str(raw["description"])[:2000]
        colour = raw.get("colour") or raw.get("color")
        if colour:
            item["colour"] = str(colour)
        if raw.get("url"):
            item["url"] = str(raw["url"])
        if raw.get("icon_url"):
            item["icon_url"] = str(raw["icon_url"])
        if raw.get("media"):
            item["media"] = str(raw["media"])
        if item:
            cleaned.append(item)
    return cleaned or None


class StoatNotifier:
    """Delivers rich CommonMark embeds and threaded replies to Stoat channels via webhook or bot API."""

    def __init__(self, settings: NotificationSettings) -> None:
        self.settings = settings
        self.sent_messages: list[dict[str, Any]] = []

    def _resolve_webhook_url(self, channel: str | None, channel_key: str | None) -> str | None:
        webhooks = self.settings.stoat_channel_webhooks or {}
        if channel_key and channel_key in webhooks and webhooks[channel_key]:
            return webhooks[channel_key]
        if channel and channel in webhooks and webhooks[channel]:
            return webhooks[channel]
        if self.settings.stoat_webhook_url:
            if not self.settings.stoat_bot_token or not (channel or channel_key):
                return self.settings.stoat_webhook_url
        return None

    @staticmethod
    def _build_payload(
        content: str,
        *,
        reply_to_id: str | None = None,
        embeds: list[dict[str, Any]] | None = None,
        masquerade: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        trimmed = (content or "").strip()
        sanitized_embeds = _sanitize_embeds(embeds)
        if trimmed:
            payload["content"] = trimmed[:2000]
        elif not sanitized_embeds:
            payload["content"] = "Signal update"
        if sanitized_embeds:
            payload["embeds"] = sanitized_embeds
        if reply_to_id:
            payload["replies"] = [{"id": str(reply_to_id), "mention": False}]
        if masquerade:
            payload["masquerade"] = {k: str(v) for k, v in masquerade.items() if v}
        return payload

    @staticmethod
    async def _post_json_with_retry(
        session: aiohttp.ClientSession,
        url: str,
        payload: dict[str, Any],
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, Any] | None, str | None]:
        for attempt in range(3):
            async with session.post(url, headers=headers, json=payload) as resp:
                raw_text = await resp.text()
                data: dict[str, Any] | None = None
                if raw_text:
                    try:
                        parsed = json.loads(raw_text)
                        if isinstance(parsed, dict):
                            data = parsed
                    except Exception:
                        data = None
                if resp.status == 429 and attempt < 2:
                    retry_raw: Any = resp.headers.get("Retry-After") or (data.get("retry_after") if data else None)
                    delay = 1.0
                    if retry_raw is not None:
                        try:
                            val = float(retry_raw)
                            delay = val / 1000.0 if val > 60.0 else val
                        except (TypeError, ValueError):
                            delay = 1.0
                    await asyncio.sleep(min(max(delay, 0.2), 3.0))
                    continue
                if 200 <= resp.status < 300:
                    return resp.status, data, None
                err_msg = None
                if data and data.get("type"):
                    err_msg = f"http_{resp.status}:{data.get('type')}"
                else:
                    err_msg = f"http_{resp.status}"
                return resp.status, data, err_msg
        return 429, None, "http_429:rate_limited"

    async def _deliver_via_webhook(
        self,
        session: aiohttp.ClientSession,
        webhook_url: str,
        payload: dict[str, Any],
        target_channel: str | None,
        channel_key: str | None,
    ) -> StoatDeliveryResult:
        status, data, err = await self._post_json_with_retry(session, webhook_url, payload)
        if err is None:
            msg_id = str(data.get("_id") or data.get("id")) if data and (data.get("_id") or data.get("id")) else None
            logger.info(
                "Stoat webhook posted (key=%s, channel=%s, id=%s, status=%s)",
                channel_key or "-",
                target_channel or "-",
                msg_id or "-",
                status,
            )
            return StoatDeliveryResult(
                ok=True,
                channel=target_channel,
                message_id=msg_id,
                via="webhook",
            )
        logger.warning(
            "Stoat webhook delivery failed (key=%s, channel=%s, err=%s)",
            channel_key or "-",
            target_channel or "-",
            err,
        )
        return StoatDeliveryResult(ok=False, channel=target_channel, via="webhook", error=err)

    async def _deliver_via_bot(
        self,
        session: aiohttp.ClientSession,
        bot_token: str,
        target_channel: str,
        payload: dict[str, Any],
        channel_key: str | None,
    ) -> StoatDeliveryResult:
        base = self.settings.stoat_api_base_url.rstrip("/")
        url = f"{base}/channels/{target_channel}/messages"
        headers = {"X-Bot-Token": bot_token}
        status, data, err = await self._post_json_with_retry(session, url, payload, headers=headers)
        if err is None:
            msg_id = str(data.get("_id") or data.get("id")) if data and (data.get("_id") or data.get("id")) else None
            logger.info(
                "Stoat bot message posted (key=%s, channel=%s, id=%s, status=%s)",
                channel_key or "-",
                target_channel,
                msg_id or "-",
                status,
            )
            return StoatDeliveryResult(
                ok=True,
                channel=target_channel,
                message_id=msg_id,
                via="bot",
            )
        logger.warning(
            "Stoat bot delivery failed (key=%s, channel=%s, err=%s)",
            channel_key or "-",
            target_channel,
            err,
        )
        return StoatDeliveryResult(ok=False, channel=target_channel, via="bot", error=err)

    async def send(
        self,
        content: str,
        *,
        channel: str | None = None,
        channel_key: str | None = None,
        reply_to_id: str | None = None,
        embeds: list[dict[str, Any]] | None = None,
        masquerade: dict[str, str] | None = None,
        meta: dict[str, Any] | None = None,
    ) -> StoatDeliveryResult:
        target_channel = channel or self.settings.stoat_channel
        self.sent_messages.append(
            {
                "content": content,
                "channel": target_channel,
                "channel_key": channel_key,
                "reply_to_id": reply_to_id,
                "embeds": embeds,
                "masquerade": masquerade,
                "meta": meta or {},
            }
        )
        if not self.settings.stoat_enabled:
            return StoatDeliveryResult(ok=False, channel=target_channel, error="stoat_disabled")

        webhook_url = self._resolve_webhook_url(target_channel, channel_key)
        bot_token = (self.settings.stoat_bot_token or "").strip() or None
        payload = self._build_payload(
            content,
            reply_to_id=reply_to_id,
            embeds=embeds,
            masquerade=masquerade,
        )

        mode = self.settings.stoat_delivery_mode
        attempts: list[str]
        if mode == "webhook_only":
            attempts = ["webhook"]
        elif mode == "bot_only":
            attempts = ["bot"]
        elif mode == "bot_first":
            attempts = ["bot", "webhook"]
        else:
            attempts = ["webhook", "bot"]

        last_err = "missing_stoat_credentials"
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as session:
                for via in attempts:
                    if via == "webhook" and webhook_url:
                        res = await self._deliver_via_webhook(
                            session, webhook_url, payload, target_channel, channel_key
                        )
                        if res.ok:
                            return res
                        last_err = res.error or last_err
                    elif via == "bot" and bot_token and target_channel:
                        res = await self._deliver_via_bot(
                            session, bot_token, target_channel, payload, channel_key
                        )
                        if res.ok:
                            return res
                        last_err = res.error or last_err
        except Exception as exc:
            logger.warning("Stoat delivery failed safely: %s", exc)
            return StoatDeliveryResult(ok=False, channel=target_channel, error=str(exc))

        return StoatDeliveryResult(ok=False, channel=target_channel, error=last_err)

    @staticmethod
    def format_risk_alert(risk_state: RiskState, max_dd_pct: float) -> tuple[str, list[dict[str, Any]]]:
        posture = "Entries Restricted" if not risk_state.entries_allowed else "Entries Active"
        content = f"⚠️ **RISK GUARD** · `{risk_state.level.value}` · {posture}"
        embed = {
            "title": f"⚠️ Risk Guard · {risk_state.level.value}",
            "description": (
                f"**Daily DD:** `{risk_state.daily_drawdown_pct * 100:.1f}%` / `{max_dd_pct * 100:.1f}%`\n"
                f"**Posture:** **{posture}**\n"
                f"**Open Positions:** `{risk_state.open_positions_count}`"
            ),
            "colour": COLOR_CRITICAL if not risk_state.entries_allowed else COLOR_WATCH,
        }
        return content, [embed]

    @staticmethod
    def format_market_pulse(
        mode: str,
        market_states: dict[str, MarketStateSnapshot],
        open_positions: list[Position],
        risk_state: RiskState,
        symbols_cfg: dict[str, Any] | None = None,
    ) -> tuple[str, list[dict[str, Any]]]:
        content = (
            f"📡 **MARKET PULSE** · Mode `{mode}` · Risk `{risk_state.level.value}` · "
            f"Analyzed `{len(market_states)}` · Open `{len(open_positions)}`"
        )
        lines: list[str] = []
        if not market_states:
            lines.append("No symbols active.")
        elif len(market_states) <= 12:
            for sym, ms in sorted(market_states.items()):
                bias = (
                    "🟢 Bull"
                    if "BULLISH" in ms.momentum_state.value
                    else ("🔴 Bear" if "BEARISH" in ms.momentum_state.value else "⚪ Neutral")
                )
                lines.append(f"- `{sym}` `{format_price(ms.close)}` · {bias}")
        else:
            grouped: dict[str, list[MarketStateSnapshot]] = {}
            for sym, ms in market_states.items():
                grp = getattr(symbols_cfg.get(sym), "submarket", "other") if symbols_cfg and sym in symbols_cfg else "other"
                grouped.setdefault(grp, []).append(ms)
            for grp, items in sorted(grouped.items()):
                bull = sum(1 for s in items if "BULLISH" in s.momentum_state.value)
                bear = sum(1 for s in items if "BEARISH" in s.momentum_state.value)
                lines.append(f"- **{grp}** (`{len(items)}`): 🟢 {bull} Bull · 🔴 {bear} Bear")
            if open_positions:
                open_str = " · ".join(
                    f"`{p.symbol}` {p.direction.value} (`{p.unrealized_r():+.2f}R`)"
                    for p in open_positions[:8]
                )
                lines.append("")
                lines.append(f"**Open:** {open_str}")

        embed = {
            "title": f"📡 Market Pulse · {len(market_states)} Instruments",
            "description": "\n".join(lines)[:1950],
            "colour": COLOR_LONG,
        }
        return content, [embed]

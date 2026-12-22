"""Discord Bot API v10 + Webhook adapter with idempotent channel discovery."""

from __future__ import annotations

import json
import logging
from typing import Any

import aiohttp

from backend.config.settings import NotificationSettings
from backend.core.enums import NotificationEventType
from backend.core.models import NotificationEvent
from backend.notifications.base import DeliveryResult
from backend.notifications.formatters import format_discord_payload, format_discord_root_update_payload

logger = logging.getLogger(__name__)

_DESIRED_CHANNELS: tuple[tuple[str, str], ...] = (
    ("live-feed", "📡・live-feed"),
    ("metals", "🥇・metals"),
    ("volatility-indices", "⚡・volatility-indices"),
    ("crash-boom", "💥・crash-boom"),
    ("jump-indices", "🦘・jump-indices"),
    ("step-indices", "🪜・step-indices"),
    ("range-break", "📦・range-break"),
    ("daily-reset", "🔄・daily-reset"),
    ("forex-majors", "💱・forex-majors"),
    ("forex-minors", "🌐・forex-minors"),
    ("fx-baskets", "🧺・fx-baskets"),
    ("crypto-signals", "🪙・crypto-signals"),
    ("stock-indices", "📈・stock-indices"),
    ("commodities", "🛢・commodities"),
)


class DiscordAdapter:
    name = "discord"

    def __init__(self, settings: NotificationSettings, api_base: str = "https://discord.com/api/v10") -> None:
        self.cfg = settings
        self.api_base = api_base.rstrip("/")
        self.channel_ids: dict[str, str] = dict(settings.discord_channel_map)
        _alias_fallbacks: tuple[tuple[str, tuple[str, ...]], ...] = (
            ("crash-boom", ("crash-indices", "boom-indices")),
            ("forex-majors", ("forex",)),
            ("forex-minors", ("forex",)),
            ("fx-baskets", ("baskets",)),
            ("crypto-signals", ("crypto",)),
            ("stock-indices", ("indices", "stocks")),
            ("daily-reset", ("drift-switch",)),
        )
        for canonical, aliases in _alias_fallbacks:
            if canonical not in self.channel_ids:
                for alias in aliases:
                    if self.channel_ids.get(alias):
                        self.channel_ids[canonical] = self.channel_ids[alias]
                        break
        self.default_channel_id = settings.discord_default_channel_id
        self._session: aiohttp.ClientSession | None = None
        self._channels_ready = False

    def is_configured(self) -> bool:
        return bool(
            self.cfg.discord_enabled
            and (self.cfg.discord_bot_token or self.cfg.discord_webhook)
        )

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=15),
                trust_env=True,
            )
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def _api_req(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> tuple[int, Any, float | None]:
        session = await self._get_session()
        headers = {
            "Authorization": f"Bot {self.cfg.discord_bot_token}",
            "Content-Type": "application/json",
            "User-Agent": "DiscordBot (Pirate-AMTS-v6, 6.0)",
        }
        async with session.request(method, f"{self.api_base}{path}", json=payload, headers=headers) as resp:
            text = await resp.text()
            data = None
            if text:
                try:
                    data = json.loads(text)
                except json.JSONDecodeError:
                    data = {"raw": text[:200]}
            retry_after = None
            if resp.status == 429 and isinstance(data, dict):
                retry_after = float(data.get("retry_after", 1.5)) + 0.25
            return resp.status, data, retry_after

    async def ensure_bot_channels(self) -> int:
        """Discover existing AMTS category & channels before creating any missing ones."""
        if not self.cfg.discord_bot_token or not self.cfg.discord_guild_id:
            return len(self.channel_ids)
        status, guild_channels, _ = await self._api_req(
            "GET", f"/guilds/{self.cfg.discord_guild_id}/channels"
        )
        if status != 200 or not isinstance(guild_channels, list):
            return len(self.channel_ids)

        category = next(
            (c for c in guild_channels if c.get("type") == 4 and c.get("name") == "AMTS • Live Markets"),
            None,
        )
        if category:
            cat_id = str(category["id"])
        else:
            cs, created_cat, _ = await self._api_req(
                "POST",
                f"/guilds/{self.cfg.discord_guild_id}/channels",
                {"name": "AMTS • Live Markets", "type": 4, "position": 0},
            )
            if cs not in (200, 201) or not isinstance(created_cat, dict):
                return len(self.channel_ids)
            cat_id = str(created_cat["id"])
            guild_channels.append(created_cat)

        for key, ch_name in _DESIRED_CHANNELS:
            if key in self.channel_ids:
                continue
            existing = next(
                (
                    c
                    for c in guild_channels
                    if str(c.get("parent_id")) == cat_id and c.get("name") == ch_name
                ),
                None,
            )
            if existing:
                self.channel_ids[key] = str(existing["id"])
                continue
            cs, created, _ = await self._api_req(
                "POST",
                f"/guilds/{self.cfg.discord_guild_id}/channels",
                {
                    "name": ch_name,
                    "type": 0,
                    "parent_id": cat_id,
                    "topic": f"Pirate AMTS v6 live market notifications • {key}",
                },
            )
            if cs in (200, 201) and isinstance(created, dict):
                self.channel_ids[key] = str(created["id"])
                guild_channels.append(created)
        if not self.default_channel_id:
            self.default_channel_id = self.channel_ids.get("live-feed", "")
        self._channels_ready = True
        return len(self.channel_ids)

    async def deliver(
        self,
        event: NotificationEvent,
        *,
        thread_context: dict[str, Any] | None = None,
    ) -> DeliveryResult:
        if not self.is_configured():
            return DeliveryResult(ok=False, provider=self.name, error="discord_unconfigured")

        thread_title, payload = format_discord_payload(event)
        ctx = thread_context or {}
        existing_thread = ctx.get("discord_thread_id")

        if self.cfg.discord_bot_token:
            if not self._channels_ready and self.cfg.discord_guild_id:
                await self.ensure_bot_channels()

            is_followup = event.event_type in (
                NotificationEventType.POSITION_ACTIVE,
                NotificationEventType.POSITION_UPDATE,
                NotificationEventType.BREAKEVEN_REACHED,
                NotificationEventType.STOP_UPDATED,
                NotificationEventType.PARTIAL_PROFIT,
                NotificationEventType.RUNNER_ACTIVE,
                NotificationEventType.TAKE_PROFIT_HIT,
                NotificationEventType.POSITION_CLOSED,
                NotificationEventType.SIGNAL_INVALIDATED,
            )
            if is_followup and existing_thread:
                status, data, retry_after = await self._api_req(
                    "POST", f"/channels/{existing_thread}/messages", payload
                )
                if status in (200, 201) and isinstance(data, dict):
                    # Best-effort root channel message status update (never fails delivery)
                    root_ch = ctx.get("discord_channel_id")
                    root_msg = ctx.get("discord_root_msg_id")
                    if root_ch and root_msg and event.event_type != NotificationEventType.POSITION_UPDATE:
                        try:
                            patch_body = format_discord_root_update_payload(event)
                            await self._api_req("PATCH", f"/channels/{root_ch}/messages/{root_msg}", patch_body)
                        except Exception as exc:
                            logger.debug("Discord root PATCH skipped: %s", exc)
                    return DeliveryResult(
                        ok=True,
                        provider=self.name,
                        status_code=status,
                        channel=str(root_ch or existing_thread),
                        message_id=str(data.get("id", "")),
                        thread_id=str(existing_thread),
                    )
                if status == 429 or status >= 500:
                    return DeliveryResult(
                        ok=False,
                        provider=self.name,
                        status_code=status,
                        retryable=True,
                        retry_after_sec=retry_after,
                        error=f"discord_http_{status}",
                    )

            channel_id = self.channel_ids.get(event.channel_slug) or self.default_channel_id
            if not channel_id:
                if self.cfg.discord_webhook:
                    return await self._deliver_webhook(payload, existing_thread)
                return DeliveryResult(ok=False, provider=self.name, error="missing_discord_channel")

            status, data, retry_after = await self._api_req(
                "POST", f"/channels/{channel_id}/messages", payload
            )
            if status in (200, 201) and isinstance(data, dict):
                msg_id = str(data.get("id", ""))
                thread_id: str | None = None
                if event.event_type in (NotificationEventType.NEW_SIGNAL, NotificationEventType.POSITION_ACTIVE) and msg_id:
                    ts, tdata, _ = await self._api_req(
                        "POST",
                        f"/channels/{channel_id}/messages/{msg_id}/threads",
                        {"name": thread_title[:100], "auto_archive_duration": 1440},
                    )
                    if ts in (200, 201) and isinstance(tdata, dict):
                        thread_id = str(tdata.get("id"))
                return DeliveryResult(
                    ok=True,
                    provider=self.name,
                    status_code=status,
                    channel=channel_id,
                    message_id=msg_id,
                    thread_id=thread_id,
                )
            if status in (401, 403) and self.cfg.discord_webhook:
                logger.warning("Discord Bot API returned %s; falling back to configured webhook", status)
                return await self._deliver_webhook(payload, existing_thread)
            return DeliveryResult(
                ok=False,
                provider=self.name,
                status_code=status,
                retryable=(status == 429 or status >= 500),
                retry_after_sec=retry_after,
                error=f"discord_http_{status}",
            )

        return await self._deliver_webhook(payload, existing_thread)

    async def _deliver_webhook(
        self,
        payload: dict[str, Any],
        existing_thread: str | None,
    ) -> DeliveryResult:
        if not self.cfg.discord_webhook:
            return DeliveryResult(ok=False, provider=self.name, error="discord_unconfigured")
        session = await self._get_session()
        url = f"{self.cfg.discord_webhook}?wait=true"
        if existing_thread:
            url += f"&thread_id={existing_thread}"
        async with session.post(url, json=payload) as resp:
            text = await resp.text()
            data = json.loads(text) if text else {}
            if resp.status in (200, 201, 204):
                return DeliveryResult(
                    ok=True,
                    provider=self.name,
                    status_code=resp.status,
                    channel="webhook",
                    message_id=str(data.get("id", "")) if isinstance(data, dict) else None,
                    thread_id=str(existing_thread) if existing_thread else None,
                )
            retry_after = float(data.get("retry_after", 1.5)) + 0.25 if resp.status == 429 and isinstance(data, dict) else None
            return DeliveryResult(
                ok=False,
                provider=self.name,
                status_code=resp.status,
                retryable=(resp.status == 429 or resp.status >= 500),
                retry_after_sec=retry_after,
                error=f"discord_webhook_http_{resp.status}",
            )

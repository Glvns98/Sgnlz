"""Slack Block Kit adapter (Bot API + market-channel routing + Webhook fallback + 429 Retry-After)."""

from __future__ import annotations

import logging
from typing import Any

import aiohttp

from backend.config.settings import NotificationSettings
from backend.core.models import NotificationEvent
from backend.notifications.base import DeliveryResult
from backend.notifications.formatters import format_slack_payload

logger = logging.getLogger(__name__)

_FALLBACK_SLACK_CHANNEL_IDS: dict[str, str] = {
    "live-feed": "C09C9FGM8QY",
    "trading": "C09C9FGM8QY",
    "volatility-indices": "C0CJWBD99QD",
    "crash-boom": "C0CJWBE5E2Z",
    "step-indices": "C0CJWBERH4M",
    "jump-indices": "C0CK3GTA76V",
    "range-break": "C0CKW1NCZR6",
    "daily-reset": "C0CJWBH79RT",
    "forex-majors": "C0CJWBHVAMT",
    "forex-minors": "C0CKW1QGPEU",
    "fx-baskets": "C0CJZM5LS4E",
    "metals": "C0CK5BEUT1S",
    "commodities": "C0CK5BEUT1S",
    "crypto-signals": "C0CK3GYBY7K",
    "stock-indices": "C0CK1ERLNNN",
}

_CHANNEL_ALIASES: dict[str, str] = {
    "metals-commodities": "metals",
    "trading": "live-feed",
}


class SlackAdapter:
    name = "slack"

    def __init__(self, settings: NotificationSettings, api_base: str = "https://slack.com/api") -> None:
        self.cfg = settings
        self.api_base = api_base.rstrip("/")
        self._session: aiohttp.ClientSession | None = None
        self.channel_ids: dict[str, str] = {}
        self._channels_ready = False

    def is_configured(self) -> bool:
        return bool(
            self.cfg.slack_enabled
            and (self.cfg.slack_webhook_url or (self.cfg.slack_bot_token and self.cfg.slack_channel))
        )

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=12),
                trust_env=True,
            )
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def ensure_channels(self) -> int:
        """Discover Slack market channels once so signals route to channels watched by my-reddit-app."""
        if not self.cfg.slack_bot_token:
            return len(self.channel_ids)
        session = await self._get_session()
        headers = {"Authorization": f"Bearer {self.cfg.slack_bot_token}"}
        try:
            async with session.get(
                f"{self.api_base}/conversations.list?types=public_channel,private_channel&exclude_archived=true&limit=200",
                headers=headers,
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    if isinstance(data, dict) and data.get("ok"):
                        for ch in data.get("channels", []):
                            raw_name = str(ch.get("name") or "").lower().strip()
                            ch_id = str(ch.get("id") or "").strip()
                            if not raw_name or not ch_id:
                                continue
                            self.channel_ids[raw_name] = ch_id
                            alias = _CHANNEL_ALIASES.get(raw_name)
                            if alias:
                                self.channel_ids[alias] = ch_id
                            if raw_name == "metals-commodities":
                                self.channel_ids["commodities"] = ch_id
        except Exception as exc:
            logger.debug("Slack channel discovery skipped: %s", exc)
        # Only populate workspace fallback IDs when targeting the real Slack API (never override mock tests)
        if "slack.com" in self.api_base:
            for slug, cid in _FALLBACK_SLACK_CHANNEL_IDS.items():
                self.channel_ids.setdefault(slug, cid)
        self._channels_ready = True
        return len(self.channel_ids)

    def _resolve_channel(self, event: NotificationEvent, ctx: dict[str, Any]) -> str:
        if ctx.get("slack_channel"):
            return str(ctx["slack_channel"])
        slug = (event.channel_slug or "").lower().strip()
        if slug and slug in self.channel_ids:
            return self.channel_ids[slug]
        return self.cfg.slack_channel

    async def deliver(
        self,
        event: NotificationEvent,
        *,
        thread_context: dict[str, Any] | None = None,
    ) -> DeliveryResult:
        if not self.is_configured():
            return DeliveryResult(ok=False, provider=self.name, error="slack_unconfigured")

        if self.cfg.slack_bot_token and not self._channels_ready:
            await self.ensure_channels()

        text, blocks, color = format_slack_payload(event)
        ctx = thread_context or {}
        thread_ts = ctx.get("slack_thread_ts")
        channel = self._resolve_channel(event, ctx)
        session = await self._get_session()

        if self.cfg.slack_bot_token and channel:
            payload: dict[str, Any] = {
                "channel": channel,
                "text": text,
                "attachments": [{"color": color, "blocks": blocks}],
            }
            if thread_ts:
                payload["thread_ts"] = thread_ts
            headers = {"Authorization": f"Bearer {self.cfg.slack_bot_token}"}
            async with session.post(f"{self.api_base}/chat.postMessage", headers=headers, json=payload) as resp:
                data = await resp.json()
                err = str(data.get("error", "")) if isinstance(data, dict) else ""
                if resp.status == 429 or err == "ratelimited":
                    ra = resp.headers.get("Retry-After")
                    return DeliveryResult(
                        ok=False,
                        provider=self.name,
                        status_code=resp.status,
                        retryable=True,
                        retry_after_sec=float(ra) if ra else 1.5,
                        channel=channel,
                        error="ratelimited",
                    )
                if data.get("ok"):
                    ts = str(data.get("ts")) if data.get("ts") else None
                    return DeliveryResult(
                        ok=True,
                        provider=self.name,
                        status_code=resp.status,
                        channel=str(data.get("channel", channel)),
                        message_id=ts,
                        thread_id=thread_ts or ts,
                    )
                return DeliveryResult(
                    ok=False,
                    provider=self.name,
                    status_code=resp.status,
                    retryable=resp.status >= 500,
                    channel=channel,
                    error=err or f"slack_http_{resp.status}",
                )

        if self.cfg.slack_webhook_url:
            wh_payload = {"text": text, "attachments": [{"color": color, "blocks": blocks}]}
            async with session.post(self.cfg.slack_webhook_url, json=wh_payload) as resp:
                if resp.status < 300:
                    return DeliveryResult(ok=True, provider=self.name, status_code=resp.status, channel=channel)
                ra = resp.headers.get("Retry-After")
                return DeliveryResult(
                    ok=False,
                    provider=self.name,
                    status_code=resp.status,
                    retryable=(resp.status == 429 or resp.status >= 500),
                    retry_after_sec=float(ra) if ra else None,
                    channel=channel,
                    error=f"slack_webhook_http_{resp.status}",
                )
        return DeliveryResult(ok=False, provider=self.name, error="missing_slack_credentials")

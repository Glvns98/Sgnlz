"""Slack Block Kit adapter (Bot API + Webhook fallback, threading, 429 Retry-After)."""

from __future__ import annotations

import logging
from typing import Any

import aiohttp

from backend.config.settings import NotificationSettings
from backend.core.models import NotificationEvent
from backend.notifications.base import DeliveryResult
from backend.notifications.formatters import format_slack_payload

logger = logging.getLogger(__name__)


class SlackAdapter:
    name = "slack"

    def __init__(self, settings: NotificationSettings, api_base: str = "https://slack.com/api") -> None:
        self.cfg = settings
        self.api_base = api_base.rstrip("/")
        self._session: aiohttp.ClientSession | None = None

    def is_configured(self) -> bool:
        return bool(
            self.cfg.slack_enabled
            and (self.cfg.slack_webhook_url or (self.cfg.slack_bot_token and self.cfg.slack_channel))
        )

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12))
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def deliver(
        self,
        event: NotificationEvent,
        *,
        thread_context: dict[str, Any] | None = None,
    ) -> DeliveryResult:
        if not self.is_configured():
            return DeliveryResult(ok=False, provider=self.name, error="slack_unconfigured")

        text, blocks, color = format_slack_payload(event)
        ctx = thread_context or {}
        thread_ts = ctx.get("slack_thread_ts")
        channel = ctx.get("slack_channel") or self.cfg.slack_channel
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

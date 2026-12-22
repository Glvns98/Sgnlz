"""Reddit OAuth publisher + sanitized local Markdown outbox adapter."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import aiohttp

from backend.config.settings import NotificationSettings
from backend.core.models import NotificationEvent
from backend.notifications.base import DeliveryResult
from backend.notifications.formatters import format_reddit_payload

logger = logging.getLogger(__name__)


class RedditAdapter:
    name = "reddit"

    def __init__(self, settings: NotificationSettings, api_base: str = "https://oauth.reddit.com") -> None:
        self.cfg = settings
        self.api_base = api_base.rstrip("/")
        self._session: aiohttp.ClientSession | None = None

    def is_configured(self) -> bool:
        return bool(self.cfg.reddit_enabled)

    def has_oauth(self) -> bool:
        return bool(
            self.cfg.reddit_subreddit
            and self.cfg.reddit_client_id
            and self.cfg.reddit_client_secret
            and self.cfg.reddit_username
            and self.cfg.reddit_password
        )

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    def _write_outbox(self, event: NotificationEvent, title: str, body: str) -> str:
        outbox = Path(self.cfg.reddit_outbox_dir)
        group_dir = outbox / (event.position_id or event.signal_id or "general")
        group_dir.mkdir(parents=True, exist_ok=True)
        fname = f"{int(event.created_at)}_{event.event_type.value.lower()}.md"
        path = group_dir / fname
        path.write_text(f"# {title}\n\n{body}\n", encoding="utf-8")
        return str(path)

    async def _oauth_token(self, session: aiohttp.ClientSession) -> str | None:
        auth = aiohttp.BasicAuth(self.cfg.reddit_client_id, self.cfg.reddit_client_secret)
        headers = {"User-Agent": "pirate-amts-v6/6.0"}
        async with session.post(
            "https://www.reddit.com/api/v1/access_token",
            auth=auth,
            headers=headers,
            data={
                "grant_type": "password",
                "username": self.cfg.reddit_username,
                "password": self.cfg.reddit_password,
            },
        ) as resp:
            if resp.status >= 400:
                return None
            data = await resp.json()
            return str(data.get("access_token")) if data.get("access_token") else None

    async def deliver(
        self,
        event: NotificationEvent,
        *,
        thread_context: dict[str, Any] | None = None,
    ) -> DeliveryResult:
        if not self.cfg.reddit_enabled:
            return DeliveryResult(ok=False, provider=self.name, error="reddit_disabled")

        title, body = format_reddit_payload(event)
        outbox_path = self._write_outbox(event, title, body)

        if not self.has_oauth():
            # Clean local outbox archival when OAuth credentials are not configured yet
            return DeliveryResult(
                ok=True,
                provider=self.name,
                status_code=200,
                channel="local_outbox",
                outbox_path=outbox_path,
            )

        session = await self._get_session()
        token = await self._oauth_token(session)
        if not token:
            return DeliveryResult(
                ok=False,
                provider=self.name,
                retryable=True,
                outbox_path=outbox_path,
                error="reddit_oauth_failed",
            )

        headers = {"Authorization": f"bearer {token}", "User-Agent": "pirate-amts-v6/6.0"}
        parent_post_id = (thread_context or {}).get("reddit_post_id")

        if parent_post_id and str(parent_post_id).startswith("t3_"):
            async with session.post(
                f"{self.api_base}/api/comment",
                headers=headers,
                data={"api_type": "json", "thing_id": parent_post_id, "text": body},
            ) as resp:
                if resp.status < 300:
                    return DeliveryResult(
                        ok=True,
                        provider=self.name,
                        status_code=resp.status,
                        channel=self.cfg.reddit_subreddit,
                        message_id=str(parent_post_id),
                        thread_id=str(parent_post_id),
                        outbox_path=outbox_path,
                    )
                return DeliveryResult(
                    ok=False,
                    provider=self.name,
                    status_code=resp.status,
                    retryable=(resp.status == 429 or resp.status >= 500),
                    outbox_path=outbox_path,
                    error=f"reddit_comment_http_{resp.status}",
                )

        async with session.post(
            f"{self.api_base}/api/submit",
            headers=headers,
            data={
                "api_type": "json",
                "kind": "self",
                "sr": self.cfg.reddit_subreddit,
                "title": title[:300],
                "text": body,
            },
        ) as resp:
            if resp.status < 300:
                data = await resp.json()
                post_name = (((data.get("json") or {}).get("data") or {}).get("name"))
                return DeliveryResult(
                    ok=True,
                    provider=self.name,
                    status_code=resp.status,
                    channel=self.cfg.reddit_subreddit,
                    message_id=str(post_name) if post_name else None,
                    thread_id=str(post_name) if post_name else None,
                    outbox_path=outbox_path,
                )
            ra = resp.headers.get("Retry-After")
            return DeliveryResult(
                ok=False,
                provider=self.name,
                status_code=resp.status,
                retryable=(resp.status == 429 or resp.status >= 500),
                retry_after_sec=float(ra) if ra else None,
                outbox_path=outbox_path,
                error=f"reddit_submit_http_{resp.status}",
            )

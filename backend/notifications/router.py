"""Durable SQLite Outbox Notification Router with per-provider fault isolation."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from backend.config.settings import NotificationSettings
from backend.core.enums import AlertPriority, DeliveryStatus
from backend.core.models import NotificationEvent
from backend.notifications.base import NotificationProvider
from backend.notifications.discord_adapter import DiscordAdapter
from backend.notifications.gchat_adapter import GoogleChatAdapter
from backend.notifications.reddit_adapter import RedditAdapter
from backend.notifications.slack_adapter import SlackAdapter
from backend.storage.repository import SQLiteRepository

logger = logging.getLogger(__name__)


class NotificationRouter:
    """
    Central durable notification router:
      - Enqueues canonical events into SQLite outbox (`notification_events` + `notification_deliveries`).
      - Independent async worker task per provider (`discord`, `slack`, `gchat`, `reddit`).
      - Rate limit or outage on one provider NEVER blocks others or the strategy engine.
      - Bounded retries with exponential backoff -> `DEAD_LETTER` state with manual retry API.
    """

    def __init__(
        self,
        repo: SQLiteRepository,
        settings: NotificationSettings,
        *,
        providers: dict[str, NotificationProvider] | None = None,
    ) -> None:
        self.repo = repo
        self.cfg = settings
        self.providers: dict[str, NotificationProvider] = providers or {
            "discord": DiscordAdapter(settings),
            "slack": SlackAdapter(settings),
            "gchat": GoogleChatAdapter(settings),
            "reddit": RedditAdapter(settings),
        }
        self._enabled: dict[str, bool] = {
            "discord": settings.discord_enabled,
            "slack": settings.slack_enabled,
            "gchat": settings.gchat_enabled,
            "reddit": settings.reddit_enabled,
        }
        self._min_priority: dict[str, AlertPriority] = {
            "discord": settings.min_priority,
            "slack": settings.min_slack_priority,
            "gchat": settings.min_gchat_priority,
            "reddit": settings.min_reddit_priority,
        }
        self._cooldowns: dict[str, float] = {}
        self._market_routes: dict[str, list[str]] = {}
        self._worker_tasks: dict[str, asyncio.Task[None]] = {}
        self._stop_flag: bool = False
        self._on_update = None

    def set_enabled(self, provider: str, enabled: bool) -> None:
        if provider not in self.providers:
            raise KeyError(f"Unknown notification provider: {provider}")
        self._enabled[provider] = enabled
        self.repo.set_preference(f"notif_enabled:{provider}", enabled)

    def set_market_routes(self, routes: dict[str, list[str]]) -> dict[str, list[str]]:
        """Configure per-market allowed provider lists (e.g. {'metals': ['discord', 'slack']})."""
        cleaned: dict[str, list[str]] = {}
        for cat, provs in routes.items():
            if not isinstance(provs, list):
                continue
            valid = [str(p).lower() for p in provs if str(p).lower() in self.providers]
            cleaned[str(cat).strip().lower()] = valid
        self._market_routes = cleaned
        self.repo.set_preference("notif_market_routes", cleaned)
        return cleaned

    def _restore_preferences(self) -> None:
        for name in self.providers:
            saved = self.repo.get_preference(f"notif_enabled:{name}")
            if isinstance(saved, bool):
                self._enabled[name] = saved
        saved_routes = self.repo.get_preference("notif_market_routes")
        if isinstance(saved_routes, dict):
            self._market_routes = {
                str(k).lower(): [str(p).lower() for p in v if str(p).lower() in self.providers]
                for k, v in saved_routes.items()
                if isinstance(v, list)
            }

    def start(self) -> None:
        self._restore_preferences()
        self._stop_flag = False
        for name in self.providers:
            if name not in self._worker_tasks or self._worker_tasks[name].done():
                self._worker_tasks[name] = asyncio.create_task(
                    self._provider_worker(name), name=f"NotifWorker-{name}"
                )

    async def stop(self) -> None:
        self._stop_flag = True
        tasks = list(self._worker_tasks.values())
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._worker_tasks.clear()
        for p in self.providers.values():
            await p.close()

    def enqueue(self, event: NotificationEvent) -> bool:
        """Persist event to durable outbox for eligible providers. Returns False if deduplicated/cooled down."""
        now = time.monotonic()
        if event.priority < AlertPriority.CRITICAL:
            prev = self._cooldowns.get(event.dedupe_key)
            if prev is not None and (now - prev) < self.cfg.cooldown_sec:
                return False
        cat_key = (event.market_category or "").strip().lower()
        route_allow = self._market_routes.get(cat_key) if cat_key else None
        eligible = [
            name
            for name, provider in self.providers.items()
            if self._enabled.get(name, True)
            and (route_allow is None or name in route_allow)
            and event.priority >= self._min_priority.get(name, AlertPriority.NORMAL)
            and provider.is_configured()
        ]
        if not eligible:
            return False
        inserted = self.repo.enqueue_notification(
            event, eligible, max_attempts=max(1, self.cfg.max_retries)
        )
        if inserted:
            self._cooldowns[event.dedupe_key] = now
        return inserted

    def _load_thread_context(self, event: NotificationEvent, provider_name: str) -> dict[str, Any]:
        ctx: dict[str, Any] = {}
        if event.position_id:
            pos = self.repo.get_position(event.position_id)
            if pos:
                ctx = {
                    "discord_channel_id": pos.discord_channel_id,
                    "discord_root_msg_id": pos.discord_status_msg_id,
                    "discord_thread_id": pos.discord_thread_id,
                    "slack_channel": pos.slack_channel,
                    "slack_thread_ts": pos.slack_thread_ts,
                    "gchat_space": pos.gchat_space,
                    "gchat_thread_name": pos.gchat_thread_name,
                    "reddit_post_id": pos.reddit_post_id,
                }
        # Fallback to signal-level thread linkage so POSITION_ACTIVE attaches to NEW_SIGNAL's thread!
        if event.signal_id:
            sig_ctx = self.repo.get_signal_thread_context(event.signal_id, provider_name)
            if sig_ctx:
                if provider_name == "discord":
                    ctx["discord_thread_id"] = ctx.get("discord_thread_id") or sig_ctx.get("thread_id")
                    ctx["discord_channel_id"] = ctx.get("discord_channel_id") or sig_ctx.get("channel")
                    ctx["discord_root_msg_id"] = ctx.get("discord_root_msg_id") or sig_ctx.get("message_id")
                elif provider_name == "slack":
                    ctx["slack_thread_ts"] = ctx.get("slack_thread_ts") or sig_ctx.get("thread_id") or sig_ctx.get("message_id")
                    ctx["slack_channel"] = ctx.get("slack_channel") or sig_ctx.get("channel")
                elif provider_name == "gchat":
                    ctx["gchat_thread_name"] = ctx.get("gchat_thread_name") or sig_ctx.get("thread_id")
                    ctx["gchat_space"] = ctx.get("gchat_space") or sig_ctx.get("channel")
                elif provider_name == "reddit":
                    ctx["reddit_post_id"] = ctx.get("reddit_post_id") or sig_ctx.get("thread_id") or sig_ctx.get("message_id")
        return ctx

    async def _process_provider_batch(self, provider_name: str, limit: int = 10) -> int:
        provider = self.providers[provider_name]
        due = self.repo.fetch_due_deliveries(provider_name, limit=limit)
        if not due:
            return 0
        processed = 0
        for deliv, event in due:
            processed += 1
            attempts = deliv.attempts + 1
            thread_ctx = self._load_thread_context(event, provider_name)
            try:
                res = await provider.deliver(event, thread_context=thread_ctx)
            except Exception as exc:
                err_msg = str(exc)[:200]
                if attempts >= deliv.max_attempts:
                    self.repo.update_delivery(
                        deliv.delivery_id,
                        status=DeliveryStatus.DEAD_LETTER,
                        attempts=attempts,
                        last_error=err_msg,
                    )
                else:
                    delay = self.cfg.base_backoff_sec * (2 ** (attempts - 1))
                    self.repo.update_delivery(
                        deliv.delivery_id,
                        status=DeliveryStatus.RETRYING,
                        attempts=attempts,
                        next_attempt_at=time.time() + delay,
                        last_error=err_msg,
                    )
                continue

            if res.ok:
                self.repo.update_delivery(
                    deliv.delivery_id,
                    status=DeliveryStatus.DELIVERED,
                    attempts=attempts,
                    external_message_id=res.message_id,
                    external_thread_id=res.thread_id,
                    external_channel=res.channel,
                    last_error=None,
                    delivered_at=time.time(),
                )
                if event.position_id:
                    self.repo.update_position_linkages(
                        event.position_id,
                        provider=provider_name,
                        message_id=res.message_id,
                        thread_id=res.thread_id,
                        channel=res.channel,
                    )
            else:
                err_msg = (res.error or "delivery_failed")[:200]
                if res.retryable and attempts < deliv.max_attempts:
                    delay = (
                        res.retry_after_sec
                        if res.retry_after_sec is not None
                        else self.cfg.base_backoff_sec * (2 ** (attempts - 1))
                    )
                    self.repo.update_delivery(
                        deliv.delivery_id,
                        status=DeliveryStatus.RETRYING,
                        attempts=attempts,
                        next_attempt_at=time.time() + max(0.05, min(delay, 60.0)),
                        last_error=err_msg,
                    )
                else:
                    self.repo.update_delivery(
                        deliv.delivery_id,
                        status=DeliveryStatus.DEAD_LETTER,
                        attempts=attempts,
                        last_error=err_msg,
                    )
        return processed

    async def _provider_worker(self, provider_name: str) -> None:
        while not self._stop_flag:
            try:
                if self._enabled.get(provider_name, True):
                    await self._process_provider_batch(provider_name)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error("[Outbox:%s] Worker error: %s", provider_name, exc)
            await asyncio.sleep(max(0.05, self.cfg.worker_poll_sec))

    def status_dict(self) -> dict[str, Any]:
        stats = self.repo.get_notification_stats()
        providers_info = []
        for name, prov in self.providers.items():
            p_stats = stats.get(name, {})
            providers_info.append(
                {
                    "name": name,
                    "enabled": self._enabled.get(name, True),
                    "configured": prov.is_configured(),
                    "min_priority": self._min_priority.get(name, AlertPriority.NORMAL).name,
                    "delivered": p_stats.get("DELIVERED", 0),
                    "pending": p_stats.get("PENDING", 0),
                    "retrying": p_stats.get("RETRYING", 0),
                    "dead_letter": p_stats.get("DEAD_LETTER", 0),
                }
            )
        return {
            "providers": providers_info,
            "stats_by_provider": stats,
            "market_routes": self._market_routes,
        }

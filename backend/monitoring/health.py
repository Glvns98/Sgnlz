"""Health metrics collector and supervised background task manager."""

from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import psutil

from backend.core.models import SystemEvent
from backend.storage.repository import SQLiteRepository

logger = logging.getLogger(__name__)


class SupervisedTaskManager:
    """Runs background coroutines with bounded exponential restart so tasks never silently die."""

    def __init__(self, repo: SQLiteRepository, *, max_restarts: int = 10) -> None:
        self.repo = repo
        self.max_restarts = max_restarts
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._restart_counts: dict[str, int] = {}
        self._status: dict[str, str] = {}
        self._stop_flag = False

    def start_task(self, name: str, coro_factory: Callable[[], Awaitable[None]]) -> None:
        self._restart_counts.setdefault(name, 0)
        self._status[name] = "RUNNING"
        self._tasks[name] = asyncio.create_task(self._runner(name, coro_factory), name=name)

    async def _runner(self, name: str, coro_factory: Callable[[], Awaitable[None]]) -> None:
        backoff = 1.0
        while not self._stop_flag:
            try:
                self._status[name] = "RUNNING"
                await coro_factory()
                if self._stop_flag:
                    self._status[name] = "STOPPED"
                    return
                self._status[name] = "EXITED"
                return
            except asyncio.CancelledError:
                self._status[name] = "STOPPED"
                raise
            except Exception as exc:
                self._restart_counts[name] = self._restart_counts.get(name, 0) + 1
                self._status[name] = "RESTARTING"
                logger.error("[Supervisor] Task %s crashed (%s); restart #%d", name, exc, self._restart_counts[name])
                self.repo.record_system_event(
                    SystemEvent(
                        event_id=uuid.uuid4().hex,
                        level="ERROR",
                        component=f"supervisor:{name}",
                        message=f"Worker {name} crashed and is restarting (#{self._restart_counts[name]})",
                        details={"error": str(exc)[:200]},
                    )
                )
                if self._restart_counts[name] >= self.max_restarts:
                    self._status[name] = "FAILED"
                    return
                await asyncio.sleep(min(backoff, 30.0))
                backoff *= 2.0

    async def stop_all(self) -> None:
        self._stop_flag = True
        tasks = list(self._tasks.values())
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()

    def status_dict(self) -> dict[str, Any]:
        return {
            name: {
                "state": self._status.get(name, "UNKNOWN"),
                "restarts": self._restart_counts.get(name, 0),
            }
            for name in self._status
        }


class SystemHealthMonitor:
    """Computes live process, database, and runtime telemetry."""

    def __init__(self) -> None:
        self.started_at = time.time()
        self._process = psutil.Process(os.getpid())

    def snapshot(
        self,
        *,
        db_ok: bool,
        feed_health: dict[str, Any],
        notifications_health: dict[str, Any],
        open_positions_count: int,
        paused: bool,
        workers: dict[str, Any],
    ) -> dict[str, Any]:
        mem_mb = round(self._process.memory_info().rss / (1024 * 1024), 2)
        cpu_pct = round(self._process.cpu_percent(interval=None), 1)
        return {
            "status": "ok" if db_ok else "degraded",
            "uptime_sec": int(time.time() - self.started_at),
            "db_healthy": db_ok,
            "engine_paused": paused,
            "open_positions": open_positions_count,
            "cpu_percent": cpu_pct,
            "memory_mb": mem_mb,
            "feed": feed_health,
            "notifications": notifications_health,
            "workers": workers,
        }

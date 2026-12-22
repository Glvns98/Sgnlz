"""Common provider delivery contract."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from backend.core.models import NotificationEvent


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    ok: bool
    provider: str
    status_code: int = 0
    retryable: bool = False
    retry_after_sec: float | None = None
    channel: str | None = None
    message_id: str | None = None
    thread_id: str | None = None
    outbox_path: str | None = None
    error: str | None = None


class NotificationProvider(Protocol):
    name: str

    def is_configured(self) -> bool: ...

    async def deliver(
        self,
        event: NotificationEvent,
        *,
        thread_context: dict[str, Any] | None = None,
    ) -> DeliveryResult: ...

    async def close(self) -> None: ...

"""Compatibility shim re-exporting Pirate AMTS v6 NotificationRouter."""

from backend.notifications.router import NotificationRouter

__all__ = ["NotificationRouter"]

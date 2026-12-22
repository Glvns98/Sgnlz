"""Compatibility shim re-exporting Pirate AMTS v6 GoogleChatAdapter."""

from backend.notifications.base import DeliveryResult as GoogleChatDeliveryResult
from backend.notifications.gchat_adapter import GoogleChatAdapter, GoogleChatAdapter as GoogleChatNotifier

__all__ = ["GoogleChatAdapter", "GoogleChatDeliveryResult", "GoogleChatNotifier"]

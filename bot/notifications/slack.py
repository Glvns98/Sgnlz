"""Compatibility shim re-exporting Pirate AMTS v6 SlackAdapter."""

from backend.notifications.base import DeliveryResult as SlackDeliveryResult
from backend.notifications.slack_adapter import SlackAdapter, SlackAdapter as SlackNotifier

__all__ = ["SlackAdapter", "SlackDeliveryResult", "SlackNotifier"]

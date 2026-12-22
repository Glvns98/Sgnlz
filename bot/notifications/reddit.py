"""Compatibility shim re-exporting Pirate AMTS v6 RedditAdapter."""

from backend.notifications.base import DeliveryResult as RedditDeliveryResult
from backend.notifications.formatters import sanitize_public_text
from backend.notifications.reddit_adapter import RedditAdapter, RedditAdapter as RedditPublisher

__all__ = ["RedditAdapter", "RedditDeliveryResult", "RedditPublisher", "sanitize_public_text"]

"""Compatibility shim forwarding legacy `bot.notifications` imports to `backend.notifications`."""

from backend.notifications.discord_adapter import DiscordAdapter
from backend.notifications.gchat_adapter import GoogleChatAdapter
from backend.notifications.reddit_adapter import RedditAdapter
from backend.notifications.router import NotificationRouter
from backend.notifications.slack_adapter import SlackAdapter

__all__ = [
    "DiscordAdapter",
    "GoogleChatAdapter",
    "NotificationRouter",
    "RedditAdapter",
    "SlackAdapter",
]

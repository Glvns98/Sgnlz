"""Deriv WebSocket transport, symbol discovery, and strictly closed 5m market data engine."""

from bot.deriv.client import DerivAPIClient, DerivAPIError, TokenBucketRateLimiter
from bot.deriv.discovery import (
    SLACK_TO_CHANNEL_KEY,
    SUBMARKET_ROUTING,
    discover_active_symbols,
    gchat_channel_key_for_profile,
    parse_active_symbols,
    routing_for,
)
from bot.deriv.market_data import MarketDataEngine

__all__ = [
    "DerivAPIClient",
    "DerivAPIError",
    "MarketDataEngine",
    "SLACK_TO_CHANNEL_KEY",
    "SUBMARKET_ROUTING",
    "TokenBucketRateLimiter",
    "discover_active_symbols",
    "gchat_channel_key_for_profile",
    "parse_active_symbols",
    "routing_for",
]

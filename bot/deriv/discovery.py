"""Dynamic Deriv symbol discovery and 12-channel market-group routing for VICE-5."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from bot.config.settings import SymbolProfile
from bot.deriv.client import DerivAPIClient
from bot.notifications.formatter import normalize_symbol_description


@dataclass(frozen=True)
class SubmarketRouting:
    group_name: str
    slack_channel: str
    channel_key: str
    reddit_flair: str
    primary_timeframe: int
    multiplier: float
    spread_bps: float
    slippage_bps: float


SUBMARKET_ROUTING: dict[str, SubmarketRouting] = {
    "random_index": SubmarketRouting(
        group_name="Volatility Indices",
        slack_channel="C0CJWBD99QD",
        channel_key="volatility-indices",
        reddit_flair="📈 #volatility-indices",
        primary_timeframe=300,
        multiplier=40.0,
        spread_bps=0.80,
        slippage_bps=0.25,
    ),
    "crash_index": SubmarketRouting(
        group_name="Crash & Boom",
        slack_channel="C0CJWBE5E2Z",
        channel_key="crash-boom",
        reddit_flair="💥 #crash-boom",
        primary_timeframe=300,
        multiplier=25.0,
        spread_bps=0.25,
        slippage_bps=0.10,
    ),
    "step_index": SubmarketRouting(
        group_name="Step Indices",
        slack_channel="C0CJWBERH4M",
        channel_key="step-indices",
        reddit_flair="🪜 #step-indices",
        primary_timeframe=300,
        multiplier=50.0,
        spread_bps=0.35,
        slippage_bps=0.10,
    ),
    "jump_index": SubmarketRouting(
        group_name="Jump Indices",
        slack_channel="C0CK3GTA76V",
        channel_key="jump-indices",
        reddit_flair="🦘 #jump-indices",
        primary_timeframe=300,
        multiplier=20.0,
        spread_bps=1.00,
        slippage_bps=0.35,
    ),
    "range_index": SubmarketRouting(
        group_name="Range Break",
        slack_channel="C0CKW1NCZR6",
        channel_key="range-break",
        reddit_flair="📦 #range-break",
        primary_timeframe=300,
        multiplier=30.0,
        spread_bps=0.30,
        slippage_bps=0.10,
    ),
    "range_break": SubmarketRouting(
        group_name="Range Break",
        slack_channel="C0CKW1NCZR6",
        channel_key="range-break",
        reddit_flair="📦 #range-break",
        primary_timeframe=300,
        multiplier=30.0,
        spread_bps=0.30,
        slippage_bps=0.10,
    ),
    "random_daily": SubmarketRouting(
        group_name="Daily Reset",
        slack_channel="C0CJWBH79RT",
        channel_key="daily-reset",
        reddit_flair="🔄 #daily-reset",
        primary_timeframe=300,
        multiplier=40.0,
        spread_bps=1.50,
        slippage_bps=0.40,
    ),
    "forex_basket": SubmarketRouting(
        group_name="FX Baskets",
        slack_channel="C0CJZM5LS4E",
        channel_key="fx-baskets",
        reddit_flair="🧺 #fx-baskets",
        primary_timeframe=300,
        multiplier=50.0,
        spread_bps=0.16,
        slippage_bps=0.04,
    ),
    "commodity_basket": SubmarketRouting(
        group_name="Metals & Commodities",
        slack_channel="C0CK5BEUT1S",
        channel_key="metals",
        reddit_flair="🥇 #metals",
        primary_timeframe=300,
        multiplier=50.0,
        spread_bps=0.80,
        slippage_bps=0.25,
    ),
    "metals": SubmarketRouting(
        group_name="Metals & Commodities",
        slack_channel="C0CK5BEUT1S",
        channel_key="metals",
        reddit_flair="🥇 #metals",
        primary_timeframe=300,
        multiplier=50.0,
        spread_bps=1.20,
        slippage_bps=0.35,
    ),
    "energy": SubmarketRouting(
        group_name="Metals & Commodities",
        slack_channel="C0CK5BEUT1S",
        channel_key="metals",
        reddit_flair="🥇 #metals",
        primary_timeframe=300,
        multiplier=50.0,
        spread_bps=1.20,
        slippage_bps=0.35,
    ),
    "major_pairs": SubmarketRouting(
        group_name="Forex Majors",
        slack_channel="C0CJWBHVAMT",
        channel_key="forex-majors",
        reddit_flair="💱 #forex-majors",
        primary_timeframe=300,
        multiplier=100.0,
        spread_bps=0.20,
        slippage_bps=0.05,
    ),
    "minor_pairs": SubmarketRouting(
        group_name="Forex Minors",
        slack_channel="C0CKW1QGPEU",
        channel_key="forex-minors",
        reddit_flair="🌐 #forex-minors",
        primary_timeframe=300,
        multiplier=100.0,
        spread_bps=0.28,
        slippage_bps=0.08,
    ),
    "non_stable_coin": SubmarketRouting(
        group_name="Crypto",
        slack_channel="C0CK3GYBY7K",
        channel_key="crypto-signals",
        reddit_flair="₿ #crypto-signals",
        primary_timeframe=300,
        multiplier=25.0,
        spread_bps=0.80,
        slippage_bps=0.25,
    ),
    "americas_OTC": SubmarketRouting(
        group_name="Stock Indices",
        slack_channel="C0CK1ERLNNN",
        channel_key="stock-indices",
        reddit_flair="📊 #stock-indices",
        primary_timeframe=300,
        multiplier=50.0,
        spread_bps=0.65,
        slippage_bps=0.20,
    ),
    "asia_oceania_OTC": SubmarketRouting(
        group_name="Stock Indices",
        slack_channel="C0CK1ERLNNN",
        channel_key="stock-indices",
        reddit_flair="📊 #stock-indices",
        primary_timeframe=300,
        multiplier=50.0,
        spread_bps=0.75,
        slippage_bps=0.20,
    ),
    "europe_OTC": SubmarketRouting(
        group_name="Stock Indices",
        slack_channel="C0CK1ERLNNN",
        channel_key="stock-indices",
        reddit_flair="📊 #stock-indices",
        primary_timeframe=300,
        multiplier=50.0,
        spread_bps=0.55,
        slippage_bps=0.15,
    ),
}

_MARKET_FALLBACK_ROUTING: dict[str, SubmarketRouting] = {
    "cryptocurrency": SUBMARKET_ROUTING["non_stable_coin"],
    "indices": SUBMARKET_ROUTING["americas_OTC"],
    "commodities": SUBMARKET_ROUTING["metals"],
    "forex": SUBMARKET_ROUTING["minor_pairs"],
    "synthetic_index": SUBMARKET_ROUTING["random_index"],
}

_DEFAULT_ROUTING = SubmarketRouting(
    group_name="General Markets",
    slack_channel="C09C9FGM8QY",
    channel_key="trading",
    reddit_flair="🌐 #trading · Pulse & EOD",
    primary_timeframe=300,
    multiplier=50.0,
    spread_bps=2.0,
    slippage_bps=0.5,
)

SLACK_TO_CHANNEL_KEY: dict[str, str] = {
    "C09C9FGM8QY": "trading",
    "C0CJWBD99QD": "volatility-indices",
    "C0CJWBE5E2Z": "crash-boom",
    "C0CJWBERH4M": "step-indices",
    "C0CK3GTA76V": "jump-indices",
    "C0CKW1NCZR6": "range-break",
    "C0CJWBH79RT": "daily-reset",
    "C0CJWBHVAMT": "forex-majors",
    "C0CKW1QGPEU": "forex-minors",
    "C0CJZM5LS4E": "fx-baskets",
    "C0CK5BEUT1S": "metals",
    "C0CK3GYBY7K": "crypto-signals",
    "C0CK1ERLNNN": "stock-indices",
}


def routing_for(market: str, submarket: str) -> SubmarketRouting:
    if submarket in SUBMARKET_ROUTING:
        return SUBMARKET_ROUTING[submarket]
    return _MARKET_FALLBACK_ROUTING.get(market, _DEFAULT_ROUTING)


def gchat_channel_key_for_profile(profile: SymbolProfile) -> str:
    """Resolve canonical market-group channel key for Google Chat space/webhook routing."""
    if profile.gchat_channel_key:
        return profile.gchat_channel_key
    if profile.slack_channel and profile.slack_channel in SLACK_TO_CHANNEL_KEY:
        return SLACK_TO_CHANNEL_KEY[profile.slack_channel]
    return routing_for(profile.market, profile.submarket).channel_key


def _tiered_friction_for_symbol(symbol: str, submarket: str, route: SubmarketRouting) -> tuple[float, float]:
    """Scale synthetic spread/slippage realistically by volatility tier so low-vol indices aren't starved."""
    sym = symbol.upper()
    sub = submarket.lower()
    if sub == "random_index":
        if sym in ("R_10", "1HZ10V", "1HZ15V"):
            return 0.20, 0.05
        if sym in ("R_25", "1HZ25V", "1HZ30V"):
            return 0.40, 0.10
    elif sub == "crash_index":
        if sym in (
            "BOOM50", "BOOM99", "BOOM100", "BOOM150N", "BOOM200",
            "CRASH50", "CRASH99", "CRASH100", "CRASH150N", "CRASH200",
        ):
            return 0.10, 0.03
    elif sub == "jump_index":
        if sym == "JD10":
            return 0.22, 0.06
        if sym == "JD25":
            return 0.50, 0.15
    return route.spread_bps, route.slippage_bps


def parse_active_symbols(
    raw_symbols: list[dict[str, Any]],
    overrides: dict[str, SymbolProfile] | None = None,
) -> dict[str, SymbolProfile]:
    """Convert Deriv active_symbols response into routed SymbolProfiles (all active enabled)."""
    result: dict[str, SymbolProfile] = {}
    override_map = overrides or {}

    for item in raw_symbols:
        if int(item.get("is_trading_suspended", 0)) == 1:
            continue
        symbol = str(item.get("underlying_symbol") or item.get("symbol") or "").strip()
        if not symbol:
            continue

        market = str(item.get("market") or "synthetic_index")
        submarket = str(item.get("submarket") or "random_index")
        name = normalize_symbol_description(
            symbol,
            str(item.get("underlying_symbol_name") or item.get("display_name") or symbol),
        )
        is_open = int(item.get("exchange_is_open", 1)) == 1
        raw_pip = item.get("pip_size") or item.get("pip")
        pip_size = float(raw_pip) if (raw_pip is not None and float(raw_pip) > 0.0) else None
        route = routing_for(market, submarket)
        spread_bps, slippage_bps = _tiered_friction_for_symbol(symbol, submarket, route)

        if symbol in override_map:
            base = override_map[symbol]
            resolved_name = normalize_symbol_description(symbol, name or base.description)
            result[symbol] = base.model_copy(
                update={
                    "enabled": True,
                    "description": resolved_name,
                    "market": market,
                    "submarket": submarket,
                    "exchange_is_open": is_open,
                    "primary_timeframe": 300,
                    "tick_size": base.tick_size or pip_size,
                    "slack_channel": base.slack_channel or route.slack_channel,
                    "gchat_channel_key": base.gchat_channel_key or route.channel_key,
                    "reddit_flair": base.reddit_flair or route.reddit_flair,
                }
            )
        else:
            result[symbol] = SymbolProfile(
                symbol=symbol,
                enabled=True,
                description=name,
                market=market,
                submarket=submarket,
                exchange_is_open=is_open,
                tick_size=pip_size,
                slack_channel=route.slack_channel,
                gchat_channel_key=route.channel_key,
                reddit_flair=route.reddit_flair,
                primary_timeframe=300,
                multiplier=route.multiplier,
                atr_stop_multiple=1.50,
                scalp_take_profit_r=1.50,
                spread_bps=spread_bps,
                slippage_bps=slippage_bps,
            )
    return result


async def discover_active_symbols(
    client: DerivAPIClient,
    overrides: dict[str, SymbolProfile] | None = None,
) -> dict[str, SymbolProfile]:
    """Fetch all active symbols (including broker-exact pip_size) from Deriv v1 WebSocket."""
    try:
        resp = await client.request({"active_symbols": "full"})
    except Exception:
        resp = await client.request({"active_symbols": "brief"})
    raw = resp.get("active_symbols", [])
    return parse_active_symbols(raw, overrides=overrides)

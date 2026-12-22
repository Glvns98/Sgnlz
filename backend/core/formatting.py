"""Canonical symbol naming, precision formatting, and market category mapping."""

from __future__ import annotations

import re

from backend.core.enums import MarketCategory

_HZ_VOL_RE = re.compile(r"^1HZ(\d+)V$", re.IGNORECASE)
_STD_VOL_RE = re.compile(r"^R_(\d+)$", re.IGNORECASE)
_BOOM_RE = re.compile(r"^BOOM(\d+)N?$", re.IGNORECASE)
_CRASH_RE = re.compile(r"^CRASH(\d+)N?$", re.IGNORECASE)
_JUMP_RE = re.compile(r"^JD(\d+)$", re.IGNORECASE)
_RANGE_RE = re.compile(r"^RB(\d+)$", re.IGNORECASE)
_BASKET_RE = re.compile(r"^WLD([A-Z]{3})$", re.IGNORECASE)
_FRX_RE = re.compile(r"^FRX([A-Z]{3})([A-Z]{3})$", re.IGNORECASE)
_CRYPTO_RE = re.compile(r"^CRY([A-Z]{2,6})USD$", re.IGNORECASE)

_CANONICAL_SYMBOL_NAMES: dict[str, str] = {
    "OTC_DJI": "Wall Street 30",
    "OTC_NDX": "US Tech 100",
    "OTC_SPC": "US 500",
    "OTC_AS51": "Australia 200",
    "OTC_HSI": "Hong Kong 50",
    "OTC_N225": "Japan 225",
    "OTC_AEX": "Netherlands 25",
    "OTC_FCHI": "France 40",
    "OTC_FTSE": "UK 100",
    "OTC_GDAXI": "Germany 40",
    "OTC_SSMI": "Swiss 20",
    "OTC_SX5E": "Euro 50",
    "RDBEAR": "Bear Market Index",
    "RDBULL": "Bull Market Index",
    "STPRNG": "Step Index 100",
    "STPRNG2": "Step Index 200",
    "STPRNG3": "Step Index 300",
    "STPRNG4": "Step Index 400",
    "STPRNG5": "Step Index 500",
    "FRXXAUUSD": "Gold/USD",
    "FRXXAGUSD": "Silver/USD",
    "FRXXPDUSD": "Palladium/USD",
    "FRXXPTUSD": "Platinum/USD",
    "WLDXAU": "Gold Basket",
}

_FOREX_MAJORS = {
    "EURUSD",
    "GBPUSD",
    "USDJPY",
    "USDCHF",
    "USDCAD",
    "AUDUSD",
    "NZDUSD",
    "FRXEURUSD",
    "FRXGBPUSD",
    "FRXUSDJPY",
    "FRXUSDCHF",
    "FRXUSDCAD",
    "FRXAUDUSD",
    "FRXNZDUSD",
}

CATEGORY_LABELS: dict[MarketCategory, str] = {
    MarketCategory.VOLATILITY_INDICES: "Volatility Indices",
    MarketCategory.CRASH_BOOM: "Crash / Boom",
    MarketCategory.JUMP_INDICES: "Jump Indices",
    MarketCategory.STEP_INDICES: "Step Indices",
    MarketCategory.RANGE_BREAK: "Range Break",
    MarketCategory.DAILY_RESET: "Daily Reset",
    MarketCategory.FOREX_MAJORS: "Forex Majors",
    MarketCategory.FOREX_MINORS: "Forex Minors",
    MarketCategory.FX_BASKETS: "FX Baskets",
    MarketCategory.METALS: "Metals",
    MarketCategory.CRYPTO: "Crypto",
    MarketCategory.STOCK_INDICES: "Stock Indices",
    MarketCategory.COMMODITIES: "Commodities",
    MarketCategory.OTHER: "Other Markets",
}

CATEGORY_CHANNEL_SLUGS: dict[MarketCategory, str] = {
    MarketCategory.VOLATILITY_INDICES: "volatility-indices",
    MarketCategory.CRASH_BOOM: "crash-boom",
    MarketCategory.JUMP_INDICES: "jump-indices",
    MarketCategory.STEP_INDICES: "step-indices",
    MarketCategory.RANGE_BREAK: "range-break",
    MarketCategory.DAILY_RESET: "daily-reset",
    MarketCategory.FOREX_MAJORS: "forex-majors",
    MarketCategory.FOREX_MINORS: "forex-minors",
    MarketCategory.FX_BASKETS: "fx-baskets",
    MarketCategory.METALS: "metals",
    MarketCategory.CRYPTO: "crypto-signals",
    MarketCategory.STOCK_INDICES: "stock-indices",
    MarketCategory.COMMODITIES: "commodities",
    MarketCategory.OTHER: "live-feed",
}


def normalize_symbol_description(symbol: str, raw_name: str = "") -> str:
    """Return a clean, unambiguous instrument display name across all asset classes."""
    sym = (symbol or "").strip().upper()
    if sym in _CANONICAL_SYMBOL_NAMES:
        return _CANONICAL_SYMBOL_NAMES[sym]
    if m := _HZ_VOL_RE.match(sym):
        return f"Volatility {m.group(1)} (1s) Index"
    if m := _STD_VOL_RE.match(sym):
        return f"Volatility {m.group(1)} Index"
    if m := _BOOM_RE.match(sym):
        return f"Boom {m.group(1)} Index"
    if m := _CRASH_RE.match(sym):
        return f"Crash {m.group(1)} Index"
    if m := _JUMP_RE.match(sym):
        return f"Jump {m.group(1)} Index"
    if m := _RANGE_RE.match(sym):
        return f"Range Break {m.group(1)} Index"
    if m := _BASKET_RE.match(sym):
        return f"{m.group(1).upper()} Basket"
    if m := _FRX_RE.match(sym):
        return f"{m.group(1).upper()}/{m.group(2).upper()}"
    if m := _CRYPTO_RE.match(sym):
        return f"{m.group(1).upper()}/USD"
    cleaned = " ".join((raw_name or "").split()).strip()
    return cleaned or symbol


def classify_market_category(
    symbol: str,
    market: str = "",
    submarket: str = "",
    subgroup: str = "",
) -> MarketCategory:
    """Deterministically classify a Deriv symbol into a canonical MarketCategory."""
    sym = (symbol or "").strip().upper()
    m = (market or "").lower()
    sm = (submarket or "").lower()
    sg = (subgroup or "").lower()

    if sym.startswith(("FRXXAU", "FRXXAG", "FRXXPD", "FRXXPT", "XAU", "XAG", "XPD", "XPT")) or "metal" in sm:
        if sym.startswith("WLD"):
            return MarketCategory.FX_BASKETS
        return MarketCategory.METALS
    if sym.startswith("CRASH") or sym.startswith("BOOM") or "crash_index" in sm or "boom" in sm:
        return MarketCategory.CRASH_BOOM
    if sym.startswith("JD") or "jump_index" in sm:
        return MarketCategory.JUMP_INDICES
    if sym.startswith("STPRNG") or "step_index" in sm:
        return MarketCategory.STEP_INDICES
    if sym.startswith("RB") or "range_break" in sm:
        return MarketCategory.RANGE_BREAK
    if sym in ("RDBEAR", "RDBULL") or "daily_reset" in sm:
        return MarketCategory.DAILY_RESET
    if _HZ_VOL_RE.match(sym) or _STD_VOL_RE.match(sym) or "continuous_indices" in sm:
        return MarketCategory.VOLATILITY_INDICES
    if sym.startswith("WLD") or "basket" in m or "basket" in sm:
        return MarketCategory.FX_BASKETS
    if sym.startswith("CRY") or "crypto" in m or "crypto" in sm:
        return MarketCategory.CRYPTO
    if sym.startswith("FRX") or m == "forex":
        if sym in _FOREX_MAJORS or "major_pairs" in sm:
            return MarketCategory.FOREX_MAJORS
        return MarketCategory.FOREX_MINORS
    if sym.startswith("OTC_") or m in ("indices", "stocks") or "indices" in sm:
        return MarketCategory.STOCK_INDICES
    if m == "commodities" or "commodit" in sg:
        return MarketCategory.COMMODITIES
    return MarketCategory.OTHER


def get_category_label(category: MarketCategory) -> str:
    return CATEGORY_LABELS.get(category, "Other Markets")


def get_channel_slug(category: MarketCategory) -> str:
    return CATEGORY_CHANNEL_SLUGS.get(category, "live-feed")


def format_price(value: float | None, decimals: int | None = None) -> str:
    """Format an instrument price cleanly with explicit or magnitude-based precision."""
    if value is None:
        return "—"
    if decimals is not None:
        dec = max(0, min(8, int(decimals)))
        return f"{value:,.{dec}f}"
    av = abs(value)
    if av == 0.0:
        return "0.0000"
    if av >= 1000.0:
        return f"{value:,.2f}"
    if av >= 10.0:
        return f"{value:,.3f}"
    if av >= 1.0:
        return f"{value:,.4f}"
    return f"{value:,.5f}"


def format_timeframe_code(sec: int | None) -> str:
    if sec is None or sec <= 0:
        return "N/A"
    if sec < 3600:
        return f"{max(1, sec // 60)}M"
    if sec < 86400:
        return f"{max(1, sec // 3600)}H"
    return f"{max(1, sec // 86400)}D"


def format_duration(seconds: int | float) -> str:
    secs = max(0, int(seconds))
    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}h {m}m"
    if m > 0:
        return f"{m}m"
    return f"{s}s"

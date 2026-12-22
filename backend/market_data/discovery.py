"""Dynamic Deriv active_symbols discovery and preset binding."""

from __future__ import annotations

import logging
import math
from typing import Any

import aiohttp

from backend.config.presets import PresetRegistry
from backend.core.formatting import (
    classify_market_category,
    get_category_label,
    get_channel_slug,
    normalize_symbol_description,
)
from backend.core.models import InstrumentMeta

logger = logging.getLogger(__name__)


def parse_active_symbols_payload(
    raw_list: list[dict[str, Any]],
    presets: PresetRegistry,
    *,
    max_symbols: int = 150,
    custom_symbols: str = "",
) -> list[InstrumentMeta]:
    """Parse Deriv `active_symbols: brief` payload into validated InstrumentMeta records."""
    allowed = (
        {s.strip().upper() for s in custom_symbols.split(",") if s.strip()}
        if custom_symbols.strip()
        else set()
    )
    discovered: list[InstrumentMeta] = []
    seen: set[str] = set()
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        if item.get("is_trading_suspended") == 1:
            continue
        if item.get("exchange_is_open") not in (None, 1, True):
            continue
        sym = str(item.get("underlying_symbol") or item.get("symbol") or "").strip()
        if not sym or sym in seen:
            continue
        if allowed and sym.upper() not in allowed:
            continue
        seen.add(sym)

        raw_name = str(item.get("underlying_symbol_name") or item.get("display_name") or sym)
        display_name = normalize_symbol_description(sym, raw_name)
        market = str(item.get("market") or "")
        submarket = str(item.get("submarket") or "")
        subgroup = str(item.get("subgroup") or "")
        category = classify_market_category(sym, market, submarket, subgroup)
        pip = float(item.get("pip_size") or item.get("pip") or 0.0001)
        decimals = max(2, min(5, int(round(-math.log10(pip))))) if pip > 0 else 4
        preset = presets.resolve(sym, category, market, submarket, subgroup)

        discovered.append(
            InstrumentMeta(
                symbol=sym,
                display_name=display_name,
                category=category,
                category_label=get_category_label(category),
                channel_slug=get_channel_slug(category),
                submarket=submarket,
                subgroup=subgroup,
                pip_size=pip,
                pip_decimals=decimals,
                is_open=bool(item.get("exchange_is_open", 1)),
                preset_id=preset.preset_id,
            )
        )

    discovered.sort(key=lambda m: (0 if m.is_open else 1, m.category.value, m.symbol))
    return discovered[:max_symbols]


async def discover_deriv_symbols(
    ws_public_url: str,
    presets: PresetRegistry,
    *,
    max_symbols: int = 150,
    custom_symbols: str = "",
    timeout_sec: float = 20.0,
) -> list[InstrumentMeta]:
    """Query Deriv public WebSocket `active_symbols: brief` (no authentication required)."""
    timeout = aiohttp.ClientTimeout(total=timeout_sec)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.ws_connect(
            ws_public_url,
            headers={"User-Agent": "Pirate-AMTS-v6/6.0"},
        ) as ws:
            await ws.send_json({"active_symbols": "brief", "req_id": 1})
            msg: dict[str, Any] = {}
            for _ in range(5):
                incoming = await ws.receive_json(timeout=15.0)
                if isinstance(incoming, dict) and ("error" in incoming or "active_symbols" in incoming):
                    msg = incoming
                    break
            if "error" in msg:
                raise RuntimeError(msg["error"].get("message", "active_symbols failed"))
            raw_list = msg.get("active_symbols", [])
            if not isinstance(raw_list, list):
                raise RuntimeError("Invalid active_symbols response payload")
            return parse_active_symbols_payload(
                raw_list,
                presets,
                max_symbols=max_symbols,
                custom_symbols=custom_symbols,
            )

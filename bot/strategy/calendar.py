"""Strict America/New_York (ET) clock normalization, economic calendar & session rollover detector.

Implements Integration Checklist #4:
  - Normalizes all incoming exchange timestamps to America/New_York (ET) with automatic DST handling.
  - Maps bar-open epoch (as emitted by Deriv & most REST/WS feeds) to bar-close ET clock slot HH:MM.
  - Evaluates +/- 5m Tier-1 macro release blackouts (CPI, NFP, FOMC) and exchange half-days.
  - Detects causal session rollovers per asset class so VICE5Brain.start_new_session() commits
    prior full-session Noise Area statistics without look-ahead bias.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

from bot.strategy.vice5_brain import AssetClass

ET_TZ = ZoneInfo("America/New_York")

# Standard US exchange early-close / half-day dates (13:00 ET close)
DEFAULT_US_HALF_DAYS: frozenset[str] = frozenset(
    {
        "2025-07-03",
        "2025-11-28",
        "2025-12-24",
        "2026-07-02",
        "2026-11-27",
        "2026-12-24",
        "2027-07-02",
        "2027-11-26",
        "2027-12-24",
    }
)


def bar_close_et(bar_open_epoch: int, timeframe_sec: int = 300) -> tuple[str, str, datetime]:
    """
    Convert a UTC bar-open Unix epoch to the bar-close timestamp in America/New_York (ET).

    Example: 09:30:00 ET open + 300s -> close timestamp "YYYY-MM-DDT09:35:00-05:00", slot "09:35".
    """
    close_utc = datetime.fromtimestamp(int(bar_open_epoch) + int(timeframe_sec), tz=UTC)
    close_et = close_utc.astimezone(ET_TZ)
    return close_et.isoformat(timespec="seconds"), close_et.strftime("%H:%M"), close_et


def parse_et_timestamp(ts: str) -> datetime:
    """Parse an ISO-8601 timestamp string and normalize it to America/New_York (ET)."""
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=ET_TZ)
    return dt.astimezone(ET_TZ)


@dataclass
class EconomicCalendar:
    """External macro-event blackout (+/- 5m around CPI/NFP/FOMC) & half-day calendar feed."""

    blackout_events_et: list[tuple[datetime, str]] = field(default_factory=list)
    half_days_et: set[str] = field(default_factory=lambda: set(DEFAULT_US_HALF_DAYS))
    default_window_minutes: int = 5

    @classmethod
    def from_file(cls, path: str | Path | None, *, window_minutes: int = 5) -> EconomicCalendar:
        """Load scheduled macro releases & half-days from YAML or JSON if present."""
        cal = cls(default_window_minutes=window_minutes)
        if not path:
            return cal
        p = Path(path)
        if not p.is_file():
            return cal
        text = p.read_text(encoding="utf-8")
        raw: Any = json.loads(text) if p.suffix.lower() == ".json" else (yaml.safe_load(text) or {})
        if not isinstance(raw, dict):
            return cal

        for hd in raw.get("half_days", []):
            if hd:
                cal.half_days_et.add(str(hd).strip())

        for ev in raw.get("macro_events", []):
            if isinstance(ev, str):
                cal.add_event(ev, "MACRO")
            elif isinstance(ev, dict) and ev.get("timestamp_et"):
                cal.add_event(str(ev["timestamp_et"]), str(ev.get("name", "MACRO")))
        return cal

    def add_event(self, timestamp_iso: str, name: str = "MACRO") -> None:
        self.blackout_events_et.append((parse_et_timestamp(timestamp_iso), name))

    def add_half_day(self, day: str | date) -> None:
        self.half_days_et.add(day.isoformat() if isinstance(day, date) else str(day).strip())

    def is_half_day(self, dt_et: datetime, asset_class: AssetClass = AssetClass.US_EQUITY) -> bool:
        """Half-day exchange closures apply to US cash equities and index futures."""
        if asset_class not in (AssetClass.US_EQUITY, AssetClass.INDEX_FUTURES):
            return False
        local = dt_et.astimezone(ET_TZ) if dt_et.tzinfo else dt_et.replace(tzinfo=ET_TZ)
        return local.strftime("%Y-%m-%d") in self.half_days_et

    def is_news_blackout(
        self,
        dt_et: datetime,
        *,
        asset_class: AssetClass = AssetClass.INDEX_FUTURES,
        window_minutes: int | None = None,
    ) -> bool:
        """True if dt_et lies within +/- window_minutes of a scheduled Tier-1 macro release."""
        if asset_class == AssetClass.SYNTHETIC_24_7:
            return False
        if not self.blackout_events_et:
            return False
        local = dt_et.astimezone(ET_TZ) if dt_et.tzinfo else dt_et.replace(tzinfo=ET_TZ)
        win = timedelta(minutes=window_minutes if window_minutes is not None else self.default_window_minutes)
        for ev_dt, _ in self.blackout_events_et:
            if abs(local - ev_dt) <= win:
                return True
        return False


def session_key_for_bar(
    bar_open_epoch: int,
    asset_class: AssetClass,
    *,
    timeframe_sec: int = 300,
    submarket: str = "",
) -> str:
    """
    Determine the canonical causal trading-session identifier for a closed bar.

    - US Equities & Americas Index Futures: anchored at 09:30 ET cash open (so the 09:35 ET
      bar close starts the new session; pre-09:30 bars belong to the prior ET session).
    - FX Majors, Metals, Crypto Perps, 24/7 Synthetics & non-US OTC indices: anchored at 00:00 UTC
      (per PDF p.12 guidance for 24-hour markets without a cash-equity close).
    """
    open_utc = datetime.fromtimestamp(int(bar_open_epoch), tz=UTC)
    if asset_class == AssetClass.US_EQUITY or (
        asset_class == AssetClass.INDEX_FUTURES and submarket in ("", "americas_OTC")
    ):
        open_et = open_utc.astimezone(ET_TZ)
        # Bars opened before 09:30 ET belong to the prior session (works for both 1m and 5m bars)
        if open_et.strftime("%H:%M") < "09:30":
            prev_day = (open_et - timedelta(days=1)).strftime("%Y-%m-%d")
            return f"ET:{prev_day}"
        return f"ET:{open_et.strftime('%Y-%m-%d')}"
    if asset_class == AssetClass.INDEX_FUTURES and submarket.lower() == "asia_oceania_otc":
        open_et = open_utc.astimezone(ET_TZ)
        # Overnight Sydney/Tokyo/HK session anchored at 18:00 ET (safe across EST & EDT)
        if open_et.strftime("%H:%M") < "18:00":
            prev_day = (open_et - timedelta(days=1)).strftime("%Y-%m-%d")
            return f"ASIA:{prev_day}"
        return f"ASIA:{open_et.strftime('%Y-%m-%d')}"
    return f"UTC:{open_utc.strftime('%Y-%m-%d')}"


class SessionTracker:
    """Tracks causal session transitions per symbol for automatic VICE5Brain rollover."""

    def __init__(self) -> None:
        self._last_session_key: dict[str, str] = {}
        self._last_close: dict[str, float] = {}

    def session_rollover_needed(
        self,
        symbol: str,
        bar_open_epoch: int,
        asset_class: AssetClass,
        *,
        timeframe_sec: int = 300,
        submarket: str = "",
    ) -> tuple[bool, str, float | None]:
        key = session_key_for_bar(
            bar_open_epoch,
            asset_class,
            timeframe_sec=timeframe_sec,
            submarket=submarket,
        )
        prev_key = self._last_session_key.get(symbol)
        prev_close = self._last_close.get(symbol)
        changed = prev_key != key
        self._last_session_key[symbol] = key
        return changed, key, prev_close

    def record_close(self, symbol: str, close_price: float) -> None:
        self._last_close[symbol] = close_price

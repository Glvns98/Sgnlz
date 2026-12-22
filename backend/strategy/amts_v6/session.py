"""IANA timezone-aware trading session filter using Python zoneinfo."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo


@dataclass(frozen=True, slots=True)
class SessionWindow:
    start_minute: int  # 0..1439 inclusive
    end_minute: int  # 0..1439 exclusive (unless wraps past midnight)

    def contains(self, minute_of_day: int) -> bool:
        if self.start_minute == self.end_minute:
            return True
        if self.start_minute < self.end_minute:
            return self.start_minute <= minute_of_day < self.end_minute
        # Overnight wrap-around (e.g. 2200-0200)
        return minute_of_day >= self.start_minute or minute_of_day < self.end_minute


def _parse_hhmm(raw: str) -> int:
    token = raw.strip()
    if len(token) != 4 or not token.isdigit():
        raise ValueError(f"Invalid session time token '{raw}' (expected HHMM)")
    hh = int(token[:2])
    mm = int(token[2:])
    if hh == 24 and mm == 0:
        return 1440
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise ValueError(f"Session time '{raw}' out of bounds")
    return hh * 60 + mm


def parse_session_windows(session_str: str) -> tuple[SessionWindow, ...]:
    """Parse single or comma-separated TradingView-style windows like '0300-0600,0800-1100'."""
    windows: list[SessionWindow] = []
    for part in (session_str or "").split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        if "-" not in cleaned:
            raise ValueError(f"Invalid session window '{cleaned}' (expected HHMM-HHMM)")
        start_raw, end_raw = cleaned.split("-", 1)
        windows.append(SessionWindow(_parse_hhmm(start_raw), _parse_hhmm(end_raw)))
    return tuple(windows)


class SessionFilter:
    """Evaluates whether a bar timestamp falls inside configured IANA session windows."""

    def __init__(
        self,
        session_str: str = "0800-1200",
        tz_name: str = "America/New_York",
        *,
        enabled: bool = False,
        allow_weekends: bool = True,
    ) -> None:
        self.enabled = enabled
        self.session_str = session_str
        self.tz_name = tz_name
        self.tz = ZoneInfo(tz_name)
        self.windows = parse_session_windows(session_str) if enabled else ()
        self.allow_weekends = allow_weekends

    def is_in_session(self, epoch_sec: int) -> bool:
        if not self.enabled or not self.windows:
            return True
        dt = datetime.fromtimestamp(epoch_sec, tz=UTC).astimezone(self.tz)
        if not self.allow_weekends and dt.weekday() >= 5:
            return False
        minute_of_day = dt.hour * 60 + dt.minute
        return any(w.contains(minute_of_day) for w in self.windows)

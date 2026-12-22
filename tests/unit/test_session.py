"""Unit tests for IANA timezone-aware session filtering."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from backend.strategy.amts_v6.session import SessionFilter, parse_session_windows


def _ts(year: int, month: int, day: int, hour: int, minute: int) -> int:
    return int(datetime(year, month, day, hour, minute, tzinfo=UTC).timestamp())


def test_parse_multi_window_and_validation() -> None:
    windows = parse_session_windows("0300-0600, 0800-1100")
    assert len(windows) == 2
    with pytest.raises(ValueError):
        parse_session_windows("bad")
    with pytest.raises(ValueError):
        parse_session_windows("2500-2600")


def test_session_filter_dst_america_new_york() -> None:
    sf = SessionFilter("0800-1200", "America/New_York", enabled=True)
    # Winter (EST = UTC-5): 08:00 NY == 13:00 UTC
    assert sf.is_in_session(_ts(2025, 1, 15, 12, 59)) is False
    assert sf.is_in_session(_ts(2025, 1, 15, 13, 0)) is True
    assert sf.is_in_session(_ts(2025, 1, 15, 16, 59)) is True
    assert sf.is_in_session(_ts(2025, 1, 15, 17, 0)) is False

    # Summer (EDT = UTC-4): 08:00 NY == 12:00 UTC
    assert sf.is_in_session(_ts(2025, 7, 15, 11, 59)) is False
    assert sf.is_in_session(_ts(2025, 7, 15, 12, 0)) is True
    assert sf.is_in_session(_ts(2025, 7, 15, 15, 59)) is True
    assert sf.is_in_session(_ts(2025, 7, 15, 16, 0)) is False


def test_session_filter_overnight_wrap_and_disabled() -> None:
    wrap = SessionFilter("2200-0200", "UTC", enabled=True)
    assert wrap.is_in_session(_ts(2025, 1, 15, 23, 30)) is True
    assert wrap.is_in_session(_ts(2025, 1, 16, 1, 15)) is True
    assert wrap.is_in_session(_ts(2025, 1, 16, 12, 0)) is False

    off = SessionFilter("0800-0900", "UTC", enabled=False)
    assert off.is_in_session(_ts(2025, 1, 16, 3, 0)) is True

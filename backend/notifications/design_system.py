"""Ultra-compact "Micro-Ticket v3" semantic notification design system for Pirate AMTS v6.

Reddit-style minimalism engineered for instant (<2s) mobile scanning across
Discord Embeds, Slack Block Kit, Google Chat Cards v2, and Reddit Markdown.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

from backend.core.enums import NotificationEventType
from backend.core.formatting import format_price
from backend.core.models import NotificationEvent

# Electric high-contrast command-center palette
HEX_BULL = "#00D26A"       # Electric Emerald
HEX_BEAR = "#FF3B5C"       # Sharp Crimson
HEX_PROTECTED = "#00C2FF"  # Electric Cyan
HEX_PROFIT = "#FFB800"     # Cyber Gold
HEX_WARNING = "#FF8A00"    # Vivid Amber
HEX_CRITICAL = "#EF4444"   # Crimson Alert
HEX_NEUTRAL = "#64748B"    # Dark Slate

INT_BULL = 0x00D26A
INT_BEAR = 0xFF3B5C
INT_PROTECTED = 0x00C2FF
INT_PROFIT = 0xFFB800
INT_WARNING = 0xFF8A00
INT_CRITICAL = 0xEF4444
INT_NEUTRAL = 0x64748B

LIFECYCLE_STAGES: tuple[str, ...] = ("Entry", "BE", "Partial", "Trail", "Exit")

Tone = Literal["bull", "bear", "protected", "profit", "warning", "critical", "neutral"]

MARKET_CATEGORY_EMOJI: dict[str, str] = {
    "metals": "🥇",
    "crash_boom": "💥",
    "volatility_indices": "🌊",
    "jump_indices": "🦘",
    "step_indices": "🪜",
    "range_break": "🔓",
    "daily_reset": "🔄",
    "forex_majors": "💱",
    "forex_minors": "🌐",
    "fx_baskets": "🧺",
    "crypto": "🪙",
    "stock_indices": "🏛️",
}

SIGNAL_TYPE_EMOJI: dict[str, str] = {
    "FLIP": "🔀",
    "PB": "🧲",
}


def _cat_emoji(category: str) -> str:
    return MARKET_CATEGORY_EMOJI.get((category or "").lower(), "🧭")


def _sig_emoji(sig_type: str) -> str:
    return SIGNAL_TYPE_EMOJI.get((sig_type or "").upper(), "✨")

_SECRET_PATTERNS = (
    re.compile(r"(?i)(token|secret|password|api_key|app_id|authorization|client_secret)\s*[:=]\s*\S+"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]+\b"),
    re.compile(r"\bpat_[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bCR\d{5,}\b|\bVRTC\d{5,}\b|\bDOT\d{5,}\b|\bROT\d{5,}\b"),  # Deriv account IDs
    re.compile(r"https?://[^\s]+/webhooks/[^\s]+", re.IGNORECASE),
    re.compile(r"https?://chat\.googleapis\.com/[^\s]+(?:key=|token=)[^\s]+", re.IGNORECASE),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\b(?:account\s*balance|balance)\s*[:=]\s*\$?[0-9,]+(?:\.[0-9]+)?", re.IGNORECASE),
    re.compile(r"\bguarantee[ds]?\s+profit\w*", re.IGNORECASE),
    re.compile(r"\brisk[-\s]?free\s+profit\w*", re.IGNORECASE),
)


def sanitize_public_text(text: str) -> str:
    """Redact credentials, account identifiers, private balances, and hype claims."""
    cleaned = text
    for pattern in _SECRET_PATTERNS:
        cleaned = pattern.sub("[REDACTED]", cleaned)
    return cleaned


def _tone_colors(tone: Tone) -> tuple[str, int]:
    return {
        "bull": (HEX_BULL, INT_BULL),
        "bear": (HEX_BEAR, INT_BEAR),
        "protected": (HEX_PROTECTED, INT_PROTECTED),
        "profit": (HEX_PROFIT, INT_PROFIT),
        "warning": (HEX_WARNING, INT_WARNING),
        "critical": (HEX_CRITICAL, INT_CRITICAL),
        "neutral": (HEX_NEUTRAL, INT_NEUTRAL),
    }[tone]


def _delta_pct(price: float, ref: float) -> str:
    if ref <= 0:
        return ""
    pct = ((price - ref) / ref) * 100.0
    return f"{pct:+.2f}%"


def _short_tf_code(raw_tf: str) -> str:
    clean = (raw_tf or "5M").strip().upper()
    if m := re.match(r"^(\d+)M$", clean):
        return f"M{m.group(1)}"
    if m := re.match(r"^(\d+)H$", clean):
        return f"H{m.group(1)}"
    if m := re.match(r"^(\d+)D$", clean):
        return f"D{m.group(1)}"
    return clean


def build_stage_ribbon(stage_index: int | None, *, style: Literal["md", "slack", "plain"] = "plain") -> str:
    """Compact 5-step Reddit-style lifecycle track."""
    if stage_index is None:
        return ""
    idx = max(0, min(len(LIFECYCLE_STAGES) - 1, stage_index))
    parts: list[str] = []
    for i, label in enumerate(LIFECYCLE_STAGES):
        if i == idx:
            if style == "md":
                parts.append(f"**{label}**")
            elif style == "slack":
                parts.append(f"*{label}*")
            else:
                parts.append(label.upper())
        else:
            parts.append(label)
    return " › ".join(parts)


def build_r_gauge(current_r: float, *, min_r: float = -1.0, max_r: float = 2.0, width: int = 10) -> str:
    """Compact monospace R-progress gauge (kept for compatibility)."""
    span = max(0.1, max_r - min_r)
    clamped = max(min_r, min(max_r, current_r))
    pos = int(round(((clamped - min_r) / span) * (width - 1)))
    zero_pos = int(round(((0.0 - min_r) / span) * (width - 1)))
    chars = ["─"] * width
    if 0 <= zero_pos < width:
        chars[zero_pos] = "│"
    if current_r >= 0:
        for i in range(min(zero_pos, pos), max(zero_pos, pos) + 1):
            if i != zero_pos:
                chars[i] = "━"
    chars[pos] = "◆"
    return f"{min_r:+.0f}R [{''.join(chars)}] {max_r:+.0f}R · {current_r:+.2f}R"


@dataclass(slots=True)
class PriceLevel:
    role: Literal["target", "entry", "limit", "stop", "current"]
    label: str
    raw_price: float
    price_str: str
    r_str: str
    delta_str: str = ""
    note: str = ""


@dataclass(slots=True)
class MetricItem:
    label: str
    value: str
    emphasis: bool = False


@dataclass(slots=True)
class TableRow:
    label: str
    col_a: str
    col_b: str = ""


@dataclass(slots=True)
class NotificationSpec:
    event_type: NotificationEventType
    trade_ref: str
    kicker: str
    headline: str
    subheadline: str
    tone: Tone
    color_hex: str
    color_int: int
    material_icon: str
    lifecycle_stage_index: int | None
    summary_fallback: str
    created_epoch: int
    symbol: str = ""
    slack_headline: str = ""
    action_icon: str = "⚡"
    action_line: str = ""
    price_ladder: list[PriceLevel] = field(default_factory=list)
    metrics: list[MetricItem] = field(default_factory=list)
    transition_line: str = ""
    gauge_line: str = ""
    narrative: str = ""
    footer_bits: list[str] = field(default_factory=list)
    table_headers: tuple[str, ...] = ()
    table_rows: list[TableRow] = field(default_factory=list)
    status_badge: str = ""
    is_compact_trade: bool = False


def _short_ref(event: NotificationEvent) -> str:
    if event.position_id:
        return f"#P-{event.position_id[:4].upper()}"
    if event.signal_id:
        return f"#S-{event.signal_id[:4].upper()}"
    return f"#E-{event.event_id[:4].upper()}"


def _short_trail(raw: str) -> str:
    return {
        "STATIC_MILESTONE": "Static Trail",
        "ATR_CHANDELIER": "ATR Trail",
        "AMTS_TRAIL": "AMTS Trail",
        "BASELINE_TRAIL": "Base Trail",
        "SWING_TRAIL": "Swing Trail",
        "STEP_TRAIL": "Step Trail",
        "2-Step Defense": "Step-1 Cut",
    }.get(raw, raw.replace("_", " ").title())


def _format_exit_reason(raw: str) -> str:
    return {
        "TAKE_PROFIT": "TP Hit",
        "PROTECTED_STOP": "Trail Stop Hit",
        "BREAKEVEN_STOP": "BE Scratch",
        "STOP_LOSS": "SL Hit",
        "STAGNATION_EXIT": "Stagnation Exit",
        "OPPOSITE_SIGNAL": "Opposite Signal",
        "MANUAL_CLOSE": "Manual Close",
    }.get(raw.upper(), raw.replace("_", " ").title() if raw else "Closed")


def _apply_test_tag(spec: NotificationSpec, test_tag: str) -> NotificationSpec:
    tag = test_tag.strip()
    if not tag:
        return spec
    short_tag = "[TEST]" if "TEST" in tag.upper() else tag
    spec.subheadline = f"{short_tag} · {spec.subheadline}" if spec.subheadline else short_tag
    spec.summary_fallback = f"{short_tag} {spec.summary_fallback}"
    spec.kicker = f"{short_tag} · {spec.kicker}"
    return spec


def _safe_float(val: object, default: float = 0.0) -> float:
    try:
        return float(val) if val is not None else default
    except (TypeError, ValueError):
        return default


def _build_ladder(
    *,
    entry: float,
    stop: float,
    target: float,
    rr: float,
    dec: int | None,
    limit_price: float | None = None,
    current_price: float | None = None,
    stop_label: str = "SL",
    stop_r_str: str = "-1.0R",
) -> list[PriceLevel]:
    levels: list[PriceLevel] = []
    if target > 0:
        levels.append(
            PriceLevel(
                role="target",
                label="TP",
                raw_price=target,
                price_str=format_price(target, dec),
                r_str=f"+{rr:.1f}R",
                delta_str=_delta_pct(target, entry),
            )
        )
    if entry > 0:
        levels.append(
            PriceLevel(
                role="entry",
                label="ENTRY",
                raw_price=entry,
                price_str=format_price(entry, dec),
                r_str="",
                delta_str="",
            )
        )
    if limit_price is not None and limit_price > 0 and abs(limit_price - entry) > 1e-9:
        risk = abs(entry - stop)
        lim_r = (abs(entry - limit_price) / risk) if risk > 1e-12 else 0.0
        levels.append(
            PriceLevel(
                role="limit",
                label="LIMIT",
                raw_price=limit_price,
                price_str=format_price(limit_price, dec),
                r_str=f"+{lim_r:.2f}R",
                delta_str="",
            )
        )
    if current_price is not None and current_price > 0 and abs(current_price - entry) > 1e-9:
        levels.append(
            PriceLevel(
                role="current",
                label="NOW",
                raw_price=current_price,
                price_str=format_price(current_price, dec),
                r_str="",
                delta_str=_delta_pct(current_price, entry),
            )
        )
    if stop > 0:
        levels.append(
            PriceLevel(
                role="stop",
                label=stop_label,
                raw_price=stop,
                price_str=format_price(stop, dec),
                r_str=stop_r_str,
                delta_str=_delta_pct(stop, entry),
            )
        )
    levels.sort(key=lambda lv: lv.raw_price, reverse=True)
    return levels


def build_notification_spec(event: NotificationEvent) -> NotificationSpec:
    """Transform a canonical NotificationEvent into an ultra-compact Micro-Ticket v3 spec."""
    p = event.payload
    et = event.event_type
    ref = _short_ref(event)
    dec = p.get("decimals")
    sym = str(p.get("symbol") or event.symbol or "").upper()
    name = str(p.get("display_name") or sym)
    direction = str(p.get("direction") or "").upper()
    sig_type = str(p.get("signal_type") or "FLIP").upper()
    tf_code = _short_tf_code(str(p.get("timeframe") or "5M"))
    dir_dot = "❇️" if direction == "BUY" else ("🔻" if direction == "SELL" else "⚪")
    is_live = bool(p.get("is_live", False))
    exec_mode_str = str(p.get("execution_mode") or "").upper()
    if exec_mode_str == "DERIV_MULTIPLIER_DEMO":
        mode_tag = "DEMO"
    elif is_live or exec_mode_str == "DERIV_MULTIPLIER_LIVE":
        mode_tag = "LIVE"
    else:
        mode_tag = "PAPER"
    cfg_ver = str(p.get("config_version") or "")
    test_tag = str(p.get("test_tag") or "").strip()
    created_epoch = int(event.created_at)
    utc_str = datetime.fromtimestamp(created_epoch, tz=UTC).strftime("%H:%M UTC")

    if et == NotificationEventType.NEW_SIGNAL:
        tone: Tone = "bull" if direction == "BUY" else "bear"
        ch, ci = _tone_colors(tone)
        entry = _safe_float(p.get("entry"))
        stop = _safe_float(p.get("stop"))
        target = _safe_float(p.get("target"))
        rr = _safe_float(p.get("rr"), 2.0)
        limit_px = _safe_float(p.get("limit_price")) if p.get("limit_price") is not None else None
        htf = str(p.get("htf") or "BULL")
        max_stack = int(p.get("max_stack") or 1)
        be_r = _safe_float(p.get("breakeven_r"), 1.0)
        part_r = _safe_float(p.get("partial_r"), 1.5)
        part_pct = _safe_float(p.get("partial_pct"), 50.0)
        trail_short = _short_trail(str(p.get("trailing_mode") or "ATR_CHANDELIER"))

        plan_bits: list[str] = []
        if be_r > 0:
            plan_bits.append(f"BE +{be_r:.1f}R")
        if part_r > 0 and part_pct > 0:
            plan_bits.append(f"{part_pct:.0f}% @ +{part_r:.1f}R")
        plan_bits.append(trail_short)
        if max_stack > 1:
            plan_bits.append(f"{max_stack}x Stack")

        confirmed_utc = str(p.get("confirmed_utc") or utc_str)
        footer = [f"🧭 {htf}", f"🕒 {confirmed_utc}", ref]
        if cfg_ver and cfg_ver != "baseline_v1":
            footer.insert(1, cfg_ver)
        return _apply_test_tag(NotificationSpec(
            event_type=et,
            trade_ref=ref,
            symbol=sym,
            kicker=f"AMTS v6 · {ref}",
            headline=f"{dir_dot} {direction} · {sym} · {tf_code}",
            slack_headline=f"{dir_dot} {direction} · {name} ({sym}) · {tf_code}",
            subheadline=f"{_cat_emoji(event.market_category)} {name} · {_sig_emoji(sig_type)} {sig_type} · 1:{rr:.1f}R",
            tone=tone,
            color_hex=ch,
            color_int=ci,
            material_icon="trending_up" if direction == "BUY" else "trending_down",
            lifecycle_stage_index=0,
            summary_fallback=f"{dir_dot} {direction} {sym} {tf_code} {sig_type} · E {format_price(entry, dec)} · SL {format_price(stop, dec)} · TP {format_price(target, dec)}",
            created_epoch=created_epoch,
            action_icon="🗺️",
            action_line=" · ".join(plan_bits),
            price_ladder=_build_ladder(entry=entry, stop=stop, target=target, rr=rr, dec=dec, limit_price=limit_px),
            footer_bits=footer,
            status_badge="CONFIRMED",
            is_compact_trade=True,
        ), test_tag)

    if et == NotificationEventType.POSITION_ACTIVE:
        stack_leg = int(p.get("stack_leg") or 1)
        max_stack = int(p.get("max_stack") or 1)
        stack_mode = str(p.get("stack_trail_mode") or "UNIFIED").upper()
        is_stack = stack_leg > 1
        tone = "profit" if is_stack else ("bull" if direction == "BUY" else "bear")
        ch, ci = _tone_colors(tone)
        entry = _safe_float(p.get("entry"))
        init_sl = _safe_float(p.get("initial_stop"))
        cur = _safe_float(p.get("current_price"), entry)
        target = _safe_float(p.get("target"))
        risk = abs(entry - init_sl)
        rr = (abs(target - entry) / risk) if risk > 1e-12 else 2.0
        net_risk = _safe_float(p.get("active_net_risk_r"), 1.0)
        if is_stack:
            headline = f"⚡ STACK #{stack_leg}/{max(max_stack, stack_leg)} · {sym} {direction}"
            slack_hl = f"⚡ PROFIT LOCKED · STACK #{stack_leg}/{max(max_stack, stack_leg)} · {sym} {direction}"
            sub = f"{_cat_emoji(event.market_category)} {name} · {_sig_emoji(sig_type)} {sig_type} · {stack_mode}"
            act = f"Prior BE-Locked · Net Risk <= {net_risk:.1f}R"
            act_icon = "🔗"
            badge = f"STACK #{stack_leg}"
        else:
            headline = f"🔥 ACTIVE · {sym} {direction}"
            slack_hl = headline
            sub = f"{_cat_emoji(event.market_category)} {name} · {_sig_emoji(sig_type)} {sig_type} · {mode_tag}"
            act = f"Open @ {format_price(entry, dec)} · Now {format_price(cur, dec)}"
            act_icon = "🎬"
            badge = "ACTIVE"
        return _apply_test_tag(NotificationSpec(
            event_type=et,
            trade_ref=ref,
            symbol=sym,
            kicker=f"AMTS v6 · {ref}",
            headline=headline,
            slack_headline=slack_hl,
            subheadline=sub,
            tone=tone,
            color_hex=ch,
            color_int=ci,
            material_icon="layers" if is_stack else "play_circle",
            lifecycle_stage_index=0,
            summary_fallback=f"{badge} {sym} {direction} @ {format_price(entry, dec)}",
            created_epoch=created_epoch,
            action_icon=act_icon,
            action_line=act,
            price_ladder=_build_ladder(entry=entry, stop=init_sl, target=target, rr=rr, dec=dec),
            footer_bits=[mode_tag, f"🕒 {utc_str}", ref],
            status_badge=badge,
            is_compact_trade=True,
        ), test_tag)

    if et == NotificationEventType.POSITION_UPDATE:
        r_now = _safe_float(p.get("r_multiple"))
        tone = "bull" if r_now >= 0.1 else ("bear" if r_now <= -0.1 else "neutral")
        ch, ci = _tone_colors(tone)
        cur = _safe_float(p.get("current_price"))
        cur_sl = _safe_float(p.get("current_stop"))
        mfe = _safe_float(p.get("mfe_r"))
        return _apply_test_tag(NotificationSpec(
            event_type=et,
            trade_ref=ref,
            symbol=sym,
            kicker=f"AMTS v6 · {ref}",
            headline=f"🧭 {sym} {direction} · {r_now:+.2f}R",
            subheadline=f"{mode_tag} · {str(p.get('duration') or '')}",
            tone=tone,
            color_hex=ch,
            color_int=ci,
            material_icon="monitoring",
            lifecycle_stage_index=0,
            summary_fallback=f"{sym} {direction} {r_now:+.2f}R @ {format_price(cur, dec)}",
            created_epoch=created_epoch,
            transition_line=f"NOW {format_price(cur, dec)} · SL {format_price(cur_sl, dec)}",
            action_icon="⛰️",
            action_line=f"Peak {mfe:+.2f}R · Active",
            footer_bits=[f"🕒 {utc_str}", ref],
            status_badge=f"{r_now:+.2f}R",
            is_compact_trade=True,
        ), test_tag)

    if et == NotificationEventType.BREAKEVEN_REACHED:
        ch, ci = _tone_colors("protected")
        entry = _safe_float(p.get("entry"))
        init_sl = _safe_float(p.get("initial_stop"))
        new_sl = _safe_float(p.get("current_stop"), entry)
        cur = _safe_float(p.get("current_price"), entry)
        r_now = _safe_float(p.get("r_multiple"), 1.0)
        risk = abs(entry - init_sl)
        be_off = ((new_sl - entry) / risk if direction == "BUY" else (entry - new_sl) / risk) if risk > 1e-12 else _safe_float(p.get("be_offset_r"))
        max_stack = int(p.get("max_stack") or 1)
        stack_unlocked = bool(p.get("stacking_unlocked")) or (max_stack > 1)
        act = f"Now {format_price(cur, dec)} ({r_now:+.2f}R)"
        if stack_unlocked:
            act += f" · {max_stack}x Stack Unlocked"
        return _apply_test_tag(NotificationSpec(
            event_type=et,
            trade_ref=ref,
            symbol=sym,
            kicker=f"AMTS v6 · {ref}",
            headline=f"🔐 BREAKEVEN · {sym} {direction}",
            slack_headline=f"🔐 BREAKEVEN SECURED · {sym} {direction}",
            subheadline=f"Move SL to +{be_off:.2f}R",
            tone="protected",
            color_hex=ch,
            color_int=ci,
            material_icon="shield",
            lifecycle_stage_index=1,
            summary_fallback=f"BE {sym} {direction} SL {format_price(init_sl, dec)} -> {format_price(new_sl, dec)} ({be_off:+.2f}R)",
            created_epoch=created_epoch,
            transition_line=f"SL {format_price(init_sl, dec)} ➜ {format_price(new_sl, dec)} ({be_off:+.2f}R)",
            action_icon="🔓",
            action_line=act,
            footer_bits=[mode_tag, f"🕒 {utc_str}", ref],
            status_badge="BE LOCK",
            is_compact_trade=True,
        ), test_tag)

    if et == NotificationEventType.STOP_UPDATED:
        old_sl = _safe_float(p.get("old_stop"), _safe_float(p.get("initial_stop")))
        new_sl = _safe_float(p.get("current_stop"))
        cur = _safe_float(p.get("current_price"))
        entry = _safe_float(p.get("entry"))
        init_sl = _safe_float(p.get("initial_stop"))
        risk = abs(entry - init_sl)
        locked_r = ((new_sl - entry) / risk if direction == "BUY" else (entry - new_sl) / risk) if risk > 1e-12 else 0.0
        r_now = _safe_float(p.get("r_multiple"))
        is_step1 = bool(p.get("is_step1_cut")) or locked_r < -0.01
        raw_tm = str(p.get("trailing_mode") or ("2-Step Defense" if is_step1 else "ATR_CHANDELIER"))
        trail_short = _short_trail(raw_tm)
        tone = "warning" if is_step1 else "protected"
        ch, ci = _tone_colors(tone)
        if is_step1:
            headline = f"✂️ RISK CUT · {sym} {direction}"
            slack_hl = f"✂️ STOP TIGHTENED · {sym} {direction}"
            sub = f"Step-1 Cut · {locked_r:+.2f}R"
            act_icon = "🛡️"
            stage_i = 1
        else:
            headline = f"📐 TRAIL SL · {sym} {direction}"
            slack_hl = f"📐 TRAILING STOP MOVED · {sym} {direction}"
            sub = f"{trail_short} · {locked_r:+.2f}R locked"
            act_icon = "🛰️"
            stage_i = 3
        return _apply_test_tag(NotificationSpec(
            event_type=et,
            trade_ref=ref,
            symbol=sym,
            kicker=f"AMTS v6 · {ref}",
            headline=headline,
            slack_headline=slack_hl,
            subheadline=sub,
            tone=tone,
            color_hex=ch,
            color_int=ci,
            material_icon="shield" if is_step1 else "tune",
            lifecycle_stage_index=stage_i,
            summary_fallback=f"SL {sym} {direction}: {format_price(old_sl, dec)} -> {format_price(new_sl, dec)} ({locked_r:+.2f}R)",
            created_epoch=created_epoch,
            transition_line=f"SL {format_price(old_sl, dec)} ➜ {format_price(new_sl, dec)} ({locked_r:+.2f}R)",
            action_icon=act_icon,
            action_line=f"Now {format_price(cur, dec)} ({r_now:+.2f}R) · {trail_short}",
            footer_bits=[mode_tag, f"🕒 {utc_str}", ref],
            status_badge=f"{locked_r:+.2f}R",
            is_compact_trade=True,
        ), test_tag)

    if et == NotificationEventType.PARTIAL_PROFIT:
        ch, ci = _tone_colors("profit")
        cur = _safe_float(p.get("current_price"))
        cur_sl = _safe_float(p.get("current_stop"))
        r_now = _safe_float(p.get("r_multiple"), 1.5)
        partial_pct = _safe_float(p.get("partial_pct"), 50.0)
        rem_pct = _safe_float(p.get("remaining_size_pct"), max(0.0, 100.0 - partial_pct))
        banked_r = _safe_float(p.get("banked_r"))
        trail_short = _short_trail(str(p.get("trailing_mode") or "ATR_CHANDELIER"))
        return _apply_test_tag(NotificationSpec(
            event_type=et,
            trade_ref=ref,
            symbol=sym,
            kicker=f"AMTS v6 · {ref}",
            headline=f"💰 PARTIAL {partial_pct:.0f}% · {sym} {direction}",
            slack_headline=f"💰 PARTIAL TAKEN · {sym} {direction}",
            subheadline=f"+{banked_r:.2f}R banked @ {r_now:+.2f}R",
            tone="profit",
            color_hex=ch,
            color_int=ci,
            material_icon="savings",
            lifecycle_stage_index=2,
            summary_fallback=f"PARTIAL {partial_pct:.0f}% {sym} {direction} @ {format_price(cur, dec)} (+{banked_r:.2f}R)",
            created_epoch=created_epoch,
            transition_line=f"BANK {partial_pct:.0f}% @ {format_price(cur, dec)} (+{banked_r:.2f}R)",
            action_icon="🏃",
            action_line=f"{rem_pct:.0f}% Runner · SL {format_price(cur_sl, dec)} · {trail_short}",
            footer_bits=[mode_tag, f"🕒 {utc_str}", ref],
            status_badge=f"+{banked_r:.2f}R",
            is_compact_trade=True,
        ), test_tag)

    if et == NotificationEventType.RUNNER_ACTIVE:
        ch, ci = _tone_colors("profit")
        cur = _safe_float(p.get("current_price"))
        cur_sl = _safe_float(p.get("current_stop"))
        r_now = _safe_float(p.get("r_multiple"), 2.0)
        rem_pct = _safe_float(p.get("remaining_size_pct"), 50.0)
        return _apply_test_tag(NotificationSpec(
            event_type=et,
            trade_ref=ref,
            symbol=sym,
            kicker=f"AMTS v6 · {ref}",
            headline=f"🚀 RUNNER · {sym} {direction} · {r_now:+.2f}R",
            slack_headline=f"🚀 PROFIT LOCKED · RUNNER · {sym} {direction}",
            subheadline=f"{rem_pct:.0f}% active · Floor locked",
            tone="profit",
            color_hex=ch,
            color_int=ci,
            material_icon="bolt",
            lifecycle_stage_index=3,
            summary_fallback=f"RUNNER {sym} {direction} {r_now:+.2f}R · SL {format_price(cur_sl, dec)}",
            created_epoch=created_epoch,
            transition_line=f"NOW {format_price(cur, dec)} · LOCK SL {format_price(cur_sl, dec)}",
            action_icon="🌊",
            action_line=f"{rem_pct:.0f}% riding trend",
            footer_bits=[mode_tag, f"🕒 {utc_str}", ref],
            status_badge=f"{r_now:+.2f}R",
            is_compact_trade=True,
        ), test_tag)

    if et in (NotificationEventType.TAKE_PROFIT_HIT, NotificationEventType.POSITION_CLOSED):
        r_val = _safe_float(p.get("r_multiple"))
        outcome = str(p.get("outcome") or ("WIN" if r_val > 0.01 else ("BREAKEVEN" if abs(r_val) <= 0.01 else "LOSS")))
        is_tp = et == NotificationEventType.TAKE_PROFIT_HIT or p.get("exit_reason") == "TAKE_PROFIT"
        tone = "bull" if r_val > 0.01 else ("neutral" if abs(r_val) <= 0.01 else "bear")
        ch, ci = _tone_colors(tone)
        entry = _safe_float(p.get("entry"))
        exit_px = _safe_float(p.get("current_price"))
        dur = str(p.get("duration") or "0s")
        exit_reason = _format_exit_reason(str(p.get("exit_reason") or "CLOSED"))
        banked_r = _safe_float(p.get("banked_r"))
        if is_tp:
            headline = f"🏆 TP HIT · {sym} {direction} · {r_val:+.2f}R"
            slack_hl = f"🏆 WIN · TP HIT · {sym} {direction} · {r_val:+.2f}R"
            icon = "verified"
        elif r_val > 0.01:
            headline = f"👑 WIN · {sym} {direction} · {r_val:+.2f}R"
            slack_hl = f"👑 WIN · {sym} {direction} · {r_val:+.2f}R"
            icon = "check_circle"
        elif abs(r_val) <= 0.01:
            headline = f"⚖️ SCRATCH · {sym} {direction} · {r_val:+.2f}R"
            slack_hl = headline
            icon = "check_circle"
        else:
            headline = f"🟥 SL HIT · {sym} {direction} · {r_val:+.2f}R"
            slack_hl = f"🟥 LOSS CAPPED · {sym} {direction} · {r_val:+.2f}R"
            icon = "cancel"
        act_bits = [exit_reason]
        if abs(banked_r) > 0.001:
            act_bits.append(f"Banked {banked_r:+.2f}R")
        act_bits.append(f"⏳ {dur}")
        return _apply_test_tag(NotificationSpec(
            event_type=et,
            trade_ref=ref,
            symbol=sym,
            kicker=f"AMTS v6 · {ref}",
            headline=headline,
            slack_headline=slack_hl,
            subheadline=f"{exit_reason} · {dur}",
            tone=tone,
            color_hex=ch,
            color_int=ci,
            material_icon=icon,
            lifecycle_stage_index=4,
            summary_fallback=f"{outcome} {sym} {direction} {r_val:+.2f}R ({exit_reason}, {dur})",
            created_epoch=created_epoch,
            transition_line=f"{format_price(entry, dec)} ➜ {format_price(exit_px, dec)} ({_delta_pct(exit_px, entry)})",
            action_icon="🏁",
            action_line=" · ".join(act_bits),
            footer_bits=[mode_tag, f"🕒 {utc_str}", ref],
            status_badge=f"{r_val:+.2f}R",
            is_compact_trade=True,
        ), test_tag)

    if et == NotificationEventType.SIGNAL_INVALIDATED:
        ch, ci = _tone_colors("warning")
        reason = sanitize_public_text(str(p.get("reason") or "Setup invalidated."))
        return _apply_test_tag(NotificationSpec(
            event_type=et,
            trade_ref=ref,
            symbol=sym,
            kicker=f"AMTS v6 · {ref}",
            headline=f"💨 CANCELLED · {sym} {direction}",
            subheadline="No position opened",
            tone="warning",
            color_hex=ch,
            color_int=ci,
            material_icon="do_not_disturb_on",
            lifecycle_stage_index=None,
            summary_fallback=f"CANCELLED {sym} {direction}: {reason}",
            created_epoch=created_epoch,
            action_icon="🔎",
            action_line=reason,
            footer_bits=[f"🕒 {utc_str}", ref],
            status_badge="CANCELLED",
            is_compact_trade=True,
        ), test_tag)

    if et == NotificationEventType.EXECUTION_FAILED:
        ch, ci = _tone_colors("critical")
        reason = sanitize_public_text(str(p.get("reason") or "Order rejected."))
        return _apply_test_tag(NotificationSpec(
            event_type=et,
            trade_ref=ref,
            symbol=sym,
            kicker=f"AMTS v6 · {ref}",
            headline=f"🚨 REJECTED · {sym} {direction}",
            subheadline="No position opened",
            tone="critical",
            color_hex=ch,
            color_int=ci,
            material_icon="error",
            lifecycle_stage_index=None,
            summary_fallback=f"REJECTED {sym} {direction}: {reason}",
            created_epoch=created_epoch,
            action_icon="🧯",
            action_line=reason,
            footer_bits=[f"🕒 {utc_str}", ref],
            status_badge="FAILED",
            is_compact_trade=True,
        ), test_tag)

    if et == NotificationEventType.MARKET_CONDITION:
        ch, ci = _tone_colors("neutral")
        bulls = int(p.get("bull_count", 0))
        bears = int(p.get("bear_count", 0))
        trending = int(p.get("trending_count", 0))
        total = int(p.get("total_symbols", bulls + bears))
        rows = [
            TableRow(str(item.get("label", "")), f"{item.get('bull', 0)}▲ / {item.get('bear', 0)}▼", f"{item.get('trending', 0)} trend")
            for item in p.get("top_categories", [])[:4]
        ]
        return NotificationSpec(
            event_type=et,
            trade_ref=ref,
            kicker="AMTS v6 · REGIME",
            headline=f"🌐 REGIME · {total} MARKETS",
            subheadline=f"❇️ {bulls} · 🔻 {bears} · 🔥 {trending} Trending",
            tone="neutral",
            color_hex=ch,
            color_int=ci,
            material_icon="public",
            lifecycle_stage_index=None,
            summary_fallback=f"REGIME {total}: {bulls} Bull / {bears} Bear / {trending} Trending",
            created_epoch=created_epoch,
            table_headers=("Category", "Bias", "Trend"),
            table_rows=rows,
            footer_bits=[f"🕒 {utc_str}"],
        )

    if et == NotificationEventType.DAILY_RECAP:
        net_r = _safe_float(p.get("net_r"))
        tone = "bull" if net_r > 0 else ("bear" if net_r < 0 else "neutral")
        ch, ci = _tone_colors(tone)
        return NotificationSpec(
            event_type=et,
            trade_ref=ref,
            kicker="AMTS v6 · DAILY",
            headline=f"🧾 DAILY RECAP · {net_r:+.2f}R",
            subheadline=f"WR {_safe_float(p.get('win_rate')):.1f}% · PF {_safe_float(p.get('profit_factor')):.2f} · {int(p.get('closed_count', 0))} Closed",
            tone=tone,
            color_hex=ch,
            color_int=ci,
            material_icon="analytics",
            lifecycle_stage_index=None,
            summary_fallback=f"DAILY RECAP {net_r:+.2f}R · WR {_safe_float(p.get('win_rate')):.1f}% · PF {_safe_float(p.get('profit_factor')):.2f}",
            created_epoch=created_epoch,
            metrics=[
                MetricItem("Signals", f"{int(p.get('signals_count', 0))}"),
                MetricItem("Max DD", f"-{_safe_float(p.get('max_drawdown_r')):.2f}R"),
                MetricItem("Top", str(p.get("top_market", "NONE"))),
                MetricItem("Setup", str(p.get("best_setup", "N/A"))),
            ],
            footer_bits=[f"🕒 {utc_str}", str(p.get("system_status", "OK"))],
        )

    if et == NotificationEventType.PORTFOLIO_SUMMARY:
        ch, ci = _tone_colors("neutral")
        avg_r = _safe_float(p.get("avg_r"))
        return NotificationSpec(
            event_type=et,
            trade_ref=ref,
            kicker="AMTS v6 · PORTFOLIO",
            headline=f"💼 PORTFOLIO · {int(p.get('open_count', 0))} OPEN",
            subheadline=f"{int(p.get('closed_count', 0))} Closed · WR {_safe_float(p.get('win_rate')):.1f}% · Avg {avg_r:+.2f}R",
            tone="neutral",
            color_hex=ch,
            color_int=ci,
            material_icon="pie_chart",
            lifecycle_stage_index=None,
            summary_fallback=f"PORTFOLIO {int(p.get('open_count', 0))} open · {int(p.get('closed_count', 0))} closed · Avg {avg_r:+.2f}R",
            created_epoch=created_epoch,
            metrics=[
                MetricItem("PF", f"{_safe_float(p.get('profit_factor')):.2f}"),
                MetricItem("Symbols", f"{int(p.get('symbols_monitored', 0))}"),
            ],
            footer_bits=[f"🕒 {utc_str}"],
        )

    sev_tone: Tone = "critical" if int(event.priority) >= 40 else "warning"
    ch, ci = _tone_colors(sev_tone)
    comp = str(p.get("component") or "runtime")
    title = sanitize_public_text(str(p.get("title") or "System Alert"))
    msg = sanitize_public_text(str(p.get("message") or ""))
    return NotificationSpec(
        event_type=et,
        trade_ref=ref,
        kicker=f"AMTS v6 · {event.priority.label}",
        headline=f"{'🆘' if sev_tone == 'critical' else '🛠️'} {title}",
        subheadline=comp,
        tone=sev_tone,
        color_hex=ch,
        color_int=ci,
        material_icon="warning",
        lifecycle_stage_index=None,
        summary_fallback=f"[{event.priority.label}] {comp}: {title}",
        created_epoch=created_epoch,
        action_icon="🔎",
        action_line=msg[:160],
        footer_bits=[f"🕒 {utc_str}", ref],
        is_compact_trade=True,
    )

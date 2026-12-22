"""Unified "Obsidian Desk" semantic notification design system for Pirate AMTS v6.

Separates semantic trade/system communication models from platform-specific
renderers (Discord Embeds, Slack Block Kit, Google Chat Cards v2, Reddit Markdown).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

from backend.core.enums import NotificationEventType
from backend.core.formatting import format_price
from backend.core.models import NotificationEvent

# Refined Obsidian Desk chromatic palette (crisp on dark & light themes)
HEX_BULL = "#10B981"       # Emerald 500
HEX_BEAR = "#F43F5E"       # Rose 500
HEX_PROTECTED = "#06B6D4"  # Cyan 500 (BE / risk cut / trail)
HEX_PROFIT = "#EAB308"     # Amber-Gold 500 (partial / runner / stack)
HEX_WARNING = "#F59E0B"    # Amber 500 (step-1 cut / invalidated)
HEX_CRITICAL = "#EF4444"   # Red 500 (rejected / critical)
HEX_NEUTRAL = "#64748B"    # Slate 500 (summaries / regime / info)

INT_BULL = 0x10B981
INT_BEAR = 0xF43F5E
INT_PROTECTED = 0x06B6D4
INT_PROFIT = 0xEAB308
INT_WARNING = 0xF59E0B
INT_CRITICAL = 0xEF4444
INT_NEUTRAL = 0x64748B

LIFECYCLE_STAGES: tuple[str, ...] = ("Signal", "Entry", "BE", "Partial", "Trail", "Close")

Tone = Literal["bull", "bear", "protected", "profit", "warning", "critical", "neutral"]

_SECRET_PATTERNS = (
    re.compile(r"(?i)(token|secret|password|api_key|app_id|authorization|client_secret)\s*[:=]\s*\S+"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]+\b"),
    re.compile(r"\bpat_[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bCR\d{5,}\b|\bVRTC\d{5,}\b"),  # Deriv account IDs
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
    """Render a crisp dot-progression lifecycle track (● completed, ◉ active, ○ upcoming)."""
    if stage_index is None:
        return ""
    idx = max(0, min(len(LIFECYCLE_STAGES) - 1, stage_index))
    parts: list[str] = []
    for i, label in enumerate(LIFECYCLE_STAGES):
        if i < idx:
            parts.append(f"{label} ●")
        elif i == idx:
            if style == "md":
                parts.append(f"**{label} ◉**")
            elif style == "slack":
                parts.append(f"*{label} ◉*")
            else:
                parts.append(f"[{label.upper()} ◉]")
        else:
            parts.append(f"{label} ○")
    return " ─ ".join(parts)


def build_r_gauge(current_r: float, *, min_r: float = -1.0, max_r: float = 2.0, width: int = 10) -> str:
    """Render a compact mobile-safe monospace gauge showing trade progress between SL and TP."""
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


def _short_ref(event: NotificationEvent) -> str:
    if event.position_id:
        return f"#P-{event.position_id[:6].upper()}"
    if event.signal_id:
        return f"#S-{event.signal_id[:6].upper()}"
    return f"#E-{event.event_id[:6].upper()}"


def _format_entry_mode(raw: str) -> str:
    return {
        "IMMEDIATE_CLOSE": "Market Close",
        "PULLBACK_OR_MARKET": "Pullback / Market",
        "PULLBACK_LIMIT_ONLY": "Pullback Limit",
        "BASELINE_PROXIMITY_LIMIT": "Baseline Limit",
    }.get(raw, raw.replace("_", " ").title())


def _format_trailing_mode(raw: str) -> str:
    return {
        "STATIC_MILESTONE": "Static Milestone",
        "ATR_CHANDELIER": "ATR Chandelier",
        "AMTS_TRAIL": "AMTS Ratchet",
        "BASELINE_TRAIL": "Baseline Trail",
        "SWING_TRAIL": "Swing Structure",
        "STEP_TRAIL": "Step Trail",
        "2-Step Defense": "2-Step Risk Cut",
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
    spec.kicker = f"{tag} · {spec.kicker}"
    spec.subheadline = f"{tag} — {spec.subheadline}"
    spec.summary_fallback = f"{tag} {spec.summary_fallback}"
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
    stop_label: str = "STOP",
    stop_r_str: str = "-1.0R",
) -> list[PriceLevel]:
    levels: list[PriceLevel] = []
    if target > 0:
        levels.append(
            PriceLevel(
                role="target",
                label="TARGET",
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
                r_str="0.0R",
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
                delta_str=_delta_pct(limit_price, entry),
            )
        )
    if current_price is not None and current_price > 0 and abs(current_price - entry) > 1e-9:
        levels.append(
            PriceLevel(
                role="current",
                label="LIVE",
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
    """Transform a canonical NotificationEvent into a refined Obsidian Desk NotificationSpec."""
    p = event.payload
    et = event.event_type
    ref = _short_ref(event)
    dec = p.get("decimals")
    sym = str(p.get("symbol") or event.symbol or "").upper()
    name = str(p.get("display_name") or sym)
    direction = str(p.get("direction") or "").upper()
    sig_type = str(p.get("signal_type") or "FLIP").upper()
    tf_raw = str(p.get("timeframe") or "5M")
    tf_code = _short_tf_code(tf_raw)
    dir_icon = "▲" if direction == "BUY" else ("▼" if direction == "SELL" else "•")
    dir_dot = "🟢" if direction == "BUY" else ("🔴" if direction == "SELL" else "⚪")
    is_live = bool(p.get("is_live", False))
    mode_badge = "LIVE" if is_live else "PAPER"
    preset_id = str(p.get("preset_id") or "")
    cfg_ver = str(p.get("config_version") or "baseline_v1")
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
        entry_mode_raw = str(p.get("entry_mode") or "IMMEDIATE_CLOSE")
        entry_plan = _format_entry_mode(entry_mode_raw)
        if limit_px and abs(limit_px - entry) > 1e-9:
            entry_plan = f"{entry_plan} @ {format_price(limit_px, dec)}"
        htf = str(p.get("htf") or "NEUTRAL")
        regime = str(p.get("regime") or "TRENDING")
        chop = p.get("chop")
        er = p.get("er")
        regime_val = regime if (chop is None or er is None) else f"{regime} ({float(chop):.0f}/{float(er):.2f})"
        max_stack = int(p.get("max_stack") or 1)
        stack_mode = str(p.get("stack_trail_mode") or "INDEPENDENT").upper()
        stack_label = f"Up to {max_stack}x ({stack_mode}) after BE" if max_stack > 1 else "Single Leg"
        s1_trig = _safe_float(p.get("step1_trigger_r"))
        s1_stop = _safe_float(p.get("step1_stop_r"), -0.5)
        be_r = _safe_float(p.get("breakeven_r"), 1.0)
        be_off = _safe_float(p.get("breakeven_offset_r"))
        part_r = _safe_float(p.get("partial_r"), 1.5)
        part_pct = _safe_float(p.get("partial_pct"), 50.0)
        trail_lbl = _format_trailing_mode(str(p.get("trailing_mode") or "STATIC_MILESTONE"))
        plan_bits: list[str] = []
        if s1_trig > 0:
            plan_bits.append(f"Step1 {s1_trig:.2f}R→{s1_stop:+.2f}R")
        if be_r > 0:
            plan_bits.append(f"BE @{be_r:.2f}R ({be_off:+.2f}R)")
        if part_r > 0 and part_pct > 0:
            plan_bits.append(f"Partial {part_pct:.0f}% @{part_r:.2f}R")
        plan_bits.append(f"Trail {trail_lbl}")
        metrics = [
            MetricItem("R:R", f"1:{rr:.1f}", emphasis=True),
            MetricItem("Profile", cfg_ver, emphasis=True),
            MetricItem("Stacking", stack_label),
            MetricItem("HTF Anchor", htf),
            MetricItem("Regime", regime_val),
            MetricItem("Execution", entry_plan),
        ]
        confirmed_utc = str(p.get("confirmed_utc") or utc_str)
        footer = [f"Confirmed {confirmed_utc}", ref]
        if preset_id:
            footer.append(f"{preset_id} ({cfg_ver})")
        return _apply_test_tag(NotificationSpec(
            event_type=et,
            trade_ref=ref,
            symbol=sym,
            kicker=f"PIRATE AMTS v6 · SIGNAL CONFIRMED · {ref}",
            headline=f"{dir_dot} {direction} · {name} ({sym}) · {tf_code}",
            subheadline=f"{sig_type} Setup  ·  R:R 1:{rr:.1f}  ·  HTF {htf}  ·  {cfg_ver}",
            tone=tone,
            color_hex=ch,
            color_int=ci,
            material_icon="trending_up" if direction == "BUY" else "trending_down",
            lifecycle_stage_index=0,
            summary_fallback=f"PIRATE AMTS {dir_icon} {direction} {sym} ({sig_type} {tf_code}) Entry {format_price(entry, dec)} SL {format_price(stop, dec)} TP {format_price(target, dec)}",
            created_epoch=created_epoch,
            action_line=f"Execute {direction} {sig_type} @ {format_price(entry, dec)} · " + " · ".join(plan_bits),
            price_ladder=_build_ladder(entry=entry, stop=stop, target=target, rr=rr, dec=dec, limit_price=limit_px),
            metrics=metrics,
            footer_bits=footer,
            status_badge="CONFIRMED",
        ), test_tag)

    if et == NotificationEventType.POSITION_ACTIVE:
        stack_leg = int(p.get("stack_leg") or 1)
        max_stack = int(p.get("max_stack") or 1)
        stack_mode = str(p.get("stack_trail_mode") or "INDEPENDENT").upper()
        is_stack = stack_leg > 1
        tone = "profit" if is_stack else ("bull" if direction == "BUY" else "bear")
        ch, ci = _tone_colors(tone)
        entry = _safe_float(p.get("entry"))
        init_sl = _safe_float(p.get("initial_stop"))
        cur = _safe_float(p.get("current_price"), entry)
        target = _safe_float(p.get("target"))
        risk = abs(entry - init_sl)
        rr = (abs(target - entry) / risk) if risk > 1e-12 else 2.0
        r_now = _safe_float(p.get("r_multiple"))
        rem_pct = _safe_float(p.get("remaining_size_pct"), 100.0)
        imp_atr = _safe_float(p.get("entry_improvement_atr"))
        net_risk = _safe_float(p.get("active_net_risk_r"), 1.0)
        if is_stack:
            kicker = f"PIRATE AMTS v6 · RISK-FREE STACK #{stack_leg}/{max(max_stack, stack_leg)} · {ref}"
            headline = f"⚡ PROFIT LOCKED · STACK #{stack_leg}/{max(max_stack, stack_leg)} · {sym} {direction}"
            subheadline = f"{name} · {sig_type} · Prior legs BE-locked ({stack_mode})"
            action_line = f"Open Stack #{stack_leg}/{max(max_stack, stack_leg)} {direction} @ {format_price(entry, dec)} · Max Net Risk <= {net_risk:.1f}R ({stack_mode})"
            metrics = [
                MetricItem("Net Risk", f"<= {net_risk:.1f}R (BE-locked)", emphasis=True),
                MetricItem("Stack Trail", stack_mode, emphasis=True),
                MetricItem("Profile", cfg_ver),
                MetricItem("Leg Size", f"{rem_pct:.0f}% ({mode_badge})"),
                MetricItem("Entry Mode", _format_entry_mode(str(p.get("entry_mode") or "IMMEDIATE_CLOSE"))),
                MetricItem("Live R", f"{r_now:+.2f}R"),
            ]
            narrative = f"Continuation add-on #{stack_leg} fired while all prior {sym} legs sit at Breakeven or better."
            badge = f"STACK #{stack_leg}"
        else:
            kicker = f"PIRATE AMTS v6 · POSITION OPEN · {ref}"
            headline = f"{dir_dot} ACTIVE · {sym} {direction}"
            subheadline = f"{name} · {sig_type} · {mode_badge}"
            action_line = f"Track {direction} @ {format_price(entry, dec)} · SL {format_price(init_sl, dec)} · TP {format_price(target, dec)}"
            metrics = [
                MetricItem("Entry Mode", _format_entry_mode(str(p.get("entry_mode") or "IMMEDIATE_CLOSE"))),
                MetricItem("Size", f"{rem_pct:.0f}%" + (f" (${_safe_float(p.get('stake_usd')):.0f} × {int(p.get('multiplier', 100))}x)" if p.get("stake_usd") else "")),
                MetricItem("Mode", f"{mode_badge}" + (f" #{p['contract_id']}" if is_live and p.get("contract_id") else ""), emphasis=True),
                MetricItem("Live R", f"{r_now:+.2f}R", emphasis=True),
            ]
            if abs(imp_atr) >= 0.01:
                metrics.append(MetricItem("Fill vs Ref", f"{imp_atr:+.2f} ATR"))
            narrative = "Live broker contract confirmed." if is_live else "Paper reference position active; initial risk locked."
            badge = "ACTIVE"
        footer = [f"Opened {utc_str}", ref, mode_badge]
        if preset_id:
            footer.append(cfg_ver)
        return _apply_test_tag(NotificationSpec(
            event_type=et,
            trade_ref=ref,
            symbol=sym,
            kicker=kicker,
            headline=headline,
            subheadline=subheadline,
            tone=tone,
            color_hex=ch,
            color_int=ci,
            material_icon="layers" if is_stack else "play_circle",
            lifecycle_stage_index=1,
            summary_fallback=f"{badge} {sym} {direction} @ {format_price(entry, dec)} ({mode_badge}) SL {format_price(init_sl, dec)}",
            created_epoch=created_epoch,
            action_line=action_line,
            price_ladder=_build_ladder(entry=entry, stop=init_sl, target=target, rr=rr, dec=dec, current_price=cur, stop_label="INIT SL"),
            metrics=metrics,
            gauge_line=build_r_gauge(r_now, max_r=max(2.0, rr)),
            narrative=narrative,
            footer_bits=footer,
            status_badge=badge,
        ), test_tag)

    if et == NotificationEventType.POSITION_UPDATE:
        r_now = _safe_float(p.get("r_multiple"))
        tone = "bull" if r_now >= 0.1 else ("bear" if r_now <= -0.1 else "neutral")
        ch, ci = _tone_colors(tone)
        entry = _safe_float(p.get("entry"))
        cur = _safe_float(p.get("current_price"), entry)
        cur_sl = _safe_float(p.get("current_stop"))
        target = _safe_float(p.get("target"))
        mfe = _safe_float(p.get("mfe_r"))
        mae = _safe_float(p.get("mae_r"))
        rem = _safe_float(p.get("remaining_size_pct"), 100.0)
        return NotificationSpec(
            event_type=et,
            trade_ref=ref,
            symbol=sym,
            kicker=f"PIRATE AMTS v6 · LIVE UPDATE · {ref}",
            headline=f"{dir_dot} {sym} {direction} · {r_now:+.2f}R",
            subheadline=f"{name} · {str(p.get('duration') or '')} elapsed · {mode_badge}",
            tone=tone,
            color_hex=ch,
            color_int=ci,
            material_icon="monitoring",
            lifecycle_stage_index=1,
            summary_fallback=f"UPDATE {sym} {direction} {r_now:+.2f}R @ {format_price(cur, dec)} (MFE {mfe:+.2f}R / MAE {mae:+.2f}R)",
            created_epoch=created_epoch,
            metrics=[
                MetricItem("Price", format_price(cur, dec), emphasis=True),
                MetricItem("Entry", format_price(entry, dec)),
                MetricItem("Active SL", format_price(cur_sl, dec)),
                MetricItem("Target", format_price(target, dec)),
                MetricItem("MFE / MAE", f"{mfe:+.2f}R / {mae:+.2f}R"),
                MetricItem("Remaining", f"{rem:.0f}%"),
            ],
            gauge_line=build_r_gauge(r_now),
            footer_bits=[utc_str, ref, mode_badge],
            status_badge=f"LIVE {r_now:+.2f}R",
        )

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
        action_txt = f"Move SL {format_price(init_sl, dec)} ➜ {format_price(new_sl, dec)} ({be_off:+.2f}R lock)"
        if stack_unlocked:
            action_txt += f" · Stack #{max_stack} unlocked"
        narr = "Initial risk distance remains immutable for accurate R tracking."
        return _apply_test_tag(NotificationSpec(
            event_type=et,
            trade_ref=ref,
            symbol=sym,
            kicker=f"PIRATE AMTS v6 · RISK PROTECTED · {ref}",
            headline=f"🛡️ BREAKEVEN SECURED · {sym} {direction}",
            subheadline=f"Milestone {r_now:+.2f}R hit · {mode_badge}",
            tone="protected",
            color_hex=ch,
            color_int=ci,
            material_icon="shield",
            lifecycle_stage_index=2,
            summary_fallback=f"BREAKEVEN {sym} {direction} ({r_now:+.2f}R) SL {format_price(init_sl, dec)} -> {format_price(new_sl, dec)}",
            created_epoch=created_epoch,
            action_line=action_txt,
            transition_line=f"SL {format_price(init_sl, dec)} ➜ {format_price(new_sl, dec)} ({be_off:+.2f}R lock)",
            gauge_line=build_r_gauge(r_now),
            metrics=[
                MetricItem("Entry", format_price(entry, dec)),
                MetricItem("Protected SL", format_price(new_sl, dec), emphasis=True),
                MetricItem("Current", format_price(cur, dec)),
                MetricItem("Live R", f"{r_now:+.2f}R"),
            ],
            narrative=narr,
            footer_bits=[utc_str, ref, mode_badge],
            status_badge="PROTECTED (BE)",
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
        trail_mode = _format_trailing_mode(raw_tm)
        tone = "warning" if is_step1 else "protected"
        ch, ci = _tone_colors(tone)
        if is_step1:
            kicker = f"PIRATE AMTS v6 · 2-STEP RISK REDUCTION · {ref}"
            headline = f"🛡️ STOP TIGHTENED · {sym} {direction}"
            subheadline = f"{trail_mode} · Exposure reduced to {locked_r:+.2f}R"
            action_txt = f"Move SL {format_price(old_sl, dec)} ➜ {format_price(new_sl, dec)} ({locked_r:+.2f}R) — Risk cut ahead of Breakeven"
            badge = f"RISK CUT {locked_r:+.2f}R"
            icon = "shield"
        else:
            kicker = f"PIRATE AMTS v6 · STOP ADJUSTED · {ref}"
            headline = f"📐 TRAILING STOP MOVED · {sym} {direction}"
            subheadline = f"{trail_mode} · {locked_r:+.2f}R secured"
            action_txt = f"Shift SL {format_price(old_sl, dec)} ➜ {format_price(new_sl, dec)} ({locked_r:+.2f}R locked) · {trail_mode}"
            badge = f"TRAIL {locked_r:+.2f}R"
            icon = "tune"
        return _apply_test_tag(NotificationSpec(
            event_type=et,
            trade_ref=ref,
            symbol=sym,
            kicker=kicker,
            headline=headline,
            subheadline=subheadline,
            tone=tone,
            color_hex=ch,
            color_int=ci,
            material_icon=icon,
            lifecycle_stage_index=2 if is_step1 else 4,
            summary_fallback=f"{'STOP TIGHTENED' if is_step1 else 'TRAILING STOP MOVED'} {sym} {direction}: {format_price(old_sl, dec)} -> {format_price(new_sl, dec)} ({locked_r:+.2f}R)",
            created_epoch=created_epoch,
            action_line=action_txt,
            transition_line=f"SL {format_price(old_sl, dec)} ➜ {format_price(new_sl, dec)} ({locked_r:+.2f}R)",
            gauge_line=build_r_gauge(r_now),
            metrics=[
                MetricItem("New Stop", format_price(new_sl, dec), emphasis=True),
                MetricItem("Stop R", f"{locked_r:+.2f}R", emphasis=True),
                MetricItem("Current", format_price(cur, dec)),
                MetricItem("Engine", trail_mode),
            ],
            footer_bits=[utc_str, ref, mode_badge],
            status_badge=badge,
        ), test_tag)

    if et == NotificationEventType.PARTIAL_PROFIT:
        ch, ci = _tone_colors("profit")
        cur = _safe_float(p.get("current_price"))
        cur_sl = _safe_float(p.get("current_stop"))
        r_now = _safe_float(p.get("r_multiple"), 1.5)
        mfe = _safe_float(p.get("mfe_r"), r_now)
        partial_pct = _safe_float(p.get("partial_pct"), 50.0)
        rem_pct = _safe_float(p.get("remaining_size_pct"), max(0.0, 100.0 - partial_pct))
        banked_r = _safe_float(p.get("banked_r"))
        trail_lbl = _format_trailing_mode(str(p.get("trailing_mode") or "ATR_CHANDELIER"))
        return _apply_test_tag(NotificationSpec(
            event_type=et,
            trade_ref=ref,
            symbol=sym,
            kicker=f"PIRATE AMTS v6 · PARTIAL SECURED · {ref}",
            headline=f"💰 PARTIAL TAKEN · {sym} {direction}",
            subheadline=f"{partial_pct:.0f}% banked at {r_now:+.2f}R · {rem_pct:.0f}% runner active",
            tone="profit",
            color_hex=ch,
            color_int=ci,
            material_icon="savings",
            lifecycle_stage_index=3,
            summary_fallback=f"PARTIAL {sym} {direction} {partial_pct:.0f}% @ {format_price(cur, dec)} (Banked {banked_r:+.2f}R, {rem_pct:.0f}% remaining)",
            created_epoch=created_epoch,
            action_line=f"Bank {partial_pct:.0f}% at {format_price(cur, dec)} ({banked_r:+.2f}R locked) · Trail {rem_pct:.0f}% via {trail_lbl}",
            gauge_line=build_r_gauge(r_now),
            metrics=[
                MetricItem("Fill Price", format_price(cur, dec), emphasis=True),
                MetricItem("Banked R", f"{banked_r:+.2f}R", emphasis=True),
                MetricItem("Remaining", f"{rem_pct:.0f}%"),
                MetricItem("Active SL", format_price(cur_sl, dec)),
                MetricItem("Peak MFE", f"{mfe:+.2f}R"),
            ],
            footer_bits=[utc_str, ref, mode_badge],
            status_badge=f"PARTIAL ({banked_r:+.2f}R)",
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
            kicker=f"PIRATE AMTS v6 · RUNNER ENGAGED · {ref}",
            headline=f"⚡ PROFIT LOCKED · RUNNER · {sym} {direction}",
            subheadline=f"Milestone {r_now:+.2f}R · Trailing {rem_pct:.0f}% position",
            tone="profit",
            color_hex=ch,
            color_int=ci,
            material_icon="bolt",
            lifecycle_stage_index=4,
            summary_fallback=f"RUNNER {sym} {direction} @ {format_price(cur, dec)} ({r_now:+.2f}R) Locked SL {format_price(cur_sl, dec)}",
            created_epoch=created_epoch,
            action_line=f"Raise floor to {format_price(cur_sl, dec)} · Let {rem_pct:.0f}% runner ride",
            gauge_line=build_r_gauge(r_now, max_r=max(3.0, r_now + 0.5)),
            metrics=[
                MetricItem("Current", format_price(cur, dec), emphasis=True),
                MetricItem("Locked SL", format_price(cur_sl, dec), emphasis=True),
                MetricItem("Live R", f"{r_now:+.2f}R"),
                MetricItem("Runner Size", f"{rem_pct:.0f}%"),
            ],
            footer_bits=[utc_str, ref, mode_badge],
            status_badge=f"RUNNER {r_now:+.2f}R",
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
        mfe = _safe_float(p.get("mfe_r"))
        mae = _safe_float(p.get("mae_r"))
        exit_reason = _format_exit_reason(str(p.get("exit_reason") or "CLOSED"))
        banked_r = _safe_float(p.get("banked_r"))
        if is_tp:
            kicker = f"PIRATE AMTS v6 · TARGET HIT · {ref}"
            headline = f"🏆 TARGET HIT · {sym} {direction} · {r_val:+.2f}R"
            icon = "verified"
        elif r_val > 0.01:
            kicker = f"PIRATE AMTS v6 · TRADE SETTLED · {ref}"
            headline = f"🏁 WIN · {sym} {direction} · {r_val:+.2f}R"
            icon = "check_circle"
        elif abs(r_val) <= 0.01:
            kicker = f"PIRATE AMTS v6 · TRADE SETTLED · {ref}"
            headline = f"⚖️ SCRATCH · {sym} {direction} · {r_val:+.2f}R"
            icon = "check_circle"
        else:
            kicker = f"PIRATE AMTS v6 · TRADE SETTLED · {ref}"
            headline = f"🛑 LOSS CAPPED · {sym} {direction} · {r_val:+.2f}R"
            icon = "cancel"
        metrics = [
            MetricItem("Net Result", f"{r_val:+.2f}R", emphasis=True),
            MetricItem("Outcome", outcome, emphasis=True),
            MetricItem("Exit Reason", exit_reason),
            MetricItem("Duration", dur),
            MetricItem("MFE / MAE", f"{mfe:+.2f}R / {mae:+.2f}R"),
        ]
        if abs(banked_r) > 0.001:
            metrics.append(MetricItem("Banked Partial", f"{banked_r:+.2f}R"))
        return _apply_test_tag(NotificationSpec(
            event_type=et,
            trade_ref=ref,
            symbol=sym,
            kicker=kicker,
            headline=headline,
            subheadline=f"{name} · {mode_badge} · {exit_reason}",
            tone=tone,
            color_hex=ch,
            color_int=ci,
            material_icon=icon,
            lifecycle_stage_index=5,
            summary_fallback=f"{'TARGET' if is_tp else outcome} {sym} {direction} {r_val:+.2f}R ({format_price(entry, dec)} -> {format_price(exit_px, dec)}, {dur})",
            created_epoch=created_epoch,
            action_line=f"Settled {r_val:+.2f}R · {exit_reason} · {dur}",
            transition_line=f"{format_price(entry, dec)} ➜ {format_price(exit_px, dec)} ({_delta_pct(exit_px, entry)})",
            metrics=metrics,
            footer_bits=[f"Settled {utc_str}", ref, mode_badge],
            status_badge=f"{outcome} {r_val:+.2f}R",
        ), test_tag)

    if et == NotificationEventType.SIGNAL_INVALIDATED:
        ch, ci = _tone_colors("warning")
        reason = sanitize_public_text(str(p.get("reason") or "Setup conditions invalidated before entry."))
        return NotificationSpec(
            event_type=et,
            trade_ref=ref,
            symbol=sym,
            kicker=f"PIRATE AMTS v6 · SIGNAL INVALIDATED · {ref}",
            headline=f"⊘ INVALIDATED · {sym} {direction}",
            subheadline=f"{name} · {sig_type} · No position opened",
            tone="warning",
            color_hex=ch,
            color_int=ci,
            material_icon="do_not_disturb_on",
            lifecycle_stage_index=None,
            summary_fallback=f"INVALIDATED {sym} {direction} ({sig_type}): {reason}",
            created_epoch=created_epoch,
            action_line=f"Cancel pending {sym} {direction} order — not a stop-loss event",
            metrics=[MetricItem("Reason", reason), MetricItem("Status", "Not Executed")],
            footer_bits=[utc_str, ref],
            status_badge="INVALIDATED",
        )

    if et == NotificationEventType.EXECUTION_FAILED:
        ch, ci = _tone_colors("critical")
        reason = sanitize_public_text(str(p.get("reason") or "Broker order rejected or unconfirmed."))
        return NotificationSpec(
            event_type=et,
            trade_ref=ref,
            symbol=sym,
            kicker=f"PIRATE AMTS v6 · EXECUTION FAILED · {ref}",
            headline=f"✕ ORDER REJECTED · {sym} {direction}",
            subheadline=f"{mode_badge} execution attempt did not fill",
            tone="critical",
            color_hex=ch,
            color_int=ci,
            material_icon="error",
            lifecycle_stage_index=None,
            summary_fallback=f"EXECUTION FAILED {sym} {direction}: {reason}",
            created_epoch=created_epoch,
            action_line="No position opened — operator review recommended",
            metrics=[
                MetricItem("Instrument", sym),
                MetricItem("Attempted Mode", str(p.get("execution_mode") or "DERIV_MULTIPLIER_LIVE")),
                MetricItem("Error", reason),
                MetricItem("Position", "NONE OPENED", emphasis=True),
            ],
            footer_bits=[utc_str, ref],
            status_badge="FAILED",
        )

    if et == NotificationEventType.MARKET_CONDITION:
        ch, ci = _tone_colors("neutral")
        bulls = int(p.get("bull_count", 0))
        bears = int(p.get("bear_count", 0))
        trending = int(p.get("trending_count", 0))
        total = int(p.get("total_symbols", bulls + bears))
        chop_pct = ((total - trending) / total * 100.0) if total > 0 else 0.0
        rows: list[TableRow] = []
        for item in p.get("top_categories", [])[:6]:
            rows.append(
                TableRow(
                    label=str(item.get("label", "")),
                    col_a=f"{item.get('bull', 0)}▲ / {item.get('bear', 0)}▼",
                    col_b=f"{item.get('trending', 0)} trending",
                )
            )
        return NotificationSpec(
            event_type=et,
            trade_ref=ref,
            kicker="PIRATE AMTS v6 · MARKET REGIME",
            headline=f"◎ REGIME BRIEF · {total} INSTRUMENTS",
            subheadline=f"{bulls} Bull · {bears} Bear · {trending} Trending ({chop_pct:.0f}% Chop)",
            tone="neutral",
            color_hex=ch,
            color_int=ci,
            material_icon="public",
            lifecycle_stage_index=None,
            summary_fallback=f"REGIME {total} symbols: {bulls} Bull / {bears} Bear / {trending} Trending",
            created_epoch=created_epoch,
            metrics=[
                MetricItem("Bullish", str(bulls)),
                MetricItem("Bearish", str(bears)),
                MetricItem("Trending", str(trending), emphasis=True),
                MetricItem("Chop Share", f"{chop_pct:.1f}%"),
            ],
            table_headers=("Category", "Direction", "Regime"),
            table_rows=rows,
            footer_bits=[utc_str, "Cross-Market Snapshot"],
        )

    if et == NotificationEventType.DAILY_RECAP:
        net_r = _safe_float(p.get("net_r"))
        tone = "bull" if net_r > 0 else ("bear" if net_r < 0 else "neutral")
        ch, ci = _tone_colors(tone)
        paper_c = int(p.get("paper_closed", 0))
        live_c = int(p.get("live_closed", 0))
        rows = [
            TableRow("Signals", f"{int(p.get('signals_count', 0))}", f"FLIP {int(p.get('flip_count', 0))} / PB {int(p.get('pb_count', 0))}"),
            TableRow("Closed", f"{int(p.get('closed_count', 0))}", f"Paper {paper_c} / Live {live_c}"),
            TableRow("Win Rate", f"{_safe_float(p.get('win_rate')):.1f}%", f"PF {_safe_float(p.get('profit_factor')):.2f}"),
            TableRow("Net Result", f"{net_r:+.2f}R", f"Avg {_safe_float(p.get('average_r')):+.2f}R"),
            TableRow("Max Drawdown", f"-{_safe_float(p.get('max_drawdown_r')):.2f}R", f"Top: {p.get('top_market', 'NONE')}"),
        ]
        return NotificationSpec(
            event_type=et,
            trade_ref=ref,
            kicker="PIRATE AMTS v6 · DAILY PERFORMANCE",
            headline=f"◈ DAILY RECAP · {net_r:+.2f}R",
            subheadline=f"Last {int(p.get('lookback_hours', 24))}h · Paper {paper_c} / Live {live_c} · {p.get('system_status', 'OPERATIONAL')}",
            tone=tone,
            color_hex=ch,
            color_int=ci,
            material_icon="analytics",
            lifecycle_stage_index=None,
            summary_fallback=f"DAILY RECAP: {int(p.get('signals_count', 0))} signals, {int(p.get('closed_count', 0))} closed, WR {_safe_float(p.get('win_rate')):.1f}%, Net {net_r:+.2f}R",
            created_epoch=created_epoch,
            metrics=[
                MetricItem("Net R", f"{net_r:+.2f}R", emphasis=True),
                MetricItem("Win Rate", f"{_safe_float(p.get('win_rate')):.1f}%"),
                MetricItem("Profit Factor", f"{_safe_float(p.get('profit_factor')):.2f}"),
                MetricItem("Best Setup", str(p.get("best_setup", "N/A"))),
                MetricItem("Top Market", str(p.get("top_market", "NONE"))),
                MetricItem("System", str(p.get("system_status", "OPERATIONAL"))),
            ],
            table_headers=("Metric", "Primary", "Detail"),
            table_rows=rows,
            footer_bits=[utc_str, "Paper & Live separated"],
        )

    if et == NotificationEventType.PORTFOLIO_SUMMARY:
        ch, ci = _tone_colors("neutral")
        avg_r = _safe_float(p.get("avg_r"))
        return NotificationSpec(
            event_type=et,
            trade_ref=ref,
            kicker="PIRATE AMTS v6 · PORTFOLIO DIGEST",
            headline="◈ PORTFOLIO SNAPSHOT",
            subheadline=f"Feed: {p.get('feed_mode', 'UNKNOWN')} · {int(p.get('symbols_monitored', 0))} Instruments",
            tone="neutral",
            color_hex=ch,
            color_int=ci,
            material_icon="pie_chart",
            lifecycle_stage_index=None,
            summary_fallback=f"PORTFOLIO: {int(p.get('open_count', 0))} open, {int(p.get('closed_count', 0))} closed, WR {_safe_float(p.get('win_rate')):.1f}%, Avg {avg_r:+.2f}R",
            created_epoch=created_epoch,
            metrics=[
                MetricItem("Open Positions", str(int(p.get("open_count", 0)))),
                MetricItem("Closed Trades", str(int(p.get("closed_count", 0)))),
                MetricItem("Win Rate", f"{_safe_float(p.get('win_rate')):.1f}%"),
                MetricItem("Avg R", f"{avg_r:+.2f}R", emphasis=True),
                MetricItem("Profit Factor", f"{_safe_float(p.get('profit_factor')):.2f}"),
                MetricItem("Symbols", str(int(p.get("symbols_monitored", 0)))),
            ],
            footer_bits=[utc_str, "Autonomous Robot"],
        )

    sev_tone: Tone = "critical" if int(event.priority) >= 40 else "warning"
    ch, ci = _tone_colors(sev_tone)
    comp = str(p.get("component") or "runtime")
    title = sanitize_public_text(str(p.get("title") or "Operational Notice"))
    msg = sanitize_public_text(str(p.get("message") or ""))
    return NotificationSpec(
        event_type=et,
        trade_ref=ref,
        kicker=f"PIRATE AMTS v6 · {event.priority.label} ALERT",
        headline=f"⚠ {title}",
        subheadline=f"Component: {comp}",
        tone=sev_tone,
        color_hex=ch,
        color_int=ci,
        material_icon="warning",
        lifecycle_stage_index=None,
        summary_fallback=f"[{event.priority.label}] {comp}: {title}",
        created_epoch=created_epoch,
        metrics=[MetricItem("Component", comp), MetricItem("Severity", event.priority.label, emphasis=True)],
        narrative=msg,
        footer_bits=[utc_str, ref],
    )

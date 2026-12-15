"""Editorial typographic notification design system for Slack, Google Chat & Reddit.

Design principles (shared across every surface):
  * MOBILE-FIRST TEXT   - zero Markdown tables, zero Slack table blocks, zero ASCII art
  * SINGLE DIRECTION    - LONG or SHORT only (never redundant BUY · LONG / SELL · SHORT)
  * TIGHT RHYTHM        - compact framed quote blocks with hard line breaks, no sloppy gaps
  * STAGE BREADCRUMB    - clean typographic progression: Entry › BE › Lock › Trail › Exit
  * CHROMATIC SIDEBAR   - Slack attachment accent tracking direction & position health

Only real engine values are rendered. Estimated targets are always labelled as estimates.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from typing import Any

from bot.config.settings import ManagementSettings, SymbolProfile
from bot.core.enums import (
    ExitReason,
    ManagementAction,
    TradeDirection,
    TradeStage,
)
from bot.core.models import (
    ClosedTrade,
    ManagementEvent,
    MarketStateSnapshot,
    Position,
    TradeSignal,
)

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


def normalize_symbol_description(symbol: str, raw_name: str = "") -> str:
    """Return a clean, unambiguous Deriv instrument name across all asset classes."""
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

# ---------------------------------------------------------------------------
# Chromatic Palette (Slack attachment sidebar)
# ---------------------------------------------------------------------------
COLOR_LONG = "#00D68F"
COLOR_SHORT = "#FF4D6A"
COLOR_RISK_FREE = "#00B4D8"
COLOR_PROTECTED = "#10B981"
COLOR_WATCH = "#F59E0B"
COLOR_PRESSURE = "#F97316"
COLOR_CRITICAL = "#EF4444"
COLOR_WIN = "#F5B700"
COLOR_SCRATCH = "#64748B"
COLOR_LOSS = "#B83B5E"

_HEALTH_COLORS = {
    "💚 Protected": COLOR_PROTECTED,
    "🛡️ Risk-Free": COLOR_RISK_FREE,
    "🟢 Healthy": COLOR_LONG,
    "🟡 Watch": COLOR_WATCH,
    "🟠 Pressure": COLOR_PRESSURE,
    "🔴 Critical": COLOR_CRITICAL,
}

# Light/dark-safe high-contrast palette for Google Chat Cards v2 <font color="...">
_GCHAT_LONG = "#10B981"
_GCHAT_SHORT = "#F43F5E"
_GCHAT_BLUE = "#0EA5E9"
_GCHAT_PROTECTED = "#10B981"
_GCHAT_WATCH = "#F59E0B"
_GCHAT_PRESSURE = "#F97316"
_GCHAT_CRITICAL = "#EF4444"
_GCHAT_WIN = "#F59E0B"
_GCHAT_SCRATCH = "#94A3B8"
_GCHAT_LOSS = "#F43F5E"

_GCHAT_HEALTH_COLORS = {
    "💚 Protected": _GCHAT_PROTECTED,
    "🛡️ Risk-Free": _GCHAT_BLUE,
    "🟢 Healthy": _GCHAT_LONG,
    "🟡 Watch": _GCHAT_WATCH,
    "🟠 Pressure": _GCHAT_PRESSURE,
    "🔴 Critical": _GCHAT_CRITICAL,
}


def _gchat_esc(value: str) -> str:
    return html.escape(str(value), quote=False)


def _gchat_font(text: str, hex_color: str, *, bold: bool = False) -> str:
    escaped = _gchat_esc(text)
    inner = f"<b>{escaped}</b>" if bold else escaped
    return f'<font color="{hex_color}">{inner}</font>'


def _stage_trail_html(stage_idx: int) -> str:
    stages = ("Entry", "BE", "Lock", "Trail", "Exit")
    idx = max(0, min(len(stages) - 1, stage_idx))
    return " › ".join(f"<b>{s}</b>" if i == idx else s for i, s in enumerate(stages))


def _gchat_col_item(widgets: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "horizontalSizeStyle": "FILL_AVAILABLE_SPACE",
        "horizontalAlignment": "START",
        "verticalAlignment": "CENTER",
        "widgets": widgets,
    }


def _gchat_metric_tile(
    top_label: str,
    html_text: str,
    bottom_label: str,
    icon_name: str,
) -> dict[str, Any]:
    return {
        "decoratedText": {
            "topLabel": top_label,
            "text": html_text,
            "bottomLabel": bottom_label,
            "startIcon": {"materialIcon": {"name": icon_name}},
            "wrapText": True,
        }
    }


def _symbol_label(symbol: str, description: str) -> str:
    desc = normalize_symbol_description(symbol, description)
    return f"{desc} (`{symbol}`)" if desc.upper() != symbol.upper() else f"`{symbol}`"


def _symbol_plain(symbol: str, description: str) -> str:
    desc = normalize_symbol_description(symbol, description)
    return f"{desc} ({symbol})" if desc.upper() != symbol.upper() else symbol


@dataclass(frozen=True)
class TradeOpenedBundle:
    title: str
    reddit_markdown: str
    slack_text: str
    slack_blocks: list[dict[str, Any]]
    slack_color: str = COLOR_LONG
    gchat_text: str = ""
    gchat_cards: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class CommentBundle:
    reddit_markdown: str
    slack_text: str
    slack_blocks: list[dict[str, Any]]
    slack_color: str = COLOR_LONG
    gchat_text: str = ""
    gchat_cards: list[dict[str, Any]] = field(default_factory=list)


def score_and_grade(confidence: float) -> tuple[int, str]:
    score = max(0, min(100, round(confidence * 100)))
    if score >= 90:
        return score, "A+"
    if score >= 82:
        return score, "A"
    if score >= 74:
        return score, "B+"
    if score >= 66:
        return score, "B"
    if score >= 58:
        return score, "C+"
    return score, "C"


def _grade_badge(grade: str) -> str:
    return {
        "A+": "💎 A+",
        "A": "🏆 A",
        "B+": "🔥 B+",
        "B": "⚡ B",
        "C+": "✨ C+",
        "C": "🎯 C",
    }.get(grade, f"🎯 {grade}")


def _grade_tag_color(grade: str) -> str:
    if grade in ("A+", "A"):
        return "yellow"
    if grade in ("B+", "B"):
        return "orange"
    if grade in ("C+", "C"):
        return "purple"
    return "gray"


# ---------------------------------------------------------------------------
# Typographic & formatting primitives
# ---------------------------------------------------------------------------
def format_price(value: float) -> str:
    abs_v = abs(value)
    if abs_v >= 100.0:
        return f"{value:,.2f}"
    if abs_v >= 1.0:
        return f"{value:,.4f}"
    return f"{value:,.5f}"


def format_timeframe_code(sec: int | None) -> str:
    if sec is None or sec <= 0:
        return "N/A"
    if sec < 3600:
        return f"M{max(1, sec // 60)}"
    if sec < 86400:
        return f"H{max(1, sec // 3600)}"
    return f"D{max(1, sec // 86400)}"


def format_timeframe(sec: int | None) -> str:
    return format_timeframe_code(sec)


def _duration(minutes: int) -> str:
    mins = max(0, int(minutes))
    if mins < 60:
        return f"{mins}m"
    h, m = divmod(mins, 60)
    return f"{h}h {m:02d}m"


def _action_meta(direction: TradeDirection) -> tuple[str, str]:
    if direction == TradeDirection.BUY:
        return "🟢", "LONG"
    return "🔴", "SHORT"


def _direction_color(direction: TradeDirection) -> str:
    return COLOR_LONG if direction == TradeDirection.BUY else COLOR_SHORT


def _price_at_r(entry: float, risk_dist: float, direction: TradeDirection, r_mult: float) -> float:
    offset = risk_dist * r_mult
    return (entry + offset) if direction == TradeDirection.BUY else (entry - offset)


def _move_pct_str(price: float, entry: float) -> str:
    if entry <= 0.0:
        return "—"
    pct = ((price - entry) / entry) * 100.0
    if 0.0 < abs(pct) < 0.10:
        return f"{pct:+.3f}%"
    return f"{pct:+.2f}%"


def _stage_trail(stage_idx: int, *, reddit: bool = True) -> str:
    stages = ("Entry", "BE", "Lock", "Trail", "Exit")
    idx = max(0, min(len(stages) - 1, stage_idx))
    wrap = "**" if reddit else "*"
    return " › ".join(f"{wrap}{s}{wrap}" if i == idx else s for i, s in enumerate(stages))


# ---------------------------------------------------------------------------
# Slack Block Kit rich_text helpers
# ---------------------------------------------------------------------------
def _rt_text(text: str, *, bold: bool = False, italic: bool = False, code: bool = False) -> dict[str, Any]:
    node: dict[str, Any] = {"type": "text", "text": text}
    style: dict[str, bool] = {}
    if bold:
        style["bold"] = True
    if italic:
        style["italic"] = True
    if code:
        style["code"] = True
    if style:
        node["style"] = style
    return node


def _rt_tag(text: str, color: str, *, bold: bool = False) -> dict[str, Any]:
    node: dict[str, Any] = {"type": "tag", "text": text, "color": color}
    if bold:
        node["style"] = {"bold": True}
    return node


def _health_tag_meta(health: str) -> tuple[str, str]:
    """Return (clean_label, slack_tag_color) for a health badge."""
    if "Protected" in health:
        return "Protected", "green"
    if "Risk-Free" in health:
        return "Risk-Free", "blue"
    if "Healthy" in health:
        return "Healthy", "green"
    if "Watch" in health:
        return "Watch", "yellow"
    if "Pressure" in health:
        return "Pressure", "orange"
    return "Critical", "red"


def _position_health_badge(
    unrealized_r: float,
    locked_r: float,
    *,
    warning_kind: str | None = None,
) -> str:
    if warning_kind in ("DANGER_ZONE", "EXIT_WARNING") or unrealized_r <= -0.75:
        return "🔴 Critical"
    if warning_kind in ("DRAWDOWN_WARNING", "REVERSAL_WARNING") or unrealized_r <= -0.50:
        return "🟠 Pressure"
    if locked_r > 0.05:
        return "💚 Protected"
    if locked_r >= 0.0:
        return "🛡️ Risk-Free"
    if warning_kind == "MOMENTUM_WEAKENING":
        return "🟡 Watch"
    if unrealized_r >= 0.25:
        return "🟢 Healthy"
    return "🟡 Watch"


def _next_milestone(position: Position, management_cfg: ManagementSettings) -> str:
    r = max(position.unrealized_r(), position.mfe_r)
    entry = position.entry_price
    dist = position.initial_risk_distance
    direction = position.direction
    if dist <= 0:
        return "Active"
    steps = (
        (management_cfg.breakeven_trigger_r, "BE"),
        (management_cfg.profit_lock_trigger_r, "Lock"),
        (management_cfg.strong_profit_trigger_r, "Trail"),
        (management_cfg.runner_trigger_r, "Runner"),
    )
    for trig, label in steps:
        if r < trig:
            px = format_price(_price_at_r(entry, dist, direction, trig))
            return f"{label} `{px}` (+{trig:.2f}R)"
    return "Trailing runner"


_ACTION_META: dict[ManagementAction, tuple[str, str]] = {
    ManagementAction.MOVE_TO_BREAKEVEN: ("🛡️", "BREAKEVEN SECURED"),
    ManagementAction.LOCK_PROFIT: ("🔒", "PROFIT LOCKED"),
    ManagementAction.TRAIL: ("📐", "TRAILING STOP MOVED"),
    ManagementAction.TIGHTEN_STOP: ("⚡", "STOP TIGHTENED"),
    ManagementAction.REDUCE: ("✂️", "PARTIAL TAKEN"),
}

_EXIT_LABEL: dict[ExitReason, str] = {
    ExitReason.TRAILING_STOP: "📐 Trailing stop hit",
    ExitReason.PROFIT_LOCK_STOP: "🔒 Profit-lock stop hit",
    ExitReason.BREAKEVEN_STOP: "🛡️ Breakeven stop hit",
    ExitReason.STOP_LOSS: "🛑 Initial stop hit",
    ExitReason.MOMENTUM_DETERIORATION: "📉 Momentum exit",
    ExitReason.THESIS_INVALIDATION: "⚠️ Structure invalidated",
    ExitReason.TIME_STAGNATION: "⏱️ Time expiry",
    ExitReason.ABNORMAL_REGIME: "🚨 Volatility exit",
    ExitReason.HARD_INVALIDATION: "🚨 Hard invalidation",
    ExitReason.TAKE_PROFIT: "🎯 Target reached",
    ExitReason.EOD_FLATTEN: "🕒 Session EOD flatten",
    ExitReason.RISK_CIRCUIT_BREAKER: "🚨 Risk circuit breaker",
}


def _ladder_rows(
    entry: float,
    sl: float,
    targets: list[tuple[str, float, float]],
) -> list[tuple[str, float, str]]:
    rows: list[tuple[str, float, str]] = [("ENTRY", entry, "0.0R"), ("STOP", sl, "-1.0R")]
    for label, price, r in targets:
        r_fmt = f"+{r:.1f}R" if abs(r * 10 - round(r * 10)) < 1e-6 else f"+{r:.2f}R"
        rows.append((label, price, r_fmt))
    rows.sort(key=lambda row: row[1], reverse=True)
    return rows


_TARGET_ROLE = {
    "TP3": "Runner",
    "TP2": "Trail",
    "TP1": "Lock",
    "TARGET": "Fixed",
}


# ---------------------------------------------------------------------------
# New signal / position opened
# ---------------------------------------------------------------------------
def build_trade_opened_bundle(
    position: Position,
    signal: TradeSignal,
    market_state: MarketStateSnapshot,
    symbol_cfg: SymbolProfile,
    management_cfg: ManagementSettings,
    risk_pct: float,
    symbol_history_trades: list[ClosedTrade] | None = None,
) -> TradeOpenedBundle:
    del market_state, risk_pct, symbol_history_trades
    emoji, dir_label = _action_meta(position.direction)
    desc = normalize_symbol_description(position.symbol, symbol_cfg.description or position.symbol)
    tf_sec = signal.timeframe_sec if signal.timeframe_sec > 0 else symbol_cfg.primary_timeframe
    tf_code = format_timeframe_code(tf_sec)
    utc_str = position.opened_at.strftime("%H:%M UTC")

    has_strength = signal.confidence > 0.0
    score, grade = score_and_grade(signal.confidence)
    grade_badge = _grade_badge(grade)

    entry = position.entry_price
    sl = position.initial_stop
    risk_dist = position.initial_risk_distance

    targets: list[tuple[str, float, float]] = []
    estimated = False
    tp_px: float | None = None
    rr_val: float | None = None
    if risk_dist > 0:
        if position.take_profit is not None:
            rr_val = abs(position.take_profit - entry) / risk_dist
            tp_px = position.take_profit
            targets.append(("TARGET", tp_px, rr_val))
        else:
            estimated = True
            tp1_r = management_cfg.profit_lock_trigger_r
            tp2_r = management_cfg.strong_profit_trigger_r
            tp3_r = management_cfg.runner_trigger_r
            if signal.metadata.get("engine") == "vice5" and signal.metadata.get("exit_mode") == "MODE_B_HYBRID_SCALP":
                raw_pr = signal.metadata.get("hybrid_partial_r")
                if raw_pr is not None and float(raw_pr) > 0:
                    tp2_r = float(raw_pr)
                    if tp1_r >= tp2_r:
                        tp1_r = round(tp2_r * 0.65, 2)
                    if tp3_r <= tp2_r:
                        tp3_r = round(tp2_r + 0.75, 2)
            for label, r_mult in (
                ("TP1", tp1_r),
                ("TP2", tp2_r),
                ("TP3", tp3_r),
            ):
                targets.append((label, _price_at_r(entry, risk_dist, position.direction, r_mult), r_mult))
            tp_px = targets[-1][1]
            rr_val = tp3_r

    title = (
        f"{emoji} {dir_label} · {desc} ({position.symbol}) · {tf_code}"
        + (f" · {grade_badge}" if has_strength else "")
    )[:295]

    rows = _ladder_rows(entry, sl, targets)
    rr_txt = f"1:{rr_val:.1f}" if rr_val is not None else ""
    est_note = "Est. targets · exits managed dynamically" if estimated else "Fixed target"
    entry_px = format_price(entry)

    # ---- Reddit (Tight editorial Markdown, zero tables, zero ASCII) ----
    meta_pills = [f"`{tf_code}`"]
    is_et2 = signal.metadata.get("engine") == "early_trend_v2"
    is_vice5 = signal.metadata.get("engine") == "vice5"
    vice5_order_action = str(signal.metadata.get("order_action", ""))
    is_passive_retest = is_vice5 and vice5_order_action == "PLACE_PASSIVE_RETEST_LIMIT"
    vice5_diag = signal.metadata.get("diagnostics") if is_vice5 and isinstance(signal.metadata.get("diagnostics"), dict) else {}
    vice5_exit_label = str(signal.metadata.get("exit_mode_label", "")) if is_vice5 else ""
    ttl_bars = max(1, int(signal.metadata.get("pending_ttl_bars", 2) or 2))
    ttl_min_txt = f"{ttl_bars}-bar TTL"
    entry_exec_label = (
        f"Passive Limit ({ttl_min_txt})"
        if is_passive_retest
        else ("Marketable Limit" if is_vice5 else "Market")
    )
    sig_status = str(signal.metadata.get("signal_status", "CONFIRMED"))
    raw_size_mult = signal.metadata.get("size_multiplier")
    size_mult_val = float(raw_size_mult) if (is_et2 and raw_size_mult is not None) else None
    raw_sl_atr = signal.metadata.get("sl_atr_multiple")
    sl_atr_val = float(raw_sl_atr) if ((is_et2 or is_vice5) and raw_sl_atr is not None) else None
    if is_vice5:
        meta_pills.append("**VICE-5 BAR-1**")
        meta_pills.append("`PASSIVE RETEST LIMIT`" if is_passive_retest else "`MARKETABLE LIMIT`")
        if vice5_exit_label:
            meta_pills.append(f"`{vice5_exit_label}`")
    elif is_et2:
        prog_pct = round(float(signal.metadata.get("bar_progress", 1.0)) * 100)
        status_label = f"PROVISIONAL ({prog_pct}% FORMING {tf_code})" if sig_status == "PROVISIONAL" else f"CONFIRMED (CLOSED {tf_code})"
        meta_pills.append(f"**{status_label}**")
        if signal.metadata.get("entry_style"):
            meta_pills.append(f"`{signal.metadata['entry_style']}`")
    if has_strength:
        meta_pills.append(f"**{grade_badge}** `{score}/100`")
    if rr_txt:
        meta_pills.append(f"**R:R `{rr_txt}`**")
    if size_mult_val is not None:
        meta_pills.append(f"**Size `{size_mult_val:.2f}×`**")
    meta_pills.append(utc_str)

    if targets:
        quote_hdr = "**Targets (Est.)**" if estimated else "**Fixed Target**"
    else:
        quote_hdr = "**Trade Plan**"

    quote_lines = [f"> {quote_hdr}  "]
    for idx, (label, price, r_str) in enumerate(rows):
        px_str = format_price(price)
        pct_str = _move_pct_str(price, entry)
        suffix = "  " if idx < len(rows) - 1 else ""
        if label == "ENTRY":
            quote_lines.append(f"> **📍 ENTRY · `{px_str}`** · {entry_exec_label}{suffix}")
        elif label == "STOP":
            sl_atr_bit = f" · {sl_atr_val:.2f}× ATR" if sl_atr_val is not None else ""
            quote_lines.append(f"> 🛑 **STOP** · `{px_str}` · `{r_str}` ({pct_str}{sl_atr_bit}){suffix}")
        else:
            quote_lines.append(f"> 🎯 **{label}** · `{px_str}` · `{r_str}` ({pct_str}){suffix}")

    vice5_telemetry_str = ""
    if is_vice5 and vice5_diag:
        t_bits = []
        if "tr_mult" in vice5_diag:
            t_bits.append(f"TR {float(vice5_diag['tr_mult']):.2f}× ATR")
        if "er10" in vice5_diag:
            t_bits.append(f"ER {float(vice5_diag['er10']):.2f}")
        if "vcr_prev" in vice5_diag:
            t_bits.append(f"VCR {float(vice5_diag['vcr_prev']):.2f}")
        if float(vice5_diag.get("has_volume", 1.0)) >= 0.5 and "rvol_bar" in vice5_diag:
            t_bits.append(f"RVOL {float(vice5_diag['rvol_bar']):.2f}×")
        if "cost_to_atr" in vice5_diag:
            t_bits.append(f"Cost {float(vice5_diag['cost_to_atr']) * 100:.1f}% ATR")
        vice5_telemetry_str = " · ".join(t_bits)
    is_vice5_mode_b = is_vice5 and str(signal.metadata.get("exit_mode", "")) == "MODE_B_HYBRID_SCALP"

    def _target_role_for(lbl: str) -> str:
        if is_vice5:
            if is_vice5_mode_b and lbl == "TP2":
                return "50% Partial + BE"
            if lbl == "TP1":
                return "Ratchet"
        return _TARGET_ROLE.get(lbl, "Target")

    reddit_lines = [
        f"### {emoji} {dir_label} — {_symbol_label(position.symbol, symbol_cfg.description or position.symbol)}",
        " · ".join(meta_pills),
        "",
        "\n".join(quote_lines),
    ]
    if vice5_telemetry_str:
        reddit_lines.append(f"  \n**VICE-5 Bar-1:** `{vice5_telemetry_str}`")
    reddit_lines.extend(
        [
            "",
            f"**Stage:** {_stage_trail(0, reddit=True)}  ",
            f"^({est_note} · Live updates follow in this thread · ID: {position.trade_id})",
        ]
    )
    reddit_md = "\n".join(reddit_lines)

    # ---- Slack (Clean Block Kit rich_text + colored tags + quote rail) ----
    header_plain = f"{dir_label} · {desc} ({position.symbol})"[:148]
    ribbon_elems: list[dict[str, Any]] = [
        _rt_tag(dir_label, "green" if position.direction == TradeDirection.BUY else "red", bold=True),
        _rt_text(" "),
        _rt_tag(tf_code, "blue", bold=True),
    ]
    if is_vice5:
        ribbon_elems.extend([
            _rt_text(" "),
            _rt_tag("VICE-5", "indigo", bold=True),
            _rt_text(" "),
            _rt_tag(
                f"PASSIVE LIMIT · {ttl_bars}-BAR TTL" if is_passive_retest else "MARKETABLE LIMIT",
                "orange" if is_passive_retest else "blue",
                bold=True,
            ),
        ])
    elif is_et2:
        ribbon_elems.extend([
            _rt_text(" "),
            _rt_tag(
                "PROVISIONAL" if sig_status == "PROVISIONAL" else "CONFIRMED",
                "orange" if sig_status == "PROVISIONAL" else "indigo",
                bold=True,
            ),
        ])
    if has_strength:
        ribbon_elems.extend([_rt_text(" "), _rt_tag(f"{grade} · {score}/100", _grade_tag_color(grade), bold=True)])
    if rr_txt:
        ribbon_elems.extend([_rt_text(" "), _rt_tag(f"R:R {rr_txt}", "indigo")])
    if size_mult_val is not None:
        ribbon_elems.extend([_rt_text(" "), _rt_tag(f"Size {size_mult_val:.2f}×", "blue")])
    if targets:
        ribbon_elems.extend(
            [
                _rt_text(" "),
                _rt_tag("Est. Targets" if estimated else "Fixed Target", "gray"),
            ]
        )
    ribbon_elems.append(_rt_text(f"  {utc_str}", italic=True))

    quote_elems: list[dict[str, Any]] = []
    for idx, (label, price, r_str) in enumerate(rows):
        if idx > 0:
            quote_elems.append(_rt_text("\n"))
        px_str = format_price(price)
        pct_str = _move_pct_str(price, entry)
        if label == "ENTRY":
            quote_elems.extend(
                [
                    _rt_tag("ENTRY", "blue", bold=True),
                    _rt_text(" "),
                    _rt_text(px_str, bold=True, code=True),
                    _rt_text(f"  {entry_exec_label}"),
                ]
            )
        elif label == "STOP":
            sl_atr_bit = f" · {sl_atr_val:.2f}× ATR" if sl_atr_val is not None else ""
            quote_elems.extend(
                [
                    _rt_tag("STOP", "red", bold=True),
                    _rt_text(" "),
                    _rt_text(px_str, bold=True, code=True),
                    _rt_text(f"  -1.0R{sl_atr_bit} · {pct_str}"),
                ]
            )
        else:
            is_top = label in ("TP3", "TARGET")
            role = _target_role_for(label)
            quote_elems.extend(
                [
                    _rt_tag(label, "green", bold=is_top),
                    _rt_text(" "),
                    _rt_text(px_str, bold=True, code=True),
                    _rt_text(f"  {r_str} · {pct_str} · {role}"),
                ]
            )
    if vice5_telemetry_str:
        quote_elems.extend(
            [
                _rt_text("\n"),
                _rt_tag("VICE-5", "gray", bold=True),
                _rt_text(f"  {vice5_telemetry_str}"),
            ]
        )
    if is_vice5 and vice5_exit_label:
        quote_elems.extend(
            [
                _rt_text("\n"),
                _rt_tag("EXIT PLAN", "indigo", bold=True),
                _rt_text(f"  {vice5_exit_label}"),
            ]
        )

    blocks: list[dict[str, Any]] = [
        {"type": "header", "text": {"type": "plain_text", "text": header_plain, "emoji": True}},
        {
            "type": "rich_text",
            "elements": [
                {"type": "rich_text_section", "elements": ribbon_elems},
                {"type": "rich_text_quote", "elements": quote_elems},
            ],
        },
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"{_stage_trail(0, reddit=False)} · Live updates in thread · {symbol_cfg.reddit_flair} · ID: `{position.trade_id}`",
                }
            ],
        },
    ]

    slack_parts = [
        f"{emoji} {dir_label}",
        f"{desc} ({position.symbol})",
        tf_code,
    ]
    if is_vice5:
        slack_parts.append("PASSIVE LIMIT" if is_passive_retest else "VICE-5")
    slack_parts.extend([f"Entry {entry_px}", f"SL {format_price(sl)}"])
    if tp_px is not None and rr_txt:
        slack_parts.append(f"{'Est. TP' if estimated else 'TP'} {format_price(tp_px)} ({rr_txt})")
    if has_strength:
        slack_parts.append(f"{grade_badge} ({score}/100)")

    # ---- Google Chat (MD3 Multi-Column Cards v2 + compact push text) ----
    gchat_sub_bits = [tf_code]
    if is_vice5:
        gchat_sub_bits.append(f"VICE-5 PASSIVE LIMIT ({ttl_bars}-BAR TTL)" if is_passive_retest else "VICE-5 BAR-1")
        if vice5_exit_label:
            gchat_sub_bits.append(vice5_exit_label)
    elif is_et2:
        prog_pct = round(float(signal.metadata.get("bar_progress", 1.0)) * 100)
        gchat_sub_bits.append(
            f"PROVISIONAL ({prog_pct}% FORMING {tf_code})" if sig_status == "PROVISIONAL" else f"CONFIRMED (CLOSED {tf_code})"
        )
        if signal.metadata.get("entry_style"):
            gchat_sub_bits.append(str(signal.metadata["entry_style"]))
    if has_strength:
        gchat_sub_bits.append(f"{grade_badge} {score}/100")
    if rr_txt:
        gchat_sub_bits.append(f"R:R {rr_txt}")
    if size_mult_val is not None:
        gchat_sub_bits.append(f"Size {size_mult_val:.2f}×")
    gchat_sub_bits.append(utc_str)

    gchat_hero_widgets: list[dict[str, Any]] = [
        {
            "columns": {
                "columnItems": [
                    _gchat_col_item(
                        [
                            _gchat_metric_tile(
                                "ENTRY",
                                _gchat_font(entry_px, _GCHAT_BLUE, bold=True),
                                f"{entry_exec_label} · {tf_code}",
                                "my_location",
                            )
                        ]
                    ),
                    _gchat_col_item(
                        [
                            _gchat_metric_tile(
                                "STOP",
                                _gchat_font(format_price(sl), _GCHAT_CRITICAL, bold=True),
                                (
                                    f"-1.0R · {sl_atr_val:.2f}× ATR ({_move_pct_str(sl, entry)})"
                                    if sl_atr_val is not None
                                    else f"-1.0R ({_move_pct_str(sl, entry)})"
                                ),
                                "shield",
                            )
                        ]
                    ),
                ]
            }
        }
    ]
    if tp_px is not None or has_strength:
        left_tile = (
            _gchat_metric_tile(
                "TARGET" if estimated else "FIXED TP",
                _gchat_font(format_price(tp_px), _GCHAT_LONG, bold=True),
                f"R:R {rr_txt} ({_move_pct_str(tp_px, entry)})" if rr_txt else _move_pct_str(tp_px, entry),
                "flag",
            )
            if tp_px is not None
            else _gchat_metric_tile("EXECUTION", "<b>Dynamic Exit</b>", tf_code, "flag")
        )
        right_tile = (
            _gchat_metric_tile(
                "QUALITY",
                _gchat_font(f"{grade_badge} ({score}/100)", _GCHAT_WIN, bold=True),
                vice5_telemetry_str if vice5_telemetry_str else symbol_cfg.reddit_flair,
                "bolt",
            )
            if has_strength
            else _gchat_metric_tile("STATUS", f"<b>{_gchat_esc(sig_status)}</b>", symbol_cfg.reddit_flair, "bolt")
        )
        gchat_hero_widgets.append(
            {"columns": {"columnItems": [_gchat_col_item([left_tile]), _gchat_col_item([right_tile])]}}
        )

    gchat_ladder_lines: list[str] = []
    for label, price, r_str in rows:
        px_str = format_price(price)
        pct_str = _move_pct_str(price, entry)
        if label == "ENTRY":
            gchat_ladder_lines.append(
                f"📍 {_gchat_font(f'ENTRY · {px_str}', _GCHAT_BLUE, bold=True)} · <i>{_gchat_esc(entry_exec_label)}</i>"
            )
        elif label == "STOP":
            sl_atr_bit = f" · {sl_atr_val:.2f}× ATR" if sl_atr_val is not None else ""
            gchat_ladder_lines.append(
                f"🛑 {_gchat_font(f'STOP · {px_str}', _GCHAT_CRITICAL, bold=True)} · {_gchat_esc(r_str)}{_gchat_esc(sl_atr_bit)} ({_gchat_esc(pct_str)})"
            )
        else:
            role = _target_role_for(label)
            gchat_ladder_lines.append(
                f"🎯 {_gchat_font(f'{label} · {px_str}', _GCHAT_LONG, bold=True)} · {_gchat_esc(r_str)} ({_gchat_esc(pct_str)}) · <i>{_gchat_esc(role)}</i>"
            )

    gchat_section_hdr = (
        "PRICE LADDER · EST. TARGETS"
        if (targets and estimated)
        else ("PRICE LADDER · FIXED TARGET" if targets else "TRADE PLAN")
    )
    gchat_cards: list[dict[str, Any]] = [
        {
            "cardId": f"open-{position.trade_id}"[:64],
            "card": {
                "header": {
                    "title": f"{emoji} {dir_label} · {desc} ({position.symbol})",
                    "subtitle": " · ".join(gchat_sub_bits),
                },
                "sections": [
                    {"widgets": gchat_hero_widgets},
                    {
                        "header": gchat_section_hdr,
                        "widgets": [
                            {"textParagraph": {"text": "<br>".join(gchat_ladder_lines)}},
                        ],
                    },
                    {
                        "widgets": [
                            {
                                "decoratedText": {
                                    "startIcon": {"materialIcon": {"name": "timeline"}},
                                    "topLabel": "STAGE PROGRESSION",
                                    "text": _stage_trail_html(0),
                                    "bottomLabel": f"{est_note} · Follow thread for live updates · {symbol_cfg.reddit_flair} · ID: {position.trade_id}",
                                    "wrapText": True,
                                }
                            }
                        ],
                    },
                ],
            },
        }
    ]

    gchat_text_parts = [
        f"{emoji} {dir_label} · {desc} ({position.symbol}) · {tf_code}",
    ]
    if is_vice5:
        gchat_text_parts.append("PASSIVE LIMIT" if is_passive_retest else "VICE-5")
    gchat_text_parts.append(f"Entry {entry_px} · SL {format_price(sl)}")
    if tp_px is not None and rr_txt:
        gchat_text_parts.append(f"{'Est. TP' if estimated else 'TP'} {format_price(tp_px)} ({rr_txt})")
    if has_strength:
        gchat_text_parts.append(f"{grade_badge} ({score}/100)")

    return TradeOpenedBundle(
        title=title,
        reddit_markdown=reddit_md,
        slack_text=" · ".join(slack_parts),
        slack_blocks=blocks,
        slack_color=_direction_color(position.direction),
        gchat_text=" · ".join(gchat_text_parts),
        gchat_cards=gchat_cards,
    )


def _resolve_tf_sec(
    position: Position | None,
    market_state: MarketStateSnapshot | None,
    symbol_cfg: SymbolProfile,
) -> int:
    if position is not None:
        raw = position.metadata.get("timeframe_sec")
        if isinstance(raw, (int, float)) and int(raw) > 0:
            return int(raw)
    if market_state is not None and market_state.timeframe_sec > 0:
        return market_state.timeframe_sec
    return symbol_cfg.primary_timeframe


# ---------------------------------------------------------------------------
# Thread: management updates
# ---------------------------------------------------------------------------
def build_management_comment_bundle(
    position: Position,
    event: ManagementEvent,
    market_state: MarketStateSnapshot,
    symbol_cfg: SymbolProfile,
    prev_stop: float,
    management_cfg: ManagementSettings | None = None,
) -> CommentBundle:
    cfg = management_cfg or ManagementSettings()
    emoji, dir_label = _action_meta(position.direction)
    action = event.decision.action
    new_stop = (
        event.decision.new_stop_price
        if event.decision.new_stop_price is not None
        else position.current_stop
    )
    locked = position.r_for_price(new_stop)
    cur = event.unrealized_r
    tf_min = max(1, _resolve_tf_sec(position, market_state, symbol_cfg) // 60)
    dur_str = _duration(position.bars_held * tf_min)
    health = _position_health_badge(cur, locked)
    health_plain, health_color = _health_tag_meta(health)
    next_str = _next_milestone(position, cfg)
    icon, action_title = _ACTION_META.get(action, ("🔄", action.value))

    reached_be = locked >= -1e-9
    reached_lock = locked >= cfg.profit_lock_floor_r * 0.99
    reached_trail = position.stage == TradeStage.TRAILING or action == ManagementAction.TRAIL
    stage_idx = 3 if reached_trail else (2 if reached_lock else (1 if reached_be else 0))

    old_px = format_price(prev_stop)
    new_px = format_price(new_stop)
    entry_px = format_price(position.entry_price)
    cur_px = format_price(event.current_price)
    desc = normalize_symbol_description(position.symbol, symbol_cfg.description)
    sym_md = _symbol_label(position.symbol, symbol_cfg.description)
    sym_plain = _symbol_plain(position.symbol, symbol_cfg.description)

    partial_banked_r = (
        float(event.decision.inputs["locked_r"])
        if action == ManagementAction.REDUCE and "locked_r" in event.decision.inputs
        else None
    )
    partial_pct = max(1, round((event.decision.reduce_fraction or 0.50) * 100))
    partial_tgt_r = (
        float(event.decision.inputs["hybrid_partial_r"])
        if action == ManagementAction.REDUCE and "hybrid_partial_r" in event.decision.inputs
        else None
    )
    partial_scope = f"{partial_pct}% @ +{partial_tgt_r:g}R" if partial_tgt_r is not None else f"{partial_pct}% scaled out"
    partial_note_md = (
        f" · Banked **`{partial_banked_r:+.2f}R`** ({partial_scope})"
        if partial_banked_r is not None
        else ""
    )
    partial_note_plain = (
        f" · Banked {partial_banked_r:+.2f}R ({partial_scope})"
        if partial_banked_r is not None
        else ""
    )

    # ---- Reddit (Tight organized quote card) ----
    reddit_lines = [
        f"### {icon} {action_title} — {emoji} {dir_label} · {sym_md}",
        f"**`{cur:+.2f}R`** · {health} · `{dur_str}`",
        "",
        f"> **Price:** `{cur_px}` (`{cur:+.2f}R`) · Entry `{entry_px}`{partial_note_md}  ",
        f"> **Stop:** `{old_px}` ➜ **`{new_px}`** · Locked **`{locked:+.2f}R`**  ",
        f"> **Peak:** `{event.mfe_r:+.2f}R` · **Next:** {next_str}",
        "",
        f"**Stage:** {_stage_trail(stage_idx, reddit=True)}  ",
        f"^(Live position update · ID: {position.trade_id})",
    ]
    reddit_md = "\n".join(reddit_lines)

    # ---- Slack (Clean rich_text tags + quote block) ----
    action_tag_color = (
        "blue"
        if action == ManagementAction.MOVE_TO_BREAKEVEN
        else ("orange" if action in (ManagementAction.TIGHTEN_STOP, ManagementAction.REDUCE) else "green")
    )
    pnl_tag_color = "green" if cur >= 0 else "orange"

    title_section = [
        _rt_tag(f"{icon} {action_title}", action_tag_color, bold=True),
        _rt_text(f"  {dir_label} · ", bold=True),
        _rt_text(f"{desc} " if desc.upper() != position.symbol.upper() else ""),
        _rt_text(position.symbol, code=True),
        _rt_text(" "),
        _rt_tag(f"{cur:+.2f}R", pnl_tag_color, bold=True),
        _rt_text(" "),
        _rt_tag(health_plain, health_color),
    ]

    next_plain = next_str.replace("`", "")
    quote_elems: list[dict[str, Any]] = [
        _rt_text("Price: ", bold=True),
        _rt_text(cur_px, bold=True, code=True),
        _rt_text(f" ({cur:+.2f}R) · Entry "),
        _rt_text(entry_px, code=True),
        *([_rt_text(partial_note_plain, bold=True)] if partial_note_plain else []),
        _rt_text("\nStop: ", bold=True),
        _rt_text(old_px, code=True),
        _rt_text(" ➜ "),
        _rt_text(new_px, bold=True, code=True),
        _rt_text(" · Locked "),
        _rt_tag(f"{locked:+.2f}R", "green" if locked > 0.05 else "blue", bold=True),
        _rt_text("\nPeak: ", bold=True),
        _rt_text(f"{event.mfe_r:+.2f}R", code=True),
        _rt_text(f" · Next: {next_plain}"),
    ]

    slack_blocks: list[dict[str, Any]] = [
        {
            "type": "rich_text",
            "elements": [
                {"type": "rich_text_section", "elements": title_section},
                {"type": "rich_text_quote", "elements": quote_elems},
            ],
        },
        {
            "type": "context",
            "elements": [
                {"type": "mrkdwn", "text": f"{_stage_trail(stage_idx, reddit=False)} · {dur_str} · ID: `{position.trade_id}`"}
            ],
        },
    ]

    slack_text = f"{icon} {action_title} · {sym_plain} · {cur:+.2f}R · {health} · Stop {old_px} ➜ {new_px}"
    health_color_hex = _HEALTH_COLORS.get(health, COLOR_PROTECTED)

    gchat_pnl_color = _GCHAT_LONG if cur >= 0 else _GCHAT_WATCH
    gchat_lock_color = _GCHAT_PROTECTED if locked > 0.05 else _GCHAT_BLUE
    gchat_cards: list[dict[str, Any]] = [
        {
            "cardId": f"mgmt-{event.event_id}"[:64],
            "card": {
                "header": {
                    "title": f"{icon} {action_title}",
                    "subtitle": f"{emoji} {dir_label} · {sym_plain} · {cur:+.2f}R · {dur_str}",
                },
                "sections": [
                    {
                        "widgets": [
                            {
                                "columns": {
                                    "columnItems": [
                                        _gchat_col_item(
                                            [
                                                _gchat_metric_tile(
                                                    "LIVE PRICE",
                                                    f"<b>{_gchat_esc(cur_px)}</b> ({_gchat_font(f'{cur:+.2f}R', gchat_pnl_color, bold=True)})",
                                                    f"Entry {entry_px} · Peak {event.mfe_r:+.2f}R",
                                                    "monitoring",
                                                )
                                            ]
                                        ),
                                        _gchat_col_item(
                                            [
                                                _gchat_metric_tile(
                                                    "NEW STOP",
                                                    f"{_gchat_esc(old_px)} ➜ {_gchat_font(new_px, gchat_lock_color, bold=True)}",
                                                    (
                                                        f"Locked {locked:+.2f}R · Banked {partial_banked_r:+.2f}R ({partial_scope})"
                                                        if partial_banked_r is not None
                                                        else f"Locked {locked:+.2f}R"
                                                    ),
                                                    "verified_user",
                                                )
                                            ]
                                        ),
                                    ]
                                }
                            }
                        ]
                    },
                    {
                        "widgets": [
                            {
                                "decoratedText": {
                                    "startIcon": {"materialIcon": {"name": "timeline"}},
                                    "topLabel": f"NEXT: {next_plain}",
                                    "text": _stage_trail_html(stage_idx),
                                    "bottomLabel": f"Live position update · {dur_str} · ID: {position.trade_id}",
                                    "wrapText": True,
                                }
                            }
                        ]
                    },
                ],
            },
        }
    ]
    gchat_text = f"{icon} {action_title} · {sym_plain} · {cur:+.2f}R · {health} · Stop {old_px} ➜ {new_px}"

    return CommentBundle(
        reddit_markdown=reddit_md,
        slack_text=slack_text,
        slack_blocks=slack_blocks,
        slack_color=health_color_hex,
        gchat_text=gchat_text,
        gchat_cards=gchat_cards,
    )


# ---------------------------------------------------------------------------
# Thread: warnings (must never contain final-exit keywords)
# ---------------------------------------------------------------------------
def build_position_warning_comment_bundle(
    position: Position,
    market_state: MarketStateSnapshot,
    symbol_cfg: SymbolProfile,
    *,
    warning_kind: str,
    headline: str,
    note: str,
    detail: str = "",
    management_cfg: ManagementSettings | None = None,
) -> CommentBundle:
    """Concise position-health warning without matching final-exit keywords."""
    del note, detail
    cfg = management_cfg or ManagementSettings()
    emoji, dir_label = _action_meta(position.direction)
    cur = position.unrealized_r()
    stop_r = position.r_for_price(position.current_stop)
    remaining_to_stop_r = max(0.0, cur - stop_r)
    tf_min = max(1, _resolve_tf_sec(position, market_state, symbol_cfg) // 60)
    dur_str = _duration(position.bars_held * tf_min)
    health = _position_health_badge(cur, stop_r, warning_kind=warning_kind)
    health_plain, health_color = _health_tag_meta(health)

    reached_be = stop_r >= -1e-9
    reached_lock = stop_r >= cfg.profit_lock_floor_r * 0.99
    reached_trail = position.stage == TradeStage.TRAILING
    stage_idx = 3 if reached_trail else (2 if reached_lock else (1 if reached_be else 0))

    entry_px = format_price(position.entry_price)
    cur_px = format_price(position.current_price)
    stop_px = format_price(position.current_stop)
    desc = normalize_symbol_description(position.symbol, symbol_cfg.description)
    sym_md = _symbol_label(position.symbol, symbol_cfg.description)
    sym_plain = _symbol_plain(position.symbol, symbol_cfg.description)

    # ---- Reddit (Tight organized warning card) ----
    reddit_lines = [
        f"### {headline} — {emoji} {dir_label} · {sym_md}",
        f"**`{cur:+.2f}R`** · {health} · Buffer **`{remaining_to_stop_r:.2f}R`** · `{dur_str}`",
        "",
        f"> **Price:** `{cur_px}` (`{cur:+.2f}R`) · Entry `{entry_px}`  ",
        f"> **Protective SL:** `{stop_px}` (`{stop_r:+.2f}R`) · Buffer **`{remaining_to_stop_r:.2f}R`**  ",
        f"> **Range:** Peak `{position.mfe_r:+.2f}R` · Dip `{position.mae_r:+.2f}R`",
        "",
        f"**Stage:** {_stage_trail(stage_idx, reddit=True)}  ",
        f"^(Position active · ID: {position.trade_id})",
    ]
    reddit_md = "\n".join(reddit_lines)

    # ---- Slack (Clean rich_text tags + quote block) ----
    title_section = [
        _rt_tag(headline, health_color, bold=True),
        _rt_text(f"  {dir_label} · ", bold=True),
        _rt_text(f"{desc} " if desc.upper() != position.symbol.upper() else ""),
        _rt_text(position.symbol, code=True),
        _rt_text(" "),
        _rt_tag(f"{cur:+.2f}R", "green" if cur >= 0 else health_color, bold=True),
        _rt_text(" "),
        _rt_tag(health_plain, health_color),
    ]

    quote_elems: list[dict[str, Any]] = [
        _rt_text("Price: ", bold=True),
        _rt_text(cur_px, bold=True, code=True),
        _rt_text(f" ({cur:+.2f}R) · Entry "),
        _rt_text(entry_px, code=True),
        _rt_text("\nProtective SL: ", bold=True),
        _rt_text(stop_px, bold=True, code=True),
        _rt_text(f" ({stop_r:+.2f}R) · Buffer "),
        _rt_tag(f"{remaining_to_stop_r:.2f}R", health_color, bold=True),
        _rt_text("\nRange: ", bold=True),
        _rt_text(f"Peak {position.mfe_r:+.2f}R · Dip {position.mae_r:+.2f}R", code=True),
    ]

    slack_blocks: list[dict[str, Any]] = [
        {
            "type": "rich_text",
            "elements": [
                {"type": "rich_text_section", "elements": title_section},
                {"type": "rich_text_quote", "elements": quote_elems},
            ],
        },
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"{_stage_trail(stage_idx, reddit=False)} · {dur_str} · Position active · ID: `{position.trade_id}`",
                }
            ],
        },
    ]

    slack_text = (
        f"{headline} · {sym_plain} · {cur:+.2f}R · {health} · "
        f"Protective SL {stop_px} ({remaining_to_stop_r:.2f}R buffer)"
    )
    warn_color = _HEALTH_COLORS.get(health, COLOR_WATCH)

    gchat_warn_color = _GCHAT_HEALTH_COLORS.get(health, _GCHAT_WATCH)
    gchat_cur_color = _GCHAT_LONG if cur >= 0 else gchat_warn_color
    gchat_cards: list[dict[str, Any]] = [
        {
            "cardId": f"warn-{position.trade_id}-{warning_kind.lower()}-{position.bars_held}"[:64],
            "card": {
                "header": {
                    "title": f"{headline}",
                    "subtitle": f"{emoji} {dir_label} · {sym_plain} · {cur:+.2f}R · {dur_str}",
                },
                "sections": [
                    {
                        "widgets": [
                            {
                                "columns": {
                                    "columnItems": [
                                        _gchat_col_item(
                                            [
                                                _gchat_metric_tile(
                                                    "LIVE MARK",
                                                    f"<b>{_gchat_esc(cur_px)}</b> ({_gchat_font(f'{cur:+.2f}R', gchat_cur_color, bold=True)})",
                                                    f"Entry {entry_px} · Dip {position.mae_r:+.2f}R",
                                                    "warning",
                                                )
                                            ]
                                        ),
                                        _gchat_col_item(
                                            [
                                                _gchat_metric_tile(
                                                    "ACTIVE SL",
                                                    f"<b>{_gchat_esc(stop_px)}</b> ({_gchat_esc(f'{stop_r:+.2f}R')})",
                                                    f"Buffer {remaining_to_stop_r:.2f}R · Peak {position.mfe_r:+.2f}R",
                                                    "shield",
                                                )
                                            ]
                                        ),
                                    ]
                                }
                            }
                        ]
                    },
                    {
                        "widgets": [
                            {
                                "decoratedText": {
                                    "startIcon": {"materialIcon": {"name": "timeline"}},
                                    "topLabel": "STAGE PROGRESSION",
                                    "text": _stage_trail_html(stage_idx),
                                    "bottomLabel": f"Position active · {dur_str} · ID: {position.trade_id}",
                                    "wrapText": True,
                                }
                            }
                        ]
                    },
                ],
            },
        }
    ]
    gchat_text = (
        f"{headline} · {sym_plain} · {cur:+.2f}R · {health} · "
        f"Protective SL {stop_px} ({remaining_to_stop_r:.2f}R buffer)"
    )

    return CommentBundle(
        reddit_markdown=reddit_md,
        slack_text=slack_text,
        slack_blocks=slack_blocks,
        slack_color=warn_color,
        gchat_text=gchat_text,
        gchat_cards=gchat_cards,
    )


# ---------------------------------------------------------------------------
# Thread: final settlement card
# ---------------------------------------------------------------------------
def build_trade_closed_comment_bundle(
    trade: ClosedTrade,
    market_state: MarketStateSnapshot,
    symbol_cfg: SymbolProfile,
    management_cfg: ManagementSettings | None = None,
) -> CommentBundle:
    del management_cfg
    emoji, dir_label = _action_meta(trade.direction)
    tf_sec = market_state.timeframe_sec if market_state.timeframe_sec > 0 else symbol_cfg.primary_timeframe
    tf_min = max(1, tf_sec // 60)
    minutes = max(round(trade.duration_sec / 60), trade.bars_held * tf_min)
    dur_str = _duration(minutes)

    r = trade.r_multiple
    if r > 0.05:
        headline, color, verdict_tag_color = f"🏆 WIN · {r:+.2f}R", COLOR_WIN, "yellow"
    elif abs(r) <= 0.05:
        headline, color, verdict_tag_color = f"⚖️ SCRATCH · {r:+.2f}R", COLOR_SCRATCH, "gray"
    else:
        headline, color, verdict_tag_color = f"🛡️ LOSS CAPPED · {r:+.2f}R", COLOR_LOSS, "red"

    exit_label = _EXIT_LABEL.get(trade.exit_reason, "🏁 Closed")
    entry_px = format_price(trade.entry)
    exit_px = format_price(trade.exit)
    desc = normalize_symbol_description(trade.symbol, symbol_cfg.description)
    sym_md = _symbol_label(trade.symbol, symbol_cfg.description)
    sym_plain = _symbol_plain(trade.symbol, symbol_cfg.description)

    capture_pct = round(min(100.0, (r / trade.mfe) * 100)) if r > 0.05 and trade.mfe > 0.05 else None
    sub_parts = [exit_label]
    if capture_pct is not None:
        sub_parts.append(f"`{capture_pct}% peak capture`")
    sub_parts.append(f"`{dur_str}`")

    # ---- Reddit (Tight settlement card) ----
    reddit_lines = [
        f"### {headline} — {emoji} {dir_label} · {sym_md}",
        " · ".join(sub_parts),
        "",
        f"> **Result:** **`{r:+.2f}R`** · {exit_label}  ",
        f"> **Path:** `{entry_px}` ➜ **`{exit_px}`**  ",
        f"> **Range:** Peak `{trade.mfe:+.2f}R` · Dip `{trade.mae:+.2f}R` · `{dur_str}` ({trade.bars_held} bars)",
        "",
        f"**Stage:** {_stage_trail(4, reddit=True)}  ",
        f"^(Trade settled · ID: {trade.trade_id})",
    ]
    reddit_md = "\n".join(reddit_lines)

    # ---- Slack (Clean rich_text tags + quote block) ----
    title_section = [
        _rt_tag(headline, verdict_tag_color, bold=True),
        _rt_text(f"  {dir_label} · ", bold=True),
        _rt_text(f"{desc} " if desc.upper() != trade.symbol.upper() else ""),
        _rt_text(trade.symbol, code=True),
        _rt_text(" "),
        _rt_tag(exit_label, "gray"),
    ]

    capture_bit = f" · {capture_pct}% peak capture" if capture_pct is not None else ""
    quote_elems: list[dict[str, Any]] = [
        _rt_text("Result: ", bold=True),
        _rt_tag(f"{r:+.2f}R", verdict_tag_color, bold=True),
        _rt_text(f" · {exit_label}{capture_bit}"),
        _rt_text("\nPath: ", bold=True),
        _rt_text(entry_px, code=True),
        _rt_text(" ➜ "),
        _rt_text(exit_px, bold=True, code=True),
        _rt_text("\nRange: ", bold=True),
        _rt_text(f"Peak {trade.mfe:+.2f}R · Dip {trade.mae:+.2f}R", code=True),
        _rt_text(f" · {dur_str} ({trade.bars_held} bars)"),
    ]

    slack_blocks: list[dict[str, Any]] = [
        {
            "type": "rich_text",
            "elements": [
                {"type": "rich_text_section", "elements": title_section},
                {"type": "rich_text_quote", "elements": quote_elems},
            ],
        },
        {
            "type": "context",
            "elements": [
                {"type": "mrkdwn", "text": f"{_stage_trail(4, reddit=False)} · Settled · ID: `{trade.trade_id}`"}
            ],
        },
    ]

    slack_text = f"{headline} · {sym_plain} · {exit_label}"

    gchat_verdict_color = _GCHAT_WIN if r > 0.05 else (_GCHAT_SCRATCH if abs(r) <= 0.05 else _GCHAT_LOSS)
    gchat_sub_parts = [exit_label]
    if capture_pct is not None:
        gchat_sub_parts.append(f"{capture_pct}% peak capture")
    gchat_sub_parts.append(dur_str)
    gchat_verdict_icon = "emoji_events" if r > 0.05 else ("balance" if abs(r) <= 0.05 else "shield")
    gchat_cards: list[dict[str, Any]] = [
        {
            "cardId": f"close-{trade.trade_id}"[:64],
            "card": {
                "header": {
                    "title": f"{headline}",
                    "subtitle": f"{emoji} {dir_label} · {sym_plain} · {' · '.join(gchat_sub_parts)}",
                },
                "sections": [
                    {
                        "widgets": [
                            {
                                "columns": {
                                    "columnItems": [
                                        _gchat_col_item(
                                            [
                                                _gchat_metric_tile(
                                                    "RESULT",
                                                    _gchat_font(f"{r:+.2f}R", gchat_verdict_color, bold=True),
                                                    exit_label,
                                                    gchat_verdict_icon,
                                                )
                                            ]
                                        ),
                                        _gchat_col_item(
                                            [
                                                _gchat_metric_tile(
                                                    "EXIT PATH",
                                                    f"<b>{_gchat_esc(entry_px)}</b> ➜ <b>{_gchat_esc(exit_px)}</b>",
                                                    f"Peak {trade.mfe:+.2f}R · Dip {trade.mae:+.2f}R",
                                                    "swap_horiz",
                                                )
                                            ]
                                        ),
                                    ]
                                }
                            }
                        ]
                    },
                    {
                        "widgets": [
                            {
                                "decoratedText": {
                                    "startIcon": {"materialIcon": {"name": "flag"}},
                                    "topLabel": f"DURATION: {dur_str} ({trade.bars_held} bars)",
                                    "text": _stage_trail_html(4),
                                    "bottomLabel": f"Trade settled · ID: {trade.trade_id}",
                                    "wrapText": True,
                                }
                            }
                        ]
                    },
                ],
            },
        }
    ]
    gchat_text = f"{headline} · {sym_plain} · {exit_label}"

    return CommentBundle(
        reddit_markdown=reddit_md,
        slack_text=slack_text,
        slack_blocks=slack_blocks,
        slack_color=color,
        gchat_text=gchat_text,
        gchat_cards=gchat_cards,
    )


_PENDING_REASON_LABEL: dict[str, str] = {
    "PASSIVE_RETEST_LIMIT_FILLED": "Retest limit filled · position active",
    "PASSIVE_RETEST_TTL_EXPIRED": "Unfilled within TTL · expired cleanly",
    "PASSIVE_RETEST_CANCELLED_SESSION_OR_NEWS": "Cancelled at session close or macro blackout",
    "PASSIVE_RETEST_CANCELLED_INSUFFICIENT_EQUITY": "Cancelled · below min unit size",
}


def build_pending_order_comment_bundle(
    position: Position,
    symbol_cfg: SymbolProfile,
    *,
    filled: bool,
    reason: str,
    fill_price: float | None = None,
) -> CommentBundle:
    """Thread update when a VICE-5 passive retest limit order fills or cancels/expires."""
    emoji, dir_label = _action_meta(position.direction)
    desc = normalize_symbol_description(position.symbol, symbol_cfg.description)
    sym_md = _symbol_label(position.symbol, symbol_cfg.description)
    sym_plain = _symbol_plain(position.symbol, symbol_cfg.description)
    px = format_price(fill_price if fill_price is not None else position.entry_price)
    sl_px = format_price(position.current_stop)
    human_reason = _PENDING_REASON_LABEL.get(reason.strip(), reason.strip() or ("Retest filled" if filled else "Cancelled"))

    if filled:
        icon, title_txt, tag_color, color, gchat_col = (
            "✅",
            "PASSIVE RETEST FILLED",
            "green",
            COLOR_LONG,
            _GCHAT_LONG,
        )
        detail = f"**Entry:** `{px}` · **Protective SL:** `{sl_px}` · {human_reason}"
        detail_plain = f"Filled at {px} · Protective SL {sl_px} active"
        stage_idx = 0
    else:
        icon, title_txt, tag_color, color, gchat_col = (
            "🚫",
            "PASSIVE LIMIT CANCELLED",
            "gray",
            COLOR_SCRATCH,
            _GCHAT_SCRATCH,
        )
        detail = f"**Limit:** `{px}` · **Reason:** {human_reason}"
        detail_plain = f"Pending limit {px} cancelled · {human_reason}"
        stage_idx = 4

    reddit_md = "\n".join(
        [
            f"### {icon} {title_txt} — {emoji} {dir_label} · {sym_md}",
            f"{human_reason}",
            "",
            f"> {detail}",
            "",
            f"**Stage:** {_stage_trail(stage_idx, reddit=True)}  ",
            f"^(VICE-5 passive retest lifecycle · ID: {position.trade_id})",
        ]
    )

    quote_elems: list[dict[str, Any]] = (
        [
            _rt_text("Filled: ", bold=True),
            _rt_text(px, bold=True, code=True),
            _rt_text(" · Protective SL: ", bold=True),
            _rt_text(sl_px, bold=True, code=True),
            _rt_text(f"\nStatus: {human_reason}"),
        ]
        if filled
        else [
            _rt_text("Cancelled Limit: ", bold=True),
            _rt_text(px, code=True),
            _rt_text(f"\nReason: {human_reason}"),
        ]
    )

    slack_blocks: list[dict[str, Any]] = [
        {
            "type": "rich_text",
            "elements": [
                {
                    "type": "rich_text_section",
                    "elements": [
                        _rt_tag(f"{icon} {title_txt}", tag_color, bold=True),
                        _rt_text(f"  {dir_label} · ", bold=True),
                        _rt_text(f"{desc} " if desc.upper() != position.symbol.upper() else ""),
                        _rt_text(position.symbol, code=True),
                    ],
                },
                {
                    "type": "rich_text_quote",
                    "elements": quote_elems,
                },
            ],
        },
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"{_stage_trail(stage_idx, reddit=False)} · VICE-5 passive retest · ID: `{position.trade_id}`",
                }
            ],
        },
    ]
    slack_text = f"{icon} {title_txt} · {sym_plain} · {detail_plain}"
    gchat_left = _gchat_metric_tile(
        "LIMIT FILLED" if filled else "CANCELLED LIMIT",
        _gchat_font(px, gchat_col, bold=True),
        human_reason,
        "check_circle" if filled else "cancel",
    )
    gchat_right = (
        _gchat_metric_tile(
            "PROTECTIVE SL",
            _gchat_font(sl_px, _GCHAT_CRITICAL, bold=True),
            "-1.0R · Monotonic defense active",
            "shield",
        )
        if filled
        else _gchat_metric_tile(
            "ORDER STATUS",
            _gchat_font("CLOSED · NO FILL", _GCHAT_SCRATCH, bold=True),
            "Zero capital risked",
            "do_not_disturb_on",
        )
    )
    gchat_cards: list[dict[str, Any]] = [
        {
            "cardId": f"pending-{position.trade_id}-{'fill' if filled else 'cancel'}"[:64],
            "card": {
                "header": {
                    "title": f"{icon} {title_txt}",
                    "subtitle": f"{emoji} {dir_label} · {sym_plain}",
                },
                "sections": [
                    {
                        "widgets": [
                            {
                                "columns": {
                                    "columnItems": [
                                        _gchat_col_item([gchat_left]),
                                        _gchat_col_item([gchat_right]),
                                    ]
                                }
                            }
                        ]
                    },
                    {
                        "widgets": [
                            {
                                "decoratedText": {
                                    "startIcon": {"materialIcon": {"name": "timeline"}},
                                    "topLabel": "STAGE PROGRESSION",
                                    "text": _stage_trail_html(stage_idx),
                                    "bottomLabel": f"VICE-5 passive retest · ID: {position.trade_id}",
                                    "wrapText": True,
                                }
                            }
                        ]
                    },
                ],
            },
        }
    ]
    return CommentBundle(
        reddit_markdown=reddit_md,
        slack_text=slack_text,
        slack_blocks=slack_blocks,
        slack_color=color,
        gchat_text=slack_text,
        gchat_cards=gchat_cards,
    )

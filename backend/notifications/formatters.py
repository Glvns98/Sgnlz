"""Platform-specific native "Obsidian Desk" renderers for Discord, Slack, Google Chat, and Reddit.

All renderers consume the semantic `NotificationSpec` produced by `design_system.build_notification_spec`
so identity, numerical precision, and trade lifecycle stay 100% consistent across every platform.
"""

from __future__ import annotations

import html
from datetime import UTC, datetime
from typing import Any

from backend.core.models import NotificationEvent
from backend.notifications.design_system import (
    HEX_BEAR,
    HEX_BULL,
    HEX_NEUTRAL,
    HEX_PROFIT,
    HEX_PROTECTED,
    NotificationSpec,
    build_notification_spec,
    build_stage_ribbon,
    sanitize_public_text,
)

__all__ = [
    "format_discord_payload",
    "format_discord_root_update_payload",
    "format_gchat_payload",
    "format_reddit_payload",
    "format_slack_payload",
    "sanitize_cards_v2",
    "sanitize_public_text",
]

_LADDER_EMOJI = {
    "target": "🎯",
    "entry": "📍",
    "limit": "↳ ",
    "current": "◆ ",
    "stop": "🛑",
}

_LADDER_ICON = {
    "target": "flag",
    "entry": "my_location",
    "limit": "subdirectory_arrow_right",
    "current": "trending_up",
    "stop": "shield",
}

_LADDER_HEX = {
    "target": HEX_BULL,
    "entry": HEX_NEUTRAL,
    "limit": HEX_PROTECTED,
    "current": HEX_PROFIT,
    "stop": HEX_BEAR,
}


def _render_ladder_monospace(spec: NotificationSpec) -> str:
    """Format high-to-low price ladder as aligned compact monospace lines for Discord."""
    if not spec.price_ladder:
        return ""
    w_px = max(len(lv.price_str) for lv in spec.price_ladder)
    lines: list[str] = []
    for lv in spec.price_ladder:
        icon = _LADDER_EMOJI.get(lv.role, "•")
        extra = f"  {lv.r_str}" if lv.r_str else ""
        if lv.delta_str:
            extra += f" ({lv.delta_str})"
        lines.append(f"{icon} {lv.label:<6}  {lv.price_str:>{w_px}}{extra}")
    return "\n".join(lines)


def _count_and_trim_widgets(widgets: list[dict[str, Any]], budget: int) -> tuple[list[dict[str, Any]], int]:
    """Recursively enforce Google Chat Cards v2 total widget cap (incl. nested columns)."""
    kept: list[dict[str, Any]] = []
    for w in widgets:
        if budget <= 0:
            break
        if not isinstance(w, dict):
            continue
        if "columns" in w and isinstance(w["columns"], dict):
            cols = w["columns"].get("columnItems", [])
            if isinstance(cols, list):
                budget -= 1
                if budget <= 0:
                    break
                new_cols: list[dict[str, Any]] = []
                for col in cols:
                    if not isinstance(col, dict):
                        continue
                    c_widgets = col.get("widgets", [])
                    trimmed_cw, budget = _count_and_trim_widgets(c_widgets, budget)
                    if trimmed_cw:
                        col_copy = dict(col)
                        col_copy["widgets"] = trimmed_cw
                        new_cols.append(col_copy)
                if new_cols:
                    w_copy = dict(w)
                    w_copy["columns"] = {**w["columns"], "columnItems": new_cols}
                    kept.append(w_copy)
                continue
        kept.append(w)
        budget -= 1
    return kept, budget


def sanitize_cards_v2(cards_v2: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Enforce Google Chat Cards v2 100-widget total budget recursively."""
    cleaned: list[dict[str, Any]] = []
    widget_budget = 100
    for idx, raw in enumerate(cards_v2):
        if not isinstance(raw, dict) or widget_budget <= 0:
            continue
        card_obj = raw.get("card")
        if not isinstance(card_obj, dict):
            continue
        card_id = str(raw.get("cardId") or f"card-{idx + 1}").strip()[:64]
        card_copy = dict(card_obj)
        raw_sections = card_obj.get("sections")
        if isinstance(raw_sections, list):
            new_sections: list[dict[str, Any]] = []
            for sec in raw_sections:
                if not isinstance(sec, dict) or widget_budget <= 0:
                    continue
                sec_copy = dict(sec)
                widgets = sec.get("widgets")
                if isinstance(widgets, list):
                    kept, widget_budget = _count_and_trim_widgets(widgets, widget_budget)
                    sec_copy["widgets"] = kept
                new_sections.append(sec_copy)
            card_copy["sections"] = new_sections
        cleaned.append({"cardId": card_id, "card": card_copy})
    return cleaned


def format_discord_payload(event: NotificationEvent) -> tuple[str, dict[str, Any]]:
    """Build an Obsidian Desk Discord Rich Embed payload (strictly within API limits)."""
    spec = build_notification_spec(event)
    desc_parts: list[str] = [f"*{sanitize_public_text(spec.subheadline)}*"]

    ladder = _render_ladder_monospace(spec)
    if ladder:
        desc_parts.append(f"```text\n{ladder}\n```")
    if spec.action_line:
        desc_parts.append(f"> **Action:** {sanitize_public_text(spec.action_line)}")
    if spec.transition_line:
        desc_parts.append(f"**Path:** `{sanitize_public_text(spec.transition_line)}`")
    if spec.gauge_line:
        desc_parts.append(f"`{spec.gauge_line}`")
    if spec.table_rows:
        tlines = [f"{r.label:<12}  {r.col_a:<10}  {r.col_b}".rstrip() for r in spec.table_rows]
        desc_parts.append("```text\n" + "\n".join(tlines) + "\n```")
    if spec.narrative:
        desc_parts.append(sanitize_public_text(spec.narrative))
    if spec.lifecycle_stage_index is not None:
        desc_parts.append(build_stage_ribbon(spec.lifecycle_stage_index, style="md"))

    fields = [
        {"name": m.label[:256], "value": f"`{sanitize_public_text(m.value)[:1000]}`", "inline": True}
        for m in spec.metrics[:6]
        if m.value
    ]
    footer_text = sanitize_public_text(" · ".join(spec.footer_bits) or "Pirate AMTS v6")
    direction = str(event.payload.get("direction") or "").strip()
    thread_title = f"{direction} {event.symbol} · {spec.trade_ref}".strip()[:100]

    embed = {
        "author": {"name": spec.kicker[:256]},
        "title": sanitize_public_text(spec.headline)[:256],
        "description": "\n".join(desc_parts)[:4096],
        "color": spec.color_int,
        "fields": fields,
        "footer": {"text": footer_text[:2048]},
        "timestamp": datetime.fromtimestamp(event.created_at, tz=UTC).isoformat(),
    }
    return thread_title, {"username": "Pirate AMTS v6", "embeds": [embed]}


def format_discord_root_update_payload(event: NotificationEvent) -> dict[str, Any]:
    """Compact updated embed for patching the root Discord channel message as a trade evolves."""
    spec = build_notification_spec(event)
    badge = spec.status_badge or event.event_type.value
    _, base_payload = format_discord_payload(event)
    embed = base_payload["embeds"][0]
    embed["title"] = sanitize_public_text(f"{spec.headline}  [{badge}]")[:256]
    return {"embeds": [embed]}


def format_slack_payload(event: NotificationEvent) -> tuple[str, list[dict[str, Any]], str]:
    """Build valid modern Slack Block Kit payload (native rich_text_quote ladder + Devvit parser parity)."""
    spec = build_notification_spec(event)
    fallback = sanitize_public_text(spec.summary_fallback)[:3000]

    ctx_bits = [f"*{spec.kicker}*"]
    if spec.symbol:
        ctx_bits.append(f"🏷️ {spec.symbol}")
    ctx_bits.append(sanitize_public_text(spec.subheadline))

    blocks: list[dict[str, Any]] = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": sanitize_public_text(spec.headline)[:150], "emoji": True},
        },
        {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": "  ·  ".join(ctx_bits)[:2000]}],
        },
    ]

    if spec.price_ladder:
        quote_elems: list[dict[str, Any]] = []
        for idx, lv in enumerate(spec.price_ladder):
            icon = _LADDER_EMOJI.get(lv.role, "•").strip()
            quote_elems.append({"type": "text", "text": f"{icon} {lv.label}  ", "style": {"bold": True}})
            quote_elems.append({"type": "text", "text": lv.price_str, "style": {"code": True}})
            tail_parts: list[str] = []
            if lv.r_str:
                tail_parts.append(lv.r_str)
            if lv.delta_str:
                tail_parts.append(f"({lv.delta_str})")
            suffix = ("  " + " ".join(tail_parts)) if tail_parts else ""
            if idx < len(spec.price_ladder) - 1:
                suffix += "\n"
            if suffix:
                quote_elems.append({"type": "text", "text": suffix})
        blocks.append(
            {
                "type": "rich_text",
                "elements": [{"type": "rich_text_quote", "elements": quote_elems}],
            }
        )

    if spec.action_line:
        blocks.append(
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"*▸ Action:* {sanitize_public_text(spec.action_line)}"[:3000],
                },
            }
        )

    if spec.transition_line or spec.gauge_line:
        mid_lines = []
        if spec.transition_line:
            mid_lines.append(f"*Path:* `{sanitize_public_text(spec.transition_line)}`")
        if spec.gauge_line:
            mid_lines.append(f"`{spec.gauge_line}`")
        blocks.append(
            {"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(mid_lines)[:3000]}}
        )

    if spec.table_rows:
        tlines = [f"{r.label}: {r.col_a}" + (f" · {r.col_b}" if r.col_b else "") for r in spec.table_rows]
        blocks.append(
            {
                "type": "rich_text",
                "elements": [
                    {
                        "type": "rich_text_quote",
                        "elements": [{"type": "text", "text": "\n".join(tlines)}],
                    }
                ],
            }
        )

    if spec.metrics:
        blocks.append({"type": "divider"})
        fields = [
            {
                "type": "mrkdwn",
                "text": (
                    f"*{m.label}*\n`{sanitize_public_text(m.value)}`"
                    if not m.emphasis
                    else f"*{m.label}*\n*`{sanitize_public_text(m.value)}`*"
                )[:2000],
            }
            for m in spec.metrics[:6]
            if m.value
        ]
        if fields:
            blocks.append({"type": "section", "fields": fields})

    if spec.narrative:
        blocks.append(
            {"type": "section", "text": {"type": "mrkdwn", "text": f"_{sanitize_public_text(spec.narrative)}_"[:3000]}}
        )

    utc_fb = datetime.fromtimestamp(spec.created_epoch, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")
    date_token = f"<!date^{spec.created_epoch}^{{date_short_pretty}} {{time}} UTC|{utc_fb}>"
    footer_elems: list[str] = [date_token]
    if spec.lifecycle_stage_index is not None:
        footer_elems.append(build_stage_ribbon(spec.lifecycle_stage_index, style="slack"))
    elif spec.footer_bits:
        footer_elems.extend(sanitize_public_text(b) for b in spec.footer_bits[:3])
    blocks.append(
        {"type": "context", "elements": [{"type": "mrkdwn", "text": "  ·  ".join(footer_elems)[:2000]}]}
    )
    return fallback, blocks[:50], spec.color_hex


def format_gchat_payload(event: NotificationEvent) -> tuple[str, list[dict[str, Any]]]:
    """Build Obsidian Desk Google Chat Cards v2 (no duplicate header, native materialIcon ladder)."""
    spec = build_notification_spec(event)
    fallback = sanitize_public_text(spec.summary_fallback)[:4096]
    hex_c = spec.color_hex

    primary_widgets: list[dict[str, Any]] = [
        {
            "textParagraph": {
                "text": f'<font color="{HEX_NEUTRAL}">{html.escape(sanitize_public_text(spec.subheadline))}</font>'
            }
        }
    ]

    if spec.price_ladder:
        for lv in spec.price_ladder:
            lv_hex = _LADDER_HEX.get(lv.role, hex_c)
            meta_bits = [b for b in (lv.r_str, lv.delta_str) if b]
            row_widget: dict[str, Any] = {
                "decoratedText": {
                    "topLabel": lv.label,
                    "text": f'<font color="{lv_hex}"><b>{html.escape(lv.price_str)}</b></font>',
                    "wrapText": False,
                    "startIcon": {"materialIcon": {"name": _LADDER_ICON.get(lv.role, "label"), "fill": True}},
                }
            }
            if meta_bits:
                row_widget["decoratedText"]["bottomLabel"] = html.escape(" · ".join(meta_bits))
            primary_widgets.append(row_widget)

    if spec.action_line:
        primary_widgets.append(
            {
                "decoratedText": {
                    "topLabel": "MT5 ACTION",
                    "text": f'<font color="{hex_c}"><b>{html.escape(sanitize_public_text(spec.action_line))}</b></font>',
                    "wrapText": True,
                    "startIcon": {"materialIcon": {"name": "bolt", "fill": True}},
                }
            }
        )

    if spec.transition_line:
        primary_widgets.append(
            {
                "textParagraph": {
                    "text": f'<b>Path:</b> <font color="{hex_c}"><b>{html.escape(sanitize_public_text(spec.transition_line))}</b></font>'
                }
            }
        )
    if spec.gauge_line:
        primary_widgets.append(
            {"textParagraph": {"text": f'<font color="{hex_c}">{html.escape(spec.gauge_line)}</font>'}}
        )
    if spec.table_rows:
        t_html = "<br>".join(
            f"<b>{html.escape(r.label)}:</b> {html.escape(r.col_a)}"
            + (f" <i>({html.escape(r.col_b)})</i>" if r.col_b else "")
            for r in spec.table_rows
        )
        primary_widgets.append({"textParagraph": {"text": t_html[:3500]}})

    sections: list[dict[str, Any]] = [{"widgets": primary_widgets}]

    if spec.metrics:
        left_widgets: list[dict[str, Any]] = []
        right_widgets: list[dict[str, Any]] = []
        for idx, m in enumerate(spec.metrics[:6]):
            cell = {
                "decoratedText": {
                    "topLabel": html.escape(m.label),
                    "text": (
                        f'<font color="{hex_c}"><b>{html.escape(sanitize_public_text(m.value))}</b></font>'
                        if m.emphasis
                        else f"<b>{html.escape(sanitize_public_text(m.value))}</b>"
                    ),
                    "wrapText": True,
                }
            }
            if idx % 2 == 0:
                left_widgets.append(cell)
            else:
                right_widgets.append(cell)
        col_items = [{"horizontalSizeStyle": "FILL_AVAILABLE_SPACE", "widgets": left_widgets}]
        if right_widgets:
            col_items.append({"horizontalSizeStyle": "FILL_AVAILABLE_SPACE", "widgets": right_widgets})
        sections.append({"widgets": [{"divider": {}}, {"columns": {"columnItems": col_items}}]})

    footer_parts: list[str] = []
    if spec.narrative:
        footer_parts.append(html.escape(sanitize_public_text(spec.narrative)))
    if spec.lifecycle_stage_index is not None:
        footer_parts.append(html.escape(build_stage_ribbon(spec.lifecycle_stage_index, style="plain")))
    if spec.footer_bits:
        footer_parts.append(f"<i>{html.escape(sanitize_public_text(' · '.join(spec.footer_bits)))}</i>")
    if footer_parts:
        sections.append({"widgets": [{"textParagraph": {"text": "<br>".join(footer_parts)[:2000]}}]})

    cards = [
        {
            "cardId": f"amts-{event.event_id[:20]}",
            "card": {
                "header": {
                    "title": sanitize_public_text(spec.headline)[:120],
                    "subtitle": sanitize_public_text(spec.kicker)[:120],
                },
                "sections": sections,
            },
        }
    ]
    return fallback, sanitize_cards_v2(cards)


def format_reddit_payload(event: NotificationEvent) -> tuple[str, str]:
    """Build mobile-first editorial Obsidian Desk Reddit Markdown trade ticket & summary tables."""
    spec = build_notification_spec(event)
    title = sanitize_public_text(f"{spec.headline} | {spec.trade_ref}")[:295]
    lines: list[str] = [
        f"### {sanitize_public_text(spec.headline)}",
        f"*{spec.kicker}* · {sanitize_public_text(spec.subheadline)}",
        "",
    ]

    if spec.price_ladder:
        quote_lines = ["> **Trade Plan**"]
        for lv in spec.price_ladder:
            icon = _LADDER_EMOJI.get(lv.role, "•").strip()
            parts = [f"{icon} **{lv.label}** · `{lv.price_str}`"]
            if lv.r_str:
                parts.append(f"`{lv.r_str}`")
            if lv.delta_str:
                parts.append(f"({lv.delta_str})")
            quote_lines.append("> " + " · ".join(parts))
        lines.append("  \n".join(quote_lines))
        lines.append("")

    if spec.action_line:
        lines.append(f"> **Action:** {sanitize_public_text(spec.action_line)}")
    if spec.transition_line:
        lines.append(f"> **Path:** `{sanitize_public_text(spec.transition_line)}`")
    if spec.gauge_line:
        lines.append(f"> `{spec.gauge_line}`")
    if spec.action_line or spec.transition_line or spec.gauge_line:
        lines.append("")

    if spec.table_rows and len(spec.table_headers) >= 2:
        hdrs = list(spec.table_headers)
        lines.append("| " + " | ".join(hdrs) + " |")
        lines.append("| " + " | ".join("---" for _ in hdrs) + " |")
        for r in spec.table_rows:
            if len(hdrs) == 3:
                lines.append(f"| **{r.label}** | `{r.col_a}` | {r.col_b} |")
            else:
                lines.append(f"| **{r.label}** | `{r.col_a}` |")
        lines.append("")
    elif spec.metrics:
        meta_bits = [f"**{m.label}:** `{sanitize_public_text(m.value)}`" for m in spec.metrics[:6] if m.value]
        lines.append(" · ".join(meta_bits))
        lines.append("")

    if spec.narrative:
        lines.append(f"_{sanitize_public_text(spec.narrative)}_")
        lines.append("")

    if spec.lifecycle_stage_index is not None:
        lines.append(f"**Stage:** {build_stage_ribbon(spec.lifecycle_stage_index, style='md')}  ")
    if spec.footer_bits:
        lines.append(f"^({' · '.join(sanitize_public_text(b) for b in spec.footer_bits)})")

    return title, sanitize_public_text("\n".join(lines).strip())

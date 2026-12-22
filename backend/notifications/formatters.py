"""Ultra-compact "Micro-Ticket v3" native renderers for Discord, Slack, Google Chat, and Reddit.

Modelled after minimalist Reddit trading tickets: fits cleanly on one mobile screen
(< 200px tall, 3–5 tight lines, zero fluff, monospace digits, instant clarity).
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
    "target": "💎",
    "entry": "📌",
    "limit": "🧲",
    "current": "🧭",
    "stop": "🛑",
}

_SLACK_LADDER_EMOJI = {
    "target": "💎",
    "entry": "📌",
    "limit": "🧲",
    "current": "🧭",
    "stop": "🛑",
}

_LADDER_HEX = {
    "target": HEX_BULL,
    "entry": "#E2E8F0",
    "limit": HEX_PROTECTED,
    "current": HEX_PROFIT,
    "stop": HEX_BEAR,
}

_GCHAT_ENTRY_HEX = "#1E293B"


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
    """Ultra-compact Discord Embed: 3-column single row for signals, 2–3 tight lines for updates."""
    spec = build_notification_spec(event)
    desc_parts: list[str] = []
    fields: list[dict[str, Any]] = []

    if spec.price_ladder:
        desc_parts.append(f"*{sanitize_public_text(spec.subheadline)}*")
        # Ordered cleanly: ENTRY | STOP | TARGET (+ optional LIMIT) on one horizontal row
        by_role = {lv.role: lv for lv in spec.price_ladder}
        for role, title in (("entry", "📌 ENTRY"), ("stop", "🛑 STOP"), ("target", "💎 TARGET"), ("limit", "🧲 LIMIT")):
            lv = by_role.get(role)
            if lv is None:
                continue
            extra = f" `{lv.r_str}`" if lv.r_str else ""
            fields.append({"name": title, "value": f"**`{lv.price_str}`**{extra}", "inline": True})
        if spec.action_line:
            desc_parts.append(f"{spec.action_icon} {sanitize_public_text(spec.action_line)}")
    else:
        if spec.transition_line:
            desc_parts.append(f"**`{sanitize_public_text(spec.transition_line)}`**")
        if spec.action_line:
            desc_parts.append(f"{spec.action_icon} {sanitize_public_text(spec.action_line)}")
        if spec.table_rows:
            tlines = [f"{r.label:<12} {r.col_a:<9} {r.col_b}".rstrip() for r in spec.table_rows]
            desc_parts.append("```text\n" + "\n".join(tlines) + "\n```")
        if spec.metrics:
            for m in spec.metrics[:4]:
                fields.append({"name": m.label[:256], "value": f"`{sanitize_public_text(m.value)}`", "inline": True})
        if spec.lifecycle_stage_index is not None:
            desc_parts.append(build_stage_ribbon(spec.lifecycle_stage_index, style="md"))

    footer_bits = list(spec.footer_bits)
    if not spec.price_ladder and "[TEST]" in spec.subheadline:
        footer_bits.insert(0, "[TEST]")
    footer_text = sanitize_public_text(" · ".join(footer_bits) or "AMTS v6")
    direction = str(event.payload.get("direction") or "").strip()
    thread_title = f"{direction} {event.symbol} · {spec.trade_ref}".strip()[:100]

    embed: dict[str, Any] = {
        "title": sanitize_public_text(spec.headline)[:256],
        "description": "\n".join(desc_parts)[:4096],
        "color": spec.color_int,
        "footer": {"text": footer_text[:2048]},
        "timestamp": datetime.fromtimestamp(event.created_at, tz=UTC).isoformat(),
    }
    if fields:
        embed["fields"] = fields
    return thread_title, {"username": "Pirate AMTS v6", "embeds": [embed]}


def format_discord_root_update_payload(event: NotificationEvent) -> dict[str, Any]:
    """Compact updated embed for patching the root Discord channel message."""
    spec = build_notification_spec(event)
    badge = spec.status_badge or event.event_type.value
    _, base_payload = format_discord_payload(event)
    embed = base_payload["embeds"][0]
    embed["title"] = sanitize_public_text(f"{spec.headline}  [{badge}]")[:256]
    return {"embeds": [embed]}


def format_slack_payload(event: NotificationEvent) -> tuple[str, list[dict[str, Any]], str]:
    """Ultra-compact 3-block Slack Block Kit layout with full Devvit my-reddit-app parser parity."""
    spec = build_notification_spec(event)
    fallback = sanitize_public_text(spec.summary_fallback)[:3000]
    hl = spec.slack_headline or spec.headline

    blocks: list[dict[str, Any]] = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": sanitize_public_text(hl)[:150], "emoji": True},
        },
    ]

    if spec.price_ladder:
        quote_elems: list[dict[str, Any]] = []
        for idx, lv in enumerate(spec.price_ladder):
            icon = _SLACK_LADDER_EMOJI.get(lv.role, "•")
            slack_lbl = {"TP": "TARGET", "SL": "STOP"}.get(lv.label, lv.label)
            quote_elems.append({"type": "text", "text": f"{icon} {slack_lbl}  ", "style": {"bold": True}})
            quote_elems.append({"type": "text", "text": lv.price_str, "style": {"code": True}})
            tail = f"  {lv.r_str}" if lv.r_str else ""
            if lv.delta_str:
                tail += f" ({lv.delta_str})"
            if idx < len(spec.price_ladder) - 1:
                tail += "\n"
            if tail:
                quote_elems.append({"type": "text", "text": tail})
        blocks.append(
            {
                "type": "rich_text",
                "elements": [{"type": "rich_text_quote", "elements": quote_elems}],
            }
        )
    else:
        body_lines: list[str] = []
        if spec.transition_line:
            body_lines.append(f"*`{sanitize_public_text(spec.transition_line)}`*")
        if spec.action_line:
            body_lines.append(f"{spec.action_icon} {sanitize_public_text(spec.action_line)}")
        if spec.table_rows:
            body_lines.extend(f"*{r.label}:* `{r.col_a}` {r.col_b}".strip() for r in spec.table_rows)
        if spec.metrics:
            body_lines.append("  ·  ".join(f"*{m.label}:* `{sanitize_public_text(m.value)}`" for m in spec.metrics[:4]))
        if body_lines:
            blocks.append(
                {"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(body_lines)[:3000]}}
            )

    utc_fb = datetime.fromtimestamp(spec.created_epoch, tz=UTC).strftime("%H:%M UTC")
    date_token = f"<!date^{spec.created_epoch}^{{time}} UTC|{utc_fb}>"
    ctx_parts: list[str] = []
    if spec.price_ladder and spec.action_line:
        ctx_parts.append(f"{spec.action_icon} {sanitize_public_text(spec.action_line)}")
    if spec.symbol:
        ctx_parts.append(f"🏷️ {spec.symbol}")
    if spec.subheadline and "[TEST]" in spec.subheadline:
        ctx_parts.append("[TEST]")
    if spec.lifecycle_stage_index is not None:
        ctx_parts.append(build_stage_ribbon(spec.lifecycle_stage_index, style="slack"))
    ctx_parts.append(date_token)
    blocks.append(
        {"type": "context", "elements": [{"type": "mrkdwn", "text": "  ·  ".join(ctx_parts)[:2000]}]}
    )
    return fallback, blocks[:50], spec.color_hex


def format_gchat_payload(event: NotificationEvent) -> tuple[str, list[dict[str, Any]]]:
    """Ultra-compact single-section Google Chat Cards v2 (~175px tall, fits 1 mobile viewport)."""
    spec = build_notification_spec(event)
    fallback = sanitize_public_text(spec.summary_fallback)[:4096]
    hex_c = spec.color_hex
    widgets: list[dict[str, Any]] = []

    if spec.price_ladder:
        row_html: list[str] = []
        for lv in spec.price_ladder:
            icon = _LADDER_EMOJI.get(lv.role, "•")
            lv_hex = _GCHAT_ENTRY_HEX if lv.role == "entry" else _LADDER_HEX.get(lv.role, hex_c)
            extra_bits = [b for b in (lv.r_str, f"({lv.delta_str})" if lv.delta_str else "") if b]
            extra = f' &nbsp;<font color="{HEX_NEUTRAL}">{" ".join(extra_bits)}</font>' if extra_bits else ""
            row_html.append(
                f'{icon} <b>{lv.label}</b> &nbsp; <font color="{lv_hex}"><b>{html.escape(lv.price_str)}</b></font>{extra}'
            )
        widgets.append({"textParagraph": {"text": "<br>".join(row_html)}})
    elif spec.transition_line:
        widgets.append(
            {
                "textParagraph": {
                    "text": f'<font color="{hex_c}"><b>{html.escape(sanitize_public_text(spec.transition_line))}</b></font>'
                }
            }
        )
    elif spec.table_rows:
        t_html = "<br>".join(
            f"<b>{html.escape(r.label)}:</b> {html.escape(r.col_a)} <i>{html.escape(r.col_b)}</i>".strip()
            for r in spec.table_rows
        )
        widgets.append({"textParagraph": {"text": t_html[:3000]}})
    elif spec.metrics:
        m_html = " · ".join(
            f"<b>{html.escape(m.label)}:</b> {html.escape(sanitize_public_text(m.value))}"
            for m in spec.metrics[:4]
        )
        widgets.append({"textParagraph": {"text": m_html}})

    if spec.action_line:
        widgets.append(
            {"textParagraph": {"text": f"{spec.action_icon} <b>{html.escape(sanitize_public_text(spec.action_line))}</b>"}}
        )

    foot_bits: list[str] = []
    if spec.lifecycle_stage_index is not None:
        foot_bits.append(build_stage_ribbon(spec.lifecycle_stage_index, style="plain"))
    foot_bits.extend(spec.footer_bits[:3])
    widgets.append(
        {"textParagraph": {"text": f'<font color="{HEX_NEUTRAL}"><i>{html.escape(sanitize_public_text(" · ".join(foot_bits)))}</i></font>'}}
    )

    cards = [
        {
            "cardId": f"amts-{event.event_id[:20]}",
            "card": {
                "header": {
                    "title": sanitize_public_text(spec.headline)[:120],
                    "subtitle": sanitize_public_text(spec.subheadline)[:120],
                },
                "sections": [{"widgets": widgets}],
            },
        }
    ]
    return fallback, sanitize_cards_v2(cards)


def format_reddit_payload(event: NotificationEvent) -> tuple[str, str]:
    """Pure minimalist 5-line Reddit Markdown trade ticket."""
    spec = build_notification_spec(event)
    title = sanitize_public_text(f"{spec.headline} | {spec.trade_ref}")[:295]
    lines: list[str] = [f"### {sanitize_public_text(spec.headline)}  ", f"*{sanitize_public_text(spec.subheadline)}*", ""]

    if spec.price_ladder:
        q: list[str] = []
        for lv in spec.price_ladder:
            icon = _LADDER_EMOJI.get(lv.role, "•")
            parts = [f"{icon} **{lv.label}** · `{lv.price_str}`"]
            if lv.r_str:
                parts.append(f"`{lv.r_str}`")
            if lv.delta_str:
                parts.append(f"({lv.delta_str})")
            q.append("> " + " · ".join(parts))
        lines.append("  \n".join(q))
        lines.append("")
    elif spec.transition_line:
        lines.append(f"> **`{sanitize_public_text(spec.transition_line)}`**")
        lines.append("")
    elif spec.table_rows:
        for r in spec.table_rows:
            lines.append(f"> **{r.label}:** `{r.col_a}` {r.col_b}".strip())
        lines.append("")
    elif spec.metrics:
        lines.append(" · ".join(f"**{m.label}:** `{sanitize_public_text(m.value)}`" for m in spec.metrics[:4]))
        lines.append("")

    if spec.action_line:
        lines.append(f"{spec.action_icon} {sanitize_public_text(spec.action_line)}  ")
    if spec.lifecycle_stage_index is not None:
        lines.append(f"**Stage:** {build_stage_ribbon(spec.lifecycle_stage_index, style='md')}  ")
    if spec.footer_bits:
        lines.append(f"^({' · '.join(sanitize_public_text(b) for b in spec.footer_bits)})")

    return title, sanitize_public_text("\n".join(lines).strip())

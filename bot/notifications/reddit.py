"""Reddit Community Educational Publisher with strict sanitization & threaded comments."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import aiohttp

from bot.config.settings import NotificationSettings
from bot.core.enums import TradeDirection
from bot.core.models import ClosedTrade, ManagementEvent, MarketStateSnapshot, utc_now
from bot.notifications.formatter import format_price

logger = logging.getLogger(__name__)

_SECRET_PATTERNS = (
    re.compile(r"(?i)(token|secret|password|api_key|app_id|authorization)\s*[:=]\s*\S+"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]+\b"),
    re.compile(r"https?://[^\s]+/webhooks/[^\s]+", re.IGNORECASE),
    re.compile(r"https?://chat\.googleapis\.com/[^\s]+(?:key=|token=)[^\s]+", re.IGNORECASE),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\b(?:account\s*balance|balance)\s*[:=]\s*\$?[0-9,]+(?:\.[0-9]+)?", re.IGNORECASE),
    re.compile(r"\bguarantee[ds]?\s+profit", re.IGNORECASE),
)


def sanitize_public_text(text: str) -> str:
    """Redact any accidental secrets, balances, or irresponsible profit-guarantee phrases."""
    cleaned = text
    for pattern in _SECRET_PATTERNS:
        cleaned = pattern.sub("[REDACTED]", cleaned)
    return cleaned


@dataclass(frozen=True)
class RedditDeliveryResult:
    ok: bool
    post_id: str | None = None
    outbox_path: str | None = None
    error: str | None = None


class RedditPublisher:
    """Publishes sanitized educational posts & threaded lifecycle comments to Reddit + outbox."""

    def __init__(self, settings: NotificationSettings) -> None:
        self.settings = settings
        self.published_posts: list[dict[str, Any]] = []
        self._comment_seq: dict[str, int] = {}

    @staticmethod
    def build_trade_recap_post(trade: ClosedTrade, events: list[ManagementEvent] | None = None) -> tuple[str, str]:
        del events
        emoji = "🏆" if trade.r_multiple > 0.05 else ("⚖️" if abs(trade.r_multiple) <= 0.05 else "🛡️")
        action = "LONG" if trade.direction == TradeDirection.BUY else "SHORT"
        mins = max(1, round(trade.duration_sec / 60.0))
        entry_px = format_price(trade.entry)
        exit_px = format_price(trade.exit)
        title = f"{emoji} {action} · {trade.symbol} · {trade.r_multiple:+.2f}R ({trade.exit_reason.value})"
        body = "\n".join(
            [
                f"### {emoji} {action} — `{trade.symbol}`",
                f"**`{trade.r_multiple:+.2f}R` Settled** · `{mins}m` ({trade.bars_held} bars)",
                "",
                f"> **Result:** **`{trade.r_multiple:+.2f}R`** · `{trade.exit_reason.value}`  ",
                f"> **Path:** `{entry_px}` ➜ **`{exit_px}`**  ",
                f"> **Range:** Peak `{trade.mfe:+.2f}R` · Dip `{trade.mae:+.2f}R`",
            ]
        )
        return sanitize_public_text(title), sanitize_public_text(body)

    @staticmethod
    def build_market_pulse_post(
        market_states: dict[str, MarketStateSnapshot],
        symbols_cfg: dict[str, Any] | None = None,
    ) -> tuple[str, str]:
        bull_total = sum(1 for ms in market_states.values() if "BULLISH" in ms.momentum_state.value)
        bear_total = sum(1 for ms in market_states.values() if "BEARISH" in ms.momentum_state.value)
        title = f"📡 Market Pulse · {len(market_states)} Instruments · 🟢 {bull_total} / 🔴 {bear_total}"
        if len(market_states) <= 12:
            rows = []
            for sym, ms in sorted(market_states.items()):
                bias = "🟢 Bullish" if "BULLISH" in ms.momentum_state.value else ("🔴 Bearish" if "BEARISH" in ms.momentum_state.value else "⚪ Neutral")
                rows.append(f"> `{sym}` · `{format_price(ms.close)}` · {bias}  ")
            list_body = "\n".join(rows) if rows else "> No active symbols."
        else:
            grouped: dict[str, list[MarketStateSnapshot]] = {}
            for sym, ms in market_states.items():
                grp = getattr(symbols_cfg.get(sym), "submarket", "other") if symbols_cfg and sym in symbols_cfg else "other"
                grouped.setdefault(grp, []).append(ms)
            rows = []
            for grp, items in sorted(grouped.items()):
                bull = sum(1 for s in items if "BULLISH" in s.momentum_state.value)
                bear = sum(1 for s in items if "BEARISH" in s.momentum_state.value)
                rows.append(f"> **{grp}** (`{len(items)}`) · 🟢 {bull} Bull · 🔴 {bear} Bear  ")
            list_body = "\n".join(rows) if rows else "> No active groups."

        body = "\n".join(
            [
                f"### 📡 Market Pulse · {len(market_states)} Instruments",
                f"🟢 **{bull_total} Bullish** · 🔴 **{bear_total} Bearish**",
                "",
                list_body.rstrip(),
            ]
        )
        return sanitize_public_text(title), sanitize_public_text(body)

    async def _oauth_token(self, session: aiohttp.ClientSession) -> str | None:
        if not (
            self.settings.reddit_subreddit
            and self.settings.reddit_client_id
            and self.settings.reddit_client_secret
            and self.settings.reddit_username
            and self.settings.reddit_password
        ):
            return None
        auth = aiohttp.BasicAuth(self.settings.reddit_client_id, self.settings.reddit_client_secret)
        headers = {"User-Agent": "deriv-squeeze-tme/0.1"}
        async with session.post(
            "https://www.reddit.com/api/v1/access_token",
            auth=auth,
            headers=headers,
            data={
                "grant_type": "password",
                "username": self.settings.reddit_username,
                "password": self.settings.reddit_password,
            },
        ) as tok_resp:
            tok_data = await tok_resp.json()
            return tok_data.get("access_token")

    async def publish_post(
        self,
        title: str,
        body: str,
        *,
        trade_id: str | None = None,
        flair_text: str | None = None,
    ) -> RedditDeliveryResult:
        safe_title = sanitize_public_text(title)
        safe_body = sanitize_public_text(body)
        record = {
            "kind": "post",
            "trade_id": trade_id,
            "flair": flair_text,
            "title": safe_title,
            "body": safe_body,
            "timestamp": utc_now().isoformat(),
        }
        self.published_posts.append(record)

        outbox = Path(self.settings.reddit_outbox_dir)
        outbox.mkdir(parents=True, exist_ok=True)
        if trade_id:
            t_dir = outbox / trade_id
            t_dir.mkdir(parents=True, exist_ok=True)
            flair_hdr = f"**Flair:** `{flair_text}`\n\n" if flair_text else ""
            post_md = f"# {safe_title}\n\n{flair_hdr}{safe_body}\n"
            post_file = t_dir / "00_post.md"
            post_file.write_text(post_md, encoding="utf-8")
            (t_dir / "thread_preview.md").write_text(post_md, encoding="utf-8")
            out_path = str(post_file)
        else:
            fname = f"reddit_{len(self.published_posts):04d}.md"
            post_file = outbox / fname
            post_file.write_text(f"# {safe_title}\n\n{safe_body}\n", encoding="utf-8")
            out_path = str(post_file)

        if not self.settings.reddit_enabled:
            return RedditDeliveryResult(ok=False, outbox_path=out_path, error="reddit_disabled")

        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as session:
                access_token = await self._oauth_token(session)
                if not access_token:
                    logger.info("Reddit credentials incomplete; saved sanitized post preview to %s", out_path)
                    return RedditDeliveryResult(ok=False, outbox_path=out_path, error="missing_reddit_credentials")
                post_headers = {"Authorization": f"bearer {access_token}", "User-Agent": "deriv-squeeze-tme/0.1"}
                async with session.post(
                    "https://oauth.reddit.com/api/submit",
                    headers=post_headers,
                    data={
                        "api_type": "json",
                        "kind": "self",
                        "sr": self.settings.reddit_subreddit,
                        "title": safe_title,
                        "text": safe_body,
                    },
                ) as sub_resp:
                    resp_json = await sub_resp.json()
                    post_name = (((resp_json.get("json") or {}).get("data") or {}).get("name"))
                    ok = sub_resp.status < 300 and bool(post_name)
                    return RedditDeliveryResult(
                        ok=ok,
                        post_id=str(post_name) if post_name else None,
                        outbox_path=out_path,
                    )
        except Exception as exc:
            logger.warning("Reddit publish_post failed safely: %s", exc)
            return RedditDeliveryResult(ok=False, outbox_path=out_path, error=str(exc))

    async def publish_comment(
        self,
        post_id: str | None,
        body: str,
        *,
        trade_id: str | None = None,
        label: str = "update",
    ) -> RedditDeliveryResult:
        safe_body = sanitize_public_text(body)
        record = {
            "kind": "comment",
            "trade_id": trade_id,
            "post_id": post_id,
            "label": label,
            "body": safe_body,
            "timestamp": utc_now().isoformat(),
        }
        self.published_posts.append(record)

        outbox = Path(self.settings.reddit_outbox_dir)
        outbox.mkdir(parents=True, exist_ok=True)
        key = trade_id or "general"
        seq = self._comment_seq.get(key, 0) + 1
        self._comment_seq[key] = seq

        if trade_id:
            t_dir = outbox / trade_id
            t_dir.mkdir(parents=True, exist_ok=True)
            safe_label = re.sub(r"[^A-Za-z0-9_-]+", "_", label.lower()).strip("_") or "update"
            c_file = t_dir / f"{seq:02d}_comment_{safe_label}.md"
            c_file.write_text(f"{safe_body}\n", encoding="utf-8")
            preview = t_dir / "thread_preview.md"
            with preview.open("a", encoding="utf-8") as f:
                f.write(f"\n\n---\n\n<!-- Comment #{seq} ({safe_label}) -->\n\n{safe_body}\n")
            out_path = str(c_file)
        else:
            c_file = outbox / f"comment_{seq:04d}.md"
            c_file.write_text(f"{safe_body}\n", encoding="utf-8")
            out_path = str(c_file)

        if not self.settings.reddit_enabled or not post_id or not str(post_id).startswith("t3_"):
            return RedditDeliveryResult(ok=False, post_id=post_id, outbox_path=out_path, error="local_preview_only")

        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as session:
                access_token = await self._oauth_token(session)
                if not access_token:
                    return RedditDeliveryResult(ok=False, post_id=post_id, outbox_path=out_path, error="missing_reddit_credentials")
                post_headers = {"Authorization": f"bearer {access_token}", "User-Agent": "deriv-squeeze-tme/0.1"}
                async with session.post(
                    "https://oauth.reddit.com/api/comment",
                    headers=post_headers,
                    data={
                        "api_type": "json",
                        "thing_id": post_id,
                        "text": safe_body,
                    },
                ) as c_resp:
                    return RedditDeliveryResult(ok=c_resp.status < 300, post_id=post_id, outbox_path=out_path)
        except Exception as exc:
            logger.warning("Reddit publish_comment failed safely: %s", exc)
            return RedditDeliveryResult(ok=False, post_id=post_id, outbox_path=out_path, error=str(exc))

    async def publish(self, title: str, body: str) -> bool:
        res = await self.publish_post(title, body)
        return res.ok

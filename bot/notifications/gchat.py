"""Google Chat REST API v1 & Incoming Webhook notifier with Cards v2 and native threading."""

from __future__ import annotations

import asyncio
import base64
import html
import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import aiohttp

from bot.config.settings import NotificationSettings
from bot.core.models import MarketStateSnapshot, Position, RiskState
from bot.notifications.formatter import format_price

logger = logging.getLogger(__name__)

GOOGLE_CHAT_BOT_SCOPE = "https://www.googleapis.com/auth/chat.bot"
GOOGLE_OAUTH_TOKEN_URI = "https://oauth2.googleapis.com/token"
REPLY_OPTION_FALLBACK = "REPLY_MESSAGE_FALLBACK_TO_NEW_THREAD"
REPLY_OPTION_STRICT = "REPLY_MESSAGE_OR_FAIL"

_GCHAT_LONG = "#10B981"
_GCHAT_WATCH = "#F59E0B"
_GCHAT_CRITICAL = "#EF4444"


@dataclass(frozen=True)
class GoogleChatDeliveryResult:
    ok: bool
    space: str | None = None
    message_name: str | None = None
    thread_name: str | None = None
    thread_key: str | None = None
    via: str | None = None
    error: str | None = None


def _normalize_space_name(space: str | None) -> str | None:
    raw = (space or "").strip().strip("/")
    if not raw:
        return None
    if raw.startswith("spaces/"):
        return raw
    return f"spaces/{raw}"


def _append_query_param(url: str, key: str, value: str) -> str:
    parts = urlsplit(url)
    params = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != key]
    params.append((key, value))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params), parts.fragment))


def _sanitize_cards_v2(cards_v2: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
    if not cards_v2:
        return None
    cleaned: list[dict[str, Any]] = []
    widget_budget = 100
    for idx, raw in enumerate(cards_v2):
        if not isinstance(raw, dict) or widget_budget <= 0:
            continue
        card_obj = raw.get("card")
        if not isinstance(card_obj, dict):
            continue
        card_id = str(raw.get("cardId") or f"card-{idx + 1}").strip()[:64]
        if not card_id:
            card_id = f"card-{idx + 1}"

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
                    kept = widgets[:widget_budget]
                    widget_budget -= len(kept)
                    sec_copy["widgets"] = kept
                new_sections.append(sec_copy)
            card_copy["sections"] = new_sections

        cleaned.append({"cardId": card_id, "card": card_copy})
    return cleaned or None


def _load_service_account_info(settings: NotificationSettings) -> dict[str, Any] | None:
    raw_json = (settings.gchat_service_account_json or "").strip()
    info: dict[str, Any] | None = None

    if raw_json:
        parsed: Any = None
        try:
            parsed = json.loads(raw_json)
        except json.JSONDecodeError:
            try:
                decoded = base64.b64decode(raw_json).decode("utf-8")
                parsed = json.loads(decoded)
            except Exception:
                parsed = None
        if isinstance(parsed, dict):
            info = dict(parsed)
    elif settings.gchat_service_account_file:
        path = Path(settings.gchat_service_account_file)
        if path.is_file():
            try:
                parsed = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    info = dict(parsed)
            except Exception:
                info = None

    if not info:
        return None
    if isinstance(info.get("private_key"), str):
        info["private_key"] = info["private_key"].replace("\\n", "\n")
    if not info.get("client_email") or not info.get("private_key"):
        return None
    return info


class GoogleChatNotifier:
    """Delivers rich Cards v2 notifications and threaded replies to Google Chat Spaces."""

    def __init__(self, settings: NotificationSettings) -> None:
        self.settings = settings
        self.sent_messages: list[dict[str, Any]] = []
        self._access_token: str | None = None
        self._token_expires_at: float = 0.0
        self._token_lock = asyncio.Lock()

    def _resolve_space(self, space: str | None, channel_key: str | None) -> str | None:
        if space and space.strip():
            return _normalize_space_name(space)
        spaces = self.settings.gchat_spaces or {}
        if channel_key and channel_key in spaces and spaces[channel_key]:
            return _normalize_space_name(spaces[channel_key])
        if self.settings.gchat_space:
            return _normalize_space_name(self.settings.gchat_space)
        return None

    def _resolve_webhook_url(self, space: str | None, channel_key: str | None) -> str | None:
        webhooks = self.settings.gchat_channel_webhooks or {}
        if channel_key and channel_key in webhooks and webhooks[channel_key]:
            return webhooks[channel_key]
        if space:
            raw_space = space.strip()
            norm_space = _normalize_space_name(space)
            if raw_space in webhooks and webhooks[raw_space]:
                return webhooks[raw_space]
            if norm_space and norm_space in webhooks and webhooks[norm_space]:
                return webhooks[norm_space]
        if self.settings.gchat_webhook_url:
            return self.settings.gchat_webhook_url
        return None

    async def _get_access_token(
        self,
        session: aiohttp.ClientSession,
        *,
        force_refresh: bool = False,
    ) -> tuple[str | None, str | None]:
        async with self._token_lock:
            if (
                not force_refresh
                and self._access_token
                and time.monotonic() < (self._token_expires_at - 300.0)
            ):
                return self._access_token, None

            info = _load_service_account_info(self.settings)
            if info is None:
                return None, "missing_gchat_service_account"

            try:
                from google.auth import crypt as google_crypt
                from google.auth import jwt as google_jwt
            except ImportError:
                return None, "missing_google_auth_package"

            token_uri = str(info.get("token_uri") or GOOGLE_OAUTH_TOKEN_URI).strip() or GOOGLE_OAUTH_TOKEN_URI
            client_email = str(info["client_email"]).strip()
            now_ts = int(time.time())
            claims = {
                "iss": client_email,
                "sub": client_email,
                "scope": GOOGLE_CHAT_BOT_SCOPE,
                "aud": token_uri,
                "iat": now_ts,
                "exp": now_ts + 3600,
            }
            try:
                signer = google_crypt.RSASigner.from_service_account_info(info)
                assertion_raw = google_jwt.encode(signer, claims)
                assertion = (
                    assertion_raw.decode("ascii")
                    if isinstance(assertion_raw, bytes)
                    else str(assertion_raw)
                )
            except Exception as exc:
                logger.warning("Google Chat service-account JWT signing failed: %s", type(exc).__name__)
                return None, f"jwt_sign_error:{type(exc).__name__}"

            try:
                async with session.post(
                    token_uri,
                    data={
                        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                        "assertion": assertion,
                    },
                ) as resp:
                    raw_text = await resp.text()
                    data: dict[str, Any] = {}
                    if raw_text:
                        try:
                            parsed = json.loads(raw_text)
                            if isinstance(parsed, dict):
                                data = parsed
                        except Exception:
                            data = {}
                    if 200 <= resp.status < 300 and data.get("access_token"):
                        tok = str(data["access_token"])
                        expires_in = float(data.get("expires_in", 3600))
                        self._access_token = tok
                        self._token_expires_at = time.monotonic() + max(expires_in, 60.0)
                        return tok, None
                    err_code = str(data.get("error") or f"oauth_http_{resp.status}")
                    logger.warning("Google OAuth2 token exchange failed: %s", err_code)
                    return None, err_code
            except Exception as exc:
                logger.warning("Google OAuth2 token request error: %s", type(exc).__name__)
                return None, f"oauth_request_error:{type(exc).__name__}"

    @staticmethod
    def _build_payload(
        text: str,
        *,
        cards_v2: list[dict[str, Any]] | None = None,
        thread_name: str | None = None,
        thread_key: str | None = None,
        use_thread_name: bool = True,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        trimmed = (text or "").strip()
        sanitized_cards = _sanitize_cards_v2(cards_v2)
        if sanitized_cards:
            payload["cardsV2"] = sanitized_cards
            if trimmed:
                payload["fallbackText"] = trimmed[:4096]
                if "<users/" in trimmed:
                    payload["text"] = trimmed[:4096]
        else:
            payload["text"] = trimmed[:4096] if trimmed else "Signal update"

        # Google Chat rejects requests that provide both thread.name and thread.threadKey.
        if use_thread_name and thread_name and thread_name.strip():
            payload["thread"] = {"name": thread_name.strip()}
        elif thread_key and thread_key.strip():
            payload["thread"] = {"threadKey": thread_key.strip()[:4000]}
        return payload

    @staticmethod
    async def _post_json_with_retry(
        session: aiohttp.ClientSession,
        url: str,
        payload: dict[str, Any],
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, Any] | None, str | None]:
        for attempt in range(3):
            async with session.post(url, headers=headers, json=payload) as resp:
                raw_text = await resp.text()
                data: dict[str, Any] | None = None
                if raw_text:
                    try:
                        parsed = json.loads(raw_text)
                        if isinstance(parsed, dict):
                            data = parsed
                    except Exception:
                        data = None

                if resp.status == 429 and attempt < 2:
                    retry_raw = resp.headers.get("Retry-After")
                    delay = 1.0
                    if retry_raw is not None:
                        try:
                            delay = float(retry_raw)
                        except (TypeError, ValueError):
                            delay = 1.0
                    await asyncio.sleep(min(max(delay, 0.3), 3.0))
                    continue

                if resp.status == 503 and attempt < 2:
                    await asyncio.sleep(0.5 * (attempt + 1))
                    continue

                if 200 <= resp.status < 300:
                    return resp.status, data, None

                err_obj = data.get("error") if isinstance(data, dict) else None
                if isinstance(err_obj, dict):
                    err_status = err_obj.get("status") or err_obj.get("code") or resp.status
                    err_msg = str(err_obj.get("message") or "").strip()[:120]
                    err_detail = f"http_{resp.status}:{err_status}" + (f":{err_msg}" if err_msg else "")
                else:
                    err_detail = f"http_{resp.status}"
                return resp.status, data, err_detail

        return 503, None, "http_503:retries_exhausted"

    async def _deliver_via_api(
        self,
        session: aiohttp.ClientSession,
        space: str,
        *,
        text: str,
        cards_v2: list[dict[str, Any]] | None,
        thread_name: str | None,
        thread_key: str | None,
        channel_key: str | None,
        reply_only: bool = False,
    ) -> GoogleChatDeliveryResult:
        token, tok_err = await self._get_access_token(session)
        if not token:
            return GoogleChatDeliveryResult(
                ok=False,
                space=space,
                thread_key=thread_key,
                via="api",
                error=tok_err or "missing_gchat_service_account",
            )

        base = self.settings.gchat_api_base_url.rstrip("/")
        url = f"{base}/{space}/messages"
        can_use_thread_name = bool(thread_name and thread_name.strip().startswith(f"{space}/threads/"))
        has_thread_key = bool(thread_key and thread_key.strip())
        if reply_only and not (can_use_thread_name or has_thread_key):
            return GoogleChatDeliveryResult(
                ok=False,
                space=space,
                thread_key=thread_key,
                via="api",
                error="missing_gchat_thread_target",
            )
        if can_use_thread_name or has_thread_key:
            reply_opt = REPLY_OPTION_STRICT if reply_only else REPLY_OPTION_FALLBACK
            url = _append_query_param(url, "messageReplyOption", reply_opt)

        payload = self._build_payload(
            text,
            cards_v2=cards_v2,
            thread_name=thread_name if can_use_thread_name else None,
            thread_key=thread_key,
            use_thread_name=can_use_thread_name,
        )

        status, data, err = await self._post_json_with_retry(
            session,
            url,
            payload,
            headers={"Authorization": f"Bearer {token}"},
        )
        if status == 401:
            self._access_token = None
            self._token_expires_at = 0.0
            refreshed_token, ref_err = await self._get_access_token(session, force_refresh=True)
            if refreshed_token:
                status, data, err = await self._post_json_with_retry(
                    session,
                    url,
                    payload,
                    headers={"Authorization": f"Bearer {refreshed_token}"},
                )
            elif ref_err:
                err = ref_err

        if err is None:
            msg_name = str(data.get("name")) if data and data.get("name") else None
            resp_thread = data.get("thread") if data and isinstance(data.get("thread"), dict) else None
            resp_thread_name = (
                str(resp_thread.get("name"))
                if resp_thread and resp_thread.get("name")
                else (thread_name if can_use_thread_name else None)
            )
            logger.info(
                "Google Chat API message posted (key=%s, space=%s, msg=%s, status=%s)",
                channel_key or "-",
                space,
                msg_name or "-",
                status,
            )
            return GoogleChatDeliveryResult(
                ok=True,
                space=space,
                message_name=msg_name,
                thread_name=resp_thread_name,
                thread_key=thread_key,
                via="api",
            )

        logger.warning(
            "Google Chat API delivery failed (key=%s, space=%s, err=%s)",
            channel_key or "-",
            space,
            err,
        )
        return GoogleChatDeliveryResult(
            ok=False,
            space=space,
            thread_key=thread_key,
            via="api",
            error=err,
        )

    async def _deliver_via_webhook(
        self,
        session: aiohttp.ClientSession,
        webhook_url: str,
        *,
        text: str,
        cards_v2: list[dict[str, Any]] | None,
        thread_key: str | None,
        target_space: str | None,
        channel_key: str | None,
        reply_only: bool = False,
    ) -> GoogleChatDeliveryResult:
        url = webhook_url
        has_thread_key = bool(thread_key and thread_key.strip())
        if reply_only and not has_thread_key:
            return GoogleChatDeliveryResult(
                ok=False,
                space=target_space,
                thread_key=thread_key,
                via="webhook",
                error="missing_gchat_thread_target",
            )
        if has_thread_key:
            reply_opt = REPLY_OPTION_STRICT if reply_only else REPLY_OPTION_FALLBACK
            url = _append_query_param(url, "messageReplyOption", reply_opt)
        payload = self._build_payload(
            text,
            cards_v2=cards_v2,
            thread_name=None,
            thread_key=thread_key,
            use_thread_name=False,
        )
        status, data, err = await self._post_json_with_retry(session, url, payload)
        if err is None:
            msg_name = str(data.get("name")) if data and data.get("name") else None
            resp_space_obj = data.get("space") if data and isinstance(data.get("space"), dict) else None
            resp_space = (
                str(resp_space_obj.get("name"))
                if resp_space_obj and resp_space_obj.get("name")
                else target_space
            )
            resp_thread = data.get("thread") if data and isinstance(data.get("thread"), dict) else None
            resp_thread_name = str(resp_thread.get("name")) if resp_thread and resp_thread.get("name") else None
            logger.info(
                "Google Chat webhook posted (key=%s, space=%s, msg=%s, status=%s)",
                channel_key or "-",
                resp_space or "-",
                msg_name or "-",
                status,
            )
            return GoogleChatDeliveryResult(
                ok=True,
                space=resp_space,
                message_name=msg_name,
                thread_name=resp_thread_name,
                thread_key=thread_key,
                via="webhook",
            )

        logger.warning(
            "Google Chat webhook delivery failed (key=%s, space=%s, err=%s)",
            channel_key or "-",
            target_space or "-",
            err,
        )
        return GoogleChatDeliveryResult(
            ok=False,
            space=target_space,
            thread_key=thread_key,
            via="webhook",
            error=err,
        )

    async def send(
        self,
        text: str,
        *,
        space: str | None = None,
        channel_key: str | None = None,
        thread_name: str | None = None,
        thread_key: str | None = None,
        cards_v2: list[dict[str, Any]] | None = None,
        reply_only: bool = False,
        meta: dict[str, Any] | None = None,
    ) -> GoogleChatDeliveryResult:
        target_space = self._resolve_space(space, channel_key)
        self.sent_messages.append(
            {
                "text": text,
                "space": target_space,
                "channel_key": channel_key,
                "thread_name": thread_name,
                "thread_key": thread_key,
                "cards_v2": cards_v2,
                "reply_only": reply_only,
                "meta": meta or {},
            }
        )
        if not self.settings.gchat_enabled:
            return GoogleChatDeliveryResult(
                ok=False,
                space=target_space,
                thread_key=thread_key,
                error="gchat_disabled",
            )
        if (
            reply_only
            and not (thread_name and thread_name.strip())
            and not (thread_key and thread_key.strip())
        ):
            return GoogleChatDeliveryResult(
                ok=False,
                space=target_space,
                thread_key=thread_key,
                error="missing_gchat_thread_target",
            )

        webhook_url = self._resolve_webhook_url(target_space, channel_key)
        has_sa = _load_service_account_info(self.settings) is not None
        mode = self.settings.gchat_delivery_mode
        if mode == "api_only":
            attempts = ["api"]
        elif mode == "webhook_only":
            attempts = ["webhook"]
        elif mode == "webhook_first":
            attempts = ["webhook", "api"]
        else:
            attempts = ["api", "webhook"]

        last_err = "missing_gchat_credentials"
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as session:
                for via in attempts:
                    if via == "api" and has_sa and target_space:
                        res = await self._deliver_via_api(
                            session,
                            target_space,
                            text=text,
                            cards_v2=cards_v2,
                            thread_name=thread_name,
                            thread_key=thread_key,
                            channel_key=channel_key,
                            reply_only=reply_only,
                        )
                        if res.ok:
                            return res
                        if reply_only and res.error and (
                            res.error.startswith("http_404") or "NOT_FOUND" in res.error
                        ):
                            return res
                        last_err = res.error or last_err
                    elif via == "webhook" and webhook_url:
                        res = await self._deliver_via_webhook(
                            session,
                            webhook_url,
                            text=text,
                            cards_v2=cards_v2,
                            thread_key=thread_key,
                            target_space=target_space,
                            channel_key=channel_key,
                            reply_only=reply_only,
                        )
                        if res.ok:
                            return res
                        last_err = res.error or last_err
        except Exception as exc:
            logger.warning("Google Chat delivery failed safely: %s", exc)
            return GoogleChatDeliveryResult(
                ok=False,
                space=target_space,
                thread_key=thread_key,
                error=str(exc),
            )

        return GoogleChatDeliveryResult(
            ok=False,
            space=target_space,
            thread_key=thread_key,
            error=last_err,
        )

    @staticmethod
    def format_risk_alert(risk_state: RiskState, max_dd_pct: float) -> tuple[str, list[dict[str, Any]]]:
        posture = "Entries Restricted" if not risk_state.entries_allowed else "Entries Active"
        color = _GCHAT_CRITICAL if not risk_state.entries_allowed else _GCHAT_WATCH
        text = f"⚠️ RISK GUARD · {risk_state.level.value} · {posture}"
        dd_str = html.escape(f"{risk_state.daily_drawdown_pct * 100:.1f}% / {max_dd_pct * 100:.1f}%", quote=False)
        para = "<br>".join(
            [
                f"<b>Daily DD:</b> {dd_str}",
                f'<b>Posture:</b> <font color="{color}"><b>{html.escape(posture, quote=False)}</b></font>',
                f"<b>Open Positions:</b> {risk_state.open_positions_count}",
            ]
        )
        cards = [
            {
                "cardId": f"risk-{risk_state.level.value.lower()}"[:64],
                "card": {
                    "header": {
                        "title": f"⚠️ Risk Guard · {risk_state.level.value}",
                        "subtitle": posture,
                    },
                    "sections": [{"widgets": [{"textParagraph": {"text": para}}]}],
                },
            }
        ]
        return text, cards

    @staticmethod
    def format_market_pulse(
        mode: str,
        market_states: dict[str, MarketStateSnapshot],
        open_positions: list[Position],
        risk_state: RiskState,
        symbols_cfg: dict[str, Any] | None = None,
    ) -> tuple[str, list[dict[str, Any]]]:
        text = (
            f"📡 MARKET PULSE · Mode {mode} · Risk {risk_state.level.value} · "
            f"Analyzed {len(market_states)} · Open {len(open_positions)}"
        )
        lines: list[str] = []
        if not market_states:
            lines.append("No symbols active.")
        elif len(market_states) <= 12:
            for sym, ms in sorted(market_states.items()):
                bias = (
                    f'<font color="{_GCHAT_LONG}"><b>🟢 Bull</b></font>'
                    if "BULLISH" in ms.momentum_state.value
                    else (
                        f'<font color="{_GCHAT_CRITICAL}"><b>🔴 Bear</b></font>'
                        if "BEARISH" in ms.momentum_state.value
                        else "⚪ Neutral"
                    )
                )
                lines.append(
                    f"• <b>{html.escape(sym, quote=False)}</b> {html.escape(format_price(ms.close), quote=False)} · {bias}"
                )
        else:
            grouped: dict[str, list[MarketStateSnapshot]] = {}
            for sym, ms in market_states.items():
                grp = (
                    getattr(symbols_cfg.get(sym), "submarket", "other")
                    if symbols_cfg and sym in symbols_cfg
                    else "other"
                )
                grouped.setdefault(grp, []).append(ms)
            for grp, items in sorted(grouped.items()):
                bull = sum(1 for s in items if "BULLISH" in s.momentum_state.value)
                bear = sum(1 for s in items if "BEARISH" in s.momentum_state.value)
                lines.append(
                    f"• <b>{html.escape(str(grp), quote=False)}</b> ({len(items)}): 🟢 {bull} Bull · 🔴 {bear} Bear"
                )
            if open_positions:
                open_str = " · ".join(
                    f"{html.escape(p.symbol, quote=False)} {html.escape(p.direction.value, quote=False)} ({p.unrealized_r():+.2f}R)"
                    for p in open_positions[:8]
                )
                lines.append("")
                lines.append(f"<b>Open:</b> {open_str}")

        cards = [
            {
                "cardId": "market-pulse",
                "card": {
                    "header": {
                        "title": f"📡 Market Pulse · {len(market_states)} Instruments",
                        "subtitle": f"Mode {mode} · Risk {risk_state.level.value} · Open {len(open_positions)}",
                    },
                    "sections": [{"widgets": [{"textParagraph": {"text": "<br>".join(lines)[:3800]}}]}],
                },
            }
        ]
        return text, cards

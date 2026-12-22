"""Google Chat REST API v1 & Webhook adapter with Cards v2 and JWT service-account auth."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import aiohttp

from backend.config.settings import NotificationSettings
from backend.core.models import NotificationEvent
from backend.notifications.base import DeliveryResult
from backend.notifications.formatters import format_gchat_payload

logger = logging.getLogger(__name__)

GOOGLE_CHAT_BOT_SCOPE = "https://www.googleapis.com/auth/chat.bot"
GOOGLE_OAUTH_TOKEN_URI = "https://oauth2.googleapis.com/token"


def _normalize_space(space: str | None) -> str | None:
    raw = (space or "").strip().strip("/")
    if not raw:
        return None
    return raw if raw.startswith("spaces/") else f"spaces/{raw}"


def _append_qp(url: str, key: str, value: str) -> str:
    parts = urlsplit(url)
    params = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != key]
    params.append((key, value))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params), parts.fragment))


def load_gchat_service_account(cfg: NotificationSettings) -> dict[str, Any] | None:
    info: dict[str, Any] | None = None
    raw_json = (cfg.gchat_service_account_json or "").strip()
    if raw_json:
        try:
            parsed = json.loads(raw_json)
            if isinstance(parsed, dict):
                info = dict(parsed)
        except json.JSONDecodeError:
            try:
                parsed = json.loads(base64.b64decode(raw_json).decode("utf-8"))
                if isinstance(parsed, dict):
                    info = dict(parsed)
            except Exception:
                info = None
    elif cfg.gchat_service_account_file:
        p = Path(cfg.gchat_service_account_file)
        if p.is_file():
            try:
                parsed = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    info = dict(parsed)
            except Exception:
                info = None
    if not info or not info.get("client_email") or not info.get("private_key"):
        return None
    info["private_key"] = str(info["private_key"]).replace("\\n", "\n")
    return info


class GoogleChatAdapter:
    name = "gchat"

    def __init__(self, settings: NotificationSettings) -> None:
        self.cfg = settings
        self._session: aiohttp.ClientSession | None = None
        self._token: str | None = None
        self._token_exp: float = 0.0
        self._token_lock = asyncio.Lock()

    def is_configured(self) -> bool:
        if not self.cfg.gchat_enabled:
            return False
        has_sa = load_gchat_service_account(self.cfg) is not None and bool(self.cfg.gchat_space or self.cfg.gchat_spaces)
        has_wh = bool(self.cfg.gchat_webhook_url or self.cfg.gchat_channel_webhooks)
        return has_sa or has_wh

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def _get_access_token(self, session: aiohttp.ClientSession, *, force: bool = False) -> tuple[str | None, str | None]:
        async with self._token_lock:
            if not force and self._token and time.monotonic() < (self._token_exp - 300.0):
                return self._token, None
            info = load_gchat_service_account(self.cfg)
            if not info:
                return None, "missing_gchat_service_account"
            try:
                from google.auth import crypt as google_crypt
                from google.auth import jwt as google_jwt
            except ImportError:
                return None, "missing_google_auth_package"
            token_uri = str(info.get("token_uri") or GOOGLE_OAUTH_TOKEN_URI)
            now_ts = int(time.time())
            claims = {
                "iss": info["client_email"],
                "sub": info["client_email"],
                "scope": GOOGLE_CHAT_BOT_SCOPE,
                "aud": token_uri,
                "iat": now_ts,
                "exp": now_ts + 3600,
            }
            signer = google_crypt.RSASigner.from_service_account_info(info)
            assertion_raw = google_jwt.encode(signer, claims)
            assertion = assertion_raw.decode("ascii") if isinstance(assertion_raw, bytes) else str(assertion_raw)
            async with session.post(
                token_uri,
                data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion},
            ) as resp:
                data = await resp.json()
                if 200 <= resp.status < 300 and isinstance(data, dict) and data.get("access_token"):
                    self._token = str(data["access_token"])
                    self._token_exp = time.monotonic() + float(data.get("expires_in", 3600))
                    return self._token, None
                return None, str(data.get("error", f"oauth_http_{resp.status}"))

    async def deliver(
        self,
        event: NotificationEvent,
        *,
        thread_context: dict[str, Any] | None = None,
    ) -> DeliveryResult:
        if not self.is_configured():
            return DeliveryResult(ok=False, provider=self.name, error="gchat_unconfigured")

        fallback, cards_v2 = format_gchat_payload(event)
        ctx = thread_context or {}
        space = _normalize_space(
            ctx.get("gchat_space")
            or self.cfg.gchat_spaces.get(event.channel_slug)
            or self.cfg.gchat_space
        )
        thread_name = ctx.get("gchat_thread_name")
        # Prefer signal_id so NEW_SIGNAL and all POSITION_* follow-ups share one Google Chat thread
        thread_key = f"sig-{event.signal_id}" if event.signal_id else (f"trade-{event.position_id}" if event.position_id else None)
        session = await self._get_session()

        payload: dict[str, Any] = {"fallbackText": fallback[:4096], "cardsV2": cards_v2}
        if thread_name and space and str(thread_name).startswith(f"{space}/threads/"):
            payload["thread"] = {"name": thread_name}
        elif thread_key:
            payload["thread"] = {"threadKey": thread_key}

        if space and load_gchat_service_account(self.cfg) is not None and self.cfg.gchat_delivery_mode != "webhook_only":
            token, tok_err = await self._get_access_token(session)
            if token:
                url = f"{self.cfg.gchat_api_base_url.rstrip('/')}/{space}/messages"
                if "thread" in payload:
                    url = _append_qp(url, "messageReplyOption", "REPLY_MESSAGE_FALLBACK_TO_NEW_THREAD")
                async with session.post(url, headers={"Authorization": f"Bearer {token}"}, json=payload) as resp:
                    if resp.status == 401:
                        self._token = None
                        token, _ = await self._get_access_token(session, force=True)
                        if token:
                            async with session.post(url, headers={"Authorization": f"Bearer {token}"}, json=payload) as resp2:
                                data2 = await resp2.json()
                                if 200 <= resp2.status < 300:
                                    return DeliveryResult(
                                        ok=True,
                                        provider=self.name,
                                        status_code=resp2.status,
                                        channel=space,
                                        message_id=str(data2.get("name", "")),
                                        thread_id=str((data2.get("thread") or {}).get("name") or ""),
                                    )
                    data = await resp.json()
                    if 200 <= resp.status < 300:
                        return DeliveryResult(
                            ok=True,
                            provider=self.name,
                            status_code=resp.status,
                            channel=space,
                            message_id=str(data.get("name", "")),
                            thread_id=str((data.get("thread") or {}).get("name") or ""),
                        )
                    ra = resp.headers.get("Retry-After")
                    return DeliveryResult(
                        ok=False,
                        provider=self.name,
                        status_code=resp.status,
                        retryable=(resp.status in (429, 503) or resp.status >= 500),
                        retry_after_sec=float(ra) if ra else None,
                        channel=space,
                        error=f"gchat_http_{resp.status}",
                    )
            elif not self.cfg.gchat_webhook_url:
                return DeliveryResult(ok=False, provider=self.name, retryable=True, error=tok_err)

        webhook_url = self.cfg.gchat_channel_webhooks.get(event.channel_slug) or self.cfg.gchat_webhook_url
        if webhook_url:
            if thread_key:
                webhook_url = _append_qp(webhook_url, "messageReplyOption", "REPLY_MESSAGE_FALLBACK_TO_NEW_THREAD")
                payload["thread"] = {"threadKey": thread_key}
            async with session.post(webhook_url, json=payload) as resp:
                if 200 <= resp.status < 300:
                    data = await resp.json()
                    return DeliveryResult(
                        ok=True,
                        provider=self.name,
                        status_code=resp.status,
                        channel=space or "webhook",
                        message_id=str(data.get("name", "")) if isinstance(data, dict) else None,
                        thread_id=str((data.get("thread") or {}).get("name") or "") if isinstance(data, dict) else None,
                    )
                return DeliveryResult(
                    ok=False,
                    provider=self.name,
                    status_code=resp.status,
                    retryable=(resp.status in (429, 503) or resp.status >= 500),
                    error=f"gchat_webhook_http_{resp.status}",
                )
        return DeliveryResult(ok=False, provider=self.name, error="missing_gchat_credentials")

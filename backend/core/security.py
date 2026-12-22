"""Bearer authentication, rate limiting, and error sanitization for the headless bridge."""

from __future__ import annotations

import logging
import secrets
import time
from collections import defaultdict

from aiohttp import web

from backend.config.settings import BridgeSettings
from backend.monitoring.logging_setup import redact_secrets

logger = logging.getLogger(__name__)


def extract_bearer_token(request: web.Request) -> str:
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


def is_authorized(request: web.Request, expected_token: str) -> bool:
    if not expected_token:
        return False
    provided = extract_bearer_token(request)
    if not provided:
        return False
    return secrets.compare_digest(provided, expected_token)


def require_bridge_auth(request: web.Request, cfg: BridgeSettings) -> web.Response | None:
    if not cfg.api_bridge_token:
        return web.json_response({"error": "Bridge authentication token is not configured"}, status=503)
    if not is_authorized(request, cfg.api_bridge_token):
        return web.json_response({"error": "Unauthorized"}, status=401)
    return None


def create_rate_limit_middleware(rate_limit_rpm: int = 180):
    buckets: dict[str, tuple[float, float]] = defaultdict(lambda: (float(rate_limit_rpm), time.monotonic()))
    refill_per_sec = max(1.0, rate_limit_rpm / 60.0)

    @web.middleware
    async def rate_limit_middleware(request: web.Request, handler):
        if request.path in ("/health", "/ready"):
            return await handler(request)
        ip = request.remote or "unknown"
        tokens, last = buckets[ip]
        now = time.monotonic()
        tokens = min(float(rate_limit_rpm), tokens + (now - last) * refill_per_sec)
        if tokens < 1.0:
            return web.json_response({"error": "Rate limit exceeded"}, status=429)
        buckets[ip] = (tokens - 1.0, now)
        return await handler(request)

    return rate_limit_middleware


@web.middleware
async def error_sanitization_middleware(request: web.Request, handler):
    try:
        return await handler(request)
    except web.HTTPException:
        raise
    except ValueError as exc:
        return web.json_response({"error": redact_secrets(str(exc))}, status=400)
    except KeyError as exc:
        return web.json_response({"error": redact_secrets(str(exc))}, status=404)
    except Exception as exc:
        logger.exception("Unhandled bridge error on %s %s: %s", request.method, request.path, exc)
        return web.json_response({"error": "Internal server error"}, status=500)

"""Double-locked Deriv New Options API Multiplier live execution client."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import aiohttp

from backend.config.settings import DerivSettings, ExecutionSettings
from backend.core.enums import ExecutionMode

logger = logging.getLogger(__name__)


class LiveExecutionDisabledError(RuntimeError):
    """Raised when attempting live execution without explicit double authorization."""


class DerivLiveExecutionClient:
    """
    OTP-authenticated Deriv Multiplier execution client.

    Safety Invariant:
    Live orders are blocked unless ALL of the following hold:
      1. `exec_cfg.mode == ExecutionMode.DERIV_MULTIPLIER_LIVE`
      2. `exec_cfg.live_execution_authorized is True`
      3. `deriv_cfg.api_token` (and `deriv_cfg.app_id` for PATs) are configured.
    """

    def __init__(self, deriv_cfg: DerivSettings, exec_cfg: ExecutionSettings) -> None:
        self.cfg = deriv_cfg
        self.exec_cfg = exec_cfg
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._pending_rpc: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._req_id: int = 900_000
        self.connected: bool = False
        self.account_id: str = deriv_cfg.account_id.strip()
        self.account_balance: float | None = None
        self._stop_flag: bool = False

    @property
    def is_authorized(self) -> bool:
        if self.exec_cfg.mode != ExecutionMode.DERIV_MULTIPLIER_LIVE:
            return False
        if not self.exec_cfg.live_execution_authorized:
            return False
        if not self.cfg.api_token.strip():
            return False
        if self.cfg.api_token.strip().startswith("pat_") and not self.cfg.app_id.strip():
            return False
        return True

    def stop(self) -> None:
        self._stop_flag = True

    def _rest_headers(self) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.cfg.api_token.strip()}",
            "User-Agent": "Pirate-AMTS-v6/6.0",
        }
        if self.cfg.app_id.strip():
            headers["Deriv-App-ID"] = self.cfg.app_id.strip()
        return headers

    async def _resolve_account_id(self, session: aiohttp.ClientSession) -> str:
        if self.account_id:
            return self.account_id
        url = f"{self.cfg.rest_base_url.rstrip('/')}/trading/v1/options/accounts"
        async with session.get(url, headers=self._rest_headers()) as resp:
            body = await resp.json()
            if resp.status != 200:
                raise RuntimeError(f"GET /options/accounts failed ({resp.status})")
            accounts = body.get("data", [])
            if isinstance(accounts, dict):
                accounts = [accounts]
            if not accounts:
                raise RuntimeError("No Options trading accounts found for token")
            chosen = next(
                (a for a in accounts if str(a.get("account_type", "")).lower() == self.cfg.account_type),
                accounts[0],
            )
            self.account_id = str(chosen["account_id"])
            if chosen.get("balance") is not None:
                self.account_balance = float(chosen["balance"])
            return self.account_id

    async def _request_otp_ws_url(self, session: aiohttp.ClientSession) -> str:
        acc_id = await self._resolve_account_id(session)
        url = f"{self.cfg.rest_base_url.rstrip('/')}/trading/v1/options/accounts/{acc_id}/otp"
        async with session.post(url, headers=self._rest_headers()) as resp:
            body = await resp.json()
            if resp.status != 200:
                raise RuntimeError(f"POST /otp failed ({resp.status})")
            ws_url = body.get("data", {}).get("url")
            if not ws_url:
                raise RuntimeError("OTP response missing WebSocket URL")
            return str(ws_url)

    async def send_rpc(self, payload: dict[str, Any], timeout: float = 15.0) -> dict[str, Any]:
        if not self._ws or self._ws.closed:
            raise RuntimeError("Deriv live trading WS not connected")
        self._req_id += 1
        req_id = self._req_id
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending_rpc[req_id] = fut
        try:
            await self._ws.send_json({**payload, "req_id": req_id})
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._pending_rpc.pop(req_id, None)

    async def run_forever(self) -> None:
        if not self.is_authorized:
            logger.info("[LIVE-EXEC] Live execution disabled (double-locked); worker idle.")
            return
        backoff = self.cfg.reconnect_base_sec
        while not self._stop_flag:
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20.0)) as rest_s:
                    auth_ws_url = await self._request_otp_ws_url(rest_s)
                async with aiohttp.ClientSession(
                    timeout=aiohttp.ClientTimeout(total=None, sock_connect=20.0)
                ) as ws_s:
                    async with ws_s.ws_connect(
                        auth_ws_url, headers={"User-Agent": "Pirate-AMTS-v6/6.0"}, heartbeat=25.0
                    ) as ws:
                        self._ws = ws
                        self.connected = True
                        backoff = self.cfg.reconnect_base_sec
                        logger.info("[LIVE-EXEC] Authenticated trading WS connected (%s)", self.account_id)
                        async for msg in ws:
                            if msg.type == aiohttp.WSMsgType.TEXT:
                                try:
                                    data = json.loads(msg.data)
                                except json.JSONDecodeError:
                                    continue
                                rid = data.get("req_id")
                                if rid and rid in self._pending_rpc and not self._pending_rpc[rid].done():
                                    self._pending_rpc[rid].set_result(data)
                            elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                                break
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.connected = False
                logger.warning("[LIVE-EXEC] Disconnected (%s); retrying in %.1fs", exc, backoff)
                await asyncio.sleep(min(backoff, self.cfg.reconnect_max_sec))
                backoff = min(backoff * 2.0, self.cfg.reconnect_max_sec)
            finally:
                self.connected = False
                self._ws = None
                for fut in list(self._pending_rpc.values()):
                    if not fut.done():
                        fut.set_exception(ConnectionError("Live trading WS disconnected"))
                self._pending_rpc.clear()

    async def open_multiplier_contract(
        self, symbol: str, direction: str, stake: float, multiplier: int
    ) -> str | None:
        if not self.is_authorized:
            raise LiveExecutionDisabledError("Live Deriv execution is not authorized.")
        if not self.connected:
            logger.error("[%s] Cannot open live order: authenticated WS not connected", symbol)
            return None
        contract_type = "MULTUP" if direction == "BUY" else "MULTDOWN"
        resp = await self.send_rpc(
            {
                "buy": 1,
                "price": stake,
                "parameters": {
                    "amount": stake,
                    "basis": "stake",
                    "contract_type": contract_type,
                    "currency": self.cfg.currency,
                    "multiplier": multiplier,
                    "underlying_symbol": symbol,
                },
            }
        )
        if "error" in resp:
            logger.error("[%s] Deriv live BUY error: %s", symbol, resp["error"].get("message"))
            return None
        cid = resp.get("buy", {}).get("contract_id")
        return str(cid) if cid is not None else None

    async def close_contract(self, contract_id: str) -> bool:
        if not self.is_authorized:
            raise LiveExecutionDisabledError("Live Deriv execution is not authorized.")
        if not self.connected:
            return False
        resp = await self.send_rpc({"sell": int(contract_id), "price": 0})
        return "error" not in resp

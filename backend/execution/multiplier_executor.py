"""Autonomous Deriv Multipliers (MULTUP / MULTDOWN) WebSocket execution engine.

Supports both:
  1. Deriv New Options API REST OTP flow (`GET /trading/v1/options/accounts` -> `POST /otp` -> WS)
  2. Direct trading WebSocket URL + `{"authorize": token}` (for mock-WS tests and legacy endpoints)

Full trading lifecycle:
  authorize/OTP -> balance -> proposal (limit_order SL/TP) -> buy ->
  proposal_open_contract subscription -> contract_update / sell -> forget
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import aiohttp

from backend.config.settings import DerivSettings, ExecutionSettings
from backend.core.enums import ContractLegType, ExecutionMode, TradingMode
from backend.market_data.multiplier_specs import MultiplierSpecStore

logger = logging.getLogger(__name__)

_MIN_SL_RANGE_RE = re.compile(r"(?:between|minimum|at\s+least|>=)\s*\$?\s*(\d+(?:\.\d+)?)", re.IGNORECASE)
_TERMINAL_CLOSED_CODES = {"contractalreadysold", "invalidcontract", "contractexpired"}
_TERMINAL_CLOSED_SUBSTRS = (
    "expired",
    "not found among your open positions",
    "already sold",
    "already closed",
    "not open",
    "resale of this contract is not offered",
)


def _is_terminal_closed_error(err_code: str, err_msg: str) -> bool:
    code_norm = (err_code or "").strip().lower()
    if code_norm in _TERMINAL_CLOSED_CODES:
        return True
    msg_norm = (err_msg or "").strip().lower()
    return any(tok in msg_norm for tok in _TERMINAL_CLOSED_SUBSTRS)


def _parse_min_sl_from_error(err_msg: str) -> float | None:
    if not err_msg:
        return None
    m = _MIN_SL_RANGE_RE.search(err_msg)
    if not m:
        return None
    try:
        val = float(m.group(1))
        return val if val > 0.0 else None
    except ValueError:
        return None


def validate_or_recalc_multiplier_limit_orders(
    *,
    stake_usd: float,
    multiplier: int,
    entry_price: float,
    sl_distance: float,
    tp_distance: float | None,
    commission_usd: float,
    sl_usd: float | None,
    tp_usd: float | None,
    min_rr_ratio: float = 1.0,
    min_tp_usd: float | None = None,
    max_tp_usd: float | None = None,
) -> tuple[bool, float | None, str]:
    """
    Pre-order sanity guard preventing commission-inverted multiplier TP orders (e.g. SL=$1.61 / TP=$0.10).

    Returns `(accepted, effective_tp_usd, reason)`.
    """
    if tp_distance is None or tp_distance <= 0.0 or sl_usd is None or sl_usd <= 0.0:
        return True, tp_usd, ""
    if stake_usd <= 0.0 or multiplier <= 0 or entry_price <= 0.0:
        return False, None, "Invalid stake, multiplier, or entry_price"

    raw_gross_tp = stake_usd * float(multiplier) * (tp_distance / entry_price)
    comm = max(0.0, float(commission_usd))
    raw_net_tp = raw_gross_tp - comm

    if raw_net_tp <= 0.0 or comm >= 0.50 * raw_gross_tp:
        return (
            False,
            None,
            f"Commission ${comm:.2f} consumes >=50% of gross TP ${raw_gross_tp:.2f} (net=${raw_net_tp:.2f})",
        )

    eff_min_rr = max(0.0, float(min_rr_ratio))
    if tp_usd is not None and eff_min_rr > 0.0 and tp_usd < sl_usd * eff_min_rr - 1e-9:
        lo_tp = min_tp_usd if (min_tp_usd is not None and min_tp_usd > 0) else 0.10
        hi_tp = max_tp_usd if (max_tp_usd is not None and max_tp_usd > 0) else (stake_usd * 100.0)
        recalc_tp = round(sl_usd * eff_min_rr, 2)
        if recalc_tp <= raw_gross_tp * 1.50 and lo_tp <= recalc_tp <= hi_tp:
            return True, recalc_tp, "recalculated_tp_for_min_rr"
        return (
            False,
            None,
            f"Inverted R:R TP=${tp_usd:.2f} < SL=${sl_usd:.2f} * {eff_min_rr:.2f}",
        )

    return True, tp_usd, ""

ContractUpdateCallback = Callable[[dict[str, Any]], Awaitable[None]]
ConnectedCallback = Callable[[], Awaitable[None]]


class LiveExecutionDisabledError(RuntimeError):
    """Raised when attempting broker execution without valid DEMO/LIVE authorization."""


def _safe_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def compute_multiplier_limit_orders(
    *,
    stake_usd: float,
    multiplier: int,
    entry_price: float,
    sl_distance: float,
    tp_distance: float | None = None,
    commission_usd: float = 0.0,
    min_sl_usd: float | None = None,
    max_sl_usd: float | None = None,
    min_tp_usd: float | None = None,
    max_tp_usd: float | None = None,
) -> tuple[float | None, float | None]:
    """
    Convert price-based ATR SL/TP distances into Deriv monetary `limit_order` amounts.

    Deriv Multiplier formulas (commission-aware):
      - SL (positive USD loss cap):   stake * multiplier * (sl_dist / entry) + commission
      - TP (positive USD net profit): stake * multiplier * (tp_dist / entry) - commission
    """
    if stake_usd <= 0 or multiplier <= 0 or entry_price <= 0:
        return None, None

    sl_usd: float | None = None
    if sl_distance > 0:
        raw_sl = stake_usd * float(multiplier) * (sl_distance / entry_price) + max(0.0, commission_usd)
        lo_sl = min_sl_usd if (min_sl_usd is not None and min_sl_usd > 0) else 0.01
        hi_sl = min(stake_usd, max_sl_usd) if (max_sl_usd is not None and max_sl_usd > 0) else stake_usd
        if hi_sl < lo_sl:
            sl_usd = round(stake_usd, 2)
        else:
            sl_usd = round(max(lo_sl, min(hi_sl, raw_sl)), 2)

    tp_usd: float | None = None
    if tp_distance is not None and tp_distance > 0:
        raw_tp = stake_usd * float(multiplier) * (tp_distance / entry_price) - max(0.0, commission_usd)
        lo_tp = min_tp_usd if (min_tp_usd is not None and min_tp_usd > 0) else 0.10
        hi_tp = max_tp_usd if (max_tp_usd is not None and max_tp_usd > 0) else (stake_usd * 100.0)
        tp_usd = round(max(lo_tp, min(hi_tp, raw_tp)), 2)

    return sl_usd, tp_usd


def compute_split_ticket_stakes(
    *,
    total_stake: float,
    partial_pct: float,
    partial_r: float,
    min_stake: float,
    max_stake: float,
    available_contract_slots: int,
) -> list[tuple[ContractLegType, float]]:
    """
    Compute split-ticket legs (Ticket A = PARTIAL_LEG, Ticket B = RUNNER_LEG).
    Falls back cleanly to a SINGLE contract if either leg violates [min_stake, max_stake]
    or fewer than 2 contract slots remain.
    """
    tot = round(float(total_stake), 2)
    lo = max(0.01, float(min_stake))
    hi = max(lo, float(max_stake))
    if tot < lo or tot > hi or available_contract_slots < 1:
        return []

    if partial_pct > 0.0 and partial_r > 0.0 and available_contract_slots >= 2:
        p_stake = round(tot * (partial_pct / 100.0), 2)
        r_stake = round(tot - p_stake, 2)
        if lo <= p_stake <= hi and lo <= r_stake <= hi:
            return [
                (ContractLegType.PARTIAL_LEG, p_stake),
                (ContractLegType.RUNNER_LEG, r_stake),
            ]
    return [(ContractLegType.SINGLE, tot)]


@dataclass(slots=True)
class ProposalQuote:
    proposal_id: str
    ask_price: float
    spot: float
    commission_usd: float = 0.0
    min_stake: float | None = None
    max_stake: float | None = None
    min_sl_usd: float | None = None
    max_sl_usd: float | None = None
    min_tp_usd: float | None = None
    max_tp_usd: float | None = None
    native_sl_usd: float | None = None
    native_tp_usd: float | None = None


@dataclass(slots=True)
class BuyReceipt:
    contract_id: str
    proposal_id: str
    symbol: str
    contract_type: str
    multiplier: int
    stake_usd: float
    buy_price: float
    entry_spot: float
    commission_usd: float = 0.0
    native_sl_usd: float | None = None
    native_tp_usd: float | None = None
    min_sl_usd: float | None = None
    max_sl_usd: float | None = None


@dataclass(slots=True)
class SellReceipt:
    contract_id: str
    sold_for: float
    profit_usd: float
    exit_spot: float | None = None
    already_closed: bool = False


class DerivMultiplierExecutor:
    """
    Async Deriv Multipliers execution client with safety guards:
      - `TRADING_MODE=PAPER`: execution disabled (signal & paper tracking only).
      - `TRADING_MODE=DEMO`: requires API token (+ app_id for PAT), enforces demo/virtual account.
      - `TRADING_MODE=LIVE`: requires `LIVE_EXECUTION_AUTHORIZED=true`, API token (+ app_id for PAT).
    """

    def __init__(
        self,
        deriv_cfg: DerivSettings,
        exec_cfg: ExecutionSettings,
        *,
        multiplier_specs: MultiplierSpecStore | None = None,
        on_contract_update: ContractUpdateCallback | None = None,
        on_connected: ConnectedCallback | None = None,
    ) -> None:
        self.cfg = deriv_cfg
        self.exec_cfg = exec_cfg
        self.multiplier_specs = multiplier_specs
        self.on_contract_update = on_contract_update
        self.on_connected = on_connected

        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._pending_rpc: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._req_id: int = 900_000
        self._sub_ids: dict[str, str] = {}
        self._poc_cache: dict[str, dict[str, Any]] = {}
        self._buy_price_cache: dict[str, float] = {}
        self._commission_rate_cache: dict[tuple[str, int], float] = {}
        self._closing_contracts: set[str] = set()
        self._closed_contracts: dict[str, SellReceipt] = {}
        self._contract_close_locks: dict[str, asyncio.Lock] = {}
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self.connected: bool = False
        self.account_id: str = deriv_cfg.account_id.strip()
        self.account_balance: float | None = None
        self.account_is_virtual: bool | None = None
        self._stop_flag: bool = False

    @property
    def trading_mode(self) -> TradingMode:
        if self.exec_cfg.trading_mode == TradingMode.LIVE or self.exec_cfg.mode == ExecutionMode.DERIV_MULTIPLIER_LIVE:
            return TradingMode.LIVE
        if self.exec_cfg.trading_mode == TradingMode.DEMO or self.exec_cfg.mode == ExecutionMode.DERIV_MULTIPLIER_DEMO:
            return TradingMode.DEMO
        return TradingMode.PAPER

    @property
    def is_execution_enabled(self) -> bool:
        mode = self.trading_mode
        if mode == TradingMode.PAPER:
            return False
        token = self.cfg.api_token.strip()
        if not token:
            return False
        if token.startswith("pat_") and not self.cfg.app_id.strip():
            return False
        if mode == TradingMode.DEMO:
            return self.cfg.account_type.strip().lower() == "demo"
        if mode == TradingMode.LIVE:
            return bool(self.exec_cfg.live_execution_authorized)
        return False

    @property
    def is_authorized(self) -> bool:
        """Backward-compatible alias for `is_execution_enabled`."""
        return self.is_execution_enabled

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

    def _target_account_type(self) -> str:
        return "demo" if self.trading_mode == TradingMode.DEMO else "real"

    async def _resolve_account_id(self, session: aiohttp.ClientSession) -> str:
        desired = self._target_account_type()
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
            chosen: dict[str, Any] | None = None
            if self.account_id:
                chosen = next((a for a in accounts if str(a.get("account_id")) == self.account_id), None)
                if chosen and str(chosen.get("account_type", "")).lower() != desired:
                    raise RuntimeError(
                        f"Configured account {self.account_id} does not match TRADING_MODE={self.trading_mode.value} (expected {desired})"
                    )
            if chosen is None:
                chosen = next(
                    (a for a in accounts if str(a.get("account_type", "")).lower() == desired),
                    None,
                )
            if chosen is None:
                raise RuntimeError(f"No '{desired}' Options account available for TRADING_MODE={self.trading_mode.value}")
            self.account_id = str(chosen["account_id"])
            self.account_is_virtual = desired == "demo"
            if chosen.get("balance") is not None:
                self.account_balance = _safe_float(chosen.get("balance"))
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
            raise RuntimeError("Deriv trading WS not connected")
        self._req_id += 1
        req_id = self._req_id
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending_rpc[req_id] = fut
        try:
            await self._ws.send_json({**payload, "req_id": req_id})
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._pending_rpc.pop(req_id, None)

    def _spawn_poc_callback(self, poc: dict[str, Any]) -> None:
        if not self.on_contract_update:
            return

        async def _run() -> None:
            try:
                assert self.on_contract_update is not None
                await self.on_contract_update(poc)
            except Exception as exc:
                logger.error(
                    "[MULT-EXEC] proposal_open_contract handler error (cid=%s): %s",
                    poc.get("contract_id"),
                    exc,
                )

        task = asyncio.create_task(_run())
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def _reader_loop(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        async for msg in ws:
            if msg.type == aiohttp.WSMsgType.TEXT:
                try:
                    data = json.loads(msg.data)
                except json.JSONDecodeError:
                    continue
                if not isinstance(data, dict):
                    continue
                rid = data.get("req_id")
                if rid and rid in self._pending_rpc and not self._pending_rpc[rid].done():
                    self._pending_rpc[rid].set_result(data)

                mtype = data.get("msg_type")
                if mtype == "balance" and isinstance(data.get("balance"), dict):
                    bal = _safe_float(data["balance"].get("balance"))
                    if bal is not None:
                        self.account_balance = bal
                elif mtype == "proposal_open_contract" and isinstance(data.get("proposal_open_contract"), dict):
                    poc = data["proposal_open_contract"]
                    cid = str(poc.get("contract_id") or "")
                    if cid:
                        self._poc_cache[cid] = poc
                        sub = data.get("subscription")
                        if isinstance(sub, dict) and sub.get("id"):
                            self._sub_ids[cid] = str(sub["id"])
                        if poc.get("is_sold") == 1 or str(poc.get("status", "")).lower() in ("won", "lost", "sold"):
                            self._sub_ids.pop(cid, None)
                            self._closed_contracts[cid] = self._receipt_from_poc(cid, poc, already_closed=True)
                        self._spawn_poc_callback(poc)
            elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                break

    async def _ping_loop(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        while not self._stop_flag and not ws.closed:
            await asyncio.sleep(self.cfg.ping_interval_sec)
            try:
                await ws.send_json({"ping": 1})
            except Exception:
                break

    async def _authorize_direct_ws(self) -> None:
        resp = await self.send_rpc({"authorize": self.cfg.api_token.strip()})
        if "error" in resp:
            raise RuntimeError(f"Deriv authorize failed: {resp['error'].get('message')}")
        auth = resp.get("authorize") or {}
        is_virt = auth.get("is_virtual")
        if is_virt is not None:
            self.account_is_virtual = bool(int(is_virt) == 1)
            if self.trading_mode == TradingMode.DEMO and not self.account_is_virtual:
                raise RuntimeError("Safety abort: TRADING_MODE=DEMO received a REAL (non-virtual) account!")
            if self.trading_mode == TradingMode.LIVE and self.account_is_virtual:
                raise RuntimeError("Safety abort: TRADING_MODE=LIVE received a DEMO (virtual) account!")
        if auth.get("loginid"):
            self.account_id = str(auth["loginid"])
        bal = _safe_float(auth.get("balance"))
        if bal is not None:
            self.account_balance = bal

    async def run_forever(self) -> None:
        if not self.is_execution_enabled:
            logger.info(
                "[MULT-EXEC] Trading mode=%s disabled or unauthorized; worker idle.",
                self.trading_mode.value,
            )
            return

        backoff = self.cfg.reconnect_base_sec
        while not self._stop_flag:
            try:
                direct_url = self.cfg.ws_trading_url.strip()
                if direct_url:
                    auth_ws_url = direct_url
                    needs_authorize = True
                else:
                    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20.0)) as rest_s:
                        auth_ws_url = await self._request_otp_ws_url(rest_s)
                    needs_authorize = False

                async with aiohttp.ClientSession(
                    timeout=aiohttp.ClientTimeout(total=None, sock_connect=20.0)
                ) as ws_s:
                    async with ws_s.ws_connect(
                        auth_ws_url, headers={"User-Agent": "Pirate-AMTS-v6/6.0"}, heartbeat=25.0
                    ) as ws:
                        self._ws = ws
                        self.connected = True
                        self._sub_ids.clear()
                        backoff = self.cfg.reconnect_base_sec

                        reader_task = asyncio.create_task(self._reader_loop(ws))
                        ping_task = asyncio.create_task(self._ping_loop(ws))
                        try:
                            if needs_authorize:
                                await self._authorize_direct_ws()
                            await self.fetch_balance(subscribe=True)
                            logger.info(
                                "[MULT-EXEC] Connected (%s mode, balance=%s)",
                                self.trading_mode.value,
                                f"${self.account_balance:,.2f}" if self.account_balance is not None else "N/A",
                            )
                            if self.on_connected:
                                try:
                                    await self.on_connected()
                                except Exception as exc:
                                    logger.error("[MULT-EXEC] on_connected hook error: %s", exc)
                            await reader_task
                        finally:
                            ping_task.cancel()
                            reader_task.cancel()
                            await asyncio.gather(ping_task, reader_task, return_exceptions=True)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.connected = False
                logger.warning("[MULT-EXEC] Disconnected (%s); retrying in %.1fs", exc, backoff)
                if self._stop_flag:
                    break
                await asyncio.sleep(min(backoff, self.cfg.reconnect_max_sec))
                backoff = min(backoff * 2.0, self.cfg.reconnect_max_sec)
            finally:
                self.connected = False
                self._ws = None
                for fut in list(self._pending_rpc.values()):
                    if not fut.done():
                        fut.set_exception(ConnectionError("Deriv trading WS disconnected"))
                self._pending_rpc.clear()

    async def fetch_balance(self, *, subscribe: bool = False) -> float | None:
        if not self.connected:
            return self.account_balance
        payload: dict[str, Any] = {"balance": 1}
        if subscribe:
            payload["subscribe"] = 1
        try:
            resp = await self.send_rpc(payload)
            if "balance" in resp:
                bal = _safe_float(resp["balance"].get("balance"))
                if bal is not None:
                    self.account_balance = bal
        except Exception as exc:
            logger.debug("[MULT-EXEC] balance query failed: %s", exc)
        return self.account_balance

    async def fetch_portfolio(self) -> list[dict[str, Any]]:
        if not self.connected:
            return []
        resp = await self.send_rpc({"portfolio": 1})
        if "error" in resp:
            logger.warning("[MULT-EXEC] portfolio failed: %s", resp["error"].get("message"))
            return []
        contracts = (resp.get("portfolio") or {}).get("contracts") or []
        return [c for c in contracts if isinstance(c, dict)]

    async def fetch_contract_snapshot(self, contract_id: str) -> dict[str, Any] | None:
        if not self.connected:
            return None
        resp = await self.send_rpc({"proposal_open_contract": 1, "contract_id": int(contract_id)})
        if "error" in resp:
            logger.warning(
                "[MULT-EXEC] snapshot failed for %s: %s", contract_id, resp["error"].get("message")
            )
            return None
        poc = resp.get("proposal_open_contract")
        return poc if isinstance(poc, dict) else None

    async def subscribe_open_contract(self, contract_id: str) -> dict[str, Any] | None:
        cid = str(contract_id)
        if not self.connected:
            return None
        if cid in self._sub_ids:
            return self._poc_cache.get(cid)
        resp = await self.send_rpc(
            {"proposal_open_contract": 1, "contract_id": int(cid), "subscribe": 1}
        )
        if "error" in resp:
            logger.warning(
                "[MULT-EXEC] subscribe POC failed for %s: %s", cid, resp["error"].get("message")
            )
            return None
        sub = resp.get("subscription")
        if isinstance(sub, dict) and sub.get("id"):
            self._sub_ids[cid] = str(sub["id"])
        poc = resp.get("proposal_open_contract")
        if isinstance(poc, dict):
            self._poc_cache[cid] = poc
            return poc
        return None

    def _receipt_from_poc(self, cid: str, poc: dict[str, Any], *, already_closed: bool = True) -> SellReceipt:
        sold_for = float(_safe_float(poc.get("sell_price")) or 0.0)
        profit_raw = _safe_float(poc.get("profit"))
        if profit_raw is not None:
            profit_usd = profit_raw
        else:
            buy_cost = self._buy_price_cache.get(cid)
            if buy_cost is None:
                buy_cost = _safe_float(poc.get("buy_price")) or _safe_float(poc.get("stake"))
            profit_usd = round(sold_for - buy_cost, 2) if (buy_cost is not None and sold_for > 0.0) else 0.0
        return SellReceipt(
            contract_id=cid,
            sold_for=sold_for,
            profit_usd=profit_usd,
            exit_spot=_safe_float(poc.get("exit_tick") or poc.get("sell_spot") or poc.get("current_spot")),
            already_closed=already_closed,
        )

    async def forget_contract_subscription(self, contract_id: str) -> None:
        cid = str(contract_id)
        sub_id = self._sub_ids.pop(cid, None)
        if sub_id and self.connected:
            try:
                await self.send_rpc({"forget": sub_id}, timeout=5.0)
            except Exception:
                pass

    @staticmethod
    def _parse_proposal(resp: dict[str, Any], *, sl_req: float | None, tp_req: float | None) -> ProposalQuote:
        prop = resp.get("proposal") or {}
        vp = prop.get("validation_params") or {}
        cd = prop.get("contract_details") or {}
        lo = prop.get("limit_order") or {}
        sl_vp = vp.get("stop_loss") if isinstance(vp.get("stop_loss"), dict) else {}
        tp_vp = vp.get("take_profit") if isinstance(vp.get("take_profit"), dict) else {}
        st_vp = vp.get("stake") if isinstance(vp.get("stake"), dict) else {}

        native_sl = sl_req
        if native_sl is None and isinstance(lo.get("stop_loss"), dict):
            val = _safe_float(lo["stop_loss"].get("order_amount"))
            if val is not None:
                native_sl = abs(val)
        native_tp = tp_req
        if native_tp is None and isinstance(lo.get("take_profit"), dict):
            val = _safe_float(lo["take_profit"].get("order_amount"))
            if val is not None:
                native_tp = abs(val)

        return ProposalQuote(
            proposal_id=str(prop["id"]),
            ask_price=float(prop.get("ask_price") or 0.0),
            spot=float(prop.get("spot") or 0.0),
            commission_usd=float(prop.get("commission") or 0.0),
            min_stake=_safe_float(st_vp.get("min")) or _safe_float(cd.get("minimum_stake")),
            max_stake=_safe_float(st_vp.get("max")) or _safe_float(cd.get("maximum_stake")),
            min_sl_usd=_safe_float(sl_vp.get("min")),
            max_sl_usd=_safe_float(sl_vp.get("max")),
            min_tp_usd=_safe_float(tp_vp.get("min")),
            max_tp_usd=_safe_float(tp_vp.get("max")),
            native_sl_usd=native_sl,
            native_tp_usd=native_tp,
        )

    async def request_proposal(
        self,
        *,
        symbol: str,
        contract_type: str,
        stake: float,
        multiplier: int,
        stop_loss_usd: float | None = None,
        take_profit_usd: float | None = None,
    ) -> tuple[ProposalQuote | None, str]:
        payload: dict[str, Any] = {
            "proposal": 1,
            "amount": round(float(stake), 2),
            "basis": "stake",
            "contract_type": contract_type,
            "currency": self.cfg.currency.upper(),
            "multiplier": int(multiplier),
            "underlying_symbol": symbol,
        }
        limit_order: dict[str, float] = {}
        if stop_loss_usd is not None and stop_loss_usd > 0:
            limit_order["stop_loss"] = round(float(stop_loss_usd), 2)
        if take_profit_usd is not None and take_profit_usd > 0:
            limit_order["take_profit"] = round(float(take_profit_usd), 2)
        if limit_order:
            payload["limit_order"] = limit_order

        resp = await self.send_rpc(payload)
        if "error" in resp:
            err = resp["error"]
            return None, str(err.get("message") or err.get("code") or "proposal error")
        if "proposal" not in resp or "id" not in resp["proposal"]:
            return None, "Proposal response missing id"
        quote = self._parse_proposal(
            resp,
            sl_req=limit_order.get("stop_loss"),
            tp_req=limit_order.get("take_profit"),
        )
        if stake > 0 and quote.commission_usd > 0:
            self._commission_rate_cache[(symbol, int(multiplier))] = quote.commission_usd / stake
        return quote, ""

    async def open_multiplier_order(
        self,
        *,
        symbol: str,
        direction: str,
        stake: float,
        multiplier: int,
        entry_price: float,
        sl_distance: float,
        tp_distance: float | None = None,
        min_rr_ratio: float | None = None,
    ) -> BuyReceipt | None:
        if not self.is_execution_enabled:
            raise LiveExecutionDisabledError(
                f"Deriv Multiplier execution is not authorized (mode={self.trading_mode.value})."
            )
        if not self.connected:
            logger.error("[%s] Cannot open order: trading WS not connected", symbol)
            return None

        contract_type = "MULTUP" if direction.upper() == "BUY" else "MULTDOWN"
        stake_r = round(float(stake), 2)
        eff_min_rr = self.exec_cfg.min_multiplier_rr_ratio if min_rr_ratio is None else float(min_rr_ratio)
        est_comm = stake_r * self._commission_rate_cache.get((symbol, int(multiplier)), 0.0)

        sl_usd, tp_usd = compute_multiplier_limit_orders(
            stake_usd=stake_r,
            multiplier=int(multiplier),
            entry_price=entry_price,
            sl_distance=sl_distance,
            tp_distance=tp_distance,
            commission_usd=est_comm,
        )
        # Always attach broker-side stop_loss cap on live/demo Multiplier contracts
        if sl_usd is None:
            sl_usd = stake_r

        quote, err = await self.request_proposal(
            symbol=symbol,
            contract_type=contract_type,
            stake=stake_r,
            multiplier=int(multiplier),
            stop_loss_usd=sl_usd,
            take_profit_usd=tp_usd,
        )

        # If limit_order validation rejected the initial estimate, probe bare proposal for exact bounds and retry once
        if quote is None and (sl_usd is not None or tp_usd is not None):
            logger.debug("[%s] Initial proposal rejected (%s); probing validation_params", symbol, err)
            probe, probe_err = await self.request_proposal(
                symbol=symbol,
                contract_type=contract_type,
                stake=stake_r,
                multiplier=int(multiplier),
            )
            if probe is None:
                logger.error("[%s] Deriv proposal failed: %s", symbol, probe_err or err)
                return None
            sl_usd, tp_usd = compute_multiplier_limit_orders(
                stake_usd=stake_r,
                multiplier=int(multiplier),
                entry_price=probe.spot or entry_price,
                sl_distance=sl_distance,
                tp_distance=tp_distance,
                commission_usd=probe.commission_usd,
                min_sl_usd=probe.min_sl_usd,
                max_sl_usd=probe.max_sl_usd,
                min_tp_usd=probe.min_tp_usd,
                max_tp_usd=probe.max_tp_usd,
            )
            if sl_usd is None:
                sl_usd = min(stake_r, probe.max_sl_usd) if (probe.max_sl_usd and probe.max_sl_usd > 0) else stake_r
            ok_rr, adj_tp, rr_reason = validate_or_recalc_multiplier_limit_orders(
                stake_usd=stake_r,
                multiplier=int(multiplier),
                entry_price=probe.spot or entry_price,
                sl_distance=sl_distance,
                tp_distance=tp_distance,
                commission_usd=probe.commission_usd,
                sl_usd=sl_usd,
                tp_usd=tp_usd,
                min_rr_ratio=eff_min_rr,
                min_tp_usd=probe.min_tp_usd,
                max_tp_usd=probe.max_tp_usd,
            )
            if not ok_rr:
                logger.warning("[%s] Pre-order R:R/commission sanity guard rejected ticket: %s", symbol, rr_reason)
                return None
            tp_usd = adj_tp
            quote, err = await self.request_proposal(
                symbol=symbol,
                contract_type=contract_type,
                stake=stake_r,
                multiplier=int(multiplier),
                stop_loss_usd=sl_usd,
                take_profit_usd=tp_usd,
            )

        if quote is None:
            logger.error("[%s] Deriv proposal rejected: %s", symbol, err)
            return None

        # Pre-order R:R & commission sanity check against the actual quoted commission
        ref_spot = quote.spot or entry_price
        eff_sl = quote.native_sl_usd if quote.native_sl_usd is not None else sl_usd
        eff_tp = quote.native_tp_usd if quote.native_tp_usd is not None else tp_usd
        needs_requote = False
        if est_comm <= 0.0 and quote.commission_usd > 0.0 and sl_distance > 0.0:
            re_sl, re_tp = compute_multiplier_limit_orders(
                stake_usd=stake_r,
                multiplier=int(multiplier),
                entry_price=ref_spot,
                sl_distance=sl_distance,
                tp_distance=tp_distance,
                commission_usd=quote.commission_usd,
                min_sl_usd=quote.min_sl_usd,
                max_sl_usd=quote.max_sl_usd,
                min_tp_usd=quote.min_tp_usd,
                max_tp_usd=quote.max_tp_usd,
            )
            eff_sl = re_sl if re_sl is not None else eff_sl
            eff_tp = re_tp
            needs_requote = (eff_sl != quote.native_sl_usd) or (eff_tp != quote.native_tp_usd)

        ok_rr, adj_tp, rr_reason = validate_or_recalc_multiplier_limit_orders(
            stake_usd=stake_r,
            multiplier=int(multiplier),
            entry_price=ref_spot,
            sl_distance=sl_distance,
            tp_distance=tp_distance,
            commission_usd=quote.commission_usd,
            sl_usd=eff_sl,
            tp_usd=eff_tp,
            min_rr_ratio=eff_min_rr,
            min_tp_usd=quote.min_tp_usd,
            max_tp_usd=quote.max_tp_usd,
        )
        if not ok_rr:
            logger.warning("[%s] Pre-order R:R/commission sanity guard rejected ticket: %s", symbol, rr_reason)
            return None
        if adj_tp != quote.native_tp_usd:
            eff_tp = adj_tp
            needs_requote = True

        if needs_requote:
            requote, re_err = await self.request_proposal(
                symbol=symbol,
                contract_type=contract_type,
                stake=stake_r,
                multiplier=int(multiplier),
                stop_loss_usd=eff_sl,
                take_profit_usd=eff_tp,
            )
            if requote is None:
                logger.warning("[%s] Sanity-adjusted proposal rejected: %s", symbol, re_err)
                return None
            ok_rr2, _, rr_reason2 = validate_or_recalc_multiplier_limit_orders(
                stake_usd=stake_r,
                multiplier=int(multiplier),
                entry_price=requote.spot or ref_spot,
                sl_distance=sl_distance,
                tp_distance=tp_distance,
                commission_usd=requote.commission_usd,
                sl_usd=requote.native_sl_usd,
                tp_usd=requote.native_tp_usd,
                min_rr_ratio=eff_min_rr,
                min_tp_usd=requote.min_tp_usd,
                max_tp_usd=requote.max_tp_usd,
            )
            if not ok_rr2:
                logger.warning("[%s] Pre-order R:R/commission sanity guard rejected requote: %s", symbol, rr_reason2)
                return None
            quote = requote

        buy_resp = await self.send_rpc(
            {"buy": quote.proposal_id, "price": round(quote.ask_price or stake_r, 2)}
        )
        if "error" in buy_resp:
            logger.error("[%s] Deriv BUY failed: %s", symbol, buy_resp["error"].get("message"))
            return None

        buy_obj = buy_resp.get("buy") or {}
        cid = buy_obj.get("contract_id")
        if cid is None:
            logger.error("[%s] Deriv BUY response missing contract_id", symbol)
            return None
        cid_str = str(cid)
        bal_after = _safe_float(buy_obj.get("balance_after"))
        if bal_after is not None:
            self.account_balance = bal_after

        buy_price = float(buy_obj.get("buy_price") or quote.ask_price or stake_r)
        self._buy_price_cache[cid_str] = buy_price

        poc = await self.subscribe_open_contract(cid_str)
        entry_spot = (
            _safe_float(poc.get("entry_spot"))
            if isinstance(poc, dict)
            else None
        ) or quote.spot or entry_price

        receipt = BuyReceipt(
            contract_id=cid_str,
            proposal_id=quote.proposal_id,
            symbol=symbol,
            contract_type=contract_type,
            multiplier=int(multiplier),
            stake_usd=stake_r,
            buy_price=buy_price,
            entry_spot=float(entry_spot),
            commission_usd=quote.commission_usd,
            native_sl_usd=quote.native_sl_usd,
            native_tp_usd=quote.native_tp_usd,
            min_sl_usd=quote.min_sl_usd,
            max_sl_usd=quote.max_sl_usd,
        )
        logger.info(
            "[MULT-EXEC %s] OPENED %s %s x%d $%.2f | cid=%s | spot=%.5f | SL=$%s TP=$%s | Comm=$%.2f",
            self.trading_mode.value,
            contract_type,
            symbol,
            receipt.multiplier,
            receipt.stake_usd,
            cid_str,
            receipt.entry_spot,
            f"{receipt.native_sl_usd:.2f}" if receipt.native_sl_usd is not None else "NONE",
            f"{receipt.native_tp_usd:.2f}" if receipt.native_tp_usd is not None else "NONE",
            receipt.commission_usd,
        )
        return receipt

    async def open_multiplier_contract(
        self, symbol: str, direction: str, stake: float, multiplier: int
    ) -> str | None:
        """Backward-compatible wrapper returning only the opened `contract_id`."""
        receipt = await self.open_multiplier_order(
            symbol=symbol,
            direction=direction,
            stake=stake,
            multiplier=multiplier,
            entry_price=1.0,
            sl_distance=0.0,
            tp_distance=None,
        )
        return receipt.contract_id if receipt else None

    async def update_contract_limit_order(
        self,
        contract_id: str,
        *,
        stop_loss: float | None = None,
        take_profit: float | None = None,
    ) -> tuple[bool, str]:
        if not self.is_execution_enabled:
            raise LiveExecutionDisabledError("Deriv Multiplier execution is not authorized.")
        if not self.connected:
            return False, "Trading WS not connected"
        limit_order: dict[str, float | None] = {}
        if stop_loss is not None:
            if stop_loss <= 0:
                return False, "Deriv limit_order.stop_loss requires a positive loss amount"
            limit_order["stop_loss"] = round(float(stop_loss), 2)
        if take_profit is not None:
            if take_profit <= 0:
                return False, "Deriv limit_order.take_profit requires a positive amount"
            limit_order["take_profit"] = round(float(take_profit), 2)
        if not limit_order:
            return False, "No limit_order fields provided"

        try:
            resp = await self.send_rpc(
                {
                    "contract_update": 1,
                    "contract_id": int(contract_id),
                    "limit_order": limit_order,
                }
            )
        except Exception as exc:
            return False, str(exc)

        if "error" in resp:
            err_msg = str(resp["error"].get("message") or resp["error"].get("code") or "contract_update failed")
            logger.debug("[MULT-EXEC] contract_update rejected (cid=%s): %s", contract_id, err_msg)
            return False, err_msg
        logger.info("[MULT-EXEC] contract_update OK (cid=%s, limit_order=%s)", contract_id, limit_order)
        return True, ""

    async def sell_contract(self, contract_id: str, price: float = 0.0) -> SellReceipt | None:
        if not self.is_execution_enabled:
            raise LiveExecutionDisabledError("Deriv Multiplier execution is not authorized.")
        cid = str(contract_id)
        if cid in self._closed_contracts:
            return self._closed_contracts[cid]
        if not self.connected:
            return None

        lock = self._contract_close_locks.get(cid)
        if lock is None:
            lock = asyncio.Lock()
            self._contract_close_locks[cid] = lock

        async with lock:
            if cid in self._closed_contracts:
                return self._closed_contracts[cid]
            if cid in self._closing_contracts:
                cached = self._poc_cache.get(cid)
                return self._receipt_from_poc(cid, cached, already_closed=True) if cached else None

            cached_poc = self._poc_cache.get(cid) or {}
            if cached_poc.get("is_sold") == 1 or str(cached_poc.get("status", "")).lower() in ("won", "lost", "sold"):
                receipt = self._receipt_from_poc(cid, cached_poc, already_closed=True)
                self._closed_contracts[cid] = receipt
                await self.forget_contract_subscription(cid)
                return receipt

            self._closing_contracts.add(cid)
            try:
                resp = await self.send_rpc({"sell": int(cid), "price": round(float(price), 2)})
                if "error" in resp:
                    err_obj = resp["error"] or {}
                    err_code = str(err_obj.get("code") or "")
                    err_msg = str(err_obj.get("message") or "")
                    if _is_terminal_closed_error(err_code, err_msg):
                        logger.info(
                            "[MULT-EXEC] Contract %s already closed/expired (%s); reconciling once.",
                            cid,
                            err_msg or err_code,
                        )
                        snap = await self.fetch_contract_snapshot(cid)
                        src = snap if isinstance(snap, dict) else (self._poc_cache.get(cid) or {})
                        receipt = self._receipt_from_poc(cid, src, already_closed=True)
                        self._closed_contracts[cid] = receipt
                        await self.forget_contract_subscription(cid)
                        return receipt

                    logger.warning("[MULT-EXEC] sell failed (cid=%s): %s", cid, err_msg)
                    # Reconcile if already settled on broker side
                    snap = await self.fetch_contract_snapshot(cid)
                    if snap and (
                        snap.get("is_sold") == 1
                        or str(snap.get("status", "")).lower() in ("won", "lost", "sold")
                    ):
                        receipt = self._receipt_from_poc(cid, snap, already_closed=True)
                        self._closed_contracts[cid] = receipt
                        await self.forget_contract_subscription(cid)
                        return receipt
                    return None

                sell_obj = resp.get("sell") or {}
                bal_after = _safe_float(sell_obj.get("balance_after"))
                if bal_after is not None:
                    self.account_balance = bal_after
                sold_for = float(sell_obj.get("sold_for") or 0.0)
                cached_poc = self._poc_cache.get(cid) or {}
                buy_cost = self._buy_price_cache.pop(cid, None)
                if buy_cost is None:
                    buy_cost = _safe_float(cached_poc.get("buy_price")) or _safe_float(cached_poc.get("stake"))
                raw_profit = _safe_float(sell_obj.get("profit"))
                if raw_profit is not None:
                    profit_usd = raw_profit
                elif buy_cost is not None:
                    profit_usd = round(sold_for - buy_cost, 2)
                else:
                    profit_usd = float(_safe_float(cached_poc.get("profit")) or 0.0)
                receipt = SellReceipt(
                    contract_id=cid,
                    sold_for=sold_for,
                    profit_usd=profit_usd,
                    exit_spot=_safe_float(
                        sell_obj.get("exit_tick")
                        or sell_obj.get("sell_spot")
                        or cached_poc.get("exit_tick")
                        or cached_poc.get("current_spot")
                    ),
                    already_closed=False,
                )
                self._closed_contracts[cid] = receipt
                await self.forget_contract_subscription(cid)
                return receipt
            finally:
                self._closing_contracts.discard(cid)

    async def close_contract(self, contract_id: str) -> bool:
        """Backward-compatible wrapper returning True if contract closed cleanly."""
        receipt = await self.sell_contract(contract_id, price=0.0)
        return receipt is not None

#!/usr/bin/env python3
"""End-to-end Deriv DEMO Multiplier verification test (hard-locked to DEMO account only!).

Steps:
  1. Load settings & multiplier_specs.json (refuse if no DEMO account or token missing).
  2. Connect via Deriv New Options API REST OTP flow (strictly account_type='demo').
  3. Open a $10 MULTUP contract on 1HZ50V (validated_v3_gross CONFIRMED) using its recorded mid multiplier.
  4. Verify live `proposal_open_contract` stream ticks arrive.
  5. Test `contract_update` tightening `limit_order.stop_loss`.
  6. Close contract cleanly via `sell` at market & verify settled profit + updated balance.
  7. Send a `[TEST]` community verification notification across configured providers.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.config.settings import load_settings  # noqa: E402
from backend.core.enums import AlertPriority, NotificationEventType, TradingMode  # noqa: E402
from backend.core.models import NotificationEvent  # noqa: E402
from backend.execution.multiplier_executor import DerivMultiplierExecutor  # noqa: E402
from backend.market_data.multiplier_specs import MultiplierSpecStore  # noqa: E402
from backend.notifications.discord_adapter import DiscordAdapter  # noqa: E402
from backend.notifications.gchat_adapter import GoogleChatAdapter  # noqa: E402
from backend.notifications.reddit_adapter import RedditAdapter  # noqa: E402
from backend.notifications.slack_adapter import SlackAdapter  # noqa: E402


async def run_demo_e2e(symbol: str = "1HZ50V", stake: float = 10.0) -> dict[str, Any]:
    settings = load_settings()
    if not settings.deriv.api_token:
        raise RuntimeError("DERIV_API_TOKEN is missing in .env")

    # Force strict DEMO mode
    settings.deriv.account_type = "demo"
    settings.execution.trading_mode = TradingMode.DEMO
    settings.execution.live_execution_authorized = False

    specs = MultiplierSpecStore(settings.execution.multiplier_specs_path)
    specs.load()
    spec = specs.get(symbol)
    if spec is None or not spec.multipliers_supported or spec.selected_mid_multiplier is None:
        raise RuntimeError(f"Symbol {symbol} missing or unsupported in {specs.path}")

    canonical_sym = spec.symbol
    mid_mult = spec.selected_mid_multiplier
    poc_ticks: list[dict[str, Any]] = []
    poc_event = asyncio.Event()

    async def on_poc(poc: dict[str, Any]) -> None:
        poc_ticks.append(
            {
                "spot": poc.get("current_spot"),
                "profit": poc.get("profit"),
                "status": poc.get("status"),
            }
        )
        if len(poc_ticks) >= 2:
            poc_event.set()

    executor = DerivMultiplierExecutor(
        settings.deriv,
        settings.execution,
        multiplier_specs=specs,
        on_contract_update=on_poc,
    )
    ws_task = asyncio.create_task(executor.run_forever())
    receipt: dict[str, Any] = {
        "symbol": canonical_sym,
        "multiplier": mid_mult,
        "stake_usd": stake,
    }

    try:
        for _ in range(60):
            if executor.connected and executor.account_balance is not None:
                break
            await asyncio.sleep(0.2)
        if not executor.connected:
            raise RuntimeError("Failed to connect to Deriv Demo trading WS")
        if executor.account_is_virtual is not True:
            raise RuntimeError("Safety abort: connected account is NOT demo/virtual!")

        bal_before = executor.account_balance
        receipt["account_type"] = "demo"
        receipt["balance_before"] = bal_before

        # Probe current spot via bare proposal
        probe, perr = await executor.request_proposal(
            symbol=canonical_sym,
            contract_type="MULTUP",
            stake=stake,
            multiplier=mid_mult,
        )
        if probe is None:
            raise RuntimeError(f"Bare proposal failed: {perr}")

        # Convert ~0.5% move or clamped initial SL to demonstrate SL tightening
        entry_spot = probe.spot
        sl_dist = entry_spot * (0.8 / mid_mult)  # ~80% of stake (allows tightening to ~40%)
        tp_dist = entry_spot * (1.5 / mid_mult)  # ~150% of stake

        buy_rcpt = await executor.open_multiplier_order(
            symbol=canonical_sym,
            direction="BUY",
            stake=stake,
            multiplier=mid_mult,
            entry_price=entry_spot,
            sl_distance=sl_dist,
            tp_distance=tp_dist,
        )
        if buy_rcpt is None:
            raise RuntimeError("Demo BUY order failed")
        cid = buy_rcpt.contract_id
        receipt["contract_id"] = cid
        receipt["entry_spot"] = buy_rcpt.entry_spot
        receipt["commission_usd"] = buy_rcpt.commission_usd
        receipt["initial_native_sl_usd"] = buy_rcpt.native_sl_usd
        receipt["initial_native_tp_usd"] = buy_rcpt.native_tp_usd
        receipt["min_sl_usd"] = buy_rcpt.min_sl_usd
        receipt["max_sl_usd"] = buy_rcpt.max_sl_usd

        # Wait briefly for live proposal_open_contract ticks
        try:
            await asyncio.wait_for(poc_event.wait(), timeout=12.0)
        except TimeoutError:
            pass
        receipt["poc_ticks_received"] = len(poc_ticks)
        receipt["poc_sample"] = poc_ticks[:3]

        # Test contract_update tightening SL (e.g. cut to 50% of initial SL, >= min_sl)
        tight_sl = round(
            max(
                (buy_rcpt.min_sl_usd or 0.50) + 0.25,
                min(stake - 0.50, (buy_rcpt.native_sl_usd or stake) * 0.55),
            ),
            2,
        )
        upd_ok, upd_err = await executor.update_contract_limit_order(
            cid,
            stop_loss=tight_sl,
            take_profit=buy_rcpt.native_tp_usd,
        )
        receipt["contract_update_ok"] = upd_ok
        receipt["contract_update_new_sl_usd"] = tight_sl
        receipt["contract_update_error"] = upd_err

        # Also test rejecting zero/negative SL (expected broker/guard rejection)
        neg_ok, neg_err = await executor.update_contract_limit_order(cid, stop_loss=-1.0)
        receipt["negative_sl_rejected"] = not neg_ok
        receipt["negative_sl_error"] = neg_err

        # Close cleanly at market
        sell_rcpt = await executor.sell_contract(cid, price=0.0)
        if sell_rcpt is None:
            raise RuntimeError(f"Failed to sell demo contract {cid}")
        receipt["sold_for_usd"] = sell_rcpt.sold_for
        receipt["realized_pnl_usd"] = sell_rcpt.profit_usd
        receipt["exit_spot"] = sell_rcpt.exit_spot

        await asyncio.sleep(0.5)
        bal_after = await executor.fetch_balance()
        receipt["balance_after"] = bal_after
    finally:
        executor.stop()
        ws_task.cancel()
        try:
            await ws_task
        except asyncio.CancelledError:
            pass

    # Send [TEST] community notification confirming E2E cycle
    nc = settings.notifications
    evt = NotificationEvent(
        event_id=uuid.uuid4().hex,
        event_type=NotificationEventType.SYSTEM_ALERT,
        priority=AlertPriority.HIGH,
        dedupe_key=f"demo-e2e:{uuid.uuid4().hex[:8]}",
        channel_slug="live-feed",
        created_at=time.time(),
        payload={
            "component": "demo_e2e",
            "title": "Demo Multiplier E2E Verified",
            "message": (
                f"[TEST] MULTUP {canonical_sym} x{mid_mult} ${stake:.2f} | "
                f"POC ticks: {receipt['poc_ticks_received']} | "
                f"SL Update: {'OK' if receipt['contract_update_ok'] else 'FAIL'} | "
                f"PnL: ${receipt['realized_pnl_usd']:+.2f}"
            ),
        },
    )
    notif_results: dict[str, dict[str, Any]] = {}
    for name, cls, enabled in (
        ("discord", DiscordAdapter, nc.discord_enabled),
        ("slack", SlackAdapter, nc.slack_enabled),
        ("gchat", GoogleChatAdapter, nc.gchat_enabled),
        ("reddit", RedditAdapter, nc.reddit_enabled),
    ):
        if not enabled:
            notif_results[name] = {"ok": False, "reason": "disabled"}
            continue
        ad = cls(nc)
        try:
            res = await ad.deliver(evt, thread_context={})
            notif_results[name] = {
                "ok": res.ok,
                "status_code": res.status_code,
                "channel": res.channel or "",
                "error": (res.error or "")[:120],
            }
        except Exception as exc:
            notif_results[name] = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:100]}"}
        finally:
            await ad.close()

    receipt["notifications"] = notif_results
    return receipt


if __name__ == "__main__":
    sym_arg = sys.argv[1] if len(sys.argv) > 1 else "1HZ50V"
    res = asyncio.run(run_demo_e2e(sym_arg))
    print(json.dumps(res, indent=2))

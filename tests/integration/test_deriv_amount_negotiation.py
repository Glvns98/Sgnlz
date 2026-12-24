"""Tests for automatic Deriv amount, stop_loss, take_profit, and multiplier negotiation."""

from __future__ import annotations

from typing import Any

import pytest

from backend.config.settings import DerivSettings, ExecutionSettings
from backend.core.enums import TradingMode
from backend.execution.multiplier_executor import (
    DerivMultiplierExecutor,
    parse_deriv_validation_error,
    safe_lower_bound_usd,
    safe_upper_bound_usd,
)


def _make_exec(*, base_stake_usd: float = 10.0) -> DerivMultiplierExecutor:
    ex = DerivMultiplierExecutor(
        DerivSettings(api_token="pat_testtoken12345", app_id="12345", account_type="demo", currency="USD"),
        ExecutionSettings(trading_mode=TradingMode.DEMO, base_stake_usd=base_stake_usd, min_multiplier_rr_ratio=1.0),
    )
    ex.connected = True
    return ex


def test_parse_deriv_validation_error_all_variants() -> None:
    e1 = parse_deriv_validation_error(
        {
            "code": "ContractBuyValidationError",
            "details": {"field": "stop_loss"},
            "message": "Enter an amount equal to or lower than 6.90.",
        }
    )
    assert e1.field == "stop_loss"
    assert e1.bound_type == "max"
    assert e1.bound_max == pytest.approx(6.90)

    e2 = parse_deriv_validation_error(
        {
            "code": "ContractBuyValidationError",
            "details": {"field": "stop_loss"},
            "message": "Enter an amount equal to or higher than 0.46.",
        }
    )
    assert e2.field == "stop_loss"
    assert e2.bound_type == "min"
    assert e2.bound_min == pytest.approx(0.46)

    e3 = parse_deriv_validation_error(
        {
            "code": "ContractBuyValidationError",
            "details": {"field": "stake"},
            "message": "Enter an amount between 1.00 and 500.00.",
        }
    )
    assert e3.field == "amount"
    assert e3.bound_type == "range"
    assert e3.bound_min == pytest.approx(1.00)
    assert e3.bound_max == pytest.approx(500.00)

    e4 = parse_deriv_validation_error(
        {
            "code": "ContractBuyValidationError",
            "details": {"field": "multiplier"},
            "message": "Multiplier is not in acceptable range. Accepts 400,1000,2000,3000,4000.",
        }
    )
    assert e4.field == "multiplier"
    assert e4.bound_type == "multipliers"
    assert e4.accepted_multipliers == [400, 1000, 2000, 3000, 4000]

    # Helpers step off IEEE-754 boundary cleanly
    assert safe_upper_bound_usd(6.90, reference_cap=11.50) == pytest.approx(6.89)
    assert safe_upper_bound_usd(6.90, already_rejected_val=6.90) == pytest.approx(6.89)
    assert safe_upper_bound_usd(10.00, reference_cap=10.00) == pytest.approx(10.00)
    assert safe_lower_bound_usd(0.46, already_rejected_val=0.46) == pytest.approx(0.47)
    assert safe_lower_bound_usd(2.00, already_rejected_val=1.00) == pytest.approx(2.00)


@pytest.mark.asyncio
async def test_boom50_ieee754_boundary_negotiates_689_and_caches_ratio() -> None:
    ex = _make_exec(base_stake_usd=10.0)
    calls: list[dict[str, Any]] = []

    async def fake_send_rpc(payload: dict[str, Any], timeout: float = 15.0) -> dict[str, Any]:
        calls.append(payload)
        if "proposal" in payload:
            lo = payload.get("limit_order") or {}
            sl = lo.get("stop_loss")
            if sl is not None and float(sl) > 11.50 * 0.60:  # exact IEEE-754: 6.8999999999999995
                return {
                    "error": {
                        "code": "ContractBuyValidationError",
                        "details": {"field": "stop_loss"},
                        "message": "Enter an amount equal to or lower than 6.90.",
                    }
                }
            return {
                "proposal": {
                    "id": f"prop-{len(calls)}",
                    "ask_price": payload["amount"],
                    "spot": 102071.735,
                    "commission": 0.45,
                    "validation_params": {
                        "stake": {"min": "1.00", "max": "1000.00"},
                        "stop_loss": {"min": "0.46", "max": "6.90"},
                        "take_profit": {"min": "0.10", "max": "575.00"},
                    },
                }
            }
        if "buy" in payload:
            return {"buy": {"contract_id": 99001, "buy_price": 11.50, "balance_after": 9988.50}}
        if "proposal_open_contract" in payload:
            return {"proposal_open_contract": {"entry_spot": 102071.735}}
        return {}

    ex.send_rpc = fake_send_rpc  # type: ignore[method-assign]

    # Order #1: starts with raw SL=11.50 -> rejected 6.90 -> retries 6.89 -> succeeds!
    r1 = await ex.open_multiplier_order(
        symbol="BOOM50",
        direction="SELL",
        stake=11.50,
        multiplier=3000,
        entry_price=102071.735,
        sl_distance=35.0,
        tp_distance=105.0,
    )
    assert r1 is not None
    assert r1.native_sl_usd == pytest.approx(6.89)
    assert r1.stake_usd == pytest.approx(11.50)

    # Order #2: cached ratio sends 6.89 on the VERY FIRST proposal RPC (zero rejections!)
    calls.clear()
    r2 = await ex.open_multiplier_order(
        symbol="BOOM50",
        direction="SELL",
        stake=11.50,
        multiplier=3000,
        entry_price=102071.735,
        sl_distance=35.0,
        tp_distance=105.0,
    )
    assert r2 is not None
    assert r2.native_sl_usd == pytest.approx(6.89)
    prop_calls = [c for c in calls if "proposal" in c]
    assert len(prop_calls) == 1
    assert prop_calls[0]["limit_order"]["stop_loss"] == pytest.approx(6.89)


@pytest.mark.asyncio
async def test_auto_adjusts_stake_amount_upper_and_lower_with_risk_cap() -> None:
    # 1) Upper bound: Deriv caps stake at $10.00 -> clamps down from $15.00 and caches
    ex_hi = _make_exec(base_stake_usd=10.0)

    async def rpc_hi(payload: dict[str, Any], timeout: float = 15.0) -> dict[str, Any]:
        if "proposal" in payload:
            if float(payload["amount"]) > 10.00:
                return {
                    "error": {
                        "code": "ContractBuyValidationError",
                        "details": {"field": "amount"},
                        "message": "Enter an amount equal to or lower than 10.00.",
                    }
                }
            return {
                "proposal": {
                    "id": "p-hi",
                    "ask_price": payload["amount"],
                    "spot": 100.0,
                    "commission": 0.10,
                    "validation_params": {"stake": {"min": "1.00", "max": "10.00"}, "stop_loss": {"min": "0.20", "max": "10.00"}},
                }
            }
        if "buy" in payload:
            return {"buy": {"contract_id": 101, "buy_price": 10.00}}
        return {"proposal_open_contract": {"entry_spot": 100.0}}

    ex_hi.send_rpc = rpc_hi  # type: ignore[method-assign]
    r_hi = await ex_hi.open_multiplier_order(
        symbol="TEST_HI", direction="BUY", stake=15.0, multiplier=100, entry_price=100.0, sl_distance=1.0, tp_distance=3.0
    )
    assert r_hi is not None and r_hi.stake_usd == pytest.approx(10.00)
    assert ex_hi.get_effective_stake_bounds("TEST_HI", 100)[1] == pytest.approx(10.00)

    # 2) Lower bound within safety cap ($1.00 -> $2.00)
    ex_lo = _make_exec(base_stake_usd=10.0)

    async def rpc_lo(payload: dict[str, Any], timeout: float = 15.0) -> dict[str, Any]:
        if "proposal" in payload:
            if float(payload["amount"]) < 2.00:
                return {
                    "error": {
                        "code": "ContractBuyValidationError",
                        "details": {"field": "amount"},
                        "message": "Enter an amount equal to or higher than 2.00.",
                    }
                }
            return {
                "proposal": {
                    "id": "p-lo",
                    "ask_price": payload["amount"],
                    "spot": 100.0,
                    "commission": 0.05,
                    "validation_params": {"stake": {"min": "2.00", "max": "500.00"}, "stop_loss": {"min": "0.10", "max": "2.00"}},
                }
            }
        if "buy" in payload:
            return {"buy": {"contract_id": 102, "buy_price": 2.00}}
        return {"proposal_open_contract": {"entry_spot": 100.0}}

    ex_lo.send_rpc = rpc_lo  # type: ignore[method-assign]
    r_lo = await ex_lo.open_multiplier_order(
        symbol="TEST_LO", direction="BUY", stake=1.0, multiplier=100, entry_price=100.0, sl_distance=0.5, tp_distance=1.5
    )
    assert r_lo is not None and r_lo.stake_usd == pytest.approx(2.00)

    # 3) Lower bound ABOVE safety cap ($10.00 -> required $100.00) -> aborts safely!
    ex_cap = _make_exec(base_stake_usd=10.0)

    async def rpc_cap(payload: dict[str, Any], timeout: float = 15.0) -> dict[str, Any]:
        return {
            "error": {
                "code": "ContractBuyValidationError",
                "details": {"field": "amount"},
                "message": "Enter an amount equal to or higher than 100.00.",
            }
        }

    ex_cap.send_rpc = rpc_cap  # type: ignore[method-assign]
    r_cap = await ex_cap.open_multiplier_order(
        symbol="TEST_CAP", direction="BUY", stake=10.0, multiplier=100, entry_price=100.0, sl_distance=1.0, tp_distance=3.0
    )
    assert r_cap is None


@pytest.mark.asyncio
async def test_auto_adjusts_multiplier_and_take_profit_and_contract_update_boundary() -> None:
    ex = _make_exec(base_stake_usd=10.0)

    async def rpc_mult_tp(payload: dict[str, Any], timeout: float = 15.0) -> dict[str, Any]:
        if "proposal" in payload:
            if int(payload["multiplier"]) == 100:
                return {
                    "error": {
                        "code": "ContractBuyValidationError",
                        "details": {"field": "multiplier"},
                        "message": "Multiplier is not in acceptable range. Accepts 400,1000,2000.",
                    }
                }
            tp = (payload.get("limit_order") or {}).get("take_profit")
            if tp is not None and float(tp) > 500.0:
                return {
                    "error": {
                        "code": "ContractBuyValidationError",
                        "details": {"field": "take_profit"},
                        "message": "Enter an amount equal to or lower than 500.00.",
                    }
                }
            return {
                "proposal": {
                    "id": "p-m",
                    "ask_price": payload["amount"],
                    "spot": 100.0,
                    "commission": 0.20,
                    "validation_params": {"stop_loss": {"min": "0.21", "max": "10.00"}, "take_profit": {"min": "0.10", "max": "500.00"}},
                }
            }
        if "buy" in payload:
            return {"buy": {"contract_id": 202, "buy_price": 10.00}}
        if "contract_update" in payload:
            sl = (payload.get("limit_order") or {}).get("stop_loss")
            if sl is not None and float(sl) > 6.899:
                return {
                    "error": {
                        "code": "ContractUpdateValidationError",
                        "details": {"field": "stop_loss"},
                        "message": "Enter an amount equal to or lower than 6.90.",
                    }
                }
            return {"contract_update": {"status": "ok"}}
        return {"proposal_open_contract": {"entry_spot": 100.0}}

    ex.send_rpc = rpc_mult_tp  # type: ignore[method-assign]
    r = await ex.open_multiplier_order(
        symbol="STPRNG2", direction="BUY", stake=10.0, multiplier=100, entry_price=100.0, sl_distance=0.2, tp_distance=20.0
    )
    assert r is not None
    assert r.multiplier == 400
    assert r.native_tp_usd == pytest.approx(500.00)

    ok_upd, err_upd = await ex.update_contract_limit_order("202", stop_loss=6.90)
    assert ok_upd is True
    assert err_upd == ""


@pytest.mark.asyncio
async def test_forex_commission_inversion_still_blocked_after_negotiation() -> None:
    ex = _make_exec(base_stake_usd=5.0)

    async def rpc_fx(payload: dict[str, Any], timeout: float = 15.0) -> dict[str, Any]:
        if "proposal" in payload:
            return {
                "proposal": {
                    "id": "p-fx",
                    "ask_price": 5.0,
                    "spot": 1.44029,
                    "commission": 0.95,
                    "validation_params": {"stop_loss": {"min": "0.96", "max": "5.00"}, "take_profit": {"min": "0.10", "max": "500.00"}},
                }
            }
        raise AssertionError("BUY must NEVER be sent for commission-inverted Forex ticket")

    ex.send_rpc = rpc_fx  # type: ignore[method-assign]
    r = await ex.open_multiplier_order(
        symbol="frxUSDCAD",
        direction="BUY",
        stake=5.0,
        multiplier=300,
        entry_price=1.44029,
        sl_distance=0.00063,
        tp_distance=0.00063,
    )
    assert r is None

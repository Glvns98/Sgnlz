"""Unit & mock-WS tests for Phase 1 multiplier discovery, mid selection, pricing & split tickets."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from aiohttp import web

from backend.core.enums import ContractLegType
from backend.execution.multiplier_executor import (
    compute_multiplier_limit_orders,
    compute_split_ticket_stakes,
)
from backend.market_data.multiplier_specs import (
    MultiplierSpecStore,
    discover_multiplier_specs,
    format_multiplier_matrix,
    parse_contracts_for_multipliers,
    select_mid_multiplier,
)


def test_select_mid_multiplier_odd_even_and_edge_cases() -> None:
    # Odd length -> exact middle index len // 2
    assert select_mid_multiplier([20, 40, 60, 100, 200]) == 60
    assert select_mid_multiplier([500, 100, 300]) == 300  # unsorted
    assert select_mid_multiplier([100]) == 100
    # Even length -> conservative lower-middle index (len // 2) - 1
    assert select_mid_multiplier([20, 40, 60, 100]) == 40
    assert select_mid_multiplier([10, 50]) == 10
    # Duplicates & invalid ignored
    assert select_mid_multiplier([20, 20, 40, 60, 100, 200, 0, -5]) == 60
    # Empty -> None
    assert select_mid_multiplier([]) is None
    assert select_mid_multiplier([0, -10]) is None


def test_parse_contracts_for_multipliers_supported_and_unsupported() -> None:
    supported_payload = {
        "contracts_for": {
            "available": [
                {"contract_type": "CALL", "market": "synthetic_index"},
                {
                    "contract_type": "MULTUP",
                    "market": "synthetic_index",
                    "submarket": "random_index",
                    "multiplier_range": [40, 100, 200, 300, 400],
                    "default_stake": 2,
                },
                {
                    "contract_type": "MULTDOWN",
                    "market": "synthetic_index",
                    "submarket": "random_index",
                    "multiplier_range": [40, 100, 200, 300, 400],
                    "default_stake": 2,
                },
            ]
        }
    }
    spec = parse_contracts_for_multipliers("1HZ100V", supported_payload, display_name="Vol 100 (1s)")
    assert spec.multipliers_supported is True
    assert spec.available_multipliers == [40, 100, 200, 300, 400]
    assert spec.selected_mid_multiplier == 200
    assert spec.supported_contract_types == ["MULTDOWN", "MULTUP"]
    assert spec.default_stake == 2.0

    # Unsupported symbol (e.g. RDBEAR)
    unsupp_payload = {
        "contracts_for": {
            "available": [
                {"contract_type": "CALL", "market": "synthetic_index"},
                {"contract_type": "PUT", "market": "synthetic_index"},
            ]
        }
    }
    u_spec = parse_contracts_for_multipliers("RDBEAR", unsupp_payload, display_name="Bear Market")
    assert u_spec.multipliers_supported is False
    assert u_spec.selected_mid_multiplier is None
    assert u_spec.available_multipliers == []


def test_compute_multiplier_limit_orders_commission_aware_and_clamped() -> None:
    # Entry 1000, stake $10, x100 -> 1% move = $10.00
    # SL distance 4.0 (0.4% -> $4.00) + commission $0.51 = $4.51
    # TP distance 12.0 (1.2% -> $12.00) - commission $0.51 = $11.49
    sl_usd, tp_usd = compute_multiplier_limit_orders(
        stake_usd=10.0,
        multiplier=100,
        entry_price=1000.0,
        sl_distance=4.0,
        tp_distance=12.0,
        commission_usd=0.51,
        min_sl_usd=0.52,
        max_sl_usd=10.0,
        min_tp_usd=0.10,
        max_tp_usd=500.0,
    )
    assert sl_usd == pytest.approx(4.51)
    assert tp_usd == pytest.approx(11.49)

    # Clamping: huge SL clamps to stake ($10.00); tiny SL clamps to min_sl ($0.52)
    sl_hi, _ = compute_multiplier_limit_orders(
        stake_usd=10.0, multiplier=200, entry_price=100.0, sl_distance=10.0, min_sl_usd=0.52, max_sl_usd=10.0
    )
    sl_lo, tp_lo = compute_multiplier_limit_orders(
        stake_usd=10.0,
        multiplier=100,
        entry_price=10000.0,
        sl_distance=0.1,
        tp_distance=0.1,
        commission_usd=0.0,
        min_sl_usd=0.52,
        max_sl_usd=10.0,
        min_tp_usd=0.10,
    )
    assert sl_hi == pytest.approx(10.0)
    assert sl_lo == pytest.approx(0.52)
    assert tp_lo == pytest.approx(0.10)


def test_compute_split_ticket_stakes_variants_and_min_stake_fallback() -> None:
    # 50% split on $10 (min $1) -> $5 / $5
    assert compute_split_ticket_stakes(
        total_stake=10.0, partial_pct=50.0, partial_r=1.5, min_stake=1.0, max_stake=1000.0, available_contract_slots=4
    ) == [(ContractLegType.PARTIAL_LEG, 5.0), (ContractLegType.RUNNER_LEG, 5.0)]

    # 33% split on $10 (min $1) -> $3.30 / $6.70
    assert compute_split_ticket_stakes(
        total_stake=10.0, partial_pct=33.0, partial_r=1.0, min_stake=1.0, max_stake=1000.0, available_contract_slots=4
    ) == [(ContractLegType.PARTIAL_LEG, 3.3), (ContractLegType.RUNNER_LEG, 6.7)]

    # 25% split on $10 (min $1) -> $2.50 / $7.50
    assert compute_split_ticket_stakes(
        total_stake=10.0, partial_pct=25.0, partial_r=0.5, min_stake=1.0, max_stake=1000.0, available_contract_slots=4
    ) == [(ContractLegType.PARTIAL_LEG, 2.5), (ContractLegType.RUNNER_LEG, 7.5)]

    # Min-stake fallback: 25% of $2 = $0.50 < $1.00 -> SINGLE $2.00
    assert compute_split_ticket_stakes(
        total_stake=2.0, partial_pct=25.0, partial_r=0.5, min_stake=1.0, max_stake=1000.0, available_contract_slots=4
    ) == [(ContractLegType.SINGLE, 2.0)]

    # Only 1 contract slot remaining -> SINGLE
    assert compute_split_ticket_stakes(
        total_stake=10.0, partial_pct=50.0, partial_r=1.5, min_stake=1.0, max_stake=1000.0, available_contract_slots=1
    ) == [(ContractLegType.SINGLE, 10.0)]

    # Total stake below min_stake -> []
    assert compute_split_ticket_stakes(
        total_stake=0.5, partial_pct=50.0, partial_r=1.5, min_stake=1.0, max_stake=1000.0, available_contract_slots=4
    ) == []


async def test_mock_ws_discovery_no_currency_and_store_persistence(start_app, tmp_path: Path) -> None:
    currency_sent_in_contracts_for = False

    async def ws_handler(request: web.Request) -> web.WebSocketResponse:
        nonlocal currency_sent_in_contracts_for
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        async for msg in ws:
            data = json.loads(msg.data)
            rid = data.get("req_id")
            if data.get("active_symbols") == "brief":
                await ws.send_json(
                    {
                        "req_id": rid,
                        "active_symbols": [
                            {"underlying_symbol": "1HZ50V", "underlying_symbol_name": "Vol 50 (1s)", "market": "synthetic_index", "submarket": "random_index", "is_trading_suspended": 0},
                            {"underlying_symbol": "frxEURUSD", "underlying_symbol_name": "EUR/USD", "market": "forex", "submarket": "major_pairs", "is_trading_suspended": 0},
                            {"underlying_symbol": "RDBEAR", "underlying_symbol_name": "Bear Market", "market": "synthetic_index", "submarket": "random_daily", "is_trading_suspended": 0},
                        ],
                    }
                )
            elif "contracts_for" in data:
                if "currency" in data:
                    currency_sent_in_contracts_for = True
                    await ws.send_json({"req_id": rid, "error": {"code": "InputValidationFailed", "message": "currency not allowed"}})
                    continue
                sym = data["contracts_for"]
                if sym == "1HZ50V":
                    avail = [
                        {"contract_type": "MULTUP", "multiplier_range": [80, 200, 400, 600, 800], "default_stake": 2},
                        {"contract_type": "MULTDOWN", "multiplier_range": [80, 200, 400, 600, 800], "default_stake": 2},
                    ]
                elif sym == "frxEURUSD":
                    avail = [
                        {"contract_type": "MULTUP", "multiplier_range": [100, 200, 300, 500], "default_stake": 2},
                        {"contract_type": "MULTDOWN", "multiplier_range": [100, 200, 300, 500], "default_stake": 2},
                    ]
                else:
                    avail = [{"contract_type": "CALL"}]
                await ws.send_json({"req_id": rid, "contracts_for": {"available": avail}})
            elif data.get("proposal") == 1:
                await ws.send_json(
                    {
                        "req_id": rid,
                        "proposal": {
                            "id": "prop-1",
                            "ask_price": data["amount"],
                            "spot": 100.0,
                            "commission": 0.25,
                            "contract_details": {"minimum_stake": "1.00", "maximum_stake": "1000.00"},
                            "validation_params": {"stake": {"min": "1.00", "max": "500.00"}},
                        },
                    }
                )
        return ws

    app = web.Application()
    app.router.add_get("/ws", ws_handler)
    server = await start_app(app)

    discovered = await discover_multiplier_specs(f"{server.ws_url}/ws", pace_sec=0.0)
    assert currency_sent_in_contracts_for is False
    assert discovered["1HZ50V"].selected_mid_multiplier == 400
    assert discovered["1HZ50V"].min_stake == pytest.approx(1.0)
    assert discovered["1HZ50V"].max_stake == pytest.approx(500.0)
    assert discovered["1HZ50V"].stake_limits_source == "proposal"
    assert discovered["frxEURUSD"].selected_mid_multiplier == 200  # even -> lower middle
    assert discovered["RDBEAR"].multipliers_supported is False

    # Persist & reload case-insensitively
    store_path = tmp_path / "multiplier_specs.json"
    store = MultiplierSpecStore(store_path)
    store.specs = discovered
    store.save(confirmed_symbols={"1HZ50V", "FRXEURUSD"})
    assert store_path.is_file()

    store2 = MultiplierSpecStore(store_path)
    assert store2.load() == 3
    assert store2.get("FRXEURUSD") is not None
    assert store2.get("FRXEURUSD").symbol == "frxEURUSD"
    assert store2.get("frxeurusd").selected_mid_multiplier == 200

    matrix = format_multiplier_matrix(store2.specs, confirmed_symbols={"1HZ50V", "FRXEURUSD"})
    assert "v3 CONFIRMED Supported: 2/2" in matrix
    assert "RDBEAR" in matrix

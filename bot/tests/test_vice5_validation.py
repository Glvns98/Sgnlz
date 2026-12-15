"""Tests for the Mandatory 5-Gate Pre-Deployment Validation Protocol & Event-Driven Backtester."""

from __future__ import annotations

from bot.strategy.vice5_brain import PRESET_CONFIGS, Direction
from bot.validation.vice5_validator import (
    LiveSimulatorSlippageAudit,
    SimulatorFillRecord,
    compute_deflated_sharpe_ratio,
    generate_synthetic_vice5_sessions,
    load_bars_from_csv,
    run_five_gate_validation,
    run_vice5_backtest,
)


def test_deflated_sharpe_ratio_monotonicity() -> None:
    strong = [0.6, 0.9, -0.3, 1.4, 0.7, 1.1, -0.4, 0.8, 1.2, 0.5, 0.9, -0.2, 1.3, 0.8]
    weak = [0.1, -0.2, 0.05, -0.1, 0.02, -0.05, 0.08, -0.12, 0.03, -0.04, 0.01, -0.02]
    dsr_strong, sr_strong, _ = compute_deflated_sharpe_ratio(strong, num_trials=10)
    dsr_weak, sr_weak, _ = compute_deflated_sharpe_ratio(weak, num_trials=10)
    assert sr_strong > sr_weak
    assert dsr_strong > 0.75
    assert dsr_weak < 0.50


def test_backtest_and_five_gate_validation_on_regime_switching_sessions() -> None:
    cfg = PRESET_CONFIGS["US_EQUITY_SIP"]
    bars = generate_synthetic_vice5_sessions(cfg, n_sessions=60, seed=42)
    bt = run_vice5_backtest(cfg, bars, initial_equity=100_000.0)
    assert bt.trade_count >= 15
    assert bt.total_r > 0.0
    assert bt.profit_factor > 1.2
    assert len(bt.rejection_counts) > 0

    fills = [
        SimulatorFillRecord(
            symbol="NVDA",
            direction=Direction.LONG,
            theoretical_bar1_close=150.00,
            actual_fill_price=150.02,
            stop_distance=1.50,
            tick_size=0.01,
        )
        for _ in range(55)
    ]
    report = run_five_gate_validation(
        cfg,
        bars,
        initial_equity=100_000.0,
        mc_runs=120,
        seed=7,
        simulator_fills=fills,
    )
    payload = report.to_dict()
    assert len(report.gates) == 6
    assert payload["baseline"]["trades"] == bt.trade_count
    # On clean synthetic regime-switching data, all 5 historical gates + 50-fill audit pass
    for g in report.gates:
        assert g.passed is True, f"Gate {g.gate_number} ({g.name}) failed: {g.metrics}"
    assert report.all_passed is True


def test_live_simulator_slippage_audit_rejects_under_50_or_excessive_slippage() -> None:
    too_few = [
        SimulatorFillRecord("NQ", Direction.LONG, 20_000.0, 20_000.25, 25.0, 0.25)
        for _ in range(30)
    ]
    r_few = LiveSimulatorSlippageAudit.evaluate(too_few)
    assert r_few.passed is False
    assert r_few.metrics["fills"] == 30

    bad_slip = [
        SimulatorFillRecord("NQ", Direction.LONG, 20_000.0, 20_005.0, 25.0, 0.25)
        for _ in range(55)
    ]
    r_bad = LiveSimulatorSlippageAudit.evaluate(bad_slip)
    assert r_bad.passed is False
    assert r_bad.metrics["mean_slip_r"] == 0.2


def test_csv_loader_roundtrip(tmp_path) -> None:
    csv_path = tmp_path / "sample_5m.csv"
    csv_path.write_text(
        "timestamp_et,open,high,low,close,volume,estimated_rt_cost_price\n"
        "2026-12-15T09:35:00-05:00,100.0,101.0,99.5,100.8,1500,0.04\n"
        "2026-12-15T09:40:00-05:00,100.8,101.5,100.5,101.4,1800,0.04\n",
        encoding="utf-8",
    )
    bars = load_bars_from_csv(csv_path, PRESET_CONFIGS["US_EQUITY_SIP"])
    assert len(bars) == 2
    assert bars[0].slot_hhmm == "09:35"
    assert bars[1].close == 101.4
    assert bars[1].has_volume is True

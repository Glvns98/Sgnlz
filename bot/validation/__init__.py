"""Mandatory 5-Gate Pre-Deployment Validation Protocol & Event-Driven VICE-5 Backtester."""

from bot.validation.vice5_validator import (
    BacktestResult,
    BacktestTrade,
    FiveGateValidationReport,
    GateResult,
    LiveSimulatorSlippageAudit,
    SimulatorFillRecord,
    compute_deflated_sharpe_ratio,
    generate_synthetic_vice5_sessions,
    load_bars_from_csv,
    run_five_gate_validation,
    run_vice5_backtest,
)

__all__ = [
    "BacktestResult",
    "BacktestTrade",
    "FiveGateValidationReport",
    "GateResult",
    "LiveSimulatorSlippageAudit",
    "SimulatorFillRecord",
    "compute_deflated_sharpe_ratio",
    "generate_synthetic_vice5_sessions",
    "load_bars_from_csv",
    "run_five_gate_validation",
    "run_vice5_backtest",
]

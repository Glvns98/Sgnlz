"""Backward-compatible wrapper exporting DerivMultiplierExecutor as DerivLiveExecutionClient."""

from __future__ import annotations

from backend.execution.multiplier_executor import (
    DerivMultiplierExecutor,
    LiveExecutionDisabledError,
)

DerivLiveExecutionClient = DerivMultiplierExecutor

__all__ = ["DerivLiveExecutionClient", "DerivMultiplierExecutor", "LiveExecutionDisabledError"]

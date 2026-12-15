"""Structured JSONL decision observability & UTF-8 safe file/console logging."""

from __future__ import annotations

import json
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from bot.config.settings import LoggingSettings
from bot.core.models import utc_now
from bot.strategy.vice5_brain import SignalDecision


def configure_logging(settings: LoggingSettings) -> None:
    log_path = Path(settings.text_log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    Path(settings.json_log_path).parent.mkdir(parents=True, exist_ok=True)

    level = getattr(logging, settings.level.upper(), logging.INFO)
    root = logging.getLogger()
    root.setLevel(level)
    for h in list(root.handlers):
        root.removeHandler(h)

    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    fh = RotatingFileHandler(log_path, maxBytes=10 * 1024 * 1024, backupCount=2, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)

    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    root.addHandler(sh)


class DecisionAuditLogger:
    """Writes size-rotated structured JSONL observability records for every VICE-5 SignalDecision."""

    def __init__(
        self,
        json_log_path: str | Path = "logs/vice5_decisions.jsonl",
        *,
        max_bytes: int = 25 * 1024 * 1024,
        backup_count: int = 2,
    ) -> None:
        self.path = Path(json_log_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.max_bytes = max_bytes
        self.backup_count = backup_count

    def _rotate_if_needed(self) -> None:
        if self.max_bytes <= 0 or not self.path.exists():
            return
        try:
            if self.path.stat().st_size < self.max_bytes:
                return
        except OSError:
            return
        for idx in range(self.backup_count, 0, -1):
            src = self.path if idx == 1 else self.path.with_name(f"{self.path.name}.{idx - 1}")
            dst = self.path.with_name(f"{self.path.name}.{idx}")
            if src.exists():
                if dst.exists():
                    dst.unlink(missing_ok=True)
                src.replace(dst)

    def log_vice5_decision(
        self,
        decision: SignalDecision,
        *,
        trade_id: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        record: dict[str, Any] = {
            "recorded_at": utc_now().isoformat(),
            "timestamp_et": decision.timestamp_et,
            "symbol": decision.symbol,
            "state": decision.state.value,
            "action": decision.action.value,
            "direction": decision.direction.value,
            "limit_price": decision.limit_price,
            "stop_loss": decision.stop_loss,
            "qty": decision.qty,
            "reason_codes": list(decision.reason_codes),
            "diagnostics": dict(decision.diagnostics),
        }
        if trade_id:
            record["trade_id"] = trade_id
        if extra:
            record["extra"] = extra
        self._rotate_if_needed()
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, default=str) + "\n")

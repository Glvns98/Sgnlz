"""Structured JSON/console logging with correlation IDs and automatic secret redaction."""

from __future__ import annotations

import contextvars
import json
import logging
import re
import sys
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

correlation_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("correlation_id", default="-")

_REDACT_RE = re.compile(
    r"(?i)(token|secret|password|authorization|api[_-]?key|private[_-]?key)(\s*[:=]\s*|\s+Bearer\s+)([^\s\"',;]+)"
)
_KNOWN_TOK_RE = re.compile(r"\b(xox[baprs]-[A-Za-z0-9-]+|pat_[A-Za-z0-9_-]{8,})\b")


def redact_secrets(text: str) -> str:
    cleaned = _REDACT_RE.sub(r"\1\2[REDACTED]", text)
    return _KNOWN_TOK_RE.sub("[REDACTED]", cleaned)


class SecretRedactionFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            redacted = redact_secrets(msg)
            if redacted != msg:
                record.msg = redacted
                record.args = ()
        except Exception:
            pass
        return True


class JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "correlation_id": correlation_id_var.get(),
            "message": redact_secrets(record.getMessage()),
        }
        if record.exc_info:
            payload["exception"] = redact_secrets(self.formatException(record.exc_info))
        return json.dumps(payload)


class ConsoleLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created, tz=UTC).strftime("%Y-%m-%d %H:%M:%S")
        cid = correlation_id_var.get()
        msg = redact_secrets(record.getMessage())
        return f"{ts} | {record.levelname:<7} | {record.name:<28} | {cid:<10} | {msg}"


def configure_logging(
    level: str = "INFO",
    json_log_path: str = "logs/pirate_amts.jsonl",
    text_log_path: str = "logs/pirate_amts.log",
) -> None:
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    root.handlers.clear()

    redact_filter = SecretRedactionFilter()

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(ConsoleLogFormatter())
    console.addFilter(redact_filter)
    root.addHandler(console)

    for path_str, fmt in ((json_log_path, JsonLogFormatter()), (text_log_path, ConsoleLogFormatter())):
        if not path_str:
            continue
        try:
            p = Path(path_str)
            p.parent.mkdir(parents=True, exist_ok=True)
            fh = RotatingFileHandler(
                p, maxBytes=10 * 1024 * 1024, backupCount=3, encoding="utf-8"
            )
            fh.setFormatter(fmt)
            fh.addFilter(redact_filter)
            root.addHandler(fh)
        except OSError:
            pass

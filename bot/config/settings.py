"""Centralized YAML + environment configuration for the VICE-5 bot & notification surfaces."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field, model_validator

from bot.core.enums import AlertPriority, OperatingMode

_ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _interpolate_env(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _interpolate_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_interpolate_env(item) for item in value]
    if isinstance(value, str):
        matches = _ENV_PATTERN.fullmatch(value.strip())
        if matches:
            env_val = os.environ.get(matches.group(1))
            return env_val if env_val != "" else None

        def _replace(match: re.Match[str]) -> str:
            return os.environ.get(match.group(1), "")

        return _ENV_PATTERN.sub(_replace, value)
    return value


class DerivSettings(BaseModel):
    """Deriv WebSocket v1 transport & market-data hydration parameters."""

    app_id: str | None = None
    token: str | None = None
    endpoint: str = "wss://api.derivws.com/trading/v1/options/ws/public"
    rest_base_url: str = "https://api.derivws.com/trading/v1/options"
    discover_all_symbols: bool = True
    timeframe_sec: int = Field(default=60, ge=60)
    poll_interval_sec: float = Field(default=10.0, ge=1.0)
    symbol_refresh_sec: float = Field(default=3600.0, ge=60.0)
    ping_interval_sec: float = Field(default=25.0, ge=5.0)
    reconnect_base_sec: float = Field(default=2.0, ge=0.5)
    reconnect_max_sec: float = Field(default=60.0, ge=5.0)
    max_requests_per_sec: float = Field(default=3.0, ge=0.5, le=20.0)
    history_candles: int = Field(default=1500, ge=60, le=5000)

    @property
    def ws_url(self) -> str:
        base = self.endpoint.strip()
        if "api.derivws.com/trading/v1" in base:
            return base
        if self.app_id and "app_id=" not in base:
            sep = "&" if "?" in base else "?"
            return f"{base}{sep}app_id={self.app_id}"
        return base


class Vice5Settings(BaseModel):
    """VICE-5 FSM engine & calibration parameters."""

    account_equity: float = Field(default=10_000.0, gt=0.0)
    risk_pct_per_trade: float = Field(default=0.0075, gt=0.0, le=0.05)
    daily_loss_limit_r: float = Field(default=2.5, gt=0.0)
    enforce_daily_loss_halt: bool = True
    release_all_valid_signals: bool = True
    allow_ohlc_volume_fallback: bool = True
    require_atr_above_20d_median: bool = False
    calendar_path: str | None = None
    news_blackout_minutes: int = Field(default=5, ge=0, le=60)
    positive_gamma_pin_symbols: list[str] = Field(default_factory=list)
    rejection_audit_summary_every_sweeps: int = Field(default=30, ge=1)


class StorageSettings(BaseModel):
    """SQLite persistence settings for decisions, signals, positions, trades, and Noise Area cache."""

    backend: Literal["sqlite"] = "sqlite"
    sqlite_path: str = "data/vice5_bot.db"


class LoggingSettings(BaseModel):
    """Structured JSONL decision audit log and human-readable text log configuration."""

    level: str = "INFO"
    json_log_path: str = "logs/vice5_decisions.jsonl"
    text_log_path: str = "logs/vice5_engine.log"


class ManagementSettings(BaseModel):
    """Display-milestone R-multiple thresholds used when formatting notification cards."""

    breakeven_trigger_r: float = Field(default=0.50, gt=0.0)
    breakeven_buffer_r: float = Field(default=0.05, ge=0.0)
    profit_lock_trigger_r: float = Field(default=1.00, gt=0.0)
    profit_lock_floor_r: float = Field(default=0.45, gt=0.0)
    strong_profit_trigger_r: float = Field(default=1.50, gt=0.0)
    strong_profit_floor_r: float = Field(default=0.85, gt=0.0)
    runner_trigger_r: float = Field(default=2.00, gt=0.0)


class NotificationSettings(BaseModel):
    slack_enabled: bool = False
    slack_bot_token: str | None = None
    slack_channel: str | None = None
    slack_webhook_url: str | None = None
    gchat_enabled: bool = False
    gchat_api_base_url: str = "https://chat.googleapis.com/v1"
    gchat_service_account_file: str | None = None
    gchat_service_account_json: str | None = None
    gchat_space: str | None = None
    gchat_spaces: dict[str, str] = Field(default_factory=dict)
    gchat_spaces_json: str | None = None
    gchat_webhook_url: str | None = None
    gchat_channel_webhooks: dict[str, str] = Field(default_factory=dict)
    gchat_channel_webhooks_json: str | None = None
    gchat_delivery_mode: Literal["api_first", "webhook_first", "api_only", "webhook_only"] = "api_first"
    reddit_enabled: bool = False
    reddit_subreddit: str | None = None
    reddit_client_id: str | None = None
    reddit_client_secret: str | None = None
    reddit_username: str | None = None
    reddit_password: str | None = None
    reddit_outbox_dir: str = "outbox/reddit"
    release_all_valid_signals: bool = True
    max_signals_per_sweep: int = Field(default=10000, ge=1)
    send_market_pulses: bool = False
    send_unentered_analysis_signals: bool = False
    min_stop_change_r_for_alert: float = Field(default=0.25, ge=0.0)
    min_tighten_change_r_for_alert: float = Field(default=0.10, ge=0.0)
    min_slack_priority: AlertPriority = AlertPriority.NOTICE
    min_gchat_priority: AlertPriority = AlertPriority.NOTICE
    min_reddit_priority: AlertPriority = AlertPriority.NOTICE
    broadcast_management_updates: bool = True
    notify_thesis_warnings: bool = True
    thesis_warning_escalation_only: bool = True
    drawdown_warning_levels_r: list[float] = Field(default_factory=lambda: [-0.50, -0.75])
    thesis_warning_cooldown_bars: int = Field(default=2, ge=1)
    slack_alert_mention: str | None = None
    gchat_alert_mention: str | None = None
    gchat_signal_mention: str | None = None
    gchat_mention_on_updates: bool = False
    gchat_strict_thread_replies: bool = True
    reddit_alert_mention: str | None = None

    @model_validator(mode="after")
    def _parse_gchat_json_maps(self) -> NotificationSettings:
        for json_field, target_field, label in (
            ("gchat_spaces_json", "gchat_spaces", "space"),
            ("gchat_channel_webhooks_json", "gchat_channel_webhooks", "webhook URL"),
        ):
            raw = (getattr(self, json_field) or "").strip()
            if not raw:
                continue
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid {json_field}: {exc}") from exc
            if not isinstance(parsed, dict):
                raise ValueError(f"{json_field} must be a JSON object mapping channel -> {label}")
            merged = dict(getattr(self, target_field))
            for k, v in parsed.items():
                if v is not None and str(v).strip():
                    merged[str(k)] = str(v).strip()
            setattr(self, target_field, merged)
        return self


class SymbolProfile(BaseModel):
    """Instrument calibration, friction, and notification routing metadata."""

    symbol: str
    enabled: bool = True
    description: str = ""
    market: str = "synthetic_index"
    submarket: str = "random_index"
    exchange_is_open: bool = True
    primary_timeframe: int = Field(default=60, ge=60)
    multiplier: float = Field(default=50.0, gt=0.0)
    atr_stop_multiple: float = Field(default=1.50, gt=0.5, le=10.0)
    scalp_take_profit_r: float = Field(default=1.50, gt=0.3, le=10.0)
    spread_bps: float = Field(default=2.0, ge=0.0)
    slippage_bps: float = Field(default=0.5, ge=0.0)
    tick_size: float | None = Field(default=None, gt=0.0)
    point_value: float | None = Field(default=None, gt=0.0)
    qty_step: float | None = Field(default=None, gt=0.0)
    asset_class: str | None = None
    exit_mode: str | None = None
    maker_only_entry: bool | None = None
    min_atr_pct_price: float | None = None
    slack_channel: str | None = None
    gchat_space: str | None = None
    gchat_channel_key: str | None = None
    reddit_flair: str = "📈 #volatility-indices"


class EngineSettings(BaseModel):
    """Unified configuration container for VICE-5 Engine & Slack/Google Chat/Reddit bots."""

    mode: OperatingMode = OperatingMode.ANALYSIS_ONLY
    deriv: DerivSettings = Field(default_factory=DerivSettings)
    vice5: Vice5Settings = Field(default_factory=Vice5Settings)
    storage: StorageSettings = Field(default_factory=StorageSettings)
    logging: LoggingSettings = Field(default_factory=LoggingSettings)
    management: ManagementSettings = Field(default_factory=ManagementSettings)
    notifications: NotificationSettings = Field(default_factory=NotificationSettings)
    symbols: dict[str, SymbolProfile] = Field(default_factory=dict)
    config_version: str = ""


def load_settings(
    settings_path: str | Path = "config/settings.yaml",
    env_file: str | Path | None = ".env",
    symbols_path: str | Path | None = None,
) -> EngineSettings:
    """Load YAML configuration, interpolate env secrets, and compute deterministic config hash."""
    if env_file is not None and Path(env_file).exists():
        load_dotenv(env_file, override=False)

    settings_data: dict[str, Any] = {}
    s_path = Path(settings_path)
    if s_path.exists():
        raw = yaml.safe_load(s_path.read_text(encoding="utf-8")) or {}
        interpolated = _interpolate_env(raw)
        if isinstance(interpolated, dict):
            for key in (
                "mode",
                "deriv",
                "vice5",
                "storage",
                "logging",
                "management",
                "notifications",
                "symbols",
            ):
                if key in interpolated:
                    settings_data[key] = interpolated[key]

    if symbols_path is not None and Path(symbols_path).exists():
        raw_syms = yaml.safe_load(Path(symbols_path).read_text(encoding="utf-8")) or {}
        interp_syms = _interpolate_env(raw_syms)
        if isinstance(interp_syms, dict):
            sym_map = interp_syms.get("symbols", interp_syms)
            if isinstance(sym_map, dict):
                merged_syms = dict(settings_data.get("symbols") or {})
                for sym, cfg in sym_map.items():
                    if isinstance(cfg, dict):
                        item = dict(cfg)
                        item.setdefault("symbol", sym)
                        merged_syms[sym] = item
                settings_data["symbols"] = merged_syms

    settings = EngineSettings(**settings_data)

    # Railway persistent volume auto-resolution (/data): keep SQLite, Noise Area cache,
    # open trade thread IDs, decision audit logs & Reddit previews durable across redeploys.
    vol_mount = (os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or "").strip()
    if vol_mount:
        mount = Path(vol_mount)
        if settings.storage.sqlite_path == "data/vice5_bot.db":
            settings.storage.sqlite_path = str(mount / "vice5_bot.db")
        if settings.logging.json_log_path == "logs/vice5_decisions.jsonl":
            settings.logging.json_log_path = str(mount / "logs" / "vice5_decisions.jsonl")
        if settings.logging.text_log_path == "logs/vice5_engine.log":
            settings.logging.text_log_path = str(mount / "logs" / "vice5_engine.log")
        if settings.notifications.reddit_outbox_dir == "outbox/reddit":
            settings.notifications.reddit_outbox_dir = str(mount / "outbox" / "reddit")

    # Respect SLACK_SIGNAL_CHANNEL env override when configured
    env_slack_ch = (os.environ.get("SLACK_SIGNAL_CHANNEL") or "").strip()
    if env_slack_ch and not settings.notifications.slack_channel:
        settings.notifications.slack_channel = env_slack_ch

    # Compute deterministic config version excluding secret tokens
    safe_dump = settings.model_dump(
        mode="json",
        exclude={
            "deriv": {"token"},
            "notifications": {
                "slack_bot_token",
                "slack_webhook_url",
                "gchat_service_account_file",
                "gchat_service_account_json",
                "gchat_webhook_url",
                "gchat_channel_webhooks",
                "gchat_channel_webhooks_json",
                "reddit_client_secret",
                "reddit_password",
            },
        },
    )
    digest = hashlib.sha256(
        json.dumps(safe_dump, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()[:12]
    settings.config_version = digest
    return settings

"""Unified configuration loader for the headless Pirate AMTS v6 robot."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field

from backend.core.enums import AlertPriority, ExecutionMode, TradingMode

_ENV_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _expand_env(value: Any) -> Any:
    if isinstance(value, str):
        return _ENV_VAR_RE.sub(lambda m: os.getenv(m.group(1), ""), value)
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    return value


def _load_discord_metadata(path: Path) -> tuple[str, str]:
    app_id = ""
    pub_key = ""
    try:
        if path.is_file():
            for line in path.read_text(encoding="utf-8").splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    kl = k.strip().lower()
                    if kl == "application_id":
                        app_id = v.strip()
                    elif kl == "public_key":
                        pub_key = v.strip()
    except OSError:
        pass
    return app_id, pub_key


def _parse_json_dict(raw: str) -> dict[str, str]:
    if not raw or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return {str(k).lower(): str(v) for k, v in parsed.items() if v}
    except json.JSONDecodeError:
        pass
    return {}


class DerivSettings(BaseModel):
    ws_public_url: str = "wss://api.derivws.com/trading/v1/options/ws/public"
    ws_trading_url: str = ""
    rest_base_url: str = "https://api.derivws.com"
    api_token: str = ""
    app_id: str = ""
    account_id: str = ""
    account_type: str = "demo"
    currency: str = "USD"
    multiplier: int = 100
    custom_symbols: str = ""
    only_positive_profiles: bool = True
    max_symbols: int = 150
    ws_pool_size: int = 5
    history_bars: int = 1000
    engine_max_candles: int = 300
    engine_max_htf_candles: int = 120
    subscribe_global_pace_sec: float = 0.25
    resubscribe_interval_sec: float = 120.0
    rediscovery_interval_sec: float = 1800.0
    ping_interval_sec: float = 25.0
    reconnect_base_sec: float = 2.0
    reconnect_max_sec: float = 60.0
    stale_feed_sec: float = 180.0


class StorageSettings(BaseModel):
    backend: str = "sqlite"
    sqlite_path: str = "bot/Pirate/amts_v6_multi_trades.db"
    backup_dir: str = "data/backups"
    postgres_dsn: str = ""


class ExecutionSettings(BaseModel):
    mode: ExecutionMode = ExecutionMode.SIGNAL_AND_PAPER
    trading_mode: TradingMode = TradingMode.PAPER
    live_execution_authorized: bool = False
    trade_only_confirmed_v3: bool = True
    position_stake_usd: float = 10.0
    base_stake_usd: float = 10.0
    stake_balance_pct: float = 0.0
    max_daily_loss_usd: float = 0.0
    max_concurrent_positions: int = 0
    max_concurrent_contracts: int = 0
    restore_open_positions: bool = True
    hard_take_profit_enabled: bool = False
    mtm_persist_interval_sec: float = 15.0
    min_multiplier_rr_ratio: float = 1.0
    execute_tier_b_live: bool = False
    multiplier_specs_path: str = "config/symbol_profiles/multiplier_specs.json"
    multiplier_sync_on_startup: bool = True
    multiplier_sync_max_age_hours: float = 24.0

    def model_post_init(self, __context: Any) -> None:
        fields_set = self.model_fields_set
        if "trading_mode" in fields_set and "mode" not in fields_set:
            if self.trading_mode == TradingMode.DEMO:
                self.mode = ExecutionMode.DERIV_MULTIPLIER_DEMO
            elif self.trading_mode == TradingMode.LIVE:
                self.mode = ExecutionMode.DERIV_MULTIPLIER_LIVE
            elif self.mode in (
                ExecutionMode.DERIV_MULTIPLIER_DEMO,
                ExecutionMode.DERIV_MULTIPLIER_LIVE,
            ):
                self.mode = ExecutionMode.SIGNAL_AND_PAPER
        elif "mode" in fields_set and "trading_mode" not in fields_set:
            if self.mode == ExecutionMode.DERIV_MULTIPLIER_DEMO:
                self.trading_mode = TradingMode.DEMO
            elif self.mode == ExecutionMode.DERIV_MULTIPLIER_LIVE:
                self.trading_mode = TradingMode.LIVE
            else:
                self.trading_mode = TradingMode.PAPER
        elif self.mode == ExecutionMode.DERIV_MULTIPLIER_LIVE and self.trading_mode == TradingMode.PAPER:
            self.trading_mode = TradingMode.LIVE
        elif self.mode == ExecutionMode.DERIV_MULTIPLIER_DEMO and self.trading_mode == TradingMode.PAPER:
            self.trading_mode = TradingMode.DEMO

        if "base_stake_usd" in fields_set and "position_stake_usd" not in fields_set:
            self.position_stake_usd = self.base_stake_usd
        elif "position_stake_usd" in fields_set and "base_stake_usd" not in fields_set:
            self.base_stake_usd = self.position_stake_usd


class NotificationSettings(BaseModel):
    discord_enabled: bool = True
    discord_bot_token: str = ""
    discord_webhook: str = ""
    discord_application_id: str = ""
    discord_public_key: str = ""
    discord_guild_id: str = ""
    discord_default_channel_id: str = ""
    discord_channel_map: dict[str, str] = Field(default_factory=dict)
    discord_min_pace_sec: float = 0.55

    slack_enabled: bool = True
    slack_bot_token: str = ""
    slack_app_token: str = ""
    slack_channel: str = ""
    slack_webhook_url: str = ""
    slack_alert_mention: str = ""
    min_slack_priority: AlertPriority = AlertPriority.NORMAL

    gchat_enabled: bool = True
    gchat_api_base_url: str = "https://chat.googleapis.com/v1"
    gchat_service_account_file: str = ""
    gchat_service_account_json: str = ""
    gchat_space: str = ""
    gchat_spaces: dict[str, str] = Field(default_factory=dict)
    gchat_webhook_url: str = ""
    gchat_channel_webhooks: dict[str, str] = Field(default_factory=dict)
    gchat_delivery_mode: str = "api_first"
    gchat_alert_mention: str = ""
    gchat_signal_mention: str = ""
    gchat_strict_thread_replies: bool = True
    min_gchat_priority: AlertPriority = AlertPriority.NORMAL

    reddit_enabled: bool = True
    reddit_subreddit: str = ""
    reddit_client_id: str = ""
    reddit_client_secret: str = ""
    reddit_username: str = ""
    reddit_password: str = ""
    reddit_outbox_dir: str = "outbox/reddit"
    reddit_alert_mention: str = ""
    min_reddit_priority: AlertPriority = AlertPriority.NORMAL

    min_priority: AlertPriority = AlertPriority.NORMAL
    max_retries: int = 4
    base_backoff_sec: float = 2.0
    cooldown_sec: float = 30.0
    portfolio_summary_interval_sec: int = 3600
    daily_recap_utc_hour: int = 0
    worker_poll_sec: float = 0.5
    startup_verify_broadcast: bool = False
    startup_verify_once: bool = True
    startup_verify_delay_sec: float = 8.0


class BridgeSettings(BaseModel):
    """Minimal headless HTTP bridge for health probes & Devvit community sync."""

    enabled: bool = True
    host: str = "127.0.0.1"
    port: int = 8080
    api_bridge_token: str = ""
    rate_limit_rpm: int = 180


class TerminalSettings(BaseModel):
    summary_interval_sec: int = 60
    enable_interactive_cli: bool = True


class LoggingSettings(BaseModel):
    level: str = "INFO"
    json_log_path: str = "logs/pirate_amts.jsonl"
    text_log_path: str = "logs/pirate_amts.log"


class AppSettings(BaseModel):
    app_env: str = "development"
    active_profile: str = ""
    symbol_profile_dir: str = "config/symbol_profiles"
    deriv: DerivSettings = Field(default_factory=DerivSettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)
    execution: ExecutionSettings = Field(default_factory=ExecutionSettings)
    notifications: NotificationSettings = Field(default_factory=NotificationSettings)
    bridge: BridgeSettings = Field(default_factory=BridgeSettings)
    terminal: TerminalSettings = Field(default_factory=TerminalSettings)
    logging: LoggingSettings = Field(default_factory=LoggingSettings)

    def validate_startup(self) -> list[str]:
        errors: list[str] = []
        if not self.deriv.ws_public_url.startswith(("wss://", "ws://")):
            errors.append("DERIV_WS_PUBLIC_URL must start with wss:// or ws://")
        if self.deriv.max_symbols < 1:
            errors.append("MAX_SYMBOLS must be >= 1")
        if self.deriv.ws_pool_size < 1:
            errors.append("WS_POOL_SIZE must be >= 1")
        if self.deriv.engine_max_candles < 100:
            errors.append("ENGINE_MAX_CANDLES must be >= 100")
        if self.deriv.engine_max_htf_candles < 100:
            errors.append("ENGINE_MAX_HTF_CANDLES must be >= 100")
        if self.execution.position_stake_usd <= 0:
            errors.append("POSITION_STAKE_USD must be > 0")
        if self.execution.base_stake_usd <= 0:
            errors.append("BASE_STAKE_USD must be > 0")
        if not (0.0 <= self.execution.stake_balance_pct <= 25.0):
            errors.append("STAKE_BALANCE_PCT must be between 0.0 and 25.0")
        if self.execution.max_daily_loss_usd < 0:
            errors.append("MAX_DAILY_LOSS_USD must be >= 0 (0 = disabled)")
        if self.execution.max_concurrent_positions < 0:
            errors.append("MAX_CONCURRENT_POSITIONS must be >= 0 (0 = unlimited)")
        if self.execution.max_concurrent_contracts < 0:
            errors.append("MAX_CONCURRENT_CONTRACTS must be >= 0 (0 = unlimited)")
        if self.execution.min_multiplier_rr_ratio < 0.0:
            errors.append("MIN_MULTIPLIER_RR_RATIO must be >= 0.0")
        if not (0 <= self.notifications.daily_recap_utc_hour <= 23):
            errors.append("DAILY_RECAP_UTC_HOUR must be between 0 and 23")
        if (
            self.execution.trading_mode == TradingMode.DEMO
            or self.execution.mode == ExecutionMode.DERIV_MULTIPLIER_DEMO
        ):
            if not self.deriv.api_token:
                errors.append("DERIV_API_TOKEN is required for TRADING_MODE=DEMO.")
            if self.deriv.api_token.startswith("pat_") and not self.deriv.app_id:
                errors.append("DERIV_APP_ID is required when using a Deriv PAT.")
            if self.deriv.account_type.lower() != "demo":
                errors.append("DERIV_ACCOUNT_TYPE must be 'demo' when TRADING_MODE=DEMO.")
        if (
            self.execution.trading_mode == TradingMode.LIVE
            or self.execution.mode == ExecutionMode.DERIV_MULTIPLIER_LIVE
        ):
            if not self.execution.live_execution_authorized:
                errors.append(
                    "LIVE_EXECUTION_AUTHORIZED must be 'true' to enable DERIV_MULTIPLIER_LIVE / TRADING_MODE=LIVE."
                )
            if not self.deriv.api_token:
                errors.append("DERIV_API_TOKEN is required for DERIV_MULTIPLIER_LIVE.")
            if self.deriv.api_token.startswith("pat_") and not self.deriv.app_id:
                errors.append("DERIV_APP_ID is required when using a Deriv PAT.")
        if self.notifications.discord_webhook and not self.notifications.discord_webhook.startswith(
            ("https://discord.com/api/webhooks/", "https://discordapp.com/api/webhooks/")
        ):
            errors.append("DISCORD_WEBHOOK must be a valid Discord HTTPS webhook URL.")
        return errors


def _parse_priority(raw: str | None, default: AlertPriority) -> AlertPriority:
    if not raw:
        return default
    name = raw.strip().upper()
    if name == "NOTICE":
        return AlertPriority.NORMAL
    if name == "WARNING":
        return AlertPriority.HIGH
    if name == "EMERGENCY":
        return AlertPriority.CRITICAL
    try:
        return AlertPriority[name]
    except KeyError:
        return default


def load_settings(
    *,
    env_file: str | Path = ".env",
    yaml_file: str | Path = "config/settings.yaml",
    discord_txt: str | Path = "bot/Pirate/Discord.txt",
) -> AppSettings:
    """Load unified headless robot settings from .env, YAML, and Discord.txt metadata."""
    if Path(env_file).is_file():
        load_dotenv(env_file, override=False)

    raw_yaml: dict[str, Any] = {}
    yp = Path(yaml_file)
    if yp.is_file():
        loaded = yaml.safe_load(yp.read_text(encoding="utf-8")) or {}
        if isinstance(loaded, dict):
            raw_yaml = _expand_env(loaded)

    d_app_id, d_pub_key = _load_discord_metadata(Path(discord_txt))
    yn = raw_yaml.get("notifications", {}) if isinstance(raw_yaml.get("notifications"), dict) else {}
    yd = raw_yaml.get("deriv", {}) if isinstance(raw_yaml.get("deriv"), dict) else {}
    ys = raw_yaml.get("storage", {}) if isinstance(raw_yaml.get("storage"), dict) else {}
    yl = raw_yaml.get("logging", {}) if isinstance(raw_yaml.get("logging"), dict) else {}

    def _bool(env_key: str, fallback: bool) -> bool:
        val = os.getenv(env_key)
        if val is None:
            return fallback
        return val.strip().lower() in ("1", "true", "yes", "on")

    exec_mode_raw = os.getenv("EXECUTION_MODE", "SIGNAL_AND_PAPER").strip().upper()
    trading_mode_env = os.getenv("TRADING_MODE", "").strip().upper()
    if trading_mode_env in ("PAPER", "DEMO", "LIVE"):
        trading_mode = TradingMode(trading_mode_env)
        if trading_mode == TradingMode.DEMO:
            exec_mode = ExecutionMode.DERIV_MULTIPLIER_DEMO
        elif trading_mode == TradingMode.LIVE:
            exec_mode = ExecutionMode.DERIV_MULTIPLIER_LIVE
        elif exec_mode_raw == ExecutionMode.SIGNAL_ONLY.value:
            exec_mode = ExecutionMode.SIGNAL_ONLY
        else:
            exec_mode = ExecutionMode.SIGNAL_AND_PAPER
    elif exec_mode_raw == ExecutionMode.DERIV_MULTIPLIER_LIVE.value:
        exec_mode = ExecutionMode.DERIV_MULTIPLIER_LIVE
        trading_mode = TradingMode.LIVE
    elif exec_mode_raw == ExecutionMode.DERIV_MULTIPLIER_DEMO.value:
        exec_mode = ExecutionMode.DERIV_MULTIPLIER_DEMO
        trading_mode = TradingMode.DEMO
    elif exec_mode_raw == ExecutionMode.SIGNAL_ONLY.value:
        exec_mode = ExecutionMode.SIGNAL_ONLY
        trading_mode = TradingMode.PAPER
    else:
        exec_mode = ExecutionMode.SIGNAL_AND_PAPER
        trading_mode = TradingMode.PAPER

    account_type_env = os.getenv("DERIV_ACCOUNT_TYPE", "demo").strip().lower()
    if trading_mode == TradingMode.DEMO:
        account_type_env = "demo"
    elif trading_mode == TradingMode.LIVE:
        account_type_env = "real"

    base_stake = float(
        os.getenv("BASE_STAKE_USD") or os.getenv("POSITION_STAKE_USD") or "10.0"
    )

    return AppSettings(
        app_env=os.getenv("APP_ENV", "development").strip(),
        active_profile=os.getenv("ACTIVE_PROFILE", "").strip(),
        symbol_profile_dir=os.getenv("SYMBOL_PROFILE_DIR", "config/symbol_profiles").strip(),
        deriv=DerivSettings(
            ws_public_url=os.getenv(
                "DERIV_WS_PUBLIC_URL",
                yd.get("endpoint", "wss://api.derivws.com/trading/v1/options/ws/public"),
            ).strip(),
            ws_trading_url=os.getenv("DERIV_WS_TRADING_URL", "").strip(),
            rest_base_url=os.getenv("DERIV_REST_BASE_URL", "https://api.derivws.com").strip(),
            api_token=os.getenv("DERIV_API_TOKEN", yd.get("token", "")).strip(),
            app_id=os.getenv("DERIV_APP_ID", yd.get("app_id", "")).strip(),
            account_id=os.getenv("DERIV_ACCOUNT_ID", "").strip(),
            account_type=account_type_env,
            currency=os.getenv("DERIV_CURRENCY", "USD").strip().upper(),
            multiplier=int(os.getenv("DERIV_MULTIPLIER", "100")),
            custom_symbols=os.getenv("DERIV_SYMBOLS", "").strip(),
            only_positive_profiles=_bool("ONLY_POSITIVE_PROFILES", True),
            max_symbols=int(os.getenv("MAX_SYMBOLS", "150")),
            ws_pool_size=int(os.getenv("WS_POOL_SIZE", "5")),
            history_bars=int(os.getenv("HISTORY_BARS", "1000")),
            engine_max_candles=int(os.getenv("ENGINE_MAX_CANDLES", "300")),
            engine_max_htf_candles=int(os.getenv("ENGINE_MAX_HTF_CANDLES", "120")),
            subscribe_global_pace_sec=float(os.getenv("SUBSCRIBE_GLOBAL_PACE_SEC", "0.25")),
            resubscribe_interval_sec=float(os.getenv("RESUBSCRIBE_INTERVAL_SEC", "120.0")),
            rediscovery_interval_sec=float(os.getenv("REDISCOVERY_INTERVAL_SEC", "1800.0")),
            ping_interval_sec=float(os.getenv("PING_INTERVAL_SEC", str(yd.get("ping_interval_sec", 25.0)))),
            reconnect_base_sec=float(yd.get("reconnect_base_sec", 2.0)),
            reconnect_max_sec=float(yd.get("reconnect_max_sec", 60.0)),
            stale_feed_sec=float(os.getenv("STALE_FEED_SEC", "180.0")),
        ),
        storage=StorageSettings(
            backend=os.getenv("STORAGE_BACKEND", ys.get("backend", "sqlite")).strip().lower(),
            sqlite_path=os.getenv(
                "SQLITE_DB_PATH",
                os.getenv("DB_PATH", "bot/Pirate/amts_v6_multi_trades.db"),
            ).strip(),
            backup_dir=os.getenv("BACKUP_DIR", "data/backups").strip(),
            postgres_dsn=os.getenv("POSTGRES_DSN", "").strip(),
        ),
        execution=ExecutionSettings(
            mode=exec_mode,
            trading_mode=trading_mode,
            live_execution_authorized=_bool("LIVE_EXECUTION_AUTHORIZED", False),
            trade_only_confirmed_v3=_bool("TRADE_ONLY_CONFIRMED_V3", True),
            position_stake_usd=base_stake,
            base_stake_usd=base_stake,
            stake_balance_pct=float(os.getenv("STAKE_BALANCE_PCT", "0.0")),
            max_daily_loss_usd=float(os.getenv("MAX_DAILY_LOSS_USD", "0.0")),
            max_concurrent_positions=int(os.getenv("MAX_CONCURRENT_POSITIONS", "0")),
            max_concurrent_contracts=int(os.getenv("MAX_CONCURRENT_CONTRACTS", "0")),
            restore_open_positions=_bool("RESTORE_OPEN_POSITIONS", True),
            hard_take_profit_enabled=_bool("HARD_TAKE_PROFIT_ENABLED", False),
            min_multiplier_rr_ratio=float(os.getenv("MIN_MULTIPLIER_RR_RATIO", "1.0")),
            execute_tier_b_live=_bool("EXECUTE_TIER_B_LIVE", False),
            multiplier_specs_path=os.getenv(
                "MULTIPLIER_SPECS_PATH", "config/symbol_profiles/multiplier_specs.json"
            ).strip(),
            multiplier_sync_on_startup=_bool("MULTIPLIER_SYNC_ON_STARTUP", True),
            multiplier_sync_max_age_hours=float(os.getenv("MULTIPLIER_SYNC_MAX_AGE_HOURS", "24.0")),
        ),
        notifications=NotificationSettings(
            discord_enabled=_bool("DISCORD_ENABLED", True),
            discord_bot_token=os.getenv("DISCORD_BOT_TOKEN", "").strip(),
            discord_webhook=os.getenv("DISCORD_WEBHOOK", "").strip(),
            discord_application_id=os.getenv("DISCORD_APPLICATION_ID", d_app_id).strip(),
            discord_public_key=os.getenv("DISCORD_PUBLIC_KEY", d_pub_key).strip(),
            discord_guild_id=os.getenv("DISCORD_GUILD_ID", "").strip(),
            discord_default_channel_id=os.getenv("DISCORD_DEFAULT_CHANNEL_ID", "").strip(),
            discord_channel_map=_parse_json_dict(os.getenv("DISCORD_CHANNEL_MAP", "")),
            discord_min_pace_sec=float(os.getenv("DISCORD_MIN_PACE_SEC", "0.55")),
            slack_enabled=_bool("SLACK_ENABLED", bool(yn.get("slack_enabled", True))),
            slack_bot_token=os.getenv("SLACK_BOT_TOKEN", str(yn.get("slack_bot_token") or "")).strip(),
            slack_app_token=os.getenv("SLACK_APP_TOKEN", "").strip(),
            slack_channel=os.getenv("SLACK_CHANNEL", str(yn.get("slack_channel") or "")).strip(),
            slack_webhook_url=os.getenv("SLACK_WEBHOOK_URL", str(yn.get("slack_webhook_url") or "")).strip(),
            slack_alert_mention=os.getenv("SLACK_ALERT_MENTION", str(yn.get("slack_alert_mention") or "")).strip(),
            min_slack_priority=_parse_priority(
                os.getenv("MIN_SLACK_PRIORITY", str(yn.get("min_slack_priority") or "")),
                AlertPriority.NORMAL,
            ),
            gchat_enabled=_bool("GOOGLE_CHAT_ENABLED", bool(yn.get("gchat_enabled", True))),
            gchat_api_base_url=str(yn.get("gchat_api_base_url") or "https://chat.googleapis.com/v1"),
            gchat_service_account_file=os.getenv(
                "GOOGLE_CHAT_SERVICE_ACCOUNT_FILE",
                str(yn.get("gchat_service_account_file") or ""),
            ).strip(),
            gchat_service_account_json=os.getenv(
                "GOOGLE_CHAT_SERVICE_ACCOUNT_JSON",
                str(yn.get("gchat_service_account_json") or ""),
            ).strip(),
            gchat_space=os.getenv("GOOGLE_CHAT_SPACE", str(yn.get("gchat_space") or "")).strip(),
            gchat_spaces=_parse_json_dict(
                os.getenv("GOOGLE_CHAT_SPACES_JSON", str(yn.get("gchat_spaces_json") or ""))
            ),
            gchat_webhook_url=os.getenv(
                "GOOGLE_CHAT_WEBHOOK_URL",
                str(yn.get("gchat_webhook_url") or ""),
            ).strip(),
            gchat_channel_webhooks=_parse_json_dict(
                os.getenv("GOOGLE_CHAT_WEBHOOKS_JSON", str(yn.get("gchat_channel_webhooks_json") or ""))
            ),
            gchat_delivery_mode=os.getenv(
                "GOOGLE_CHAT_DELIVERY_MODE",
                str(yn.get("gchat_delivery_mode") or "api_first"),
            ).strip(),
            gchat_alert_mention=os.getenv(
                "GOOGLE_CHAT_ALERT_MENTION",
                str(yn.get("gchat_alert_mention") or ""),
            ).strip(),
            gchat_signal_mention=os.getenv(
                "GOOGLE_CHAT_SIGNAL_MENTION",
                str(yn.get("gchat_signal_mention") or ""),
            ).strip(),
            gchat_strict_thread_replies=_bool(
                "GOOGLE_CHAT_STRICT_THREADS",
                bool(yn.get("gchat_strict_thread_replies", True)),
            ),
            min_gchat_priority=_parse_priority(
                os.getenv("MIN_GCHAT_PRIORITY", str(yn.get("min_gchat_priority") or "")),
                AlertPriority.NORMAL,
            ),
            reddit_enabled=_bool("REDDIT_ENABLED", bool(yn.get("reddit_enabled", True))),
            reddit_subreddit=os.getenv("REDDIT_SUBREDDIT", str(yn.get("reddit_subreddit") or "")).strip(),
            reddit_client_id=os.getenv("REDDIT_CLIENT_ID", str(yn.get("reddit_client_id") or "")).strip(),
            reddit_client_secret=os.getenv(
                "REDDIT_CLIENT_SECRET",
                str(yn.get("reddit_client_secret") or ""),
            ).strip(),
            reddit_username=os.getenv("REDDIT_USERNAME", str(yn.get("reddit_username") or "")).strip(),
            reddit_password=os.getenv("REDDIT_PASSWORD", str(yn.get("reddit_password") or "")).strip(),
            reddit_outbox_dir=os.getenv(
                "REDDIT_OUTBOX_DIR",
                str(yn.get("reddit_outbox_dir") or "outbox/reddit"),
            ).strip(),
            reddit_alert_mention=os.getenv(
                "REDDIT_ALERT_MENTION",
                str(yn.get("reddit_alert_mention") or ""),
            ).strip(),
            min_reddit_priority=_parse_priority(
                os.getenv("MIN_REDDIT_PRIORITY", str(yn.get("min_reddit_priority") or "")),
                AlertPriority.NORMAL,
            ),
            min_priority=_parse_priority(os.getenv("NOTIFICATION_MIN_PRIORITY"), AlertPriority.NORMAL),
            max_retries=int(os.getenv("NOTIFICATION_MAX_RETRIES", "4")),
            base_backoff_sec=float(os.getenv("NOTIFICATION_BASE_BACKOFF_SEC", "2.0")),
            portfolio_summary_interval_sec=int(os.getenv("NOTIFICATION_PORTFOLIO_INTERVAL_SEC", "3600")),
            daily_recap_utc_hour=int(os.getenv("DAILY_RECAP_UTC_HOUR", "0")),
            startup_verify_broadcast=_bool("STARTUP_VERIFY_BROADCAST", False),
            startup_verify_once=_bool("STARTUP_VERIFY_ONCE", True),
            startup_verify_delay_sec=float(os.getenv("STARTUP_VERIFY_DELAY_SEC", "8.0")),
        ),
        bridge=BridgeSettings(
            enabled=_bool("BRIDGE_ENABLED", True),
            host=os.getenv("BRIDGE_HOST", os.getenv("API_HOST", "127.0.0.1")).strip(),
            port=int(
                os.getenv("BRIDGE_PORT")
                or os.getenv("SERVER_PORT")
                or os.getenv("PORT")
                or os.getenv("API_PORT")
                or "8080"
            ),
            api_bridge_token=os.getenv("API_BRIDGE_TOKEN", "").strip(),
            rate_limit_rpm=int(os.getenv("RATE_LIMIT_RPM", "180")),
        ),
        terminal=TerminalSettings(
            summary_interval_sec=int(os.getenv("TERMINAL_SUMMARY_INTERVAL_SEC", "60")),
            enable_interactive_cli=_bool("ENABLE_INTERACTIVE_CLI", True),
        ),
        logging=LoggingSettings(
            level=os.getenv("LOG_LEVEL", str(yl.get("level") or "INFO")).strip().upper(),
            json_log_path=os.getenv("JSON_LOG_PATH", "logs/pirate_amts.jsonl").strip(),
            text_log_path=os.getenv("TEXT_LOG_PATH", "logs/pirate_amts.log").strip(),
        ),
    )

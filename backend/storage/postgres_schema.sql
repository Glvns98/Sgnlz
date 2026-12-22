-- Pirate AMTS v6 — PostgreSQL Production Schema (Optional Multi-User Deployment)
-- SQLite WAL remains the default zero-setup store; use this DDL when scaling to PostgreSQL.

CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at DOUBLE PRECISION NOT NULL,
    description TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS instruments (
    symbol TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    category TEXT NOT NULL,
    category_label TEXT NOT NULL,
    channel_slug TEXT NOT NULL,
    submarket TEXT NOT NULL DEFAULT '',
    subgroup TEXT NOT NULL DEFAULT '',
    pip_size DOUBLE PRECISION NOT NULL DEFAULT 0.0001,
    pip_decimals INTEGER NOT NULL DEFAULT 4,
    is_open BOOLEAN NOT NULL DEFAULT TRUE,
    preset_id TEXT NOT NULL DEFAULT 'default',
    updated_at DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS market_candles (
    symbol TEXT NOT NULL,
    timeframe_sec INTEGER NOT NULL,
    epoch BIGINT NOT NULL,
    open DOUBLE PRECISION NOT NULL,
    high DOUBLE PRECISION NOT NULL,
    low DOUBLE PRECISION NOT NULL,
    close DOUBLE PRECISION NOT NULL,
    volume DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    feed_time DOUBLE PRECISION,
    server_time DOUBLE PRECISION,
    PRIMARY KEY (symbol, timeframe_sec, epoch)
);
CREATE INDEX IF NOT EXISTS idx_candles_sym_tf ON market_candles (symbol, timeframe_sec, epoch DESC);

CREATE TABLE IF NOT EXISTS strategy_configs (
    preset_id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    source TEXT NOT NULL,
    config_json JSONB NOT NULL,
    updated_at DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS signals (
    signal_id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    symbol TEXT NOT NULL,
    display_name TEXT NOT NULL,
    market_category TEXT NOT NULL,
    direction TEXT NOT NULL,
    signal_type TEXT NOT NULL,
    state TEXT NOT NULL,
    execution_tf_sec INTEGER NOT NULL,
    htf_tf_sec INTEGER NOT NULL,
    htf_bias TEXT NOT NULL,
    htf_close DOUBLE PRECISION,
    htf_ema DOUBLE PRECISION,
    entry_reference DOUBLE PRECISION NOT NULL,
    initial_stop_loss DOUBLE PRECISION NOT NULL,
    reference_take_profit DOUBLE PRECISION NOT NULL,
    initial_risk_distance DOUBLE PRECISION NOT NULL,
    reward_risk_ratio DOUBLE PRECISION NOT NULL,
    baseline_value DOUBLE PRECISION NOT NULL,
    atr_value DOUBLE PRECISION NOT NULL,
    chop_value DOUBLE PRECISION NOT NULL,
    er_value DOUBLE PRECISION NOT NULL,
    vwap_value DOUBLE PRECISION,
    vwap_relation TEXT NOT NULL,
    rvol_value DOUBLE PRECISION NOT NULL,
    rvol_status TEXT NOT NULL,
    regime_label TEXT NOT NULL,
    session_active BOOLEAN NOT NULL,
    preset_id TEXT NOT NULL,
    candle_open_time BIGINT NOT NULL,
    candle_close_time BIGINT NOT NULL,
    feed_time DOUBLE PRECISION,
    server_processed_time DOUBLE PRECISION NOT NULL,
    notification_delivered_time DOUBLE PRECISION,
    is_executed BOOLEAN NOT NULL DEFAULT FALSE,
    invalidation_reason TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    correlation_id TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_signals_sym_time ON signals (symbol, candle_close_time DESC);

CREATE TABLE IF NOT EXISTS positions (
    position_id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    display_name TEXT NOT NULL,
    direction TEXT NOT NULL,
    status TEXT NOT NULL,
    entry_price DOUBLE PRECISION NOT NULL,
    entry_time DOUBLE PRECISION NOT NULL,
    exit_price DOUBLE PRECISION,
    exit_time DOUBLE PRECISION,
    stake_usd DOUBLE PRECISION NOT NULL,
    multiplier INTEGER NOT NULL DEFAULT 100,
    atr_at_entry DOUBLE PRECISION NOT NULL,
    ref_stop_price DOUBLE PRECISION NOT NULL,
    ref_target_price DOUBLE PRECISION NOT NULL,
    initial_stop_price DOUBLE PRECISION NOT NULL,
    current_stop_price DOUBLE PRECISION NOT NULL,
    initial_risk_distance DOUBLE PRECISION NOT NULL,
    realized_pnl_pts DOUBLE PRECISION,
    realized_pnl_pct DOUBLE PRECISION,
    realized_pnl_usd DOUBLE PRECISION,
    r_multiple DOUBLE PRECISION,
    max_favorable_pts DOUBLE PRECISION,
    max_adverse_pts DOUBLE PRECISION,
    mfe_r DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    mae_r DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    signal_id TEXT,
    signal_type TEXT NOT NULL DEFAULT 'FLIP',
    preset_id TEXT NOT NULL DEFAULT 'default',
    market_category TEXT NOT NULL DEFAULT 'other',
    execution_mode TEXT NOT NULL DEFAULT 'SIGNAL_AND_PAPER',
    is_live_execution BOOLEAN NOT NULL DEFAULT FALSE,
    lifecycle_stage TEXT NOT NULL DEFAULT 'OPEN',
    signal_reason TEXT,
    close_reason TEXT,
    exit_reason_code TEXT NOT NULL DEFAULT '',
    discord_channel_id TEXT,
    discord_thread_id TEXT,
    discord_status_msg_id TEXT,
    slack_channel TEXT,
    slack_thread_ts TEXT,
    gchat_space TEXT,
    gchat_thread_name TEXT,
    reddit_post_id TEXT,
    deriv_contract_id TEXT,
    correlation_id TEXT NOT NULL DEFAULT '',
    break_even_active BOOLEAN NOT NULL DEFAULT FALSE,
    partial_stage INTEGER NOT NULL DEFAULT 0,
    runner_active BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_positions_symbol_status ON positions (symbol, status);

CREATE TABLE IF NOT EXISTS trade_events (
    event_id TEXT PRIMARY KEY,
    position_id TEXT NOT NULL REFERENCES positions(position_id),
    symbol TEXT NOT NULL,
    event_type TEXT NOT NULL,
    price DOUBLE PRECISION NOT NULL,
    r_multiple DOUBLE PRECISION NOT NULL,
    stop_price DOUBLE PRECISION,
    signal_id TEXT,
    exit_reason TEXT,
    note TEXT NOT NULL DEFAULT '',
    correlation_id TEXT NOT NULL DEFAULT '',
    timestamp DOUBLE PRECISION NOT NULL,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS notification_events (
    event_id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    priority INTEGER NOT NULL,
    dedupe_key TEXT NOT NULL UNIQUE,
    symbol TEXT NOT NULL DEFAULT '',
    market_category TEXT NOT NULL DEFAULT '',
    channel_slug TEXT NOT NULL DEFAULT 'live-feed',
    signal_id TEXT,
    position_id TEXT,
    correlation_id TEXT NOT NULL DEFAULT '',
    payload_json JSONB NOT NULL,
    created_at DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS notification_deliveries (
    delivery_id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES notification_events(event_id),
    provider TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 4,
    next_attempt_at DOUBLE PRECISION NOT NULL,
    external_message_id TEXT,
    external_thread_id TEXT,
    last_error TEXT,
    delivered_at DOUBLE PRECISION,
    updated_at DOUBLE PRECISION NOT NULL,
    UNIQUE (event_id, provider)
);

CREATE TABLE IF NOT EXISTS system_events (
    event_id TEXT PRIMARY KEY,
    level TEXT NOT NULL,
    component TEXT NOT NULL,
    message TEXT NOT NULL,
    correlation_id TEXT NOT NULL DEFAULT '',
    details_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    timestamp DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS user_preferences (
    key TEXT PRIMARY KEY,
    value_json JSONB NOT NULL,
    updated_at DOUBLE PRECISION NOT NULL
);

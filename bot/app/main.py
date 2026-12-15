"""CLI entrypoint for VICE-5 live engine, backtesting, 5-gate validation, screener & audits."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from bot.app.lifecycle import VICE5Orchestrator
from bot.app.logging_setup import configure_logging
from bot.config.settings import SymbolProfile, load_settings
from bot.core.enums import (
    MarketRegime,
    MomentumState,
    OperatingMode,
    SignalType,
    SqueezeState,
    TradeDirection,
    TradeStage,
)
from bot.core.models import (
    MarketStateSnapshot,
    Position,
    SqueezeSnapshot,
    TradeSignal,
)
from bot.notifications.formatter import build_trade_opened_bundle
from bot.notifications.gchat import GoogleChatNotifier
from bot.storage.database import SQLiteStorageEngine
from bot.strategy.vice5_brain import (
    PRESET_CONFIGS,
    EquityStocksInPlayScreener,
)


def _safe_print(text: str) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    print(text.encode("utf-8", errors="replace").decode("utf-8", errors="replace"))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vice5-bot",
        description="VICE-5 (Volatility-Imbalance Compression Expansion) Trading & Signal Engine",
    )
    parser.add_argument("--settings", default="config/settings.yaml", help="Path to settings.yaml")
    parser.add_argument("--symbols-cfg", default=None, help="Optional symbols YAML overrides")

    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="Run live/paper/analysis VICE-5 5-minute signal engine")
    run_p.add_argument(
        "--mode",
        choices=["analysis", "paper", "live"],
        default="analysis",
        help="Operating mode (default: analysis)",
    )
    run_p.add_argument("--max-seconds", type=float, default=None, help="Optional bounded runtime in seconds")
    run_p.add_argument(
        "--symbols",
        default=None,
        help="Optional comma-separated symbol allowlist (default: discover all active symbols)",
    )

    bt_p = sub.add_parser("backtest", help="Run deterministic event-driven VICE-5 backtest")
    bt_p.add_argument("--preset", choices=sorted(PRESET_CONFIGS.keys()), default="US_EQUITY_SIP")
    bt_p.add_argument("--csv", default=None, help="Path to 5m OHLCV CSV (timestamp_et,open,high,low,close,volume)")
    bt_p.add_argument("--sessions", type=int, default=40, help="Synthetic sessions if no CSV supplied")
    bt_p.add_argument("--equity", type=float, default=100_000.0, help="Initial account equity")

    val_p = sub.add_parser("validate", help="Run the 5-Gate Mandatory Pre-Deployment Validation Protocol")
    val_p.add_argument("--preset", choices=sorted(PRESET_CONFIGS.keys()), default="US_EQUITY_SIP")
    val_p.add_argument("--csv", default=None, help="Path to 5m OHLCV CSV")
    val_p.add_argument("--sessions", type=int, default=60, help="Synthetic sessions if no CSV supplied")
    val_p.add_argument("--mc-runs", type=int, default=500, help="Random-entry Monte Carlo runs (default: 500)")
    val_p.add_argument("--equity", type=float, default=100_000.0, help="Initial account equity")

    aud_p = sub.add_parser("audit-report", help="Inspect SQLite gate-rejection audit & trade performance")
    aud_p.add_argument("--db", default=None, help="SQLite DB path override")
    aud_p.add_argument("--symbol", default=None, help="Optional symbol filter")

    scr_p = sub.add_parser("screen-sip", help="Run Layer 0 Equity Stocks-in-Play screener on JSON file")
    scr_p.add_argument("--json", required=True, help="Path to JSON array of candidate equity dicts")
    scr_p.add_argument("--top-n", type=int, default=20, help="Top N stocks by opening 5m RVOL")
    scr_p.add_argument("--min-rvol", type=float, default=1.50, help="Minimum opening 5m RVOL")

    gc_p = sub.add_parser("gchat-test", help="Preview or send a VICE-5 Google Chat Cards v2 smoke test")
    gc_p.add_argument("--channel-key", default="volatility-indices", help="Google Chat channel key")
    gc_p.add_argument("--space", default=None, help="Explicit Google Chat space (spaces/AAAA...)")
    gc_p.add_argument("--dry-run", action="store_true", help="Print rendered Cards v2 JSON without sending")

    return parser


def _run_live_cmd(args: argparse.Namespace) -> int:
    settings = load_settings(args.settings, symbols_path=args.symbols_cfg)
    mode_map = {
        "analysis": OperatingMode.ANALYSIS_ONLY,
        "paper": OperatingMode.PAPER_TRADING,
        "live": OperatingMode.LIVE_TRADING,
    }
    updates: dict[str, object] = {"mode": mode_map[args.mode]}
    if args.symbols:
        sym_list = [s.strip() for s in args.symbols.split(",") if s.strip()]
        updates["deriv"] = settings.deriv.model_copy(update={"discover_all_symbols": False})
        updates["symbols"] = {s: SymbolProfile(symbol=s) for s in sym_list}
    settings = settings.model_copy(update=updates)
    configure_logging(settings.logging)

    orch = VICE5Orchestrator(settings)
    asyncio.run(orch.start(max_seconds=args.max_seconds))
    return 0


def _run_backtest_cmd(args: argparse.Namespace) -> int:
    from bot.validation.vice5_validator import (
        generate_synthetic_vice5_sessions,
        load_bars_from_csv,
        run_vice5_backtest,
    )

    cfg = PRESET_CONFIGS[args.preset]
    if args.csv:
        bars = load_bars_from_csv(args.csv, cfg)
    else:
        bars = generate_synthetic_vice5_sessions(cfg, n_sessions=args.sessions)

    result = run_vice5_backtest(cfg, bars, initial_equity=args.equity)
    _safe_print(json.dumps(result.summary_dict(), indent=2))
    return 0


def _run_validate_cmd(args: argparse.Namespace) -> int:
    from bot.validation.vice5_validator import (
        generate_synthetic_vice5_sessions,
        load_bars_from_csv,
        run_five_gate_validation,
    )

    cfg = PRESET_CONFIGS[args.preset]
    if args.csv:
        bars = load_bars_from_csv(args.csv, cfg)
    else:
        bars = generate_synthetic_vice5_sessions(cfg, n_sessions=args.sessions)

    report = run_five_gate_validation(
        cfg,
        bars,
        initial_equity=args.equity,
        mc_runs=args.mc_runs,
    )
    _safe_print(json.dumps(report.to_dict(), indent=2))
    return 0


def _run_audit_report_cmd(args: argparse.Namespace) -> int:
    settings = load_settings(args.settings)
    db_path = args.db or settings.storage.sqlite_path
    storage = SQLiteStorageEngine(db_path)
    try:
        actions = storage.action_frequency_summary(symbol=args.symbol)
        rejections = storage.rejection_frequency_summary(symbol=args.symbol)
        trades = storage.load_closed_trades(symbol=args.symbol)
        total_r = round(sum(t.r_multiple for t in trades), 3)
        wins = sum(1 for t in trades if t.r_multiple > 0.0)
        summary = {
            "db": db_path,
            "symbol": args.symbol or "ALL",
            "action_counts": actions,
            "top_reason_codes": dict(list(rejections.items())[:20]),
            "closed_trades": len(trades),
            "win_rate": round(wins / len(trades), 4) if trades else 0.0,
            "total_r": total_r,
            "expectancy_r": round(total_r / len(trades), 4) if trades else 0.0,
        }
        _safe_print(json.dumps(summary, indent=2))
    finally:
        storage.close()
    return 0


def _run_screen_sip_cmd(args: argparse.Namespace) -> int:
    candidates = json.loads(Path(args.json).read_text(encoding="utf-8"))
    selected = EquityStocksInPlayScreener.select_top_n(
        candidates,
        top_n=args.top_n,
        min_rvol=args.min_rvol,
    )
    _safe_print(json.dumps(selected, indent=2))
    return 0


def _run_gchat_test_cmd(args: argparse.Namespace) -> int:
    settings = load_settings(args.settings)
    now = datetime.now(UTC)
    profile = SymbolProfile(
        symbol="R_100",
        description="Volatility 100 Index",
        gchat_space=args.space,
        gchat_channel_key=args.channel_key,
    )
    snap = SqueezeSnapshot(
        val=1.2, prev_val=0.4, delta_val=0.8, accel_val=0.2,
        sqz_on=True, sqz_off=False, no_sqz=False, sqz_fired=True, squeeze_bars=8,
        bcolor="lime", scolor="black", basis=1650.0, upper_bb=1655.0, lower_bb=1645.0,
        ma=1650.0, range_ma=6.5, upper_kc=1655.0, lower_kc=1645.0, bb_kc_ratio=0.72,
        normalized_momentum=0.62, momentum_strength=0.62, is_ready=True,
    )
    ms = MarketStateSnapshot(
        symbol="R_100", timeframe_sec=300, timestamp=now, close=1660.0, high=1661.0, low=1650.0,
        squeeze=snap, squeeze_state=SqueezeState.SQUEEZE_ON, momentum_state=MomentumState.STRONG_BULLISH,
        transitions=(), regime=MarketRegime.EXPANSION_TREND, volatility_ratio=0.72,
    )
    sig = TradeSignal(
        signal_id="sig-vice5-smoke",
        symbol="R_100",
        direction=TradeDirection.BUY,
        signal_type=SignalType.NEW_OPPORTUNITY,
        squeeze_state=SqueezeState.SQUEEZE_ON,
        momentum_state=MomentumState.STRONG_BULLISH,
        momentum_strength=0.62,
        confidence=0.86,
        regime=MarketRegime.EXPANSION_TREND,
        timestamp=now,
        timeframe_sec=300,
        entry_price=1660.0,
        suggested_stop=1650.0,
        initial_risk_distance=10.0,
        metadata={
            "engine": "vice5",
            "order_action": "ENTER_MARKETABLE_LIMIT",
            "exit_mode_label": "Mode A · Pure VWAP/Chandelier Ratchet",
            "sl_atr_multiple": 1.50,
            "diagnostics": {"tr_mult": 1.72, "er10": 0.64, "vcr_prev": 0.72, "cost_to_atr": 0.06, "has_volume": 0.0},
        },
    )
    pos = Position(
        trade_id="V5-SMOKE-1",
        idempotency_key="v5-smoke-1",
        symbol="R_100",
        direction=TradeDirection.BUY,
        stage=TradeStage.ENTERED,
        entry_price=1660.0,
        current_price=1660.0,
        initial_stop=1650.0,
        current_stop=1650.0,
        take_profit=None,
        stake=75.0,
        remaining_fraction=1.0,
        multiplier=1.0,
        initial_risk_amount=75.0,
        initial_risk_distance=10.0,
        opened_at=now,
        last_updated_at=now,
    )
    bundle = build_trade_opened_bundle(pos, sig, ms, profile, settings.management, risk_pct=0.0075)
    if args.dry_run:
        _safe_print(json.dumps({"text": bundle.gchat_text, "cardsV2": bundle.gchat_cards}, indent=2))
        return 0
    notifier = GoogleChatNotifier(settings.notifications)
    res = asyncio.run(
        notifier.send(
            bundle.gchat_text,
            space=args.space,
            channel_key=args.channel_key,
            thread_key="trade-V5-SMOKE-1",
            cards_v2=bundle.gchat_cards,
        )
    )
    _safe_print(json.dumps({"ok": res.ok, "space": res.space, "thread_name": res.thread_name, "error": res.error}, indent=2))
    return 0 if res.ok else 1


def cli_main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "run":
        return _run_live_cmd(args)
    if args.command == "backtest":
        return _run_backtest_cmd(args)
    if args.command == "validate":
        return _run_validate_cmd(args)
    if args.command == "audit-report":
        return _run_audit_report_cmd(args)
    if args.command == "screen-sip":
        return _run_screen_sip_cmd(args)
    if args.command == "gchat-test":
        return _run_gchat_test_cmd(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(cli_main())

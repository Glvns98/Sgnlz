"""CLI entrypoint for run, backtest, walkforward, and report commands."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from bot.analytics.management_analysis import analyze_management_quality
from bot.analytics.performance import compute_performance_metrics
from bot.analytics.trade_analysis import PostTradeLearningEngine
from bot.app.lifecycle import EngineOrchestrator
from bot.app.logging_setup import configure_logging
from bot.backtest.engine import BacktestRunner, WalkForwardValidator
from bot.backtest.replay import generate_synthetic_deriv_candles, load_candles_from_csv
from bot.config.settings import SymbolProfile, load_settings
from bot.core.enums import (
    ManagementAction,
    MarketRegime,
    MomentumState,
    MomentumTransition,
    OperatingMode,
    SignalType,
    SqueezeState,
    TradeDirection,
    TradeStage,
)
from bot.core.models import (
    ManagementDecision,
    ManagementEvent,
    MarketStateSnapshot,
    Position,
    SqueezeSnapshot,
    TradeSignal,
    utc_now,
)
from bot.notifications.formatter import build_management_comment_bundle, build_trade_opened_bundle
from bot.notifications.gchat import GoogleChatNotifier
from bot.storage.database import SQLiteStorageEngine


def _safe_print(text: str) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    print(text.encode("utf-8", errors="replace").decode("utf-8", errors="replace"))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="squeeze-bot",
        description="Deriv Squeeze Intelligent Trade Management Engine",
    )
    parser.add_argument("--settings", default="config/settings.yaml", help="Path to settings.yaml")
    parser.add_argument("--symbols-cfg", default="config/symbols.yaml", help="Path to symbols.yaml")

    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="Run live/paper/analysis trading engine")
    run_p.add_argument(
        "--mode",
        choices=["analysis", "paper", "live"],
        default="analysis",
        help="Operating mode (default: analysis)",
    )
    run_p.add_argument("--max-seconds", type=float, default=None, help="Optional bounded runtime in seconds")
    run_p.add_argument("--no-dashboard", action="store_true", help="Disable terminal dashboard output")
    run_p.add_argument("--tf", type=int, default=None, help="Timeframe override in seconds (e.g. 60 for M1)")

    bt_p = sub.add_parser("backtest", help="Run 5-policy management comparison backtest")
    bt_p.add_argument("--symbols", default="R_100,R_75,R_50", help="Comma-separated symbols")
    bt_p.add_argument("--bars", type=int, default=1200, help="Synthetic bars per symbol if no CSV")
    bt_p.add_argument("--csv", default=None, help="Optional CSV OHLC path for single symbol")
    bt_p.add_argument("--engine", choices=["legacy_squeeze", "early_trend_v2"], default=None, help="Signal engine override")
    bt_p.add_argument("--tf", type=int, default=None, help="Timeframe override in seconds (e.g. 60 for M1)")

    wf_p = sub.add_parser("walkforward", help="Run Train -> Validate -> Out-of-Sample walk-forward")
    wf_p.add_argument("--symbols", default="R_100,R_75", help="Comma-separated symbols")
    wf_p.add_argument("--bars", type=int, default=1800, help="Synthetic bars per symbol")
    wf_p.add_argument("--folds", type=int, default=4, help="Number of walk-forward folds")
    wf_p.add_argument("--engine", choices=["legacy_squeeze", "early_trend_v2"], default=None, help="Signal engine override")

    rep_p = sub.add_parser("report", help="Print performance & management-quality report from SQLite")
    rep_p.add_argument("--db", default=None, help="SQLite DB path override")

    gc_p = sub.add_parser("gchat-test", help="Send or preview a Google Chat Cards v2 parent + threaded reply smoke test")
    gc_p.add_argument("--channel-key", default="trading", help="Market-group channel key (default: trading)")
    gc_p.add_argument("--space", default=None, help="Explicit Google Chat space (e.g. spaces/AAAA...)")
    gc_p.add_argument("--dry-run", action="store_true", help="Print rendered Cards v2 JSON payloads without sending")

    return parser


def _run_backtest_cmd(args: argparse.Namespace) -> int:
    settings = load_settings(args.settings, args.symbols_cfg)
    sig_updates: dict[str, object] = {}
    if args.engine:
        sig_updates["engine_type"] = args.engine
    if args.tf is not None:
        sig_updates["timeframe_sec_override"] = args.tf
    if sig_updates:
        settings = settings.model_copy(
            update={"signal_engine": settings.signal_engine.model_copy(update=sig_updates)}
        )
    configure_logging(settings.logging)
    syms = [s.strip() for s in args.symbols.split(",") if s.strip()]
    candles_by_sym = {}
    if args.csv:
        sym = syms[0]
        tf = settings.resolved_timeframe_for(settings.symbols[sym]) if sym in settings.symbols else (args.tf or 300)
        candles_by_sym[sym] = load_candles_from_csv(args.csv, sym, timeframe_sec=tf)
    else:
        for idx, sym in enumerate(syms):
            tf = settings.resolved_timeframe_for(settings.symbols[sym]) if sym in settings.symbols else (args.tf or 300)
            candles_by_sym[sym] = generate_synthetic_deriv_candles(
                sym, bars=args.bars, timeframe_sec=tf, seed=42 + idx * 17
            )

    runner = BacktestRunner(settings)
    report = runner.run_policy_comparison(candles_by_sym)

    _safe_print("\n=== DERIV SQUEEZE MANAGEMENT POLICY COMPARISON ===")
    header = f"{'Policy':<22} {'Trades':>6} {'Win%':>7} {'Exp(R)':>8} {'PF':>7} {'MaxDD%':>8} {'EndBal':>10}"
    _safe_print(header)
    _safe_print("-" * len(header))
    for pol_name, m in report["comparison"]["metrics"].items():
        end_bal = report["ending_balances"].get(pol_name, 0.0)
        _safe_print(
            f"{pol_name:<22} {m['total_trades']:>6d} {m['win_rate']*100:>6.1f}% "
            f"{m['expectancy_r']:>+8.3f} {m['profit_factor']:>7.2f} "
            f"{m['max_drawdown_pct']*100:>7.2f}% {end_bal:>10.2f}"
        )

    _safe_print("\n=== MANAGEMENT VERDICTS ===")
    _safe_print(json.dumps(report["comparison"]["verdicts"], indent=2))
    dyn_mq = report["comparison"]["management_quality"].get("DYNAMIC_MANAGEMENT", {})
    _safe_print("\n=== DYNAMIC MANAGEMENT QUALITY ===")
    _safe_print(json.dumps(dyn_mq.get("summary_answers", {}), indent=2))
    _safe_print(f"Quadrants: {json.dumps(dyn_mq.get('quadrant_counts', {}))}")
    _safe_print("\n=== POST-TRADE LEARNING INSIGHTS (PROPOSED ONLY) ===")
    _safe_print(json.dumps(report["learning"], indent=2))
    return 0


def _run_walkforward_cmd(args: argparse.Namespace) -> int:
    settings = load_settings(args.settings, args.symbols_cfg)
    if args.engine:
        settings = settings.model_copy(
            update={"signal_engine": settings.signal_engine.model_copy(update={"engine_type": args.engine})}
        )
    configure_logging(settings.logging)
    syms = [s.strip() for s in args.symbols.split(",") if s.strip()]
    candles_by_sym = {
        sym: generate_synthetic_deriv_candles(
            sym,
            bars=args.bars,
            timeframe_sec=settings.resolved_timeframe_for(settings.symbols[sym]) if sym in settings.symbols else 300,
            seed=100 + idx * 13,
        )
        for idx, sym in enumerate(syms)
    }
    wf = WalkForwardValidator(settings).run(candles_by_sym, folds=args.folds)
    _safe_print("\n=== WALK-FORWARD VALIDATION REPORT ===")
    _safe_print(json.dumps(wf, indent=2))
    return 0


def _run_report_cmd(args: argparse.Namespace) -> int:
    settings = load_settings(args.settings, args.symbols_cfg)
    db_path = args.db or settings.storage.sqlite_path
    if not Path(db_path).exists():
        _safe_print(f"Database not found at {db_path}")
        return 1
    storage = SQLiteStorageEngine(db_path)
    try:
        trades = storage.load_closed_trades()
        perf = compute_performance_metrics(trades, settings.risk.account_balance)
        mq = analyze_management_quality(trades)
        learn = PostTradeLearningEngine().analyze(trades, config_version=settings.config_version)
        _safe_print("\n=== TRADE JOURNAL PERFORMANCE ===")
        _safe_print(json.dumps(perf.to_dict(), indent=2))
        _safe_print("\n=== MANAGEMENT QUALITY ===")
        _safe_print(json.dumps(mq.to_dict(), indent=2))
        _safe_print("\n=== LEARNING INSIGHTS ===")
        _safe_print(json.dumps(learn, indent=2))
    finally:
        storage.close()
    return 0


def _run_gchat_test_cmd(args: argparse.Namespace) -> int:
    settings = load_settings(args.settings, args.symbols_cfg)
    configure_logging(settings.logging)
    now = utc_now()
    profile = SymbolProfile(
        symbol="R_100",
        description="Volatility 100 Index",
        gchat_space=args.space,
        gchat_channel_key=args.channel_key,
    )
    snap = SqueezeSnapshot(
        val=6.5,
        prev_val=3.8,
        delta_val=2.7,
        accel_val=0.4,
        sqz_on=False,
        sqz_off=True,
        no_sqz=False,
        sqz_fired=True,
        squeeze_bars=4,
        bcolor="lime",
        scolor="gray",
        basis=1650.0,
        upper_bb=1665.0,
        lower_bb=1635.0,
        ma=1650.0,
        range_ma=12.0,
        upper_kc=1662.0,
        lower_kc=1638.0,
        bb_kc_ratio=1.25,
        normalized_momentum=0.54,
        momentum_strength=0.78,
        is_ready=True,
    )
    ms = MarketStateSnapshot(
        symbol="R_100",
        timeframe_sec=300,
        timestamp=now,
        close=1653.50,
        high=1656.00,
        low=1649.00,
        squeeze=snap,
        squeeze_state=SqueezeState.SQUEEZE_OFF,
        momentum_state=MomentumState.STRONG_BULLISH,
        transitions=(MomentumTransition.BULLISH_ACCELERATION,),
        regime=MarketRegime.EXPANSION_TREND,
        volatility_ratio=1.0,
    )
    sig = TradeSignal(
        signal_id="gchat-smoke-1",
        symbol="R_100",
        direction=TradeDirection.BUY,
        signal_type=SignalType.NEW_OPPORTUNITY,
        squeeze_state=SqueezeState.SQUEEZE_OFF,
        momentum_state=MomentumState.STRONG_BULLISH,
        momentum_strength=0.78,
        confidence=0.82,
        regime=MarketRegime.EXPANSION_TREND,
        timestamp=now,
        timeframe_sec=300,
        entry_price=1653.50,
        suggested_stop=1622.00,
        initial_risk_distance=31.50,
    )
    pos = Position(
        trade_id="TRD-GCHATTEST",
        idempotency_key="idem-gchat-smoke",
        symbol="R_100",
        direction=TradeDirection.BUY,
        stage=TradeStage.ENTERED,
        entry_price=1653.50,
        current_price=1653.50,
        initial_stop=1622.00,
        current_stop=1622.00,
        take_profit=None,
        stake=100.0,
        remaining_fraction=1.0,
        multiplier=20.0,
        initial_risk_amount=100.0,
        initial_risk_distance=31.50,
        opened_at=now,
        last_updated_at=now,
        bars_held=4,
    )
    open_bundle = build_trade_opened_bundle(pos, sig, ms, profile, settings.management, risk_pct=0.01)

    dec = ManagementDecision(
        action=ManagementAction.MOVE_TO_BREAKEVEN,
        reason="gchat_smoke_test_breakeven",
        confidence=0.85,
        risk_state="NORMAL",
        target_stage=TradeStage.PROFITABLE,
        new_stop_price=1657.28,
        timestamp=now,
    )
    pos.current_price = 1670.00
    pos.current_stop = 1657.28
    pos.stage = TradeStage.PROFITABLE
    ev = ManagementEvent(
        event_id="ev-gchat-smoke-1",
        trade_id=pos.trade_id,
        timestamp=now,
        stage_before=TradeStage.ENTERED,
        stage_after=TradeStage.PROFITABLE,
        decision=dec,
        current_price=1670.00,
        unrealized_pnl=52.0,
        unrealized_r=0.52,
        mfe_r=0.60,
        mae_r=-0.05,
    )
    reply_bundle = build_management_comment_bundle(
        pos, ev, ms, profile, prev_stop=1622.00, management_cfg=settings.management
    )
    thread_key = f"trade-{pos.trade_id}"

    if args.dry_run:
        preview = {
            "channel_key": args.channel_key,
            "space": args.space or settings.notifications.gchat_space,
            "parent": GoogleChatNotifier._build_payload(
                open_bundle.gchat_text,
                cards_v2=open_bundle.gchat_cards,
                thread_key=thread_key,
                use_thread_name=False,
            ),
            "reply": GoogleChatNotifier._build_payload(
                reply_bundle.gchat_text,
                cards_v2=reply_bundle.gchat_cards,
                thread_key=thread_key,
                use_thread_name=False,
            ),
        }
        _safe_print(json.dumps(preview, indent=2, ensure_ascii=False))
        return 0

    notifier = GoogleChatNotifier(settings.notifications)

    async def _send_both():
        parent_res = await notifier.send(
            open_bundle.gchat_text,
            space=args.space,
            channel_key=args.channel_key,
            thread_key=thread_key,
            cards_v2=open_bundle.gchat_cards,
            meta={"event": "gchat_test_open"},
        )
        reply_res = await notifier.send(
            reply_bundle.gchat_text,
            space=parent_res.space or args.space,
            channel_key=args.channel_key,
            thread_name=parent_res.thread_name,
            thread_key=thread_key,
            cards_v2=reply_bundle.gchat_cards,
            meta={"event": "gchat_test_reply"},
        )
        return parent_res, reply_res

    parent_res, reply_res = asyncio.run(_send_both())
    _safe_print(json.dumps({"parent": parent_res.__dict__, "reply": reply_res.__dict__}, indent=2))
    return 0 if (parent_res.ok and reply_res.ok) else 1


def cli_main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "backtest":
        return _run_backtest_cmd(args)
    if args.command == "walkforward":
        return _run_walkforward_cmd(args)
    if args.command == "report":
        return _run_report_cmd(args)
    if args.command == "gchat-test":
        return _run_gchat_test_cmd(args)

    mode_map = {
        "analysis": OperatingMode.ANALYSIS_ONLY,
        "paper": OperatingMode.PAPER_TRADING,
        "live": OperatingMode.LIVE_TRADING,
    }
    settings = load_settings(
        args.settings,
        args.symbols_cfg,
        mode_override=mode_map[args.mode],
    )
    if getattr(args, "tf", None) is not None:
        settings = settings.model_copy(
            update={"signal_engine": settings.signal_engine.model_copy(update={"timeframe_sec_override": args.tf})}
        )
    configure_logging(settings.logging)
    orch = EngineOrchestrator(settings, show_dashboard=not args.no_dashboard)
    orch.install_signal_handlers()
    asyncio.run(orch.start(max_seconds=args.max_seconds))
    return 0


if __name__ == "__main__":
    raise SystemExit(cli_main())

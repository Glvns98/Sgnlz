"""Live Engine Orchestrator: restart recovery, Deriv streaming, trade lifecycle, and clean shutdown."""

from __future__ import annotations

import asyncio
import logging
import os
import signal as os_signal
import time
from datetime import UTC, datetime

from bot.app.logging_setup import DecisionAuditLogger
from bot.config.settings import EngineSettings, SymbolProfile
from bot.core.enums import (
    AlertPriority,
    ExitReason,
    ManagementAction,
    MomentumState,
    OperatingMode,
    SignalType,
    TradeStage,
)
from bot.core.events import EngineEvent, EventBus
from bot.core.models import (
    Candle,
    ManagementDecision,
    ManagementEvent,
    MarketStateSnapshot,
    Position,
    RiskState,
    TradeSignal,
)
from bot.dashboard.terminal import DashboardState, TerminalDashboard
from bot.deriv.account import AccountMonitor
from bot.deriv.client import DerivAPIClient, DerivAPIError
from bot.deriv.discovery import discover_active_symbols
from bot.deriv.execution import ExecutionEngine
from bot.deriv.market_data import MarketDataEngine
from bot.indicators.squeeze import SqueezeConfig
from bot.management.trade_manager import TradeManager
from bot.notifications.formatter import (
    build_management_comment_bundle,
    build_position_warning_comment_bundle,
    build_trade_closed_comment_bundle,
    build_trade_opened_bundle,
)
from bot.notifications.gchat import GoogleChatNotifier
from bot.notifications.reddit import RedditPublisher
from bot.notifications.router import NotificationRouter
from bot.notifications.slack import SlackNotifier
from bot.risk.risk_manager import RiskManager
from bot.storage.database import SQLiteStorageEngine
from bot.strategy.early_trend_signals import EarlyTrendSignalEngine
from bot.strategy.market_state import MultiTimeframeAnalyzer
from bot.strategy.signals import (
    build_signal_engine,
    early_trend_config_for_profile,
    early_trend_config_from_settings,
)

logger = logging.getLogger(__name__)


class EngineOrchestrator:
    """Coordinates live/paper/analysis trading loops with safe restart recovery."""

    def __init__(self, settings: EngineSettings, *, show_dashboard: bool = True) -> None:
        self.settings = settings
        self.show_dashboard = show_dashboard and settings.dashboard.enabled
        self.bus = EventBus()
        self.storage = SQLiteStorageEngine(settings.storage.sqlite_path)
        self.storage.save_config_version(
            settings.config_version,
            settings.model_dump_json(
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
                }
            ),
        )
        self.audit_log = DecisionAuditLogger(settings.logging.json_log_path)
        self.risk_manager = RiskManager(settings.risk)
        self.trade_manager = TradeManager(settings.management)
        self.signal_engine = build_signal_engine(settings.signal_engine)
        self._early_trend_cfg = early_trend_config_from_settings(settings.signal_engine)
        self.notifier = NotificationRouter(settings.notifications)
        self.dashboard = TerminalDashboard()

        self.client = DerivAPIClient(
            settings.deriv,
            public_only=self.is_balance_free_signal_mode,
            on_disconnect=self._on_ws_disconnect,
            on_reconnect=self._on_ws_reconnect,
            on_malformed_message=self._on_malformed_msg,
        )
        self.market_data = MarketDataEngine(self.client)
        self.account = AccountMonitor(self.client, initial_balance=settings.risk.account_balance)
        self.execution = ExecutionEngine(settings, self.risk_manager, self.storage, client=self.client)

        self.analyzers: dict[str, MultiTimeframeAnalyzer] = {}
        self.market_states: dict[str, MarketStateSnapshot] = {}
        self.open_positions: list[Position] = []
        self.daily_pnl: float = 0.0
        self.consecutive_losses: int = 0
        self.latest_action: str = "BOOTING"
        self.latest_reason: str = "initializing"
        self._stop_event = asyncio.Event()
        self._poll_task: asyncio.Task[None] | None = None
        self._last_symbol_refresh: float = 0.0
        self._signals_published: int = 0
        self._poll_sweeps: int = 0
        self._provisional_seen_epoch: dict[str, int] = {}
        self._sweep_cursor: int = 0
        self._symbol_backoff_until: dict[str, float] = {}
        self._last_rate_limit_warn: float = 0.0

    @property
    def is_balance_free_signal_mode(self) -> bool:
        return self.settings.risk.ignore_balance and self.settings.mode != OperatingMode.LIVE_TRADING

    def _ensure_analyzer(self, profile: SymbolProfile) -> MultiTimeframeAnalyzer:
        if profile.symbol not in self.analyzers:
            sq = self.settings.squeeze_for(profile.symbol)
            sq_cfg = SqueezeConfig(
                bb_length=sq.bb_length,
                bb_mult=sq.bb_mult,
                kc_length=sq.kc_length,
                kc_mult=sq.kc_mult,
                use_true_range=sq.use_true_range,
                lazybear_mult_parity=sq.lazybear_mult_parity,
                tr_handle_na=sq.tr_handle_na,
            )
            self.analyzers[profile.symbol] = MultiTimeframeAnalyzer(
                symbol=profile.symbol,
                primary_tf=self.settings.resolved_timeframe_for(profile),
                higher_tf=profile.higher_timeframe,
                lower_tf=profile.lower_timeframe,
                squeeze_config=sq_cfg,
                early_trend_config=early_trend_config_for_profile(self.settings.signal_engine, profile),
            )
        return self.analyzers[profile.symbol]

    async def start(self, *, max_seconds: float | None = None) -> None:
        """Start engine, restore persisted trades, connect to Deriv, and run until stopped."""
        if self.settings.mode == OperatingMode.LIVE_TRADING:
            if os.environ.get("DERIV_ALLOW_LIVE_EXECUTION", "").lower() != "true":
                raise PermissionError(
                    "Refusing to start LIVE_TRADING without DERIV_ALLOW_LIVE_EXECUTION=true"
                )

        # 1. Restore persisted state from SQLite BEFORE processing new candles
        self.open_positions = self.storage.load_open_positions()
        if self.open_positions:
            logger.info("Restored %d open positions from SQLite", len(self.open_positions))

        # 2. Connect to Deriv API & reconcile account state (unless balance-free signal mode)
        try:
            await self.client.connect()
            if self.is_balance_free_signal_mode:
                logger.info("Running in balance-free endless signal mode (public market data, no account valuation)")
            else:
                await self.client.authorize()
                await self.account.refresh_balance()
                await self.account.refresh_portfolio()
                await self.account.subscribe_balance()
                reconcile = self.account.reconcile_positions(self.open_positions)
                if reconcile.missing_on_broker_ids or reconcile.untracked_broker_contract_ids:
                    logger.warning("Reconciliation discrepancy: %s", reconcile)
                    self.storage.record_system_event(
                        AlertPriority.WARNING,
                        "account_reconcile",
                        "Position reconciliation notice",
                        {
                            "missing": reconcile.missing_on_broker_ids,
                            "untracked": reconcile.untracked_broker_contract_ids,
                        },
                    )
        except Exception as exc:
            logger.error("Deriv connection failed cleanly during startup: %s", exc)
            self.storage.record_system_event(
                AlertPriority.EMERGENCY,
                "deriv_client",
                f"Startup connection error: {exc}",
            )
            if max_seconds is None:
                raise
            return

        # 3. Discover full Deriv active symbol catalog when enabled
        if self.settings.deriv.discover_all_symbols:
            try:
                discovered = await discover_active_symbols(self.client, overrides=self.settings.symbols)
                if discovered:
                    self.settings.symbols = discovered
                    self._last_symbol_refresh = time.monotonic()
                    open_n = sum(1 for p in discovered.values() if p.exchange_is_open)
                    logger.info(
                        "Discovered %d Deriv symbols (%d currently open)",
                        len(discovered),
                        open_n,
                    )
            except Exception as exc:
                logger.warning("Dynamic symbol discovery failed; using config/symbols.yaml (%s)", exc)

        for profile in self.settings.enabled_symbols():
            self._ensure_analyzer(profile)

        # 4. Hydrate historical candles across all discovered symbols (open markets prioritized)
        ordered_profiles = sorted(
            self.settings.enabled_symbols(),
            key=lambda p: (0 if p.exchange_is_open else 1, p.submarket, p.symbol),
        )
        hydrated_n = 0
        skipped_n = 0
        for profile in ordered_profiles:
            tf = self.settings.resolved_timeframe_for(profile)
            for attempt in range(2):
                try:
                    hist = await self.market_data.bootstrap_history(
                        profile.symbol, tf, count=self.settings.deriv.history_candles
                    )
                    for candle in hist:
                        st = self.analyzers[profile.symbol].update(candle)
                        if st is not None:
                            self.market_states[profile.symbol] = st
                    hydrated_n += 1
                    break
                except DerivAPIError as exc:
                    if self._is_rate_limit_error(exc) and attempt == 0:
                        logger.warning("Deriv rate limit during hydration on %s; pausing 3s", profile.symbol)
                        await asyncio.sleep(3.0)
                        continue
                    skipped_n += 1
                    logger.debug("Skipping hydration for %s (%ds): %s", profile.symbol, tf, exc)
                    break
                except Exception as exc:
                    skipped_n += 1
                    logger.debug("Skipping hydration for %s (%ds): %s", profile.symbol, tf, exc)
                    break
        logger.info("Hydrated %d/%d symbols (skipped=%d)", hydrated_n, len(ordered_profiles), skipped_n)

        # Backfill rich parent cards for restored positions if missing thread_ts
        for profile in ordered_profiles:
            latest_st = self.market_states.get(profile.symbol)
            if latest_st is None:
                continue
            tf = self.settings.resolved_timeframe_for(profile)
            active = next((p for p in self.open_positions if p.symbol == profile.symbol), None)
            if active is not None and not active.metadata.get("slack_thread_ts"):
                backfill_sig = TradeSignal(
                    signal_id=str(active.metadata.get("signal_id", f"restored-{active.trade_id}")),
                    symbol=active.symbol,
                    direction=active.direction,
                    signal_type=SignalType.NEW_OPPORTUNITY,
                    squeeze_state=latest_st.squeeze_state,
                    momentum_state=MomentumState(active.momentum_state_at_entry),
                    momentum_strength=latest_st.squeeze.momentum_strength,
                    confidence=float(active.metadata.get("confidence", 0.75)),
                    regime=latest_st.regime,
                    timestamp=active.opened_at,
                    timeframe_sec=tf,
                    entry_price=active.entry_price,
                    suggested_stop=active.initial_stop,
                    initial_risk_distance=active.initial_risk_distance,
                    suggested_take_profit=active.take_profit,
                    reasons=("restored_active_exposure", "squeeze_momentum_aligned"),
                )
                await self._publish_position_opened(active, backfill_sig, latest_st, profile)

        # Evaluate hydrated signals across fresh candles only (avoid stale setups on reboot)
        candidates: list[tuple[TradeSignal, MarketStateSnapshot, SymbolProfile]] = []
        now_ep = int(datetime.now(UTC).timestamp())
        for profile in ordered_profiles:
            if not profile.exchange_is_open:
                continue
            latest_st = self.market_states.get(profile.symbol)
            if latest_st is None:
                continue
            tf = self.settings.resolved_timeframe_for(profile)
            if (now_ep - int(latest_st.timestamp.timestamp())) > max(tf * 2, 120):
                continue
            if any(p.symbol == profile.symbol for p in self.open_positions):
                continue
            sig = self.signal_engine.evaluate(latest_st, profile, active_position=None)
            if sig.signal_type in (SignalType.NEW_OPPORTUNITY, SignalType.CONTINUATION):
                self.storage.record_signal(sig, executed=False)
                candidates.append((sig, latest_st, profile))

        candidates.sort(key=lambda item: item[0].confidence, reverse=True)
        for sig, latest_st, profile in candidates:
            await self._execute_and_publish_entry(sig, latest_st, profile)

        self.latest_action = "MONITORING"
        self.latest_reason = f"hydrated_{len(self.market_states)}_symbols"
        if self.market_states and self.settings.notifications.send_market_pulses:
            pulse_text = SlackNotifier.format_market_pulse(
                self.settings.mode.value,
                self.market_states,
                self.open_positions,
                self._current_risk_state(),
                symbols_cfg=self.settings.symbols,
            )
            pulse_reddit = RedditPublisher.build_market_pulse_post(
                self.market_states, symbols_cfg=self.settings.symbols
            )
            gchat_pulse_text, gchat_pulse_cards = GoogleChatNotifier.format_market_pulse(
                self.settings.mode.value,
                self.market_states,
                self.open_positions,
                self._current_risk_state(),
                symbols_cfg=self.settings.symbols,
            )
            await self.notifier.notify(
                dedupe_key="startup:market_pulse",
                priority=AlertPriority.NOTICE,
                slack_text=pulse_text,
                gchat_text=gchat_pulse_text,
                gchat_cards=gchat_pulse_cards,
                gchat_space=self.settings.notifications.gchat_space,
                gchat_channel_key="trading",
                reddit_post=pulse_reddit,
            )

        if self.show_dashboard:
            self.dashboard.print_snapshot(self._snapshot_dashboard())

        self._poll_task = asyncio.create_task(self._poll_sweep_loop(), name="deriv-poll-sweep")

        # 5. Wait for stop signal or bounded duration
        if max_seconds is not None:
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=max_seconds)
            except TimeoutError:
                pass
        else:
            await self._stop_event.wait()

        await self.shutdown()

    async def on_closed_candle(self, candle: Candle) -> None:
        """Process a newly closed candle through MarketState -> Management -> Signal -> Execution."""
        analyzer = self.analyzers.get(candle.symbol)
        profile = self.settings.symbols.get(candle.symbol)
        if analyzer is None or profile is None:
            return

        state = analyzer.update(candle)
        if state is None or candle.timeframe_sec != self.settings.resolved_timeframe_for(profile):
            return

        self.market_states[candle.symbol] = state
        self.storage.record_market_state(state)

        # Manage open positions on this symbol first
        notified_positions: set[str] = set()
        decayed_positions: set[str] = set()
        for pos in list(self.open_positions):
            if pos.symbol != candle.symbol:
                continue
            pos.update_mark(candle.close, candle.high, candle.low, candle.timestamp, is_new_bar=True)

            if self.trade_manager.stop_manager.check_stop_hit(pos, candle.high, candle.low):
                await self._close_position(
                    pos,
                    pos.current_stop,
                    self._classify_stop_exit_reason(pos),
                    state,
                    profile,
                )
                continue

            if (
                self.trade_manager.stop_manager.check_take_profit_hit(pos, candle.high, candle.low)
                and pos.take_profit is not None
            ):
                await self._close_position(
                    pos,
                    pos.take_profit,
                    ExitReason.TAKE_PROFIT,
                    state,
                    profile,
                )
                continue

            risk_state = self._current_risk_state()
            prev_stop = pos.current_stop
            decision = self.trade_manager.evaluate(
                pos, state, symbol_cfg=profile, risk_level=risk_state.level.value
            )
            event = self.trade_manager.apply_decision(pos, decision)
            self.storage.upsert_position(pos)
            self.latest_action = decision.action.value
            self.latest_reason = decision.reason
            self.audit_log.log_decision(
                trade_id=pos.trade_id,
                market_state=state.to_dict(),
                position_state={"stage": pos.stage.value, "stop": pos.current_stop, "unrealized_r": pos.unrealized_r()},
                decision=decision.to_audit_dict(),
                risk_state=risk_state.level.value,
            )

            if event is not None and decision.action not in (ManagementAction.EXIT, ManagementAction.EMERGENCY_EXIT):
                self.storage.record_management_event(event)
                if event.stage_after == TradeStage.MOMENTUM_DECAY and event.stage_before != TradeStage.MOMENTUM_DECAY:
                    decayed_positions.add(pos.trade_id)
                if await self._maybe_notify_management_event(pos, prev_stop, decision, event, state, profile):
                    notified_positions.add(pos.trade_id)
            elif event is not None:
                self.storage.record_management_event(event)

            if decision.action in (ManagementAction.EXIT, ManagementAction.EMERGENCY_EXIT):
                await self._close_position(
                    pos,
                    candle.close,
                    decision.exit_reason or ExitReason.MOMENTUM_DETERIORATION,
                    state,
                    profile,
                )
                continue

            if await self._maybe_notify_drawdown_warning(pos, state, profile):
                notified_positions.add(pos.trade_id)

        # Evaluate new entry signal
        active = next((p for p in self.open_positions if p.symbol == candle.symbol), None)
        signal = self.signal_engine.evaluate(state, profile, active_position=active)
        if signal.signal_type != SignalType.NO_ACTION:
            self.storage.record_signal(signal, executed=False)

        if active is not None:
            await self._maybe_notify_thesis_warning(
                active,
                signal,
                state,
                profile,
                already_notified=active.trade_id in notified_positions,
                entered_momentum_decay=active.trade_id in decayed_positions,
            )

        if active is None and signal.signal_type in (SignalType.NEW_OPPORTUNITY, SignalType.CONTINUATION):
            await self._execute_and_publish_entry(signal, state, profile)

        if self.show_dashboard:
            self.dashboard.print_snapshot(self._snapshot_dashboard())

    async def _execute_and_publish_entry(
        self,
        signal: TradeSignal,
        state: MarketStateSnapshot,
        profile: SymbolProfile,
    ) -> bool:
        """Run 7-stage execution check, update active state, and notify Slack/Reddit."""
        risk_state = self._current_risk_state()
        receipt = await self.execution.submit_signal(
            signal, profile, self.open_positions, risk_state, state
        )
        if receipt.accepted and receipt.position is not None:
            self.open_positions.append(receipt.position)
            self._signals_published += 1
            self.storage.record_signal(signal, executed=True)
            self.latest_action = "OPEN_POSITION"
            self.latest_reason = receipt.reason
            await self._publish_position_opened(receipt.position, signal, state, profile)
            return True
        if (
            self.settings.notifications.send_unentered_analysis_signals
            and (
                "max_open_positions" in receipt.reason
                or "max_group_exposure" in receipt.reason
                or "max_concurrent_risk" in receipt.reason
            )
        ):
            await self._publish_analysis_signal(signal, state, profile, receipt.reason)
        elif receipt.reason not in ("duplicate_idempotency_key_blocked", "analysis_only_mode_no_execution"):
            logger.warning(
                "Signal not opened for %s (%s): %s",
                signal.symbol,
                signal.signal_type.value,
                receipt.reason,
            )
        return False

    async def _publish_position_opened(
        self,
        pos: Position,
        signal: TradeSignal,
        state: MarketStateSnapshot,
        profile: SymbolProfile,
    ) -> None:
        history = self.storage.load_closed_trades(limit=500)
        bundle = build_trade_opened_bundle(
            position=pos,
            signal=signal,
            market_state=state,
            symbol_cfg=profile,
            management_cfg=self.settings.management,
            risk_pct=self.settings.risk.risk_per_trade,
            symbol_history_trades=history,
        )
        target_channel = profile.slack_channel or self.settings.notifications.slack_channel
        gchat_key = profile.gchat_channel_key
        gchat_thread_key = f"trade-{pos.trade_id}"
        slack_res, reddit_res, gchat_res = await self.notifier.notify_trade_opened(
            trade_id=pos.trade_id,
            channel=target_channel,
            slack_text=bundle.slack_text,
            slack_blocks=bundle.slack_blocks,
            slack_color=bundle.slack_color,
            gchat_space=profile.gchat_space,
            gchat_channel_key=gchat_key,
            gchat_text=bundle.gchat_text,
            gchat_cards=bundle.gchat_cards,
            gchat_thread_key=gchat_thread_key,
            reddit_title=bundle.title,
            reddit_body=bundle.reddit_markdown,
            reddit_flair=profile.reddit_flair,
        )
        if slack_res.channel:
            pos.metadata["slack_channel"] = slack_res.channel
        if slack_res.ts:
            pos.metadata["slack_thread_ts"] = slack_res.ts
        if gchat_res.space:
            pos.metadata["gchat_space"] = gchat_res.space
        elif profile.gchat_space:
            pos.metadata["gchat_space"] = profile.gchat_space
        if gchat_key:
            pos.metadata["gchat_channel_key"] = gchat_key
        if gchat_res.thread_name:
            pos.metadata["gchat_thread_name"] = gchat_res.thread_name
        pos.metadata["gchat_thread_key"] = gchat_res.thread_key or gchat_thread_key
        if gchat_res.message_name:
            pos.metadata["gchat_message_name"] = gchat_res.message_name
        if reddit_res.post_id:
            pos.metadata["reddit_post_id"] = reddit_res.post_id
        self.storage.upsert_position(pos)

    def _classify_stop_exit_reason(self, pos: Position) -> ExitReason:
        """Classify a stop hit according to the current protection stage reached."""
        if pos.stage == TradeStage.TRAILING:
            return ExitReason.TRAILING_STOP
        locked_r = pos.r_for_price(pos.current_stop)
        if pos.stage == TradeStage.PROFIT_PROTECTION or locked_r >= self.settings.management.profit_lock_floor_r * 0.99:
            return ExitReason.PROFIT_LOCK_STOP
        if locked_r >= 0.0:
            return ExitReason.BREAKEVEN_STOP
        return ExitReason.STOP_LOSS

    async def _maybe_notify_management_event(
        self,
        pos: Position,
        prev_stop: float,
        decision: ManagementDecision,
        event: ManagementEvent,
        state: MarketStateSnapshot,
        profile: SymbolProfile,
    ) -> bool:
        important_actions = {
            ManagementAction.MOVE_TO_BREAKEVEN,
            ManagementAction.LOCK_PROFIT,
            ManagementAction.TRAIL,
            ManagementAction.TIGHTEN_STOP,
            ManagementAction.REDUCE,
        }
        stop_delta_r = abs(pos.current_stop - prev_stop) / max(pos.initial_risk_distance, 1e-9)
        if decision.action not in important_actions:
            return False
        if (
            decision.action == ManagementAction.TRAIL
            and stop_delta_r < self.settings.notifications.min_stop_change_r_for_alert
        ):
            return False
        if decision.action == ManagementAction.TIGHTEN_STOP:
            if (
                pos.metadata.get("tighten_alerted")
                and stop_delta_r < self.settings.notifications.min_tighten_change_r_for_alert
            ):
                return False
            pos.metadata["tighten_alerted"] = True
            self.storage.upsert_position(pos)
        comment_bundle = build_management_comment_bundle(
            pos,
            event,
            state,
            profile,
            prev_stop,
            management_cfg=self.settings.management,
        )
        priority = (
            AlertPriority.WARNING
            if decision.action in (ManagementAction.REDUCE, ManagementAction.TIGHTEN_STOP)
            else AlertPriority.NOTICE
        )
        await self.notifier.notify_trade_comment(
            dedupe_key=f"mgmt:{pos.trade_id}:{decision.action.value}:{round(pos.current_stop, 6)}",
            trade_id=pos.trade_id,
            priority=priority,
            channel=pos.metadata.get("slack_channel") or profile.slack_channel,
            thread_ts=pos.metadata.get("slack_thread_ts"),
            slack_text=comment_bundle.slack_text,
            slack_blocks=comment_bundle.slack_blocks,
            slack_color=comment_bundle.slack_color,
            gchat_space=pos.metadata.get("gchat_space") or profile.gchat_space,
            gchat_channel_key=pos.metadata.get("gchat_channel_key") or profile.gchat_channel_key,
            gchat_thread_name=pos.metadata.get("gchat_thread_name"),
            gchat_thread_key=pos.metadata.get("gchat_thread_key") or f"trade-{pos.trade_id}",
            gchat_text=comment_bundle.gchat_text,
            gchat_cards=comment_bundle.gchat_cards,
            reddit_post_id=pos.metadata.get("reddit_post_id"),
            reddit_comment_body=comment_bundle.reddit_markdown,
            label=decision.action.value.lower(),
            reply_broadcast=self.settings.notifications.broadcast_management_updates,
        )
        return True

    async def _maybe_notify_drawdown_warning(
        self,
        pos: Position,
        state: MarketStateSnapshot,
        profile: SymbolProfile,
    ) -> bool:
        levels = self.settings.notifications.drawdown_warning_levels_r
        if not levels:
            return False
        cur_r = pos.unrealized_r()
        if cur_r >= 0.0 or pos.r_for_price(pos.current_stop) >= 0.0:
            return False

        thresholds = sorted({round(float(lvl), 2) for lvl in levels if float(lvl) < 0.0}, reverse=True)
        warned = {round(float(x), 2) for x in pos.metadata.get("warned_drawdown_levels", [])}
        crossed = [lvl for lvl in thresholds if cur_r <= lvl and lvl not in warned]
        if not crossed:
            return False

        deepest = min(crossed)
        warned.update(crossed)
        pos.metadata["warned_drawdown_levels"] = sorted(warned, reverse=True)
        self.storage.upsert_position(pos)

        if deepest <= -0.75:
            warning_kind = "DANGER_ZONE"
            headline = "🚨 DANGER ZONE · NEAR STOP"
            priority = AlertPriority.CRITICAL
            note = "CRITICAL"
            label = "danger_zone"
        else:
            warning_kind = "DRAWDOWN_WARNING"
            headline = "⚠️ RISK WARNING · DRAWDOWN"
            priority = AlertPriority.WARNING
            note = "PRESSURE"
            label = "risk_warning"

        comment_bundle = build_position_warning_comment_bundle(
            pos,
            state,
            profile,
            warning_kind=warning_kind,
            headline=headline,
            note=note,
            management_cfg=self.settings.management,
        )
        await self.notifier.notify_trade_comment(
            dedupe_key=f"warn:{pos.trade_id}:dd:{deepest:.2f}",
            trade_id=pos.trade_id,
            priority=priority,
            channel=pos.metadata.get("slack_channel") or profile.slack_channel,
            thread_ts=pos.metadata.get("slack_thread_ts"),
            slack_text=comment_bundle.slack_text,
            slack_blocks=comment_bundle.slack_blocks,
            slack_color=comment_bundle.slack_color,
            gchat_space=pos.metadata.get("gchat_space") or profile.gchat_space,
            gchat_channel_key=pos.metadata.get("gchat_channel_key") or profile.gchat_channel_key,
            gchat_thread_name=pos.metadata.get("gchat_thread_name"),
            gchat_thread_key=pos.metadata.get("gchat_thread_key") or f"trade-{pos.trade_id}",
            gchat_text=comment_bundle.gchat_text,
            gchat_cards=comment_bundle.gchat_cards,
            reddit_post_id=pos.metadata.get("reddit_post_id"),
            reddit_comment_body=comment_bundle.reddit_markdown,
            label=label,
            reply_broadcast=self.settings.notifications.broadcast_management_updates,
        )
        return True

    async def _maybe_notify_thesis_warning(
        self,
        pos: Position,
        signal: TradeSignal,
        state: MarketStateSnapshot,
        profile: SymbolProfile,
        *,
        already_notified: bool,
        entered_momentum_decay: bool,
    ) -> bool:
        if not self.settings.notifications.notify_thesis_warnings:
            return False

        # Reset warning escalation floor when momentum cleanly resumes acceleration
        if signal.signal_type == SignalType.MOMENTUM_STRENGTHENING:
            if int(pos.metadata.get("last_thesis_warning_rank", 0)) > 0:
                pos.metadata["last_thesis_warning_rank"] = 0
                self.storage.upsert_position(pos)
            return False

        if already_notified:
            return False

        if signal.signal_type == SignalType.EXIT_WARNING:
            warn_kind = "EXIT_WARNING"
            rank = 3
            headline = "🚨 EXIT WARNING · STRONG REVERSAL"
            priority = AlertPriority.CRITICAL
            note = "CRITICAL"
            label = "exit_warning"
        elif signal.signal_type == SignalType.REVERSAL_WARNING:
            warn_kind = "REVERSAL_WARNING"
            rank = 2
            headline = "⚠️ REVERSAL WARNING · MOMENTUM SHIFT"
            priority = AlertPriority.WARNING
            note = "PRESSURE"
            label = "reversal_warning"
        elif signal.signal_type == SignalType.MOMENTUM_WEAKENING or entered_momentum_decay:
            warn_kind = "MOMENTUM_WEAKENING"
            rank = 1
            headline = "🟡 TREND WEAKENING · MOMENTUM FADING"
            priority = AlertPriority.NOTICE
            note = "WATCH"
            label = "momentum_weakening"
        else:
            return False

        prev_rank = int(pos.metadata.get("last_thesis_warning_rank", 0))
        prev_bar = int(pos.metadata.get("last_thesis_warning_bar", -9999))
        if self.settings.notifications.thesis_warning_escalation_only:
            if rank <= prev_rank:
                return False
        else:
            cooldown = self.settings.notifications.thesis_warning_cooldown_bars
            if rank <= prev_rank and (pos.bars_held - prev_bar) < cooldown:
                return False

        pos.metadata["last_thesis_warning_rank"] = rank
        pos.metadata["last_thesis_warning_bar"] = pos.bars_held
        self.storage.upsert_position(pos)

        comment_bundle = build_position_warning_comment_bundle(
            pos,
            state,
            profile,
            warning_kind=warn_kind,
            headline=headline,
            note=note,
            management_cfg=self.settings.management,
        )
        await self.notifier.notify_trade_comment(
            dedupe_key=f"warn:{pos.trade_id}:thesis:{warn_kind}:{pos.bars_held}",
            trade_id=pos.trade_id,
            priority=priority,
            channel=pos.metadata.get("slack_channel") or profile.slack_channel,
            thread_ts=pos.metadata.get("slack_thread_ts"),
            slack_text=comment_bundle.slack_text,
            slack_blocks=comment_bundle.slack_blocks,
            slack_color=comment_bundle.slack_color,
            gchat_space=pos.metadata.get("gchat_space") or profile.gchat_space,
            gchat_channel_key=pos.metadata.get("gchat_channel_key") or profile.gchat_channel_key,
            gchat_thread_name=pos.metadata.get("gchat_thread_name"),
            gchat_thread_key=pos.metadata.get("gchat_thread_key") or f"trade-{pos.trade_id}",
            gchat_text=comment_bundle.gchat_text,
            gchat_cards=comment_bundle.gchat_cards,
            reddit_post_id=pos.metadata.get("reddit_post_id"),
            reddit_comment_body=comment_bundle.reddit_markdown,
            label=label,
            reply_broadcast=self.settings.notifications.broadcast_management_updates,
        )
        return True

    async def _monitor_open_position_intrabar(
        self,
        pos: Position,
        bar: Candle,
        profile: SymbolProfile,
    ) -> None:
        """Continuously monitor open positions intra-bar for stop hits and protective upgrades."""
        if pos not in self.open_positions:
            return
        pos.update_mark(bar.close, bar.high, bar.low, bar.timestamp, is_new_bar=False)
        state = self.market_states.get(pos.symbol)
        if state is None:
            self.storage.upsert_position(pos)
            return

        stop_mgr = self.trade_manager.stop_manager
        if stop_mgr.check_stop_hit(pos, bar.high, bar.low):
            await self._close_position(
                pos,
                pos.current_stop,
                self._classify_stop_exit_reason(pos),
                state,
                profile,
            )
            return
        if stop_mgr.check_take_profit_hit(pos, bar.high, bar.low) and pos.take_profit is not None:
            await self._close_position(
                pos,
                pos.take_profit,
                ExitReason.TAKE_PROFIT,
                state,
                profile,
            )
            return

        cur_r = pos.unrealized_r()
        mgmt = self.settings.management
        prev_stop = pos.current_stop
        action: ManagementAction | None = None
        target_stage = pos.stage
        reason = ""
        cand = prev_stop

        if cur_r >= mgmt.strong_profit_trigger_r or pos.stage == TradeStage.TRAILING:
            cand = stop_mgr.compute_dynamic_trailing_stop(pos, state, profile)
            action = ManagementAction.TRAIL
            target_stage = TradeStage.TRAILING
            reason = "intrabar_dynamic_trailing"
        elif cur_r >= mgmt.profit_lock_trigger_r:
            cand = stop_mgr.compute_profit_lock_stop(pos, mgmt.profit_lock_floor_r)
            action = ManagementAction.LOCK_PROFIT
            target_stage = TradeStage.PROFIT_PROTECTION
            reason = "intrabar_profit_lock"
        elif cur_r >= mgmt.breakeven_trigger_r and pos.r_for_price(prev_stop) < mgmt.breakeven_buffer_r:
            cand = stop_mgr.compute_breakeven_stop(pos)
            action = ManagementAction.MOVE_TO_BREAKEVEN
            target_stage = TradeStage.PROFITABLE
            reason = "intrabar_breakeven_protection"

        if action is not None and stop_mgr.is_better_stop(pos.direction, cand, prev_stop):
            decision = ManagementDecision(
                action=action,
                reason=reason,
                confidence=0.85,
                risk_state=self._current_risk_state().level.value,
                target_stage=target_stage,
                new_stop_price=cand,
                timestamp=bar.timestamp,
            )
            event = self.trade_manager.apply_decision(pos, decision)
            self.storage.upsert_position(pos)
            if event is not None:
                self.storage.record_management_event(event)
                await self._maybe_notify_management_event(pos, prev_stop, decision, event, state, profile)
            return

        await self._maybe_notify_drawdown_warning(pos, state, profile)
        self.storage.upsert_position(pos)

    async def _close_position(self, pos: Position, exit_price: float, reason: ExitReason, state: MarketStateSnapshot, profile) -> None:
        if self.settings.mode == OperatingMode.LIVE_TRADING and self.execution.live_broker is not None:
            fill_exit = await self.execution.live_broker.execute_exit(pos)
        else:
            fill_exit = self.execution.paper_broker.execute_exit(pos, profile, exit_price)

        closed = self.trade_manager.build_closed_trade(pos, fill_exit, reason, state)
        self.storage.save_closed_trade(closed, idempotency_key=pos.idempotency_key)
        if pos in self.open_positions:
            self.open_positions.remove(pos)

        if not self.is_balance_free_signal_mode:
            self.daily_pnl += closed.pnl
            self.account.balance += closed.pnl
            self.consecutive_losses = 0 if closed.pnl >= 0 else self.consecutive_losses + 1
        self.latest_action = f"CLOSED:{reason.value}"
        self.latest_reason = closed.attribution_summary

        close_bundle = build_trade_closed_comment_bundle(closed, state, profile, self.settings.management)
        await self.notifier.notify_trade_comment(
            dedupe_key=f"close:{closed.trade_id}",
            trade_id=closed.trade_id,
            priority=AlertPriority.NOTICE,
            channel=pos.metadata.get("slack_channel") or profile.slack_channel,
            thread_ts=pos.metadata.get("slack_thread_ts"),
            slack_text=close_bundle.slack_text,
            slack_blocks=close_bundle.slack_blocks,
            slack_color=close_bundle.slack_color,
            gchat_space=pos.metadata.get("gchat_space") or profile.gchat_space,
            gchat_channel_key=pos.metadata.get("gchat_channel_key") or profile.gchat_channel_key,
            gchat_thread_name=pos.metadata.get("gchat_thread_name"),
            gchat_thread_key=pos.metadata.get("gchat_thread_key") or f"trade-{closed.trade_id}",
            gchat_text=close_bundle.gchat_text,
            gchat_cards=close_bundle.gchat_cards,
            reddit_post_id=pos.metadata.get("reddit_post_id"),
            reddit_comment_body=close_bundle.reddit_markdown,
            label="closed",
            reply_broadcast=True,
        )

        if not self.is_balance_free_signal_mode:
            risk_state = self._current_risk_state()
            if not risk_state.entries_allowed:
                self.storage.record_risk_event(risk_state, "circuit_breaker", ",".join(risk_state.reasons))
                gchat_risk_text, gchat_risk_cards = GoogleChatNotifier.format_risk_alert(
                    risk_state, self.settings.risk.max_daily_loss
                )
                await self.notifier.notify(
                    dedupe_key=f"risk:{risk_state.level.value}",
                    priority=AlertPriority.CRITICAL,
                    slack_text=SlackNotifier.format_risk_alert(risk_state, self.settings.risk.max_daily_loss),
                    gchat_text=gchat_risk_text,
                    gchat_cards=gchat_risk_cards,
                    gchat_space=self.settings.notifications.gchat_space,
                    gchat_channel_key="trading",
                )

    def _current_risk_state(self) -> RiskState:
        return self.risk_manager.evaluate_risk_state(
            self.account.balance,
            self.open_positions,
            self.daily_pnl,
            self.consecutive_losses,
        )

    def _snapshot_dashboard(self) -> DashboardState:
        rs = self._current_risk_state()
        daily_r = self.daily_pnl / max(self.account.balance * self.settings.risk.risk_per_trade, 1.0)
        return DashboardState(
            api_connected=self.client.is_connected,
            engine_status="RUNNING",
            mode=self.settings.mode.value,
            market_states=self.market_states,
            open_positions=self.open_positions,
            risk_state=rs,
            latest_action=self.latest_action,
            latest_reason=self.latest_reason,
            daily_pnl_r=daily_r,
        )

    async def _on_ws_disconnect(self, reason: str) -> None:
        self.storage.record_system_event(AlertPriority.WARNING, "deriv_ws", f"Disconnected: {reason}")
        await self.bus.publish(EngineEvent("deriv.disconnected", AlertPriority.WARNING, {"reason": reason}))

    async def _on_ws_reconnect(self) -> None:
        self.storage.record_system_event(AlertPriority.NOTICE, "deriv_ws", "Reconnected successfully")
        await self.bus.publish(EngineEvent("deriv.reconnected", AlertPriority.NOTICE, {}))

    async def _on_malformed_msg(self, detail: str) -> None:
        self.storage.record_system_event(AlertPriority.WARNING, "deriv_ws", detail)

    def request_stop(self) -> None:
        self._stop_event.set()

    def install_signal_handlers(self) -> None:
        for name in ("SIGINT", "SIGTERM"):
            sig = getattr(os_signal, name, None)
            if sig is not None:
                try:
                    os_signal.signal(sig, lambda _s, _f: self.request_stop())
                except (OSError, ValueError):
                    pass

    async def _publish_analysis_signal(
        self,
        signal: TradeSignal,
        state: MarketStateSnapshot,
        profile: SymbolProfile,
        cap_reason: str,
    ) -> None:
        """Broadcast rich analysis signal card when portfolio/group exposure cap is already full."""
        assert signal.direction is not None
        preview_pos = Position(
            trade_id=f"SIG-{signal.signal_id[:8].upper()}",
            idempotency_key=f"sig:{signal.signal_id}",
            symbol=signal.symbol,
            direction=signal.direction,
            stage=TradeStage.PENDING,
            entry_price=signal.entry_price,
            current_price=signal.entry_price,
            initial_stop=signal.suggested_stop,
            current_stop=signal.suggested_stop,
            take_profit=None,
            stake=0.0,
            remaining_fraction=1.0,
            multiplier=profile.multiplier,
            initial_risk_amount=0.0,
            initial_risk_distance=signal.initial_risk_distance,
            opened_at=signal.timestamp,
            last_updated_at=signal.timestamp,
            policy=self.settings.management.policy,
        )
        history = self.storage.load_closed_trades(limit=500)
        bundle = build_trade_opened_bundle(
            position=preview_pos,
            signal=signal,
            market_state=state,
            symbol_cfg=profile,
            management_cfg=self.settings.management,
            risk_pct=self.settings.risk.risk_per_trade,
            symbol_history_trades=history,
        )
        target_channel = profile.slack_channel or self.settings.notifications.slack_channel
        slack_text = f"⚡ *SIGNAL WATCH* · {bundle.slack_text}"
        await self.notifier.notify_trade_opened(
            trade_id=preview_pos.trade_id,
            channel=target_channel,
            slack_text=slack_text,
            slack_blocks=bundle.slack_blocks,
            slack_color=bundle.slack_color,
            gchat_space=profile.gchat_space,
            gchat_channel_key=profile.gchat_channel_key,
            gchat_text=f"⚡ *SIGNAL WATCH* · {bundle.gchat_text}",
            gchat_cards=bundle.gchat_cards,
            gchat_thread_key=f"sig-{preview_pos.trade_id}",
            reddit_title=f"[SIGNAL WATCH] {bundle.title}",
            reddit_body=f"⚡ *Signal Watch · Exposure cap active*\n\n{bundle.reddit_markdown}",
            reddit_flair=profile.reddit_flair,
        )

    @staticmethod
    def _is_rate_limit_error(exc: Exception) -> bool:
        if not isinstance(exc, DerivAPIError):
            return False
        return "ratelimit" in exc.code.lower() or "rate limit" in exc.message.lower()

    def _ordered_poll_profiles(self, open_syms: set[str]) -> list[SymbolProfile]:
        """Prioritize open positions first, then round-robin all open scan symbols so none starve."""
        enabled = self.settings.enabled_symbols()
        active_open = sorted(
            (p for p in enabled if p.symbol in open_syms),
            key=lambda p: p.symbol,
        )
        scan_pool = sorted(
            (p for p in enabled if p.symbol not in open_syms and p.exchange_is_open),
            key=lambda p: p.symbol,
        )
        if not scan_pool:
            return active_open
        offset = self._sweep_cursor % len(scan_pool)
        rotated = scan_pool[offset:] + scan_pool[:offset]
        return active_open + rotated

    async def _poll_sweep_loop(self) -> None:
        """Periodically poll all active Deriv symbols for newly closed candles without repainting."""
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self.settings.deriv.poll_interval_sec,
                )
                break
            except TimeoutError:
                pass

            if not self.client.is_connected:
                continue

            try:
                now_mono = time.monotonic()
                if (
                    self.settings.deriv.discover_all_symbols
                    and (now_mono - self._last_symbol_refresh) >= self.settings.deriv.symbol_refresh_sec
                ):
                    try:
                        refreshed = await discover_active_symbols(self.client, overrides=self.settings.symbols)
                        if refreshed:
                            self.settings.symbols = refreshed
                            self._last_symbol_refresh = now_mono
                            for prof in refreshed.values():
                                if prof.enabled:
                                    self._ensure_analyzer(prof)
                    except Exception as exc:
                        logger.debug("Periodic symbol refresh skipped: %s", exc)
                    try:
                        pruned = self.storage.prune_market_states(keep_rows=25000)
                        if pruned > 0:
                            logger.info("Pruned %d old market_states rows from SQLite", pruned)
                    except Exception as exc:
                        logger.debug("SQLite market_states prune skipped: %s", exc)

                now_epoch = int(datetime.now(UTC).timestamp())
                open_syms = {p.symbol for p in self.open_positions}
                profiles = self._ordered_poll_profiles(open_syms)

                for profile in profiles:
                    if self._stop_event.is_set() or not self.client.is_connected:
                        break
                    is_open_pos = profile.symbol in open_syms
                    if not profile.exchange_is_open and not is_open_pos:
                        continue
                    now_poll_mono = time.monotonic()
                    if not is_open_pos and now_poll_mono < self._symbol_backoff_until.get(profile.symbol, 0.0):
                        self._sweep_cursor += 1
                        continue
                    tf = self.settings.resolved_timeframe_for(profile)
                    last_ep = self.market_data.last_closed_epoch(profile.symbol, tf)
                    want_provisional = (
                        profile.exchange_is_open
                        and not is_open_pos
                        and isinstance(self.signal_engine, EarlyTrendSignalEngine)
                        and self.settings.signal_engine.enable_provisional_intrabar
                    )
                    bar_rolled = last_ep is None or (now_epoch // tf) > (last_ep // tf)
                    if not (bar_rolled or is_open_pos or want_provisional):
                        if not is_open_pos:
                            self._sweep_cursor += 1
                        continue

                    if not is_open_pos:
                        self._sweep_cursor += 1

                    try:
                        new_candles, forming_bar = await self.market_data.poll_candles_and_forming(
                            profile.symbol, tf, count=5
                        )
                        self._symbol_backoff_until.pop(profile.symbol, None)
                        for c in new_candles:
                            await self.on_closed_candle(c)
                        ran_closed = bool(new_candles)
                    except DerivAPIError as exc:
                        if self._is_rate_limit_error(exc):
                            if (time.monotonic() - self._last_rate_limit_warn) >= 30.0:
                                self._last_rate_limit_warn = time.monotonic()
                                logger.warning(
                                    "Deriv rate limit hit on %s (%s); pausing 4s and yielding sweep",
                                    profile.symbol,
                                    exc.code,
                                )
                            await asyncio.sleep(4.0)
                            break
                        self._symbol_backoff_until[profile.symbol] = time.monotonic() + 300.0
                        logger.warning(
                            "Backing off %s for 300s after DerivAPIError(%s): %s",
                            profile.symbol,
                            exc.code,
                            exc.message,
                        )
                        continue
                    except ConnectionError as exc:
                        logger.debug("Sweep paused on connection loss (%s): %s", profile.symbol, exc)
                        break
                    except Exception as exc:
                        logger.debug("Poll error for %s (%ds): %s", profile.symbol, tf, exc)
                        continue

                    if forming_bar is None or ran_closed:
                        continue

                    if profile.symbol in open_syms:
                        try:
                            for pos in list(self.open_positions):
                                if pos.symbol == profile.symbol:
                                    await self._monitor_open_position_intrabar(pos, forming_bar, profile)
                        except Exception as exc:
                            logger.debug("Intra-bar monitor error for %s (%ds): %s", profile.symbol, tf, exc)
                    elif want_provisional and isinstance(self.signal_engine, EarlyTrendSignalEngine):
                        try:
                            elapsed = max(0.0, float(now_epoch - forming_bar.epoch))
                            progress = min(1.0, elapsed / max(float(tf), 1.0))
                            if (
                                progress >= self.settings.signal_engine.provisional_min_bar_progress
                                and self._provisional_seen_epoch.get(profile.symbol) != forming_bar.epoch
                            ):
                                analyzer = self.analyzers.get(profile.symbol)
                                prov_state = analyzer.peek_provisional(forming_bar, bar_progress=progress) if analyzer else None
                                if prov_state is not None and prov_state.early_trend is not None:
                                    prov_sig = self.signal_engine.evaluate_provisional(
                                        prov_state,
                                        prov_state.early_trend,
                                        profile,
                                        bar_progress=progress,
                                    )
                                    if prov_sig.signal_type in (SignalType.NEW_OPPORTUNITY, SignalType.CONTINUATION):
                                        self._provisional_seen_epoch[profile.symbol] = forming_bar.epoch
                                        self.storage.record_signal(prov_sig, executed=False)
                                        logger.info(
                                            "PROVISIONAL %s signal on %s (%s %d%% bar): edge=%.4f conf=%.2f",
                                            prov_sig.direction.value if prov_sig.direction else "",
                                            profile.symbol,
                                            f"M{max(1, tf // 60)}",
                                            round(progress * 100),
                                            prov_sig.metadata.get("edge_long", 0.0),
                                            prov_sig.confidence,
                                        )
                                        if self.settings.signal_engine.allow_provisional_execution:
                                            await self._execute_and_publish_entry(prov_sig, prov_state, profile)
                                        elif self.settings.notifications.send_unentered_analysis_signals:
                                            await self._publish_analysis_signal(prov_sig, prov_state, profile, "provisional_signal_watch")
                        except Exception as exc:
                            logger.debug("Provisional intrabar scan error for %s (%ds): %s", profile.symbol, tf, exc)

                self._poll_sweeps += 1
                if self._poll_sweeps % 30 == 0:
                    logger.info(
                        "Signal engine heartbeat: sweeps=%d open_signals=%d published=%d symbols=%d",
                        self._poll_sweeps,
                        len(self.open_positions),
                        self._signals_published,
                        len(self.market_states),
                    )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Unexpected error in poll sweep iteration; continuing")

    async def shutdown(self) -> None:
        if self._poll_task is not None and not self._poll_task.done():
            self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass
        for pos in self.open_positions:
            self.storage.upsert_position(pos)
        await self.client.close()
        self.storage.close()
        logger.info("Engine shut down cleanly")

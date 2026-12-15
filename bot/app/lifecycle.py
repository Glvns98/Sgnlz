"""Live VICE-5 Engine Orchestrator: zero-filter signal release across Slack, Google Chat & Reddit.

Operational contracts enforced:
  1. Strictly decoupled Brain (`VICE5Brain`) vs. Execution/Notification layer.
  2. Zero look-ahead causal hydration (rebuilding 14-session Noise Area from historical 5m bars).
  3. Zero post-brain signal filtering: every valid VICE-5 Bar-1 signal (both
     ENTER_MARKETABLE_LIMIT and PLACE_PASSIVE_RETEST_LIMIT) and every position lifecycle event
     is released immediately without sweep caps, confidence cutoffs, balance caps, or cooldowns.
  4. Structured Rejection Auditing: every SignalDecision (reason_codes + diagnostics) is logged
     to SQLite and JSONL so regime shifts and friction spikes are immediately observable.
  5. Strict ET (America/New_York) clock normalization & economic calendar feed.
"""

from __future__ import annotations

import asyncio
import logging
import signal as os_signal
import time
from datetime import UTC, datetime

from bot.app.logging_setup import DecisionAuditLogger
from bot.config.settings import EngineSettings, SymbolProfile
from bot.core.enums import (
    AlertPriority,
    OperatingMode,
    RiskLevel,
    TradeStage,
)
from bot.core.models import Candle, Position, RiskState
from bot.deriv.client import DerivAPIClient, DerivAPIError
from bot.deriv.discovery import discover_active_symbols, gchat_channel_key_for_profile
from bot.deriv.market_data import MarketDataEngine
from bot.notifications.formatter import (
    CommentBundle,
    build_management_comment_bundle,
    build_pending_order_comment_bundle,
    build_trade_closed_comment_bundle,
    build_trade_opened_bundle,
)
from bot.notifications.gchat import GoogleChatNotifier
from bot.notifications.router import NotificationRouter
from bot.notifications.slack import SlackNotifier
from bot.storage.database import SQLiteStorageEngine
from bot.strategy.calendar import (
    EconomicCalendar,
    SessionTracker,
    bar_close_et,
    parse_et_timestamp,
    session_key_for_bar,
)
from bot.strategy.calibration import build_asset_config, candle_to_bar5m
from bot.strategy.signal_bridge import (
    build_closed_trade_from_decision,
    build_management_event_from_decision,
    build_market_state_from_brain,
    build_opened_signal_and_position,
    restore_brain_state_from_position,
    sync_position_brain_metadata,
)
from bot.strategy.vice5_brain import (
    AssetConfig,
    Bar5m,
    Direction,
    OrderAction,
    SignalDecision,
    VICE5Brain,
)

logger = logging.getLogger(__name__)


class VICE5Orchestrator:
    """Coordinates live 5-minute VICE-5 market analysis and unconditional valid-signal release."""

    def __init__(
        self,
        settings: EngineSettings,
        *,
        calendar: EconomicCalendar | None = None,
        storage: SQLiteStorageEngine | None = None,
        notifier: NotificationRouter | None = None,
    ) -> None:
        self.settings = settings
        self.calendar = calendar or EconomicCalendar.from_file(
            settings.vice5.calendar_path,
            window_minutes=settings.vice5.news_blackout_minutes,
        )
        self.storage = storage or SQLiteStorageEngine(settings.storage.sqlite_path)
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
        self.notifier = notifier or NotificationRouter(
            settings.notifications,
            cooldown_sec=0.0 if settings.notifications.release_all_valid_signals else 30.0,
        )
        self.client = DerivAPIClient(
            settings.deriv,
            public_only=(settings.mode == OperatingMode.ANALYSIS_ONLY),
            on_disconnect=self._on_ws_disconnect,
            on_reconnect=self._on_ws_reconnect,
        )
        self.market_data = MarketDataEngine(self.client)
        self.session_tracker = SessionTracker()

        self.profiles: dict[str, SymbolProfile] = dict(settings.symbols)
        self.brains: dict[str, VICE5Brain] = {}
        self.active_positions: dict[str, Position] = {}
        self._cached_sigma_symbols: set[str] = set()
        self._halted_notified_session: dict[str, str] = {}
        self._symbol_backoff_until: dict[str, float] = {}
        self._stop_event = asyncio.Event()
        self._poll_task: asyncio.Task[None] | None = None
        self._last_symbol_refresh: float = 0.0
        self._poll_sweeps: int = 0
        self.signals_released: int = 0
        self.decisions_evaluated: int = 0

    # -------------------------------------------------------------------------
    # Brain Registration & Calibration
    # -------------------------------------------------------------------------

    def get_or_create_brain(
        self,
        profile: SymbolProfile,
        *,
        reference_price: float = 100.0,
        asset_config_override: AssetConfig | None = None,
    ) -> VICE5Brain:
        brain = self.brains.get(profile.symbol)
        if brain is not None:
            return brain
        cfg = asset_config_override or build_asset_config(
            profile,
            self.settings.vice5,
            reference_price=reference_price,
        )
        brain = VICE5Brain(cfg, account_equity=self.settings.vice5.account_equity)
        cached_sigma = self.storage.load_noise_sigma(profile.symbol)
        if cached_sigma:
            brain.preload_noise_sigma(cached_sigma)
            self._cached_sigma_symbols.add(profile.symbol)
        self.brains[profile.symbol] = brain
        self.profiles[profile.symbol] = profile
        return brain

    def register_brain(self, profile: SymbolProfile, brain: VICE5Brain) -> None:
        """Explicitly bind a pre-configured VICE5Brain (e.g., Equities/CME/Crypto presets)."""
        self.profiles[profile.symbol] = profile
        self.brains[profile.symbol] = brain

    # -------------------------------------------------------------------------
    # Core Bar-Close Event Pipeline (Strictly Causal, Zero Filtering)
    # -------------------------------------------------------------------------

    def hydrate_candles(
        self,
        profile: SymbolProfile,
        candles: list[Candle],
        *,
        volumes: list[float] | None = None,
    ) -> VICE5Brain:
        """
        Causally warm up a symbol's VICE5Brain from historical closed 5m candles.

        Rebuilds 14-session Time-of-Day Noise Area, 20-session ATR median, Session VWAP/TWAP,
        EMA(20), VCR, CHOP(14), ER(10), and Opening Range without emitting historical alerts.
        """
        ref_px = candles[-1].close if candles else 100.0
        brain = self.get_or_create_brain(profile, reference_price=ref_px)
        asset_cls = brain.cfg.asset_class

        for idx, candle in enumerate(candles):
            rolled, _, prev_close = self.session_tracker.session_rollover_needed(
                profile.symbol,
                candle.epoch,
                asset_cls,
                timeframe_sec=candle.timeframe_sec,
                submarket=profile.submarket,
            )
            _, _, dt_et = bar_close_et(candle.epoch, candle.timeframe_sec)
            if rolled:
                is_half = self.calendar.is_half_day(dt_et, asset_class=asset_cls)
                is_daily_reset = profile.submarket.lower() in ("random_daily", "daily_reset")
                brain.start_new_session(
                    session_open=candle.open,
                    prev_close=prev_close if prev_close is not None else candle.open,
                    is_half_day=is_half,
                    preserve_open_position=(brain.cfg.eod_flatten_hhmm == "" and not is_daily_reset),
                    reset_price_continuity=is_daily_reset,
                )
            vol = volumes[idx] if (volumes is not None and idx < len(volumes)) else None
            bar = candle_to_bar5m(
                candle,
                profile,
                self.calendar,
                volume=vol,
                positive_gamma_pin=profile.symbol in self.settings.vice5.positive_gamma_pin_symbols,
            )
            brain.warmup_bar(bar)
            self.session_tracker.record_close(profile.symbol, candle.close)

        sigma = brain.export_noise_sigma()
        if sigma and profile.symbol not in self._cached_sigma_symbols:
            self.storage.save_noise_sigma(profile.symbol, sigma)
            self._cached_sigma_symbols.add(profile.symbol)
        return brain

    async def process_closed_candle(
        self,
        candle: Candle,
        profile: SymbolProfile,
        *,
        volume: float | None = None,
        live_spread_price: float | None = None,
        observed_slippage_price: float | None = None,
    ) -> SignalDecision:
        """Process one newly closed 5-minute candle: rollover -> VICE5Brain -> audit -> release."""
        brain = self.get_or_create_brain(profile, reference_price=candle.close)
        asset_cls = brain.cfg.asset_class

        rolled, sess_key, prev_close = self.session_tracker.session_rollover_needed(
            profile.symbol,
            candle.epoch,
            asset_cls,
            timeframe_sec=candle.timeframe_sec,
            submarket=profile.submarket,
        )
        _, _, dt_et = bar_close_et(candle.epoch, candle.timeframe_sec)
        if rolled:
            is_half = self.calendar.is_half_day(dt_et, asset_class=asset_cls)
            is_daily_reset = profile.submarket.lower() in ("random_daily", "daily_reset")
            keep_open = brain.cfg.eod_flatten_hhmm == "" and not is_daily_reset
            # Settle/cancel any position that cannot carry across session rollover (e.g. Daily Reset)
            if not keep_open and profile.symbol in self.active_positions:
                roll_bar = candle_to_bar5m(candle, profile, self.calendar)
                if brain.position is not None:
                    exit_px = (
                        prev_close
                        if (is_daily_reset and prev_close is not None)
                        else candle.open
                    )
                    roll_dec = brain._close_position_r(
                        exit_px,
                        "EOD_FLATTEN",
                        roll_bar,
                    )
                    self.storage.record_decision(roll_dec)
                    await self._handle_full_exit(brain, roll_dec, roll_bar, profile)
                elif brain.pending_order is not None:
                    brain.pending_order = None
                    cancel_dec = SignalDecision(
                        roll_bar.timestamp_et,
                        profile.symbol,
                        brain.state,
                        OrderAction.CANCEL_PENDING_LIMIT,
                        Direction.FLAT,
                        ["PASSIVE_RETEST_CANCELLED_SESSION_OR_NEWS"],
                    )
                    self.storage.record_decision(cancel_dec)
                    await self._handle_passive_retest_cancelled(cancel_dec, profile)
                else:
                    orphan = self.active_positions.pop(profile.symbol, None)
                    if orphan is not None:
                        self.storage.delete_position(orphan.trade_id)
            brain.start_new_session(
                session_open=candle.open,
                prev_close=prev_close if prev_close is not None else candle.open,
                is_half_day=is_half,
                preserve_open_position=keep_open,
                reset_price_continuity=is_daily_reset,
            )
            sigma = brain.export_noise_sigma()
            if sigma:
                self.storage.save_noise_sigma(profile.symbol, sigma)

        bar = candle_to_bar5m(
            candle,
            profile,
            self.calendar,
            volume=volume,
            live_spread_price=live_spread_price,
            observed_slippage_price=observed_slippage_price,
            positive_gamma_pin=profile.symbol in self.settings.vice5.positive_gamma_pin_symbols,
        )
        decision = await self.process_bar(bar, profile, session_key=sess_key)
        self.session_tracker.record_close(profile.symbol, candle.close)
        return decision

    async def process_bar(
        self,
        bar: Bar5m,
        profile: SymbolProfile,
        *,
        session_key: str = "",
    ) -> SignalDecision:
        """
        Evaluate a normalized Bar5m directly through VICE5Brain, audit the decision,
        and release EVERY valid signal and lifecycle event unconditionally.
        """
        brain = self.get_or_create_brain(profile, reference_price=bar.close)
        prev_pos = self.active_positions.get(profile.symbol)
        prev_stop = prev_pos.current_stop if prev_pos is not None else None

        decision = brain.on_bar_close(bar)
        self.decisions_evaluated += 1

        # Checklist #3: Persist EVERY SignalDecision (entries, lifecycle & rejections)
        self.storage.record_decision(decision)
        self.audit_log.log_vice5_decision(
            decision,
            trade_id=prev_pos.trade_id if prev_pos is not None else None,
        )

        # Update active mark / MFE / MAE on open positions before formatting updates
        if prev_pos is not None and prev_pos.stage != TradeStage.PENDING:
            ts_utc = (
                parse_et_timestamp(bar.timestamp_et).astimezone(UTC)
                if bar.timestamp_et
                else datetime.now(UTC)
            )
            prev_pos.update_mark(bar.close, bar.high, bar.low, ts_utc, is_new_bar=True)

        # Dispatch EVERY actionable VICE-5 decision without filtering any valid signal
        if decision.action in (
            OrderAction.ENTER_MARKETABLE_LIMIT,
            OrderAction.PLACE_PASSIVE_RETEST_LIMIT,
        ):
            await self._release_valid_entry_signal(brain, decision, bar, profile)
        elif (
            decision.action == OrderAction.NO_ACTION
            and "PASSIVE_RETEST_LIMIT_FILLED" in decision.reason_codes
        ):
            await self._handle_passive_retest_filled(brain, decision, bar, profile)
        elif decision.action == OrderAction.CANCEL_PENDING_LIMIT:
            await self._handle_passive_retest_cancelled(decision, profile)
        elif decision.action == OrderAction.SCALE_OUT_PARTIAL:
            await self._handle_partial_scale_out(brain, decision, bar, profile, prev_stop)
        elif decision.action == OrderAction.UPDATE_STOP:
            await self._handle_stop_ratchet(brain, decision, bar, profile, prev_stop)
        elif decision.action == OrderAction.EXIT_FULL:
            await self._handle_full_exit(brain, decision, bar, profile)
        elif decision.action == OrderAction.HALT_SYSTEM:
            await self._handle_daily_halt(brain, decision, profile, session_key=session_key)
        elif prev_pos is not None and profile.symbol in self.active_positions:
            # Persist updated mark/MFE/MAE/bars_held/pending TTL on HOLD / WAITING bars
            sync_position_brain_metadata(prev_pos, brain)
            self.storage.upsert_position(prev_pos)

        return decision

    # -------------------------------------------------------------------------
    # Unconditional Notification Publishers (Slack + Google Chat + Reddit)
    # -------------------------------------------------------------------------

    async def _release_valid_entry_signal(
        self,
        brain: VICE5Brain,
        decision: SignalDecision,
        bar: Bar5m,
        profile: SymbolProfile,
    ) -> None:
        sig, pos, ms = build_opened_signal_and_position(
            brain,
            decision,
            bar,
            timeframe_sec=profile.primary_timeframe,
        )
        self.storage.record_signal(sig, released=True)

        bundle = build_trade_opened_bundle(
            pos,
            sig,
            ms,
            profile,
            self.settings.management,
            risk_pct=brain.cfg.risk_pct_per_trade,
        )
        gchat_key = gchat_channel_key_for_profile(profile)
        thread_key = f"trade-{pos.trade_id}"

        slack_res, reddit_res, gchat_res = await self.notifier.notify_trade_opened(
            trade_id=pos.trade_id,
            channel=profile.slack_channel,
            slack_text=bundle.slack_text,
            slack_blocks=bundle.slack_blocks,
            reddit_title=bundle.title,
            reddit_body=bundle.reddit_markdown,
            reddit_flair=profile.reddit_flair,
            slack_color=bundle.slack_color,
            gchat_space=profile.gchat_space,
            gchat_channel_key=gchat_key,
            gchat_text=bundle.gchat_text,
            gchat_cards=bundle.gchat_cards,
            gchat_thread_key=thread_key,
        )
        if slack_res.ts:
            pos.metadata["slack_thread_ts"] = slack_res.ts
        if gchat_res.thread_name:
            pos.metadata["gchat_thread_name"] = gchat_res.thread_name
        if gchat_res.ok:
            pos.metadata["gchat_parent_posted"] = True
        pos.metadata["gchat_thread_key"] = thread_key
        if reddit_res.post_id:
            pos.metadata["reddit_post_id"] = reddit_res.post_id

        self.active_positions[profile.symbol] = pos
        self.storage.upsert_position(pos)
        self.signals_released += 1
        logger.info(
            "RELEASED VICE-5 SIGNAL #%d | %s %s %s | entry=%s sl=%s qty=%s | %s",
            self.signals_released,
            decision.action.value,
            decision.direction.value,
            profile.symbol,
            decision.limit_price,
            decision.stop_loss,
            decision.qty,
            ",".join(decision.reason_codes),
        )

    async def _handle_passive_retest_filled(
        self,
        brain: VICE5Brain,
        decision: SignalDecision,
        bar: Bar5m,
        profile: SymbolProfile,
    ) -> None:
        pos = self.active_positions.get(profile.symbol)
        if pos is None:
            return
        if decision.limit_price is not None:
            pos.entry_price = float(decision.limit_price)
        if decision.stop_loss is not None:
            pos.current_stop = float(decision.stop_loss)
            pos.initial_stop = float(decision.stop_loss)
            pos.initial_risk_distance = abs(pos.entry_price - pos.initial_stop)
        pos.stage = TradeStage.ENTERED
        pos.current_price = bar.close
        sync_position_brain_metadata(pos, brain)
        self.storage.upsert_position(pos)

        bundle = build_pending_order_comment_bundle(
            pos,
            profile,
            filled=True,
            reason="PASSIVE_RETEST_LIMIT_FILLED",
            fill_price=decision.limit_price,
        )
        await self._post_position_thread_comment(
            pos,
            profile,
            dedupe_key=f"vice5:fill:{pos.trade_id}:{bar.timestamp_et}",
            priority=AlertPriority.NOTICE,
            bundle=bundle,
            label="passive_fill",
            reply_broadcast=self.settings.notifications.broadcast_management_updates,
        )

    async def _handle_passive_retest_cancelled(
        self,
        decision: SignalDecision,
        profile: SymbolProfile,
    ) -> None:
        pos = self.active_positions.pop(profile.symbol, None)
        if pos is None:
            return
        self.storage.delete_position(pos.trade_id)
        reason = ", ".join(decision.reason_codes) or "CANCELLED"
        bundle = build_pending_order_comment_bundle(
            pos,
            profile,
            filled=False,
            reason=reason,
        )
        await self._post_position_thread_comment(
            pos,
            profile,
            dedupe_key=f"vice5:cancel:{pos.trade_id}:{decision.timestamp_et}",
            priority=AlertPriority.NOTICE,
            bundle=bundle,
            label="passive_cancel",
            reply_broadcast=False,
        )

    async def _handle_partial_scale_out(
        self,
        brain: VICE5Brain,
        decision: SignalDecision,
        bar: Bar5m,
        profile: SymbolProfile,
        prev_stop: float | None,
    ) -> None:
        pos = self.active_positions.get(profile.symbol)
        if pos is None:
            return
        old_stop = prev_stop if prev_stop is not None else pos.current_stop
        if decision.stop_loss is not None:
            pos.current_stop = float(decision.stop_loss)
        ev = build_management_event_from_decision(pos, decision, bar, brain_pos=brain.position)
        pos.stage = ev.stage_after
        pos.management_events.append(ev)
        sync_position_brain_metadata(pos, brain)
        self.storage.upsert_position(pos)

        ms = build_market_state_from_brain(brain, bar, timeframe_sec=profile.primary_timeframe)
        bundle = build_management_comment_bundle(
            pos,
            ev,
            ms,
            profile,
            prev_stop=old_stop,
            management_cfg=self.settings.management,
        )
        await self._post_position_thread_comment(
            pos,
            profile,
            dedupe_key=f"vice5:partial:{pos.trade_id}:{bar.timestamp_et}",
            priority=AlertPriority.NOTICE,
            bundle=bundle,
            label=f"partial_{brain.cfg.hybrid_partial_r:g}r",
            reply_broadcast=self.settings.notifications.broadcast_management_updates,
        )

    async def _handle_stop_ratchet(
        self,
        brain: VICE5Brain,
        decision: SignalDecision,
        bar: Bar5m,
        profile: SymbolProfile,
        prev_stop: float | None,
    ) -> None:
        pos = self.active_positions.get(profile.symbol)
        if pos is None:
            return
        old_stop = prev_stop if prev_stop is not None else pos.current_stop
        if decision.stop_loss is not None:
            pos.current_stop = float(decision.stop_loss)
        ev = build_management_event_from_decision(pos, decision, bar, brain_pos=brain.position)
        pos.stage = ev.stage_after
        pos.management_events.append(ev)
        sync_position_brain_metadata(pos, brain)
        self.storage.upsert_position(pos)

        ms = build_market_state_from_brain(brain, bar, timeframe_sec=profile.primary_timeframe)
        bundle = build_management_comment_bundle(
            pos,
            ev,
            ms,
            profile,
            prev_stop=old_stop,
            management_cfg=self.settings.management,
        )
        await self._post_position_thread_comment(
            pos,
            profile,
            dedupe_key=f"vice5:stop:{pos.trade_id}:{bar.timestamp_et}",
            priority=AlertPriority.NOTICE,
            bundle=bundle,
            label="ratchet_stop",
            reply_broadcast=self.settings.notifications.broadcast_management_updates,
        )

    async def _handle_full_exit(
        self,
        brain: VICE5Brain,
        decision: SignalDecision,
        bar: Bar5m,
        profile: SymbolProfile,
    ) -> None:
        pos = self.active_positions.pop(profile.symbol, None)
        if pos is None:
            return
        if pos.stage == TradeStage.PENDING and "entry_price" in decision.diagnostics:
            pos.entry_price = float(decision.diagnostics["entry_price"])
            if abs(pos.entry_price - pos.initial_stop) > 0:
                pos.initial_risk_distance = abs(pos.entry_price - pos.initial_stop)
            pos.stage = TradeStage.ENTERED
        trade = build_closed_trade_from_decision(
            pos,
            decision,
            bar,
            brain_features=brain.last_features,
        )
        self.storage.record_closed_trade(trade)
        self.storage.delete_position(pos.trade_id)

        ms = build_market_state_from_brain(brain, bar, timeframe_sec=profile.primary_timeframe)
        bundle = build_trade_closed_comment_bundle(
            trade,
            ms,
            profile,
            management_cfg=self.settings.management,
        )
        await self._post_position_thread_comment(
            pos,
            profile,
            dedupe_key=f"vice5:close:{pos.trade_id}:{bar.timestamp_et}",
            priority=AlertPriority.NOTICE,
            bundle=bundle,
            label="closed",
            reply_broadcast=True,
        )

    async def _handle_daily_halt(
        self,
        brain: VICE5Brain,
        decision: SignalDecision,
        profile: SymbolProfile,
        *,
        session_key: str,
    ) -> None:
        key = session_key or decision.timestamp_et[:10]
        if self._halted_notified_session.get(profile.symbol) == key:
            return
        self._halted_notified_session[profile.symbol] = key
        dd_pct = abs(brain.daily_realized_r) * brain.cfg.risk_pct_per_trade
        max_dd_pct = brain.cfg.daily_loss_limit_r * brain.cfg.risk_pct_per_trade
        rs = RiskState(
            level=RiskLevel.HALTED,
            balance=brain.equity,
            peak_balance=brain.equity,
            daily_pnl=brain.daily_realized_r * brain.equity * brain.cfg.risk_pct_per_trade,
            daily_drawdown_pct=dd_pct,
            consecutive_losses=0,
            open_positions_count=len(self.active_positions),
            open_risk_pct=0.0,
            entries_allowed=False,
            reasons=(f"{profile.symbol}:daily_loss_limit_{brain.cfg.daily_loss_limit_r}R",),
        )
        slack_msg = f"[{profile.symbol}] " + SlackNotifier.format_risk_alert(rs, max_dd_pct)
        gchat_text, gchat_cards = GoogleChatNotifier.format_risk_alert(rs, max_dd_pct)
        await self.notifier.notify(
            dedupe_key=f"vice5:halt:{profile.symbol}:{key}",
            priority=AlertPriority.CRITICAL,
            slack_text=slack_msg,
            gchat_text=f"[{profile.symbol}] {gchat_text}",
            gchat_cards=gchat_cards,
            gchat_space=profile.gchat_space,
            gchat_channel_key=gchat_channel_key_for_profile(profile),
            channel=profile.slack_channel,
        )

    async def _post_position_thread_comment(
        self,
        pos: Position,
        profile: SymbolProfile,
        *,
        dedupe_key: str,
        priority: AlertPriority,
        bundle: CommentBundle,
        label: str,
        reply_broadcast: bool,
    ) -> None:
        gchat_thread_name = pos.metadata.get("gchat_thread_name")
        gchat_thread_key = str(pos.metadata.get("gchat_thread_key") or f"trade-{pos.trade_id}")
        gchat_skip = bool(
            self.settings.notifications.gchat_strict_thread_replies
            and self.settings.notifications.gchat_enabled
            and not pos.metadata.get("gchat_parent_posted")
            and not gchat_thread_name
        )
        await self.notifier.notify_trade_comment(
            dedupe_key=dedupe_key,
            trade_id=pos.trade_id,
            priority=priority,
            channel=profile.slack_channel,
            thread_ts=pos.metadata.get("slack_thread_ts"),
            slack_text=bundle.slack_text,
            slack_blocks=bundle.slack_blocks,
            reddit_post_id=pos.metadata.get("reddit_post_id"),
            reddit_comment_body=bundle.reddit_markdown,
            label=label,
            reply_broadcast=reply_broadcast,
            slack_color=bundle.slack_color,
            gchat_space=profile.gchat_space,
            gchat_channel_key=gchat_channel_key_for_profile(profile),
            gchat_thread_name=gchat_thread_name,
            gchat_thread_key=gchat_thread_key,
            gchat_text=bundle.gchat_text,
            gchat_cards=bundle.gchat_cards,
            gchat_skip=gchat_skip,
            bypass_cooldown=self.settings.notifications.release_all_valid_signals,
        )

    # -------------------------------------------------------------------------
    # Live Deriv Lifecycle & Polling Loop
    # -------------------------------------------------------------------------

    async def _on_ws_disconnect(self, reason: str) -> None:
        logger.warning("Deriv WS disconnected: %s", reason)

    async def _on_ws_reconnect(self) -> None:
        logger.info("Deriv WS reconnected")

    @staticmethod
    def _is_rate_limit_error(exc: DerivAPIError) -> bool:
        code = (exc.code or "").lower()
        msg = (exc.message or "").lower()
        return "rate" in code or "limit" in code or "too many" in msg or "rate limit" in msg

    async def _refresh_symbols(self) -> list[SymbolProfile]:
        if self.settings.deriv.discover_all_symbols:
            discovered = await discover_active_symbols(self.client, overrides=self.settings.symbols)
            if discovered:
                self.profiles.update(discovered)
        self._last_symbol_refresh = time.monotonic()
        return [p for p in self.profiles.values() if p.enabled]

    def _restore_persisted_position_for_symbol(
        self,
        profile: SymbolProfile,
        brain: VICE5Brain,
        persisted: Position,
        latest_candle: Candle,
    ) -> bool:
        """Restore a persisted open position if still valid for the active session."""
        # If instrument flattens EOD or resets daily, discard stale positions from previous sessions
        if brain.cfg.eod_flatten_hhmm or profile.submarket.lower() in ("random_daily", "daily_reset"):
            opened_ep = int(persisted.opened_at.timestamp())
            open_sess = session_key_for_bar(
                opened_ep,
                brain.cfg.asset_class,
                timeframe_sec=profile.primary_timeframe,
                submarket=profile.submarket,
            )
            now_sess = session_key_for_bar(
                latest_candle.epoch,
                brain.cfg.asset_class,
                timeframe_sec=profile.primary_timeframe,
                submarket=profile.submarket,
            )
            if open_sess != now_sess:
                logger.info(
                    "Pruning stale prior-session position %s on %s (%s != %s)",
                    persisted.trade_id,
                    profile.symbol,
                    open_sess,
                    now_sess,
                )
                self.storage.delete_position(persisted.trade_id)
                return False

        if not restore_brain_state_from_position(brain, persisted):
            self.storage.delete_position(persisted.trade_id)
            return False

        self.active_positions[profile.symbol] = persisted
        logger.info(
            "Restored persisted VICE-5 position %s on %s (%s stage=%s sl=%s)",
            persisted.trade_id,
            profile.symbol,
            persisted.direction.value,
            persisted.stage.value,
            persisted.current_stop,
        )
        return True

    async def _sleep_interruptible(self, seconds: float) -> None:
        if seconds <= 0:
            return
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=seconds)
        except TimeoutError:
            pass

    async def start(self, *, max_seconds: float | None = None) -> None:
        loop = asyncio.get_running_loop()
        for sig_num in (os_signal.SIGINT, os_signal.SIGTERM):
            try:
                loop.add_signal_handler(sig_num, self._stop_event.set)
            except (NotImplementedError, RuntimeError):
                pass

        await self.client.connect()
        try:
            await self.client.authorize()
        except Exception as exc:
            logger.warning(
                "Deriv account auth unavailable (%s); continuing in public market-data mode",
                exc,
            )

        active_profiles = await self._refresh_symbols()
        persisted_by_sym: dict[str, Position] = {}
        for saved_pos in self.storage.load_open_positions():
            persisted_by_sym[saved_pos.symbol] = saved_pos

        logger.info(
            "VICE-5 Engine booting | mode=%s | tf=%ds | symbols=%d | persisted_open=%d | release_all_valid_signals=%s",
            self.settings.mode.value,
            self.settings.deriv.timeframe_sec,
            len(active_profiles),
            len(persisted_by_sym),
            self.settings.vice5.release_all_valid_signals,
        )

        # Hydrate 5-minute history strictly causally for all open symbols
        hydrated = 0
        restored = 0
        skipped = 0
        now_ep = int(datetime.now(UTC).timestamp())
        for profile in active_profiles:
            if self._stop_event.is_set():
                break
            if not profile.exchange_is_open:
                continue
            tf_sec = self.settings.deriv.timeframe_sec
            for attempt in range(2):
                try:
                    hist = await self.market_data.bootstrap_history(
                        profile.symbol,
                        tf_sec,
                        count=self.settings.deriv.history_candles,
                    )
                    if not hist:
                        skipped += 1
                        break

                    saved_pos = persisted_by_sym.get(profile.symbol)
                    if saved_pos is not None:
                        # Hydrate bars up to saved_pos.last_updated_at, restore brain state,
                        # then replay any bars that closed while the process was restarting.
                        last_upd_ep = int(saved_pos.last_updated_at.timestamp())
                        pre_bars = [c for c in hist if (c.epoch + c.timeframe_sec) <= last_upd_ep]
                        catchup_bars = [c for c in hist if (c.epoch + c.timeframe_sec) > last_upd_ep]
                        if not pre_bars:
                            pre_bars = hist
                            catchup_bars = []
                        brain = self.hydrate_candles(profile, pre_bars)
                        if self._restore_persisted_position_for_symbol(profile, brain, saved_pos, hist[-1]):
                            restored += 1
                            for c_bar in catchup_bars:
                                await self.process_closed_candle(c_bar, profile)
                        else:
                            if catchup_bars:
                                self.hydrate_candles(profile, catchup_bars)
                    else:
                        # Evaluate the freshest closed bar live if it closed within the last bar
                        latest = hist[-1]
                        is_fresh = (now_ep - (latest.epoch + latest.timeframe_sec)) <= tf_sec
                        if is_fresh and len(hist) >= 22:
                            self.hydrate_candles(profile, hist[:-1])
                            await self.process_closed_candle(latest, profile)
                        else:
                            self.hydrate_candles(profile, hist)
                    hydrated += 1
                    break
                except DerivAPIError as exc:
                    if self._is_rate_limit_error(exc) and attempt == 0:
                        await self._sleep_interruptible(3.0)
                        continue
                    skipped += 1
                    logger.debug("Hydration skipped for %s: %s", profile.symbol, exc)
                    break
                except Exception as exc:
                    skipped += 1
                    logger.warning("Hydration skipped for %s: %s", profile.symbol, exc)
                    break

        logger.info(
            "VICE-5 Hydration complete: %d hydrated, %d restored_positions, %d skipped, %d signals released",
            hydrated,
            restored,
            skipped,
            self.signals_released,
        )

        self._poll_task = asyncio.create_task(self._poll_loop(), name="vice5-poll-loop")
        try:
            if max_seconds is not None:
                await asyncio.wait_for(self._stop_event.wait(), timeout=max_seconds)
            else:
                await self._stop_event.wait()
        except TimeoutError:
            logger.info("Reached max_seconds=%.1f; shutting down cleanly", max_seconds)
        finally:
            await self.shutdown()

    async def _poll_loop(self) -> None:
        """
        Bar-close-aligned smart polling loop using `settings.deriv.timeframe_sec`.

        Wakes 2 seconds after each UTC bar-close boundary, sweeps ONLY symbols whose latest
        closed bar trails the boundary, and runs quick retry passes for lagging feeds.
        """
        tf_sec = self.settings.deriv.timeframe_sec
        max_retries = 2 if tf_sec <= 60 else 3
        retry_delay = 2.0 if tf_sec <= 60 else 4.0
        last_swept_target_epoch: int = -1
        retry_passes_for_target: int = 0

        while not self._stop_event.is_set():
            try:
                now_sec = time.time()
                boundary_close = (int(now_sec) // tf_sec) * tf_sec
                target_open_epoch = boundary_close - tf_sec
                grace_target_ts = boundary_close + 2.0

                if now_sec < grace_target_ts:
                    await self._sleep_interruptible(grace_target_ts - now_sec)
                    continue

                if target_open_epoch != last_swept_target_epoch:
                    last_swept_target_epoch = target_open_epoch
                    retry_passes_for_target = 0

                if not self.client.is_connected:
                    await self._sleep_interruptible(3.0)
                    continue

                if (time.monotonic() - self._last_symbol_refresh) >= self.settings.deriv.symbol_refresh_sec:
                    try:
                        await self._refresh_symbols()
                    except Exception as exc:
                        logger.warning("Symbol refresh failed safely: %s", exc)

                now_mono = time.monotonic()
                due_profiles = [
                    p
                    for p in self.profiles.values()
                    if p.enabled
                    and p.exchange_is_open
                    and now_mono >= self._symbol_backoff_until.get(p.symbol, 0.0)
                    and (self.market_data.last_closed_epoch(p.symbol, tf_sec) or 0) < target_open_epoch
                ]

                if not due_profiles:
                    next_wake = (boundary_close + tf_sec) + 2.0
                    await self._sleep_interruptible(max(1.0, next_wake - time.time()))
                    continue

                still_lagging = 0
                sweep_started = time.monotonic()
                now_ep = int(datetime.now(UTC).timestamp())
                for profile in due_profiles:
                    if self._stop_event.is_set():
                        break
                    try:
                        # Lazy causal hydration for exchanges that were closed at boot (e.g., US/EU OTC opens)
                        if profile.symbol not in self.brains:
                            hist = await self.market_data.bootstrap_history(
                                profile.symbol,
                                tf_sec,
                                count=self.settings.deriv.history_candles,
                            )
                            if hist:
                                latest = hist[-1]
                                is_fresh = (now_ep - (latest.epoch + latest.timeframe_sec)) <= tf_sec
                                if is_fresh and len(hist) >= 22:
                                    self.hydrate_candles(profile, hist[:-1])
                                    await self.process_closed_candle(latest, profile)
                                else:
                                    self.hydrate_candles(profile, hist)
                                logger.info(
                                    "Lazy-hydrated newly opened symbol %s (%d bars)",
                                    profile.symbol,
                                    len(hist),
                                )
                            continue

                        newly_closed, _ = await self.market_data.poll_candles_and_forming(
                            profile.symbol,
                            tf_sec,
                            count=5,
                        )
                    except DerivAPIError as exc:
                        if self._is_rate_limit_error(exc):
                            self._symbol_backoff_until[profile.symbol] = time.monotonic() + 30.0
                            await self._sleep_interruptible(2.0)
                        continue
                    except ConnectionError:
                        break
                    except Exception as exc:
                        logger.debug("Poll error on %s: %s", profile.symbol, exc)
                        continue

                    for closed_candle in newly_closed:
                        await self.process_closed_candle(closed_candle, profile)

                    if (self.market_data.last_closed_epoch(profile.symbol, tf_sec) or 0) < target_open_epoch:
                        still_lagging += 1

                self._poll_sweeps += 1
                sweep_elapsed = time.monotonic() - sweep_started
                if sweep_elapsed > max(20.0, tf_sec * 0.85):
                    logger.warning(
                        "Slow poll sweep: %.1fs for %d symbols (tf=%ds, lagging=%d)",
                        sweep_elapsed,
                        len(due_profiles),
                        tf_sec,
                        still_lagging,
                    )
                if self._poll_sweeps % 720 == 0:
                    pruned = self.storage.prune_old_decisions(keep_no_action_rows=200_000)
                    if pruned > 0:
                        logger.info("Pruned %d old routine NO_ACTION audit rows from SQLite", pruned)
                if self._poll_sweeps % self.settings.vice5.rejection_audit_summary_every_sweeps == 0:
                    top_rej = list(self.storage.rejection_frequency_summary(limit=2000).items())[:5]
                    logger.info(
                        "VICE-5 Heartbeat | tf=%ds | sweeps=%d | symbols=%d | open=%d | decisions=%d | released=%d | top_codes=%s",
                        tf_sec,
                        self._poll_sweeps,
                        len(self.brains),
                        len(self.active_positions),
                        self.decisions_evaluated,
                        self.signals_released,
                        top_rej,
                    )

                retry_passes_for_target += 1
                if still_lagging > 0 and retry_passes_for_target < max_retries:
                    await self._sleep_interruptible(retry_delay)
                else:
                    next_wake = (boundary_close + tf_sec) + 2.0
                    await self._sleep_interruptible(max(1.0, next_wake - time.time()))
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Unexpected error in VICE-5 poll loop; continuing")
                await self._sleep_interruptible(5.0)

    async def shutdown(self) -> None:
        if self._poll_task is not None and not self._poll_task.done():
            self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass
        for sym, brain in self.brains.items():
            sigma = brain.export_noise_sigma()
            if sigma:
                self.storage.save_noise_sigma(sym, sigma)
        for pos in self.active_positions.values():
            self.storage.upsert_position(pos)
        await self.client.close()
        self.storage.close()
        logger.info("VICE-5 Engine shut down cleanly")

"""Central headless Pirate AMTS v6 autonomous robot runtime."""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from aiohttp import web

from backend.analytics.metrics import build_analytics_summary
from backend.analytics.reports import build_daily_recap
from backend.bridge.server import create_bridge_app
from backend.config.presets import PresetRegistry
from backend.config.settings import AppSettings
from backend.core.models import (
    Candle,
    IndicatorSnapshot,
    InstrumentMeta,
    Position,
    Signal,
    SystemEvent,
    TradeEvent,
)
from backend.execution.multiplier_executor import DerivMultiplierExecutor
from backend.market_data.deriv_pool import DerivMarketDataPool
from backend.market_data.multiplier_specs import MultiplierSpecStore, load_confirmed_v3_symbols
from backend.monitoring.health import SupervisedTaskManager, SystemHealthMonitor
from backend.notifications.events import (
    build_daily_recap_event,
    build_execution_failed_event,
    build_market_condition_event,
    build_new_signal_event,
    build_portfolio_summary_event,
    build_signal_invalidated_event,
    build_startup_verification_events,
    build_system_alert_event,
    build_trade_event_notification,
)
from backend.notifications.router import NotificationRouter
from backend.positions.manager import PositionManager
from backend.signals.engine import SignalEngine
from backend.storage.repository import SQLiteRepository
from backend.terminal.console import OperationalTerminal

logger = logging.getLogger(__name__)


class PirateRuntime:
    """Headless autonomous robot orchestrating feed, strategy, signals, positions, outbox & CLI."""

    def __init__(self, settings: AppSettings) -> None:
        self.settings = settings
        self.repo = SQLiteRepository(settings.storage.sqlite_path, backup_dir=settings.storage.backup_dir)
        self.presets = PresetRegistry(
            profile_dir=settings.symbol_profile_dir,
            active_profile=settings.active_profile or None,
        )
        self.health_monitor = SystemHealthMonitor()
        self.supervisor = SupervisedTaskManager(self.repo)
        self.notif_router = NotificationRouter(self.repo, settings.notifications)
        self.multiplier_specs = MultiplierSpecStore(settings.execution.multiplier_specs_path)
        loaded_specs = self.multiplier_specs.load()
        if loaded_specs:
            logger.info("Loaded %d Deriv Multiplier spec(s) from %s", loaded_specs, self.multiplier_specs.path)
        self.live_executor = DerivMultiplierExecutor(
            settings.deriv,
            settings.execution,
            multiplier_specs=self.multiplier_specs,
            on_contract_update=self._on_contract_update,
            on_connected=self._on_executor_connected,
        )

        self.signal_engine = SignalEngine(
            self.repo,
            self.presets,
            on_signal_created=self._on_signal_created,
            on_signal_updated=self._on_signal_updated,
        )
        self.position_mgr = PositionManager(
            self.repo,
            self.presets,
            settings.execution,
            multiplier=settings.deriv.multiplier,
            multiplier_specs=self.multiplier_specs,
            live_executor=self.live_executor,
            on_event=self._on_position_event,
            on_position_closed_signal=self.signal_engine.mark_closed,
            on_signal_invalidated=self._on_signal_invalidated,
            on_execution_failed=self._on_execution_failed,
            on_daily_loss_cap=self._on_daily_loss_cap,
        )
        self.market_pool = DerivMarketDataPool(
            settings.deriv,
            self.presets,
            on_closed_candle=self._on_closed_candle,
            on_tick=self._on_live_tick,
            on_system_event=self._on_system_event,
        )
        self.terminal = OperationalTerminal(
            self,
            summary_interval_sec=settings.terminal.summary_interval_sec,
            enable_interactive_cli=settings.terminal.enable_interactive_cli,
        )

        for preset in self.presets.list_presets():
            self.repo.upsert_strategy_config(preset)

        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None
        self._stop_event = asyncio.Event()
        self._last_recap_date: str | None = None
        self._last_trending_pct: float | None = None
        self._multiplier_sync_started: bool = False

    def record_event(self, level: str, component: str, message: str, details: dict[str, Any] | None = None) -> None:
        self.repo.record_system_event(
            SystemEvent(
                event_id=uuid.uuid4().hex,
                level=level,
                component=component,
                message=message,
                details=details or {},
            )
        )

    def _on_system_event(self, evt: SystemEvent) -> None:
        self.repo.record_system_event(evt)

    def _on_live_tick(self, symbol: str, price: float, active_trail: float) -> None:
        self.position_mgr.push_tick(symbol, price, active_trail)

    async def _on_closed_candle(self, symbol: str, candle: Candle, snap: IndicatorSnapshot) -> None:
        meta = self.market_pool.instruments.get(symbol)
        if not meta:
            return
        self.repo.save_candles(symbol, [candle])
        await self.position_mgr.on_bar_closed(symbol, candle, snap)
        if snap.signal_direction is not None:
            sig = await self.signal_engine.evaluate_snapshot(meta, candle, snap)
            if sig is not None:
                preset = self.presets.resolve(meta.symbol, meta.category) if self.presets.has(meta.symbol.upper()) else self.presets.get(meta.preset_id)
                mgmt = preset.mgmt_for_signal(sig.signal_type.value)
                limit_px = self.position_mgr._compute_pending_limit(
                    sig, preset.entry_mode, preset.entry_offset_atr, preset.entry_extension_atr
                )
                notif = build_new_signal_event(
                    sig,
                    decimals=meta.pip_decimals,
                    entry_mode=preset.entry_mode.value,
                    limit_price=limit_px,
                    config_version=preset.config_version,
                    max_stack=preset.max_stack,
                    stack_trail_mode=preset.stack_trail_mode,
                    step1_trigger_r=float(mgmt["step1_trigger_r"]),
                    step1_stop_r=float(mgmt["step1_stop_r"]),
                    breakeven_r=float(mgmt["breakeven_r"]),
                    breakeven_offset_r=float(mgmt["breakeven_offset_r"]),
                    partial_r=float(mgmt["partial_r"]),
                    partial_pct=float(mgmt["partial_pct"]),
                    trailing_mode=mgmt["trailing_mode"].value,
                )
                self.notif_router.enqueue(notif)
                await self.signal_engine.mark_published(sig)
                pos = await self.position_mgr.handle_signal(sig, meta)
                if pos is not None:
                    await self.signal_engine.mark_active(sig, executed=pos.is_live_execution)

    async def _on_signal_invalidated(self, sig: Signal, reason: str) -> None:
        meta = self.market_pool.instruments.get(sig.symbol)
        decimals = meta.pip_decimals if meta else 4
        await self.signal_engine.mark_invalidated(sig, reason)
        self.notif_router.enqueue(build_signal_invalidated_event(sig, reason, decimals=decimals))

    async def _on_execution_failed(self, sig: Signal, reason: str) -> None:
        self.notif_router.enqueue(
            build_execution_failed_event(sig, reason, execution_mode=self.settings.execution.mode.value)
        )

    async def _on_contract_update(self, poc: dict[str, Any]) -> None:
        await self.position_mgr.on_contract_update(poc)

    async def _on_executor_connected(self) -> None:
        await self.position_mgr.reconcile_live_contracts()

    async def _on_daily_loss_cap(self, daily_pnl: float, cap: float) -> None:
        self.notif_router.enqueue(
            build_system_alert_event(
                "risk_guard",
                "Daily Loss Cap Reached",
                f"Realized P&L ${daily_pnl:.2f} breached -${cap:.2f} daily cap. Switching new signals to PAPER until 00:00 UTC.",
            )
        )

    def build_market_condition_snapshot(self) -> dict[str, Any]:
        rows = self.market_pool.get_scanner_rows(
            self.position_mgr.active_positions, self.signal_engine.latest_by_symbol
        )
        bulls = sum(1 for r in rows if r["trend_dir"] == 1)
        bears = sum(1 for r in rows if r["trend_dir"] == -1)
        trending = sum(1 for r in rows if r["is_trending"])
        cats: dict[str, dict[str, Any]] = {}
        for r in rows:
            lbl = str(r.get("category_label") or r.get("category") or "Other")
            c = cats.setdefault(lbl, {"label": lbl, "bull": 0, "bear": 0, "trending": 0, "total": 0})
            c["total"] += 1
            if r["trend_dir"] == 1:
                c["bull"] += 1
            elif r["trend_dir"] == -1:
                c["bear"] += 1
            if r["is_trending"]:
                c["trending"] += 1
        top_cats = sorted(cats.values(), key=lambda x: x["trending"], reverse=True)[:6]
        return {
            "total_symbols": len(rows),
            "bull_count": bulls,
            "bear_count": bears,
            "trending_count": trending,
            "top_categories": top_cats,
        }

    async def _market_regime_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=1800.0)
                return
            except TimeoutError:
                pass
            snap = self.build_market_condition_snapshot()
            total = snap["total_symbols"]
            if total < 5:
                continue
            pct = (snap["trending_count"] / total) * 100.0
            if self._last_trending_pct is None or abs(pct - self._last_trending_pct) >= 15.0:
                self._last_trending_pct = pct
                self.notif_router.enqueue(build_market_condition_event(snap))

    async def _on_signal_created(self, sig: Signal) -> None:
        logger.info(
            "[SIGNAL %s] %s %s @ %.5f | SL=%.5f | TP=%.5f | HTF=%s",
            sig.signal_type.value,
            sig.direction.value,
            sig.symbol,
            sig.entry_reference,
            sig.initial_stop_loss,
            sig.reference_take_profit,
            sig.htf_bias,
        )

    async def _on_signal_updated(self, sig: Signal) -> None:
        logger.debug("[SIGNAL %s] %s state -> %s", sig.signal_id[:8], sig.symbol, sig.state.value)

    async def _on_position_event(self, pos: Position, evt: TradeEvent) -> None:
        meta = self.market_pool.instruments.get(pos.symbol)
        decimals = meta.pip_decimals if meta else 4
        notif = build_trade_event_notification(pos, evt, decimals=decimals)
        if notif is not None:
            self.notif_router.enqueue(notif)

    def health_snapshot(self) -> dict[str, Any]:
        return self.health_monitor.snapshot(
            db_ok=self.repo.ping(),
            feed_health=self.market_pool.health_dict(),
            notifications_health=self.notif_router.status_dict(),
            open_positions_count=len(self.position_mgr.active_positions),
            paused=self.position_mgr.paused,
            workers=self.supervisor.status_dict(),
        )

    async def _daily_recap_loop(self) -> None:
        target_hour = self.settings.notifications.daily_recap_utc_hour
        while not self._stop_event.is_set():
            now = datetime.now(UTC)
            day_key = now.strftime("%Y-%m-%d")
            if now.hour == target_hour and self._last_recap_date != day_key:
                self._last_recap_date = day_key
                try:
                    c_del, e_del = self.repo.prune_old_telemetry(candle_days=14, system_event_days=30)
                    if c_del or e_del:
                        logger.info("Telemetry retention pruned %d old candles, %d old system events", c_del, e_del)
                except Exception as exc:
                    logger.warning("Telemetry pruning skipped: %s", exc)
                recap = build_daily_recap(self.repo, lookback_hours=24)
                self.notif_router.enqueue(build_daily_recap_event(recap))
                self.repo.save_performance_snapshot(self.settings.execution.mode.value, recap)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
                return
            except TimeoutError:
                pass

    async def _portfolio_digest_loop(self) -> None:
        interval = max(300, self.settings.notifications.portfolio_summary_interval_sec)
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=interval)
                return
            except TimeoutError:
                pass
            summary = build_analytics_summary(self.repo)["combined"]
            evt = build_portfolio_summary_event(
                {
                    "feed_mode": self.market_pool.mode_label,
                    "symbols_monitored": len(self.market_pool.instruments),
                    "open_count": len(self.position_mgr.active_positions),
                    "closed_count": summary["total_trades"],
                    "win_rate": summary["win_rate"],
                    "avg_r": summary["average_r"],
                    "profit_factor": summary["profit_factor"],
                }
            )
            self.notif_router.enqueue(evt)

    async def _sleep_or_stop(self, seconds: float) -> bool:
        if seconds <= 0:
            return self._stop_event.is_set()
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=seconds)
            return True
        except TimeoutError:
            return False

    async def _run_startup_verification(
        self,
        *,
        thread_wait_sec: float = 3.0,
        reply_pace_sec: float = 0.8,
    ) -> int:
        if (
            self.settings.notifications.startup_verify_once
            and self.repo.get_preference("startup_verify_completed") is True
        ):
            logger.info("Startup verification broadcast already completed for this DB; skipping.")
            return 0
        if await self._sleep_or_stop(max(0.0, self.settings.notifications.startup_verify_delay_sec)):
            return 0
        configured = [
            name
            for name, p in self.notif_router.providers.items()
            if self.notif_router._enabled.get(name, True) and p.is_configured()
        ]
        events = build_startup_verification_events(
            active_profile=self.settings.active_profile or "validated_v3_gross",
            execution_mode=self.settings.execution.mode.value,
            symbols_count=len(self.market_pool.instruments),
            providers=configured,
        )
        enqueued = 0
        for ev in (events[0], events[1], events[8]):
            if self.notif_router.enqueue(ev):
                enqueued += 1
        if await self._sleep_or_stop(thread_wait_sec):
            return enqueued
        for ev in events[2:8]:
            if self.notif_router.enqueue(ev):
                enqueued += 1
            if await self._sleep_or_stop(reply_pace_sec):
                return enqueued
        self.repo.set_preference("startup_verify_completed", True)
        self.record_event(
            "INFO",
            "notifications",
            f"Enqueued {enqueued} startup verification notifications across {', '.join(configured)}",
        )
        logger.info(
            "Enqueued %d startup verification notifications across: %s",
            enqueued,
            ", ".join(configured) or "none",
        )
        return enqueued

    def _on_instruments_discovered(self, metas: list[InstrumentMeta]) -> None:
        self.repo.upsert_instruments(metas)
        if not self.settings.execution.multiplier_sync_on_startup or self._multiplier_sync_started:
            return
        missing = self.multiplier_specs.missing_symbols([m.symbol for m in metas])
        if not missing and not self.multiplier_specs.is_stale(
            self.settings.execution.multiplier_sync_max_age_hours
        ):
            return
        self._multiplier_sync_started = True
        sym_entries = [
            {
                "symbol": m.symbol,
                "display_name": m.display_name,
                "market": m.category.value,
                "submarket": m.submarket,
            }
            for m in metas
        ]
        confirmed = load_confirmed_v3_symbols(
            f"{self.settings.symbol_profile_dir}/validated_v3_gross.json"
        )
        self.supervisor.start_task(
            "multiplier_spec_sync",
            lambda: self.multiplier_specs.sync_symbols(
                self.settings.deriv.ws_public_url,
                symbols=sym_entries,
                currency=self.settings.deriv.currency,
                force=False,
                max_age_hours=self.settings.execution.multiplier_sync_max_age_hours,
                confirmed_symbols=confirmed,
            ),
        )

    async def start(
        self,
        *,
        enable_market_feed: bool = True,
        bind_bridge: bool | None = None,
        print_banner: bool = False,
        enable_periodic_summary: bool = False,
    ) -> None:
        errors = self.settings.validate_startup()
        if errors:
            raise RuntimeError("Configuration validation failed: " + "; ".join(errors))

        restored = self.position_mgr.restore_open_positions()
        self.record_event("INFO", "runtime", f"Pirate AMTS v6 robot started (restored {restored} open positions)")
        self.notif_router.start()

        if print_banner:
            self.terminal.print_startup_banner()
        if self.settings.terminal.enable_interactive_cli:
            self.terminal.start_cli(asyncio.get_running_loop())

        self.supervisor.start_task("position_monitor", self.position_mgr.run_monitor_loop)
        self.supervisor.start_task("daily_recap", self._daily_recap_loop)
        self.supervisor.start_task("portfolio_digest", self._portfolio_digest_loop)
        self.supervisor.start_task("market_regime", self._market_regime_loop)

        if enable_periodic_summary:
            self.supervisor.start_task("terminal_summary", self.terminal.periodic_summary_loop)

        if self.live_executor.is_execution_enabled:
            self.supervisor.start_task("deriv_multiplier_exec", self.live_executor.run_forever)

        if enable_market_feed:
            self.supervisor.start_task(
                "deriv_market_pool",
                lambda: self.market_pool.run_forever(on_discovered=self._on_instruments_discovered),
            )

        if self.settings.notifications.startup_verify_broadcast:
            self.supervisor.start_task("startup_verify", self._run_startup_verification)

        use_bridge = self.settings.bridge.enabled if bind_bridge is None else bind_bridge
        if use_bridge:
            app = create_bridge_app(self)
            self._runner = web.AppRunner(app)
            await self._runner.setup()
            self._site = web.TCPSite(
                self._runner, self.settings.bridge.host, self.settings.bridge.port
            )
            await self._site.start()
            logger.info(
                "Headless Devvit/health bridge listening on http://%s:%d",
                self.settings.bridge.host,
                self.settings.bridge.port,
            )

    async def stop(self) -> None:
        self._stop_event.set()
        self.terminal.stop()
        self.market_pool.stop()
        self.position_mgr.stop()
        self.live_executor.stop()
        await self.supervisor.stop_all()
        await self.notif_router.stop()
        if self._runner:
            await self._runner.cleanup()
            self._runner = None
        self.record_event("INFO", "runtime", "Pirate AMTS v6 robot shut down cleanly")
        logger.info("Pirate AMTS v6 shutdown complete.")

    async def run_forever(self, *, print_banner: bool = True, enable_periodic_summary: bool = True) -> None:
        await self.start(print_banner=print_banner, enable_periodic_summary=enable_periodic_summary)
        try:
            await self._stop_event.wait()
        finally:
            await self.stop()

    def request_shutdown(self) -> None:
        self._stop_event.set()

"""Compact, information-dense operational terminal & interactive CLI for Pirate AMTS v6."""

from __future__ import annotations

import asyncio
import logging
import sys
import threading
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from backend.analytics.metrics import build_analytics_summary
from backend.analytics.reports import build_daily_recap
from backend.core.enums import AlertPriority, ExecutionMode, NotificationEventType, TradingMode
from backend.core.formatting import format_duration, format_price
from backend.core.models import NotificationEvent
from backend.market_data.multiplier_specs import format_multiplier_matrix, load_confirmed_v3_symbols
from backend.notifications.discord_adapter import DiscordAdapter
from backend.notifications.events import build_daily_recap_event, build_market_condition_event

if TYPE_CHECKING:
    from backend.application.runtime import PirateRuntime

logger = logging.getLogger(__name__)


class OperationalTerminal:
    """Operator console for the running headless robot (NOT a web frontend)."""

    def __init__(
        self,
        rt: PirateRuntime,
        *,
        summary_interval_sec: int = 60,
        enable_interactive_cli: bool = True,
    ) -> None:
        self.rt = rt
        self.summary_interval_sec = max(15, summary_interval_sec)
        self.enable_interactive_cli = enable_interactive_cli
        self._cli_thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._print_lock = threading.RLock()
        self._stop_flag = False

    def _emit(self, text: str) -> None:
        with self._print_lock:
            print(text, flush=True)

    def format_startup_banner(self) -> str:
        s = self.rt.settings
        counts = self.rt.repo.count_summary()
        ns = self.rt.notif_router.status_dict()["providers"]
        prov_summary = " | ".join(
            f"{p['name']}:{'READY' if p['configured'] and p['enabled'] else ('OFF' if not p['enabled'] else 'UNCFG')}"
            for p in ns
        )
        bridge_line = (
            f"http://{s.bridge.host}:{s.bridge.port} (/health, /ready, /api/*)"
            if s.bridge.enabled
            else "DISABLED"
        )
        daily_cap_txt = (
            "OFF" if s.execution.max_daily_loss_usd <= 0 else f"-${s.execution.max_daily_loss_usd:.0f}"
        )
        max_ct_txt = (
            "UNLIMITED"
            if s.execution.max_concurrent_contracts <= 0
            else str(s.execution.max_concurrent_contracts)
        )
        lines = [
            "─" * 78,
            "PIRATE AMTS v6 — HEADLESS AUTONOMOUS TRADING ROBOT",
            "─" * 78,
            f"  Deriv Feed   : {s.deriv.ws_public_url} ({s.deriv.ws_pool_size} shards, max {s.deriv.max_symbols} syms)",
            f"  Execution    : {s.execution.trading_mode.value} ({s.execution.mode.value}, v3_only={s.execution.trade_only_confirmed_v3}, daily_cap={daily_cap_txt}, max_contracts={max_ct_txt})",
            f"  Multipliers  : {len(self.rt.multiplier_specs.specs)} specs loaded ({sum(1 for x in self.rt.multiplier_specs.specs.values() if x.multipliers_supported)} supported)",
            f"  Presets      : {len(self.rt.presets.list_presets())} presets (active config: {self.rt.presets.active_config_version()})",
            f"  Database     : {s.storage.sqlite_path} ({counts.get('positions', 0)} positions, {counts.get('signals', 0)} signals)",
            f"  Channels     : {prov_summary}",
            f"  Sync Bridge  : {bridge_line}",
            "  CLI Commands : help | status | positions | scan | stats | config | multipliers | regime | mode | pause | test | notify | channels | close | quit",
            "─" * 78,
        ]
        return "\n".join(lines)

    def print_startup_banner(self) -> None:
        self._emit(self.format_startup_banner())

    def start_cli(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        if self.enable_interactive_cli and sys.stdin and sys.stdin.isatty():
            self._cli_thread = threading.Thread(
                target=self._stdin_loop, name="RobotCLI", daemon=True
            )
            self._cli_thread.start()

    def stop(self) -> None:
        self._stop_flag = True

    def _stdin_loop(self) -> None:
        while not self._stop_flag:
            try:
                raw = sys.stdin.readline()
                if not raw:
                    break
                line = raw.strip()
                if not line:
                    continue
                if self._loop and not self._loop.is_closed():
                    fut = asyncio.run_coroutine_threadsafe(self.dispatch_command(line), self._loop)
                    out = fut.result(timeout=30.0)
                    if out:
                        self._emit(out)
            except Exception as exc:
                logger.debug("CLI stdin loop exit: %s", exc)
                break

    async def periodic_summary_loop(self) -> None:
        while not self._stop_flag:
            await asyncio.sleep(self.summary_interval_sec)
            if self._stop_flag:
                return
            self._emit(self.render_status())

    def render_help(self) -> str:
        return "\n".join(
            [
                "COMMANDS:",
                "  help                         Show this command list",
                "  status                       Live feed, shard, position, notification & runtime health",
                "  positions                    Table of active monitored positions",
                "  scan [filter]                Scanner table (e.g. 'scan metals', 'scan open', 'scan trending')",
                "  stats                        Persisted Paper vs Live analytics & recent closed trades",
                "  config [status|show <SYM>|rollback]  Inspect or roll back versioned symbol overrides",
                "  multipliers                  Show discovered Deriv Multiplier matrix & mid selections",
                "  regime [publish]             Show or broadcast cross-market regime snapshot",
                "  mode [SIGNAL_ONLY|SIGNAL_AND_PAPER]  Show or switch execution mode (live blocked in CLI)",
                "  pause                        Pause / resume opening new positions",
                "  test                         Enqueue a safe test notification to configured channels",
                "  notify                       Publish an immediate DAILY_RECAP report",
                "  channels                     Verify/discover Discord market channels idempotently",
                "  close <SYMBOL|ALL> [--confirm]  Close one position or all (ALL requires --confirm)",
                "  quit                         Gracefully stop the robot",
            ]
        )

    def render_status(self) -> str:
        h = self.rt.health_snapshot()
        rows = self.rt.market_pool.get_scanner_rows(
            self.rt.position_mgr.active_positions, self.rt.signal_engine.latest_by_symbol
        )
        bulls = sum(1 for r in rows if r["trend_dir"] == 1)
        bears = sum(1 for r in rows if r["trend_dir"] == -1)
        trending = sum(1 for r in rows if r["is_trending"])
        open_pos = self.rt.position_mgr.get_open_snapshot()
        float_r = sum(p.r_multiple for p in open_pos)
        an = build_analytics_summary(self.rt.repo)["combined"]
        provs = h["notifications"]["providers"]
        prov_line = "  ".join(
            f"{p['name']}(ok={p['delivered']} q={p['pending'] + p['retrying']} dl={p['dead_letter']})"
            for p in provs
        )
        ts = datetime.now(UTC).strftime("%H:%M:%S UTC")
        state_lbl = "PAUSED" if h["engine_paused"] else "ACTIVE"
        return "\n".join(
            [
                f"─── STATUS [{ts}] ─── {h['feed']['mode_label']} | {state_lbl} | {self.rt.settings.execution.mode.value} ───",
                f"  Shards   : {h['feed']['shards_connected']}/{h['feed']['shards_total']} up | {h['feed']['symbols_subscribed']}/{h['feed']['symbols_discovered']} syms | ticks={h['feed']['ticks_received']} closed={h['feed']['bars_closed']} errs={h['feed']['isolated_symbol_errors']}",
                f"  Breadth  : {bulls} BULL / {bears} BEAR / {trending} TRENDING | strat_lat={h['feed']['avg_strategy_latency_ms']:.2f}ms",
                f"  Positions: {len(open_pos)} open ({len(self.rt.position_mgr.pending_entries)} pending, float {float_r:+.2f}R) | {an['total_trades']} closed ({an['win_rate']:.1f}% WR, PF {an['profit_factor']:.2f}, {an['total_r']:+.2f}R)",
                f"  Config   : {self.rt.presets.active_config_version()} | Outbox: {prov_line}",
                f"  System   : DB={'OK' if h['db_healthy'] else 'ERR'} | RAM={h['memory_mb']:.1f}MB | CPU={h['cpu_percent']:.1f}% | up={format_duration(h['uptime_sec'])}",
            ]
        )

    def render_positions(self) -> str:
        active = self.rt.position_mgr.get_open_snapshot()
        if not active:
            return "[POSITIONS] No open positions."
        lines = [
            f"─── OPEN POSITIONS ({len(active)}) ───",
            f"{'SYMBOL':<12} {'DIR':<5} {'MODE':<6} {'ENTRY':>10} {'LIVE':>10} {'INIT_SL':>10} {'CUR_SL':>10} {'R':>7} {'STAGE':<10} {'DUR'}",
        ]
        for p in active:
            mode = "LIVE" if p.is_live_execution else "PAPER"
            lines.append(
                f"{p.symbol:<12} {p.direction.value:<5} {mode:<6} "
                f"{format_price(p.entry_price):>10} {format_price(p.current_price):>10} "
                f"{format_price(p.initial_stop_price):>10} {format_price(p.current_stop_price):>10} "
                f"{p.r_multiple:>+6.2f}R {p.lifecycle_stage.value:<10} {format_duration(p.duration_seconds())}"
            )
        return "\n".join(lines)

    def render_scan(self, query: str = "") -> str:
        q = query.strip().lower()
        rows = self.rt.market_pool.get_scanner_rows(
            self.rt.position_mgr.active_positions, self.rt.signal_engine.latest_by_symbol
        )
        if q == "open":
            rows = [r for r in rows if r["pos_dir"]]
        elif q == "trending":
            rows = [r for r in rows if r["is_trending"]]
        elif q:
            rows = [
                r
                for r in rows
                if q in r["symbol"].lower()
                or q in r["display_name"].lower()
                or q in r["category"].lower()
                or q in r["category_label"].lower()
            ]
        shown = rows[:30]
        if not shown:
            return f"[SCAN] No instruments matched '{query}'."
        lines = [
            f"─── SCAN ({len(shown)}/{len(rows)}) ───",
            f"{'SYMBOL':<12} {'CATEGORY':<18} {'PRICE':>11} {'TREND':<6} {'HTF':<7} {'CHOP/ER':<11} {'POS'}",
        ]
        for r in shown:
            tr = "BULL" if r["trend_dir"] == 1 else ("BEAR" if r["trend_dir"] == -1 else "SYNC")
            pos_txt = f"{r['pos_dir']} {r['pos_r']:+.2f}R" if r["pos_dir"] else "-"
            lines.append(
                f"{r['symbol']:<12} {r['category_label']:<18} {format_price(r['price'], r['decimals']):>11} "
                f"{tr:<6} {r['htf_bias']:<7} {r['chop']:.1f}/{r['er']:.2f}  {pos_txt}"
            )
        return "\n".join(lines)

    def render_stats(self) -> str:
        an = build_analytics_summary(self.rt.repo)
        c, p, lv = an["combined"], an["paper"], an["live"]
        recent = self.rt.repo.get_closed_positions(limit=8)
        lines = [
            "─── PERFORMANCE STATS (SQLite) ───",
            f"  Combined : {c['total_trades']} trades | WR {c['win_rate']:.1f}% | PF {c['profit_factor']:.2f} | Avg {c['average_r']:+.3f}R | Net {c['total_r']:+.2f}R (${c['total_pnl_usd']:+.2f}) | MaxDD {c['max_drawdown_r']:.2f}R",
            f"  Paper    : {p['total_trades']} trades | WR {p['win_rate']:.1f}% | Net {p['total_r']:+.2f}R",
            f"  Live     : {lv['total_trades']} trades | WR {lv['win_rate']:.1f}% | Net {lv['total_r']:+.2f}R",
            f"  Signals  : {an['signals']['total']} total (FLIP={an['signals']['flip']}, PB={an['signals']['pb']})",
        ]
        if recent:
            lines.append("  Recent Closed:")
            for pos in recent:
                lines.append(
                    f"    {pos.symbol:<12} {pos.direction.value:<4} {pos.r_multiple:>+6.2f}R | {pos.exit_reason_code or pos.close_reason[:36]}"
                )
        return "\n".join(lines)

    async def dispatch_command(self, cmd_line: str) -> str:
        parts = cmd_line.strip().split()
        if not parts:
            return ""
        cmd = parts[0].lower()
        args = parts[1:]

        if cmd in ("help", "h", "?"):
            return self.render_help()
        if cmd in ("status", "s"):
            return self.render_status()
        if cmd in ("positions", "pos", "p"):
            return self.render_positions()
        if cmd == "scan":
            return self.render_scan(" ".join(args))
        if cmd == "stats":
            return self.render_stats()
        if cmd == "config":
            mgr = self.rt.presets.config_manager
            if not args or args[0].lower() == "status":
                if mgr is None:
                    return "[CONFIG] Active version: baseline_v1 (no profile manager attached)"
                st = mgr.status_dict()
                return "\n".join([
                    f"─── CONFIG ({st['active_version']}) ───",
                    f"  Previous : {st['previous_version']} | Stage: {st['staged_mode']}",
                    f"  Overrides: {st['confirmed_overrides_count']} confirmed symbols",
                    f"  Errors   : {len(st['load_errors'])}" + (f" ({st['load_errors'][0]})" if st['load_errors'] else ""),
                ])
            sub = args[0].lower()
            if sub == "show" and len(args) >= 2:
                sym = args[1].upper()
                p = self.rt.presets.resolve(sym)
                return (
                    f"[CONFIG {sym}] preset={p.preset_id} ver={p.config_version} status={p.validation_status.value} | "
                    f"ind={p.ma_mode.value}({p.ma_len})/atr({p.atr_len})x{p.atr_mult}/pb={p.pb_touch_atr}/twap={p.use_twap_proxy}/rng={p.use_range_rvol_proxy} | "
                    f"sl={p.stop_atr_mult}ATR rr={p.rr_target} s1={p.step1_trigger_r}->{p.step1_stop_r} be={p.breakeven_r}R(+{p.breakeven_offset_r}) "
                    f"stag={p.stagnation_bars} partial={p.partial_r}R/{p.partial_pct:.0f}% trail={p.trailing_mode.value} "
                    f"stack={p.max_stack}({p.stack_trail_mode})"
                )
            if sub == "rollback":
                if mgr is None:
                    return "[CONFIG] Rollback unavailable (no profile manager)."
                ok, msg = mgr.rollback()
                if ok:
                    self.rt.presets.reload_symbol_profiles()
                    self.rt.record_event("WARNING", "cli", f"Config rolled back: {msg}")
                return f"[CONFIG] {msg}"
            return "[CONFIG] Usage: config [status|show <SYMBOL>|rollback]"
        if cmd in ("multipliers", "mult"):
            confirmed = load_confirmed_v3_symbols(
                f"{self.rt.settings.symbol_profile_dir}/validated_v3_gross.json"
            )
            return format_multiplier_matrix(
                self.rt.multiplier_specs.specs, confirmed_symbols=confirmed
            )
        if cmd == "regime":
            snap = self.rt.build_market_condition_snapshot()
            if args and args[0].lower() == "publish":
                ok = self.rt.notif_router.enqueue(build_market_condition_event(snap))
                return f"[REGIME] Snapshot {'enqueued' if ok else 'skipped'}: {snap['bull_count']} bull / {snap['bear_count']} bear / {snap['trending_count']} trending."
            return f"[REGIME] {snap['total_symbols']} syms | {snap['bull_count']} BULL / {snap['bear_count']} BEAR / {snap['trending_count']} TRENDING"
        if cmd == "mode":
            if not args:
                return f"[MODE] Current execution mode: {self.rt.settings.execution.mode.value}"
            target = args[0].upper()
            if target in (ExecutionMode.DERIV_MULTIPLIER_LIVE.value, "LIVE"):
                return "[MODE] Refused: DERIV_MULTIPLIER_LIVE cannot be enabled via CLI. Configure env vars + double lock explicitly."
            if target not in (ExecutionMode.SIGNAL_ONLY.value, ExecutionMode.SIGNAL_AND_PAPER.value):
                return "[MODE] Usage: mode [SIGNAL_ONLY|SIGNAL_AND_PAPER]"
            new_mode = ExecutionMode(target)
            self.rt.settings.execution.mode = new_mode
            self.rt.settings.execution.trading_mode = TradingMode.PAPER
            self.rt.position_mgr.exec_cfg.mode = new_mode
            self.rt.position_mgr.exec_cfg.trading_mode = TradingMode.PAPER
            self.rt.record_event("INFO", "cli", f"Execution mode switched to {new_mode.value}")
            return f"[MODE] Execution mode switched to {new_mode.value}"
        if cmd == "pause":
            self.rt.position_mgr.paused = not self.rt.position_mgr.paused
            state = "PAUSED" if self.rt.position_mgr.paused else "ACTIVE"
            self.rt.record_event("INFO", "cli", f"Position opening {state}")
            return f"[PAUSE] Signal position opening is now {state}."
        if cmd == "test":
            evt = NotificationEvent(
                event_id=uuid.uuid4().hex,
                event_type=NotificationEventType.SYSTEM_ALERT,
                priority=AlertPriority.HIGH,
                dedupe_key=f"cli-test:{uuid.uuid4().hex}",
                channel_slug="live-feed",
                payload={
                    "component": "terminal_cli",
                    "title": "Pirate AMTS v6 Test Alert",
                    "message": "Manual operational check triggered from robot terminal.",
                },
            )
            ok = self.rt.notif_router.enqueue(evt)
            return "[TEST] Test alert enqueued to configured channels." if ok else "[TEST] No eligible configured providers."
        if cmd in ("notify", "recap"):
            recap = build_daily_recap(self.rt.repo, lookback_hours=24)
            evt = build_daily_recap_event(recap)
            ok = self.rt.notif_router.enqueue(evt)
            return f"[NOTIFY] Daily recap {'enqueued' if ok else 'not sent (no eligible providers)'} (signals={recap['signals_count']}, closed={recap['closed_count']}, net={recap['net_r']:+.2f}R)."
        if cmd == "channels":
            discord = self.rt.notif_router.providers.get("discord")
            if isinstance(discord, DiscordAdapter) and discord.cfg.discord_bot_token:
                count = await discord.ensure_bot_channels()
                return f"[CHANNELS] Discord channel mapping verified ({count} channels)."
            return "[CHANNELS] Discord bot token not configured; skipping channel discovery."
        if cmd == "close":
            if not args:
                return "[CLOSE] Usage: close <SYMBOL> or close ALL --confirm"
            target = args[0]
            if target.upper() == "ALL":
                if "--confirm" not in [a.lower() for a in args[1:]]:
                    return "[CLOSE] Safeguard: closing ALL positions requires explicit confirmation: close ALL --confirm"
                open_snaps = self.rt.position_mgr.get_open_snapshot()
                closed = 0
                for p in open_snaps:
                    res = await self.rt.position_mgr.close_position_by_id(
                        p.position_id, reason="Manual CLOSE ALL via terminal CLI"
                    )
                    if res:
                        closed += 1
                return f"[CLOSE] Closed {closed} open position(s)."
            match = next(
                (p for p in self.rt.position_mgr.get_open_snapshot() if p.symbol.lower() == target.lower()),
                None,
            )
            if not match:
                return f"[CLOSE] No open position found for '{target}'."
            await self.rt.position_mgr.close_position_by_id(
                match.position_id, reason="Manual close via terminal CLI"
            )
            return f"[CLOSE] Closed {match.symbol} ({match.direction.value})."
        if cmd in ("quit", "exit", "q"):
            self.rt.request_shutdown()
            return "[SHUTDOWN] Graceful robot shutdown requested."
        return f"[CLI] Unknown command '{cmd}'. Type 'help'."

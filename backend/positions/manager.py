"""Single authoritative async PositionManager (ZERO per-position OS threads).

Upgrades:
  - Immutable `initial_stop_price` and `initial_risk_distance` (R-multiple NEVER collapses).
  - Conditional pullback / baseline-proximity PendingEntry execution with expiry & invalidation.
  - True partial-profit accounting: `banked_r + (remaining_size_pct / 100) * final_leg_r`.
  - 2-step risk reduction (`step1_trigger_r -> step1_stop_r`), stagnation exit, `STEP_TRAIL`,
    and distinct `FLIP` vs `PB` management rules (`preset.mgmt_for_signal`).
  - Risk-Free Trend Stacking (`active_stacks`): additional same-direction PB leg opens ONLY when
    ALL open legs on the symbol have already reached Breakeven (total active risk <= 1.0R!).
  - Unified stack trailing (`stack_trail_mode == "UNIFIED"`).
  - Persist-before-notify invariant & clean restart recovery.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from backend.config.presets import PresetRegistry
from backend.config.settings import ExecutionSettings
from backend.core.enums import (
    ContractLegType,
    Direction,
    EntryMode,
    ExecutionMode,
    ExitMode,
    ExitReason,
    LifecycleStage,
    PositionStatus,
    TradingMode,
    TrailingMode,
    ValidationStatus,
)
from backend.core.models import (
    Candle,
    IndicatorSnapshot,
    InstrumentMeta,
    MultiplierContract,
    PendingEntry,
    Position,
    Signal,
    SystemEvent,
    TradeEvent,
)
from backend.execution.multiplier_executor import (
    BuyReceipt,
    DerivMultiplierExecutor,
    _parse_min_sl_from_error,
    compute_multiplier_limit_orders,
    compute_split_ticket_stakes,
)
from backend.market_data.multiplier_specs import MultiplierSpecStore
from backend.storage.repository import SQLiteRepository

logger = logging.getLogger(__name__)

PositionEventCallback = Callable[[Position, TradeEvent], Awaitable[None]]
InvalidatedCallback = Callable[[Signal, str], Awaitable[None]]
ExecFailedCallback = Callable[[Signal, str], Awaitable[None]]


class PositionManager:
    """Authoritative async position lifecycle & signal-tracking manager for 90+ instruments."""

    def __init__(
        self,
        repo: SQLiteRepository,
        presets: PresetRegistry,
        exec_cfg: ExecutionSettings,
        *,
        multiplier: int = 100,
        multiplier_specs: MultiplierSpecStore | None = None,
        live_executor: DerivMultiplierExecutor | None = None,
        price_lookup: Callable[[str], tuple[float | None, float | None]] | None = None,
        watchdog_interval_sec: float = 10.0,
        on_event: PositionEventCallback | None = None,
        on_position_closed_signal: Callable[[str | None], Awaitable[None]] | None = None,
        on_signal_invalidated: InvalidatedCallback | None = None,
        on_execution_failed: ExecFailedCallback | None = None,
        on_daily_loss_cap: Callable[[float, float], Awaitable[None]] | None = None,
    ) -> None:
        self.repo = repo
        self.presets = presets
        self.exec_cfg = exec_cfg
        self.multiplier = multiplier
        self.multiplier_specs = multiplier_specs
        self.live_executor = live_executor
        self.price_lookup = price_lookup
        self.watchdog_interval_sec = max(1.0, float(watchdog_interval_sec))
        self.on_event = on_event
        self.on_position_closed_signal = on_position_closed_signal
        self.on_signal_invalidated = on_signal_invalidated
        self.on_execution_failed = on_execution_failed
        self.on_daily_loss_cap = on_daily_loss_cap

        self.active_positions: dict[str, Position] = {}
        self.active_stacks: dict[str, list[Position]] = {}
        self.live_contracts: dict[str, MultiplierContract] = {}
        self.position_contracts: dict[str, list[str]] = {}
        self.pending_entries: dict[str, PendingEntry] = {}
        self._symbol_locks: dict[str, asyncio.Lock] = {}
        self._pending_ticks: dict[str, tuple[float, float]] = {}
        self._last_tick_processed: dict[str, float] = {}
        self._last_watchdog_ts: float = 0.0
        self._last_mtm_persist: dict[str, float] = {}
        self._highs_since_entry: dict[str, float] = {}  # keyed by position_id
        self._lows_since_entry: dict[str, float] = {}   # keyed by position_id
        self._bars_open: dict[str, int] = {}            # keyed by position_id
        self._step1_active: set[str] = set()            # position_ids that fired step1 risk cut
        self._recent_bars: dict[str, deque[Candle]] = {}
        self._latest_atr: dict[str, float] = {}
        self._latest_baseline: dict[str, float] = {}
        self._daily_loss_alert_date: str | None = None
        self.paused: bool = False
        self._stop_flag: bool = False

    def _get_lock(self, symbol: str) -> asyncio.Lock:
        lock = self._symbol_locks.get(symbol)
        if lock is None:
            lock = asyncio.Lock()
            self._symbol_locks[symbol] = lock
        return lock

    def _sync_primary(self, symbol: str) -> None:
        stack = self.active_stacks.get(symbol)
        if stack:
            self.active_positions[symbol] = stack[-1]
        else:
            self.active_stacks.pop(symbol, None)
            self.active_positions.pop(symbol, None)

    def _resolve_preset(self, symbol: str, preset_id: str):
        return self.presets.resolve(symbol) if self.presets.has(symbol.upper()) else self.presets.get(preset_id)

    @staticmethod
    def _tier_label(preset: Any) -> str:
        tier = str(getattr(preset, "promotion_tier", "") or "").strip().upper()
        if tier:
            return tier
        status = getattr(getattr(preset, "validation_status", None), "value", "")
        return "TIER_A" if status == "CONFIRMED" else "BASELINE"

    def _active_trading_mode(self) -> TradingMode:
        if (
            self.exec_cfg.trading_mode == TradingMode.LIVE
            or self.exec_cfg.mode == ExecutionMode.DERIV_MULTIPLIER_LIVE
        ):
            return TradingMode.LIVE
        if (
            self.exec_cfg.trading_mode == TradingMode.DEMO
            or self.exec_cfg.mode == ExecutionMode.DERIV_MULTIPLIER_DEMO
        ):
            return TradingMode.DEMO
        return TradingMode.PAPER

    def _open_contracts_for_position(
        self, position_id: str, *, include_closing: bool = True
    ) -> list[MultiplierContract]:
        cids = self.position_contracts.get(position_id, [])
        allowed = ("OPEN", "CLOSING") if include_closing else ("OPEN",)
        return [
            self.live_contracts[cid]
            for cid in cids
            if cid in self.live_contracts and self.live_contracts[cid].status in allowed
        ]

    def _all_contracts_for_position(self, position_id: str) -> list[MultiplierContract]:
        cids = self.position_contracts.get(position_id, [])
        return [self.live_contracts[cid] for cid in cids if cid in self.live_contracts]

    def _can_stack_same_dir(self, symbol: str, direction: Direction, signal_type: str, max_stack: int) -> bool:
        stack = self.active_stacks.get(symbol, [])
        if not stack:
            return True
        if len(stack) >= max(1, max_stack):
            return False
        if signal_type.upper() != "PB":
            return False
        if any(p.direction != direction for p in stack):
            return False
        # HARD RISK-FREE INVARIANT (<= 1.0R net risk): every existing open leg MUST already
        # have Breakeven locked AND live stop at/beyond entry!
        for p in stack:
            if not p.break_even_active:
                return False
            if p.direction == Direction.BUY and p.current_stop_price < p.entry_price - 1e-12:
                return False
            if p.direction == Direction.SELL and p.current_stop_price > p.entry_price + 1e-12:
                return False
            if p.is_live_execution:
                for mc in self._open_contracts_for_position(p.position_id):
                    if not mc.break_even_active:
                        return False
                    vsl = mc.virtual_sl_price
                    if vsl is None:
                        return False
                    if mc.direction == Direction.BUY and vsl < mc.entry_spot - 1e-12:
                        return False
                    if mc.direction == Direction.SELL and vsl > mc.entry_spot + 1e-12:
                        return False
        return True

    def restore_open_positions(self) -> int:
        """Reload all OPEN positions and MultiplierContracts from SQLite cleanly."""
        if not self.exec_cfg.restore_open_positions:
            return 0
        positions = self.repo.get_open_positions()
        positions.sort(key=lambda p: (p.stack_index, p.entry_time))
        for pos in positions:
            self.active_stacks.setdefault(pos.symbol, []).append(pos)
            self._sync_primary(pos.symbol)
            self._last_mtm_persist[pos.position_id] = time.time()
            self._highs_since_entry[pos.position_id] = max(pos.entry_price, pos.current_price)
            self._lows_since_entry[pos.position_id] = min(pos.entry_price, pos.current_price)
            self._bars_open[pos.position_id] = 0

        open_contracts = self.repo.get_open_multiplier_contracts()
        for mc in open_contracts:
            self.live_contracts[mc.contract_id] = mc
            cids = self.position_contracts.setdefault(mc.position_id, [])
            if mc.contract_id not in cids:
                cids.append(mc.contract_id)
            if mc.step1_active:
                self._step1_active.add(mc.position_id)

        if positions or open_contracts:
            logger.info(
                "Restored %d OPEN position(s) and %d live Multiplier contract(s) from SQLite.",
                len(positions),
                len(open_contracts),
            )
        return len(positions)

    async def reconcile_live_contracts(self) -> dict[str, int]:
        """Reconcile restored OPEN MultiplierContracts against Deriv's live portfolio."""
        stats = {"resubscribed": 0, "reconciled_closed": 0}
        if self.live_executor is None or not self.live_executor.connected:
            return stats
        open_mcs = [mc for mc in list(self.live_contracts.values()) if mc.status in ("OPEN", "CLOSING")]
        if not open_mcs:
            return stats

        portfolio = await self.live_executor.fetch_portfolio()
        live_ids = {str(c.get("contract_id")) for c in portfolio if c.get("contract_id") is not None}

        for mc in open_mcs:
            if mc.contract_id in live_ids:
                poc = await self.live_executor.subscribe_open_contract(mc.contract_id)
                stats["resubscribed"] += 1
                if isinstance(poc, dict):
                    await self.on_contract_update(poc)
                # Ensure broker-side SL stays synced after restarts/reconnects for protected positions
                pos = next(
                    (p for p in self.active_stacks.get(mc.symbol, []) if p.position_id == mc.position_id),
                    None,
                )
                if pos is not None and pos.status == PositionStatus.OPEN and (
                    pos.runner_active or pos.break_even_active or pos.position_id in self._step1_active
                ):
                    await self._sync_live_stop_update(
                        pos, pos.current_stop_price, stage=pos.lifecycle_stage.value
                    )
            else:
                snap = await self.live_executor.fetch_contract_snapshot(mc.contract_id)
                if isinstance(snap, dict):
                    await self.on_contract_update(snap)
                    stats["reconciled_closed"] += 1
        logger.info(
            "[MULT-RECONCILE] Resubscribed=%d, ReconciledClosed=%d",
            stats["resubscribed"],
            stats["reconciled_closed"],
        )
        return stats

    def push_tick(self, symbol: str, live_price: float, active_trail: float) -> None:
        """Non-blocking tick enqueue processed by the shared async monitor loop."""
        if symbol in self.active_stacks or symbol in self.pending_entries:
            self._pending_ticks[symbol] = (live_price, active_trail)

    async def _watchdog_check_open_positions(self) -> None:
        """Actively price-check open positions & stale live contracts so no TP/SL is ever missed."""
        now = time.time()
        if self.price_lookup is not None:
            for sym in list(self.active_stacks.keys()):
                last_ts = self._last_tick_processed.get(sym, 0.0)
                if (now - last_ts) >= self.watchdog_interval_sec:
                    px, trail = self.price_lookup(sym)
                    if px is not None and px > 0.0:
                        await self.process_tick(sym, px, trail)

        if self.live_executor is not None and self.live_executor.connected:
            for mc in list(self.live_contracts.values()):
                if mc.status == "OPEN" and (now - mc.updated_at) > 60.0:
                    try:
                        snap = await self.live_executor.fetch_contract_snapshot(mc.contract_id)
                        if isinstance(snap, dict):
                            await self.on_contract_update(snap)
                    except Exception as exc:
                        logger.debug("[WATCHDOG] Snapshot check failed for %s: %s", mc.contract_id, exc)

    async def run_monitor_loop(self) -> None:
        """Single lightweight shared async loop monitoring all active & pending positions."""
        while not self._stop_flag:
            if self._pending_ticks:
                batch = list(self._pending_ticks.items())
                self._pending_ticks.clear()
                for sym, (px, trail) in batch:
                    await self.process_tick(sym, px, trail)
            now = time.time()
            if (now - self._last_watchdog_ts) >= self.watchdog_interval_sec:
                self._last_watchdog_ts = now
                await self._watchdog_check_open_positions()
            await asyncio.sleep(0.25)

    def stop(self) -> None:
        self._stop_flag = True

    async def _emit(self, pos: Position, event: TradeEvent) -> None:
        if self.on_event:
            try:
                await self.on_event(pos, event)
            except Exception as exc:
                logger.error("[%s] Position event listener failed (%s): %s", pos.symbol, event.event_type, exc)

    async def _invalidate_pending(self, pend: PendingEntry, reason: str) -> None:
        logger.info("[%s] Pending entry invalidated (%s): %s", pend.signal.symbol, pend.signal.signal_id[:8], reason)
        if self.on_signal_invalidated:
            try:
                await self.on_signal_invalidated(pend.signal, reason)
            except Exception as exc:
                logger.error("[%s] Invalidation callback failed: %s", pend.signal.symbol, exc)

    def _compute_pending_limit(self, signal: Signal, preset_entry_mode: EntryMode, offset_atr: float, ext_atr: float) -> float | None:
        if preset_entry_mode == EntryMode.IMMEDIATE_CLOSE or offset_atr <= 0.0 or signal.atr_value <= 0.0:
            return None
        d = signal.direction
        if preset_entry_mode in (EntryMode.PULLBACK_OR_MARKET, EntryMode.PULLBACK_LIMIT_ONLY):
            return (
                signal.entry_reference - offset_atr * signal.atr_value
                if d == Direction.BUY
                else signal.entry_reference + offset_atr * signal.atr_value
            )
        if preset_entry_mode == EntryMode.BASELINE_PROXIMITY_LIMIT:
            cur_ext = (
                (signal.entry_reference - signal.baseline_value) / signal.atr_value
                if d == Direction.BUY
                else (signal.baseline_value - signal.entry_reference) / signal.atr_value
            )
            if cur_ext <= ext_atr:
                return None
            return (
                max(signal.baseline_value, signal.entry_reference - offset_atr * signal.atr_value)
                if d == Direction.BUY
                else min(signal.baseline_value, signal.entry_reference + offset_atr * signal.atr_value)
            )
        return None

    async def handle_signal(self, signal: Signal, meta: InstrumentMeta) -> Position | None:
        """Handle a validated AMTS v6 signal respecting mode, entry precision & risk-free stacking."""
        if self.paused:
            logger.info("[%s] Engine paused; skipping signal %s", signal.symbol, signal.signal_id[:8])
            return None
        if self.exec_cfg.mode == ExecutionMode.SIGNAL_ONLY:
            logger.info("[%s] SIGNAL_ONLY mode active; no position opened for %s", signal.symbol, signal.signal_id[:8])
            return None

        preset = self._resolve_preset(meta.symbol, meta.preset_id)

        async with self._get_lock(signal.symbol):
            old_pend = self.pending_entries.get(signal.symbol)
            if old_pend is not None:
                if old_pend.signal.direction != signal.direction:
                    self.pending_entries.pop(signal.symbol, None)
                    await self._invalidate_pending(old_pend, f"Superseded by opposite {signal.direction.value} signal")
                else:
                    return None

            stack = list(self.active_stacks.get(signal.symbol, []))
            if stack:
                if stack[0].direction != signal.direction:
                    # Opposite confirmed signal closes ALL open legs in the stack
                    for leg in stack:
                        await self._close_leg_locked(
                            leg,
                            exit_price=signal.entry_reference,
                            exit_reason=ExitReason.OPPOSITE_SIGNAL,
                            note=f"Opposite {signal.signal_type.value} {signal.direction.value} signal confirmed",
                        )
                elif not self._can_stack_same_dir(signal.symbol, signal.direction, signal.signal_type.value, preset.max_stack):
                    return None
            elif (
                self.exec_cfg.max_concurrent_positions > 0
                and len(self.active_positions) >= self.exec_cfg.max_concurrent_positions
            ):
                logger.warning("[%s] MAX_CONCURRENT_POSITIONS reached; skipping open.", signal.symbol)
                return None

            limit_px = self._compute_pending_limit(
                signal, preset.entry_mode, preset.entry_offset_atr, preset.entry_extension_atr
            )
            if limit_px is not None:
                inv_dist = preset.stop_atr_mult * signal.atr_value
                chase_px = (
                    signal.entry_reference + preset.entry_max_chase_atr * signal.atr_value
                    if signal.direction == Direction.BUY
                    else signal.entry_reference - preset.entry_max_chase_atr * signal.atr_value
                )
                inv_px = (
                    signal.entry_reference - inv_dist
                    if signal.direction == Direction.BUY
                    else signal.entry_reference + inv_dist
                )
                self.pending_entries[signal.symbol] = PendingEntry(
                    pending_id=uuid.uuid4().hex,
                    signal=signal,
                    meta=meta,
                    preset=preset,
                    limit_price=limit_px,
                    created_bar_epoch=signal.candle_open_time,
                    max_wait_bars=max(1, preset.entry_max_wait_bars),
                    max_chase_price=chase_px,
                    invalidation_price=inv_px,
                )
                logger.info(
                    "[PENDING ENTRY] %s %s (%s) waiting for limit %.5f (ref=%.5f, max_wait=%d bars)",
                    signal.direction.value, signal.symbol, preset.entry_mode.value,
                    limit_px, signal.entry_reference, preset.entry_max_wait_bars,
                )
                return None

            stack_idx = len(self.active_stacks.get(signal.symbol, [])) + 1
            return await self._open_locked(
                signal,
                meta,
                fill_price=signal.entry_reference,
                entry_mode_label=preset.entry_mode.value,
                config_version=preset.config_version,
                stack_leg=stack_idx,
            )

    async def on_bar_closed(self, symbol: str, candle: Candle, snap: IndicatorSnapshot) -> None:
        """Advance pending entry counters, bar history, and check stagnation exits."""
        self._recent_bars.setdefault(symbol, deque(maxlen=25)).append(candle)
        if snap.atr > 0:
            self._latest_atr[symbol] = snap.atr
        self._latest_baseline[symbol] = snap.baseline

        async with self._get_lock(symbol):
            # 1. Check stagnation exits on open legs
            for pos in list(self.active_stacks.get(symbol, [])):
                pid = pos.position_id
                self._bars_open[pid] = self._bars_open.get(pid, 0) + 1
                preset = self._resolve_preset(symbol, pos.preset_id)
                mgmt = preset.mgmt_for_signal(pos.signal_type)
                stag_bars = int(mgmt["stagnation_bars"])
                if stag_bars > 0 and self._bars_open[pid] >= stag_bars and pos.mfe_r < float(mgmt["stagnation_min_mfe_r"]):
                    await self._close_leg_locked(
                        pos,
                        exit_price=candle.close,
                        exit_reason=ExitReason.STAGNATION_EXIT,
                        note=f"Stagnation exit after {self._bars_open[pid]} bars (MFE {pos.mfe_r:+.2f}R < {float(mgmt['stagnation_min_mfe_r']):.2f}R)",
                    )

            # 2. Pending conditional entry timeout check
            pend = self.pending_entries.get(symbol)
            if pend is None or candle.epoch <= pend.created_bar_epoch:
                return
            pend.bars_waited += 1
            d = pend.signal.direction
            if pend.bars_waited >= pend.max_wait_bars:
                self.pending_entries.pop(symbol, None)
                if not self._can_stack_same_dir(symbol, d, pend.signal.signal_type.value, pend.preset.max_stack):
                    await self._invalidate_pending(pend, "Stacking eligibility lost before fallback entry.")
                    return
                if pend.preset.entry_mode == EntryMode.PULLBACK_OR_MARKET:
                    chase_ok = (candle.close <= pend.max_chase_price) if d == Direction.BUY else (candle.close >= pend.max_chase_price)
                    trend_ok = (snap.trend_dir == 1) if d == Direction.BUY else (snap.trend_dir == -1)
                    if chase_ok and trend_ok:
                        stack_idx = len(self.active_stacks.get(symbol, [])) + 1
                        await self._open_locked(
                            pend.signal, pend.meta,
                            fill_price=candle.close,
                            entry_mode_label="PULLBACK_OR_MARKET",
                            config_version=pend.preset.config_version,
                            stack_leg=stack_idx,
                        )
                    else:
                        await self._invalidate_pending(pend, "Max wait elapsed and trend/chase guard rejected fallback entry.")
                else:
                    await self._invalidate_pending(pend, f"Pending limit expired after {pend.bars_waited} bars without fill.")

    async def _evaluate_live_plan(
        self,
        signal: Signal,
        preset: Any,
        mgmt: dict[str, Any],
    ) -> tuple[bool, dict[str, Any]]:
        """
        Decide whether a signal should execute on Deriv Multipliers (DEMO/LIVE) or fall back to PAPER.
        Returns `(should_execute_live, plan_dict)`.
        """
        tmode = self._active_trading_mode()
        if tmode == TradingMode.PAPER:
            return False, {"reason": "paper_mode"}

        # 1. Promotion tier & confirmation gate
        raw_tier = str(getattr(preset, "promotion_tier", "") or "").strip().upper()
        tier = (
            raw_tier
            if raw_tier in ("TIER_A", "TIER_B", "TIER_C")
            else ("TIER_A" if preset.validation_status == ValidationStatus.CONFIRMED else "TIER_C")
        )
        if self.exec_cfg.trade_only_confirmed_v3:
            if tier == "TIER_C":
                if raw_tier:
                    logger.info(
                        "[%s] TIER_C research queue (status=%s); signal sent, tracking PAPER shadow.",
                        signal.symbol,
                        preset.validation_status.value,
                    )
                    return False, {"reason": "tier_c_shadow"}
                logger.info(
                    "[%s] TRADE_ONLY_CONFIRMED_V3 active (status=%s); signal sent, tracking PAPER only.",
                    signal.symbol,
                    preset.validation_status.value,
                )
                return False, {"reason": "not_confirmed_v3"}
            if tier == "TIER_B" and not self.exec_cfg.execute_tier_b_live:
                logger.info(
                    "[%s] TIER_B incubation (EXECUTE_TIER_B_LIVE=false); signal sent, tracking PAPER shadow.",
                    signal.symbol,
                )
                return False, {"reason": "tier_b_shadow"}

        # 1b. Per-symbol max spread+commission gate
        max_sp_bps = float(getattr(preset, "max_spread_bps", 0.0) or 0.0)
        if max_sp_bps > 0.0 and (float(preset.spread_bps) + float(preset.commission_bps)) > max_sp_bps:
            logger.info(
                "[%s] Estimated spread+comm %.2f bps exceeds max_spread_bps %.2f; tracking PAPER shadow.",
                signal.symbol,
                float(preset.spread_bps) + float(preset.commission_bps),
                max_sp_bps,
            )
            return False, {"reason": "max_spread_exceeded"}

        # 2. Multiplier spec lookup (mid multiplier, override, stake-capped SL & stake bounds)
        chosen_mult = self.multiplier
        min_stake = 1.0
        max_stake = 1000.0
        deriv_sym = signal.symbol
        avail_mults: list[int] = []
        if self.multiplier_specs is not None:
            spec = self.multiplier_specs.get(signal.symbol)
            if spec is not None:
                if not spec.multipliers_supported or spec.selected_mid_multiplier is None:
                    logger.info(
                        "[%s] Multipliers unsupported on Deriv; signal sent, skipping live execution.",
                        signal.symbol,
                    )
                    return False, {"reason": "multipliers_unsupported"}
                avail_mults = sorted(int(m) for m in (spec.available_multipliers or []) if int(m) > 0)
                chosen_mult = spec.selected_mid_multiplier
                mult_ov = getattr(preset, "multiplier_override", None)
                if mult_ov is not None and int(mult_ov) in avail_mults:
                    chosen_mult = int(mult_ov)
                min_stake = spec.min_stake or 1.0
                max_stake = spec.max_stake or 1000.0
                deriv_sym = spec.symbol

        # 3. Daily loss cap circuit breaker (0 = disabled)
        if self.exec_cfg.max_daily_loss_usd > 0.0:
            daily_pnl = self.repo.get_daily_realized_pnl_usd(trading_modes=("DEMO", "LIVE"))
            if daily_pnl <= -abs(self.exec_cfg.max_daily_loss_usd):
                today = datetime.now(UTC).strftime("%Y-%m-%d")
                msg = (
                    f"Daily loss cap reached (${daily_pnl:.2f} <= -${abs(self.exec_cfg.max_daily_loss_usd):.2f}); "
                    f"skipping {tmode.value} execution for {signal.symbol}."
                )
                logger.warning("[RISK GUARD] %s", msg)
                if self._daily_loss_alert_date != today:
                    self._daily_loss_alert_date = today
                    self.repo.record_system_event(
                        SystemEvent(
                            event_id=uuid.uuid4().hex,
                            level="WARNING",
                            component="risk_guard",
                            message=msg,
                            correlation_id=signal.correlation_id,
                        )
                    )
                    if self.on_daily_loss_cap:
                        try:
                            await self.on_daily_loss_cap(daily_pnl, abs(self.exec_cfg.max_daily_loss_usd))
                        except Exception as exc:
                            logger.error("on_daily_loss_cap callback failed: %s", exc)
                return False, {"reason": "daily_loss_cap"}

        # 4. Concurrent contract cap (0 = unlimited)
        if self.exec_cfg.max_concurrent_contracts > 0:
            open_contracts = sum(
                1 for c in self.live_contracts.values() if c.status in ("OPEN", "CLOSING")
            )
            available_slots = self.exec_cfg.max_concurrent_contracts - open_contracts
            if available_slots <= 0:
                logger.warning(
                    "[%s] MAX_CONCURRENT_CONTRACTS (%d) reached; tracking PAPER only.",
                    signal.symbol,
                    self.exec_cfg.max_concurrent_contracts,
                )
                return False, {"reason": "max_concurrent_contracts"}
        else:
            available_slots = 999_999

        # 5. Stake sizing (fixed USD or % of balance) * tier-aware position_sizing_weight
        if (
            self.exec_cfg.stake_balance_pct > 0.0
            and self.live_executor is not None
            and self.live_executor.account_balance is not None
            and self.live_executor.account_balance > 0.0
        ):
            base_stake = round(
                self.live_executor.account_balance * (self.exec_cfg.stake_balance_pct / 100.0), 2
            )
        else:
            base_stake = round(float(self.exec_cfg.base_stake_usd), 2)

        raw_weight = float(getattr(preset, "position_sizing_weight", 1.0) or 1.0)
        if tier == "TIER_B":
            eff_weight = min(0.25, max(0.05, raw_weight))
        elif tier == "TIER_A":
            eff_weight = min(1.50, max(0.25, raw_weight))
        else:
            eff_weight = min(1.50, max(0.10, raw_weight))
        total_stake = round(max(min_stake, base_stake * eff_weight), 2)

        # For stake-capped SL (RB*/CRASH*/BOOM*/JD*), choose highest supported multiplier so broker stop-out <= 1.0R
        if bool(getattr(preset, "stake_capped_sl", False)) and avail_mults and signal.entry_reference > 0.0:
            stop_frac = signal.initial_risk_distance / signal.entry_reference
            if stop_frac > 0.0:
                needed_mult = 1.0 / stop_frac
                higher = [m for m in avail_mults if m >= needed_mult]
                chosen_mult = higher[0] if higher else avail_mults[-1]
        elif avail_mults and signal.entry_reference > 0.0 and signal.initial_risk_distance > 0.0:
            # ATR-aware multiplier step-down + commission-cap guard for non-spike symbols
            stop_frac = signal.initial_risk_distance / signal.entry_reference
            fallback_bps = float(getattr(preset, "commission_bps", 0.0) or 0.0)

            def _est_comm_frac(mult_val: int) -> float:
                if self.live_executor is not None and hasattr(self.live_executor, "estimate_commission_fraction"):
                    return float(
                        self.live_executor.estimate_commission_fraction(
                            deriv_sym, mult_val, fallback_comm_bps_side=fallback_bps
                        )
                    )
                return 2.0 * (max(0.0, fallback_bps) / 10_000.0) * float(mult_val)

            def _fits_limits(mult_val: int) -> tuple[bool, float, float]:
                c_frac = _est_comm_frac(mult_val)
                r_frac = stop_frac * float(mult_val) + c_frac
                return (r_frac <= 0.85 and c_frac <= 0.12), r_frac, c_frac

            ok_cur, cur_risk, cur_comm = _fits_limits(chosen_mult)
            if not ok_cur:
                candidates = sorted((m for m in avail_mults if m <= chosen_mult), reverse=True)
                picked = avail_mults[0]
                picked_risk, picked_comm = cur_risk, cur_comm
                for cand_m in candidates:
                    ok_c, r_c, c_c = _fits_limits(cand_m)
                    if ok_c:
                        picked, picked_risk, picked_comm = cand_m, r_c, c_c
                        break
                    picked, picked_risk, picked_comm = cand_m, r_c, c_c
                if picked != chosen_mult:
                    logger.info(
                        "[%s] ATR/commission multiplier step-down x%d -> x%d (stop=%.3f%%, est_risk=%.0f%%, est_comm=%.1f%%)",
                        signal.symbol,
                        chosen_mult,
                        picked,
                        stop_frac * 100.0,
                        picked_risk * 100.0,
                        picked_comm * 100.0,
                    )
                    chosen_mult = picked

        if self.live_executor is not None and hasattr(self.live_executor, "get_effective_stake_bounds"):
            eff_min, eff_max = self.live_executor.get_effective_stake_bounds(deriv_sym, chosen_mult)
            if eff_min is not None and eff_min > min_stake:
                min_stake = float(eff_min)
            if eff_max is not None and eff_max >= min_stake:
                max_stake = min(max_stake, float(eff_max))

        total_stake = max(min_stake, min(total_stake, max_stake))
        legs = compute_split_ticket_stakes(
            total_stake=total_stake,
            partial_pct=float(mgmt["partial_pct"]),
            partial_r=float(mgmt["partial_r"]),
            min_stake=min_stake,
            max_stake=max_stake,
            available_contract_slots=available_slots,
        )
        if not legs:
            logger.warning(
                "[%s] Computed stake $%.2f outside Deriv bounds [$%.2f, $%.2f]; skipping live order.",
                signal.symbol,
                total_stake,
                min_stake,
                max_stake,
            )
            return False, {"reason": "stake_out_of_bounds"}

        return True, {
            "trading_mode": tmode,
            "deriv_symbol": deriv_sym,
            "multiplier": chosen_mult,
            "min_stake": min_stake,
            "max_stake": max_stake,
            "legs": legs,
            "total_stake": round(sum(s for _, s in legs), 2),
        }

    async def _open_locked(
        self,
        signal: Signal,
        meta: InstrumentMeta,
        *,
        fill_price: float,
        entry_mode_label: str = "IMMEDIATE_CLOSE",
        config_version: str = "baseline_v1",
        stack_leg: int = 1,
    ) -> Position | None:
        preset = self._resolve_preset(meta.symbol, meta.preset_id)
        mgmt = preset.mgmt_for_signal(signal.signal_type.value)
        risk = signal.initial_risk_distance
        rr_t = float(mgmt["rr_target"])

        should_live, live_plan = await self._evaluate_live_plan(signal, preset, mgmt)
        is_live = False
        trading_mode_str = "PAPER"
        chosen_mult = self.multiplier
        stake_for_pos = float(self.exec_cfg.base_stake_usd)
        opened_contracts: list[MultiplierContract] = []
        primary_contract_id: str | None = None
        leg_mode_str = "SINGLE"
        exec_mode_for_pos = ExecutionMode.SIGNAL_AND_PAPER

        pos_id = uuid.uuid4().hex
        if should_live:
            tmode: TradingMode = live_plan["trading_mode"]
            if self.live_executor is None or not self.live_executor.is_execution_enabled:
                msg = f"Live execution blocked for {signal.symbol}: not authorized"
                self.repo.record_system_event(
                    SystemEvent(
                        event_id=uuid.uuid4().hex,
                        level="WARNING",
                        component="execution",
                        message=msg,
                        correlation_id=signal.correlation_id,
                    )
                )
                if self.on_execution_failed:
                    await self.on_execution_failed(signal, msg)
                return None

            deriv_sym: str = live_plan["deriv_symbol"]
            chosen_mult = int(live_plan["multiplier"])
            legs: list[tuple[ContractLegType, float]] = live_plan["legs"]
            attach_runner_tp = self.exec_cfg.hard_take_profit_enabled or (
                config_version != "baseline_v1"
                and mgmt["exit_mode"] in (ExitMode.FIXED_RR, ExitMode.HYBRID_CAP)
            )

            receipts: list[tuple[ContractLegType, BuyReceipt, float | None]] = []
            # Support legacy monkey-patched `open_multiplier_contract` in existing tests
            has_custom_legacy = (
                not isinstance(self.live_executor, DerivMultiplierExecutor)
                or (
                    "open_multiplier_contract" in getattr(self.live_executor, "__dict__", {})
                    and "open_multiplier_order" not in getattr(self.live_executor, "__dict__", {})
                )
            )
            if has_custom_legacy:
                try:
                    cid = await self.live_executor.open_multiplier_contract(
                        symbol=deriv_sym,
                        direction=signal.direction.value,
                        stake=live_plan["total_stake"],
                        multiplier=chosen_mult,
                    )
                except Exception as exc:
                    err_txt = str(exc)[:200]
                    self.repo.record_system_event(
                        SystemEvent(
                            event_id=uuid.uuid4().hex,
                            level="ERROR",
                            component="execution",
                            message=f"Live execution failed for {signal.symbol}",
                            correlation_id=signal.correlation_id,
                            details={"error": err_txt},
                        )
                    )
                    if self.on_execution_failed:
                        await self.on_execution_failed(signal, err_txt)
                    return None
                if not cid:
                    msg = f"Live execution rejected or unconfirmed for {signal.symbol}"
                    self.repo.record_system_event(
                        SystemEvent(
                            event_id=uuid.uuid4().hex,
                            level="WARNING",
                            component="execution",
                            message=msg,
                            correlation_id=signal.correlation_id,
                        )
                    )
                    if self.on_execution_failed:
                        await self.on_execution_failed(signal, msg)
                    return None
                primary_contract_id = str(cid)
                receipts.append(
                    (
                        ContractLegType.SINGLE,
                        BuyReceipt(
                            contract_id=primary_contract_id,
                            proposal_id="",
                            symbol=deriv_sym,
                            contract_type="MULTUP" if signal.direction == Direction.BUY else "MULTDOWN",
                            multiplier=chosen_mult,
                            stake_usd=live_plan["total_stake"],
                            buy_price=live_plan["total_stake"],
                            entry_spot=fill_price,
                        ),
                        (risk * rr_t) if attach_runner_tp else None,
                    )
                )
            else:
                for idx, (leg_type, leg_stake) in enumerate(legs):
                    if leg_type == ContractLegType.PARTIAL_LEG:
                        tp_dist: float | None = risk * float(mgmt["partial_r"])
                    else:
                        tp_dist = (risk * rr_t) if attach_runner_tp else None
                    try:
                        rcpt = await self.live_executor.open_multiplier_order(
                            symbol=deriv_sym,
                            direction=signal.direction.value,
                            stake=leg_stake,
                            multiplier=chosen_mult,
                            entry_price=fill_price,
                            sl_distance=risk,
                            tp_distance=tp_dist,
                        )
                    except Exception as exc:
                        err_txt = str(exc)[:200]
                        if idx == 0:
                            self.repo.record_system_event(
                                SystemEvent(
                                    event_id=uuid.uuid4().hex,
                                    level="ERROR",
                                    component="execution",
                                    message=f"Live execution failed for {signal.symbol}",
                                    correlation_id=signal.correlation_id,
                                    details={"error": err_txt},
                                )
                            )
                            if self.on_execution_failed:
                                await self.on_execution_failed(signal, err_txt)
                            return None
                        logger.warning(
                            "[%s] Split leg #2 failed (%s); keeping leg #1 as SINGLE contract.",
                            signal.symbol,
                            err_txt,
                        )
                        break

                    if rcpt is None:
                        if idx == 0:
                            # If split-ticket PARTIAL_LEG failed (e.g. R:R guard on tight TP1), retry once as SINGLE
                            if leg_type == ContractLegType.PARTIAL_LEG and len(legs) == 2:
                                single_stake = float(live_plan["total_stake"])
                                single_tp = (risk * rr_t) if attach_runner_tp else None
                                logger.info(
                                    "[%s] Split PARTIAL_LEG rejected; retrying as SINGLE ($%.2f) with runner TP.",
                                    signal.symbol,
                                    single_stake,
                                )
                                try:
                                    single_rcpt = await self.live_executor.open_multiplier_order(
                                        symbol=deriv_sym,
                                        direction=signal.direction.value,
                                        stake=single_stake,
                                        multiplier=chosen_mult,
                                        entry_price=fill_price,
                                        sl_distance=risk,
                                        tp_distance=single_tp,
                                    )
                                except Exception as exc:
                                    single_rcpt = None
                                    logger.warning("[%s] SINGLE fallback failed: %s", signal.symbol, exc)
                                if single_rcpt is not None:
                                    receipts.append((ContractLegType.SINGLE, single_rcpt, single_tp))
                                    break
                            msg = f"Live execution rejected or unconfirmed for {signal.symbol}"
                            self.repo.record_system_event(
                                SystemEvent(
                                    event_id=uuid.uuid4().hex,
                                    level="WARNING",
                                    component="execution",
                                    message=msg,
                                    correlation_id=signal.correlation_id,
                                )
                            )
                            if self.on_execution_failed:
                                await self.on_execution_failed(signal, msg)
                            return None
                        logger.warning(
                            "[%s] Split leg #2 rejected; downgrading leg #1 to SINGLE.",
                            signal.symbol,
                        )
                        break
                    receipts.append((leg_type, rcpt, tp_dist))

            if not receipts:
                return None

            # If only one leg succeeded out of a planned split, downgrade it cleanly to SINGLE
            if len(receipts) == 1 and receipts[0][0] != ContractLegType.SINGLE:
                _, rc0, _ = receipts[0]
                receipts[0] = (ContractLegType.SINGLE, rc0, (risk * rr_t) if attach_runner_tp else None)

            is_live = True
            trading_mode_str = tmode.value
            exec_mode_for_pos = (
                ExecutionMode.DERIV_MULTIPLIER_LIVE
                if tmode == TradingMode.LIVE
                else ExecutionMode.DERIV_MULTIPLIER_DEMO
            )
            leg_mode_str = "SPLIT_TICKET" if len(receipts) == 2 else "SINGLE"
            stake_for_pos = round(sum(r.stake_usd for _, r, _ in receipts), 2)
            primary_contract_id = receipts[0][1].contract_id
            # Anchor fill_price to actual broker entry spot for accurate virtual SL/BE alignment
            fill_price = receipts[0][1].entry_spot or fill_price

            for leg_type, rcpt, tp_dist in receipts:
                e_spot = rcpt.entry_spot or fill_price
                if signal.direction == Direction.BUY:
                    mc_init_sl = e_spot - risk
                    mc_tp = (e_spot + tp_dist) if tp_dist else None
                else:
                    mc_init_sl = e_spot + risk
                    mc_tp = (e_spot - tp_dist) if tp_dist else None
                opened_contracts.append(
                    MultiplierContract(
                        contract_id=rcpt.contract_id,
                        position_id=pos_id,
                        symbol=signal.symbol,
                        direction=signal.direction,
                        contract_type=rcpt.contract_type,
                        trading_mode=trading_mode_str,
                        leg_type=leg_type,
                        stack_index=stack_leg,
                        multiplier=rcpt.multiplier,
                        stake_usd=rcpt.stake_usd,
                        entry_spot=e_spot,
                        initial_stop_price=mc_init_sl,
                        current_stop_price=mc_init_sl,
                        target_price=mc_tp,
                        initial_risk_distance=risk,
                        native_sl_usd=rcpt.native_sl_usd,
                        native_tp_usd=rcpt.native_tp_usd,
                        commission_usd=rcpt.commission_usd,
                        min_sl_usd=rcpt.min_sl_usd,
                        max_sl_usd=rcpt.max_sl_usd,
                        virtual_sl_price=mc_init_sl,
                        virtual_tp_price=mc_tp if leg_type == ContractLegType.PARTIAL_LEG else None,
                        break_even_active=False,
                        step1_active=False,
                        trailing_stage="OPEN",
                        status="OPEN",
                        current_spot=e_spot,
                    )
                )

        if signal.direction == Direction.BUY:
            init_sl = fill_price - risk
            tp = fill_price + risk * rr_t
            imp_atr = (signal.entry_reference - fill_price) / signal.atr_value if signal.atr_value > 0 else 0.0
        else:
            init_sl = fill_price + risk
            tp = fill_price - risk * rr_t
            imp_atr = (fill_price - signal.entry_reference) / signal.atr_value if signal.atr_value > 0 else 0.0

        reason_txt = signal.reason
        if stack_leg > 1:
            reason_txt = f"[STACK #{stack_leg} | NET RISK <= 1.0R] {reason_txt}"

        pos = Position(
            position_id=pos_id,
            symbol=signal.symbol,
            display_name=meta.display_name,
            direction=signal.direction,
            entry_price=fill_price,
            entry_time=time.time(),
            stake_usd=stake_for_pos,
            multiplier=chosen_mult,
            atr_at_entry=signal.atr_value,
            initial_stop_price=init_sl,
            current_stop_price=init_sl,
            ref_target_price=tp,
            active_trail_price=init_sl,
            signal_reason=reason_txt,
            status=PositionStatus.OPEN,
            lifecycle_stage=LifecycleStage.OPEN,
            signal_id=signal.signal_id,
            signal_type=signal.signal_type.value,
            preset_id=signal.preset_id,
            market_category=meta.category.value,
            execution_mode=exec_mode_for_pos,
            is_live_execution=is_live,
            correlation_id=signal.correlation_id,
            initial_risk_distance=risk,
            current_price=fill_price,
            deriv_contract_id=primary_contract_id,
            remaining_size_pct=100.0,
            banked_r=0.0,
            entry_mode=entry_mode_label,
            signal_reference_price=signal.entry_reference,
            entry_improvement_atr=imp_atr,
            config_version=config_version,
            stack_index=stack_leg,
            trading_mode=trading_mode_str,
            leg_mode=leg_mode_str,
        )

        event = TradeEvent(
            event_id=uuid.uuid4().hex,
            position_id=pos.position_id,
            symbol=pos.symbol,
            event_type="OPENED",
            price=pos.entry_price,
            r_multiple=0.0,
            stop_price=pos.initial_stop_price,
            signal_id=pos.signal_id,
            note=(
                f"{pos.signal_type} {pos.direction.value} {trading_mode_str} {leg_mode_str} x{chosen_mult} ({','.join(c.contract_id for c in opened_contracts)})"
                if pos.is_live_execution
                else (
                    f"[STACK #{stack_leg}] {pos.signal_type} {pos.direction.value} risk-free add-on (PAPER)"
                    if stack_leg > 1
                    else f"{pos.signal_type} {pos.direction.value} reference position opened (PAPER)"
                )
            ),
            correlation_id=pos.correlation_id,
            metadata={
                "target_price": pos.ref_target_price,
                "preset_id": pos.preset_id,
                "stack_leg": stack_leg,
                "max_stack": preset.max_stack,
                "stack_trail_mode": preset.stack_trail_mode,
                "active_legs": stack_leg,
                "active_net_risk_r": 1.0,
                "be_trigger_r": float(mgmt["breakeven_r"]),
                "be_offset_r": float(mgmt["breakeven_offset_r"]),
                "partial_r": float(mgmt["partial_r"]),
                "partial_pct": float(mgmt["partial_pct"]),
                "trailing_mode": mgmt["trailing_mode"].value,
                "leg_mode": leg_mode_str,
                "trading_mode": trading_mode_str,
            },
        )

        # Persist-before-notify invariant (parent position + all multiplier contracts)
        self.repo.persist_position_and_event(pos, event)
        for mc in opened_contracts:
            self.repo.upsert_multiplier_contract(mc)
            self.live_contracts[mc.contract_id] = mc
            self.position_contracts.setdefault(pos.position_id, []).append(mc.contract_id)

        self.active_stacks.setdefault(pos.symbol, []).append(pos)
        self._sync_primary(pos.symbol)
        self._last_mtm_persist[pos.position_id] = time.time()
        self._highs_since_entry[pos.position_id] = fill_price
        self._lows_since_entry[pos.position_id] = fill_price
        self._bars_open[pos.position_id] = 0
        logger.info(
            "[POSITION OPEN] %s %s (%s leg#%d %s) @ %.5f | InitSL=%.5f | TP=%.5f | x%d | Mode=%s | Tier=%s | Stake=$%.2f | CapSL=%s | Cfg=%s",
            pos.direction.value, pos.symbol, pos.signal_type, stack_leg, leg_mode_str, pos.entry_price,
            pos.initial_stop_price, pos.ref_target_price, pos.multiplier, pos.execution_mode.value,
            self._tier_label(preset), pos.stake_usd,
            "Y" if getattr(preset, "stake_capped_sl", False) else "N",
            pos.config_version,
        )
        await self._emit(pos, event)
        return pos

    async def _sync_live_stop_update(self, pos: Position, new_sl: float, *, stage: str) -> None:
        """Propagate a protective SL change to every open MultiplierContract (native SL + Virtual-SL)."""
        if not pos.is_live_execution:
            return
        open_mcs = self._open_contracts_for_position(pos.position_id)
        if not open_mcs:
            return
        # Atomically update ALL open contracts' local/virtual protection FIRST before awaiting broker RPCs
        for mc in open_mcs:
            mc.current_stop_price = new_sl
            mc.virtual_sl_price = new_sl
            mc.break_even_active = pos.break_even_active
            mc.step1_active = pos.position_id in self._step1_active
            mc.trailing_stage = stage
            mc.updated_at = time.time()
            self.repo.upsert_multiplier_contract(mc)

        if self.live_executor is None or not self.live_executor.connected:
            return

        for mc in open_mcs:
            loss_dist = (
                (mc.entry_spot - new_sl)
                if mc.direction == Direction.BUY
                else (new_sl - mc.entry_spot)
            )
            if loss_dist > 0.0:
                # Loss-side stop update (e.g. 2-step -0.50R): push tightened USD SL to Deriv natively
                desired_sl_usd, _ = compute_multiplier_limit_orders(
                    stake_usd=mc.stake_usd,
                    multiplier=mc.multiplier,
                    entry_price=mc.entry_spot,
                    sl_distance=loss_dist,
                    tp_distance=None,
                    commission_usd=mc.commission_usd,
                    min_sl_usd=mc.min_sl_usd,
                    max_sl_usd=mc.max_sl_usd,
                )
                if desired_sl_usd is not None and (
                    mc.native_sl_usd is None or desired_sl_usd < mc.native_sl_usd - 0.01
                ):
                    ok, err = await self.live_executor.update_contract_limit_order(
                        mc.contract_id,
                        stop_loss=desired_sl_usd,
                        take_profit=mc.native_tp_usd,
                    )
                    if ok:
                        mc.native_sl_usd = desired_sl_usd
                        mc.updated_at = time.time()
                        self.repo.upsert_multiplier_contract(mc)
                    else:
                        logger.debug(
                            "[%s] Native SL update skipped (cid=%s): %s; Virtual-SL active @ %.5f",
                            mc.symbol, mc.contract_id, err, new_sl,
                        )
            else:
                # BE or positive profit lock: Virtual-SL enforces exact exit at market.
                # Always tighten native broker SL to broker's minimum loss floor as disconnect/restart safety net.
                floor_sl = (
                    mc.min_sl_usd
                    if (mc.min_sl_usd is not None and mc.min_sl_usd > 0.0)
                    else 0.10
                )
                if mc.native_sl_usd is None or floor_sl < mc.native_sl_usd - 0.01:
                    ok, err = await self.live_executor.update_contract_limit_order(
                        mc.contract_id,
                        stop_loss=floor_sl,
                        take_profit=mc.native_tp_usd,
                    )
                    if ok:
                        mc.native_sl_usd = floor_sl
                        mc.updated_at = time.time()
                        self.repo.upsert_multiplier_contract(mc)
                    else:
                        parsed_min = _parse_min_sl_from_error(err)
                        if parsed_min is not None and parsed_min > floor_sl:
                            mc.min_sl_usd = parsed_min
                            if mc.native_sl_usd is None or parsed_min < mc.native_sl_usd - 0.01:
                                ok2, _ = await self.live_executor.update_contract_limit_order(
                                    mc.contract_id,
                                    stop_loss=parsed_min,
                                    take_profit=mc.native_tp_usd,
                                )
                                if ok2:
                                    mc.native_sl_usd = parsed_min
                            mc.updated_at = time.time()
                            self.repo.upsert_multiplier_contract(mc)

    async def on_contract_update(self, poc: dict[str, Any]) -> None:
        """Process real-time `proposal_open_contract` frame for live Multiplier management."""
        cid = str(poc.get("contract_id") or "")
        if not cid:
            return
        mc = self.live_contracts.get(cid)
        if mc is None or mc.status == "CLOSED":
            return

        async with self._get_lock(mc.symbol):
            mc = self.live_contracts.get(cid)
            if mc is None or mc.status == "CLOSED":
                return
            pos = next(
                (p for p in self.active_stacks.get(mc.symbol, []) if p.position_id == mc.position_id),
                None,
            )

            spot_raw = poc.get("current_spot") or poc.get("exit_tick") or poc.get("sell_spot")
            cur_spot = float(spot_raw) if spot_raw is not None else (mc.current_spot or mc.entry_spot)
            profit_raw = poc.get("profit")
            profit_usd = float(profit_raw) if profit_raw is not None else mc.live_pnl_usd
            diff = (cur_spot - mc.entry_spot) if mc.direction == Direction.BUY else (mc.entry_spot - cur_spot)
            live_r = (diff / mc.initial_risk_distance) if mc.initial_risk_distance > 1e-12 else 0.0

            mc.current_spot = cur_spot
            mc.live_pnl_usd = profit_usd
            mc.live_r_multiple = live_r
            mc.updated_at = time.time()

            is_sold = (
                poc.get("is_sold") == 1
                or str(poc.get("status", "")).lower() in ("won", "lost", "sold")
            )
            if is_sold:
                exit_spot_raw = poc.get("exit_tick") or poc.get("sell_spot") or cur_spot
                mc.status = "CLOSED"
                mc.realized_pnl_usd = profit_usd
                mc.exit_spot = float(exit_spot_raw)
                mc.closed_at = time.time()
                if not mc.close_reason:
                    mc.close_reason = str(poc.get("status") or "sold").upper()
                self.repo.upsert_multiplier_contract(mc)

                if pos is None or pos.status != PositionStatus.OPEN:
                    return

                remaining_open = self._open_contracts_for_position(pos.position_id)
                if mc.leg_type == ContractLegType.PARTIAL_LEG and remaining_open:
                    # Ticket A closed while Ticket B (RUNNER_LEG) is still alive!
                    if profit_usd >= 0.0 and pos.partial_stage < 1:
                        pos.partial_stage = 1
                        frac = (mc.stake_usd / pos.stake_usd * 100.0) if pos.stake_usd > 0 else 50.0
                        pos.partial_exit_price = mc.exit_spot
                        pos.partial_exit_r = live_r
                        pos.banked_r += (frac / 100.0) * live_r
                        pos.remaining_size_pct = max(5.0, 100.0 - frac)
                        pos.lifecycle_stage = LifecycleStage.PARTIAL
                        preset = self._resolve_preset(pos.symbol, pos.preset_id)
                        mgmt = preset.mgmt_for_signal(pos.signal_type)
                        evt = TradeEvent(
                            event_id=uuid.uuid4().hex,
                            position_id=pos.position_id,
                            symbol=pos.symbol,
                            event_type="PARTIAL",
                            price=mc.exit_spot,
                            r_multiple=live_r,
                            stop_price=pos.current_stop_price,
                            signal_id=pos.signal_id,
                            note=f"Ticket A ({mc.contract_id}) closed {frac:.0f}% (${profit_usd:+.2f}); Runner active.",
                            correlation_id=pos.correlation_id,
                            metadata={
                                "partial_pct": frac,
                                "banked_r": pos.banked_r,
                                "trailing_mode": mgmt["trailing_mode"].value,
                            },
                        )
                        self.repo.persist_position_and_event(pos, evt)
                        logger.info(
                            "[POSITION PARTIAL] %s %s | Tier=%s | R=%+.2fR | NewSL=%.5f | Banked=%+.2fR | Rem=%.0f%% | Mode=%s",
                            pos.direction.value, pos.symbol, self._tier_label(preset), live_r,
                            pos.current_stop_price, pos.banked_r, pos.remaining_size_pct,
                            pos.execution_mode.value,
                        )
                        await self._emit(pos, evt)
                        # Shift Runner leg to BE immediately if not already locked
                        if not pos.break_even_active:
                            pos.break_even_active = True
                            be_off = pos.initial_risk_distance * float(mgmt["breakeven_offset_r"])
                            new_be = (
                                (pos.entry_price + be_off)
                                if pos.direction == Direction.BUY
                                else (pos.entry_price - be_off)
                            )
                            pos.current_stop_price = (
                                max(pos.current_stop_price, new_be)
                                if pos.direction == Direction.BUY
                                else min(pos.current_stop_price, new_be)
                            )
                            await self._sync_live_stop_update(pos, pos.current_stop_price, stage="BREAKEVEN")
                    return

                if not remaining_open:
                    # All contracts for this parent Position are settled!
                    all_mcs = self._all_contracts_for_position(pos.position_id)
                    total_usd = round(
                        sum(float(c.realized_pnl_usd or 0.0) for c in all_mcs), 2
                    )
                    if total_usd > 0 and mc.target_price is not None and (
                        (mc.direction == Direction.BUY and mc.exit_spot >= mc.target_price - mc.initial_risk_distance * 0.05)
                        or (mc.direction == Direction.SELL and mc.exit_spot <= mc.target_price + mc.initial_risk_distance * 0.05)
                    ):
                        reason = ExitReason.TAKE_PROFIT
                    elif pos.runner_active or pos.partial_stage >= 1:
                        reason = ExitReason.PROTECTED_STOP
                    elif pos.break_even_active:
                        reason = ExitReason.BREAKEVEN_STOP
                    else:
                        reason = ExitReason.STOP_LOSS
                    await self._close_leg_locked(
                        pos,
                        exit_price=mc.exit_spot,
                        exit_reason=reason,
                        note=f"Live contract settled ({mc.contract_id}, ${total_usd:+.2f}, {mc.close_reason})",
                        skip_broker_sell=True,
                        realized_usd_override=total_usd,
                    )
                return

            # Still OPEN: enforce Virtual-SL / BE / Trail watcher first
            self.repo.upsert_multiplier_contract(mc)
            if mc.status == "OPEN" and mc.virtual_sl_price is not None:
                vsl_hit = (
                    cur_spot <= mc.virtual_sl_price
                    if mc.direction == Direction.BUY
                    else cur_spot >= mc.virtual_sl_price
                )
                if vsl_hit and (mc.break_even_active or mc.step1_active or pos is None):
                    mc.status = "CLOSING"
                    mc.close_reason = f"Virtual {mc.trailing_stage} stop hit at {cur_spot:.5f}"
                    mc.updated_at = time.time()
                    self.repo.upsert_multiplier_contract(mc)
                    if self.live_executor is not None and self.live_executor.connected:
                        rcpt = await self.live_executor.sell_contract(mc.contract_id, price=0.0)
                        if rcpt is not None:
                            mc.status = "CLOSED"
                            mc.realized_pnl_usd = rcpt.profit_usd
                            mc.exit_spot = rcpt.exit_spot or cur_spot
                            mc.closed_at = time.time()
                            self.repo.upsert_multiplier_contract(mc)
                            if pos is not None and not self._open_contracts_for_position(pos.position_id):
                                all_mcs = self._all_contracts_for_position(pos.position_id)
                                tot_usd = round(sum(float(c.realized_pnl_usd or 0.0) for c in all_mcs), 2)
                                rsn = (
                                    ExitReason.PROTECTED_STOP
                                    if (pos.runner_active or pos.partial_stage >= 1)
                                    else (ExitReason.BREAKEVEN_STOP if pos.break_even_active else ExitReason.STOP_LOSS)
                                )
                                await self._close_leg_locked(
                                    pos,
                                    exit_price=mc.exit_spot,
                                    exit_reason=rsn,
                                    note=f"Virtual {mc.trailing_stage} stop executed (${tot_usd:+.2f})",
                                    skip_broker_sell=True,
                                    realized_usd_override=tot_usd,
                                )
                    return

            # Backup virtual TP for PARTIAL_LEG (Ticket A)
            if (
                mc.status == "OPEN"
                and mc.leg_type == ContractLegType.PARTIAL_LEG
                and mc.virtual_tp_price is not None
            ):
                vtp_hit = (
                    cur_spot >= mc.virtual_tp_price
                    if mc.direction == Direction.BUY
                    else cur_spot <= mc.virtual_tp_price
                )
                if vtp_hit and self.live_executor is not None and self.live_executor.connected:
                    mc.status = "CLOSING"
                    mc.close_reason = f"Virtual TP1 hit at {cur_spot:.5f}"
                    mc.updated_at = time.time()
                    self.repo.upsert_multiplier_contract(mc)
                    await self.live_executor.sell_contract(mc.contract_id, price=0.0)
                    return

            # Drive strategy milestone transitions (2-step / BE / Partial / Runner / Trail) from live POC spot
            if pos is not None and pos.status == PositionStatus.OPEN:
                await self._process_single_leg(pos, cur_spot, None)

    async def _process_single_leg(
        self, pos: Position, live_price: float, active_trail: float | None
    ) -> list[TradeEvent]:
        symbol = pos.symbol
        pid = pos.position_id
        pos.update_mark_to_market(live_price, active_trail)
        self._highs_since_entry[pid] = max(self._highs_since_entry.get(pid, pos.entry_price), live_price)
        self._lows_since_entry[pid] = min(self._lows_since_entry.get(pid, pos.entry_price), live_price)

        preset = self._resolve_preset(symbol, pos.preset_id)
        mgmt = preset.mgmt_for_signal(pos.signal_type)
        events_emitted: list[TradeEvent] = []
        now = time.time()

        # 1. Stop check FIRST
        stop_hit = (
            live_price <= pos.current_stop_price
            if pos.direction == Direction.BUY
            else live_price >= pos.current_stop_price
        )
        if stop_hit:
            if pos.runner_active or pos.partial_stage >= 1:
                reason = ExitReason.PROTECTED_STOP
                note = f"Protected stop reached at {live_price:.5f} ({pos.effective_total_r():+.2f}R net)"
            elif pos.break_even_active:
                reason = ExitReason.BREAKEVEN_STOP
                note = f"Breakeven stop reached at {live_price:.5f} ({pos.effective_total_r():+.2f}R net)"
            else:
                reason = ExitReason.STOP_LOSS
                note = f"Stop-loss reached at {live_price:.5f} ({pos.effective_total_r():+.2f}R net)"
            closed_evt = await self._close_leg_locked(pos, exit_price=live_price, exit_reason=reason, note=note)
            if closed_evt:
                events_emitted.append(closed_evt)
            return events_emitted

        # 2. Hard take-profit check (opt-in on baseline_v1 so runners extend; enforced on validated FIXED_RR/HYBRID_CAP overrides)
        hard_tp = (
            self.exec_cfg.hard_take_profit_enabled
            or (
                pos.config_version != "baseline_v1"
                and mgmt["exit_mode"] in (ExitMode.FIXED_RR, ExitMode.HYBRID_CAP)
            )
            or bool(getattr(preset, "hard_tp_enforced", False))
        )
        if hard_tp:
            tp_hit = (
                live_price >= pos.ref_target_price
                if pos.direction == Direction.BUY
                else live_price <= pos.ref_target_price
            )
            if tp_hit:
                closed_evt = await self._close_leg_locked(
                    pos,
                    exit_price=live_price,
                    exit_reason=ExitReason.TAKE_PROFIT,
                    note=f"Target {float(mgmt['rr_target']):.1f}R reached at {live_price:.5f} ({pos.effective_total_r():+.2f}R net)",
                )
                if closed_evt:
                    events_emitted.append(closed_evt)
                return events_emitted

        # 3. Step 1 risk-cut defense (before full BE)
        s1_trig = float(mgmt["step1_trigger_r"])
        if s1_trig > 0.0 and pid not in self._step1_active and not pos.break_even_active and pos.r_multiple >= s1_trig:
            self._step1_active.add(pid)
            old_sl = pos.current_stop_price
            s1_off = pos.initial_risk_distance * float(mgmt["step1_stop_r"])
            cand_s1 = (pos.entry_price + s1_off) if pos.direction == Direction.BUY else (pos.entry_price - s1_off)
            improved = cand_s1 > old_sl if pos.direction == Direction.BUY else cand_s1 < old_sl
            if improved:
                pos.current_stop_price = cand_s1
                evt = TradeEvent(
                    event_id=uuid.uuid4().hex, position_id=pid, symbol=symbol,
                    event_type="STOP_UPDATED", price=live_price, r_multiple=pos.r_multiple,
                    stop_price=cand_s1, signal_id=pos.signal_id,
                    note=f"2-step defense: risk cut to {float(mgmt['step1_stop_r']):+.2f}R.",
                    correlation_id=pos.correlation_id,
                    metadata={
                        "old_stop": old_sl,
                        "trailing_mode": "2-Step Defense",
                        "is_step1_cut": True,
                        "step1_stop_r": float(mgmt["step1_stop_r"]),
                    },
                )
                self.repo.persist_position_and_event(pos, evt)
                self._last_mtm_persist[pid] = now
                logger.info(
                    "[POSITION STEP1] %s %s | Tier=%s | R=%+.2fR | NewSL=%.5f | Banked=%+.2fR | Mode=%s",
                    pos.direction.value, symbol, self._tier_label(preset), pos.r_multiple,
                    cand_s1, pos.banked_r, pos.execution_mode.value,
                )
                await self._sync_live_stop_update(pos, cand_s1, stage="STEP1")
                events_emitted.append(evt)
                await self._emit(pos, evt)

        # 4. Breakeven promotion (NEVER alters initial_stop_price!)
        be_r = float(mgmt["breakeven_r"])
        if be_r > 0.0 and not pos.break_even_active and pos.r_multiple >= be_r:
            pos.break_even_active = True
            be_off = pos.initial_risk_distance * float(mgmt["breakeven_offset_r"])
            new_be = (pos.entry_price + be_off) if pos.direction == Direction.BUY else (pos.entry_price - be_off)
            pos.current_stop_price = max(pos.current_stop_price, new_be) if pos.direction == Direction.BUY else min(pos.current_stop_price, new_be)
            pos.lifecycle_stage = LifecycleStage.BREAKEVEN
            evt = TradeEvent(
                event_id=uuid.uuid4().hex, position_id=pid, symbol=symbol,
                event_type="BREAKEVEN", price=live_price, r_multiple=pos.r_multiple,
                stop_price=pos.current_stop_price, signal_id=pos.signal_id,
                note="Stop moved to breakeven. Initial risk distance preserved.",
                correlation_id=pos.correlation_id,
                metadata={
                    "old_stop": pos.initial_stop_price,
                    "be_trigger_r": be_r,
                    "be_offset_r": float(mgmt["breakeven_offset_r"]),
                    "max_stack": preset.max_stack,
                    "stack_trail_mode": preset.stack_trail_mode,
                    "stacking_unlocked": preset.max_stack > 1,
                },
            )
            self.repo.persist_position_and_event(pos, evt)
            self._last_mtm_persist[pid] = now
            logger.info(
                "[POSITION BE] %s %s | Tier=%s | R=%+.2fR | NewSL=%.5f | Banked=%+.2fR | Mode=%s",
                pos.direction.value, symbol, self._tier_label(preset), pos.r_multiple,
                pos.current_stop_price, pos.banked_r, pos.execution_mode.value,
            )
            await self._sync_live_stop_update(pos, pos.current_stop_price, stage="BREAKEVEN")
            events_emitted.append(evt)
            await self._emit(pos, evt)

        # 5. Partial profit banking
        p_r = float(mgmt["partial_r"])
        p_pct = float(mgmt["partial_pct"])
        if p_r > 0.0 and p_pct > 0.0 and pos.partial_stage < 1 and pos.r_multiple >= p_r:
            if pos.is_live_execution and pos.leg_mode == "SINGLE":
                # Min-stake fallback to SINGLE contract: cannot partially close; ride full trail!
                pass
            else:
                if pos.is_live_execution and pos.leg_mode == "SPLIT_TICKET":
                    p_leg = next(
                        (
                            c
                            for c in self._open_contracts_for_position(pid)
                            if c.leg_type == ContractLegType.PARTIAL_LEG and c.status == "OPEN"
                        ),
                        None,
                    )
                    if p_leg is not None and self.live_executor is not None and self.live_executor.connected:
                        p_leg.status = "CLOSING"
                        p_leg.close_reason = f"Partial milestone +{p_r:.2f}R reached"
                        p_leg.updated_at = now
                        self.repo.upsert_multiplier_contract(p_leg)
                        await self.live_executor.sell_contract(p_leg.contract_id, price=0.0)
                pos.partial_stage = 1
                frac = min(95.0, max(5.0, p_pct))
                pos.partial_exit_price = live_price
                pos.partial_exit_r = pos.r_multiple
                pos.banked_r += (frac / 100.0) * pos.r_multiple
                pos.remaining_size_pct = max(5.0, 100.0 - frac)
                pos.lifecycle_stage = LifecycleStage.PARTIAL
                evt = TradeEvent(
                    event_id=uuid.uuid4().hex, position_id=pid, symbol=symbol,
                    event_type="PARTIAL", price=live_price, r_multiple=pos.r_multiple,
                    stop_price=pos.current_stop_price, signal_id=pos.signal_id,
                    note=f"Scaled out {frac:.0f}% (+{pos.banked_r:.2f}R banked); {pos.remaining_size_pct:.0f}% remains active.",
                    correlation_id=pos.correlation_id,
                    metadata={
                        "partial_pct": frac,
                        "banked_r": pos.banked_r,
                        "trailing_mode": mgmt["trailing_mode"].value,
                    },
                )
                self.repo.persist_position_and_event(pos, evt)
                self._last_mtm_persist[pid] = now
                logger.info(
                    "[POSITION PARTIAL] %s %s | Tier=%s | R=%+.2fR | NewSL=%.5f | Banked=%+.2fR | Rem=%.0f%% | Mode=%s",
                    pos.direction.value, symbol, self._tier_label(preset), pos.r_multiple,
                    pos.current_stop_price, pos.banked_r, pos.remaining_size_pct,
                    pos.execution_mode.value,
                )
                events_emitted.append(evt)
                await self._emit(pos, evt)

        # 6. Runner floor lock
        run_r = float(mgmt["runner_r"])
        if run_r > 0.0 and not pos.runner_active and pos.r_multiple >= run_r:
            pos.runner_active = True
            pos.lifecycle_stage = LifecycleStage.RUNNER
            lock_offset = pos.initial_risk_distance * float(mgmt["runner_lock_r"])
            if pos.direction == Direction.BUY:
                pos.current_stop_price = max(pos.current_stop_price, pos.entry_price + lock_offset)
            else:
                pos.current_stop_price = min(pos.current_stop_price, pos.entry_price - lock_offset)
            evt = TradeEvent(
                event_id=uuid.uuid4().hex, position_id=pid, symbol=symbol,
                event_type="RUNNER", price=live_price, r_multiple=pos.r_multiple,
                stop_price=pos.current_stop_price, signal_id=pos.signal_id,
                note=f"Runner active; protective stop locked at +{float(mgmt['runner_lock_r']):.2f}R.",
                correlation_id=pos.correlation_id,
            )
            self.repo.persist_position_and_event(pos, evt)
            self._last_mtm_persist[pid] = now
            logger.info(
                "[POSITION RUNNER] %s %s | Tier=%s | R=%+.2fR | NewSL=%.5f | Banked=%+.2fR | Mode=%s",
                pos.direction.value, symbol, self._tier_label(preset), pos.r_multiple,
                pos.current_stop_price, pos.banked_r, pos.execution_mode.value,
            )
            await self._sync_live_stop_update(pos, pos.current_stop_price, stage="RUNNER")
            events_emitted.append(evt)
            await self._emit(pos, evt)

        # 7. Dynamic trailing stop (incl. STEP_TRAIL + frozen-runner safeguard)
        tmode: TrailingMode = mgmt["trailing_mode"]
        engage_frozen_runner_trail = (
            pos.runner_active
            and tmode == TrailingMode.STATIC_MILESTONE
            and pos.r_multiple >= max(float(mgmt["rr_target"]) + 1.0, 3.0)
        )
        if (tmode != TrailingMode.STATIC_MILESTONE and pos.r_multiple >= float(mgmt["trail_activation_r"])) or engage_frozen_runner_trail:
            cand_sl: float | None = None
            cur_atr = self._latest_atr.get(symbol) or pos.atr_at_entry
            if tmode == TrailingMode.STEP_TRAIL or engage_frozen_runner_trail:
                step_r = max(0.1, float(mgmt.get("trail_step_r", 0.5)))
                lock_r = math.floor(pos.r_multiple / step_r) * step_r - 1.0
                cand_sl = (pos.entry_price + pos.initial_risk_distance * lock_r) if pos.direction == Direction.BUY else (pos.entry_price - pos.initial_risk_distance * lock_r)
            elif tmode == TrailingMode.ATR_CHANDELIER:
                cand_sl = (
                    self._highs_since_entry[pid] - float(mgmt["trail_atr_mult"]) * cur_atr
                    if pos.direction == Direction.BUY
                    else self._lows_since_entry[pid] + float(mgmt["trail_atr_mult"]) * cur_atr
                )
            elif tmode == TrailingMode.AMTS_TRAIL and active_trail is not None:
                cand_sl = active_trail
            elif tmode == TrailingMode.BASELINE_TRAIL and symbol in self._latest_baseline:
                base_val = self._latest_baseline[symbol]
                cand_sl = (base_val - 0.5 * cur_atr) if pos.direction == Direction.BUY else (base_val + 0.5 * cur_atr)
            elif tmode == TrailingMode.SWING_TRAIL and symbol in self._recent_bars:
                bars = list(self._recent_bars[symbol])[-max(2, int(mgmt["trail_swing_bars"])) :]
                if bars:
                    cand_sl = min(b.low for b in bars) if pos.direction == Direction.BUY else max(b.high for b in bars)

            if cand_sl is not None and pos.initial_risk_distance > 1e-12:
                min_step = 0.15 * pos.initial_risk_distance
                old_sl = pos.current_stop_price
                improved = (
                    (cand_sl >= old_sl + min_step and cand_sl < live_price)
                    if pos.direction == Direction.BUY
                    else (cand_sl <= old_sl - min_step and cand_sl > live_price)
                )
                if improved:
                    pos.current_stop_price = cand_sl
                    evt = TradeEvent(
                        event_id=uuid.uuid4().hex, position_id=pid, symbol=symbol,
                        event_type="STOP_UPDATED", price=live_price, r_multiple=pos.r_multiple,
                        stop_price=cand_sl, signal_id=pos.signal_id,
                        note=f"Trailing stop adjusted ({tmode.value}).",
                        correlation_id=pos.correlation_id,
                        metadata={"old_stop": old_sl, "trailing_mode": tmode.value},
                    )
                    self.repo.persist_position_and_event(pos, evt)
                    self._last_mtm_persist[pid] = now
                    await self._sync_live_stop_update(pos, cand_sl, stage=tmode.value)
                    events_emitted.append(evt)
                    await self._emit(pos, evt)

        if not events_emitted and (now - self._last_mtm_persist.get(pid, 0.0)) >= self.exec_cfg.mtm_persist_interval_sec:
            self.repo.persist_position_and_event(pos, None)
            self._last_mtm_persist[pid] = now
        return events_emitted

    async def process_tick(self, symbol: str, live_price: float, active_trail: float | None = None) -> list[TradeEvent]:
        """Evaluate pending entries, every open leg in the stack, and unified stack trailing."""
        async with self._get_lock(symbol):
            self._last_tick_processed[symbol] = time.time()
            pend = self.pending_entries.get(symbol)
            if pend is not None and self._can_stack_same_dir(symbol, pend.signal.direction, pend.signal.signal_type.value, pend.preset.max_stack):
                d = pend.signal.direction
                inv_hit = (live_price <= pend.invalidation_price) if d == Direction.BUY else (live_price >= pend.invalidation_price)
                lim_hit = (live_price <= pend.limit_price) if d == Direction.BUY else (live_price >= pend.limit_price)
                if inv_hit:
                    self.pending_entries.pop(symbol, None)
                    await self._invalidate_pending(pend, "Price breached invalidation level before limit fill.")
                elif lim_hit:
                    self.pending_entries.pop(symbol, None)
                    stack_idx = len(self.active_stacks.get(symbol, [])) + 1
                    await self._open_locked(
                        pend.signal, pend.meta,
                        fill_price=pend.limit_price,
                        entry_mode_label=pend.preset.entry_mode.value,
                        config_version=pend.preset.config_version,
                        stack_leg=stack_idx,
                    )

            stack = list(self.active_stacks.get(symbol, []))
            if not stack:
                return []

            all_events: list[TradeEvent] = []
            for pos in stack:
                if pos.status == PositionStatus.OPEN:
                    all_events.extend(await self._process_single_leg(pos, live_price, active_trail))

            # Unified stack trailing across risk-free legs
            survivors = list(self.active_stacks.get(symbol, []))
            if len(survivors) >= 2:
                preset = self._resolve_preset(symbol, survivors[0].preset_id)
                if preset.stack_trail_mode == "UNIFIED":
                    rf_legs = [p for p in survivors if p.break_even_active]
                    if len(rf_legs) >= 2:
                        sd = rf_legs[0].direction
                        u_sl = (
                            max(p.current_stop_price for p in rf_legs)
                            if sd == Direction.BUY
                            else min(p.current_stop_price for p in rf_legs)
                        )
                        for p in rf_legs:
                            if (sd == Direction.BUY and u_sl > p.current_stop_price and u_sl < live_price) or (
                                sd == Direction.SELL and u_sl < p.current_stop_price and u_sl > live_price
                            ):
                                p.current_stop_price = u_sl
                                self.repo.persist_position_and_event(p, None)
                                await self._sync_live_stop_update(p, u_sl, stage="UNIFIED_TRAIL")
            self._sync_primary(symbol)
            return all_events

    async def close_position_by_id(
        self, position_id: str, reason: str = "Manual close via API"
    ) -> Position | None:
        target: Position | None = None
        for stack in self.active_stacks.values():
            for p in stack:
                if p.position_id == position_id:
                    target = p
                    break
            if target:
                break
        if target is None:
            return None
        async with self._get_lock(target.symbol):
            await self._close_leg_locked(
                target,
                exit_price=target.current_price or target.entry_price,
                exit_reason=ExitReason.MANUAL_CLOSE,
                note=reason,
            )
            return target

    async def _close_leg_locked(
        self,
        pos: Position,
        *,
        exit_price: float,
        exit_reason: ExitReason,
        note: str,
        skip_broker_sell: bool = False,
        realized_usd_override: float | None = None,
    ) -> TradeEvent | None:
        symbol = pos.symbol
        pid = pos.position_id
        stack = self.active_stacks.get(symbol, [])
        if pos in stack:
            stack.remove(pos)
        if not stack:
            self.active_stacks.pop(symbol, None)
            self._pending_ticks.pop(symbol, None)
        self._sync_primary(symbol)
        self._last_mtm_persist.pop(pid, None)
        self._highs_since_entry.pop(pid, None)
        self._lows_since_entry.pop(pid, None)
        self._bars_open.pop(pid, None)
        self._step1_active.discard(pid)

        broker_usd_total = realized_usd_override
        if pos.is_live_execution and not skip_broker_sell and self.live_executor:
            open_mcs = self._open_contracts_for_position(pid, include_closing=False)
            if open_mcs:
                sold_total = 0.0
                any_sold = False
                for mc in open_mcs:
                    mc.status = "CLOSING"
                    mc.close_reason = exit_reason.value
                    mc.updated_at = time.time()
                    self.repo.upsert_multiplier_contract(mc)
                    try:
                        if isinstance(self.live_executor, DerivMultiplierExecutor) and (
                            "sell_contract" in getattr(self.live_executor, "__dict__", {})
                            or "close_contract" not in getattr(self.live_executor, "__dict__", {})
                        ):
                            rcpt = await self.live_executor.sell_contract(mc.contract_id, price=0.0)
                            if rcpt is not None:
                                mc.status = "CLOSED"
                                mc.realized_pnl_usd = rcpt.profit_usd
                                mc.exit_spot = rcpt.exit_spot or exit_price
                                mc.closed_at = time.time()
                                mc.close_reason = exit_reason.value
                                self.repo.upsert_multiplier_contract(mc)
                                sold_total += rcpt.profit_usd
                                any_sold = True
                        else:
                            ok = await self.live_executor.close_contract(mc.contract_id)
                            if ok:
                                mc.status = "CLOSED"
                                mc.exit_spot = exit_price
                                mc.closed_at = time.time()
                                mc.close_reason = exit_reason.value
                                self.repo.upsert_multiplier_contract(mc)
                                any_sold = True
                    except Exception as exc:
                        logger.error("[%s] Failed closing live Deriv contract %s: %s", symbol, mc.contract_id, exc)
                if any_sold and broker_usd_total is None and any(
                    c.realized_pnl_usd is not None for c in self._all_contracts_for_position(pid)
                ):
                    broker_usd_total = round(
                        sum(float(c.realized_pnl_usd or 0.0) for c in self._all_contracts_for_position(pid)),
                        2,
                    )
            elif pos.deriv_contract_id and not self._all_contracts_for_position(pid):
                try:
                    await self.live_executor.close_contract(pos.deriv_contract_id)
                except Exception as exc:
                    logger.error("[%s] Failed closing live Deriv contract %s: %s", symbol, pos.deriv_contract_id, exc)

        pos.update_mark_to_market(exit_price)
        final_leg_r = pos.r_multiple
        total_weighted_r = pos.banked_r + (pos.remaining_size_pct / 100.0) * final_leg_r
        pos.r_multiple = total_weighted_r
        pos.status = PositionStatus.CLOSED
        pos.lifecycle_stage = LifecycleStage.CLOSED
        pos.exit_price = exit_price
        pos.exit_time = time.time()
        pos.realized_pnl_pts = pos.unrealized_pnl_pts
        pos.realized_pnl_pct = pos.unrealized_pnl_pct
        if broker_usd_total is not None:
            pos.realized_pnl_usd = broker_usd_total
        else:
            fallback_usd = (
                pos.unrealized_pnl_usd * (pos.remaining_size_pct / 100.0)
                + (
                    (pos.partial_exit_r or 0.0)
                    * ((100.0 - pos.remaining_size_pct) / 100.0)
                    * (pos.stake_usd * ((pos.initial_risk_distance / pos.entry_price) if pos.entry_price else 0.0) * pos.multiplier)
                    if pos.partial_stage >= 1
                    else 0.0
                )
            )
            if pos.is_live_execution and pos.stake_usd > 0.0:
                fallback_usd = max(-float(pos.stake_usd), fallback_usd)
            pos.realized_pnl_usd = fallback_usd
        pos.close_reason = note
        pos.exit_reason_code = exit_reason.value

        outcome = "WIN" if total_weighted_r > 0.01 else ("BREAKEVEN" if abs(total_weighted_r) <= 0.01 else "LOSS")
        evt = TradeEvent(
            event_id=uuid.uuid4().hex,
            position_id=pid,
            symbol=symbol,
            event_type="CLOSED",
            price=exit_price,
            r_multiple=total_weighted_r,
            stop_price=pos.current_stop_price,
            signal_id=pos.signal_id,
            exit_reason=exit_reason,
            note=note,
            correlation_id=pos.correlation_id,
            metadata={"outcome": outcome, "duration_sec": pos.duration_seconds(), "banked_r": pos.banked_r},
        )

        self.repo.persist_position_and_event(pos, evt)
        if self.on_position_closed_signal and pos.signal_id:
            await self.on_position_closed_signal(pos.signal_id)
        preset_close = self._resolve_preset(symbol, pos.preset_id)
        dur_min = int(round(pos.duration_seconds() / 60.0))
        if (
            exit_reason in (ExitReason.STOP_LOSS, ExitReason.BREAKEVEN_STOP, ExitReason.PROTECTED_STOP)
            and pos.initial_risk_distance > 1e-12
        ):
            slip_r = (
                (exit_price - pos.current_stop_price) / pos.initial_risk_distance
                if pos.direction == Direction.BUY
                else (pos.current_stop_price - exit_price) / pos.initial_risk_distance
            )
        else:
            slip_r = 0.0
        logger.info(
            "[POSITION CLOSED] %s %s | %s | R=%+.2fR (banked=%+.2fR) | Exit=%.5f | Reason=%s | Tier=%s | Setup=%s | Mode=%s | USD=%+.2f | MFE=%+.2fR | MAE=%+.2fR | Dur=%dm | Slip=%+.2fR",
            pos.direction.value, symbol, outcome, total_weighted_r, pos.banked_r,
            exit_price, exit_reason.value,
            self._tier_label(preset_close), pos.signal_type, pos.execution_mode.value,
            float(pos.realized_pnl_usd or 0.0), float(pos.mfe_r or 0.0), float(pos.mae_r or 0.0),
            dur_min, slip_r,
        )
        await self._emit(pos, evt)
        return evt

    def get_open_snapshot(self) -> list[Position]:
        all_pos = [p for stack in self.active_stacks.values() for p in stack]
        return sorted(all_pos, key=lambda p: p.entry_time, reverse=True)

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

from backend.config.presets import PresetRegistry
from backend.config.settings import ExecutionSettings
from backend.core.enums import (
    Direction,
    EntryMode,
    ExecutionMode,
    ExitMode,
    ExitReason,
    LifecycleStage,
    PositionStatus,
    TrailingMode,
)
from backend.core.models import (
    Candle,
    IndicatorSnapshot,
    InstrumentMeta,
    PendingEntry,
    Position,
    Signal,
    SystemEvent,
    TradeEvent,
)
from backend.execution.deriv_live import DerivLiveExecutionClient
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
        live_executor: DerivLiveExecutionClient | None = None,
        on_event: PositionEventCallback | None = None,
        on_position_closed_signal: Callable[[str | None], Awaitable[None]] | None = None,
        on_signal_invalidated: InvalidatedCallback | None = None,
        on_execution_failed: ExecFailedCallback | None = None,
    ) -> None:
        self.repo = repo
        self.presets = presets
        self.exec_cfg = exec_cfg
        self.multiplier = multiplier
        self.live_executor = live_executor
        self.on_event = on_event
        self.on_position_closed_signal = on_position_closed_signal
        self.on_signal_invalidated = on_signal_invalidated
        self.on_execution_failed = on_execution_failed

        self.active_positions: dict[str, Position] = {}
        self.active_stacks: dict[str, list[Position]] = {}
        self.pending_entries: dict[str, PendingEntry] = {}
        self._symbol_locks: dict[str, asyncio.Lock] = {}
        self._pending_ticks: dict[str, tuple[float, float]] = {}
        self._last_mtm_persist: dict[str, float] = {}
        self._highs_since_entry: dict[str, float] = {}  # keyed by position_id
        self._lows_since_entry: dict[str, float] = {}   # keyed by position_id
        self._bars_open: dict[str, int] = {}            # keyed by position_id
        self._step1_active: set[str] = set()            # position_ids that fired step1 risk cut
        self._recent_bars: dict[str, deque[Candle]] = {}
        self._latest_atr: dict[str, float] = {}
        self._latest_baseline: dict[str, float] = {}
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
        # HARD RISK-FREE INVARIANT: every existing open leg MUST already have breakeven locked!
        return all(p.break_even_active for p in stack)

    def restore_open_positions(self) -> int:
        """Reload all OPEN positions from SQLite with intact initial risk and milestones."""
        if not self.exec_cfg.restore_open_positions:
            return 0
        positions = self.repo.get_open_positions()
        for pos in positions:
            self.active_stacks.setdefault(pos.symbol, []).append(pos)
            self._sync_primary(pos.symbol)
            self._last_mtm_persist[pos.position_id] = time.time()
            self._highs_since_entry[pos.position_id] = max(pos.entry_price, pos.current_price)
            self._lows_since_entry[pos.position_id] = min(pos.entry_price, pos.current_price)
            self._bars_open[pos.position_id] = 0
        if positions:
            logger.info("Restored %d OPEN position(s) cleanly from SQLite.", len(positions))
        return len(positions)

    def push_tick(self, symbol: str, live_price: float, active_trail: float) -> None:
        """Non-blocking tick enqueue processed by the shared async monitor loop."""
        if symbol in self.active_stacks or symbol in self.pending_entries:
            self._pending_ticks[symbol] = (live_price, active_trail)

    async def run_monitor_loop(self) -> None:
        """Single lightweight shared async loop monitoring all active & pending positions."""
        while not self._stop_flag:
            if self._pending_ticks:
                batch = list(self._pending_ticks.items())
                self._pending_ticks.clear()
                for sym, (px, trail) in batch:
                    await self.process_tick(sym, px, trail)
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
            elif len(self.active_positions) >= self.exec_cfg.max_concurrent_positions:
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
        is_live = False
        contract_id: str | None = None
        if self.exec_cfg.mode == ExecutionMode.DERIV_MULTIPLIER_LIVE:
            if self.live_executor is None or not self.live_executor.is_authorized:
                msg = f"Live execution blocked for {signal.symbol}: not authorized"
                self.repo.record_system_event(
                    SystemEvent(
                        event_id=uuid.uuid4().hex, level="WARNING", component="execution",
                        message=msg, correlation_id=signal.correlation_id,
                    )
                )
                if self.on_execution_failed:
                    await self.on_execution_failed(signal, msg)
                return None
            try:
                contract_id = await self.live_executor.open_multiplier_contract(
                    symbol=signal.symbol,
                    direction=signal.direction.value,
                    stake=self.exec_cfg.position_stake_usd,
                    multiplier=self.multiplier,
                )
            except Exception as exc:
                err_txt = str(exc)[:200]
                self.repo.record_system_event(
                    SystemEvent(
                        event_id=uuid.uuid4().hex, level="ERROR", component="execution",
                        message=f"Live execution failed for {signal.symbol}",
                        correlation_id=signal.correlation_id, details={"error": err_txt},
                    )
                )
                if self.on_execution_failed:
                    await self.on_execution_failed(signal, err_txt)
                return None
            if not contract_id:
                msg = f"Live execution rejected or unconfirmed for {signal.symbol}"
                self.repo.record_system_event(
                    SystemEvent(
                        event_id=uuid.uuid4().hex, level="WARNING", component="execution",
                        message=msg, correlation_id=signal.correlation_id,
                    )
                )
                if self.on_execution_failed:
                    await self.on_execution_failed(signal, msg)
                return None
            is_live = True

        preset = self._resolve_preset(meta.symbol, meta.preset_id)
        mgmt = preset.mgmt_for_signal(signal.signal_type.value)
        risk = signal.initial_risk_distance
        rr_t = float(mgmt["rr_target"])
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
            position_id=uuid.uuid4().hex,
            symbol=signal.symbol,
            display_name=meta.display_name,
            direction=signal.direction,
            entry_price=fill_price,
            entry_time=time.time(),
            stake_usd=self.exec_cfg.position_stake_usd,
            multiplier=self.multiplier,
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
            execution_mode=(
                ExecutionMode.DERIV_MULTIPLIER_LIVE if is_live else ExecutionMode.SIGNAL_AND_PAPER
            ),
            is_live_execution=is_live,
            correlation_id=signal.correlation_id,
            initial_risk_distance=risk,
            current_price=fill_price,
            deriv_contract_id=contract_id,
            remaining_size_pct=100.0,
            banked_r=0.0,
            entry_mode=entry_mode_label,
            signal_reference_price=signal.entry_reference,
            entry_improvement_atr=imp_atr,
            config_version=config_version,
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
                f"{pos.signal_type} {pos.direction.value} live order confirmed ({pos.deriv_contract_id})"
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
            },
        )

        self.repo.persist_position_and_event(pos, event)
        self.active_stacks.setdefault(pos.symbol, []).append(pos)
        self._sync_primary(pos.symbol)
        self._last_mtm_persist[pos.position_id] = time.time()
        self._highs_since_entry[pos.position_id] = fill_price
        self._lows_since_entry[pos.position_id] = fill_price
        self._bars_open[pos.position_id] = 0
        logger.info(
            "[POSITION OPEN] %s %s (%s leg#%d) @ %.5f | InitSL=%.5f | TP=%.5f | Mode=%s",
            pos.direction.value, pos.symbol, pos.signal_type, stack_leg, pos.entry_price,
            pos.initial_stop_price, pos.ref_target_price, pos.execution_mode.value,
        )
        await self._emit(pos, event)
        return pos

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
        hard_tp = self.exec_cfg.hard_take_profit_enabled or (
            pos.config_version != "baseline_v1"
            and mgmt["exit_mode"] in (ExitMode.FIXED_RR, ExitMode.HYBRID_CAP)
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
            events_emitted.append(evt)
            await self._emit(pos, evt)

        # 5. Partial profit banking
        p_r = float(mgmt["partial_r"])
        p_pct = float(mgmt["partial_pct"])
        if p_r > 0.0 and p_pct > 0.0 and pos.partial_stage < 1 and pos.r_multiple >= p_r:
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
            events_emitted.append(evt)
            await self._emit(pos, evt)

        # 7. Dynamic trailing stop (incl. STEP_TRAIL)
        tmode: TrailingMode = mgmt["trailing_mode"]
        if tmode != TrailingMode.STATIC_MILESTONE and pos.r_multiple >= float(mgmt["trail_activation_r"]):
            cand_sl: float | None = None
            cur_atr = self._latest_atr.get(symbol) or pos.atr_at_entry
            if tmode == TrailingMode.STEP_TRAIL:
                lock_r = math.floor(pos.r_multiple * 2.0) / 2.0 - 1.0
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
                    events_emitted.append(evt)
                    await self._emit(pos, evt)

        if not events_emitted and (now - self._last_mtm_persist.get(pid, 0.0)) >= self.exec_cfg.mtm_persist_interval_sec:
            self.repo.persist_position_and_event(pos, None)
            self._last_mtm_persist[pid] = now
        return events_emitted

    async def process_tick(self, symbol: str, live_price: float, active_trail: float | None = None) -> list[TradeEvent]:
        """Evaluate pending entries, every open leg in the stack, and unified stack trailing."""
        async with self._get_lock(symbol):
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

        if pos.is_live_execution and pos.deriv_contract_id and self.live_executor:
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
        pos.realized_pnl_usd = (
            pos.unrealized_pnl_usd * (pos.remaining_size_pct / 100.0)
            + (
                (pos.partial_exit_r or 0.0)
                * ((100.0 - pos.remaining_size_pct) / 100.0)
                * (pos.stake_usd * ((pos.initial_risk_distance / pos.entry_price) if pos.entry_price else 0.0) * pos.multiplier)
                if pos.partial_stage >= 1
                else 0.0
            )
        )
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
        logger.info(
            "[POSITION CLOSED] %s %s | %s | R=%+.2fR (banked=%+.2fR) | Exit=%.5f | Reason=%s",
            pos.direction.value, symbol, outcome, total_weighted_r, pos.banked_r,
            exit_price, exit_reason.value,
        )
        await self._emit(pos, evt)
        return evt

    def get_open_snapshot(self) -> list[Position]:
        all_pos = [p for stack in self.active_stacks.values() for p in stack]
        return sorted(all_pos, key=lambda p: p.entry_time, reverse=True)

"""Deterministic, idempotent AMTS v6 signal generation engine."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Awaitable, Callable

from backend.config.presets import PresetRegistry
from backend.core.enums import Direction, SignalState
from backend.core.formatting import get_channel_slug
from backend.core.models import Candle, IndicatorSnapshot, InstrumentMeta, Signal
from backend.storage.repository import SQLiteRepository

logger = logging.getLogger(__name__)

SignalCallback = Callable[[Signal], Awaitable[None]]


class SignalEngine:
    """
    Converts confirmed AMTS v6 IndicatorSnapshots into persisted, deduplicated Signals.
    Enforces explicit lifecycle states: DETECTED -> VALIDATED -> PUBLISHED -> ACTIVE -> CLOSED
    (plus INVALIDATED / REJECTED / EXPIRED).
    """

    def __init__(
        self,
        repo: SQLiteRepository,
        presets: PresetRegistry,
        *,
        on_signal_created: SignalCallback | None = None,
        on_signal_updated: SignalCallback | None = None,
    ) -> None:
        self.repo = repo
        self.presets = presets
        self.on_signal_created = on_signal_created
        self.on_signal_updated = on_signal_updated
        self._seen_keys: set[str] = set()
        self.latest_by_symbol: dict[str, dict[str, object]] = {}

    @staticmethod
    def build_idempotency_key(
        symbol: str, execution_tf_sec: int, candle_epoch: int, signal_type: str, direction: str
    ) -> str:
        return f"{symbol.upper()}:{execution_tf_sec}:{candle_epoch}:{signal_type}:{direction}"

    async def evaluate_snapshot(
        self,
        meta: InstrumentMeta,
        candle: Candle,
        snap: IndicatorSnapshot,
    ) -> Signal | None:
        """
        Evaluate a confirmed closed candle snapshot.
        Returns a validated Signal if newly created, or None if no trigger / duplicate / rejected.
        """
        if not candle.is_closed or not snap.ready:
            return None
        if snap.signal_direction is None or snap.signal_type is None:
            return None
        if snap.atr <= 0.0 or snap.ref_stop_dist <= 0.0:
            return None

        preset = (
            self.presets.resolve(meta.symbol, meta.category)
            if self.presets.has(meta.symbol.upper())
            else self.presets.get(meta.preset_id)
        )
        direction = snap.signal_direction
        sig_type = snap.signal_type
        idem_key = self.build_idempotency_key(
            meta.symbol, preset.execution_tf_sec, candle.epoch, sig_type.value, direction.value
        )
        if idem_key in self._seen_keys:
            return None

        entry = snap.close
        if direction == Direction.BUY:
            sl = entry - snap.ref_stop_dist
            tp = entry + snap.ref_tgt_dist
        else:
            sl = entry + snap.ref_stop_dist
            tp = entry - snap.ref_tgt_dist

        if snap.vwap is None:
            vwap_rel = "UNAVAILABLE"
        elif snap.close > snap.vwap:
            vwap_rel = "ABOVE"
        elif snap.close < snap.vwap:
            vwap_rel = "BELOW"
        else:
            vwap_rel = "AT"

        rvol_status = "BYPASSED" if not snap.has_vol else ("PASS" if snap.vol_pass else "FAIL")
        regime_label = "TRENDING" if snap.is_trending else "CHOP"
        rr_ratio = (snap.ref_tgt_dist / snap.ref_stop_dist) if snap.ref_stop_dist > 0 else preset.rr_target

        sig = Signal(
            signal_id=uuid.uuid4().hex,
            idempotency_key=idem_key,
            symbol=meta.symbol,
            display_name=meta.display_name,
            market_category=meta.category.value,
            direction=direction,
            signal_type=sig_type,
            state=SignalState.DETECTED,
            execution_tf_sec=preset.execution_tf_sec,
            htf_tf_sec=preset.htf_tf_sec,
            htf_bias=snap.htf_bias,
            htf_close=snap.htf_close,
            htf_ema=snap.htf_ema,
            entry_reference=entry,
            initial_stop_loss=sl,
            reference_take_profit=tp,
            initial_risk_distance=snap.ref_stop_dist,
            reward_risk_ratio=round(rr_ratio, 2),
            baseline_value=snap.baseline,
            atr_value=snap.atr,
            chop_value=snap.chop,
            er_value=snap.er,
            vwap_value=snap.vwap,
            vwap_relation=vwap_rel,
            rvol_value=snap.rvol,
            rvol_status=rvol_status,
            regime_label=regime_label,
            session_active=snap.in_session,
            preset_id=preset.preset_id,
            candle_open_time=candle.open_time,
            candle_close_time=candle.close_time,
            feed_time=candle.feed_time,
            server_processed_time=time.time(),
            is_executed=False,
            reason=snap.signal_reason,
        )

        # Persist idempotently in SQLite (DB UNIQUE constraint guards restarts)
        inserted = self.repo.insert_signal(sig)
        self._seen_keys.add(idem_key)
        if not inserted:
            logger.debug("[%s] Duplicate signal suppressed (%s)", meta.symbol, idem_key)
            return None

        # Transition DETECTED -> VALIDATED
        sig.state = SignalState.VALIDATED
        self.repo.update_signal_state(sig.signal_id, SignalState.VALIDATED)
        self.latest_by_symbol[meta.symbol] = {
            **sig.to_dict(),
            "channel_slug": get_channel_slug(meta.category),
        }

        if self.on_signal_created:
            await self.on_signal_created(sig)
        return sig

    async def mark_published(self, sig: Signal) -> None:
        sig.state = SignalState.PUBLISHED
        sig.notification_delivered_time = time.time()
        self.repo.update_signal_state(
            sig.signal_id,
            SignalState.PUBLISHED,
            notification_delivered_time=sig.notification_delivered_time,
        )
        self._update_cache(sig)
        if self.on_signal_updated:
            await self.on_signal_updated(sig)

    async def mark_active(self, sig: Signal, *, executed: bool = False) -> None:
        sig.state = SignalState.ACTIVE
        sig.is_executed = executed
        self.repo.update_signal_state(sig.signal_id, SignalState.ACTIVE, is_executed=executed)
        self._update_cache(sig)
        if self.on_signal_updated:
            await self.on_signal_updated(sig)

    async def mark_closed(self, signal_id: str | None) -> None:
        if not signal_id:
            return
        self.repo.update_signal_state(signal_id, SignalState.CLOSED)

    async def mark_invalidated(self, sig: Signal, reason: str) -> None:
        sig.state = SignalState.INVALIDATED
        sig.invalidation_reason = reason
        self.repo.update_signal_state(
            sig.signal_id, SignalState.INVALIDATED, invalidation_reason=reason
        )
        self._update_cache(sig)
        if self.on_signal_updated:
            await self.on_signal_updated(sig)

    def _update_cache(self, sig: Signal) -> None:
        existing = self.latest_by_symbol.get(sig.symbol)
        if existing and existing.get("signal_id") == sig.signal_id:
            existing["state"] = sig.state.value
            existing["is_executed"] = sig.is_executed
            existing["invalidation_reason"] = sig.invalidation_reason

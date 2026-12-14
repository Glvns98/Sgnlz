"""Tests for EarlyTrendIndicator, EarlyTrendSignalEngine, zero-look-ahead, and anti-repainting."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import numpy as np
import pandas as pd

from bot.backtest.replay import (
    HistoricalReplayEngine,
    generate_synthetic_deriv_candles,
    load_candles_from_csv,
)
from bot.config.settings import (
    ManagementSettings,
    SignalEngineSettings,
    SymbolProfile,
    load_settings,
)
from bot.core.enums import (
    ManagementAction,
    ManagementPolicy,
    MarketRegime,
    MomentumState,
    SignalType,
    SqueezeState,
    TradeDirection,
    TradeStage,
)
from bot.core.models import Candle, Position, TradeSignal
from bot.indicators.early_trend import (
    EarlyTrendConfig,
    EarlyTrendIndicator,
    EarlyTrendSnapshot,
    compute_early_trend,
)
from bot.management.trade_manager import TradeManager
from bot.notifications.formatter import build_trade_opened_bundle
from bot.strategy.early_trend_signals import EarlyTrendSignalEngine
from bot.strategy.market_state import MarketStateEngine
from bot.strategy.signals import build_signal_engine
from bot.tests.conftest import make_market_state


def test_early_trend_vectorized_vs_streaming_parity() -> None:
    for sym in ("OTC_NDX", "frxXAUUSD", "frxEURUSD", "cryBTCUSD"):
        df = pd.read_csv(f"data/study_5m_cache/{sym}.csv").iloc[:500]
        vec = compute_early_trend(df)
        ind = EarlyTrendIndicator()
        snaps = [ind.update(r.open, r.high, r.low, r.close) for r in df.itertuples()]

        cols = (
            "atr", "kalman_vel_z", "kalman_acc_z", "roc_accel", "cusum_signed",
            "vol_expansion", "vol_delta", "clv_impulse", "struct_bos", "sweep_reject",
            "overextension_z", "ext_12", "ker_12", "causal_vr_regime", "causal_persistence",
            "p_long", "p_short", "edge_long", "pred_r6", "exhaustion_pressure",
        )
        for col in cols:
            s_arr = np.array([getattr(s, col) for s in snaps], dtype=np.float64)
            v_arr = vec[col].to_numpy(dtype=np.float64)
            assert float(np.max(np.abs(s_arr - v_arr))) < 1e-10, f"Parity mismatch on {sym}.{col}"


def test_early_trend_zero_look_ahead_bias_invariance(test_settings) -> None:
    candles_orig = load_candles_from_csv("data/study_5m_cache/OTC_NDX.csv", "OTC_NDX", 300)[:500]
    cutoff_idx = 300
    cutoff_epoch = candles_orig[cutoff_idx].epoch

    candles_mut = list(candles_orig)
    for i in range(cutoff_idx + 1, len(candles_mut)):
        c = candles_mut[i]
        candles_mut[i] = Candle(
            symbol=c.symbol,
            timeframe_sec=c.timeframe_sec,
            epoch=c.epoch,
            open=c.open * 3.0,
            high=c.high * 3.5,
            low=c.low * 0.4,
            close=c.close * 2.5,
        )

    et_settings = test_settings.model_copy(
        update={
            "signal_engine": SignalEngineSettings(engine_type="early_trend_v2"),
            "symbols": {"OTC_NDX": SymbolProfile(symbol="OTC_NDX", enabled=True, multiplier=50.0)},
        }
    )
    eng = HistoricalReplayEngine(et_settings)
    res_orig = eng.replay({"OTC_NDX": candles_orig}, policy=ManagementPolicy.DYNAMIC_MANAGEMENT, close_open_at_end=False)
    res_mut = eng.replay({"OTC_NDX": candles_mut}, policy=ManagementPolicy.DYNAMIC_MANAGEMENT, close_open_at_end=False)

    sig_orig = [s.to_dict() for s in res_orig.signals if int(s.timestamp.timestamp()) <= cutoff_epoch]
    sig_mut = [s.to_dict() for s in res_mut.signals if int(s.timestamp.timestamp()) <= cutoff_epoch]
    assert len(sig_orig) > 0
    assert sig_orig == sig_mut

    tr_orig = [t.to_dict() for t in res_orig.trades if int(t.closed_at.timestamp()) <= cutoff_epoch]
    tr_mut = [t.to_dict() for t in res_mut.trades if int(t.closed_at.timestamp()) <= cutoff_epoch]
    assert tr_orig == tr_mut


def test_provisional_peek_never_mutates_or_repaints_closed_state() -> None:
    candles = generate_synthetic_deriv_candles("R_100", bars=120, seed=19)
    cfg = EarlyTrendConfig()

    clean_mse = MarketStateEngine("R_100", 300, early_trend_config=cfg)
    dirty_mse = MarketStateEngine("R_100", 300, early_trend_config=cfg)

    for c in candles[:80]:
        clean_mse.update(c)
        dirty_mse.update(c)

    # Wild intrabar provisional peeks must leave dirty_mse closed state untouched
    base_c = candles[80]
    prov_spike = Candle("R_100", 300, base_c.epoch, base_c.open, base_c.high * 1.4, base_c.low * 0.6, base_c.close * 1.35, is_closed=False)
    prov_state = dirty_mse.peek_provisional(prov_spike, bar_progress=0.55)
    assert prov_state.early_trend is not None
    assert prov_state.early_trend.is_provisional is True
    assert abs(prov_state.early_trend.bar_progress - 0.55) < 1e-9

    # Subsequent closed candles must match clean_mse bit-for-bit
    for c in candles[80:]:
        s_clean = clean_mse.update(c)
        s_dirty = dirty_mse.update(c)
        assert s_clean.early_trend == s_dirty.early_trend
        assert s_clean.squeeze == s_dirty.squeeze


def test_early_trend_signal_completeness_and_provisional_tagging() -> None:
    cfg = EarlyTrendConfig(edge_threshold=0.055, continuation_edge_threshold=0.035, exhaustion_warn_threshold=0.62)
    sig_eng = build_signal_engine(SignalEngineSettings(engine_type="early_trend_v2"))
    assert isinstance(sig_eng, EarlyTrendSignalEngine)
    profile = SymbolProfile(symbol="OTC_NDX", min_confidence=0.58)

    def _snap(
        *,
        edge: float,
        prev_edge: float,
        pred_r6: float,
        kal_v: float = 0.2,
        kal_a: float = 0.2,
        overext: float = 0.1,
        ext12: float = 0.1,
        sweep: float = 0.0,
        exh: float = 0.1,
    ) -> EarlyTrendSnapshot:
        return EarlyTrendSnapshot(
            atr=2.0,
            kalman_vel_z=kal_v,
            kalman_acc_z=kal_a,
            roc_accel=0.2,
            cusum_signed=0.1,
            vol_expansion=0.1,
            vol_delta=0.1,
            clv_impulse=0.5,
            struct_bos=0.0,
            sweep_reject=sweep,
            overextension_z=overext,
            ext_12=ext12,
            ker_12=0.4,
            causal_vr_regime=0.05,
            causal_persistence=0.55,
            p_long=0.5 + edge / 2.0,
            p_short=0.5 - edge / 2.0,
            edge_long=edge,
            prev_edge_long=prev_edge,
            pred_r6=pred_r6,
            exhaustion_pressure=exh,
            is_ready=True,
        )

    # 1. Early BUY (Sweep Reversal)
    st_buy = replace(make_market_state(symbol="OTC_NDX", epoch=1767225600), early_trend=_snap(edge=0.075, prev_edge=0.02, pred_r6=0.25, sweep=0.45))
    sig_buy = sig_eng.evaluate(st_buy, profile)
    assert sig_buy.signal_type == SignalType.NEW_OPPORTUNITY
    assert sig_buy.direction == TradeDirection.BUY
    assert sig_buy.metadata["entry_style"] == "SWEEP_REVERSAL"
    assert sig_buy.metadata["signal_status"] == "CONFIRMED"

    # 2. Early SELL (Exhaustion Turn)
    st_sell = replace(make_market_state(symbol="OTC_NDX", epoch=1767225900), early_trend=_snap(edge=-0.08, prev_edge=-0.01, pred_r6=-0.30, ext12=1.10))
    sig_sell = sig_eng.evaluate(st_sell, profile)
    assert sig_sell.signal_type == SignalType.NEW_OPPORTUNITY
    assert sig_sell.direction == TradeDirection.SELL
    assert sig_sell.metadata["entry_style"] == "EXHAUSTION_TURN"

    # 3. Continuation BUY (Pullback Resumption inside established Kalman velocity)
    st_cont = replace(
        make_market_state(symbol="OTC_NDX", epoch=1767227100),
        early_trend=_snap(edge=0.065, prev_edge=0.020, pred_r6=0.15, kal_v=0.75, overext=-0.30),
    )
    sig_cont = sig_eng.evaluate(st_cont, profile)
    assert sig_cont.signal_type == SignalType.CONTINUATION
    assert sig_cont.direction == TradeDirection.BUY
    assert sig_cont.metadata["entry_style"] == "PULLBACK_RESUMPTION"

    # 4. Provisional signal tagging + formatter badge (after advancing 2 neutral bars or opposite direction)
    prov_snap = replace(_snap(edge=-0.07, prev_edge=-0.03, pred_r6=-0.22), is_provisional=True, bar_progress=0.60)
    st_prov_base = make_market_state(symbol="OTC_NDX", epoch=1767228300)
    sig_prov = sig_eng.evaluate_provisional(st_prov_base, prov_snap, profile, bar_progress=0.60)
    assert sig_prov.signal_type == SignalType.NEW_OPPORTUNITY
    assert sig_prov.direction == TradeDirection.SELL
    assert sig_prov.metadata["signal_status"] == "PROVISIONAL"
    assert sig_prov.metadata["bar_progress"] == 0.6

    pos_dummy = Position(
        trade_id="TRD-PROV",
        idempotency_key="k",
        symbol="OTC_NDX",
        direction=TradeDirection.BUY,
        stage=TradeStage.ENTERED,
        entry_price=100.0,
        current_price=100.0,
        initial_stop=98.0,
        current_stop=98.0,
        take_profit=None,
        stake=1.0,
        remaining_fraction=1.0,
        multiplier=50.0,
        initial_risk_amount=1.0,
        initial_risk_distance=2.0,
        opened_at=datetime.fromtimestamp(1767228300, tz=UTC),
        last_updated_at=datetime.fromtimestamp(1767228300, tz=UTC),
    )
    bundle = build_trade_opened_bundle(pos_dummy, sig_prov, st_prov_base, profile, ManagementSettings(), 0.01)
    assert "PROVISIONAL" in bundle.reddit_markdown

    # 5. Active-position exhaustion / reversal warning
    st_warn = replace(make_market_state(symbol="OTC_NDX", epoch=1767228600), early_trend=_snap(edge=-0.04, prev_edge=0.02, pred_r6=-0.10, exh=0.70))
    sig_warn = sig_eng.evaluate(st_warn, profile, active_position=pos_dummy)
    assert sig_warn.signal_type == SignalType.REVERSAL_WARNING

    # 6. Production config loads M5 empirical cohort settings cleanly
    loaded = load_settings("config/settings.yaml", "config/symbols.yaml", env_file=None)
    assert loaded.signal_engine.engine_type == "early_trend_v2"
    assert loaded.signal_engine.use_cohort_models is True
    assert loaded.signal_engine.timeframe_sec_override == 300
    assert loaded.signal_engine.edge_threshold == 0.055
    assert loaded.signal_engine.scalp_stop_atr_multiple is None
    assert loaded.signal_engine.scalp_take_profit_r is None
    assert loaded.signal_engine.allow_provisional_execution is False
    assert loaded.deriv.history_candles == 280
    assert loaded.deriv.poll_interval_sec == 10.0
    assert cfg.edge_threshold == 0.055
    assert MarketRegime.EXPANSION_TREND is not None


def test_early_trend_trade_manager_breathing_room() -> None:
    """TradeManager/ExitEngine must use early_trend kinematics and not kill bar-1 trades due to lagging Squeeze.pine."""
    tm = TradeManager(ManagementSettings())
    pos = Position(
        trade_id="TRD-ET-BREATH",
        idempotency_key="k-breath",
        symbol="OTC_NDX",
        direction=TradeDirection.BUY,
        stage=TradeStage.ENTERED,
        entry_price=100.0,
        current_price=99.6,
        initial_stop=98.0,
        current_stop=98.0,
        take_profit=None,
        stake=1.0,
        remaining_fraction=1.0,
        multiplier=50.0,
        initial_risk_amount=1.0,
        initial_risk_distance=2.0,
        opened_at=datetime.fromtimestamp(1767225600, tz=UTC),
        last_updated_at=datetime.fromtimestamp(1767225900, tz=UTC),
        bars_held=1,
    )
    et_bull = EarlyTrendSnapshot(
        atr=2.0,
        kalman_vel_z=0.55,
        kalman_acc_z=0.35,
        roc_accel=0.25,
        cusum_signed=0.05,
        vol_expansion=0.10,
        vol_delta=0.10,
        clv_impulse=0.40,
        struct_bos=0.0,
        sweep_reject=0.20,
        overextension_z=-0.10,
        ext_12=-0.30,
        ker_12=0.45,
        causal_vr_regime=0.05,
        causal_persistence=0.55,
        p_long=0.54,
        p_short=0.46,
        edge_long=0.08,
        prev_edge_long=0.04,
        pred_r6=0.25,
        exhaustion_pressure=0.10,
        is_ready=True,
    )
    # Lagging Squeeze.pine is still STRONG_BEARISH while early_trend BUY thesis is intact
    st = replace(
        make_market_state(
            symbol="OTC_NDX",
            close=99.6,
            high=100.1,
            low=99.4,
            val=-1.8,
            prev_val=-2.0,
            momentum_state=MomentumState.STRONG_BEARISH,
            epoch=1767225900,
        ),
        early_trend=et_bull,
    )
    decision = tm.evaluate(pos, st, SymbolProfile(symbol="OTC_NDX"))
    assert decision.action == ManagementAction.HOLD
    assert pos.decay_bars == 0


def test_m1_micro_scalp_stop_floor_and_explicit_tp_hit(test_settings) -> None:
    """Tight M1 ATR stops must not inflate to 10 bps, and 1.2R TP exits cleanly as TAKE_PROFIT."""
    cfg = EarlyTrendConfig(edge_threshold=0.045, scalp_stop_atr_multiple=1.2, scalp_take_profit_r=1.2)
    eng = EarlyTrendSignalEngine(cfg)
    fx_prof = SymbolProfile(symbol="frxEURUSD", primary_timeframe=60, spread_bps=0.8, slippage_bps=0.5, atr_stop_multiple=1.8)
    et_snap = EarlyTrendSnapshot(
        atr=0.00010,  # ~1.0 bps on EUR/USD M1
        kalman_vel_z=0.35,
        kalman_acc_z=0.25,
        roc_accel=0.2,
        cusum_signed=0.05,
        vol_expansion=0.1,
        vol_delta=0.1,
        clv_impulse=0.5,
        struct_bos=0.0,
        sweep_reject=0.3,
        overextension_z=0.05,
        ext_12=0.1,
        ker_12=0.4,
        causal_vr_regime=0.02,
        causal_persistence=0.55,
        p_long=0.535,
        p_short=0.465,
        edge_long=0.070,
        prev_edge_long=0.020,
        pred_r6=0.20,
        exhaustion_pressure=0.10,
        is_ready=True,
    )
    st = replace(make_market_state(symbol="frxEURUSD", close=1.1000, high=1.1001, low=1.0999, epoch=1767225600), early_trend=et_snap, timeframe_sec=60)
    sig = eng.evaluate(st, fx_prof)
    assert sig.signal_type == SignalType.NEW_OPPORTUNITY
    assert sig.direction == TradeDirection.BUY
    # 1.2 * 0.00010 = 0.00012; rt_cost = 2.6 bps -> 1.5 * rt_cost = 3.9 bps = 0.000429 (far tighter than old 0.00110)
    assert 1.1 * 0.00026 < sig.initial_risk_distance < 0.00050
    assert sig.suggested_take_profit is not None
    assert abs((sig.suggested_take_profit - sig.entry_price) - sig.initial_risk_distance * 1.2) < 1e-9

    # Verify check_take_profit_hit and replay TAKE_PROFIT closure
    from bot.management.stop_manager import AdaptiveStopManager

    stop_mgr = AdaptiveStopManager(ManagementSettings())
    pos = Position(
        trade_id="TRD-M1-TP",
        idempotency_key="k-tp",
        symbol="frxEURUSD",
        direction=TradeDirection.BUY,
        stage=TradeStage.ENTERED,
        entry_price=1.1000,
        current_price=1.1000,
        initial_stop=1.0998,
        current_stop=1.0998,
        take_profit=1.10024,
        stake=1.0,
        remaining_fraction=1.0,
        multiplier=100.0,
        initial_risk_amount=1.0,
        initial_risk_distance=0.0002,
        opened_at=datetime.fromtimestamp(1767225600, tz=UTC),
        last_updated_at=datetime.fromtimestamp(1767225600, tz=UTC),
    )
    assert stop_mgr.check_take_profit_hit(pos, 1.10025, 1.09995) is True
    assert stop_mgr.check_take_profit_hit(pos, 1.10020, 1.09995) is False

    # Replay with M1 timeframe override & TP set
    m1_settings = test_settings.model_copy(
        update={
            "signal_engine": SignalEngineSettings(
                engine_type="early_trend_v2",
                timeframe_sec_override=60,
                edge_threshold=0.040,
                scalp_stop_atr_multiple=1.2,
                scalp_take_profit_r=1.2,
            ),
            "symbols": {
                "R_100": SymbolProfile(symbol="R_100", enabled=True, primary_timeframe=300, multiplier=20.0),
            },
        }
    )
    candles_m1 = generate_synthetic_deriv_candles("R_100", bars=360, timeframe_sec=60, seed=19)
    res = HistoricalReplayEngine(m1_settings).replay({"R_100": candles_m1}, policy=ManagementPolicy.DYNAMIC_MANAGEMENT)
    assert len(res.trades) > 0
    tp_trades = [t for t in res.trades if t.exit_reason.value == "TAKE_PROFIT"]
    assert len(tp_trades) > 0
    assert all(t.r_multiple > 0.5 for t in tp_trades)


def test_poll_candles_and_forming_single_request_anti_repaint() -> None:
    import asyncio

    from bot.config.settings import DerivSettings
    from bot.deriv.client import DerivAPIClient
    from bot.deriv.market_data import MarketDataEngine

    class _StubClient(DerivAPIClient):
        def __init__(self) -> None:
            super().__init__(DerivSettings())
            self.calls = 0

        async def request(self, payload, timeout: float = 15.0):
            self.calls += 1
            return {
                "candles": [
                    {"epoch": 1700000040, "open": 100.0, "high": 101.0, "low": 99.5, "close": 100.5},
                    {"epoch": 1799999990, "open": 100.5, "high": 101.2, "low": 100.2, "close": 101.0},
                ]
            }

    async def _run() -> None:
        client = _StubClient()
        md = MarketDataEngine(client)
        closed, forming = await md.poll_candles_and_forming("OTC_NDX", 60, count=5)
        assert client.calls == 1
        assert len(closed) == 1
        assert closed[0].epoch == 1700000040 and closed[0].is_closed is True
        assert forming is not None and forming.epoch == 1799999990 and forming.is_closed is False
        # Re-polling emits zero duplicate closed candles
        closed2, forming2 = await md.poll_candles_and_forming("OTC_NDX", 60, count=5)
        assert len(closed2) == 0 and forming2 is not None

    asyncio.run(_run())


def test_deriv_live_broker_limit_order_and_exit_tick_fix(monkeypatch) -> None:
    import asyncio

    from bot.config.settings import DerivSettings
    from bot.deriv.client import DerivAPIClient
    from bot.deriv.execution import DerivLiveBroker

    sent_payloads: list[dict[str, object]] = []

    class _LiveStubClient(DerivAPIClient):
        def __init__(self) -> None:
            super().__init__(DerivSettings())
            self._authorized = True

        async def request(self, payload, timeout: float = 15.0):
            sent_payloads.append(dict(payload))
            if "proposal" in payload:
                return {"proposal": {"id": "PROP-1"}}
            if "buy" in payload:
                return {"buy": {"contract_id": 998877, "spot": 100.05}}
            if "sell" in payload:
                # USD payout is 2.40, actual spot/exit_tick is 100.60!
                return {"sell": {"sold_for": 2.40, "exit_tick": 100.60}}
            return {}

    async def _run() -> None:
        monkeypatch.setenv("DERIV_ALLOW_LIVE_EXECUTION", "true")
        broker = DerivLiveBroker(_LiveStubClient())
        prof = SymbolProfile(symbol="OTC_NDX", multiplier=50.0, primary_timeframe=60)
        sig = TradeSignal(
            signal_id="s-live",
            symbol="OTC_NDX",
            direction=TradeDirection.BUY,
            signal_type=SignalType.NEW_OPPORTUNITY,
            squeeze_state=SqueezeState.SQUEEZE_OFF,
            momentum_state=MomentumState.STRONG_BULLISH,
            momentum_strength=0.8,
            confidence=0.82,
            regime=MarketRegime.EXPANSION_TREND,
            timestamp=datetime.fromtimestamp(1767225600, tz=UTC),
            timeframe_sec=60,
            entry_price=100.0,
            suggested_stop=99.8,
            initial_risk_distance=0.2,
            suggested_take_profit=100.24,
        )
        cid, fill = await broker.execute_entry(sig, prof, stake=2.0)
        assert cid == "998877" and fill == 100.05
        prop = sent_payloads[0]
        assert "limit_order" in prop
        assert prop["limit_order"]["stop_loss"] > 0
        assert prop["limit_order"]["take_profit"] > 0

        pos = Position(
            trade_id="TRD-LIVE",
            idempotency_key="k-live",
            symbol="OTC_NDX",
            direction=TradeDirection.BUY,
            stage=TradeStage.ENTERED,
            entry_price=fill,
            current_price=100.55,
            initial_stop=99.8,
            current_stop=99.8,
            take_profit=100.24,
            stake=2.0,
            remaining_fraction=1.0,
            multiplier=50.0,
            initial_risk_amount=2.0,
            initial_risk_distance=0.25,
            opened_at=datetime.fromtimestamp(1767225600, tz=UTC),
            last_updated_at=datetime.fromtimestamp(1767225660, tz=UTC),
            contract_id=cid,
        )
        exit_px = await broker.execute_exit(pos)
        assert exit_px == 100.60

    asyncio.run(_run())


def test_immediate_m1_provisional_execution_and_no_duplicate_on_close(tmp_path) -> None:
    import asyncio

    from bot.app.lifecycle import EngineOrchestrator
    from bot.config.settings import (
        DerivSettings,
        EngineSettings,
        LoggingSettings,
        NotificationSettings,
        RiskSettings,
        StorageSettings,
    )
    from bot.core.enums import OperatingMode

    async def _run() -> None:
        settings = EngineSettings(
            mode=OperatingMode.PAPER_TRADING,
            deriv=DerivSettings(discover_all_symbols=False, poll_interval_sec=5.0),
            signal_engine=SignalEngineSettings(
                engine_type="early_trend_v2",
                timeframe_sec_override=60,
                edge_threshold=0.045,
                scalp_stop_atr_multiple=1.2,
                scalp_take_profit_r=1.2,
                enable_provisional_intrabar=True,
                provisional_min_bar_progress=0.25,
                allow_provisional_execution=True,
            ),
            risk=RiskSettings(ignore_balance=True),
            storage=StorageSettings(sqlite_path=str(tmp_path / "m1.db")),
            notifications=NotificationSettings(
                slack_enabled=False,
                reddit_enabled=False,
                reddit_outbox_dir=str(tmp_path / "reddit"),
            ),
            logging=LoggingSettings(
                json_log_path=str(tmp_path / "audit.jsonl"),
                text_log_path=str(tmp_path / "eng.log"),
            ),
            symbols={"OTC_NDX": SymbolProfile(symbol="OTC_NDX", enabled=True, primary_timeframe=300, multiplier=50.0)},
        )
        orch = EngineOrchestrator(settings, show_dashboard=False)
        try:
            candles = generate_synthetic_deriv_candles("OTC_NDX", bars=70, timeframe_sec=60, seed=42)
            prof = settings.symbols["OTC_NDX"]
            analyzer = orch._ensure_analyzer(prof)
            for c in candles[:-1]:
                orch.market_states["OTC_NDX"] = analyzer.update(c)

            # Form a crisp emerging bar whose provisional signal fires and executes immediately at 50% progress
            target_c = candles[-1]
            forming = Candle("OTC_NDX", 60, target_c.epoch, target_c.open, target_c.open * 1.005, target_c.open * 0.999, target_c.open * 1.004, is_closed=False)
            prov_state = analyzer.peek_provisional(forming, bar_progress=0.50)
            assert prov_state is not None and prov_state.early_trend is not None

            # Force a clean bullish provisional edge on a synthetic snapshot if random seed candle didn't cross
            forced_et = replace(prov_state.early_trend, edge_long=0.075, prev_edge_long=0.01, pred_r6=0.22, is_ready=True, is_provisional=True, bar_progress=0.50)
            forced_st = replace(prov_state, early_trend=forced_et)
            prov_sig = orch.signal_engine.evaluate_provisional(forced_st, forced_et, prof, bar_progress=0.50)
            assert prov_sig.signal_type == SignalType.NEW_OPPORTUNITY

            opened = await orch._execute_and_publish_entry(prov_sig, forced_st, prof)
            assert opened is True
            assert len(orch.open_positions) == 1
            assert orch.open_positions[0].take_profit is not None
            assert orch.open_positions[0].metadata.get("timeframe_sec") == 60
            assert orch.open_positions[0].metadata.get("signal_status") == "PROVISIONAL"
            assert "M1" in orch.notifier.slack.sent_messages[-1]["text"]
            assert "PROVISIONAL" in (tmp_path / "reddit" / orch.open_positions[0].trade_id / "00_post.md").read_text(encoding="utf-8")

            # Closing the same bar must NOT create a second duplicate position
            closed_bar = Candle("OTC_NDX", 60, target_c.epoch, forming.open, forming.high, forming.low, forming.close, is_closed=True)
            await orch.on_closed_candle(closed_bar)
            assert len(orch.open_positions) <= 1
        finally:
            orch.storage.close()

    asyncio.run(_run())


def test_adaptive_stop_manager_tracks_early_trend() -> None:
    from bot.management.stop_manager import AdaptiveStopManager

    sm = AdaptiveStopManager(ManagementSettings())
    pos = Position(
        trade_id="TRD-TRL",
        idempotency_key="k-trl",
        symbol="OTC_NDX",
        direction=TradeDirection.BUY,
        stage=TradeStage.TRAILING,
        entry_price=100.0,
        current_price=103.0,
        initial_stop=98.0,
        current_stop=100.8,
        take_profit=None,
        stake=1.0,
        remaining_fraction=1.0,
        multiplier=50.0,
        initial_risk_amount=1.0,
        initial_risk_distance=2.0,
        opened_at=datetime.fromtimestamp(1767225600, tz=UTC),
        last_updated_at=datetime.fromtimestamp(1767225900, tz=UTC),
        mfe_price=103.0,
        mfe_r=1.5,
    )
    et_trail = EarlyTrendSnapshot(
        atr=0.8,
        kalman_vel_z=0.90,
        kalman_acc_z=0.40,
        roc_accel=0.2,
        cusum_signed=0.1,
        vol_expansion=0.1,
        vol_delta=0.1,
        clv_impulse=0.5,
        struct_bos=0.0,
        sweep_reject=0.0,
        overextension_z=0.3,
        ext_12=0.4,
        ker_12=0.5,
        causal_vr_regime=0.05,
        causal_persistence=0.55,
        p_long=0.55,
        p_short=0.45,
        edge_long=0.10,
        prev_edge_long=0.08,
        pred_r6=0.25,
        exhaustion_pressure=0.10,
        is_ready=True,
    )
    # Even if Squeeze.pine is bearish/small range_ma, stop uses early_trend's 0.8 ATR and tightens cleanly above 100.8
    st = replace(make_market_state(symbol="OTC_NDX", close=103.0, range_ma=3.0, momentum_state=MomentumState.STRONG_BEARISH), early_trend=et_trail)
    new_sl = sm.compute_dynamic_trailing_stop(pos, st, SymbolProfile(symbol="OTC_NDX"))
    assert new_sl > 100.8


def test_early_trend_confidence_calibration_passes_b_plus_floor() -> None:
    """Calibrated confidence starts at 0.66 (B) and scales monotonically to >= 0.90 (A+), honoring min_confidence."""
    profile = SymbolProfile(symbol="stpRNG", min_confidence=0.58)
    for edge_th in (0.045, 0.055):
        sig_eng = EarlyTrendSignalEngine(EarlyTrendConfig(edge_threshold=edge_th))
        snap_low = EarlyTrendSnapshot(
            atr=2.0,
            kalman_vel_z=0.3,
            kalman_acc_z=0.2,
            roc_accel=0.1,
            cusum_signed=0.1,
            vol_expansion=0.1,
            vol_delta=0.1,
            clv_impulse=0.4,
            struct_bos=0.0,
            sweep_reject=0.0,
            overextension_z=0.1,
            ext_12=0.1,
            ker_12=0.4,
            causal_vr_regime=0.05,
            causal_persistence=0.55,
            p_long=0.53,
            p_short=0.47,
            edge_long=edge_th + 0.001,
            prev_edge_long=0.01,
            pred_r6=0.05,
            exhaustion_pressure=0.1,
            is_ready=True,
        )
        sig_low = sig_eng.evaluate(replace(make_market_state(symbol="stpRNG", epoch=1767225600), early_trend=snap_low), profile)
        assert sig_low.signal_type in (SignalType.NEW_OPPORTUNITY, SignalType.CONTINUATION)
        assert 0.66 <= sig_low.confidence < 0.72

        # Enforcing a higher symbol min_confidence genuinely blocks marginal crossings
        strict_eng = EarlyTrendSignalEngine(EarlyTrendConfig(edge_threshold=edge_th))
        strict_prof = SymbolProfile(symbol="stpRNG", min_confidence=0.72)
        sig_blocked = strict_eng.evaluate(replace(make_market_state(symbol="stpRNG", epoch=1767225600), early_trend=snap_low), strict_prof)
        assert sig_blocked.signal_type == SignalType.NO_ACTION
        assert "below_confidence_floor" in sig_blocked.reasons

        sig_eng.reset()
        snap_high = replace(snap_low, edge_long=edge_th + 0.06, pred_r6=0.40)
        sig_high = sig_eng.evaluate(replace(make_market_state(symbol="stpRNG", epoch=1767226200), early_trend=snap_high), profile)
        assert sig_high.confidence > sig_low.confidence
        assert sig_high.confidence >= 0.90


def test_orchestrator_round_robin_and_backoff(tmp_path) -> None:
    import asyncio

    from bot.app.lifecycle import EngineOrchestrator
    from bot.config.settings import load_settings
    from bot.core.enums import OperatingMode
    from bot.deriv.client import DerivAPIError

    base_settings = load_settings("config/settings.yaml", "config/symbols.yaml", env_file=None)
    assert base_settings.deriv.max_requests_per_sec == 3.0

    test_symbols = {
        sym: SymbolProfile(symbol=sym, enabled=True, exchange_is_open=True)
        for sym in ("1HZ100V", "BOOM500", "R_100", "stpRNG")
    }
    cfg = base_settings.model_copy(
        update={
            "mode": OperatingMode.ANALYSIS_ONLY,
            "symbols": test_symbols,
            "storage": base_settings.storage.model_copy(update={"sqlite_path": str(tmp_path / "rr.db")}),
            "logging": base_settings.logging.model_copy(update={"json_log_path": str(tmp_path / "rr.jsonl")}),
            "notifications": base_settings.notifications.model_copy(
                update={"slack_enabled": False, "gchat_enabled": False, "reddit_enabled": False}
            ),
        }
    )
    orch = EngineOrchestrator(cfg, show_dashboard=False)
    try:
        assert orch.client._rate_limiter.capacity <= 4.0

        # Cursor rotation ensures stpRNG advances to front across sweeps while open positions stay first
        order_0 = [p.symbol for p in orch._ordered_poll_profiles(set())]
        assert order_0 == ["1HZ100V", "BOOM500", "R_100", "stpRNG"]
        orch._sweep_cursor = 3
        assert [p.symbol for p in orch._ordered_poll_profiles(set())][0] == "stpRNG"
        orch._sweep_cursor = 2
        order_2 = [p.symbol for p in orch._ordered_poll_profiles({"R_100"})]
        assert order_2[0] == "R_100"
        assert order_2[1] == "stpRNG"

        # Non-ratelimit DerivAPIError backs off offending symbol for 300s without crashing
        async def _verify_backoff() -> None:
            orch._sweep_cursor = 0
            orch.client._connected = True
            orch.client._ws = object()  # type: ignore[assignment]
            calls: list[str] = []

            async def _fake_poll(sym: str, tf: int, count: int = 5):
                calls.append(sym)
                if sym == "1HZ100V":
                    raise DerivAPIError("InvalidSymbol", "No ticks for symbol")
                return [], None

            orch.market_data.poll_candles_and_forming = _fake_poll  # type: ignore[method-assign]
            # Simulate one sweep manually via _poll_sweep_loop with short sleep/stop
            orig_wait = asyncio.wait_for

            async def _fast_wait(coro, timeout=None):
                if timeout == orch.settings.deriv.poll_interval_sec:
                    if orch._poll_sweeps >= 1:
                        orch.request_stop()
                        return True
                    raise TimeoutError
                return await orig_wait(coro, timeout=timeout)

            orch.settings = orch.settings.model_copy(update={"deriv": orch.settings.deriv.model_copy(update={"discover_all_symbols": False})})
            orig_wait_patch = asyncio.wait_for
            asyncio.wait_for = _fast_wait  # type: ignore[assignment]
            try:
                await orch._poll_sweep_loop()
            finally:
                asyncio.wait_for = orig_wait_patch  # type: ignore[assignment]

            assert "1HZ100V" in orch._symbol_backoff_until
            assert "stpRNG" in calls

        asyncio.run(_verify_backoff())
    finally:
        orch.storage.close()


def test_slack_notifier_retries_on_429() -> None:
    import asyncio
    from unittest.mock import patch

    from bot.config.settings import NotificationSettings
    from bot.notifications.slack import SlackNotifier

    class _FakeResp:
        def __init__(self, status: int, headers: dict[str, str], payload: dict[str, object]) -> None:
            self.status = status
            self.headers = headers
            self._payload = payload

        async def json(self) -> dict[str, object]:
            return self._payload

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    class _FakeSession:
        def __init__(self, responses: list[_FakeResp]) -> None:
            self._responses = responses
            self.calls = 0

        def post(self, *_args, **_kwargs):
            resp = self._responses[self.calls]
            self.calls += 1
            return resp

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    async def _run() -> None:
        notifier = SlackNotifier(NotificationSettings(slack_enabled=True, slack_bot_token="xoxb-test", slack_channel="C0TEST"))
        fake_sess = _FakeSession(
            [
                _FakeResp(429, {"Retry-After": "0.1"}, {"ok": False, "error": "ratelimited"}),
                _FakeResp(200, {}, {"ok": True, "channel": "C0TEST", "ts": "1797280000.000100"}),
            ]
        )
        with patch("bot.notifications.slack.aiohttp.ClientSession", return_value=fake_sess):
            res = await notifier.send("hello test", channel="C0TEST")
        assert res.ok is True
        assert fake_sess.calls == 2

    asyncio.run(_run())


def test_cohort_model_routing_symmetry_and_streaming_parity() -> None:
    """All 4 cohorts maintain vectorized-vs-streaming parity and symmetric intercepts on cohort models."""
    from bot.indicators.early_trend import (
        cohort_name_for_submarket,
        early_trend_config_for_submarket,
    )

    assert cohort_name_for_submarket("americas_OTC") == "trending_real"
    assert cohort_name_for_submarket("metals") == "metals_real"
    assert cohort_name_for_submarket("crash_index") == "structured_synth"
    assert cohort_name_for_submarket("major_pairs") == "pooled_real"

    base = EarlyTrendConfig()
    for sym, submarket, exp_cohort in (
        ("OTC_NDX", "americas_OTC", "trending_real"),
        ("frxXAUUSD", "metals", "metals_real"),
        ("BOOM500", "crash_index", "structured_synth"),
        ("frxEURUSD", "major_pairs", "pooled_real"),
    ):
        cfg = early_trend_config_for_submarket(base, submarket)
        assert cfg.model_cohort == exp_cohort
        if exp_cohort != "pooled_real":
            assert cfg.b_long == cfg.b_short
            assert cfg.ridge_b == 0.0

        df = pd.read_csv(f"data/study_5m_cache/{sym}.csv").iloc[:150]
        vec = compute_early_trend(df, cfg)
        ind = EarlyTrendIndicator(cfg)
        snaps = [ind.update(r.open, r.high, r.low, r.close) for r in df.itertuples()]
        assert snaps[-1].model_cohort == exp_cohort
        for col in ("p_long", "p_short", "edge_long", "pred_r6"):
            s_arr = np.array([getattr(s, col) for s in snaps], dtype=np.float64)
            v_arr = vec[col].to_numpy(dtype=np.float64)
            assert float(np.max(np.abs(s_arr - v_arr))) < 1e-10


def test_empirical_sl_tp_style_geometry_and_multiplier_risk_sizing() -> None:
    """Signal geometry adapts SL/TP/RR per symbol and style, and RiskManager normalizes Deriv Multiplier stake."""
    from bot.config.settings import RiskSettings
    from bot.risk.risk_manager import RiskManager

    loaded = load_settings("config/settings.yaml", "config/symbols.yaml", env_file=None)
    rdbull = loaded.symbols["RDBULL"]
    boom500 = loaded.symbols["BOOM500"]
    assert rdbull.atr_stop_multiple < boom500.atr_stop_multiple
    assert 1.25 <= rdbull.atr_stop_multiple <= 2.45
    assert 1.25 <= boom500.scalp_take_profit_r <= 2.10

    eng = EarlyTrendSignalEngine(EarlyTrendConfig(edge_threshold=0.055))
    # SWEEP_REVERSAL tightens stop structurally & targets higher R:R than PULLBACK_RESUMPTION
    base_et = EarlyTrendSnapshot(
        atr=2.0,
        kalman_vel_z=0.20,
        kalman_acc_z=0.25,
        roc_accel=0.20,
        cusum_signed=0.10,
        vol_expansion=0.05,
        vol_delta=0.05,
        clv_impulse=0.40,
        struct_bos=0.0,
        sweep_reject=0.45,
        overextension_z=0.05,
        ext_12=0.10,
        ker_12=0.45,
        causal_vr_regime=0.05,
        causal_persistence=0.55,
        p_long=0.56,
        p_short=0.44,
        edge_long=0.12,
        prev_edge_long=0.02,
        pred_r6=0.30,
        exhaustion_pressure=0.10,
        is_ready=True,
        model_cohort="trending_real",
    )
    otc_prof = loaded.symbols["OTC_NDX"]
    st_sweep = replace(
        make_market_state(symbol="OTC_NDX", close=1000.0, high=1001.5, low=998.0, epoch=1767225600),
        early_trend=base_et,
    )
    sig_sweep = eng.evaluate(st_sweep, otc_prof)
    assert sig_sweep.metadata["entry_style"] == "SWEEP_REVERSAL"
    assert sig_sweep.metadata["model_cohort"] == "trending_real"
    assert 0.50 <= float(sig_sweep.metadata["size_multiplier"]) <= 1.25
    assert sig_sweep.suggested_take_profit is not None

    eng.reset()
    pb_et = replace(base_et, sweep_reject=0.0, kalman_vel_z=0.70, overextension_z=0.10, edge_long=0.060)
    st_pb = replace(
        make_market_state(symbol="OTC_NDX", close=1000.0, high=1001.5, low=998.0, epoch=1767225900),
        early_trend=pb_et,
    )
    sig_pb = eng.evaluate(st_pb, otc_prof)
    assert sig_pb.metadata["entry_style"] == "PULLBACK_RESUMPTION"
    assert float(sig_sweep.metadata["take_profit_r"]) > float(sig_pb.metadata["take_profit_r"])
    assert float(sig_sweep.metadata["size_multiplier"]) > float(sig_pb.metadata["size_multiplier"])

    # When ignore_balance=False, RiskManager sizes stake using Multiplier & stop_pct + signal size_multiplier
    rm_bal = RiskManager(
        RiskSettings(ignore_balance=False, account_balance=10000.0, risk_per_trade=0.01, min_stake=1.0, max_stake=2000.0)
    )
    rs = rm_bal.evaluate_risk_state(10000.0, [], 0.0, 0)
    stake_sw, risk_sw = rm_bal.size_position(sig_sweep, otc_prof, 10000.0, rs)
    stake_pb, risk_pb = rm_bal.size_position(sig_pb, otc_prof, 10000.0, rs)
    assert stake_sw > 0.0 and risk_sw > 0.0
    assert risk_sw > risk_pb

    # Endless signal mode (ignore_balance=True) retains unit 1.0 invariant
    rm_endless = RiskManager(RiskSettings(ignore_balance=True))
    rs_endless = rm_endless.evaluate_risk_state(0.0, [], 0.0, 0)
    assert rm_endless.size_position(sig_sweep, otc_prof, 0.0, rs_endless) == (1.0, 1.0)

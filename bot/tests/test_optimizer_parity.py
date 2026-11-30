"""Tests verifying 100% parity of fast optimizer replay vs HistoricalReplayEngine and ground-truth timing."""

from __future__ import annotations

import warnings

import pytest

from bot.backtest.optimizer import (
    _build_market_states_fast,
    _FastSignalEngine,
    _precompute_candle_arrays,
    _replay_from_precomputed_states,
    build_ground_truth_transitions,
    candles_to_dataframe,
    evaluate_squeeze_config_fast,
    measure_entry_timing,
    precompute_squeeze_snapshots,
    squeeze_to_config,
)
from bot.backtest.replay import HistoricalReplayEngine, generate_synthetic_deriv_candles
from bot.config.settings import SqueezeSettings, load_settings
from bot.core.enums import ManagementPolicy, SignalType
from bot.core.models import Candle
from bot.deriv.discovery import parse_active_symbols
from bot.indicators.squeeze import SqueezeConfig


@pytest.mark.parametrize(
    "sq",
    [
        SqueezeSettings(bb_length=20, bb_mult=2.0, kc_length=20, kc_mult=1.5, use_true_range=True, lazybear_mult_parity=True),
        SqueezeSettings(bb_length=12, bb_mult=2.0, kc_length=20, kc_mult=1.5, use_true_range=True, lazybear_mult_parity=True),
        SqueezeSettings(bb_length=16, bb_mult=1.8, kc_length=16, kc_mult=1.5, use_true_range=True, lazybear_mult_parity=False),
        SqueezeSettings(bb_length=14, bb_mult=2.0, kc_length=14, kc_mult=1.5, use_true_range=False, lazybear_mult_parity=True),
    ],
)
def test_fast_evaluator_matches_historical_replay_exactly(test_settings, sq: SqueezeSettings) -> None:
    candles = generate_synthetic_deriv_candles("R_100", bars=800, timeframe_sec=300, seed=101)
    df = candles_to_dataframe(candles)
    profile = test_settings.symbols["R_100"].model_copy(update={"squeeze": sq, "primary_timeframe": 300})
    patched = test_settings.model_copy(update={"symbols": {"R_100": profile}})

    prod_res = HistoricalReplayEngine(patched).replay(
        {"R_100": candles}, policy=ManagementPolicy.DYNAMIC_MANAGEMENT, close_open_at_end=True
    )
    fast_res = evaluate_squeeze_config_fast(
        candles, df, profile, patched, sq, eval_start_idx=0, eval_end_idx=len(candles)
    )

    assert len(fast_res.trades) == len(prod_res.trades)
    assert fast_res.ending_balance == pytest.approx(prod_res.ending_balance, abs=1e-9)

    for ft, pt in zip(fast_res.trades, prod_res.trades, strict=True):
        assert ft.timestamp == pt.timestamp
        assert ft.closed_at == pt.closed_at
        assert ft.direction == pt.direction
        assert ft.entry == pytest.approx(pt.entry, abs=1e-9)
        assert ft.exit == pytest.approx(pt.exit, abs=1e-9)
        assert ft.r_multiple == pytest.approx(pt.r_multiple, abs=1e-9)
        assert ft.mfe == pytest.approx(pt.mfe, abs=1e-9)
        assert ft.mae == pytest.approx(pt.mae, abs=1e-9)
        assert ft.exit_reason == pt.exit_reason


def test_ground_truth_transitions_and_timing_measurement(test_settings) -> None:
    candles = generate_synthetic_deriv_candles("R_100", bars=1000, timeframe_sec=300, seed=42)
    df = candles_to_dataframe(candles)
    gt = build_ground_truth_transitions(df)

    assert len(gt.transitions) >= 6
    dirs = {t.direction for t in gt.transitions}
    assert "BUY" in dirs and "SELL" in dirs

    sq = SqueezeSettings()
    profile = test_settings.symbols["R_100"]
    fast_res = evaluate_squeeze_config_fast(candles, df, profile, test_settings, sq)
    timing = measure_entry_timing(fast_res.unmasked_signals, gt, 0, len(candles))

    assert timing["signal_count"] > 0
    assert sum(timing["buckets"].values()) == timing["scored_signals"]
    assert 0.0 <= timing["transition_capture_rate"] <= 1.0
    assert timing["median_delay_bars"] is not None and timing["median_delay_bars"] >= 0.0


@pytest.mark.parametrize(
    "sq",
    [
        SqueezeSettings(bb_length=20, bb_mult=2.0, kc_length=20, kc_mult=1.5, use_true_range=True, lazybear_mult_parity=True),
        SqueezeSettings(bb_length=12, bb_mult=2.0, kc_length=20, kc_mult=1.5, use_true_range=True, lazybear_mult_parity=True),
        SqueezeSettings(bb_length=16, bb_mult=1.8, kc_length=16, kc_mult=1.5, use_true_range=True, lazybear_mult_parity=False),
        SqueezeSettings(bb_length=14, bb_mult=2.0, kc_length=14, kc_mult=1.5, use_true_range=False, lazybear_mult_parity=True),
    ],
)
def test_fast_market_state_builder_and_replay_match_production_exactly(test_settings, sq: SqueezeSettings) -> None:
    candles = generate_synthetic_deriv_candles("R_100", bars=800, timeframe_sec=300, seed=101)
    # Include stepped flat intervals like Step Indices
    stepped: list[Candle] = []
    for i, c in enumerate(candles):
        if 300 <= i <= 340:
            p = round(candles[299].close, 1)
            stepped.append(Candle(c.symbol, c.timeframe_sec, c.epoch, p, p + 0.1, p - 0.1, p))
        else:
            stepped.append(c)

    df = candles_to_dataframe(stepped)
    ca = _precompute_candle_arrays(stepped)
    profile = test_settings.symbols["R_100"].model_copy(update={"squeeze": sq, "primary_timeframe": 300})
    patched = test_settings.model_copy(update={"symbols": {"R_100": profile}})

    prod_res = HistoricalReplayEngine(patched).replay(
        {"R_100": stepped}, policy=ManagementPolicy.DYNAMIC_MANAGEMENT, close_open_at_end=True
    )

    sq_c = squeeze_to_config(sq)
    snaps = precompute_squeeze_snapshots(df, sq_c)
    states = _build_market_states_fast(profile.symbol, profile.primary_timeframe, ca, snaps, len(stepped))
    eng = _FastSignalEngine()
    unmasked_sigs = {}
    for i, st in enumerate(states):
        usig = eng.evaluate(st, profile, active_position=None)
        if usig.signal_type in (SignalType.NEW_OPPORTUNITY, SignalType.CONTINUATION) and usig.direction is not None:
            unmasked_sigs[i] = usig

    fast_res = _replay_from_precomputed_states(
        stepped,
        states,
        [],
        unmasked_sigs,
        ca.day_keys,
        profile,
        patched,
        eval_start_idx=0,
        eval_end_idx=len(stepped),
    )

    assert len(fast_res.trades) == len(prod_res.trades)
    assert fast_res.ending_balance == pytest.approx(prod_res.ending_balance, abs=1e-9)
    for ft, pt in zip(fast_res.trades, prod_res.trades, strict=True):
        assert ft.timestamp == pt.timestamp
        assert ft.closed_at == pt.closed_at
        assert ft.r_multiple == pytest.approx(pt.r_multiple, abs=1e-9)


def test_symbols_yaml_per_symbol_5m_configs_load_cleanly_and_survive_discovery() -> None:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        settings = load_settings("config/settings.yaml", "config/symbols.yaml", env_file=None)
        assert len(settings.symbols) == 95
        assert [p.symbol for p in settings.enabled_symbols()] == ["R_10", "R_25", "R_50", "R_75", "R_100"]

        raw_discovery = []
        for sym, prof in settings.symbols.items():
            assert prof.primary_timeframe == 300
            assert prof.higher_timeframe is None
            assert prof.lower_timeframe is None
            assert prof.squeeze is not None
            sq = settings.squeeze_for(sym)
            assert max(sq.bb_length, sq.kc_length) <= 32
            SqueezeConfig(
                bb_length=sq.bb_length,
                bb_mult=sq.bb_mult,
                kc_length=sq.kc_length,
                kc_mult=sq.kc_mult,
                use_true_range=sq.use_true_range,
                lazybear_mult_parity=sq.lazybear_mult_parity,
                tr_handle_na=sq.tr_handle_na,
            )
            raw_discovery.append(
                {
                    "underlying_symbol": sym,
                    "underlying_symbol_name": prof.description,
                    "market": prof.market,
                    "submarket": prof.submarket,
                    "exchange_is_open": 1,
                    "is_trading_suspended": 0,
                }
            )

        discovered = parse_active_symbols(raw_discovery, overrides=settings.symbols)
        assert len(discovered) == 95
        for sym, prof in discovered.items():
            assert prof.enabled is True
            assert prof.squeeze == settings.squeeze_for(sym)

    user_warnings = [w for w in caught if issubclass(w.category, UserWarning)]
    assert user_warnings == []

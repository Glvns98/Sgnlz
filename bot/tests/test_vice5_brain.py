"""Comprehensive deterministic unit tests for the VICE-5 4-state FSM Brain & Layer 0-4 gates."""

from __future__ import annotations

from dataclasses import replace

import pytest

from bot.strategy.vice5_brain import (
    PRESET_CONFIGS,
    AssetClass,
    Bar5m,
    Direction,
    EngineState,
    EquityStocksInPlayScreener,
    ExitMode,
    MultiAssetRvolScreener,
    OrderAction,
    VICE5Brain,
)


def _make_bar(
    slot: str,
    o: float,
    h: float,
    lo: float,
    c: float,
    vol: float = 1000.0,
    *,
    day: str = "2026-12-15",
    rt_cost: float = 0.05,
    is_news: bool = False,
    is_half: bool = False,
    pos_gex: bool = False,
    delta: float | None = None,
    sb: int = 0,
    ss: int = 0,
    abs_ext: bool = False,
    has_volume: bool = True,
) -> Bar5m:
    return Bar5m(
        timestamp_et=f"{day}T{slot}:00-05:00",
        slot_hhmm=slot,
        open=o,
        high=h,
        low=lo,
        close=c,
        volume=vol,
        bar_delta=delta,
        stacked_buy_imbalances=sb,
        stacked_sell_imbalances=ss,
        absorption_at_extreme=abs_ext,
        is_news_blackout=is_news,
        is_half_day=is_half,
        positive_gamma_pin=pos_gex,
        estimated_rt_cost_price=rt_cost,
        has_volume=has_volume,
    )


def _feed_warmup_and_coil(
    brain: VICE5Brain,
    *,
    base: float = 100.0,
    day: str = "2026-12-15",
    has_volume: bool = True,
    flip_sign: bool = False,
) -> None:
    """
    Feed 14 volatile bars (TR ~ 2.0) followed by 7 tight coil bars (TR ~ 0.4)
    so at bar 22: atr14_prev ~ 1.20, vcr_prev << 0.85, box_high ~ base+0.25, box_low ~ base-0.25.
    """
    brain.start_new_session(session_open=base, prev_close=base, is_half_day=False)
    slots_pre = [
        "08:00", "08:05", "08:10", "08:15", "08:20", "08:25", "08:30",
        "08:35", "08:40", "08:45", "08:50", "08:55", "09:00", "09:05",
    ]
    for i, s in enumerate(slots_pre):
        sign = 1.0 if i % 2 == 0 else -1.0
        if flip_sign:
            sign = -sign
        o = base - sign * 0.5
        c = base + sign * 0.5
        h = base + 1.0
        lo = base - 1.0
        brain.on_bar_close(_make_bar(s, o, h, lo, c, vol=1000.0, day=day, has_volume=has_volume))

    slots_coil = ["09:10", "09:15", "09:20", "09:25", "09:30", "09:35", "09:40"]
    for i, s in enumerate(slots_coil):
        sign = 1.0 if i % 2 == 0 else -1.0
        if flip_sign:
            sign = -sign
        o = base - sign * 0.1
        c = base + sign * 0.1
        h = base + 0.2
        lo = base - 0.2
        brain.on_bar_close(_make_bar(s, o, h, lo, c, vol=900.0, day=day, has_volume=has_volume))


def test_layer0_equity_stocks_in_play_and_multi_asset_screeners() -> None:
    candidates = [
        {"symbol": "PENNY", "open_price": 4.5, "adv_14d": 5_000_000, "atr_14d": 1.0, "avg_first5m_vol_14d": 100_000, "today_first5m_vol": 500_000},
        {"symbol": "ILLIQ", "open_price": 25.0, "adv_14d": 500_000, "atr_14d": 1.0, "avg_first5m_vol_14d": 100_000, "today_first5m_vol": 500_000},
        {"symbol": "SLOW", "open_price": 25.0, "adv_14d": 5_000_000, "atr_14d": 0.40, "avg_first5m_vol_14d": 100_000, "today_first5m_vol": 500_000},
        {"symbol": "LOWVOL", "open_price": 50.0, "adv_14d": 5_000_000, "atr_14d": 2.0, "avg_first5m_vol_14d": 100_000, "today_first5m_vol": 140_000},
        {"symbol": "NVDA", "open_price": 130.0, "adv_14d": 40_000_000, "atr_14d": 4.5, "avg_first5m_vol_14d": 2_000_000, "today_first5m_vol": 8_000_000},
        {"symbol": "TSLA", "open_price": 250.0, "adv_14d": 30_000_000, "atr_14d": 9.0, "avg_first5m_vol_14d": 1_500_000, "today_first5m_vol": 3_000_000},
    ]
    top = EquityStocksInPlayScreener.select_top_n(candidates, top_n=20, min_rvol=1.50)
    assert [x["symbol"] for x in top] == ["NVDA", "TSLA"]
    assert top[0]["opening_5m_rvol"] == 4.0
    assert top[1]["opening_5m_rvol"] == 2.0

    crypto_top = MultiAssetRvolScreener.select_top_catalysts(
        [
            {"symbol": "BTCUSDC", "rvol": 2.4, "atr_pct_price": 0.004, "zero_maker_fee": True},
            {"symbol": "ETHUSDT", "rvol": 3.1, "atr_pct_price": 0.006, "zero_maker_fee": False},
            {"symbol": "QUIET", "rvol": 2.8, "atr_pct_price": 0.002, "zero_maker_fee": False},
        ],
        top_n=2,
        allow_maker_zero_fee=True,
    )
    assert [c["symbol"] for c in crypto_top] == ["ETHUSDT", "BTCUSDC"]


def test_zero_lookahead_causality_and_half_day_noise_exclusion() -> None:
    cfg = PRESET_CONFIGS["US_EQUITY_SIP"]
    b1 = VICE5Brain(cfg, account_equity=100_000.0)
    b2 = VICE5Brain(cfg, account_equity=100_000.0)

    _feed_warmup_and_coil(b1)
    _feed_warmup_and_coil(b2)

    # Trigger bar has wildly different range/volume between b1 and b2 — prior baselines must be IDENTICAL!
    b1.on_bar_close(_make_bar("09:45", 100.1, 102.5, 100.0, 102.4, vol=2500.0))
    b2.on_bar_close(_make_bar("09:45", 100.1, 125.0, 99.0, 124.5, vol=999_999.0))

    for key in ("atr14_prev", "vcr_prev", "box_high", "box_low"):
        assert b1.last_features[key] == pytest.approx(b2.last_features[key], abs=1e-12)

    # Verify half-day session moves are EXCLUDED from 14-session Noise Area upon rollover
    b_half = VICE5Brain(cfg, account_equity=100_000.0)
    b_half.start_new_session(100.0, 100.0, is_half_day=True)
    b_half.on_bar_close(_make_bar("09:45", 100.0, 105.0, 100.0, 105.0, vol=1000.0, is_half=True))
    b_half.start_new_session(105.0, 105.0, is_half_day=False)
    assert "09:45" not in b_half.noise_sigma_history

    # Full-day session move IS committed strictly on next session rollover
    b_half.on_bar_close(_make_bar("09:45", 105.0, 107.1, 105.0, 107.1, vol=1000.0, is_half=False))
    assert "09:45" not in b_half.noise_sigma_history  # Not committed intra-session (zero look-ahead)
    b_half.start_new_session(107.1, 107.1, is_half_day=False)
    assert "09:45" in b_half.noise_sigma_history
    assert b_half.noise_sigma_history["09:45"][0] == pytest.approx(abs(107.1 / 105.0 - 1.0), abs=1e-9)


def test_layer1_regime_and_friction_gates() -> None:
    cfg = PRESET_CONFIGS["US_EQUITY_SIP"]

    # Outside session window (12:00 ET midday chop)
    brain = VICE5Brain(cfg, account_equity=100_000.0)
    _feed_warmup_and_coil(brain)
    dec = brain.on_bar_close(_make_bar("12:00", 100.1, 102.5, 100.0, 102.4, vol=3000.0))
    assert dec.action == OrderAction.NO_ACTION
    assert "GATE1_OUTSIDE_SESSION_WINDOW" in dec.reason_codes

    # Half-day + news blackout + positive gamma pin + excessive cost-to-ATR
    brain2 = VICE5Brain(cfg, account_equity=100_000.0)
    _feed_warmup_and_coil(brain2)
    dec2 = brain2.on_bar_close(
        _make_bar("09:45", 100.1, 102.5, 100.0, 102.4, vol=3000.0, is_half=True, is_news=True, pos_gex=True, rt_cost=0.80)
    )
    assert "GATE1_HALF_DAY_DISABLED" in dec2.reason_codes
    assert "GATE1_MACRO_NEWS_BLACKOUT" in dec2.reason_codes
    assert "GATE1_POSITIVE_GAMMA_PIN_SUPPRESSED" in dec2.reason_codes
    assert any(r.startswith("GATE1_COST_TO_ATR_EXCEEDED") for r in dec2.reason_codes)

    # 10:00 AM Index Futures rule requires 14d Noise Area (bound_mode >= 0.5)
    nq_cfg = replace(PRESET_CONFIGS["CME_NQ"], require_footprint=False)
    brain_nq = VICE5Brain(nq_cfg, account_equity=100_000.0)
    _feed_warmup_and_coil(brain_nq, base=20_000.0)
    dec_nq = brain_nq.on_bar_close(_make_bar("10:15", 20_000.1, 20_002.5, 20_000.0, 20_002.4, vol=3000.0))
    assert "GATE1_10AM_REVERSAL_REQUIRES_NOISE_AREA" in dec_nq.reason_codes


def test_layer3_liquidity_sweep_and_footprint_gates() -> None:
    cfg = PRESET_CONFIGS["US_EQUITY_SIP"]

    # Liquidity sweep rejection wick back inside coil -> strictly void
    brain = VICE5Brain(cfg, account_equity=100_000.0)
    _feed_warmup_and_coil(brain)
    dec_sweep = brain.on_bar_close(_make_bar("09:45", 100.1, 102.2, 100.0, 100.15, vol=3000.0))
    assert dec_sweep.action == OrderAction.NO_ACTION
    assert dec_sweep.reason_codes == ["GATE3_LIQUIDITY_SWEEP_ABSORPTION_VOID"]

    # CME NQ requires stacked 3:1 footprint imbalance + positive delta + no extreme absorption
    nq_cfg = PRESET_CONFIGS["CME_NQ"]
    brain_fp = VICE5Brain(nq_cfg, account_equity=100_000.0)
    brain_fp.preload_noise_sigma({"09:45": [0.005] * 6})
    _feed_warmup_and_coil(brain_fp, base=100.0)
    dec_no_fp = brain_fp.on_bar_close(
        _make_bar("09:45", 100.1, 102.1, 100.0, 102.0, vol=3000.0, delta=500.0, sb=2)
    )
    assert dec_no_fp.reason_codes == ["GATE3_FOOTPRINT_IMBALANCE_UNCONFIRMED"]


def test_bar1_long_ignition_and_full_mode_a_monotonic_ratchet_lifecycle() -> None:
    cfg = PRESET_CONFIGS["US_EQUITY_SIP"]
    brain = VICE5Brain(cfg, account_equity=100_000.0)
    brain.preload_noise_sigma({"09:45": [0.005] * 6, "09:50": [0.005] * 6, "09:55": [0.005] * 6, "10:00": [0.005] * 6})
    _feed_warmup_and_coil(brain, base=100.0)

    # Bar-1 clean displacement thrust (~1.7x ATR), body >= 60%, top 25% close, RVOL > 2x, ER rising
    dec_entry = brain.on_bar_close(_make_bar("09:45", 100.1, 102.1, 100.05, 102.0, vol=2500.0, rt_cost=0.05))
    assert dec_entry.action == OrderAction.ENTER_MARKETABLE_LIMIT
    assert dec_entry.direction == Direction.LONG
    assert dec_entry.state == EngineState.IN_POSITION
    assert dec_entry.stop_loss is not None and dec_entry.stop_loss < 102.0
    assert dec_entry.qty is not None and dec_entry.qty >= 1.0
    init_stop = brain.position.current_stop  # type: ignore[union-attr]

    # Strong trend continuation pushes unrealized R >= +0.50R -> monotonic ratchet advances stop
    dec_trail = brain.on_bar_close(_make_bar("09:50", 102.0, 105.0, 101.9, 104.8, vol=2200.0))
    assert dec_trail.action == OrderAction.UPDATE_STOP
    assert dec_trail.stop_loss is not None and dec_trail.stop_loss > init_stop
    raised_stop = dec_trail.stop_loss

    # Minor pullback must NEVER lower the monotonic stop
    dec_hold = brain.on_bar_close(_make_bar("09:55", 104.8, 104.9, 103.5, 103.8, vol=1000.0))
    assert brain.position is not None
    assert brain.position.current_stop >= raised_stop
    assert dec_hold.action in (OrderAction.NO_ACTION, OrderAction.UPDATE_STOP)

    # Priority 1: EOD Flatten at 15:55 ET overrides everything else
    dec_eod = brain.on_bar_close(_make_bar("15:55", 104.0, 104.2, 103.9, 104.1, vol=1000.0))
    assert dec_eod.action == OrderAction.EXIT_FULL
    assert dec_eod.reason_codes == ["EOD_FLATTEN"]
    assert brain.state == EngineState.IDLE_SCANNING
    assert dec_eod.diagnostics["trade_r"] > 0.0


def test_climax_bar_passive_retest_limit_fill_and_ttl_expiry() -> None:
    cfg = PRESET_CONFIGS["US_EQUITY_SIP"]

    # Case A: Climax bar (> 2.25x ATR, <= 2.75x ATR) routes to PLACE_PASSIVE_RETEST_LIMIT, then fills
    brain = VICE5Brain(cfg, account_equity=100_000.0)
    brain.preload_noise_sigma({"09:45": [0.005] * 6})
    _feed_warmup_and_coil(brain, base=100.0)
    # atr14_prev ~ 1.20 -> TR = 3.00 gives tr_mult ~ 2.50 (between 2.25 and 2.75)
    dec_climax = brain.on_bar_close(_make_bar("09:45", 100.1, 103.1, 100.1, 103.0, vol=3000.0, rt_cost=0.05))
    assert dec_climax.action == OrderAction.PLACE_PASSIVE_RETEST_LIMIT
    assert dec_climax.state == EngineState.PENDING_RETEST_LIMIT
    lim_px = dec_climax.limit_price
    assert lim_px is not None

    # Bar +1 misses limit -> still waiting (bars_remaining = 1)
    dec_wait = brain.on_bar_close(_make_bar("09:50", 103.0, 103.5, lim_px + 0.20, 103.4, vol=1200.0))
    assert dec_wait.action == OrderAction.NO_ACTION
    assert dec_wait.reason_codes == ["WAITING_PASSIVE_RETEST_FILL"]
    assert brain.state == EngineState.PENDING_RETEST_LIMIT

    # Bar +2 retraces to limit -> fills into IN_POSITION
    dec_fill = brain.on_bar_close(_make_bar("09:55", 103.3, 103.4, lim_px - 0.05, 102.9, vol=1200.0))
    assert dec_fill.reason_codes == ["PASSIVE_RETEST_LIMIT_FILLED"]
    assert brain.state == EngineState.IN_POSITION
    assert brain.position is not None and brain.position.entry_price == lim_px

    # Case B: Unfilled after 2 bars -> TTL expires and cancels cleanly
    brain_exp = VICE5Brain(cfg, account_equity=100_000.0)
    brain_exp.preload_noise_sigma({"09:45": [0.005] * 6})
    _feed_warmup_and_coil(brain_exp, base=100.0)
    dec_p = brain_exp.on_bar_close(_make_bar("09:45", 100.1, 103.1, 100.1, 103.0, vol=3000.0, rt_cost=0.05))
    assert dec_p.action == OrderAction.PLACE_PASSIVE_RETEST_LIMIT
    assert dec_p.limit_price is not None
    brain_exp.on_bar_close(_make_bar("09:50", 103.1, 103.6, dec_p.limit_price + 0.5, 103.5, vol=1000.0))
    dec_cancel = brain_exp.on_bar_close(_make_bar("09:55", 103.5, 104.0, dec_p.limit_price + 0.5, 103.9, vol=1000.0))
    assert dec_cancel.action == OrderAction.CANCEL_PENDING_LIMIT
    assert dec_cancel.reason_codes == ["PASSIVE_RETEST_TTL_EXPIRED"]
    assert brain_exp.state == EngineState.IDLE_SCANNING

    # Case C: Same-bar fill AND protective stop hit -> immediate OCO stop-out on same bar
    brain_oco = VICE5Brain(cfg, account_equity=100_000.0)
    brain_oco.preload_noise_sigma({"09:45": [0.005] * 6})
    _feed_warmup_and_coil(brain_oco, base=100.0)
    dec_p2 = brain_oco.on_bar_close(_make_bar("09:45", 100.1, 103.1, 100.1, 103.0, vol=3000.0, rt_cost=0.05))
    assert dec_p2.action == OrderAction.PLACE_PASSIVE_RETEST_LIMIT
    assert dec_p2.limit_price is not None and dec_p2.stop_loss is not None
    dec_same_stop = brain_oco.on_bar_close(
        _make_bar("09:50", 102.9, 103.0, dec_p2.stop_loss - 0.10, dec_p2.stop_loss + 0.30, vol=2000.0)
    )
    assert dec_same_stop.action == OrderAction.EXIT_FULL
    assert dec_same_stop.reason_codes == ["PASSIVE_RETEST_LIMIT_FILLED", "HARD_STOP_FILLED"]
    assert dec_same_stop.limit_price == dec_p2.stop_loss
    assert dec_same_stop.diagnostics["trade_r"] == pytest.approx(-1.0, abs=0.02)
    assert brain_oco.state == EngineState.IDLE_SCANNING
    assert brain_oco.position is None


def test_mode_b_partial_scale_out_odd_lot_promotion_and_short_ratchet() -> None:
    # Mode B partial scale-out at +1.5R + BE runner stop
    cfg_b = replace(PRESET_CONFIGS["US_EQUITY_SIP"], exit_mode=ExitMode.MODE_B_HYBRID_SCALP)
    brain = VICE5Brain(cfg_b, account_equity=100_000.0)
    brain.preload_noise_sigma({"09:45": [0.005] * 6})
    _feed_warmup_and_coil(brain, base=100.0)
    dec = brain.on_bar_close(_make_bar("09:45", 100.1, 102.1, 100.05, 102.0, vol=2500.0, rt_cost=0.05))
    assert dec.action == OrderAction.ENTER_MARKETABLE_LIMIT
    pos = brain.position
    assert pos is not None
    assert pos.effective_exit_mode == ExitMode.MODE_B_HYBRID_SCALP

    tgt_15r = pos.entry_price + 1.5 * pos.initial_risk_per_unit
    dec_part = brain.on_bar_close(_make_bar("09:50", 102.0, tgt_15r + 0.2, 101.9, tgt_15r, vol=1800.0))
    assert dec_part.action == OrderAction.SCALE_OUT_PARTIAL
    assert "HYBRID_PARTIAL_1.5R_FILLED" in dec_part.reason_codes
    assert pos.partial_taken is True
    assert pos.current_stop >= pos.entry_price  # Runner stop moved to BE floor!
    assert pos.realized_r == pytest.approx(0.75, abs=0.05)

    # Odd-lot safety: tiny equity where qty == 1 unit auto-promotes Mode B -> Mode A
    brain_odd = VICE5Brain(cfg_b, account_equity=300.0)  # 0.75% = $2.25 -> qty = 1 share
    brain_odd.preload_noise_sigma({"09:45": [0.005] * 6})
    _feed_warmup_and_coil(brain_odd, base=100.0)
    dec_odd = brain_odd.on_bar_close(_make_bar("09:45", 100.1, 102.1, 100.05, 102.0, vol=2500.0, rt_cost=0.05))
    assert dec_odd.action == OrderAction.ENTER_MARKETABLE_LIMIT
    assert brain_odd.position is not None
    assert brain_odd.position.qty_initial == 1.0
    assert brain_odd.position.effective_exit_mode == ExitMode.MODE_A_PURE_RATCHET

    # Mirrored SHORT ignition + monotonic downward stop ratchet
    brain_s = VICE5Brain(PRESET_CONFIGS["US_EQUITY_SIP"], account_equity=100_000.0)
    brain_s.preload_noise_sigma({"09:45": [0.005] * 6, "09:50": [0.005] * 6})
    _feed_warmup_and_coil(brain_s, base=100.0, flip_sign=True)
    dec_s = brain_s.on_bar_close(_make_bar("09:45", 99.9, 99.95, 97.9, 98.0, vol=2500.0, rt_cost=0.05))
    assert dec_s.action == OrderAction.ENTER_MARKETABLE_LIMIT
    assert dec_s.direction == Direction.SHORT
    assert brain_s.position is not None
    init_short_stop = brain_s.position.current_stop
    dec_s_trail = brain_s.on_bar_close(_make_bar("09:50", 98.0, 98.1, 95.0, 95.2, vol=2000.0))
    assert dec_s_trail.action == OrderAction.UPDATE_STOP
    assert dec_s_trail.stop_loss is not None and dec_s_trail.stop_loss < init_short_stop


def test_thesis_invalidation_dead_money_daily_halt_and_live_fill_reconciliation() -> None:
    cfg = PRESET_CONFIGS["US_EQUITY_SIP"]

    # Priority 4: Structural thesis invalidation (close < box_high and close < vwap)
    brain_inv = VICE5Brain(cfg, account_equity=100_000.0)
    brain_inv.preload_noise_sigma({"09:45": [0.005] * 6})
    _feed_warmup_and_coil(brain_inv, base=100.0)
    dec = brain_inv.on_bar_close(_make_bar("09:45", 100.1, 102.1, 100.05, 102.0, vol=2500.0, rt_cost=0.05))
    assert dec.action == OrderAction.ENTER_MARKETABLE_LIMIT
    # Reconcile actual live broker fill (Checklist #1)
    brain_inv.reconcile_live_fill(102.05)
    assert brain_inv.position is not None and brain_inv.position.entry_price == 102.05
    # Close back below box_high (~100.2) and VWAP (~100.2) without hitting hard stop (~100.0)
    # Adjust current_stop slightly lower to isolate Priority 4 from Priority 2 hard stop
    brain_inv.position.current_stop = 99.50
    dec_inv = brain_inv.on_bar_close(_make_bar("09:50", 101.5, 101.6, 99.8, 99.9, vol=1000.0))
    assert dec_inv.action == OrderAction.EXIT_FULL
    assert dec_inv.reason_codes == ["STRUCTURAL_THESIS_INVALIDATION"]

    # Priority 5: Dead-money 7-bar time stop if < +0.50R
    brain_dm = VICE5Brain(cfg, account_equity=100_000.0)
    brain_dm.preload_noise_sigma({"09:45": [0.005] * 6})
    _feed_warmup_and_coil(brain_dm, base=100.0)
    brain_dm.on_bar_close(_make_bar("09:45", 100.1, 102.1, 100.05, 102.0, vol=2500.0, rt_cost=0.05))
    assert brain_dm.position is not None
    for i, slot in enumerate(("09:50", "09:55", "10:00", "10:05", "10:10", "10:15", "10:20"), start=1):
        d_dm = brain_dm.on_bar_close(_make_bar(slot, 102.0, 102.3, 101.8, 102.1, vol=900.0))
        if i < 7:
            assert d_dm.action == OrderAction.NO_ACTION
        else:
            assert d_dm.action == OrderAction.EXIT_FULL
            assert d_dm.reason_codes == ["DEAD_MONEY_TIME_STOP"]

    # Daily loss circuit breaker (-2.5R -> HALTED_DAILY_LIMIT until next session)
    brain_halt = VICE5Brain(cfg, account_equity=100_000.0)
    _feed_warmup_and_coil(brain_halt, base=100.0)
    brain_halt.daily_realized_r = -2.55
    dec_halt = brain_halt.on_bar_close(_make_bar("09:45", 100.1, 102.1, 100.05, 102.0, vol=2500.0))
    assert dec_halt.action == OrderAction.HALT_SYSTEM
    assert dec_halt.state == EngineState.HALTED_DAILY_LIMIT
    assert dec_halt.reason_codes == ["DAILY_LOSS_CIRCUIT_BREAKER_ACTIVE"]
    brain_halt.start_new_session(102.0, 102.0)
    assert brain_halt.state == EngineState.IDLE_SCANNING
    assert brain_halt.daily_realized_r == 0.0


def test_preset_configs_and_crypto_maker_only() -> None:
    expected = {"US_EQUITY_SIP", "CME_NQ", "CME_ES", "FX_EURUSD", "CRYPTO_BTCUSDC_PERP"}
    assert set(PRESET_CONFIGS.keys()) == expected
    assert PRESET_CONFIGS["US_EQUITY_SIP"].exit_mode == ExitMode.MODE_A_PURE_RATCHET
    assert PRESET_CONFIGS["CME_NQ"].require_footprint is True
    assert PRESET_CONFIGS["FX_EURUSD"].asset_class == AssetClass.FX_MAJOR
    assert PRESET_CONFIGS["CRYPTO_BTCUSDC_PERP"].maker_only_entry is True
    assert PRESET_CONFIGS["CRYPTO_BTCUSDC_PERP"].min_atr_pct_price == 0.005

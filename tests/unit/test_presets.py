"""Unit tests for asset-specific strategy presets and R-multiple immutability."""

from __future__ import annotations

import pytest

from backend.config.presets import PresetRegistry
from backend.core.enums import BaselineMode, Direction, MarketCategory
from backend.core.models import Position


def test_preset_registry_provenance_and_resolution() -> None:
    reg = PresetRegistry(profile_dir=None)

    gold = reg.resolve("frxXAUUSD")
    assert gold.preset_id == "metals_xauusd"
    assert gold.source == "pdf_documented"
    assert gold.atr_mult == 2.5
    assert gold.use_session is True
    assert gold.session_windows == "0800-1200"

    eur = reg.resolve("frxEURUSD")
    assert eur.preset_id == "forex_majors"
    assert eur.source == "pdf_documented"
    assert eur.ma_mode == BaselineMode.SUPERSMOOTHER
    assert eur.max_chop == 46.0
    assert eur.min_er == 0.30

    btc = reg.resolve("cryBTCUSD")
    assert btc.preset_id == "crypto"
    assert btc.source == "pdf_documented"
    assert btc.use_session is False

    vol = reg.resolve("1HZ75V")
    assert vol.preset_id == "volatility_indices"
    assert vol.source == "platform_configurable"
    assert vol.signal_cooldown_bars == 2

    cb = reg.resolve("CRASH500")
    assert cb.preset_id == "crash_boom"
    assert cb.source == "platform_configurable"

    jd = reg.resolve("JD50")
    assert jd.preset_id == "jump_indices"
    assert jd.source == "platform_configurable"

    stp = reg.resolve("stpRNG2")
    assert stp.preset_id == "step_indices"
    assert stp.source == "platform_configurable"

    rb = reg.resolve("RB200")
    assert rb.preset_id == "range_break"
    assert rb.source == "platform_configurable"

    fxm = reg.resolve("frxEURJPY", category=MarketCategory.FOREX_MINORS)
    assert fxm.preset_id == "forex_minors"
    assert fxm.source == "platform_configurable"

    # Regression: frxAUD* MUST NOT match "XAU" inside "FRXAUD..."
    from backend.core.formatting import classify_market_category
    assert classify_market_category("frxAUDUSD") == MarketCategory.FOREX_MAJORS
    assert classify_market_category("frxAUDNZD") == MarketCategory.FOREX_MINORS
    assert classify_market_category("frxXAUUSD") == MarketCategory.METALS
    assert reg.resolve("frxAUDUSD").preset_id == "forex_majors"
    assert reg.resolve("frxAUDNZD").preset_id == "forex_minors"
    assert reg.resolve("frxXAUUSD").preset_id == "metals_xauusd"


def test_preset_update_validation() -> None:
    reg = PresetRegistry()
    updated = reg.update("volatility_indices", {"atr_mult": 2.8, "max_chop": 45.0})
    assert updated.atr_mult == 2.8
    assert updated.max_chop == 45.0

    with pytest.raises(ValueError):
        reg.update("volatility_indices", {"atr_mult": 10.0})
    with pytest.raises(KeyError):
        reg.update("nonexistent", {"atr_mult": 2.0})


def test_position_r_multiple_immutable_after_breakeven() -> None:
    pos = Position(
        position_id="p1",
        symbol="XAUUSD",
        display_name="Gold/USD",
        direction=Direction.BUY,
        entry_price=2648.50,
        entry_time=1700000000.0,
        stake_usd=10.0,
        atr_at_entry=2.50,
        initial_stop_price=2644.75,  # risk = 3.75
        current_stop_price=2644.75,
        ref_target_price=2656.00,
        active_trail_price=2644.00,
        signal_reason="PB LONG",
    )
    assert pos.initial_risk_distance == pytest.approx(3.75)

    # +1.0R -> move current_stop_price to breakeven (entry)
    pos.update_mark_to_market(2652.25)
    assert pos.r_multiple == pytest.approx(1.0)
    pos.current_stop_price = pos.entry_price
    pos.break_even_active = True

    # +1.5R -> R-multiple MUST NOT collapse!
    pos.update_mark_to_market(2654.125)
    assert pos.r_multiple == pytest.approx(1.5)
    assert pos.initial_stop_price == pytest.approx(2644.75)
    assert pos.initial_risk_distance == pytest.approx(3.75)

    # +2.35R
    pos.update_mark_to_market(2648.50 + 3.75 * 2.35)
    assert pos.r_multiple == pytest.approx(2.35)
    assert pos.mfe_r == pytest.approx(2.35)


def test_active_profile_pin_and_market_pool_binds_symbol_tweaks() -> None:
    from backend.config.settings import DerivSettings
    from backend.core.models import InstrumentMeta
    from backend.market_data.deriv_pool import DerivMarketDataPool

    reg = PresetRegistry(profile_dir="config/symbol_profiles", active_profile="validated_v3_gross")
    assert reg.active_config_version() == "validated_v3_gross"
    assert reg.config_manager is not None
    assert len(reg.config_manager.loaded_overrides) == 20

    cfg = DerivSettings(engine_max_candles=250, engine_max_htf_candles=110)
    pool = DerivMarketDataPool(cfg, reg)
    metas = [
        InstrumentMeta(
            symbol="CRASH900", display_name="Crash 900",
            category=MarketCategory.CRASH_BOOM, category_label="Crash/Boom",
            channel_slug="crash-boom", pip_size=0.01, pip_decimals=2, preset_id="crash_boom",
        ),
        InstrumentMeta(
            symbol="WLDUSD", display_name="USD Basket",
            category=MarketCategory.FX_BASKETS, category_label="FX Baskets",
            channel_slug="forex-majors", pip_size=0.001, pip_decimals=3, preset_id="fx_baskets",
        ),
    ]
    pool.register_instruments(metas)
    assert pool.engines["CRASH900"].max_candles == 250
    assert pool.engines["CRASH900"].max_htf_candles == 110
    assert pool.engines["CRASH900"].preset.atr_mult == pytest.approx(2.2)
    assert pool.engines["WLDUSD"].preset.ma_mode == BaselineMode.SUPERSMOOTHER
    assert pool.engines["WLDUSD"].preset.ma_len == 26


def test_active_v4_net_profile_loads_all_tiers_and_keeps_v3_pin_intact() -> None:
    v4 = PresetRegistry(profile_dir="config/symbol_profiles")
    assert v4.active_config_version() == "validated_v4_net"
    assert v4.config_manager is not None
    assert len(v4.config_manager.loaded_overrides) == 94
    assert v4.config_manager.load_errors == []

    tiers: dict[str, int] = {}
    for p in v4.config_manager.loaded_overrides.values():
        tiers[p.promotion_tier] = tiers.get(p.promotion_tier, 0) + 1
    assert tiers.get("TIER_A", 0) >= 1
    assert tiers.get("TIER_B", 0) >= 0
    assert tiers.get("TIER_C", 0) >= 1
    assert tiers.get("TIER_A", 0) + tiers.get("TIER_B", 0) + tiers.get("TIER_C", 0) == 94

    # Market-physics symmetry: every non-CRASH_BOOM override must allow BOTH directions
    for sym, p in v4.config_manager.loaded_overrides.items():
        if p.microstructure_class != "CRASH_BOOM":
            assert p.allowed_directions == "BOTH", f"{sym} ({p.microstructure_class}) has {p.allowed_directions}"

    # Confirm validated_v3_gross snapshot pin remains intact
    v3 = PresetRegistry(profile_dir="config/symbol_profiles", active_profile="validated_v3_gross")
    assert v3.active_config_version() == "validated_v3_gross"
    assert v3.config_manager is not None
    assert len(v3.config_manager.loaded_overrides) == 20


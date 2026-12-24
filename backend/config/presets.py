"""Asset-specific AMTS v6 strategy preset registry with explicit provenance."""

from __future__ import annotations

import copy
import threading
from pathlib import Path
from typing import Any

from backend.config.symbol_configs import SymbolConfigManager, validate_preset_bounds
from backend.core.enums import BaselineMode, EntryMode, ExitMode, MarketCategory, TrailingMode
from backend.core.formatting import classify_market_category
from backend.core.models import StrategyPreset


def _default_presets() -> dict[str, StrategyPreset]:
    return {
        # ------------------------------------------------------------------
        # PDF-DOCUMENTED PRESETS (PDF pp. 26–28: Asset-Calibrated Starting Presets)
        # ------------------------------------------------------------------
        "metals_xauusd": StrategyPreset(
            preset_id="metals_xauusd",
            label="Metals · XAUUSD (Gold)",
            source="pdf_documented",
            description="PDF-documented starting preset for XAUUSD / spot gold (5m or 15m, 60m HTF).",
            execution_tf_sec=300,
            htf_tf_sec=3600,
            ma_mode=BaselineMode.KAMA,
            ma_len=20,
            atr_mult=2.5,
            max_chop=50.0,
            min_er=0.25,
            use_session=True,
            session_windows="0800-1200",
            session_tz="America/New_York",
            signal_cooldown_bars=2,
            spread_bps=0.8,
            commission_bps=0.2,
            slippage_bps=0.3,
            notes="London/NY overlap. Stand aside around CPI, NFP, and FOMC releases.",
        ),
        "forex_majors": StrategyPreset(
            preset_id="forex_majors",
            label="Forex Majors (Raw ECN)",
            source="pdf_documented",
            description="PDF-documented preset for EUR/USD, GBP/USD & liquid majors (5m PB / 15m, 60m HTF).",
            execution_tf_sec=300,
            htf_tf_sec=3600,
            ma_mode=BaselineMode.SUPERSMOOTHER,
            ma_len=20,
            atr_mult=2.2,
            max_chop=46.0,
            min_er=0.30,
            use_session=True,
            session_windows="0300-0600,0800-1100",
            session_tz="America/New_York",
            signal_cooldown_bars=2,
            spread_bps=0.4,
            commission_bps=0.2,
            slippage_bps=0.1,
            notes="London Open & NY Overlap sessions; spread-only accounts degrade below 15m.",
        ),
        "crypto": StrategyPreset(
            preset_id="crypto",
            label="Cryptocurrencies (24/7)",
            source="pdf_documented",
            description="PDF-documented preset for BTCUSD / ETHUSD perpetuals & spot (5m/15m, 60m HTF).",
            execution_tf_sec=300,
            htf_tf_sec=3600,
            ma_mode=BaselineMode.KAMA,
            ma_len=20,
            atr_mult=2.5,
            max_chop=48.0,
            min_er=0.25,
            use_session=False,
            session_windows="0800-1600",
            session_tz="America/New_York",
            signal_cooldown_bars=2,
            spread_bps=1.5,
            commission_bps=2.0,
            slippage_bps=0.8,
            notes="24/7 market. Prefer PB limit entries to reduce taker fee friction.",
        ),
        "stock_indices_nq": StrategyPreset(
            preset_id="stock_indices_nq",
            label="Stock Indices · US Tech / NQ",
            source="pdf_documented",
            description="PDF-documented NQ/MNQ 5m core preset (Ultimate Smoother 20, 60m HTF).",
            execution_tf_sec=300,
            htf_tf_sec=3600,
            ma_mode=BaselineMode.ULTIMATE_SMOOTHER,
            ma_len=20,
            atr_mult=2.2,
            max_chop=48.0,
            min_er=0.25,
            use_session=True,
            session_windows="0930-1130,1330-1545",
            session_tz="America/New_York",
            signal_cooldown_bars=2,
            spread_bps=0.5,
            commission_bps=0.2,
            slippage_bps=0.2,
            notes="Avoid first 2–3 minutes of cash open. Scale out 50% at +1.5R.",
        ),
        "stock_indices_es": StrategyPreset(
            preset_id="stock_indices_es",
            label="Stock Indices · US 500 / Global",
            source="pdf_documented",
            description="PDF-documented ES/MES 5m core preset (KAMA 20, 60m HTF).",
            execution_tf_sec=300,
            htf_tf_sec=3600,
            ma_mode=BaselineMode.KAMA,
            ma_len=20,
            atr_mult=2.2,
            max_chop=50.0,
            min_er=0.25,
            use_session=True,
            session_windows="0930-1600",
            session_tz="America/New_York",
            signal_cooldown_bars=2,
            spread_bps=0.5,
            commission_bps=0.2,
            slippage_bps=0.2,
            notes="Regular Trading Hours liquidity filter.",
        ),
        # ------------------------------------------------------------------
        # PLATFORM-CONFIGURABLE PRESETS (Not claimed as PDF-specified)
        # ------------------------------------------------------------------
        "volatility_indices": StrategyPreset(
            preset_id="volatility_indices",
            label="Deriv Volatility Indices",
            source="platform_configurable",
            description="Configurable research preset for 24/7 synthetic Volatility & (1s) indices (not PDF-specified).",
            execution_tf_sec=300,
            htf_tf_sec=3600,
            ma_mode=BaselineMode.KAMA,
            ma_len=20,
            atr_mult=2.2,
            max_chop=50.0,
            min_er=0.25,
            use_session=False,
            use_vwap=True,
            use_rvol=True,
            signal_cooldown_bars=2,
            spread_bps=1.0,
            commission_bps=0.0,
            slippage_bps=0.4,
            notes="24/7 continuous synthetic feed. Volume-zero VWAP/RVOL bypass applies automatically.",
        ),
        "crash_boom": StrategyPreset(
            preset_id="crash_boom",
            label="Deriv Crash / Boom Indices",
            source="platform_configurable",
            description="Configurable research preset for Crash/Boom spike-regime synthetics (not PDF-specified).",
            execution_tf_sec=300,
            htf_tf_sec=3600,
            ma_mode=BaselineMode.KAMA,
            ma_len=20,
            atr_mult=2.6,
            max_chop=48.0,
            min_er=0.25,
            use_session=False,
            signal_cooldown_bars=2,
            spread_bps=0.4,
            commission_bps=0.0,
            slippage_bps=0.5,
            notes="Wider ATR trail and conservative slippage assumption due to spike jumps.",
        ),
        "jump_indices": StrategyPreset(
            preset_id="jump_indices",
            label="Deriv Jump Indices",
            source="platform_configurable",
            description="Configurable research preset for Jump 10–100 indices (not PDF-specified).",
            execution_tf_sec=300,
            htf_tf_sec=3600,
            ma_mode=BaselineMode.KAMA,
            ma_len=20,
            atr_mult=2.5,
            max_chop=48.0,
            min_er=0.25,
            use_session=False,
            signal_cooldown_bars=2,
            spread_bps=0.8,
            commission_bps=0.0,
            slippage_bps=0.6,
            notes="Jump events can gap through reference stops; validate with cost-aware backtester.",
        ),
        "step_indices": StrategyPreset(
            preset_id="step_indices",
            label="Deriv Step Indices",
            source="platform_configurable",
            description="Configurable research preset for Step 100–500 random-walk indices (not PDF-specified).",
            execution_tf_sec=300,
            htf_tf_sec=3600,
            ma_mode=BaselineMode.SUPERSMOOTHER,
            ma_len=20,
            atr_mult=2.2,
            max_chop=48.0,
            min_er=0.28,
            use_session=False,
            signal_cooldown_bars=2,
            spread_bps=0.4,
            commission_bps=0.0,
            slippage_bps=0.2,
            notes="SuperSmoother reduces step-level slope flips in symmetric walks.",
        ),
        "range_break": StrategyPreset(
            preset_id="range_break",
            label="Deriv Range Break Indices",
            source="platform_configurable",
            description="Configurable research preset for Range Break 100/200 indices (not PDF-specified).",
            execution_tf_sec=300,
            htf_tf_sec=3600,
            ma_mode=BaselineMode.KAMA,
            ma_len=20,
            atr_mult=2.4,
            max_chop=48.0,
            min_er=0.25,
            use_session=False,
            signal_cooldown_bars=2,
            spread_bps=0.8,
            commission_bps=0.0,
            slippage_bps=0.4,
            notes="Mean-reverting inside range with periodic breakout impulses.",
        ),
        "daily_reset": StrategyPreset(
            preset_id="daily_reset",
            label="Deriv Daily Reset Indices",
            source="platform_configurable",
            description="Configurable research preset for Bull/Bear Daily Reset indices (not PDF-specified).",
            execution_tf_sec=300,
            htf_tf_sec=3600,
            ma_mode=BaselineMode.KAMA,
            ma_len=20,
            atr_mult=2.3,
            max_chop=50.0,
            min_er=0.25,
            use_session=False,
            signal_cooldown_bars=2,
            spread_bps=0.8,
            commission_bps=0.0,
            slippage_bps=0.4,
            notes="Evaluates 24/7 resets independently from FX sessions.",
        ),
        "forex_minors": StrategyPreset(
            preset_id="forex_minors",
            label="Forex Minors & Crosses",
            source="platform_configurable",
            description="Configurable research preset for minor/cross FX pairs (not PDF-specified).",
            execution_tf_sec=300,
            htf_tf_sec=3600,
            ma_mode=BaselineMode.SUPERSMOOTHER,
            ma_len=20,
            atr_mult=2.2,
            max_chop=46.0,
            min_er=0.30,
            use_session=True,
            session_windows="0300-0600,0800-1100",
            session_tz="America/New_York",
            signal_cooldown_bars=2,
            spread_bps=0.8,
            commission_bps=0.2,
            slippage_bps=0.2,
            notes="Wider spread model than FX majors; independently tunable.",
        ),
        "fx_baskets": StrategyPreset(
            preset_id="fx_baskets",
            label="FX & Gold Baskets",
            source="platform_configurable",
            description="Configurable research preset for Deriv currency & gold baskets (not PDF-specified).",
            execution_tf_sec=300,
            htf_tf_sec=3600,
            ma_mode=BaselineMode.KAMA,
            ma_len=20,
            atr_mult=2.2,
            max_chop=48.0,
            min_er=0.25,
            use_session=False,
            signal_cooldown_bars=2,
            spread_bps=0.6,
            commission_bps=0.0,
            slippage_bps=0.3,
        ),
        "commodities": StrategyPreset(
            preset_id="commodities",
            label="Commodities",
            source="platform_configurable",
            description="Configurable research preset for non-metal commodities (not PDF-specified).",
            execution_tf_sec=300,
            htf_tf_sec=3600,
            ma_mode=BaselineMode.KAMA,
            ma_len=20,
            atr_mult=2.4,
            max_chop=50.0,
            min_er=0.25,
            use_session=True,
            session_windows="0800-1200",
            session_tz="America/New_York",
            signal_cooldown_bars=2,
            spread_bps=1.0,
            commission_bps=0.2,
            slippage_bps=0.4,
        ),
        "default": StrategyPreset(
            preset_id="default",
            label="AMTS v6 Reference Default",
            source="pdf_documented",
            description="Exact Pine Script v6 reference defaults (PDF pp. 18–25).",
            execution_tf_sec=300,
            htf_tf_sec=3600,
            ma_mode=BaselineMode.KAMA,
            ma_len=20,
            kama_fast=2,
            kama_slow=30,
            atr_len=14,
            atr_mult=2.2,
            use_htf=True,
            htf_ema_len=34,
            use_vwap=True,
            use_chop=True,
            chop_len=14,
            max_chop=50.0,
            min_er=0.25,
            use_session=False,
            session_windows="0800-1200",
            session_tz="America/New_York",
            use_rvol=True,
            vol_len=20,
            min_rvol=1.10,
            show_flips=True,
            show_pullbacks=True,
            signal_cooldown_bars=2,
            stop_atr_mult=1.5,
            rr_target=2.0,
            breakeven_r=1.0,
            partial_r=1.5,
            partial_pct=50.0,
            runner_r=2.0,
            runner_lock_r=1.5,
            enforce_all_layers=True,
        ),
    }


class PresetRegistry:
    """Thread-safe registry mapping instruments and categories to AMTS v6 presets."""

    def __init__(
        self,
        initial: dict[str, StrategyPreset] | None = None,
        *,
        profile_dir: str | Path | None = "config/symbol_profiles",
        active_profile: str | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._presets: dict[str, StrategyPreset] = initial if initial is not None else _default_presets()
        self.config_manager: SymbolConfigManager | None = None
        if profile_dir is not None and initial is None:
            self.config_manager = SymbolConfigManager(profile_dir, forced_version=active_profile)
            for sym, ov in self.config_manager.load_active().items():
                self._presets[sym.upper()] = ov

    def reload_symbol_profiles(self) -> int:
        """Reload active validated overrides cleanly without affecting base category presets."""
        with self._lock:
            base = _default_presets()
            if self.config_manager is None:
                return 0
            overrides = self.config_manager.load_active()
            for sym, ov in overrides.items():
                base[sym.upper()] = ov
            self._presets = base
            return len(overrides)

    def active_config_version(self) -> str:
        return self.config_manager.active_version if self.config_manager else "baseline_v1"

    def list_presets(self) -> list[StrategyPreset]:
        with self._lock:
            return [copy.deepcopy(p) for p in self._presets.values()]

    def get(self, preset_id: str) -> StrategyPreset:
        with self._lock:
            preset = self._presets.get(preset_id) or self._presets["default"]
            return copy.deepcopy(preset)

    def has(self, preset_id: str) -> bool:
        with self._lock:
            return preset_id in self._presets

    def resolve(
        self,
        symbol: str,
        category: MarketCategory | None = None,
        market: str = "",
        submarket: str = "",
        subgroup: str = "",
    ) -> StrategyPreset:
        sym = (symbol or "").strip().upper()
        if sym in self._presets:
            return self.get(sym)
        if sym in ("OTC_NDX", "NQ", "MNQ"):
            return self.get("stock_indices_nq")
        if sym in ("OTC_SPC", "ES", "MES"):
            return self.get("stock_indices_es")
        if sym.startswith(("FRXXAU", "XAU")) or "GOLD" in sym:
            if not sym.startswith("WLD"):
                return self.get("metals_xauusd")
        cat = category or classify_market_category(symbol, market, submarket, subgroup)
        mapping = {
            MarketCategory.METALS: "metals_xauusd",
            MarketCategory.FOREX_MAJORS: "forex_majors",
            MarketCategory.FOREX_MINORS: "forex_minors",
            MarketCategory.FX_BASKETS: "fx_baskets",
            MarketCategory.CRYPTO: "crypto",
            MarketCategory.STOCK_INDICES: "stock_indices_es",
            MarketCategory.VOLATILITY_INDICES: "volatility_indices",
            MarketCategory.CRASH_BOOM: "crash_boom",
            MarketCategory.JUMP_INDICES: "jump_indices",
            MarketCategory.STEP_INDICES: "step_indices",
            MarketCategory.RANGE_BREAK: "range_break",
            MarketCategory.DAILY_RESET: "daily_reset",
            MarketCategory.COMMODITIES: "commodities",
        }
        return self.get(mapping.get(cat, "default"))

    def upsert(self, preset: StrategyPreset) -> None:
        with self._lock:
            self._presets[preset.preset_id] = copy.deepcopy(preset)

    def update(self, preset_id: str, patch: dict[str, Any]) -> StrategyPreset:
        """Apply validated partial updates to an existing preset."""
        with self._lock:
            if preset_id not in self._presets:
                raise KeyError(f"Unknown preset_id: {preset_id}")
            cur = copy.deepcopy(self._presets[preset_id])
            allowed_fields = {
                "label",
                "description",
                "execution_tf_sec",
                "htf_tf_sec",
                "ma_mode",
                "ma_len",
                "kama_fast",
                "kama_slow",
                "atr_len",
                "atr_mult",
                "use_htf",
                "htf_ema_len",
                "use_vwap",
                "use_chop",
                "chop_len",
                "max_chop",
                "min_er",
                "use_session",
                "session_windows",
                "session_tz",
                "use_rvol",
                "vol_len",
                "min_rvol",
                "show_flips",
                "show_pullbacks",
                "signal_cooldown_bars",
                "stop_atr_mult",
                "rr_target",
                "breakeven_r",
                "partial_r",
                "partial_pct",
                "runner_r",
                "runner_lock_r",
                "enforce_all_layers",
                "spread_bps",
                "commission_bps",
                "slippage_bps",
                "entry_mode",
                "entry_offset_atr",
                "entry_max_wait_bars",
                "entry_extension_atr",
                "entry_max_chase_atr",
                "breakeven_offset_r",
                "trailing_mode",
                "trail_activation_r",
                "trail_atr_mult",
                "trail_swing_bars",
                "exit_mode",
                "pb_touch_atr",
                "use_twap_proxy",
                "use_range_rvol_proxy",
                "min_range_ratio",
                "step1_trigger_r",
                "step1_stop_r",
                "stagnation_bars",
                "stagnation_min_mfe_r",
                "max_stack",
                "stack_trail_mode",
                "flip_mgmt_override",
                "allowed_directions",
                "microstructure_class",
                "promotion_tier",
                "position_sizing_weight",
                "stake_capped_sl",
                "adverse_gap_buy_atr",
                "adverse_gap_sell_atr",
                "trail_step_r",
                "hard_tp_enforced",
                "max_spread_bps",
                "allow_weekends",
                "multiplier_override",
                "notes",
            }
            for key, value in patch.items():
                if key not in allowed_fields:
                    continue
                if key == "ma_mode":
                    value = BaselineMode(value)
                elif key == "entry_mode":
                    value = EntryMode(value)
                elif key == "trailing_mode":
                    value = TrailingMode(value)
                elif key == "exit_mode":
                    value = ExitMode(value)
                setattr(cur, key, value)
            errs = validate_preset_bounds(cur)
            if errs:
                raise ValueError("; ".join(errs))
            self._presets[preset_id] = cur
            return copy.deepcopy(cur)

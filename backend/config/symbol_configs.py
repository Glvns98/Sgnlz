"""Versioned symbol-specific configuration snapshot manager with safe rollback."""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from backend.core.enums import ValidationStatus
from backend.core.models import StrategyPreset

logger = logging.getLogger(__name__)


def _compute_checksum(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def validate_preset_bounds(p: StrategyPreset) -> list[str]:
    errs: list[str] = []
    if p.ma_len < 5 or p.ma_len > 100:
        errs.append("ma_len out of [5, 100]")
    if p.atr_len < 5 or p.atr_len > 50:
        errs.append("atr_len out of [5, 50]")
    if p.atr_mult < 0.8 or p.atr_mult > 5.0:
        errs.append("atr_mult out of [0.8, 5.0]")
    if p.pb_touch_atr < 0.05 or p.pb_touch_atr > 0.80:
        errs.append("pb_touch_atr out of [0.05, 0.80]")
    if p.min_range_ratio < 0.5 or p.min_range_ratio > 3.0:
        errs.append("min_range_ratio out of [0.5, 3.0]")
    if p.step1_trigger_r < 0.0 or p.step1_trigger_r > 2.0:
        errs.append("step1_trigger_r out of [0.0, 2.0]")
    if p.step1_stop_r < -0.95 or p.step1_stop_r > 0.0:
        errs.append("step1_stop_r out of [-0.95, 0.0]")
    if p.stagnation_bars < 0 or p.stagnation_bars > 100:
        errs.append("stagnation_bars out of [0, 100]")
    if p.max_stack < 1 or p.max_stack > 5:
        errs.append("max_stack out of [1, 5]")
    if p.stack_trail_mode not in ("INDEPENDENT", "UNIFIED"):
        errs.append("stack_trail_mode must be INDEPENDENT or UNIFIED")
    if p.max_chop < 25.0 or p.max_chop > 65.0:
        errs.append("max_chop out of [25, 65]")
    if p.min_er < 0.05 or p.min_er > 0.80:
        errs.append("min_er out of [0.05, 0.80]")
    if p.signal_cooldown_bars < 1 or p.signal_cooldown_bars > 20:
        errs.append("signal_cooldown_bars out of [1, 20]")
    if p.stop_atr_mult < 0.5 or p.stop_atr_mult > 4.0:
        errs.append("stop_atr_mult out of [0.5, 4.0]")
    if p.rr_target < 1.0 or p.rr_target > 5.0:
        errs.append("rr_target out of [1.0, 5.0]")
    if p.entry_offset_atr < 0.0 or p.entry_offset_atr > 1.5:
        errs.append("entry_offset_atr out of [0.0, 1.5]")
    if p.entry_max_wait_bars < 1 or p.entry_max_wait_bars > 10:
        errs.append("entry_max_wait_bars out of [1, 10]")
    if p.partial_pct < 0.0 or p.partial_pct > 95.0:
        errs.append("partial_pct out of [0, 95]")
    if p.execution_tf_sec <= 0 or p.htf_tf_sec < p.execution_tf_sec:
        errs.append("htf_tf_sec must be >= execution_tf_sec > 0")
    if p.allowed_directions not in ("BOTH", "BUY_ONLY", "SELL_ONLY"):
        errs.append("allowed_directions must be BOTH, BUY_ONLY, or SELL_ONLY")
    if p.promotion_tier not in ("", "TIER_A", "TIER_B", "TIER_C"):
        errs.append("promotion_tier must be '', TIER_A, TIER_B, or TIER_C")
    if p.position_sizing_weight < 0.0 or p.position_sizing_weight > 1.5:
        errs.append("position_sizing_weight out of [0.0, 1.5]")
    if p.trail_step_r < 0.1 or p.trail_step_r > 2.0:
        errs.append("trail_step_r out of [0.1, 2.0]")
    if p.max_spread_bps < 0.0:
        errs.append("max_spread_bps must be >= 0.0")
    return errs


class SymbolConfigManager:
    """Loads, validates, activates, and rolls back versioned symbol profile snapshots."""

    def __init__(
        self,
        profile_dir: str | Path = "config/symbol_profiles",
        *,
        forced_version: str | None = None,
    ) -> None:
        self.profile_dir = Path(profile_dir)
        self.active_path = self.profile_dir / "active.json"
        self.forced_version = (forced_version or "").strip() or None
        self.active_version: str = "baseline_v1"
        self.previous_version: str | None = None
        self.staged_mode: str = "baseline"
        self.loaded_overrides: dict[str, StrategyPreset] = {}
        self.load_errors: list[str] = []

    def load_active(self) -> dict[str, StrategyPreset]:
        """Load active validated overrides safely; falls back to empty dict (baseline) on any error."""
        self.loaded_overrides = {}
        self.load_errors = []
        if self.forced_version is None and not self.active_path.is_file():
            self.active_version = "baseline_v1"
            self.previous_version = None
            return {}
        try:
            if self.forced_version is not None:
                version = self.forced_version
                prev = "baseline_v1"
                self.staged_mode = "env_pinned"
            else:
                meta = json.loads(self.active_path.read_text(encoding="utf-8"))
                version = str(meta.get("active_version") or "baseline_v1")
                prev = meta.get("previous_version")
                self.staged_mode = str(meta.get("staged_mode") or "paper_validated")
            if version == "baseline_v1":
                self.active_version = "baseline_v1"
                self.previous_version = str(prev) if prev else None
                return {}
            snap_file = self.profile_dir / f"{version}.json"
            if not snap_file.is_file():
                self.load_errors.append(f"Snapshot missing: {snap_file}")
                self.active_version = "baseline_v1"
                return {}
            raw = json.loads(snap_file.read_text(encoding="utf-8"))
            schema_version = int(raw.get("schema_version") or 1)
            overrides_raw = raw.get("overrides", {})
            expected_cs = raw.get("checksum")
            if expected_cs and _compute_checksum(overrides_raw) != expected_cs:
                self.load_errors.append(f"Checksum mismatch in {snap_file.name}; falling back to baseline_v1")
                self.active_version = "baseline_v1"
                return {}
            accepted: dict[str, StrategyPreset] = {}
            for sym, cfg_dict in overrides_raw.items():
                try:
                    preset = StrategyPreset.from_dict(cfg_dict)
                except Exception as exc:
                    self.load_errors.append(f"{sym}: parse error ({exc})")
                    continue
                if schema_version >= 4 and preset.promotion_tier in ("TIER_A", "TIER_B", "TIER_C"):
                    # Independent v4 profiles load all symbols; PositionManager strictly gates TIER_A/B/C execution.
                    pass
                elif preset.validation_status != ValidationStatus.CONFIRMED:
                    self.load_errors.append(
                        f"{sym}: refused non-CONFIRMED override (status={preset.validation_status.value})"
                    )
                    continue
                b_errs = validate_preset_bounds(preset)
                if b_errs:
                    self.load_errors.append(f"{sym}: invalid bounds ({', '.join(b_errs)})")
                    continue
                accepted[sym.strip().upper()] = preset
            self.loaded_overrides = accepted
            self.active_version = version
            self.previous_version = str(prev) if prev else "baseline_v1"
            return dict(accepted)
        except Exception as exc:
            self.load_errors.append(f"Failed loading profile: {exc}")
            self.active_version = "baseline_v1"
            return {}

    def save_snapshot(
        self,
        version: str,
        overrides: dict[str, StrategyPreset],
        *,
        description: str = "",
        extra_meta: dict[str, Any] | None = None,
        schema_version: int = 1,
    ) -> Path:
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        overrides_dict = {sym.upper(): p.to_dict() for sym, p in sorted(overrides.items())}
        payload: dict[str, Any] = {
            "version": version,
            "schema_version": int(schema_version),
            "created_at": datetime.now(UTC).isoformat(),
            "description": description,
            "override_count": len(overrides_dict),
            "checksum": _compute_checksum(overrides_dict),
            "metadata": extra_meta or {},
            "overrides": overrides_dict,
        }
        dest = self.profile_dir / f"{version}.json"
        dest.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return dest

    def activate_version(
        self, version: str, *, staged_mode: str = "paper_validated"
    ) -> tuple[bool, str]:
        if version != "baseline_v1":
            snap_file = self.profile_dir / f"{version}.json"
            if not snap_file.is_file():
                return False, f"Snapshot file not found: {snap_file}"
            try:
                raw = json.loads(snap_file.read_text(encoding="utf-8"))
                overrides_raw = raw.get("overrides", {})
                if raw.get("checksum") and _compute_checksum(overrides_raw) != raw["checksum"]:
                    return False, f"Checksum verification failed for {version}"
            except Exception as exc:
                return False, f"Snapshot unreadable: {exc}"
        prev = self.active_version if self.active_version != version else self.previous_version
        meta = {
            "active_version": version,
            "previous_version": prev or "baseline_v1",
            "staged_mode": staged_mode,
            "activated_at": datetime.now(UTC).isoformat(),
        }
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self.active_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        self.load_active()
        return True, f"Activated {version} ({len(self.loaded_overrides)} confirmed overrides)"

    def rollback(self) -> tuple[bool, str]:
        target = self.previous_version or "baseline_v1"
        if target == self.active_version and target != "baseline_v1":
            target = "baseline_v1"
        return self.activate_version(target, staged_mode="rollback")

    def status_dict(self) -> dict[str, Any]:
        return {
            "profile_dir": str(self.profile_dir),
            "active_version": self.active_version,
            "previous_version": self.previous_version,
            "staged_mode": self.staged_mode,
            "confirmed_overrides_count": len(self.loaded_overrides),
            "override_symbols": sorted(self.loaded_overrides.keys()),
            "load_errors": self.load_errors,
        }

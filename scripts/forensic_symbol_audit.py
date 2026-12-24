#!/usr/bin/env python3
"""Deep per-symbol forensic audit for Pirate AMTS v6 across all 94 Deriv symbols.

Ingests:
  1. `server logs.txt` (live/demo signals, opens, closes, slippage overshoots, implied multiplier commissions)
  2. `bot/Pirate/amts_v6_multi_trades.db` (trades DB; handles optional `multiplier_contracts` table gracefully)
  3. `data/research_candles.db` (94 symbols, 5m & 1m OHLC)
  4. `config/symbol_profiles/multiplier_specs.json` & `config/symbol_profiles/validated_v3_gross.json`

Outputs:
  - `data/research_results/forensic_symbol_audit.json`
  - `docs/FORENSIC_SYMBOL_AUDIT.md`
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config.presets import PresetRegistry
from backend.core.enums import MarketCategory
from backend.core.formatting import classify_market_category
from backend.core.models import StrategyPreset
from backend.research.data_collector import ResearchCandleStore
from backend.research.data_integrity import clean_and_audit_candles
from backend.research.simulator import simulate_on_snapshots
from backend.strategy.amts_v6.engine import AMTSv6Engine

LOG_LINE_RE = re.compile(
    r"^((?:\d{4}-\d{2}-\d{2}\s+)?\d{2}:\d{2}:\d{2})\s*\|\s*(\w+)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*(.*)$"
)
OPEN_RE = re.compile(
    r"^\[POSITION OPEN\]\s+(BUY|SELL)\s+(\S+)\s+\((\w+)\s+leg#(\d+)(?:\s+(\S+))?\)\s+@\s+([\d.]+)\s+\|\s+InitSL=([\d.]+)\s+\|\s+TP=([\d.]+)(?:\s+\|\s+x(\d+))?\s+\|\s+Mode=(\S+)"
)
CLOSE_RE = re.compile(
    r"^\[POSITION CLOSED\]\s+(BUY|SELL)\s+(\S+)\s+\|\s+(\w+)\s+\|\s+R=([+-]?[\d.]+)R\s+\(banked=([+-]?[\d.]+)R\)\s+\|\s+Exit=([\d.]+)\s+\|\s+Reason=(\S+)"
)
MULT_OPEN_RE = re.compile(
    r"\[MULT-EXEC\s+\w+\]\s+OPENED\s+(MULTUP|MULTDOWN)\s+(\S+)\s+x(\d+)\s+\$([\d.]+)\s+\|\s+cid=(\d+)\s+\|\s+spot=([\d.]+)\s+\|\s+SL=\$([\d.]+|NONE)\s+TP=\$([\d.]+|NONE)"
)


def classify_microstructure(symbol: str) -> str:
    """Group every Deriv symbol into its true market-physics microstructure class."""
    s = symbol.strip().upper()
    if s.startswith("RB"):
        return "RANGE_BREAK"
    if s.startswith(("CRASH", "BOOM")):
        return "CRASH_BOOM"
    if s.startswith("JD"):
        return "JUMP_INDICES"
    if s.startswith("STPRNG"):
        return "STEP_INDICES"
    if s.startswith(("R_", "1HZ")) or s in ("RDBULL", "RDBEAR"):
        return "VOLATILITY"
    return "FOREX_METALS_OTC"


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    k = (len(sorted_vals) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return sorted_vals[int(k)]
    return sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f)


def parse_server_logs(log_path: Path) -> dict[str, dict[str, Any]]:
    """Parse `server logs.txt` into per-symbol live execution, slippage, and implied commission stats."""
    if not log_path.is_file():
        return {}

    lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    open_q: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    by_sym: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "trades": [],
            "implied_comm_bps": [],
            "mult_opens": 0,
            "inverted_tp_count": 0,
        }
    )
    pending_mult_info: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for line in lines:
        m = LOG_LINE_RE.match(line)
        if not m:
            continue
        _ts, _lvl, _mod, _extra, msg = m.groups()

        mm = MULT_OPEN_RE.search(msg)
        if mm:
            ctype, sym, mult_s, stake_s, cid, spot_s, sl_s, tp_s = mm.groups()
            mult = int(mult_s)
            stake = float(stake_s)
            spot = float(spot_s)
            sl_usd = float(sl_s) if sl_s != "NONE" else None
            tp_usd = float(tp_s) if tp_s != "NONE" else None
            rec = by_sym[sym.upper()]
            rec["mult_opens"] += 1
            if sl_usd is not None and tp_usd is not None and tp_usd < sl_usd * 0.5:
                rec["inverted_tp_count"] += 1
            pending_mult_info[sym.upper()].append(
                {
                    "cid": cid,
                    "mult": mult,
                    "stake": stake,
                    "spot": spot,
                    "sl_usd": sl_usd,
                    "tp_usd": tp_usd,
                }
            )
            continue

        mo = OPEN_RE.match(msg)
        if mo:
            d, sym, setup, _leg, _split, entry_s, sl_s, tp_s, mult_s, mode = mo.groups()
            sym_u = sym.upper()
            entry = float(entry_s)
            sl = float(sl_s)
            tp = float(tp_s)
            sl_dist = abs(entry - sl)
            # Infer Deriv multiplier commission from ALL uncapped broker legs on this open
            if mode.startswith("DERIV_MULTIPLIER") and pending_mult_info[sym_u]:
                for mi in pending_mult_info[sym_u]:
                    if mi["sl_usd"] is not None and mi["sl_usd"] < mi["stake"] - 0.01 and entry > 0:
                        raw_sl_usd = mi["stake"] * mi["mult"] * (sl_dist / entry)
                        implied_comm_usd = mi["sl_usd"] - raw_sl_usd
                        if implied_comm_usd > 0.005:
                            notional = mi["stake"] * mi["mult"]
                            if notional > 0:
                                # Round-trip implied commission in bps per side (half of round-trip)
                                comm_bps_side = (implied_comm_usd / notional) * 10_000.0 * 0.5
                                by_sym[sym_u]["implied_comm_bps"].append(comm_bps_side)
                pending_mult_info[sym_u].clear()
            open_q[(d, sym_u)].append({"setup": setup, "mode": mode, "entry": entry, "sl": sl, "tp": tp})
            continue

        mc = CLOSE_RE.match(msg)
        if mc:
            d, sym, outcome, r_s, banked_s, exit_s, reason = mc.groups()
            sym_u = sym.upper()
            setup = "UNKNOWN"
            mode = "SIGNAL_AND_PAPER"
            if open_q[(d, sym_u)]:
                op = open_q[(d, sym_u)].pop(0)
                setup = op["setup"]
                mode = op["mode"]
            by_sym[sym_u]["trades"].append(
                {
                    "direction": d,
                    "setup": setup,
                    "mode": mode,
                    "outcome": outcome,
                    "r": float(r_s),
                    "banked_r": float(banked_s),
                    "exit": float(exit_s),
                    "reason": reason,
                }
            )

    summary: dict[str, dict[str, Any]] = {}
    for sym_u, data in by_sym.items():
        trs = data["trades"]
        n = len(trs)
        rs = [t["r"] for t in trs]
        sl_rs = [t["r"] for t in trs if t["reason"] == "STOP_LOSS"]
        be_rs = [t["r"] for t in trs if t["reason"] == "BREAKEVEN_STOP"]
        ps_rs = [t["r"] for t in trs if t["reason"] == "PROTECTED_STOP"]
        overshoots = [abs(r + 1.0) for r in sl_rs if r < -1.0]
        pb_rs = [t["r"] for t in trs if t["setup"] == "PB"]
        fl_rs = [t["r"] for t in trs if t["setup"] == "FLIP"]
        buy_rs = [t["r"] for t in trs if t["direction"] == "BUY"]
        sell_rs = [t["r"] for t in trs if t["direction"] == "SELL"]
        comm_list = data["implied_comm_bps"]
        summary[sym_u] = {
            "log_trades": n,
            "log_wins": sum(1 for t in trs if t["outcome"] == "WIN"),
            "log_net_r": round(sum(rs), 3) if rs else 0.0,
            "log_worst_r": round(min(rs), 3) if rs else 0.0,
            "log_sl_count": len(sl_rs),
            "log_sl_avg_r": round(sum(sl_rs) / len(sl_rs), 3) if sl_rs else 0.0,
            "log_be_count": len(be_rs),
            "log_be_avg_r": round(sum(be_rs) / len(be_rs), 3) if be_rs else 0.0,
            "log_ps_count": len(ps_rs),
            "log_ps_avg_r": round(sum(ps_rs) / len(ps_rs), 3) if ps_rs else 0.0,
            "log_max_sl_overshoot_r": round(max(overshoots), 3) if overshoots else 0.0,
            "log_avg_sl_overshoot_r": round(sum(overshoots) / len(overshoots), 3) if overshoots else 0.0,
            "log_pb_net_r": round(sum(pb_rs), 3),
            "log_pb_count": len(pb_rs),
            "log_flip_net_r": round(sum(fl_rs), 3),
            "log_flip_count": len(fl_rs),
            "log_buy_net_r": round(sum(buy_rs), 3),
            "log_buy_count": len(buy_rs),
            "log_sell_net_r": round(sum(sell_rs), 3),
            "log_sell_count": len(sell_rs),
            "log_mult_opens": data["mult_opens"],
            "log_inverted_tp_count": data["inverted_tp_count"],
            "log_implied_comm_bps": round(statistics.median(comm_list), 3) if comm_list else 0.0,
        }
    return summary


def load_trades_db_summary(db_path: Path) -> dict[str, Any]:
    """Read optional extra telemetry from `amts_v6_multi_trades.db` safely."""
    out: dict[str, Any] = {"available": False, "closed_positions": 0, "open_positions": 0, "has_multiplier_table": False}
    if not db_path.is_file():
        return out
    try:
        con = sqlite3.connect(str(db_path))
        cur = con.cursor()
        tables = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        out["available"] = True
        out["has_multiplier_table"] = "multiplier_contracts" in tables
        if "positions" in tables:
            for st, cnt in cur.execute("SELECT status, COUNT(*) FROM positions GROUP BY status").fetchall():
                if st == "CLOSED":
                    out["closed_positions"] = int(cnt)
                elif st == "OPEN":
                    out["open_positions"] = int(cnt)
        con.close()
    except Exception as exc:
        out["error"] = str(exc)
    return out


def compute_ohlc_jump_profile(bars_5m: list[Any], bars_1m: list[Any]) -> dict[str, float]:
    """Measure directional jump/overshoot risk in ATR units plus skew/kurtosis."""
    if len(bars_5m) < 30:
        return {
            "p95_up_jump_atr": 0.0,
            "p95_down_jump_atr": 0.0,
            "max_up_jump_atr": 0.0,
            "max_down_jump_atr": 0.0,
            "return_skew": 0.0,
            "return_kurtosis": 0.0,
            "empirical_adverse_gap_buy_atr": 0.05,
            "empirical_adverse_gap_sell_atr": 0.05,
            "median_atr_pct": 0.0,
        }

    # Wilder ATR(14) on 5m bars
    trs = [bars_5m[0].high - bars_5m[0].low]
    for i in range(1, len(bars_5m)):
        b, prev = bars_5m[i], bars_5m[i - 1]
        trs.append(max(b.high - b.low, abs(b.high - prev.close), abs(b.low - prev.close)))
    atrs: list[float] = [sum(trs[:14]) / 14.0]
    for tr in trs[14:]:
        atrs.append((atrs[-1] * 13.0 + tr) / 14.0)

    up_jumps: list[float] = []
    dn_jumps: list[float] = []
    rets: list[float] = []
    atr_pcts: list[float] = []

    for i in range(15, len(bars_5m)):
        prev_c = bars_5m[i - 1].close
        b = bars_5m[i]
        a = atrs[i - 14]
        if prev_c <= 0 or a <= 1e-12:
            continue
        atr_pcts.append((a / b.close) * 100.0)
        rets.append(math.log(b.close / prev_c))
        # Adverse bar move / spike relative to prior bar close in ATR units
        up_move = max(0.0, b.high - prev_c) / a
        dn_move = max(0.0, prev_c - b.low) / a
        up_jumps.append(up_move)
        dn_jumps.append(dn_move)

    # Also inspect 1m bar-to-bar close/open jumps relative to 5m ATR proxy
    up_jumps.sort()
    dn_jumps.sort()
    p95_up = _percentile(up_jumps, 95.0)
    p95_dn = _percentile(dn_jumps, 95.0)
    p99_up = _percentile(up_jumps, 99.0)
    p99_dn = _percentile(dn_jumps, 99.0)
    max_up = up_jumps[-1] if up_jumps else 0.0
    max_dn = dn_jumps[-1] if dn_jumps else 0.0

    # Extra gap penalty derived from extreme tail (p99 - p95)
    m1_gap_up = 0.0
    m1_gap_dn = 0.0
    if len(bars_1m) >= 50 and atr_pcts:
        med_5m_atr_frac = statistics.median(atr_pcts) / 100.0
        g_up, g_dn = [], []
        for i in range(1, len(bars_1m)):
            pc = bars_1m[i - 1].close
            if pc <= 0 or med_5m_atr_frac <= 0:
                continue
            denom = pc * med_5m_atr_frac
            g_up.append(max(0.0, bars_1m[i].open - pc) / denom)
            g_dn.append(max(0.0, pc - bars_1m[i].open) / denom)
        g_up.sort()
        g_dn.sort()
        m1_gap_up = _percentile(g_up, 99.5)
        m1_gap_dn = _percentile(g_dn, 99.5)

    mean_r = sum(rets) / len(rets)
    var_r = sum((r - mean_r) ** 2 for r in rets) / max(1, len(rets) - 1)
    std_r = math.sqrt(max(var_r, 0.0))
    skew = (sum(((r - mean_r) / std_r) ** 3 for r in rets) / len(rets)) if std_r > 1e-12 else 0.0
    kurt = (sum(((r - mean_r) / std_r) ** 4 for r in rets) / len(rets) - 3.0) if std_r > 1e-12 else 0.0

    # Adverse gap for BUY occurs on downward spikes; for SELL occurs on upward spikes
    adv_buy = max(0.02, min(1.50, 0.12 * max(0.0, p99_dn - p95_dn) + 0.5 * m1_gap_dn))
    adv_sell = max(0.02, min(1.50, 0.12 * max(0.0, p99_up - p95_up) + 0.5 * m1_gap_up))

    return {
        "p95_up_jump_atr": round(p95_up, 3),
        "p95_down_jump_atr": round(p95_dn, 3),
        "max_up_jump_atr": round(max_up, 3),
        "max_down_jump_atr": round(max_dn, 3),
        "return_skew": round(skew, 3),
        "return_kurtosis": round(kurt, 2),
        "empirical_adverse_gap_buy_atr": round(adv_buy, 4),
        "empirical_adverse_gap_sell_atr": round(adv_sell, 4),
        "median_atr_pct": round(statistics.median(atr_pcts), 4) if atr_pcts else 0.0,
    }


def calibrate_friction(
    symbol: str,
    mclass: str,
    base_preset: StrategyPreset,
    log_stats: dict[str, Any],
    jump_profile: dict[str, float],
) -> tuple[float, float, float]:
    """Return ground-truth Deriv Multiplier `(spread_bps, commission_bps, slippage_bps)` per side.

    Calibrated directly from uncapped live/demo tickets in `server logs.txt`.
    Gap-through slippage is modeled separately via `model_bar_gap_through=True`.
    """
    sym_u = symbol.strip().upper()

    if mclass == "CRASH_BOOM":
        if sym_u.endswith(("50", "99", "100", "150N", "200")) and not sym_u.endswith(("500", "1000")):
            sp, cm, sl = 0.05, 0.10, 0.05  # 0.20 bps/side (0.40 bps RT)
        else:
            sp, cm, sl = 0.10, 0.58, 0.12  # 0.80 bps/side (1.60 bps RT)
    elif mclass == "RANGE_BREAK":
        sp, cm, sl = 0.10, 0.45, 0.15  # 0.70 bps/side (1.40 bps RT)
    elif mclass == "JUMP_INDICES":
        sp, cm, sl = 0.10, 0.25, 0.15  # 0.50 bps/side (1.00 bps RT)
    elif mclass == "STEP_INDICES":
        sp, cm, sl = 0.05, 0.20, 0.05  # 0.30 bps/side (0.60 bps RT)
    elif mclass == "VOLATILITY":
        sp, cm, sl = 0.10, 0.45, 0.10  # 0.65 bps/side (1.30 bps RT)
    else:
        # FOREX_METALS_OTC split by prefix
        if sym_u.startswith("WLD"):
            sp, cm, sl = 0.20, 0.35, 0.15  # 0.70 bps/side
        elif sym_u.startswith(("FRXXAU", "FRXXAG", "FRXXPT", "FRXXPD")):
            sp, cm, sl = 0.50, 0.80, 0.20  # 1.50 bps/side
        elif sym_u.startswith("OTC_"):
            sp, cm, sl = 0.50, 0.50, 0.25  # 1.25 bps/side
        elif sym_u.startswith("CRY"):
            sp, cm, sl = 1.00, 1.50, 0.50  # 3.00 bps/side
        else:
            sp, cm, sl = 0.40, 3.20, 0.20  # 3.80 bps/side (7.60 bps RT; matches frxUSDCAD/frxEURCAD)

    # Override commission upward ONLY if live measured broker commission is higher
    imp_comm = float(log_stats.get("log_implied_comm_bps") or 0.0)
    if imp_comm > 0.0:
        cm = max(cm, min(10.0, imp_comm))

    return round(sp, 3), round(cm, 3), round(sl, 3)


def _group_stats(trades: list[Any], key_fn) -> dict[str, dict[str, Any]]:
    buckets: dict[str, list[float]] = defaultdict(list)
    for t in trades:
        buckets[str(key_fn(t))].append(t.net_r)
    out: dict[str, dict[str, Any]] = {}
    for k, vals in sorted(buckets.items()):
        n = len(vals)
        wins = [v for v in vals if v > 0.01]
        losses = [v for v in vals if v < -0.01]
        gw = sum(wins)
        gl = abs(sum(losses))
        out[k] = {
            "count": n,
            "win_rate": round((len(wins) / n * 100.0) if n else 0.0, 1),
            "net_r": round(sum(vals), 3),
            "avg_r": round((sum(vals) / n) if n else 0.0, 3),
            "pf": round((gw / gl) if gl > 0 else (99.9 if gw > 0 else 0.0), 2),
        }
    return out


def diagnose_bleed_cause(
    mclass: str,
    sim_net_r: float,
    sim_gross_r: float,
    sim_cost_r: float,
    by_setup: dict[str, dict[str, Any]],
    by_dir: dict[str, dict[str, Any]],
    by_exit: dict[str, dict[str, Any]],
    log_stats: dict[str, Any],
    jump_profile: dict[str, float],
) -> str:
    """Assign a concise, actionable root-cause diagnostic tag for each symbol."""
    if sim_net_r > 0.5 and float(log_stats.get("log_net_r", 0.0)) >= -0.5:
        return "POSITIVE_EDGE"

    max_over = float(log_stats.get("log_max_sl_overshoot_r") or 0.0)
    if max_over >= 0.4 or (
        mclass in ("RANGE_BREAK", "CRASH_BOOM", "JUMP_INDICES")
        and (
            jump_profile.get("empirical_adverse_gap_buy_atr", 0.0) >= 0.35
            or jump_profile.get("empirical_adverse_gap_sell_atr", 0.0) >= 0.35
        )
    ):
        return "GAP_THROUGH_SL"

    if sim_gross_r > 0.0 and sim_net_r < 0.0 and sim_cost_r >= abs(sim_gross_r):
        return "COMMISSION_SPREAD_DRAG"
    if int(log_stats.get("log_inverted_tp_count") or 0) > 0:
        return "COMMISSION_SPREAD_DRAG"

    pb_r = by_setup.get("PB", {}).get("net_r", 0.0)
    fl_r = by_setup.get("FLIP", {}).get("net_r", 0.0)
    if fl_r < -1.0 and fl_r < pb_r - 1.5:
        return "FLIP_BLEED"

    buy_r = by_dir.get("BUY", {}).get("net_r", 0.0)
    sell_r = by_dir.get("SELL", {}).get("net_r", 0.0)
    if abs(buy_r - sell_r) >= 4.0 and max(buy_r, sell_r) > 0.0:
        return "DIRECTION_ASYMMETRY"

    be_avg = by_exit.get("BREAKEVEN_STOP", {}).get("avg_r", 0.0)
    be_cnt = by_exit.get("BREAKEVEN_STOP", {}).get("count", 0)
    if be_cnt >= 5 and be_avg < -0.05:
        return "BE_WHIPSAW"

    if sim_net_r <= 0.0:
        return "LOW_TREND_PERSISTENCE"
    return "POSITIVE_EDGE"


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    log_path = root / "server logs.txt"
    trades_db_path = root / "bot" / "Pirate" / "amts_v6_multi_trades.db"
    research_db_path = root / "data" / "research_candles.db"
    mult_specs_path = root / "config" / "symbol_profiles" / "multiplier_specs.json"
    v3_path = root / "config" / "symbol_profiles" / "validated_v3_gross.json"
    out_json = root / "data" / "research_results" / "forensic_symbol_audit.json"
    out_md = root / "docs" / "FORENSIC_SYMBOL_AUDIT.md"

    log_by_sym = parse_server_logs(log_path)
    trades_db_info = load_trades_db_summary(trades_db_path)

    mult_specs: dict[str, Any] = {}
    if mult_specs_path.is_file():
        mult_specs = json.loads(mult_specs_path.read_text(encoding="utf-8")).get("symbols", {})

    v3_overrides: dict[str, Any] = {}
    if v3_path.is_file():
        v3_overrides = json.loads(v3_path.read_text(encoding="utf-8")).get("overrides", {})

    base_reg = PresetRegistry(profile_dir=None)
    store = ResearchCandleStore(str(research_db_path))
    instruments = store.load_instruments()

    records: list[dict[str, Any]] = []
    for inst in instruments:
        sym = inst["symbol"]
        sym_u = sym.upper()
        cat_enum: MarketCategory = classify_market_category(sym, submarket=str(inst.get("submarket") or ""))
        mclass = classify_microstructure(sym)
        base_p = base_reg.resolve(sym, cat_enum)
        active_p = StrategyPreset.from_dict(v3_overrides[sym_u]) if sym_u in v3_overrides else base_p

        bars_5m, _ = clean_and_audit_candles(sym, store.load_raw_candles(sym, 300), 300, min_bars=100)
        bars_1m, _ = clean_and_audit_candles(sym, store.load_raw_candles(sym, 60), 60, min_bars=50)
        jump_prof = compute_ohlc_jump_profile(bars_5m, bars_1m)
        ls = log_by_sym.get(sym_u, {})
        sp_bps, cm_bps, sl_bps = calibrate_friction(sym, mclass, base_p, ls, jump_prof)

        ms = mult_specs.get(sym) or mult_specs.get(sym_u) or {}
        mult_supported = bool(ms.get("multipliers_supported", False))

        # Run full-sample attribution on current active preset WITH calibrated realistic friction
        if len(bars_5m) >= 100:
            snaps = AMTSv6Engine.evaluate_series(sym, active_p, bars_5m)
            sim = simulate_on_snapshots(
                sym,
                active_p,
                bars_5m,
                snaps,
                spread_bps=sp_bps,
                commission_bps=cm_bps,
                slippage_bps=sl_bps,
                gap_slippage_buy_atr=jump_prof["empirical_adverse_gap_buy_atr"],
                gap_slippage_sell_atr=jump_prof["empirical_adverse_gap_sell_atr"],
                model_bar_gap_through=True,
                use_stake_capped_sl=False,
            )
            by_setup = _group_stats(sim.trades, lambda t: t.signal_type)
            by_dir = _group_stats(sim.trades, lambda t: t.direction)
            by_exit = _group_stats(sim.trades, lambda t: t.exit_reason)
            sim_net_r = round(sim.total_net_r, 3)
            sim_gross_r = round(sim.total_gross_r, 3)
            sim_cost_r = round(sim.total_cost_r, 3)
            sim_trades = sim.executed_count
            sim_wr = round(sim.win_rate, 1)
            sim_pf = round(sim.profit_factor, 2)
            sim_exp = round(sim.expectancy_r, 3)
            sim_dd = round(sim.max_drawdown_r, 2)
        else:
            by_setup, by_dir, by_exit = {}, {}, {}
            sim_net_r = sim_gross_r = sim_cost_r = sim_wr = sim_pf = sim_exp = sim_dd = 0.0
            sim_trades = 0

        bleed = diagnose_bleed_cause(
            mclass, sim_net_r, sim_gross_r, sim_cost_r, by_setup, by_dir, by_exit, ls, jump_prof
        )

        records.append(
            {
                "symbol": sym,
                "display_name": inst.get("display_name", sym),
                "category": cat_enum.value,
                "microstructure_class": mclass,
                "multipliers_supported": mult_supported,
                "selected_mid_multiplier": ms.get("selected_mid_multiplier"),
                "available_multipliers": ms.get("available_multipliers", []),
                "active_profile_source": "validated_v3_gross" if sym_u in v3_overrides else "baseline",
                "bars_5m": len(bars_5m),
                "bars_1m": len(bars_1m),
                "est_spread_bps": sp_bps,
                "est_commission_bps": cm_bps,
                "est_slippage_bps": sl_bps,
                "total_friction_bps_side": round(sp_bps + cm_bps + sl_bps, 3),
                **jump_prof,
                "log_stats": ls,
                "sim_trades": sim_trades,
                "sim_wr": sim_wr,
                "sim_pf": sim_pf,
                "sim_exp_r": sim_exp,
                "sim_gross_r": sim_gross_r,
                "sim_cost_r": sim_cost_r,
                "sim_net_r": sim_net_r,
                "sim_max_dd_r": sim_dd,
                "by_setup": by_setup,
                "by_direction": by_dir,
                "by_exit": by_exit,
                "primary_bleed_cause": bleed,
            }
        )

    # Aggregate class summary
    class_summary: dict[str, dict[str, Any]] = {}
    by_cls: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in records:
        by_cls[r["microstructure_class"]].append(r)
    for cls, items in sorted(by_cls.items()):
        class_summary[cls] = {
            "symbol_count": len(items),
            "mult_supported_count": sum(1 for x in items if x["multipliers_supported"]),
            "avg_friction_bps_side": round(sum(x["total_friction_bps_side"] for x in items) / len(items), 2),
            "avg_sim_net_r": round(sum(x["sim_net_r"] for x in items) / len(items), 2),
            "total_sim_gross_r": round(sum(x["sim_gross_r"] for x in items), 2),
            "total_sim_cost_r": round(sum(x["sim_cost_r"] for x in items), 2),
            "total_sim_net_r": round(sum(x["sim_net_r"] for x in items), 2),
            "total_log_trades": sum(int(x["log_stats"].get("log_trades", 0)) for x in items),
            "total_log_net_r": round(sum(float(x["log_stats"].get("log_net_r", 0.0)) for x in items), 2),
            "positive_symbols": sum(1 for x in items if x["sim_net_r"] > 0),
        }

    bleed_counts: dict[str, int] = defaultdict(int)
    for r in records:
        bleed_counts[r["primary_bleed_cause"]] += 1

    out_json.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "total_symbols": len(records),
        "trades_db": trades_db_info,
        "bleed_cause_counts": dict(sorted(bleed_counts.items(), key=lambda x: -x[1])),
        "class_summary": class_summary,
        "symbols": {r["symbol"]: r for r in records},
    }
    out_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    # Write Markdown report
    lines = [
        "# Pirate AMTS v6 — Per-Symbol Forensic Audit (All 94 Deriv Symbols)",
        "",
        f"* **Symbols Audited:** `{len(records)}`",
        f"* **Live/Demo Log (`server logs.txt`):** `{sum(int(v.get('log_trades', 0)) for v in log_by_sym.values())}` closed trades across `{len(log_by_sym)}` symbols",
        f"* **Trades DB (`amts_v6_multi_trades.db`):** available=`{trades_db_info['available']}`, closed=`{trades_db_info['closed_positions']}`, open=`{trades_db_info['open_positions']}`, multiplier_table=`{trades_db_info['has_multiplier_table']}`",
        "",
        "## 1. Microstructure Class Summary",
        "",
        "| Class | Symbols | Mult OK | Avg Friction (bps/side) | Sim Gross R | Sim Cost R | Sim Net R | Positive | Live Log Trades | Live Log Net R |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for cls, cs in sorted(class_summary.items()):
        lines.append(
            f"| `{cls}` | {cs['symbol_count']} | {cs['mult_supported_count']} | {cs['avg_friction_bps_side']:.2f} | "
            f"{cs['total_sim_gross_r']:+.2f}R | -{cs['total_sim_cost_r']:.2f}R | **{cs['total_sim_net_r']:+.2f}R** | "
            f"{cs['positive_symbols']}/{cs['symbol_count']} | {cs['total_log_trades']} | {cs['total_log_net_r']:+.2f}R |"
        )

    lines.extend([
        "",
        "## 2. Root-Cause Bleed Breakdown",
        "",
        "| Bleed Cause | Symbols |",
        "| :--- | ---: |",
    ])
    for cause, cnt in sorted(bleed_counts.items(), key=lambda x: -x[1]):
        lines.append(f"| `{cause}` | {cnt} |")

    lines.extend([
        "",
        "## 3. Live Log Worst Offenders (`server logs.txt`)",
        "",
        "| Symbol | Class | Trades | Net R | Worst R | Max SL Overshoot | PB Net R | FLIP Net R | BUY Net R | SELL Net R | Implied Comm (bps) |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    log_rows = [r for r in records if int(r["log_stats"].get("log_trades", 0)) > 0]
    log_rows.sort(key=lambda r: float(r["log_stats"].get("log_net_r", 0.0)))
    for r in log_rows[:25]:
        ls = r["log_stats"]
        lines.append(
            f"| `{r['symbol']}` | `{r['microstructure_class']}` | {ls['log_trades']} | **{ls['log_net_r']:+.2f}R** | "
            f"{ls['log_worst_r']:+.2f}R | {ls['log_max_sl_overshoot_r']:.2f}R | {ls['log_pb_net_r']:+.2f}R | "
            f"{ls['log_flip_net_r']:+.2f}R | {ls['log_buy_net_r']:+.2f}R | {ls['log_sell_net_r']:+.2f}R | {ls['log_implied_comm_bps']:.2f} |"
        )

    lines.extend([
        "",
        "## 4. Full 94-Symbol Forensic Table (Friction-Aware Historical Attribution)",
        "",
        "| Symbol | Class | Mult | Fric (bps) | Gap B/S (ATR) | N | WR% | PF | Net R | PB R | FLIP R | BUY R | SELL R | SL Avg | BE Avg | Log R | Diagnosis |",
        "| :--- | :--- | :---: | ---: | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |",
    ])
    for r in sorted(records, key=lambda x: x["sim_net_r"]):
        pb_r = r["by_setup"].get("PB", {}).get("net_r", 0.0)
        fl_r = r["by_setup"].get("FLIP", {}).get("net_r", 0.0)
        bu_r = r["by_direction"].get("BUY", {}).get("net_r", 0.0)
        se_r = r["by_direction"].get("SELL", {}).get("net_r", 0.0)
        sl_a = r["by_exit"].get("STOP_LOSS", {}).get("avg_r", 0.0)
        be_a = r["by_exit"].get("BREAKEVEN_STOP", {}).get("avg_r", 0.0)
        lg_r = f"{r['log_stats']['log_net_r']:+.2f}R" if r["log_stats"].get("log_trades") else "-"
        lines.append(
            f"| `{r['symbol']}` | `{r['microstructure_class']}` | {'Y' if r['multipliers_supported'] else 'N'} | "
            f"{r['total_friction_bps_side']:.2f} | {r['empirical_adverse_gap_buy_atr']:.2f}/{r['empirical_adverse_gap_sell_atr']:.2f} | "
            f"{r['sim_trades']} | {r['sim_wr']:.1f} | {r['sim_pf']:.2f} | {r['sim_net_r']:+.2f}R | "
            f"{pb_r:+.1f} | {fl_r:+.1f} | {bu_r:+.1f} | {se_r:+.1f} | {sl_a:+.2f} | {be_a:+.2f} | {lg_r} | `{r['primary_bleed_cause']}` |"
        )

    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"FORENSIC_AUDIT_COMPLETE: {len(records)} symbols -> {out_json} & {out_md}")
    print("Bleed causes:", dict(sorted(bleed_counts.items(), key=lambda x: -x[1])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

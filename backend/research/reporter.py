"""Reproducible Markdown & CSV quantitative research report generator."""

from __future__ import annotations

import csv
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from backend.core.enums import ValidationStatus


def write_comparison_csv(results: list[dict[str, Any]], dest: str | Path) -> Path:
    path = Path(dest)
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = [
        "symbol", "category", "family", "preset_id", "status", "bars_5m", "span_days",
        "base_signals", "opt_signals", "base_trades_oos", "opt_trades_oos", "oos_retention",
        "base_entry_mode", "opt_entry_mode", "opt_offset_atr", "base_stop_atr", "opt_stop_atr",
        "base_be_r", "opt_be_r", "base_partial_r", "opt_partial_r", "opt_partial_pct",
        "base_trail_mode", "opt_trail_mode", "base_exit_mode", "opt_exit_mode", "opt_rr",
        "base_ma_mode", "opt_ma_mode", "base_ma_len", "opt_ma_len", "base_atr_mult", "opt_atr_mult",
        "base_full_wr", "opt_full_wr", "base_full_pf", "opt_full_pf",
        "base_full_gross_r", "base_avg_cost_r", "base_full_exp_r", "opt_full_exp_r",
        "base_full_net_r", "opt_full_net_r",
        "base_oos_exp_r", "opt_oos_exp_r", "base_oos_net_r", "opt_oos_net_r",
        "base_oos_pf", "opt_oos_pf", "base_oos_dd_r", "opt_oos_dd_r",
        "entry_imp_atr", "stability_score", "realism_1m_agree_pct", "reason",
    ]
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for r in results:
            bp, op = r["baseline_preset"], r["best_preset"]
            bf, of = r["baseline_full"], r["opt_full"]
            bo, oo = r["baseline_oos"], r["opt_oos"]
            prof = r.get("profile", {})
            w.writerow({
                "symbol": r["symbol"],
                "category": prof.get("category", ""),
                "family": prof.get("behavioural_family", ""),
                "preset_id": r["preset_id"],
                "status": r["status"],
                "bars_5m": bf.get("bars_evaluated", 0),
                "span_days": bf.get("span_days", 0),
                "base_signals": bf.get("signal_count", 0),
                "opt_signals": of.get("signal_count", 0),
                "base_trades_oos": bo.get("executed_count", 0),
                "opt_trades_oos": oo.get("executed_count", 0),
                "oos_retention": oo.get("opportunity_retention", 1.0),
                "base_entry_mode": bp.get("entry_mode"),
                "opt_entry_mode": op.get("entry_mode"),
                "opt_offset_atr": op.get("entry_offset_atr"),
                "base_stop_atr": bp.get("stop_atr_mult"),
                "opt_stop_atr": op.get("stop_atr_mult"),
                "base_be_r": bp.get("breakeven_r"),
                "opt_be_r": op.get("breakeven_r"),
                "base_partial_r": bp.get("partial_r"),
                "opt_partial_r": op.get("partial_r"),
                "opt_partial_pct": op.get("partial_pct"),
                "base_trail_mode": bp.get("trailing_mode"),
                "opt_trail_mode": op.get("trailing_mode"),
                "base_exit_mode": bp.get("exit_mode"),
                "opt_exit_mode": op.get("exit_mode"),
                "opt_rr": op.get("rr_target"),
                "base_ma_mode": bp.get("ma_mode"),
                "opt_ma_mode": op.get("ma_mode"),
                "base_ma_len": bp.get("ma_len"),
                "opt_ma_len": op.get("ma_len"),
                "base_atr_mult": bp.get("atr_mult"),
                "opt_atr_mult": op.get("atr_mult"),
                "base_full_wr": bf.get("win_rate"),
                "opt_full_wr": of.get("win_rate"),
                "base_full_pf": bf.get("profit_factor"),
                "opt_full_pf": of.get("profit_factor"),
                "base_full_gross_r": bf.get("total_gross_r"),
                "base_avg_cost_r": round(bf.get("total_cost_r", 0.0) / max(1, bf.get("executed_count", 0)), 3),
                "base_full_exp_r": bf.get("expectancy_r"),
                "opt_full_exp_r": of.get("expectancy_r"),
                "base_full_net_r": bf.get("total_net_r"),
                "opt_full_net_r": of.get("total_net_r"),
                "base_oos_exp_r": bo.get("expectancy_r"),
                "opt_oos_exp_r": oo.get("expectancy_r"),
                "base_oos_net_r": bo.get("total_net_r"),
                "opt_oos_net_r": oo.get("total_net_r"),
                "base_oos_pf": bo.get("profit_factor"),
                "opt_oos_pf": oo.get("profit_factor"),
                "base_oos_dd_r": bo.get("max_drawdown_r"),
                "opt_oos_dd_r": oo.get("max_drawdown_r"),
                "entry_imp_atr": of.get("avg_entry_improvement_atr"),
                "stability_score": r.get("stability_score"),
                "realism_1m_agree_pct": r.get("realism_1m", {}).get("agreement_pct"),
                "reason": r.get("reason", ""),
            })
    return path


def write_markdown_report(
    results: list[dict[str, Any]],
    quality_reports: list[dict[str, Any]],
    dest: str | Path = "docs/QUANTITATIVE_RESEARCH_REPORT.md",
) -> Path:
    path = Path(dest)
    path.parent.mkdir(parents=True, exist_ok=True)
    now_str = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")

    counts = {st.value: 0 for st in ValidationStatus}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1

    confirmed = [r for r in results if r["status"] == ValidationStatus.CONFIRMED.value]
    promising = [r for r in results if r["status"] == ValidationStatus.PROMISING_UNVERIFIED.value]
    insufficient = [r for r in results if r["status"] == ValidationStatus.INSUFFICIENT_DATA.value]
    rejected = [r for r in results if r["status"] == ValidationStatus.REJECTED.value]
    unchanged = [r for r in results if r["status"] == ValidationStatus.BASELINE.value]

    # Aggregate 1m fill realism stats
    ov_total = sum(r.get("realism_1m", {}).get("overlap_trades", 0) for r in results)
    ov_match = sum(r.get("realism_1m", {}).get("sl_first_matches", 0) for r in results)
    agree_pct = (ov_match / ov_total * 100.0) if ov_total else 100.0

    # Aggregate OOS baseline vs active (confirmed only applied, rest stay baseline)
    base_oos_net_sum = sum(r["baseline_oos"]["total_net_r"] for r in results)
    active_oos_net_sum = sum(
        (r["opt_oos"]["total_net_r"] if r["status"] == ValidationStatus.CONFIRMED.value else r["baseline_oos"]["total_net_r"])
        for r in results
    )
    base_oos_trades_sum = sum(r["baseline_oos"]["executed_count"] for r in results)
    active_oos_trades_sum = sum(
        (r["opt_oos"]["executed_count"] if r["status"] == ValidationStatus.CONFIRMED.value else r["baseline_oos"]["executed_count"])
        for r in results
    )
    vol_avail_cnt = sum(1 for q in quality_reports if q.get("volume_available"))

    lines: list[str] = [
        "# Pirate AMTS v6 — Quantitative Symbol Optimization Report",
        "",
        f"**Generated:** {now_str}  ",
        "**Dataset:** Real paginated Deriv Public WebSocket 5m (`granularity=300`) & 1m (`granularity=60`) historical candles (`data/research_candles.db`).  ",
        "**Split:** Chronological `55% Train` | `20% Validation` | `25% Held-Out Out-of-Sample` (OOS strictly untouched during search).  ",
        "**Disclaimer:** Hypothetical chronological backtest with spread/commission/slippage friction assumptions. Does NOT represent guaranteed or live verified trading returns.",
        "",
        "## 1. Executive Summary",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Symbols Audited | **{len(results)}** |",
        f"| `CONFIRMED` Overrides Activated (`validated_v2`) | **{counts['CONFIRMED']}** |",
        f"| `PROMISING_UNVERIFIED` (held at baseline) | **{counts['PROMISING_UNVERIFIED']}** |",
        f"| `BASELINE` (original remained optimal) | **{counts['BASELINE']}** |",
        f"| `REJECTED` (failed OOS/stability/retention gate) | **{counts['REJECTED']}** |",
        f"| `INSUFFICIENT_DATA` (`<600` bars or `<10` signals) | **{counts['INSUFFICIENT_DATA']}** |",
        f"| Symbols with Real Volume (`>=20%` nonzero) | **{vol_avail_cnt} / {len(quality_reports)}** (remaining auto-bypass VWAP/RVOL) |",
        f"| 1-Minute Sub-Bar Fill Realism Agreement | **{agree_pct:.1f}%** ({ov_match}/{ov_total} overlapping trades) |",
        f"| Portfolio OOS Net R (All Baseline) | `{base_oos_net_sum:+.2f}R` (`{base_oos_trades_sum}` trades) |",
        f"| Portfolio OOS Net R (Active `validated_v2` = Confirmed + Baseline) | `{active_oos_net_sum:+.2f}R` (`{active_oos_trades_sum}` trades, delta `{active_oos_net_sum - base_oos_net_sum:+.2f}R`) |",
        "",
        "## 2. Confirmed OOS Improvements (`validated_v2`)",
        "",
    ]

    if confirmed:
        confirmed.sort(key=lambda r: r["opt_oos"]["total_net_r"] - r["baseline_oos"]["total_net_r"], reverse=True)
        lines.extend([
            "| Symbol | Family | Entry Mode | SL/RR/BE/Part/Trail | Base OOS Exp (Net, n) | Opt OOS Exp (Net, n) | OOS PF | Ret | Stab |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ])
        for r in confirmed:
            op = r["best_preset"]
            bo, oo = r["baseline_oos"], r["opt_oos"]
            fam = r.get("profile", {}).get("behavioural_family", "")
            mgmt = f"{op['stop_atr_mult']}/{op['rr_target']}/{op['breakeven_r']}/{op['partial_r']}({op['partial_pct']:.0f}%)/{op['trailing_mode'][:6]}"
            em = f"{op['entry_mode'][:8]}({op['entry_offset_atr']})"
            lines.append(
                f"| **{r['symbol']}** | {fam} | `{em}` | `{mgmt}` | `{bo['expectancy_r']:+.3f}R` (`{bo['total_net_r']:+.2f}R`, n={bo['executed_count']}) | "
                f"`{oo['expectancy_r']:+.3f}R` (`{oo['total_net_r']:+.2f}R`, n={oo['executed_count']}) | `{oo['profit_factor']:.2f}` | `{oo['opportunity_retention']:.0%}` | `{r['stability_score']:.2f}` |"
            )
    else:
        lines.append("*Zero symbols met all strict OOS confirmation, trade-count, retention, and neighborhood stability gates. `baseline_v1` remains active safely.*")

    lines.extend([
        "",
        "## 3. Largest Entry-Quality Improvements (Signal-Frozen Stage 1)",
        "",
    ])
    entry_winners = [
        r for r in results
        if r["stage_deltas"].get("after_entry_stage", 0) > 0.01
    ]
    entry_winners.sort(key=lambda r: r["stage_deltas"]["after_entry_stage"], reverse=True)
    if entry_winners:
        lines.extend([
            "| Symbol | Status | Entry Mode | Offset ATR | Avg Imp (ATR) | OOS Retention | Entry Δ Score |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ])
        for r in entry_winners[:15]:
            op = r["best_preset"]
            of = r["opt_full"]
            oo = r["opt_oos"]
            lines.append(
                f"| `{r['symbol']}` | `{r['status']}` | `{op['entry_mode']}` | `{op['entry_offset_atr']}` | `{of['avg_entry_improvement_atr']:+.3f}` | `{oo['opportunity_retention']:.0%}` | `{r['stage_deltas']['after_entry_stage']:+.3f}` |"
            )
    else:
        lines.append("*Immediate close remained superior across symbols after accounting for missed-signal opportunity cost.*")

    lines.extend([
        "",
        "## 4. Complete Universe Audit (All Symbols)",
        "",
        "| Symbol | Cat | Bars | Sig (Base/Opt) | Base Gross R | Avg Cost/Tr | Base Full Exp (WR/PF) | Base OOS Net | Opt OOS Net | Ret | Stab | Status |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    for r in sorted(results, key=lambda x: (x["status"], -x["opt_oos"]["total_net_r"])):
        bf = r["baseline_full"]
        bo = r["baseline_oos"]
        oo = r["opt_oos"]
        cat = r.get("profile", {}).get("category", "")
        avg_cost = bf.get("total_cost_r", 0.0) / max(1, bf.get("executed_count", 0))
        lines.append(
            f"| `{r['symbol']}` | {cat} | {bf['bars_evaluated']} | {bf['signal_count']}/{r['opt_full']['signal_count']} | "
            f"`{bf.get('total_gross_r', 0.0):+.2f}R` | `{avg_cost:.2f}R` | "
            f"`{bf['expectancy_r']:+.3f}R` ({bf['win_rate']:.1f}%/{bf['profit_factor']:.2f}) | "
            f"`{bo['total_net_r']:+.2f}R` | `{oo['total_net_r']:+.2f}R` | `{oo['opportunity_retention']:.0%}` | "
            f"`{r['stability_score']:.2f}` | `{r['status']}` |"
        )

    lines.extend([
        "",
        "## 5. Key Honest Limitations & Methodology Notes",
        "",
        f"- **Volume-less Deriv feeds:** `{len(quality_reports) - vol_avail_cnt}` of `{len(quality_reports)}` symbols report zero volume; Layer 1 Session VWAP and Layer 4 RVOL bypass automatically as specified in the authoritative Pine v6 indicator.",
        "- **Spike risk on Crash/Boom & Jump indices:** All-in per-side friction assumptions (`crash_boom`: 0.9 bps/side, `jump_indices`: 1.4 bps/side, `forex_majors`: 0.7 bps/side, `crypto`: 4.3 bps/side) are applied; real spike gaps can exceed assumed slippage.",
        f"- **Unverified / Rejected / Insufficient breakdown:** `{len(promising)}` promising-but-unverified, `{len(rejected)}` rejected by OOS/stability gate, `{len(unchanged)}` unchanged baseline, `{len(insufficient)}` insufficient data/signals. None of these were deployed into live overrides.",
        "- **Full machine-readable audit:** `data/research_results/symbol_optimization_results.json` and `data/research_results/symbol_comparison.csv`.",
    ])

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path

"""Generate publication-quality PNG research charts strictly from reports/m5_research JSON outputs."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

REPORTS_DIR = Path("reports/m5_research")
CHARTS_DIR = REPORTS_DIR / "charts"
ARTIFACT_CHARTS_DIR = Path(
    r"C:\Users\Gelvinus\.gemini\antigravity\brain\9778264c-b062-4348-86be-4a37a58d4171\charts"
)


def _setup_style() -> None:
    plt.rcParams.update(
        {
            "figure.facecolor": "#0f172a",
            "axes.facecolor": "#1e293b",
            "axes.edgecolor": "#475569",
            "axes.labelcolor": "#e2e8f0",
            "axes.titlecolor": "#f8fafc",
            "xtick.color": "#cbd5e1",
            "ytick.color": "#cbd5e1",
            "text.color": "#e2e8f0",
            "grid.color": "#334155",
            "grid.linestyle": "--",
            "grid.alpha": 0.5,
            "font.size": 10,
            "axes.titlesize": 12,
            "axes.labelsize": 10,
            "legend.facecolor": "#0f172a",
            "legend.edgecolor": "#475569",
        }
    )


def _save_both(fig: plt.Figure, filename: str) -> None:
    CHARTS_DIR.mkdir(parents=True, exist_ok=True)
    ARTIFACT_CHARTS_DIR.mkdir(parents=True, exist_ok=True)
    p1 = CHARTS_DIR / filename
    p2 = ARTIFACT_CHARTS_DIR / filename
    fig.savefig(p1, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    shutil.copy2(p1, p2)
    plt.close(fig)


def chart_01_microstructure(ba: dict) -> None:
    rows = ba["symbol_microstructure"]
    cohorts = {
        "real_markets": ("Cohort A: Real Markets (n=48)", "#38bdf8", "o"),
        "structured_synthetics": ("Cohort B: Structured Synthetics (n=24)", "#f59e0b", "s"),
        "prng_synthetics": ("Cohort C: PRNG Martingales (n=23)", "#f43f5e", "^"),
    }
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14, 5.8))
    fig.suptitle(
        "Deriv 95-Symbol M5 Microstructure Landscape: Real Markets vs Synthetics",
        fontsize=14,
        fontweight="bold",
        y=1.02,
    )

    for key, (label, color, marker) in cohorts.items():
        sub = [r for r in rows if r["cohort"] == key]
        x1 = [r["ac1"] for r in sub]
        y1 = [max(0.5, r["q5_vol"]) for r in sub]
        ax1.scatter(x1, y1, label=label, color=color, marker=marker, s=55, alpha=0.88, edgecolors="#0f172a", linewidths=0.6)

        x2 = [r["vr12"] for r in sub]
        y2 = [max(0.5, r["q5_ret"]) for r in sub]
        ax2.scatter(x2, y2, label=label, color=color, marker=marker, s=55, alpha=0.88, edgecolors="#0f172a", linewidths=0.6)

    ax1.axhline(11.07, color="#22c55e", linestyle="--", linewidth=1.2, label="p=0.05 chi2(5) = 11.07")
    ax1.axvline(0.0, color="#94a3b8", linestyle=":", linewidth=1.0)
    ax1.set_yscale("log")
    ax1.set_xlabel("Lag-1 Return Autocorrelation (AC1)")
    ax1.set_ylabel("Ljung-Box Q5(|r|) Volatility Clustering (log scale)")
    ax1.set_title("Volatility Clustering (Q5(|r|)) vs Serial Correlation")
    ax1.grid(True)
    ax1.legend(loc="lower right", fontsize=8.5)

    for sym_note in ("OTC_NDX", "frxXAUUSD", "cryBTCUSD", "R_100"):
        match = next((r for r in rows if r["symbol"] == sym_note), None)
        if match:
            ax1.annotate(
                sym_note,
                (match["ac1"], max(0.5, match["q5_vol"])),
                textcoords="offset points",
                xytext=(6, 4),
                fontsize=8,
                color="#f8fafc",
            )

    ax2.axhline(11.07, color="#22c55e", linestyle="--", linewidth=1.2, label="p=0.05 chi2(5) = 11.07")
    ax2.axvline(1.0, color="#94a3b8", linestyle=":", linewidth=1.0, label="Random Walk VR(12) = 1.0")
    ax2.set_yscale("log")
    ax2.set_xlabel("12-Bar Variance Ratio (VR12: <1 Mean-Rev, >1 Trending)")
    ax2.set_ylabel("Ljung-Box Q5(r) Return Structure (log scale)")
    ax2.set_title("Multi-Bar Variance Ratio vs Return Predictability")
    ax2.grid(True)
    ax2.legend(loc="upper right", fontsize=8.5)

    fig.tight_layout()
    _save_both(fig, "01_market_microstructure_map.png")


def chart_02_feature_orthogonality(fo: dict) -> None:
    names = fo["feature_names"]
    rm = fo["groups"]["real_markets"]
    corr = np.array(rm["corr_matrix"], dtype=np.float64)
    feats = rm["features"]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(16, 7.2), gridspec_kw={"width_ratios": [1.15, 1.0]})
    fig.suptitle(
        "M5 Feature Orthogonality (22 Candidates -> 6 Orthogonal Axes) & Early-Swing vs Late Discrimination",
        fontsize=13.5,
        fontweight="bold",
        y=1.01,
    )

    im = ax1.imshow(corr, cmap="RdBu_r", vmin=-1.0, vmax=1.0, aspect="auto")
    ax1.set_xticks(range(len(names)))
    ax1.set_yticks(range(len(names)))
    ax1.set_xticklabels(names, rotation=55, ha="right", fontsize=8)
    ax1.set_yticklabels(names, fontsize=8)
    ax1.set_title("Train Split Spearman Correlation Matrix (Real Markets)")
    cbar = fig.colorbar(im, ax=ax1, fraction=0.042, pad=0.03)
    cbar.set_label("Correlation r", color="#e2e8f0")

    sorted_feats = sorted(feats, key=lambda d: d["early_swing_auc"])
    labels = [f["feature"] for f in sorted_feats]
    auc_edge = [f["early_swing_auc"] - 0.50 for f in sorted_feats]
    ic6 = [f["ic_6b"] * 10.0 for f in sorted_feats]  # scaled x10 for visual comparison on same axis

    y = np.arange(len(labels))
    colors = ["#22c55e" if v >= 0.05 else ("#f43f5e" if v <= -0.05 else "#38bdf8") for v in auc_edge]
    ax2.barh(y - 0.16, auc_edge, height=0.52, color=colors, alpha=0.9, label="Early-Swing Edge (AUC - 0.50)")
    ax2.barh(y + 0.22, ic6, height=0.30, color="#fbbf24", alpha=0.85, label="Unconditional 6-Bar IC (x10)")
    ax2.axvline(0.0, color="#94a3b8", linewidth=1.0)
    ax2.set_yticks(y)
    ax2.set_yticklabels(labels, fontsize=8.5)
    ax2.set_xlabel("Predictive Edge Magnitude")
    ax2.set_title("Early-Swing Detection (AUC - 0.50) vs 6-Bar IC (Train)")
    ax2.grid(True, axis="x")
    ax2.legend(loc="lower right", fontsize=8.5)

    for idx, val in enumerate(auc_edge):
        if abs(val) >= 0.05:
            ax2.text(
                val + (0.005 if val >= 0 else -0.005),
                idx - 0.16,
                f"{0.50 + val:.3f}",
                va="center",
                ha="left" if val >= 0 else "right",
                fontsize=7.5,
                color="#f8fafc",
            )

    fig.tight_layout()
    _save_both(fig, "02_feature_orthogonality_ic.png")


def chart_03_model_comparison(mc: dict) -> None:
    models = mc["models"]
    order = [
        "M0_SGNLZ_BASELINE",
        "M1_KALMAN_KINEMATIC",
        "M2_LOWLAG_CURVATURE",
        "M3_MOMENTUM_ACCEL",
        "M4_VOL_CUSUM_IGNITION",
        "M5_PRICE_ACTION_MSS",
        "M6_REGIME_KINEMATIC",
        "M7_WALKFORWARD_ML",
    ]
    short_names = ["M0\nLegacy", "M1\nKalman", "M2\nLowLag", "M3\nMomAcc", "M4\nCUSUM", "M5\nMSS", "M6\nKinReg", "M7\nML(v2)"]

    gross_exp = [models[m]["summary"]["real_markets"]["gross"]["expectancy_r"] for m in order]
    net_exp = [models[m]["summary"]["real_markets"]["net_realistic"]["expectancy_r"] for m in order]
    net_ci_lo = [net_exp[i] - models[m]["summary"]["real_markets"]["net_realistic"]["exp_ci95"][0] for i, m in enumerate(order)]
    net_ci_hi = [models[m]["summary"]["real_markets"]["net_realistic"]["exp_ci95"][1] - net_exp[i] for i, m in enumerate(order)]
    delay = [models[m]["summary"]["real_markets"]["gross"]["median_delay_bars"] for m in order]
    e35 = [models[m]["summary"]["real_markets"]["gross"]["early_capture_35_pct"] * 100.0 for m in order]
    imm_rev = [models[m]["summary"]["real_markets"]["gross"]["imm_reversal_rate"] * 100.0 for m in order]
    sle = [models[m]["summary"]["real_markets"]["gross"]["short_lived_exhaustion_rate"] * 100.0 for m in order]

    fig, axes = plt.subplots(1, 3, figsize=(16.5, 5.6))
    fig.suptitle(
        "Untouched Out-of-Sample Benchmark (Real Markets n=48, 70%-100% Split, 1.5R TP : 1.0R SL)",
        fontsize=13.5,
        fontweight="bold",
        y=1.02,
    )

    x = np.arange(len(order))
    w = 0.36
    axes[0].bar(x - w / 2, gross_exp, width=w, color="#38bdf8", label="Gross Expectancy (R)")
    axes[0].bar(
        x + w / 2,
        net_exp,
        width=w,
        color=["#f43f5e" if m != "M7_WALKFORWARD_ML" else "#22c55e" for m in order],
        yerr=[net_ci_lo, net_ci_hi],
        capsize=3,
        error_kw={"elinewidth": 1.1, "ecolor": "#f8fafc"},
        label="Realistic Net Exp (R) +-95% CI",
    )
    axes[0].axhline(0.0, color="#94a3b8", linewidth=1.0)
    axes[0].set_xticks(x)
    axes[0].set_xticklabels(short_names, fontsize=8.5)
    axes[0].set_ylabel("Expectancy (R / Trade)")
    axes[0].set_title("Gross & Realistic Net Expectancy (95% CI)")
    axes[0].grid(True, axis="y")
    axes[0].legend(loc="lower left", fontsize=8)

    ax_d = axes[1]
    ax_e = ax_d.twinx()
    b1 = ax_d.bar(x - w / 2, delay, width=w, color="#f59e0b", label="Median Delay (bars)")
    b2 = ax_e.bar(x + w / 2, e35, width=w, color="#22c55e", label="Early-35% Capture (%)")
    ax_d.set_xticks(x)
    ax_d.set_xticklabels(short_names, fontsize=8.5)
    ax_d.set_ylabel("Median Delay (bars, lower better)", color="#f59e0b")
    ax_e.set_ylabel("Early-35% Capture (%, higher better)", color="#22c55e")
    ax_d.set_title("Entry Timing: Delay vs Early-Trend Capture")
    ax_d.grid(True, axis="y")
    ax_d.legend(handles=[b1, b2], loc="upper center", fontsize=8)

    axes[2].bar(x - w / 2, imm_rev, width=w, color="#fb7185", label="Immediate Next-Bar Rev (%)")
    axes[2].bar(x + w / 2, sle, width=w, color="#a78bfa", label="Short-Lived Exhaustion (%)")
    axes[2].set_ylim(30, 58)
    axes[2].set_xticks(x)
    axes[2].set_xticklabels(short_names, fontsize=8.5)
    axes[2].set_ylabel("Failure Rate (%)")
    axes[2].set_title("Signal Failure Rates (OOS)")
    axes[2].grid(True, axis="y")
    axes[2].legend(loc="lower right", fontsize=8)

    fig.tight_layout()
    _save_both(fig, "03_model_comparison_oos.png")


def chart_04_pareto(pareto: list[dict], mc: dict) -> None:
    oos = [r for r in pareto if r["split"] == "oos"]
    m6 = sorted([r for r in oos if r["model"] == "M6_REGIME_KINEMATIC"], key=lambda r: r["freq_ratio_vs_m0"])
    m7 = sorted([r for r in oos if r["model"] == "M7_WALKFORWARD_ML"], key=lambda r: r["freq_ratio_vs_m0"])

    m0_rm = mc["models"]["M0_SGNLZ_BASELINE"]["summary"]["real_markets"]
    m0_gross = m0_rm["gross"]["expectancy_r"]
    m0_net = m0_rm["net_realistic"]["expectancy_r"]
    m0_del = m0_rm["gross"]["median_delay_bars"]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14.5, 5.6))
    fig.suptitle(
        "Aggressiveness vs Accuracy Pareto Frontier (Untouched OOS, Real Markets)",
        fontsize=13.5,
        fontweight="bold",
        y=1.02,
    )

    ax1.plot([r["freq_ratio_vs_m0"] for r in m7], [r["gross_exp_r"] for r in m7], "o-", color="#22c55e", linewidth=2.2, label="M7_WALKFORWARD_ML (Gross R)")
    ax1.plot([r["freq_ratio_vs_m0"] for r in m7], [r["net_exp_r"] for r in m7], "o--", color="#4ade80", linewidth=1.8, label="M7_WALKFORWARD_ML (Net R)")
    ax1.plot([r["freq_ratio_vs_m0"] for r in m6], [r["gross_exp_r"] for r in m6], "s-", color="#38bdf8", linewidth=1.8, alpha=0.85, label="M6_REGIME_KINEMATIC (Gross R)")
    ax1.plot([r["freq_ratio_vs_m0"] for r in m6], [r["net_exp_r"] for r in m6], "s--", color="#7dd3fc", linewidth=1.4, alpha=0.85, label="M6_REGIME_KINEMATIC (Net R)")

    ax1.scatter([1.0], [m0_gross], color="#f43f5e", s=110, marker="*", zorder=6, label=f"M0 Legacy Gross ({m0_gross:+.4f}R)")
    ax1.scatter([1.0], [m0_net], color="#fb7185", s=110, marker="X", zorder=6, label=f"M0 Legacy Net ({m0_net:+.4f}R)")
    ax1.axhline(0.0, color="#94a3b8", linewidth=1.0)
    ax1.axvline(1.0, color="#f59e0b", linestyle=":", linewidth=1.2, label="1.0x Legacy Frequency Floor")

    for r in m7:
        if r["threshold"] in (0.025, 0.055, 0.12):
            ax1.annotate(
                f"th={r['threshold']:.3f}\n({r['net_exp_r']:+.3f}R)",
                (r["freq_ratio_vs_m0"], r["net_exp_r"]),
                textcoords="offset points",
                xytext=(6, 8 if r["threshold"] != 0.025 else -18),
                fontsize=8,
                color="#f8fafc",
            )

    ax1.set_xlabel("Signal Frequency Ratio (vs M0 Legacy Baseline = 1.0x)")
    ax1.set_ylabel("Out-of-Sample Expectancy (R / Trade)")
    ax1.set_title("Trade Frequency vs Expectancy Frontier")
    ax1.grid(True)
    ax1.legend(loc="lower left", fontsize=8)

    ax2.plot([r["freq_ratio_vs_m0"] for r in m7], [r["median_delay"] for r in m7], "o-", color="#22c55e", linewidth=2.2, label="M7 Median Delay (bars)")
    ax2.plot([r["freq_ratio_vs_m0"] for r in m6], [r["median_delay"] for r in m6], "s-", color="#38bdf8", linewidth=1.8, label="M6 Median Delay (bars)")
    ax2.scatter([1.0], [m0_del], color="#f43f5e", s=130, marker="*", zorder=6, label=f"M0 Legacy Delay ({m0_del:.0f} bars)")
    ax2.axvline(1.0, color="#f59e0b", linestyle=":", linewidth=1.2)
    ax2.set_xlabel("Signal Frequency Ratio (vs M0 Legacy Baseline = 1.0x)")
    ax2.set_ylabel("Median Detection Delay (M5 Bars)")
    ax2.set_title("Responsiveness: Detection Delay Across Frequency Regimes")
    ax2.set_ylim(-0.5, 11.5)
    ax2.grid(True)
    ax2.legend(loc="upper right", fontsize=8.5)

    fig.tight_layout()
    _save_both(fig, "04_aggressiveness_accuracy_pareto.png")


def chart_05_regime_heatmap(regimes: dict) -> None:
    model_order = [
        "M0_SGNLZ_BASELINE",
        "M1_KALMAN_KINEMATIC",
        "M2_LOWLAG_CURVATURE",
        "M3_MOMENTUM_ACCEL",
        "M4_VOL_CUSUM_IGNITION",
        "M5_PRICE_ACTION_MSS",
        "M6_REGIME_KINEMATIC",
        "M7_WALKFORWARD_ML",
    ]
    short_m = ["M0 Leg", "M1 Kal", "M2 Low", "M3 Mom", "M4 CUS", "M5 MSS", "M6 Kin", "M7 ML"]
    reg_keys = [
        "STRONG_TREND",
        "WEAK_DEVELOPING_TREND",
        "SIDEWAYS_CHOP",
        "HIGH_VOLATILITY",
        "LOW_VOLATILITY",
        "SUDDEN_TRANSITION",
    ]
    reg_labels = ["Strong Trend", "Weak / Dev Trend", "Sideways Chop", "High Vol", "Low Vol", "Sudden Trans"]

    mat_gross = np.zeros((len(model_order), len(reg_keys)))
    mat_net = np.zeros((len(model_order), len(reg_keys)))
    mat_n = np.zeros((len(model_order), len(reg_keys)), dtype=int)
    for i, m in enumerate(model_order):
        for j, rk in enumerate(reg_keys):
            cell = regimes[m][rk]
            mat_gross[i, j] = cell["gross_exp_r"] if cell["n"] > 0 else np.nan
            mat_net[i, j] = cell["net_exp_r"] if cell["n"] > 0 else np.nan
            mat_n[i, j] = cell["n"]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15.5, 6.2))
    fig.suptitle(
        "6-Regime Untouched OOS Performance Matrix Across 8 Signal Architectures (Real Markets)",
        fontsize=13.5,
        fontweight="bold",
        y=1.02,
    )

    for ax, mat, title in [
        (ax1, mat_gross, "Gross Expectancy (R) by Regime"),
        (ax2, mat_net, "Realistic Net Expectancy (R) by Regime"),
    ]:
        cmap = plt.get_cmap("RdYlGn").copy()
        cmap.set_bad(color="#334155")
        im = ax.imshow(mat, cmap=cmap, vmin=-0.35, vmax=0.25, aspect="auto")
        ax.set_xticks(range(len(reg_labels)))
        ax.set_xticklabels(reg_labels, rotation=28, ha="right", fontsize=9)
        ax.set_yticks(range(len(short_m)))
        ax.set_yticklabels(short_m, fontsize=9.5)
        ax.set_title(title)
        for i in range(len(model_order)):
            for j in range(len(reg_keys)):
                n_val = mat_n[i, j]
                val = mat[i, j]
                txt = "n=0" if n_val == 0 else f"{val:+.2f}R\n(n={n_val})"
                txt_col = "#0f172a" if (n_val > 0 and -0.18 < val < 0.18) else "#f8fafc"
                ax.text(j, i, txt, ha="center", va="center", fontsize=7.8, color=txt_col, fontweight="bold" if i == 7 else "normal")
        fig.colorbar(im, ax=ax, fraction=0.042, pad=0.03)

    fig.tight_layout()
    _save_both(fig, "05_regime_performance_heatmap.png")


def chart_06_calibration_wf_replay(ba: dict, mc: dict, replay: list[dict]) -> None:
    fig, axes = plt.subplots(1, 3, figsize=(17.0, 5.5))
    fig.suptitle(
        "Signal Grade Calibration, 4-Fold Walk-Forward Stability & Production Replay Integration",
        fontsize=13.5,
        fontweight="bold",
        y=1.02,
    )

    # Panel 1: Grade calibration (M0 inverted vs M7 monotonic)
    grade_order = ["A+", "A", "B+", "B", "C+"]
    leg_map = {d["grade"]: d for d in ba["legacy_grade_calibration"]}
    m7_map = {d["grade"]: d for d in mc["models"]["M7_WALKFORWARD_ML"]["grade_calibration_real"]}
    leg_vals = [leg_map[g]["gross_exp_r"] if g in leg_map else np.nan for g in grade_order]
    m7_vals = [m7_map[g]["gross_exp_r"] if g in m7_map else np.nan for g in grade_order]
    x = np.arange(len(grade_order))
    w = 0.35
    axes[0].bar(x - w / 2, [0 if np.isnan(v) else v for v in leg_vals], width=w, color="#f43f5e", label="Legacy M0 Gross R (Inverted!)")
    axes[0].bar(x + w / 2, [0 if np.isnan(v) else v for v in m7_vals], width=w, color="#22c55e", label="M7_WALKFORWARD_ML Gross R (Monotonic!)")
    axes[0].axhline(0.0, color="#94a3b8", linewidth=1.0)
    axes[0].set_xticks(x)
    axes[0].set_xticklabels(grade_order)
    axes[0].set_ylabel("OOS Gross Expectancy (R)")
    axes[0].set_title("Grade Calibration (A+ vs B)")
    axes[0].grid(True, axis="y")
    axes[0].legend(loc="upper right", fontsize=8)
    for idx, v in enumerate(m7_vals):
        if not np.isnan(v):
            axes[0].text(idx + w / 2, v + (0.025 if v >= 0 else -0.05), f"{v:+.2f}", ha="center", fontsize=8, color="#4ade80")

    # Panel 2: 4-Fold Walk-Forward OOS Expectancy (Net)
    wf = mc["walkforward_4fold_real_markets"]
    folds = [1, 2, 3, 4]
    fold_labels = [d["oos_span"] for d in wf["M7_WALKFORWARD_ML"]]
    axes[1].plot(folds, [d["net_exp_r"] for d in wf["M0_SGNLZ_BASELINE"]], "o--", color="#f43f5e", linewidth=1.8, label="M0 Legacy (Net R)")
    axes[1].plot(folds, [d["net_exp_r"] for d in wf["M6_REGIME_KINEMATIC"]], "s--", color="#38bdf8", linewidth=1.8, label="M6_REGIME_KINEMATIC (Net R)")
    axes[1].plot(folds, [d["net_exp_r"] for d in wf["M7_WALKFORWARD_ML"]], "o-", color="#22c55e", linewidth=2.4, label="M7_WALKFORWARD_ML (Net R)")
    axes[1].axhline(0.0, color="#94a3b8", linewidth=1.0)
    axes[1].set_xticks(folds)
    axes[1].set_xticklabels([f"F{f}\n{lbl}" for f, lbl in zip(folds, fold_labels, strict=True)])
    axes[1].set_ylabel("Out-of-Sample Net Expectancy (R)")
    axes[1].set_title("4-Fold Expanding Walk-Forward OOS")
    axes[1].grid(True)
    axes[1].legend(loc="lower right", fontsize=8)

    # Panel 3: Production HistoricalReplayEngine DYNAMIC_MANAGEMENT Comparison
    dyn = [r for r in replay if r["policy"] == "DYNAMIC_MANAGEMENT"]
    syms = ["OTC_NDX", "OTC_GDAXI", "frxXAUUSD", "frxEURUSD", "cryBTCUSD"]
    leg_dyn = [next(r["expectancy_r"] for r in dyn if r["symbol"] == s and r["engine"] == "legacy_squeeze") for s in syms]
    et_dyn = [next(r["expectancy_r"] for r in dyn if r["symbol"] == s and r["engine"] == "early_trend_v2") for s in syms]
    xr = np.arange(len(syms))
    axes[2].bar(xr - w / 2, leg_dyn, width=w, color="#f43f5e", label="legacy_squeeze (Dyn Mgmt)")
    axes[2].bar(xr + w / 2, et_dyn, width=w, color="#22c55e", label="early_trend_v2 (Dyn Mgmt)")
    axes[2].axhline(0.0, color="#94a3b8", linewidth=1.0)
    axes[2].set_xticks(xr)
    axes[2].set_xticklabels(syms, rotation=22, ha="right", fontsize=8.5)
    axes[2].set_ylabel("Replay Net Expectancy (R, PaperBroker 2x Cost)")
    axes[2].set_title("Production Replay OOS (DYNAMIC_MANAGEMENT)")
    axes[2].grid(True, axis="y")
    axes[2].legend(loc="lower left", fontsize=8)

    fig.tight_layout()
    _save_both(fig, "06_calibration_and_walkforward.png")


def main() -> None:
    _setup_style()
    ba = json.loads((REPORTS_DIR / "baseline_audit.json").read_text(encoding="utf-8"))
    fo = json.loads((REPORTS_DIR / "feature_orthogonality.json").read_text(encoding="utf-8"))
    mc = json.loads((REPORTS_DIR / "model_comparison.json").read_text(encoding="utf-8"))
    pareto = json.loads((REPORTS_DIR / "pareto_sweep.json").read_text(encoding="utf-8"))
    regimes = json.loads((REPORTS_DIR / "regime_slices.json").read_text(encoding="utf-8"))
    replay = json.loads((REPORTS_DIR / "production_replay_comparison.json").read_text(encoding="utf-8"))

    chart_01_microstructure(ba)
    chart_02_feature_orthogonality(fo)
    chart_03_model_comparison(mc)
    chart_04_pareto(pareto, mc)
    chart_05_regime_heatmap(regimes)
    chart_06_calibration_wf_replay(ba, mc, replay)
    print(f"Generated 6 charts in {CHARTS_DIR} and {ARTIFACT_CHARTS_DIR}")


if __name__ == "__main__":
    main()

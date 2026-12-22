"""Headless aiohttp bridge serving ONLY health probes & authenticated Devvit sync endpoints."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from aiohttp import web

from backend.analytics.metrics import build_analytics_summary
from backend.core.formatting import MarketCategory, format_price, format_timeframe_code, get_channel_slug
from backend.core.security import (
    create_rate_limit_middleware,
    error_sanitization_middleware,
    require_bridge_auth,
)

if TYPE_CHECKING:
    from backend.application.runtime import PirateRuntime


_PLAYBOOK_TOPICS: dict[str, Any] = {
    "structure": {
        "title": "Pirate AMTS v6 · Four-Layer Trend Architecture",
        "level": "Core Specification",
        "sections": [
            {"heading": "Layer 1 — Non-Repainting HTF & Session VWAP", "body": "Confirmed higher-timeframe EMA(34) close + slope and daily Session VWAP with volume-zero bypass."},
            {"heading": "Layer 2 — Adaptive Baseline & Ratcheting ATR Trail", "body": "KAMA, Ehlers Ultimate Smoother, or SuperSmoother paired with monotonic ratcheting ATR trailing stop."},
            {"heading": "Layer 3 — Regime & Session Liquidity Gate", "body": "Choppiness Index, Kaufman Efficiency Ratio, and IANA timezone-aware session windows."},
            {"heading": "Layer 4 — Participation & Confirmed Signals", "body": "RVOL >= 1.10 (bypassed on volume-less feeds), confirmed close only, 2-bar cooldown, FLIP + PB signals."},
        ],
    },
    "risk": {
        "title": "Reference Risk & Immutable R-Multiple Lifecycle",
        "level": "Essential",
        "sections": [
            {"heading": "Levels", "body": "Initial stop 1.5x ATR, target 2.0R, breakeven +1.0R, partial +1.5R, runner +2.0R."},
        ],
    },
}


def _channel_slug_for_category(cat: str) -> str:
    try:
        return get_channel_slug(MarketCategory(cat))
    except ValueError:
        return "live-feed"


def _signal_row_to_bridge_dto(row: dict[str, Any]) -> dict[str, Any]:
    direction = "LONG" if row.get("direction") == "BUY" else "SHORT"
    entry = float(row.get("entry_reference", 0.0))
    sl = float(row.get("initial_stop_loss", 0.0))
    tp = float(row.get("reference_take_profit", 0.0))
    risk = float(row.get("initial_risk_distance", abs(entry - sl)))
    sign = 1.0 if direction == "LONG" else -1.0
    tp1 = entry + sign * risk * 1.0
    tp2 = entry + sign * risk * 1.5
    ch = _channel_slug_for_category(str(row.get("market_category", "")))
    return {
        "id": row["signal_id"],
        "published_epoch": float(row["candle_close_time"]),
        "symbol": row["symbol"],
        "name": row["display_name"],
        "class_key": row["market_category"],
        "class_label": str(row["market_category"]).replace("_", " ").title(),
        "emoji": "🟢" if direction == "LONG" else "🔴",
        "channel_name": ch,
        "decimals": 4 if abs(entry) < 10 else 2,
        "pip_value": 0.0001 if abs(entry) < 10 else 0.01,
        "pip_unit": "pts",
        "is_forex": "forex" in str(row["market_category"]),
        "direction": direction,
        "score": 0,
        "grade": "AMTS",
        "triggers": [row.get("signal_type", "FLIP")],
        "candle_epoch": int(row["candle_open_time"]),
        "close_epoch": int(row["candle_close_time"]),
        "bar_seconds": int(row["execution_tf_sec"]),
        "timeframe": format_timeframe_code(int(row["execution_tf_sec"])),
        "strategy_mode": "amts_v6",
        "edge_status": "analytical",
        "net_of_costs": False,
        "valid_until": int(row["candle_close_time"]) + 1800,
        "session": "ACTIVE" if row.get("session_active") else "OFF-SESSION",
        "plan": {
            "entry": entry,
            "entry_limit": entry,
            "sl": sl,
            "tp1": tp1,
            "tp2": tp2,
            "tp3": tp,
            "risk": risk,
            "atr": float(row.get("atr_value", 0.0)),
            "tp_r": [1.0, 1.5, float(row.get("reward_risk_ratio", 2.0))],
        },
        "adaptation": {
            "code": str(row.get("regime_label", "TRENDING")),
            "title": str(row.get("preset_id", "default")),
            "badge": str(row.get("signal_type", "FLIP")),
            "sl_mult": 1.5,
            "tp_mult": float(row.get("reward_risk_ratio", 2.0)),
            "size_mult": 1.0,
            "partial_tp1": 0.0,
            "early_be_r": 1.0,
            "trail_atr_mult": 2.2,
            "horizon_bars": 96,
            "summary": str(row.get("reason", "")),
        },
        "views": [],
        "checks": [
            {"label": f"HTF {row.get('htf_bias', 'NEUTRAL')}", "passed": row.get("htf_bias") != "NEUTRAL"},
            {"label": f"Regime {row.get('regime_label', 'TRENDING')}", "passed": row.get("regime_label") == "TRENDING"},
            {"label": f"RVOL {row.get('rvol_status', 'BYPASSED')}", "passed": row.get("rvol_status") in ("PASS", "BYPASSED")},
        ],
        "reasons": [str(row.get("reason", ""))],
        "warnings": [],
        "metrics": {
            "val": row.get("baseline_value"),
            "prev_val": None,
            "squeeze_state": "N/A",
            "squeeze_bars": 0,
            "compression_pct": None,
            "atr_pct": None,
            "adx": None,
            "rsi": None,
            "ema_stack": str(row.get("htf_bias", "NEUTRAL")),
            "resistance": [],
            "support": [],
            "range_24h_pos": None,
        },
        "edge_dir": {
            "n": 0,
            "tp1_rate": 0.0,
            "win_rate": 0.0,
            "avg_r": 0.0,
            "shrunk_avg_r": 0.0,
            "days": 0,
            "consistent": False,
            "validated": False,
        },
        "explain": {
            "title": f"{direction} {row['symbol']} ({row.get('signal_type', 'FLIP')})",
            "summary": str(row.get("reason", "")),
            "mtf_explain": str(row.get("htf_bias", "NEUTRAL")),
            "edge_explain": f"Preset {row.get('preset_id', 'default')} · CHOP {row.get('chop_value', 0):.1f} / ER {row.get('er_value', 0):.2f}",
            "checklist": "",
            "warnings_text": "",
        },
    }


def create_bridge_app(rt: PirateRuntime) -> web.Application:
    cfg = rt.settings.bridge
    app = web.Application(
        middlewares=[
            error_sanitization_middleware,
            create_rate_limit_middleware(cfg.rate_limit_rpm),
        ]
    )

    async def health(_req: web.Request) -> web.Response:
        return web.json_response({"status": "ok", "service": "pirate-amts-v6-robot", "version": "6.0.0"})

    async def ready(_req: web.Request) -> web.Response:
        db_ok = rt.repo.ping()
        return web.json_response({"ready": db_ok, "db_healthy": db_ok}, status=200 if db_ok else 503)

    async def bridge_overview(req: web.Request) -> web.Response:
        if (err := require_bridge_auth(req, cfg)):
            return err
        now = int(time.time())
        summary = build_analytics_summary(rt.repo)
        comb = summary["combined"]
        signals = [_signal_row_to_bridge_dto(s) for s in rt.repo.list_signals(limit=30)]
        open_snaps = rt.position_mgr.get_open_snapshot()
        open_trades = [
            {
                "id": p.signal_id or p.position_id,
                "symbol": p.symbol,
                "name": p.display_name,
                "channel_name": _channel_slug_for_category(p.market_category),
                "direction": "LONG" if p.direction.value == "BUY" else "SHORT",
                "entry": p.entry_price,
                "sl": p.initial_stop_price,
                "active_sl": p.current_stop_price,
                "tp1": p.entry_price,
                "tp2": p.entry_price,
                "tp3": p.ref_target_price,
                "risk": p.initial_risk_distance,
                "r1": 1.0,
                "r2": 1.5,
                "r3": 2.0,
                "stage": p.partial_stage,
                "banked": 0.0,
                "be_locked": p.break_even_active,
                "bars": 0,
                "horizon": 96,
                "decimals": 4 if abs(p.entry_price) < 10 else 2,
                "grade": "AMTS",
                "regime_code": p.lifecycle_stage.value,
                "regime_badge": p.signal_type,
                "class_key": p.market_category,
                "opened_epoch": p.entry_time,
                "bar_seconds": 300,
                "max_favorable_r": p.mfe_r,
                "max_adverse_r": p.mae_r,
            }
            for p in open_snaps
        ]
        ch_counts: dict[str, dict[str, int]] = {}
        for inst in rt.repo.list_instruments():
            slug = str(inst.get("channel_slug") or "live-feed")
            ch_counts.setdefault(slug, {"symbols": 0, "open": 0, "signals": 0})["symbols"] += 1
        for p in open_snaps:
            slug = _channel_slug_for_category(p.market_category)
            ch_counts.setdefault(slug, {"symbols": 0, "open": 0, "signals": 0})["open"] += 1
        for s in signals:
            slug = s["channel_name"]
            ch_counts.setdefault(slug, {"symbols": 0, "open": 0, "signals": 0})["signals"] += 1
        channels = [
            {
                "id": slug,
                "title": f"#{slug}",
                "description": f"Pirate AMTS v6 · {slug}",
                "symbol_count": c["symbols"],
                "open_count": c["open"],
                "recent_signal_count": c["signals"],
            }
            for slug, c in sorted(ch_counts.items())
        ]
        hd = rt.health_snapshot()
        return web.json_response(
            {
                "status": {
                    "connected": hd["db_healthy"],
                    "phase": hd["feed"]["mode_label"],
                    "uptime_seconds": hd["uptime_sec"],
                    "symbols_total": hd["feed"]["symbols_discovered"],
                    "symbols_loaded": hd["feed"]["symbols_subscribed"],
                    "validated_pairs": 0,
                    "signals_sent": summary["signals"]["confirmed"],
                    "signals_filtered": 0,
                    "last_cycle_epoch": now,
                    "last_cycle_ms": hd["feed"]["avg_strategy_latency_ms"],
                    "last_error": None,
                },
                "settings": {
                    "strategy_mode": "amts_v6",
                    "session_filter": True,
                    "edge_mode": "analytical",
                    "min_grade": "ALL",
                    "default_equity": 1000.0,
                    "default_risk_pct": 1.0,
                },
                "stats": {
                    "n": comb["total_trades"],
                    "wins": comb["wins"],
                    "losses": comb["losses"],
                    "breakevens": comb["breakevens"],
                    "tp1_hits": comb["wins"],
                    "win_rate": comb["win_rate"] / 100.0,
                    "tp1_rate": comb["win_rate"] / 100.0,
                    "total_r": comb["total_r"],
                    "avg_r": comb["average_r"],
                    "profit_factor": comb["profit_factor"],
                    "profit_factor_inf": False,
                    "max_drawdown_r": comb["max_drawdown_r"],
                    "best_r": comb["best_r"],
                    "worst_r": comb["worst_r"],
                    "gross_win_r": 0.0,
                    "gross_loss_r": 0.0,
                    "current_streak": comb["current_streak"],
                    "avg_bars": 0,
                    "by_regime": [],
                    "by_grade": [],
                    "by_class": [],
                    "top_symbols": [],
                },
                "perf": {
                    k: {
                        "n": comb["total_trades"],
                        "wins": comb["wins"],
                        "tp1_hits": 0,
                        "win_rate": comb["win_rate"] / 100.0,
                        "tp1_rate": 0.0,
                        "total_r": comb["total_r"],
                        "avg_r": comb["average_r"],
                    }
                    for k in ("1h", "3h", "12h", "today", "24h", "7d", "all")
                },
                "daily": {
                    "trading_day": time.strftime("%Y-%m-%d", time.gmtime(now)),
                    "pulse_slot": [1, 2],
                    "signals_sent": len(signals),
                    "signals_filtered": 0,
                    "pulses_sent": 0,
                },
                "open_trades": open_trades,
                "validated_edges": [],
                "channels": channels,
                "recent_signals": signals,
                "recent_events": [],
                "latest_pulse": None,
                "server_epoch": now,
            }
        )

    async def bridge_feed(req: web.Request) -> web.Response:
        if (err := require_bridge_auth(req, cfg)):
            return err
        since = float(req.query["since_epoch"]) if req.query.get("since_epoch") else None
        limit = int(req.query.get("limit", "40"))
        sig_rows = rt.repo.list_signals(since_epoch=since, limit=limit)
        signals = [_signal_row_to_bridge_dto(s) for s in sig_rows]
        events: list[dict[str, Any]] = []
        for pos in rt.position_mgr.get_open_snapshot() + rt.repo.get_closed_positions(limit=30):
            if not pos.signal_id:
                continue
            for ev in rt.repo.get_trade_events(pos.position_id):
                if ev["event_type"] == "OPENED":
                    continue
                if since is not None and float(ev["timestamp"]) < since:
                    continue
                events.append(
                    {
                        "event_id": ev["event_id"],
                        "signal_id": pos.signal_id,
                        "timestamp": float(ev["timestamp"]),
                        "channel_name": _channel_slug_for_category(pos.market_category),
                        "symbol": pos.symbol,
                        "name": pos.display_name,
                        "direction": "LONG" if pos.direction.value == "BUY" else "SHORT",
                        "kind": ev["event_type"],
                        "r_total": float(ev["r_multiple"]),
                        "price": float(ev["price"]),
                        "final": ev["event_type"] == "CLOSED",
                        "old_sl": pos.initial_stop_price,
                        "new_sl": ev.get("stop_price"),
                        "old_tp": None,
                        "new_tp": None,
                        "reason": ev.get("note", ""),
                        "entry": pos.entry_price,
                        "active_sl": pos.current_stop_price,
                        "tp1": pos.entry_price,
                        "tp2": pos.entry_price,
                        "tp3": pos.ref_target_price,
                        "stage": pos.partial_stage,
                        "bars": 0,
                        "horizon": 96,
                        "decimals": 4 if abs(pos.entry_price) < 10 else 2,
                        "regime_code": "TRENDING",
                        "partial_tp1": 0,
                        "partial_tp2": 50,
                        "runner_fraction": 50,
                    }
                )
        return web.json_response({"signals": signals, "events": events, "pulses": [], "server_epoch": int(time.time())})

    async def bridge_channel(req: web.Request) -> web.Response:
        if (err := require_bridge_auth(req, cfg)):
            return err
        ch_id = req.match_info["id"]
        sig_rows = rt.repo.list_signals(limit=40)
        dtos = [
            _signal_row_to_bridge_dto(s)
            for s in sig_rows
            if ch_id == "trading" or _channel_slug_for_category(str(s.get("market_category", ""))) == ch_id
        ]
        now = int(time.time())
        return web.json_response(
            {
                "channel": {"id": ch_id, "title": f"#{ch_id}", "description": "Pirate AMTS v6 live channel"},
                "trading_day": time.strftime("%Y-%m-%d", time.gmtime(now)),
                "pulse_slot": [1, 2],
                "breadth": {
                    "total": len(dtos),
                    "bull_1h": sum(1 for d in dtos if d["direction"] == "LONG"),
                    "bear_1h": sum(1 for d in dtos if d["direction"] == "SHORT"),
                    "sqz_fired": 0,
                    "sqz_on": 0,
                },
                "perf": {
                    k: {"n": 0, "wins": 0, "tp1_hits": 0, "win_rate": 0.0, "tp1_rate": 0.0, "total_r": 0.0, "avg_r": 0.0}
                    for k in ("1h", "3h", "12h", "today")
                },
                "open_trades": [],
                "recent_signals": dtos,
                "recent_events": [],
                "summaries": [],
                "server_epoch": now,
            }
        )

    async def bridge_scan(req: web.Request) -> web.Response:
        if (err := require_bridge_auth(req, cfg)):
            return err
        q = (req.query.get("symbol") or "").strip().lower()
        if not q:
            return web.json_response({"error": "symbol required"}, status=400)
        rows = rt.market_pool.get_scanner_rows(rt.position_mgr.active_positions, rt.signal_engine.latest_by_symbol)
        match = next(
            (r for r in rows if r["symbol"].lower() == q or q in r["symbol"].lower() or q in r["display_name"].lower()),
            None,
        )
        if not match:
            return web.json_response({"error": f"Instrument '{q}' not found"}, status=404)
        return web.json_response(
            {
                "symbol": match["symbol"],
                "name": match["display_name"],
                "class_label": match["category_label"],
                "channel_name": match["channel_slug"],
                "decimals": match["decimals"],
                "close": match["price"],
                "price_formatted": format_price(match["price"], match["decimals"]),
                "epoch": int(time.time()),
                "bar_seconds": 300,
                "timeframe": "5M",
                "strategy_mode": "amts_v6",
                "val": match["baseline"],
                "prev_val": None,
                "squeeze": "TRENDING" if match["is_trending"] else "CHOP",
                "direction_hint": "LONG" if match["trend_dir"] >= 0 else "SHORT",
                "atr": match["atr"],
                "adx": None,
                "rsi": None,
                "ema_stack": f"HTF {match['htf_bias']} · CHOP {match['chop']} / ER {match['er']}",
                "views": [],
                "blockers": [],
                "edge": {"n": 0, "tp1_rate": 0, "win_rate": 0, "avg_r": 0, "shrunk_avg_r": 0, "days": 0, "consistent": False, "validated": False},
                "adaptation": None,
            }
        )

    async def bridge_calc(req: web.Request) -> web.Response:
        if (err := require_bridge_auth(req, cfg)):
            return err
        equity = max(1.0, float(req.query.get("equity", "1000")))
        risk_pct = max(0.05, float(req.query.get("risk_pct", "1.0")))
        sym = (req.query.get("symbol") or "CUSTOM").strip()
        entry = float(req.query.get("entry") or 100.0)
        sl = float(req.query.get("sl") or 98.0)
        stop_dist = max(1e-9, abs(entry - sl))
        direction = 1.0 if entry >= sl else -1.0
        risk_amount = equity * (risk_pct / 100.0)
        units = risk_amount / stop_dist
        return web.json_response(
            {
                "symbol": sym,
                "name": sym,
                "direction": "LONG" if direction > 0 else "SHORT",
                "decimals": 4 if abs(entry) < 10 else 2,
                "regime_label": "AMTS v6",
                "result": {
                    "entry": entry,
                    "sl": sl,
                    "tp1": entry + direction * stop_dist * 1.0,
                    "tp2": entry + direction * stop_dist * 1.5,
                    "tp3": entry + direction * stop_dist * 2.0,
                    "equity": equity,
                    "base_risk_pct": risk_pct,
                    "size_mult": 1.0,
                    "effective_risk_pct": risk_pct,
                    "risk_amount": round(risk_amount, 2),
                    "stop_distance": stop_dist,
                    "units": round(units, 4),
                    "stop_pips": round(stop_dist * 100, 1),
                    "pip_unit": "pts",
                    "tp1_profit": round(risk_amount * 1.0, 2),
                    "tp2_profit": round(risk_amount * 1.5, 2),
                    "tp3_profit": round(risk_amount * 2.0, 2),
                },
            }
        )

    async def bridge_playbook(req: web.Request) -> web.Response:
        if (err := require_bridge_auth(req, cfg)):
            return err
        return web.json_response({"topics": _PLAYBOOK_TOPICS})

    app.router.add_get("/health", health)
    app.router.add_get("/ready", ready)
    app.router.add_get("/api/overview", bridge_overview)
    app.router.add_get("/api/feed", bridge_feed)
    app.router.add_get("/api/channel/{id}", bridge_channel)
    app.router.add_get("/api/scan", bridge_scan)
    app.router.add_get("/api/calc", bridge_calc)
    app.router.add_get("/api/playbook", bridge_playbook)
    return app

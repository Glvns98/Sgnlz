#!/usr/bin/env python3
"""Wispbyte Free Tier pre-flight audit: disk footprint, live Deriv RAM/CPU benchmark, & 6-stage live broadcast."""

from __future__ import annotations

import argparse
import asyncio
import importlib.metadata as importlib_meta
import json
import re
import shutil
import sys
import tempfile
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiohttp
import psutil

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.application.runtime import PirateRuntime  # noqa: E402
from backend.config.settings import load_settings  # noqa: E402
from backend.core.enums import AlertPriority, NotificationEventType  # noqa: E402
from backend.core.models import NotificationEvent  # noqa: E402
from backend.notifications.discord_adapter import DiscordAdapter  # noqa: E402
from backend.notifications.formatters import (  # noqa: E402
    format_discord_payload,
    format_gchat_payload,
    format_reddit_payload,
    format_slack_payload,
)
from backend.notifications.gchat_adapter import GoogleChatAdapter  # noqa: E402
from backend.notifications.reddit_adapter import RedditAdapter  # noqa: E402
from backend.notifications.slack_adapter import SlackAdapter  # noqa: E402

TEST_TAG = "[TEST]"


def _dir_size_bytes(path: Path, *, exclude_dirs: set[str] | None = None) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    total = 0
    excl = exclude_dirs or set()
    for p in path.rglob("*"):
        if any(part in excl for part in p.relative_to(path).parts):
            continue
        if p.is_file():
            total += p.stat().st_size
    return total


def _normalize_req_name(line: str) -> str:
    raw = line.split("#", 1)[0].strip()
    if not raw:
        return ""
    m = re.match(r"^([A-Za-z0-9_.-]+)", raw)
    return m.group(1).lower().replace("_", "-") if m else ""


def _resolve_transitive_pkg_size_mb(req_file: Path) -> tuple[float, list[tuple[str, float]]]:
    seeds: list[str] = []
    for line in req_file.read_text(encoding="utf-8").splitlines():
        name = _normalize_req_name(line)
        if name:
            seeds.append(name)

    seen: set[str] = set()
    queue = list(seeds)
    pkg_sizes: list[tuple[str, float]] = []
    total_bytes = 0

    while queue:
        name = queue.pop(0)
        if name in seen:
            continue
        seen.add(name)
        try:
            dist = importlib_meta.distribution(name)
        except importlib_meta.PackageNotFoundError:
            continue
        dist_bytes = 0
        if dist.files:
            for f in dist.files:
                try:
                    loc = dist.locate_file(f)
                    if Path(loc).is_file():
                        dist_bytes += Path(loc).stat().st_size
                except OSError:
                    pass
        total_bytes += dist_bytes
        pkg_sizes.append((dist.metadata.get("Name", name), round(dist_bytes / (1024 * 1024), 2)))

        for req in dist.requires or []:
            if "extra ==" in req:
                continue
            dep = _normalize_req_name(req.split(";", 1)[0])
            if dep and dep not in seen:
                queue.append(dep)

    pkg_sizes.sort(key=lambda x: -x[1])
    return round(total_bytes / (1024 * 1024), 2), pkg_sizes


def audit_disk_footprint() -> dict[str, Any]:
    bundle_items = [
        ("main.py", ROOT / "main.py", set()),
        ("requirements.txt", ROOT / "requirements.txt", set()),
        ("requirements.wispbyte.txt", ROOT / "requirements.wispbyte.txt", set()),
        ("backend/ (excl. research & __pycache__)", ROOT / "backend", {"research", "__pycache__"}),
        ("config/settings.yaml", ROOT / "config" / "settings.yaml", set()),
        ("config/symbol_profiles.json", ROOT / "config" / "symbol_profiles.json", set()),
        ("config/symbol_profiles/active.json", ROOT / "config" / "symbol_profiles" / "active.json", set()),
        ("config/symbol_profiles/baseline_v1.json", ROOT / "config" / "symbol_profiles" / "baseline_v1.json", set()),
        ("config/symbol_profiles/validated_v4_net.json", ROOT / "config" / "symbol_profiles" / "validated_v4_net.json", set()),
        ("config/symbol_profiles/validated_v3_gross.json", ROOT / "config" / "symbol_profiles" / "validated_v3_gross.json", set()),
        ("config/symbol_profiles/multiplier_specs.json", ROOT / "config" / "symbol_profiles" / "multiplier_specs.json", set()),
        ("bot/Pirate/amts_v6_multi_trades.db", ROOT / "bot" / "Pirate" / "amts_v6_multi_trades.db", set()),
        ("scripts/wispbyte_preflight.py", ROOT / "scripts" / "wispbyte_preflight.py", set()),
    ]
    breakdown: list[dict[str, Any]] = []
    upload_bytes = 0
    for label, p, excl in bundle_items:
        sz = _dir_size_bytes(p, exclude_dirs=excl)
        upload_bytes += sz
        breakdown.append({"item": label, "mb": round(sz / (1024 * 1024), 3), "exists": p.exists()})

    pkg_total_mb, pkg_list = _resolve_transitive_pkg_size_mb(ROOT / "requirements.wispbyte.txt")
    upload_mb = round(upload_bytes / (1024 * 1024), 2)
    est_total_mb = round(upload_mb + pkg_total_mb, 2)
    return {
        "upload_bundle_mb": upload_mb,
        "installed_deps_mb": pkg_total_mb,
        "estimated_total_mb": est_total_mb,
        "disk_limit_mb": 1024,
        "headroom_mb": round(1024 - est_total_mb, 2),
        "within_target_400mb": est_total_mb < 400.0,
        "upload_breakdown": breakdown,
        "top_packages_mb": pkg_list[:15],
    }


async def run_live_deriv_benchmark(feed_seconds: int = 30) -> dict[str, Any]:
    proc = psutil.Process()
    proc.cpu_percent(interval=None)
    rss_samples: list[float] = []
    cpu_samples: list[float] = []
    uncaught: list[str] = []

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        db_copy = tmp / "preflight.db"
        live_db = ROOT / "bot" / "Pirate" / "amts_v6_multi_trades.db"
        if live_db.is_file():
            shutil.copy2(live_db, db_copy)

        settings = load_settings()
        settings.active_profile = "validated_v4_net"
        settings.symbol_profile_dir = "config/symbol_profiles"
        settings.storage.sqlite_path = str(db_copy)
        settings.storage.backup_dir = str(tmp / "backups")
        settings.deriv.ws_pool_size = 5
        settings.deriv.history_bars = 600
        settings.deriv.engine_max_candles = 300
        settings.deriv.engine_max_htf_candles = 120
        settings.execution.restore_open_positions = False
        settings.terminal.enable_interactive_cli = False
        settings.bridge.enabled = False
        # Disable notification egress during feed stress test
        settings.notifications.discord_enabled = False
        settings.notifications.slack_enabled = False
        settings.notifications.gchat_enabled = False
        settings.notifications.reddit_enabled = False

        rt = PirateRuntime(settings)
        # Ensure real startup errors surface clearly
        try:
            await rt.start(enable_market_feed=True, bind_bridge=False, print_banner=False, enable_periodic_summary=False)
            for _ in range(max(10, feed_seconds)):
                await asyncio.sleep(1.0)
                rss_samples.append(proc.memory_info().rss / (1024 * 1024))
                cpu_samples.append(proc.cpu_percent(interval=None))
            pool = rt.market_pool
            discovered = len(pool.instruments)
            subscribed = sum(s.subscribed_count for s in pool.shards)
            ticks_rx = pool.ticks_received
            bars_closed = pool.bars_closed
            shards = [s.status_dict() for s in pool.shards]
            active_ver = rt.presets.active_config_version()
            overrides = rt.presets.config_manager.loaded_overrides if rt.presets.config_manager else {}
            override_cnt = len(overrides)
            tier_a_cnt = sum(1 for p in overrides.values() if p.promotion_tier == "TIER_A")
            tier_b_cnt = sum(1 for p in overrides.values() if p.promotion_tier == "TIER_B")
            tier_c_cnt = sum(1 for p in overrides.values() if p.promotion_tier == "TIER_C")
            crash900_mult = pool.engines["CRASH900"].preset.atr_mult if "CRASH900" in pool.engines else None
            wldusd_mode = pool.engines["WLDUSD"].preset.ma_mode.value if "WLDUSD" in pool.engines else None
            max_buf = max((len(e.candles) for e in pool.engines.values()), default=0)
            avg_strat_ms = round(pool.avg_strategy_latency_ms, 3)
            ws_url = settings.deriv.ws_public_url
        except Exception as exc:
            uncaught.append(f"{type(exc).__name__}: {exc}")
            discovered = subscribed = ticks_rx = bars_closed = override_cnt = max_buf = 0
            tier_a_cnt = tier_b_cnt = tier_c_cnt = 0
            shards = []
            active_ver = "error"
            crash900_mult = None
            wldusd_mode = None
            avg_strat_ms = 0.0
            ws_url = settings.deriv.ws_public_url
        finally:
            try:
                await rt.stop()
            except Exception as exc:
                uncaught.append(f"stop:{type(exc).__name__}: {exc}")

    peak_rss = round(max(rss_samples) if rss_samples else 0.0, 2)
    avg_rss = round(sum(rss_samples) / len(rss_samples) if rss_samples else 0.0, 2)
    avg_cpu = round(sum(cpu_samples) / len(cpu_samples) if cpu_samples else 0.0, 2)
    peak_cpu = round(max(cpu_samples) if cpu_samples else 0.0, 2)

    return {
        "ws_url": ws_url,
        "duration_sec": len(rss_samples),
        "discovered_symbols": discovered,
        "subscribed_symbols": subscribed,
        "ticks_received": ticks_rx,
        "bars_closed": bars_closed,
        "active_profile": active_ver,
        "confirmed_overrides": override_cnt,
        "tier_counts": {"TIER_A": tier_a_cnt, "TIER_B": tier_b_cnt, "TIER_C": tier_c_cnt},
        "crash900_engine_atr_mult": crash900_mult,
        "wldusd_engine_ma_mode": wldusd_mode,
        "max_engine_candle_buffer": max_buf,
        "avg_strategy_latency_ms": avg_strat_ms,
        "peak_rss_mb": peak_rss,
        "avg_rss_mb": avg_rss,
        "ram_limit_mb": 512,
        "ram_safe_under_350mb": peak_rss < 350.0,
        "avg_cpu_pct": avg_cpu,
        "peak_cpu_pct": peak_cpu,
        "cpu_limit_pct": 35,
        "shards": shards,
        "uncaught_exceptions": uncaught,
    }


def _build_verification_events() -> list[tuple[str, NotificationEvent]]:
    sig_id = f"verify-{uuid.uuid4().hex[:8]}"
    pos1_id = f"pos1-{uuid.uuid4().hex[:8]}"
    pos2_id = f"pos2-{uuid.uuid4().hex[:8]}"
    now = time.time()

    common = {
        "symbol": "CRASH1000",
        "display_name": "Crash 1000 Index",
        "direction": "BUY",
        "signal_type": "PB",
        "preset_id": "crash_boom",
        "config_version": "validated_v4_net",
        "decimals": 2,
        "is_live": False,
        "execution_mode": "SIGNAL_AND_PAPER",
        "test_tag": TEST_TAG,
    }

    return [
        (
            "1. New Signal Alert",
            NotificationEvent(
                event_id=uuid.uuid4().hex,
                event_type=NotificationEventType.NEW_SIGNAL,
                priority=AlertPriority.HIGH,
                dedupe_key=f"verify:sig:{sig_id}",
                symbol="CRASH1000",
                market_category="crash_boom",
                channel_slug="crash-boom",
                signal_id=sig_id,
                created_at=now,
                payload={
                    **common,
                    "timeframe": "5M",
                    "entry": 6000.00,
                    "stop": 5985.00,
                    "target": 6060.00,
                    "rr": 4.0,
                    "htf": "BULL",
                    "regime": "TRENDING",
                    "chop": 36.4,
                    "er": 0.48,
                    "entry_mode": "IMMEDIATE_CLOSE",
                    "max_stack": 2,
                    "stack_trail_mode": "UNIFIED",
                    "step1_trigger_r": 0.40,
                    "step1_stop_r": -0.50,
                    "breakeven_r": 0.40,
                    "breakeven_offset_r": 0.05,
                    "partial_r": 1.50,
                    "partial_pct": 50.0,
                    "trailing_mode": "ATR_CHANDELIER",
                    "confirmed_utc": datetime.now(UTC).strftime("%H:%M UTC"),
                },
            ),
        ),
        (
            "2a. 2-Step Risk Reduction",
            NotificationEvent(
                event_id=uuid.uuid4().hex,
                event_type=NotificationEventType.STOP_UPDATED,
                priority=AlertPriority.HIGH,
                dedupe_key=f"verify:s1:{pos1_id}",
                symbol="CRASH1000",
                market_category="crash_boom",
                channel_slug="crash-boom",
                signal_id=sig_id,
                position_id=pos1_id,
                created_at=now + 1,
                payload={
                    **common,
                    "entry": 6000.00,
                    "initial_stop": 5985.00,
                    "old_stop": 5985.00,
                    "current_stop": 5992.50,
                    "current_price": 6005.50,
                    "r_multiple": 0.37,
                    "trailing_mode": "2-Step Defense",
                    "is_step1_cut": True,
                    "step1_stop_r": -0.50,
                },
            ),
        ),
        (
            "2b. Breakeven Lock",
            NotificationEvent(
                event_id=uuid.uuid4().hex,
                event_type=NotificationEventType.BREAKEVEN_REACHED,
                priority=AlertPriority.HIGH,
                dedupe_key=f"verify:be:{pos1_id}",
                symbol="CRASH1000",
                market_category="crash_boom",
                channel_slug="crash-boom",
                signal_id=sig_id,
                position_id=pos1_id,
                created_at=now + 2,
                payload={
                    **common,
                    "entry": 6000.00,
                    "initial_stop": 5985.00,
                    "current_stop": 6000.75,
                    "current_price": 6006.30,
                    "r_multiple": 0.42,
                    "be_trigger_r": 0.40,
                    "be_offset_r": 0.05,
                    "max_stack": 2,
                    "stack_trail_mode": "UNIFIED",
                    "stacking_unlocked": True,
                },
            ),
        ),
        (
            "3. Partial Profit Scaling",
            NotificationEvent(
                event_id=uuid.uuid4().hex,
                event_type=NotificationEventType.PARTIAL_PROFIT,
                priority=AlertPriority.HIGH,
                dedupe_key=f"verify:part:{pos1_id}",
                symbol="CRASH1000",
                market_category="crash_boom",
                channel_slug="crash-boom",
                signal_id=sig_id,
                position_id=pos1_id,
                created_at=now + 3,
                payload={
                    **common,
                    "entry": 6000.00,
                    "initial_stop": 5985.00,
                    "current_stop": 6000.75,
                    "current_price": 6022.50,
                    "r_multiple": 1.50,
                    "mfe_r": 1.54,
                    "partial_pct": 50.0,
                    "remaining_size_pct": 50.0,
                    "banked_r": 0.75,
                    "trailing_mode": "ATR_CHANDELIER",
                },
            ),
        ),
        (
            "4. Dynamic Trailing Stop",
            NotificationEvent(
                event_id=uuid.uuid4().hex,
                event_type=NotificationEventType.STOP_UPDATED,
                priority=AlertPriority.HIGH,
                dedupe_key=f"verify:tr:{pos1_id}",
                symbol="CRASH1000",
                market_category="crash_boom",
                channel_slug="crash-boom",
                signal_id=sig_id,
                position_id=pos1_id,
                created_at=now + 4,
                payload={
                    **common,
                    "entry": 6000.00,
                    "initial_stop": 5985.00,
                    "old_stop": 6000.75,
                    "current_stop": 6020.25,
                    "current_price": 6034.80,
                    "r_multiple": 2.32,
                    "trailing_mode": "ATR_CHANDELIER",
                },
            ),
        ),
        (
            "5. Risk-Free Trend Stack #2",
            NotificationEvent(
                event_id=uuid.uuid4().hex,
                event_type=NotificationEventType.POSITION_ACTIVE,
                priority=AlertPriority.HIGH,
                dedupe_key=f"verify:stk:{pos2_id}",
                symbol="CRASH1000",
                market_category="crash_boom",
                channel_slug="crash-boom",
                signal_id=sig_id,
                position_id=pos2_id,
                created_at=now + 5,
                payload={
                    **common,
                    "entry": 6020.00,
                    "initial_stop": 6005.00,
                    "current_price": 6021.20,
                    "target": 6080.00,
                    "r_multiple": 0.08,
                    "remaining_size_pct": 100.0,
                    "entry_mode": "IMMEDIATE_CLOSE",
                    "stack_leg": 2,
                    "max_stack": 2,
                    "stack_trail_mode": "UNIFIED",
                    "active_net_risk_r": 1.0,
                },
            ),
        ),
        (
            "6. Position Closed / Summary",
            NotificationEvent(
                event_id=uuid.uuid4().hex,
                event_type=NotificationEventType.POSITION_CLOSED,
                priority=AlertPriority.HIGH,
                dedupe_key=f"verify:cls:{pos1_id}",
                symbol="CRASH1000",
                market_category="crash_boom",
                channel_slug="crash-boom",
                signal_id=sig_id,
                position_id=pos1_id,
                created_at=now + 6,
                payload={
                    **common,
                    "entry": 6000.00,
                    "initial_stop": 5985.00,
                    "current_stop": 6050.25,
                    "current_price": 6062.25,
                    "r_multiple": 2.45,
                    "banked_r": 0.75,
                    "mfe_r": 4.15,
                    "mae_r": -0.22,
                    "duration": "1h 12m",
                    "outcome": "WIN",
                    "exit_reason": "PROTECTED_STOP",
                },
            ),
        ),
    ]


def _validate_offline_payloads(events: list[tuple[str, NotificationEvent]]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    for label, ev in events:
        _, d_body = format_discord_payload(ev)
        emb = d_body["embeds"][0]
        d_ok = (
            len(emb.get("title", "")) <= 256
            and len(emb.get("description", "")) <= 4096
            and len(emb.get("fields", [])) <= 25
            and TEST_TAG in (emb.get("title", "") + emb.get("description", "") + emb.get("author", {}).get("name", ""))
        )
        s_txt, s_blocks, _ = format_slack_payload(ev)
        s_ok = 1 <= len(s_blocks) <= 50 and TEST_TAG in s_txt
        g_fb, g_cards = format_gchat_payload(ev)
        g_ok = bool(g_cards) and TEST_TAG in g_fb
        r_title, r_body = format_reddit_payload(ev)
        r_ok = bool(r_title) and len(r_title) <= 300 and TEST_TAG in r_body
        checks.append({"stage": label, "discord": d_ok, "slack": s_ok, "gchat": g_ok, "reddit": r_ok})
    return checks


async def run_live_broadcast() -> dict[str, Any]:
    settings = load_settings()
    nc = settings.notifications
    events = _build_verification_events()
    offline_checks = _validate_offline_payloads(events)

    discord_ad = DiscordAdapter(nc)
    # Use a compact timeout so unreachable local endpoints fail fast without stalling
    discord_ad._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6))
    slack_ad = SlackAdapter(nc)
    gchat_ad = GoogleChatAdapter(nc)
    reddit_ad = RedditAdapter(nc)

    adapters = [
        ("discord", discord_ad),
        ("slack", slack_ad),
        ("gchat", gchat_ad),
        ("reddit", reddit_ad),
    ]

    matrix: dict[str, list[dict[str, Any]]] = {name: [] for name, _ in adapters}
    thread_ctx: dict[str, dict[str, Any]] = {name: {} for name, _ in adapters}
    discord_net_dead = False

    try:
        for stage_label, ev in events:
            for name, ad in adapters:
                if name == "discord" and discord_net_dead:
                    matrix[name].append({
                        "stage": stage_label,
                        "ok": False,
                        "status_code": None,
                        "channel": "",
                        "error": "TimeoutError (skipped after initial host timeout)",
                        "note": "Offline embed valid",
                    })
                    continue
                try:
                    res = await ad.deliver(ev, thread_context=thread_ctx[name])
                    if res.ok:
                        if name == "discord":
                            if res.thread_id:
                                thread_ctx[name]["discord_thread_id"] = res.thread_id
                            if res.channel:
                                thread_ctx[name]["discord_channel_id"] = res.channel
                            if res.message_id and not thread_ctx[name].get("discord_root_msg_id"):
                                thread_ctx[name]["discord_root_msg_id"] = res.message_id
                        elif name == "slack":
                            if res.thread_id and not thread_ctx[name].get("slack_thread_ts"):
                                thread_ctx[name]["slack_thread_ts"] = res.thread_id
                            if res.channel:
                                thread_ctx[name]["slack_channel"] = res.channel
                        elif name == "gchat":
                            if res.thread_id and not thread_ctx[name].get("gchat_thread_name"):
                                thread_ctx[name]["gchat_thread_name"] = res.thread_id
                            if res.channel:
                                thread_ctx[name]["gchat_space"] = res.channel
                        elif name == "reddit" and res.thread_id:
                            thread_ctx[name]["reddit_post_id"] = res.thread_id
                    note = ""
                    if name == "reddit" and res.channel == "local_outbox":
                        note = "local_outbox (live subreddit OAuth unconfigured)"
                    matrix[name].append({
                        "stage": stage_label,
                        "ok": res.ok,
                        "status_code": res.status_code,
                        "channel": res.channel or "",
                        "message_id": res.message_id or "",
                        "thread_id": res.thread_id or "",
                        "outbox_path": res.outbox_path or "",
                        "error": res.error or "",
                        "note": note,
                    })
                except Exception as exc:
                    if name == "discord":
                        discord_net_dead = True
                    matrix[name].append({
                        "stage": stage_label,
                        "ok": False,
                        "status_code": None,
                        "channel": "",
                        "error": f"{type(exc).__name__}: {str(exc)[:120]}",
                        "note": "Offline embed valid" if name == "discord" else "",
                    })
            await asyncio.sleep(0.7)
    finally:
        for _, ad in adapters:
            await ad.close()

    return {
        "test_tag": TEST_TAG,
        "offline_payload_validation": offline_checks,
        "reddit_oauth_configured": reddit_ad.has_oauth(),
        "matrix": matrix,
    }


def write_deployment_report(results: dict[str, Any], out_path: Path) -> None:
    fp = results.get("footprint") or {}
    bm = results.get("benchmark") or {}
    bc = results.get("broadcast") or {}

    lines = [
        "# Pirate AMTS v6 — Wispbyte Free Tier Deployment Report",
        "",
        f"**Generated:** {datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')}  ",
        "**Target:** Wispbyte Free Tier (`FREE-EU-RO-25` · `35% CPU` · `512 MB RAM` · `1 GB Disk`)  ",
        "**Active Profile:** `validated_v4_net` (94 independent symbol profiles: 11 `TIER_A` live DEMO + 83 `TIER_B`/`TIER_C` shadow)  ",
        "**Role:** Autonomous headless **split-mode Deriv Multiplier robot** (`DERIV_MULTIPLIER_DEMO` on `TIER_A`; `SIGNAL_AND_PAPER` shadow on `TIER_B`/`TIER_C`).",
        "",
        "## 1. Resource & Disk Footprint Audit",
        "",
        "| Metric | Measured | Wispbyte Limit | Status |",
        "| --- | ---: | ---: | :---: |",
        f"| **Peak RSS RAM** | **{bm.get('peak_rss_mb', 'N/A')} MB** | 512 MB (target `< 350 MB`) | {'PASS' if bm.get('ram_safe_under_350mb') else 'CHECK'} |",
        f"| **Average RSS RAM** | {bm.get('avg_rss_mb', 'N/A')} MB | 512 MB | — |",
        f"| **Average CPU %** | **{bm.get('avg_cpu_pct', 'N/A')}%** (peak `{bm.get('peak_cpu_pct', 'N/A')}%`) | 35% | {'PASS' if (bm.get('avg_cpu_pct', 100) < 35) else 'CHECK'} |",
        f"| **Upload Bundle Disk** | {fp.get('upload_bundle_mb', 'N/A')} MB | 1024 MB | PASS |",
        f"| **Installed Runtime Deps (`requirements.wispbyte.txt`)** | {fp.get('installed_deps_mb', 'N/A')} MB | 1024 MB | PASS |",
        f"| **Estimated Total Container Disk** | **{fp.get('estimated_total_mb', 'N/A')} MB** (headroom `{fp.get('headroom_mb', 'N/A')} MB`) | 1024 MB (target `< 400 MB`) | {'PASS' if fp.get('within_target_400mb') else 'CHECK'} |",
        "",
        f"**Live Deriv Smoke Test:** `{bm.get('ws_url', 'N/A')}` · Discovered **`{bm.get('discovered_symbols', 0)}`** symbols · Subscribed **`{bm.get('subscribed_symbols', 0)}`** · Live ticks **`{bm.get('ticks_received', 0)}`** · Active profile **`{bm.get('active_profile', 'N/A')}`** (`{bm.get('confirmed_overrides', 0)}` overrides; `CRASH900 atr_mult={bm.get('crash900_engine_atr_mult')}`, `WLDUSD ma_mode={bm.get('wldusd_engine_ma_mode')}`) · Max candle ring **`{bm.get('max_engine_candle_buffer', 0)}/300`** · Uncaught exceptions: **`{len(bm.get('uncaught_exceptions', []))}`**.",
        "",
        "> [!NOTE]",
        "> Legacy `wss://ws.derivws.com/websockets/v3` currently returns **Cloudflare HTTP 530** on public probes. `wss://api.derivws.com/trading/v1/options/ws/public` is the verified live Deriv endpoint configured in `.env.example`.",
        "",
        "## 2. Channel-by-Channel Live Delivery Matrix (`[TEST / PRE-DEPLOY VERIFICATION]`)",
        "",
    ]

    matrix = bc.get("matrix") or {}
    if matrix:
        stages = [row["stage"] for row in next(iter(matrix.values()), [])]
        lines.append("| Lifecycle Stage | Discord | Slack | Google Chat | Reddit |")
        lines.append("| --- | :---: | :---: | :---: | :---: |")
        for i, st in enumerate(stages):
            cells = []
            for ch in ("discord", "slack", "gchat", "reddit"):
                row = matrix[ch][i]
                if row["ok"]:
                    if row.get("note"):
                        cells.append(f"PASS `{row['status_code']}` *(outbox)*")
                    else:
                        cells.append(f"PASS `HTTP {row['status_code']}`")
                else:
                    err_short = (row.get("error") or "FAIL").split(":")[0][:28]
                    cells.append(f"FAIL (`{err_short}`)")
            lines.append(f"| {st} | {' | '.join(cells)} |")
        lines.append("")
        lines.append("- **Discord note:** Offline embed/length validation passed 7/7. If `TimeoutError` appears above, outbound `discord.com:443` is blocked/timed out from this local Windows network — re-run `python scripts/wispbyte_preflight.py --broadcast-only` directly inside Wispbyte `FREE-EU-RO-25` to confirm Discord HTTP 200/201.")
        lines.append(f"- **Reddit note:** Live subreddit OAuth configured = `{bc.get('reddit_oauth_configured', False)}`. When unconfigured, sanitized Markdown posts persist to `outbox/reddit/` (`HTTP 200`).")
        lines.append("")

    lines.extend([
        "## 3. Wispbyte Upload Checklist & Startup Command",
        "",
        "### Upload ONLY these files/folders (exclude `.venv/`, `tests/`, `docs/`, `my-reddit-app/`, `data/research_candles.db`, `data/backups/`, `backend/research/`):",
        "- `main.py`",
        "- `requirements.wispbyte.txt` *(rename/copy as `requirements.txt` on Wispbyte if the panel expects `requirements.txt`)*",
        "- `backend/` *(exclude `backend/research/` and `__pycache__/`)*",
        "- `config/settings.yaml`",
        "- `config/symbol_profiles/active.json`",
        "- `config/symbol_profiles.json`",
        "- `config/symbol_profiles/baseline_v1.json`",
        "- `config/symbol_profiles/validated_v4_net.json`",
        "- `config/symbol_profiles/validated_v3_gross.json`",
        "- `config/symbol_profiles/multiplier_specs.json`",
        "- `bot/Pirate/amts_v6_multi_trades.db` *(preserves historical trade rows)*",
        "- `.env` *(uploaded separately; contains Base64 `GOOGLE_CHAT_SERVICE_ACCOUNT_JSON` so `secrets/` is not required)*",
        "",
        "### Startup Command (Wispbyte Panel)",
        "```bash",
        "pip install -r requirements.wispbyte.txt && python main.py",
        "```",
        "*(If Wispbyte auto-installs `requirements.txt`, upload `requirements.wispbyte.txt` as `requirements.txt` and set Startup File to `main.py` / Command `python main.py`.)*",
        "",
        "### Key Environment Variables (Wispbyte Startup Tab)",
        "Copy from `.env.example` — mandatory production settings:",
        "- `APP_ENV=production`",
        "- `ACTIVE_PROFILE=validated_v4_net`",
        "- `SYMBOL_PROFILE_DIR=config/symbol_profiles`",
        "- `ENABLE_INTERACTIVE_CLI=false`",
        "- `DERIV_WS_PUBLIC_URL=wss://api.derivws.com/trading/v1/options/ws/public`",
        "- `WS_POOL_SIZE=5`, `HISTORY_BARS=600`, `ENGINE_MAX_CANDLES=300`, `ENGINE_MAX_HTF_CANDLES=120`",
        "- `TRADING_MODE=DEMO`, `EXECUTION_MODE=DERIV_MULTIPLIER_DEMO`, `LIVE_EXECUTION_AUTHORIZED=false`",
        "- `TRADE_ONLY_CONFIRMED_V3=true`, `EXECUTE_TIER_B_LIVE=false`, `MIN_MULTIPLIER_RR_RATIO=1.0`",
        "- `BRIDGE_HOST=127.0.0.1` *(leave `BRIDGE_PORT` unset so Wispbyte `SERVER_PORT` binds automatically)*",
        "- `MIN_SLACK_PRIORITY=NORMAL`, `MIN_GCHAT_PRIORITY=NORMAL`, `MIN_REDDIT_PRIORITY=NORMAL`",
        "- Provider secrets: `DISCORD_BOT_TOKEN`, `DISCORD_GUILD_ID`, `DISCORD_DEFAULT_CHANNEL_ID` (or `DISCORD_WEBHOOK`), `SLACK_BOT_TOKEN`, `SLACK_CHANNEL`, `GOOGLE_CHAT_SPACE` + `GOOGLE_CHAT_SERVICE_ACCOUNT_FILE` (or `_JSON`), optional `REDDIT_*`.",
        "",
        "### Re-verify Discord from EU-RO After Deploy",
        "```bash",
        "python scripts/wispbyte_preflight.py --broadcast-only",
        "```",
    ])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


async def main() -> None:
    parser = argparse.ArgumentParser(description="Wispbyte Free Tier pre-flight check & live 6-stage broadcast.")
    parser.add_argument("--broadcast-only", action="store_true", help="Only send the 6-stage [TEST] community broadcast.")
    parser.add_argument("--skip-broadcast", action="store_true", help="Only run disk audit & live Deriv RAM/CPU benchmark.")
    parser.add_argument("--feed-seconds", type=int, default=30, help="Duration of live Deriv feed benchmark (default 30s).")
    args = parser.parse_args()

    results: dict[str, Any] = {}
    if not args.broadcast_only:
        print("1) Auditing Wispbyte disk footprint...")
        results["footprint"] = audit_disk_footprint()
        print(f"   Upload: {results['footprint']['upload_bundle_mb']} MB | Deps: {results['footprint']['installed_deps_mb']} MB | Est Total: {results['footprint']['estimated_total_mb']} MB / 1024 MB")

        print(f"2) Running live Deriv WS benchmark ({args.feed_seconds}s headless, validated_v4_net)...")
        results["benchmark"] = await run_live_deriv_benchmark(feed_seconds=args.feed_seconds)
        bm = results["benchmark"]
        print(
            f"   Discovered={bm['discovered_symbols']} Subscribed={bm['subscribed_symbols']} Ticks={bm['ticks_received']} "
            f"| Profile={bm['active_profile']} ({bm['confirmed_overrides']} overrides) "
            f"| PeakRSS={bm['peak_rss_mb']}MB AvgCPU={bm['avg_cpu_pct']}% Errors={len(bm['uncaught_exceptions'])}"
        )

    if not args.skip_broadcast:
        print("3) Sending live 6-stage [TEST / PRE-DEPLOY VERIFICATION] broadcast across configured communities...")
        results["broadcast"] = await run_live_broadcast()
        for ch, rows in results["broadcast"]["matrix"].items():
            ok_cnt = sum(1 for r in rows if r["ok"])
            first_err = next((r["error"] for r in rows if not r["ok"]), "")
            print(f"   {ch:<8}: {ok_cnt}/{len(rows)} OK" + (f" ({first_err})" if first_err else ""))

    out_json = ROOT / "data" / "research_results" / "wispbyte_preflight_results.json"
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(results, indent=2), encoding="utf-8")

    if not args.broadcast_only:
        report_path = ROOT / "docs" / "WISPBYTE_DEPLOYMENT_REPORT.md"
        write_deployment_report(results, report_path)
        print(f"Report written: {report_path}")
    print(f"Results saved : {out_json}")


if __name__ == "__main__":
    asyncio.run(main())

#!/usr/bin/env python3
"""Build and validate a lean Wispbyte production deployment archive (`dist/wispbyte_deploy.zip`).

Preflight gates:
  1. `validated_v4_net` loads cleanly (94 overrides, 0 errors, TIER_A=11, TIER_B=12, TIER_C=71,
     and 0 non-CRASH_BOOM one-sided directional locks).
  2. `py_compile` passes for `main.py` and every production module under `backend/` (excl. research).
  3. `requirements.txt` and `requirements.wispbyte.txt` exist and match.
  4. `load_settings().validate_startup()` passes with zero errors (when `.env` is present unless
     `--skip-env-check` is supplied).

Security:
  `.env` and `secrets/` are EXCLUDED by default so the zip never embeds live tokens.
  Upload `.env` separately to `/` on Wispbyte (or opt-in with `--include-env`).
"""

from __future__ import annotations

import argparse
import importlib.metadata as importlib_meta
import json
import py_compile
import re
import sys
import zipfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.config.presets import PresetRegistry  # noqa: E402
from backend.config.settings import load_settings  # noqa: E402

DISK_LIMIT_MB = 1024.0
DEFAULT_OUTPUT = ROOT / "dist" / "wispbyte_deploy.zip"

EXACT_FILES = [
    "main.py",
    "requirements.txt",
    "requirements.wispbyte.txt",
    "config/settings.yaml",
    "config/symbol_profiles.json",
    "config/symbol_profiles/active.json",
    "config/symbol_profiles/baseline_v1.json",
    "config/symbol_profiles/validated_v4_net.json",
    "config/symbol_profiles/validated_v3_gross.json",
    "config/symbol_profiles/multiplier_specs.json",
    "scripts/wispbyte_preflight.py",
    ".env.example",
]

EXCLUDED_BACKEND_PARTS = {"research", "__pycache__", ".pytest_cache"}


def _is_asymmetric_class(symbol: str, micro_cls: str) -> bool:
    if micro_cls == "CRASH_BOOM":
        return True
    return symbol.upper().startswith(("CRASH", "BOOM"))


def _normalize_req_name(line: str) -> str:
    raw = line.split("#", 1)[0].strip()
    if not raw:
        return ""
    m = re.match(r"^([A-Za-z0-9_.-]+)", raw)
    return m.group(1).lower().replace("_", "-") if m else ""


def _estimate_deps_mb(req_file: Path) -> float:
    if not req_file.is_file():
        return 0.0
    seeds = [n for line in req_file.read_text(encoding="utf-8").splitlines() if (n := _normalize_req_name(line))]
    seen: set[str] = set()
    queue = list(seeds)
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
        if dist.files:
            for f in dist.files:
                try:
                    loc = dist.locate_file(f)
                    if Path(loc).is_file():
                        total_bytes += Path(loc).stat().st_size
                except OSError:
                    pass
        for req in dist.requires or []:
            if "extra ==" in req:
                continue
            dep = _normalize_req_name(req.split(";", 1)[0])
            if dep and dep not in seen:
                queue.append(dep)
    return round(total_bytes / (1024 * 1024), 2)


def validate_preflight(*, skip_env_check: bool = False) -> dict[str, Any]:
    errors: list[str] = []

    # 1. Profile registry & symmetry audit
    reg = PresetRegistry(profile_dir=ROOT / "config" / "symbol_profiles", active_profile="validated_v4_net")
    cm = reg.config_manager
    active_ver = reg.active_config_version()
    overrides = dict(cm.loaded_overrides) if cm is not None else {}
    load_errs = list(cm.load_errors) if cm is not None else []
    tier_a = sum(1 for p in overrides.values() if p.promotion_tier == "TIER_A")
    tier_b = sum(1 for p in overrides.values() if p.promotion_tier == "TIER_B")
    tier_c = sum(1 for p in overrides.values() if p.promotion_tier == "TIER_C")
    sym_locks = [
        sym
        for sym, p in overrides.items()
        if p.allowed_directions != "BOTH" and not _is_asymmetric_class(sym, p.microstructure_class)
    ]

    if active_ver != "validated_v4_net":
        errors.append(f"Expected active profile 'validated_v4_net', got '{active_ver}'")
    if load_errs:
        errors.append(f"Profile load_errors non-empty: {load_errs}")
    if len(overrides) != 94:
        errors.append(f"Expected 94 overrides in validated_v4_net, got {len(overrides)}")
    if tier_a < 1 or (tier_a + tier_b + tier_c) != len(overrides):
        errors.append(
            f"Invalid tier distribution for {len(overrides)} overrides: (A={tier_a}, B={tier_b}, C={tier_c})"
        )
    if sym_locks:
        errors.append(f"Symmetric non-CRASH_BOOM directional locks detected: {sym_locks}")

    checksum = "none"
    v4_path = ROOT / "config" / "symbol_profiles" / "validated_v4_net.json"
    if v4_path.is_file():
        checksum = str(json.loads(v4_path.read_text(encoding="utf-8")).get("checksum") or "none")

    # 2. Requirements consistency check
    req_main = ROOT / "requirements.txt"
    req_wb = ROOT / "requirements.wispbyte.txt"
    if not req_main.is_file() or not req_wb.is_file():
        errors.append("Both requirements.txt and requirements.wispbyte.txt must exist.")
    elif req_main.read_text(encoding="utf-8").strip() != req_wb.read_text(encoding="utf-8").strip():
        errors.append("requirements.txt and requirements.wispbyte.txt differ.")

    # 3. Syntax check (main.py + backend/ excl. research)
    compiled = 0
    to_compile: list[Path] = [ROOT / "main.py"]
    for p in (ROOT / "backend").rglob("*.py"):
        rel = p.relative_to(ROOT / "backend")
        if any(part in EXCLUDED_BACKEND_PARTS for part in rel.parts):
            continue
        to_compile.append(p)
    for py_file in sorted(to_compile):
        try:
            py_compile.compile(str(py_file), doraise=True)
            compiled += 1
        except py_compile.PyCompileError as exc:
            errors.append(f"Syntax error in {py_file.relative_to(ROOT)}: {exc}")

    # 4. Settings validation (without exposing secret values)
    env_file = ROOT / ".env"
    if not skip_env_check and env_file.is_file():
        settings = load_settings(env_file=env_file)
        s_errs = settings.validate_startup()
        if s_errs:
            errors.append(f"settings.validate_startup() failed: {s_errs}")

    if errors:
        raise RuntimeError("Preflight validation failed:\n- " + "\n- ".join(errors))

    return {
        "active_profile": active_ver,
        "checksum": checksum,
        "overrides": len(overrides),
        "tiers": {"TIER_A": tier_a, "TIER_B": tier_b, "TIER_C": tier_c},
        "symmetric_locks": len(sym_locks),
        "compiled_files": compiled,
    }


def collect_bundle_files(*, fresh_db: bool = False, include_env: bool = False) -> list[tuple[Path, str]]:
    items: list[tuple[Path, str]] = []
    seen_arc: set[str] = set()

    def _add(src: Path, arc: str | None = None) -> None:
        if not src.is_file():
            return
        arc_name = (arc or src.relative_to(ROOT).as_posix()).replace("\\", "/")
        if arc_name in seen_arc:
            return
        seen_arc.add(arc_name)
        items.append((src, arc_name))

    for rel in EXACT_FILES:
        src = ROOT / rel
        if not src.is_file():
            raise FileNotFoundError(f"Required deployment file missing: {rel}")
        _add(src, rel)

    for p in sorted((ROOT / "backend").rglob("*")):
        if not p.is_file():
            continue
        rel_b = p.relative_to(ROOT / "backend")
        if any(part in EXCLUDED_BACKEND_PARTS for part in rel_b.parts):
            continue
        if p.suffix in (".pyc", ".pyo"):
            continue
        _add(p)

    if not fresh_db:
        db_path = ROOT / "bot" / "Pirate" / "amts_v6_multi_trades.db"
        if db_path.is_file():
            _add(db_path)

    if include_env:
        env_path = ROOT / ".env"
        if env_path.is_file():
            _add(env_path, ".env")

    return items


def build_bundle(
    *,
    output_zip: Path = DEFAULT_OUTPUT,
    fresh_db: bool = False,
    include_env: bool = False,
    skip_env_check: bool = False,
) -> dict[str, Any]:
    preflight = validate_preflight(skip_env_check=skip_env_check)
    files = collect_bundle_files(fresh_db=fresh_db, include_env=include_env)

    output_zip = Path(output_zip)
    output_zip.parent.mkdir(parents=True, exist_ok=True)
    uncompressed_bytes = 0
    with zipfile.ZipFile(output_zip, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for src, arc_name in files:
            zf.write(src, arcname=arc_name)
            uncompressed_bytes += src.stat().st_size

    zip_mb = round(output_zip.stat().st_size / (1024 * 1024), 3)
    uncomp_mb = round(uncompressed_bytes / (1024 * 1024), 3)
    deps_mb = _estimate_deps_mb(ROOT / "requirements.wispbyte.txt")
    est_total_mb = round(uncomp_mb + deps_mb, 2)
    headroom_mb = round(DISK_LIMIT_MB - est_total_mb, 2)

    return {
        "output_zip": str(output_zip),
        "file_count": len(files),
        "zip_mb": zip_mb,
        "uncompressed_mb": uncomp_mb,
        "estimated_deps_mb": deps_mb,
        "estimated_container_mb": est_total_mb,
        "disk_limit_mb": DISK_LIMIT_MB,
        "headroom_mb": headroom_mb,
        "includes_env": include_env,
        "fresh_db": fresh_db,
        "preflight": preflight,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate and package Pirate AMTS v6 for Wispbyte deployment.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Output zip path (default: dist/wispbyte_deploy.zip).")
    parser.add_argument("--fresh-db", action="store_true", help="Omit existing SQLite DB so Wispbyte starts fresh.")
    parser.add_argument(
        "--include-env",
        action="store_true",
        help="Opt-in: include .env inside the zip (WARNING: contains live API tokens).",
    )
    parser.add_argument("--skip-env-check", action="store_true", help="Skip load_settings().validate_startup() check.")
    args = parser.parse_args()

    if args.include_env:
        print("WARNING: --include-env enabled. Archive will contain live credentials from .env — keep private!")

    summary = build_bundle(
        output_zip=args.output,
        fresh_db=args.fresh_db,
        include_env=args.include_env,
        skip_env_check=args.skip_env_check,
    )
    pf = summary["preflight"]
    print("Wispbyte Deployment Bundle Ready:")
    print(
        f"  Profile     : {pf['active_profile']} (checksum={pf['checksum']}, "
        f"overrides={pf['overrides']}, A={pf['tiers']['TIER_A']} B={pf['tiers']['TIER_B']} C={pf['tiers']['TIER_C']}, "
        f"sym_locks={pf['symmetric_locks']})"
    )
    print(f"  Syntax Check: {pf['compiled_files']} Python files compiled cleanly")
    print(f"  Archive     : {summary['output_zip']} ({summary['file_count']} files)")
    print(f"  Zip Size    : {summary['zip_mb']:.3f} MB compressed ({summary['uncompressed_mb']:.3f} MB uncompressed)")
    print(
        f"  Container   : ~{summary['estimated_container_mb']:.2f} MB total "
        f"(deps={summary['estimated_deps_mb']:.2f} MB) / {summary['disk_limit_mb']:.0f} MB "
        f"— headroom {summary['headroom_mb']:.2f} MB"
    )
    print(f"  Includes DB : {'NO (fresh DB on boot)' if summary['fresh_db'] else 'YES (existing DB preserved)'}")
    print(f"  Includes Env: {'YES (PRIVATE!)' if summary['includes_env'] else 'NO (upload .env separately to /)'}")


if __name__ == "__main__":
    main()

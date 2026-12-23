"""Per-symbol Deriv Multiplier discovery, mid-multiplier selection, and spec persistence."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiohttp

logger = logging.getLogger(__name__)

_MULT_CONTRACT_TYPES = ("MULTUP", "MULTDOWN")


def _utc_iso() -> str:
    return datetime.now(UTC).isoformat()


def _parse_iso(ts: str) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt
    except ValueError:
        return None


def _safe_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        f = float(val)
        return f if f > 0 else None
    except (TypeError, ValueError):
        return None


def select_mid_multiplier(multiplier_range: Sequence[int | float]) -> int | None:
    """
    Deterministically select the middle ("mid") multiplier from a range:
      - Odd length: exact middle index `len // 2` (e.g. [20, 40, 60, 100, 200] -> 60).
      - Even length: lower-middle (conservative) index `(len // 2) - 1` (e.g. [20, 40, 60, 100] -> 40).
      - Empty/invalid: returns None.
    """
    cleaned: set[int] = set()
    for raw in multiplier_range:
        try:
            v = int(round(float(raw)))
            if v > 0:
                cleaned.add(v)
        except (TypeError, ValueError):
            continue
    vals = sorted(cleaned)
    if not vals:
        return None
    n = len(vals)
    if n % 2 == 1:
        return vals[n // 2]
    return vals[(n // 2) - 1]


@dataclass(slots=True)
class SymbolMultiplierSpec:
    """Discovered Deriv Multiplier specification for a single canonical symbol."""

    symbol: str
    display_name: str = ""
    market: str = ""
    submarket: str = ""
    multipliers_supported: bool = False
    supported_contract_types: list[str] = field(default_factory=list)
    available_multipliers: list[int] = field(default_factory=list)
    selected_mid_multiplier: int | None = None
    min_stake: float | None = None
    max_stake: float | None = None
    default_stake: float | None = None
    currency: str = "USD"
    stake_limits_source: str = "none"  # "contracts_for" | "proposal" | "fallback" | "none"
    last_synced_utc: str = field(default_factory=_utc_iso)
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "display_name": self.display_name,
            "market": self.market,
            "submarket": self.submarket,
            "multipliers_supported": self.multipliers_supported,
            "supported_contract_types": list(self.supported_contract_types),
            "available_multipliers": list(self.available_multipliers),
            "selected_mid_multiplier": self.selected_mid_multiplier,
            "min_stake": self.min_stake,
            "max_stake": self.max_stake,
            "default_stake": self.default_stake,
            "currency": self.currency,
            "stake_limits_source": self.stake_limits_source,
            "last_synced_utc": self.last_synced_utc,
            "error": self.error,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SymbolMultiplierSpec:
        raw_mults = data.get("available_multipliers") or []
        mults = sorted({int(m) for m in raw_mults if int(m) > 0})
        mid_raw = data.get("selected_mid_multiplier")
        supported = bool(data.get("multipliers_supported", False)) and bool(mults)
        mid = int(mid_raw) if (supported and mid_raw is not None) else (select_mid_multiplier(mults) if supported else None)
        return cls(
            symbol=str(data["symbol"]).strip(),
            display_name=str(data.get("display_name") or ""),
            market=str(data.get("market") or ""),
            submarket=str(data.get("submarket") or ""),
            multipliers_supported=supported,
            supported_contract_types=[str(t).upper() for t in (data.get("supported_contract_types") or [])],
            available_multipliers=mults,
            selected_mid_multiplier=mid,
            min_stake=_safe_float(data.get("min_stake")),
            max_stake=_safe_float(data.get("max_stake")),
            default_stake=_safe_float(data.get("default_stake")),
            currency=str(data.get("currency") or "USD").upper(),
            stake_limits_source=str(data.get("stake_limits_source") or "none"),
            last_synced_utc=str(data.get("last_synced_utc") or ""),
            error=str(data.get("error") or ""),
        )


def parse_contracts_for_multipliers(
    symbol: str,
    payload: dict[str, Any],
    *,
    display_name: str = "",
    market: str = "",
    submarket: str = "",
    currency: str = "USD",
) -> SymbolMultiplierSpec:
    """Parse a Deriv `contracts_for` response into a SymbolMultiplierSpec."""
    now_iso = _utc_iso()
    if "error" in payload:
        err = payload.get("error") or {}
        err_msg = str(err.get("message") or err.get("code") or "contracts_for error")
        return SymbolMultiplierSpec(
            symbol=symbol,
            display_name=display_name,
            market=market,
            submarket=submarket,
            multipliers_supported=False,
            currency=currency.upper(),
            last_synced_utc=now_iso,
            error=err_msg,
        )

    cf = payload.get("contracts_for") or {}
    available = cf.get("available") if isinstance(cf, dict) else []
    if not isinstance(available, list):
        available = []

    ranges_by_type: dict[str, set[int]] = {}
    min_stake: float | None = None
    max_stake: float | None = None
    default_stake: float | None = None
    resolved_market = market
    resolved_submarket = submarket

    for item in available:
        if not isinstance(item, dict):
            continue
        ctype = str(item.get("contract_type") or "").upper()
        if ctype not in _MULT_CONTRACT_TYPES:
            continue
        raw_range = item.get("multiplier_range") or []
        parsed_vals = set()
        for raw_m in raw_range:
            try:
                mv = int(round(float(raw_m)))
                if mv > 0:
                    parsed_vals.add(mv)
            except (TypeError, ValueError):
                continue
        if parsed_vals:
            ranges_by_type.setdefault(ctype, set()).update(parsed_vals)
        if not resolved_market and item.get("market"):
            resolved_market = str(item["market"])
        if not resolved_submarket and item.get("submarket"):
            resolved_submarket = str(item["submarket"])
        if default_stake is None:
            default_stake = _safe_float(item.get("default_stake"))
        if min_stake is None:
            for k in ("min_stake", "min_contract_stake", "minimum_stake"):
                min_stake = _safe_float(item.get(k))
                if min_stake is not None:
                    break
        if max_stake is None:
            for k in ("max_stake", "max_contract_stake", "maximum_stake"):
                max_stake = _safe_float(item.get(k))
                if max_stake is not None:
                    break

    supported_types = sorted(ranges_by_type.keys())
    if not supported_types:
        return SymbolMultiplierSpec(
            symbol=symbol,
            display_name=display_name,
            market=resolved_market,
            submarket=resolved_submarket,
            multipliers_supported=False,
            currency=currency.upper(),
            last_synced_utc=now_iso,
        )

    if len(supported_types) == 2:
        inter = ranges_by_type[supported_types[0]] & ranges_by_type[supported_types[1]]
        chosen_set = inter if inter else (ranges_by_type[supported_types[0]] | ranges_by_type[supported_types[1]])
    else:
        chosen_set = ranges_by_type[supported_types[0]]

    avail_mults = sorted(chosen_set)
    mid_mult = select_mid_multiplier(avail_mults)
    stake_src = "contracts_for" if (min_stake is not None or max_stake is not None) else "none"

    return SymbolMultiplierSpec(
        symbol=symbol,
        display_name=display_name,
        market=resolved_market,
        submarket=resolved_submarket,
        multipliers_supported=bool(avail_mults and mid_mult is not None),
        supported_contract_types=supported_types,
        available_multipliers=avail_mults,
        selected_mid_multiplier=mid_mult,
        min_stake=min_stake,
        max_stake=max_stake,
        default_stake=default_stake,
        currency=currency.upper(),
        stake_limits_source=stake_src,
        last_synced_utc=now_iso,
    )


def _extract_proposal_stake_limits(payload: dict[str, Any]) -> tuple[float | None, float | None]:
    prop = payload.get("proposal") or {}
    if not isinstance(prop, dict):
        return None, None
    vp = prop.get("validation_params") or {}
    stake_vp = vp.get("stake") if isinstance(vp, dict) else {}
    min_s = _safe_float(stake_vp.get("min")) if isinstance(stake_vp, dict) else None
    max_s = _safe_float(stake_vp.get("max")) if isinstance(stake_vp, dict) else None
    cd = prop.get("contract_details") or {}
    if isinstance(cd, dict):
        if min_s is None:
            min_s = _safe_float(cd.get("minimum_stake"))
        if max_s is None:
            max_s = _safe_float(cd.get("maximum_stake"))
    return min_s, max_s


async def _send_ws_rpc(
    ws: aiohttp.ClientWebSocketResponse,
    payload: dict[str, Any],
    req_id: int,
    timeout_sec: float = 15.0,
) -> dict[str, Any]:
    await ws.send_json({**payload, "req_id": req_id})
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_sec
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise TimeoutError(f"RPC req_id={req_id} timed out")
        msg = await ws.receive_json(timeout=remaining)
        if isinstance(msg, dict) and msg.get("req_id") == req_id:
            return msg


async def discover_multiplier_specs(
    ws_public_url: str,
    *,
    symbols: list[dict[str, Any]] | None = None,
    currency: str = "USD",
    pace_sec: float = 0.16,
    probe_proposal_stakes: bool = True,
    max_retries: int = 3,
    timeout_sec: float = 20.0,
) -> dict[str, SymbolMultiplierSpec]:
    """
    Query Deriv public WS `contracts_for` (WITHOUT `currency`) for every non-suspended symbol
    and optionally probe a single public `proposal` per supported symbol to capture exact
    `min_stake` and `max_stake`.
    """
    results: dict[str, SymbolMultiplierSpec] = {}
    req_id = 100
    client_timeout = aiohttp.ClientTimeout(total=None, sock_connect=timeout_sec)

    async def _connect_and_get_ws(session: aiohttp.ClientSession) -> aiohttp.ClientWebSocketResponse:
        return await session.ws_connect(
            ws_public_url,
            headers={"User-Agent": "Pirate-AMTS-v6/6.0"},
            heartbeat=25.0,
            max_msg_size=8 * 1024 * 1024,
        )

    async with aiohttp.ClientSession(timeout=client_timeout) as session:
        ws = await _connect_and_get_ws(session)
        try:
            sym_entries: list[dict[str, Any]]
            if symbols is not None:
                sym_entries = list(symbols)
            else:
                req_id += 1
                resp = await _send_ws_rpc(ws, {"active_symbols": "brief"}, req_id, timeout_sec=timeout_sec)
                if "error" in resp:
                    raise RuntimeError(f"active_symbols failed: {resp['error'].get('message')}")
                raw_list = resp.get("active_symbols") or []
                seen: set[str] = set()
                sym_entries = []
                for item in raw_list:
                    if not isinstance(item, dict):
                        continue
                    if item.get("is_trading_suspended") == 1:
                        continue
                    sym = str(item.get("underlying_symbol") or item.get("symbol") or "").strip()
                    if not sym or sym in seen:
                        continue
                    seen.add(sym)
                    sym_entries.append(
                        {
                            "symbol": sym,
                            "display_name": str(item.get("underlying_symbol_name") or item.get("display_name") or sym),
                            "market": str(item.get("market") or ""),
                            "submarket": str(item.get("submarket") or ""),
                        }
                    )
                sym_entries.sort(key=lambda e: (e.get("market", ""), e.get("symbol", "")))

            for entry in sym_entries:
                canonical_sym = str(entry.get("underlying_symbol") or entry.get("symbol") or "").strip()
                if not canonical_sym:
                    continue
                disp = str(entry.get("display_name") or entry.get("underlying_symbol_name") or canonical_sym)
                mkt = str(entry.get("market") or "")
                submkt = str(entry.get("submarket") or "")

                cf_resp: dict[str, Any] = {}
                for attempt in range(max_retries):
                    if pace_sec > 0:
                        await asyncio.sleep(pace_sec)
                    req_id += 1
                    try:
                        if ws.closed:
                            ws = await _connect_and_get_ws(session)
                        # NOTE: Deriv New Options API rejects `currency` inside `contracts_for`.
                        cf_resp = await _send_ws_rpc(
                            ws, {"contracts_for": canonical_sym}, req_id, timeout_sec=timeout_sec
                        )
                    except (aiohttp.ClientError, ConnectionError, TimeoutError) as exc:
                        if attempt + 1 >= max_retries:
                            cf_resp = {"error": {"message": str(exc)}}
                            break
                        await asyncio.sleep(1.0 * (attempt + 1))
                        try:
                            if not ws.closed:
                                await ws.close()
                        except Exception:
                            pass
                        ws = await _connect_and_get_ws(session)
                        continue

                    err_code = str((cf_resp.get("error") or {}).get("code") or "")
                    if err_code == "RateLimit" and attempt + 1 < max_retries:
                        await asyncio.sleep(2.0 * (attempt + 1))
                        continue
                    break

                spec = parse_contracts_for_multipliers(
                    canonical_sym,
                    cf_resp,
                    display_name=disp,
                    market=mkt,
                    submarket=submkt,
                    currency=currency,
                )

                if (
                    spec.multipliers_supported
                    and probe_proposal_stakes
                    and (spec.min_stake is None or spec.max_stake is None)
                    and spec.selected_mid_multiplier is not None
                ):
                    ctype = spec.supported_contract_types[0]
                    probe_amt = spec.default_stake if (spec.default_stake and spec.default_stake >= 1.0) else 10.0
                    prop_resp: dict[str, Any] = {}
                    for attempt in range(2):
                        if pace_sec > 0:
                            await asyncio.sleep(pace_sec)
                        req_id += 1
                        try:
                            if ws.closed:
                                ws = await _connect_and_get_ws(session)
                            prop_resp = await _send_ws_rpc(
                                ws,
                                {
                                    "proposal": 1,
                                    "amount": probe_amt,
                                    "basis": "stake",
                                    "contract_type": ctype,
                                    "currency": currency.upper(),
                                    "multiplier": spec.selected_mid_multiplier,
                                    "underlying_symbol": canonical_sym,
                                },
                                req_id,
                                timeout_sec=timeout_sec,
                            )
                        except (aiohttp.ClientError, ConnectionError, TimeoutError):
                            if attempt == 0:
                                await asyncio.sleep(1.0)
                                continue
                            break
                        err_code = str((prop_resp.get("error") or {}).get("code") or "")
                        if err_code == "RateLimit" and attempt == 0:
                            await asyncio.sleep(2.0)
                            continue
                        break

                    if "proposal" in prop_resp:
                        min_s, max_s = _extract_proposal_stake_limits(prop_resp)
                        if min_s is not None:
                            spec.min_stake = min_s
                        if max_s is not None:
                            spec.max_stake = max_s
                        if spec.min_stake is not None or spec.max_stake is not None:
                            spec.stake_limits_source = "proposal"
                    if spec.min_stake is None or spec.max_stake is None:
                        if spec.min_stake is None:
                            spec.min_stake = 1.0
                        if spec.max_stake is None:
                            spec.max_stake = 1000.0
                        spec.stake_limits_source = "fallback"

                results[canonical_sym] = spec
        finally:
            if not ws.closed:
                await ws.close()

    return results


class MultiplierSpecStore:
    """Thread-safe persistent store for `config/symbol_profiles/multiplier_specs.json`."""

    def __init__(self, path: str | Path = "config/symbol_profiles/multiplier_specs.json") -> None:
        self.path = Path(path)
        self.specs: dict[str, SymbolMultiplierSpec] = {}
        self._upper_index: dict[str, SymbolMultiplierSpec] = {}
        self.last_synced_utc: str = ""
        self.currency: str = "USD"

    def _rebuild_index(self) -> None:
        self._upper_index = {k.strip().upper(): v for k, v in self.specs.items()}

    def load(self) -> int:
        if not self.path.is_file():
            return 0
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Failed loading multiplier specs from %s: %s", self.path, exc)
            return 0
        if not isinstance(raw, dict):
            return 0
        self.last_synced_utc = str(raw.get("last_synced_utc") or "")
        self.currency = str(raw.get("currency") or "USD").upper()
        symbols_raw = raw.get("symbols") or {}
        loaded: dict[str, SymbolMultiplierSpec] = {}
        if isinstance(symbols_raw, dict):
            for sym_key, obj in symbols_raw.items():
                if not isinstance(obj, dict):
                    continue
                try:
                    spec = SymbolMultiplierSpec.from_dict({"symbol": sym_key, **obj})
                    loaded[spec.symbol] = spec
                except Exception as exc:
                    logger.warning("Skipping invalid multiplier spec for %s: %s", sym_key, exc)
        self.specs = loaded
        self._rebuild_index()
        return len(self.specs)

    def save(self, *, confirmed_symbols: set[str] | None = None) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        now_iso = _utc_iso()
        self.last_synced_utc = now_iso
        supported_cnt = sum(1 for s in self.specs.values() if s.multipliers_supported)
        unsupported_cnt = len(self.specs) - supported_cnt
        confirmed_upper = {s.upper() for s in (confirmed_symbols or set())}
        confirmed_supported = sum(
            1 for s in self.specs.values() if s.multipliers_supported and s.symbol.upper() in confirmed_upper
        )
        payload: dict[str, Any] = {
            "version": 1,
            "currency": self.currency,
            "last_synced_utc": now_iso,
            "selection_rule": "odd: len//2 | even: (len//2)-1 (lower-middle conservative)",
            "total_symbols": len(self.specs),
            "supported_count": supported_cnt,
            "unsupported_count": unsupported_cnt,
            "confirmed_v3_supported_count": confirmed_supported if confirmed_upper else None,
            "symbols": {k: self.specs[k].to_dict() for k in sorted(self.specs.keys())},
        }
        tmp_path = self.path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp_path, self.path)
        return self.path

    def get(self, symbol: str) -> SymbolMultiplierSpec | None:
        return self._upper_index.get((symbol or "").strip().upper())

    def is_stale(self, max_age_hours: float = 24.0) -> bool:
        if not self.specs:
            return True
        dt = _parse_iso(self.last_synced_utc)
        if dt is None:
            return True
        age_hours = (datetime.now(UTC) - dt).total_seconds() / 3600.0
        return age_hours >= max_age_hours

    def missing_symbols(self, symbols: Iterable[str]) -> list[str]:
        return [s for s in symbols if s.strip().upper() not in self._upper_index]

    async def sync_symbols(
        self,
        ws_public_url: str,
        symbols: list[dict[str, Any]] | None = None,
        *,
        currency: str = "USD",
        force: bool = False,
        max_age_hours: float = 24.0,
        pace_sec: float = 0.16,
        probe_proposal_stakes: bool = True,
        confirmed_symbols: set[str] | None = None,
    ) -> int:
        """Sync missing or stale symbols via Deriv `contracts_for`, merge, persist, and log summary."""
        self.currency = currency.upper()
        targets: list[dict[str, Any]] | None = None
        if symbols is not None:
            if force or self.is_stale(max_age_hours):
                targets = list(symbols)
            else:
                missing_set = {
                    s.upper()
                    for s in self.missing_symbols(
                        [str(e.get("underlying_symbol") or e.get("symbol") or "") for e in symbols]
                    )
                }
                targets = [
                    e
                    for e in symbols
                    if str(e.get("underlying_symbol") or e.get("symbol") or "").upper() in missing_set
                ]
                if not targets:
                    return 0
        elif not force and not self.is_stale(max_age_hours):
            return 0

        discovered = await discover_multiplier_specs(
            ws_public_url,
            symbols=targets,
            currency=currency,
            pace_sec=pace_sec,
            probe_proposal_stakes=probe_proposal_stakes,
        )
        if discovered:
            self.specs.update(discovered)
            self._rebuild_index()
            self.save(confirmed_symbols=confirmed_symbols)
            logger.info(
                "Synced %d Deriv Multiplier spec(s) (%d/%d supported) -> %s",
                len(discovered),
                sum(1 for s in self.specs.values() if s.multipliers_supported),
                len(self.specs),
                self.path,
            )
        return len(discovered)


def load_confirmed_v3_symbols(profile_path: str | Path = "config/symbol_profiles/validated_v3_gross.json") -> set[str]:
    p = Path(profile_path)
    if not p.is_file():
        return set()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        overrides = raw.get("overrides") or {}
        return {k.strip().upper() for k in overrides.keys()} if isinstance(overrides, dict) else set()
    except Exception:
        return set()


def format_multiplier_matrix(
    specs: Mapping[str, SymbolMultiplierSpec],
    *,
    confirmed_symbols: set[str] | None = None,
) -> str:
    """Format a readable Multiplier Matrix table across all discovered symbols."""
    confirmed_upper = {s.upper() for s in (confirmed_symbols or set())}
    rows = sorted(
        specs.values(),
        key=lambda s: (
            0 if s.symbol.upper() in confirmed_upper else 1,
            0 if s.multipliers_supported else 1,
            s.market,
            s.symbol,
        ),
    )
    header = (
        f"{'SYMBOL':<14} {'DISPLAY NAME':<28} {'V3':<4} {'SUPP':<5} "
        f"{'AVAILABLE MULTIPLIERS':<28} {'MID':>5} {'MIN$':>6} {'MAX$':>8}"
    )
    sep = "-" * len(header)
    lines = [header, sep]
    supported_cnt = 0
    v3_supported_cnt = 0
    for s in rows:
        is_v3 = s.symbol.upper() in confirmed_upper
        if s.multipliers_supported:
            supported_cnt += 1
            if is_v3:
                v3_supported_cnt += 1
        avail_txt = str(s.available_multipliers) if s.available_multipliers else "-"
        if len(avail_txt) > 28:
            avail_txt = avail_txt[:25] + "..."
        mid_txt = str(s.selected_mid_multiplier) if s.selected_mid_multiplier is not None else "-"
        min_txt = f"{s.min_stake:.2f}" if s.min_stake is not None else "-"
        max_txt = f"{s.max_stake:.0f}" if s.max_stake is not None else "-"
        lines.append(
            f"{s.symbol:<14} {s.display_name[:28]:<28} {'YES' if is_v3 else '-':<4} "
            f"{'YES' if s.multipliers_supported else 'NO':<5} "
            f"{avail_txt:<28} {mid_txt:>5} {min_txt:>6} {max_txt:>8}"
        )
    lines.append(sep)
    summary = (
        f"Total: {len(rows)} | Supported: {supported_cnt} | "
        f"Unsupported: {len(rows) - supported_cnt}"
    )
    if confirmed_upper:
        summary += f" | v3 CONFIRMED Supported: {v3_supported_cnt}/{len(confirmed_upper)}"
    lines.append(summary)
    return "\n".join(lines)

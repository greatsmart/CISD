#!/usr/bin/env python3
"""Create a SHA-256 evidence-custody manifest for the frozen Open Price OOS run.

This utility hashes inputs and records tester metadata only. It does not parse
market outcomes, run parity, or execute the OOS evaluator.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import platform
import sys
from importlib.metadata import PackageNotFoundError, version
from zoneinfo import TZPATH
from datetime import datetime, timezone
from pathlib import Path

SYMBOLS = ("EURUSD", "XAUUSD", "BTCUSD")
TIMEFRAMES = ("M5", "D1", "W1")
REQUIRED_SOURCES = (
    "open_price_engine.py",
    "open_price_parity.py",
    "open_price_event_study.py",
    "open_price_oos_evaluation.py",
    "open_price_oos_coverage.py",
    "open_price_oos_manifest.py",
    "open_price_oos_verify.py",
    "open_price_oos_preflight.py",
    "open_price_oos_result_verify.py",
    "open_price_oos_ledger.py",
    "open_price_oos_collect.py",
)


def _hash_file(path: Path) -> dict:
    resolved = path.expanduser().resolve(strict=True)
    if not resolved.is_file():
        raise ValueError(f"not a regular file: {path}")
    digest = hashlib.sha256()
    size = 0
    with resolved.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            size += len(chunk)
            digest.update(chunk)
    return {
        "path": str(resolved),
        "size_bytes": size,
        "sha256": digest.hexdigest(),
    }


def _parse_assignment(value: str, separator: str, label: str) -> tuple[str, str]:
    if separator not in value:
        raise ValueError(f"{label} must use LABEL{separator}PATH: {value}")
    key, path = value.split(separator, 1)
    key, path = key.strip(), path.strip()
    if not key or not path:
        raise ValueError(f"{label} must contain a non-empty label and path")
    return key, path


def _parse_data(value: str) -> tuple[str, str, str]:
    if "=" not in value or ":" not in value.split("=", 1)[0]:
        raise ValueError(f"--data must use SYMBOL:TIMEFRAME=PATH: {value}")
    identity, path = value.split("=", 1)
    symbol, timeframe = identity.split(":", 1)
    symbol, timeframe, path = symbol.upper().strip(), timeframe.upper().strip(), path.strip()
    if not symbol or not timeframe or not path:
        raise ValueError(f"--data must contain symbol, timeframe and path: {value}")
    return symbol, timeframe, path




def _read_text_auto(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith(bytes.fromhex("fffe")) or raw.startswith(bytes.fromhex("feff")):
        return raw.decode("utf-16", errors="replace")
    if raw.startswith(bytes.fromhex("efbbbf")):
        return raw.decode("utf-8-sig", errors="replace")
    if bytes([0]) in raw[:128] and len(raw) % 2 == 0:
        return raw.decode("utf-16-le", errors="replace")
    return raw.decode("utf-8", errors="replace")


def _validate_compile_report(path: Path) -> None:
    text = _read_text_auto(path)
    matches = re.findall(
        r"\b0\s+errors?\s*,\s*0\s+warnings?\b",
        text, re.IGNORECASE,
    )
    if len(matches) != 1:
        raise ValueError("compile_report must contain exactly one '0 errors, 0 warnings' result")


def _validate_preregistration(path: Path) -> None:
    try:
        protocol = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"preregistration cannot be read as JSON: {exc}") from exc
    expected = {
        "protocol": "CISD Open Price Engine Phase 6",
        "version": "1.0",
        "status": "FROZEN_BEFORE_EVALUATION",
        "development_period_utc": {
            "start": "2026-12-01T00:00:00Z",
            "end": "2026-12-19T23:59:59Z",
        },
        "evaluation_period_utc": {
            "start": "2026-12-20T00:00:00Z",
            "end": "2027-03-19T23:59:59Z",
            "ohlc_data_required_through": "2027-03-20T02:00:00Z",
        },
        "symbols": list(SYMBOLS),
        "timeframe": "M5",
        "event_population": "direction-specific pre-FVG CISD shadow events",
        "event_reference": "closed M5 confirmation candle close",
        "forward_window_starts": "next M5 candle",
        "primary": {
            "labels": ["ALIGNED", "OPPOSED"],
            "horizon_m5_bars": 12,
            "outcome": "directional_return_atr",
            "selection": "horizon-specific greedy non-overlapping per symbol",
            "symbol_weighting": "equal weight across EURUSD, XAUUSD, BTCUSD",
            "effect": "mean ALIGNED return minus mean OPPOSED return",
            "bootstrap": {
                "method": "UTC-day cluster bootstrap",
                "resampling_scope": "global UTC days; preserve all symbols and both labels within each sampled day",
                "samples": 5000,
                "seed": 20261223,
                "confidence_level": 0.95,
                "interval": "two-sided percentile",
            },
            "minimum_evidence": {
                "distinct_utc_event_days": 30,
                "events_per_primary_label_overall": 30,
                "events_per_primary_label_per_symbol": 10,
                "bootstrap_replicates_with_both_labels_for_every_symbol_pct": 95,
            },
            "support_rule": {
                "minimum_effect_atr": 0.10,
                "confidence_interval_lower_bound_gt": 0.0,
                "positive_symbol_effects_minimum": 2,
            },
        },
        "secondary_horizons_m5_bars": [1, 3, 6, 24],
        "alignment_labels": [
            "ALIGNED", "OPPOSED", "NON_DIRECTIONAL", "TRANSITIONING", "INSUFFICIENT"
        ],
        "frozen": {
            "open_price_weights": True,
            "score_thresholds": True,
            "label_thresholds": True,
            "atr_method": "MT5-compatible SMA of true range",
            "event_definition": True,
            "execution_rules": True,
        },
    }
    if not isinstance(protocol, dict):
        raise ValueError("preregistration must contain a JSON object")
    for key, value in expected.items():
        if protocol.get(key) != value:
            raise ValueError(f"preregistration does not match the frozen Phase 6 protocol at field: {key}")


def _runtime_environment() -> dict:
    packages = {}
    for package in ("numpy", "pandas", "tzdata"):
        try:
            packages[package] = version(package)
        except PackageNotFoundError:
            packages[package] = None
    return {
        "python_version": sys.version,
        "python_implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "packages": packages,
        "zoneinfo_tzpath": list(TZPATH),
    }


def build_manifest(*, ea_source: Path, ea_binary: Path, compile_report: Path,
                   sources: dict[str, Path], audit_logs: list[Path],
                   data_files: dict[tuple[str, str], Path],
                   symbol_specs: Path, protocol: Path, ea_commit: str,
                   python_commit: str, tester_build: str, broker: str,
                   account_server: str, tester_period: str, test_model: str) -> dict:
    missing_sources = sorted(set(REQUIRED_SOURCES).difference(sources))
    extra_sources = sorted(set(sources).difference(REQUIRED_SOURCES))
    if missing_sources or extra_sources:
        raise ValueError(
            "source labels must match the exact frozen set; missing required source labels or unexpected source labels; "
            f"missing={missing_sources}, extra={extra_sources}"
        )
    expected_data = {(symbol, timeframe) for symbol in SYMBOLS for timeframe in TIMEFRAMES}
    missing_data = sorted(expected_data.difference(data_files))
    extra_data = sorted(set(data_files).difference(expected_data))
    if missing_data or extra_data:
        raise ValueError(f"data matrix must contain exactly 9 symbol/timeframe files; missing={missing_data}, extra={extra_data}")
    if ea_binary.suffix.casefold() != ".ex5" or ea_binary.stat().st_size <= 0:
        raise ValueError("ea_binary must be a non-empty compiled .ex5 file")
    _validate_compile_report(compile_report)
    if not re.fullmatch(r"[0-9a-fA-F]{40}", ea_commit):
        raise ValueError("ea_commit must be a full 40-character Git commit SHA")
    if not re.fullmatch(r"[0-9a-fA-F]{40}", python_commit):
        raise ValueError("python_commit must be a full 40-character Git commit SHA")
    _validate_preregistration(protocol)
    if not all((tester_build, broker, account_server, tester_period, test_model)):
        raise ValueError("tester build, broker, server, period and model metadata are required")
    if tester_period.strip() != "2026-12-20T00:00:00Z/2027-03-19T23:59:59Z":
        raise ValueError(
            "tester_period must be the exact frozen UTC interval "
            "2026-12-20T00:00:00Z/2027-03-19T23:59:59Z"
        )
    if test_model.strip().casefold() != "every tick based on real ticks":
        raise ValueError("test_model must be exactly 'Every tick based on real ticks'")
    if len(audit_logs) < 3:
        raise ValueError("at least three split audit log files are required")
    if len({p.resolve() for p in audit_logs}) != len(audit_logs):
        raise ValueError("duplicate audit log paths are not allowed")

    source_records = {
        "ea": _hash_file(ea_source),
        "python": {label: _hash_file(path) for label, path in sorted(sources.items())},
    }
    data_records = {
        f"{symbol}:{timeframe}": _hash_file(data_files[(symbol, timeframe)])
        for symbol in SYMBOLS for timeframe in TIMEFRAMES
    }
    log_records = [_hash_file(path) for path in audit_logs]
    if len({item["sha256"] for item in log_records}) != len(log_records):
        raise ValueError("duplicate audit log contents detected")
    return {
        "manifest_schema": "cisd-open-price-oos-evidence-v1",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "protocol": {
            "name": "CISD Open Price Engine Phase 6",
            "version": "1.0",
            "evaluation_window_utc": {
                "start": "2026-12-20T00:00:00Z",
                "end": "2027-03-19T23:59:59Z",
                "ohlc_required_through": "2027-03-20T02:00:00Z",
            },
            "preregistration": _hash_file(protocol),
        },
        "revisions": {
            "ea_commit": ea_commit,
            "python_commit": python_commit,
        },
        "runtime_environment": _runtime_environment(),
        "tester_environment": {
            "tester_build": tester_build,
            "broker": broker,
            "account_server": account_server,
            "tester_period": tester_period,
            "test_model": test_model,
            "symbol_specs": _hash_file(symbol_specs),
        },
        "sources": source_records,
        "ea_artifacts": {
            "binary": _hash_file(ea_binary),
            "compile_report": _hash_file(compile_report),
        },
        "ohlc_data": data_records,
        "audit_logs": log_records,
        "integrity_policy": {
            "algorithm": "SHA-256",
            "files_are_hashed_as_raw_bytes": True,
            "market_outcomes_were_not_parsed": True,
            "parity_and_oos_evaluator_were_not_run": True,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ea-source", required=True, type=Path)
    parser.add_argument("--ea-binary", required=True, type=Path,
                        help="Exact compiled .ex5 binary used in the Strategy Tester run")
    parser.add_argument("--compile-report", required=True, type=Path,
                        help="MetaEditor compile report proving zero errors and zero warnings")
    parser.add_argument("--source", action="append", default=[], metavar="LABEL=PATH",
                        help="Python source file; repeat for all nine required labels")
    parser.add_argument("--audit-log", action="append", default=[], type=Path,
                        help="Split tester audit log; provide all parts")
    parser.add_argument("--data", action="append", default=[], metavar="SYMBOL:TF=PATH",
                        help="OHLC CSV; provide all 9 symbol/timeframe combinations")
    parser.add_argument("--symbol-specs", required=True, type=Path,
                        help="Export of broker symbol specifications used for the run")
    parser.add_argument("--protocol", type=Path,
                        default=Path("docs/OPEN_PRICE_OOS_PREREGISTRATION.json"))
    parser.add_argument("--ea-commit", required=True)
    parser.add_argument("--python-commit", required=True)
    parser.add_argument("--tester-build", required=True)
    parser.add_argument("--broker", required=True)
    parser.add_argument("--account-server", required=True)
    parser.add_argument("--tester-period", required=True,
                        help="Exact UTC interval: 2026-12-20T00:00:00Z/2027-03-19T23:59:59Z")
    parser.add_argument("--test-model", required=True)
    parser.add_argument("--output", type=Path, default=Path("open_price_oos_evidence_manifest.json"))
    args = parser.parse_args()

    sources = {}
    for item in args.source:
        label, raw_path = _parse_assignment(item, "=", "--source")
        if label in sources:
            parser.error(f"duplicate --source label: {label}")
        sources[label] = Path(raw_path)
    data_files = {}
    for item in args.data:
        symbol, timeframe, raw_path = _parse_data(item)
        key = (symbol, timeframe)
        if key in data_files:
            parser.error(f"duplicate --data entry: {symbol}:{timeframe}")
        data_files[key] = Path(raw_path)

    try:
        manifest = build_manifest(
            ea_source=args.ea_source, ea_binary=args.ea_binary,
            compile_report=args.compile_report, sources=sources, audit_logs=args.audit_log,
            data_files=data_files, symbol_specs=args.symbol_specs, protocol=args.protocol,
            ea_commit=args.ea_commit, python_commit=args.python_commit,
            tester_build=args.tester_build, broker=args.broker,
            account_server=args.account_server, tester_period=args.tester_period,
            test_model=args.test_model,
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    input_paths = [
        ea_path.expanduser().resolve()
        for ea_path in (
            [args.ea_source, args.ea_binary, args.compile_report, args.symbol_specs, args.protocol]
            + [Path(value) for value in sources.values()]
            + [Path(value) for value in args.audit_log]
            + [Path(value) for value in (item[2] for item in [_parse_data(spec) for spec in args.data])]
        )
    ]
    if args.output.expanduser().resolve() in input_paths:
        parser.error("manifest output path must not overwrite any source or evidence input")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({
        "manifest": str(args.output),
        "ohlc_files": len(manifest["ohlc_data"]),
        "audit_logs": len(manifest["audit_logs"]),
        "hashed_sources": 1 + len(manifest["sources"]["python"]),
        "sha256_files_recorded": (
            1 + len(manifest["sources"]["python"]) + len(manifest["ohlc_data"])
            + len(manifest["audit_logs"]) + 2
        ),
        "note": "Custody manifest only; no parity or outcome evaluation was run.",
    }, indent=2))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Verify every file hash recorded in a CISD Open Price OOS evidence manifest.

This checks evidence integrity only. It does not parse OHLC values, shadow
outcomes, run parity, or execute the OOS evaluator.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from open_price_oos_manifest import _validate_preregistration, _validate_compile_report, _runtime_environment

EXPECTED_DATA = {
    f"{symbol}:{timeframe}"
    for symbol in ("EURUSD", "XAUUSD", "BTCUSD")
    for timeframe in ("M5", "D1", "W1")
}
REQUIRED_PYTHON_SOURCES = {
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
}


def _file_record(path: Path) -> dict[str, Any]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            size += len(chunk)
            digest.update(chunk)
    return {"size_bytes": size, "sha256": digest.hexdigest()}


def _records(manifest: dict) -> list[tuple[str, dict]]:
    try:
        records = [
            ("EA source", manifest["sources"]["ea"]),
            ("symbol specifications", manifest["tester_environment"]["symbol_specs"]),
            ("preregistration", manifest["protocol"]["preregistration"]),
            ("compiled EA binary", manifest["ea_artifacts"]["binary"]),
            ("MetaEditor compile report", manifest["ea_artifacts"]["compile_report"]),
        ]
        records.extend(
            (f"Python source {label}", record)
            for label, record in manifest["sources"]["python"].items()
        )
        records.extend(
            (f"OHLC {label}", record)
            for label, record in manifest["ohlc_data"].items()
        )
        records.extend(
            (f"audit log {index + 1}", record)
            for index, record in enumerate(manifest["audit_logs"])
        )
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"manifest structure is incomplete: {exc}") from exc
    return records


def verify_manifest(manifest_path: Path) -> dict:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("manifest_schema") != "cisd-open-price-oos-evidence-v1":
        raise ValueError("unsupported or missing manifest_schema")
    if set(manifest.get("ohlc_data", {})) != EXPECTED_DATA:
        raise ValueError("manifest does not contain the exact 3-symbol x 3-timeframe OHLC matrix")
    if not REQUIRED_PYTHON_SOURCES.issubset(set(manifest.get("sources", {}).get("python", {}))):
        raise ValueError("manifest is missing one or more frozen Python source records")
    if len(manifest.get("audit_logs", [])) < 3:
        raise ValueError("manifest must contain at least three split audit logs")
    runtime = manifest.get("runtime_environment", {})
    packages = runtime.get("packages", {}) if isinstance(runtime, dict) else {}
    if not (
        isinstance(runtime, dict)
        and isinstance(runtime.get("python_version"), str) and runtime["python_version"]
        and isinstance(runtime.get("python_implementation"), str) and runtime["python_implementation"]
        and isinstance(runtime.get("platform"), str) and runtime["platform"]
        and isinstance(packages, dict)
        and isinstance(packages.get("numpy"), str) and packages["numpy"]
        and isinstance(packages.get("pandas"), str) and packages["pandas"]
        and isinstance(runtime.get("zoneinfo_tzpath"), list)
    ):
        raise ValueError("manifest is missing reproducible Python, package or timezone runtime metadata")
    if runtime != _runtime_environment():
        raise ValueError("current Python/package/platform/timezone environment differs from the frozen manifest")
    try:
        _validate_preregistration(Path(manifest["protocol"]["preregistration"]["path"]))
        ea_binary_path = Path(manifest["ea_artifacts"]["binary"]["path"])
        compile_report_path = Path(manifest["ea_artifacts"]["compile_report"]["path"])
        if ea_binary_path.suffix.casefold() != ".ex5":
            raise ValueError("compiled EA artifact must be an .ex5 file")
        _validate_compile_report(compile_report_path)
    except (KeyError, TypeError) as exc:
        raise ValueError("manifest preregistration or compiled EA artifact record is malformed") from exc

    checked = []
    failures = []
    for label, record in _records(manifest):
        try:
            path = Path(record["path"])
            actual = _file_record(path)
            if actual["size_bytes"] != record["size_bytes"]:
                failures.append({"file": label, "reason": "SIZE_MISMATCH"})
            elif actual["sha256"] != record["sha256"]:
                failures.append({"file": label, "reason": "SHA256_MISMATCH"})
            else:
                checked.append(label)
        except (OSError, KeyError, TypeError) as exc:
            failures.append({"file": label, "reason": "MISSING_OR_UNREADABLE", "detail": str(exc)})

    return {
        "manifest": str(manifest_path),
        "manifest_schema": manifest["manifest_schema"],
        "files_checked": len(checked) + len(failures),
        "files_verified": len(checked),
        "failures": failures,
        "integrity_pass": not failures and len(checked) == len(_records(manifest)),
        "note": "Integrity verification only; no market outcomes, parity, or OOS results were inspected.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--json-output", type=Path, default=Path("open_price_oos_integrity.json"))
    args = parser.parse_args()
    try:
        result = verify_manifest(args.manifest)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        parser.error(str(exc))
    args.json_output.parent.mkdir(parents=True, exist_ok=True)
    args.json_output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    if not result["integrity_pass"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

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
    "open_price_oos_collect.py",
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


def _validate_manifest_structure(manifest: dict) -> None:
    """Validate custody metadata before trusting any path or hash record."""
    if not isinstance(manifest, dict):
        raise ValueError("manifest must be a JSON object")
    if manifest.get("manifest_schema") != "cisd-open-price-oos-evidence-v1":
        raise ValueError("unsupported or missing manifest_schema")
    try:
        python_sources = manifest["sources"]["python"]
        data_records = manifest["ohlc_data"]
        audit_records = manifest["audit_logs"]
        revisions = manifest["revisions"]
        protocol = manifest["protocol"]
        tester = manifest["tester_environment"]
        artifacts = manifest["ea_artifacts"]
        policy = manifest["integrity_policy"]
    except (KeyError, TypeError) as exc:
        raise ValueError(f"manifest structure is incomplete: {exc}") from exc
    if not isinstance(python_sources, dict) or set(python_sources) != REQUIRED_PYTHON_SOURCES:
        raise ValueError("manifest must contain the exact frozen Python source set")
    if not isinstance(data_records, dict) or set(data_records) != EXPECTED_DATA:
        raise ValueError("manifest does not contain the exact 3-symbol x 3-timeframe OHLC matrix")
    if not isinstance(audit_records, list) or len(audit_records) < 3:
        raise ValueError("manifest must contain at least three split audit logs")
    if not isinstance(revisions, dict) or any(
        not isinstance(revisions.get(key), str)
        or len(revisions[key]) != 40
        or any(ch not in "0123456789abcdefABCDEF" for ch in revisions[key])
        for key in ("ea_commit", "python_commit")
    ):
        raise ValueError("manifest source revisions must be full 40-character Git commit SHAs")
    if not isinstance(protocol, dict) or protocol.get("evaluation_window_utc") != {
        "start": "2026-12-20T00:00:00Z",
        "end": "2027-03-19T23:59:59Z",
        "ohlc_required_through": "2027-03-20T02:00:00Z",
    }:
        raise ValueError("manifest frozen evaluation window is invalid")
    if not isinstance(tester, dict) or any(
        not isinstance(tester.get(key), str) or not tester[key].strip()
        for key in ("tester_build", "broker", "account_server", "tester_period", "test_model")
    ):
        raise ValueError("manifest tester environment metadata is incomplete")
    if tester["tester_period"] != "2026-12-20T00:00:00Z/2027-03-19T23:59:59Z":
        raise ValueError("manifest tester period differs from the frozen evaluation window")
    if tester["test_model"].strip().casefold() != "every tick based on real ticks":
        raise ValueError("manifest tester model is not Every tick based on real ticks")
    if not isinstance(artifacts, dict) or not isinstance(policy, dict):
        raise ValueError("manifest EA artifacts or integrity policy are malformed")
    if policy != {
        "algorithm": "SHA-256",
        "files_are_hashed_as_raw_bytes": True,
        "market_outcomes_were_not_parsed": True,
        "parity_and_oos_evaluator_were_not_run": True,
    }:
        raise ValueError("manifest integrity policy is not the frozen outcome-blind policy")
    created = manifest.get("created_at_utc")
    try:
        stamp = __import__("datetime").datetime.fromisoformat(str(created).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("manifest created_at_utc is invalid") from exc
    if stamp.tzinfo is None:
        raise ValueError("manifest created_at_utc must include a UTC offset")

    records = _records(manifest)
    seen_paths = set()
    for label, record in records:
        if not isinstance(record, dict) or set(record) != {"path", "size_bytes", "sha256"}:
            raise ValueError(f"{label} record must contain exactly path, size_bytes and sha256")
        raw_path = record.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ValueError(f"{label} record has an invalid path")
        path = Path(raw_path).expanduser()
        if not path.is_absolute():
            raise ValueError(f"{label} path must be absolute")
        canonical = str(path.resolve(strict=False)).casefold()
        if canonical in seen_paths:
            raise ValueError("manifest contains duplicate or aliased evidence paths")
        seen_paths.add(canonical)
        size = record.get("size_bytes")
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            raise ValueError(f"{label} has an invalid size_bytes value")
        digest = record.get("sha256")
        if not isinstance(digest, str) or len(digest) != 64 or any(
            ch not in "0123456789abcdefABCDEF" for ch in digest
        ):
            raise ValueError(f"{label} has an invalid SHA-256")
    log_hashes = [record["sha256"].lower() for record in audit_records]
    if len(set(log_hashes)) != len(log_hashes):
        raise ValueError("manifest contains duplicate audit-log content hashes")


def verify_manifest(manifest_path: Path) -> dict:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    _validate_manifest_structure(manifest)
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
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        protected_paths = {args.manifest.expanduser().resolve()}
        protected_paths.update(
            Path(record["path"]).expanduser().resolve()
            for _, record in _records(manifest)
        )
        if args.json_output.expanduser().resolve() in protected_paths:
            parser.error("integrity report output must not overwrite the manifest or any evidence input")
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        parser.error(str(exc))
    args.json_output.parent.mkdir(parents=True, exist_ok=True)
    args.json_output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    if not result["integrity_pass"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

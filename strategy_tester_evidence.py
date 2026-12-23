#!/usr/bin/env python3
"""Validate machine-readable MT5 Strategy Tester evidence without changing strategy rules."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

from mql5_build_evidence import verify_manifest

SCHEMA = "cisd.strategy-tester-evidence.v1"
MODEL = "Every tick based on real ticks"
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
STAGES = (
    "bars_processed",
    "cisd_confirmations",
    "fvg_qualified",
    "h1h4_qualified",
    "risk_approved",
    "orders_sent",
    "orders_filled",
    "closed_trades",
)
REQUIRED_CASES = (
    "long_pending_order_fill",
    "short_pending_order_fill",
    "pending_target_before_fill_cancel",
    "stop_loss_management",
    "take_profit_management",
    "ambiguous_bar_stop_first",
    "broker_stop_freeze_rejection",
    "invalid_volume_or_fill_policy_rejection",
    "spread_inclusive_risk_cap",
    "daily_weekly_breaker_rejection",
    "restart_duplicate_order_protection",
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def template() -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "git_commit": "",
        "build_manifest": "",
        "tester": {
            "broker_server": "",
            "account_type": "demo",
            "symbol": "",
            "timeframe": "M5",
            "model": MODEL,
            "date_from": "",
            "date_to": "",
            "initial_deposit": 0.0,
            "deposit_currency": "",
            "leverage": "",
        },
        "stage_counts": {name: 0 for name in STAGES},
        "cases": [
            {"id": case_id, "status": "NOT_RUN", "evidence": []}
            for case_id in REQUIRED_CASES
        ],
    }


def validate_evidence(payload: dict[str, Any], base_dir: Path) -> dict[str, Any]:
    errors: list[str] = []
    if not isinstance(payload, dict) or payload.get("schema") != SCHEMA:
        return {"valid": False, "disposition": "INVALID_EVIDENCE", "errors": ["unsupported schema"]}
    commit = payload.get("git_commit")
    if not isinstance(commit, str) or not COMMIT_RE.fullmatch(commit):
        errors.append("git_commit must be a full 40-character lowercase SHA")
    build_path_value = payload.get("build_manifest")
    build_info = None
    if not isinstance(build_path_value, str) or not build_path_value.strip():
        errors.append("build_manifest path is required")
    else:
        try:
            build_path = (base_dir / build_path_value).resolve(strict=True)
            build_info = verify_manifest(build_path)
            build_payload = json.loads(build_path.read_text(encoding="utf-8"))
            if commit != build_payload.get("git_commit"):
                errors.append("tester commit does not match compiled build manifest commit")
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            errors.append(f"build manifest verification failed: {exc}")

    tester = payload.get("tester")
    required_tester = {
        "broker_server", "account_type", "symbol", "timeframe", "model",
        "date_from", "date_to", "initial_deposit", "deposit_currency", "leverage",
    }
    if not isinstance(tester, dict) or not required_tester.issubset(tester):
        errors.append("tester metadata is incomplete")
    else:
        for field in ("broker_server", "symbol", "timeframe", "date_from",
                      "date_to", "deposit_currency", "leverage"):
            if not isinstance(tester[field], str) or not tester[field].strip():
                errors.append(f"tester.{field} is required")
        if str(tester["account_type"]).strip().lower() != "demo":
            errors.append("tester account_type must be demo")
        if tester["model"] != MODEL:
            errors.append(f"tester.model must be exactly {MODEL!r}")
        try:
            if isinstance(tester["initial_deposit"], bool) or float(tester["initial_deposit"]) <= 0:
                errors.append("tester.initial_deposit must be positive")
        except (TypeError, ValueError):
            errors.append("tester.initial_deposit must be numeric")
        try:
            start_date = dt.date.fromisoformat(tester["date_from"])
            end_date = dt.date.fromisoformat(tester["date_to"])
            if start_date > end_date:
                errors.append("tester.date_from must not be after tester.date_to")
        except (TypeError, ValueError):
            errors.append("tester.date_from and tester.date_to must be ISO dates")

    counts = payload.get("stage_counts")
    if not isinstance(counts, dict) or set(counts) != set(STAGES):
        errors.append("stage_counts must contain exactly the required pipeline counters")
        normalized_counts = {}
    else:
        normalized_counts = {}
        for stage in STAGES:
            value = counts[stage]
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                errors.append(f"stage_counts.{stage} must be a non-negative integer")
            else:
                normalized_counts[stage] = value
        if len(normalized_counts) == len(STAGES):
            for earlier, later in zip(STAGES, STAGES[1:]):
                if normalized_counts[later] > normalized_counts[earlier]:
                    errors.append(f"stage count increases from {earlier} to {later}")

    cases = payload.get("cases")
    case_statuses: dict[str, str] = {}
    verified_evidence: list[dict[str, str]] = []
    if not isinstance(cases, list):
        errors.append("cases must be a list")
        cases = []
    seen_cases: set[str] = set()
    for case in cases:
        if not isinstance(case, dict) or set(case) != {"id", "status", "evidence"}:
            errors.append("each case must contain exactly id, status and evidence")
            continue
        case_id, status, evidence = case["id"], case["status"], case["evidence"]
        if not isinstance(case_id, str) or case_id not in REQUIRED_CASES:
            errors.append(f"unknown Strategy Tester case: {case_id!r}")
            continue
        if case_id in seen_cases:
            errors.append(f"duplicate Strategy Tester case: {case_id}")
            continue
        seen_cases.add(case_id)
        if not isinstance(status, str) or status not in {"PASS", "FAIL", "NOT_RUN"}:
            errors.append(f"{case_id}: status must be PASS, FAIL or NOT_RUN")
            continue
        case_statuses[case_id] = status
        if not isinstance(evidence, list):
            errors.append(f"{case_id}: evidence must be a list")
            continue
        if status == "PASS" and not evidence:
            errors.append(f"{case_id}: PASS requires at least one evidence artifact")
        for item in evidence:
            if not isinstance(item, dict) or set(item) != {"path", "sha256"}:
                errors.append(f"{case_id}: evidence entries require path and sha256")
                continue
            if not isinstance(item["path"], str) or not item["path"].strip():
                errors.append(f"{case_id}: evidence path is required")
                continue
            try:
                artifact = (base_dir / item["path"]).resolve(strict=True)
                if not artifact.is_file():
                    raise ValueError("not a regular file")
                actual = _sha256(artifact)
                if actual != item["sha256"]:
                    errors.append(f"{case_id}: evidence hash mismatch: {item['path']}")
                else:
                    verified_evidence.append({
                        "case_id": case_id,
                        "path": str(artifact),
                        "sha256": actual,
                    })
            except (OSError, ValueError) as exc:
                errors.append(f"{case_id}: evidence unavailable ({item['path']}): {exc}")
    missing_cases = sorted(set(REQUIRED_CASES) - seen_cases)
    if missing_cases:
        errors.append("missing required cases: " + ", ".join(missing_cases))

    if errors:
        disposition = "INVALID_EVIDENCE"
    elif any(case_statuses.get(case_id) == "FAIL" for case_id in REQUIRED_CASES):
        disposition = "TEST_FAILURES"
    elif any(case_statuses.get(case_id) != "PASS" for case_id in REQUIRED_CASES):
        disposition = "INCOMPLETE"
    elif normalized_counts.get("orders_sent", 0) == 0 or normalized_counts.get("orders_filled", 0) == 0 or normalized_counts.get("closed_trades", 0) == 0:
        disposition = "NO_EXECUTION_EVIDENCE"
    else:
        disposition = "EXECUTION_EVIDENCE_COMPLETE"

    return {
        "valid": not errors,
        "disposition": disposition,
        "git_commit": commit if isinstance(commit, str) else None,
        "build_verified": build_info is not None,
        "stage_counts": normalized_counts,
        "required_cases": len(REQUIRED_CASES),
        "passed_cases": sum(case_statuses.get(case_id) == "PASS" for case_id in REQUIRED_CASES),
        "verified_evidence_artifacts": len(verified_evidence),
        "evidence": verified_evidence,
        "errors": errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--template", action="store_true", help="write a blank evidence template")
    group.add_argument("--validate", type=Path, help="validate an evidence JSON file")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.template:
            result = template()
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
            print(json.dumps({"template": str(args.output.resolve())}, indent=2))
            return 0
        evidence_path = args.validate.expanduser().resolve(strict=True)
        payload = json.loads(evidence_path.read_text(encoding="utf-8"))
        result = validate_evidence(payload, evidence_path.parent)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result["disposition"] == "EXECUTION_EVIDENCE_COMPLETE" else 2
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

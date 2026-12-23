#!/usr/bin/env python3
"""Independently verify a completed Phase 6 OOS result and its evidence chain.

This is a post-evaluation operation. It rehashes all evidence inputs, reruns the
frozen 5,000-sample evaluator from the bound detail CSV, and compares the
recomputed report and cohort-count CSV with the published result artifacts.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import pandas as pd

from open_price_oos_evaluation import (
    BOOTSTRAP_SAMPLES,
    SEED,
    _require_valid_provenance,
    build_oos_evaluation,
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.expanduser().open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_distinct_result_inputs(paths: dict[str, Path]) -> None:
    resolved = {
        label: path.expanduser().resolve(strict=False)
        for label, path in paths.items()
    }
    reverse: dict[Path, str] = {}
    for label, path in resolved.items():
        previous = reverse.get(path)
        if previous is not None:
            raise ValueError(
                f"result verification inputs must be distinct: {previous} and {label} resolve to {path}"
            )
        reverse[path] = label


def verify_oos_result(
    *, result_path: Path, preflight_path: Path, provenance_path: Path,
    detail_path: Path, counts_path: Path, now_utc=None,
) -> dict:
    _validate_distinct_result_inputs({
        "result": result_path,
        "preflight": preflight_path,
        "provenance": provenance_path,
        "detail": detail_path,
        "counts": counts_path,
    })
    preflight, provenance = _require_valid_provenance(
        preflight_path, provenance_path, detail_path, now_utc=now_utc
    )
    try:
        result = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"OOS result cannot be read: {exc}") from exc
    if not isinstance(result, dict):
        raise ValueError("OOS result must be a JSON object")

    evidence = result.get("evidence_chain", {})
    expected_evidence = {
        "manifest_sha256": preflight["evidence_bindings"]["manifest_sha256"],
        "preflight_report_sha256": _sha256(preflight_path),
        "event_study_provenance_sha256": _sha256(provenance_path),
        "event_study_detail_sha256": _sha256(detail_path),
        "counts_output_sha256": _sha256(counts_path),
        "audit_logs_sha256": provenance["inputs_sha256"]["audit_logs"],
        "ohlc_data_sha256": provenance["inputs_sha256"]["ohlc_data"],
        "manifest_ohlc_data_sha256": preflight["evidence_bindings"]["ohlc_data"],
    }
    if evidence != expected_evidence:
        raise ValueError("OOS result evidence-chain hashes do not match the frozen input bundle")

    detail = pd.read_csv(detail_path)
    recomputed, expected_counts = build_oos_evaluation(
        detail, bootstrap_samples=BOOTSTRAP_SAMPLES, seed=SEED
    )
    published = {key: value for key, value in result.items() if key != "evidence_chain"}
    if published != recomputed:
        raise ValueError("published OOS result differs from deterministic frozen recomputation")

    actual_counts = pd.read_csv(counts_path)
    try:
        pd.testing.assert_frame_equal(
            actual_counts.reset_index(drop=True),
            expected_counts.reset_index(drop=True),
            check_dtype=False,
            check_exact=False,
            rtol=1e-12,
            atol=1e-12,
        )
    except AssertionError as exc:
        raise ValueError("published OOS cohort-count CSV differs from recomputation") from exc

    verification_time = pd.Timestamp.now(tz="UTC") if now_utc is None else pd.Timestamp(now_utc)
    verification_time = (
        verification_time.tz_localize("UTC")
        if verification_time.tzinfo is None else verification_time.tz_convert("UTC")
    )
    return {
        "verification_pass": True,
        "verified_at_utc": verification_time.isoformat(),
        "classification": recomputed["classification"],
        "bootstrap_samples": BOOTSTRAP_SAMPLES,
        "seed": SEED,
        "evidence_chain_verified": True,
        "result_recomputed": True,
        "counts_csv_recomputed": True,
        "verified_artifact_hashes": {
            "result": _sha256(result_path),
            "preflight": _sha256(preflight_path),
            "provenance": _sha256(provenance_path),
            "detail": _sha256(detail_path),
            "counts": _sha256(counts_path),
            "manifest": preflight["evidence_bindings"]["manifest_sha256"],
            "manifest_ohlc_data": preflight["evidence_bindings"]["ohlc_data"],
        },
        "note": (
            "Post-evaluation verification only. This confirms reproducibility "
            "of the preregistered pre-FVG event study, not executed-trade performance."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--result", required=True, type=Path)
    parser.add_argument("--preflight", required=True, type=Path)
    parser.add_argument("--provenance", required=True, type=Path)
    parser.add_argument("--detail", required=True, type=Path)
    parser.add_argument("--counts", required=True, type=Path)
    parser.add_argument(
        "--json-output", type=Path,
        default=Path("open_price_oos_result_verification.json"),
    )
    args = parser.parse_args()
    inputs = [
        args.result, args.preflight, args.provenance, args.detail, args.counts,
    ]
    input_paths = {path.expanduser().resolve() for path in inputs}
    if len(input_paths) != len(inputs) or args.json_output.expanduser().resolve() in input_paths:
        parser.error("verification output and all evidence input paths must be distinct")
    try:
        report = verify_oos_result(
            result_path=args.result,
            preflight_path=args.preflight,
            provenance_path=args.provenance,
            detail_path=args.detail,
            counts_path=args.counts,
        )
    except (OSError, ValueError, KeyError, TypeError, pd.errors.ParserError) as exc:
        parser.error(str(exc))
    args.json_output.parent.mkdir(parents=True, exist_ok=True)
    args.json_output.write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()

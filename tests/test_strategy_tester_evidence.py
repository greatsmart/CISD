import hashlib
import json

import pytest

from mql5_build_evidence import create_manifest
from strategy_tester_evidence import REQUIRED_CASES, SCHEMA, template, validate_evidence


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _valid_payload(tmp_path):
    source = tmp_path / "CISD_Master_EA.mq5"
    binary = tmp_path / "CISD_Master_EA.ex5"
    compile_log = tmp_path / "compile.log"
    build_manifest = tmp_path / "build.json"
    source.write_text("// EA source", encoding="utf-8")
    binary.write_bytes(b"ex5-build")
    compile_log.write_text("Result: 0 errors, 0 warnings", encoding="utf-8")
    manifest = create_manifest(source, binary, compile_log, "a" * 40, build_manifest)
    build_manifest.write_text(json.dumps(manifest), encoding="utf-8")

    artifact = tmp_path / "tester-evidence.txt"
    artifact.write_text("MT5 tester evidence", encoding="utf-8")
    case_rows = [
        {"id": case_id, "status": "PASS",
         "evidence": [{"path": artifact.name, "sha256": _sha(artifact)}]}
        for case_id in REQUIRED_CASES
    ]
    payload = {
        "schema": SCHEMA,
        "git_commit": "a" * 40,
        "build_manifest": build_manifest.name,
        "tester": {
            "broker_server": "Deriv-Demo",
            "account_type": "demo",
            "symbol": "EURUSD",
            "timeframe": "M5",
            "model": "Every tick based on real ticks",
            "date_from": "2026-12-01",
            "date_to": "2026-12-19",
            "initial_deposit": 100.0,
            "deposit_currency": "USD",
            "leverage": "1:100",
        },
        "stage_counts": {
            "bars_processed": 1000,
            "cisd_confirmations": 100,
            "fvg_qualified": 50,
            "h1h4_qualified": 30,
            "risk_approved": 20,
            "orders_sent": 10,
            "orders_filled": 8,
            "closed_trades": 6,
        },
        "cases": case_rows,
    }
    return payload, artifact


def test_template_contains_complete_required_case_matrix():
    payload = template()
    assert payload["schema"] == SCHEMA
    assert [case["id"] for case in payload["cases"]] == list(REQUIRED_CASES)
    assert all(case["status"] == "NOT_RUN" for case in payload["cases"])


def test_valid_build_bound_demo_tester_evidence_is_complete(tmp_path):
    payload, _ = _valid_payload(tmp_path)
    result = validate_evidence(payload, tmp_path)
    assert result["valid"] is True
    assert result["disposition"] == "EXECUTION_EVIDENCE_COMPLETE"
    assert result["build_verified"] is True
    assert result["passed_cases"] == len(REQUIRED_CASES)
    assert result["verified_evidence_artifacts"] == len(REQUIRED_CASES)


def test_zero_trade_run_is_diagnostic_only_not_execution_evidence(tmp_path):
    payload, _ = _valid_payload(tmp_path)
    payload["stage_counts"].update({
        "risk_approved": 0, "orders_sent": 0, "orders_filled": 0, "closed_trades": 0
    })
    result = validate_evidence(payload, tmp_path)
    assert result["valid"] is True
    assert result["disposition"] == "NO_EXECUTION_EVIDENCE"


def test_evidence_hash_mismatch_blocks_validation(tmp_path):
    payload, artifact = _valid_payload(tmp_path)
    artifact.write_text("tampered", encoding="utf-8")
    result = validate_evidence(payload, tmp_path)
    assert result["valid"] is False
    assert result["disposition"] == "INVALID_EVIDENCE"
    assert any("hash mismatch" in error for error in result["errors"])


def test_compiled_build_commit_must_match_tester_commit(tmp_path):
    payload, _ = _valid_payload(tmp_path)
    payload["git_commit"] = "b" * 40
    result = validate_evidence(payload, tmp_path)
    assert result["disposition"] == "INVALID_EVIDENCE"
    assert any("does not match" in error for error in result["errors"])


@pytest.mark.parametrize(
    "field,value,message",
    [
        ("account_type", "live", "must be demo"),
        ("model", "1 minute OHLC", "Every tick based on real ticks"),
    ],
)
def test_non_demo_or_non_real_tick_run_is_rejected(tmp_path, field, value, message):
    payload, _ = _valid_payload(tmp_path)
    payload["tester"][field] = value
    result = validate_evidence(payload, tmp_path)
    assert result["disposition"] == "INVALID_EVIDENCE"
    assert any(message in error for error in result["errors"])


def test_non_monotonic_pipeline_counts_are_rejected(tmp_path):
    payload, _ = _valid_payload(tmp_path)
    payload["stage_counts"]["orders_filled"] = 11
    result = validate_evidence(payload, tmp_path)
    assert result["disposition"] == "INVALID_EVIDENCE"
    assert any("stage count increases" in error for error in result["errors"])


def test_missing_scenario_case_prevents_complete_disposition(tmp_path):
    payload, _ = _valid_payload(tmp_path)
    payload["cases"] = payload["cases"][:-1]
    result = validate_evidence(payload, tmp_path)
    assert result["disposition"] == "INVALID_EVIDENCE"
    assert any("missing required cases" in error for error in result["errors"])


def test_failed_scenario_is_reported_as_test_failure(tmp_path):
    payload, _ = _valid_payload(tmp_path)
    payload["cases"][0]["status"] = "FAIL"
    result = validate_evidence(payload, tmp_path)
    assert result["valid"] is True
    assert result["disposition"] == "TEST_FAILURES"



def test_invalid_or_reversed_tester_date_window_is_rejected(tmp_path):
    payload, _ = _valid_payload(tmp_path)
    payload["tester"]["date_from"] = "2026-12-20"
    payload["tester"]["date_to"] = "2026-12-01"
    result = validate_evidence(payload, tmp_path)
    assert result["disposition"] == "INVALID_EVIDENCE"
    assert any("must not be after" in error for error in result["errors"])

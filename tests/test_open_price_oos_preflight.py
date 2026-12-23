import hashlib
import json
from pathlib import Path

import pandas as pd
import pytest

from open_price_oos_preflight import evaluate_preflight
from open_price_oos_manifest import build_manifest
from oos_test_support import evidence_files
from open_price_oos_evaluation import _require_passed_preflight, REQUIRED_PREFLIGHT_CHECKS
from open_price_oos_ledger import build_entry, _entry_hash


def _sha(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def _evidence(tmp_path):
    manifest_path, _, _, audit_hashes, ohlc_hashes, _ = evidence_files(tmp_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    integrity_path = tmp_path / "integrity.json"
    coverage_path = tmp_path / "coverage.json"
    parity_path = tmp_path / "parity.json"
    data_records = manifest["ohlc_data"]
    m5_hashes = {
        f"{symbol}:M5": data_records[f"{symbol}:M5"]["sha256"]
        for symbol in ("EURUSD", "XAUUSD", "BTCUSD")
    }
    _write_json(coverage_path, {
        "input_sha256": {"audit_logs": audit_hashes, "m5_data": m5_hashes},
        "evaluation_window_start_utc": "2026-12-20T00:00:00+00:00",
        "evaluation_window_end_exclusive_utc": "2027-03-20T00:00:00+00:00",
        "primary_horizon_m5_bars": 12, "coverage_pass": True,
        "audit_snapshots_seen": 100, "complete_audit_snapshots": 100,
        "unresolved_events": 0, "incomplete_12_bar_windows": 0,
        "complete_12_bar_windows": 20,
        "complete_24_bar_windows": 20, "incomplete_24_bar_windows": 0,
        "audit_snapshots_in_evaluation_window": 100,
        "audit_snapshots_with_m5_confirmation": 100,
        "unresolved_audit_snapshots": 0, "audit_snapshot_unresolved": [],
        "pre_fvg_shadow_events_reconciled": 20,
        "events_with_confirmation_bar": 20,
        "m5_snapshot_coverage_by_symbol": {
            symbol: {
                "first_m5_close_in_evaluation_window_utc": "2026-12-20T00:05:00+00:00",
                "last_m5_close_in_evaluation_window_utc": "2027-03-19T23:55:00+00:00",
                "audit_span_start_asof_utc": "2026-12-20T00:05:00+00:00",
                "audit_span_end_asof_utc": "2027-03-19T23:55:00+00:00",
                "m5_bars_closing_within_audit_span": 100,
                "matching_audit_snapshots": 100,
                "missing_audit_snapshots": 0,
                "m5_bars_before_first_audit_snapshot": 0,
                "m5_bars_after_latest_audit_snapshot": 0,
            }
            for symbol in ("EURUSD", "XAUUSD", "BTCUSD")
        },
    })
    _write_json(parity_path, {
        "input_sha256": {
            "audit_logs": audit_hashes,
            "ohlc_data": ohlc_hashes,
        },
        "audit_snapshots_seen": 100, "audit_snapshots_complete": 100,
        "comparisons": 1000, "matches": 1000, "mismatches": 0,
        "raw_comparisons": 500, "raw_mismatches": 0,
        "derived_comparisons": 500, "derived_mismatches": 0,
        "comparisons_by_symbol": {
            symbol: {"raw_comparisons": count, "raw_mismatches": 0,
                     "derived_comparisons": count, "derived_mismatches": 0}
            for symbol, count in (("EURUSD", 167), ("XAUUSD", 167), ("BTCUSD", 166))
        },
        "audit_snapshot_counts_by_symbol": {"EURUSD": 33, "XAUUSD": 33, "BTCUSD": 34},
        "derived_snapshot_counts_by_symbol": {
            symbol: {"derived_snapshots": count, "event_snapshots": count}
            for symbol, count in (("EURUSD", 33), ("XAUUSD", 33), ("BTCUSD", 34))
        },
        "derived_snapshots_complete": 100, "event_snapshots_complete": 100,
    })
    parity_csv = tmp_path / "parity.csv"
    mismatch_csv = tmp_path / "mismatches.csv"
    parity_rows = ["symbol,asof_utc,field,mql5,python,match,delta"]
    for index in range(1000):
        symbol = ("EURUSD", "XAUUSD", "BTCUSD")[index % 3]
        parity_rows.append(
            f"{symbol},2026-12-20T00:00,m5_close,1.1,1.1,True,0"
        )
    parity_csv.write_text("\n".join(parity_rows) + "\n", encoding="utf-8")
    mismatch_csv.write_text(
        "symbol,asof_utc,field,mql5,python,match,delta\n",
        encoding="utf-8",
    )
    parity_report = json.loads(parity_path.read_text(encoding="utf-8"))
    parity_report.update({
        "output": str(parity_csv.resolve()),
        "mismatch_output": str(mismatch_csv.resolve()),
        "output_sha256": {
            "parity_csv": hashlib.sha256(parity_csv.read_bytes()).hexdigest(),
            "mismatch_csv": hashlib.sha256(mismatch_csv.read_bytes()).hexdigest(),
        },
        "mismatch_rows": 0,
        "mismatches_by_field": {},
        "mismatches_by_symbol": {},
    })
    _write_json(parity_path, parity_report)
    ledger_path = tmp_path / "collection_ledger.jsonl"
    progress = {
        "protocol": "CISD Open Price Engine Phase 6",
        "report_type": "collection_progress_only",
        "generated_at_utc": "2027-03-20T03:00:00+00:00",
        "evaluation_window_utc": {
            "start_inclusive": "2026-12-20T00:00:00+00:00",
            "end_exclusive": "2027-03-20T00:00:00+00:00",
            "ohlc_required_through": "2027-03-20T02:00:00+00:00",
        },
        "collection_status": "READY_FOR_FINAL_GATES",
        "calendar_window_progress_pct": 100.0,
        "audit_snapshots_seen": 100,
        "complete_audit_snapshots": 100,
        "incomplete_audit_snapshots": 0,
        "latest_audit_timestamp_by_symbol_utc": {
            symbol: "2027-03-20T01:55:00+00:00"
            for symbol in ("EURUSD", "XAUUSD", "BTCUSD")
        },
        "pre_fvg_events_by_symbol_direction": {
            symbol: {"LONG": 1, "SHORT": 1}
            for symbol in ("EURUSD", "XAUUSD", "BTCUSD")
        },
        "coverage_window_counts": {
            "complete_12_bar_windows": 20,
            "incomplete_12_bar_windows": 0,
            "complete_24_bar_windows": 20,
            "incomplete_24_bar_windows": 0,
            "events_with_confirmation_bar": 20,
        },
        "readiness_blockers": [],
        "outcome_values_read": False,
        "evaluator_authorized": False,
        "input_sha256": {"audit_logs": audit_hashes, "m5_data": m5_hashes},
        "m5_timestamp_coverage_by_symbol": {
            symbol: {
                "rows": 100,
                "latest_timestamp_utc": "2027-03-20T02:00:00+00:00",
                "tail_complete": True,
            }
            for symbol in ("EURUSD", "XAUUSD", "BTCUSD")
        },
    }
    entry = build_entry(progress)
    ledger_path.write_text(
        json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    return manifest_path, integrity_path, coverage_path, parity_path, ledger_path


def _run(paths, now="2027-03-20T03:00:00Z"):
    return evaluate_preflight(
        manifest_path=paths[0], integrity_path=paths[1],
        coverage_path=paths[2], parity_path=paths[3],
        ledger_path=paths[4], now_utc=pd.Timestamp(now),
    )


def test_preflight_passes_only_when_all_evidence_gates_pass(tmp_path):
    paths = _evidence(tmp_path)
    result = _run(paths)
    failed = [item for item in result["checks"] if not item["passed"]]
    assert not failed, failed
    assert result["evaluator_may_run"] is True
    assert result["checks_passed"] == result["checks_total"]


@pytest.mark.parametrize("field,value", [
    ("complete_12_bar_windows", 19),
    ("events_with_confirmation_bar", 19),
])
def test_preflight_blocks_ledger_coverage_snapshot_mismatch(tmp_path, field, value):
    paths = _evidence(tmp_path)
    ledger_path = paths[4]
    entry = json.loads(ledger_path.read_text(encoding="utf-8"))
    if field == "complete_12_bar_windows":
        entry["coverage_window_counts"]["complete_12_bar_windows"] = value
        entry["coverage_window_counts"]["incomplete_12_bar_windows"] = 1
    else:
        entry["coverage_window_counts"]["events_with_confirmation_bar"] = value
        entry["coverage_window_counts"]["complete_12_bar_windows"] = value
        entry["coverage_window_counts"]["complete_24_bar_windows"] = value
    entry["entry_sha256"] = _entry_hash(entry)
    ledger_path.write_text(json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n",
                           encoding="utf-8")
    result = _run(paths)
    assert result["preflight_pass"] is False
    failed = {item["check"] for item in result["checks"] if not item["passed"]}
    assert "collection_ledger_integrity" in failed


def test_preflight_blocks_before_evaluation_window_is_complete(tmp_path):
    paths = _evidence(tmp_path)
    result = _run(paths, now="2027-03-19T23:59:59Z")
    assert result["preflight_pass"] is False
    assert result["evaluator_may_run"] is False
    failed = {item["check"] for item in result["checks"] if not item["passed"]}
    assert "evaluation_window_elapsed" in failed


def test_preflight_blocks_tampered_full_parity_csv(tmp_path):
    paths = list(_evidence(tmp_path))
    parity = json.loads(paths[3].read_text(encoding="utf-8"))
    Path(parity["output"]).write_text(
        "symbol,asof_utc,field,mql5,python,match,delta\n"
        "EURUSD,2026-12-20T00:00,m5_close,1.1,1.2,False,-0.1\n",
        encoding="utf-8",
    )
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "parity_artifacts_integrity" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_preflight_rejects_rehashed_parity_csv_with_invalid_match_flag(tmp_path):
    paths = list(_evidence(tmp_path))
    parity = json.loads(paths[3].read_text(encoding="utf-8"))
    output = Path(parity["output"])
    output.write_text(
        "symbol,asof_utc,field,mql5,python,match,delta\n"
        "EURUSD,2026-12-20T00:00,m5_close,1.1,1.1,UNKNOWN,0\n"
        + "".join(
            f"EURUSD,2026-12-20T00:00,m5_close,1.1,1.1,True,0\n"
            for _ in range(999)
        ),
        encoding="utf-8",
    )
    parity["output_sha256"]["parity_csv"] = hashlib.sha256(output.read_bytes()).hexdigest()
    paths[3] = _write_json(tmp_path / "parity.json", parity)
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "parity_artifacts_integrity" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_preflight_blocks_tampered_mismatch_extract(tmp_path):
    paths = list(_evidence(tmp_path))
    parity = json.loads(paths[3].read_text(encoding="utf-8"))
    Path(parity["mismatch_output"]).write_text(
        "symbol,asof_utc,field,mql5,python,match,delta\n"
        "EURUSD,2026-12-20T00:00,m5_close,1.1,1.2,False,-0.1\n",
        encoding="utf-8",
    )
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "parity_artifacts_integrity" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_preflight_blocks_parity_summary_with_forged_mismatch_counts(tmp_path):
    paths = list(_evidence(tmp_path))
    parity = json.loads(paths[3].read_text(encoding="utf-8"))
    parity["mismatch_rows"] = 1
    parity["mismatches_by_field"] = {"m5_close": 1}
    parity["mismatches_by_symbol"] = {"EURUSD": 1}
    paths[3] = _write_json(tmp_path / "parity.json", parity)
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "parity_artifacts_integrity" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_preflight_blocks_parity_mismatches(tmp_path):
    paths = list(_evidence(tmp_path))
    parity = json.loads(paths[3].read_text())
    parity["mismatches"] = 1
    paths[3] = _write_json(tmp_path / "parity.json", parity)
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "raw_and_derived_parity" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_preflight_blocks_incomplete_event_windows(tmp_path):
    paths = list(_evidence(tmp_path))
    coverage = json.loads(paths[2].read_text())
    coverage["incomplete_12_bar_windows"] = 1
    coverage["coverage_pass"] = False
    paths[2] = _write_json(tmp_path / "coverage.json", coverage)
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "raw_event_coverage" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_preflight_blocks_short_m5_tail(tmp_path):
    paths = list(_evidence(tmp_path))
    manifest = json.loads(paths[0].read_text())
    csv_path = Path(manifest["ohlc_data"]["BTCUSD:M5"]["path"])
    csv_path.write_text(
        "timestamp,open,high,low,close\n"
        "2027-03-20T01:55:00Z,1,1,1,1\n",
        encoding="utf-8",
    )
    paths[0] = _write_json(tmp_path / "manifest.json", manifest)
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "BTCUSD_m5_tail" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_preflight_blocks_when_derived_parity_was_not_executed(tmp_path):
    paths = list(_evidence(tmp_path))
    parity = json.loads(paths[3].read_text())
    parity["derived_comparisons"] = 0
    parity["comparisons"] = 500
    parity["matches"] = 500
    paths[3] = _write_json(tmp_path / "parity.json", parity)
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "raw_and_derived_parity" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_preflight_blocks_reports_bound_to_different_input_files(tmp_path):
    paths = list(_evidence(tmp_path))
    coverage = json.loads(paths[2].read_text())
    coverage["input_sha256"]["m5_data"]["EURUSD:M5"] = "different-file-hash"
    paths[2] = _write_json(tmp_path / "coverage.json", coverage)
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "coverage_input_hash_binding" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_preflight_blocks_parity_report_from_different_ohlc_file(tmp_path):
    paths = list(_evidence(tmp_path))
    parity = json.loads(paths[3].read_text())
    parity["input_sha256"]["ohlc_data"]["XAUUSD:D1"] = "wrong-file-hash"
    paths[3] = _write_json(tmp_path / "parity.json", parity)
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "parity_input_hash_binding" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_preflight_blocks_missing_symbol_parity_coverage(tmp_path):
    paths = list(_evidence(tmp_path))
    parity = json.loads(paths[3].read_text())
    parity["comparisons_by_symbol"].pop("BTCUSD")
    paths[3] = _write_json(tmp_path / "parity.json", parity)
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "raw_and_derived_parity" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_preflight_blocks_incomplete_derived_snapshot_records(tmp_path):
    paths = list(_evidence(tmp_path))
    parity = json.loads(paths[3].read_text())
    parity["derived_snapshots_complete"] -= 1
    paths[3] = _write_json(tmp_path / "parity.json", parity)
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "raw_and_derived_parity" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_preflight_blocks_per_symbol_missing_event_audit_records(tmp_path):
    paths = list(_evidence(tmp_path))
    parity = json.loads(paths[3].read_text())
    parity["derived_snapshot_counts_by_symbol"]["XAUUSD"]["event_snapshots"] -= 1
    paths[3] = _write_json(tmp_path / "parity.json", parity)
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "raw_and_derived_parity" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_preflight_rejects_malformed_per_symbol_parity_counts(tmp_path):
    paths = list(_evidence(tmp_path))
    parity = json.loads(paths[3].read_text())
    parity["comparisons_by_symbol"]["EURUSD"]["raw_comparisons"] = "100"
    paths[3] = _write_json(tmp_path / "parity.json", parity)
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "raw_and_derived_parity" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_preflight_blocks_per_symbol_parity_totals_that_do_not_reconcile(tmp_path):
    paths = list(_evidence(tmp_path))
    parity = json.loads(paths[3].read_text())
    parity["comparisons_by_symbol"]["BTCUSD"]["derived_comparisons"] = 165
    paths[3] = _write_json(tmp_path / "parity.json", parity)
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "raw_and_derived_parity" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_preflight_rejects_boolean_snapshot_counts(tmp_path):
    paths = list(_evidence(tmp_path))
    parity = json.loads(paths[3].read_text())
    parity["audit_snapshot_counts_by_symbol"]["EURUSD"] = True
    paths[3] = _write_json(tmp_path / "parity.json", parity)
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "raw_and_derived_parity" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_preflight_rejects_non_exact_tester_period(tmp_path):
    paths = list(_evidence(tmp_path))
    manifest = json.loads(paths[0].read_text())
    manifest["tester_environment"]["tester_period"] = "2026-12-20 to 2027-03-19"
    paths[0] = _write_json(tmp_path / "manifest.json", manifest)
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "tester_metadata_present" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_preflight_blocks_unmatched_oos_audit_snapshots(tmp_path):
    paths = list(_evidence(tmp_path))
    coverage = json.loads(paths[2].read_text())
    coverage["unresolved_audit_snapshots"] = 1
    coverage["audit_snapshots_with_m5_confirmation"] -= 1
    paths[2] = _write_json(tmp_path / "coverage.json", coverage)
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "raw_event_coverage" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_preflight_rejects_zero_oos_audit_snapshot_coverage(tmp_path):
    paths = list(_evidence(tmp_path))
    coverage = json.loads(paths[2].read_text())
    coverage["audit_snapshots_in_evaluation_window"] = 0
    coverage["audit_snapshots_with_m5_confirmation"] = 0
    paths[2] = _write_json(tmp_path / "coverage.json", coverage)
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "raw_event_coverage" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_preflight_rejects_boolean_coverage_counters(tmp_path):
    paths = list(_evidence(tmp_path))
    coverage = json.loads(paths[2].read_text())
    coverage["unresolved_audit_snapshots"] = False
    paths[2] = _write_json(tmp_path / "coverage.json", coverage)
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "raw_event_coverage" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_preflight_blocks_incomplete_24_bar_secondary_windows(tmp_path):
    paths = list(_evidence(tmp_path))
    coverage = json.loads(paths[2].read_text())
    coverage["incomplete_24_bar_windows"] = 1
    coverage["complete_24_bar_windows"] -= 1
    paths[2] = _write_json(tmp_path / "coverage.json", coverage)
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "raw_event_coverage" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_evaluator_rejects_rebound_ledger_with_coverage_snapshot_drift(tmp_path):
    paths = _evidence(tmp_path)
    result = _run(paths)
    assert result["preflight_pass"] is True
    ledger_path = paths[4]
    entry = json.loads(ledger_path.read_text(encoding="utf-8"))
    entry["coverage_window_counts"]["complete_12_bar_windows"] = 19
    entry["coverage_window_counts"]["incomplete_12_bar_windows"] = 1
    entry["entry_sha256"] = _entry_hash(entry)
    ledger_path.write_text(
        json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    binding = result["evidence_bindings"]["collection_ledger"]
    binding["sha256"] = _sha(ledger_path)
    binding["last_entry_sha256"] = entry["entry_sha256"]
    report_path = _write_json(tmp_path / "forged_preflight.json", result)
    with pytest.raises(ValueError, match="fail-closed preflight report or evidence bindings"):
        _require_passed_preflight(
            report_path, now_utc=pd.Timestamp("2027-03-20T03:00:00Z")
        )


def test_successful_preflight_report_is_rehashable_by_event_study_and_evaluator(tmp_path):
    paths = _evidence(tmp_path)
    result = _run(paths)
    assert {item["check"] for item in result["checks"]} == REQUIRED_PREFLIGHT_CHECKS
    report_path = _write_json(tmp_path / "preflight.json", result)
    assert _require_passed_preflight(report_path, now_utc=pd.Timestamp('2027-03-20T03:00:00Z')) == result



def test_preflight_blocks_m5_export_tail_beyond_last_tester_snapshot(tmp_path):
    paths = list(_evidence(tmp_path))
    coverage = json.loads(paths[2].read_text())
    coverage["m5_snapshot_coverage_by_symbol"]["EURUSD"][
        "m5_bars_after_latest_audit_snapshot"
    ] = 705
    coverage["coverage_pass"] = False
    paths[2] = _write_json(tmp_path / "coverage.json", coverage)
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "raw_event_coverage" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }



def test_preflight_blocks_tampered_collection_ledger(tmp_path):
    paths = list(_evidence(tmp_path))
    ledger = paths[4]
    ledger.write_text(ledger.read_text(encoding="utf-8").replace(
        '"collection_status":"READY_FOR_FINAL_GATES"',
        '"collection_status":"COLLECTING"',
    ), encoding="utf-8")
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "collection_ledger_integrity" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_preflight_blocks_ledger_bound_to_different_m5_export(tmp_path):
    paths = list(_evidence(tmp_path))
    entry = json.loads(paths[4].read_text(encoding="utf-8").splitlines()[0])
    entry["input_sha256"]["m5_data"]["EURUSD:M5"] = "0" * 64
    entry["entry_sha256"] = _entry_hash(entry)
    paths[4].write_text(
        json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "collection_ledger_integrity" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_preflight_blocks_collection_ledger_with_readiness_blockers(tmp_path):
    paths = list(_evidence(tmp_path))
    entry = json.loads(paths[4].read_text(encoding="utf-8").splitlines()[0])
    entry["readiness_blockers"] = ["INCOMPLETE_12_BAR_WINDOWS"]
    entry["entry_sha256"] = _entry_hash(entry)
    paths[4].write_text(
        json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "collection_ledger_integrity" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }



def test_preflight_blocks_missing_collection_ledger(tmp_path):
    paths = list(_evidence(tmp_path))
    paths[4].unlink()
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "collection_ledger_integrity" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_preflight_blocks_valid_ledger_with_coverage_counters_from_other_snapshot(tmp_path):
    paths = list(_evidence(tmp_path))
    entry = json.loads(paths[4].read_text(encoding="utf-8").splitlines()[0])
    entry["coverage_window_counts"]["complete_12_bar_windows"] = 19
    entry["coverage_window_counts"]["incomplete_12_bar_windows"] = 1
    from open_price_oos_ledger import _entry_hash
    entry["entry_sha256"] = _entry_hash(entry)
    paths[4].write_text(
        json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "collection_ledger_integrity" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }


def test_preflight_blocks_valid_ledger_with_different_snapshot_totals(tmp_path):
    paths = list(_evidence(tmp_path))
    entry = json.loads(paths[4].read_text(encoding="utf-8").splitlines()[0])
    entry["audit_snapshots_seen"] = 99
    entry["complete_audit_snapshots"] = 99
    from open_price_oos_ledger import _entry_hash
    entry["entry_sha256"] = _entry_hash(entry)
    paths[4].write_text(
        json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    result = _run(paths)
    assert result["preflight_pass"] is False
    assert "collection_ledger_integrity" in {
        item["check"] for item in result["checks"] if not item["passed"]
    }

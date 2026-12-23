import hashlib
import json
from pathlib import Path

import pandas as pd

from open_price_oos_preflight import evaluate_preflight
from open_price_oos_manifest import build_manifest
from open_price_oos_verify import verify_manifest
from open_price_oos_evaluation import _require_passed_preflight, REQUIRED_PREFLIGHT_CHECKS


def _sha(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def _evidence(tmp_path):
    def file(name: str, content: str) -> Path:
        path = tmp_path / name
        path.write_text(content, encoding="utf-8")
        return path

    ea_source = file("CISD_Master_EA.mq5", "void OnTick() {}\\n")
    source_labels = (
        "open_price_engine.py", "open_price_parity.py",
        "open_price_event_study.py", "open_price_oos_evaluation.py",
        "open_price_oos_coverage.py", "open_price_oos_manifest.py",
        "open_price_oos_verify.py", "open_price_oos_preflight.py",
    )
    sources = {
        label: file(label, f"# frozen source {label}\\n")
        for label in source_labels
    }
    audit_paths = [
        file(f"audit_part{i}.log", f"split audit {i}\\n")
        for i in range(1, 4)
    ]
    data_files = {}
    for symbol in ("EURUSD", "XAUUSD", "BTCUSD"):
        for timeframe in ("M5", "D1", "W1"):
            stamp = "2027-03-20T02:00:00Z" if timeframe == "M5" else "2027-03-20T00:00:00Z"
            path = file(
                f"{symbol}_{timeframe}.csv",
                f"timestamp,open,high,low,close\\n{stamp},1,1,1,1\\n",
            )
            data_files[(symbol, timeframe)] = path
    specs = file(
        "symbol_specs.json",
        '{"EURUSD":{"digits":5},"XAUUSD":{"digits":2},"BTCUSD":{"digits":2}}\\n',
    )
    protocol = Path(__file__).resolve().parents[1] / "docs" / "OPEN_PRICE_OOS_PREREGISTRATION.json"
    manifest = build_manifest(
        ea_source=ea_source, sources=sources, audit_logs=audit_paths,
        data_files=data_files, symbol_specs=specs, protocol=protocol,
        ea_commit="a" * 40, python_commit="b" * 40,
        tester_build="MetaTrader 5 build 0000", broker="Demo Broker",
        account_server="Demo-Server",
        tester_period="2026-12-20T00:00:00Z/2027-03-19T23:59:59Z",
        test_model="Every tick based on real ticks",
    )
    manifest_path = _write_json(tmp_path / "manifest.json", manifest)
    integrity_path = _write_json(
        tmp_path / "integrity.json", verify_manifest(manifest_path)
    )
    audit_hashes = {
        str(Path(record["path"]).resolve()): record["sha256"]
        for record in manifest["audit_logs"]
    }
    m5_hashes = {
        f"{symbol}:M5": manifest["ohlc_data"][f"{symbol}:M5"]["sha256"]
        for symbol in ("EURUSD", "XAUUSD", "BTCUSD")
    }
    coverage_path = _write_json(tmp_path / "coverage.json", {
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
    })
    parity_path = _write_json(tmp_path / "parity.json", {
        "input_sha256": {
            "audit_logs": audit_hashes,
            "ohlc_data": {
                key: record["sha256"] for key, record in manifest["ohlc_data"].items()
            },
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
    return manifest_path, integrity_path, coverage_path, parity_path


def _run(paths, now="2027-03-20T03:00:00Z"):
    return evaluate_preflight(
        manifest_path=paths[0], integrity_path=paths[1],
        coverage_path=paths[2], parity_path=paths[3],
        now_utc=pd.Timestamp(now),
    )


def test_preflight_passes_only_when_all_evidence_gates_pass(tmp_path):
    paths = _evidence(tmp_path)
    result = _run(paths)
    failed = [item for item in result["checks"] if not item["passed"]]
    assert not failed, failed
    assert result["evaluator_may_run"] is True
    assert result["checks_passed"] == result["checks_total"]


def test_preflight_blocks_before_evaluation_window_is_complete(tmp_path):
    paths = _evidence(tmp_path)
    result = _run(paths, now="2027-03-19T23:59:59Z")
    assert result["preflight_pass"] is False
    assert result["evaluator_may_run"] is False
    failed = {item["check"] for item in result["checks"] if not item["passed"]}
    assert "evaluation_window_elapsed" in failed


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


def test_successful_preflight_report_is_rehashable_by_event_study_and_evaluator(tmp_path):
    paths = _evidence(tmp_path)
    result = _run(paths)
    assert {item["check"] for item in result["checks"]} == REQUIRED_PREFLIGHT_CHECKS
    report_path = _write_json(tmp_path / "preflight.json", result)
    assert _require_passed_preflight(report_path) == result

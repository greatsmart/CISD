import hashlib
from pathlib import Path

import pandas as pd
import pytest

POST_WINDOW_NOW = pd.Timestamp('2027-03-20T03:00:00Z')

from open_price_oos_evaluation import (build_oos_evaluation, _require_passed_preflight, _require_valid_provenance, _validate_frozen_bootstrap, REQUIRED_PREFLIGHT_CHECKS)
from oos_test_support import evidence_files as _evidence_files
from open_price_oos_ledger import build_entry, verify_ledger



def _collection_ledger_binding(tmp_path, audit_hashes, ohlc_hashes):
    ledger_path = tmp_path / "collection_ledger.jsonl"
    m5_hashes = {
        f"{symbol}:M5": ohlc_hashes[f"{symbol}:M5"]
        for symbol in ("EURUSD", "XAUUSD", "BTCUSD")
    }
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
        __import__("json").dumps(entry, sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    verified = verify_ledger(ledger_path)
    return {
        "path": str(ledger_path.resolve()),
        "sha256": hashlib.sha256(ledger_path.read_bytes()).hexdigest(),
        "entries": verified["entries"],
        "last_entry_sha256": verified["last_entry_sha256"],
    }


def _detail(days=30):
    rows = []
    start = pd.Timestamp("2027-01-01T00:00:00Z")
    for day in range(days):
        for symbol in ("EURUSD", "XAUUSD", "BTCUSD"):
            base = start + pd.Timedelta(days=day)
            rows.extend([
                {
                    "symbol": symbol,
                    "event_time_utc": base.isoformat(),
                    "direction": "LONG",
                    "alignment": "ALIGNED",
                    "horizon_m5_bars": 12,
                    "directional_return_atr": 0.2,
                },
                {
                    "symbol": symbol,
                    "event_time_utc": (base + pd.Timedelta(minutes=60)).isoformat(),
                    "direction": "SHORT",
                    "alignment": "OPPOSED",
                    "horizon_m5_bars": 12,
                    "directional_return_atr": 0.0,
                },
            ])
    # This development-period row must not enter the frozen evaluation.
    rows.append({
        "symbol": "EURUSD",
        "event_time_utc": "2026-12-19T23:55:00Z",
        "direction": "LONG",
        "alignment": "ALIGNED",
        "horizon_m5_bars": 12,
        "directional_return_atr": 99.0,
    })
    return pd.DataFrame(rows)


def test_preregistered_evaluation_applies_window_nonoverlap_and_support_rule():
    report, counts = build_oos_evaluation(_detail(), bootstrap_samples=200, seed=17)
    assert report["classification"] == "SUPPORTED IN THIS EVALUATION WINDOW"
    assert report["minimum_evidence_met"] is True
    assert report["distinct_utc_event_days"] == 30
    assert report["primary_label_counts"] == {"ALIGNED": 90, "OPPOSED": 90}
    assert report["equal_weight_aligned_minus_opposed_atr"] == pytest.approx(0.2)
    assert report["positive_symbol_effects"] == 3
    assert report["bootstrap"]["valid_replicates_pct"] == 100.0
    assert len(counts) == 6


def test_global_day_bootstrap_is_deterministic_for_frozen_seed():
    first, _ = build_oos_evaluation(_detail(), bootstrap_samples=200, seed=20261223)
    second, _ = build_oos_evaluation(_detail(), bootstrap_samples=200, seed=20261223)
    assert first["bootstrap"] == second["bootstrap"]
    assert first["equal_weight_aligned_minus_opposed_atr"] == second[
        "equal_weight_aligned_minus_opposed_atr"
    ]


def test_evaluation_returns_insufficient_data_when_symbol_label_minimums_fail():
    report, _ = build_oos_evaluation(_detail(days=8), bootstrap_samples=200, seed=3)
    assert report["classification"] == "INSUFFICIENT DATA"
    assert report["minimum_evidence_met"] is False


def test_oos_evaluation_rejects_duplicate_primary_event_rows():
    frame = _detail()
    frame = pd.concat([frame, frame.iloc[[0]]], ignore_index=True)
    try:
        build_oos_evaluation(frame, bootstrap_samples=200, seed=3)
    except ValueError as exc:
        assert "duplicate" in str(exc)
    else:
        raise AssertionError("duplicate primary event was accepted")


def test_evaluator_preflight_gate_rejects_missing_or_failed_report(tmp_path):
    import json
    import pytest

    missing = tmp_path / "missing.json"
    with pytest.raises(ValueError, match="cannot be read"):
        _require_passed_preflight(missing, now_utc=POST_WINDOW_NOW)

    failed = tmp_path / "failed.json"
    failed.write_text(json.dumps({
        "preflight_pass": False, "evaluator_may_run": False,
        "checks_passed": 8, "checks_total": 9,
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="blocked"):
        _require_passed_preflight(failed, now_utc=POST_WINDOW_NOW)





def test_evaluator_preflight_gate_accepts_only_complete_pass(tmp_path):
    import json

    manifest_path, manifest_hash, gate_reports, audit_logs, ohlc_data, ohlc_paths = _evidence_files(tmp_path)
    ledger_binding = _collection_ledger_binding(tmp_path, audit_logs, ohlc_data)
    passed = tmp_path / "passed.json"
    report = {
        "preflight_pass": True, "evaluator_may_run": True,
        "checks_passed": len(REQUIRED_PREFLIGHT_CHECKS), "checks_total": len(REQUIRED_PREFLIGHT_CHECKS),
        "checks": [{"check": name, "passed": True} for name in sorted(REQUIRED_PREFLIGHT_CHECKS)],
        "evaluation_window_utc": {
            "start_inclusive": "2026-12-20T00:00:00+00:00",
            "end_exclusive": "2027-03-20T00:00:00+00:00",
            "ohlc_required_through": "2027-03-20T02:00:00+00:00",
        },
        "evidence_bindings": {
            "manifest_path": str(manifest_path.resolve()),
            "manifest_sha256": manifest_hash,
            "gate_reports": gate_reports,
            "collection_ledger": ledger_binding,
            "audit_logs": audit_logs,
            "ohlc_data": ohlc_data,
            "ohlc_paths": ohlc_paths,
        },
        "m5_latest_timestamps_utc": {
            symbol: "2027-03-20T02:00:00+00:00"
            for symbol in ("EURUSD", "XAUUSD", "BTCUSD")
        },
    }
    passed.write_text(json.dumps(report), encoding="utf-8")
    assert _require_passed_preflight(passed, now_utc=POST_WINDOW_NOW) == report


def _provenance_fixture(tmp_path):
    import hashlib
    import json

    manifest_path, manifest_hash, gate_reports, audit_hashes, ohlc_hashes, ohlc_paths = _evidence_files(tmp_path)
    ledger_binding = _collection_ledger_binding(tmp_path, audit_hashes, ohlc_hashes)
    detail = tmp_path / "detail.csv"
    detail.write_text("symbol,event_time_utc,direction,alignment,horizon_m5_bars,directional_return_atr\n", encoding="utf-8")
    detail_hash = hashlib.sha256(detail.read_bytes()).hexdigest()
    event_m5_hashes = {
        f"{symbol}:M5": ohlc_hashes[f"{symbol}:M5"]
        for symbol in ("EURUSD", "XAUUSD", "BTCUSD")
    }
    preflight = {
        "preflight_pass": True, "evaluator_may_run": True,
        "checks_passed": len(REQUIRED_PREFLIGHT_CHECKS), "checks_total": len(REQUIRED_PREFLIGHT_CHECKS),
        "checks": [{"check": name, "passed": True} for name in sorted(REQUIRED_PREFLIGHT_CHECKS)],
        "evaluation_window_utc": {
            "start_inclusive": "2026-12-20T00:00:00+00:00",
            "end_exclusive": "2027-03-20T00:00:00+00:00",
            "ohlc_required_through": "2027-03-20T02:00:00+00:00",
        },
        "evidence_bindings": {
            "manifest_path": str(manifest_path.resolve()),
            "manifest_sha256": manifest_hash,
            "gate_reports": gate_reports,
            "collection_ledger": ledger_binding,
            "audit_logs": audit_hashes,
            "ohlc_data": ohlc_hashes,
            "ohlc_paths": ohlc_paths,
        },
        "m5_latest_timestamps_utc": {
            symbol: "2027-03-20T02:00:00+00:00"
            for symbol in ("EURUSD", "XAUUSD", "BTCUSD")
        },
    }
    preflight_path = tmp_path / "preflight.json"
    preflight_path.write_text(json.dumps(preflight), encoding="utf-8")
    provenance = {
        "schema": "cisd-open-price-event-study-provenance-v1",
        "preflight_manifest_sha256": manifest_hash,
        "preflight_report": {
            "path": str(preflight_path.resolve()),
            "sha256": hashlib.sha256(preflight_path.read_bytes()).hexdigest(),
        },
        "audit_snapshots_seen": 100, "complete_audit_snapshots": 100,
        "horizons_m5_bars": [1, 3, 6, 12, 24],
        "inputs_sha256": {
            "audit_logs": audit_hashes,
            "ohlc_data": event_m5_hashes,
        },
        "outputs_sha256": {
            "detail": {"path": str(detail.resolve()), "sha256": detail_hash},
        },
    }
    provenance_path = tmp_path / "provenance.json"
    provenance_path.write_text(json.dumps(provenance), encoding="utf-8")
    return preflight_path, provenance_path, detail


def test_evaluator_requires_provenance_bound_to_preflight_inputs(tmp_path):
    paths = _provenance_fixture(tmp_path)
    preflight, provenance = _require_valid_provenance(*paths, now_utc=POST_WINDOW_NOW)
    assert preflight["preflight_pass"] is True
    assert provenance["schema"] == "cisd-open-price-event-study-provenance-v1"


def test_evaluator_rejects_aliased_preflight_provenance_and_detail_paths(tmp_path):
    import pytest
    shared = tmp_path / "shared.json"
    shared.write_text("{}", encoding="utf-8")
    detail = tmp_path / "detail.csv"
    detail.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="paths must be distinct"):
        _require_valid_provenance(shared, shared, detail, now_utc=POST_WINDOW_NOW)


def test_evaluator_rejects_tampered_event_study_detail(tmp_path):
    paths = list(_provenance_fixture(tmp_path))
    paths[2].write_text(paths[2].read_text() + "EURUSD,2027-01-01T00:00:00Z,LONG,ALIGNED,12,1.0\n", encoding="utf-8")
    import pytest
    with pytest.raises(ValueError, match="provenance does not match"):
        _require_valid_provenance(*paths, now_utc=POST_WINDOW_NOW)


def test_evaluator_rejects_provenance_from_different_raw_inputs(tmp_path):
    paths = list(_provenance_fixture(tmp_path))
    import json
    provenance = json.loads(paths[1].read_text())
    provenance["inputs_sha256"]["audit_logs"]["/evidence/audit_part1.log"] = "wrong"
    paths[1].write_text(json.dumps(provenance), encoding="utf-8")
    import pytest
    with pytest.raises(ValueError, match="provenance does not match"):
        _require_valid_provenance(*paths, now_utc=POST_WINDOW_NOW)


def test_evaluator_rejects_duplicate_audit_content_hashes_in_provenance(tmp_path):
    import json
    paths = list(_provenance_fixture(tmp_path))
    provenance = json.loads(paths[1].read_text(encoding="utf-8"))
    hashes = provenance["inputs_sha256"]["audit_logs"]
    paths_list = list(hashes)
    hashes[paths_list[1]] = hashes[paths_list[0]]
    paths[1].write_text(json.dumps(provenance), encoding="utf-8")
    with pytest.raises(ValueError, match="provenance does not match"):
        _require_valid_provenance(*paths, now_utc=POST_WINDOW_NOW)


def test_evaluator_rejects_invalid_ohlc_hash_in_provenance(tmp_path):
    import json
    paths = list(_provenance_fixture(tmp_path))
    provenance = json.loads(paths[1].read_text(encoding="utf-8"))
    provenance["inputs_sha256"]["ohlc_data"]["EURUSD:M5"] = "not-a-sha256"
    paths[1].write_text(json.dumps(provenance), encoding="utf-8")
    with pytest.raises(ValueError, match="provenance does not match"):
        _require_valid_provenance(*paths, now_utc=POST_WINDOW_NOW)


def test_evaluator_rejects_malformed_provenance_horizon_type(tmp_path):
    paths = list(_provenance_fixture(tmp_path))
    import json
    provenance = json.loads(paths[1].read_text())
    provenance["horizons_m5_bars"] = "1,3,6,12,24"
    paths[1].write_text(json.dumps(provenance), encoding="utf-8")
    import pytest
    with pytest.raises(ValueError, match="provenance does not match"):
        _require_valid_provenance(*paths, now_utc=POST_WINDOW_NOW)


def test_evaluator_rejects_preflight_with_false_check_even_if_counts_claim_pass(tmp_path):
    import json
    import pytest

    path = tmp_path / "preflight.json"
    report = {
        "preflight_pass": True, "evaluator_may_run": True,
        "checks_passed": len(REQUIRED_PREFLIGHT_CHECKS), "checks_total": len(REQUIRED_PREFLIGHT_CHECKS),
        "checks": [{"check": name, "passed": name != "raw_and_derived_parity"} for name in sorted(REQUIRED_PREFLIGHT_CHECKS)],
        "evaluation_window_utc": {
            "start_inclusive": "2026-12-20T00:00:00+00:00",
            "end_exclusive": "2027-03-20T00:00:00+00:00",
            "ohlc_required_through": "2027-03-20T02:00:00+00:00",
        },
        "evidence_bindings": {
            "manifest_sha256": "a" * 64,
            "gate_reports": {
                "integrity": {"path": "/reports/integrity.json", "sha256": "e" * 64},
                "coverage": {"path": "/reports/coverage.json", "sha256": "f" * 64},
                "parity": {"path": "/reports/parity.json", "sha256": "0" * 64},
            },
            "audit_logs": {f"/audit/{i}": str(i) * 64 for i in range(1, 4)},
            "ohlc_data": {
                f"{symbol}:{timeframe}": "d" * 64
                for symbol in ("EURUSD", "XAUUSD", "BTCUSD")
                for timeframe in ("M5", "D1", "W1")
            },
        },
    }
    path.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match="preflight report or evidence bindings are invalid"):
        _require_passed_preflight(path, now_utc=POST_WINDOW_NOW)


def test_evaluator_rejects_non_sha256_evidence_bindings(tmp_path):
    import json
    import pytest

    path = tmp_path / "preflight.json"
    report = {
        "preflight_pass": True, "evaluator_may_run": True,
        "checks_passed": 1, "checks_total": 1,
        "checks": [{"check": "all", "passed": True}],
        "evaluation_window_utc": {
            "start_inclusive": "2026-12-20T00:00:00+00:00",
            "end_exclusive": "2027-03-20T00:00:00+00:00",
            "ohlc_required_through": "2027-03-20T02:00:00+00:00",
        },
        "evidence_bindings": {
            "manifest_sha256": "not-a-hash",
            "audit_logs": {f"/audit/{i}": str(i) * 64 for i in range(1, 4)},
            "ohlc_data": {
                f"{symbol}:{timeframe}": "d" * 64
                for symbol in ("EURUSD", "XAUUSD", "BTCUSD")
                for timeframe in ("M5", "D1", "W1")
            },
        },
    }
    path.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match="preflight report or evidence bindings are invalid"):
        _require_passed_preflight(path, now_utc=POST_WINDOW_NOW)


def test_evaluator_requires_frozen_bootstrap_count_and_seed():
    import pytest
    _validate_frozen_bootstrap(5000, 20261223)
    with pytest.raises(ValueError, match="5000 bootstrap samples and seed 20261223"):
        _validate_frozen_bootstrap(2000, 20261223)
    with pytest.raises(ValueError, match="5000 bootstrap samples and seed 20261223"):
        _validate_frozen_bootstrap(5000, 42)


def test_evaluator_rejects_non_frozen_horizon_set_in_provenance(tmp_path):
    import json
    import pytest
    paths = list(_provenance_fixture(tmp_path))
    provenance = json.loads(paths[1].read_text())
    provenance["horizons_m5_bars"] = [1, 3, 6, 12]
    paths[1].write_text(json.dumps(provenance), encoding="utf-8")
    with pytest.raises(ValueError, match="provenance does not match"):
        _require_valid_provenance(*paths, now_utc=POST_WINDOW_NOW)


def test_oos_evaluation_rejects_invalid_direction_for_primary_rows():
    frame = _detail()
    frame.loc[0, "direction"] = "SIDEWAYS"
    with pytest.raises(ValueError, match="LONG or SHORT"):
        build_oos_evaluation(frame, bootstrap_samples=200, seed=3)


def test_oos_evaluation_rejects_non_finite_primary_outcome():
    import numpy as np
    frame = _detail()
    frame.loc[0, "directional_return_atr"] = np.inf
    with pytest.raises(ValueError, match="non-finite outcomes"):
        build_oos_evaluation(frame, bootstrap_samples=200, seed=3)


def test_oos_evaluation_rejects_primary_event_off_m5_grid():
    frame = _detail()
    frame.loc[0, "event_time_utc"] = "2027-01-01T00:02:00Z"
    with pytest.raises(ValueError, match="align to the M5 grid"):
        build_oos_evaluation(frame, bootstrap_samples=200, seed=3)


def test_evaluator_rejects_preflight_without_gate_report_hashes(tmp_path):
    import json
    import pytest

    path = tmp_path / "preflight.json"
    report = {
        "preflight_pass": True, "evaluator_may_run": True,
        "checks_passed": 1, "checks_total": 1,
        "checks": [{"check": "all", "passed": True}],
        "evaluation_window_utc": {
            "start_inclusive": "2026-12-20T00:00:00+00:00",
            "end_exclusive": "2027-03-20T00:00:00+00:00",
            "ohlc_required_through": "2027-03-20T02:00:00+00:00",
        },
        "evidence_bindings": {
            "manifest_sha256": "a" * 64,
            "audit_logs": {f"/audit/{i}": str(i) * 64 for i in range(1, 4)},
            "ohlc_data": {
                f"{symbol}:{timeframe}": "d" * 64
                for symbol in ("EURUSD", "XAUUSD", "BTCUSD")
                for timeframe in ("M5", "D1", "W1")
            },
        },
    }
    path.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match="preflight report or evidence bindings are invalid"):
        _require_passed_preflight(path, now_utc=POST_WINDOW_NOW)


def test_evaluator_rejects_preflight_report_changed_after_event_study(tmp_path):
    paths = list(_provenance_fixture(tmp_path))
    preflight = paths[0]
    preflight.write_text(preflight.read_text(encoding="utf-8") + " ", encoding="utf-8")
    with pytest.raises(ValueError, match="provenance does not match"):
        _require_valid_provenance(*paths, now_utc=POST_WINDOW_NOW)


def test_evaluator_rejects_market_data_changed_after_preflight(tmp_path):
    import json
    paths = list(_provenance_fixture(tmp_path))
    preflight = json.loads(paths[0].read_text(encoding="utf-8"))
    m5_path = Path(preflight["evidence_bindings"]["ohlc_paths"]["EURUSD:M5"])
    m5_path.write_text("tampered OHLC bytes", encoding="utf-8")
    with pytest.raises(ValueError, match="preflight report or evidence bindings are invalid"):
        _require_valid_provenance(*paths, now_utc=POST_WINDOW_NOW)


def test_evaluator_rejects_gate_report_changed_after_preflight(tmp_path):
    import json
    paths = list(_provenance_fixture(tmp_path))
    preflight = json.loads(paths[0].read_text(encoding="utf-8"))
    gate_path = Path(preflight["evidence_bindings"]["gate_reports"]["parity"]["path"])
    gate_path.write_text("tampered parity report", encoding="utf-8")
    with pytest.raises(ValueError, match="preflight report or evidence bindings are invalid"):
        _require_valid_provenance(*paths, now_utc=POST_WINDOW_NOW)


def test_oos_evaluation_rejects_symbols_outside_frozen_universe():
    frame = _detail()
    frame.loc[0, "symbol"] = "GBPUSD"
    with pytest.raises(ValueError, match="outside the frozen Phase 6 universe"):
        build_oos_evaluation(frame, bootstrap_samples=200, seed=3)


def test_oos_evaluation_rejects_unknown_alignment_label():
    frame = _detail()
    frame.loc[0, "alignment"] = "MAYBE"
    with pytest.raises(ValueError, match="alignment label outside the frozen protocol"):
        build_oos_evaluation(frame, bootstrap_samples=200, seed=3)


def test_oos_evaluation_rejects_unregistered_horizon():
    frame = _detail()
    frame.loc[0, "horizon_m5_bars"] = 18
    with pytest.raises(ValueError, match="frozen M5 bar set"):
        build_oos_evaluation(frame, bootstrap_samples=200, seed=3)


def test_oos_evaluation_missing_symbol_label_is_json_serializable():
    import json
    frame = _detail()
    frame = frame[~((frame["symbol"] == "XAUUSD") & (frame["alignment"] == "OPPOSED"))]
    report, _ = build_oos_evaluation(frame, bootstrap_samples=200, seed=3)
    assert report["minimum_evidence_met"] is False
    assert report["classification"] == "INSUFFICIENT DATA"
    assert report["symbol_effects_atr"]["XAUUSD"] is None
    json.dumps(report, allow_nan=False)


def test_evaluator_preflight_cannot_be_bypassed_before_window_end(tmp_path):
    import json
    path = tmp_path / "premature.json"
    report = {
        "preflight_pass": True, "evaluator_may_run": True,
        "checks_passed": len(REQUIRED_PREFLIGHT_CHECKS),
        "checks_total": len(REQUIRED_PREFLIGHT_CHECKS),
        "checks": [{"check": name, "passed": True} for name in REQUIRED_PREFLIGHT_CHECKS],
        "evaluation_window_utc": {
            "start_inclusive": "2026-12-20T00:00:00+00:00",
            "end_exclusive": "2027-03-20T00:00:00+00:00",
            "ohlc_required_through": "2027-03-20T02:00:00+00:00",
        },
        "evidence_bindings": {},
    }
    path.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match="until the frozen evaluation window has fully elapsed"):
        _require_passed_preflight(path, now_utc=pd.Timestamp("2027-03-19T23:59:59Z"))


def test_evaluator_revalidates_parity_report_content_not_only_its_hash(tmp_path):
    import hashlib
    import json
    paths = list(_provenance_fixture(tmp_path))
    preflight = json.loads(paths[0].read_text(encoding="utf-8"))
    parity_path = Path(preflight["evidence_bindings"]["gate_reports"]["parity"]["path"])
    parity = json.loads(parity_path.read_text(encoding="utf-8"))
    parity["mismatches"] = 1
    parity_path.write_text(json.dumps(parity), encoding="utf-8")
    preflight["evidence_bindings"]["gate_reports"]["parity"]["sha256"] = (
        hashlib.sha256(parity_path.read_bytes()).hexdigest()
    )
    paths[0].write_text(json.dumps(preflight), encoding="utf-8")
    provenance = json.loads(paths[1].read_text(encoding="utf-8"))
    provenance["preflight_report"]["sha256"] = hashlib.sha256(paths[0].read_bytes()).hexdigest()
    paths[1].write_text(json.dumps(provenance), encoding="utf-8")
    with pytest.raises(ValueError, match="preflight report or evidence bindings are invalid"):
        _require_valid_provenance(*paths, now_utc=POST_WINDOW_NOW)


def test_preflight_rejects_parity_csv_changed_after_summary_creation(tmp_path):
    import json
    paths = list(_provenance_fixture(tmp_path))
    preflight = json.loads(paths[0].read_text(encoding="utf-8"))
    parity_report_path = Path(
        preflight["evidence_bindings"]["gate_reports"]["parity"]["path"]
    )
    parity_report = json.loads(parity_report_path.read_text(encoding="utf-8"))
    parity_csv = Path(parity_report["output"])
    parity_csv.write_text(
        parity_csv.read_text(encoding="utf-8") + "EURUSD,2026-12-20T00:05,m5_close,1,2,False,-1\n",
        encoding="utf-8",
    )
    paths[0].write_text(json.dumps(preflight), encoding="utf-8")
    provenance = json.loads(paths[1].read_text(encoding="utf-8"))
    provenance["preflight_report"]["sha256"] = hashlib.sha256(paths[0].read_bytes()).hexdigest()
    paths[1].write_text(json.dumps(provenance), encoding="utf-8")
    with pytest.raises(ValueError, match="preflight report or evidence bindings are invalid"):
        _require_valid_provenance(*paths, now_utc=POST_WINDOW_NOW)


def test_parity_gate_reconciles_mismatch_extract_to_full_parity_csv(tmp_path):
    import hashlib
    from open_price_oos_evaluation import _parity_outputs_valid
    parity_csv = tmp_path / "parity.csv"
    mismatch_csv = tmp_path / "mismatches.csv"
    parity_csv.write_text(
        "symbol,asof_utc,field,mql5,python,match,delta\n"
        "EURUSD,2026-12-20T00:00,m5_close,1.1,1.1,True,0\n"
        "EURUSD,2026-12-20T00:05,w1_status,MISSING,AVAILABLE,False,\n",
        encoding="utf-8",
    )
    mismatch_csv.write_text(
        "symbol,asof_utc,field,mql5,python,match,delta\n",
        encoding="utf-8",
    )
    report = {
        "output": str(parity_csv),
        "mismatch_output": str(mismatch_csv),
        "output_sha256": {
            "parity_csv": hashlib.sha256(parity_csv.read_bytes()).hexdigest(),
            "mismatch_csv": hashlib.sha256(mismatch_csv.read_bytes()).hexdigest(),
        },
        "comparisons": 2, "mismatches": 0, "mismatch_rows": 0,
        "mismatches_by_field": {}, "mismatches_by_symbol": {},
    }
    assert _parity_outputs_valid(report) is False



def test_parity_gate_requires_full_csv_row_count_to_match_summary(tmp_path):
    import hashlib
    from open_price_oos_evaluation import _parity_outputs_valid

    parity_csv = tmp_path / "parity.csv"
    mismatch_csv = tmp_path / "mismatches.csv"
    parity_csv.write_text(
        "symbol,field,match\nEURUSD,m5_close,True\n",
        encoding="utf-8",
    )
    mismatch_csv.write_text("symbol,field,match\n", encoding="utf-8")
    report = {
        "output": str(parity_csv),
        "mismatch_output": str(mismatch_csv),
        "output_sha256": {
            "parity_csv": hashlib.sha256(parity_csv.read_bytes()).hexdigest(),
            "mismatch_csv": hashlib.sha256(mismatch_csv.read_bytes()).hexdigest(),
        },
        "comparisons": 2, "mismatches": 0, "mismatch_rows": 0,
        "mismatches_by_field": {}, "mismatches_by_symbol": {},
    }
    assert _parity_outputs_valid(report) is False


def test_parity_gate_rejects_outputs_that_overwrite_source_evidence(tmp_path):
    import hashlib
    from open_price_oos_evaluation import _parity_outputs_valid

    parity_csv = tmp_path / "parity.csv"
    mismatch_csv = tmp_path / "mismatches.csv"
    parity_csv.write_text("symbol,field,match\nEURUSD,m5_close,True\n", encoding="utf-8")
    mismatch_csv.write_text("symbol,field,match\n", encoding="utf-8")
    report = {
        "output": str(parity_csv),
        "mismatch_output": str(mismatch_csv),
        "output_sha256": {
            "parity_csv": hashlib.sha256(parity_csv.read_bytes()).hexdigest(),
            "mismatch_csv": hashlib.sha256(mismatch_csv.read_bytes()).hexdigest(),
        },
        "comparisons": 1, "mismatches": 0, "mismatch_rows": 0,
        "mismatches_by_field": {}, "mismatches_by_symbol": {},
    }
    assert _parity_outputs_valid(report, forbidden_paths=[parity_csv]) is False


def test_evaluator_rejects_collection_ledger_changed_after_preflight(tmp_path):
    import json
    paths = list(_provenance_fixture(tmp_path))
    preflight = json.loads(paths[0].read_text(encoding="utf-8"))
    ledger_path = Path(preflight["evidence_bindings"]["collection_ledger"]["path"])
    ledger_path.write_text(ledger_path.read_text(encoding="utf-8") + " ", encoding="utf-8")
    with pytest.raises(ValueError, match="preflight report or evidence bindings are invalid"):
        _require_valid_provenance(*paths, now_utc=POST_WINDOW_NOW)

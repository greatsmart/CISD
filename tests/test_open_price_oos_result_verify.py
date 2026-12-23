from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pandas as pd
import pytest

from open_price_oos_evaluation import (
    BOOTSTRAP_SAMPLES,
    SEED,
    REQUIRED_PREFLIGHT_CHECKS,
    build_oos_evaluation,
)
from open_price_oos_result_verify import verify_oos_result
from oos_test_support import evidence_files, collection_ledger_binding

POST_WINDOW_NOW = pd.Timestamp('2027-03-20T03:00:00Z')


def _result_bundle(tmp_path):
    manifest_path, manifest_hash, gate_reports, audit_logs, ohlc_data, ohlc_paths = evidence_files(tmp_path)
    ledger_binding = collection_ledger_binding(tmp_path, audit_logs, ohlc_data)
    preflight_path = tmp_path / "preflight.json"
    preflight = {
        "preflight_pass": True,
        "evaluator_may_run": True,
        "checks_passed": len(REQUIRED_PREFLIGHT_CHECKS),
        "checks_total": len(REQUIRED_PREFLIGHT_CHECKS),
        "checks": [
            {"check": name, "passed": True}
            for name in sorted(REQUIRED_PREFLIGHT_CHECKS)
        ],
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
    preflight_path.write_text(json.dumps(preflight), encoding="utf-8")

    rows = []
    for symbol in ("EURUSD", "XAUUSD", "BTCUSD"):
        for stamp, alignment, direction, outcome in (
            ("2026-12-20T00:00:00Z", "ALIGNED", "LONG", 0.3),
            ("2026-12-20T02:00:00Z", "OPPOSED", "SHORT", -0.1),
        ):
            for horizon in (1, 3, 6, 12, 24):
                rows.append({
                    "symbol": symbol,
                    "event_time_utc": stamp,
                    "direction": direction,
                    "alignment": alignment,
                    "horizon_m5_bars": horizon,
                    "directional_return_atr": outcome,
                    "mfe_atr": max(outcome, 0.0) + 0.2,
                    "mae_atr": min(outcome, 0.0) - 0.1,
                })
    detail_path = tmp_path / "open_price_event_study.csv"
    pd.DataFrame(rows).to_csv(detail_path, index=False)
    detail_hash = hashlib.sha256(detail_path.read_bytes()).hexdigest()
    m5_hashes = {
        f"{symbol}:M5": ohlc_data[f"{symbol}:M5"]
        for symbol in ("EURUSD", "XAUUSD", "BTCUSD")
    }
    provenance = {
        "schema": "cisd-open-price-event-study-provenance-v1",
        "preflight_manifest_sha256": manifest_hash,
        "preflight_report": {
            "path": str(preflight_path.resolve()),
            "sha256": hashlib.sha256(preflight_path.read_bytes()).hexdigest(),
        },
        "audit_snapshots_seen": 100,
        "complete_audit_snapshots": 100,
        "horizons_m5_bars": [1, 3, 6, 12, 24],
        "inputs_sha256": {"audit_logs": audit_logs, "ohlc_data": m5_hashes},
        "outputs_sha256": {
            "detail": {"path": str(detail_path.resolve()), "sha256": detail_hash},
        },
    }
    provenance_path = tmp_path / "provenance.json"
    provenance_path.write_text(json.dumps(provenance), encoding="utf-8")

    detail = pd.read_csv(detail_path)
    report, counts = build_oos_evaluation(
        detail, bootstrap_samples=BOOTSTRAP_SAMPLES, seed=SEED
    )
    counts_path = tmp_path / "counts.csv"
    counts.to_csv(counts_path, index=False)
    evidence_chain = {
        "manifest_sha256": manifest_hash,
        "preflight_report_sha256": hashlib.sha256(preflight_path.read_bytes()).hexdigest(),
        "event_study_provenance_sha256": hashlib.sha256(provenance_path.read_bytes()).hexdigest(),
        "event_study_detail_sha256": detail_hash,
        "counts_output_sha256": hashlib.sha256(counts_path.read_bytes()).hexdigest(),
        "audit_logs_sha256": audit_logs,
        "ohlc_data_sha256": m5_hashes,
        "manifest_ohlc_data_sha256": ohlc_data,
    }
    report["evidence_chain"] = evidence_chain
    result_path = tmp_path / "result.json"
    result_path.write_text(json.dumps(report, allow_nan=False), encoding="utf-8")
    return result_path, preflight_path, provenance_path, detail_path, counts_path


def test_result_verifier_recomputes_frozen_report_and_counts(tmp_path):
    paths = _result_bundle(tmp_path)
    result = verify_oos_result(
        result_path=paths[0], preflight_path=paths[1],
        provenance_path=paths[2], detail_path=paths[3], counts_path=paths[4], now_utc=POST_WINDOW_NOW,
    )
    assert result["verification_pass"] is True
    assert result["classification"] == "INSUFFICIENT DATA"
    assert result["bootstrap_samples"] == 5000
    assert result["seed"] == 20261223
    assert set(result["verified_artifact_hashes"]) == {
        "result", "preflight", "provenance", "detail", "counts", "manifest", "manifest_ohlc_data"
    }
    assert result["verified_at_utc"] == POST_WINDOW_NOW.isoformat()


def test_result_verifier_rejects_modified_published_classification(tmp_path):
    paths = list(_result_bundle(tmp_path))
    result = json.loads(paths[0].read_text(encoding="utf-8"))
    result["classification"] = "SUPPORTED"
    paths[0].write_text(json.dumps(result), encoding="utf-8")
    with pytest.raises(ValueError, match="differs from deterministic frozen recomputation"):
        verify_oos_result(
            result_path=paths[0], preflight_path=paths[1],
            provenance_path=paths[2], detail_path=paths[3], counts_path=paths[4], now_utc=POST_WINDOW_NOW,
        )


def test_result_verifier_rejects_modified_counts_csv(tmp_path):
    paths = list(_result_bundle(tmp_path))
    paths[4].write_text("tampered,count\\n", encoding="utf-8")
    with pytest.raises(ValueError, match="evidence-chain hashes"):
        verify_oos_result(
            result_path=paths[0], preflight_path=paths[1],
            provenance_path=paths[2], detail_path=paths[3], counts_path=paths[4], now_utc=POST_WINDOW_NOW,
        )


def test_result_verifier_rejects_changed_manifest_input(tmp_path):
    paths = list(_result_bundle(tmp_path))
    preflight = json.loads(paths[1].read_text(encoding="utf-8"))
    manifest_path = Path(preflight["evidence_bindings"]["manifest_path"])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    ea_binary = Path(manifest["ea_artifacts"]["binary"]["path"])
    ea_binary.write_text("changed binary", encoding="utf-8")
    with pytest.raises(ValueError, match="preflight report or evidence bindings are invalid"):
        verify_oos_result(
            result_path=paths[0], preflight_path=paths[1],
            provenance_path=paths[2], detail_path=paths[3], counts_path=paths[4], now_utc=POST_WINDOW_NOW,
        )


def test_result_verifier_checks_window_before_reading_result_artifacts(tmp_path):
    with pytest.raises(ValueError, match="until the frozen evaluation window has fully elapsed"):
        verify_oos_result(
            result_path=tmp_path / "not-created-result.json",
            preflight_path=tmp_path / "not-created-preflight.json",
            provenance_path=tmp_path / "not-created-provenance.json",
            detail_path=tmp_path / "not-created-detail.csv",
            counts_path=tmp_path / "not-created-counts.csv",
            now_utc=pd.Timestamp("2027-03-19T23:59:59Z"),
        )


def test_result_verifier_rejects_input_path_alias_before_opening_files(tmp_path):
    shared = tmp_path / "shared.json"
    shared.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="inputs must be distinct"):
        verify_oos_result(
            result_path=shared,
            preflight_path=shared,
            provenance_path=tmp_path / "missing-provenance.json",
            detail_path=tmp_path / "missing-detail.csv",
            counts_path=tmp_path / "missing-counts.csv",
            now_utc=POST_WINDOW_NOW,
        )

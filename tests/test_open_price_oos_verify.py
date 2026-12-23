import json
from pathlib import Path

import pytest

from open_price_oos_manifest import build_manifest
from open_price_oos_verify import verify_manifest


def _fixture(tmp_path: Path):
    def file(name: str, content: str) -> Path:
        path = tmp_path / name
        path.write_text(content, encoding="utf-8")
        return path

    ea = file("CISD_Master_EA.mq5", "void OnTick() {}\n")
    ea_binary = file("CISD_Master_EA.ex5", "compiled EA binary")
    compile_report = file("MetaEditor_compile_report.txt", "0 errors, 0 warnings, 1234 ms elapsed\n")
    sources = {
        label: file(label, f"# {label}\n")
        for label in (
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
    }
    logs = [file(f"audit_part{i}.log", f"log part {i}\n") for i in range(1, 4)]
    data = {
        (symbol, timeframe): file(f"{symbol}_{timeframe}.csv", "time,open,high,low,close\n")
        for symbol in ("EURUSD", "XAUUSD", "BTCUSD")
        for timeframe in ("M5", "D1", "W1")
    }
    specs = file("symbol_specs.json", '{"EURUSD":{"digits":5}}\n')
    protocol = file("protocol.json", "{\"protocol\":\"CISD Open Price Engine Phase 6\",\"version\":\"1.0\",\"status\":\"FROZEN_BEFORE_EVALUATION\",\"development_period_utc\":{\"start\":\"2026-12-01T00:00:00Z\",\"end\":\"2026-12-19T23:59:59Z\"},\"evaluation_period_utc\":{\"start\":\"2026-12-20T00:00:00Z\",\"end\":\"2027-03-19T23:59:59Z\",\"ohlc_data_required_through\":\"2027-03-20T02:00:00Z\"},\"symbols\":[\"EURUSD\",\"XAUUSD\",\"BTCUSD\"],\"timeframe\":\"M5\",\"event_population\":\"direction-specific pre-FVG CISD shadow events\",\"event_reference\":\"closed M5 confirmation candle close\",\"forward_window_starts\":\"next M5 candle\",\"primary\":{\"labels\":[\"ALIGNED\",\"OPPOSED\"],\"horizon_m5_bars\":12,\"outcome\":\"directional_return_atr\",\"selection\":\"horizon-specific greedy non-overlapping per symbol\",\"symbol_weighting\":\"equal weight across EURUSD, XAUUSD, BTCUSD\",\"effect\":\"mean ALIGNED return minus mean OPPOSED return\",\"bootstrap\":{\"method\":\"UTC-day cluster bootstrap\",\"resampling_scope\":\"global UTC days; preserve all symbols and both labels within each sampled day\",\"samples\":5000,\"seed\":20261223,\"confidence_level\":0.95,\"interval\":\"two-sided percentile\"},\"minimum_evidence\":{\"distinct_utc_event_days\":30,\"events_per_primary_label_overall\":30,\"events_per_primary_label_per_symbol\":10,\"bootstrap_replicates_with_both_labels_for_every_symbol_pct\":95},\"support_rule\":{\"minimum_effect_atr\":0.1,\"confidence_interval_lower_bound_gt\":0,\"positive_symbol_effects_minimum\":2}},\"secondary_horizons_m5_bars\":[1,3,6,24],\"alignment_labels\":[\"ALIGNED\",\"OPPOSED\",\"NON_DIRECTIONAL\",\"TRANSITIONING\",\"INSUFFICIENT\"],\"frozen\":{\"open_price_weights\":true,\"score_thresholds\":true,\"label_thresholds\":true,\"atr_method\":\"MT5-compatible SMA of true range\",\"event_definition\":true,\"execution_rules\":true}}" + "\n")
    manifest = build_manifest(
        ea_source=ea, ea_binary=ea_binary, compile_report=compile_report,
        sources=sources, audit_logs=logs, data_files=data,
        symbol_specs=specs, protocol=protocol, ea_commit="a" * 40,
        python_commit="b" * 40, tester_build="MT5 build 0000",
        broker="Demo Broker", account_server="Demo-Server",
        tester_period="2026-12-20T00:00:00Z/2027-03-19T23:59:59Z", test_model="Every tick based on real ticks",
    )
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return manifest_path, data, manifest


def test_verifier_accepts_unchanged_complete_manifest(tmp_path):
    manifest_path, _, _ = _fixture(tmp_path)
    result = verify_manifest(manifest_path)
    assert result["integrity_pass"] is True
    assert result["files_verified"] == 28
    assert result["failures"] == []


def test_verifier_detects_modified_ohlc_file(tmp_path):
    manifest_path, data, _ = _fixture(tmp_path)
    data[("XAUUSD", "M5")].write_text("tampered bytes\n", encoding="utf-8")
    result = verify_manifest(manifest_path)
    assert result["integrity_pass"] is False
    assert {"file": "OHLC XAUUSD:M5", "reason": "SIZE_MISMATCH"} in result["failures"]


def test_verifier_detects_missing_audit_log(tmp_path):
    manifest_path, _, manifest = _fixture(tmp_path)
    Path(manifest["audit_logs"][1]["path"]).unlink()
    result = verify_manifest(manifest_path)
    assert result["integrity_pass"] is False
    assert any(item["reason"] == "MISSING_OR_UNREADABLE" for item in result["failures"])


def test_verifier_rejects_incomplete_data_matrix(tmp_path):
    manifest_path, _, manifest = _fixture(tmp_path)
    manifest["ohlc_data"].pop("BTCUSD:W1")
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    try:
        verify_manifest(manifest_path)
    except ValueError as exc:
        assert "exact 3-symbol" in str(exc)
    else:
        raise AssertionError("incomplete manifest was accepted")


def test_verify_manifest_rejects_missing_runtime_environment(tmp_path):
    import json
    fixture = _fixture(tmp_path)
    manifest_path = fixture[0]
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest.pop("runtime_environment", None)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="runtime metadata"):
        verify_manifest(manifest_path)


def test_verifier_detects_compiled_ea_binary_tampering(tmp_path):
    manifest_path, _, manifest = _fixture(tmp_path)
    binary = Path(manifest["ea_artifacts"]["binary"]["path"])
    binary.write_text("changed compiled binary", encoding="utf-8")
    result = verify_manifest(manifest_path)
    assert result["integrity_pass"] is False
    assert any(item["file"] == "compiled EA binary" for item in result["failures"])


def test_verifier_rejects_compile_report_with_warning_count(tmp_path):
    manifest_path, _, manifest = _fixture(tmp_path)
    compile_report = Path(manifest["ea_artifacts"]["compile_report"]["path"])
    compile_report.write_text("1 errors, 0 warnings", encoding="utf-8")
    with pytest.raises(ValueError, match="exactly one"):
        verify_manifest(manifest_path)


def test_verify_manifest_rejects_runtime_drift(tmp_path):
    manifest_path, _, _ = _fixture(tmp_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["runtime_environment"]["packages"]["pandas"] = "0.0.0"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="environment differs"):
        verify_manifest(manifest_path)


def test_verifier_rejects_extra_unpinned_python_source(tmp_path):
    manifest_path, _, manifest = _fixture(tmp_path)
    manifest["sources"]["python"]["unreviewed_helper.py"] = dict(
        manifest["sources"]["python"]["open_price_engine.py"]
    )
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="exact frozen Python source set"):
        verify_manifest(manifest_path)


def test_verifier_rejects_duplicate_evidence_path_alias(tmp_path):
    manifest_path, _, manifest = _fixture(tmp_path)
    manifest["ohlc_data"]["EURUSD:D1"]["path"] = manifest["ohlc_data"]["EURUSD:M5"]["path"]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate or aliased evidence paths"):
        verify_manifest(manifest_path)


def test_verifier_rejects_duplicate_audit_content_hash_even_when_recorded(tmp_path):
    manifest_path, _, manifest = _fixture(tmp_path)
    manifest["audit_logs"][1]["sha256"] = manifest["audit_logs"][0]["sha256"]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate audit-log content hashes"):
        verify_manifest(manifest_path)


def test_verifier_rejects_relative_evidence_path(tmp_path):
    manifest_path, _, manifest = _fixture(tmp_path)
    manifest["sources"]["python"]["open_price_engine.py"]["path"] = "open_price_engine.py"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="path must be absolute"):
        verify_manifest(manifest_path)


def test_verifier_rejects_tampered_tester_model_metadata(tmp_path):
    manifest_path, _, manifest = _fixture(tmp_path)
    manifest["tester_environment"]["test_model"] = "1 minute OHLC"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="tester model"):
        verify_manifest(manifest_path)

import hashlib
from pathlib import Path

import pytest

from open_price_oos_manifest import build_manifest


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
    return ea, sources, logs, data, specs, protocol, ea_binary, compile_report


def _build(fixture, **overrides):
    ea, sources, logs, data, specs, protocol, ea_binary, compile_report = fixture
    args = {
        "ea_source": ea, "ea_binary": ea_binary, "compile_report": compile_report,
        "sources": sources, "audit_logs": logs,
        "data_files": data, "symbol_specs": specs, "protocol": protocol,
        "ea_commit": "a" * 40, "python_commit": "b" * 40,
        "tester_build": "MetaTrader 5 build 0000", "broker": "Demo Broker",
        "account_server": "Demo-Server", "tester_period": "2026-12-20T00:00:00Z/2027-03-19T23:59:59Z",
        "test_model": "Every tick based on real ticks",
    }
    args.update(overrides)
    return build_manifest(**args)


def test_manifest_hashes_raw_inputs_and_records_complete_data_matrix(tmp_path):
    fixture = _fixture(tmp_path)
    manifest = _build(fixture)
    expected = hashlib.sha256(fixture[0].read_bytes()).hexdigest()
    assert manifest["sources"]["ea"]["sha256"] == expected
    assert len(manifest["ohlc_data"]) == 9
    assert len(manifest["audit_logs"]) == 3
    assert manifest["integrity_policy"]["market_outcomes_were_not_parsed"] is True
    assert manifest["protocol"]["evaluation_window_utc"]["start"] == "2026-12-20T00:00:00Z"


def test_manifest_rejects_missing_data_matrix_member(tmp_path):
    fixture = _fixture(tmp_path)
    data = dict(fixture[3])
    data.pop(("BTCUSD", "W1"))
    with pytest.raises(ValueError, match="exactly 9"):
        _build(fixture, data_files=data)


def test_manifest_requires_three_distinct_split_logs(tmp_path):
    fixture = _fixture(tmp_path)
    with pytest.raises(ValueError, match="at least three"):
        _build(fixture, audit_logs=fixture[2][:2])
    with pytest.raises(ValueError, match="duplicate audit log"):
        _build(fixture, audit_logs=[fixture[2][0], fixture[2][0], fixture[2][2]])


def test_manifest_requires_all_frozen_python_sources(tmp_path):
    fixture = _fixture(tmp_path)
    sources = dict(fixture[1])
    sources.pop("open_price_oos_evaluation.py")
    with pytest.raises(ValueError, match="missing required source"):
        _build(fixture, sources=sources)


def test_manifest_requires_collection_ledger_source(tmp_path):
    fixture = _fixture(tmp_path)
    sources = dict(fixture[1])
    sources.pop("open_price_oos_ledger.py")
    with pytest.raises(ValueError, match="missing required source"):
        _build(fixture, sources=sources)


def test_manifest_requires_collection_runner_source(tmp_path):
    fixture = _fixture(tmp_path)
    sources = dict(fixture[1])
    sources.pop("open_price_oos_collect.py")
    with pytest.raises(ValueError, match="missing required source"):
        _build(fixture, sources=sources)


def test_manifest_hash_changes_when_file_bytes_change(tmp_path):
    fixture = _fixture(tmp_path)
    before = _build(fixture)["ohlc_data"]["EURUSD:M5"]["sha256"]
    fixture[3][("EURUSD", "M5")].write_text("changed bytes\n", encoding="utf-8")
    after = _build(fixture)["ohlc_data"]["EURUSD:M5"]["sha256"]
    assert before != after


def test_manifest_rejects_modified_frozen_primary_protocol(tmp_path):
    import json
    fixture = _fixture(tmp_path)
    protocol = json.loads(fixture[5].read_text(encoding="utf-8"))
    protocol["primary"]["horizon_m5_bars"] = 6
    fixture[5].write_text(json.dumps(protocol), encoding="utf-8")
    with pytest.raises(ValueError, match="does not match the frozen Phase 6 protocol"):
        _build(fixture)


def test_manifest_rejects_protocol_not_frozen_before_evaluation(tmp_path):
    import json
    fixture = _fixture(tmp_path)
    protocol = json.loads(fixture[5].read_text(encoding="utf-8"))
    protocol["status"] = "DRAFT"
    fixture[5].write_text(json.dumps(protocol), encoding="utf-8")
    with pytest.raises(ValueError, match="does not match the frozen Phase 6 protocol"):
        _build(fixture)


def test_manifest_rejects_inexact_tester_period(tmp_path):
    fixture = _fixture(tmp_path)
    with pytest.raises(ValueError, match="exact frozen UTC interval"):
        _build(fixture, tester_period="2026-12-20 to 2027-03-19")


def test_manifest_rejects_non_real_tick_model(tmp_path):
    fixture = _fixture(tmp_path)
    with pytest.raises(ValueError, match="Every tick based on real ticks"):
        _build(fixture, test_model="1 minute OHLC")


def test_manifest_rejects_compile_report_with_warnings(tmp_path):
    fixture = list(_fixture(tmp_path))
    fixture[7].write_text("1 errors, 0 warnings", encoding="utf-8")
    with pytest.raises(ValueError, match="exactly one"):
        _build(tuple(fixture))


def test_manifest_requires_compiled_ex5_binary(tmp_path):
    fixture = list(_fixture(tmp_path))
    fixture[6].rename(tmp_path / "CISD_Master_EA.bin")
    fixture[6] = tmp_path / "CISD_Master_EA.bin"
    with pytest.raises(ValueError, match="compiled .ex5"):
        _build(tuple(fixture))


def test_manifest_accepts_utf16_metaeditor_compile_report(tmp_path):
    fixture = list(_fixture(tmp_path))
    fixture[7].write_bytes("0 errors, 0 warnings".encode("utf-16"))
    manifest = _build(tuple(fixture))
    assert manifest["ea_artifacts"]["compile_report"]["size_bytes"] > 0


def test_manifest_rejects_unpinned_extra_python_source(tmp_path):
    fixture = _fixture(tmp_path)
    sources = dict(fixture[1])
    sources["unreviewed_helper.py"] = fixture[1]["open_price_engine.py"]
    with pytest.raises(ValueError, match="exact frozen set"):
        _build(fixture, sources=sources)

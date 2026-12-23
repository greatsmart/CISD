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
        )
    }
    logs = [file(f"audit_part{i}.log", f"log part {i}\n") for i in range(1, 4)]
    data = {
        (symbol, timeframe): file(f"{symbol}_{timeframe}.csv", "time,open,high,low,close\n")
        for symbol in ("EURUSD", "XAUUSD", "BTCUSD")
        for timeframe in ("M5", "D1", "W1")
    }
    specs = file("symbol_specs.json", '{"EURUSD":{"digits":5}}\n')
    protocol = file("protocol.json", '{"version":"1.0"}\n')
    return ea, sources, logs, data, specs, protocol


def _build(fixture, **overrides):
    ea, sources, logs, data, specs, protocol = fixture
    args = {
        "ea_source": ea, "sources": sources, "audit_logs": logs,
        "data_files": data, "symbol_specs": specs, "protocol": protocol,
        "ea_commit": "a" * 40, "python_commit": "b" * 40,
        "tester_build": "MetaTrader 5 build 0000", "broker": "Demo Broker",
        "account_server": "Demo-Server", "tester_period": "2026-12-20 to 2027-03-19",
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


def test_manifest_hash_changes_when_file_bytes_change(tmp_path):
    fixture = _fixture(tmp_path)
    before = _build(fixture)["ohlc_data"]["EURUSD:M5"]["sha256"]
    fixture[3][("EURUSD", "M5")].write_text("changed bytes\n", encoding="utf-8")
    after = _build(fixture)["ohlc_data"]["EURUSD:M5"]["sha256"]
    assert before != after

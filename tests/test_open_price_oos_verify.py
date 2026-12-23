import json
from pathlib import Path

from open_price_oos_manifest import build_manifest
from open_price_oos_verify import verify_manifest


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
    manifest = build_manifest(
        ea_source=ea, sources=sources, audit_logs=logs, data_files=data,
        symbol_specs=specs, protocol=protocol, ea_commit="a" * 40,
        python_commit="b" * 40, tester_build="MT5 build 0000",
        broker="Demo Broker", account_server="Demo-Server",
        tester_period="2026-12-20 through 2027-03-19 UTC", test_model="real ticks",
    )
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return manifest_path, data, manifest


def test_verifier_accepts_unchanged_complete_manifest(tmp_path):
    manifest_path, _, _ = _fixture(tmp_path)
    result = verify_manifest(manifest_path)
    assert result["integrity_pass"] is True
    assert result["files_verified"] == 23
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

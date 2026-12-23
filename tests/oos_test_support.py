"""Shared, file-backed evidence fixtures for OOS pipeline tests."""
import hashlib
import json
from pathlib import Path

from open_price_oos_manifest import build_manifest
from open_price_oos_verify import verify_manifest


def evidence_files(tmp_path: Path):
    def write(path: Path, content: str) -> str:
        path.write_text(content, encoding="utf-8")
        return hashlib.sha256(path.read_bytes()).hexdigest()

    ea_source = tmp_path / "CISD_Master_EA.mq5"
    write(ea_source, "void OnTick() {}\n")
    ea_binary = tmp_path / "CISD_Master_EA.ex5"
    write(ea_binary, "compiled EA binary fixture")
    compile_report = tmp_path / "MetaEditor_compile_report.txt"
    write(compile_report, "0 errors, 0 warnings, 1234 ms elapsed\n")
    source_labels = (
        "open_price_engine.py", "open_price_parity.py",
        "open_price_event_study.py", "open_price_oos_evaluation.py",
        "open_price_oos_coverage.py", "open_price_oos_manifest.py",
        "open_price_oos_verify.py", "open_price_oos_preflight.py",
            "open_price_oos_result_verify.py",
    )
    sources = {}
    for label in source_labels:
        path = tmp_path / label
        write(path, f"# frozen source {label}\n")
        sources[label] = path

    audit_paths = []
    for i in range(1, 4):
        path = tmp_path / f"audit_part{i}.log"
        write(path, f"audit evidence {i}\n")
        audit_paths.append(path)

    data_files = {}
    for symbol in ("EURUSD", "XAUUSD", "BTCUSD"):
        for timeframe in ("M5", "D1", "W1"):
            path = tmp_path / f"{symbol}_{timeframe}.csv"
            stamp = "2027-03-20T02:00:00Z" if timeframe == "M5" else "2027-03-20T00:00:00Z"
            write(path, f"timestamp,open,high,low,close\n{stamp},1,1,1,1\n")
            data_files[(symbol, timeframe)] = path

    symbol_specs = tmp_path / "symbol_specs.json"
    write(symbol_specs, '{"EURUSD":{"digits":5},"XAUUSD":{"digits":2},"BTCUSD":{"digits":2}}\n')
    protocol = Path(__file__).resolve().parents[1] / "docs" / "OPEN_PRICE_OOS_PREREGISTRATION.json"
    manifest = build_manifest(
        ea_source=ea_source, ea_binary=ea_binary, compile_report=compile_report,
        sources=sources, audit_logs=audit_paths,
        data_files=data_files, symbol_specs=symbol_specs, protocol=protocol,
        ea_commit="a" * 40, python_commit="b" * 40,
        tester_build="MetaTrader 5 build 0000", broker="Demo Broker",
        account_server="Demo-Server",
        tester_period="2026-12-20T00:00:00Z/2027-03-19T23:59:59Z",
        test_model="Every tick based on real ticks",
    )
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    integrity = verify_manifest(manifest_path)
    integrity_path = tmp_path / "integrity.json"
    integrity_path.write_text(json.dumps(integrity), encoding="utf-8")

    gate_reports = {
        "integrity": {
            "path": str(integrity_path.resolve()),
            "sha256": hashlib.sha256(integrity_path.read_bytes()).hexdigest(),
        }
    }
    for label in ("coverage", "parity"):
        path = tmp_path / f"{label}.json"
        write(path, f"{label} report evidence")
        gate_reports[label] = {
            "path": str(path.resolve()),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }

    audit_logs = {
        str(Path(record["path"]).resolve()): record["sha256"]
        for record in manifest["audit_logs"]
    }
    ohlc_data = {
        key: record["sha256"] for key, record in manifest["ohlc_data"].items()
    }
    ohlc_paths = {
        key: str(Path(record["path"]).resolve())
        for key, record in manifest["ohlc_data"].items()
    }
    return (
        manifest_path,
        hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
        gate_reports,
        audit_logs,
        ohlc_data,
        ohlc_paths,
    )

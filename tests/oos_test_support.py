"""Shared, file-backed evidence fixtures for OOS pipeline tests."""
import hashlib
import json
from pathlib import Path

from open_price_oos_manifest import build_manifest
from open_price_oos_verify import verify_manifest
from open_price_oos_ledger import build_entry, verify_ledger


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
        "open_price_oos_result_verify.py", "open_price_oos_ledger.py",
        "open_price_oos_collect.py",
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
    m5_hashes = {
        f"{symbol}:M5": ohlc_data[f"{symbol}:M5"]
        for symbol in ("EURUSD", "XAUUSD", "BTCUSD")
    }
    coverage_path = tmp_path / "coverage.json"
    write(coverage_path, json.dumps({
        "input_sha256": {"audit_logs": audit_logs, "m5_data": m5_hashes},
        "coverage_pass": True,
        "audit_snapshots_seen": 100, "complete_audit_snapshots": 100,
        "audit_snapshots_in_evaluation_window": 100,
        "audit_snapshots_with_m5_confirmation": 100,
        "unresolved_audit_snapshots": 0, "audit_snapshot_unresolved": [],
        "unresolved_events": 0,
        "pre_fvg_shadow_events_reconciled": 20,
        "events_with_confirmation_bar": 20,
        "complete_12_bar_windows": 20, "incomplete_12_bar_windows": 0,
        "complete_24_bar_windows": 20, "incomplete_24_bar_windows": 0,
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
    }))
    parity_path = tmp_path / "parity.json"
    symbol_counts = {"EURUSD": 33, "XAUUSD": 33, "BTCUSD": 34}
    comparison_counts = {"EURUSD": 167, "XAUUSD": 167, "BTCUSD": 166}
    write(parity_path, json.dumps({
        "input_sha256": {"audit_logs": audit_logs, "ohlc_data": ohlc_data},
        "audit_snapshots_seen": 100, "audit_snapshots_complete": 100,
        "comparisons": 1000, "matches": 1000, "mismatches": 0,
        "raw_comparisons": 500, "raw_mismatches": 0,
        "derived_comparisons": 500, "derived_mismatches": 0,
        "comparisons_by_symbol": {
            symbol: {
                "raw_comparisons": comparison_counts[symbol],
                "raw_mismatches": 0,
                "derived_comparisons": comparison_counts[symbol],
                "derived_mismatches": 0,
            }
            for symbol in symbol_counts
        },
        "audit_snapshot_counts_by_symbol": symbol_counts,
        "derived_snapshot_counts_by_symbol": {
            symbol: {"derived_snapshots": count, "event_snapshots": count}
            for symbol, count in symbol_counts.items()
        },
        "derived_snapshots_complete": 100, "event_snapshots_complete": 100,
    }))
    parity_csv = tmp_path / "parity.csv"
    mismatch_csv = tmp_path / "mismatches.csv"
    parity_rows = ["symbol,asof_utc,field,mql5,python,match,delta"]
    for index in range(1000):
        symbol = ("EURUSD", "XAUUSD", "BTCUSD")[index % 3]
        parity_rows.append(
            f"{symbol},2026-12-20T00:00,m5_close,1.1,1.1,True,0"
        )
    write(parity_csv, "\n".join(parity_rows) + "\n")
    write(mismatch_csv, "symbol,asof_utc,field,mql5,python,match,delta\n")
    parity_payload = json.loads(parity_path.read_text(encoding="utf-8"))
    parity_payload.update({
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
    write(parity_path, json.dumps(parity_payload))
    gate_reports = {
        "integrity": {
            "path": str(integrity_path.resolve()),
            "sha256": hashlib.sha256(integrity_path.read_bytes()).hexdigest(),
        },
        "coverage": {
            "path": str(coverage_path.resolve()),
            "sha256": hashlib.sha256(coverage_path.read_bytes()).hexdigest(),
        },
        "parity": {
            "path": str(parity_path.resolve()),
            "sha256": hashlib.sha256(parity_path.read_bytes()).hexdigest(),
        },
    }
    return (
        manifest_path,
        hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
        gate_reports,
        audit_logs,
        ohlc_data,
        ohlc_paths,
    )



def collection_ledger_binding(tmp_path: Path, audit_hashes: dict, ohlc_hashes: dict) -> dict:
    """Build a final, outcome-blind ledger fixture bound to the test evidence."""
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
        json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    verified = verify_ledger(ledger_path)
    return {
        "path": str(ledger_path.resolve()),
        "sha256": hashlib.sha256(ledger_path.read_bytes()).hexdigest(),
        "entries": verified["entries"],
        "last_entry_sha256": verified["last_entry_sha256"],
    }

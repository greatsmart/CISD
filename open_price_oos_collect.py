#!/usr/bin/env python3
"""Run one outcome-blind OOS collection cycle and append its custody ledger.

The command parses MQL5 audit metadata, reads only M5 CSV timestamps, hashes
input files, atomically publishes the progress report, then appends and
verifies one hash-chain entry. It restores the previous report if ledger
append fails, and an interrupted cycle can be safely retried. It never reads
OHLC price values or forward outcomes and cannot authorize the OOS evaluator.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path

import pandas as pd

from open_price_oos_coverage import SYMBOLS, load_m5_timestamps
from open_price_oos_ledger import (
    _same_collection_snapshot, _validate_progress, append_progress, verify_ledger,
)
from open_price_oos_progress import build_progress_report
from open_price_parity import parse_audit_logs


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.expanduser().resolve(strict=True).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_data_spec(spec: str) -> tuple[str, Path]:
    identity, separator, filename = spec.partition("=")
    symbol, colon, timeframe = identity.partition(":")
    symbol = symbol.strip().upper()
    if not separator or not colon or timeframe.strip().upper() != "M5":
        raise ValueError(f"invalid --data {spec!r}; expected SYMBOL:M5=CSV")
    if symbol not in SYMBOLS or not filename.strip():
        raise ValueError(f"invalid M5 symbol or path in --data {spec!r}")
    return symbol, Path(filename.strip())


def _write_json_staged(path: Path, payload: dict) -> Path:
    target = path.expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as stream:
            temp_name = stream.name
            json.dump(payload, stream, indent=2, sort_keys=True, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        return Path(temp_name)
    except Exception:
        if temp_name is not None:
            Path(temp_name).unlink(missing_ok=True)
        raise


def _write_json_atomic(path: Path, payload: dict) -> None:
    staged = _write_json_staged(path, payload)
    try:
        staged.replace(path.expanduser().resolve())
    except Exception:
        staged.unlink(missing_ok=True)
        raise


def _write_bytes_atomic(path: Path, payload: bytes) -> None:
    target = path.expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=target.parent, prefix=f".{target.name}.",
            suffix=".restore.tmp", delete=False,
        ) as stream:
            temp_name = stream.name
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        Path(temp_name).replace(target)
    except Exception:
        if temp_name is not None:
            Path(temp_name).unlink(missing_ok=True)
        raise


def run_collection_cycle(
    *,
    audit_logs: list[Path],
    data_files: dict[str, Path],
    progress_path: Path,
    ledger_path: Path,
    broker_gmt_offset: int | None = None,
    now_utc: pd.Timestamp | None = None,
) -> dict:
    if not audit_logs:
        raise ValueError("at least one audit-log file is required")
    if set(data_files) != set(SYMBOLS):
        raise ValueError(f"exactly one M5 CSV is required for each of {SYMBOLS}")
    resolved_audits = [path.expanduser().resolve(strict=True) for path in audit_logs]
    if len(set(resolved_audits)) != len(resolved_audits):
        raise ValueError("duplicate audit-log paths are not allowed")
    audit_hashes = {str(path): _sha256(path) for path in resolved_audits}
    m5_hashes_before = {
        f"{symbol}:M5": _sha256(path)
        for symbol, path in {
            symbol: data_files[symbol].expanduser().resolve(strict=True)
            for symbol in SYMBOLS
        }.items()
    }
    if len(set(audit_hashes.values())) != len(audit_hashes):
        raise ValueError("split audit-log files must have distinct contents")
    resolved_data = {
        symbol: path.expanduser().resolve(strict=True)
        for symbol, path in data_files.items()
    }
    resolved_progress = progress_path.expanduser().resolve()
    resolved_ledger = ledger_path.expanduser().resolve()
    if len(set(resolved_data.values())) != len(SYMBOLS):
        raise ValueError("each symbol must use a distinct M5 CSV path")
    protected_inputs = set(resolved_audits) | set(resolved_data.values())
    if resolved_progress in protected_inputs or resolved_ledger in protected_inputs:
        raise ValueError("progress and ledger outputs must not overwrite input evidence")
    if resolved_progress == resolved_ledger:
        raise ValueError("progress report and ledger must use different paths")

    # Load only timestamp columns from the M5 CSVs. No OHLC price is parsed.
    m5_data = {
        symbol: load_m5_timestamps(path, broker_gmt_offset)
        for symbol, path in resolved_data.items()
    }
    audit, snapshots_seen = parse_audit_logs(resolved_audits)
    if int(snapshots_seen) <= 0:
        raise ValueError("audit-log inputs contain no parseable Open Price audit snapshots")
    report = build_progress_report(
        audit, snapshots_seen, m5_data, now_utc=now_utc
    )
    report["input_sha256"] = {
        "audit_logs": audit_hashes,
        "m5_data": {
            f"{symbol}:M5": _sha256(resolved_data[symbol])
            for symbol in SYMBOLS
        },
    }
    report["collection_cycle"] = {
        "audit_log_parts": len(resolved_audits),
        "m5_symbols": list(SYMBOLS),
        "timestamp_only_m5_read": True,
        "outcome_values_read": False,
        "evaluator_authorized": False,
    }
    _validate_progress(report)

    # Evidence must not change while it is being parsed or timestamp-scanned.
    audit_hashes_after = {str(path): _sha256(path) for path in resolved_audits}
    m5_hashes_after = {
        f"{symbol}:M5": _sha256(resolved_data[symbol])
        for symbol in SYMBOLS
    }
    if audit_hashes_after != audit_hashes or m5_hashes_after != m5_hashes_before:
        raise RuntimeError("input evidence changed during collection; snapshot was discarded")

    # Verify append ordering before staging the report or mutating either output.
    ledger_before = verify_ledger(resolved_ledger)
    if ledger_before["entries"]:
        existing_entries = [
            json.loads(line)
            for line in resolved_ledger.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        previous = existing_entries[-1]
        current_time = pd.Timestamp(report["generated_at_utc"])
        previous_time = pd.Timestamp(previous["generated_at_utc"])
        current_time = current_time.tz_localize("UTC") if current_time.tzinfo is None else current_time.tz_convert("UTC")
        previous_time = previous_time.tz_localize("UTC") if previous_time.tzinfo is None else previous_time.tz_convert("UTC")
        same_snapshot = _same_collection_snapshot(previous, report)
        for symbol in SYMBOLS:
            current_tail = pd.Timestamp(
                report["m5_timestamp_coverage_by_symbol"][symbol]["latest_timestamp_utc"]
            )
            previous_tail = pd.Timestamp(
                previous["m5_timestamp_coverage_by_symbol"][symbol]["latest_timestamp_utc"]
            )
            current_tail = current_tail.tz_localize("UTC") if current_tail.tzinfo is None else current_tail.tz_convert("UTC")
            previous_tail = previous_tail.tz_localize("UTC") if previous_tail.tzinfo is None else previous_tail.tz_convert("UTC")
            if current_tail < previous_tail:
                raise ValueError(f"{symbol} M5 tail regressed; progress snapshot not replaced")
        if current_time < previous_time or (
            not same_snapshot and current_time == previous_time
        ):
            raise ValueError("collection timestamp must not regress and must advance for changed evidence")

    previous_progress = (
        resolved_progress.read_bytes() if resolved_progress.exists() else None
    )
    staged_report = _write_json_staged(resolved_progress, report)
    try:
        # Publish first so an interrupted process can safely retry and append
        # the same evidence on its next run. A reported append failure rolls
        # this publication back to the last known-good report.
        staged_report.replace(resolved_progress)
        ledger_result = append_progress(resolved_progress, resolved_ledger)
        ledger_after = ledger_result.get("ledger_verification", ledger_result)
        if ledger_after.get("integrity_pass") is not True:
            raise RuntimeError("collection ledger failed post-append verification")
        if ledger_result.get("appended") is not True:
            if previous_progress is None:
                raise RuntimeError(
                    "identical evidence is already ledgered but the progress report is missing; "
                    "restore the prior progress report before retrying"
                )
            _write_bytes_atomic(resolved_progress, previous_progress)
    except Exception:
        if previous_progress is None:
            resolved_progress.unlink(missing_ok=True)
        else:
            _write_bytes_atomic(resolved_progress, previous_progress)
        raise
    finally:
        staged_report.unlink(missing_ok=True)
    return {
        "progress_report": str(resolved_progress),
        "collection_status": report["collection_status"],
        "readiness_blockers": report["readiness_blockers"],
        "calendar_window_progress_pct": report.get("calendar_window_progress_pct"),
        "audit_snapshots_seen": report.get("audit_snapshots_seen", snapshots_seen),
        "complete_audit_snapshots": report.get("complete_audit_snapshots", len(audit)),
        "incomplete_audit_snapshots": report.get(
            "incomplete_audit_snapshots",
            max(0, int(snapshots_seen) - len(audit)),
        ),
        "latest_audit_timestamp_by_symbol_utc": report.get(
            "latest_audit_timestamp_by_symbol_utc", {}
        ),
        "m5_timestamp_coverage_by_symbol": report.get(
            "m5_timestamp_coverage_by_symbol", {}
        ),
        "pre_fvg_events_by_symbol_direction": report.get(
            "pre_fvg_events_by_symbol_direction", {}
        ),
        "coverage_window_counts": report.get("coverage_window_counts", {}),
        "ledger": ledger_result,
        "ledger_entries_before": ledger_before["entries"],
        "ledger_entries_after": ledger_after["entries"],
        "evaluator_authorized": False,
        "outcome_values_read": False,
        "interpretation": (
            "Outcome-blind collection only. A READY_FOR_FINAL_GATES status is "
            "not evaluator authorization; final manifest, integrity, parity, "
            "coverage, ledger and preflight gates remain mandatory."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit-log", required=True, action="append", type=Path)
    parser.add_argument(
        "--data",
        required=True,
        action="append",
        metavar="SYMBOL:M5=CSV",
        help="M5 CSV for EURUSD, XAUUSD and BTCUSD; timestamps only are parsed",
    )
    parser.add_argument(
        "--progress-report",
        type=Path,
        default=Path("open_price_oos_progress.json"),
    )
    parser.add_argument(
        "--ledger",
        type=Path,
        default=Path("open_price_oos_collection_ledger.jsonl"),
    )
    parser.add_argument("--broker-gmt-offset", type=int, default=None)
    args = parser.parse_args()
    try:
        data_files = {}
        for spec in args.data:
            symbol, path = _parse_data_spec(spec)
            if symbol in data_files:
                raise ValueError(f"duplicate M5 CSV for {symbol}")
            data_files[symbol] = path
        result = run_collection_cycle(
            audit_logs=args.audit_log,
            data_files=data_files,
            progress_path=args.progress_report,
            ledger_path=args.ledger,
            broker_gmt_offset=args.broker_gmt_offset,
        )
    except (OSError, ValueError, KeyError, TypeError, pd.errors.ParserError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()

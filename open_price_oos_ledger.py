#!/usr/bin/env python3
"""Append and verify an outcome-blind, hash-chained OOS collection ledger."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path

SYMBOLS = ("EURUSD", "XAUUSD", "BTCUSD")
SCHEMA = "cisd-open-price-oos-collection-ledger-v1"
EVALUATION_WINDOW = {
    "start_inclusive": "2026-12-20T00:00:00+00:00",
    "end_exclusive": "2027-03-20T00:00:00+00:00",
    "ohlc_required_through": "2027-03-20T02:00:00+00:00",
}
COLLECTION_STATUSES = {"COLLECTING", "EVIDENCE_INCOMPLETE", "READY_FOR_FINAL_GATES"}
ENTRY_FIELDS = {
    "schema", "sequence", "previous_entry_sha256", "generated_at_utc",
    "evaluation_window_utc", "collection_status", "calendar_window_progress_pct",
    "audit_snapshots_seen", "complete_audit_snapshots", "incomplete_audit_snapshots",
    "latest_audit_timestamp_by_symbol_utc", "pre_fvg_events_by_symbol_direction",
    "m5_timestamp_coverage_by_symbol", "coverage_window_counts", "readiness_blockers",
    "evaluator_authorized", "outcome_values_read", "input_sha256", "entry_sha256",
}


def _canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def _entry_hash(entry):
    return hashlib.sha256(
        _canonical({key: value for key, value in entry.items() if key != "entry_sha256"})
    ).hexdigest()


def _utc_datetime(value, label):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} is not a valid ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{label} must include a UTC offset")
    return parsed.astimezone(timezone.utc)


def _is_sha256(value):
    return isinstance(value, str) and len(value) == 64 and all(
        char in "0123456789abcdef" for char in value.lower()
    )


def _nonnegative_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _validate_input_hashes(hashes, label):
    if not isinstance(hashes, dict) or set(hashes) != {"audit_logs", "m5_data"}:
        raise ValueError(f"{label} input_sha256 must contain audit_logs and m5_data")
    audit_hashes = hashes["audit_logs"]
    if not isinstance(audit_hashes, dict) or not audit_hashes:
        raise ValueError(f"{label} is missing audit-log hashes")
    if any(
        not isinstance(path, str) or not path or not _is_sha256(value)
        for path, value in audit_hashes.items()
    ):
        raise ValueError(f"{label} contains an invalid audit-log SHA-256")
    if len({value.lower() for value in audit_hashes.values()}) != len(audit_hashes):
        raise ValueError(f"{label} contains duplicate audit-log content hashes")
    m5_hashes = hashes["m5_data"]
    if not isinstance(m5_hashes, dict) or set(m5_hashes) != {f"{symbol}:M5" for symbol in SYMBOLS}:
        raise ValueError(f"{label} must hash M5 inputs for all three symbols")
    if any(not _is_sha256(value) for value in m5_hashes.values()):
        raise ValueError(f"{label} contains an invalid M5 SHA-256")


def _same_collection_snapshot(previous, report):
    """Whether the evidence and recorded collection state are unchanged."""
    fields = (
        "collection_status",
        "audit_snapshots_seen",
        "complete_audit_snapshots",
        "incomplete_audit_snapshots",
        "latest_audit_timestamp_by_symbol_utc",
        "pre_fvg_events_by_symbol_direction",
        "m5_timestamp_coverage_by_symbol",
        "coverage_window_counts",
        "readiness_blockers",
        "input_sha256",
    )
    return all(previous.get(field) == report.get(field) for field in fields)


def _validate_snapshot_fields(snapshot, label):
    status = snapshot.get("collection_status")
    if not isinstance(status, str) or status not in COLLECTION_STATUSES:
        raise ValueError(f"{label} has an unsupported collection_status")
    if not isinstance(snapshot.get("readiness_blockers"), list) or any(
        not isinstance(item, str) or not item for item in snapshot["readiness_blockers"]
    ):
        raise ValueError(f"{label} readiness_blockers must be a list of non-empty strings")
    if (status == "READY_FOR_FINAL_GATES") != (len(snapshot["readiness_blockers"]) == 0):
        raise ValueError(f"{label} collection_status and readiness_blockers are inconsistent")
    generated = _utc_datetime(snapshot.get("generated_at_utc"), f"{label} collection timestamp")
    window_end = _utc_datetime(EVALUATION_WINDOW["end_exclusive"], "frozen evaluation end")
    if (status == "COLLECTING" and generated >= window_end) or (
        status != "COLLECTING" and generated < window_end
    ):
        raise ValueError(f"{label} collection_status is inconsistent with the frozen evaluation window")
    progress_pct = snapshot.get("calendar_window_progress_pct")
    if (
        not isinstance(progress_pct, (int, float))
        or isinstance(progress_pct, bool)
        or not math.isfinite(progress_pct)
        or not 0 <= progress_pct <= 100
    ):
        raise ValueError(f"{label} calendar_window_progress_pct must be between 0 and 100")
    counts = (
        "audit_snapshots_seen", "complete_audit_snapshots", "incomplete_audit_snapshots"
    )
    if any(not _nonnegative_int(snapshot.get(key)) for key in counts):
        raise ValueError(f"{label} audit snapshot counts must be non-negative integers")
    if (
        snapshot["complete_audit_snapshots"] + snapshot["incomplete_audit_snapshots"]
        != snapshot["audit_snapshots_seen"]
    ):
        raise ValueError(f"{label} audit snapshot counts do not reconcile")

    latest = snapshot.get("latest_audit_timestamp_by_symbol_utc")
    if not isinstance(latest, dict) or not set(latest).issubset(set(SYMBOLS)):
        raise ValueError(f"{label} latest audit timestamps have an invalid symbol map")
    for symbol, value in latest.items():
        _utc_datetime(value, f"{label} {symbol} latest audit timestamp")

    events = snapshot.get("pre_fvg_events_by_symbol_direction")
    if not isinstance(events, dict) or set(events) != set(SYMBOLS):
        raise ValueError(f"{label} pre-FVG event counts must cover all three symbols")
    for symbol in SYMBOLS:
        counts_for_symbol = events[symbol]
        if not isinstance(counts_for_symbol, dict) or set(counts_for_symbol) != {"LONG", "SHORT"}:
            raise ValueError(f"{label} {symbol} pre-FVG counts must contain LONG and SHORT")
        if any(not _nonnegative_int(counts_for_symbol[side]) for side in ("LONG", "SHORT")):
            raise ValueError(f"{label} {symbol} pre-FVG counts must be non-negative integers")

    coverage = snapshot.get("coverage_window_counts")
    if not isinstance(coverage, dict) or any(
        not isinstance(key, str) or not key or not _nonnegative_int(value)
        for key, value in coverage.items()
    ):
        raise ValueError(f"{label} coverage_window_counts must contain non-negative integer counts")
    reconciliations = (
        ("matched_m5_audit_snapshots", "missing_audit_snapshots", "expected_m5_audit_snapshots"),
        ("audit_snapshots_with_m5_confirmation", "unresolved_audit_snapshots", "audit_snapshots_in_evaluation_window"),
        ("complete_12_bar_windows", "incomplete_12_bar_windows", "events_with_confirmation_bar"),
        ("complete_24_bar_windows", "incomplete_24_bar_windows", "events_with_confirmation_bar"),
    )
    for left, right, total in reconciliations:
        if total in coverage:
            if left not in coverage or right not in coverage:
                raise ValueError(f"{label} coverage counters are missing members of {left}+{right}={total}")
            if coverage[left] + coverage[right] != coverage[total]:
                if total == "events_with_confirmation_bar" and left.startswith("complete_"):
                    horizon = "12" if "12_bar" in left else "24"
                    raise ValueError(f"{label} {horizon}-bar windows do not reconcile")
                if total == "expected_m5_audit_snapshots":
                    raise ValueError(f"{label} matched_m5_audit_snapshots plus missing_audit_snapshots do not reconcile")
                if total == "audit_snapshots_in_evaluation_window":
                    raise ValueError(f"{label} audit_snapshots_with_m5_confirmation plus unresolved_audit_snapshots do not reconcile")
                raise ValueError(f"{label} coverage counters do not reconcile: {left}+{right}!={total}")
    if "complete_12_bar_windows" in coverage and "complete_24_bar_windows" in coverage:
        if coverage["complete_12_bar_windows"] > coverage["complete_24_bar_windows"]:
            raise ValueError(f"{label} 12-bar complete windows exceed 24-bar complete windows")

    tails = snapshot.get("m5_timestamp_coverage_by_symbol")
    if not isinstance(tails, dict) or set(tails) != set(SYMBOLS):
        raise ValueError(f"{label} is missing per-symbol M5 tails")
    for symbol in SYMBOLS:
        symbol_tail = tails[symbol]
        if not isinstance(symbol_tail, dict):
            raise ValueError(f"{label} has an invalid {symbol} M5 tail")
        if not _nonnegative_int(symbol_tail.get("rows")):
            raise ValueError(f"{label} has an invalid {symbol} M5 row count")
        if not isinstance(symbol_tail.get("tail_complete"), bool):
            raise ValueError(f"{label} has an invalid {symbol} M5 tail_complete flag")
        _utc_datetime(symbol_tail.get("latest_timestamp_utc"), f"{label} {symbol} M5 tail")


def _validate_progress(report):
    if not isinstance(report, dict):
        raise ValueError("progress report must be a JSON object")
    if report.get("protocol") != "CISD Open Price Engine Phase 6" or report.get("report_type") != "collection_progress_only":
        raise ValueError("only CISD Phase 6 collection_progress_only reports are accepted")
    if report.get("outcome_values_read") is not False:
        raise ValueError("progress report must explicitly state outcome_values_read=false")
    if report.get("evaluator_authorized") is not False:
        raise ValueError("progress report must explicitly state evaluator_authorized=false")
    if report.get("evaluation_window_utc") != EVALUATION_WINDOW:
        raise ValueError("progress report does not match the frozen OOS evaluation window")
    _utc_datetime(report.get("generated_at_utc"), "collection timestamp")
    _validate_input_hashes(report.get("input_sha256"), "progress report")
    _validate_snapshot_fields(report, "progress report")


def _validate_ledger_entry(entry, line_no):
    label = f"ledger entry on line {line_no}"
    if not isinstance(entry, dict):
        raise ValueError(f"{label} must be a JSON object")
    if set(entry) != ENTRY_FIELDS:
        missing = sorted(ENTRY_FIELDS - set(entry))
        extra = sorted(set(entry) - ENTRY_FIELDS)
        raise ValueError(f"{label} has invalid fields; missing={missing}, extra={extra}")
    if entry.get("schema") != SCHEMA:
        raise ValueError(f"unsupported schema on line {line_no}")
    if not _nonnegative_int(entry.get("sequence")) or entry["sequence"] < 1:
        raise ValueError(f"invalid sequence on line {line_no}")
    previous_hash = entry.get("previous_entry_sha256")
    if previous_hash is not None and not _is_sha256(previous_hash):
        raise ValueError(f"invalid previous-entry SHA-256 on line {line_no}")
    if not _is_sha256(entry.get("entry_sha256")):
        raise ValueError(f"invalid entry SHA-256 on line {line_no}")
    if entry.get("evaluator_authorized") is not False or entry.get("outcome_values_read") is not False:
        raise ValueError(f"entry {line_no} is not outcome-blind")
    if entry.get("evaluation_window_utc") != EVALUATION_WINDOW:
        raise ValueError(f"entry {line_no} does not match the frozen OOS evaluation window")
    _utc_datetime(entry.get("generated_at_utc"), f"collection timestamp on line {line_no}")
    _validate_input_hashes(entry.get("input_sha256"), label)
    _validate_snapshot_fields(entry, label)


def build_entry(report, previous=None):
    _validate_progress(report)
    entry = {
        "schema": SCHEMA,
        "sequence": 1 if previous is None else previous["sequence"] + 1,
        "previous_entry_sha256": None if previous is None else previous["entry_sha256"],
        "generated_at_utc": report["generated_at_utc"],
        "evaluation_window_utc": report["evaluation_window_utc"],
        "collection_status": report["collection_status"],
        "calendar_window_progress_pct": report["calendar_window_progress_pct"],
        "audit_snapshots_seen": report["audit_snapshots_seen"],
        "complete_audit_snapshots": report["complete_audit_snapshots"],
        "incomplete_audit_snapshots": report["incomplete_audit_snapshots"],
        "latest_audit_timestamp_by_symbol_utc": report["latest_audit_timestamp_by_symbol_utc"],
        "pre_fvg_events_by_symbol_direction": report["pre_fvg_events_by_symbol_direction"],
        "m5_timestamp_coverage_by_symbol": report["m5_timestamp_coverage_by_symbol"],
        "coverage_window_counts": report["coverage_window_counts"],
        "readiness_blockers": report["readiness_blockers"],
        "evaluator_authorized": False,
        "outcome_values_read": False,
        "input_sha256": report["input_sha256"],
    }
    entry["entry_sha256"] = _entry_hash(entry)
    return entry


def _validate_ledger_progression(previous, current, line_no):
    """Reject a self-consistent hash chain whose collection counters move backwards."""
    for key in ("audit_snapshots_seen", "complete_audit_snapshots", "calendar_window_progress_pct"):
        if current[key] < previous[key]:
            raise ValueError(f"{key} regressed on line {line_no}")
    old_events = previous["pre_fvg_events_by_symbol_direction"]
    new_events = current["pre_fvg_events_by_symbol_direction"]
    for symbol in SYMBOLS:
        for side in ("LONG", "SHORT"):
            if new_events[symbol][side] < old_events[symbol][side]:
                raise ValueError(f"{symbol} {side} pre-FVG event count regressed on line {line_no}")
    old_tails = previous["m5_timestamp_coverage_by_symbol"]
    new_tails = current["m5_timestamp_coverage_by_symbol"]
    for symbol in SYMBOLS:
        old_item, new_item = old_tails[symbol], new_tails[symbol]
        if new_item["rows"] < old_item["rows"]:
            raise ValueError(f"{symbol} M5 row count regressed on line {line_no}")
        if _utc_datetime(new_item["latest_timestamp_utc"], f"{symbol} M5 tail") < _utc_datetime(
            old_item["latest_timestamp_utc"], f"previous {symbol} M5 tail"
        ):
            raise ValueError(f"{symbol} M5 tail regressed on line {line_no}")
        if old_item["tail_complete"] and not new_item["tail_complete"]:
            raise ValueError(f"{symbol} M5 tail completeness regressed on line {line_no}")
    old_coverage = previous["coverage_window_counts"]
    new_coverage = current["coverage_window_counts"]
    for key, old_value in old_coverage.items():
        if key in new_coverage and new_coverage[key] < old_value:
            if not any(token in key.casefold() for token in ("missing", "unresolved", "incomplete")):
                raise ValueError(f"coverage count {key} regressed on line {line_no}")

def verify_ledger(path):
    entries = []
    if not path.exists():
        return {
            "ledger": str(path), "entries": 0, "integrity_pass": True,
            "last_entry_sha256": None,
        }
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid JSON on line {line_no}: {exc}") from exc
        if not isinstance(entry, dict):
            raise ValueError(f"ledger entry on line {line_no} must be a JSON object")
        if not _is_sha256(entry.get("entry_sha256")) or entry["entry_sha256"] != _entry_hash(entry):
            raise ValueError(f"entry SHA-256 mismatch on line {line_no}")
        _validate_ledger_entry(entry, line_no)
        if entry["sequence"] != len(entries) + 1:
            raise ValueError(f"sequence mismatch on line {line_no}")
        previous_hash = entries[-1]["entry_sha256"] if entries else None
        if entry["previous_entry_sha256"] != previous_hash:
            raise ValueError(f"previous hash mismatch on line {line_no}")
        if entries:
            previous = entries[-1]
            if _utc_datetime(entry["generated_at_utc"], "collection timestamp") <= _utc_datetime(
                previous["generated_at_utc"], "previous collection timestamp"
            ):
                raise ValueError(f"collection timestamp did not advance on line {line_no}")
            _validate_ledger_progression(previous, entry, line_no)
        entries.append(entry)
    return {
        "ledger": str(path), "entries": len(entries), "integrity_pass": True,
        "last_entry_sha256": entries[-1]["entry_sha256"] if entries else None,
        "latest_generated_at_utc": entries[-1]["generated_at_utc"] if entries else None,
    }


def append_progress(progress_path, ledger_path):
    report = json.loads(progress_path.read_text(encoding="utf-8"))
    _validate_progress(report)
    verified = verify_ledger(ledger_path)
    previous = None
    if verified["entries"]:
        ledger_lines = [
            line for line in ledger_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        previous = json.loads(ledger_lines[-1])
    if previous is not None:
        for symbol in SYMBOLS:
            new_tail = report["m5_timestamp_coverage_by_symbol"][symbol]["latest_timestamp_utc"]
            old_tail = previous["m5_timestamp_coverage_by_symbol"][symbol]["latest_timestamp_utc"]
            if _utc_datetime(new_tail, f"{symbol} M5 tail") < _utc_datetime(
                old_tail, f"previous {symbol} M5 tail"
            ):
                raise ValueError(f"{symbol} M5 tail regressed")
        same_snapshot = _same_collection_snapshot(previous, report)
        current_time = _utc_datetime(report.get("generated_at_utc"), "collection timestamp")
        previous_time = _utc_datetime(previous.get("generated_at_utc"), "previous collection timestamp")
        if same_snapshot and current_time >= previous_time:
            return {
                "appended": False,
                "sequence": previous["sequence"],
                "entry_sha256": previous["entry_sha256"],
                "ledger_verification": verified,
                "interpretation": "Identical input hashes already recorded; duplicate collection snapshot not appended.",
            }
        if current_time <= previous_time:
            raise ValueError("collection timestamp did not advance")
    entry = build_entry(report, previous)
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    needs_separator = False
    if ledger_path.exists() and ledger_path.stat().st_size:
        with ledger_path.open("rb") as existing:
            existing.seek(-1, 2)
            needs_separator = existing.read(1) != b"\n"
    with ledger_path.open("a", encoding="utf-8", newline="\n") as stream:
        if needs_separator:
            stream.write("\n")
        stream.write(json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    return {
        "appended": True, "sequence": entry["sequence"],
        "entry_sha256": entry["entry_sha256"],
        "ledger_verification": verify_ledger(ledger_path),
        "interpretation": "Outcome-blind metadata only; evaluator remains locked.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--progress-report", type=Path)
    parser.add_argument("--ledger", type=Path, default=Path("open_price_oos_collection_ledger.jsonl"))
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    try:
        if args.verify_only:
            result = verify_ledger(args.ledger)
        else:
            if args.progress_report is None:
                parser.error("--progress-report is required unless --verify-only is used")
            result = append_progress(args.progress_report, args.ledger)
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
    check = result.get("ledger_verification", result)
    if not check.get("integrity_pass", False):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Report Phase 6 OOS collection progress without reading market outcomes.

This is an interim collection monitor only. It reads complete audit metadata
and M5 timestamps, never OHLC values, forward returns, or event-study results.
It can never authorize the evaluator; the final manifest/parity/coverage
preflight remains mandatory.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import pandas as pd

from open_price_oos_coverage import (
    EVAL_END_EXCLUSIVE,
    EVAL_START,
    SYMBOLS,
    load_m5_timestamps,
    reconcile_coverage,
)
from open_price_parity import parse_audit_logs

OHLC_REQUIRED_THROUGH = pd.Timestamp("2027-03-20T02:00:00Z")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.expanduser().resolve().open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_progress_report(
    audit: list[dict],
    snapshots_seen: int,
    m5_data: dict[str, pd.DataFrame],
    *,
    now_utc: pd.Timestamp | None = None,
) -> dict:
    now = pd.Timestamp.now(tz="UTC") if now_utc is None else pd.Timestamp(now_utc)
    now = now.tz_localize("UTC") if now.tzinfo is None else now.tz_convert("UTC")
    duration = (EVAL_END_EXCLUSIVE - EVAL_START).total_seconds()
    elapsed = (now - EVAL_START).total_seconds()
    progress_pct = min(100.0, max(0.0, elapsed / duration * 100.0))

    coverage = reconcile_coverage(audit, snapshots_seen, m5_data)
    latest_audit = {}
    events_by_symbol = {symbol: {"LONG": 0, "SHORT": 0} for symbol in SYMBOLS}
    for item in audit:
        symbol = item["symbol"]
        if symbol not in SYMBOLS:
            continue
        stamp = pd.Timestamp(str(item["asof_utc"]).replace(".", "-", 2).replace("T", " "))
        stamp = stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")
        if EVAL_START <= stamp < EVAL_END_EXCLUSIVE:
            previous = latest_audit.get(symbol)
            if previous is None or stamp > previous:
                latest_audit[symbol] = stamp
        tags = item.get("_tag_fields", {})
        if EVAL_START <= stamp < EVAL_END_EXCLUSIVE:
            if "CISD_OPEN_PRICE_CISD_LONG_SHADOW" in tags:
                events_by_symbol[symbol]["LONG"] += 1
            if "CISD_OPEN_PRICE_CISD_SHORT_SHADOW" in tags:
                events_by_symbol[symbol]["SHORT"] += 1

    m5_summary = {}
    tails_complete = True
    for symbol in SYMBOLS:
        frame = m5_data.get(symbol)
        # Timestamp-only frames intentionally have zero columns; DataFrame.empty
        # is therefore True even when their DatetimeIndex contains valid rows.
        if frame is None or len(frame.index) == 0:
            m5_summary[symbol] = {
                "rows": 0, "first_timestamp_utc": None,
                "latest_timestamp_utc": None, "tail_complete": False,
            }
            tails_complete = False
            continue
        first, latest = frame.index.min(), frame.index.max()
        tail_ok = latest >= OHLC_REQUIRED_THROUGH
        tails_complete = tails_complete and tail_ok
        m5_summary[symbol] = {
            "rows": int(len(frame.index)),
            "first_timestamp_utc": first.isoformat(),
            "latest_timestamp_utc": latest.isoformat(),
            "tail_complete": bool(tail_ok),
        }

    complete_snapshots = int(len(audit))
    incomplete_snapshots = max(0, int(snapshots_seen) - complete_snapshots)
    window_elapsed = now >= EVAL_END_EXCLUSIVE
    snapshots_reconciled = (
        coverage["audit_snapshots_in_evaluation_window"]
        == coverage["audit_snapshots_with_m5_confirmation"]
        and coverage["unresolved_audit_snapshots"] == 0
        and coverage["missing_audit_snapshots"] == 0
        and coverage["m5_bars_after_audit_span"] == 0
        and coverage["m5_bars_before_audit_span"] == 0
    )
    all_event_windows_complete = (
        coverage["unresolved_events"] == 0
        and coverage["incomplete_12_bar_windows"] == 0
        and coverage["incomplete_24_bar_windows"] == 0
    )

    readiness_blockers = []
    if not window_elapsed:
        readiness_blockers.append("EVALUATION_WINDOW_NOT_ELAPSED")
    if not tails_complete:
        readiness_blockers.append("ONE_OR_MORE_M5_TAILS_BEFORE_REQUIRED_TIMESTAMP")
    if incomplete_snapshots:
        readiness_blockers.append("INCOMPLETE_AUDIT_SNAPSHOTS")
    if coverage["unresolved_audit_snapshots"]:
        readiness_blockers.append("UNRESOLVED_AUDIT_SNAPSHOTS")
    if coverage["missing_audit_snapshots"]:
        readiness_blockers.append("M5_BARS_MISSING_AUDIT_SNAPSHOTS")
    if coverage["m5_bars_before_audit_span"]:
        readiness_blockers.append("M5_BARS_BEFORE_FIRST_AUDIT_SNAPSHOT")
    if coverage["m5_bars_after_audit_span"]:
        readiness_blockers.append("M5_BARS_AFTER_LAST_AUDIT_SNAPSHOT")
    if coverage["audit_snapshots_in_evaluation_window"] != coverage["audit_snapshots_with_m5_confirmation"]:
        readiness_blockers.append("AUDIT_SNAPSHOT_CONFIRMATION_BAR_GAP")
    if coverage["unresolved_events"]:
        readiness_blockers.append("UNRESOLVED_PRE_FVG_EVENTS")
    if coverage["incomplete_12_bar_windows"]:
        readiness_blockers.append("INCOMPLETE_12_BAR_WINDOWS")
    if coverage["incomplete_24_bar_windows"]:
        readiness_blockers.append("INCOMPLETE_24_BAR_WINDOWS")

    if not window_elapsed:
        status = "COLLECTING"
    elif not readiness_blockers:
        status = "READY_FOR_FINAL_GATES"
    else:
        status = "EVIDENCE_INCOMPLETE"

    return {
        "protocol": "CISD Open Price Engine Phase 6",
        "report_type": "collection_progress_only",
        "generated_at_utc": now.isoformat(),
        "evaluation_window_utc": {
            "start_inclusive": EVAL_START.isoformat(),
            "end_exclusive": EVAL_END_EXCLUSIVE.isoformat(),
            "ohlc_required_through": OHLC_REQUIRED_THROUGH.isoformat(),
        },
        "calendar_window_progress_pct": round(progress_pct, 4),
        "evaluation_window_elapsed": bool(window_elapsed),
        "collection_status": status,
        "readiness_blockers": readiness_blockers,
        "audit_snapshots_seen": int(snapshots_seen),
        "complete_audit_snapshots": complete_snapshots,
        "incomplete_audit_snapshots": incomplete_snapshots,
        "audit_snapshot_completion_pct": (
            round(complete_snapshots / snapshots_seen * 100.0, 4)
            if snapshots_seen else 0.0
        ),
        "latest_audit_timestamp_by_symbol_utc": {
            symbol: stamp.isoformat() if stamp is not None else None
            for symbol, stamp in latest_audit.items()
        },
        "pre_fvg_events_by_symbol_direction": events_by_symbol,
        "m5_timestamp_coverage_by_symbol": m5_summary,
        "coverage_window_counts": {
            key: coverage[key] for key in (
                "audit_snapshots_in_evaluation_window",
                "audit_snapshots_with_m5_confirmation",
                "unresolved_audit_snapshots",
                "expected_m5_audit_snapshots",
                "matched_m5_audit_snapshots",
                "missing_audit_snapshots",
                "m5_bars_after_audit_span",
                "m5_bars_before_audit_span",
                "pre_fvg_shadow_events_reconciled",
                "events_with_confirmation_bar",
                "complete_12_bar_windows",
                "incomplete_12_bar_windows",
                "complete_24_bar_windows",
                "incomplete_24_bar_windows",
                "unresolved_events",
            )
        },
        "checks": {
            "all_m5_tails_reach_required_timestamp": bool(tails_complete),
            "all_audit_snapshots_complete": incomplete_snapshots == 0,
            "all_in_window_audit_snapshots_reconciled": (
                coverage["audit_snapshots_in_evaluation_window"]
                == coverage["audit_snapshots_with_m5_confirmation"]
                and coverage["unresolved_audit_snapshots"] == 0
            ),
            "all_m5_bars_within_tester_audit_span_have_snapshots": (
                coverage["missing_audit_snapshots"] == 0
            ),
            "audit_span_covers_all_exported_m5_bars_in_evaluation_window": (
                coverage["m5_bars_before_audit_span"] == 0
                and coverage["m5_bars_after_audit_span"] == 0
            ),
            "all_pre_fvg_events_have_12_and_24_bar_windows": bool(all_event_windows_complete),
            "no_unresolved_audit_snapshots": coverage["unresolved_audit_snapshots"] == 0,
            "all_audit_snapshots_have_confirmation_bars": (
                coverage["audit_snapshots_in_evaluation_window"]
                == coverage["audit_snapshots_with_m5_confirmation"]
            ),
            "no_unresolved_pre_fvg_events": coverage["unresolved_events"] == 0,
            "no_incomplete_12_bar_windows": coverage["incomplete_12_bar_windows"] == 0,
            "no_incomplete_24_bar_windows": coverage["incomplete_24_bar_windows"] == 0,
        },
        "m5_audit_snapshot_coverage_by_symbol": coverage["m5_snapshot_coverage_by_symbol"],
        "missing_audit_snapshot_samples": coverage["missing_audit_snapshot_samples"],
        "incomplete_event_windows": [
            event for event in coverage["event_coverage"]
            if not event["primary_window_complete"]
            or not event["secondary_24_bar_window_complete"]
        ],
        "readiness_diagnostics": {
            "snapshots_reconciled": bool(snapshots_reconciled),
            "all_event_windows_complete": bool(all_event_windows_complete),
            "coverage_pass": bool(coverage["coverage_pass"]),
            "latest_m5_timestamps": {
                symbol: values["latest_timestamp_utc"]
                for symbol, values in m5_summary.items()
            },
        },
        "evaluator_authorized": False,
        "outcome_values_read": False,
        "interpretation": (
            "Interim collection telemetry only. This report never authorizes outcome "
            "inspection or evaluation; the final evidence manifest, raw/derived parity, "
            "coverage and fail-closed preflight remain mandatory."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit-log", required=True, action="append", type=Path)
    parser.add_argument(
        "--data", required=True, action="append",
        help="SYMBOL:M5=CSV; provide EURUSD, XAUUSD and BTCUSD",
    )
    parser.add_argument("--broker-gmt-offset", type=int, default=None)
    parser.add_argument(
        "--json-output", type=Path, default=Path("open_price_oos_progress.json")
    )
    args = parser.parse_args()

    m5_data = {}
    data_paths = {}
    for spec in args.data:
        key, separator, filename = spec.partition("=")
        symbol, colon, timeframe = key.partition(":")
        symbol = symbol.upper()
        if (
            not separator or not colon or timeframe.upper() != "M5"
            or symbol not in SYMBOLS
        ):
            parser.error(f"invalid --data {spec!r}; expected SYMBOL:M5=CSV")
        if symbol in m5_data:
            parser.error(f"duplicate M5 data for {symbol}")
        path = Path(filename)
        try:
            m5_data[symbol] = load_m5_timestamps(path, args.broker_gmt_offset)
        except (OSError, ValueError, pd.errors.ParserError) as exc:
            parser.error(str(exc))
        data_paths[symbol] = path

    missing = sorted(set(SYMBOLS).difference(m5_data))
    if missing:
        parser.error(f"missing M5 datasets for {missing}")

    try:
        audit, seen = parse_audit_logs(args.audit_log)
        report = build_progress_report(audit, seen, m5_data)
        report["input_sha256"] = {
            "audit_logs": {
                str(path.expanduser().resolve()): _sha256(path)
                for path in args.audit_log
            },
            "m5_data": {
                f"{symbol}:M5": _sha256(path)
                for symbol, path in data_paths.items()
            },
        }
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))

    args.json_output.parent.mkdir(parents=True, exist_ok=True)
    args.json_output.write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

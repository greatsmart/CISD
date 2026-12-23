#!/usr/bin/env python3
"""Reconcile raw pre-FVG CISD shadow-event coverage without reading outcomes.

Counts every direction-specific shadow event in complete audit snapshots and
checks whether every OOS audit snapshot maps to its confirmation candle and
whether shadow events have contiguous 12-bar primary and 24-bar maximum-horizon
forward windows. It does not read OHLC prices or calculate returns.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import pandas as pd

from open_price_parity import parse_audit_logs, _utc_timestamp

HORIZON = 12
MAX_HORIZON = 24
EVAL_START = pd.Timestamp("2026-12-20T00:00:00Z")
EVAL_END_EXCLUSIVE = pd.Timestamp("2027-03-20T00:00:00Z")
SYMBOLS = ("EURUSD", "XAUUSD", "BTCUSD")
SHADOW_TAGS = (
    ("CISD_OPEN_PRICE_CISD_LONG_SHADOW", "LONG"),
    ("CISD_OPEN_PRICE_CISD_SHORT_SHADOW", "SHORT"),
)


def load_m5_timestamps(path: Path, broker_gmt_offset: int | None = None) -> pd.DataFrame:
    """Load only the timestamp column; never read OHLC price columns."""
    header = pd.read_csv(path, nrows=0)
    lookup = {str(column).lower(): column for column in header.columns}
    time_col = next(
        (lookup[key] for key in ("timestamp", "time", "date", "datetime") if key in lookup),
        None,
    )
    if time_col is None:
        raise ValueError(f"{path}: no timestamp/time/date/datetime column")
    values = pd.read_csv(path, usecols=[time_col])[time_col]
    timestamps = pd.to_datetime(values, errors="raise")
    if timestamps.dt.tz is None:
        timestamps = timestamps.dt.tz_localize("UTC")
        if broker_gmt_offset is not None:
            timestamps = timestamps - pd.Timedelta(hours=broker_gmt_offset)
    else:
        timestamps = timestamps.dt.tz_convert("UTC")
    index = pd.DatetimeIndex(timestamps).sort_values()
    if index.has_duplicates:
        duplicate = index[index.duplicated()].unique()[0]
        raise ValueError(f"{path}: duplicate M5 timestamps found (first={duplicate})")
    return pd.DataFrame(index=index)


def reconcile_coverage(audit, snapshots_seen: int, m5_data: dict[str, pd.DataFrame]) -> dict:
    events = []
    unresolved = []
    audit_snapshot_unresolved = []
    audit_snapshot_keys = set()
    audit_snapshots_in_window = 0
    audit_snapshots_with_confirmation = 0
    excluded_outside_evaluation_window = 0
    for item in audit:
        symbol = item["symbol"]
        event_time = _utc_timestamp(item["asof_utc"])
        in_window = EVAL_START <= event_time < EVAL_END_EXCLUSIVE
        if in_window:
            audit_snapshots_in_window += 1
            snapshot_key = (symbol, event_time)
            if snapshot_key in audit_snapshot_keys:
                audit_snapshot_unresolved.append({
                    "symbol": symbol, "asof_utc": event_time.isoformat(),
                    "reason": "DUPLICATE_AUDIT_SNAPSHOT",
                })
            audit_snapshot_keys.add(snapshot_key)
            snapshot_frame = m5_data.get(symbol)
            confirmation_open = event_time - pd.Timedelta(minutes=5)
            if snapshot_frame is None or confirmation_open not in snapshot_frame.index:
                audit_snapshot_unresolved.append({
                    "symbol": symbol, "asof_utc": event_time.isoformat(),
                    "reason": "AUDIT_SNAPSHOT_CONFIRMATION_BAR_NOT_FOUND",
                })
            else:
                audit_snapshots_with_confirmation += 1
        tags = item.get("_tag_fields", {})
        for tag, direction in SHADOW_TAGS:
            if tag not in tags:
                continue
            if not in_window:
                excluded_outside_evaluation_window += 1
                continue
            frame = m5_data.get(symbol)
            if frame is None:
                unresolved.append({"symbol": symbol, "event_time_utc": event_time.isoformat(),
                                   "direction": direction, "reason": "MISSING_SYMBOL_M5_DATA"})
                continue
            # M5 index is candle-open time; event timestamp is its close.
            pos = frame.index.searchsorted(event_time - pd.Timedelta(minutes=5), side="right") - 1
            if pos < 0 or frame.index[pos] + pd.Timedelta(minutes=5) != event_time:
                unresolved.append({"symbol": symbol, "event_time_utc": event_time.isoformat(),
                                   "direction": direction, "reason": "CONFIRMATION_BAR_NOT_FOUND"})
                continue
            available = 0
            expected = event_time
            for bar_time in frame.index[pos + 1:pos + MAX_HORIZON + 1]:
                if bar_time != expected:
                    break
                available += 1
                expected += pd.Timedelta(minutes=5)
            next_position = pos + 1 + available
            next_available = (
                frame.index[next_position].isoformat()
                if next_position < len(frame.index) else None
            )
            events.append({
                "symbol": symbol,
                "event_time_utc": event_time.isoformat(),
                "direction": direction,
                "forward_bars_available": available,
                "next_expected_bar_open_utc": expected.isoformat(),
                "next_available_bar_open_utc": next_available,
                "window_gap_reason": (
                    None if available >= MAX_HORIZON
                    else "M5_EXPORT_TAIL_EXHAUSTED" if next_available is None
                    else "MISSING_M5_TIMESTAMP_BEFORE_NEXT_AVAILABLE_BAR"
                ),
                "primary_window_complete": available >= HORIZON,
                "secondary_24_bar_window_complete": available >= MAX_HORIZON,
            })

    # Reverse reconciliation: every exported M5 candle closing inside the
    # frozen evaluation window must have exactly one complete audit snapshot.
    # Audit timestamps are M5 candle close times; CSV index values are opens.
    m5_snapshot_coverage = {}
    missing_audit_snapshot_samples = []
    for symbol in SYMBOLS:
        frame = m5_data.get(symbol)
        expected_closes = []
        if frame is not None:
            expected_closes = [
                stamp + pd.Timedelta(minutes=5)
                for stamp in frame.index
                if EVAL_START <= stamp + pd.Timedelta(minutes=5) < EVAL_END_EXCLUSIVE
            ]
        matched = [
            stamp for stamp in expected_closes
            if (symbol, stamp) in audit_snapshot_keys
        ]
        missing = [
            stamp for stamp in expected_closes
            if (symbol, stamp) not in audit_snapshot_keys
        ]
        m5_snapshot_coverage[symbol] = {
            "m5_bars_closing_in_evaluation_window": len(expected_closes),
            "matching_audit_snapshots": len(matched),
            "missing_audit_snapshots": len(missing),
            "first_missing_asof_utc": missing[0].isoformat() if missing else None,
            "last_missing_asof_utc": missing[-1].isoformat() if missing else None,
        }
        for stamp in missing[:10]:
            missing_audit_snapshot_samples.append({
                "symbol": symbol,
                "asof_utc": stamp.isoformat(),
                "reason": "M5_BAR_HAS_NO_AUDIT_SNAPSHOT",
            })

    missing_audit_snapshots = sum(
        values["missing_audit_snapshots"]
        for values in m5_snapshot_coverage.values()
    )
    complete_events = [e for e in events if e["primary_window_complete"]]
    incomplete_events = [e for e in events if not e["primary_window_complete"]]
    complete_24_events = [e for e in events if e["secondary_24_bar_window_complete"]]
    incomplete_24_events = [e for e in events if not e["secondary_24_bar_window_complete"]]
    by_symbol = {}
    for symbol in SYMBOLS:
        subset = [e for e in events if e["symbol"] == symbol]
        by_symbol[symbol] = {
            "events_seen": len(subset),
            "complete_12_bar_windows": sum(e["primary_window_complete"] for e in subset),
            "incomplete_12_bar_windows": sum(not e["primary_window_complete"] for e in subset),
            "complete_24_bar_windows": sum(e["secondary_24_bar_window_complete"] for e in subset),
            "incomplete_24_bar_windows": sum(not e["secondary_24_bar_window_complete"] for e in subset),
        }
    return {
        "protocol": "CISD Open Price Engine Phase 6",
        "evaluation_window_start_utc": EVAL_START.isoformat(),
        "evaluation_window_end_exclusive_utc": EVAL_END_EXCLUSIVE.isoformat(),
        "primary_horizon_m5_bars": HORIZON,
        "audit_snapshots_seen": int(snapshots_seen),
        "complete_audit_snapshots": len(audit),
        "pre_fvg_shadow_events_reconciled": len(events) + len(unresolved),
        "events_excluded_outside_evaluation_window": excluded_outside_evaluation_window,
        "audit_snapshots_in_evaluation_window": audit_snapshots_in_window,
        "audit_snapshots_with_m5_confirmation": audit_snapshots_with_confirmation,
        "unresolved_audit_snapshots": len(audit_snapshot_unresolved),
        "audit_snapshot_unresolved": audit_snapshot_unresolved,
        "m5_snapshot_coverage_by_symbol": m5_snapshot_coverage,
        "expected_m5_audit_snapshots": sum(
            values["m5_bars_closing_in_evaluation_window"]
            for values in m5_snapshot_coverage.values()
        ),
        "matched_m5_audit_snapshots": sum(
            values["matching_audit_snapshots"]
            for values in m5_snapshot_coverage.values()
        ),
        "missing_audit_snapshots": missing_audit_snapshots,
        "missing_audit_snapshot_samples": missing_audit_snapshot_samples,
        "events_with_confirmation_bar": len(events),
        "complete_12_bar_windows": len(complete_events),
        "incomplete_12_bar_windows": len(incomplete_events),
        "complete_24_bar_windows": len(complete_24_events),
        "incomplete_24_bar_windows": len(incomplete_24_events),
        "unresolved_events": len(unresolved),
        "events_by_symbol": by_symbol,
        "unresolved": unresolved,
        "event_coverage": events,
        "coverage_pass": (
            len(unresolved) == 0
            and len(audit_snapshot_unresolved) == 0
            and audit_snapshots_with_confirmation == audit_snapshots_in_window
            and len(audit) == int(snapshots_seen)
            and len(events) == len(complete_events) + len(incomplete_events)
            and len(incomplete_events) == 0
            and len(incomplete_24_events) == 0
            and missing_audit_snapshots == 0
        ),
        "interpretation": "Structural event/window coverage only; no OHLC prices, forward returns, or outcomes were read.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit-log", required=True, action="append", type=Path)
    parser.add_argument("--data", required=True, action="append",
                        help="SYMBOL:M5=CSV; provide EURUSD, XAUUSD and BTCUSD")
    parser.add_argument("--broker-gmt-offset", type=int, default=None)
    parser.add_argument("--json-output", type=Path, default=Path("open_price_oos_coverage.json"))
    args = parser.parse_args()

    m5_data = {}
    for spec in args.data:
        key, sep, filename = spec.partition("=")
        symbol, colon, timeframe = key.partition(":")
        symbol = symbol.upper()
        if not sep or not colon or timeframe.upper() != "M5" or symbol not in SYMBOLS:
            parser.error(f"invalid --data {spec!r}; expected SYMBOL:M5=CSV for {SYMBOLS}")
        if symbol in m5_data:
            parser.error(f"duplicate M5 data for {symbol}")
        m5_data[symbol] = load_m5_timestamps(Path(filename), args.broker_gmt_offset)
    missing = sorted(set(SYMBOLS).difference(m5_data))
    if missing:
        parser.error(f"missing M5 datasets for {missing}")

    audit, seen = parse_audit_logs(args.audit_log)
    report = reconcile_coverage(audit, seen, m5_data)
    def sha256_file(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    report["input_sha256"] = {
        "audit_logs": {
            str(path.expanduser().resolve()): sha256_file(path.expanduser().resolve())
            for path in args.audit_log
        },
        "m5_data": {
            f"{spec.split('=', 1)[0].split(':', 1)[0].upper()}:M5":
                sha256_file(Path(spec.split('=', 1)[1]).expanduser().resolve())
            for spec in args.data
        },
    }
    args.json_output.parent.mkdir(parents=True, exist_ok=True)
    args.json_output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k not in ("event_coverage", "unresolved", "audit_snapshot_unresolved")}, indent=2))
    if not report["coverage_pass"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Descriptive forward-outcome study for pre-FVG CISD Open Price shadows.

This is an event study, not a trade simulator: events have not passed the
strategy's downstream filters and no fills, costs, stops or targets are modeled.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from open_price_parity import load_ohlc, parse_audit_logs, _utc_timestamp
from open_price_oos_evaluation import _require_passed_preflight

DEFAULT_HORIZONS = (1, 3, 6, 12, 24)
OOS_START = pd.Timestamp("2026-12-20T00:00:00Z")
OOS_END_EXCLUSIVE = pd.Timestamp("2027-03-20T00:00:00Z")


def build_event_study(audit, datasets, horizons=DEFAULT_HORIZONS):
    """Return per-event forward outcomes and cohort summaries.

    Event time is the closed M5 signal-candle timestamp (asof_utc). The event
    reference is that candle's close; forward windows start with the next M5
    candle. All excursion and return values are normalized by event ATR(14).
    """
    horizons = tuple(sorted(set(int(h) for h in horizons)))
    if not horizons or horizons[0] < 1:
        raise ValueError("horizons must contain positive M5-bar counts")

    rows = []
    for item in audit:
        symbol = item["symbol"]
        if symbol not in datasets or "M5" not in datasets[symbol]:
            continue
        tags = item.get("_tag_fields", {})
        for tag, direction in (
            ("CISD_OPEN_PRICE_CISD_LONG_SHADOW", 1),
            ("CISD_OPEN_PRICE_CISD_SHORT_SHADOW", -1),
        ):
            event = tags.get(tag)
            if event is None:
                continue
            frame = datasets[symbol]["M5"]
            asof = _utc_timestamp(item["asof_utc"])
            # M5 indexes are candle-open times; asof is the signal candle close.
            pos = frame.index.searchsorted(asof - pd.Timedelta(minutes=5), side="right") - 1
            if pos < 0 or frame.index[pos] + pd.Timedelta(minutes=5) != asof:
                continue
            try:
                atr = float(item.get("atr", "nan"))
                event_close = float(frame.iloc[pos]["close"])
            except (TypeError, ValueError):
                continue
            if not pd.notna(atr) or atr <= 0:
                continue

            for horizon in horizons:
                end = pos + horizon
                if end >= len(frame):
                    continue
                future = frame.iloc[pos + 1:end + 1]
                if len(future) != horizon:
                    continue
                terminal_return = direction * (float(frame.iloc[end]["close"]) - event_close) / atr
                favorable = (
                    (float(future["high"].max()) - event_close) / atr
                    if direction > 0 else
                    (event_close - float(future["low"].min())) / atr
                )
                adverse = (
                    (event_close - float(future["low"].min())) / atr
                    if direction > 0 else
                    (float(future["high"].max()) - event_close) / atr
                )
                rows.append({
                    "symbol": symbol,
                    "event_time_utc": asof.isoformat(),
                    "direction": event.get("direction", "LONG" if direction > 0 else "SHORT"),
                    "alignment": event.get("alignment", "UNKNOWN"),
                    "context_state": event.get("state", "UNKNOWN"),
                    "context_score": float(event.get("score", "nan")),
                    "directional_score": float(event.get("directional_score", "nan")),
                    "coverage": float(event.get("coverage", "nan")),
                    "event_close": event_close,
                    "event_atr": atr,
                    "horizon_m5_bars": horizon,
                    "horizon_minutes": horizon * 5,
                    "forward_close": float(frame.iloc[end]["close"]),
                    "directional_return_atr": terminal_return,
                    "mfe_atr": favorable,
                    "mae_atr": adverse,
                })

    detail = pd.DataFrame(rows)
    if detail.empty:
        return detail, pd.DataFrame()
    keys = ["symbol", "direction", "alignment", "horizon_m5_bars", "horizon_minutes"]
    summary = (
        detail.groupby(keys, dropna=False)
        .agg(
            events=("directional_return_atr", "size"),
            mean_directional_return_atr=("directional_return_atr", "mean"),
            median_directional_return_atr=("directional_return_atr", "median"),
            positive_return_pct=("directional_return_atr", lambda s: 100.0 * (s > 0).mean()),
            mean_mfe_atr=("mfe_atr", "mean"),
            mean_mae_atr=("mae_atr", "mean"),
        )
        .reset_index()
    )
    summary["overlapping_events_possible"] = True
    return detail, summary



def _validate_oos_horizons(audit, horizons) -> None:
    has_oos_events = any(
        tag in item.get("_tag_fields", {})
        and OOS_START <= _utc_timestamp(item["asof_utc"]) < OOS_END_EXCLUSIVE
        for item in audit
        for tag in (
            "CISD_OPEN_PRICE_CISD_LONG_SHADOW",
            "CISD_OPEN_PRICE_CISD_SHORT_SHADOW",
        )
    )
    if has_oos_events and tuple(horizons) != DEFAULT_HORIZONS:
        raise ValueError(
            f"OOS event study requires the frozen horizons {DEFAULT_HORIZONS}"
        )


def _require_preflight_for_oos_events(audit, preflight_path: Path | None, now_utc=None) -> None:
    has_oos_events = any(
        tag in item.get("_tag_fields", {})
        and OOS_START <= _utc_timestamp(item["asof_utc"]) < OOS_END_EXCLUSIVE
        for item in audit
        for tag in (
            "CISD_OPEN_PRICE_CISD_LONG_SHADOW",
            "CISD_OPEN_PRICE_CISD_SHORT_SHADOW",
        )
    )
    if not has_oos_events:
        return None
    if preflight_path is None:
        raise ValueError("OOS event-study output blocked: provide a successful --preflight report")
    return _require_passed_preflight(preflight_path, now_utc=now_utc)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preflight", type=Path, default=None,
                        help="Required for any events in the frozen OOS evaluation window")
    parser.add_argument("--audit-log", required=True, action="append", type=Path)
    parser.add_argument("--data", required=True, action="append",
                        help="SYMBOL:TF=CSV; at least M5 for each studied symbol")
    parser.add_argument("--broker-gmt-offset", type=int, default=None)
    parser.add_argument("--horizons", default="1,3,6,12,24",
                        help="comma-separated forward M5-bar horizons")
    parser.add_argument("--detail-output", type=Path, default=Path("open_price_event_study.csv"))
    parser.add_argument("--summary-output", type=Path, default=Path("open_price_event_study_summary.csv"))
    parser.add_argument("--provenance-output", type=Path,
                        default=Path("open_price_event_study_provenance.json"))
    args = parser.parse_args()

    dataset_specs = {}
    input_data_paths = {}
    for spec in args.data:
        key, sep, filename = spec.partition("=")
        symbol, colon, timeframe = key.partition(":")
        if not sep or not colon or timeframe not in ("M5", "D1", "W1"):
            parser.error(f"invalid --data {spec!r}; expected SYMBOL:TF=CSV")
        if timeframe in dataset_specs.setdefault(symbol, {}):
            parser.error(f"duplicate dataset for {symbol}:{timeframe}")
        dataset_specs[symbol][timeframe] = Path(filename)
        input_data_paths[f"{symbol}:{timeframe}"] = Path(filename)
    horizons = tuple(sorted(set(int(value) for value in args.horizons.split(",") if value.strip())))
    audit, seen = parse_audit_logs(args.audit_log)
    try:
        _validate_oos_horizons(audit, horizons)
        preflight_report = _require_preflight_for_oos_events(audit, args.preflight)
    except ValueError as exc:
        parser.error(str(exc))

    output_paths = {
        args.detail_output.expanduser().resolve(),
        args.summary_output.expanduser().resolve(),
        args.provenance_output.expanduser().resolve(),
    }
    input_paths = {
        *(path.expanduser().resolve() for path in args.audit_log),
        *(path.expanduser().resolve() for path in input_data_paths.values()),
    }
    if args.preflight is not None:
        input_paths.add(args.preflight.expanduser().resolve())
    if len(output_paths) != 3 or output_paths & input_paths:
        parser.error("event-study outputs must be distinct from each other and all evidence inputs")

    # Do not read OHLC outcome values until the OOS date and evidence gates pass.
    datasets = {
        symbol: {
            timeframe: load_ohlc(path, args.broker_gmt_offset)
            for timeframe, path in frames.items()
        }
        for symbol, frames in dataset_specs.items()
    }
    detail, summary = build_event_study(audit, datasets, horizons)
    args.detail_output.parent.mkdir(parents=True, exist_ok=True)
    args.summary_output.parent.mkdir(parents=True, exist_ok=True)
    detail.to_csv(args.detail_output, index=False)
    summary.to_csv(args.summary_output, index=False)
    provenance = {
        "schema": "cisd-open-price-event-study-provenance-v1",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "audit_snapshots_seen": int(seen),
        "complete_audit_snapshots": int(len(audit)),
        "pre_fvg_events_with_outcomes": (
            int(detail[["symbol", "event_time_utc", "direction"]].drop_duplicates().shape[0])
            if not detail.empty else 0
        ),
        "event_horizon_rows": int(len(detail)),
        "horizons_m5_bars": list(horizons),
        "inputs_sha256": {
            "audit_logs": {
                str(path.expanduser().resolve()): _sha256_file(path.expanduser().resolve())
                for path in args.audit_log
            },
            "ohlc_data": {
                key: _sha256_file(path.expanduser().resolve())
                for key, path in sorted(input_data_paths.items())
            },
        },
        "outputs_sha256": {
            "detail": {
                "path": str(args.detail_output.expanduser().resolve()),
                "sha256": _sha256_file(args.detail_output),
            },
            "summary": {
                "path": str(args.summary_output.expanduser().resolve()),
                "sha256": _sha256_file(args.summary_output),
            },
        },
        "preflight_manifest_sha256": (
            preflight_report.get("evidence_bindings", {}).get("manifest_sha256")
            if preflight_report else None
        ),
        "preflight_report": (
            {
                "path": str(args.preflight.expanduser().resolve()),
                "sha256": _sha256_file(args.preflight),
            }
            if preflight_report is not None and args.preflight is not None else None
        ),
    }
    args.provenance_output.parent.mkdir(parents=True, exist_ok=True)
    args.provenance_output.write_text(
        json.dumps(provenance, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({
        "audit_snapshots_seen": seen,
        "complete_audit_snapshots": len(audit),
        "pre_fvg_events_with_outcomes": int(detail[["symbol", "event_time_utc", "direction"]].drop_duplicates().shape[0]) if not detail.empty else 0,
        "event_horizon_rows": len(detail),
        "horizons_m5_bars": horizons,
        "detail_output": str(args.detail_output),
        "summary_output": str(args.summary_output),
        "provenance_output": str(args.provenance_output),
        "interpretation": "descriptive pre-FVG event study; not executed-trade performance",
    }, indent=2))


if __name__ == "__main__":
    main()

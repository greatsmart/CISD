#!/usr/bin/env python3
"""Compare MQL5 split Open Price audit records with Python on identical MT5 OHLC data.

CSV inputs must contain timestamp (or time/date/datetime), open, high, low, close.
Naive timestamps are UTC unless --broker-gmt-offset is supplied; in that case
they are interpreted as broker-server time and converted to UTC.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import pandas as pd

from open_price_engine import OpenPriceConfig, build_open_price_context

TAGS = {
    "CISD_OPEN_PRICE_CORE": {
        "m5_close": ("reference_price", "price"),
        "d1_open": ("daily", "price"), "d1_time_utc": ("daily", "time"),
        "d1_status": ("daily", "status"),
        "w1_open": ("weekly", "price"), "w1_time_utc": ("weekly", "time"),
        "w1_status": ("weekly", "status"),
    },
    "CISD_OPEN_PRICE_SESSIONS_A": {
        "ny_midnight": ("ny_midnight", "price"),
        "ny_midnight_time_utc": ("ny_midnight", "time"),
        "ny_midnight_status": ("ny_midnight", "status"),
        "asia": ("asia", "price"), "asia_time_utc": ("asia", "time"),
        "asia_status": ("asia", "status"),
    },
    "CISD_OPEN_PRICE_SESSIONS_B": {
        "london": ("london", "price"), "london_time_utc": ("london", "time"),
        "london_status": ("london", "status"),
        "new_york": ("new_york", "price"), "new_york_time_utc": ("new_york", "time"),
        "new_york_status": ("new_york", "status"),
    },
}
FIELD_RE = re.compile(r"([A-Za-z0-9_]+)=([^\s]+)")

def _decode_log(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith((bytes([255, 254]), bytes([254, 255]))) or raw.count(bytes([0])) > len(raw) // 5:
        return raw.decode("utf-16", errors="replace")
    return raw.decode("utf-8-sig", errors="replace")

def parse_audit_logs(paths):
    """Join split audit records across one or more sequential tester log files."""
    snapshots = {}
    line_no = 0
    for path in paths:
        for line in _decode_log(Path(path)).splitlines():
            line_no += 1
            tag = next((t for t in TAGS if t in line), None)
            if tag is None:
                continue
            payload = line.split(tag, 1)[1]
            payload = re.sub(r"((?:asof_utc|[A-Za-z0-9_]+_time_utc)=\d{4}\.\d{2}\.\d{2})\s+(\d{2}:\d{2})", r"\1T\2", payload)
            fields = dict(FIELD_RE.findall(payload))
            if not {"symbol", "asof_utc"} <= fields.keys():
                continue
            key = (fields["symbol"], fields["asof_utc"])
            item = snapshots.setdefault(key, {"symbol": key[0], "asof_utc": key[1], "_lines": {}, "_tag_fields": {}})
            if tag in item["_lines"]:
                prior = {k: v for k, v in item.items() if k not in ("_lines",)}
                if any(prior.get(k) != v for k, v in fields.items()):
                    raise ValueError(f"conflicting duplicate {tag} for {key} (line {line_no})")
                continue
            item["_lines"][tag] = line_no
            item.update(fields)
    complete = []
    for key, item in snapshots.items():
        missing = set(TAGS) - item["_lines"].keys()
        if missing:
            continue
        complete.append(item)
    return complete, len(snapshots)


def parse_audit_log(path: Path):
    """Backward-compatible single-file parser."""
    return parse_audit_logs([path])


def load_ohlc(path: Path, broker_gmt_offset: int):
    frame = pd.read_csv(path)
    lookup = {str(c).lower(): c for c in frame.columns}
    time_col = next((lookup[k] for k in ("timestamp", "time", "date", "datetime") if k in lookup), None)
    if time_col is None:
        raise ValueError(f"{path}: no timestamp/time/date/datetime column")
    required = {"open", "high", "low", "close"}
    if not required <= lookup.keys():
        raise ValueError(f"{path}: missing OHLC columns {sorted(required - lookup.keys())}")
    ts = pd.to_datetime(frame[time_col], errors="raise")
    if ts.dt.tz is None:
        ts = ts.dt.tz_localize("UTC") if broker_gmt_offset is None else ts.dt.tz_localize(
            "UTC"
        ) - pd.Timedelta(hours=broker_gmt_offset)
    else:
        ts = ts.dt.tz_convert("UTC")
    out = frame[[lookup[k] for k in ("open", "high", "low", "close")]].copy()
    out.columns = ["open", "high", "low", "close"]
    out.index = pd.DatetimeIndex(ts)
    return out.sort_index()

def _utc_timestamp(value):
    ts = pd.Timestamp(str(value).replace(".", "-", 2).replace("T", " "))
    return ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")


def _same_minute(left, right):
    if left in (None, "NA", "0", "") or right in (None, "NA", "0", ""):
        return left in (None, "NA", "0", "") and right in (None, "NA", "0", "")
    return _utc_timestamp(left) == _utc_timestamp(right)

def compare(log_paths, datasets: dict, broker_gmt_offset: int, delay: int, tolerance: float):
    audit, snapshot_count = parse_audit_logs(log_paths)
    rows = []
    for item in audit:
        symbol = item["symbol"]
        if symbol not in datasets or not {"M5", "D1", "W1"} <= datasets[symbol].keys():
            continue
        asof = _utc_timestamp(item["asof_utc"])
        ctx = build_open_price_context(
            symbol=symbol, m5=datasets[symbol]["M5"], d1=datasets[symbol]["D1"],
            w1=datasets[symbol]["W1"], asof=asof,
            config=OpenPriceConfig(session_max_delay_minutes=delay),
        )
        expected = {
            "m5_close": ctx.reference_price,
        }
        for name, level in ctx.levels.items():
            expected[f"{name}_open" if name in ("daily", "weekly") else name] = level.price
            expected[f"{name}_time_utc" if name in ("daily", "weekly") else f"{name}_time_utc"] = (
                level.timestamp_utc.isoformat(timespec="minutes").replace("+00:00", "")
                if level.timestamp_utc is not None else "NA"
            )
            expected[f"{name}_status"] = level.status
        # Align MQL5's d1/w1 field names with the shared level names.
        aliases = {"m5_close": "m5_close", "d1_open": "daily_open", "d1_time_utc": "daily_time_utc",
                   "d1_status": "daily_status", "w1_open": "weekly_open",
                   "w1_time_utc": "weekly_time_utc", "w1_status": "weekly_status"}
        for raw_field, py_field in aliases.items():
            mql = item.get(raw_field, "NA")
            py = expected.get(py_field, "NA")
            if raw_field.endswith("_open") or raw_field == "m5_close":
                delta = None
                try:
                    a, b = float(mql), float(py)
                    delta = a - b if pd.notna(b) else None
                    ok = abs(delta) <= tolerance if delta is not None else mql in ("0", "0.00000000")
                except (TypeError, ValueError):
                    ok = False
                rows.append({"symbol": symbol, "asof_utc": item["asof_utc"],
                             "field": raw_field, "mql5": mql, "python": py,
                             "match": ok, "delta": delta})
            elif raw_field.endswith("_time_utc"):
                rows.append({"symbol": symbol, "asof_utc": item["asof_utc"],
                             "field": raw_field, "mql5": mql, "python": py,
                             "match": (mql == "NA" and py == "NA") or
                                      (_same_minute(mql, py))})
            else:
                rows.append({"symbol": symbol, "asof_utc": item["asof_utc"],
                             "field": raw_field, "mql5": mql, "python": py,
                             "match": mql == py})
        for name in ("ny_midnight", "asia", "london", "new_york"):
            for suffix, kind in (("", "price"), ("_time_utc", "time"), ("_status", "status")):
                field = name + suffix
                mql = item.get(field, "NA")
                py = expected.get(field if kind != "price" else name, None)
                if kind == "price":
                    delta = None
                    try:
                        a, b = float(mql), float(py)
                        ok = abs(a-b) <= tolerance if py is not None else mql in ("0", "0.00000000")
                    except (TypeError, ValueError):
                        ok = False
                    delta = delta
                elif kind == "time":
                    ok = _same_minute(mql, py)
                    delta = None
                else:
                    ok, delta = mql == py, None
                rows.append({"symbol": symbol, "asof_utc": item["asof_utc"],
                             "field": field or name, "mql5": mql, "python": py,
                             "match": ok, "delta": delta})
    result = pd.DataFrame(rows)
    return result, len(audit), snapshot_count

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit-log", required=True, action="append", type=Path,
                        help="tester log file; repeat to join split log parts")
    parser.add_argument("--data", action="append", required=True,
                        help="SYMBOL:TF=CSV; repeat for M5, D1 and W1 per symbol")
    parser.add_argument("--broker-gmt-offset", type=int, default=None,
                        help="UTC offset of naive CSV timestamps; omit for UTC")
    parser.add_argument("--session-max-delay-minutes", type=int, default=15)
    parser.add_argument("--price-tolerance", type=float, default=1e-8)
    parser.add_argument("--output", type=Path, default=Path("open_price_parity.csv"))
    args = parser.parse_args()
    datasets = {}
    for spec in args.data:
        key, sep, filename = spec.partition("=")
        symbol, colon, timeframe = key.partition(":")
        if not sep or not colon or timeframe not in ("M5", "D1", "W1"):
            parser.error(f"invalid --data {spec!r}; expected SYMBOL:TF=CSV")
        datasets.setdefault(symbol, {})[timeframe] = load_ohlc(Path(filename), args.broker_gmt_offset)
    result, complete, seen = compare(args.audit_log, datasets, args.broker_gmt_offset or 0,
                                     args.session_max_delay_minutes, args.price_tolerance)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(args.output, index=False)
    mismatches = int((~result["match"]).sum()) if not result.empty else 0
    summary = {"audit_snapshots_complete": complete, "audit_snapshots_seen": seen,
               "comparisons": len(result), "matches": len(result)-mismatches,
               "mismatches": mismatches, "output": str(args.output)}
    print(json.dumps(summary, indent=2))
    if mismatches:
        raise SystemExit(1)

if __name__ == "__main__":
    main()

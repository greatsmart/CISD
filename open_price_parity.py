#!/usr/bin/env python3
"""Compare MQL5 split Open Price audit records with Python on identical MT5 OHLC data.

CSV inputs must contain timestamp (or time/date/datetime), open, high, low, close.
Naive timestamps are UTC unless --broker-gmt-offset is supplied; in that case
they are interpreted as broker-server time and converted to UTC.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

import pandas as pd

from open_price_engine import OpenPriceConfig, build_open_price_context, _event_flags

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
DERIVED_TAGS = {
    "CISD_OPEN_PRICE_DERIVED": {
        "atr": "atr", "score": "score", "coverage": "coverage", "state": "state",
        "weekly_pos": "weekly_pos", "daily_pos": "daily_pos",
        "ny_midnight_pos": "ny_midnight_pos", "asia_pos": "asia_pos",
        "london_pos": "london_pos", "new_york_pos": "new_york_pos",
        "weekly_dist": "weekly_dist", "daily_dist": "daily_dist",
        "ny_midnight_dist": "ny_midnight_dist", "asia_dist": "asia_dist",
        "london_dist": "london_dist", "new_york_dist": "new_york_dist",
    },
    "CISD_OPEN_PRICE_EVENTS": {
        "crossed_mask": "crossed_mask",
        "bullish_reclaim_mask": "bullish_reclaim_mask",
        "bearish_reclaim_mask": "bearish_reclaim_mask",
    },
    "CISD_OPEN_PRICE_SIGNAL_SHADOW": {
        "direction": "direction", "score": "score",
        "directional_score": "directional_score", "coverage": "coverage",
        "state": "state", "alignment": "alignment",
        "crossed_mask": "crossed_mask",
        "bullish_reclaim_mask": "bullish_reclaim_mask",
        "bearish_reclaim_mask": "bearish_reclaim_mask",
    },
    "CISD_OPEN_PRICE_CISD_LONG_SHADOW": {
        "direction": "direction", "score": "score",
        "directional_score": "directional_score", "coverage": "coverage",
        "state": "state", "alignment": "alignment",
        "crossed_mask": "crossed_mask",
        "bullish_reclaim_mask": "bullish_reclaim_mask",
        "bearish_reclaim_mask": "bearish_reclaim_mask",    },
    "CISD_OPEN_PRICE_CISD_SHORT_SHADOW": {
        "direction": "direction", "score": "score",
        "directional_score": "directional_score", "coverage": "coverage",
        "state": "state", "alignment": "alignment",
        "crossed_mask": "crossed_mask",
        "bullish_reclaim_mask": "bullish_reclaim_mask",
        "bearish_reclaim_mask": "bearish_reclaim_mask",    },
}
ALL_TAGS = {**TAGS, **DERIVED_TAGS}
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
            tag = next((t for t in ALL_TAGS if t in line), None)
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
                if item["_tag_fields"][tag] != fields:
                    raise ValueError(f"conflicting duplicate {tag} for {key} (line {line_no})")
                continue
            item["_lines"][tag] = line_no
            item["_tag_fields"][tag] = fields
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
    out = out.sort_index()
    if out.index.has_duplicates:
        duplicates = out.index[out.index.duplicated()].unique()
        raise ValueError(f"{path}: duplicate OHLC timestamps found (first={duplicates[0]})")
    return out

def _utc_timestamp(value):
    ts = pd.Timestamp(str(value).replace(".", "-", 2).replace("T", " "))
    return ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")


def _same_minute(left, right):
    if left in (None, "NA", "0", "") or right in (None, "NA", "0", ""):
        return left in (None, "NA", "0", "") and right in (None, "NA", "0", "")
    return _utc_timestamp(left) == _utc_timestamp(right)

def _price_matches(mql_value, python_value, tolerance):
    """Compare prices while treating MQL5's zero sentinel as unavailable.

    MQL5 audit fields emit 0.00000000 when a reference has no price; Python
    represents the same unavailable reference as None. These are equivalent
    only when Python also has no price. A zero must never match a real price.
    """
    try:
        mql_price = float(mql_value)
    except (TypeError, ValueError):
        return python_value is None and mql_value in (None, "", "NA")
    if python_value is None or pd.isna(python_value):
        return mql_price == 0.0
    try:
        return abs(mql_price - float(python_value)) <= tolerance
    except (TypeError, ValueError):
        return False


def _time_text(value):
    return value.strftime("%Y-%m-%d %H:%M") if value is not None else "NA"


def _latest_index_at_or_before(index, timestamp):
    pos = index.searchsorted(timestamp, side="right") - 1
    return pos if pos >= 0 else None


def _expected_raw_snapshot(symbol, datasets, asof, delay):
    """Fast raw-reference lookup; avoids rebuilding the full context per snapshot."""
    m5, d1, w1 = (datasets[symbol][tf] for tf in ("M5", "D1", "W1"))
    expected = {}

    # Python engine uses only M5 bars whose close time is <= asof.
    m5_pos = m5.index.searchsorted(asof - pd.Timedelta(minutes=5), side="right") - 1
    if m5_pos >= 0:
        m5_close = float(m5.iloc[m5_pos]["close"])
        expected["m5_close"] = m5_close
    else:
        expected["m5_close"] = None

    # Broker D1/W1 candle opens become visible at their open timestamp.
    d1_pos = _latest_index_at_or_before(d1.index, asof)
    daily_price = daily_time = None
    daily_status = "MISSING"
    if d1_pos is not None:
        daily_time = d1.index[d1_pos]
        expiry = daily_time + pd.Timedelta(days=1)
        if asof < expiry:
            daily_price = float(d1.iloc[d1_pos]["open"])
            daily_status = "AVAILABLE"
        else:
            daily_status = "STALE"

    # Explicit UTC-day fallback from completed M5 bars when broker D1 is absent/stale.
    if daily_price is None and m5_pos >= 0:
        day_start = asof.normalize()
        fallback_pos = m5.index.searchsorted(day_start, side="left")
        if fallback_pos <= m5_pos:
            daily_price = float(m5.iloc[fallback_pos]["open"])
            daily_time = m5.index[fallback_pos]
            daily_status = "M5_UTC_DAY_FALLBACK"

    expected["daily_open"] = daily_price
    expected["daily_time_utc"] = _time_text(daily_time)
    expected["daily_status"] = daily_status

    w1_pos = _latest_index_at_or_before(w1.index, asof)
    weekly_price = weekly_time = None
    weekly_status = "MISSING"
    if w1_pos is not None:
        weekly_time = w1.index[w1_pos]
        expiry = weekly_time + pd.Timedelta(days=7)
        if asof < expiry:
            weekly_price = float(w1.iloc[w1_pos]["open"])
            weekly_status = "AVAILABLE"
        elif asof < expiry + pd.Timedelta(days=1):
            weekly_price = float(w1.iloc[w1_pos]["open"])
            weekly_status = "ROLLOVER_GRACE"
        else:
            weekly_status = "STALE"
            weekly_time = None

    expected["weekly_open"] = weekly_price
    expected["weekly_time_utc"] = _time_text(weekly_time)
    expected["weekly_status"] = weekly_status

    definitions = {
        "ny_midnight": ("America/New_York", "00:00"),
        "asia": ("Asia/Tokyo", "00:00"),
        "london": ("Europe/London", "08:00"),
        "new_york": ("America/New_York", "08:00"),
    }
    for name, (timezone, start) in definitions.items():
        local = asof.tz_convert(timezone)
        hour, minute = (int(part) for part in start.split(":"))
        boundary_local = pd.Timestamp.combine(
            local.date(), pd.Timestamp(year=2000, month=1, day=1, hour=hour, minute=minute).time()
        ).tz_localize(timezone)
        boundary = boundary_local.tz_convert("UTC")
        price = level_time = None
        if asof < boundary:
            status = "NOT_YET_OPEN"
        else:
            pos = m5.index.searchsorted(boundary, side="left")
            cutoff = min(boundary + pd.Timedelta(minutes=delay), asof)
            if pos < len(m5) and m5.index[pos] <= cutoff:
                price = float(m5.iloc[pos]["open"])
                level_time = m5.index[pos]
                status = "AVAILABLE"
            elif asof <= boundary + pd.Timedelta(minutes=delay):
                status = "WAITING_FOR_FIRST_BAR"
            else:
                status = "MISSING_OR_LATE"
        expected[name] = price
        expected[f"{name}_time_utc"] = _time_text(level_time)
        expected[f"{name}_status"] = status
    return expected


def _prepare_derived_history(m5, config):
    """Precompute the Python engine's causal ATR series once per symbol."""
    previous = m5["close"].shift(1)
    true_range = pd.concat([
        m5["high"] - m5["low"],
        (m5["high"] - previous).abs(),
        (m5["low"] - previous).abs(),
    ], axis=1).max(axis=1)
    # Match the MT5 iATR buffer: simple moving average of true range.
    atr = true_range.rolling(window=config.atr_period,
                              min_periods=config.atr_period).mean()
    return {"atr": atr, "config": config}


def _expected_derived_snapshot(symbol, datasets, asof, raw, prepared):
    """Fast equivalent of build_open_price_context for derived parity fields."""
    m5 = datasets[symbol]["M5"]
    config = prepared["config"]
    m5_pos = m5.index.searchsorted(asof - pd.Timedelta(minutes=5), side="right") - 1
    current = float(m5.iloc[m5_pos]["close"]) if m5_pos >= 0 else None
    atr_value = prepared["atr"].iloc[m5_pos] if m5_pos >= 0 else None
    atr = float(atr_value) if atr_value is not None and pd.notna(atr_value) and atr_value > 0 else None
    recent = m5.iloc[max(0, m5_pos - config.reclaim_lookback_bars):m5_pos + 1] if m5_pos >= 0 else m5.iloc[:0]
    names = ("weekly", "daily", "ny_midnight", "asia", "london", "new_york")
    raw_keys = {"weekly": "weekly_open", "daily": "daily_open",
                "ny_midnight": "ny_midnight", "asia": "asia",
                "london": "london", "new_york": "new_york"}
    positions, distances = {}, {}
    weights = config.weights
    weighted = available_weight = 0.0
    all_neutral = True
    crossed_mask = bullish_mask = bearish_mask = 0
    for bit, name in enumerate(names):
        price = raw[raw_keys[name]]
        distance = position = None
        if price is not None and current is not None:
            delta = current - float(price)
            distance = delta / atr if atr is not None else None
            position = (0 if distance is not None and abs(distance) <= config.neutral_atr
                        else (1 if delta > 0 else (-1 if delta < 0 else 0)))
            weighted += float(weights[name]) * position
            available_weight += float(weights[name])
            all_neutral = all_neutral and position == 0
            cross, bullish, bearish = _event_flags(recent, float(price), config.reclaim_lookback_bars)
            if cross: crossed_mask |= 1 << bit
            if bullish: bullish_mask |= 1 << bit
            if bearish: bearish_mask |= 1 << bit
        positions[name], distances[name] = position, distance
    score = weighted / available_weight if available_weight > 0 else None
    coverage = available_weight / sum(float(v) for v in weights.values())
    if current is None or available_weight <= 0:
        state = "INSUFFICIENT_DATA"
    elif crossed_mask or bullish_mask or bearish_mask:
        state = "TRANSITIONING"
    elif score >= config.min_directional_score:
        state = "BULLISH_ALIGNED"
    elif score <= -config.min_directional_score:
        state = "BEARISH_ALIGNED"
    elif all_neutral:
        state = "NEUTRAL"
    else:
        state = "MIXED"
    expected = {"atr": atr, "score": score, "coverage": coverage, "state": state,
                "crossed_mask": crossed_mask, "bullish_reclaim_mask": bullish_mask,
                "bearish_reclaim_mask": bearish_mask}
    for name in names:
        expected[name + "_pos"] = positions[name]
        expected[name + "_dist"] = distances[name]
    return expected

def _shadow_alignment_summary(audit):
    """Count shadow alignment labels by stage, symbol and direction.

    Percentages are descriptive cohort shares only; they are not outcome or
    profitability statistics.
    """
    grouped = {}
    for item in audit:
        for stage, tag in (
            ("pre_fvg_cisd", "CISD_OPEN_PRICE_CISD_LONG_SHADOW"),
            ("pre_fvg_cisd", "CISD_OPEN_PRICE_CISD_SHORT_SHADOW"),
            ("final_signal", "CISD_OPEN_PRICE_SIGNAL_SHADOW"),
        ):
            record = item.get("_tag_fields", {}).get(tag)
            if record is None:
                continue
            key = (stage, item["symbol"], record.get("direction", "INVALID"),
                   record.get("alignment", "INVALID"))
            grouped[key] = grouped.get(key, 0) + 1

    totals = {}
    for (stage, symbol, direction, _alignment), count in grouped.items():
        key = (stage, symbol, direction)
        totals[key] = totals.get(key, 0) + count

    return [
        {
            "stage": stage,
            "symbol": symbol,
            "direction": direction,
            "alignment": alignment,
            "count": count,
            "direction_total": totals[(stage, symbol, direction)],
            "percent": round(100.0 * count / totals[(stage, symbol, direction)], 2),
        }
        for (stage, symbol, direction, alignment), count in sorted(grouped.items())
    ]


def compare(log_paths, datasets: dict, broker_gmt_offset: int, delay: int,
            tolerance: float, output_path: Path, derived_tolerance: float = 1e-6):
    audit, snapshot_count = parse_audit_logs(log_paths)
    audit_snapshot_counts = {}
    derived_snapshot_counts = {}
    for item in audit:
        symbol = item["symbol"]
        audit_snapshot_counts[symbol] = audit_snapshot_counts.get(symbol, 0) + 1
        counts = derived_snapshot_counts.setdefault(symbol, {
            "derived_snapshots": 0, "event_snapshots": 0,
        })
        counts["derived_snapshots"] += int("CISD_OPEN_PRICE_DERIVED" in item["_lines"])
        counts["event_snapshots"] += int("CISD_OPEN_PRICE_EVENTS" in item["_lines"])
    derived_snapshots_complete = sum(
        1 for item in audit
        if "CISD_OPEN_PRICE_DERIVED" in item["_lines"]
        and "CISD_OPEN_PRICE_EVENTS" in item["_lines"]
    )
    rows = []
    comparisons = matches = mismatches = 0
    raw_comparisons = raw_matches = raw_mismatches = 0
    derived_comparisons = derived_matches = derived_mismatches = 0
    comparisons_by_symbol = {}
    raw_fields = {
        "m5_close", "d1_open", "d1_time_utc", "d1_status",
        "w1_open", "w1_time_utc", "w1_status",
        "ny_midnight", "ny_midnight_time_utc", "ny_midnight_status",
        "asia", "asia_time_utc", "asia_status",
        "london", "london_time_utc", "london_status",
        "new_york", "new_york_time_utc", "new_york_status",
    }
    header_written = False
    derived_config = OpenPriceConfig(session_max_delay_minutes=delay)
    derived_history = {symbol: _prepare_derived_history(frames["M5"], derived_config)
                       for symbol, frames in datasets.items() if "M5" in frames}

    def flush_rows():
        nonlocal rows, comparisons, matches, mismatches, header_written
        nonlocal raw_comparisons, raw_matches, raw_mismatches
        nonlocal derived_comparisons, derived_matches, derived_mismatches
        if not rows:
            return
        batch = pd.DataFrame(rows)
        batch.to_csv(output_path, mode="a", header=not header_written, index=False)
        header_written = True
        comparisons += len(batch)
        batch_matches = int(batch["match"].sum())
        matches += batch_matches
        mismatches += len(batch) - batch_matches
        raw_mask = batch["field"].isin(raw_fields)
        raw_count = int(raw_mask.sum())
        raw_match_count = int(batch.loc[raw_mask, "match"].sum())
        raw_comparisons += raw_count
        raw_matches += raw_match_count
        raw_mismatches += raw_count - raw_match_count
        derived_count = len(batch) - raw_count
        derived_match_count = batch_matches - raw_match_count
        derived_comparisons += derived_count
        derived_matches += derived_match_count
        derived_mismatches += derived_count - derived_match_count
        for symbol, group in batch.groupby("symbol", sort=True):
            symbol_raw = group["field"].isin(raw_fields)
            raw_total = int(symbol_raw.sum())
            raw_ok = int(group.loc[symbol_raw, "match"].sum())
            derived_total = len(group) - raw_total
            derived_ok = int(group["match"].sum()) - raw_ok
            counts = comparisons_by_symbol.setdefault(symbol, {
                "raw_comparisons": 0, "raw_mismatches": 0,
                "derived_comparisons": 0, "derived_mismatches": 0,
            })
            counts["raw_comparisons"] += raw_total
            counts["raw_mismatches"] += raw_total - raw_ok
            counts["derived_comparisons"] += derived_total
            counts["derived_mismatches"] += derived_total - derived_ok
        rows = []
    for item in audit:
        symbol = item["symbol"]
        if symbol not in datasets or not {"M5", "D1", "W1"} <= datasets[symbol].keys():
            continue
        asof = _utc_timestamp(item["asof_utc"])
        expected = _expected_raw_snapshot(symbol, datasets, asof, delay)
        aliases = {
            "m5_close": "m5_close", "d1_open": "daily_open",
            "d1_time_utc": "daily_time_utc", "d1_status": "daily_status",
            "w1_open": "weekly_open", "w1_time_utc": "weekly_time_utc",
            "w1_status": "weekly_status",
        }
        for raw_field, py_field in aliases.items():
            mql, py = item.get(raw_field, "NA"), expected.get(py_field, "NA")
            if raw_field.endswith("_open") or raw_field == "m5_close":
                delta = None
                try:
                    if py is not None and pd.notna(py):
                        delta = float(mql) - float(py)
                except (TypeError, ValueError):
                    delta = None
                ok = _price_matches(mql, py, tolerance)
                rows.append({"symbol": symbol, "asof_utc": item["asof_utc"],
                             "field": raw_field, "mql5": mql, "python": py,
                             "match": ok, "delta": delta})
            elif raw_field.endswith("_time_utc"):
                rows.append({"symbol": symbol, "asof_utc": item["asof_utc"],
                             "field": raw_field, "mql5": mql, "python": py,
                             "match": _same_minute(mql, py), "delta": None})
            else:
                rows.append({"symbol": symbol, "asof_utc": item["asof_utc"],
                             "field": raw_field, "mql5": mql, "python": py,
                             "match": mql == py, "delta": None})

        for name in ("ny_midnight", "asia", "london", "new_york"):
            for suffix, kind in (("", "price"), ("_time_utc", "time"), ("_status", "status")):
                field = name + suffix
                mql, py = item.get(field, "NA"), expected.get(field if kind != "price" else name)
                if kind == "price":
                    delta = None
                    try:
                        if py is not None and pd.notna(py):
                            delta = float(mql) - float(py)
                    except (TypeError, ValueError):
                        delta = None
                    ok = _price_matches(mql, py, tolerance)
                elif kind == "time":
                    ok, delta = _same_minute(mql, py), None
                else:
                    ok, delta = mql == py, None
                rows.append({"symbol": symbol, "asof_utc": item["asof_utc"],
                             "field": field, "mql5": mql, "python": py,
                             "match": ok, "delta": delta})
        if "CISD_OPEN_PRICE_DERIVED" in item["_lines"] and symbol in derived_history:
            derived = _expected_derived_snapshot(symbol, datasets, asof, expected, derived_history[symbol])
            numeric_fields = {"atr", "score", "coverage",
                "weekly_dist", "daily_dist", "ny_midnight_dist", "asia_dist",
                "london_dist", "new_york_dist"}
            integer_fields = {"weekly_pos", "daily_pos", "ny_midnight_pos", "asia_pos",
                "london_pos", "new_york_pos", "crossed_mask",
                "bullish_reclaim_mask", "bearish_reclaim_mask"}
            for field in DERIVED_TAGS["CISD_OPEN_PRICE_DERIVED"]:
                mql, py = item.get(field, "NA"), derived.get(field)
                if field in numeric_fields:
                    ok = _price_matches(mql, py, derived_tolerance)
                    try:
                        delta = float(mql) - float(py) if py is not None else None
                    except (TypeError, ValueError):
                        delta = None
                elif field in integer_fields:
                    try:
                        ok = int(mql) == int(py) if py is not None else int(mql) == 0
                    except (TypeError, ValueError):
                        ok = False
                    delta = None
                else:
                    ok, delta = mql == py, None
                rows.append({"symbol": symbol, "asof_utc": item["asof_utc"],
                             "field": field, "mql5": mql, "python": py,
                             "match": ok, "delta": delta})
            for field in DERIVED_TAGS["CISD_OPEN_PRICE_EVENTS"]:
                mql, py = item.get(field, "NA"), derived[field]
                try:
                    ok = int(mql) == int(py)
                except (TypeError, ValueError):
                    ok = False
                rows.append({"symbol": symbol, "asof_utc": item["asof_utc"],
                             "field": field, "mql5": mql, "python": py,
                             "match": ok, "delta": None})
        if symbol in derived_history:
            for shadow_tag in ("CISD_OPEN_PRICE_CISD_LONG_SHADOW", "CISD_OPEN_PRICE_CISD_SHORT_SHADOW", "CISD_OPEN_PRICE_SIGNAL_SHADOW"):
                shadow_record = item["_tag_fields"].get(shadow_tag)
                if shadow_record is None:
                    continue
                derived = _expected_derived_snapshot(
                    symbol, datasets, asof, expected, derived_history[symbol]
                )
                direction_text = shadow_record.get("direction", "NA")
                direction = 1 if direction_text == "LONG" else (-1 if direction_text == "SHORT" else 0)
                directional_score = direction * derived["score"] if direction and derived["score"] is not None else None
                if derived["state"] == "TRANSITIONING":
                    alignment = "TRANSITIONING"
                elif derived["state"] == "INSUFFICIENT_DATA":
                    alignment = "INSUFFICIENT"
                elif directional_score is None:
                    alignment = "INSUFFICIENT"
                elif directional_score >= derived_config.min_directional_score:
                    alignment = "ALIGNED"
                elif directional_score <= -derived_config.min_directional_score:
                    alignment = "OPPOSED"
                else:
                    alignment = "NON_DIRECTIONAL"
                expected_shadow = {
                    "score": derived["score"], "directional_score": directional_score,
                    "coverage": derived["coverage"], "state": derived["state"],
                    "alignment": alignment,
                    "crossed_mask": derived["crossed_mask"],
                    "bullish_reclaim_mask": derived["bullish_reclaim_mask"],
                    "bearish_reclaim_mask": derived["bearish_reclaim_mask"],
                }
                for field, py in expected_shadow.items():
                    mql = shadow_record.get(field, "NA")
                    if field in {"score", "directional_score", "coverage"}:
                        ok = _price_matches(mql, py, derived_tolerance)
                        try:
                            delta = float(mql) - float(py) if py is not None else None
                        except (TypeError, ValueError):
                            delta = None
                    elif field.endswith("_mask"):
                        try:
                            ok = int(mql) == int(py)
                        except (TypeError, ValueError):
                            ok = False
                        delta = None
                    else:
                        ok, delta = mql == py, None
                    rows.append({"symbol": symbol, "asof_utc": item["asof_utc"],
                                 "field": shadow_tag.lower().replace("cisd_open_price_", "") + "_" + field,
                                 "mql5": mql, "python": py, "match": ok, "delta": delta})
                mql_direction_ok = direction_text in {"LONG", "SHORT"}
                rows.append({"symbol": symbol, "asof_utc": item["asof_utc"],
                             "field": shadow_tag.lower().replace("cisd_open_price_", "") + "_direction",
                             "mql5": direction_text,
                             "python": direction_text if mql_direction_ok else "INVALID",
                             "match": mql_direction_ok, "delta": None})
        if len(rows) >= 50000:
            flush_rows()
    flush_rows()
    candidate_shadow_snapshots = sum(
        "CISD_OPEN_PRICE_SIGNAL_SHADOW" in item["_lines"] for item in audit
    )
    cisd_shadow_snapshots = sum(
         any(tag in item["_lines"] for tag in ("CISD_OPEN_PRICE_CISD_LONG_SHADOW", "CISD_OPEN_PRICE_CISD_SHORT_SHADOW")) for item in audit
    )
    return {
        "comparisons": comparisons,
        "matches": matches,
        "mismatches": mismatches,
        "raw_comparisons": raw_comparisons,
        "raw_matches": raw_matches,
        "raw_mismatches": raw_mismatches,
        "derived_comparisons": derived_comparisons,
        "derived_matches": derived_matches,
        "derived_mismatches": derived_mismatches,
        "comparisons_by_symbol": comparisons_by_symbol,
        "audit_snapshot_counts_by_symbol": audit_snapshot_counts,
        "derived_snapshot_counts_by_symbol": derived_snapshot_counts,
        "derived_snapshots_complete": derived_snapshots_complete,
        "event_snapshots_complete": sum(
            counts["event_snapshots"] for counts in derived_snapshot_counts.values()
        ),
        "candidate_shadow_snapshots": candidate_shadow_snapshots,
        "cisd_shadow_snapshots": cisd_shadow_snapshots,
        "shadow_alignment_summary": _shadow_alignment_summary(audit),
    }, len(audit), snapshot_count

def _build_mismatch_report(parity_path: Path, mismatch_path: Path) -> dict:
    """Write only failed comparisons and summarize their field/symbol distribution."""
    field_counts: dict[str, int] = {}
    symbol_counts: dict[str, int] = {}
    mismatch_count = 0
    wrote_header = False
    mismatch_path.parent.mkdir(parents=True, exist_ok=True)
    if mismatch_path.exists():
        mismatch_path.unlink()
    for chunk in pd.read_csv(parity_path, chunksize=100_000):
        failed = chunk.loc[~chunk["match"].astype(str).str.casefold().isin(
            {"true", "1"}
        )].copy()
        if failed.empty:
            continue
        mismatch_count += len(failed)
        for key, count in failed["field"].value_counts().items():
            field_counts[str(key)] = field_counts.get(str(key), 0) + int(count)
        for key, count in failed["symbol"].value_counts().items():
            symbol_counts[str(key)] = symbol_counts.get(str(key), 0) + int(count)
        failed.to_csv(
            mismatch_path, mode="a", header=not wrote_header, index=False
        )
        wrote_header = True
    if not wrote_header:
        pd.DataFrame(columns=[
            "symbol", "asof_utc", "field", "mql5", "python", "match", "delta"
        ]).to_csv(mismatch_path, index=False)
    return {
        "mismatch_rows": mismatch_count,
        "mismatches_by_field": dict(sorted(field_counts.items())),
        "mismatches_by_symbol": dict(sorted(symbol_counts.items())),
    }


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
    parser.add_argument("--derived-tolerance", type=float, default=1e-6,
                        help="absolute tolerance for ATR and ATR-normalized distances")
    parser.add_argument("--output", type=Path, default=Path("open_price_parity.csv"))
    parser.add_argument("--summary-json-output", type=Path,
                        default=Path("open_price_parity_summary.json"))
    parser.add_argument("--mismatch-output", type=Path,
                        default=Path("open_price_mismatches.csv"),
                        help="CSV containing only failed parity rows")
    args = parser.parse_args()
    output_paths = {
        args.output.expanduser().resolve(),
        args.summary_json_output.expanduser().resolve(),
        args.mismatch_output.expanduser().resolve(),
    }
    if len(output_paths) != 3:
        parser.error("parity, summary JSON and mismatch CSV outputs must be distinct")
    input_paths = {
        path.expanduser().resolve() for path in args.audit_log
    } | {
        Path(spec.split("=", 1)[1]).expanduser().resolve()
        for spec in args.data
        if "=" in spec
    }
    if output_paths & input_paths:
        parser.error("parity outputs must not overwrite audit logs or OHLC inputs")
    datasets = {}
    for spec in args.data:
        key, sep, filename = spec.partition("=")
        symbol, colon, timeframe = key.partition(":")
        if not sep or not colon or timeframe not in ("M5", "D1", "W1"):
            parser.error(f"invalid --data {spec!r}; expected SYMBOL:TF=CSV")
        datasets.setdefault(symbol, {})[timeframe] = load_ohlc(Path(filename), args.broker_gmt_offset)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.output.exists():
        args.output.unlink()
    totals, complete, seen = compare(
        args.audit_log, datasets, args.broker_gmt_offset or 0,
        args.session_max_delay_minutes, args.price_tolerance, args.output,
        args.derived_tolerance
    )
    def sha256_file(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    mismatch_report = _build_mismatch_report(
        args.output, args.mismatch_output
    )
    summary = {"audit_snapshots_complete": complete, "audit_snapshots_seen": seen,
               **totals, **mismatch_report,
               "output": str(args.output),
               "mismatch_output": str(args.mismatch_output)}
    summary["output_sha256"] = {
        "parity_csv": sha256_file(args.output),
        "mismatch_csv": sha256_file(args.mismatch_output),
    }
    summary["input_sha256"] = {
        "audit_logs": {
            str(path.expanduser().resolve()): sha256_file(path.expanduser().resolve())
            for path in args.audit_log
        },
        "ohlc_data": {
            f"{spec.split('=', 1)[0].upper()}": sha256_file(
                Path(spec.split("=", 1)[1]).expanduser().resolve()
            )
            for spec in args.data
        },
    }
    args.summary_json_output.parent.mkdir(parents=True, exist_ok=True)
    args.summary_json_output.write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, indent=2))
    if totals["mismatches"]:
        raise SystemExit(1)

if __name__ == "__main__":
    main()

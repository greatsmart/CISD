from pathlib import Path

import pandas as pd
import open_price_parity as parity

from open_price_engine import OpenPriceConfig, build_open_price_context
from open_price_parity import (_same_minute, _price_matches, parse_audit_log, parse_audit_logs,
                              _expected_raw_snapshot, _expected_derived_snapshot,
                              _prepare_derived_history, _shadow_alignment_summary, load_ohlc)


def test_split_audit_records_join_by_symbol_and_asof(tmp_path):
    log = tmp_path / "audit.log"
    log.write_text(
        "CISD_OPEN_PRICE_CORE symbol=EURUSD asof_utc=2026.10.25 08:00 "
        "m5_close=1.10000000 d1_open=1.09000000 d1_time_utc=2026.10.25 00:00 "
        "d1_status=AVAILABLE w1_open=1.08000000 w1_time_utc=2026.10.19 00:00 "
        "w1_status=AVAILABLE\n"
        "CISD_OPEN_PRICE_SESSIONS_A symbol=EURUSD asof_utc=2026.10.25 08:00 "
        "ny_midnight=1.09500000 ny_midnight_time_utc=2026.10.25 04:00 "
        "ny_midnight_status=AVAILABLE asia=1.09600000 "
        "asia_time_utc=2026.10.24 15:00 asia_status=AVAILABLE\n"
        "CISD_OPEN_PRICE_SESSIONS_B symbol=EURUSD asof_utc=2026.10.25 08:00 "
        "london=1.10000000 london_time_utc=2026.10.25 08:00 "
        "london_status=AVAILABLE new_york=0.00000000 new_york_time_utc=NA "
        "new_york_status=NOT_YET_OPEN\n",
        encoding="utf-8",
    )
    records, seen = parse_audit_log(log)
    assert seen == 1
    assert len(records) == 1
    assert records[0]["d1_open"] == "1.09000000"
    assert records[0]["new_york_status"] == "NOT_YET_OPEN"


def test_split_audit_records_omit_incomplete_snapshots(tmp_path):
    log = tmp_path / "audit.log"
    log.write_text(
        "CISD_OPEN_PRICE_CORE symbol=EURUSD asof_utc=2026.10.25 08:00 "
        "m5_close=1 d1_open=1 d1_time_utc=NA d1_status=MISSING "
        "w1_open=1 w1_time_utc=NA w1_status=MISSING\n",
        encoding="utf-8",
    )
    records, seen = parse_audit_log(log)
    assert seen == 1
    assert records == []


def test_mql_and_python_timestamp_formats_compare_by_minute():
    assert _same_minute("2026.10.25 08:00", "2026-10-25T08:00+00:00")
    assert not _same_minute("2026.10.25 08:00", "2026-10-25T08:05+00:00")
    assert _same_minute("NA", None)



def test_split_audit_records_join_across_multiple_log_parts(tmp_path):
    core = ("CISD_OPEN_PRICE_CORE symbol=EURUSD asof_utc=2026.10.25 08:00 "
            "m5_close=1.1 d1_open=1.09 d1_time_utc=2026.10.25 00:00 "
            "d1_status=AVAILABLE w1_open=1.08 w1_time_utc=2026.10.19 00:00 "
            "w1_status=AVAILABLE\n")
    sessions_a = ("CISD_OPEN_PRICE_SESSIONS_A symbol=EURUSD asof_utc=2026.10.25 08:00 "
                  "ny_midnight=1.095 ny_midnight_time_utc=2026.10.25 04:00 "
                  "ny_midnight_status=AVAILABLE asia=1.096 "
                  "asia_time_utc=2026.10.24 15:00 asia_status=AVAILABLE\n")
    sessions_b = ("CISD_OPEN_PRICE_SESSIONS_B symbol=EURUSD asof_utc=2026.10.25 08:00 "
                  "london=1.1 london_time_utc=2026.10.25 08:00 "
                  "london_status=AVAILABLE new_york=0 new_york_time_utc=NA "
                  "new_york_status=NOT_YET_OPEN\n")
    paths = [tmp_path / f"part{i}.log" for i in range(3)]
    for path, content in zip(paths, (core, sessions_a, sessions_b)):
        path.write_text(content, encoding="utf-8")
    records, seen = parse_audit_logs(paths)
    assert seen == 1
    assert len(records) == 1
    assert records[0]["d1_open"] == "1.09"
    assert records[0]["london"] == "1.1"



def test_fast_raw_lookup_matches_engine_reference_fields():
    index = pd.date_range("2026-10-24 00:00", periods=600, freq="5min", tz="UTC")
    m5 = pd.DataFrame({
        "open": [1.1 + i * 0.00001 for i in range(len(index))],
        "high": [1.101 + i * 0.00001 for i in range(len(index))],
        "low": [1.099 + i * 0.00001 for i in range(len(index))],
        "close": [1.1005 + i * 0.00001 for i in range(len(index))],
    }, index=index)
    d1_index = pd.date_range("2026-10-20", periods=7, freq="D", tz="UTC")
    d1 = pd.DataFrame({"open": [1.08 + i * .001 for i in range(7)],
                       "high": [1.09] * 7, "low": [1.07] * 7,
                       "close": [1.085] * 7}, index=d1_index)
    w1_index = pd.date_range("2026-10-04", periods=4, freq="7D", tz="UTC")
    w1 = pd.DataFrame({"open": [1.05 + i * .01 for i in range(4)],
                       "high": [1.10] * 4, "low": [1.04] * 4,
                       "close": [1.08] * 4}, index=w1_index)
    datasets = {"EURUSD": {"M5": m5, "D1": d1, "W1": w1}}
    asof = pd.Timestamp("2026-10-25 09:00", tz="UTC")
    fast = _expected_raw_snapshot("EURUSD", datasets, asof, 15)
    ctx = build_open_price_context(
        symbol="EURUSD", m5=m5, d1=d1, w1=w1, asof=asof,
        config=OpenPriceConfig(session_max_delay_minutes=15),
    )
    assert fast["m5_close"] == ctx.reference_price
    for name, level in ctx.levels.items():
        if name in ("daily", "weekly"):
            assert fast[f"{name}_open"] == level.price
            assert fast[f"{name}_status"] == level.status
            assert _same_minute(fast[f"{name}_time_utc"], level.timestamp_utc)
        else:
            assert fast[name] == level.price
            assert fast[f"{name}_status"] == level.status
            assert _same_minute(fast[f"{name}_time_utc"], level.timestamp_utc)


def test_zero_mql_price_matches_unavailable_python_reference():
    assert _price_matches("0.00000000", None, 1e-8)
    assert _price_matches("0", float("nan"), 1e-8)


def test_zero_mql_price_does_not_match_available_python_reference():
    assert not _price_matches("0.00000000", 1.23456, 1e-8)


def test_available_mql_price_does_not_match_missing_python_reference():
    assert not _price_matches("1.23456", None, 1e-8)


def test_available_prices_use_configured_tolerance():
    assert _price_matches("1.23456001", 1.23456, 1e-7)
    assert not _price_matches("1.23456001", 1.23456, 1e-9)

def test_derived_fast_snapshot_matches_python_context_calculations():
    index = pd.date_range("2026-10-24 00:00", periods=600, freq="5min", tz="UTC")
    m5 = pd.DataFrame({
        "open": [1.1 + i * 0.00001 for i in range(len(index))],
        "high": [1.101 + i * 0.00001 for i in range(len(index))],
        "low": [1.099 + i * 0.00001 for i in range(len(index))],
        "close": [1.1005 + i * 0.00001 for i in range(len(index))],
    }, index=index)
    d1_index = pd.date_range("2026-10-20", periods=7, freq="D", tz="UTC")
    d1 = pd.DataFrame({"open": [1.08 + i * .001 for i in range(7)],
                       "high": [1.09] * 7, "low": [1.07] * 7,
                       "close": [1.085] * 7}, index=d1_index)
    w1_index = pd.date_range("2026-10-04", periods=4, freq="7D", tz="UTC")
    w1 = pd.DataFrame({"open": [1.05 + i * .01 for i in range(4)],
                       "high": [1.10] * 4, "low": [1.04] * 4,
                       "close": [1.08] * 4}, index=w1_index)
    datasets = {"EURUSD": {"M5": m5, "D1": d1, "W1": w1}}
    asof = pd.Timestamp("2026-10-25 09:00", tz="UTC")
    config = OpenPriceConfig(session_max_delay_minutes=15)
    raw = _expected_raw_snapshot("EURUSD", datasets, asof, 15)
    fast = _expected_derived_snapshot(
        "EURUSD", datasets, asof, raw, _prepare_derived_history(m5, config)
    )
    ctx = build_open_price_context(
        symbol="EURUSD", m5=m5, d1=d1, w1=w1, asof=asof, config=config
    )
    assert fast["atr"] == ctx.atr
    assert fast["score"] == ctx.bullish_score
    assert fast["coverage"] == ctx.coverage
    assert fast["state"] == ctx.state.value
    assert fast["crossed_mask"] == sum(1 << i for i, name in enumerate(
        ("weekly", "daily", "ny_midnight", "asia", "london", "new_york")
    ) if name in ctx.crossed_levels)
    for i, name in enumerate(("weekly", "daily", "ny_midnight", "asia", "london", "new_york")):
        assert fast[name + "_pos"] == ctx.levels[name].position
        assert fast[name + "_dist"] == ctx.levels[name].distance_atr


def test_parser_joins_optional_derived_records_with_raw_snapshot(tmp_path):
    log = tmp_path / "derived.log"
    log.write_text(
        "CISD_OPEN_PRICE_CORE symbol=EURUSD asof_utc=2026.10.25 08:00 "
        "m5_close=1.1 d1_open=1.09 d1_time_utc=2026.10.25 00:00 "
        "d1_status=AVAILABLE w1_open=1.08 w1_time_utc=2026.10.19 00:00 "
        "w1_status=AVAILABLE\n"
        "CISD_OPEN_PRICE_SESSIONS_A symbol=EURUSD asof_utc=2026.10.25 08:00 "
        "ny_midnight=1.095 ny_midnight_time_utc=2026.10.25 04:00 "
        "ny_midnight_status=AVAILABLE asia=1.096 asia_time_utc=2026.10.24 15:00 "
        "asia_status=AVAILABLE\n"
        "CISD_OPEN_PRICE_SESSIONS_B symbol=EURUSD asof_utc=2026.10.25 08:00 "
        "london=1.1 london_time_utc=2026.10.25 08:00 london_status=AVAILABLE "
        "new_york=0 new_york_time_utc=NA new_york_status=NOT_YET_OPEN\n"
        "CISD_OPEN_PRICE_DERIVED symbol=EURUSD asof_utc=2026.10.25 08:00 "
        "atr=0.001 score=0.5 coverage=1 state=BULLISH_ALIGNED weekly_pos=1 "
        "daily_pos=1 ny_midnight_pos=1 asia_pos=1 london_pos=1 new_york_pos=0 "
        "weekly_dist=1 daily_dist=1 ny_midnight_dist=1 asia_dist=1 "
        "london_dist=1 new_york_dist=0\n"
        "CISD_OPEN_PRICE_EVENTS symbol=EURUSD asof_utc=2026.10.25 08:00 "
        "crossed_mask=0 bullish_reclaim_mask=0 bearish_reclaim_mask=0\n"
        "CISD_OPEN_PRICE_SIGNAL_SHADOW symbol=EURUSD asof_utc=2026.10.25 08:00 "
        "direction=LONG score=0.5 directional_score=0.5 coverage=1 "
        "state=BULLISH_ALIGNED alignment=ALIGNED crossed_mask=0 "
        "bullish_reclaim_mask=0 bearish_reclaim_mask=0\n"
        "CISD_OPEN_PRICE_CISD_SHORT_SHADOW symbol=EURUSD asof_utc=2026.10.25 08:00 "
        "direction=SHORT score=0.5 directional_score=-0.5 coverage=1 "
        "state=BULLISH_ALIGNED alignment=OPPOSED crossed_mask=0 "
        "bullish_reclaim_mask=0 bearish_reclaim_mask=0\n",
        encoding="utf-8",
    )
    records, seen = parse_audit_log(log)
    assert seen == 1 and len(records) == 1
    assert records[0]["atr"] == "0.001"
    assert records[0]["crossed_mask"] == "0"
    assert records[0]["direction"] == "SHORT"
    assert records[0]["alignment"] == "OPPOSED"
    assert records[0]["_tag_fields"]["CISD_OPEN_PRICE_SIGNAL_SHADOW"]["direction"] == "LONG"
    assert records[0]["_tag_fields"]["CISD_OPEN_PRICE_CISD_SHORT_SHADOW"]["direction"] == "SHORT"



def test_shadow_alignment_summary_keeps_stages_and_directions_separate():
    audit = [{
        "symbol": "EURUSD",
        "_tag_fields": {
            "CISD_OPEN_PRICE_CISD_LONG_SHADOW": {
                "direction": "LONG", "alignment": "ALIGNED"
            },
            "CISD_OPEN_PRICE_CISD_SHORT_SHADOW": {
                "direction": "SHORT", "alignment": "OPPOSED"
            },
            "CISD_OPEN_PRICE_SIGNAL_SHADOW": {
                "direction": "LONG", "alignment": "TRANSITIONING"
            },
        },
    }]
    rows = _shadow_alignment_summary(audit)
    by_key = {(r["stage"], r["symbol"], r["direction"], r["alignment"]): r for r in rows}
    assert by_key[("pre_fvg_cisd", "EURUSD", "LONG", "ALIGNED")]["percent"] == 100.0
    assert by_key[("pre_fvg_cisd", "EURUSD", "SHORT", "OPPOSED")]["percent"] == 100.0
    assert by_key[("final_signal", "EURUSD", "LONG", "TRANSITIONING")]["count"] == 1



def test_parser_marks_derived_record_as_present_for_parity_comparison(tmp_path):
    log = tmp_path / "derived.log"
    log.write_text(
        "CISD_OPEN_PRICE_CORE symbol=EURUSD asof_utc=2026.10.25 08:00 "
        "m5_close=1 d1_open=1 d1_time_utc=NA d1_status=MISSING "
        "w1_open=1 w1_time_utc=NA w1_status=MISSING\n"
        "CISD_OPEN_PRICE_SESSIONS_A symbol=EURUSD asof_utc=2026.10.25 08:00 "
        "ny_midnight=0 ny_midnight_time_utc=NA ny_midnight_status=MISSING "
        "asia=0 asia_time_utc=NA asia_status=MISSING\n"
        "CISD_OPEN_PRICE_SESSIONS_B symbol=EURUSD asof_utc=2026.10.25 08:00 "
        "london=0 london_time_utc=NA london_status=MISSING "
        "new_york=0 new_york_time_utc=NA new_york_status=MISSING\n"
        "CISD_OPEN_PRICE_DERIVED symbol=EURUSD asof_utc=2026.10.25 08:00 "
        "atr=0 score=0 coverage=0 state=INSUFFICIENT_DATA weekly_pos=0 "
        "daily_pos=0 ny_midnight_pos=0 asia_pos=0 london_pos=0 new_york_pos=0 "
        "weekly_dist=0 daily_dist=0 ny_midnight_dist=0 asia_dist=0 "
        "london_dist=0 new_york_dist=0\n",
        encoding="utf-8",
    )
    records, seen = parse_audit_log(log)
    assert seen == 1
    assert len(records) == 1
    assert "CISD_OPEN_PRICE_DERIVED" in records[0]["_lines"]


def test_load_ohlc_rejects_duplicate_timestamps(tmp_path):
    path = tmp_path / "duplicate.csv"
    path.write_text(
        "timestamp,open,high,low,close\n"
        "2026-12-20T00:00:00Z,1,2,0.5,1.5\n"
        "2026-12-20T00:00:00Z,1,2,0.5,1.5\n",
        encoding="utf-8",
    )
    import pytest
    with pytest.raises(ValueError, match="duplicate OHLC timestamps"):
        load_ohlc(path, None)


def test_compare_exposes_complete_raw_derived_and_per_symbol_totals(monkeypatch, tmp_path):
    raw = {
        "m5_close": 1.1, "daily_open": 1.09,
        "daily_time_utc": "2026.10.25T00:00", "daily_status": "AVAILABLE",
        "weekly_open": 1.08, "weekly_time_utc": "2026.10.19T00:00",
        "weekly_status": "AVAILABLE",
    }
    item = {
        "symbol": "EURUSD", "asof_utc": "2026.10.25T08:00",
        "_lines": {
            "CISD_OPEN_PRICE_DERIVED": "present",
            "CISD_OPEN_PRICE_EVENTS": "present",
        },
        "_tag_fields": {},
        "m5_close": "1.1", "d1_open": "1.09",
        "d1_time_utc": "2026.10.25T00:00", "d1_status": "AVAILABLE",
        "w1_open": "1.08", "w1_time_utc": "2026.10.19T00:00",
        "w1_status": "AVAILABLE",
    }
    for name in ("ny_midnight", "asia", "london", "new_york"):
        raw[name] = 1.1
        raw[f"{name}_time_utc"] = "2026.10.25T07:00"
        raw[f"{name}_status"] = "AVAILABLE"
        item[name] = "1.1"
        item[f"{name}_time_utc"] = "2026.10.25T07:00"
        item[f"{name}_status"] = "AVAILABLE"
    derived = {
        "atr": 0.01, "score": 0.0, "coverage": 1.0, "state": "NEUTRAL",
        "weekly_pos": 0, "daily_pos": 0, "ny_midnight_pos": 0,
        "asia_pos": 0, "london_pos": 0, "new_york_pos": 0,
        "weekly_dist": 0.0, "daily_dist": 0.0, "ny_midnight_dist": 0.0,
        "asia_dist": 0.0, "london_dist": 0.0, "new_york_dist": 0.0,
        "crossed_mask": 0, "bullish_reclaim_mask": 0, "bearish_reclaim_mask": 0,
    }
    item.update({
        "atr": "0.01", "score": "0", "coverage": "1", "state": "NEUTRAL",
        **{key: "0" for key in (
            "weekly_pos", "daily_pos", "ny_midnight_pos", "asia_pos",
            "london_pos", "new_york_pos", "weekly_dist", "daily_dist",
            "ny_midnight_dist", "asia_dist", "london_dist", "new_york_dist",
            "crossed_mask", "bullish_reclaim_mask", "bearish_reclaim_mask",
        )},
    })
    monkeypatch.setattr(parity, "parse_audit_logs", lambda paths: ([item], 1))
    monkeypatch.setattr(parity, "_expected_raw_snapshot", lambda *args: raw)
    monkeypatch.setattr(parity, "_prepare_derived_history", lambda *args: None)
    monkeypatch.setattr(parity, "_expected_derived_snapshot", lambda *args: derived)

    empty = pd.DataFrame()
    totals, complete, seen = parity.compare(
        [], {"EURUSD": {"M5": empty, "D1": empty, "W1": empty}},
        0, 15, 1e-8, tmp_path / "parity.csv",
    )
    assert (complete, seen) == (1, 1)
    assert totals["comparisons"] == totals["matches"] == 38
    assert totals["mismatches"] == 0
    assert totals["raw_comparisons"] == totals["raw_matches"] == 19
    assert totals["raw_mismatches"] == 0
    assert totals["derived_comparisons"] == totals["derived_matches"] == 19
    assert totals["derived_mismatches"] == 0
    assert totals["comparisons_by_symbol"]["EURUSD"] == {
        "raw_comparisons": 19, "raw_mismatches": 0,
        "derived_comparisons": 19, "derived_mismatches": 0,
    }
    assert totals["audit_snapshot_counts_by_symbol"] == {"EURUSD": 1}
    assert totals["derived_snapshot_counts_by_symbol"]["EURUSD"] == {
        "derived_snapshots": 1, "event_snapshots": 1,
    }
    assert totals["derived_snapshots_complete"] == 1
    assert totals["event_snapshots_complete"] == 1


def test_mismatch_report_contains_only_failed_rows_and_counts_by_field_symbol(tmp_path):
    parity_csv = tmp_path / "parity.csv"
    parity_csv.write_text(
        "symbol,asof_utc,field,mql5,python,match,delta\\n"
        "EURUSD,2026-12-01T00:00,d1_open,1.1,1.1,True,0\\n"
        "EURUSD,2026-12-01T00:05,w1_status,MISSING,AVAILABLE,False,\\n"
        "XAUUSD,2026-12-01T00:10,atr,2.0,2.1,False,-0.1\\n",
        encoding="utf-8",
    )
    mismatch_csv = tmp_path / "mismatches.csv"
    summary = parity._build_mismatch_report(parity_csv, mismatch_csv)
    failed = pd.read_csv(mismatch_csv)
    assert len(failed) == 2
    assert set(failed["field"]) == {"w1_status", "atr"}
    assert summary == {
        "mismatch_rows": 2,
        "mismatches_by_field": {"atr": 1, "w1_status": 1},
        "mismatches_by_symbol": {"EURUSD": 1, "XAUUSD": 1},
    }


def test_mismatch_report_writes_header_only_when_parity_passes(tmp_path):
    parity_csv = tmp_path / "parity.csv"
    parity_csv.write_text(
        "symbol,asof_utc,field,mql5,python,match,delta\\n"
        "EURUSD,2026-12-01T00:00,d1_open,1.1,1.1,True,0\\n",
        encoding="utf-8",
    )
    mismatch_csv = tmp_path / "mismatches.csv"
    summary = parity._build_mismatch_report(parity_csv, mismatch_csv)
    assert summary["mismatch_rows"] == 0
    assert summary["mismatches_by_field"] == {}
    assert len(pd.read_csv(mismatch_csv)) == 0

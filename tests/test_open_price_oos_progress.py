import pandas as pd

from open_price_oos_progress import build_progress_report
from open_price_oos_coverage import SYMBOLS


def _frame(start, periods):
    index = pd.date_range(start, periods=periods, freq="5min", tz="UTC")
    return pd.DataFrame(index=index)


def _audit(symbol="EURUSD", stamp="2026.12.20T00:05"):
    return [{
        "symbol": symbol,
        "asof_utc": stamp,
        "_tag_fields": {
            "CISD_OPEN_PRICE_CISD_LONG_SHADOW": {"direction": "LONG"},
        },
    }]




def _complete_audit(data, event_symbol="EURUSD", event_stamp=None):
    rows = []
    for symbol, frame in data.items():
        for stamp in frame.index:
            asof = stamp + pd.Timedelta(minutes=5)
            tags = {}
            if symbol == event_symbol and event_stamp == asof:
                tags["CISD_OPEN_PRICE_CISD_LONG_SHADOW"] = {"direction": "LONG"}
            rows.append({
                "symbol": symbol,
                "asof_utc": asof.strftime("%Y.%m.%dT%H:%M"),
                "_tag_fields": tags,
            })
    return rows

def test_progress_report_is_collecting_and_never_authorizes_evaluation():
    data = {symbol: _frame("2026-12-20T00:00:00Z", 40) for symbol in SYMBOLS}
    audit = _complete_audit(
        data, event_stamp=pd.Timestamp("2026-12-20T00:05:00Z")
    )
    report = build_progress_report(
        audit, len(audit), data, now_utc=pd.Timestamp("2027-01-15T00:00:00Z")
    )
    assert report["collection_status"] == "COLLECTING"
    assert report["calendar_window_progress_pct"] > 0
    assert report["calendar_window_progress_pct"] < 100
    assert report["pre_fvg_events_by_symbol_direction"]["EURUSD"]["LONG"] == 1
    assert report["outcome_values_read"] is False
    assert report["evaluator_authorized"] is False


def test_progress_report_ready_status_requires_elapsed_window_and_complete_tails():
    start = pd.Timestamp("2027-03-19T23:50:00Z")
    data = {symbol: _frame(start, 27) for symbol in SYMBOLS}
    audit = _complete_audit(
        data, event_stamp=pd.Timestamp("2027-03-19T23:55:00Z")
    )
    report = build_progress_report(
        audit, len(audit), data,
        now_utc=pd.Timestamp("2027-03-20T03:00:00Z"),
    )
    assert report["readiness_blockers"] == [], {"blockers": report["readiness_blockers"], "m5": report["m5_timestamp_coverage_by_symbol"], "required": report["evaluation_window_utc"]["ohlc_required_through"]}
    assert report["collection_status"] == "READY_FOR_FINAL_GATES"
    assert report["checks"]["all_m5_tails_reach_required_timestamp"] is True
    assert report["checks"]["all_pre_fvg_events_have_12_and_24_bar_windows"] is True
    assert report["evaluator_authorized"] is False


def test_progress_report_flags_incomplete_audit_and_never_claims_ready():
    start = pd.Timestamp("2027-03-19T23:50:00Z")
    data = {symbol: _frame(start, 27) for symbol in SYMBOLS}
    audit = _complete_audit(
        data, event_stamp=pd.Timestamp("2027-03-19T23:55:00Z")
    )
    report = build_progress_report(
        audit, len(audit) + 1, data,
        now_utc=pd.Timestamp("2027-03-20T03:00:00Z"),
    )
    assert report["collection_status"] == "EVIDENCE_INCOMPLETE"
    assert report["incomplete_audit_snapshots"] == 1
    assert report["checks"]["all_audit_snapshots_complete"] is False


def test_progress_report_requires_full_24_bar_windows_for_final_collection_status():
    start = pd.Timestamp("2027-03-19T23:50:00Z")
    data = {symbol: _frame(start, 15) for symbol in SYMBOLS}
    audit = _complete_audit(
        data, event_stamp=pd.Timestamp("2027-03-19T23:55:00Z")
    )
    report = build_progress_report(
        audit, len(audit), data,
        now_utc=pd.Timestamp("2027-03-20T03:00:00Z"),
    )
    assert report["collection_status"] == "EVIDENCE_INCOMPLETE"
    assert report["coverage_window_counts"]["incomplete_24_bar_windows"] == 1



def test_progress_report_distinguishes_m5_export_tail_after_tester_end():
    data = {symbol: _frame("2026-12-20T00:00:00Z", 8) for symbol in SYMBOLS}
    audit = []
    for symbol, frame in data.items():
        for stamp in frame.index[:4]:
            audit.append({
                "symbol": symbol,
                "asof_utc": (stamp + pd.Timedelta(minutes=5)).strftime("%Y.%m.%dT%H:%M"),
                "_tag_fields": {},
            })
    report = build_progress_report(
        audit, len(audit), data, now_utc=pd.Timestamp("2026-12-21T00:00:00Z")
    )
    assert "M5_BARS_AFTER_LAST_AUDIT_SNAPSHOT" in report["readiness_blockers"]
    assert report["coverage_window_counts"]["m5_bars_after_audit_span"] == 12
    assert report["coverage_window_counts"]["missing_audit_snapshots"] == 0
    assert report["evaluator_authorized"] is False

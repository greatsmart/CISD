import pandas as pd

from open_price_oos_coverage import reconcile_coverage, load_m5_timestamps


def _frame(start, periods):
    index = pd.date_range(start, periods=periods, freq="5min", tz="UTC")
    return pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0}, index=index)


def _event(symbol, asof, tag):
    return {
        "symbol": symbol,
        "asof_utc": asof,
        "_tag_fields": {tag: {"direction": "LONG" if "LONG" in tag else "SHORT"}},
    }




def _audit_for_frames(data, event_key=None):
    rows = []
    for symbol, frame in data.items():
        for stamp in frame.index:
            asof = stamp + pd.Timedelta(minutes=5)
            if not (pd.Timestamp("2026-12-20T00:00:00Z") <= asof < pd.Timestamp("2027-03-20T00:00:00Z")):
                continue
            tags = {}
            if event_key == (symbol, asof):
                tags["CISD_OPEN_PRICE_CISD_LONG_SHADOW"] = {"direction": "LONG"}
            rows.append({
                "symbol": symbol,
                "asof_utc": asof.strftime("%Y.%m.%dT%H:%M"),
                "_tag_fields": tags,
            })
    return rows

def test_coverage_counts_complete_and_incomplete_windows_without_outcomes():
    audit = [
        _event("EURUSD", "2026.12.20T00:05", "CISD_OPEN_PRICE_CISD_LONG_SHADOW"),
        _event("EURUSD", "2026.12.20T00:50", "CISD_OPEN_PRICE_CISD_SHORT_SHADOW"),
    ]
    data = {
        "EURUSD": _frame("2026-12-20 00:00", 14),
        "XAUUSD": _frame("2026-12-20 00:00", 14),
        "BTCUSD": _frame("2026-12-20 00:00", 14),
    }
    report = reconcile_coverage(audit, 2, data)
    assert report["pre_fvg_shadow_events_reconciled"] == 2
    assert report["complete_12_bar_windows"] == 1
    assert report["incomplete_12_bar_windows"] == 1
    assert report["complete_24_bar_windows"] == 0
    assert report["incomplete_24_bar_windows"] == 2
    assert report["events_by_symbol"]["EURUSD"]["events_seen"] == 2
    assert report["coverage_pass"] is False
    assert "forward returns" in report["interpretation"]


def test_coverage_flags_missing_confirmation_bar():
    audit = [_event("XAUUSD", "2026.12.20T00:10", "CISD_OPEN_PRICE_CISD_SHORT_SHADOW")]
    data = {
        "EURUSD": _frame("2026-12-20 00:00", 20),
        "XAUUSD": _frame("2026-12-20 00:00", 20).drop(pd.Timestamp("2026-12-20 00:05", tz="UTC")),
        "BTCUSD": _frame("2026-12-20 00:00", 20),
    }
    report = reconcile_coverage(audit, 1, data)
    assert report["unresolved_events"] == 1
    assert report["coverage_pass"] is False
    assert report["unresolved"][0]["reason"] == "CONFIRMATION_BAR_NOT_FOUND"


def test_coverage_counts_next_available_bars_across_broker_session_gaps():
    audit = [_event("BTCUSD", "2026.12.20T00:05", "CISD_OPEN_PRICE_CISD_LONG_SHADOW")]
    frame = _frame("2026-12-20 00:00", 16)
    frame = frame.drop(pd.Timestamp("2026-12-20 00:25", tz="UTC"))
    data = {
        "EURUSD": _frame("2026-12-20 00:00", 20),
        "XAUUSD": _frame("2026-12-20 00:00", 20),
        "BTCUSD": frame,
    }
    report = reconcile_coverage(audit, 1, data)
    assert report["complete_12_bar_windows"] == 1
    assert report["incomplete_12_bar_windows"] == 0
    assert report["complete_24_bar_windows"] == 0
    assert report["incomplete_24_bar_windows"] == 1
    assert report["event_coverage"][0]["forward_bars_available"] == 15
    assert len(report["event_coverage"][0]["session_gaps_within_24_bars"]) == 1


def test_coverage_excludes_events_outside_frozen_oos_window():
    audit = [
        _event("EURUSD", "2026.12.19T23:55", "CISD_OPEN_PRICE_CISD_LONG_SHADOW"),
        _event("EURUSD", "2026.12.20T00:05", "CISD_OPEN_PRICE_CISD_LONG_SHADOW"),
        _event("EURUSD", "2027.03.20T00:00", "CISD_OPEN_PRICE_CISD_SHORT_SHADOW"),
    ]
    data = {
        "EURUSD": _frame("2026-12-20 00:00", 20),
        "XAUUSD": _frame("2026-12-20 00:00", 20),
        "BTCUSD": _frame("2026-12-20 00:00", 20),
    }
    report = reconcile_coverage(audit, 3, data)
    assert report["events_excluded_outside_evaluation_window"] == 2
    assert report["pre_fvg_shadow_events_reconciled"] == 1
    assert report["event_coverage"][0]["event_time_utc"].startswith("2026-12-20T00:05")


def test_coverage_fails_when_audit_snapshots_are_incomplete():
    audit = [_event("EURUSD", "2026.12.20T00:05", "CISD_OPEN_PRICE_CISD_LONG_SHADOW")]
    data = {
        "EURUSD": _frame("2026-12-20 00:00", 20),
        "XAUUSD": _frame("2026-12-20 00:00", 20),
        "BTCUSD": _frame("2026-12-20 00:00", 20),
    }
    report = reconcile_coverage(audit, 2, data)
    assert report["complete_audit_snapshots"] == 1
    assert report["audit_snapshots_seen"] == 2
    assert report["coverage_pass"] is False


def test_coverage_rejects_unmatched_non_shadow_audit_snapshot():
    audit = [{
        "symbol": "EURUSD", "asof_utc": "2026.12.20T00:10",
        "_tag_fields": {},
    }]
    data = {
        "EURUSD": _frame("2026-12-20 00:00", 20).drop(
            pd.Timestamp("2026-12-20 00:05", tz="UTC")
        ),
        "XAUUSD": _frame("2026-12-20 00:00", 20),
        "BTCUSD": _frame("2026-12-20 00:00", 20),
    }
    report = reconcile_coverage(audit, 1, data)
    assert report["audit_snapshots_in_evaluation_window"] == 1
    assert report["audit_snapshots_with_m5_confirmation"] == 0
    assert report["unresolved_audit_snapshots"] == 1
    assert report["coverage_pass"] is False
    assert report["audit_snapshot_unresolved"][0]["reason"] == (
        "AUDIT_SNAPSHOT_CONFIRMATION_BAR_NOT_FOUND"
    )


def test_coverage_passes_only_with_contiguous_24_bar_horizon():
    data = {
        "EURUSD": _frame("2026-12-20 00:00", 30),
        "XAUUSD": _frame("2026-12-20 00:00", 30),
        "BTCUSD": _frame("2026-12-20 00:00", 26),
    }
    event_time = pd.Timestamp("2026-12-20T00:05:00Z")
    audit = _audit_for_frames(data, ("BTCUSD", event_time))
    report = reconcile_coverage(audit, len(audit), data)
    assert report["complete_12_bar_windows"] == 1
    assert report["complete_24_bar_windows"] == 1
    assert report["incomplete_24_bar_windows"] == 0
    assert report["coverage_pass"] is True


def test_timestamp_loader_does_not_require_or_read_ohlc_columns(tmp_path):
    path = tmp_path / "timestamps_only.csv"
    path.write_text(
        "timestamp\n2026-12-20T00:00:00Z\n2026-12-20T00:05:00Z\n",
        encoding="utf-8",
    )
    frame = load_m5_timestamps(path)
    assert len(frame.index) == 2
    assert frame.index[0] == pd.Timestamp("2026-12-20T00:00:00Z")


def test_timestamp_loader_rejects_duplicate_bars(tmp_path):
    path = tmp_path / "duplicate_timestamps.csv"
    path.write_text(
        "timestamp\n2026-12-20T00:00:00Z\n2026-12-20T00:00:00Z\n",
        encoding="utf-8",
    )
    import pytest
    with pytest.raises(ValueError, match="duplicate M5 timestamps"):
        load_m5_timestamps(path)


def test_coverage_cli_loads_timestamp_only_csvs(tmp_path, monkeypatch):
    import json
    import sys

    import open_price_oos_coverage as coverage

    audit_args = []
    for index in range(3):
        log = tmp_path / f"audit_{index}.log"
        log.write_text(f"split-{index}\n", encoding="utf-8")
        audit_args.extend(["--audit-log", str(log)])
    data_args = []
    for symbol in ("EURUSD", "XAUUSD", "BTCUSD"):
        path = tmp_path / f"{symbol}_M5.csv"
        path.write_text(
            "timestamp\n"
            "2026-12-20T00:00:00Z\n"
            "2026-12-20T00:05:00Z\n",
            encoding="utf-8",
        )
        data_args.extend(["--data", f"{symbol}:M5={path}"])
    output = tmp_path / "coverage.json"
    fake_audit = []
    for symbol in ("EURUSD", "XAUUSD", "BTCUSD"):
        for stamp in pd.date_range("2026-12-20T00:00:00Z", periods=2, freq="5min"):
            fake_audit.append({
                "symbol": symbol,
                "asof_utc": (stamp + pd.Timedelta(minutes=5)).strftime("%Y.%m.%dT%H:%M"),
                "_tag_fields": {},
            })
    monkeypatch.setattr(
        coverage, "parse_audit_logs", lambda paths: (fake_audit, len(fake_audit))
    )
    monkeypatch.setattr(
        sys, "argv",
        ["open_price_oos_coverage.py"] + audit_args + data_args
        + ["--json-output", str(output)],
    )

    coverage.main()

    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["complete_audit_snapshots"] == 6
    assert report["audit_snapshots_seen"] == 6
    assert report["expected_m5_audit_snapshots"] == 6
    assert report["missing_audit_snapshots"] == 0
    assert report["coverage_pass"] is True
    assert set(report["input_sha256"]["m5_data"]) == {
        "EURUSD:M5", "XAUUSD:M5", "BTCUSD:M5",
    }


def test_timestamp_loader_applies_broker_server_utc_offset(tmp_path):
    path = tmp_path / "broker_server_times.csv"
    path.write_text(
        "timestamp\n2026-12-20 03:00:00\n2026-12-20 03:05:00\n",
        encoding="utf-8",
    )
    frame = load_m5_timestamps(path, broker_gmt_offset=3)
    assert frame.index[0] == pd.Timestamp("2026-12-20T00:00:00Z")
    assert frame.index[1] == pd.Timestamp("2026-12-20T00:05:00Z")


def test_coverage_requires_reverse_audit_snapshot_for_every_m5_bar():
    data = {
        "EURUSD": _frame("2026-12-20 00:00", 3),
        "XAUUSD": _frame("2026-12-20 00:00", 3),
        "BTCUSD": _frame("2026-12-20 00:00", 3),
    }
    audit = _audit_for_frames(data)
    audit = [
        item for item in audit
        if not (
            item["symbol"] == "XAUUSD"
            and item["asof_utc"] == "2026.12.20T00:10"
        )
    ]
    report = reconcile_coverage(audit, len(audit), data)
    assert report["expected_m5_audit_snapshots"] == 9
    assert report["matched_m5_audit_snapshots"] == 8
    assert report["missing_audit_snapshots"] == 1
    assert report["missing_audit_snapshot_samples"][0]["symbol"] == "XAUUSD"
    assert report["coverage_pass"] is False



def test_reverse_reconciliation_ignores_csv_bars_after_tester_audit_end():
    data = {
        "EURUSD": _frame("2026-12-20 00:00", 8),
        "XAUUSD": _frame("2026-12-20 00:00", 8),
        "BTCUSD": _frame("2026-12-20 00:00", 8),
    }
    audit = _audit_for_frames(data)
    # Tester log ends at the fourth M5 close; CSV includes four later bars.
    audit = [
        item for item in audit
        if pd.to_datetime(item["asof_utc"].replace(".", "-", 2).replace("T", " "), utc=True)
        <= pd.Timestamp("2026-12-20T00:20:00Z")
    ]
    report = reconcile_coverage(audit, len(audit), data)
    assert report["expected_m5_audit_snapshots"] == 12
    assert report["matched_m5_audit_snapshots"] == 12
    assert report["missing_audit_snapshots"] == 0
    assert report["m5_bars_after_audit_span"] == 12
    assert report["coverage_pass"] is False
    assert report["m5_bars_after_audit_span"] == 12
    assert report["m5_bars_before_audit_span"] == 0


def test_reverse_reconciliation_still_detects_missing_snapshot_inside_audit_span():
    data = {
        "EURUSD": _frame("2026-12-20 00:00", 5),
        "XAUUSD": _frame("2026-12-20 00:00", 5),
        "BTCUSD": _frame("2026-12-20 00:00", 5),
    }
    audit = _audit_for_frames(data)
    audit = [
        item for item in audit
        if not (item["symbol"] == "XAUUSD" and item["asof_utc"] == "2026.12.20T00:10")
    ]
    report = reconcile_coverage(audit, len(audit), data)
    assert report["missing_audit_snapshots"] == 1
    assert report["coverage_pass"] is False

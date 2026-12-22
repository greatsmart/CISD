from pathlib import Path

from open_price_parity import _same_minute, parse_audit_log, parse_audit_logs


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
            "w1_status=AVAILABLE\\n")
    sessions_a = ("CISD_OPEN_PRICE_SESSIONS_A symbol=EURUSD asof_utc=2026.10.25 08:00 "
                  "ny_midnight=1.095 ny_midnight_time_utc=2026.10.25 04:00 "
                  "ny_midnight_status=AVAILABLE asia=1.096 "
                  "asia_time_utc=2026.10.24 15:00 asia_status=AVAILABLE\\n")
    sessions_b = ("CISD_OPEN_PRICE_SESSIONS_B symbol=EURUSD asof_utc=2026.10.25 08:00 "
                  "london=1.1 london_time_utc=2026.10.25 08:00 "
                  "london_status=AVAILABLE new_york=0 new_york_time_utc=NA "
                  "new_york_status=NOT_YET_OPEN\\n")
    paths = [tmp_path / f"part{i}.log" for i in range(3)]
    for path, content in zip(paths, (core, sessions_a, sessions_b)):
        path.write_text(content, encoding="utf-8")
    records, seen = parse_audit_logs(paths)
    assert seen == 1
    assert len(records) == 1
    assert records[0]["d1_open"] == "1.09"
    assert records[0]["london"] == "1.1"

import json
import pytest
from open_price_oos_ledger import append_progress, build_entry, verify_ledger

SYMBOLS=("EURUSD","XAUUSD","BTCUSD")

def report(generated="2026-12-23T19:30:00+00:00",tail="2026-12-23T19:25:00+00:00"):
    return {
      "protocol":"CISD Open Price Engine Phase 6","report_type":"collection_progress_only",
      "generated_at_utc":generated,"evaluation_window_utc":{"start_inclusive":"2026-12-20T00:00:00+00:00","end_exclusive":"2027-03-20T00:00:00+00:00","ohlc_required_through":"2027-03-20T02:00:00+00:00"},
      "collection_status":"COLLECTING","calendar_window_progress_pct":4.2,
      "audit_snapshots_seen":100,"complete_audit_snapshots":100,"incomplete_audit_snapshots":0,
      "latest_audit_timestamp_by_symbol_utc":{s:tail for s in SYMBOLS},
      "pre_fvg_events_by_symbol_direction":{s:{"LONG":2,"SHORT":1} for s in SYMBOLS},
      "m5_timestamp_coverage_by_symbol":{s:{"rows":1000,"latest_timestamp_utc":tail,"tail_complete":False} for s in SYMBOLS},
      "coverage_window_counts":{"complete_12_bar_windows":60},
      "readiness_blockers":["EVALUATION_WINDOW_NOT_ELAPSED"],
      "evaluator_authorized":False,"outcome_values_read":False,
      "input_sha256":{"audit_logs":{"tester.log":"a"*64},
        "m5_data":{f"{s}:M5":str(i)*64 for i,s in enumerate(SYMBOLS,1)}}
    }

def test_ledger_appends_hash_chained_outcome_blind_snapshots(tmp_path):
    progress=tmp_path/"progress.json"; ledger=tmp_path/"ledger.jsonl"
    progress.write_text(json.dumps(report()),encoding="utf-8")
    assert append_progress(progress,ledger)["sequence"]==1
    next_report = report("2026-12-24T19:30:00+00:00","2026-12-24T19:25:00+00:00")
    next_report["input_sha256"]["audit_logs"]["tester.log"] = "b" * 64
    progress.write_text(json.dumps(next_report),encoding="utf-8")
    assert append_progress(progress,ledger)["sequence"]==2
    result=verify_ledger(ledger)
    assert result["integrity_pass"] and result["entries"]==2

def test_ledger_detects_tampered_entry(tmp_path):
    path=tmp_path/"ledger.jsonl"
    path.write_text(json.dumps(build_entry(report()))+"\n",encoding="utf-8")
    path.write_text(path.read_text(encoding="utf-8").replace("COLLECTING","EVIDENCE_INCOMPLETE"),encoding="utf-8")
    with pytest.raises(ValueError,match="SHA-256 mismatch"): verify_ledger(path)

def test_ledger_rejects_m5_tail_regression(tmp_path):
    progress=tmp_path/"progress.json"; ledger=tmp_path/"ledger.jsonl"
    progress.write_text(json.dumps(report()),encoding="utf-8"); append_progress(progress,ledger)
    progress.write_text(json.dumps(report("2026-12-24T19:30:00+00:00","2026-12-22T23:55:00+00:00")),encoding="utf-8")
    with pytest.raises(ValueError,match="M5 tail regressed"): append_progress(progress,ledger)

def test_ledger_rejects_evaluator_authorized_report():
    value=report(); value["evaluator_authorized"]=True
    with pytest.raises(ValueError,match="evaluator_authorized=false"): build_entry(value)

def test_ledger_rejects_nonmonotonic_collection_timestamp(tmp_path):
    progress=tmp_path/"progress.json"; ledger=tmp_path/"ledger.jsonl"
    progress.write_text(json.dumps(report()),encoding="utf-8"); append_progress(progress,ledger)
    progress.write_text(json.dumps(report("2026-12-23T19:29:00+00:00")),encoding="utf-8")
    with pytest.raises(ValueError,match="timestamp did not advance"): append_progress(progress,ledger)



def test_ledger_does_not_append_identical_input_snapshot_twice(tmp_path):
    progress = tmp_path / "progress.json"
    ledger = tmp_path / "ledger.jsonl"
    progress.write_text(json.dumps(report()), encoding="utf-8")
    first = append_progress(progress, ledger)
    progress.write_text(
        json.dumps(report("2026-12-24T19:30:00+00:00")),
        encoding="utf-8",
    )
    second = append_progress(progress, ledger)
    assert first["appended"] is True
    assert second["appended"] is False
    assert second["sequence"] == 1
    assert verify_ledger(ledger)["entries"] == 1



def test_ledger_rejects_malformed_input_sha256(tmp_path):
    value = report()
    value["input_sha256"]["m5_data"]["EURUSD:M5"] = "not-a-sha"
    with pytest.raises(ValueError, match="invalid M5 SHA-256"):
        build_entry(value)


def test_ledger_rejects_timezone_naive_collection_timestamps():
    value = report()
    value["generated_at_utc"] = "2026-12-23T19:30:00"
    with pytest.raises(ValueError, match="UTC offset"):
        build_entry(value)


def test_ledger_rejects_non_object_jsonl_entry(tmp_path):
    path = tmp_path / "ledger.jsonl"
    path.write_text("[]\n", encoding="utf-8")
    with pytest.raises(ValueError, match="must be a JSON object"):
        verify_ledger(path)



def test_ledger_rejects_non_object_progress_report():
    with pytest.raises(ValueError, match="must be a JSON object"):
        build_entry([])


def test_ledger_rejects_malformed_symbol_tail_map(tmp_path):
    path = tmp_path / "ledger.jsonl"
    entry = build_entry(report())
    entry["m5_timestamp_coverage_by_symbol"]["EURUSD"] = None
    from open_price_oos_ledger import _entry_hash
    entry["entry_sha256"] = _entry_hash(entry)
    path.write_text(json.dumps(entry) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid EURUSD M5 tail"):
        verify_ledger(path)



def test_ledger_append_repairs_missing_final_jsonl_newline(tmp_path):
    progress = tmp_path / "progress.json"
    ledger = tmp_path / "ledger.jsonl"
    progress.write_text(json.dumps(report()), encoding="utf-8")
    append_progress(progress, ledger)
    ledger.write_bytes(ledger.read_bytes().rstrip(b"\n"))
    next_report = report("2026-12-24T19:30:00+00:00", "2026-12-24T19:25:00+00:00")
    next_report["input_sha256"]["audit_logs"]["tester.log"] = "b" * 64
    progress.write_text(json.dumps(next_report), encoding="utf-8")
    result = append_progress(progress, ledger)
    assert result["appended"] is True
    assert verify_ledger(ledger)["entries"] == 2



def test_ledger_rejects_progress_with_non_frozen_evaluation_window():
    value = report()
    value["evaluation_window_utc"]["end_exclusive"] = "2027-03-21T00:00:00+00:00"
    with pytest.raises(ValueError, match="frozen OOS evaluation window"):
        build_entry(value)


def test_ledger_rejects_duplicate_audit_log_hashes():
    value = report()
    value["input_sha256"]["audit_logs"]["second.log"] = value["input_sha256"]["audit_logs"]["tester.log"]
    with pytest.raises(ValueError, match="duplicate audit-log content hashes"):
        build_entry(value)


def test_ledger_rejects_self_consistent_entry_with_invalid_input_hash(tmp_path):
    path = tmp_path / "ledger.jsonl"
    entry = build_entry(report())
    entry["input_sha256"]["m5_data"]["EURUSD:M5"] = "bad"
    from open_price_oos_ledger import _entry_hash
    entry["entry_sha256"] = _entry_hash(entry)
    path.write_text(json.dumps(entry) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid M5 SHA-256"):
        verify_ledger(path)


def test_ledger_rejects_unexpected_outcome_field_even_with_valid_hash(tmp_path):
    path = tmp_path / "ledger.jsonl"
    entry = build_entry(report())
    entry["mean_forward_return_atr"] = 0.5
    from open_price_oos_ledger import _entry_hash
    entry["entry_sha256"] = _entry_hash(entry)
    path.write_text(json.dumps(entry) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid fields"):
        verify_ledger(path)



def test_ledger_records_collection_state_transition_with_unchanged_inputs(tmp_path):
    progress = tmp_path / "progress.json"
    ledger = tmp_path / "ledger.jsonl"
    progress.write_text(json.dumps(report()), encoding="utf-8")
    first = append_progress(progress, ledger)
    changed_state = report("2027-03-20T00:05:00+00:00")
    changed_state["collection_status"] = "EVIDENCE_INCOMPLETE"
    changed_state["readiness_blockers"] = ["INCOMPLETE_12_BAR_WINDOWS"]
    progress.write_text(json.dumps(changed_state), encoding="utf-8")
    second = append_progress(progress, ledger)
    assert first["appended"] is True
    assert second["appended"] is True
    assert second["sequence"] == 2
    assert verify_ledger(ledger)["entries"] == 2


def test_ledger_rejects_ready_status_with_blockers():
    value = report("2027-03-20T00:05:00+00:00")
    value["collection_status"] = "READY_FOR_FINAL_GATES"
    with pytest.raises(ValueError, match="status and readiness_blockers are inconsistent"):
        build_entry(value)


def test_ledger_rejects_collecting_status_after_window_end():
    value = report("2027-03-20T00:05:00+00:00")
    with pytest.raises(ValueError, match="status is inconsistent with the frozen evaluation window"):
        build_entry(value)



def test_ledger_rejects_self_consistent_entry_for_wrong_evaluation_window(tmp_path):
    path = tmp_path / "ledger.jsonl"
    entry = build_entry(report())
    entry["evaluation_window_utc"]["end_exclusive"] = "2027-03-21T00:00:00+00:00"
    from open_price_oos_ledger import _entry_hash
    entry["entry_sha256"] = _entry_hash(entry)
    path.write_text(json.dumps(entry) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="frozen OOS evaluation window"):
        verify_ledger(path)


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda value: value.update(audit_snapshots_seen=99, complete_audit_snapshots=99), "audit_snapshots_seen regressed"),
        (lambda value: value["pre_fvg_events_by_symbol_direction"]["EURUSD"].update(LONG=1),
         "EURUSD LONG pre-FVG event count regressed"),
        (lambda value: value["m5_timestamp_coverage_by_symbol"]["BTCUSD"].update(rows=999),
         "BTCUSD M5 row count regressed"),
        (lambda value: value["coverage_window_counts"].update(complete_12_bar_windows=59),
         "coverage count complete_12_bar_windows regressed"),
    ],
)
def test_ledger_rejects_self_consistent_regression_in_collection_progress(
    tmp_path, mutate, message
):
    from open_price_oos_ledger import _entry_hash

    first_report = report()
    first = build_entry(first_report)
    second_report = report(
        "2026-12-24T19:30:00+00:00",
        "2026-12-24T19:25:00+00:00",
    )
    second_report["input_sha256"]["audit_logs"]["tester.log"] = "b" * 64
    mutate(second_report)
    second = build_entry(second_report, first)
    second["entry_sha256"] = _entry_hash(second)
    ledger = tmp_path / "regression.jsonl"
    ledger.write_text(
        json.dumps(first) + chr(10) + json.dumps(second) + chr(10),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match=message):
        verify_ledger(ledger)


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("incomplete_12_bar_windows", 1, "12-bar windows do not reconcile"),
        ("incomplete_24_bar_windows", 1, "24-bar windows do not reconcile"),
        ("missing_audit_snapshots", 1, "matched_m5_audit_snapshots"),
    ],
)
def test_ledger_rejects_inconsistent_coverage_counter_totals(tmp_path, key, value, message):
    value_report = report()
    value_report["coverage_window_counts"] = {
        "complete_12_bar_windows": 10,
        "incomplete_12_bar_windows": 0,
        "complete_24_bar_windows": 10,
        "incomplete_24_bar_windows": 0,
        "events_with_confirmation_bar": 10,
        "matched_m5_audit_snapshots": 10,
        "missing_audit_snapshots": 0,
        "expected_m5_audit_snapshots": 10,
        "audit_snapshots_with_m5_confirmation": 10,
        "unresolved_audit_snapshots": 0,
        "audit_snapshots_in_evaluation_window": 10,
    }
    value_report["coverage_window_counts"][key] = value
    with pytest.raises(ValueError, match=message):
        build_entry(value_report)

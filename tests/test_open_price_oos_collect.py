import json
from pathlib import Path

import pandas as pd
import pytest

import open_price_oos_collect as collect
from open_price_oos_coverage import SYMBOLS
from open_price_oos_ledger import verify_ledger


def _valid_progress(now_utc):
    stamp = pd.Timestamp(now_utc).tz_convert("UTC")
    return {
        "protocol": "CISD Open Price Engine Phase 6",
        "report_type": "collection_progress_only",
        "generated_at_utc": stamp.isoformat(),
        "evaluation_window_utc": {
            "start_inclusive": "2026-12-20T00:00:00+00:00",
            "end_exclusive": "2027-03-20T00:00:00+00:00",
            "ohlc_required_through": "2027-03-20T02:00:00+00:00",
        },
        "collection_status": "COLLECTING",
        "calendar_window_progress_pct": 4.2,
        "readiness_blockers": ["EVALUATION_WINDOW_NOT_ELAPSED"],
        "audit_snapshots_seen": 3,
        "complete_audit_snapshots": 3,
        "incomplete_audit_snapshots": 0,
        "latest_audit_timestamp_by_symbol_utc": {
            symbol: "2026-12-23T19:25:00+00:00" for symbol in SYMBOLS
        },
        "pre_fvg_events_by_symbol_direction": {
            symbol: {"LONG": 1, "SHORT": 0} for symbol in SYMBOLS
        },
        "m5_timestamp_coverage_by_symbol": {
            symbol: {
                "rows": 100,
                "latest_timestamp_utc": "2026-12-23T19:25:00+00:00",
                "tail_complete": False,
            }
            for symbol in SYMBOLS
        },
        "coverage_window_counts": {"incomplete_12_bar_windows": 0},
        "outcome_values_read": False,
        "evaluator_authorized": False,
    }


def _inputs(tmp_path):
    audits = [tmp_path / f"audit_part{i}.log" for i in range(1, 4)]
    for i, path in enumerate(audits):
        path.write_text(f"raw audit metadata part {i}\n", encoding="utf-8")
    data = {}
    for symbol in SYMBOLS:
        path = tmp_path / f"{symbol}_M5.csv"
        path.write_text("timestamp,open,high,low,close\n2026-12-23T19:25:00Z,1,2,0,1\n",
                        encoding="utf-8")
        data[symbol] = path
    return audits, data


def _patch_collection(monkeypatch, now_values=None):
    calls = {"timestamp_loader": 0, "parser": 0}
    index = pd.date_range("2026-12-23T19:20:00Z", periods=2, freq="5min")
    def load_timestamps(path, broker_gmt_offset=None):
        calls["timestamp_loader"] += 1
        return pd.DataFrame(index=index)
    def parse_logs(paths):
        calls["parser"] += 1
        return ([{"symbol": "EURUSD", "asof_utc": "2026.12.23T19:25",
                  "_tag_fields": {}}], 1)
    def build_report(audit, seen, m5_data, *, now_utc=None):
        return _valid_progress(now_utc or pd.Timestamp("2026-12-23T20:00:00Z"))
    monkeypatch.setattr(collect, "load_m5_timestamps", load_timestamps)
    monkeypatch.setattr(collect, "parse_audit_logs", parse_logs)
    monkeypatch.setattr(collect, "build_progress_report", build_report)
    return calls


def test_collection_cycle_writes_progress_and_appends_verified_ledger(tmp_path, monkeypatch):
    audits, data = _inputs(tmp_path)
    calls = _patch_collection(monkeypatch)
    progress = tmp_path / "progress.json"
    ledger = tmp_path / "collection.jsonl"

    result = collect.run_collection_cycle(
        audit_logs=audits,
        data_files=data,
        progress_path=progress,
        ledger_path=ledger,
        now_utc=pd.Timestamp("2026-12-23T20:00:00Z"),
    )

    saved = json.loads(progress.read_text(encoding="utf-8"))
    assert saved["outcome_values_read"] is False
    assert saved["evaluator_authorized"] is False
    assert saved["collection_cycle"]["timestamp_only_m5_read"] is True
    assert set(saved["input_sha256"]["m5_data"]) == {f"{s}:M5" for s in SYMBOLS}
    assert len(saved["input_sha256"]["audit_logs"]) == 3
    assert result["ledger"]["appended"] is True
    assert result["ledger_entries_before"] == 0
    assert result["ledger_entries_after"] == 1
    assert verify_ledger(ledger)["integrity_pass"] is True
    assert calls == {"timestamp_loader": 3, "parser": 1}


def test_collection_cycle_is_idempotent_for_identical_input_hashes(tmp_path, monkeypatch):
    audits, data = _inputs(tmp_path)
    _patch_collection(monkeypatch)
    progress = tmp_path / "progress.json"
    ledger = tmp_path / "collection.jsonl"

    first = collect.run_collection_cycle(
        audit_logs=audits, data_files=data, progress_path=progress,
        ledger_path=ledger, now_utc=pd.Timestamp("2026-12-23T20:00:00Z"),
    )
    second = collect.run_collection_cycle(
        audit_logs=audits, data_files=data, progress_path=progress,
        ledger_path=ledger, now_utc=pd.Timestamp("2026-12-23T20:05:00Z"),
    )

    assert first["ledger"]["appended"] is True
    assert second["ledger"]["appended"] is False
    assert second["ledger_entries_after"] == 1
    assert verify_ledger(ledger)["entries"] == 1


def test_collection_cycle_rejects_missing_symbol_data_before_writing(tmp_path, monkeypatch):
    audits, data = _inputs(tmp_path)
    _patch_collection(monkeypatch)
    progress = tmp_path / "progress.json"
    with pytest.raises(ValueError, match="exactly one M5 CSV"):
        collect.run_collection_cycle(
            audit_logs=audits, data_files={"EURUSD": data["EURUSD"]},
            progress_path=progress, ledger_path=tmp_path / "ledger.jsonl",
        )
    assert not progress.exists()


def test_collection_cycle_never_overwrites_raw_input_evidence(tmp_path, monkeypatch):
    audits, data = _inputs(tmp_path)
    _patch_collection(monkeypatch)
    with pytest.raises(ValueError, match="must not overwrite input evidence"):
        collect.run_collection_cycle(
            audit_logs=audits, data_files=data,
            progress_path=audits[0], ledger_path=tmp_path / "ledger.jsonl",
        )
    assert audits[0].read_text(encoding="utf-8").startswith("raw audit")


def test_collection_cycle_rejects_duplicate_audit_paths(tmp_path, monkeypatch):
    audits, data = _inputs(tmp_path)
    _patch_collection(monkeypatch)
    with pytest.raises(ValueError, match="duplicate audit-log"):
        collect.run_collection_cycle(
            audit_logs=[audits[0], audits[0], audits[2]], data_files=data,
            progress_path=tmp_path / "progress.json",
            ledger_path=tmp_path / "ledger.jsonl",
        )


@pytest.mark.parametrize("spec", [
    "EURUSD:D1=file.csv",
    "INVALID:M5=file.csv",
    "EURUSD:M5=",
    "EURUSDfile.csv",
])
def test_data_spec_parser_rejects_invalid_assignments(spec):
    with pytest.raises(ValueError):
        collect._parse_data_spec(spec)


def test_data_spec_parser_normalizes_symbol_and_path():
    symbol, path = collect._parse_data_spec("eurusd:m5=quotes.csv")
    assert symbol == "EURUSD"
    assert path == Path("quotes.csv")



def test_collection_cycle_does_not_replace_progress_when_m5_tail_regresses(tmp_path, monkeypatch):
    audits, data = _inputs(tmp_path)
    _patch_collection(monkeypatch)
    progress = tmp_path / "progress.json"
    ledger = tmp_path / "collection.jsonl"
    collect.run_collection_cycle(
        audit_logs=audits, data_files=data, progress_path=progress,
        ledger_path=ledger, now_utc=pd.Timestamp("2026-12-23T20:00:00Z"),
    )
    previous_progress = progress.read_bytes()

    def regressed_report(audit, seen, m5_data, *, now_utc=None):
        report = _valid_progress(now_utc)
        for symbol in SYMBOLS:
            report["m5_timestamp_coverage_by_symbol"][symbol]["latest_timestamp_utc"] = (
                "2026-12-22T23:55:00+00:00"
            )
        return report

    monkeypatch.setattr(collect, "build_progress_report", regressed_report)
    with pytest.raises(ValueError, match="M5 tail regressed"):
        collect.run_collection_cycle(
            audit_logs=audits, data_files=data, progress_path=progress,
            ledger_path=ledger, now_utc=pd.Timestamp("2026-12-23T20:05:00Z"),
        )
    assert progress.read_bytes() == previous_progress
    assert verify_ledger(ledger)["entries"] == 1


def test_collection_cycle_rejects_reusing_one_m5_file_for_multiple_symbols(tmp_path, monkeypatch):
    audits, data = _inputs(tmp_path)
    _patch_collection(monkeypatch)
    data["XAUUSD"] = data["EURUSD"]
    with pytest.raises(ValueError, match="distinct M5 CSV"):
        collect.run_collection_cycle(
            audit_logs=audits, data_files=data,
            progress_path=tmp_path / "progress.json",
            ledger_path=tmp_path / "ledger.jsonl",
        )



def test_collection_cycle_rejects_duplicate_audit_log_contents(tmp_path, monkeypatch):
    audits, data = _inputs(tmp_path)
    audits[1].write_bytes(audits[0].read_bytes())
    _patch_collection(monkeypatch)
    with pytest.raises(ValueError, match="distinct contents"):
        collect.run_collection_cycle(
            audit_logs=audits, data_files=data,
            progress_path=tmp_path / "progress.json",
            ledger_path=tmp_path / "ledger.jsonl",
        )



def test_collection_cycle_accepts_single_combined_audit_log(tmp_path, monkeypatch):
    audits, data = _inputs(tmp_path)
    _patch_collection(monkeypatch)
    result = collect.run_collection_cycle(
        audit_logs=[audits[0]], data_files=data,
        progress_path=tmp_path / "progress.json",
        ledger_path=tmp_path / "ledger.jsonl",
        now_utc=pd.Timestamp("2026-12-23T20:00:00Z"),
    )
    assert result["ledger"]["appended"] is True
    assert result["ledger_entries_after"] == 1



def test_idempotent_collection_preserves_existing_progress_snapshot(tmp_path, monkeypatch):
    audits, data = _inputs(tmp_path)
    _patch_collection(monkeypatch)
    progress = tmp_path / "progress.json"
    ledger = tmp_path / "collection.jsonl"
    timestamp = pd.Timestamp("2026-12-23T20:00:00Z")
    collect.run_collection_cycle(
        audit_logs=audits, data_files=data, progress_path=progress,
        ledger_path=ledger, now_utc=timestamp,
    )
    original_progress = progress.read_bytes()
    result = collect.run_collection_cycle(
        audit_logs=audits, data_files=data, progress_path=progress,
        ledger_path=ledger, now_utc=timestamp,
    )
    assert result["ledger"]["appended"] is False
    assert progress.read_bytes() == original_progress
    assert verify_ledger(ledger)["entries"] == 1


def test_collection_append_failure_preserves_last_good_progress(tmp_path, monkeypatch):
    audits, data = _inputs(tmp_path)
    _patch_collection(monkeypatch)
    progress = tmp_path / "progress.json"
    ledger = tmp_path / "collection.jsonl"
    collect.run_collection_cycle(
        audit_logs=audits, data_files=data, progress_path=progress,
        ledger_path=ledger, now_utc=pd.Timestamp("2026-12-23T20:00:00Z"),
    )
    original_progress = progress.read_bytes()
    audits[0].write_text("changed audit evidence\n", encoding="utf-8")

    def fail_append(*args, **kwargs):
        raise OSError("simulated ledger write failure")

    monkeypatch.setattr(collect, "append_progress", fail_append)
    with pytest.raises(OSError, match="simulated ledger write failure"):
        collect.run_collection_cycle(
            audit_logs=audits, data_files=data, progress_path=progress,
            ledger_path=ledger, now_utc=pd.Timestamp("2026-12-23T20:05:00Z"),
        )
    assert progress.read_bytes() == original_progress
    assert verify_ledger(ledger)["entries"] == 1
    assert not list(tmp_path.glob(".progress.json.*.tmp"))


def test_collection_discards_snapshot_if_input_changes_during_parse(tmp_path, monkeypatch):
    audits, data = _inputs(tmp_path)
    _patch_collection(monkeypatch)

    def mutate_during_parse(paths):
        result = ([{"symbol": "EURUSD", "asof_utc": "2026.12.23T19:25",
                    "_tag_fields": {}}], 1)
        paths[0].write_text("mutated during parse\n", encoding="utf-8")
        return result

    monkeypatch.setattr(collect, "parse_audit_logs", mutate_during_parse)
    progress = tmp_path / "progress.json"
    ledger = tmp_path / "collection.jsonl"
    with pytest.raises(RuntimeError, match="input evidence changed during collection"):
        collect.run_collection_cycle(
            audit_logs=audits, data_files=data, progress_path=progress,
            ledger_path=ledger, now_utc=pd.Timestamp("2026-12-23T20:00:00Z"),
        )
    assert not progress.exists()
    assert not ledger.exists()



def test_collection_rejects_audit_logs_without_parseable_snapshots(tmp_path, monkeypatch):
    audits, data = _inputs(tmp_path)
    _patch_collection(monkeypatch)

    def no_snapshots(paths):
        return [], 0

    monkeypatch.setattr(collect, "parse_audit_logs", no_snapshots)
    progress = tmp_path / "progress.json"
    ledger = tmp_path / "collection.jsonl"
    with pytest.raises(ValueError, match="no parseable Open Price audit snapshots"):
        collect.run_collection_cycle(
            audit_logs=audits, data_files=data, progress_path=progress,
            ledger_path=ledger, now_utc=pd.Timestamp("2026-12-23T20:00:00Z"),
        )
    assert not progress.exists()
    assert not ledger.exists()


def test_collection_rejects_same_progress_and_ledger_path(tmp_path, monkeypatch):
    audits, data = _inputs(tmp_path)
    _patch_collection(monkeypatch)
    output = tmp_path / "same-output.json"
    with pytest.raises(ValueError, match="different paths"):
        collect.run_collection_cycle(
            audit_logs=audits, data_files=data, progress_path=output,
            ledger_path=output,
        )
    assert not output.exists()

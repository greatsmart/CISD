#!/usr/bin/env python3
"""Fail-closed readiness gate for the frozen CISD Open Price OOS evaluation.

Reads only evidence metadata, parity summaries, coverage metadata, and OHLC
timestamps. It never reads forward-return or event-study outcome columns and
never invokes the OOS evaluator.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

import pandas as pd

from open_price_oos_verify import verify_manifest
from open_price_oos_ledger import verify_ledger

START = pd.Timestamp("2026-12-20T00:00:00Z")
END_EXCLUSIVE = pd.Timestamp("2027-03-20T00:00:00Z")
OHLC_REQUIRED_THROUGH = pd.Timestamp("2027-03-20T02:00:00Z")
SYMBOLS = ("EURUSD", "XAUUSD", "BTCUSD")
TIMEFRAMES = ("M5", "D1", "W1")
REQUIRED_PYTHON = {
    "open_price_engine.py",
    "open_price_parity.py",
    "open_price_event_study.py",
    "open_price_oos_evaluation.py",
    "open_price_oos_coverage.py",
    "open_price_oos_manifest.py",
    "open_price_oos_verify.py",
    "open_price_oos_preflight.py",
    "open_price_oos_result_verify.py",
    "open_price_oos_ledger.py",
    "open_price_oos_collect.py",
}


def _read_json(path: Path, label: str) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"{label} cannot be read as JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must contain a JSON object")
    return value


def _timestamp_column(path: Path, broker_gmt_offset: int | None) -> pd.Timestamp:
    header = pd.read_csv(path, nrows=0)
    lookup = {str(col).lower(): col for col in header.columns}
    column = next((lookup[k] for k in ("timestamp", "time", "date", "datetime")
                   if k in lookup), None)
    if column is None:
        raise ValueError(f"{path}: missing timestamp/time/date/datetime column")
    values = pd.read_csv(path, usecols=[column])[column]
    if values.empty:
        raise ValueError(f"{path}: no timestamp rows")
    parsed = pd.to_datetime(values, errors="raise")
    if parsed.dt.tz is None:
        parsed = parsed.dt.tz_localize("UTC") if broker_gmt_offset is None else (
            parsed.dt.tz_localize("UTC") - pd.Timedelta(hours=broker_gmt_offset)
        )
    else:
        parsed = parsed.dt.tz_convert("UTC")
    return pd.Timestamp(parsed.max())


def evaluate_preflight(*, manifest_path: Path, integrity_path: Path,
                       coverage_path: Path, parity_path: Path,
                       ledger_path: Path,
                       now_utc: pd.Timestamp | None = None,
                       broker_gmt_offset: int | None = None) -> dict:
    manifest = _read_json(manifest_path, "evidence manifest")
    integrity = _read_json(integrity_path, "integrity report")
    coverage = _read_json(coverage_path, "coverage report")
    parity = _read_json(parity_path, "parity report")
    now = pd.Timestamp.now(tz="UTC") if now_utc is None else pd.Timestamp(now_utc)
    now = now.tz_localize("UTC") if now.tzinfo is None else now.tz_convert("UTC")

    checks: list[dict] = []

    def check(name: str, passed: bool, detail: str) -> None:
        checks.append({"check": name, "passed": bool(passed), "detail": detail})

    protocol = manifest.get("protocol", {})
    window = protocol.get("evaluation_window_utc", {})
    check("manifest_schema", manifest.get("manifest_schema") == "cisd-open-price-oos-evidence-v1",
          str(manifest.get("manifest_schema")))
    check("frozen_evaluation_window",
          window.get("start") == START.strftime("%Y-%m-%dT%H:%M:%SZ")
          and window.get("end") == "2027-03-19T23:59:59Z"
          and window.get("ohlc_required_through") == OHLC_REQUIRED_THROUGH.strftime("%Y-%m-%dT%H:%M:%SZ"),
          json.dumps(window, sort_keys=True))
    python_sources = set(manifest.get("sources", {}).get("python", {}))
    check("frozen_source_set", REQUIRED_PYTHON.issubset(python_sources),
          f"required={sorted(REQUIRED_PYTHON)}, present={sorted(python_sources)}")
    revisions = manifest.get("revisions", {})
    check("source_revisions_pinned",
          bool(re.fullmatch(r"[0-9a-fA-F]{40}", str(revisions.get("ea_commit", ""))))
          and bool(re.fullmatch(r"[0-9a-fA-F]{40}", str(revisions.get("python_commit", "")))),
          json.dumps(revisions, sort_keys=True))
    runtime = manifest.get("runtime_environment", {})
    runtime_packages = runtime.get("packages", {}) if isinstance(runtime, dict) else {}
    runtime_ok = (
        isinstance(runtime, dict)
        and bool(runtime.get("python_version"))
        and bool(runtime.get("python_implementation"))
        and bool(runtime.get("platform"))
        and isinstance(runtime_packages, dict)
        and bool(runtime_packages.get("numpy"))
        and bool(runtime_packages.get("pandas"))
        and isinstance(runtime.get("zoneinfo_tzpath"), list)
    )
    check("runtime_environment_pinned", runtime_ok,
          json.dumps(runtime, sort_keys=True))
    ea_artifacts = manifest.get("ea_artifacts", {})
    compiled_ea_ok = (
        isinstance(ea_artifacts, dict)
        and isinstance(ea_artifacts.get("binary"), dict)
        and str(ea_artifacts["binary"].get("path", "")).lower().endswith(".ex5")
        and isinstance(ea_artifacts.get("compile_report"), dict)
        and bool(ea_artifacts["compile_report"].get("sha256"))
    )
    check("compiled_ea_artifacts_pinned", compiled_ea_ok,
          json.dumps(ea_artifacts, sort_keys=True))
    audit_records = manifest.get("audit_logs", [])
    check("audit_log_manifest_complete",
          isinstance(audit_records, list) and len(audit_records) >= 3
          and len({item.get("sha256") for item in audit_records if isinstance(item, dict)}) == len(audit_records),
          f"distinct_hashed_logs={len(audit_records)}")
    environment = manifest.get("tester_environment", {})
    metadata_ok = all(bool(environment.get(k)) for k in
                      ("tester_build", "broker", "account_server", "tester_period", "test_model"))
    metadata_ok = metadata_ok and (
        environment.get("tester_period")
            == "2026-12-20T00:00:00Z/2027-03-19T23:59:59Z"
        and str(environment.get("test_model", "")).strip().casefold()
            == "every tick based on real ticks"
    )
    check("tester_metadata_present", metadata_ok,
          "tester build, broker, server, frozen date range and real-tick model must be populated")
    integrity_manifest = integrity.get("manifest")
    integrity_bound = bool(integrity_manifest) and (
        Path(integrity_manifest).expanduser().resolve() == manifest_path.expanduser().resolve()
    )
    try:
        integrity_recheck = verify_manifest(manifest_path)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        integrity_recheck = {"integrity_pass": False, "files_checked": 0,
                             "files_verified": 0, "failures": ["RECHECK_FAILED"]}
    integrity_matches_recheck = (
        integrity_recheck.get("integrity_pass") is True
        and integrity.get("files_checked") == integrity_recheck.get("files_checked")
        and integrity.get("files_verified") == integrity_recheck.get("files_verified")
        and integrity.get("failures") == integrity_recheck.get("failures")
    )
    check("manifest_integrity", integrity.get("integrity_pass") is True
          and not integrity.get("failures")
          and isinstance(integrity.get("files_verified"), int)
          and integrity.get("files_verified", 0) > 0
          and integrity.get("files_checked") == integrity.get("files_verified")
          and integrity_bound and integrity_matches_recheck,
          f"verified={integrity.get('files_verified')}/{integrity.get('files_checked')}, "
          f"manifest_bound={integrity_bound}, failures={len(integrity.get('failures', []))}")

    data_records = manifest.get("ohlc_data", {})
    expected_keys = {f"{s}:{tf}" for s in SYMBOLS for tf in TIMEFRAMES}
    check("ohlc_matrix_complete", set(data_records) == expected_keys,
          f"found={len(data_records)} expected={len(expected_keys)}")
    tails = {}
    for symbol in SYMBOLS:
        record = data_records.get(f"{symbol}:M5")
        if not isinstance(record, dict) or not record.get("path"):
            tails[symbol] = None
            continue
        try:
            tails[symbol] = _timestamp_column(Path(record["path"]), broker_gmt_offset)
        except (OSError, ValueError, KeyError, TypeError, pd.errors.ParserError) as exc:
            tails[symbol] = None
            check(f"{symbol}_m5_timestamp_readable", False, str(exc))
    for symbol in SYMBOLS:
        tail = tails.get(symbol)
        if tail is not None:
            check(f"{symbol}_m5_tail",
                  tail >= OHLC_REQUIRED_THROUGH,
                  f"latest_utc={tail.isoformat()}, required_at_least={OHLC_REQUIRED_THROUGH.isoformat()}")
    tails_ok = all(tails.get(s) is not None and tails[s] >= OHLC_REQUIRED_THROUGH
                   for s in SYMBOLS)
    check("evaluation_window_elapsed", now >= END_EXCLUSIVE,
          f"now_utc={now.isoformat()}, end_exclusive={END_EXCLUSIVE.isoformat()}")
    check("ohlc_tail_complete", tails_ok,
          "All three M5 exports must reach at least 2027-03-20 02:00 UTC")

    def _positive_int(value) -> bool:
        return isinstance(value, int) and not isinstance(value, bool) and value > 0

    def _nonnegative_int(value) -> bool:
        return isinstance(value, int) and not isinstance(value, bool) and value >= 0

    def _zero_int(value) -> bool:
        return isinstance(value, int) and not isinstance(value, bool) and value == 0

    def _nonnegative_int(value) -> bool:
        return isinstance(value, int) and not isinstance(value, bool) and value >= 0

    parity_complete = (
        _positive_int(parity.get("audit_snapshots_seen"))
        and _nonnegative_int(parity.get("audit_snapshots_complete"))
        and parity.get("audit_snapshots_complete") == parity.get("audit_snapshots_seen")
        and _positive_int(parity.get("comparisons"))
        and _nonnegative_int(parity.get("matches"))
        and parity.get("matches") == parity.get("comparisons")
        and _zero_int(parity.get("mismatches"))
    )
    audit_snapshots_by_symbol = parity.get("audit_snapshot_counts_by_symbol", {})
    derived_snapshots_by_symbol = parity.get("derived_snapshot_counts_by_symbol", {})
    snapshot_records_complete = (
        _positive_int(parity.get("derived_snapshots_complete"))
        and _positive_int(parity.get("event_snapshots_complete"))
        and parity.get("derived_snapshots_complete") == parity.get("audit_snapshots_complete")
        and parity.get("event_snapshots_complete") == parity.get("audit_snapshots_complete")
        and isinstance(audit_snapshots_by_symbol, dict)
        and set(audit_snapshots_by_symbol) == set(SYMBOLS)
        and all(_positive_int(value)
                for value in audit_snapshots_by_symbol.values())
        and isinstance(derived_snapshots_by_symbol, dict)
        and set(derived_snapshots_by_symbol) == set(SYMBOLS)
        and sum(audit_snapshots_by_symbol.values()) == parity.get("audit_snapshots_complete")
        and all(
            isinstance(derived_snapshots_by_symbol.get(symbol), dict)
            and _positive_int(derived_snapshots_by_symbol[symbol].get("derived_snapshots"))
            and _positive_int(derived_snapshots_by_symbol[symbol].get("event_snapshots"))
            and derived_snapshots_by_symbol[symbol].get("derived_snapshots")
                == audit_snapshots_by_symbol.get(symbol)
            and derived_snapshots_by_symbol[symbol].get("event_snapshots")
                == audit_snapshots_by_symbol.get(symbol)
            for symbol in SYMBOLS
        )
    )
    per_symbol = parity.get("comparisons_by_symbol", {})
    per_symbol_complete = (
        isinstance(per_symbol, dict)
        and set(per_symbol) == set(SYMBOLS)
        and all(
            isinstance(per_symbol.get(symbol), dict)
            and _positive_int(per_symbol[symbol].get("raw_comparisons"))
            and _positive_int(per_symbol[symbol].get("derived_comparisons"))
            and _zero_int(per_symbol[symbol].get("raw_mismatches"))
            and _zero_int(per_symbol[symbol].get("derived_mismatches"))
            for symbol in SYMBOLS
        )
    )
    per_symbol_totals_match = per_symbol_complete and (
        sum(item["raw_comparisons"] for item in per_symbol.values())
            == parity.get("raw_comparisons")
        and sum(item["derived_comparisons"] for item in per_symbol.values())
            == parity.get("derived_comparisons")
        and sum(item["raw_mismatches"] for item in per_symbol.values())
            == parity.get("raw_mismatches")
        and sum(item["derived_mismatches"] for item in per_symbol.values())
            == parity.get("derived_mismatches")
    )
    parity_complete = parity_complete and snapshot_records_complete and per_symbol_complete and per_symbol_totals_match and (
        _positive_int(parity.get("raw_comparisons"))
        and _positive_int(parity.get("derived_comparisons"))
        and _zero_int(parity.get("raw_mismatches"))
        and _zero_int(parity.get("derived_mismatches"))
        and parity.get("raw_comparisons", 0) + parity.get("derived_comparisons", 0)
            == parity.get("comparisons")
    )
    check("raw_and_derived_parity",
          parity_complete,
          f"snapshots={parity.get('audit_snapshots_complete')}/{parity.get('audit_snapshots_seen')}, "
          f"raw={parity.get('raw_comparisons')} comparisons/{parity.get('raw_mismatches')} mismatches, "
          f"derived={parity.get('derived_comparisons')} comparisons/{parity.get('derived_mismatches')} mismatches, "
          f"per_symbol={json.dumps(per_symbol, sort_keys=True)}, "
          f"derived_snapshots={parity.get('derived_snapshots_complete')}/"
          f"{parity.get('audit_snapshots_complete')}, "
          f"event_snapshots={parity.get('event_snapshots_complete')}/"
          f"{parity.get('audit_snapshots_complete')}")

    # Re-open both parity artifacts from the exact run. A self-consistent JSON
    # summary is not enough: the CSV bytes and their row-level counts must agree.
    parity_artifacts_ok = False
    parity_artifact_detail = "parity output paths, hashes or CSV contents are invalid"
    try:
        output_path = Path(parity["output"]).expanduser().resolve(strict=True)
        mismatch_path = Path(parity["mismatch_output"]).expanduser().resolve(strict=True)
        output_hashes = parity["output_sha256"]
        if not isinstance(output_hashes, dict) or set(output_hashes) != {"parity_csv", "mismatch_csv"}:
            raise ValueError("parity summary must bind exactly the full and mismatch-only CSV hashes")
        expected_full_hash = output_hashes["parity_csv"]
        expected_mismatch_hash = output_hashes["mismatch_csv"]
        source_paths = {
            Path(item["path"]).expanduser().resolve()
            for item in audit_records
            if isinstance(item, dict) and item.get("path")
        } | {
            Path(record["path"]).expanduser().resolve()
            for record in data_records.values()
            if isinstance(record, dict) and record.get("path")
        }
        if not (
            re.fullmatch(r"[0-9a-fA-F]{64}", str(expected_full_hash))
            and re.fullmatch(r"[0-9a-fA-F]{64}", str(expected_mismatch_hash))
            and output_path != mismatch_path
            and output_path not in source_paths
            and mismatch_path not in source_paths
        ):
            raise ValueError("invalid parity artifact hash or output path collision with source evidence")
        actual_full_hash = hashlib.sha256(output_path.read_bytes()).hexdigest()
        actual_mismatch_hash = hashlib.sha256(mismatch_path.read_bytes()).hexdigest()
        if actual_full_hash != expected_full_hash or actual_mismatch_hash != expected_mismatch_hash:
            raise ValueError("parity CSV SHA-256 differs from the parity summary")
        required_columns = {"symbol", "field", "match"}
        full_rows = 0
        full_mismatches = 0
        full_fields: dict[str, int] = {}
        full_symbols: dict[str, int] = {}
        for chunk in pd.read_csv(output_path, chunksize=100_000):
            if not required_columns.issubset(chunk.columns):
                raise ValueError("full parity CSV is missing symbol/field/match columns")
            if chunk.empty:
                continue
            normalized_flags = chunk["match"].astype(str).str.strip().str.casefold()
            if not normalized_flags.isin({"true", "false", "1", "0"}).all():
                raise ValueError("full parity CSV contains an invalid match flag")
            if chunk[["symbol", "field"]].isna().any().any():
                raise ValueError("full parity CSV contains blank symbol or field values")
            flags = normalized_flags.isin({"true", "1"})
            full_rows += len(chunk)
            failed = chunk.loc[~flags]
            full_mismatches += len(failed)
            for key, count in failed["field"].value_counts(dropna=False).items():
                full_fields[str(key)] = full_fields.get(str(key), 0) + int(count)
            for key, count in failed["symbol"].value_counts(dropna=False).items():
                full_symbols[str(key)] = full_symbols.get(str(key), 0) + int(count)
        mismatch_frame = pd.read_csv(mismatch_path)
        if not required_columns.issubset(mismatch_frame.columns):
            raise ValueError("mismatch-only CSV is missing symbol/field/match columns")
        mismatch_normalized_flags = mismatch_frame["match"].astype(str).str.strip().str.casefold()
        if not mismatch_normalized_flags.isin({"true", "false", "1", "0"}).all():
            raise ValueError("mismatch-only CSV contains an invalid match flag")
        if mismatch_frame[["symbol", "field"]].isna().any().any():
            raise ValueError("mismatch-only CSV contains blank symbol or field values")
        mismatch_flags = mismatch_normalized_flags.isin({"true", "1"})
        if bool(mismatch_flags.any()):
            raise ValueError("mismatch-only CSV contains a passing comparison")
        mismatch_fields = {
            str(key): int(value)
            for key, value in mismatch_frame["field"].value_counts(dropna=False).items()
        }
        mismatch_symbols = {
            str(key): int(value)
            for key, value in mismatch_frame["symbol"].value_counts(dropna=False).items()
        }
        parity_artifacts_ok = (
            full_rows == parity.get("comparisons")
            and full_mismatches == parity.get("mismatches")
            and len(mismatch_frame) == parity.get("mismatch_rows")
            and full_mismatches == len(mismatch_frame)
            and full_fields == parity.get("mismatches_by_field")
            and full_symbols == parity.get("mismatches_by_symbol")
            and mismatch_fields == parity.get("mismatches_by_field")
            and mismatch_symbols == parity.get("mismatches_by_symbol")
            and full_mismatches == 0
        )
        parity_artifact_detail = (
            f"full_rows={full_rows}/{parity.get('comparisons')}, "
            f"full_mismatches={full_mismatches}, mismatch_rows={len(mismatch_frame)}, "
            f"hashes_match={actual_full_hash == expected_full_hash and actual_mismatch_hash == expected_mismatch_hash}"
        )
    except (OSError, ValueError, KeyError, TypeError, pd.errors.ParserError) as exc:
        parity_artifact_detail = str(exc)
    check("parity_artifacts_integrity", parity_artifacts_ok, parity_artifact_detail)


    manifest_log_hashes = {
        str(Path(item["path"]).expanduser().resolve()): item["sha256"]
        for item in audit_records if isinstance(item, dict) and item.get("path") and item.get("sha256")
    }
    manifest_m5_hashes = {
        f"{symbol}:M5": data_records.get(f"{symbol}:M5", {}).get("sha256")
        for symbol in SYMBOLS
    }

    ledger_ok = False
    ledger_summary = {"entries": 0, "last_entry_sha256": None}
    try:
        ledger_summary = verify_ledger(ledger_path)
        ledger_lines = [
            json.loads(line) for line in ledger_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        latest_entry = ledger_lines[-1] if ledger_lines else {}
        latest_m5 = latest_entry.get("m5_timestamp_coverage_by_symbol", {})
        expected_window = {
            "start_inclusive": START.isoformat(),
            "end_exclusive": END_EXCLUSIVE.isoformat(),
            "ohlc_required_through": OHLC_REQUIRED_THROUGH.isoformat(),
        }
        try:
            ledger_generated = pd.Timestamp(latest_entry.get("generated_at_utc"))
            ledger_generated = (
                ledger_generated.tz_localize("UTC")
                if ledger_generated.tzinfo is None else ledger_generated.tz_convert("UTC")
            )
        except (TypeError, ValueError):
            ledger_generated = pd.NaT
        latest_tails_match = all(
            isinstance(latest_m5.get(symbol), dict)
            and tails.get(symbol) is not None
            and pd.Timestamp(latest_m5[symbol].get("latest_timestamp_utc"))
                == tails[symbol]
            for symbol in SYMBOLS
        )
        ledger_coverage = latest_entry.get("coverage_window_counts", {})
        ledger_coverage_keys = (
            "complete_12_bar_windows", "incomplete_12_bar_windows",
            "complete_24_bar_windows", "incomplete_24_bar_windows",
            "events_with_confirmation_bar",
        )
        ledger_coverage_matches = (
            isinstance(ledger_coverage, dict)
            and all(
                isinstance(coverage.get(key), int)
                and not isinstance(coverage.get(key), bool)
                and ledger_coverage.get(key) == coverage.get(key)
                for key in ledger_coverage_keys
            )
        )
        ledger_snapshot_counts_match = (
            _positive_int(coverage.get("audit_snapshots_seen"))
            and _nonnegative_int(coverage.get("complete_audit_snapshots"))
            and latest_entry.get("audit_snapshots_seen") == coverage.get("audit_snapshots_seen")
            and latest_entry.get("complete_audit_snapshots") == coverage.get("complete_audit_snapshots")
            and latest_entry.get("incomplete_audit_snapshots")
                == coverage.get("audit_snapshots_seen", 0) - coverage.get("complete_audit_snapshots", 0)
        )
        ledger_ok = (
            ledger_summary.get("integrity_pass") is True
            and _positive_int(ledger_summary.get("entries"))
            and latest_entry.get("schema") == "cisd-open-price-oos-collection-ledger-v1"
            and latest_entry.get("entry_sha256") == ledger_summary.get("last_entry_sha256")
            and latest_entry.get("evaluator_authorized") is False
            and latest_entry.get("outcome_values_read") is False
            and latest_entry.get("collection_status") == "READY_FOR_FINAL_GATES"
            and latest_entry.get("readiness_blockers") == []
            and latest_entry.get("evaluation_window_utc") == expected_window
            and latest_entry.get("input_sha256", {}).get("audit_logs") == manifest_log_hashes
            and latest_entry.get("input_sha256", {}).get("m5_data") == manifest_m5_hashes
            and latest_tails_match
            and ledger_coverage_matches
            and ledger_snapshot_counts_match
            and not pd.isna(ledger_generated)
            and END_EXCLUSIVE <= ledger_generated <= now
        )
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        ledger_ok = False
    check("collection_ledger_integrity", ledger_ok,
          f"entries={ledger_summary.get('entries', 0)}, "
          f"chain_pass={ledger_summary.get('integrity_pass', False)}, "
          f"latest_hash={ledger_summary.get('last_entry_sha256')}, "
          "latest snapshot must be READY_FOR_FINAL_GATES and bind final hashes, tails, snapshot totals and coverage counters")

    coverage_inputs = coverage.get("input_sha256", {})
    parity_inputs = parity.get("input_sha256", {})
    coverage_binding_ok = (
        coverage_inputs.get("audit_logs") == manifest_log_hashes
        and coverage_inputs.get("m5_data") == manifest_m5_hashes
    )
    parity_ohlc = parity_inputs.get("ohlc_data", {})
    parity_binding_ok = (
        parity_inputs.get("audit_logs") == manifest_log_hashes
        and all(
            isinstance(record, dict) and parity_ohlc.get(key) == record.get("sha256")
            for key, record in data_records.items()
        )
        and set(parity_ohlc) == set(data_records)
    )
    check("coverage_input_hash_binding", coverage_binding_ok,
          "Coverage audit-log and M5 hashes must exactly match the custody manifest")
    check("parity_input_hash_binding", parity_binding_ok,
          "Parity audit-log and all nine OHLC hashes must exactly match the custody manifest")

    coverage_ok = (
        coverage.get("evaluation_window_start_utc") == START.isoformat()
        and coverage.get("evaluation_window_end_exclusive_utc") == END_EXCLUSIVE.isoformat()
        and coverage.get("primary_horizon_m5_bars") == 12
        and coverage.get("coverage_pass") is True
        and coverage.get("audit_snapshots_seen") == coverage.get("complete_audit_snapshots")
        and _positive_int(coverage.get("audit_snapshots_in_evaluation_window"))
        and _positive_int(coverage.get("audit_snapshots_with_m5_confirmation"))
        and coverage.get("audit_snapshots_with_m5_confirmation")
            == coverage.get("audit_snapshots_in_evaluation_window")
        and _zero_int(coverage.get("unresolved_events"))
        and _zero_int(coverage.get("unresolved_audit_snapshots"))
        and coverage.get("audit_snapshot_unresolved") == []
        and _zero_int(coverage.get("incomplete_12_bar_windows"))
        and _zero_int(coverage.get("incomplete_24_bar_windows"))
        and _positive_int(coverage.get("complete_24_bar_windows"))
        and _positive_int(coverage.get("pre_fvg_shadow_events_reconciled"))
        and _positive_int(coverage.get("events_with_confirmation_bar"))
        and coverage.get("pre_fvg_shadow_events_reconciled")
            == coverage.get("events_with_confirmation_bar")
        and _positive_int(coverage.get("complete_12_bar_windows"))
        and coverage.get("complete_12_bar_windows")
            == coverage.get("events_with_confirmation_bar")
        and _positive_int(coverage.get("complete_24_bar_windows"))
        and coverage.get("complete_24_bar_windows")
            == coverage.get("events_with_confirmation_bar")
    )
    check("raw_event_coverage",
          coverage_ok,
          f"events={coverage.get('pre_fvg_shadow_events_reconciled')}, "
          f"unresolved={coverage.get('unresolved_events')}, "
          f"incomplete_windows_12={coverage.get('incomplete_12_bar_windows')}, "
          f"incomplete_windows_24={coverage.get('incomplete_24_bar_windows')}, "
          f"audit_m5={coverage.get('audit_snapshots_with_m5_confirmation')}/"
          f"{coverage.get('audit_snapshots_in_evaluation_window')}, "
          f"snapshots={coverage.get('complete_audit_snapshots')}/{coverage.get('audit_snapshots_seen')}")

    passed = all(item["passed"] for item in checks)
    return {
        "protocol": "CISD Open Price Engine Phase 6",
        "preflight_pass": passed,
        "evaluator_may_run": passed,
        "checks_passed": sum(item["passed"] for item in checks),
        "checks_total": len(checks),
        "checks": checks,
        "evaluation_window_utc": {
            "start_inclusive": START.isoformat(),
            "end_exclusive": END_EXCLUSIVE.isoformat(),
            "ohlc_required_through": OHLC_REQUIRED_THROUGH.isoformat(),
        },
        "m5_latest_timestamps_utc": {
            symbol: value.isoformat() if value is not None else None
            for symbol, value in tails.items()
        },
        "evidence_bindings": {
            "manifest_path": str(manifest_path.expanduser().resolve()),
            "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
            "gate_reports": {
                "integrity": {
                    "path": str(integrity_path.expanduser().resolve()),
                    "sha256": hashlib.sha256(integrity_path.read_bytes()).hexdigest(),
                },
                "coverage": {
                    "path": str(coverage_path.expanduser().resolve()),
                    "sha256": hashlib.sha256(coverage_path.read_bytes()).hexdigest(),
                },
                "parity": {
                    "path": str(parity_path.expanduser().resolve()),
                    "sha256": hashlib.sha256(parity_path.read_bytes()).hexdigest(),
                },
            },
            "collection_ledger": {
                "path": str(ledger_path.expanduser().resolve()),
                "sha256": hashlib.sha256(ledger_path.read_bytes()).hexdigest() if ledger_path.is_file() else None,
                "entries": ledger_summary.get("entries", 0),
                "last_entry_sha256": ledger_summary.get("last_entry_sha256"),
            },
            "audit_logs": manifest_log_hashes,
            "ohlc_data": {
                key: record.get("sha256")
                for key, record in data_records.items()
                if isinstance(record, dict)
            },
            "ohlc_paths": {
                key: str(Path(record["path"]).expanduser().resolve())
                for key, record in data_records.items()
                if isinstance(record, dict) and record.get("path")
            },
        },
        "safety": "Metadata and timestamp gate only. No event-study outcomes were read and the evaluator was not run.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--integrity", required=True, type=Path,
                        help="JSON output from open_price_oos_verify.py")
    parser.add_argument("--coverage", required=True, type=Path,
                        help="JSON output from open_price_oos_coverage.py")
    parser.add_argument("--parity", required=True, type=Path,
                        help="JSON-captured summary from open_price_parity.py")
    parser.add_argument("--ledger", required=True, type=Path,
                        help="Verified outcome-blind OOS collection ledger JSONL")
    parser.add_argument("--broker-gmt-offset", type=int, default=None,
                        help="Broker UTC offset for naive CSV timestamps; omit if CSV timestamps are UTC")
    parser.add_argument("--output", type=Path, default=Path("open_price_oos_preflight.json"))
    args = parser.parse_args()
    try:
        result = evaluate_preflight(
            manifest_path=args.manifest, integrity_path=args.integrity,
            coverage_path=args.coverage, parity_path=args.parity,
            ledger_path=args.ledger, broker_gmt_offset=args.broker_gmt_offset,
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError, json.JSONDecodeError) as exc:
        parser.error(str(exc))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    if not result["preflight_pass"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

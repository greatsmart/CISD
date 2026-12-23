#!/usr/bin/env python3
"""Frozen Phase 6 primary out-of-sample Open Price event evaluation.

Consumes Phase 4 event-study detail CSV. It does not tune thresholds or alter
EA behaviour. Run only after the preregistered evaluation window is complete
and raw/derived parity has passed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

from open_price_oos_verify import verify_manifest
from open_price_oos_ledger import verify_ledger

START = pd.Timestamp("2026-12-20T00:00:00Z")
END = pd.Timestamp("2027-03-19T23:59:59Z")
SYMBOLS = ("EURUSD", "XAUUSD", "BTCUSD")
PRIMARY_LABELS = ("ALIGNED", "OPPOSED")
ALL_ALIGNMENT_LABELS = (
    "ALIGNED", "OPPOSED", "NON_DIRECTIONAL", "TRANSITIONING", "INSUFFICIENT"
)
HORIZON = 12
FROZEN_HORIZONS = (1, 3, 6, 12, 24)
REQUIRED_PREFLIGHT_CHECKS = {
    "manifest_schema", "frozen_evaluation_window", "frozen_source_set",
    "source_revisions_pinned", "runtime_environment_pinned", "compiled_ea_artifacts_pinned", "audit_log_manifest_complete",
    "tester_metadata_present", "manifest_integrity", "ohlc_matrix_complete",
    "EURUSD_m5_tail", "XAUUSD_m5_tail", "BTCUSD_m5_tail",
    "evaluation_window_elapsed", "ohlc_tail_complete", "raw_and_derived_parity",
    "coverage_input_hash_binding", "parity_input_hash_binding", "parity_artifacts_integrity", "raw_event_coverage",
    "collection_ledger_integrity",
}
BOOTSTRAP_SAMPLES = 5000
SEED = 20261223
REQUIRED = {"symbol", "event_time_utc", "direction", "alignment",
            "horizon_m5_bars", "directional_return_atr"}


def _non_overlapping(frame: pd.DataFrame) -> pd.DataFrame:
    """Greedy chronological 12-bar non-overlap, independently per symbol."""
    if frame.empty:
        return frame.copy()
    data = frame.copy()
    data["event_time_utc"] = pd.to_datetime(data["event_time_utc"], utc=True, errors="raise")
    selected = []
    for symbol, group in data.sort_values(
        ["symbol", "event_time_utc", "direction"]
    ).groupby("symbol", sort=True):
        next_allowed = None
        for idx, row in group.iterrows():
            start = row["event_time_utc"]
            if next_allowed is None or start >= next_allowed:
                selected.append(idx)
                next_allowed = start + pd.Timedelta(minutes=5 * HORIZON)
    return data.loc[selected].sort_values(
        ["symbol", "event_time_utc", "direction"]
    ).reset_index(drop=True)


def _effect(frame: pd.DataFrame) -> tuple[float, dict[str, float | None]]:
    effects: dict[str, float | None] = {}
    for symbol in SYMBOLS:
        cohort = frame[frame["symbol"] == symbol]
        aligned = cohort.loc[cohort["alignment"] == "ALIGNED", "directional_return_atr"]
        opposed = cohort.loc[cohort["alignment"] == "OPPOSED", "directional_return_atr"]
        if aligned.empty or opposed.empty:
            effects[symbol] = None
        else:
            effects[symbol] = float(aligned.mean() - opposed.mean())
    if any(value is None for value in effects.values()):
        return float("nan"), effects
    return float(np.mean(list(effects.values()))), effects


def _global_day_bootstrap(frame: pd.DataFrame, samples: int, seed: int):
    """Resample global UTC days, retaining all symbols/labels on each draw."""
    by_day = {
        day: group.drop(columns=["_utc_day"]).copy()
        for day, group in frame.groupby("_utc_day", sort=True)
    }
    days = sorted(by_day)
    if not days:
        return [], 0.0
    rng = np.random.default_rng(seed)
    estimates = []
    for _ in range(samples):
        chosen = rng.choice(days, size=len(days), replace=True)
        pieces = []
        for draw_idx, day in enumerate(chosen):
            chunk = by_day[day].copy()
            # Repeated sampled days represent repeated clusters, not duplicate IDs.
            chunk["_bootstrap_cluster"] = draw_idx
            pieces.append(chunk)
        replicate = pd.concat(pieces, ignore_index=True)
        estimate, _ = _effect(replicate)
        if np.isfinite(estimate):
            estimates.append(estimate)
    return estimates, 100.0 * len(estimates) / samples



def _validate_frozen_bootstrap(samples: int, seed: int) -> None:
    if samples != BOOTSTRAP_SAMPLES or seed != SEED:
        raise ValueError(
            f"frozen Phase 6 protocol requires {BOOTSTRAP_SAMPLES} bootstrap samples "
            f"and seed {SEED}"
        )


def build_oos_evaluation(detail: pd.DataFrame, bootstrap_samples=BOOTSTRAP_SAMPLES,
                         seed=SEED) -> tuple[dict, pd.DataFrame]:
    missing = REQUIRED.difference(detail.columns)
    if missing:
        raise ValueError(f"event detail is missing columns: {sorted(missing)}")
    if bootstrap_samples < 100:
        raise ValueError("bootstrap_samples must be at least 100")

    data = detail.copy()
    data["event_time_utc"] = pd.to_datetime(data["event_time_utc"], utc=True, errors="raise")
    data["horizon_m5_bars"] = pd.to_numeric(data["horizon_m5_bars"], errors="raise")
    data["directional_return_atr"] = pd.to_numeric(
        data["directional_return_atr"], errors="raise"
    )
    if data["event_time_utc"].isna().any():
        raise ValueError("event detail contains invalid event timestamps")
    if not data["symbol"].isin(SYMBOLS).all():
        raise ValueError("event detail contains symbols outside the frozen Phase 6 universe")
    if not data["alignment"].isin(ALL_ALIGNMENT_LABELS).all():
        raise ValueError("event detail contains an alignment label outside the frozen protocol")
    if not data["direction"].isin(("LONG", "SHORT")).all():
        raise ValueError("event detail must contain LONG or SHORT direction")
    if (data["horizon_m5_bars"] % 1 != 0).any() or not data["horizon_m5_bars"].isin(
        FROZEN_HORIZONS
    ).all():
        raise ValueError("event detail horizons must be the frozen M5 bar set")
    if data["directional_return_atr"].isna().any() or not np.isfinite(
        data["directional_return_atr"].to_numpy(dtype=float)
    ).all():
        raise ValueError("event detail contains missing or non-finite outcomes")
    if (data["event_time_utc"].dt.floor("5min") != data["event_time_utc"]).any():
        raise ValueError("event detail timestamps must align to the M5 grid")
    if data.duplicated(["symbol", "event_time_utc", "direction", "horizon_m5_bars"]).any():
        raise ValueError("duplicate symbol/time/direction/horizon event rows")
    data = data[
        data["alignment"].isin(PRIMARY_LABELS)
        & data["horizon_m5_bars"].eq(HORIZON)
        & data["event_time_utc"].between(START, END, inclusive="both")
    ].copy()
    data = _non_overlapping(data)
    data["_utc_day"] = data["event_time_utc"].dt.strftime("%Y-%m-%d")

    count_rows = []
    for symbol in SYMBOLS:
        for label in PRIMARY_LABELS:
            group = data[(data["symbol"] == symbol) & (data["alignment"] == label)]
            count_rows.append({
                "symbol": symbol, "alignment": label, "events": int(len(group)),
                "event_days": int(group["_utc_day"].nunique()),
                "mean_directional_return_atr": (
                    float(group["directional_return_atr"].mean()) if len(group) else None
                ),
            })
    counts = pd.DataFrame(count_rows)

    label_counts = data["alignment"].value_counts().to_dict()
    symbol_counts = {
        symbol: {
            label: int(len(data[(data["symbol"] == symbol) & (data["alignment"] == label)]))
            for label in PRIMARY_LABELS
        } for symbol in SYMBOLS
    }
    distinct_days = int(data["_utc_day"].nunique())
    observed_both = all(
        symbol_counts[symbol]["ALIGNED"] > 0 and symbol_counts[symbol]["OPPOSED"] > 0
        for symbol in SYMBOLS
    )
    effect, symbol_effects = _effect(data)
    bootstrap, valid_pct = _global_day_bootstrap(data, bootstrap_samples, seed)
    if bootstrap:
        low, high = np.quantile(bootstrap, [0.025, 0.975]).tolist()
    else:
        low = high = None

    minimums_met = (
        distinct_days >= 30
        and label_counts.get("ALIGNED", 0) >= 30
        and label_counts.get("OPPOSED", 0) >= 30
        and all(symbol_counts[s]["ALIGNED"] >= 10 and symbol_counts[s]["OPPOSED"] >= 10
                for s in SYMBOLS)
        and observed_both
        and valid_pct >= 95.0
    )
    positive_symbols = sum(value is not None and value > 0 for value in symbol_effects.values())
    supported = (
        minimums_met and np.isfinite(effect) and effect >= 0.10 and low is not None and low > 0
        and positive_symbols >= 2
    )
    classification = (
        "INSUFFICIENT DATA" if not minimums_met
        else "SUPPORTED IN THIS EVALUATION WINDOW" if supported
        else "NOT SUPPORTED"
    )

    report = {
        "protocol": "CISD Open Price Engine Phase 6",
        "protocol_version": "1.0",
        "evaluation_window_utc": {"start": START.isoformat(), "end": END.isoformat()},
        "primary_horizon_m5_bars": HORIZON,
        "selection": "greedy non-overlapping per symbol",
        "symbols": list(SYMBOLS),
        "primary_label_counts": {label: int(label_counts.get(label, 0)) for label in PRIMARY_LABELS},
        "symbol_label_counts": symbol_counts,
        "distinct_utc_event_days": distinct_days,
        "equal_weight_aligned_minus_opposed_atr": effect if np.isfinite(effect) else None,
        "symbol_effects_atr": symbol_effects,
        "positive_symbol_effects": int(positive_symbols),
        "bootstrap": {
            "method": "global UTC-day cluster percentile bootstrap",
            "samples_requested": int(bootstrap_samples),
            "valid_replicates": int(len(bootstrap)),
            "valid_replicates_pct": valid_pct,
            "seed": int(seed),
            "confidence_level": 0.95,
            "ci_low": low,
            "ci_high": high,
        },
        "minimum_evidence_met": bool(minimums_met),
        "classification": classification,
        "limitations": [
            "Pre-FVG event study, not executed-trade performance.",
            "Does not model fills, spread, commission, swap, slippage, stops, targets or order lifecycle.",
            "A supported result does not authorize a trading filter, strategy promotion, deployment or live trading.",
            "Independent replication and completed-trade validation remain mandatory."
        ],
    }
    return report, counts


def _positive_int(value) -> bool:
    return type(value) is int and value > 0


def _zero_int(value) -> bool:
    return type(value) is int and value == 0


def _parity_outputs_valid(report: dict, forbidden_paths=()) -> bool:
    """Verify hashes, row totals and mismatch extract without reading outcome data."""
    outputs = report.get("output_sha256", {})
    output_paths = {
        "parity_csv": report.get("output"),
        "mismatch_csv": report.get("mismatch_output"),
    }
    if not isinstance(outputs, dict) or set(outputs) != set(output_paths):
        return False
    resolved = []
    for key, raw_path in output_paths.items():
        if not isinstance(raw_path, str) or not raw_path.strip():
            return False
        path = Path(raw_path).expanduser()
        if not path.is_file() or not isinstance(outputs.get(key), str) or re.fullmatch(
            r"[0-9a-f]{64}", outputs[key]
        ) is None:
            return False
        try:
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            return False
        if actual != outputs[key]:
            return False
        resolved.append(path.resolve())
    if len(set(resolved)) != 2:
        return False
    try:
        forbidden = {Path(value).expanduser().resolve() for value in forbidden_paths if value}
    except (OSError, TypeError, ValueError):
        return False
    if forbidden.intersection(resolved):
        return False

    def parity_counts(path: Path, chunksize: int | None = None):
        fields: dict[str, int] = {}
        symbols: dict[str, int] = {}
        rows = 0
        count = 0
        chunks = pd.read_csv(path, chunksize=chunksize) if chunksize else [pd.read_csv(path)]
        for chunk in chunks:
            if not {"symbol", "field", "match"} <= set(chunk.columns):
                return None
            if chunk[["symbol", "field"]].isna().any().any():
                return None
            flags = chunk["match"].astype(str).str.strip().str.casefold()
            if not flags.isin({"true", "false", "1", "0"}).all():
                return None
            rows += len(chunk)
            failed = chunk.loc[~flags.isin({"true", "1"})]
            count += len(failed)
            for key, value in failed["field"].value_counts().items():
                fields[str(key)] = fields.get(str(key), 0) + int(value)
            for key, value in failed["symbol"].value_counts().items():
                symbols[str(key)] = symbols.get(str(key), 0) + int(value)
        return rows, count, dict(sorted(fields.items())), dict(sorted(symbols.items()))

    try:
        full_counts = parity_counts(resolved[0], chunksize=100_000)
        extract_counts = parity_counts(resolved[1])
    except (OSError, ValueError, pd.errors.ParserError):
        return False
    return (
        full_counts is not None
        and extract_counts is not None
        and full_counts[0] == report.get("comparisons")
        and full_counts[1:] == extract_counts[1:] == (
            report.get("mismatches"),
            report.get("mismatches_by_field"),
            report.get("mismatches_by_symbol"),
        )
        and extract_counts[0] == report.get("mismatch_rows")
        and report.get("mismatch_rows") == report.get("mismatches")
    )


def _require_passed_preflight(path: Path, now_utc=None) -> dict:
    now = pd.Timestamp.now(tz="UTC") if now_utc is None else pd.Timestamp(now_utc)
    now = now.tz_localize("UTC") if now.tzinfo is None else now.tz_convert("UTC")
    if now < pd.Timestamp("2027-03-20T00:00:00Z"):
        raise ValueError("OOS evaluation is blocked until the frozen evaluation window has fully elapsed")
    try:
        preflight = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"preflight report cannot be read: {exc}") from exc
    if not isinstance(preflight, dict):
        raise ValueError("preflight report must be a JSON object")
    expected_window = {
        "start_inclusive": "2026-12-20T00:00:00+00:00",
        "end_exclusive": "2027-03-20T00:00:00+00:00",
        "ohlc_required_through": "2027-03-20T02:00:00+00:00",
    }

    def _sha256(value) -> bool:
        return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None

    bindings = preflight.get("evidence_bindings", {})
    audit_logs = bindings.get("audit_logs", {}) if isinstance(bindings, dict) else {}
    ohlc_data = bindings.get("ohlc_data", {}) if isinstance(bindings, dict) else {}
    ohlc_paths = bindings.get("ohlc_paths", {}) if isinstance(bindings, dict) else {}
    gate_reports = bindings.get("gate_reports", {}) if isinstance(bindings, dict) else {}
    collection_ledger = bindings.get("collection_ledger", {}) if isinstance(bindings, dict) else {}
    expected_reports = {"integrity", "coverage", "parity"}
    expected_ohlc = {
        f"{symbol}:{timeframe}"
        for symbol in SYMBOLS for timeframe in ("M5", "D1", "W1")
    }
    checks = preflight.get("checks")
    check_names = (
        [item.get("check") for item in checks]
        if isinstance(checks, list) and all(isinstance(item, dict) for item in checks)
        else []
    )
    checks_valid = (
        isinstance(checks, list)
        and set(check_names) == REQUIRED_PREFLIGHT_CHECKS
        and len(check_names) == len(REQUIRED_PREFLIGHT_CHECKS)
        and len(checks) == preflight.get("checks_total")
        and all(item.get("passed") is True for item in checks)
        and preflight.get("checks_total") == len(REQUIRED_PREFLIGHT_CHECKS)
        and preflight.get("checks_passed") == len(REQUIRED_PREFLIGHT_CHECKS)
    )
    bindings_ok = (
        isinstance(bindings, dict)
        and isinstance(bindings.get("manifest_path"), str) and bool(bindings.get("manifest_path"))
        and _sha256(bindings.get("manifest_sha256"))
        and isinstance(gate_reports, dict)
        and set(gate_reports) == expected_reports
        and isinstance(collection_ledger, dict)
        and isinstance(collection_ledger.get("path"), str) and bool(collection_ledger.get("path"))
        and _sha256(collection_ledger.get("sha256"))
        and _positive_int(collection_ledger.get("entries"))
        and _sha256(collection_ledger.get("last_entry_sha256"))
        and all(
            isinstance(record, dict)
            and isinstance(record.get("path"), str) and bool(record.get("path"))
            and _sha256(record.get("sha256"))
            for record in gate_reports.values()
        )
        and isinstance(audit_logs, dict)
        and len(audit_logs) >= 3
        and all(isinstance(key, str) and key and _sha256(value)
                for key, value in audit_logs.items())
        and isinstance(ohlc_data, dict)
        and set(ohlc_data) == expected_ohlc
        and all(_sha256(value) for value in ohlc_data.values())
        and isinstance(ohlc_paths, dict)
        and set(ohlc_paths) == expected_ohlc
        and all(isinstance(value, str) and value for value in ohlc_paths.values())
    )
    files_current = False
    if bindings_ok:
        try:
            manifest_file = Path(bindings["manifest_path"]).expanduser()
            manifest_hash = hashlib.sha256(manifest_file.read_bytes()).hexdigest()
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
            manifest_logs = {
                str(Path(record["path"]).expanduser().resolve()): record["sha256"]
                for record in manifest.get("audit_logs", [])
            }
            manifest_data = manifest.get("ohlc_data", {})
            tester_environment = manifest.get("tester_environment", {})
            revisions = manifest.get("revisions", {})
            protocol_window = manifest.get("protocol", {}).get("evaluation_window_utc", {})
            manifest_metadata_valid = (
                tester_environment.get("tester_period")
                    == "2026-12-20T00:00:00Z/2027-03-19T23:59:59Z"
                and str(tester_environment.get("test_model", "")).strip().casefold()
                    == "every tick based on real ticks"
                and bool(tester_environment.get("tester_build"))
                and bool(tester_environment.get("broker"))
                and bool(tester_environment.get("account_server"))
                and re.fullmatch(r"[0-9a-fA-F]{40}", str(revisions.get("ea_commit", ""))) is not None
                and re.fullmatch(r"[0-9a-fA-F]{40}", str(revisions.get("python_commit", ""))) is not None
                and protocol_window.get("start") == "2026-12-20T00:00:00Z"
                and protocol_window.get("end") == "2027-03-19T23:59:59Z"
                and protocol_window.get("ohlc_required_through") == "2027-03-20T02:00:00Z"
            )
            manifest_ohlc_hashes = {
                key: record.get("sha256") for key, record in manifest_data.items()
                if isinstance(record, dict)
            }
            manifest_ohlc_paths = {
                key: str(Path(record["path"]).expanduser().resolve())
                for key, record in manifest_data.items()
                if isinstance(record, dict) and record.get("path")
            }
            reports_current = all(
                hashlib.sha256(Path(record["path"]).expanduser().read_bytes()).hexdigest()
                    == record["sha256"]
                for record in gate_reports.values()
            )
            ledger_file = Path(collection_ledger["path"]).expanduser()
            ledger_hash = hashlib.sha256(ledger_file.read_bytes()).hexdigest()
            ledger_verification = verify_ledger(ledger_file)
            ledger_entries = [
                json.loads(line) for line in ledger_file.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            latest_ledger_entry = ledger_entries[-1] if ledger_entries else {}
            try:
                latest_ledger_time = pd.Timestamp(latest_ledger_entry.get("generated_at_utc"))
                latest_ledger_time = (
                    latest_ledger_time.tz_localize("UTC")
                    if latest_ledger_time.tzinfo is None
                    else latest_ledger_time.tz_convert("UTC")
                )
            except (TypeError, ValueError):
                latest_ledger_time = pd.NaT
            expected_ledger_window = {
                "start_inclusive": expected_window["start_inclusive"],
                "end_exclusive": expected_window["end_exclusive"],
                "ohlc_required_through": expected_window["ohlc_required_through"],
            }
            ledger_tails_match = (
                isinstance(latest_ledger_entry.get("m5_timestamp_coverage_by_symbol"), dict)
                and all(
                    latest_ledger_entry["m5_timestamp_coverage_by_symbol"].get(symbol, {}).get(
                        "latest_timestamp_utc"
                    ) == preflight.get("m5_latest_timestamps_utc", {}).get(symbol)
                    for symbol in SYMBOLS
                )
            )
            ledger_current = (
                ledger_hash == collection_ledger["sha256"]
                and ledger_verification.get("integrity_pass") is True
                and ledger_verification.get("entries") == collection_ledger["entries"]
                and ledger_verification.get("last_entry_sha256") == collection_ledger["last_entry_sha256"]
                and latest_ledger_entry.get("entry_sha256") == collection_ledger["last_entry_sha256"]
                and latest_ledger_entry.get("evaluator_authorized") is False
                and latest_ledger_entry.get("outcome_values_read") is False
                and latest_ledger_entry.get("collection_status") == "READY_FOR_FINAL_GATES"
                and latest_ledger_entry.get("readiness_blockers") == []
                and latest_ledger_entry.get("evaluation_window_utc") == expected_ledger_window
                and not pd.isna(latest_ledger_time)
                and pd.Timestamp("2027-03-20T00:00:00Z") <= latest_ledger_time <= now
                and latest_ledger_entry.get("input_sha256", {}).get("audit_logs") == audit_logs
                and latest_ledger_entry.get("input_sha256", {}).get("m5_data") == {
                    f"{symbol}:M5": ohlc_data[f"{symbol}:M5"] for symbol in SYMBOLS
                }
                and ledger_tails_match
            )
            coverage_report = json.loads(
                Path(gate_reports["coverage"]["path"]).expanduser().read_text(encoding="utf-8")
            )
            parity_report = json.loads(
                Path(gate_reports["parity"]["path"]).expanduser().read_text(encoding="utf-8")
            )
            ledger_coverage = latest_ledger_entry.get("coverage_window_counts", {})
            ledger_coverage_keys = (
                "complete_12_bar_windows", "incomplete_12_bar_windows",
                "complete_24_bar_windows", "incomplete_24_bar_windows",
                "events_with_confirmation_bar",
            )
            ledger_coverage_matches = (
                isinstance(ledger_coverage, dict)
                and all(
                    type(coverage_report.get(key)) is int
                    and coverage_report.get(key) >= 0
                    and ledger_coverage.get(key) == coverage_report.get(key)
                    for key in ledger_coverage_keys
                )
            )
            ledger_snapshot_counts_match = (
                type(coverage_report.get("audit_snapshots_seen")) is int
                and coverage_report.get("audit_snapshots_seen") > 0
                and type(coverage_report.get("complete_audit_snapshots")) is int
                and coverage_report.get("complete_audit_snapshots") >= 0
                and latest_ledger_entry.get("audit_snapshots_seen")
                    == coverage_report.get("audit_snapshots_seen")
                and latest_ledger_entry.get("complete_audit_snapshots")
                    == coverage_report.get("complete_audit_snapshots")
                and latest_ledger_entry.get("incomplete_audit_snapshots")
                    == coverage_report.get("audit_snapshots_seen")
                       - coverage_report.get("complete_audit_snapshots")
            )
            coverage_inputs = coverage_report.get("input_sha256", {})
            parity_inputs = parity_report.get("input_sha256", {})
            expected_m5_hashes = {
                f"{symbol}:M5": ohlc_data[f"{symbol}:M5"] for symbol in SYMBOLS
            }
            coverage_valid = (
                coverage_report.get("coverage_pass") is True
                and coverage_report.get("audit_snapshots_seen") == coverage_report.get("complete_audit_snapshots")
                and _positive_int(coverage_report.get("audit_snapshots_seen"))
                and coverage_report.get("audit_snapshots_seen") == parity_report.get("audit_snapshots_seen")
                and _positive_int(coverage_report.get("audit_snapshots_in_evaluation_window"))
                and coverage_report.get("audit_snapshots_with_m5_confirmation")
                    == coverage_report.get("audit_snapshots_in_evaluation_window")
                and _zero_int(coverage_report.get("unresolved_audit_snapshots"))
                and coverage_report.get("audit_snapshot_unresolved") == []
                and _zero_int(coverage_report.get("unresolved_events"))
                and _positive_int(coverage_report.get("pre_fvg_shadow_events_reconciled"))
                and coverage_report.get("pre_fvg_shadow_events_reconciled")
                    == coverage_report.get("events_with_confirmation_bar")
                and _positive_int(coverage_report.get("events_with_confirmation_bar"))
                and _positive_int(coverage_report.get("complete_12_bar_windows"))
                and coverage_report.get("complete_12_bar_windows")
                    == coverage_report.get("events_with_confirmation_bar")
                and _positive_int(coverage_report.get("complete_24_bar_windows"))
                and coverage_report.get("complete_24_bar_windows")
                    == coverage_report.get("events_with_confirmation_bar")
                and _zero_int(coverage_report.get("incomplete_12_bar_windows"))
                and _zero_int(coverage_report.get("incomplete_24_bar_windows"))
                and coverage_inputs.get("audit_logs") == audit_logs
                and coverage_inputs.get("m5_data") == expected_m5_hashes
                and isinstance(coverage_report.get("m5_snapshot_coverage_by_symbol"), dict)
                and set(coverage_report["m5_snapshot_coverage_by_symbol"]) == set(SYMBOLS)
                and all(
                    isinstance(coverage_report["m5_snapshot_coverage_by_symbol"][symbol], dict)
                    and coverage_report["m5_snapshot_coverage_by_symbol"][symbol].get(
                        "first_m5_close_in_evaluation_window_utc"
                    ) == coverage_report["m5_snapshot_coverage_by_symbol"][symbol].get(
                        "audit_span_start_asof_utc"
                    )
                    and coverage_report["m5_snapshot_coverage_by_symbol"][symbol].get(
                        "last_m5_close_in_evaluation_window_utc"
                    ) == coverage_report["m5_snapshot_coverage_by_symbol"][symbol].get(
                        "audit_span_end_asof_utc"
                    )
                    and _positive_int(coverage_report["m5_snapshot_coverage_by_symbol"][symbol].get(
                        "m5_bars_closing_within_audit_span"
                    ))
                    and coverage_report["m5_snapshot_coverage_by_symbol"][symbol].get(
                        "matching_audit_snapshots"
                    ) == coverage_report["m5_snapshot_coverage_by_symbol"][symbol].get(
                        "m5_bars_closing_within_audit_span"
                    )
                    and _zero_int(coverage_report["m5_snapshot_coverage_by_symbol"][symbol].get(
                        "missing_audit_snapshots"
                    ))
                    and _zero_int(coverage_report["m5_snapshot_coverage_by_symbol"][symbol].get(
                        "m5_bars_before_first_audit_snapshot"
                    ))
                    and _zero_int(coverage_report["m5_snapshot_coverage_by_symbol"][symbol].get(
                        "m5_bars_after_latest_audit_snapshot"
                    ))
                    for symbol in SYMBOLS
                )
            )
            per_symbol = parity_report.get("comparisons_by_symbol", {})
            audit_counts = parity_report.get("audit_snapshot_counts_by_symbol", {})
            derived_counts = parity_report.get("derived_snapshot_counts_by_symbol", {})
            per_symbol_valid = (
                isinstance(per_symbol, dict) and set(per_symbol) == set(SYMBOLS)
                and isinstance(audit_counts, dict) and set(audit_counts) == set(SYMBOLS)
                and isinstance(derived_counts, dict) and set(derived_counts) == set(SYMBOLS)
                and all(
                    isinstance(per_symbol[symbol], dict)
                    and _positive_int(per_symbol[symbol].get("raw_comparisons"))
                    and _zero_int(per_symbol[symbol].get("raw_mismatches"))
                    and _positive_int(per_symbol[symbol].get("derived_comparisons"))
                    and _zero_int(per_symbol[symbol].get("derived_mismatches"))
                    and _positive_int(audit_counts[symbol])
                    and isinstance(derived_counts[symbol], dict)
                    and type(derived_counts[symbol].get("derived_snapshots")) is int
                    and derived_counts[symbol].get("derived_snapshots") == audit_counts[symbol]
                    and type(derived_counts[symbol].get("event_snapshots")) is int
                    and derived_counts[symbol].get("event_snapshots") == audit_counts[symbol]
                    for symbol in SYMBOLS
                )
                and sum(audit_counts.values()) == parity_report.get("audit_snapshots_complete")
                and sum(per_symbol[s]["raw_comparisons"] for s in SYMBOLS)
                    == parity_report.get("raw_comparisons")
                and sum(per_symbol[s]["derived_comparisons"] for s in SYMBOLS)
                    == parity_report.get("derived_comparisons")
            )
            parity_valid = (
                parity_report.get("audit_snapshots_seen") == parity_report.get("audit_snapshots_complete")
                and _positive_int(parity_report.get("audit_snapshots_complete"))
                and parity_report.get("comparisons") == parity_report.get("matches")
                and _positive_int(parity_report.get("comparisons"))
                and _zero_int(parity_report.get("mismatches"))
                and _zero_int(parity_report.get("raw_mismatches"))
                and _zero_int(parity_report.get("derived_mismatches"))
                and _positive_int(parity_report.get("raw_comparisons"))
                and _positive_int(parity_report.get("derived_comparisons"))
                and parity_report.get("raw_comparisons") + parity_report.get("derived_comparisons")
                    == parity_report.get("comparisons")
                and parity_report.get("derived_snapshots_complete")
                    == parity_report.get("audit_snapshots_complete")
                and parity_report.get("event_snapshots_complete")
                    == parity_report.get("audit_snapshots_complete")
                and per_symbol_valid
                and _parity_outputs_valid(
                    parity_report,
                    forbidden_paths=[
                        *(item.get("path") for item in manifest.get("audit_logs", [])
                          if isinstance(item, dict)),
                        *ohlc_paths.values(),
                    ],
                )
                and parity_inputs.get("audit_logs") == audit_logs
                and parity_inputs.get("ohlc_data") == ohlc_data
            )
            integrity_recheck = verify_manifest(manifest_file)
            integrity_payload = json.loads(
                Path(gate_reports["integrity"]["path"]).expanduser().read_text(encoding="utf-8")
            )
            integrity_report_current = (
                integrity_payload.get("integrity_pass") is True
                and integrity_payload.get("files_checked") == integrity_recheck.get("files_checked")
                and integrity_payload.get("files_verified") == integrity_recheck.get("files_verified")
                and integrity_payload.get("failures") == integrity_recheck.get("failures")
                and Path(integrity_payload.get("manifest", "")).expanduser().resolve()
                    == manifest_file.resolve()
            )
            files_current = (
                manifest_hash == bindings["manifest_sha256"]
                and manifest_metadata_valid
                and reports_current and integrity_report_current and ledger_current
                and ledger_coverage_matches and ledger_snapshot_counts_match
                and coverage_valid and parity_valid
                and integrity_recheck.get("integrity_pass") is True
                and manifest_logs == audit_logs
                and manifest_ohlc_hashes == ohlc_data
                and manifest_ohlc_paths == ohlc_paths
            )
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            files_current = False
    if (preflight.get("preflight_pass") is not True
            or preflight.get("evaluator_may_run") is not True
            or not checks_valid
            or preflight.get("evaluation_window_utc") != expected_window
            or not bindings_ok or not files_current):
        raise ValueError("OOS evaluator blocked: fail-closed preflight report or evidence bindings are invalid")
    return preflight


def _require_valid_provenance(preflight_path: Path, provenance_path: Path,
                              detail_path: Path, now_utc=None) -> tuple[dict, dict]:
    # Reject path aliases before opening any of the three evaluator inputs.
    try:
        input_paths = {
            Path(preflight_path).expanduser().resolve(),
            Path(provenance_path).expanduser().resolve(),
            Path(detail_path).expanduser().resolve(),
        }
    except (OSError, TypeError, ValueError) as exc:
        raise ValueError(f"event-study evidence paths are invalid: {exc}") from exc
    if len(input_paths) != 3:
        raise ValueError("event-study evidence paths must be distinct")
    preflight = _require_passed_preflight(preflight_path, now_utc=now_utc)
    try:
        provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"event-study provenance cannot be read: {exc}") from exc
    if not isinstance(provenance, dict) or provenance.get("schema") != "cisd-open-price-event-study-provenance-v1":
        raise ValueError("unsupported or missing event-study provenance schema")
    bindings = preflight.get("evidence_bindings", {})
    inputs = provenance.get("inputs_sha256", {})
    outputs = provenance.get("outputs_sha256", {})
    if not all(isinstance(value, dict) for value in (bindings, inputs, outputs)):
        raise ValueError("event-study provenance is missing structured evidence bindings")
    binding_ohlc = bindings.get("ohlc_data", {})
    if not isinstance(binding_ohlc, dict):
        raise ValueError("preflight report is missing OHLC hash bindings")
    expected_m5 = {
        f"{symbol}:M5": binding_ohlc.get(f"{symbol}:M5")
        for symbol in SYMBOLS
    }
    preflight_record = provenance.get("preflight_report", {})
    try:
        preflight_hash = hashlib.sha256(preflight_path.read_bytes()).hexdigest()
    except OSError as exc:
        raise ValueError(f"preflight report cannot be hashed: {exc}") from exc
    preflight_bound = (
        isinstance(preflight_record, dict)
        and Path(str(preflight_record.get("path", ""))).expanduser().resolve()
            == preflight_path.expanduser().resolve()
        and preflight_record.get("sha256") == preflight_hash
    )
    detail_record = outputs.get("detail", {})
    if (not isinstance(detail_record, dict)
            or not isinstance(detail_record.get("path"), str)
            or not detail_record.get("sha256")):
        raise ValueError("event-study provenance is missing detail output hash")
    try:
        detail_hash = hashlib.sha256(detail_path.read_bytes()).hexdigest()
    except OSError as exc:
        raise ValueError(f"event-study detail file cannot be read: {exc}") from exc
    detail_bound = (
        Path(detail_record.get("path", "")).expanduser().resolve()
        == detail_path.expanduser().resolve()
        and detail_record.get("sha256") == detail_hash
    )
    event_ohlc = inputs.get("ohlc_data", {})
    ohlc_inputs_match = (
        isinstance(event_ohlc, dict)
        and set(expected_m5).issubset(event_ohlc)
        and all(key in binding_ohlc and value == binding_ohlc.get(key)
                for key, value in event_ohlc.items())
    )
    horizons = provenance.get("horizons_m5_bars", [])
    audit_inputs = inputs.get("audit_logs", {})
    audit_hashes_valid = (
        isinstance(audit_inputs, dict)
        and len(audit_inputs) >= 3
        and all(
            isinstance(path, str) and path.strip()
            and isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest) is not None
            for path, digest in audit_inputs.items()
        )
        and len({digest.lower() for digest in audit_inputs.values()}) == len(audit_inputs)
    )
    ohlc_hashes_valid = (
        isinstance(event_ohlc, dict)
        and set(expected_m5).issubset(event_ohlc)
        and all(
            isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest) is not None
            for digest in event_ohlc.values()
        )
    )
    snapshot_counts_valid = (
        _positive_int(provenance.get("audit_snapshots_seen"))
        and provenance.get("complete_audit_snapshots")
            == provenance.get("audit_snapshots_seen")
    )
    provenance_ok = (
        audit_hashes_valid
        and ohlc_hashes_valid
        and snapshot_counts_valid
        and isinstance(horizons, list)
        and provenance.get("preflight_manifest_sha256") == bindings.get("manifest_sha256")
        and preflight_bound
        and inputs.get("audit_logs") == bindings.get("audit_logs")
        and ohlc_inputs_match
        and all(event_ohlc.get(key) == value for key, value in expected_m5.items())
        and provenance.get("audit_snapshots_seen") == provenance.get("complete_audit_snapshots")
        and horizons == list(FROZEN_HORIZONS)
        and detail_bound
    )
    if not provenance_ok:
        raise ValueError("OOS evaluator blocked: event-study provenance does not match the preflight evidence bundle")
    return preflight, provenance


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preflight", required=True, type=Path,
                        help="Successful output from open_price_oos_preflight.py")
    parser.add_argument("--provenance", required=True, type=Path,
                        help="Hashed provenance JSON emitted by open_price_event_study.py")
    parser.add_argument("--detail", required=True, type=Path,
                        help="Phase 4 event-study detail CSV")
    parser.add_argument("--json-output", type=Path, default=Path("open_price_oos_result.json"))
    parser.add_argument("--counts-output", type=Path, default=Path("open_price_oos_counts.csv"))
    parser.add_argument("--bootstrap-samples", type=int, default=BOOTSTRAP_SAMPLES)
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()
    output_paths = {args.json_output.expanduser().resolve(), args.counts_output.expanduser().resolve()}
    input_paths = {
        args.preflight.expanduser().resolve(),
        args.provenance.expanduser().resolve(),
        args.detail.expanduser().resolve(),
    }
    if len(output_paths) != 2 or output_paths & input_paths:
        parser.error("JSON and counts outputs must be distinct from each other and all evidence inputs")
    try:
        _validate_frozen_bootstrap(args.bootstrap_samples, args.seed)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        preflight_report, provenance_report = _require_valid_provenance(
            args.preflight, args.provenance, args.detail
        )
    except ValueError as exc:
        parser.error(str(exc))
    detail = pd.read_csv(args.detail)
    report, counts = build_oos_evaluation(detail, args.bootstrap_samples, args.seed)
    args.json_output.parent.mkdir(parents=True, exist_ok=True)
    args.counts_output.parent.mkdir(parents=True, exist_ok=True)
    counts.to_csv(args.counts_output, index=False)
    report["evidence_chain"] = {
        "manifest_sha256": preflight_report["evidence_bindings"]["manifest_sha256"],
        "preflight_report_sha256": hashlib.sha256(args.preflight.read_bytes()).hexdigest(),
        "event_study_provenance_sha256": hashlib.sha256(args.provenance.read_bytes()).hexdigest(),
        "event_study_detail_sha256": hashlib.sha256(args.detail.read_bytes()).hexdigest(),
        "counts_output_sha256": hashlib.sha256(args.counts_output.read_bytes()).hexdigest(),
        "audit_logs_sha256": provenance_report["inputs_sha256"]["audit_logs"],
        "ohlc_data_sha256": provenance_report["inputs_sha256"]["ohlc_data"],
        "manifest_ohlc_data_sha256": preflight_report["evidence_bindings"]["ohlc_data"],
    }
    args.json_output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps({
        "classification": report["classification"],
        "minimum_evidence_met": report["minimum_evidence_met"],
        "events_by_label": report["primary_label_counts"],
        "distinct_utc_event_days": report["distinct_utc_event_days"],
        "equal_weight_effect_atr": report["equal_weight_aligned_minus_opposed_atr"],
        "bootstrap_ci": [report["bootstrap"]["ci_low"], report["bootstrap"]["ci_high"]],
        "valid_bootstrap_replicates_pct": report["bootstrap"]["valid_replicates_pct"],
        "json_output": str(args.json_output),
        "counts_output": str(args.counts_output),
        "note": "Do not run until the frozen evaluation window is complete and parity has passed."
    }, indent=2))


if __name__ == "__main__":
    main()

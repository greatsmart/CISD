#!/usr/bin/env python3
"""Dependence-aware robustness checks for Open Price event-study CSV output.

This is a sensitivity report, not a trading-performance backtest. It uses
UTC-day cluster bootstrap intervals and a horizon-specific non-overlapping
event subset to expose dependence from repeated/overlapping event windows.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

REQUIRED = {
    "symbol", "event_time_utc", "direction", "alignment",
    "horizon_m5_bars", "directional_return_atr", "mfe_atr", "mae_atr",
}


def _non_overlapping(frame: pd.DataFrame) -> pd.DataFrame:
    """Greedy chronological event selection; no same-symbol windows overlap.

    Normalize timestamps here as well as at the report boundary because this
    helper is also used directly by tests and may receive CSV-style strings.
    """
    if frame.empty:
        return frame.copy()
    normalized = frame.copy()
    normalized["event_time_utc"] = pd.to_datetime(
        normalized["event_time_utc"], utc=True, errors="raise"
    )
    selected = []
    for symbol, group in normalized.sort_values(
        ["symbol", "event_time_utc", "direction"]
    ).groupby("symbol", sort=True):
        next_allowed = None
        for idx, row in group.iterrows():
            start = row["event_time_utc"]
            if next_allowed is None or start >= next_allowed:
                selected.append(idx)
                next_allowed = start + pd.Timedelta(minutes=5 * int(row["horizon_m5_bars"]))
    return normalized.loc[selected].sort_values(
        ["symbol", "event_time_utc"]
    ).reset_index(drop=True)


def _cluster_ci(values_by_day, all_days, rng, repetitions):
    """Percentile CI for a mean using UTC-day blocks as resampling clusters."""
    estimates = []
    day_arrays = {
        day: np.asarray(values, dtype=float)
        for day, values in values_by_day.items()
    }
    if not all_days:
        return float("nan"), float("nan")
    for _ in range(repetitions):
        sampled = rng.choice(all_days, size=len(all_days), replace=True)
        chunks = [day_arrays[d] for d in sampled if d in day_arrays and len(day_arrays[d])]
        if chunks:
            estimates.append(float(np.concatenate(chunks).mean()))
    if not estimates:
        return float("nan"), float("nan")
    low, high = np.quantile(estimates, [0.025, 0.975])
    return float(low), float(high)


def build_robustness_report(detail: pd.DataFrame, bootstrap_samples=2000, seed=20261223):
    missing = REQUIRED.difference(detail.columns)
    if missing:
        raise ValueError(f"event detail is missing columns: {sorted(missing)}")
    if bootstrap_samples < 100:
        raise ValueError("bootstrap_samples must be at least 100")

    data = detail.copy()
    data["event_time_utc"] = pd.to_datetime(data["event_time_utc"], utc=True, errors="raise")
    numeric = ["directional_return_atr", "mfe_atr", "mae_atr", "horizon_m5_bars"]
    for col in numeric:
        data[col] = pd.to_numeric(data[col], errors="raise")
    data = data.dropna(subset=numeric + ["event_time_utc", "symbol", "alignment"])
    data["_utc_day"] = data["event_time_utc"].dt.strftime("%Y-%m-%d")
    all_days = sorted(data["_utc_day"].unique().tolist())
    rng = np.random.default_rng(seed)

    reports = []
    for horizon, horizon_frame in data.groupby("horizon_m5_bars", sort=True):
        for selection, sample in (
            ("all_events", horizon_frame),
            ("non_overlapping", _non_overlapping(horizon_frame)),
        ):
            keys = ["symbol", "direction", "alignment"]
            for group_key, group in sample.groupby(keys, dropna=False, sort=True):
                symbol, direction, alignment = group_key
                by_day = {
                    day: rows["directional_return_atr"].to_numpy(dtype=float)
                    for day, rows in group.groupby("_utc_day")
                }
                low, high = _cluster_ci(by_day, all_days, rng, bootstrap_samples)
                reports.append({
                    "selection": selection,
                    "symbol": symbol,
                    "direction": direction,
                    "alignment": alignment,
                    "horizon_m5_bars": int(horizon),
                    "horizon_minutes": int(horizon) * 5,
                    "events": int(len(group)),
                    "event_days": int(group["_utc_day"].nunique()),
                    "mean_directional_return_atr": float(group["directional_return_atr"].mean()),
                    "median_directional_return_atr": float(group["directional_return_atr"].median()),
                    "positive_return_pct": float(100 * (group["directional_return_atr"] > 0).mean()),
                    "mean_mfe_atr": float(group["mfe_atr"].mean()),
                    "mean_mae_atr": float(group["mae_atr"].mean()),
                    "cluster_bootstrap_95_low": low,
                    "cluster_bootstrap_95_high": high,
                    "bootstrap_unit": "UTC calendar day",
                    "seed": int(seed),
                    "bootstrap_samples": int(bootstrap_samples),
                    "overlapping_events_possible": selection == "all_events",
                })
    return pd.DataFrame(reports)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--detail", type=Path, required=True,
                        help="open_price_event_study.csv from Phase 4")
    parser.add_argument("--output", type=Path, default=Path("open_price_robustness.csv"))
    parser.add_argument("--bootstrap-samples", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=20261223)
    args = parser.parse_args()

    detail = pd.read_csv(args.detail)
    report = build_robustness_report(detail, args.bootstrap_samples, args.seed)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    report.to_csv(args.output, index=False)
    print(json.dumps({
        "input_event_horizon_rows": int(len(detail)),
        "output_cohort_rows": int(len(report)),
        "distinct_events": int(detail[["symbol", "event_time_utc", "direction"]].drop_duplicates().shape[0]),
        "utc_day_clusters": int(pd.to_datetime(detail["event_time_utc"], utc=True).dt.date.nunique()),
        "bootstrap_samples": args.bootstrap_samples,
        "seed": args.seed,
        "selections": sorted(report["selection"].unique().tolist()) if not report.empty else [],
        "output": str(args.output),
        "interpretation": "dependence-aware descriptive sensitivity; not out-of-sample validation or trade performance",
    }, indent=2))


if __name__ == "__main__":
    main()

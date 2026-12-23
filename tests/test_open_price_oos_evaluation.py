import pandas as pd
import pytest

from open_price_oos_evaluation import build_oos_evaluation


def _detail(days=30):
    rows = []
    start = pd.Timestamp("2027-01-01T00:00:00Z")
    for day in range(days):
        for symbol in ("EURUSD", "XAUUSD", "BTCUSD"):
            base = start + pd.Timedelta(days=day)
            rows.extend([
                {
                    "symbol": symbol,
                    "event_time_utc": base.isoformat(),
                    "direction": "LONG",
                    "alignment": "ALIGNED",
                    "horizon_m5_bars": 12,
                    "directional_return_atr": 0.2,
                },
                {
                    "symbol": symbol,
                    "event_time_utc": (base + pd.Timedelta(minutes=60)).isoformat(),
                    "direction": "SHORT",
                    "alignment": "OPPOSED",
                    "horizon_m5_bars": 12,
                    "directional_return_atr": 0.0,
                },
            ])
    # This development-period row must not enter the frozen evaluation.
    rows.append({
        "symbol": "EURUSD",
        "event_time_utc": "2026-12-19T23:55:00Z",
        "direction": "LONG",
        "alignment": "ALIGNED",
        "horizon_m5_bars": 12,
        "directional_return_atr": 99.0,
    })
    return pd.DataFrame(rows)


def test_preregistered_evaluation_applies_window_nonoverlap_and_support_rule():
    report, counts = build_oos_evaluation(_detail(), bootstrap_samples=200, seed=17)
    assert report["classification"] == "SUPPORTED IN THIS EVALUATION WINDOW"
    assert report["minimum_evidence_met"] is True
    assert report["distinct_utc_event_days"] == 30
    assert report["primary_label_counts"] == {"ALIGNED": 90, "OPPOSED": 90}
    assert report["equal_weight_aligned_minus_opposed_atr"] == pytest.approx(0.2)
    assert report["positive_symbol_effects"] == 3
    assert report["bootstrap"]["valid_replicates_pct"] == 100.0
    assert len(counts) == 6


def test_global_day_bootstrap_is_deterministic_for_frozen_seed():
    first, _ = build_oos_evaluation(_detail(), bootstrap_samples=200, seed=20261223)
    second, _ = build_oos_evaluation(_detail(), bootstrap_samples=200, seed=20261223)
    assert first["bootstrap"] == second["bootstrap"]
    assert first["equal_weight_aligned_minus_opposed_atr"] == second[
        "equal_weight_aligned_minus_opposed_atr"
    ]


def test_evaluation_returns_insufficient_data_when_symbol_label_minimums_fail():
    report, _ = build_oos_evaluation(_detail(days=8), bootstrap_samples=200, seed=3)
    assert report["classification"] == "INSUFFICIENT DATA"
    assert report["minimum_evidence_met"] is False


def test_oos_evaluation_rejects_duplicate_primary_event_rows():
    frame = _detail()
    frame = pd.concat([frame, frame.iloc[[0]]], ignore_index=True)
    try:
        build_oos_evaluation(frame, bootstrap_samples=200, seed=3)
    except ValueError as exc:
        assert "duplicate" in str(exc)
    else:
        raise AssertionError("duplicate primary event was accepted")

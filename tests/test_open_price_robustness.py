import pandas as pd
import pytest

from open_price_robustness import build_robustness_report, _non_overlapping


def _detail():
    rows = []
    for symbol in ("EURUSD", "BTCUSD"):
        for minute, alignment, ret in (
            (0, "ALIGNED", 0.5),
            (5, "OPPOSED", -0.5),
            (30, "ALIGNED", 1.0),
            (35, "OPPOSED", -1.0),
        ):
            for horizon in (1, 3):
                rows.append({
                    "symbol": symbol,
                    "event_time_utc": (pd.Timestamp("2026-12-01T00:00:00Z")
                                       + pd.Timedelta(minutes=minute)).isoformat(),
                    "direction": "LONG",
                    "alignment": alignment,
                    "horizon_m5_bars": horizon,
                    "directional_return_atr": ret,
                    "mfe_atr": abs(ret) + 0.2,
                    "mae_atr": 0.1,
                })
    return pd.DataFrame(rows)


def test_non_overlapping_selection_is_horizon_specific_and_symbol_scoped():
    frame = _detail()
    one = _non_overlapping(frame[frame["horizon_m5_bars"] == 1])
    three = _non_overlapping(frame[frame["horizon_m5_bars"] == 3])
    assert len(one) == 8
    # Three-bar windows are 15 minutes; the 5-minute neighbour is removed.
    assert len(three) == 4
    assert one.groupby("symbol").size().to_dict() == {"BTCUSD": 4, "EURUSD": 4}


def test_robustness_report_has_cluster_intervals_and_both_selections():
    report = build_robustness_report(_detail(), bootstrap_samples=200, seed=7)
    assert set(report["selection"]) == {"all_events", "non_overlapping"}
    assert set(report["bootstrap_unit"]) == {"UTC calendar day"}
    assert (report["cluster_bootstrap_95_low"] <= report["cluster_bootstrap_95_high"]).all()
    assert report["overlapping_events_possible"].eq(
        report["selection"].eq("all_events")
    ).all()


def test_robustness_rejects_too_few_bootstrap_samples():
    with pytest.raises(ValueError, match="at least 100"):
        build_robustness_report(_detail(), bootstrap_samples=99)

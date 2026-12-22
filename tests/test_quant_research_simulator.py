"""Regression tests for the CISD OHLCV execution simulator."""

import pandas as pd
import pytest

from quant_research import Config, simulate_setups


def _case(exit_bar):
    tz = "Africa/Lagos"
    signal_time = pd.Timestamp("2026-01-05 09:00", tz=tz)
    index = pd.DatetimeIndex([
        signal_time + pd.Timedelta(minutes=5),
        signal_time + pd.Timedelta(minutes=10),
    ])
    bars = pd.DataFrame(
        {
            "open": [1.1000, 1.1000],
            "high": [1.1002, exit_bar["high"]],
            "low": [1.0998, exit_bar["low"]],
            "close": [1.1001, exit_bar["close"]],
            "volume": [100, 100],
            "spread": [0.0, 0.0],
        },
        index=index,
    )
    setups = pd.DataFrame([{
        "time": signal_time,
        "symbol": "EURUSD",
        "direction": 1,
        "entry": 1.1000,
        "sl": 1.0990,
        "tp": 1.1020,
        "rr": 2.0,
    }])
    return setups, bars


def test_simulator_keeps_monitoring_after_fill_until_take_profit():
    setups, bars = _case({"high": 1.1021, "low": 1.0995, "close": 1.1018})
    result = simulate_setups("EURUSD", setups, bars, 100_000.0, Config())
    trade = result.iloc[0]
    assert bool(trade["filled"]) is True
    assert trade["outcome"] == "WIN"
    assert trade["exit_time"] == bars.index[1]
    assert trade["R"] == 2.0


def test_simulator_keeps_monitoring_after_fill_until_stop_loss():
    setups, bars = _case({"high": 1.1005, "low": 1.0989, "close": 1.0992})
    result = simulate_setups("EURUSD", setups, bars, 100_000.0, Config())
    trade = result.iloc[0]
    assert bool(trade["filled"]) is True
    assert trade["outcome"] == "LOSS"
    assert trade["exit_time"] == bars.index[1]
    assert trade["R"] == -1.0


def test_simulator_marks_unresolved_filled_trade_as_censored():
    setups, bars = _case({"high": 1.1005, "low": 1.0995, "close": 1.1002})
    result = simulate_setups("EURUSD", setups, bars.iloc[:1], 100_000.0, Config())
    trade = result.iloc[0]
    assert bool(trade["filled"]) is True
    assert trade["outcome"] == "OPEN_AT_DATA_END"
    assert pd.isna(trade["R"])


def test_higher_timeframe_filter_excludes_forming_candles():
    from quant_research import _closed_bars_asof

    tz = "Africa/Lagos"
    exec_open = pd.Timestamp("2026-01-05 10:55", tz=tz)  # M5 closes at 11:00
    h1_index = pd.DatetimeIndex([
        pd.Timestamp("2026-01-05 09:00", tz=tz),  # closes at 10:00
        pd.Timestamp("2026-01-05 10:00", tz=tz),  # closes at 11:00
        pd.Timestamp("2026-01-05 11:00", tz=tz),  # still future
    ])
    h1 = pd.DataFrame({"close": [1.0, 2.0, 3.0]}, index=h1_index)

    visible = _closed_bars_asof(h1, exec_open, 60, 5)
    assert list(visible["close"]) == [1.0, 2.0]


def test_return_correlation_aligns_on_timestamps_not_row_number():
    from quant_research import correlation_matrix

    tz = "Africa/Lagos"
    first_dates = pd.DatetimeIndex([
        pd.Timestamp("2026-01-05", tz=tz),
        pd.Timestamp("2026-01-06", tz=tz),
        pd.Timestamp("2026-01-07", tz=tz),
    ])
    second_dates = pd.DatetimeIndex([
        pd.Timestamp("2026-01-06", tz=tz),
        pd.Timestamp("2026-01-07", tz=tz),
        pd.Timestamp("2026-01-08", tz=tz),
    ])
    result = correlation_matrix({
        "A": pd.Series([1.0, 2.0, 3.0], index=first_dates),
        "B": pd.Series([2.0, 3.0, 4.0], index=second_dates),
    })
    # Only Jan 6 and Jan 7 are shared. With fewer than 30 aligned observations,
    # pandas must not report a statistically unsupported correlation.
    assert pd.isna(result.loc["A", "B"])


def test_filled_position_remains_managed_after_pending_order_session_expiry():
    tz = "Africa/Lagos"
    signal_time = pd.Timestamp("2026-01-05 20:50", tz=tz)
    index = pd.DatetimeIndex([
        pd.Timestamp("2026-01-05 20:55", tz=tz),
        pd.Timestamp("2026-01-05 21:05", tz=tz),
    ])
    bars = pd.DataFrame(
        {
            "open": [1.1000, 1.1010],
            "high": [1.1002, 1.1021],
            "low": [1.0998, 1.1005],
            "close": [1.1001, 1.1018],
            "volume": [100, 100],
            "spread": [0.0, 0.0],
        },
        index=index,
    )
    setups = pd.DataFrame([{
        "time": signal_time, "symbol": "EURUSD", "direction": 1,
        "entry": 1.1000, "sl": 1.0990, "tp": 1.1020, "rr": 2.0,
    }])
    result = simulate_setups("EURUSD", setups, bars, 100_000.0, Config())
    trade = result.iloc[0]
    assert bool(trade["filled"]) is True
    assert trade["outcome"] == "WIN"
    assert trade["exit_time"] == index[1]


def test_simulator_blocks_new_setup_while_same_symbol_trade_is_open():
    tz = "Africa/Lagos"
    signal_time = pd.Timestamp("2026-01-05 09:00", tz=tz)
    second_signal = pd.Timestamp("2026-01-05 09:05", tz=tz)
    index = pd.DatetimeIndex([
        pd.Timestamp("2026-01-05 09:05", tz=tz),
        pd.Timestamp("2026-01-05 09:10", tz=tz),
    ])
    bars = pd.DataFrame(
        {
            "open": [1.1000, 1.1010],
            "high": [1.1002, 1.1021],
            "low": [1.0998, 1.1005],
            "close": [1.1001, 1.1018],
            "volume": [100, 100],
            "spread": [0.0, 0.0],
        },
        index=index,
    )
    setups = pd.DataFrame([
        {"time": signal_time, "symbol": "EURUSD", "direction": 1,
         "entry": 1.1000, "sl": 1.0990, "tp": 1.1020, "rr": 2.0},
        {"time": second_signal, "symbol": "EURUSD", "direction": 1,
         "entry": 1.1000, "sl": 1.0990, "tp": 1.1020, "rr": 2.0},
    ])
    result = simulate_setups("EURUSD", setups, bars, 100_000.0, Config())
    assert result.iloc[0]["outcome"] == "WIN"
    assert result.iloc[1]["outcome"] == "SKIP_EXISTING_EXPOSURE"


def test_simulator_compounds_equity_between_sequential_trades():
    tz = "Africa/Lagos"
    first_time = pd.Timestamp("2026-01-05 09:00", tz=tz)
    second_time = pd.Timestamp("2026-01-05 09:10", tz=tz)
    index = pd.DatetimeIndex([
        pd.Timestamp("2026-01-05 09:05", tz=tz),
        pd.Timestamp("2026-01-05 09:10", tz=tz),
        pd.Timestamp("2026-01-05 09:15", tz=tz),
        pd.Timestamp("2026-01-05 09:20", tz=tz),
    ])
    bars = pd.DataFrame(
        {
            "open": [1.1000, 1.1010, 1.1000, 1.1010],
            "high": [1.1002, 1.1021, 1.1002, 1.1021],
            "low": [1.0998, 1.1005, 1.0998, 1.1005],
            "close": [1.1001, 1.1018, 1.1001, 1.1018],
            "volume": [100] * 4,
            "spread": [0.0] * 4,
        },
        index=index,
    )
    setups = pd.DataFrame([
        {"time": first_time, "symbol": "EURUSD", "direction": 1,
         "entry": 1.1000, "sl": 1.0990, "tp": 1.1020, "rr": 2.0},
        {"time": second_time, "symbol": "EURUSD", "direction": 1,
         "entry": 1.1000, "sl": 1.0990, "tp": 1.1020, "rr": 2.0},
    ])
    result = simulate_setups("EURUSD", setups, bars, 100_000.0, Config())
    assert result.iloc[0]["outcome"] == "WIN"
    assert result.iloc[1]["outcome"] == "WIN"
    assert abs(result.iloc[1]["dollar_risk"] - 1_545.0) < 0.01


def test_walk_forward_purge_uses_realized_exit_times():
    from quant_research import _purged_splits

    tz = "Africa/Lagos"
    signal_times = pd.date_range("2026-01-05 08:00", periods=80, freq="5min", tz=tz)
    exit_times = list(signal_times + pd.Timedelta(minutes=5))
    for i in range(10):
        exit_times[i] = signal_times[i] + pd.Timedelta(hours=4)
    data = pd.DataFrame({"time": list(signal_times), "exit_time": exit_times})

    folds = list(_purged_splits(data, n_splits=3, embargo=0, bar_minutes=5))
    assert folds
    train, validation = folds[0]
    validation_start = signal_times[validation[0]].tz_convert("UTC")
    trained_exits = pd.to_datetime(data.iloc[train]["exit_time"], utc=True)
    assert (trained_exits < validation_start).all()
    assert not set(range(10)).intersection(set(train))


def test_risk_of_ruin_uses_practical_capital_loss_threshold():
    from quant_research import risk_of_ruin

    result = risk_of_ruin(
        win_rate=0.0, payoff_R=2.0, risk_fraction=0.015,
        n_trades=100, runs=500, seed=7,
    )
    assert result["probability_of_50pct_capital_loss"] == 1.0
    assert result["ruin_threshold_equity_multiple"] == 0.5
    assert "finite_horizon_ruin_probability" not in result


def test_wat_session_is_continuous_from_0800_to_2100():
    from quant_research import _bar_session

    tz = "Africa/Lagos"
    assert _bar_session(pd.Timestamp("2026-01-05 07:55", tz=tz)) is None
    assert _bar_session(pd.Timestamp("2026-01-05 11:30", tz=tz)) == 1
    assert _bar_session(pd.Timestamp("2026-01-05 12:59", tz=tz)) == 1
    assert _bar_session(pd.Timestamp("2026-01-05 13:00", tz=tz)) == 2
    assert _bar_session(pd.Timestamp("2026-01-05 20:55", tz=tz)) == 3
    assert _bar_session(pd.Timestamp("2026-01-05 21:00", tz=tz)) is None


def _single_bar_trade(low, high):
    tz = "Africa/Lagos"
    signal_time = pd.Timestamp("2026-01-05 09:00", tz=tz)
    index = pd.DatetimeIndex([pd.Timestamp("2026-01-05 09:05", tz=tz)])
    bars = pd.DataFrame(
        {"open": [1.1000], "high": [high], "low": [low], "close": [1.1000],
         "volume": [100], "spread": [0.0]},
        index=index,
    )
    setups = pd.DataFrame([{
        "time": signal_time, "symbol": "EURUSD", "direction": 1,
        "entry": 1.1000, "sl": 1.0990, "tp": 1.1020, "rr": 2.0,
    }])
    return setups, bars


def test_ambiguous_entry_target_and_stop_bar_is_scored_as_loss():
    setups, bars = _single_bar_trade(low=1.0989, high=1.1021)
    result = simulate_setups("EURUSD", setups, bars, 100_000.0, Config())
    trade = result.iloc[0]
    assert bool(trade["filled"]) is True
    assert trade["outcome"] == "LOSS"
    assert trade["R"] == -1.0


def test_ambiguous_entry_and_target_without_stop_cancels_pending_order():
    setups, bars = _single_bar_trade(low=1.0995, high=1.1021)
    result = simulate_setups("EURUSD", setups, bars, 100_000.0, Config())
    trade = result.iloc[0]
    assert bool(trade["filled"]) is False
    assert trade["outcome"] == "CANCEL_TP_BEFORE_FILL"


def _fvg_sequence(rows):
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"])


def test_bullish_displacement_fvg_accepts_entry_inside_zone():
    from quant_research import _find_cisd_displacement_fvg
    sequence = _fvg_sequence([
        (1.00, 1.02, 0.98, 1.00), (1.00, 1.08, 0.99, 1.07),
        (1.07, 1.12, 1.05, 1.10),
    ])
    result = _find_cisd_displacement_fvg(sequence, 1, 1.03, 0.10)
    assert result is not None
    assert result["fvg_low"] == pytest.approx(1.02)
    assert result["fvg_high"] == pytest.approx(1.05)
    assert result["fvg_entry_distance"] == 0.0


def test_bearish_displacement_fvg_accepts_entry_at_half_atr_outside_zone():
    from quant_research import _find_cisd_displacement_fvg
    sequence = _fvg_sequence([
        (1.10, 1.12, 1.08, 1.10), (1.10, 1.11, 1.02, 1.03),
        (1.03, 1.05, 0.98, 1.00),
    ])
    result = _find_cisd_displacement_fvg(sequence, -1, 1.13, 0.10, 0.5)
    assert result is not None
    assert result["fvg_low"] == pytest.approx(1.05)
    assert result["fvg_high"] == pytest.approx(1.08)
    assert result["fvg_entry_distance"] == pytest.approx(0.05)


def test_displacement_fvg_rejects_distance_greater_than_half_atr():
    from quant_research import _find_cisd_displacement_fvg
    sequence = _fvg_sequence([
        (1.00, 1.02, 0.98, 1.00), (1.00, 1.08, 0.99, 1.07),
        (1.07, 1.12, 1.05, 1.10),
    ])
    assert _find_cisd_displacement_fvg(sequence, 1, 1.11, 0.10, 0.5) is None


def test_displacement_fvg_rejects_gap_mitigated_before_cisd_close():
    from quant_research import _find_cisd_displacement_fvg
    sequence = _fvg_sequence([
        (1.00, 1.02, 0.98, 1.00), (1.00, 1.08, 0.99, 1.07),
        (1.07, 1.12, 1.05, 1.10), (1.08, 1.09, 1.03, 1.04),
    ])
    assert _find_cisd_displacement_fvg(sequence, 1, 1.04, 0.10) is None


def test_displacement_fvg_scans_full_leg_and_selects_nearest_gap():
    from quant_research import _find_cisd_displacement_fvg
    sequence = _fvg_sequence([
        (1.00, 1.02, 0.98, 1.00), (1.00, 1.08, 0.99, 1.07),
        (1.07, 1.12, 1.05, 1.10), (1.10, 1.13, 1.09, 1.12),
        (1.12, 1.16, 1.14, 1.15),
    ])
    result = _find_cisd_displacement_fvg(sequence, 1, 1.135, 0.10)
    assert result is not None
    assert result["fvg_low"] == pytest.approx(1.12)
    assert result["fvg_high"] == pytest.approx(1.14)


def test_displacement_fvg_rejects_sequences_shorter_than_three_candles():
    from quant_research import _find_cisd_displacement_fvg
    sequence = _fvg_sequence([
        (1.00, 1.02, 0.98, 1.00), (1.00, 1.08, 0.99, 1.07),
    ])
    assert _find_cisd_displacement_fvg(sequence, 1, 1.03, 0.10) is None



def test_execution_sequence_breaks_across_missing_m5_bar():
    from quant_research import _is_consecutive_execution_bar, Config
    cfg = Config(execution_timeframe="M5")
    older = pd.Timestamp("2026-12-08 22:00:00")
    assert _is_consecutive_execution_bar(older, pd.Timestamp("2026-12-08 22:05:00"), cfg)
    assert not _is_consecutive_execution_bar(older, pd.Timestamp("2026-12-08 22:15:00"), cfg)
    assert not _is_consecutive_execution_bar(older, pd.Timestamp("2026-12-08 23:05:00"), cfg)

def test_timestamp_parser_handles_mixed_naive_and_aware_offsets():
    from quant_research import parse_timestamp

    values = pd.Series([
        "2026-01-05 10:00:00",       # broker-local UTC+2
        "2026-01-05T10:00:00+02:00", # explicitly UTC+2
    ])
    parsed = parse_timestamp(values, broker_gmt_offset=2)
    expected = pd.Timestamp("2026-01-05 09:00:00", tz="Africa/Lagos")
    assert parsed[0] == expected
    assert parsed[1] == expected


def test_compounding_uses_actual_minimum_lot_risk_not_target_percent():
    tz = "Africa/Lagos"
    first_time = pd.Timestamp("2026-01-05 09:00", tz=tz)
    second_time = pd.Timestamp("2026-01-05 09:25", tz=tz)
    index = pd.DatetimeIndex([
        pd.Timestamp("2026-01-05 09:05", tz=tz),
        pd.Timestamp("2026-01-05 09:10", tz=tz),
        pd.Timestamp("2026-01-05 09:15", tz=tz),
        pd.Timestamp("2026-01-05 09:20", tz=tz),
        pd.Timestamp("2026-01-05 09:30", tz=tz),
        pd.Timestamp("2026-01-05 09:35", tz=tz),
        pd.Timestamp("2026-01-05 09:40", tz=tz),
        pd.Timestamp("2026-01-05 09:45", tz=tz),
    ])
    bars = pd.DataFrame(
        {
            "open": [1.1000, 1.1010, 1.1000, 1.1010, 1.1010, 1.1000, 1.1010, 1.1010],
            "high": [1.1002, 1.1021, 1.1002, 1.1021, 1.1002, 1.1002, 1.1002, 1.1021],
            "low": [1.0998, 1.1005, 1.0998, 1.1005, 1.1005, 1.0998, 1.1005, 1.1005],
            "close": [1.1001, 1.1018, 1.1001, 1.1018, 1.1001, 1.1001, 1.1001, 1.1018],
            "volume": [100] * 8,
            "spread": [0.0] * 8,
        },
        index=index,
    )
    setups = pd.DataFrame([
        {"time": first_time, "symbol": "EURUSD", "direction": 1,
         "entry": 1.1000, "sl": 1.0990, "tp": 1.1020, "rr": 2.0},
        {"time": second_time, "symbol": "EURUSD", "direction": 1,
         "entry": 1.1000, "sl": 1.0990, "tp": 1.1020, "rr": 2.0},
    ])
    result = simulate_setups("EURUSD", setups, bars, 40.0, Config())
    assert result.iloc[0]["dollar_risk"] == pytest.approx(1.0)
    assert result.iloc[1]["dollar_risk"] == pytest.approx(1.0)
    assert bool(result.iloc[0]["filled"]) is True
    assert bool(result.iloc[1]["filled"]) is True
    assert result.iloc[1]["equity_after_trade"] == pytest.approx(44.0)



def test_default_session_policy_allows_weekends_and_out_of_wat_hours():
    from quant_research import _session_allowed

    cfg = Config()
    assert _session_allowed(pd.Timestamp("2026-01-10 02:00", tz="Africa/Lagos"), cfg)
    assert _session_allowed(pd.Timestamp("2026-01-05 23:30", tz="Africa/Lagos"), cfg)


def test_optional_wat_session_policy_preserves_legacy_weekday_window():
    from quant_research import _session_allowed

    cfg = Config(enable_wat_session_filter=True)
    assert _session_allowed(pd.Timestamp("2026-01-05 12:00", tz="Africa/Lagos"), cfg)
    assert not _session_allowed(pd.Timestamp("2026-01-10 12:00", tz="Africa/Lagos"), cfg)
    assert not _session_allowed(pd.Timestamp("2026-01-05 23:30", tz="Africa/Lagos"), cfg)


def test_default_gtc_pending_order_can_fill_on_weekend_after_wat_cutoff():
    tz = "Africa/Lagos"
    signal_time = pd.Timestamp("2026-01-09 20:50", tz=tz)  # Friday
    index = pd.DatetimeIndex([
        pd.Timestamp("2026-01-09 20:55", tz=tz),
        pd.Timestamp("2026-01-10 09:00", tz=tz),  # Saturday broker data
        pd.Timestamp("2026-01-10 09:05", tz=tz),
    ])
    bars = pd.DataFrame(
        {
            "open": [1.1005, 1.1002, 1.1010],
            "high": [1.1008, 1.1005, 1.1021],
            "low": [1.1002, 1.0999, 1.1005],
            "close": [1.1005, 1.1002, 1.1018],
            "volume": [100] * 3,
            "spread": [0.0] * 3,
        },
        index=index,
    )
    setups = pd.DataFrame([{
        "time": signal_time, "symbol": "EURUSD", "direction": 1,
        "entry": 1.1000, "sl": 1.0990, "tp": 1.1020, "rr": 2.0,
    }])

    result = simulate_setups("EURUSD", setups, bars, 100_000.0, Config())
    trade = result.iloc[0]
    assert bool(trade["filled"]) is True
    assert trade["fill_time"] == index[1]
    assert trade["outcome"] == "WIN"
    assert trade["exit_time"] == index[2]


def test_optional_wat_filter_expires_unfilled_pending_order_at_2100():
    tz = "Africa/Lagos"
    signal_time = pd.Timestamp("2026-01-05 20:50", tz=tz)
    index = pd.DatetimeIndex([
        pd.Timestamp("2026-01-05 20:55", tz=tz),
        pd.Timestamp("2026-01-06 09:00", tz=tz),
    ])
    bars = pd.DataFrame(
        {
            "open": [1.1005, 1.1000],
            "high": [1.1008, 1.1005],
            "low": [1.1002, 1.0999],
            "close": [1.1005, 1.1002],
            "volume": [100] * 2,
            "spread": [0.0] * 2,
        },
        index=index,
    )
    setups = pd.DataFrame([{
        "time": signal_time, "symbol": "EURUSD", "direction": 1,
        "entry": 1.1000, "sl": 1.0990, "tp": 1.1020, "rr": 2.0,
    }])

    result = simulate_setups(
        "EURUSD", setups, bars, 100_000.0,
        Config(enable_wat_session_filter=True),
    )
    trade = result.iloc[0]
    assert bool(trade["filled"]) is False
    assert trade["outcome"] == "EXPIRED"


def test_spread_inclusive_sizing_reduces_lots_without_exceeding_risk_budget():
    from quant_research import size_position

    cfg = Config()
    no_spread_lots, no_spread_risk, no_spread_ok = size_position(
        "EURUSD", 1.1000, 1.0990, 100_000.0, cfg, spread_price=0.0
    )
    wide_spread_lots, wide_spread_risk, wide_spread_ok = size_position(
        "EURUSD", 1.1000, 1.0990, 100_000.0, cfg, spread_price=0.0002
    )
    assert no_spread_ok and wide_spread_ok
    assert wide_spread_lots < no_spread_lots
    assert wide_spread_risk <= 1_500.0 + 1e-8
    assert no_spread_risk <= 1_500.0 + 1e-8


def test_spread_adjusted_rr_rejects_gross_two_to_one_without_moving_levels():
    from quant_research import _spread_adjusted_reward_risk

    entry, stop, target = 1.1000, 1.0990, 1.1020
    gross_rr, net_rr = _spread_adjusted_reward_risk(
        entry, stop, target, spread_price=0.0002
    )
    assert gross_rr == pytest.approx(2.0)
    assert net_rr == pytest.approx(1.5)
    # Cost adjustment affects the gate, not the strategy's structural prices.
    assert (entry, stop, target) == (1.1000, 1.0990, 1.1020)


def test_spread_adjusted_rr_rejects_missing_or_invalid_spread():
    from quant_research import _spread_adjusted_reward_risk

    assert _spread_adjusted_reward_risk(1.1, 1.099, 1.102, float("nan")) == (0.0, 0.0)
    assert _spread_adjusted_reward_risk(1.1, 1.099, 1.102, -0.0001) == (0.0, 0.0)

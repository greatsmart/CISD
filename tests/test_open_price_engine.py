"""Tests for the standalone CISD multiple-open context engine."""
from datetime import time
import pandas as pd
import pytest
from open_price_engine import (
    OpenContextState, OpenPriceConfig, SessionDefinition, build_open_price_context, _atr,
)

def frame(index, opens, highs=None, lows=None, closes=None):
    highs = highs if highs is not None else [x + 1 for x in opens]
    lows = lows if lows is not None else [x - 1 for x in opens]
    closes = closes if closes is not None else opens
    return pd.DataFrame({"open": opens, "high": highs, "low": lows, "close": closes},
                        index=pd.DatetimeIndex(index))

def m5(start="2026-01-05 00:00", periods=40):
    idx = pd.date_range(start, periods=periods, freq="5min", tz="UTC")
    return frame(idx, [100.0] * periods, [101.0] * periods, [99.0] * periods, [100.0] * periods)

def daily_weekly():
    d1 = frame([pd.Timestamp("2026-01-04 00:00", tz="UTC")], [100.0], [102.0], [98.0], [101.0])
    w1 = frame([pd.Timestamp("2025-12-29 00:00", tz="UTC")], [99.0], [103.0], [97.0], [101.0])
    return d1, w1

def test_uses_completed_broker_d1_and_w1_opens():
    asof = pd.Timestamp("2026-01-05 03:20", tz="UTC")
    d1, w1 = daily_weekly()
    ctx = build_open_price_context(symbol="EURUSD", m5=m5(), d1=d1, w1=w1, asof=asof)
    assert ctx.levels["daily"].price == 100.0
    assert ctx.levels["weekly"].price == 99.0

def test_excludes_forming_m5_and_higher_timeframe_bars():
    bars = m5(periods=41)
    bars.iloc[-1, bars.columns.get_loc("close")] = 150.0
    d1, w1 = daily_weekly()
    future_d1 = frame([pd.Timestamp("2026-01-05 03:25", tz="UTC")], [150.0])
    ctx = build_open_price_context(
        symbol="EURUSD", m5=bars, d1=future_d1, w1=w1,
        asof=pd.Timestamp("2026-01-05 03:20", tz="UTC"),
    )
    assert ctx.reference_price == 100.0
    assert ctx.levels["daily"].price == 100.0

def test_london_open_uses_first_available_bar_at_local_boundary():
    idx = pd.date_range("2026-01-05 08:00", periods=3, freq="5min", tz="UTC")
    bars = frame(idx, [101.0, 102.0, 103.0])
    d1, w1 = daily_weekly()
    cfg = OpenPriceConfig(
        session_definitions={"london": SessionDefinition("Europe/London", time(8, 0))}
    )
    ctx = build_open_price_context(
        symbol="EURUSD", m5=bars, d1=d1, w1=w1,
        asof=pd.Timestamp("2026-01-05 08:15", tz="UTC"), config=cfg,
    )
    assert ctx.levels["london"].price == 101.0
    assert ctx.levels["london"].timestamp_utc == pd.Timestamp("2026-01-05 08:00", tz="UTC")

def test_new_york_session_open_handles_summer_daylight_saving():
    idx = pd.date_range("2026-07-06 12:00", periods=5, freq="5min", tz="UTC")
    bars = frame(idx, [10, 11, 12, 13, 14])
    d1, w1 = daily_weekly()
    cfg = OpenPriceConfig(
        session_definitions={"new_york": SessionDefinition("America/New_York", time(8, 0))}
    )
    ctx = build_open_price_context(
        symbol="BTCUSD", m5=bars, d1=d1, w1=w1,
        asof=pd.Timestamp("2026-07-06 12:20", tz="UTC"), config=cfg,
    )
    assert ctx.levels["new_york"].price == 10.0

def test_session_open_not_yet_reached_is_not_carried_forward():
    bars = m5(periods=20)
    d1, w1 = daily_weekly()
    cfg = OpenPriceConfig(
        session_definitions={"london": SessionDefinition("Europe/London", time(8, 0))}
    )
    ctx = build_open_price_context(
        symbol="EURUSD", m5=bars, d1=d1, w1=w1,
        asof=pd.Timestamp("2026-01-05 01:00", tz="UTC"), config=cfg,
    )
    assert ctx.levels["london"].status == "NOT_YET_OPEN"

def test_missing_late_session_open_is_reported():
    bars = m5(start="2026-01-05 09:00", periods=5)
    d1, w1 = daily_weekly()
    cfg = OpenPriceConfig(
        session_definitions={"london": SessionDefinition("Europe/London", time(8, 0))}
    )
    ctx = build_open_price_context(
        symbol="EURUSD", m5=bars, d1=d1, w1=w1,
        asof=pd.Timestamp("2026-01-05 10:00", tz="UTC"), config=cfg,
    )
    assert ctx.levels["london"].price is None
    assert ctx.levels["london"].status == "MISSING_OR_LATE"

def test_detects_bullish_sweep_and_reclaim_on_closed_candles():
    idx = pd.date_range("2026-01-05 09:00", periods=3, freq="5min", tz="UTC")
    bars = frame(idx, [100, 98, 101], [101, 100, 102], [99, 97, 100.5], [100, 98, 101])
    d1, w1 = daily_weekly()
    cfg = OpenPriceConfig(session_definitions={}, reclaim_lookback_bars=3, atr_period=2)
    ctx = build_open_price_context(
        symbol="EURUSD", m5=bars, d1=d1, w1=w1,
        asof=pd.Timestamp("2026-01-05 09:15", tz="UTC"), config=cfg,
    )
    assert "daily" in ctx.bullish_reclaims
    assert ctx.state == OpenContextState.TRANSITIONING

def test_naive_timestamps_are_rejected():
    bars = m5()
    d1, w1 = daily_weekly()
    with pytest.raises(ValueError, match="timezone-aware"):
        build_open_price_context(
            symbol="EURUSD", m5=bars, d1=d1, w1=w1,
            asof=pd.Timestamp("2026-01-05 03:20"),
        )
    bars.index = bars.index.tz_localize(None)
    with pytest.raises(ValueError, match="timezone-aware"):
        build_open_price_context(
            symbol="EURUSD", m5=bars, d1=d1, w1=w1,
            asof=pd.Timestamp("2026-01-05 03:20", tz="UTC"),
        )

def test_score_is_normalized_to_available_reference_weight():
    bars = m5()
    d1, w1 = daily_weekly()
    cfg = OpenPriceConfig(session_definitions={})
    ctx = build_open_price_context(
        symbol="EURUSD", m5=bars, d1=d1, w1=w1,
        asof=pd.Timestamp("2026-01-05 03:20", tz="UTC"), config=cfg,
    )
    assert ctx.coverage == pytest.approx(0.5)
    assert ctx.bullish_score == pytest.approx(0.5)
    assert ctx.state == OpenContextState.BULLISH_ALIGNED

def test_invalid_config_is_rejected():
    with pytest.raises(ValueError, match="neutral_atr"):
        OpenPriceConfig(neutral_atr=-0.1)
    with pytest.raises(ValueError, match="weights"):
        OpenPriceConfig(weights={"daily": 1.0})

def test_current_forming_broker_daily_and_weekly_opens_are_available():
    bars = m5()
    d1 = frame([pd.Timestamp("2026-01-05 00:00", tz="UTC")], [101.0])
    w1 = frame([pd.Timestamp("2026-01-05 00:00", tz="UTC")], [102.0])
    ctx = build_open_price_context(
        symbol="EURUSD", m5=bars, d1=d1, w1=w1,
        asof=pd.Timestamp("2026-01-05 03:20", tz="UTC"),
    )
    assert ctx.levels["daily"].price == 101.0
    assert ctx.levels["weekly"].price == 102.0


def test_london_open_uses_british_summer_time_boundary():
    # London is UTC+1 after the March DST transition.
    idx = pd.date_range("2026-03-30 07:00", periods=4, freq="5min", tz="UTC")
    bars = frame(idx, [201.0, 202.0, 203.0, 204.0])
    d1, w1 = daily_weekly()
    cfg = OpenPriceConfig(
        session_definitions={"london": SessionDefinition("Europe/London", time(8, 0))}
    )
    ctx = build_open_price_context(
        symbol="EURUSD", m5=bars, d1=d1, w1=w1,
        asof=pd.Timestamp("2026-03-30 07:15", tz="UTC"), config=cfg,
    )
    assert ctx.levels["london"].price == 201.0
    assert ctx.levels["london"].timestamp_utc == pd.Timestamp("2026-03-30 07:00", tz="UTC")


def test_session_open_beyond_maximum_delay_is_rejected():
    idx = pd.date_range("2026-01-05 08:20", periods=4, freq="5min", tz="UTC")
    bars = frame(idx, [201.0, 202.0, 203.0, 204.0])
    d1, w1 = daily_weekly()
    cfg = OpenPriceConfig(
        session_definitions={"london": SessionDefinition("Europe/London", time(8, 0))},
        session_max_delay_minutes=15,
    )
    ctx = build_open_price_context(
        symbol="EURUSD", m5=bars, d1=d1, w1=w1,
        asof=pd.Timestamp("2026-01-05 08:35", tz="UTC"), config=cfg,
    )
    assert ctx.levels["london"].price is None
    assert ctx.levels["london"].status == "MISSING_OR_LATE"


def test_invalid_or_unsorted_ohlc_is_rejected():
    bars = m5()
    d1, w1 = daily_weekly()
    bars.iloc[0, bars.columns.get_loc("open")] = float("inf")
    with pytest.raises(ValueError, match="non-finite"):
        build_open_price_context(
            symbol="EURUSD", m5=bars, d1=d1, w1=w1,
            asof=pd.Timestamp("2026-01-05 03:20", tz="UTC"),
        )
    bars = m5()
    bars = bars.iloc[::-1]
    with pytest.raises(ValueError, match="sorted and unique"):
        build_open_price_context(
            symbol="EURUSD", m5=bars, d1=d1, w1=w1,
            asof=pd.Timestamp("2026-01-05 03:20", tz="UTC"),
        )


def test_stale_previous_daily_open_uses_explicit_utc_m5_fallback():
    bars = m5(start="2026-01-05 00:00", periods=41)
    stale_d1 = frame(
        [pd.Timestamp("2026-01-04 00:00", tz="UTC")], [90.0]
    )
    w1 = frame([pd.Timestamp("2025-12-29 00:00", tz="UTC")], [99.0])
    ctx = build_open_price_context(
        symbol="EURUSD", m5=bars, d1=stale_d1, w1=w1,
        asof=pd.Timestamp("2026-01-05 03:20", tz="UTC"),
    )
    assert ctx.levels["daily"].price == 100.0
    assert ctx.levels["daily"].source == "M5_UTC_DAY_FALLBACK"
    assert "DAILY_OPEN_APPROXIMATE_UTC_BOUNDARY" in ctx.data_quality


def test_stale_weekly_open_is_not_reused_as_current_week_open():
    bars = m5(start="2026-01-05 00:00", periods=41)
    d1 = frame([pd.Timestamp("2026-01-05 00:00", tz="UTC")], [100.0])
    stale_w1 = frame(
        [pd.Timestamp("2025-12-15 00:00", tz="UTC")], [99.0]
    )
    ctx = build_open_price_context(
        symbol="EURUSD", m5=bars, d1=d1, w1=stale_w1,
        asof=pd.Timestamp("2026-01-05 03:20", tz="UTC"),
    )
    assert ctx.levels["weekly"].price is None
    assert ctx.levels["weekly"].status == "STALE"


def test_weekly_open_is_explicitly_labelled_during_rollover_grace():
    bars = m5(start="2026-01-05 00:00", periods=41)
    d1 = frame([pd.Timestamp("2026-01-05 00:00", tz="UTC")], [100.0])
    w1 = frame([pd.Timestamp("2025-12-29 00:00", tz="UTC")], [99.0])
    ctx = build_open_price_context(
        symbol="EURUSD", m5=bars, d1=d1, w1=w1,
        asof=pd.Timestamp("2026-01-05 23:55", tz="UTC"),
    )
    assert ctx.levels["weekly"].price == 99.0
    assert ctx.levels["weekly"].status == "ROLLOVER_GRACE"
    assert "WEEKLY_ROLLOVER_GRACE" in ctx.data_quality


def test_weekly_open_expires_at_end_of_rollover_grace():
    bars = m5(start="2026-01-06 00:00", periods=1)
    d1 = frame([pd.Timestamp("2026-01-06 00:00", tz="UTC")], [100.0])
    w1 = frame([pd.Timestamp("2025-12-29 00:00", tz="UTC")], [99.0])
    ctx = build_open_price_context(
        symbol="EURUSD", m5=bars, d1=d1, w1=w1,
        asof=pd.Timestamp("2026-01-06 00:00", tz="UTC"),
    )
    assert ctx.levels["weekly"].price is None
    assert ctx.levels["weekly"].status == "STALE"



def test_atr_uses_mt5_simple_average_of_true_range():
    bars = frame(
        pd.date_range("2026-01-05 00:00", periods=4, freq="5min", tz="UTC"),
        [9.0, 11.0, 12.0, 19.0],
        highs=[10.0, 12.0, 13.0, 20.0],
        lows=[8.0, 9.0, 11.0, 15.0],
        closes=[9.0, 11.0, 12.0, 19.0],
    )
    # True ranges are [2, 3, 2, 8]; MT5 ATR(3) at the last bar is
    # the simple average of the last three: (3 + 2 + 8) / 3.
    assert _atr(bars, 3) == pytest.approx(13.0 / 3.0)

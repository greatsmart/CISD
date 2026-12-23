"""Synthetic contracts for EA/Python H1 liquidity qualification parity."""

import numpy as np
import pandas as pd
import pytest

from quant_research import Config, _h1_liquidity_context, _closed_bars_asof


def _h1_frame():
    frame = pd.DataFrame({
        "open": np.full(48, 100.0),
        "high": np.full(48, 102.0),
        "low": np.full(48, 98.0),
        "close": np.full(48, 100.0),
    }, index=pd.date_range("2026-12-01", periods=48, freq="h"))
    # Confirmed long-side swing low at 90.0.
    frame.loc[frame.index[20], "low"] = 90.0
    for i in (18, 19, 21, 22):
        frame.loc[frame.index[i], "low"] = 95.0
    # Confirmed short-side swing high at 110.0.
    frame.loc[frame.index[28], "high"] = 110.0
    for i in (26, 27, 29, 30):
        frame.loc[frame.index[i], "high"] = 105.0
    return frame


def test_h1_long_requires_wick_and_reclaim_on_same_closed_candle():
    frame = _h1_frame()
    frame.loc[frame.index[-1], ["low", "close"]] = [89.0, 91.0]
    valid, level = _h1_liquidity_context(frame, 1, Config())
    assert valid
    assert level == pytest.approx(90.0)


def test_h1_short_requires_wick_and_reclaim_on_same_closed_candle():
    frame = _h1_frame()
    frame.loc[frame.index[-1], ["high", "close"]] = [111.0, 109.0]
    valid, level = _h1_liquidity_context(frame, -1, Config())
    assert valid
    assert level == pytest.approx(110.0)


@pytest.mark.parametrize("direction", [1, -1])
def test_h1_rejects_sweep_and_reclaim_split_across_different_candles(direction):
    frame = _h1_frame()
    if direction > 0:
        frame.loc[frame.index[-2], ["low", "close"]] = [89.0, 89.5]
        frame.loc[frame.index[-1], ["low", "close"]] = [95.0, 91.0]
    else:
        frame.loc[frame.index[-2], ["high", "close"]] = [111.0, 110.5]
        frame.loc[frame.index[-1], ["high", "close"]] = [105.0, 109.0]
    valid, level = _h1_liquidity_context(frame, direction, Config())
    assert not valid
    assert np.isnan(level)


def test_h1_swing_selection_applies_ea_three_bar_start_shift():
    frame = _h1_frame()
    # A newer pivot at index 40 is not eligible: it lacks the EA's
    # three extra closed bars after its two-bar swing confirmation.
    frame.loc[frame.index[44], "low"] = 85.0
    for i in (42, 43, 45, 46):
        frame.loc[frame.index[i], "low"] = 94.0
    frame.loc[frame.index[-1], ["low", "close"]] = [89.0, 91.0]
    valid, level = _h1_liquidity_context(frame, 1, Config())
    assert valid
    assert level == pytest.approx(90.0)


def test_h1_opposite_candle_poi_without_sweep_does_not_qualify():
    frame = _h1_frame()
    # An unmitigated bearish candle would have qualified under the old
    # Python-only fallback, but the EA has no such fallback.
    frame.loc[frame.index[-4], ["open", "close", "low", "high"]] = [
        101.0, 99.0, 97.0, 103.0
    ]
    valid, level = _h1_liquidity_context(frame, 1, Config())
    assert not valid
    assert np.isnan(level)


def test_h1_sweep_search_is_limited_to_configured_recent_closed_bars():
    frame = _h1_frame()
    # The sweep is seven bars old. Later descending lows prevent it from
    # becoming the selected swing, while their closes stay below the level.
    frame.loc[frame.index[-7], ["low", "close"]] = [89.0, 91.0]
    for offset, low in zip((-6, -5, -4), (88.0, 87.0, 86.0)):
        frame.loc[frame.index[offset], ["low", "close"]] = [low, 85.0]
    cfg = Config(h1_recent_sweep_bars=6)
    valid, level = _h1_liquidity_context(frame, 1, cfg)
    assert not valid
    assert np.isnan(level)
    # Widening the explicit window to seven bars exposes the old reclaim.
    valid, level = _h1_liquidity_context(
        frame, 1, Config(h1_recent_sweep_bars=7)
    )
    assert valid
    assert level == pytest.approx(90.0)


def test_h1_requires_valid_direction_and_columns():
    frame = _h1_frame()
    with pytest.raises(ValueError, match="direction"):
        _h1_liquidity_context(frame, 0, Config())
    with pytest.raises(ValueError, match="high, low and close"):
        _h1_liquidity_context(frame.drop(columns=["close"]), 1, Config())


def test_h1_closed_bar_alignment_excludes_forming_source_candle():
    h1 = _h1_frame()
    execution_open = pd.Timestamp("2026-12-02 10:00")
    closed = _closed_bars_asof(h1, execution_open, 60, 5)
    assert closed.index.max() == pd.Timestamp("2026-12-02 09:00")
    assert pd.Timestamp("2026-12-02 11:00") not in closed.index



def test_htf_context_requires_full_ea_h1_history_window():
    from quant_research import _htf_context

    h1 = pd.DataFrame({
        "open": np.full(119, 100.0),
        "high": np.full(119, 102.0),
        "low": np.full(119, 98.0),
        "close": np.full(119, 100.0),
    }, index=pd.date_range("2026-12-01", periods=119, freq="h"))
    h4 = pd.DataFrame({
        "open": np.full(30, 100.0),
        "high": np.full(30, 102.0),
        "low": np.full(30, 98.0),
        "close": np.full(30, 100.0),
    }, index=pd.date_range("2026-11-25", periods=30, freq="4h"))
    d1 = pd.DataFrame({
        "open": [100.0, 100.0],
        "high": [105.0, 105.0],
        "low": [95.0, 95.0],
        "close": [100.0, 100.0],
    }, index=pd.date_range("2026-11-20", periods=2, freq="D"))

    valid, target, poi_low, poi_high, breaker = _htf_context(
        pd.Timestamp("2026-12-10 00:00"),
        h1, h4, d1, 1, Config(),
    )
    assert not valid
    assert np.isnan(target)
    assert np.isnan(poi_low)
    assert np.isnan(poi_high)
    assert not breaker

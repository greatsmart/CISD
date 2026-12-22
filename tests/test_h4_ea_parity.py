"""Parity tests for the EA's distinct H4 sweep and target-history rules."""

import numpy as np
import pandas as pd
import pytest

from quant_research import Config, _h4_liquidity_context


def _h4_frame(*, long_sweep=False, short_sweep=False):
    rows = []
    for i in range(30):
        rows.append({
            "open": 100.0,
            "high": 102.0,
            "low": 98.0,
            "close": 100.0,
        })
    # Confirmed directional liquidity swings, with two bars to the right.
    rows[18]["high"] = 105.0
    rows[19]["high"] = 110.0
    rows[20]["high"] = 104.0
    rows[8]["low"] = 95.0
    rows[9]["low"] = 90.0
    rows[10]["low"] = 96.0
    if long_sweep:
        rows[-1]["low"] = 89.0
    if short_sweep:
        rows[-1]["high"] = 111.0
    return pd.DataFrame(rows)


def test_h4_parity_defaults_are_one_sweep_bar_and_thirty_target_bars():
    cfg = Config()
    assert cfg.h4_sweep_lookback_bars == 1
    assert cfg.h4_target_lookback_bars == 30


def test_h4_long_requires_latest_closed_bar_to_sweep_previous_d1_low():
    cfg = Config(h4_sweep_lookback_bars=1, h4_target_lookback_bars=30)
    frame = _h4_frame(long_sweep=True)
    valid, target = _h4_liquidity_context(
        frame, pdh=108.0, pdl=90.0, direction=1, cfg=cfg
    )
    assert valid
    assert target == pytest.approx(108.0)


def test_h4_sweep_lookback_is_independent_and_configurable():
    frame = _h4_frame()
    frame.loc[28, "low"] = 89.0
    strict = Config(h4_sweep_lookback_bars=1, h4_target_lookback_bars=30)
    extended = Config(h4_sweep_lookback_bars=2, h4_target_lookback_bars=30)

    strict_valid, _ = _h4_liquidity_context(
        frame, pdh=108.0, pdl=90.0, direction=1, cfg=strict
    )
    extended_valid, _ = _h4_liquidity_context(
        frame, pdh=108.0, pdl=90.0, direction=1, cfg=extended
    )
    assert not strict_valid
    assert extended_valid


def test_h4_swing_sweep_cannot_substitute_for_previous_d1_liquidity_sweep():
    cfg = Config(h4_sweep_lookback_bars=1, h4_target_lookback_bars=30)
    frame = _h4_frame(long_sweep=True)
    valid, target = _h4_liquidity_context(
        frame, pdh=108.0, pdl=80.0, direction=1, cfg=cfg
    )
    assert not valid
    assert np.isnan(target)


def test_h4_short_target_selection_matches_ea_d1_extreme_precedence():
    cfg = Config(h4_sweep_lookback_bars=1, h4_target_lookback_bars=30)
    frame = _h4_frame(short_sweep=True)
    valid, target = _h4_liquidity_context(
        frame, pdh=110.0, pdl=92.0, direction=-1, cfg=cfg
    )
    assert valid
    assert target == pytest.approx(92.0)


def test_h4_swing_target_respects_ea_two_bar_start_shift_delay():
    cfg = Config(h4_sweep_lookback_bars=1, h4_target_lookback_bars=30)
    frame = _h4_frame(long_sweep=True)
    # This later pivot has its two right-side confirmation bars, so the
    # ordinary Python swing helper would accept it. EA start_shift=2 does not.
    frame.loc[25, "high"] = 104.0
    frame.loc[26, "high"] = 105.0
    frame.loc[27, "high"] = 120.0
    frame.loc[28, "high"] = 104.0
    frame.loc[29, "high"] = 103.0
    valid, target = _h4_liquidity_context(
        frame, pdh=115.0, pdl=90.0, direction=1, cfg=cfg
    )
    assert valid
    # The older 110 swing is the latest swing eligible under the EA's
    # additional two-closed-bar delay; using the 120 pivot would choose 115.
    assert target == pytest.approx(110.0)


def test_h4_target_requires_only_the_directional_swing():
    cfg = Config(h4_sweep_lookback_bars=1, h4_target_lookback_bars=30)
    frame = _h4_frame(long_sweep=True)
    # Remove all confirmed swing lows while retaining the confirmed swing high.
    frame["low"] = np.linspace(80.0, 82.9, len(frame))
    frame.loc[len(frame) - 1, "low"] = 79.0
    valid, target = _h4_liquidity_context(
        frame, pdh=108.0, pdl=80.0, direction=1, cfg=cfg
    )
    assert valid
    assert target == pytest.approx(108.0)


@pytest.mark.parametrize("sweep_bars,target_bars", [(1, 30), (6, 30), (12, 30), (30, 30)])
def test_h4_sweep_and_target_lookbacks_are_separate_inputs(sweep_bars, target_bars):
    cfg = Config(
        h4_sweep_lookback_bars=sweep_bars,
        h4_target_lookback_bars=target_bars,
    )
    assert cfg.h4_sweep_lookback_bars == sweep_bars
    assert cfg.h4_target_lookback_bars == target_bars

def test_logged_btcusd_short_candidate_is_rejected_without_previous_d1_high_sweep():
    """Regression for 2026-10-25 BTCUSD: H4 high stayed below prior D1 high."""
    cfg = Config(h4_sweep_lookback_bars=1, h4_target_lookback_bars=30)
    frame = _h4_frame(short_sweep=False)
    frame.loc[len(frame) - 1, "high"] = 80897.138
    frame.loc[len(frame) - 1, "close"] = 80842.538

    valid, target = _h4_liquidity_context(
        frame,
        pdh=81189.438,
        pdl=79178.538,
        direction=-1,
        cfg=cfg,
    )

    assert not valid
    assert np.isnan(target)


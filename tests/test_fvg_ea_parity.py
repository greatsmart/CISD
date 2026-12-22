"""Cross-check the EA's MqlRates series indexing against Python's chronological FVG scan."""

import pandas as pd
import pytest


@pytest.mark.parametrize("nmanip", [2, 3, 4, 8])
def test_ea_series_triplets_match_python_chronological_sequence(nmanip):
    # The active leg contains nmanip opposing candles followed by one CISD
    # confirmation candle. Python stores oldest -> newest; MQL5 series arrays
    # expose the same bars newest -> oldest.
    sequence = [
        {
            "time": pd.Timestamp("2026-12-01 00:00") + pd.Timedelta(minutes=5 * i),
            "open": 1.1000 + i * 0.0001,
            "high": 1.1010 + i * 0.0001,
            "low": 1.0990 + i * 0.0001,
            "close": 1.1005 + i * 0.0001,
        }
        for i in range(nmanip + 1)
    ]
    series = list(reversed(sequence))

    # This is the EA loop: start=0 is the newest triplet and
    # oldest=start+2. Each yielded triplet is reordered chronologically.
    ea_triplets = []
    for start in range(0, nmanip - 1):
        newest = start
        oldest = start + 2
        ea_triplets.append([
            series[oldest], series[oldest - 1], series[newest]
        ])

    python_triplets = [
        sequence[i:i + 3] for i in range(len(sequence) - 2)
    ][::-1]

    assert len(ea_triplets) == nmanip - 1
    assert [
        [bar["time"] for bar in triplet] for triplet in ea_triplets
    ] == [
        [bar["time"] for bar in triplet] for triplet in python_triplets
    ]

    # Confirm that both implementations' directional gap deltas use the
    # first and third candles in chronological order.
    for ea_triplet, python_triplet in zip(ea_triplets, python_triplets):
        ea_oldest, _, ea_newest = ea_triplet
        py_first, _, py_third = python_triplet
        assert (
            ea_newest["low"] - ea_oldest["high"]
        ) == pytest.approx(py_third["low"] - py_first["high"])
        assert (
            ea_oldest["low"] - ea_newest["high"]
        ) == pytest.approx(py_first["low"] - py_third["high"])


def test_ea_and_python_mitigation_windows_match_for_each_triplet():
    nmanip = 4
    sequence = [
        {
            "time": pd.Timestamp("2026-12-01 00:00") + pd.Timedelta(minutes=5 * i),
            "high": high,
            "low": low,
        }
        for i, (high, low) in enumerate([
            (1.05, 1.00), (1.08, 1.03), (1.07, 1.02),
            (1.10, 1.04), (1.12, 1.06),
        ])
    ]
    series = list(reversed(sequence))

    for start in range(nmanip - 1):
        ea_later = [
            series[index] for index in range(start - 1, -1, -1)
        ]
        chronological_start = nmanip - 2 - start
        python_later = sequence[chronological_start + 3:]
        assert [bar["time"] for bar in ea_later] == [
            bar["time"] for bar in python_later
        ]


def test_directional_gap_does_not_accept_opposite_direction_gap():
    # This is an EURUSD SHORT triplet from the tester log. It contains a
    # small bullish gap, not a bearish gap, so it must fail the SHORT test.
    oldest = {"high": 1.08196, "low": 1.08178}
    newest = {"high": 1.08216, "low": 1.08199}

    bullish_gap_delta = newest["low"] - oldest["high"]
    bearish_gap_delta = oldest["low"] - newest["high"]

    assert bullish_gap_delta == pytest.approx(0.00003)
    assert bearish_gap_delta == pytest.approx(-0.00038)
    assert not (newest["high"] < oldest["low"])

def test_one_manipulation_candle_plus_cisd_is_not_a_three_candle_fvg_leg():
    # EA sequence = manipulation candle + CISD confirmation candle.
    # The preceding candle is outside the active reversal leg and must not be
    # borrowed to manufacture a three-candle FVG.
    prior_context = {"time": pd.Timestamp("2026-12-01 00:00")}
    manipulation = {"time": pd.Timestamp("2026-12-01 00:05")}
    confirmation = {"time": pd.Timestamp("2026-12-01 00:10")}
    active_sequence = [manipulation, confirmation]

    assert len(active_sequence) == 2
    assert len(active_sequence) - 2 == 0
    assert prior_context not in active_sequence


def test_two_manipulation_candles_plus_cisd_produce_exactly_one_triplet():
    sequence = [
        {"time": pd.Timestamp("2026-12-01 00:00")},
        {"time": pd.Timestamp("2026-12-01 00:05")},
        {"time": pd.Timestamp("2026-12-01 00:10")},
    ]
    series = list(reversed(sequence))
    nmanip = 2

    ea_triplet = [
        series[nmanip], series[nmanip - 1], series[0]
    ]
    assert [bar["time"] for bar in ea_triplet] == [
        bar["time"] for bar in sequence
    ]
    assert nmanip - 1 == 1


def test_active_directional_geometry_is_required_for_ea_and_python_parity():
    from quant_research import _find_cisd_displacement_fvg

    bullish_only = pd.DataFrame([
        {"high": 1.02, "low": 1.00},
        {"high": 1.08, "low": 1.03},
        {"high": 1.12, "low": 1.05},
    ])
    bearish_only = pd.DataFrame([
        {"high": 1.12, "low": 1.10},
        {"high": 1.11, "low": 1.02},
        {"high": 1.05, "low": 0.98},
    ])

    assert _find_cisd_displacement_fvg(
        bullish_only, 1, 1.03, 0.10
    ) is not None
    assert _find_cisd_displacement_fvg(
        bullish_only, -1, 1.03, 0.10
    ) is None
    assert _find_cisd_displacement_fvg(
        bearish_only, -1, 1.08, 0.10
    ) is not None
    assert _find_cisd_displacement_fvg(
        bearish_only, 1, 1.08, 0.10
    ) is None

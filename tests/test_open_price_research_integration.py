"""Research-pipeline integration tests for observational open-price diagnostics."""
import pandas as pd

from quant_research import Config, _attach_open_price_diagnostics


def _ohlc(index, price=100.0):
    return pd.DataFrame(
        {
            "open": [price] * len(index),
            "high": [price + 1.0] * len(index),
            "low": [price - 1.0] * len(index),
            "close": [price] * len(index),
        },
        index=index,
    )


def _inputs():
    m5_index = pd.date_range("2026-01-04 15:00", "2026-01-05 08:00", freq="5min", tz="UTC")
    d1_index = pd.DatetimeIndex([pd.Timestamp("2026-01-05 00:00", tz="UTC")])
    w1_index = pd.DatetimeIndex([pd.Timestamp("2025-12-29 00:00", tz="UTC")])
    setups = pd.DataFrame(
        [{
            "time": pd.Timestamp("2026-01-05 08:00", tz="UTC"),
            "symbol": "EURUSD",
            "direction": 1,
            "entry": 100.0,
            "sl": 99.0,
            "tp": 102.0,
        }]
    )
    return setups, {
        "M5": _ohlc(m5_index),
        "D1": _ohlc(d1_index),
        "W1": _ohlc(w1_index),
    }


def test_research_pipeline_attaches_context_without_changing_trade_prices():
    setups, timeframes = _inputs()
    result = _attach_open_price_diagnostics("EURUSD", setups, timeframes, Config())

    assert result.loc[0, "entry"] == setups.loc[0, "entry"]
    assert result.loc[0, "sl"] == setups.loc[0, "sl"]
    assert result.loc[0, "tp"] == setups.loc[0, "tp"]
    assert result.loc[0, "open_price_daily"] == 100.0
    assert result.loc[0, "open_price_weekly"] == 100.0
    assert result.loc[0, "open_price_state"] in {
        "BULLISH_ALIGNED", "BEARISH_ALIGNED", "MIXED", "NEUTRAL", "TRANSITIONING",
    }
    assert 0.0 <= result.loc[0, "open_price_coverage"] <= 1.0


def test_open_price_diagnostics_can_be_disabled_without_changing_setups():
    setups, timeframes = _inputs()
    result = _attach_open_price_diagnostics(
        "EURUSD", setups, timeframes, Config(enable_open_price_diagnostics=False)
    )
    assert list(result.columns) == list(setups.columns)
    pd.testing.assert_frame_equal(result, setups)

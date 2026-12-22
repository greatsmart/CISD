"""Cross-symbol regression tests for the chronological portfolio simulator."""

import pandas as pd
import pytest

from quant_research import Config
from portfolio_simulator import simulate_portfolio


TZ = "Africa/Lagos"


def _setup(symbol, when, entry=None, sl=None, tp=None, direction=1, rr=2.0):
    defaults = {
        "EURUSD": (1.1000, 1.0990, 1.1020),
        "XAUUSD": (2000.0, 1990.0, 2020.0),
        "BTCUSD": (50000.0, 49900.0, 50200.0),
    }
    e, s, t = defaults[symbol]
    return {
        "time": pd.Timestamp(when, tz=TZ),
        "symbol": symbol,
        "direction": direction,
        "entry": e if entry is None else entry,
        "sl": s if sl is None else sl,
        "tp": t if tp is None else tp,
        "rr": rr,
        # Synthetic fixtures explicitly declare zero spread unless overridden.
        "spread_price": 0.0,
    }


def _bars(times, opens, highs, lows, closes, spread=None):
    n = len(times)
    return pd.DataFrame(
        {
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": [100] * n,
            "spread": [0.0] * n if spread is None else spread,
        },
        index=pd.DatetimeIndex([pd.Timestamp(t, tz=TZ) for t in times]),
    )


def test_shared_risk_cap_reserves_pending_orders_across_all_symbols():
    signal = "2026-01-05 09:00"
    setups = {
        symbol: pd.DataFrame([_setup(symbol, signal)])
        for symbol in ("EURUSD", "XAUUSD", "BTCUSD")
    }
    bars = {
        "EURUSD": _bars(["2026-01-05 09:05"], [1.1005], [1.1008], [1.1002], [1.1005]),
        "XAUUSD": _bars(["2026-01-05 09:05"], [2001], [2002], [2001], [2001.5]),
        "BTCUSD": _bars(["2026-01-05 09:05"], [50010], [50020], [50010], [50015]),
    }

    result = simulate_portfolio(setups, bars, 100_000.0, Config())

    assert int(result["outcome"].eq("PENDING_AT_DATA_END").sum()) == 2
    rejected = result.loc[result["outcome"] == "SKIP_PORTFOLIO_RISK"]
    assert len(rejected) == 1
    assert rejected.iloc[0]["risk_rejection_reason"] == "CORRELATED_RISK_LIMIT"
    assert result.attrs["portfolio_snapshot"]["reserved_risk_money"] == pytest.approx(3_000.0)
    assert result.attrs["portfolio_snapshot"]["exposure_count"] == 2


def test_equity_compounds_across_symbols_on_shared_exit_timeline():
    eur_setup = _setup("EURUSD", "2026-01-05 09:00")
    xau_setup = _setup("XAUUSD", "2026-01-05 09:10")
    setups = {
        "EURUSD": pd.DataFrame([eur_setup]),
        "XAUUSD": pd.DataFrame([xau_setup]),
    }
    bars = {
        "EURUSD": _bars(
            ["2026-01-05 09:05", "2026-01-05 09:10"],
            [1.1000, 1.1010], [1.1002, 1.1021], [1.0999, 1.1010],
            [1.1001, 1.1018],
        ),
        "XAUUSD": _bars(
            ["2026-01-05 09:15"], [2001], [2002], [2001], [2001.5]
        ),
    }

    result = simulate_portfolio(setups, bars, 100_000.0, Config())

    eur = result.loc[result["symbol"] == "EURUSD"].iloc[0]
    xau = result.loc[result["symbol"] == "XAUUSD"].iloc[0]
    assert eur["outcome"] == "WIN"
    assert eur["equity_after_trade"] == pytest.approx(103_000.0)
    # XAUUSD sizing floors 1.545 raw lots to the configured 0.01 lot step.
    # The actual reserved risk is therefore $1,540, never above the $1,545 target.
    assert xau["lots"] == pytest.approx(1.54)
    assert xau["dollar_risk"] == pytest.approx(1_540.0)
    assert xau["dollar_risk"] <= 103_000.0 * Config().risk_percent / 100.0
    assert xau["outcome"] == "PENDING_AT_DATA_END"


def test_pending_order_can_fill_on_weekend_under_default_gtc_policy():
    setup = _setup("EURUSD", "2026-01-09 20:50")
    setups = {"EURUSD": pd.DataFrame([setup])}
    bars = {
        "EURUSD": _bars(
            ["2026-01-10 09:00", "2026-01-10 09:05"],
            [1.1005, 1.1010], [1.1008, 1.1021], [1.0999, 1.1005],
            [1.1002, 1.1018],
        )
    }

    result = simulate_portfolio(setups, bars, 100_000.0, Config())
    trade = result.iloc[0]
    assert bool(trade["filled"])
    assert trade["fill_time"] == pd.Timestamp("2026-01-10 09:00", tz=TZ)
    assert trade["outcome"] == "WIN"


def test_stop_is_first_when_open_position_bar_touches_stop_and_target():
    setup = _setup("EURUSD", "2026-01-05 09:00")
    setups = {"EURUSD": pd.DataFrame([setup])}
    bars = {
        "EURUSD": _bars(
            ["2026-01-05 09:05", "2026-01-05 09:10"],
            [1.1000, 1.1000], [1.1002, 1.1021], [1.0999, 1.0989],
            [1.1001, 1.1000],
        )
    }

    result = simulate_portfolio(setups, bars, 100_000.0, Config())
    trade = result.iloc[0]
    assert bool(trade["filled"])
    assert trade["outcome"] == "LOSS"
    assert trade["R"] == pytest.approx(-1.0)


def test_same_symbol_pending_order_blocks_second_setup():
    setups = {
        "EURUSD": pd.DataFrame([
            _setup("EURUSD", "2026-01-05 09:00"),
            _setup("EURUSD", "2026-01-05 09:05", entry=1.0995, sl=1.0985, tp=1.1015),
        ])
    }
    bars = {
        "EURUSD": _bars(
            ["2026-01-05 09:05", "2026-01-05 09:10"],
            [1.1005, 1.1005], [1.1008, 1.1008], [1.1002, 1.1002],
            [1.1005, 1.1005],
        )
    }

    result = simulate_portfolio(setups, bars, 100_000.0, Config())
    assert result.iloc[0]["outcome"] == "PENDING_AT_DATA_END"
    assert result.iloc[1]["outcome"] == "SKIP_EXISTING_EXPOSURE"


def test_daily_circuit_breaker_blocks_third_symbol_after_sequential_losses():
    cfg = Config(risk_percent=2.5)
    setups = {
        "EURUSD": pd.DataFrame([_setup("EURUSD", "2026-01-05 09:00")]),
        "XAUUSD": pd.DataFrame([_setup("XAUUSD", "2026-01-05 09:10")]),
        "BTCUSD": pd.DataFrame([_setup("BTCUSD", "2026-01-05 09:20")]),
    }
    bars = {
        "EURUSD": _bars(
            ["2026-01-05 09:05", "2026-01-05 09:10"],
            [1.1000, 1.0995], [1.1002, 1.0998], [1.0999, 1.0989],
            [1.1001, 1.0990],
        ),
        "XAUUSD": _bars(
            ["2026-01-05 09:15", "2026-01-05 09:20"],
            [2000, 1995], [2002, 1998], [1999, 1989],
            [2001, 1990],
        ),
        "BTCUSD": _bars(
            ["2026-01-05 09:25"], [50010], [50020], [50010], [50015]
        ),
    }

    result = simulate_portfolio(setups, bars, 100_000.0, cfg)
    btc = result.loc[result["symbol"] == "BTCUSD"].iloc[0]
    assert btc["outcome"] == "SKIP_PORTFOLIO_RISK"
    assert btc["risk_rejection_reason"] == "DAILY_CIRCUIT_BREAKER"


def test_timezone_naive_bar_index_is_rejected():
    naive = pd.DataFrame(
        {"open": [1.1], "high": [1.2], "low": [1.0], "close": [1.1]},
        index=pd.DatetimeIndex(["2026-01-05 09:05"]),
    )
    with pytest.raises(ValueError, match="timezone-aware"):
        simulate_portfolio(
            {"EURUSD": pd.DataFrame([_setup("EURUSD", "2026-01-05 09:00")])},
            {"EURUSD": naive},
            100_000.0,
            Config(),
        )


def test_spread_adjusted_portfolio_size_and_realized_r_are_consistent():
    setup = _setup(
        "EURUSD", "2026-01-05 09:00",
        entry=1.1000, sl=1.0990, tp=1.1026, rr=2.6,
    )
    setup["spread_price"] = 0.0002
    setups = {"EURUSD": pd.DataFrame([setup])}
    bars = {
        "EURUSD": _bars(
            ["2026-01-05 09:05", "2026-01-05 09:10"],
            [1.1002, 1.1010], [1.1005, 1.1027], [1.0999, 1.1005],
            [1.1001, 1.1025], spread=[20.0, 20.0],
        )
    }

    result = simulate_portfolio(setups, bars, 100_000.0, Config())
    trade = result.iloc[0]

    # $0.0010 structural risk + $0.0002 spread = $120 per lot.
    # $1,500 risk budget therefore sizes 12.50 lots rather than 15.00.
    assert trade["lots"] == pytest.approx(12.50)
    assert trade["dollar_risk"] == pytest.approx(1_500.0)
    assert bool(trade["filled"])
    assert trade["outcome"] == "WIN"
    # Net R = (2.6 * 0.0010 - 0.0002) / (0.0010 + 0.0002) = 2.0.
    assert trade["R"] == pytest.approx(2.0)
    assert trade["equity_after_trade"] == pytest.approx(103_000.0)


def test_minimum_volume_is_rejected_when_spread_pushes_risk_over_single_trade_cap():
    setup = _setup(
        "EURUSD", "2026-01-05 09:00",
        entry=1.1000, sl=1.0990, tp=1.1020, rr=2.0,
    )
    setup["spread_price"] = 0.0020
    setups = {"EURUSD": pd.DataFrame([setup])}
    bars = {
        "EURUSD": _bars(
            ["2026-01-05 09:05"],
            [1.1005], [1.1008], [1.1002], [1.1005], spread=[200.0],
        )
    }

    result = simulate_portfolio(setups, bars, 100.0, Config())
    trade = result.iloc[0]
    assert trade["outcome"] == "SKIP_MIN_LOT_RISK"
    assert trade["dollar_risk"] == pytest.approx(3.0)



def test_portfolio_simulator_fails_closed_when_spread_metadata_is_missing():
    setup = _setup("EURUSD", "2026-01-05 09:00")
    setup.pop("spread_price")
    result = simulate_portfolio(
        {"EURUSD": pd.DataFrame([setup])},
        {"EURUSD": _bars(
            ["2026-01-05 09:05"], [1.1005], [1.1008], [1.1002], [1.1005]
        )},
        100_000.0,
        Config(),
    )
    trade = result.iloc[0]
    assert trade["outcome"] == "SKIP_UNKNOWN_SPREAD"
    assert trade["risk_rejection_reason"] == "MISSING_OR_INVALID_SPREAD_PRICE"
    assert result.attrs["portfolio_snapshot"]["exposure_count"] == 0


@pytest.mark.parametrize("spread_price", [-0.0001, float("nan"), float("inf")])
def test_portfolio_simulator_fails_closed_on_invalid_spread_metadata(spread_price):
    setup = _setup("EURUSD", "2026-01-05 09:00")
    setup["spread_price"] = spread_price
    result = simulate_portfolio(
        {"EURUSD": pd.DataFrame([setup])},
        {"EURUSD": _bars(
            ["2026-01-05 09:05"], [1.1005], [1.1008], [1.1002], [1.1005]
        )},
        100_000.0,
        Config(),
    )
    trade = result.iloc[0]
    assert trade["outcome"] == "SKIP_UNKNOWN_SPREAD"
    assert trade["risk_rejection_reason"] == "MISSING_OR_INVALID_SPREAD_PRICE"
    assert result.attrs["portfolio_snapshot"]["exposure_count"] == 0
